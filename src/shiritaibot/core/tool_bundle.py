"""Model-facing tool bundle and invocation contract shared by runtimes."""

import json
import re
from dataclasses import dataclass

from shiritaibot.core import PublicError, canonical

META_NAMES = {"tool_search", "tool_call"}


def object_args(value) -> dict:
    try:
        value = json.loads(value) if isinstance(value, str) else value
    except ValueError:
        raise PublicError("tools.schemaInvalidShort") from None
    if not isinstance(value, dict):
        raise PublicError("tools.schemaInvalidShort")
    return value


@dataclass(frozen=True)
class ToolBundle:
    specs: list[dict]
    catalog_prompt: str = ""
    deferred_names: frozenset[str] = frozenset()

    desktop_only: bool = False

    def for_desktop(self, registry, text: str) -> "ToolBundle":
        """Surface an already authorized native tool on the first model call.

        Only clear interactive GUI requests receive a focused tool list. For
        mixed tasks keep the normal app tools, shell policy and discovery.
        """
        name = "computer_use"
        direct = next((s for s in self.specs if s["function"]["name"] == name), None)
        if (direct is None and name not in self.deferred_names) or not isinstance(text, str):
            return self
        # A draft or search literal may itself mention code or a file.
        # Classify the instruction outside delimited content only.
        intent = re.sub(r'"[^"\n]*"|“[^”\n]*”|‘[^’\n]*’|`[^`\n]*`', " ", text)
        explicit = re.search(r"(?<![a-z])(?:computer[ _-]*use|cua)(?![a-z])", intent, re.I)
        surface = re.search(
            r"窗口|桌面|浏览器|界面|屏幕|输入框|对话框|群聊|聊天框|菜单栏|鼠标|按钮|"  # i18n: ok
            r"\b(?:window|desktop|browser|screen|dialog|textbox|button|mouse)\b", intent, re.I
        )
        action = re.search(
            r"打开|点[击开选]|转发|填写|填入|填进|核对|检查进度|返回|导航|输入|发[一送个条]|选[中择]|切换|查看|操作|搜索|启动|帮我|"  # i18n: ok
            r"\b(?:open|click|fill|send|forward|type|select|switch|inspect|launch|search|navigate|verify)\b", intent, re.I
        )
        if not (explicit or (surface and action)):
            return self
        if re.search(r"(?:不要|别|不用|禁止|勿)\s*(?:用|使用|调用)?\s*(?:computer[ _-]*use|cua)\b|(?:do not|don't|without) (?:use |using )?(?:computer[ _-]*use|cua)", intent, re.I):  # i18n: ok
            return self
        mixed = re.search(
            r"脚本|代码|命令|终端|文件|目录|编程|接口|调试|开发代码|安装|部署|修复|实现|修改|编写|排查|解释|为什么|如何|不要用|不用|"  # i18n: ok
            r"(?<![a-z])(?:api|mcp|cli|shell|code|script|file|terminal|command|debug|write|"
            r"implement|install|fix|explain|how|why|avoid|without|python|bash|powershell)(?![a-z])",
            re.sub(r"(?:不要|不|别|禁止|勿)(?:修改|安装|编写|执行命令|写代码|使用脚本)", "", intent), re.I,  # i18n: ok
        )
        spec = direct or registry.tools[name].spec()
        if action and not mixed and len(text) <= 500:
            return ToolBundle([spec], desktop_only=True)
        if direct:
            return self
        deferred = self.deferred_names - {name}
        specs = self.specs if deferred else [s for s in self.specs if s["function"]["name"] not in META_NAMES]
        # A promoted tool is no longer a valid tool_search result.
        catalog = registry.deferred_catalog(deferred) if deferred else ""
        return ToolBundle([*specs, spec], catalog, deferred)

    @classmethod
    def for_turn(cls, registry, ctx, config):
        if not hasattr(registry, "bundle"):  # Older registries expose only specs(ctx).
            return cls(registry.specs(ctx))
        return registry.bundle(
            ctx, enabled=config.deferred_tools, threshold=config.deferred_tools_threshold
        )

    def resolve(self, function, registry, ctx):
        """Unwrap before hooks and auditing, leaving the provider call and ID intact."""
        name = function["name"]
        if self.desktop_only and name != "computer_use":
            raise PublicError("tools.computer_use.directOnly")
        if name not in META_NAMES:
            return function
        if name == "tool_search":
            if not self.deferred_names:
                raise PublicError("tools.missing")
            return function
        args = object_args(function["arguments"])
        target = args.get("name")
        if not isinstance(target, str) or not target.strip():
            raise PublicError("tools.schemaInvalidShort")
        if target in META_NAMES:
            raise PublicError("tools.deferred.recursion")
        tool = registry.tools.get(target)
        if tool is None:
            raise PublicError("tools.missing")
        if registry.permissions.decision(ctx, tool) == "deny":
            raise PublicError("approvals.policyDenied")
        return {"name": target, "arguments": canonical(object_args(args.get("arguments", {})))}

    async def execute(self, registry, ctx, function, hooks=None, info=None, *, history=None):
        name, args = function["name"], function["arguments"]

        def hook_args():
            try:
                return dict(object_args(args))
            except PublicError:
                return {}

        if hooks is not None and hooks.has("tool_call"):
            await hooks.call("tool_call", info, name, hook_args())
        if name == "tool_search":
            output = await registry.execute(ctx, name, args, deferred_names=self.deferred_names)
        else:
            output = await registry.execute(ctx, name, args, history)
        if hooks is not None and hooks.has("tool_result"):
            await hooks.call("tool_result", info, name, hook_args(), output)
        return output
