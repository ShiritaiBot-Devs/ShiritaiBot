from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

from shiritaibot.agent.context import summarize_text
from shiritaibot.core import Context, PublicError
from shiritaibot.core.logs import describe_session, get_logger
from shiritaibot.core.text import clip_image_text
from shiritaibot.prompts import prompt

log = get_logger("agent.context.log.source")


@dataclass(frozen=True)
class GroupContextBlock:
    rendered: str = ""
    compact_text: str = ""
    cursor_seq: int = 0
    epoch_seq: int = 0


def timestamp(row, zone):
    return datetime.fromtimestamp(row["created"], zone).strftime("%m-%d %H:%M")


def message_line(row, zone, cap):
    text = clip_image_text(row["text"], cap)
    return f"[{timestamp(row, zone)}] {row['name']}({row['sender']}): {text}"


async def build_group_context(store, llm, ctx: Context, cfg, *, can_query: bool, snapshot=False):
    if not ctx.group or ctx.background or not cfg.group_context_enabled(ctx.session):
        return GroupContextBlock()
    settings = cfg.group_context
    profile = ctx.memory_profile
    key = store.memory_context_key(ctx.session, profile)
    epoch_seq = after = 0
    inputs = set(ctx.group_input_seqs)
    through = max(inputs, default=0) if not snapshot else 0
    if not snapshot:
        epoch = await store.get("session_epoch", key)
        epoch_seq = epoch["seq"] if epoch else 0
        cursor = await store.get("group_context_cursor", key)
        if cursor and cursor.get("epoch_seq") == epoch_seq:
            after = cursor.get("seq", 0)
    if after:
        rows = await store.group_messages_since(
            ctx.session, after, through_seq=through, memory_profile=profile,
        )
    else:
        rows = await store.group_messages(
            ctx.session, settings.inject_messages + max(1, len(inputs)),
            before_seq=through + 1 if through else 0, memory_profile=profile,
        )
    cursor_seq = rows[-1]["seq"] if rows and not snapshot else 0
    if not ctx.interject:
        if inputs:
            rows = [row for row in rows if row["seq"] not in inputs]
        else:
            # Programmatic callers may have no adapter sequence.
            for i in reversed(range(len(rows))):
                if rows[i]["sender"] == ctx.actor and rows[i]["triggered"]:
                    rows.pop(i)
                    break
    if not snapshot and any(row["message_id"].startswith("outbox:self:") for row in rows):
        last = await store.last_assistant_text(ctx.session, epoch_seq, profile)
        if last:
            for i, row in enumerate(rows):
                if row["message_id"].startswith("outbox:self:") and row["text"].strip() == last.strip():
                    rows.pop(i)
                    break

    zone = ZoneInfo(cfg.proactive.timezone)
    cap = min(500, settings.inject_chars // 2)
    lines = []
    used = 0
    for row in reversed(rows):
        if len(lines) == settings.inject_messages:
            break
        line = message_line(row, zone, cap)
        if used + len(line) > settings.inject_chars:
            break
        lines.append(line)
        used += len(line) + 1
    lines.reverse()

    summary_block = ""
    if after and settings.summarize_gap and len(rows) > len(lines):
        older = rows[:len(rows) - len(lines)]
        material = "\n".join(message_line(row, zone, 500) for row in older)
        try:
            summary = await summarize_text(
                llm, cfg, prompt("GROUP_GAP_SUMMARY", assistant_name=cfg.assistant_name),
                material, settings.summary_max_tokens,
            )
        except PublicError:
            log.warning("agent.context.log.groupSummaryFailed", describe_session(ctx.session))
        else:
            span = f"{timestamp(older[0], zone)} ~ {timestamp(older[-1], zone)}"
            summary_block = (
                f'<group_summary range="{span}" count="{len(older)}">\n'
                + prompt("GROUP_SUMMARY_HEAD") + summary + "\n</group_summary>\n"
            )
    rendered = compact = summary_block
    if lines or (can_query and not summary_block):
        body = prompt("GROUP_CONTEXT_HEAD") + ("\n".join(lines) or prompt("GROUP_CONTEXT_EMPTY"))
        hint = prompt("GROUP_CONTEXT_QUERY_HINT") if can_query else ""
        rendered += body + hint + "\n</group_context>\n"
        if lines:
            compact += body + "\n</group_context>\n"
    return GroupContextBlock(rendered, compact.rstrip(), cursor_seq, epoch_seq)
