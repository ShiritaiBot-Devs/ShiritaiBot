"""A stage has one target, an explicit action budget and independently checked evidence."""

from __future__ import annotations

import re
from typing import Literal
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

APPEARANCE = "shiritai://appearance"
PREVIEW = "https://appearance.shiritai.invalid"
WIDTH = 1200
HEIGHT = 800
MAX_CONTROLS = 120
POINTER = {"click", "double_click", "right_click", "drag"}
BROWSER = {"click", "fill", "select", "scroll", "back", "wait"}
DESKTOP = POINTER | {"scroll", "wait", "fill", "hotkey"}
HOTKEYS = {
    "tab",
    "shift+tab",
    "esc",
    "enter",
    "space",
    "up",
    "down",
    "left",
    "right",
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
Strategy = Literal["auto", "dom", "vision", "guided"]


class Parameters(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Target(Parameters):
    model_config = ConfigDict(
        str_strip_whitespace=True,
        json_schema_extra={"minProperties": 1, "maxProperties": 1},
    )
    url: str = Field(default="", min_length=1, max_length=2048)
    window: str = Field(default="", min_length=1, max_length=180)

    @model_validator(mode="after")
    def single(self) -> Target:
        if bool(self.window) == bool(self.url) or re.search(r"[\x00-\x1f\x7f]", self.window):
            raise ValueError("target")
        return self

    @field_validator("url")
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
    check: Literal["observe", "window", "selected", "text", "path", "quote"]
    expected: str = Field(default="", max_length=180)
    area: str = Field(default="", max_length=120)
    persist: bool = False


class Allowance(Parameters):
    actions: list[Action] = Field(default_factory=list, max_length=10)
    # Preserve the exact authorized literal, including leading or trailing spaces.
    fill: str = Field(default="", max_length=256)
    hotkeys: list[str] = Field(default_factory=list, max_length=8)

    @field_validator("hotkeys")
    @classmethod
    def validate_hotkeys(cls, value: list[str]) -> list[str]:
        if not set(value) <= HOTKEYS:
            raise ValueError("hotkeys")
        return list(dict.fromkeys(value))


class Plan(Parameters):
    goal: str = Field(min_length=1, max_length=1200)
    target: Target
    verify: Verification
    allow: Allowance = Field(default_factory=Allowance)
    strategy: Strategy = "auto"
    max_steps: int = Field(default=12, ge=1, le=40)
    seconds: int = Field(default=180, ge=15, le=600)

    @classmethod
    def tool_schema(cls) -> dict:
        # Inline the three small objects for providers that cannot resolve local refs.
        schema = cls.model_json_schema()
        definitions = schema.pop("$defs")

        def inline(value: dict) -> dict:
            if "$ref" in value:
                return inline(definitions[value["$ref"].split("/")[-1]])
            return {
                key: inline(item) if isinstance(item, dict) else item
                for key, item in value.items()
                if key != "title" and not (key == "default" and item == "")
            }

        result = inline(schema)
        result["properties"]["allow"]["properties"]["hotkeys"]["items"]["enum"] = sorted(HOTKEYS)
        return result

    @model_validator(mode="after")
    def validate_scope(self) -> Plan:
        if not self.goal.strip():
            raise ValueError("goal")
        if self.verify.check in {"text", "path", "selected"} and not self.verify.expected.strip():
            raise ValueError("expected")
        if self.verify.area and self.verify.check != "selected":
            raise ValueError("area")
        if self.verify.check == "path" and not self.verify.expected.startswith("/"):
            raise ValueError("path")
        if self.verify.check == "window" and not self.target.window:
            raise ValueError("window")
        if self.target.window and (
            self.verify.check in {"selected", "path"} or self.verify.persist
        ):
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
        if self.verify.check in {"observe", "window"}:
            if (
                self.allow.actions
                or self.allow.fill
                or self.allow.hotkeys
                or self.verify.expected
                or self.verify.persist
            ):
                raise ValueError("observe")
            return self
        if "actions" not in self.allow.model_fields_set:
            self.allow.actions = ["click", "scroll", "wait"]
            if self.target.url:
                self.allow.actions.extend(["select", "back"])
            if self.allow.fill:
                self.allow.actions.append("fill")
            if self.allow.hotkeys:
                self.allow.actions.append("hotkey")
        if (
            not set(self.allow.actions) <= (DESKTOP if self.target.window else BROWSER)
            or bool(self.allow.fill) != ("fill" in self.allow.actions)
            or bool(self.allow.hotkeys) != ("hotkey" in self.allow.actions)
            or len(set(self.allow.actions)) != len(self.allow.actions)
            or re.search(r"[\x00-\x1f\x7f]", self.allow.fill + self.target.window)
        ):
            raise ValueError("actions")
        return self

    @property
    def origin(self) -> str:
        if self.target.window:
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
