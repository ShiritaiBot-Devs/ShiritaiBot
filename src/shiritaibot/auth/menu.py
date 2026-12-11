from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from shiritaibot.auth.guards import SENSITIVE_FILE as SENSITIVE_FILE
from shiritaibot.auth.guards import command_touches_sensitive
from shiritaibot.auth.shell_safety import is_unparsed_guard
from shiritaibot.core import ActionAssessment, Context, PublicError, Tool, canonical, uid
from shiritaibot.core.logs import brief
from shiritaibot.i18n import t
from shiritaibot.prompts import prompt as prompt_text

if TYPE_CHECKING:
    from shiritaibot.auth import Permissions

WINDOW = 2.0
REASON_BUDGET = 2.0
QUICK_SECONDS = 300
GOAL_LEASE_SECONDS = 900
PAGE_SIZE = 5
RISK_LABELS = {level: f"approvals.risk.{level}" for level in ("safe", "normal", "sensitive", "dangerous")}
RISK_ORDER = {"dangerous": 0, "sensitive": 1, "normal": 2, "safe": 3}
SHORT_CMD_LIMIT = 140


def deterministic_summary(tool: Tool, args: dict) -> str:
    """为常见结构化工具生成 0-token 确定性一行摘要；长脚本或未知工具返回空串以便按需走 light 模型。"""
    name = tool.name
    if name == "shell":
        cmd = str(args.get("command", "")).strip()
        if cmd and "\n" not in cmd and "\r" not in cmd and len(cmd) <= SHORT_CMD_LIMIT:
            return t("approvals.menu.summary.shell", command=brief(cmd, 120))
        return ""
    if name in {"file_read", "feishu_file_send", "qq_file_send", "qq_file_download"}:
        path = str(
            args.get("path") or args.get("ref") or args.get("file") or args.get("file_id") or ""
        ).strip()
        if path:
            return t("approvals.menu.summary.file", path=brief(path, 120))
        return ""
    if name.startswith("routine_"):
        detail = str(args.get("title") or args.get("id") or "").strip()
        if detail:
            return t("approvals.menu.summary.routine", detail=brief(detail, 100))
        return ""
    if name.startswith("watch_"):
        raw_probe = args.get("probe")
        probe: dict = raw_probe if isinstance(raw_probe, dict) else {}
        if not probe:
            raw_changes = args.get("changes")
            if isinstance(raw_changes, dict):
                nested = raw_changes.get("probe")
                if isinstance(nested, dict):
                    probe = nested
        probe_type = str(probe.get("type") or "").strip()
        raw_params = probe.get("params")
        params: dict = raw_params if isinstance(raw_params, dict) else {}
        if probe_type == "command":
            cmd = str(params.get("command") or "").strip()
            if not cmd or "\n" in cmd or "\r" in cmd or len(cmd) > SHORT_CMD_LIMIT:
                return ""
            return t("approvals.menu.summary.watch", probe=probe_type, detail=brief(cmd, 100))
        detail = str(
            args.get("title")
            or params.get("url")
            or params.get("path")
            or params.get("tool_name")
            or args.get("id")
            or ""
        ).strip()
        if detail:
            if probe_type:
                return t(
                    "approvals.menu.summary.watch",
                    probe=probe_type,
                    detail=brief(detail, 100),
                )
            return t("approvals.menu.summary.watchItem", detail=brief(detail, 100))
        return ""
    if name.startswith("github_"):
        action = str(args.get("action") or name.removeprefix("github_")).strip()
        repo = str(args.get("repo") or args.get("owner") or "").strip()
        if repo:
            suffix = (
                f" #{args['number']}"
                if args.get("number")
                else f" {args['branch']}"
                if args.get("branch")
                else f" {args['tag']}"
                if args.get("tag")
                else ""
            )
            return t("approvals.menu.summary.github", action=action, repo=repo + suffix)
        return ""
    if name.startswith("subagent_"):
        target = str(args.get("instance") or args.get("role") or args.get("id") or "native").strip()
        detail = str(args.get("prompt") or args.get("message") or "").strip()
        if detail:
            if "\n" not in detail and "\r" not in detail and len(detail) <= SHORT_CMD_LIMIT:
                return t(
                    "approvals.menu.summary.subagent",
                    target=brief(target, 40),
                    detail=brief(detail, 100),
                )
            return ""
        if args.get("id"):
            return t("approvals.menu.summary.subagentTarget", target=brief(target, 40))
        return ""
    if name.startswith("qq_"):
        target = str(
            args.get("group_id")
            or args.get("user_id")
            or args.get("id")
            or args.get("message_id")
            or args.get("request")
            or args.get("notice_id")
            or args.get("target")
            or name.removeprefix("qq_")
        ).strip()
        return t("approvals.menu.summary.qq", target=brief(target, 80))
    return ""


@dataclass
class Request:
    key: str
    ctx: Context
    tool: Tool
    args: dict
    reason: str = ""
    reason_task: asyncio.Task | None = None
    assessment: ActionAssessment | None = None
    title: str = ""
    boundary: str = "system"


@dataclass
class Batch:
    id: str
    requests: list[Request]
    stage: str = "list"
    settled: set[str] = field(default_factory=set)
    shown: tuple[str | tuple[str, int], ...] = ()


class ApprovalMenu:
    """Routes approvals to separate numbered menus for each owner chat."""

    def __init__(self, permissions: Permissions):
        self.permissions = permissions
        self.chats: dict[str, _ChatMenu] = {}

    async def submit(
        self,
        ctx: Context,
        tool: Tool,
        args: dict,
        key: str,
        *,
        assessment: ActionAssessment | None = None,
        target: str | None = None,
        title: str = "",
        boundary: str = "system",
    ) -> None:
        if target is None:
            target = self.permissions.approval_target(ctx)
        if target:
            chat = self.chats.get(target)
            if chat is None:
                chat = self.chats[target] = _ChatMenu(self.permissions, target, workspace=boundary == "workspace")
            chat.submit(ctx, tool, args, key, assessment=assessment, title=title, boundary=boundary)

    def settled(self, key: str) -> None:
        for chat in self.chats.values():
            chat.settled(key)

    def accepts(self, session: str, text: str) -> bool:
        chat = self.chats.get(session)
        return chat is not None and chat.accepts(text)

    def batch_active(self, session: str, batch_id: str) -> bool:
        chat = self.chats.get(session)
        return bool(
            chat and chat._current() and chat.batch and chat.batch.id == batch_id
            and len(chat.batch.settled) < len(chat.batch.requests)
        )

    async def reply(
        self, session: str, text: str, *, approver: Context | None = None
    ) -> bool:
        chat = self.chats.get(session)
        caps = self.permissions.caps(session)
        if chat is not None and chat.workspace and (approver is None or approver.channel != session):
            return False
        if chat is None or (
            not chat.workspace and caps.require_verified_approver
            and (
                approver is None
                or approver.channel != session
                or not self.permissions.can_review(session, approver)
            )
        ):
            return False
        return await chat.reply(text, approver)

    async def reconfigured(self) -> None:
        stale = [target for target, chat in self.chats.items() if not chat._current()]
        await self._close(stale)

    async def close(self) -> None:
        await self._close(list(self.chats))

    async def _close(self, targets: list[str]) -> None:
        chats = [self.chats.pop(target) for target in targets]
        for chat in chats:
            chat.closed = True
        await asyncio.gather(*(chat.close() for chat in chats))


class _ChatMenu:

    def __init__(self, permissions: Permissions, target: str, *, workspace: bool = False):
        self.permissions = permissions
        self.target = target
        self.workspace = workspace
        self.closed = False
        self.batch: Batch | None = None
        self.queue: list[Request] = []
        self.window: list[Request] = []
        self.tasks: set[asyncio.Task] = set()
        self.window_task: asyncio.Task | None = None
        self.refresh_lock = asyncio.Lock()

    def _spawn(self, coro) -> asyncio.Task:
        task = asyncio.create_task(coro)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return task

    async def _send(self, text: str, *, prompt: bool = False) -> None:
        if self._current() and self.permissions.notify:
            batch_id = (
                self.batch.id
                if prompt and self.batch and self.permissions.caps(self.target).bind_batch_id
                else ""
            )
            if self.workspace:
                await self.permissions.notify(text, session=self.target, batch_id=batch_id, user_delivery=True)
            else:
                await self.permissions.notify(text, session=self.target, batch_id=batch_id)

    def submit(
        self,
        ctx: Context,
        tool: Tool,
        args: dict,
        key: str,
        *,
        assessment: ActionAssessment | None = None,
        title: str = "",
        boundary: str = "system",
    ) -> None:
        # 优先采用工具 assess() 产出的 0-token 摘要，未提供时再回落到通用规则摘要。
        summary = (
            assessment.summary if assessment and assessment.summary else ""
        ) or deterministic_summary(tool, args)
        reason = t("approvals.menu.todo", summary=summary) if summary else ""
        req = Request(key=key, ctx=ctx, tool=tool, args=args, reason=reason, assessment=assessment, title=title, boundary=boundary)
        if self.batch is not None:
            self.queue.append(req)
            return
        self.window.append(req)
        if self.window_task is None:
            self.window_task = self._spawn(self._wait_window())

    def settled(self, key: str) -> None:
        if self.batch and any(req.key == key for req in self.batch.requests):
            self.batch.settled.add(key)
            self._spawn(self._refresh())

    def _parse_reply(self, text: str) -> tuple[int, str] | None:
        match = re.fullmatch(
            r"([1-9]\d?)(?:(?:\s+|[:：,，]\s*)(.+))?", text.strip(), re.S
        )  # i18n: ok
        if not match:
            return None
        return int(match.group(1)), (match.group(2) or "").strip()

    def _groups(self, requests: list[Request]) -> list[tuple[str, str, list[Request]]]:
        buckets: dict[tuple[str, str], list[Request]] = {}
        for req in requests:
            buckets.setdefault((req.tool.risk, req.tool.name), []).append(req)
        return [
            (risk, name, buckets[(risk, name)])
            for risk, name in sorted(
                buckets, key=lambda item: (RISK_ORDER.get(item[0], 9), item[1])
            )
        ]

    def _is_deny_option(self, number: int) -> bool:
        if self.batch is None:
            return False
        if self.batch.stage in {"single", "list"}:
            return number == 2
        if self.batch.stage == "detail":
            groups = self._groups(
                [req for req in self.batch.requests if req.key not in self.batch.settled]
            )
            return 2 <= number <= 2 * len(groups) and number % 2 == 0
        return False

    def _valid(self, number: int | None, feedback: str = "") -> bool:
        if number is None or self.batch is None:
            return False
        if feedback and not self._is_deny_option(number):
            return False
        if self.batch.stage == "single":
            requests = [req for req in self.batch.requests if req.key not in self.batch.settled]
            limit = 4 if requests and self._can_grant(requests[0]) else 2
            return 1 <= number <= limit
        if self.batch.stage == "detail":
            groups = self._groups(
                [req for req in self.batch.requests if req.key not in self.batch.settled]
            )
            return 1 <= number <= 2 * len(groups) + 1
        return 1 <= number <= 3

    def _current(self) -> bool:
        return not self.closed and (self.workspace or self.permissions.approval_target_current(self.target))

    def accepts(self, text: str) -> bool:
        parsed = self._parse_reply(text)
        return bool(
            parsed is not None
            and self.batch
            and self.batch.shown
            and self._current()
            and self._valid(parsed[0], parsed[1])
        )

    async def reply(self, text: str, approver: Context | None) -> bool:
        parsed = self._parse_reply(text)
        batch = self.batch
        if parsed is None or batch is None or not batch.shown:
            return False
        number, feedback = parsed
        async with self.refresh_lock:
            if self.batch is not batch or not self._current() or not self._valid(number, feedback):
                return False
            remaining = await self._sync()
            if not self._current():
                return False
            if not remaining:
                await self._finish()
                return True
            if batch.stage == "single":
                if batch.shown != (remaining[0].key,):
                    await self._show_single(remaining)
                    return True
                return await self._reply_single(remaining[0], number, approver, feedback=feedback)
            if batch.stage == "list":
                if number in {1, 2}:
                    await self._settle_all(remaining, number == 1, approver, feedback=feedback)
                    return True
                return await self._open_detail(batch, remaining)
            # 过期条目会让分组重新编号；旧编号不能落到没展示过的分组上。
            if batch.shown != self._signature(self._groups(remaining)):
                await self._show_detail(remaining)
                return True
            return await self._reply_detail(batch, remaining, number, approver, feedback=feedback)

    async def _reply_single(
        self, req: Request, number: int, approver: Context | None, *, feedback: str = ""
    ) -> bool:
        if number in {3, 4} and not self._can_grant(req):
            return False
        prefix, label = self._rule_grant_target(req)
        if number == 4:
            try:
                text = await self.permissions.grant_permanent(
                    req.ctx.session,
                    req.tool.name,
                    req.tool.risk,
                    req.reason,
                    menu_target=self.target,
                    action_prefix=prefix,
                    label=label,
                )
            except PublicError:
                return False
            await self._send(text)
            await self._refresh_locked()
            return True
        if number == 3:
            is_goal = bool(prefix and req.ctx.goal_id)
            scope_kind = "goal" if is_goal else "session"
            scope_id = req.ctx.goal_id if is_goal else req.ctx.session
            ttl = GOAL_LEASE_SECONDS if is_goal else QUICK_SECONDS
            try:
                await self.permissions.grant_quick(
                    req.ctx.session,
                    req.tool.name,
                    menu_target=self.target,
                    action_prefix=prefix,
                    scope_kind=scope_kind,
                    scope_id=scope_id,
                    ttl=ttl,
                    label=label,
                )
            except PublicError:
                return False
            if is_goal:
                msg = t("approvals.menu.quickRuleGoalGranted", label=label)
            elif prefix:
                msg = t("approvals.menu.quickRuleGranted", label=label)
            else:
                msg = t("approvals.menu.quickGranted", name=req.tool.name)
            await self._send(msg)
            await self._refresh_locked()
            return True
        if number not in {1, 2}:
            return False
        if await self._resolve(req, number == 1, approver, feedback=feedback if number == 2 else ""):
            verb = t("approvals.menu.verb.allow") if number == 1 else t("approvals.menu.verb.deny")
            await self._send(t("approvals.menu.settled", verb=verb, name=req.tool.name, key=req.key))
        await self._refresh_locked()
        return True

    async def _settle_all(
        self, requests: list[Request], allow: bool, approver: Context | None, *, feedback: str = ""
    ) -> None:
        count = 0
        note = "" if allow else feedback
        for req in requests:
            count += await self._resolve(req, allow, approver, feedback=note)
        verb = t("approvals.menu.verb.allow") if allow else t("approvals.menu.verb.deny")
        if count:
            await self._send(t("approvals.menu.settledAll", verb=verb, count=count))
        await self._finish()

    async def _open_detail(self, batch: Batch, requests: list[Request]) -> bool:
        groups = self._groups(requests)
        if not groups:
            return False
        await self._send(t("approvals.menu.detailOpened"))
        if len(groups) == 1:
            batch.stage = "single"
            await self._show_single(requests)
        else:
            await self._show_detail(requests)
        return True

    async def _reply_detail(
        self,
        batch: Batch,
        remaining: list[Request],
        number: int,
        approver: Context | None,
        *,
        feedback: str = "",
    ) -> bool:
        groups = self._groups(remaining)
        if number == 2 * len(groups) + 1:
            batch.stage = "single"
            await self._show_single(remaining)
            return True
        index = (number - 1) // 2
        if index >= len(groups):
            return False
        _, name, group = groups[index]
        allow = number % 2 == 1
        note = "" if allow else feedback
        count = 0
        for req in group:
            count += await self._resolve(req, allow, approver, feedback=note)
        verb = t("approvals.menu.verb.allow") if allow else t("approvals.menu.verb.deny")
        if count:
            await self._send(t("approvals.menu.settledGroup", name=name, verb=verb, count=count))
        await self._refresh_locked()
        return True

    async def _show_detail(self, requests: list[Request]) -> None:
        groups = self._groups(requests)
        batch = self.batch
        if not groups or batch is None:
            return
        batch.stage = "detail"
        batch.shown = self._signature(groups)
        await self._send(self._detail_text(groups), prompt=True)

    def _signature(
        self, groups: list[tuple[str, str, list[Request]]]
    ) -> tuple[tuple[str, int], ...]:
        return tuple((name, len(group)) for _, name, group in groups)

    async def close(self) -> None:
        for task in list(self.tasks):
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        self.tasks.clear()
        async with self.refresh_lock:
            self.batch = None
            self.queue.clear()
            self.window.clear()

    async def _wait_window(self) -> None:
        try:
            await asyncio.sleep(WINDOW)
        finally:
            self.window_task = None
        entries, self.window = self.window, []
        live = [req for req in entries if await self._is_pending(req)]
        if not live:
            return
        async with self.refresh_lock:
            if not self._current():
                return
            if self.batch is None:
                self.queue.extend(live)
                await self._finish()
            else:
                self.queue.extend(live)

    async def _open(self, requests: list[Request]) -> None:
        batch = Batch(uid()[:10], [])
        async with self.permissions.resolve_lock:
            for req in requests:
                row = await self.permissions.store.get("approval", req.key)
                if self._current() and self.permissions.is_waiting(row):
                    row["batch"] = batch.id
                    await self.permissions.store.put("approval", req.key, row, req.ctx.session)
                    batch.requests.append(req)
            if not batch.requests:
                return
            self.batch = batch
        requests = await self._sync()
        if not requests:
            self.batch = None
            return
        if len(requests) == 1:
            batch.stage = "single"
            await self._show_single(requests)
        else:
            batch.stage = "list"
            batch.shown = tuple(req.key for req in requests)
            await self._send(self._list_text(requests), prompt=True)

    async def _show_single(self, requests: list[Request]) -> None:
        req = requests[0]
        await self._await_reason(req)
        if self.batch is None or req.key in self.batch.settled:
            return
        self.batch.shown = (req.key,)
        await self._send(self._single_text(req), prompt=True)

    async def _await_reason(self, req: Request) -> None:
        if req.reason:
            return
        if req.reason_task is None:
            # 仅在进入单条详情且无确定性摘要时，才按需调用 light 模型生成说明。
            req.reason_task = self._spawn(self._describe(req))
        try:
            await asyncio.wait_for(asyncio.shield(req.reason_task), REASON_BUDGET)
        except TimeoutError:
            pass

    async def _is_pending(self, req: Request) -> bool:
        row = await self.permissions.store.get("approval", req.key)
        return self.permissions.is_waiting(row)

    async def _sync(self) -> list[Request]:
        if self.batch is None:
            return []
        for req in self.batch.requests:
            if req.key in self.batch.settled:
                continue
            if not await self._is_pending(req):
                self.batch.settled.add(req.key)
        return [req for req in self.batch.requests if req.key not in self.batch.settled]

    async def _refresh(self) -> None:
        async with self.refresh_lock:
            await self._refresh_locked()

    async def _refresh_locked(self) -> None:
        remaining = await self._sync()
        if self.batch is None:
            return
        if not remaining:
            await self._finish()
        elif self.batch.stage == "single":
            if self.batch.shown != (remaining[0].key,):
                await self._show_single(remaining)
        elif self.batch.stage == "detail":
            if self.batch.shown != self._signature(self._groups(remaining)):
                await self._show_detail(remaining)

    async def _finish(self) -> None:
        self.batch = None
        while self.queue and self._current():
            live = []
            while self.queue and len(live) < PAGE_SIZE:
                req = self.queue.pop(0)
                if await self._is_pending(req):
                    live.append(req)
            if live:
                await self._open(live)
                if self.batch:
                    return

    async def _resolve(
        self, req: Request, allow: bool, approver: Context | None, *, feedback: str = ""
    ) -> bool:
        if not self._current():
            return False
        try:
            await self.permissions.resolve(
                req.key, allow, approver=approver, menu_target=self.target, feedback=feedback
            )
        except PublicError:
            return False
        if self.batch:
            self.batch.settled.add(req.key)
        return True

    async def _describe(self, req: Request) -> None:
        req.reason = await self._reason(req)

    async def _reason(self, req: Request) -> str:
        llm = self.permissions.llm
        if llm is None:
            return self._fallback(req)
        try:
            history = await self.permissions.store.history(
                req.ctx.session, limit=6, include_commands=False, memory_profile=req.ctx.memory_profile
            )
            request = canonical(
                {
                    "tool": req.tool.name,
                    "description": t(req.tool.description),
                    "risk": req.tool.risk,
                    "arguments": req.args,
                    "conversation": [
                        {
                            "role": message["role"],
                            "content": brief(
                                str(
                                    message.get("_original_content")
                                    or message.get("content")
                                    or ""
                                ),
                                800,
                            ),
                        }
                        for message in history
                    ],
                }
            )
            async with asyncio.timeout(REASON_BUDGET):
                reply = await llm.complete(
                    "light",
                    prompt_text("APPROVAL_REASON"),
                    [{"role": "user", "content": request}],
                    [],
                    settings=self.permissions.config.value,
                )
            lines = [line.strip() for line in reply.text.splitlines() if line.strip()]
            # The first line starts with "To do" in the active language.
            if lines and lines[0].startswith(("要做", "To do")):  # i18n: ok
                return "\n".join(lines[:2])
        except Exception:
            pass
        return self._fallback(req)

    def _fallback(self, req: Request) -> str:
        return (
            t("approvals.menu.fallback", name=req.tool.name, brief=brief(canonical(req.args), 160))
        )

    def _can_grant(self, req: Request) -> bool:
        if (
            req.boundary == "workspace"
            or req.ctx.background
            or req.ctx.require_manual_approval
            or not self.permissions.caps(req.ctx.channel).can_grant_permanent
        ):
            return False
        if req.assessment and req.assessment.sensitive_guard:
            return False
        if (
            req.assessment
            and req.assessment.destructive_guard
            and self.permissions.tool_policy(req.ctx).guards_destructive()
        ):
            return False
        return not (
            req.tool.name == "shell"
            and command_touches_sensitive(str(req.args.get("command", "")))
        )

    def _rule_grant_target(self, req: Request) -> tuple[str, str]:
        """当调用具备安全规则授权资格时，返回 (action_prefix, 展示名称)。"""
        return self.permissions.rule_grant_target(req.tool.name, req.assessment)

    def _source(self, req: Request) -> str:
        return t("commands.dm.source", name=brief(req.ctx.actor_name or req.ctx.actor, 80),
                 channel=req.ctx.channel, title=req.title or t("commands.dm.untitled"))

    def _single_text(self, req: Request) -> str:
        lines = [
            *([self._source(req)] if req.ctx.user_id and not req.ctx.owner else []),
            t("approvals.menu.needsConfirm", name=req.tool.name),
            *(req.reason or self._fallback(req)).splitlines(),
            t("approvals.menu.args", brief=brief(canonical(req.args), 300)),
            t("approvals.menu.replyNumber"),
            t("approvals.menu.option.allow"),
            t("approvals.menu.option.deny"),
        ]
        if self._can_grant(req):
            prefix, label = self._rule_grant_target(req)
            warning = t("approvals.menu.option.dangerous") if req.tool.risk in {"sensitive", "dangerous"} else ""
            if prefix:
                opt_quick = (
                    t("approvals.menu.option.quickRuleGoal", label=label)
                    if req.ctx.goal_id
                    else t("approvals.menu.option.quickRule", label=label)
                )
                lines.append(opt_quick)
                lines.append(t("approvals.menu.option.alwaysRule", label=label, warning=warning))
            else:
                lines.append(t("approvals.menu.option.quick", name=req.tool.name))
                lines.append(t("approvals.menu.option.always", name=req.tool.name, warning=warning))
        elif req.ctx.require_manual_approval:
            lines.append(t("approvals.menu.option.perCall"))
        elif self.permissions.caps(req.ctx.channel).can_grant_permanent:
            if (
                req.assessment
                and req.assessment.destructive_guard
                and self.permissions.tool_policy(req.ctx).guards_destructive()
                and not req.assessment.sensitive_guard
            ):
                # 解析失败只是无法归类，未必真的破坏性，提示措辞分开
                if is_unparsed_guard(req.assessment.destructive_guard):
                    lines.append(t("approvals.menu.option.limitedUnparsed"))
                else:
                    lines.append(t("approvals.menu.option.limitedDestructive"))
            else:
                lines.append(t("approvals.menu.option.limited"))
        return "\n".join(lines)

    def _list_text(self, requests: list[Request]) -> str:
        ordered = sorted(
            requests,
            key=lambda req: (RISK_ORDER.get(req.tool.risk, 9), req.tool.name, req.key),
        )
        lines = [t("approvals.menu.batch.title", count=len(ordered))]
        for index, req in enumerate(ordered, 1):
            if req.reason:
                summary = req.reason.splitlines()[0]
                summary = summary.removeprefix("要做：").removeprefix("To do:").strip()  # i18n: ok
            else:
                summary = brief(req.args, 48) or "{}"
            lines.append(
                f"{index}. "
                + t(
                    "common.withDetail",
                    label=req.tool.name,
                    detail=t(RISK_LABELS.get(req.tool.risk, req.tool.risk)),
                )
                + f" — {brief(summary, 48)}"
                + (f" · {self._source(req)}" if req.ctx.user_id and not req.ctx.owner else "")
            )
        lines += [t("approvals.menu.replyNumber"), t("approvals.menu.batch.allowAll"), t("approvals.menu.batch.denyAll"), t("approvals.menu.batch.details")]
        return "\n".join(lines)

    def _detail_text(self, groups: list[tuple[str, str, list[Request]]]) -> str:
        lines = [t("approvals.menu.detail.title")]
        for risk, name, group in groups:
            lines.append(t("approvals.menu.detail.group", risk=t(RISK_LABELS.get(risk, risk)), name=name, count=len(group)))
        lines.append(t("approvals.menu.replyNumber"))
        for index, (_, name, _) in enumerate(groups):
            lines.append(t("approvals.menu.detail.allowGroup", value=2 * index + 1, name=name))
            lines.append(t("approvals.menu.detail.denyGroup", value=2 * index + 2, name=name))
        lines.append(t("approvals.menu.detail.oneByOne", value=2 * len(groups) + 1))
        return "\n".join(lines)
