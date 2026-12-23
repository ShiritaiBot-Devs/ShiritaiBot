"""A stage has one target, an explicit action budget and independently checked evidence."""

from __future__ import annotations

import os
import re
from typing import Annotated, Any, Literal, get_args
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

APPEARANCE = "shiritai://appearance"
PREVIEW = "https://appearance.shiritai.invalid"
WIDTH = 1200
HEIGHT = 800
MAX_CONTROLS = 512
STREAM_CHECKS = {"changes", "watch"}
READ_ONLY = {"observe", "controls", "locate", "window"} | STREAM_CHECKS
WIDGET_CHECKS = {"controls", "control", "selected", "field"}
POINTER = {"click", "double_click", "right_click", "drag"}
BROWSER = {"click", "fill", "select", "scroll", "back", "wait", "hotkey"}
DESKTOP = POINTER | {"scroll", "wait", "fill", "hotkey"}
DIRECTIONS = {"up", "down", "left", "right"}
HOTKEYS = {
    "tab",
    "shift+tab",
    "esc",
    "enter",
    "space",
    *DIRECTIONS,
    "home",
    "end",
    "pageup",
    "pagedown",
    "ctrl+a",
    "ctrl+f",
    "ctrl+z",
    "ctrl+s",
    "ctrl+plus",
    "ctrl+minus",
    "ctrl+0",
    "ctrl+home",
    "ctrl+end",
    "f5",
}
Action = Literal[
    "click",
    "fill",
    "select",
    "scroll",
    "back",
    "wait",
    "double_click",
    "right_click",
    "drag",
    "hotkey",
]
Strategy = Literal["native", "auto", "dom", "vision", "guided"]
Region = Literal["full", "top_left", "top_right", "bottom_left", "bottom_right", "center"]


class Parameters(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Target(Parameters):
    model_config = ConfigDict(
        str_strip_whitespace=True,
        json_schema_extra={"minProperties": 1, "maxProperties": 1},
    )
    url: str = Field(default="", min_length=1, max_length=2048)
    window: str = Field(default="", min_length=1, max_length=180)
    open_url: str = Field(default="", min_length=1, max_length=2048)

    @property
    def desktop(self) -> bool:
        return bool(self.window or self.open_url)

    @model_validator(mode="after")
    def single(self) -> Target:
        if sum(map(bool, (self.window, self.url, self.open_url))) != 1 or re.search(
            r"[\x00-\x1f\x7f]", self.window
        ):
            raise ValueError("target")
        if self.open_url:
            host = urlsplit(self.open_url).hostname or ""
            if (
                self.open_url == APPEARANCE
                or not re.fullmatch(r"(?:[a-z0-9-]{1,63}\.)+[a-z]{2,63}", host)
                or host.rsplit(".", 1)[-1] in {"localhost", "internal", "local", "lan", "home"}
            ):
                raise ValueError("url")
        return self

    @field_validator("url", "open_url")
    @classmethod
    def validate_url(cls, value: str) -> str:
        if not value or value == APPEARANCE:
            return value
        if re.search(r"[\x00-\x20\\]", value):
            raise ValueError("url")
        try:
            url = httpx.URL(value)
            parts = urlsplit(value)
            if (
                not url.host
                or url.scheme != "https"
                or url.port not in (443, None)
                or "@" in parts.netloc
                or url.userinfo
                or url.host.endswith(".invalid")
                or not parts.hostname
                or not re.fullmatch(r"[a-zA-Z0-9.-]+", url.raw_host.decode())
            ):
                raise ValueError("url")
        except (ValueError, httpx.InvalidURL, UnicodeError) as exc:
            raise ValueError("url") from exc
        return str(url)


class Verification(Parameters):
    check: Literal[
        "launch",
        "observe",
        "controls",
        "locate",
        "window",
        "changes",
        "watch",
        "control",
        "field",
        "selected",
        "text",
        "path",
        "quote",
        "transition",
    ]
    expected: str = Field(default="", max_length=180)
    area: str = Field(default="", max_length=120)
    persist: bool = False
    wait_ms: int = Field(default=0, ge=0, le=15000)


class Allowance(Parameters):
    actions: list[Action] = Field(default_factory=list, max_length=10)
    # Preserve the exact authorized literal, including leading or trailing spaces.
    fill: str = Field(default="", max_length=256)
    control: str = Field(default="", max_length=180)
    area: str = Field(default="", max_length=120)
    click_label: bool = False
    require_text: str = Field(default="", max_length=180)
    hotkeys: list[str] = Field(default_factory=list, max_length=8)
    ordered_arrows: bool = False

    @field_validator("hotkeys")
    @classmethod
    def validate_hotkeys(cls, value: list[str]) -> list[str]:
        if not set(value) <= HOTKEYS:
            raise ValueError("hotkeys")
        return list(dict.fromkeys(value))


class Checkpoint(Parameters):
    check: Literal["control", "selected", "field", "text", "path"]
    expected: str = Field(min_length=1, max_length=180)
    area: str = Field(default="", max_length=120)


class WorkflowStep(Parameters):
    op: Literal["click", "fill", "wait", "choose", "pick"]
    control: str = Field(default="", max_length=180)
    area: str = Field(default="", max_length=120)
    fill: str = Field(default="", max_length=256)
    choices: list[Annotated[str, Field(min_length=1, max_length=180)]] = Field(
        default_factory=list, max_length=12
    )
    question: str = Field(default="", max_length=360)
    category: str = Field(default="", max_length=40)
    require_text: str = Field(default="", max_length=180)
    until: Checkpoint | None = None
    wait_ms: int = Field(default=2400, ge=100, le=15000)

    @model_validator(mode="after")
    def validate_step(self) -> WorkflowStep:
        named = self.op in {"click", "fill"}
        if (
            bool(self.control) != named
            or bool(self.fill) != (self.op == "fill")
            or (self.area and not named)
            or (self.op != "choose" and self.choices)
            or (self.op not in {"choose", "pick"} and self.question)
            or (self.op == "pick" and not self.question.strip())
            or (
                self.category
                and (
                    self.op != "pick" or not re.fullmatch(r"[\w-]+(?: [\w-]+){0,3}", self.category)
                )
            )
            or (
                self.require_text
                and (
                    not self.require_text.strip()
                    or re.search(r"[\x00-\x1f\x7f]", self.require_text)
                )
            )
            or (
                self.op == "choose"
                and (
                    not self.question.strip()
                    or len(set(self.choices)) != len(self.choices)
                    or len(self.choices) < 2
                    or any(not x.strip() or re.search(r"[\x00-\x1f\x7f]", x) for x in self.choices)
                )
            )
        ):
            raise ValueError("workflow")
        return self


class Plan(Parameters):
    goal: str = Field(min_length=1, max_length=1200)
    target: Target
    verify: Verification
    allow: Allowance = Field(default_factory=Allowance)
    workflow: list[WorkflowStep] = Field(default_factory=list, min_length=1, max_length=12)
    strategy: Strategy = "native"
    region: Region = "full"
    max_steps: int = Field(default=12, ge=1, le=40)
    seconds: int = Field(default=180, ge=15, le=600)
    finish: bool = False

    @classmethod
    def tool_schema(cls) -> dict:
        # Inline the small objects for providers that cannot resolve local refs.
        schema = cls.model_json_schema()
        definitions = schema.pop("$defs")

        def inline(value: Any) -> Any:
            if isinstance(value, list):
                return [inline(item) for item in value]
            if not isinstance(value, dict):
                return value
            if "$ref" in value:
                return inline(definitions[value["$ref"].split("/")[-1]])
            return {
                key: inline(item)
                for key, item in value.items()
                if key != "title" and not (key == "default" and item == "")
            }

        result = inline(schema)
        properties = result["properties"]
        properties["allow"]["properties"]["hotkeys"]["items"]["enum"] = sorted(HOTKEYS)
        for name in (
            "goal",
            "target",
            "verify",
            "allow",
            "workflow",
            "strategy",
            "region",
            "finish",
        ):
            properties[name]["description"] = f"tools.computer_use.schema.{name}"
        for group in ("verify", "allow"):
            properties[group]["properties"]["area"]["description"] = (
                "tools.computer_use.schema.area"
            )
        return result

    @staticmethod
    def normalize(args: dict, _schema: dict) -> dict:
        """Normalize harmless variations of a single, input-free desktop read."""
        verify, target = args.get("verify"), args.get("target")
        if (
            isinstance(verify, dict)
            and verify.get("check") == "observe"
            and isinstance(target, dict)
            and target.get("window") not in (None, "", "list")
            and "wait_ms" not in verify
        ):
            # Accept exactly a single passive delay. Never discard an input,
            # target, checkpoint or a precondition to make an invalid plan fit.
            steps = args.get("workflow")
            if "workflow" not in args and args.get("allow") == {"actions": ["wait"]}:
                args = {**args, "verify": {**verify, "wait_ms": 1200}}
                del args["allow"]
            elif (
                "allow" not in args
                and isinstance(steps, list)
                and len(steps) == 1
                and isinstance(steps[0], dict)
                and steps[0].get("op") == "wait"
                and steps[0].keys() <= {"op", "wait_ms"}
            ):
                args = {**args, "verify": {**verify, "wait_ms": steps[0].get("wait_ms", 2400)}}
                del args["workflow"]
            verify = args["verify"]
        # Some providers omit the redundant description on a single
        # observation. Its target and scope must still be explicit. Never
        # supply intent for an action, a model choice, or an active window.
        if (
            "goal" not in args
            and "allow" not in args
            and "workflow" not in args
            and isinstance(target, dict)
            and target.keys() == {"window"}
            and isinstance(target["window"], str)
            and target["window"].strip().casefold() not in {"", "list", "active"}
            and isinstance(verify, dict)
            and verify.get("check") == "observe"
            and args.get("strategy", "native") in ("native", "dom")
        ):
            args = {**args, "goal": "observe"}
        if (
            not isinstance(verify, dict)
            or verify.get("check") != "observe"
            or not isinstance(target, dict)
            or not target.get("window")
            or any(k in args for k in ("region", "allow", "workflow"))
            or ("area" in args) == ("area" in verify)
        ):
            return args
        area = args.get("area", verify.get("area"))
        if not isinstance(area, str) or area not in get_args(Region):
            return args
        result = {**args, "region": area, "verify": dict(verify)}
        result.pop("area", None)
        result["verify"].pop("area", None)
        return result

    @staticmethod
    def validation_message(error: ValidationError) -> str:
        # Cross-field constraints are not visible in a simple function schema.
        # Name the invalid combination without echoing model-supplied arguments.
        first = error.errors(include_input=False, include_url=False)[0]
        if first.get("loc") == ("seconds",):
            return "tools.computer_use.validation.seconds"
        if first.get("loc") == ("max_steps",):
            return "tools.computer_use.validation.maxSteps"
        reason = str(first.get("ctx", {}).get("error", ""))
        if reason in {
            "observe",
            "strategy",
            "actions",
            "list",
            "desktop",
            "expected",
            "area",
            "field",
            "echo",
            "launch",
            "control",
            "workflow",
        }:
            return "tools.computer_use.validation." + reason
        return "tools.computer_use.invalid"

    @model_validator(mode="after")
    def validate_scope(self) -> Plan:
        if self.verify.wait_ms and (
            self.verify.check != "observe"
            or not self.target.window
            or self.target.window == "list"
            or self.workflow
        ):
            raise ValueError("observe")
        if self.target.open_url or self.verify.check == "launch":
            if (
                not self.target.open_url
                or self.verify != Verification(check="launch")
                or self.strategy != "native"
                or self.region != "full"
                or self.workflow
                or "allow" in self.model_fields_set
                or not self.goal.strip()
            ):
                raise ValueError("launch")
            return self
        if self.workflow:
            # Compile the whole workflow before the first read or action.
            self.stages()
            return self
        if self.verify.check == "locate" and self.strategy == "vision":
            raise ValueError("strategy")
        if self.visual_field and (
            not self.target.window
            or self.target.window == "active"
            or not self.allow.control
            or self.allow.area
            or self.verify.area
            or self.verify.persist
            or len(self.allow.fill) > 96
            or self.max_steps < 2
        ):
            raise ValueError("field")
        if self.allow.click_label and (
            not self.target.window
            or not self.allow.control
            or self.allow.fill
            or self.allow.area
            or self.verify.check not in {"text", "transition", "selected", "control"}
        ):
            raise ValueError("control")
        if self.allow.area and (
            not self.allow.control
            or not self.allow.area.strip()
            or re.search(r"[\x00-\x1f\x7f]", self.allow.area)
        ):
            raise ValueError("control")
        if self.region != "full" and (
            self.target.window == "list"
            or self.verify.check in {"window", "quote"}
            or "drag" in self.allow.actions
        ):
            raise ValueError("area")
        if not self.goal.strip():
            raise ValueError("goal")
        if (
            self.verify.check in {"text", "path", "selected", "control", "field", "watch", "locate"}
            and not self.verify.expected.strip()
        ):
            raise ValueError("expected")
        if self.verify.check == "field" and (
            not self.target.window
            or (
                not self.allow.fill
                and (self.strategy != "native" or self.allow.actions != ["click"])
            )
            or (self.allow.fill and self.allow.control and self.verify.expected != self.allow.fill)
        ):
            raise ValueError("field")
        if (
            self.verify.check == "text"
            and self.allow.fill
            and (self.verify.expected.strip() == self.allow.fill.strip())
        ):
            # This could succeed on the query itself, before a result exists.
            raise ValueError("echo")
        if self.verify.area and self.verify.check not in WIDGET_CHECKS | {"locate"}:
            raise ValueError("area")
        if self.verify.check == "path" and not self.verify.expected.startswith("/"):
            raise ValueError("path")
        if self.verify.check == "window" and not self.target.window:
            raise ValueError("window")
        if self.target.window and (self.verify.check == "path" or self.verify.persist):
            raise ValueError("desktop")
        if self.target.window == "list" and self.verify.check != "observe":
            raise ValueError("list")
        if self.target.url == APPEARANCE:
            aliases = {"深色": "dark", "浅色": "light", "跟随系统": "system"}  # i18n: ok
            self.verify.expected = aliases.get(self.verify.expected, self.verify.expected.lower())
            if self.verify.check != "selected" or self.verify.expected not in {
                "light",
                "dark",
                "system",
            }:
                raise ValueError("theme")
            self.verify.persist = True
            self.verify.area = ""
        elif self.strategy == "guided":
            raise ValueError("strategy")
        if self.allow.ordered_arrows:
            # An explicit priority order is only meaningful on a named,
            # independently identifiable surface. It cannot authorize a
            # click, submission, text entry or a different key chord.
            if (
                self.strategy != "native"
                or self.target.window in {"active", "list"}
                or self.target.url == APPEARANCE
                or self.region != "full"
                or self.verify.check != "text"
                or self.verify.persist
                or self.allow.control
                or self.allow.fill
                or not self.allow.require_text.strip()
                or not self.allow.hotkeys
                or not set(self.allow.hotkeys) <= DIRECTIONS
                or ("actions" in self.allow.model_fields_set and self.allow.actions != ["hotkey"])
            ):
                raise ValueError("actions")
            self.allow.actions = ["hotkey"]
        if self.inspect_text:
            # A native assertion without an action boundary must never gain
            # click or scroll capabilities if its text is missing.
            return self
        if self.verify.check in READ_ONLY:
            if (
                self.allow.actions
                or self.allow.fill
                or self.allow.control
                or self.allow.require_text
                or self.allow.hotkeys
                or (
                    self.verify.expected
                    and self.verify.check
                    not in {"controls", "locate", "changes", "watch", "window"}
                )
                or self.verify.persist
            ):
                raise ValueError("observe")
            return self
        if self.allow.control:
            # A named target is an additional constraint, never an alternative
            # when the model cannot find a suitable choice.
            if (
                not self.allow.control.strip()
                or (self.strategy != "native" and not self.local_lookup)
                or self.allow.hotkeys
                or self.target.url == APPEARANCE
                or self.verify.check == "quote"
                or re.search(r"[\x00-\x1f\x7f]", self.allow.control)
            ):
                raise ValueError("control")
            if "actions" not in self.allow.model_fields_set:
                self.allow.actions = ["click"] if self.target.window or not self.allow.fill else []
                if self.allow.fill:
                    self.allow.actions.append("fill")
            context_menu = (
                self.target.window
                and self.verify.check == "transition"
                and self.allow.actions == ["right_click"]
                and not self.allow.fill
                and not self.allow.click_label
            )
            if not context_menu and (
                not self.allow.actions or not set(self.allow.actions) <= {"click", "fill"}
            ):
                raise ValueError("control")
        elif not self.allow.ordered_arrows and "actions" not in self.allow.model_fields_set:
            self.allow.actions = ["click", "scroll", "wait"]
            if self.target.url:
                self.allow.actions.extend(["select", "back"])
            if self.allow.fill:
                self.allow.actions.append("fill")
            if self.allow.hotkeys:
                self.allow.actions.append("hotkey")
        if self.verify.check == "transition" and (
            not self.allow.control
            or self.allow.actions not in (["click"], ["right_click"])
            or self.verify.persist
        ):
            raise ValueError("control")
        if (
            not set(self.allow.actions) <= (DESKTOP if self.target.window else BROWSER)
            or (
                self.target.url
                and self.allow.hotkeys
                and (
                    self.target.url == APPEARANCE
                    or not set(self.allow.hotkeys) <= DIRECTIONS
                    or self.strategy not in {"native", "dom"}
                    or self.region != "full"
                )
            )
            or ("drag" in self.allow.actions and self.strategy not in {"vision", "auto"})
            or bool(self.allow.fill) != ("fill" in self.allow.actions)
            or bool(self.allow.hotkeys) != ("hotkey" in self.allow.actions)
            or len(set(self.allow.actions)) != len(self.allow.actions)
            or (self.allow.require_text and not self.allow.require_text.strip())
            or re.search(
                r"[\x00-\x1f\x7f]", self.allow.fill + self.target.window + self.allow.require_text
            )
        ):
            raise ValueError("actions")
        return self

    @property
    def echo_buttons(self) -> bool:
        """Single-character button sequences require exact, per-key editor echoes."""
        return bool(
            self.strategy == "native"
            and self.target.window not in {"", "list", "active"}
            and self.region == "full"
            and self.verify.check == "transition"
            and 2 <= len(self.workflow) <= self.max_steps
            and all(
                s.op == "click"
                and len(s.control) == 1
                and s.control.isprintable()
                and not s.area
                and not s.until
                for s in self.workflow
            )
        )

    def stages(self) -> list[Plan]:
        local = self.strategy == "dom" and self.target.window not in {"", "active", "list"}
        if (
            (self.strategy != "native" and not local)
            or (local and self.region != "full")
            or self.target.window == "list"
            or self.target.url == APPEARANCE
            or "allow" in self.model_fields_set
            or self.verify.check
            not in {"control", "selected", "field", "text", "path", "transition"}
            or self.verify.persist
            or not self.goal.strip()
        ):
            raise ValueError("workflow")
        stages = []
        echo = self.echo_buttons
        inputs = {s.fill.strip() for s in self.workflow if s.fill}
        for i, step in enumerate(self.workflow):
            last = i == len(self.workflow) - 1
            infer_field = not last and self.target.window and step.op == "fill" and not step.until
            if last and step.until is not None:
                # Some providers copy the same final condition into both
                # places. Accept an exact duplicate, never discard a constraint.
                if step.until.model_dump() != self.verify.model_dump(
                    exclude={"persist", "wait_ms"}
                ):
                    raise ValueError("workflow")
            elif not last and step.until is None and not infer_field and not echo:
                raise ValueError("workflow")
            check = Verification(**step.until.model_dump()) if step.until else self.verify
            if echo and not last:
                check = Verification(check="transition")
            if infer_field:
                check = Verification(check="field", expected=step.fill)
            if local and (
                step.op not in {"click", "wait"}
                or step.control.startswith("@")
                or step.area
                or check.area
                or check.check not in {"text", "transition"}
                or (check.check == "text" and check.expected == step.control)
            ):
                # Only a new, independently observable text checkpoint can
                # advance a painted workflow. Never infer an input or an icon.
                raise ValueError("workflow")
            if (
                check.check == "transition"
                and not echo
                and (
                    not last
                    or not i
                    or not self.target.window
                    or self.target.window == "active"
                    or step.op not in {"click", "pick", "choose"}
                    or check.area
                )
            ):
                raise ValueError("workflow")
            if check.check == "text" and check.expected.strip() in inputs:
                raise ValueError("echo")
            if check.check == "field" and step.op != "fill":
                raise ValueError("workflow")
            if step.op == "pick" and not (
                check.check == "transition"
                and self.workflow[i - 1].op == "fill"
                and stages[-1].verify.check == "field"
            ):
                raise ValueError("workflow")
            if step.control:
                allow = Allowance(
                    control=step.control,
                    click_label=local,
                    area=step.area,
                    fill=step.fill,
                    require_text=step.require_text,
                )
            else:
                allow = Allowance(
                    actions=["wait"] if step.op == "wait" else ["click"],
                    require_text=step.require_text,
                )
            if check.check == "transition" and step.op in {"choose", "pick"}:
                # The user-facing single-click schema requires a literal
                # label. A workflow instead binds it from the live shortlist,
                # after the previous checkpoint and before native dispatch.
                stages.append(
                    self.model_copy(
                        update={
                            "goal": step.question,
                            "allow": allow,
                            "verify": check,
                            "workflow": [],
                        }
                    )
                )
                continue
            stages.append(
                Plan(
                    goal=step.question or self.goal,
                    target=self.target,
                    allow=allow,
                    verify=check,
                    strategy=self.strategy,
                    max_steps=self.max_steps,
                    seconds=self.seconds,
                    region=self.region,
                )
            )
        return stages

    @property
    def inspect_text(self) -> bool:
        return (
            self.verify.check == "text"
            and bool(self.target.window)
            and self.strategy in {"native", "dom"}
            and not self.workflow
            and self.allow == Allowance(require_text=self.allow.require_text)
        )

    @property
    def read_only(self) -> bool:
        return self.verify.check in READ_ONLY or self.inspect_text

    @property
    def visual_field(self) -> bool:
        return bool(
            self.strategy == "dom"
            and self.verify.check == "field"
            and re.fullmatch(r"@(?:caret|hint)-[a-f0-9]{12}", self.allow.control)
            and self.allow.fill
        )

    @property
    def local_lookup(self) -> bool:
        return bool(
            self.target.window
            and self.strategy in {"dom", "auto"}
            and (
                (self.verify.check == "locate" and not self.verify.area)
                or self.allow.click_label
                or self.visual_field
            )
        )

    @property
    def directional(self) -> bool:
        return not DIRECTIONS.isdisjoint(self.allow.hotkeys)

    @property
    def can_capture(self) -> bool:
        # A CUA stage defaults to semantic reading. Both local and remote image
        # paths require a strategy that allows them, including during revalidation.
        if os.getenv("SHIRITAIBOT_CUA_NO_SCREENSHOTS") == "1":
            return False
        return self.strategy in {"auto", "vision"} or (
            self.strategy == "dom" and bool(self.target.window)
        )

    @property
    def origin(self) -> str:
        if self.target.desktop:
            return "desktop"
        if self.target.url == APPEARANCE:
            return PREVIEW
        return "https://" + httpx.URL(self.target.url).raw_host.decode()


class Halt(Exception):
    """A local reason. Never include raw screen contents or provider errors."""


class Stale(Exception):
    """Discard a frame that is no longer safe to act on."""


class Refresh(Exception):
    """A goal was paused or resumed. Discard all candidates from this epoch."""
