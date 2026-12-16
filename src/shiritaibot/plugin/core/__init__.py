from __future__ import annotations

import asyncio
import importlib.util
import inspect
import os
import re
import sys
from copy import deepcopy
from pathlib import Path
from typing import Any, Awaitable, Callable

from jsonschema import Draft202012Validator

from shiritaibot.adapters.feishu import Feishu
from shiritaibot.api import Context, MessageEvent, MessageResult, Plugin, PluginSettings
from shiritaibot.api.hook import tool_spec
from shiritaibot.config import ConfigRevisionConflict, PluginConfig
from shiritaibot.core import PublicError, uid
from shiritaibot.core.errors import describe_error
from shiritaibot.core.logs import get_logger
from shiritaibot.core.media import DOWNLOAD_LIMIT, DOWNLOAD_TIMEOUT, fetch, human_size
from shiritaibot.dependencies import RuntimeEnvironment, removed_builtin_plugin
from shiritaibot.i18n import Text, join_list, t
from shiritaibot.plugin_api import PluginContext

from .hooks import HOOK_TIMEOUT, Handler, HookBus, collect, load_result
from .manifest import manifest_file, read_manifest
from .packages import install_archive, remove_directory

log = get_logger("plugins.log.source")


class PluginManager:
    def __init__(self, home, config, registry, vault, store, emit, *, desktop=False):
        self.home, self.config, self.registry, self.vault, self.store, self.emit = (
            home,
            config,
            registry,
            vault,
            store,
            emit,
        )
        self.loaded: dict = {}
        self.locks: dict[str, asyncio.Lock] = {}
        self.errors: dict[str, str] = {}
        self.modules: dict[str, str] = {}
        self.manage_lock = asyncio.Lock()
        self.dependencies = RuntimeEnvironment(self.home)
        self.source_root = Path(__file__).parent.parent
        self.desktop = desktop
        # Proactive notification channels per plugin; the engine reads this mapping directly.
        self.notifiers: dict[str, list] = {}
        self.resolve_interaction: Callable[[str], Awaitable[None]] | None = None
        self.get_event: Callable[[str], Awaitable[dict | None]] | None = None
        # Non-secret environment variables each plugin adds to shell / subagent processes.
        self.process_env: dict[str, dict[str, str]] = {}
        # Per-plugin subagent prompt notes and shell command rewriters.
        self.subagent_note_map: dict[str, list[str]] = {}
        self.shell_filters: dict[str, list[Callable[[str], str]]] = {}
        # v2 decorator handlers (commands, listeners, pipeline and proactive hooks).
        self.hooks = HookBus(store, self._alive)
        self.metadata: dict[str, dict] = {}
        # Host services for v2 contexts, wired by the application after construction.
        self.watch: Any = None
        self.llm: Any = None
        self.adapters: Any = None
        # on_loaded hooks run once the host has started, then after every later (re)load.
        self.ready = False

    def _alive(self, handler: Handler) -> bool:
        return self.loaded.get(handler.plugin) is handler.owner

    def unregister(self, key: str) -> None:
        self.registry.remove_plugin(key)
        self.notifiers.pop(key, None)
        self.process_env.pop(key, None)
        self.subagent_note_map.pop(key, None)
        self.shell_filters.pop(key, None)
        self.hooks.remove(key)

    @staticmethod
    async def _stop(plugin) -> None:
        await (plugin.terminate() if isinstance(plugin, Plugin) else plugin.close())

    # Host services used by v2 plugin contexts ---------------------------------------

    async def send_message(self, session: str, message, root: Path | None = None) -> None:
        """Text or a ``MessageResult``; pictures and files are read from ``root``, the
        sending plugin's data folder."""
        if self.adapters is None:
            raise PublicError("plugins.channelNotReady")
        if isinstance(message, MessageResult):
            media = await load_result(message, root)
            if media is not None:
                await self.adapters.enqueue(session, message.text, media=media)
                return
            message = message.text
        await self.adapters.enqueue(session, str(message))

    async def download(self, event: MessageEvent, segment: dict, max_bytes: int) -> bytes:
        """Bytes of an image, file, video or voice segment the event's chat received."""
        from shiritaibot.adapters.onebot11 import OneBot
        from shiritaibot.adapters.qq_official import cdn_url
        from shiritaibot.tools.qq import qq_file_source

        if not 0 < max_bytes <= DOWNLOAD_LIMIT:
            raise ValueError(f"max_bytes must be between 1 and {DOWNLOAD_LIMIT}")
        data = segment.get("data") if isinstance(segment, dict) else None
        if segment.get("type") not in {"image", "file", "video", "record"} or not isinstance(data, dict):
            raise PublicError("plugins.download.unsupported")
        try:
            declared = int(data.get("file_size") or data.get("size") or 0)
        except (TypeError, ValueError):
            declared = 0
        too_large = PublicError("plugins.download.tooLarge", size=human_size(max_bytes))
        if declared > max_bytes:
            raise too_large
        bot = self.adapters.instances.get(event.adapter) if self.adapters is not None else None
        try:
            async with asyncio.timeout(DOWNLOAD_TIMEOUT):
                if event.platform == "qq" and isinstance(bot, OneBot):
                    source = await qq_file_source(bot, event.group_id, data, max_bytes)
                elif event.platform == "qq_official":
                    source = cdn_url(data.get("url"))
                elif event.platform == "feishu" and isinstance(bot, Feishu):
                    source = await bot.read_resource(
                        str(data.get("message_id") or ""), str(data.get("key") or ""), segment["type"]
                    )
                else:
                    raise PublicError("plugins.download.unsupported")
                if not source:
                    raise PublicError("plugins.download.noSource")
                if isinstance(source, str):
                    source = await fetch(source, max_bytes)
        except TimeoutError:
            raise PublicError("plugins.download.timeout") from None
        except PublicError as exc:
            if exc.args and exc.args[0] in {"tools.qq.fileTooLarge50", "adapters.file.tooLarge"}:
                raise too_large from None
            if exc.args and str(exc.args[0]).startswith("plugins."):
                raise
            raise PublicError("plugins.download.failed") from None
        except Exception:
            raise PublicError("plugins.download.failed") from None
        if len(source) > max_bytes:
            raise too_large
        return source

    async def replied_segments(self, event: MessageEvent) -> list[dict]:
        """Segments of the message this event replies to, from the same chat only."""
        from shiritaibot.adapters.onebot11 import OneBot, replied_segments

        bot = self.adapters.instances.get(event.adapter) if self.adapters is not None else None
        if event.platform == "qq" and isinstance(bot, OneBot):
            return await replied_segments(bot, event.group_id, event.sender_id, event.segments)
        if event.platform == "feishu" and isinstance(bot, Feishu):
            return await bot.replied_segments(event.raw)
        # The official QQ bot cannot read a message by ID; the WebUI has no replies.
        return []

    async def notify_owner(self, text: str) -> None:
        if self.adapters is None:
            raise PublicError("plugins.channelNotReady")
        await self.adapters.notify_owner(text)

    async def llm_generate(
        self, prompt: str | None, messages: list[dict] | None, system: str, route: str
    ) -> str:
        if self.llm is None:
            raise PublicError("plugins.llmNotReady")
        history = list(messages or [])
        if prompt:
            history.append({"role": "user", "content": prompt})
        if not history:
            raise ValueError("prompt or messages is required")
        return (await self.llm.complete(route, system, history, [])).text

    async def decide(self, state, questions: dict, route: str):
        if self.llm is None:
            raise PublicError("plugins.llmNotReady")
        return await self.llm.decide(route, state, questions)

    def plugin_list(self) -> list[dict]:
        keys = ("id", "api", "name", "description", "version", "author", "repo")
        return [
            {key: self.metadata.get(plugin, {}).get(key, "") for key in keys} | {"id": plugin}
            for plugin in self.loaded
        ]

    def platform(self, adapter_id: str):
        bot = self.adapters.instances.get(adapter_id) if self.adapters is not None else None
        return None if isinstance(bot, Feishu) else bot

    async def kv_get(self, plugin: str, key: str, default: Any = None) -> Any:
        row = await self.store.get("plugin_kv", f"{plugin}:{key}")
        return row["value"] if row else default

    async def kv_put(self, plugin: str, key: str, value: Any) -> None:
        await self.store.put("plugin_kv", f"{plugin}:{key}", {"value": value}, plugin)

    async def kv_delete(self, plugin: str, key: str) -> None:
        await self.store.delete("plugin_kv", f"{plugin}:{key}")

    async def _edit_plugins(
        self,
        edit: Callable[[list[PluginConfig]], list[PluginConfig]],
        schemas: dict | None = None,
    ) -> None:
        while True:
            version = self.config.version
            settings = self.config.value.model_copy(deep=True)
            settings.plugins = edit(settings.plugins)
            if schemas is not None:
                settings = await self.vault.protect_settings(settings, schemas)
            if settings == self.config.value:
                return
            try:
                await self.config.save(settings, expected_version=version)
                return
            except ConfigRevisionConflict:
                continue

    async def save_settings(self, plugin: str, values: dict) -> None:
        def update(plugins: list[PluginConfig]) -> list[PluginConfig]:
            entry = next((p for p in plugins if p.id == plugin), None)
            if entry is None:
                raise PublicError("plugins.notConfigured")
            entry.settings = deepcopy(values)
            return plugins

        await self._edit_plugins(update, await self.schemas())

    def child_env(self, ctx=None) -> dict[str, str] | None:
        """Environment for model-driven child processes; None inherits the host unchanged."""
        if (ctx is not None and not ctx.owner) or not any(self.process_env.values()):
            return None
        env = dict(os.environ)
        for values in self.process_env.values():
            env.update(values)
        return env

    def subagent_notes(self, ctx=None) -> str:
        """Plugin instructions appended to new subagent prompts; empty when there are none."""
        if ctx is not None and not ctx.owner:
            return ""
        notes = [note for values in self.subagent_note_map.values() for note in values]
        return "".join(f"\n\n---\n{note}" for note in notes)

    def filter_shell(self, command: str, ctx=None) -> str:
        if ctx is not None and not ctx.owner:
            return command
        for key, filters in list(self.shell_filters.items()):
            for rewrite in filters:
                try:
                    result = rewrite(command)
                except Exception as error:  # A broken filter must not block the shell.
                    log.log(Text("plugins.log.shellFilterError", key=key, error=error))
                    continue
                if isinstance(result, str) and result:
                    command = result
        return command

    async def discover(self) -> list[dict]:
        def scan():
            result = {}
            for root in [self.source_root, self.home / "plugins"]:
                if root.exists():
                    for directory in sorted(root.iterdir()):
                        if directory.name in {"core", "__pycache__"}:
                            continue
                        if (
                            not directory.is_symlink()
                            and manifest_file(directory) is not None
                            and re.fullmatch(r"[a-z0-9_]{1,64}", directory.name)
                            and not (
                                root == self.source_root
                                and removed_builtin_plugin(self.home, directory.name).is_file()
                            )
                        ):
                            if directory.name in result:
                                continue  # The source-tree plugin takes precedence over data/plugins.
                            result[directory.name] = read_manifest(directory)
            return list(result.values())

        return await asyncio.to_thread(scan)

    async def sync_config(self) -> None:
        """Register discovered plugins without changing existing settings or opt-in state."""
        discovered = await self.discover()

        def sync(plugins: list[PluginConfig]) -> list[PluginConfig]:
            known = {p.id: p for p in plugins}
            for meta in discovered:
                if meta["id"] not in known and not meta["error"]:
                    plugins.append(PluginConfig(id=meta["id"], settings=deepcopy(meta["defaults"])))
                elif meta["api"] == 2 and not meta["error"]:
                    # New fields get defaults; fields removed from the schema go away.
                    cfg = known[meta["id"]]
                    fields = meta["settings_schema"].get("properties", {})
                    cfg.settings = {
                        name: deepcopy(cfg.settings.get(name, meta["defaults"].get(name)))
                        for name in fields
                    }
            return plugins

        await self._edit_plugins(sync, {p["id"]: p["settings_schema"] for p in discovered})

    async def schemas(self) -> dict:
        return {p["id"]: p["settings_schema"] for p in await self.discover()}

    async def listing(self) -> list[dict]:
        configs = {p.id: p for p in self.config.value.plugins}
        plan = self.dependencies.current()
        dependency_errors = plan.state["errors"] if plan else {}
        current = self.dependencies.running_state()
        result = []
        for meta in await self.discover():
            key = meta["id"]
            cfg = configs.get(key, PluginConfig(id=key))
            error = meta.get("error") or self.errors.get(key, "") or dependency_errors.get(key, "")
            if not error and plan and not plan.supports(key, current):
                error = t("plugins.restartNeeded")
            status = "loaded" if key in self.loaded else "disabled"
            if error:
                status = "error"
            tools = [
                {"name": tool.name, "risk": tool.risk, "safe": tool.safe}
                for tool in self.registry.tools.values()
                if tool.plugin == key
            ]
            commands, hooks = self.hooks.describe(key)
            result.append(
                {
                    **meta,
                    "status": status,
                    "error": error,
                    "enabled": cfg.enabled,
                    "tools": tools,
                    "commands": commands,
                    "hooks": hooks,
                }
            )
        return result

    async def reload_all(self) -> list[dict]:
        async with self.manage_lock:
            await self.sync_config()
            await self.dependencies.prepare()
            configured = {p.id for p in self.config.value.plugins}
            discovered = {p["id"] for p in await self.discover()}
            for key in list(self.loaded):
                if key not in configured or key not in discovered:
                    async with self.locks[key]:
                        await self._stop(self.loaded.pop(key))
                        self.unregister(key)
                        self._forget_modules(key)
            self.errors = {key: error for key, error in self.errors.items() if key in discovered}
            for cfg in self.config.value.plugins:
                if cfg.id not in discovered:
                    continue
                try:
                    await self.reload(cfg.id)
                except Exception:
                    pass  # reload records the failure; one broken plugin must not stop the rest.
            return await self.listing()

    async def install(self, key: str, archive: bytes) -> list[dict]:
        async with self.manage_lock:
            if any(p["id"] == key for p in await self.discover()):
                raise PublicError("plugins.exists")
            await asyncio.to_thread(install_archive, self.home / "plugins", key, archive)
            log.log(Text("plugins.log.installed", key=key))
            await self.sync_config()
            try:
                plan = await self.dependencies.prepare(required=key)
                if not plan.supports(key, self.dependencies.running_state()):
                    raise PublicError("plugins.restartNeeded")
                await self.reload(key)
            except Exception as exc:
                # Keep code so a declaration can be fixed or a prepared environment activated.
                if isinstance(exc, PublicError):
                    self.errors[key] = describe_error(exc)
                log.error(Text("plugins.log.notLoaded", key=key, reason=self.errors.get(key, t("plugins.loadFailed"))))
            return await self.listing()

    async def remove(self, key: str) -> list[dict]:
        async with self.manage_lock:
            metadata = next((p for p in await self.discover() if p["id"] == key), None)
            cfg = next((p for p in self.config.value.plugins if p.id == key), None)
            if metadata is None and cfg is None:
                raise PublicError("plugins.missing")
            async with self.locks.setdefault(key, asyncio.Lock()):
                old = self.loaded.get(key)
                if old:
                    await self._stop(old)
                self.loaded.pop(key, None)
                self.unregister(key)
                self._forget_modules(key)
                if metadata:
                    if self.desktop:
                        if manifest_file(self.source_root / key) is not None:
                            marker = removed_builtin_plugin(self.home, key)
                            marker.parent.mkdir(parents=True, exist_ok=True)
                            marker.touch()
                    else:
                        await asyncio.to_thread(remove_directory, self.source_root, key)
                    await asyncio.to_thread(remove_directory, self.home / "plugins", key)
                await self._edit_plugins(lambda plugins: [p for p in plugins if p.id != key])
                self.errors.pop(key, None)
                log.log(Text("plugins.log.removed", key=key))
                await self.store.activity("plugin.removed", key)
            await self.sync_config()
            # Keep installed packages until restart; removal never mutates a live venv.
            try:
                await self.dependencies.prepare()
                log.log("plugins.log.depsUpdated")
            except PublicError as exc:
                log.error(Text("plugins.log.depsCleanupRetry", exc=describe_error(exc)))
            return await self.listing()

    def _forget_modules(self, key: str, keep: str = "") -> None:
        old = self.modules.pop(key, None)
        if old and old != keep:
            self._drop_module(old)
        if keep:
            self.modules[key] = keep

    @staticmethod
    def _drop_module(module_name: str) -> None:
        for name in list(sys.modules):
            if name == module_name or name.startswith(module_name + "."):
                del sys.modules[name]

    async def reload(self, key: str) -> None:
        try:
            await self._reload(key)
            self.errors.pop(key, None)
        except Exception as exc:
            # Never expose arbitrary exception text, which may contain plugin credentials.
            message = (
                describe_error(exc)
                if isinstance(exc, PublicError)
                else t("plugins.missingModule", name=exc.name)
                if isinstance(exc, ModuleNotFoundError)
                and exc.name
                and re.fullmatch(r"[A-Za-z_][\w.]{0,199}", exc.name)
                else t("plugins.loadFailedNamed", name=describe_error(exc))
            )
            self.errors[key] = message
            log.error(Text("plugins.log.loadFailed", key=key, message=message))
            # Tracebacks may quote plugin settings, so they only appear at debug level.
            log.debug(Text("plugins.log.loadFailedDetail", key=key), exc=exc)
            await self.store.activity("plugin.failed", f"{key}: {describe_error(exc)}")
            raise

    async def _reload(self, key: str) -> None:
        cfg = next((p for p in self.config.value.plugins if p.id == key), None)
        if not cfg:
            raise PublicError("plugins.notConfigured")
        lock = self.locks.setdefault(key, asyncio.Lock())
        async with lock:
            metadata = next((p for p in await self.discover() if p["id"] == key), None)
            if not metadata:
                raise PublicError("plugins.manifestMissing")
            if not cfg.enabled:
                old = self.loaded.pop(key, None)
                self.unregister(key)
                if old:
                    await self._stop(old)
                    log.log(Text("plugins.log.disabled", key=key))
                self._forget_modules(key)
                return
            if metadata["error"]:
                raise PublicError(metadata["error"])
            plan = await self.dependencies.prepare(required=key)
            if not plan.supports(key, self.dependencies.running_state()):
                raise PublicError("plugins.restartNeeded")
            plugin_settings = deepcopy({**metadata["defaults"], **cfg.settings})
            invalid = list(
                Draft202012Validator(metadata["settings_schema"]).iter_errors(plugin_settings)
            )
            if invalid:
                fields = sorted(
                    {".".join(map(str, error.absolute_path)) or "settings" for error in invalid}
                )
                raise PublicError(t("plugins.settingsInvalid") + join_list(fields))
            directory = Path(metadata["path"])
            module_name = f"shiritaibot_plugin_{key}_{uid()}"

            def load():
                # Relative imports must also pick up edits made within a .pyc timestamp tick.
                for cache in directory.rglob("__pycache__/*.pyc"):
                    cache.unlink(missing_ok=True)
                spec = importlib.util.spec_from_file_location(
                    module_name, directory / "main.py", submodule_search_locations=[str(directory)]
                )
                assert spec is not None and spec.loader is not None
                module = importlib.util.module_from_spec(spec)
                sys.modules[module_name] = module
                # Avoid timestamp-based .pyc reuse during rapid edit/reload cycles.
                source = (directory / "main.py").read_text(encoding="utf-8")
                try:
                    exec(compile(source, str(directory / "main.py"), "exec"), module.__dict__)
                except BaseException:
                    self._drop_module(module_name)
                    raise
                return module

            module = await asyncio.to_thread(load)
            plugin = None
            handlers: list[Handler] = []
            try:
                data_dir = self.home / "plugin_data" / key
                await asyncio.to_thread(data_dir.mkdir, parents=True, exist_ok=True, mode=0o700)
                if metadata["api"] == 2:
                    settings = PluginSettings(
                        plugin_settings, lambda values: self.save_settings(key, values)
                    )
                    context = Context(
                        key, settings, data_dir, self.vault.resolve, self.emit, host=self
                    )
                else:
                    context = PluginContext(
                        key, plugin_settings, data_dir, self.vault.resolve, self.emit
                    )
                context._resolve_interaction = self.resolve_interaction
                context.get_event = self.get_event
                context.workspaces = self.home / "workspaces"
                context.directory = directory
                if isinstance(context, Context):
                    plugin = self._instantiate(module, context)
                    handlers = collect(key, plugin, self.hooks.counter, directory)
                    for handler in handlers:
                        if handler.kind == "llm_tool":
                            self._register_tool(context, handler)
                    await plugin.initialize()
                    clashes = self.hooks.command_conflicts(key, handlers)
                    if clashes:
                        raise PublicError(t("plugins.commandConflict") + join_list(clashes))
                else:
                    plugin = module.Entry(context)
                    await plugin.start()
                names = [t.name for t in context.tools]
                if len(set(names)) != len(names) or any(
                    t.name in self.registry.tools and self.registry.tools[t.name].plugin != key
                    for t in context.tools
                ):
                    raise PublicError("plugins.toolConflict")
                if any(
                    name in values
                    for other, values in self.process_env.items()
                    if other != key
                    for name in context.process_env
                ):
                    raise PublicError("plugins.envConflict")
                for tool in context.tools:
                    self.registry.validate(tool)
            except BaseException:
                try:
                    if plugin is not None:
                        await self._stop(plugin)
                finally:
                    self._drop_module(module_name)
                raise
            old = self.loaded.get(key)
            if old:
                try:
                    await self._stop(old)
                except BaseException:
                    try:
                        await self._stop(plugin)
                    finally:
                        self._drop_module(module_name)
                    raise
            self.unregister(key)

            def guard(handler):
                async def guarded(*args):
                    async with lock:
                        if self.loaded.get(key) is not plugin:
                            raise PublicError("plugins.reloaded")
                        return await handler(*args)

                return guarded

            def channel(handler: Handler):
                async def notified(source: str, text: str) -> None:
                    await self.hooks.invoke(handler, HOOK_TIMEOUT, source, text)

                return notified

            for tool in context.tools:
                tool.multi_user = bool(metadata.get("multi_user"))
                tool.handler = guard(tool.handler)
                self.registry.add(tool)
            channels = [guard(handler) for handler in context.notifiers] + [
                channel(h) for h in handlers if h.kind == "notification_sent"
            ]
            if channels:
                self.notifiers[key] = channels
            if context.process_env:
                self.process_env[key] = dict(context.process_env)
            if context.subagent_notes:
                self.subagent_note_map[key] = list(context.subagent_notes)
            if context.shell_filters:
                self.shell_filters[key] = list(context.shell_filters)
            self.hooks.set(key, handlers)
            self.metadata[key] = metadata
            self.loaded[key] = plugin
            self._forget_modules(key, keep=module_name)
            commands = sum(h.kind == "command" for h in handlers)
            hooks = sum(h.kind not in {"command", "llm_tool"} for h in handlers)
            log.log(
                t("plugins.loadedSummary", name=metadata['name'], key=key, again=t("plugins.again") if old else '', count=len(context.tools))
                + (t("plugins.commandsSummary", count=commands) if commands else "")
                + (t("plugins.hooksSummary", count=hooks) if hooks else "")
                + (t("plugins.channelsSummary", count=len(channels)) if channels else "")
            )
            await self.store.activity("plugin.loaded", key)
            if self.ready:
                self.hooks.spawn(self._loaded(key))

    @staticmethod
    def _instantiate(module, context: Context) -> Plugin:
        """Construct the single concrete ``Plugin`` subclass defined in ``main.py``."""
        defined = [
            value
            for value in vars(module).values()
            if inspect.isclass(value)
            and issubclass(value, Plugin)
            and value is not Plugin
            and value.__module__ == module.__name__
        ]
        leaves = [
            cls for cls in defined if not any(o is not cls and issubclass(o, cls) for o in defined)
        ]
        if len(leaves) != 1:
            raise PublicError("plugins.onePluginClass")
        cls = leaves[0]
        try:
            inspect.signature(cls).bind(context, context.settings)
            takes_config = True
        except TypeError:
            takes_config = False
        plugin = cls(context, context.settings) if takes_config else cls(context)
        if getattr(plugin, "config", None) is None:
            plugin.config = context.settings
        return plugin

    @staticmethod
    def _register_tool(context: Context, handler: Handler) -> None:
        options = handler.options
        try:
            description, parameters = tool_spec(
                handler.func, options["description"], options["parameters"]
            )
        except ValueError as exc:
            raise PublicError("plugins.toolSchemaInvalid", name=options['name'], exc=describe_error(exc)) from None
        method = handler.func

        async def call(ctx, args):
            return await method(ctx, **args)

        context.register_tool(
            options["name"],
            description,
            parameters,
            call,
            risk=options["risk"],
            timeout=options["timeout"],
            chat=options["chat"],
            tier=options["tier"],
            read_only=options.get("read_only", False),
            visibility=options.get("visibility", "any"),
            category=options.get("category"),
        )

    async def _loaded(self, key: str) -> None:
        for handler in self.hooks.of("loaded"):
            if handler.plugin == key:
                await self.hooks.invoke(handler, HOOK_TIMEOUT)

    async def mark_ready(self) -> None:
        """Called once the host has started: run every loaded plugin's on_loaded hooks."""
        self.ready = True
        for key in list(self.loaded):
            self.hooks.spawn(self._loaded(key))

    async def start(self) -> None:
        await self.reload_all()

    async def close(self) -> None:
        await self.hooks.close()
        for key, plugin in list(self.loaded.items()):
            async with self.locks[key]:
                await self._stop(plugin)
                self.unregister(key)
                self._forget_modules(key)
        self.loaded.clear()
