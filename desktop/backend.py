"""Private process entry point for the Electron host."""

import asyncio
import json
import os
import socket
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

PYPI_INDEXES = (
    "https://pypi.org/simple",
    "https://pypi.tuna.tsinghua.edu.cn/simple",
    "https://mirrors.aliyun.com/pypi/simple",
    "https://mirrors.ustc.edu.cn/pypi/simple",
)


def report(**fields):
    print("SHIRITAI_DESKTOP " + json.dumps(fields), flush=True)


def bootstrap_environment():
    root = Path(__file__).resolve().parent
    bootstrap = root / "bootstrap"
    if bootstrap.is_dir():
        sys.path[0:0] = [str(bootstrap), str(root / "core" / "src")]
    from shiritaibot.dependencies import RuntimeEnvironment

    return RuntimeEnvironment


def probe_index(index):
    start = time.monotonic()
    request = Request(index + "/packaging/", method="HEAD")
    try:
        with urlopen(request, timeout=3) as response:
            if response.status == 200:
                return time.monotonic() - start
    except OSError:
        pass
    return float("inf")


async def prepare(home, environment):
    from shiritaibot.core import PublicError

    explicit_index = any(
        os.environ.get(name) for name in ("UV_DEFAULT_INDEX", "UV_INDEX_URL", "UV_INDEX", "UV_OFFLINE")
    )
    if explicit_index:
        indexes = [""]
    else:
        report(startupStage="probing")
        scores = await asyncio.gather(
            *(asyncio.to_thread(probe_index, index) for index in PYPI_INDEXES)
        )
        indexes = sorted(PYPI_INDEXES, key=dict(zip(PYPI_INDEXES, scores)).__getitem__)
        previous = environment(home).current()
        preferred = previous.state.get("desktop_index") if previous else None
        if preferred in indexes:
            indexes.remove(preferred)
            indexes.insert(0, preferred)

    errors = []
    for i, index in enumerate(indexes):
        os.environ["SHIRITAI_DESKTOP_INDEX"] = index
        host = urlsplit(index).hostname
        if i:
            report(startupStage="retrying", indexHost=host)
        try:
            plan = await environment(home).prepare(
                repair=True, on_progress=lambda stage: report(startupStage=stage, indexHost=host)
            )
        except PublicError as exc:
            if len(indexes) == 1:
                raise
            errors.append(f"{host}: {exc}")
        else:
            report(python=str(plan.python), index=index)
            return
    raise PublicError("\n".join(errors))


async def prepare_until_closed(home, environment):
    from shiritaibot.core import PublicError

    task = asyncio.create_task(prepare(home, environment))
    loop = asyncio.get_running_loop()

    def watch_host():
        while os.read(sys.stdin.fileno(), 4096):
            pass
        try:
            loop.call_soon_threadsafe(task.cancel)
        except RuntimeError:
            pass

    if os.environ.get("SHIRITAI_DESKTOP_PARENT"):
        threading.Thread(target=watch_host, daemon=True).start()
    try:
        await task
    except asyncio.CancelledError:
        pass
    except PublicError as exc:
        print(str(exc), file=sys.stderr, flush=True)
        return 1
    return 0


def pet_clip(app):
    # A tool may stay active throughout a manual review.
    if app.permissions.has_pending():
        return "approval"
    tools = app.registry.active_calls.values()
    if any("search" in name or name in ("web_fetch", "knowledge_query") for name in tools):
        return "search"
    if any(name.startswith("meme_") for name in tools):
        return "meme"
    if "update_plan" in tools:
        return "plan"
    if tools:
        return "build"
    if app.subagents.running:
        return "laptop"
    for actor in app.runtime.actors.values():
        if actor.current and not actor.current.done():
            return "chat" if actor.context and actor.context.mode == "chat" else "think"
    return "watch" if app.watch.running else "idle"


async def forward_pet(app, enabled):
    # Sample in-memory activity only while enabled. Refresh long clips so a
    # stalled backend cannot leave the pet working indefinitely.
    previous = None
    refresh = 0
    while True:
        await enabled.wait()
        clip = pet_clip(app)
        if clip != previous or time.monotonic() >= refresh:
            report(petClip=clip)
            previous = clip
            refresh = time.monotonic() + 2
        await asyncio.sleep(0.25)


def pet_text(text):
    lines = [line.strip() for line in text[:256].splitlines() if line.strip()]
    preview = "\n".join(lines[:2])
    if preview and (len(lines) > 2 or len(preview) > 96 or len(text) > 256):
        return preview[:95].rstrip() + "\u2026"
    return preview


async def forward_notifications(events, pet_enabled, runtime):
    previews = {}
    speech_previews = {}
    while True:
        event = await events.get()
        kind = event["kind"]
        if kind == "stt_status":
            report(sttStatus={key: value for key, value in event.items() if key != "kind"})
        elif kind == "tts_status":
            report(ttsStatus={key: value for key, value in event.items() if key != "kind"})
        elif kind == "web_task_finished":
            session, turn = event["session"], event["id"]
            previews.pop((session, turn), None)
            speech_previews.pop((session, turn), None)
            text = pet_text(event.get("text", "")) if pet_enabled.is_set() else ""
            report(taskFinished=event["status"], session=session, id=turn, text=text)
        elif pet_enabled.is_set() and kind in {"chat_reply", "chat_reply_end"}:
            session, turn = event["session"], event["turn"]
            key = (session, turn)
            start = event["answer_start"]
            tts = runtime.config.value.tts
            if tts.enabled and tts.auto_play != "off":
                key = (session, turn)
                ended = kind == "chat_reply_end"
                if start is None or (ended and not event["committed"]):
                    speech_previews.pop(key, None)
                    report(petSpeech={"session": session, "id": event["id"], "discard": True})
                elif ended:
                    item = speech_previews.pop(key, None)
                    final = event.get("text", "")[start:start + 12000]
                    if final or item and item["id"] == event["id"]:
                        report(petSpeech={
                            "session": session, "id": event["id"],
                            "text": final or item["text"], "done": True,
                        })
                else:
                    if len(speech_previews) >= 128:
                        speech_previews.pop(next(iter(speech_previews)))
                    item = {"session": session, "id": event["id"], "text": event["text"][start:start + 12000]}
                    speech_previews[key] = item
                    report(petSpeech=item)
            if start is None or (kind == "chat_reply_end" and not event["committed"]):
                if previews.pop(key, None):
                    report(petOutput={"session": session, "id": turn, "text": ""})
            elif kind == "chat_reply":
                text = pet_text(event["text"][start:start + 256])
                if text and text != previews.get(key):
                    previews[key] = text
                    report(petOutput={"session": session, "id": turn, "text": text})


def serve(home, port):
    import uvicorn
    from double_alt import watch_double_alt

    from shiritaibot.web import create_app

    restart = False

    def request_restart():
        nonlocal restart
        restart = True
        server.should_exit = True

    class DesktopServer(uvicorn.Server):
        async def startup(self, sockets=None):
            await super().startup(sockets=sockets)
            if self.started:
                report(port=listener.getsockname()[1])

        async def serve(self, sockets=None):
            loop = asyncio.get_running_loop()
            pet_enabled = asyncio.Event()
            double_alt = None

            def set_double_alt(enabled):
                nonlocal double_alt
                if double_alt:
                    double_alt.cancel()
                double_alt = asyncio.create_task(watch_double_alt(report)) if enabled else None

            def watch_host():
                while command := os.read(sys.stdin.fileno(), 4096):
                    for byte in command:
                        if byte == ord("r"):
                            loop.call_soon_threadsafe(request_restart)
                        elif byte in b"01":
                            loop.call_soon_threadsafe(pet_enabled.set if byte == ord("1") else pet_enabled.clear)
                        elif byte in b"ax":
                            loop.call_soon_threadsafe(set_double_alt, byte == ord("a"))
                try:
                    loop.call_soon_threadsafe(setattr, self, "should_exit", True)
                except RuntimeError:
                    pass

            threading.Thread(target=watch_host, daemon=True).start()
            bus = api.state.runtime.bus
            events = asyncio.Queue(maxsize=64)
            bus.subscribers.add(events)

            notifications = asyncio.create_task(forward_notifications(events, pet_enabled, api.state.runtime))
            pet = asyncio.create_task(forward_pet(api.state.runtime, pet_enabled))
            try:
                await super().serve(sockets=sockets)
            finally:
                bus.subscribers.discard(events)
                set_double_alt(False)
                notifications.cancel()
                pet.cancel()
                await asyncio.gather(notifications, pet, return_exceptions=True)

    api = create_app(home, request_restart=request_restart, desktop=True)
    config = uvicorn.Config(
        api,
        host="127.0.0.1",
        port=port,
        access_log=False,
        timeout_graceful_shutdown=10,
    )
    server = DesktopServer(config)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        if os.name == "nt":
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", port))
        server.run(sockets=[listener])
    return 75 if restart else (0 if server.started else 1)


if __name__ == "__main__":
    command, *args = sys.argv[1:]
    if command == "check":
        bootstrap_environment()
    elif command == "prepare":
        sys.exit(asyncio.run(prepare_until_closed(Path(args[0]), bootstrap_environment())))
    elif command == "serve":
        sys.exit(serve(Path(args[0]), int(args[1])))
