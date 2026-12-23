"""Single-site browser with a fresh profile, no bot credentials and no local network."""

from __future__ import annotations

import asyncio
import json
import mimetypes
import os
import shutil
import sys
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from urllib.parse import urljoin

import httpx

from shiritaibot.watch.probes import public_addresses

from .plan import (
    APPEARANCE,
    DIRECTIONS,
    HEIGHT,
    MAX_CONTROLS,
    PREVIEW,
    STREAM_CHECKS,
    WIDTH,
    Halt,
    Plan,
    Stale,
)
from .stream import box, contains, visible

try:
    # Optional dependency. Keep the real API types when the cua extra is present.
    from playwright.async_api import Error, JSHandle, Page, Route, async_playwright  # pyright: ignore[reportMissingImports]

    BrowserError = Error
except ImportError:
    async_playwright = None

    class _Unavailable(Exception):
        pass

    BrowserError = _Unavailable

DIST = Path(__file__).resolve().parents[3] / "web" / "dist"
OBSERVE = Path(__file__).with_name("observe.js").read_text(encoding="utf-8")
MAX_TRANSFER = 32 * 1024 * 1024


def executable() -> str | None:
    """Use a system browser if installed, otherwise Playwright's own Chromium."""
    if explicit := os.getenv("SHIRITAIBOT_CHROMIUM"):
        return explicit
    for name in ("chromium", "chromium-browser", "google-chrome", "msedge"):
        if path := shutil.which(name):
            return path
    paths: list[Path] = []
    if sys.platform == "win32":
        for var in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
            if base := os.getenv(var):
                paths.extend(
                    [
                        Path(base) / "Microsoft/Edge/Application/msedge.exe",
                        Path(base) / "Google/Chrome/Application/chrome.exe",
                    ]
                )
    elif sys.platform == "darwin":
        for app in ("Google Chrome", "Microsoft Edge", "Chromium"):
            paths.append(Path(f"/Applications/{app}.app/Contents/MacOS/{app}"))
    return next((str(p) for p in paths if p.is_file()), None)


class Site:
    """Deny browser networking. Fulfil each allowed request against one pinned origin."""

    def __init__(self, plan: Plan, client: httpx.AsyncClient):
        self.plan = plan
        self.origin = plan.origin
        self.client = client
        self.host = httpx.URL(self.origin).raw_host.decode()
        self.address = ""
        self.remaining = MAX_TRANSFER
        self.requests = 0
        self.blocked = 0
        self.document_error = ""

    async def prepare(self):
        if self.origin == PREVIEW:
            if not (DIST / "index.html").exists():
                raise Halt("build")
            return
        # Hosts using a local DNS proxy's fake-IP pool require an explicit host list.
        names = os.getenv("SHIRITAIBOT_CUA_FAKE_IP_HOSTS", "").split(",")
        try:
            ips = await public_addresses(httpx.URL(self.origin), {"allow_hosts": names}, False)
        except (ValueError, OSError) as exc:
            raise Halt("address") from exc
        self.address = str(min(ips, key=lambda ip: ip.version))

    def accepts(self, url: httpx.URL) -> bool:
        return (
            url.scheme == "https"
            and url.raw_host.decode() == self.host
            and not url.userinfo
            and url.port is None
        )

    async def handle(self, route: Route) -> None:
        request = route.request
        try:
            url = httpx.URL(request.url)
            if (
                not self.accepts(url)
                or request.method not in {"GET", "HEAD"}
                or request.resource_type in {"websocket", "media", "eventsource"}
            ):
                raise Halt("outside")
            self.requests += 1
            if self.requests > 300 or self.remaining <= 0:
                raise Halt("transfer")
            if self.origin == PREVIEW:
                relative = url.path.lstrip("/") or "index.html"
                path = (DIST / relative).resolve()
                if not path.is_relative_to(DIST) or not path.is_file():
                    raise Halt("outside")
                body = await asyncio.to_thread(path.read_bytes)
                headers = {
                    "content-type": mimetypes.guess_type(path)[0] or "application/octet-stream"
                }
                status = 200
                self.remaining -= len(body)
            else:
                status, headers, body = await self.fetch(url, route)
            if request.resource_type == "document" and status >= 400:
                raise Halt("navigation")
            await route.fulfill(status=status, headers=headers, body=body)
        except BrowserError:
            return  # Page was disposed while the request was in flight.
        except (Halt, ValueError, OSError, httpx.HTTPError, httpx.InvalidURL) as exc:
            self.blocked += 1
            if request.resource_type == "document" and request.frame.parent_frame is None:
                self.document_error = str(exc) if isinstance(exc, Halt) else "navigation"
            with suppress(BrowserError):
                await route.abort("blockedbyclient")

    async def fetch(self, url: httpx.URL, route: Route) -> tuple[int, dict, bytes]:
        # No browser cookies, Authorization, proxy credentials or client-provided Host.
        request = route.request
        headers = {
            "host": self.host,
            "accept": request.headers.get("accept", "*/*"),
            "accept-encoding": "identity",
            "user-agent": request.headers.get("user-agent", ""),
        }
        async with self.client.stream(
            request.method,
            url.copy_with(host=self.address),
            headers=headers,
            extensions={"sni_hostname": self.host},
        ) as response:
            outgoing = {
                key: value
                for key, value in response.headers.items()
                if key
                in {
                    "content-type",
                    "content-security-policy",
                    "x-content-type-options",
                    "content-disposition",
                    "x-frame-options",
                    "referrer-policy",
                }
            }
            if response.is_redirect:
                target = httpx.URL(urljoin(str(url), response.headers.get("location", "")))
                if not self.accepts(target):
                    raise Halt("outside")
                outgoing["location"] = str(target)
            if "attachment" in outgoing.get("content-disposition", "").lower():
                raise Halt("outside")
            content = bytearray()
            async for chunk in response.aiter_bytes(65536):
                self.remaining -= len(chunk)
                if self.remaining < 0 or len(content) + len(chunk) > 8 * 1024 * 1024:
                    raise Halt("transfer")
                content.extend(chunk)
            return response.status_code, outgoing, bytes(content)


class Browser:
    def __init__(self, site: Site, page: Page):
        self.site = site
        self.workflow = bool(site.plan.workflow)
        self.page = page
        self.frame: JSHandle | None = None
        self.editor: JSHandle | None = None
        self.input_started = False
        self.snapshot: dict | None = None
        self.next_scan = 0.0
        self.url = ""
        self.can_go_back = False
        self.captures = self.native_reads = 0
        self.notifications = self.fallbacks = 0
        self.region = site.plan.region
        self.navigation = asyncio.Event()
        self.committed = asyncio.Event()
        self.page.on("request", self._request)
        self.page.on("framenavigated", self._commit)

    def _commit(self, frame):
        if frame == self.page.main_frame:
            self.committed.set()

    def _request(self, request):
        if request.is_navigation_request() and request.frame == self.page.main_frame:
            self.navigation.set()

    def check(self) -> None:
        if self.site.document_error:
            raise Halt(self.site.document_error)
        if self.page.is_closed() or not self.site.accepts(httpx.URL(self.page.url)):
            raise Halt("outside")

    async def settle(self):
        await asyncio.sleep(0.15)
        await self.page.wait_for_load_state("domcontentloaded")
        self.check()
        if self.site.origin == PREVIEW:
            await self.page.locator("[data-cua-theme]").first.wait_for(state="visible")

    def scan_options(self, *, watch=False):
        plan = self.site.plan
        return {
            "limit": MAX_CONTROLS,
            "preview": self.site.origin == PREVIEW,
            "watch": watch,
            "stream": plan.directional
            or self.region != "full"
            or plan.verify.check in STREAM_CHECKS,
            "directional": plan.directional,
            "workflow": self.workflow,
        }

    async def observe(self) -> tuple[dict, bytes]:
        self.check()
        self.native_reads += 1
        if self.frame:
            with suppress(BrowserError):
                await self.frame.evaluate("f => f.close()")
            await self.frame.dispose()
        self.url = self.page.url
        try:
            frame = await self.page.evaluate_handle(OBSERVE, self.scan_options(watch=True))
            self.frame = frame
            # Transfer a single JSON string rather than encoding every field
            # of a large control tree through the JSHandle value protocol.
            snapshot = json.loads(
                await frame.evaluate("frame => JSON.stringify(frame.snapshot)")
            )
        except (BrowserError, ValueError, TypeError) as exc:
            self.check()
            raise Stale from exc
        if self.url != self.page.url:
            raise Stale
        self.snapshot = snapshot
        self.next_scan = asyncio.get_running_loop().time() + 0.8
        return snapshot, b""

    async def wait_update(self, interval=0.16) -> bool:
        """Wait in the document. No host binding, selector or event payload."""
        self.check()
        if not self.frame or self.url != self.page.url:
            return True
        clock = asyncio.get_running_loop().time
        delay = min(interval, self.next_scan - clock())
        try:
            if delay > 0:
                async with asyncio.timeout(delay + 0.1):
                    changed = await self.frame.evaluate(
                        "(f, ms) => f.wait(ms)", max(1, round(delay * 1000))
                    )
                if changed:
                    self.notifications += 1
                    return True
        except (TimeoutError, BrowserError):
            return True
        if clock() >= self.next_scan or self.page.url != self.url:
            self.fallbacks += 1
            return True
        return False

    async def check_stream(self, state: dict) -> None:
        """Read without disposing or replacing the references bound to the proposal."""
        self.check()
        if self.page.url != self.url:
            raise Stale
        self.native_reads += 1
        try:
            payload = await self.page.evaluate(
                f"args => JSON.stringify(({OBSERVE})(args).snapshot)",
                self.scan_options(),
            )
            fresh = json.loads(payload)
        except (BrowserError, ValueError, TypeError) as exc:
            self.check()
            raise Stale from exc
        if self.relevant(fresh) != self.relevant(state):
            raise Stale
        self.next_scan = asyncio.get_running_loop().time() + 0.8

    def relevant(self, view):
        rect = box(self.region, (WIDTH, HEIGHT))
        controls = [item for item in view["controls"] if visible(item, rect)]
        text = (
            view["text"]
            if self.region == "full"
            else (self.site.plan.verify.expected in view["text"],)
        )
        positions = [(p, s) for p, s in view.get("spans", []) if contains(rect, p)]
        return (
            view["title"],
            view["path"],
            controls,
            text,
            self.site.plan.allow.require_text in view.get("context", "").splitlines(),
            view["scroll"],
            positions,
            view.get("pageKeys"),
            view.get("modal"),
            view.get("overflow"),
        )

    async def screenshot(self) -> bytes:
        """The text and Choice paths need no screenshot, even when vision is configured."""
        if not self.site.plan.can_capture:
            raise Halt("native")
        self.check()
        if self.url != self.page.url or not self.frame:
            raise Stale
        try:
            self.captures += 1
            return await self.page.screenshot(
                type="jpeg",
                quality=72,
                timeout=5000,
                caret="hide",
                mask=[
                    self.page.locator(
                        "input[type=password],input[autocomplete^=cc-],input[autocomplete=one-time-code]"
                    )
                ],
            )
        except BrowserError as exc:
            self.check()
            raise Stale from exc

    async def filled(self, value: str) -> bool:
        """Check only the authorized literal. Never export other editor values."""
        if not self.frame or not self.editor or self.url != self.page.url:
            return False
        try:
            return await self.frame.evaluate("(f, args) => f.filled(...args)", [self.editor, value])
        except BrowserError:
            self.check()
            return False

    async def perform(self, action: dict, guard) -> None:
        self.input_started = False
        self.check()
        if self.navigation.is_set() and not self.committed.is_set():
            raise Stale
        if self.url != self.page.url or self.frame is None or self.snapshot is None:
            raise Stale
        if action["action"] not in self.site.plan.allow.actions:
            raise Halt("invalid")
        if action["action"] == "hotkey" and (
            action.get("value") not in DIRECTIONS
            or action["value"] not in self.site.plan.allow.hotkeys
            or not self.snapshot.get("pageKeys")
            or action.get("index", -1) != -1
            or action.get("point") is not None
        ):
            raise Halt("invalid")
        if action["action"] not in {"wait", "back"}:
            await self.check_stream(self.snapshot)
        if self.workflow and action["action"] == "fill":
            if self.editor:
                await self.editor.dispose()
            self.editor = await self.frame.evaluate_handle("(f, i) => f.editor(i)", action["index"])
        self.navigation.clear()
        self.committed.clear()
        # No await between the stop/epoch gate and dispatch of this frame's sole input.
        guard()
        if action["action"] == "wait":
            await self.wait_update(0.6)
            return
        elif action["action"] == "back":
            self.input_started = True
            await self.page.go_back(wait_until="domcontentloaded")
            self.can_go_back = False
        else:
            try:
                self.input_started = True
                accepted = await self.frame.evaluate("(frame, args) => frame.perform(args)", action)
            except BrowserError as exc:
                # An interrupted navigation may already have taken effect. Never replay it.
                raise Halt("interrupted") from exc
            if not accepted:
                self.input_started = False
                raise Stale
            if action["action"] == "hotkey":
                self.check()
                if self.page.url != self.url or self.navigation.is_set():
                    raise Stale
                guard()
                try:
                    await self.page.keyboard.press("Arrow" + action["value"].capitalize())
                except BrowserError as exc:
                    raise Halt("interrupted") from exc
            if action["action"] in {"click", "fill", "select"} or self.navigation.is_set():
                # DOM events may return before a new document commits.
                # Avoid sending a second input to the old page.
                if self.workflow:
                    await self.wait_update(0.12)
                else:
                    with suppress(TimeoutError):
                        async with asyncio.timeout(0.12):
                            await self.navigation.wait()
                if self.navigation.is_set():
                    try:
                        async with asyncio.timeout(12):
                            await self.committed.wait()
                    except TimeoutError as exc:
                        raise Halt(self.site.document_error or "navigation") from exc
        if self.workflow and not self.navigation.is_set():
            self.check()
        else:
            await self.settle()
        if self.url != self.page.url and action["action"] in {"click", "fill", "select"}:
            self.can_go_back = True

    async def reload(self, guard) -> None:
        self.check()
        guard()
        await self.page.reload(wait_until="domcontentloaded")
        await self.settle()


@asynccontextmanager
async def open_browser(plan: Plan, locale: str):
    if async_playwright is None:
        raise Halt("dependencies")
    async with httpx.AsyncClient(trust_env=False, timeout=12) as client:
        site = Site(plan, client)
        await site.prepare()
        async with async_playwright() as playwright:
            try:
                browser = await playwright.chromium.launch(
                    headless=True,
                    env={
                        key: val
                        for key, val in os.environ.items()
                        if key.upper()
                        in {
                            "HOME",
                            "PATH",
                            "TEMP",
                            "TMP",
                            "TMPDIR",
                            "USERPROFILE",
                            "LOCALAPPDATA",
                            "SYSTEMROOT",
                            "WINDIR",
                            "LANG",
                            "LC_ALL",
                            "XDG_RUNTIME_DIR",
                        }
                    },
                    executable_path=executable(),
                    chromium_sandbox=sys.platform == "linux" and os.geteuid() != 0,
                    args=[
                        "--disable-background-networking",
                        "--disable-quic",
                        "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
                        "--proxy-server=http://blocked.invalid:9",
                        "--proxy-bypass-list=<-loopback>",
                        "--host-resolver-rules=MAP * ~NOTFOUND",
                    ],
                )
            except BrowserError as exc:
                raise Halt("browser") from exc
            try:
                context = await browser.new_context(
                    viewport={"width": WIDTH, "height": HEIGHT},
                    locale=locale,
                    accept_downloads=False,
                    service_workers="block",
                    color_scheme="dark",
                    reduced_motion="reduce",
                )
                context.set_default_timeout(12000)
                await context.route("**/*", site.handle)
                await context.route_web_socket("**/*", lambda ws: ws.close())
                page = await context.new_page()
                context.on("page", lambda popup: popup.close())
                session = Browser(site, page)
                try:
                    if plan.target.url == APPEARANCE:
                        await page.add_init_script(
                            "localStorage.setItem('shiritaibot.ui-language', '"
                            + ("en" if locale == "en" else "zh-CN")
                            + "')"
                        )
                    await page.goto(
                        PREVIEW if plan.target.url == APPEARANCE else plan.target.url,
                        wait_until="domcontentloaded",
                    )
                    await session.settle()
                    yield session
                except BrowserError as exc:
                    raise Halt(site.document_error or "navigation") from exc
            finally:
                with suppress(BrowserError):
                    await browser.close()
