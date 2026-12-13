from __future__ import annotations

import asyncio
from pathlib import Path

from shiritaibot.adapters.feishu_transport import FILE_SCOPE, FeishuSendError
from shiritaibot.auth.access import Services
from shiritaibot.auth.guards import FileAccess
from shiritaibot.core import ActionAssessment, Context, PublicError, Tool
from shiritaibot.core.logs import brief
from shiritaibot.i18n import t
from shiritaibot.tools import schema

MAX_FILE_SIZE = 30 * 1024 * 1024


def read_workspace_file(workspace: Path, value: str, access: FileAccess = FileAccess()) -> tuple[str, bytes]:
    try:
        path = access.workspace_path(workspace, value, "tools.feishu.sendPathDenied")
        data = access.read_regular(
            path, MAX_FILE_SIZE, denied="tools.feishu.notAFile", too_large="tools.feishu.fileTooLarge30"
        )
    except (OSError, RuntimeError, ValueError):
        raise PublicError("tools.feishu.unreadable") from None
    if not data:
        raise PublicError("tools.feishu.emptyFile")
    return path.name, data


def feishu_file_tool(app, services=None) -> Tool:
    services = services or Services(app)

    async def send_file(ctx: Context, args: dict) -> dict:
        files = ctx.files(app.home)
        name, data = await asyncio.to_thread(read_workspace_file, files.workspace, args["path"], files.access)
        bot = services.feishu(ctx)
        try:
            result = await bot.send_file(ctx.actor, name, data)
        except FeishuSendError as exc:
            if exc.code in {99991672, 99991679}:
                raise PublicError(
                    "tools.feishu.scopeDenied", code=exc.code, FILE_SCOPE=FILE_SCOPE
                ) from None
            if exc.uncertain:
                raise PublicError("tools.feishu.unconfirmed") from None
            raise PublicError("tools.feishu.sendFailed", code=exc.code) from None
        return {"sent": True, "name": name, "bytes": len(data), **result}

    def assess_send(_ctx, args) -> ActionAssessment:
        path = str(args.get("path", "")).strip()
        summary = t("approvals.menu.summary.file", path=brief(path, 120)) if path else ""
        return ActionAssessment(summary=summary)

    return Tool(
        "feishu_file_send",
        "tools.feishu.send",
        schema(
            {
                "path": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 2000,
                    "description": "tools.feishu.param.path",
                }
            },
            ["path"],
        ),
        send_file,
        risk="sensitive",
        timeout=120,
        category="feishu",
        boundary="workspace",
        assess=assess_send,
        service=services.feishu_files,
    )
