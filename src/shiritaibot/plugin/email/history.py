"""Read locally retained email.received batches, one result per message."""

from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from shiritaibot.api import Context, PublicError, brief, schema
from shiritaibot.auth.access import account_default
from shiritaibot.core import ActionAssessment, canonical, now
from shiritaibot.core.errors import redact
from shiritaibot.i18n import t

DEFAULT_LIMIT = 20
MAX_LIMIT = 50
HISTORY_SCHEMA = schema(
    {
        "period": {
            "type": "string",
            "enum": ["today", "yesterday"],
            "description": "emailPlugin.param.period",
        },
        "since": {"type": "string", "maxLength": 40, "description": "emailPlugin.param.since"},
        "until": {"type": "string", "maxLength": 40, "description": "emailPlugin.param.until"},
        "sender": {"type": "string", "maxLength": 320, "description": "emailPlugin.param.sender"},
        "keyword": {"type": "string", "maxLength": 200, "description": "emailPlugin.param.keyword"},
        "read": {"type": "boolean", "description": "emailPlugin.param.read"},
        "limit": {
            "type": "integer",
            "minimum": 1,
            "maximum": MAX_LIMIT,
            "default": DEFAULT_LIMIT,
            "description": "emailPlugin.param.limit",
        },
        "offset": {
            "type": "integer",
            "minimum": 0,
            "maximum": 2147483647,
            "description": "emailPlugin.param.offset",
        },
    }
)


def time_range(args: dict, zone: ZoneInfo) -> tuple[datetime | None, datetime | None]:
    def parse(key: str) -> datetime | None:
        if key not in args:
            return None
        stamp = datetime.fromisoformat(args[key])
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=zone)
        return stamp.astimezone(UTC)

    if period := args.get("period"):
        if "since" in args or "until" in args:
            raise PublicError("emailPlugin.invalidRange")
        day = now().astimezone(zone).date()
        if period == "yesterday":
            day -= timedelta(days=1)
        start = datetime.combine(day, time.min, zone)
        return start, start + timedelta(days=1)
    try:
        since, until = parse("since"), parse("until")
    except (ValueError, OverflowError):
        raise PublicError("emailPlugin.invalidRange") from None
    if since and until and since >= until:
        raise PublicError("emailPlugin.invalidRange")
    return since, until


async def query_history(store, args: dict, zone: ZoneInfo, budget: int) -> dict:
    since, until = time_range(args, zone)
    conditions = []
    values = []
    if since:
        conditions.append("stamp >= julianday(?)")
        values.append(since.isoformat())
    if until:
        conditions.append("stamp < julianday(?)")
        values.append(until.isoformat())
    if sender := args.get("sender", "").strip():
        conditions.append("instr(casefold(sender), ?)")
        values.append(sender.casefold())
    if keyword := args.get("keyword", "").strip().casefold():
        conditions.append("(instr(casefold(subject), ?) OR instr(casefold(snippet), ?))")
        values.extend((keyword, keyword))
    if "read" in args:
        conditions.append("seen = ?")
        values.append(args["read"])

    limit = min(args.get("limit", DEFAULT_LIMIT), MAX_LIMIT)
    offset = args.get("offset", 0)
    where = " AND ".join(conditions) or "1"
    rows = await store.query(
        f"""
        WITH mail AS (
            SELECT records.id AS batch, msg.key AS position,
                   coalesce(julianday(json_extract(msg.value, '$.received_at')),
                            julianday(json_extract(records.data, '$.event.occurred_at')),
                            julianday(records.created, 'unixepoch')) AS stamp,
                   CASE WHEN json_type(msg.value, '$.from') = 'text'
                        THEN json_extract(msg.value, '$.from') ELSE '' END AS sender,
                   CASE WHEN json_type(msg.value, '$.subject') = 'text'
                        THEN json_extract(msg.value, '$.subject') ELSE '' END AS subject,
                   CASE WHEN json_type(msg.value, '$.snippet') = 'text'
                        THEN json_extract(msg.value, '$.snippet') ELSE '' END AS snippet,
                   CASE json_type(msg.value, '$.read') WHEN 'true' THEN 1 WHEN 'false' THEN 0 END AS seen
            FROM records, json_each(records.data, '$.event.payload.messages') AS msg
            WHERE records.kind = 'event' AND json_extract(records.data, '$.event.source') = 'email'
              AND json_extract(records.data, '$.event.kind') = 'email.received'
              AND msg.type = 'object' AND typeof(msg.key) = 'integer'
        )
        SELECT strftime('%Y-%m-%dT%H:%M:%SZ', stamp) AS received_at, sender, subject, snippet, seen
        FROM mail WHERE {where}
        ORDER BY stamp DESC, batch DESC, position DESC LIMIT ? OFFSET ?
        """,
        (*values, limit + 1, offset),
    )
    messages = []
    remaining = budget - 64
    for row in rows[:limit]:
        message = {
            "received_at": row["received_at"],
            "from": brief(redact(row["sender"]), 100),
            "subject": brief(redact(row["subject"]), 120),
            "snippet": brief(redact(row["snippet"]), 1200 if limit == 1 else 120),
            "read": None if row["seen"] is None else bool(row["seen"]),
        }
        remaining -= len(canonical(message)) + 1
        if remaining < 0 and messages:
            break
        messages.append(message)
    result = {"messages": messages}
    if len(rows) > len(messages):
        result["next_offset"] = offset + len(messages)
    return result


def register_history(context: Context) -> None:
    async def history(_ctx, args):
        host = context._require_host()
        settings = host.config.value
        return await query_history(
            host.store,
            args,
            ZoneInfo(settings.proactive.timezone),
            settings.context.tool_inline_chars,
        )

    def assess(_ctx, _args) -> ActionAssessment:
        return ActionAssessment(action_key="email:history", summary=t("emailPlugin.historySummary"))

    context.register_tool(
        "email_history",
        "emailPlugin.tool.history",
        HISTORY_SCHEMA,
        history,
        risk="safe",
        read_only=True,
        default_access=account_default,
        assess=assess,
    )
