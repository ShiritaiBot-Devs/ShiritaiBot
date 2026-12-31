from __future__ import annotations

import asyncio
import json
import os
import time
from collections import deque
from contextlib import asynccontextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Callable

from shiritaibot.i18n import Text, join_list, t
from shiritaibot.prompts import prompt as prompt_text

if TYPE_CHECKING:
    from shiritaibot.agent.goals import Goals
    from shiritaibot.subagent.native import NativeRunner

from shiritaibot.auth import delegation
from shiritaibot.core import NEEDS_INPUT, Context, ExternalEvent, PublicError, uid
from shiritaibot.core.errors import describe_error
from shiritaibot.core.logs import brief, get_logger
from shiritaibot.core.process import run_process

log = get_logger("subagent.log.source")


# Stdout retained by run_process. NDJSON kinds lose nothing important past this, since their
# events are parsed as they stream. claude_code prints one JSON object at the very end, so no
# prefix or suffix of it is parseable: it gets a limit far above any realistic reply instead.
OUTPUT_LIMIT = 256000
OUTPUT_LIMITS = {"claude_code": 16 * 1024 * 1024}
STREAMED = {"codex", "deepseek_harness", "antigravity"}
RESULT_LIMIT = 16000
STDERR_TAIL = 2000
TEXT_LIMIT = 256000


def command_for(config, workspace: Path, resume: str | None = None) -> list[str]:
    args = list(config.command)
    if config.kind == "codex":
        # `exec resume` rejects --sandbox/-C/--add-dir, so permissions go through -c overrides
        # (same keys as ~/.codex/config.toml) for both fresh and resumed runs.
        args += ["exec", "resume"] if resume else ["exec"]
        args += [
            "--json",
            "--skip-git-repo-check",
            "-c",
            f"sandbox_mode={json.dumps(config.sandbox)}",
        ]
        if config.sandbox == "workspace-write":
            args += [
                "-c",
                f"sandbox_workspace_write.network_access={str(config.network_access).lower()}",
            ]
            if config.add_dirs:
                args += [
                    "-c",
                    f"sandbox_workspace_write.writable_roots={json.dumps(config.add_dirs)}",
                ]
        if config.model:
            args += ["--model", config.model]
        if resume:
            args += [resume]
        else:
            args += ["-C", str(workspace)]
        args += ["-"]
    elif config.kind == "claude_code":
        args += [
            "-p",
            "--output-format",
            "json",
            "--permission-mode",
            config.permission_mode,
        ]
        if config.tools:
            args += ["--tools", ",".join(config.tools)]
        if config.allowed_tools:
            args += ["--allowedTools", ",".join(config.allowed_tools)]
        if config.disallowed_tools:
            args += ["--disallowedTools", ",".join(config.disallowed_tools)]
        for directory in config.add_dirs:
            args += ["--add-dir", directory]
        if config.model:
            args += ["--model", config.model]
        if resume:
            args += ["--resume", resume]
    elif config.kind == "antigravity":
        args += ["--input-format", "stream-json", "--output-format", "stream-json"]
        if config.model:
            args += ["--model", config.model]
        if config.antigravity_mode:
            args += ["--mode", config.antigravity_mode]
        for directory in config.add_dirs:
            args += ["--add-dir", directory]
        if resume:
            args += ["--conversation", resume]
    elif config.kind == "deepseek_harness":
        # `--profile headless` is a launcher flag and must precede the app arguments. Policy
        # options apply per invocation (they are not saved), so resumes repeat them; resuming
        # also requires the same cwd, which the run's workspace guarantees. No model flag
        # exists: the route comes from the dsh profile.
        args += [
            "--profile",
            "headless",
            "--json",
            "--permission-mode",
            config.permission_preset,
            "--approval-policy",
            config.approval_policy,
        ]
        for directory in config.add_dirs:
            args += ["--add-dir", directory]
        if resume:
            args += ["--session-id", resume]
        args += ["-"]
    return args


def permissions(config) -> dict:
    """The effective permission settings of an instance, as the agent should see them."""
    if config.kind == "shiritaibot":
        return {
            "tools": config.native_tools,
            "skills": config.native_skills,
            "manual_approval": config.native_manual_approval,
        }
    if config.kind == "codex":
        return {
            "sandbox": config.sandbox,
            "network_access": config.sandbox == "danger-full-access"
            or (config.sandbox == "workspace-write" and config.network_access),
            "add_dirs": config.add_dirs,
        }
    if config.kind == "claude_code":
        return {
            "permission_mode": config.permission_mode,
            "tools": config.tools or "default",
            "allowed_tools": config.allowed_tools,
            "disallowed_tools": config.disallowed_tools,
            "add_dirs": config.add_dirs,
        }
    if config.kind == "antigravity":
        return {"mode": config.antigravity_mode or "CLI default", "add_dirs": config.add_dirs}
    if config.kind == "deepseek_harness":
        return {
            "permission_preset": config.permission_preset,
            "approval_policy": config.approval_policy,
            "add_dirs": config.add_dirs,
        }
    return {}


# dsh reports a rejected approval or sandbox block as a tool_result error code.
DSH_DENIAL = ("APPROVAL", "DENIED", "REJECT", "PERMISSION", "SANDBOX")


def denial(tool: str, detail) -> str:
    target = next(
        (
            detail[k]
            for k in ("command", "file_path", "path", "url", "pattern")
            if isinstance(detail, dict) and k in detail
        ),
        "",
    )
    return f"{tool}({brief(str(target), 120)})" if target else tool


class OutputParser:
    """Extract result text, native session ID, error flag and permission denials.

    NDJSON kinds (STREAMED) take every line through feed() while the process runs, because
    their final events sit at the tail of the stream, past what run_process retains. The rest
    are parsed from the retained stdout in finish().
    """

    def __init__(self, kind: str):
        self.kind = kind
        self.out = {"result": "", "native": None, "error": False, "denied": []}
        # Whether finish() found real result text rather than falling back to raw stdout.
        self.complete = kind not in {*STREAMED, "claude_code"}
        self.texts: deque[str] = deque()
        self.text_size = 0
        self.text_clipped = False
        self.calls: dict = {}
        self.final: dict | None = None
        self.progress: Callable[[str, str], None] = lambda kind, text: None
        self.failure = ""

    def add_text(self, text) -> None:
        if not isinstance(text, str):
            return
        self.texts.append(text)
        self.text_size += len(text)
        # Long runs narrate a lot; only the latest text can reach the stored result.
        while self.text_size > TEXT_LIMIT and len(self.texts) > 1:
            self.text_clipped = True
            self.text_size -= len(self.texts.popleft())

    def feed(self, line: bytes | str) -> None:
        if isinstance(line, bytes):
            line = line.decode("utf-8", errors="replace")
        try:
            obj = json.loads(line)
        except ValueError:
            return
        if not isinstance(obj, dict):
            return
        if self.kind == "codex":
            self.feed_codex(obj)
        elif self.kind == "deepseek_harness":
            self.feed_deepseek(obj)
        elif self.kind == "antigravity":
            event = obj.get("event")
            message = obj.get("message")
            if event in ("message", "assistant", "text"):
                content = message.get("content") if isinstance(message, dict) else obj.get("text")
                if isinstance(content, str):
                    self.progress("text", content)
            elif event in ("tool_call", "tool_result", "tool_use"):
                self.progress("tool", str(obj.get("name") or event))
            if obj.get("event") == "init":
                self.out["native"] = obj.get("conversation_id")
            elif obj.get("event") == "result" and isinstance(final := obj.get("result"), dict):
                self.final = final
                self.out["native"] = final.get("conversation_id") or self.out["native"]

    def feed_codex(self, obj: dict) -> None:
        out = self.out
        out["native"] = obj.get("thread_id", out["native"])
        item = obj.get("item")
        if isinstance(item, dict) and item.get("type") == "agent_message":
            self.add_text(item.get("text", ""))
            self.progress("text", str(item.get("text", "")))
        elif isinstance(item, dict) and item.get("type") in (
            "command_execution", "mcp_tool_call", "file_change", "web_search"
        ):
            self.progress("tool", str(item.get("tool") or item["type"]) + " · " + str(obj.get("type")))
        if obj.get("type") in {"turn.failed", "error"}:
            out["error"] = True
            error = obj.get("error")
            message = error.get("message") if isinstance(error, dict) else obj.get("message")
            self.failure = str(message or self.failure)

    def feed_deepseek(self, obj: dict) -> None:
        # NDJSON from `dsh headless --json`: session ... final (or error without final).
        out = self.out
        event = obj.get("type")
        if event == "session":
            out["native"] = obj.get("sessionId") or out["native"]
        elif event == "text":
            self.add_text(obj.get("text", ""))
            self.progress("text", str(obj.get("text", "")))
        elif event == "tool_call":
            self.progress("tool", str(obj.get("tool", "?")))
            self.calls[obj.get("callId")] = denial(obj.get("tool", "?"), obj.get("input"))
        elif event == "tool_result":
            call = self.calls.pop(obj.get("callId"), "?")
            if isinstance(obj.get("error"), dict):
                code = str(obj["error"].get("code", "")).upper()
                if any(word in code for word in DSH_DENIAL):
                    out["denied"].append(call)
        elif event == "error":
            out["error"] = True
            self.add_text(obj.get("message", ""))
        elif event == "final":
            self.final = obj
            out["native"] = obj.get("sessionId") or out["native"]

    def finish(self, stdout: str) -> dict:
        out = self.out
        out["result"] = stdout
        if self.kind == "claude_code":
            self.finish_claude(stdout)
        elif self.kind == "antigravity":
            self.finish_antigravity()
        elif self.kind == "codex":
            self.finish_text("\n".join(self.texts) or self.failure, stdout)
        elif self.kind == "deepseek_harness":
            final = self.final or {}
            reason = final.get("reason")
            kind = reason.get("kind") if isinstance(reason, dict) else None
            out["error"] = out["error"] or kind != "completed"
            texts = "\n".join(t for t in self.texts if t)
            self.finish_text(final.get("text") or texts, stdout)
        return out

    def finish_antigravity(self) -> None:
        final = self.final or {}
        status = final.get("status")
        response = final.get("response")
        response = response.strip() if isinstance(response, str) else ""
        reason = final.get("finished_reason")
        if status == "WAITING" and self.out["native"]:
            self.out["question"] = question_in(response) or response or t("subagent.needsInputDefault")
        else:
            self.out["error"] = (
                status != "SUCCESS"
                or not response
                or reason in ("print_timeout", "interrupted", "error")
            )
        detail = (final.get("error") or reason) if self.out["error"] else None
        if self.out["error"] and not detail:
            detail = (
                t("subagent.antigravity.status", status=status)
                if status
                else t("subagent.antigravity.noResult")
            )
        self.out["result"] = "\n".join(str(part) for part in (response, detail) if part)
        self.complete = self.final is not None

    def finish_text(self, text: str, stdout: str) -> None:
        self.out["result"] = text or stdout
        self.complete = bool(text)

    def finish_claude(self, stdout: str) -> None:
        out = self.out
        try:
            obj = json.loads(stdout)
        except ValueError:
            return
        if isinstance(obj, dict):
            self.complete = True
            out.update(
                result=obj.get("result") or stdout,
                native=obj.get("session_id"),
                error=bool(obj.get("is_error")),
            )
            for denied in obj.get("permission_denials") or []:
                if isinstance(denied, dict):
                    tool = denied.get("tool_name", "?")
                    out["denied"].append(denial(tool, denied.get("tool_input") or {}))


def parse_output(kind: str, stdout: str) -> dict:
    """Parse a complete stdout in one go."""
    parser = OutputParser(kind)
    if kind in STREAMED:
        # Not splitlines(): JSON strings may hold raw line separators such as U+2028.
        for line in stdout.split("\n"):
            parser.feed(line)
    return parser.finish(stdout)


def clip(text: str, limit: int = RESULT_LIMIT) -> str:
    """Shorten text to limit, keeping both ends: the final message is at the tail."""
    if len(text) <= limit:
        return text
    head = limit // 4
    marker = prompt_text("SUBAGENT_OMITTED")
    return text[:head] + marker + text[-(limit - head - len(marker)) :]


def question_in(text: str) -> str | None:
    """The NEEDS_INPUT question at the end of a reply, if the agent asked one."""
    for line in reversed(text.strip().splitlines()[-5:]):
        line = line.strip().strip("*`").strip()
        if line.upper().startswith(NEEDS_INPUT):
            return line[len(NEEDS_INPUT) :].strip() or t("subagent.needsInputDefault")
    return None


async def checked_workspace(path: Path) -> Path:
    if path.is_absolute() and "\x00" not in str(path):
        try:
            resolved = await asyncio.to_thread(path.resolve, strict=True)
            if await asyncio.to_thread(resolved.is_dir):
                return resolved
        except (OSError, RuntimeError):
            pass
    raise PublicError("web.workspaceUnavailable")


def round_snapshot(row: dict) -> dict:
    return {
        "round": row.get("round", 0),
        "prompt": row.get("reply", row.get("task", "")),
        **{k: row[k] for k in ("status", "result", "error", "question", "exit_code", "truncated") if k in row},
    }


class SubagentManager:
    def __init__(self, config, store, home: Path, emit, native: NativeRunner | None = None):
        self.native = native
        self.resolve_context: Callable[[Context], Context] = lambda ctx: ctx
        self.enqueue_lock = asyncio.Lock()
        self.config, self.store, self.home, self.emit = config, store, home, emit
        self.live: dict[str, dict] = {}
        self.last_progress: dict[str, float] = {}
        self.finishing: set[str] = set()
        self.tasks: dict[str, asyncio.Task] = {}
        self.goals: Goals | None = None
        self.slots = asyncio.Condition()
        self.running = 0
        # Environment for child CLIs (plugin-provided git identity); None inherits the host.
        self.env: Callable[[Context | None], dict[str, str] | None] = lambda _ctx: None
        # Plugin instructions for fresh runs (e.g. commit trailers); empty string for none.
        self.notes: Callable[..., str] = lambda _ctx=None: ""

    def instances(self) -> list[dict]:
        """Describe enabled instances from live config without exposing CLI arguments."""
        return [
            {
                "id": instance.id,
                "kind": instance.kind,
                "model": instance.model,
                "permissions": permissions(instance),
                **(
                    {"instructions": instance.instructions}
                    if instance.kind == "shiritaibot"
                    else {}
                ),
            }
            for instance in self.config.value.subagents
            if instance.enabled
        ]

    def child_env(self, config, ctx: Context | None = None) -> dict[str, str] | None:
        base = self.env(ctx)
        if not config.proxy:
            return base
        env = dict(os.environ if base is None else base)
        for key in ("http_proxy", "https_proxy", "all_proxy"):
            env[key] = env[key.upper()] = config.proxy
        return env

    def instance(self, name: str):
        config = next((x for x in self.config.value.subagents if x.id == name and x.enabled), None)
        if not config:
            available = ", ".join(item.id for item in self.config.value.subagents if item.enabled)
            raise PublicError("subagent.missing", id=name, available=available or Text("subagent.none"))
        return config.model_copy(deep=True)

    def launch(self, row, ctx: Context, config, workspace: Path, prompt: str, resume=None):
        key = row["id"]
        task = asyncio.create_task(self.run(dict(row), ctx, config, workspace, prompt, resume))
        self.tasks[key] = task
        def cleanup(finished):
            if self.tasks.get(key) is finished:
                self.tasks.pop(key, None)
        task.add_done_callback(cleanup)

    def _validate_dynamic_model(self, ctx: Context, model: str) -> str:
        model = model.strip()
        delegation.require_dynamic(ctx, self.config.value, model)
        if not model:
            return ""
        available = self.config.value.text_generation_models()
        if model not in available:
            hint = t("subagent.availableModels", models=', '.join(available)) if available else ""
            raise PublicError("subagent.modelInvalid", model=model, hint=hint)
        return model

    def _dynamic_spec(self, ctx: Context, row: dict):
        from shiritaibot.subagent.native import DynamicSubagentSpec

        raw = row.get("dynamic_spec")
        if not isinstance(raw, dict):
            raise PublicError("subagent.dynamicConfigMissing")
        model = self._validate_dynamic_model(ctx, str(raw.get("model", "")))
        tools = raw.get("tools")
        skills = raw.get("skills")
        return DynamicSubagentSpec(
            id=row["instance"],
            instructions=str(raw.get("instructions", "")),
            model=model,
            tools=tuple(tools) if isinstance(tools, list) else None,
            skills=tuple(skills) if isinstance(skills, list) else None,
            read_only=bool(raw.get("read_only", False)),
        )

    @staticmethod
    def _origin_snapshot(ctx: Context) -> dict:
        return {
            "actor": ctx.actor,
            "mode": ctx.mode,
            "owner": ctx.owner,
            "group": ctx.group,
            "background": ctx.background,
            "memory_profile": ctx.memory_profile,
            "channel_ref": ctx.channel_ref,
            "user_id": ctx.user_id,
            "user_tier": ctx.user_tier,
            "user_name": ctx.user_name,
            "user_grants": ctx.user_grants,
            "user_autonomy": ctx.user_autonomy,
            "verified_owner": ctx.verified_owner,
            "collaborative": ctx.collaborative,
            "collaboration_override": ctx.collaboration_override,
            "dm_friend": ctx.dm_friend,
            "allowed_tools": ctx.allowed_tools,
            "allowed_skills": ctx.allowed_skills,
            "require_manual_approval": ctx.require_manual_approval,
            "tool_policy": ctx.tool_policy,
        }

    async def reconfigured(self) -> None:
        async with self.slots:
            self.slots.notify_all()

    @asynccontextmanager
    async def _running_slot(self):
        async with self.slots:
            await self.slots.wait_for(lambda: self.running < self.config.value.limits.subagent_concurrency)
            self.running += 1
        try:
            yield
        finally:
            async with self.slots:
                self.running -= 1
                self.slots.notify_all()

    def _check_capacity(self) -> None:
        if len(self.tasks) >= self.config.value.limits.subagent_capacity:
            raise PublicError("subagent.queueFull")

    async def _enqueue(self, ctx, key, body, config, workspace, prompt):
        # Serialize admission through launch so concurrent starts and resumes share one cap.
        async with self.enqueue_lock:
            self._check_capacity()
            body.setdefault("mode", "delegated")
            if not body.get("custom_workspace"):
                await asyncio.to_thread(workspace.mkdir, parents=True, exist_ok=True)
            row = await self.store.put("subagent_run", key, body, ctx.session)
            if self.goals and body["mode"] == "delegated":
                await self.goals.bind(ctx, row)
            self.launch(row, ctx, config, workspace, prompt)
            return row

    async def start(self, ctx: Context, instance: str, prompt: str, *,
                    direct: bool = False, workspace: Path | None = None) -> dict:
        config = self.instance(instance)
        key = uid()
        custom = workspace is not None
        if workspace is not None:
            if not direct or not ctx.access.private or ctx.collaborative:
                raise PublicError("web.workspaceUnavailable")
            workspace = await checked_workspace(workspace)
        else:
            workspace = self.home / "workspaces" / key
        if config.kind != "shiritaibot":
            delegation.require_cli(ctx)
        elif ctx.collaborative:
            workspace = ctx.files(self.home).workspace
        elif ctx.user_id and ctx.channel_ref:
            workspace = self.store.dm.workspace(ctx) / "subtasks" / key
        body = {
            "mode": "direct" if direct else "delegated",
            "custom_workspace": custom,
            "instance": instance,
            "kind": config.kind,
            "status": "queued",
            "workspace": str(workspace),
            "task": prompt[:16000],
            "round": 0,
            "origin": self._origin_snapshot(ctx),
        }
        if config.kind == "shiritaibot":
            body["native_session_id"] = key
        row = await self._enqueue(ctx, key, body, config, workspace, prompt)
        log.log(Text("subagent.log.queued", instance=instance, kind=config.kind, brief=brief(prompt, 80)), key[:8])
        return row

    async def spawn(
        self,
        ctx: Context,
        prompt: str,
        *,
        role: str = "",
        instructions: str = "",
        tools: list[str] | None = None,
        skills: list[str] | None = None,
        read_only: bool = False,
        model: str = "",
    ) -> dict:
        label = f"dynamic:{role.strip()[:80] or 'worker'}"
        clean_tools = (
            list(dict.fromkeys(item.strip() for item in tools if item.strip()))
            if tools is not None
            else None
        )
        clean_skills = (
            list(dict.fromkeys(item.strip() for item in skills if item.strip()))
            if skills is not None
            else None
        )
        dynamic_spec = {
            "role": role.strip()[:80] or "worker",
            "instructions": instructions.strip()[:16000],
            "model": model.strip(),
            "tools": clean_tools,
            "skills": clean_skills,
            "read_only": bool(read_only),
        }
        key = uid()
        workspace = self.home / "workspaces" / key
        if ctx.collaborative:
            workspace = ctx.files(self.home).workspace
        elif ctx.user_id and ctx.channel_ref:
            workspace = self.store.dm.workspace(ctx) / "subtasks" / key
        body = {
            "instance": label,
            "kind": "shiritaibot",
            "dynamic": True,
            "dynamic_spec": dynamic_spec,
            "status": "queued",
            "workspace": str(workspace),
            "task": prompt[:16000],
            "round": 0,
            "native_session_id": key,
            "origin": self._origin_snapshot(ctx),
        }
        spec = self._dynamic_spec(ctx, body)
        row = await self._enqueue(ctx, key, body, spec, workspace, prompt)
        log.log(Text("subagent.log.queuedDynamic", label=label, brief=brief(prompt, 80)), key[:8])
        return row

    async def send(self, ctx: Context, key: str, message: str) -> dict:
        """Continue a finished or waiting run once, even with concurrent replies."""
        async with self.enqueue_lock:
            return await self._send(ctx, key, message)

    async def _send(self, ctx: Context, key: str, message: str) -> dict:
        row = delegation.require_run(ctx, await self.store.get("subagent_run", key))
        if key in self.tasks or row["status"] in {"queued", "running"}:
            raise PublicError("subagent.stillRunning")
        if not row.get("native_session_id"):
            raise PublicError("subagent.noResume")
        self._check_capacity()
        if row.get("dynamic"):
            config = self._dynamic_spec(ctx, row)
        else:
            config = self.instance(row["instance"])
        if ("kind" in row and row["kind"] != config.kind) or (
            config.kind == "shiritaibot" and "origin" not in row
        ):
            raise PublicError("subagent.kindChanged")
        if config.kind == "shiritaibot":
            origin = delegation.resume_context(ctx, row)
        else:
            delegation.require_cli(ctx)
            origin = ctx if row["scope"] == ctx.session else Context(
                row["scope"], ctx.actor, ctx.mode, ctx.owner, ctx.group
            )
        if config.kind == "generic":
            raise PublicError("subagent.genericNoResume")
        if row.get("custom_workspace") and await checked_workspace(Path(row["workspace"])) != Path(row["workspace"]):
            raise PublicError("web.workspaceUnavailable")
        # Preserve the last available turn of runs created before round history existed.
        previous = f"{key}:{row.get('round', 0)}"
        if not await self.store.get("subagent_round", previous):
            await self.store.put("subagent_round", previous, round_snapshot(row), key)
        row.pop("exit_code", None)
        row.pop("truncated", None)
        row.update(status="queued", round=row.get("round", 0) + 1, reply=message[:4000])
        row.pop("result", None)
        row.pop("question", None)
        row.pop("error", None)
        row = await self.store.put("subagent_run", key, row, row["scope"])
        if self.goals and row.get("mode") != "direct" and row["scope"] == ctx.session:
            await self.goals.bind(ctx, row)
        self.launch(row, origin, config, Path(row["workspace"]), message, row["native_session_id"])
        log.log(Text("subagent.log.resumed", id=config.id, round=row['round'], brief=brief(message, 80)), key[:8])
        return row

    async def messages(self, ctx: Context, key: str, from_round: int = 0) -> dict:
        row = delegation.require_run(ctx, await self.store.get("subagent_run", key))
        current = row.get("round", 0)
        # During live updates use the indexed record key instead of scanning older turns.
        if from_round > current:
            return {"run": row, "rounds": []}
        if from_round == current:
            saved = await self.store.get("subagent_round", f"{key}:{current}")
            rounds = [saved] if saved else []
        else:
            rounds = await self.store.subagent_rounds(key, from_round)
        if current >= from_round and (not rounds or rounds[-1]["round"] < current):
            rounds.append({**round_snapshot(row), **self.live.get(key, {})})
        return {"run": row, "rounds": rounds}

    def progress(self, key: str, kind: str, text: str) -> None:
        events = self.live[key]["events"]
        if not text:
            return
        if len(events) >= 256:
            events.pop(0)
            self.live[key]["events_truncated"] = True
        if len(text) > 1000:
            self.live[key]["events_truncated"] = True
        events.append({"kind": kind, "text": text[:1000]})
        # Coalesce fast CLI bursts. The terminal run event always refreshes the final snapshot.
        now = time.monotonic()
        if now - self.last_progress.get(key, -1) >= 0.15:
            self.last_progress[key] = now
            self.store.bus.emit({"kind": "subagent_progress", "id": key})

    async def run(
        self, row: dict, ctx: Context, config, workspace: Path, prompt: str, resume=None
    ) -> None:
        key = row["id"]
        started = time.monotonic()
        record = self.live[key] = {"events": [], "prompt": prompt}
        try:
            async with self._running_slot():
                ctx = self.resolve_context(ctx)
                if row.get("custom_workspace") and (
                    not ctx.access.private or ctx.collaborative or await checked_workspace(workspace) != workspace
                ):
                    raise PublicError("web.workspaceUnavailable")
                row["status"] = "running"
                await self.store.put("subagent_run", key, row, ctx.session)
                log.log(Text("subagent.log.started", id=config.id), key[:8])
                if config.kind == "shiritaibot":
                    if self.native is None:
                        raise PublicError("subagent.runnerMissing")
                    summary = await self.native.run(
                        key, ctx, config, workspace, prompt, self.notes(ctx) + prompt_text("SUBAGENT_UNATTENDED", marker=NEEDS_INPUT),
                        progress=lambda kind, text: self.progress(key, kind, text),
                    )
                    record.update(result=clip(summary, TEXT_LIMIT), truncated=len(summary) > TEXT_LIMIT)
                    question = question_in(summary)
                    row.update(
                        status="needs_input" if question else "completed", result=clip(summary)
                    )
                else:
                    if ctx.user_id and ctx.channel_ref and not await self.store.dm.identity_valid(ctx):
                        raise PublicError("approvals.bindingChanged")
                    delegation.require_cli(ctx)
                    question = await self.run_cli(row, config, workspace, prompt, resume)
                if row["status"] == "needs_input" and question:
                    row["question"] = question[:2000]
                # Raw stderr reaches the result only when a CLI run fails (run_cli).
        except asyncio.CancelledError:
            row["status"] = "cancelled"
            log.log(Text("subagent.log.cancelled", id=config.id), key[:8])
            raise
        except Exception as exc:
            row.update(status="failed", error=describe_error(exc))
            if isinstance(exc, PublicError):
                row["result"] = describe_error(exc)
            log.error(Text("subagent.log.failed", id=config.id, name=describe_error(exc)), key[:8])
        finally:
            status = row["status"]
            if status in {"completed", "failed", "needs_input"} and "error" not in row:
                label = {"completed": t("subagent.status.completed"), "failed": t("subagent.status.failed"), "needs_input": t("subagent.status.needs_input")}[status]
                exit_detail = t("subagent.exitCode", exit_code=row['exit_code']) if "exit_code" in row else ""
                (log.log if status == "completed" else log.warning)(
                    t(
                        "common.labeled",
                        label=f"{config.id} {label}{exit_detail}",
                        value=brief(row.get("result", ""), 100),
                    ),
                    key[:8],
                )
            # Cancellation may stop execution, but must not interrupt the final commit.
            self.finishing.add(key)
            try:
                snapshot = {**round_snapshot(row), **record, "prompt": prompt}
                snapshot["elapsed_ms"] = round((time.monotonic() - started) * 1000)
                await self.store.finish_subagent(row, snapshot)
            finally:
                self.finishing.discard(key)
                self.last_progress.pop(key, None)
                self.live.pop(key, None)
            if self.tasks.get(key) is asyncio.current_task():
                self.tasks.pop(key, None)
            direct = row.get("mode") == "direct"
            linked = not direct and self.goals and await self.goals.subagent_result(ctx.session, row)
            # Owner-requested work: PE delivers it as a high-priority turn instead of Main polling.
            waiting = status == "needs_input"
            if not direct and not linked:
                await self.emit(
                    ExternalEvent(
                        source="subagent",
                        kind="subagent.needs_input" if waiting else "subagent.completed",
                        # One event per round: a resumed run reports again under a new key.
                        dedup_key=f"{key}:{row.get('round', 0)}",
                        title=t("subagent.event.title", id=config.id, value=t("subagent.status.needs_input") if waiting else status),
                        urgency="normal" if status == "cancelled" else "high",
                        payload={
                            "run_id": key,
                            "instance": config.id,
                            "status": status,
                            "session": ctx.session,
                            "task": row.get("task", prompt)[:2000],
                            **({"reply": prompt[:2000]} if resume else {}),
                            "result": row.get("result", "")[-4000:],
                            **({"question": row["question"]} if waiting else {}),
                            **({"error": row["error"]} if row.get("error") else {}),
                        },
                    )
                )

    async def run_cli(self, row, config, workspace, prompt, resume):
        if config.kind == "generic":
            stdin = prompt
        else:
            # Resumed runs already saw the plugin notes in their native session.
            stdin = prompt + ("" if resume else self.notes()) + prompt_text("SUBAGENT_UNATTENDED", marker=NEEDS_INPUT)
        if config.kind == "antigravity":
            stdin = json.dumps({"event": "user", "message": {"content": stdin}}) + "\n"
        parser = OutputParser(config.kind)
        if config.kind in STREAMED and row.get("id") in self.live:
            parser.progress = lambda kind, text: self.progress(row["id"], kind, text)
        limit = OUTPUT_LIMITS.get(config.kind, OUTPUT_LIMIT)
        result = await run_process(
            command_for(config, workspace, resume),
            workspace,
            stdin,
            timeout=None,
            env=self.child_env(config),
            limit=limit,
            on_line=parser.feed if config.kind in STREAMED else None,
        )
        parsed = parser.finish(result["stdout"])
        notice = ""
        if result["truncated"]:
            notice = (
                prompt_text("SUBAGENT_TRUNCATED", limit=limit)
            )
            if not parser.complete:
                # A raw prefix of events is not a result, and exit code 0 proves nothing.
                parsed.update(error=True, result=t("subagent.outputTooLong"))
        failed = result["exit_code"] != 0 or parsed["error"]
        summary = parsed["result"]
        question = (
            None if config.kind == "generic" else parsed.get("question") or question_in(summary)
        )
        if parsed["denied"]:
            denied = join_list(dict.fromkeys(parsed["denied"]))
            summary += prompt_text("SUBAGENT_DENIED", denied=denied)
            # A denial the agent could not work around means it is stuck, not done.
            question = question or prompt_text("SUBAGENT_DENIED_SUMMARY", denied=denied)
        stderr = result["stderr"].strip()
        if failed and stderr:
            # Only on failure: the root cause is often only on stderr; success stays quiet.
            summary += prompt_text("SUBAGENT_STDERR_TAIL", stderr=stderr[-STDERR_TAIL:])
        if "id" in row and row["id"] in self.live:
            # The owner timeline retains more than the bounded summary sent to Main.
            self.live[row["id"]].update(
                stderr=stderr[-STDERR_TAIL:], denied=parsed["denied"],
                result=clip(summary, TEXT_LIMIT - len(notice)) + notice,
                truncated=result["truncated"] or parser.text_clipped or len(summary) + len(notice) > TEXT_LIMIT,
            )
        row.update(
            status="needs_input"
            if question
            and parsed["native"]
            and (not failed or parsed["denied"] or parsed.get("question"))
            else "failed"
            if failed
            else "completed",
            # After question_in, and clipped so that the notice cannot be cut off.
            result=clip(summary, RESULT_LIMIT - len(notice)) + notice,
            native_session_id=parsed["native"] or row.get("native_session_id"),
            exit_code=1 if parsed["error"] and not result["exit_code"] else result["exit_code"],
            truncated=result["truncated"],
        )
        return question

    async def cancel(self, key: str) -> None:
        task = self.tasks.get(key)
        if task:
            # A just-scheduled run must enter its finally block to persist cancellation.
            await asyncio.sleep(0)
            if self.tasks.get(key) is task and key not in self.finishing and not task.cancelling():
                task.cancel()
            await asyncio.gather(asyncio.shield(task), return_exceptions=True)

    async def close(self) -> None:
        await asyncio.gather(*(self.cancel(key) for key in list(self.tasks)))
