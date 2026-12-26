"""One selected application window. Read first, validate again at the OS input boundary."""

from __future__ import annotations

import asyncio
import io
import re
from contextlib import asynccontextmanager, nullcontext

from PIL import Image, ImageChops

from shiritaibot.core.text import redact_secrets

from . import loading
from .grounding import Match, check_overlap, pixel_label, static_label, widget
from .icons import shapes
from .options import RISK, editable_focus, ocr_label
from .perception import ROWS, Attention, ResultRows, foreground_view, view_title
from .plan import (
    MAX_CONTROLS,
    POINTER,
    STREAM_CHECKS,
    WIDGET_CHECKS,
    Halt,
    Plan,
    Refresh,
    Stale,
)
from .platforms import Driver, Window, connect
from .readers import NativeReader, read_text
from .stream import box, contains, visible
from .visual import (
    FieldHints,
    WindowMotion,
    activity_mark,
    blinking_hint,
    caret_appeared,
    extra_labels,
    hint_id,
    placeholder,
    read_back,
    same_editor,
)

PRIVATE = re.compile(
    r"password|passcode|one.time code|api[ _-]?key|secret key|security code|"
    r"密码|验证码|私钥|密钥|支付口令|恢复短语",  # i18n: ok
    re.I,
)


def encode(frame: Image.Image, *, jpeg=True) -> tuple[Image.Image, bytes]:
    image = frame.convert("RGB")
    image.thumbnail((1440, 960), Image.Resampling.LANCZOS)
    if not jpeg:
        return image, b""
    data = io.BytesIO()
    image.save(data, format="JPEG", quality=88)
    return image, data.getvalue()


def changed(previous: Image.Image, current: Image.Image, point: tuple[int, int] | None) -> bool:
    if previous.size != current.size:
        return True
    # Ignore a small blinking caret. A changed target or major screen change invalidates
    # the decision even if the OS recycled the same title and window handle.
    diff = ImageChops.difference(previous, current).convert("L")
    if point:
        x, y = point
        if sum(diff.crop((x - 45, y - 20, x + 45, y + 20)).histogram()[28:]) > 44:
            return True
    return sum(diff.histogram()[28:]) > max(60, previous.width * previous.height // 1000)


def moving_background(
    earlier: Image.Image, before: Image.Image, current: Image.Image, point
) -> bool:
    """Reject novel changes or any target movement, ignoring already animated tiles."""
    if before.size != current.size or earlier.size != before.size:
        return True
    x, y = point
    patch = (x - 48, y - 20, x + 48, y + 20)
    delta = ImageChops.difference(before, current).convert("L")
    if sum(delta.crop(patch).histogram()[27:]) > 36:
        return True
    grid = ((before.width + 15) // 16, (before.height + 15) // 16)
    motion = ImageChops.difference(earlier, before).convert("L").resize(grid, Image.Resampling.BOX)
    fresh = delta.resize(grid, Image.Resampling.BOX)
    # Widespread movement cannot be distinguished from navigation.
    if sum(motion.histogram()[8:]) * 3 > grid[0] * grid[1]:
        return True
    mask = motion.point([0] * 8 + [255] * 248)
    novel = ImageChops.subtract(fresh, mask)
    return sum(novel.histogram()[17:]) > max(4, grid[0] * grid[1] // 300)


def target(windows: list[Window], title: str) -> Window:
    name = title.casefold()
    matches = [w for w in windows if w.title.casefold() == name]
    if not matches:
        matches = [w for w in windows if name in w.title.casefold()]
    if not matches:
        raise Halt("window")
    if len(matches) > 1:
        raise Halt("ambiguous")
    return matches[0]


class Desktop:
    can_go_back = False

    def __init__(self, plan: Plan, locale: str, driver: Driver):
        self.plan, self.locale, self.driver = plan, locale, driver
        self.workflow = bool(plan.workflow)
        self.echo_buttons = plan.echo_buttons
        self.passive = False
        self.bound: Window | None = None
        self.expected_identity: tuple[int, int] | None = None
        self.frame: Image.Image | None = None
        self.cursor: tuple[int, int] | None = None
        self.controls: list[dict] = []
        self.tree: dict = {}
        self.native = NativeReader(spatial=plan.directional)
        self.native.background = (
            self.native.source == "atspi"
            and not plan.workflow
            and plan.read_only
            and plan.verify.check not in STREAM_CHECKS
            and plan.target.window not in {"active", "list"}
            and (not plan.can_capture or plan.verify.check in {"controls", "window"})
        )
        self.reader_lock = asyncio.Lock()
        self.region = plan.region
        self.settle_until = 0.0
        self.captures = self.native_reads = 0
        self.ocr_reads = 0
        self.loading_seconds = 0.0
        self.loading_frames = 0
        self.loading_checked = False
        self.progress_uncertain = False
        self.previous_hints: FieldHints | None = None
        self.next_hints: FieldHints | None = None
        self.visual_bounds: list[int] | None = None
        self.hint_reused = False
        self.animation: Image.Image | None = None
        self.motion: WindowMotion | None = None
        self.motion_frames = 0
        self.choice_labels: frozenset[str] = frozenset()
        self.result_rows: ResultRows | None = None
        self.previous_check = ""
        self.scoped_updates = self.relocations = 0
        self.strict_review = False
        self.native_seconds = 0.0
        self.native_profile: dict[str, tuple[int, float]] = {}
        self.observed_at = 0.0
        self.fallbacks = 0
        self.last_native = False
        self.stop_cause = ""
        self.pending_fill: str | None = None
        self.clicked_editor: dict | None = None
        self.acted = False
        self.input_started = False
        self.verify_only = False
        self.label: Match | None = None

    def takeover(self, *, dragging: bool = False) -> None:
        if self.cursor is None or self.verify_only:
            return
        if self.cursor != self.driver.pointer():
            self.stop_cause = "pointer_moved"
            raise Halt("takeover")
        if self.driver.input_down(dragging=dragging):
            self.stop_cause = "input_held"
            raise Halt("takeover")

    def check(self) -> Window:
        try:
            if self.native.background:
                if not self.bound or self.bound not in self.driver.windows():
                    self.stop_cause = "window_changed"
                    raise Halt("focus")
                win = self.bound
            else:
                win = self.driver.active()
        except Halt:
            self.stop_cause = self.stop_cause or "focus_unavailable"
            raise
        if not self.bound or win.identity != self.bound.identity:
            self.stop_cause = "active_window_changed"
            raise Halt("focus")
        if (
            self.plan.allow.ordered_arrows
            and win.title.casefold() != self.plan.target.window.casefold()
        ):
            self.stop_cause = "window_changed"
            raise Halt("focus")
        if min(win.width, win.height) < 30 or win.width * win.height > 24_000_000:
            raise Halt("capture")
        if PRIVATE.search(win.title) or redact_secrets(win.title) != win.title:
            raise Halt("private")
        return win

    async def prepare(self, guard):
        guard()
        if self.plan.target.window == "list":
            return
        if self.plan.allow.actions or any(s.op != "wait" for s in self.plan.workflow):
            self.cursor = self.driver.pointer()
            self.takeover()
        win = (
            self.driver.active()
            if self.plan.target.window == "active"
            else target(self.driver.windows(), self.plan.target.window)
        )
        if self.expected_identity and win.identity != self.expected_identity:
            self.stop_cause = "window_changed"
            raise Halt("focus")
        if (
            self.plan.allow.ordered_arrows
            and win.title.casefold() != self.plan.target.window.casefold()
        ):
            raise Halt("window")
        if PRIVATE.search(win.title):
            raise Halt("private")
        self.bound = win
        if self.passive and not self.plan.read_only:
            raise Halt("invalid")
        if not self.native.background and not self.passive and self.plan.target.window != "active":
            await self.activate(win, guard)
            return
        self.takeover()
        self.check()

    async def wait_release(self, guard):
        # Both the tool authorization and a later action review can be
        # clicked on this machine, with the button still down on return.
        clock = asyncio.get_running_loop().time
        until = clock() + 1.5
        still = clock()
        pointer = self.driver.pointer()
        while True:
            guard()
            current = self.driver.pointer()
            if current != pointer or self.driver.input_down():
                pointer, still = current, clock()
            elif clock() - still >= 0.20:
                break
            if clock() >= until:
                self.stop_cause = "input_busy_after_approval"
                raise Halt("takeover")
            await asyncio.sleep(0.04)
        self.cursor = pointer
        self.takeover()

    async def after_approval(self, guard):
        self.strict_review = True
        await self.wait_release(guard)
        win = self.bound
        if not win or win not in self.driver.windows():
            self.stop_cause = "window_changed"
            raise Halt("focus")
        await self.activate(win, guard)
        if self.check() != win:
            raise Stale

    async def activate(self, win: Window, guard):
        # Issue a single request. A window manager can report the old
        # foreground window briefly while it transfers keyboard focus.
        guard()
        try:
            current = self.driver.active()
        except Halt:
            current = None
        if not current or win.identity != current.identity:
            self.driver.activate(win)
            for _ in range(12):
                await asyncio.sleep(0.04)
                guard()
                self.takeover()
                try:
                    if self.driver.active().identity == win.identity:
                        break
                except Halt:
                    continue
        self.takeover()
        self.check()

    async def _read(self, win: Window, point=None, *, phase="observe") -> dict:
        self.native_reads += 1
        async with self.reader_lock:
            clock = asyncio.get_running_loop().time
            start = clock()
            try:
                tree = await self.native.read(win, point)
            finally:
                elapsed = clock() - start
                self.native_seconds += elapsed
                count, total = self.native_profile.get(phase, (0, 0.0))
                self.native_profile[phase] = count + 1, total + elapsed
        self.takeover()
        if win != self.check():
            raise Stale
        if tree and self._private(tree):
            raise Halt("private")
        if tree:
            tree = foreground_view(tree)
            self._track_editor(tree)
        return tree

    def _track_editor(self, tree: dict):
        # Chromium may drop the placeholder (and thus the accessible name)
        # when a text field receives focus. A click only binds the very same
        # native input in this attempt, never another field in the same pane.
        if tree.get("reader") != "atspi" or tree.get("overflow") or tree.get("modal"):
            return
        field = editable_focus(tree["controls"])
        if not field or field["role"] != "entry" or field["name"]:
            return
        native_id = field.get("id", "")
        if not re.fullmatch(r"/org/a11y/atspi/accessible/[0-9]+", native_id):
            return
        old = self.clicked_editor
        if old:
            if any(field.get(k) != old.get(k) for k in ("id", "role", "area")):
                raise Halt("focus")
            if old["bounds"] != field["bounds"]:
                # An inline clear button can resize the editor after typing.
                # Only the original, exact echo can update the geometry.
                # A workflow then has to verify the field before proceeding.
                x, y, _, h = old["bounds"]
                tx, ty, _, th = field["bounds"]
                if not (
                    (x, y, h) == (tx, ty, th)
                    and (self.verify_only or self.workflow)
                    and self.pending_fill == native_id
                    and sum(c.get("id") == native_id for c in tree["controls"]) == 1
                    and field.get("value") == self.plan.allow.fill
                    and field["value"]
                ):
                    raise Halt("focus")
                self.clicked_editor = {**old, "bounds": field["bounds"]}
            if any(c["name"] == old["name"] for c in tree["controls"]):
                raise Halt("ambiguous")
            field["name"] = old["name"]
        else:
            field["name"] = "@entry-" + native_id.rsplit("/", 1)[1]

    @staticmethod
    def _private(tree: dict) -> bool:
        # Also inspect labels and groups missing from the visible text excerpt.
        parts = list(tree["text"])
        for item in tree["controls"]:
            parts.extend([item["name"], item["area"]])
        text = "\n".join(parts)
        return bool(PRIVATE.search(text) or redact_secrets(text) != text)

    def _pixels(self, win: Window) -> Image.Image:
        if not self.plan.can_capture:
            raise Halt("native")
        self.takeover()
        if self.check() != win:
            raise Stale
        self.captures += 1
        return self.driver.capture(win)

    async def _capture(self, win: Window, *, jpeg=False) -> tuple[Image.Image, bytes]:
        result = await asyncio.to_thread(encode, self._pixels(win), jpeg=jpeg)
        self.takeover()
        if self.check() != win:
            raise Stale
        return result

    async def screenshot(self) -> bytes:
        if not self.bound or not self.tree:
            raise Stale
        await self._recheck(self.bound, self.tree)
        self.frame, image = await self._capture(self.bound, jpeg=True)
        return image

    def attention(self, win: Window) -> Attention | None:
        allow = self.plan.allow
        # A key sequence depends on the editor, the entire keypad and its
        # original prefix even for the very first input. Never limit the
        # pre-click check to one visible key.
        if (
            RISK.search(win.title)
            or getattr(self, "strict_review", False)
            or getattr(self, "echo_buttons", False)
        ):
            return None
        if getattr(self, "previous_check", "") and not getattr(self, "result_rows", None):
            # Generic multi-step guards can depend on any previous control.
            # Only the query picker has a smaller, explicit dependency set.
            return None
        if labels := getattr(self, "choice_labels", None):
            return Attention(
                labels,
                rect=box(self.region, (win.width, win.height)) if self.region != "full" else None,
                results=getattr(self, "result_rows", None),
            )
        if (
            not allow.control
            or self.plan.verify.check not in {"transition", "field", "selected", "control", "text"}
            or not set(allow.actions) <= {"click", "fill", "right_click"}
        ):
            return None
        rect = (
            box(self.plan.region, (win.width, win.height)) if self.plan.region != "full" else None
        )
        return Attention(frozenset([allow.control]), allow.area, rect)

    def _stable_target(self, win: Window, old: dict, fresh: dict, *, follow=False) -> bool:
        scope = self.attention(win)
        if scope is None:
            return False
        before = scope.project(old, self.plan, follow=follow)
        return before is not None and before == scope.project(fresh, self.plan, follow=follow)

    async def _recheck(
        self, win: Window, tree: dict, point=None, index=-1, *, follow=False, phase="recheck"
    ):
        fresh = await self._read(win, point, phase=phase)
        if not fresh:
            raise Stale
        if self._relevant(win, fresh) != self._relevant(win, tree):
            if not self._stable_target(win, tree, fresh, follow=follow):
                # Don't let the outer stale-frame retry bind a replacement
                # with the same caption, even after the list has quieted.
                scope = self.attention(win)
                if scope and scope.project(tree, self.plan) is not None:
                    raise Halt("stale")
                raise Stale
            self.scoped_updates += 1
        if point is not None and index >= 0:
            if (
                len(fresh["hit"]) != 1
                or fresh["controls"][fresh["hit"][0]] != tree["controls"][index]
            ):
                raise Halt("occluded")
        if point is not None and self.label and self.label.point:
            check_overlap(fresh, self.label.point)
            if fresh["hit"] or (
                self.label.source == "native_label"
                and self.label.line not in fresh.get("label_hits", [])
            ):
                raise Halt("occluded")
        return fresh

    @staticmethod
    def spans(tree: dict, *, widgets=True) -> list:
        covered = set(tree.get("covered", ()))
        if not widgets:
            covered.update(tree.get("widget_text", ()))
        return [
            span
            for i, span in enumerate(zip(tree["centers"], tree["text"], strict=True))
            if i not in covered
        ]

    @staticmethod
    def context(tree: dict) -> str:
        """Preserve independent labels, including a title repeated in a result list."""
        exclude = set(tree.get("covered", ())) | set(tree["widget_text"])
        lines = [line for i, line in enumerate(tree["text"]) if i not in exclude]
        if title := Desktop.conversation_title(tree):
            lines.append(title)
        return "\n".join(lines)

    conversation_title = staticmethod(view_title)

    def _relevant(self, win: Window, tree: dict):
        state = {**tree, "size": (win.width, win.height), "text": "\n".join(tree["text"])}
        if "widget_text" in tree:
            state["context"] = self.context(tree)
        if self.plan.allow.click_label:
            state["label_positions"] = tree.get("centers", [])
        if (
            self.plan.directional
            or self.region != "full"
            or self.plan.verify.check in STREAM_CHECKS
        ) and tree.get("centers"):
            state["spans"] = self.spans(
                tree,
                widgets=self.plan.directional
                or self.plan.verify.check == "observe"
                or self.plan.inspect_text,
            )
        return self.relevant(state)

    def relevant(self, state: dict):
        controls, labels = state["controls"], state["text"].splitlines()
        # Equal text in a different cell is a different navigation target.
        positions = state.get("spans", [])
        if self.region != "full":
            rect = box(self.region, state["size"])
            positions = [(p, s) for p, s in positions if contains(rect, p)]
            controls = [
                c for c in controls if visible(c, rect) or c["state"].get("focused") == "true"
            ]
            # Keep screen-wide identity and completion checks even when zoomed.
            labels = [
                s
                for s in labels
                if s == self.plan.allow.require_text
                or (self.plan.verify.expected and self.plan.verify.expected in s)
            ]
        return (
            state["reader"],
            state.get("title"),
            state["size"],
            controls,
            labels,
            self.plan.allow.require_text in state.get("context", "").splitlines(),
            positions,
            state.get("pageKeys"),
            state["overflow"],
            state.get("unlabeled", []),
            state.get("label_positions", []),
            state.get("modal", False),
        )

    async def check_stream(self, _state: dict) -> None:
        win = self.check()
        if win != self.bound:
            raise Stale
        if self.tree:
            await self._recheck(win, self.tree, follow=bool(self.choice_labels), phase="stream")
        if self.frame:
            current, _ = await self._capture(win)
            rect = box(self.region, self.frame.size)
            if changed(self.frame.crop(rect), current.crop(rect), None):
                raise Stale

    @property
    def notifications(self) -> int:
        return self.native.notifications

    async def wait_update(self, interval=0.16) -> bool:
        # An event is a hint to read, never evidence or permission to act.
        # Keep a timer for silent controls, visual surfaces and lost events.
        try:
            async with asyncio.timeout(interval):
                await self.native.changed.wait()
            self.native.changed.clear()
        except TimeoutError:
            self.fallbacks += 1
        self.takeover()
        self.check()
        return True

    async def local_lines(self, frame: Image.Image) -> list[tuple[str, list[int]]]:
        """Recognize one authorized tile, preserving the full frame coordinate system."""
        self.ocr_reads += 1
        tile = box(self.region, frame.size)
        lines = await read_text(frame.crop(tile), self.locale)
        for _, bounds in lines:
            bounds[0] += tile[0]
            bounds[1] += tile[1]
        text = "\n".join(s for s, _ in lines)
        if PRIVATE.search(text) or redact_secrets(text) != text:
            raise Halt("private")
        self.progress_uncertain = False
        if self.region == "full":
            count = len(lines)
            if await loading.cross_check(frame, lines):
                self.ocr_reads += 1
                self.progress_uncertain = len(lines) < count
        return lines

    async def track_motion(self, win: Window, frame: Image.Image):
        """Bound sampling to the lifetime of the local OCR job."""
        if not self.animation:
            return await self.local_lines(frame)
        self.motion = WindowMotion(self.animation, frame)
        reading = asyncio.create_task(self.local_lines(frame))
        try:
            while not reading.done() and self.motion.valid:
                await asyncio.wait({reading}, timeout=0.14)
                sample, _ = await self._capture(win)
                self.motion_frames += 1
                self.motion.add(sample)
            return await reading
        finally:
            reading.cancel()
            await asyncio.gather(reading, return_exceptions=True)

    async def focus_hint(self, win: Window, frame: Image.Image):
        """Track the visible insertion point while the local reader is working."""
        if self.region != "full":
            return None
        initial = frame
        deadline = asyncio.get_running_loop().time() + 1.2
        while asyncio.get_running_loop().time() < deadline:
            await asyncio.sleep(0.085)
            new, _ = await self._capture(win)
            previous, frame = frame, new
            if hit := await asyncio.to_thread(blinking_hint, previous, new):
                control, bounds, crop = hit
                line = await read_text(crop, self.locale, single_line=True)
                if len(line) == 1 and len(line[0][0]) >= 3 and not RISK.search(line[0][0]):
                    return control, bounds, line[0][0], activity_mark(initial, frame, bounds)
                return None
        return None

    async def visual_focus(self, before, bounds, guard):
        """Do not trust a click alone as proof of insertion focus."""
        win = self.check()
        if win != self.bound or not placeholder(before, bounds):
            raise Halt("editable")
        until = asyncio.get_running_loop().time() + 1.45
        first = None
        while asyncio.get_running_loop().time() < until:
            guard()
            current, _ = await self._capture(win)
            if changed(before, current, None):
                raise Halt("stale")
            if first is not None and caret_appeared(first, current, bounds):
                if not (
                    caret_appeared(before, current, bounds) or caret_appeared(before, first, bounds)
                ):
                    raise Halt("editable")
                self.frame = current
                self.visual_bounds = bounds
                return
            if first is None:
                first = current
            await asyncio.sleep(0.085)
        raise Halt("caret")

    async def settle_frame(self, win: Window, before: Image.Image, guard):
        """Coalesce loading and animation frames locally before invoking the reader."""
        clock = asyncio.get_running_loop().time
        deadline = clock() + 2.5
        previous = loading.thumbnail(before)
        quiet = 0
        moved = False
        while clock() < deadline:
            await asyncio.sleep(0.12)
            guard()
            sample = await asyncio.to_thread(loading.thumbnail, self._pixels(win))
            change = loading.difference(previous, sample)
            moved |= change > 90
            quiet = quiet + 1 if change < 130 else 0
            previous = sample
            if moved and quiet >= 2 and len(sample.getcolors() or ()) > 12:
                break
        self.settle_until = clock() + 3.0

    async def wait_loading(self, win: Window, frame: Image.Image, lines: list):
        """After one input, fold progress changes into a single fresh observation."""
        if not self.progress_uncertain and not loading.busy(lines):
            return frame, lines
        clock = asyncio.get_running_loop().time
        start = clock()
        deadline = start + min(40, self.plan.seconds - 4)
        origin = previous = loading.thumbnail(frame)
        # Progress can sit unchanged for seconds. Read only on a substantial
        # scene change or after a quiet interval, never for every tick.
        next_read, heartbeat = start + 4, start + 12
        quiet = 0
        try:
            while clock() < deadline:
                await asyncio.sleep(0.24)
                # Only the small luminance sample matters while waiting. A
                # full-size read below is always fresh and independently gated.
                sample = await asyncio.to_thread(loading.thumbnail, self._pixels(win))
                self.loading_frames += 1
                quiet = quiet + 1 if loading.difference(previous, sample) < 160 else 0
                previous = sample
                delta = loading.difference(origin, sample)
                if (
                    clock() < heartbeat
                    and (quiet < 2 or delta < 300)
                    and (clock() < next_read or delta < 24)
                ):
                    continue
                frame, _ = await self._capture(win)
                lines = await self.local_lines(frame)
                origin = loading.thumbnail(frame)
                if self.progress_uncertain or loading.busy(lines):
                    next_read, heartbeat = clock() + 5, clock() + 12
                    continue
                # Loading sometimes passes through a logo or a short caption
                # before mounting the interactive page. Give it a bounded grace.
                if len(lines) > 3:
                    return frame, lines
                next_read = heartbeat = clock() + 3
                if lines:
                    deadline = min(deadline, next_read + 1)
            frame, _ = await self._capture(win)
            lines = await self.local_lines(frame)
            if not lines or self.progress_uncertain or loading.busy(lines):
                raise Halt("unverified")
            return frame, lines
        finally:
            self.loading_seconds += clock() - start

    async def visual_readback(self, bounds, guard):
        win = self.check()
        if win != self.bound:
            raise Halt("focus")
        # OCR can mistake the blinking caret for a final letter. Re-read
        # changed pixels only, with a bounded wait for the other blink phase.
        x, y, w, h = bounds
        previous = None
        for delay in (0.09, 0.12, 0.13, 0.16, 0.22):
            await asyncio.sleep(delay)
            guard()
            frame, _ = await self._capture(win)
            right = min(frame.width, x + max(w + 9, (len(self.plan.allow.fill) + 1) * h))
            pixels = frame.crop(
                (max(0, x - 9), max(0, y - 9), right, min(y + h + 8, frame.height))
            ).tobytes()
            if pixels == previous:
                continue
            previous = pixels
            self.ocr_reads += 1
            if await read_back(frame, bounds, self.plan.allow.fill, self.locale):
                guard()
                if self.check() != win:
                    raise Halt("focus")
                return
        raise Halt("input_mismatch")

    async def visual_icons(self, win: Window, frame: Image.Image, lines: list):
        """A moving overlay may briefly hide a symbol. Retry a passive hint once."""
        icons = await asyncio.to_thread(shapes, frame, lines)
        if (
            not icons
            and 0 < len(lines) <= 5
            and not loading.busy(lines)
            and self.plan.verify.check == "observe"
        ):
            new, _ = await self._capture(win)
            if loading.difference(loading.thumbnail(frame), loading.thumbnail(new)) < 100:
                icons = await asyncio.to_thread(shapes, new, lines)
        return icons

    async def locate(self, state: dict, name: str, area: str = "") -> Match | None:
        """Stop at the first authoritative match, including a disabled control."""
        rect = box(self.region, state["size"])
        if self.plan.allow.click_label and state.get("modal"):
            raise Halt("handoff")
        if name.startswith("@icon-"):
            # Reserved handles cannot be forged by a label or a text node.
            # The geometry comes from this observation only.
            if (
                area
                or state.get("reader") != "ocr"
                or not self.frame
                or self.tree
                or not self.plan.allow.click_label
                or self.plan.verify.check != "transition"
                or self.plan.target.window == "active"
                or state["overflow"]
            ):
                return None
            label = pixel_label(
                state.get("visual_icons", []), name, state["size"], self.frame.size, rect
            )
            if not label or not self.animation:
                return None
            # Require two observations at the same location. The normal
            # target-patch check after hover still runs immediately before input.
            prior = await asyncio.to_thread(shapes, self.animation, [])
            previous = pixel_label(prior, name, self.frame.size, self.frame.size, rect)
            if (
                not previous
                or not label.point
                or not previous.point
                or any(abs(a - b) > 3 for a, b in zip(previous.point, label.point, strict=True))
            ):
                raise Stale
            self.label = Match("local_shape", name, label.point)
            return self.label
        if known := widget(state, name, area, rect):
            return known
        if area:
            return None
        label = static_label(self.tree, name, rect)
        if not label and self.plan.local_lookup and self.plan.can_capture:
            # A real tree can cover just the toolbar. Keep its controls and
            # identity checks intact, supplement only the requested label.
            if self.frame is None:
                win = self.check()
                if win != self.bound:
                    raise Stale
                self.frame, _ = await self._capture(win)
                lines = await self.local_lines(self.frame)
                await self.check_stream(state)
            else:
                lines = [(c["name"], c["bounds"]) for c in self.controls]
            label = pixel_label(lines, name, state["size"], self.frame.size, rect)
        if label and label.point:
            check_overlap(self.tree, label.point)
            self.label = label
        return label

    async def observe(self) -> tuple[dict, bytes]:
        state = {
            "desktop": True,
            "title": "",
            "text": "",
            "path": "",
            "controls": [],
            "overflow": False,
            "scroll": [],
            "passages": [],
        }
        if self.plan.target.window == "list":
            names = [w.title[:180] for w in self.driver.windows() if not PRIVATE.search(w.title)]
            if not names:
                raise Halt("window")
            state.update(text="\n".join(names[:40]), overflow=len(names) > 40)
            return state, b""
        self.bound = win = self.check()
        state["title"] = win.title[:180]
        if self.plan.verify.check == "window":
            return state, b""
        self.takeover()
        self.frame, self.tree = None, {}
        self.label = None
        first = self.native_reads == 0
        tree = await self._read(win)
        # perform consumes self.tree, so remember the source separately from
        # the one-use targets. Never retry the input that triggered a redraw.
        delays = ()
        if self.last_native:
            delays = (0.08, 0.14) if self.plan.directional else (0.08,)
        elif first and not self.plan.can_capture and self.native.status != "app_not_registered":
            delays = (0.18,)
        for delay in delays:
            if tree.get("controls") or tree.get("text"):
                break
            await asyncio.sleep(delay)
            self.takeover()
            if self.check() != win:
                raise Stale
            tree = await self._read(win, phase="retry")
        # A newly registered renderer can expose an empty AT-SPI frame
        # twice while the bridge initializes. Rebind once before any input.
        if (
            first
            and not self.acted
            and not self.plan.can_capture
            and self.native.source == "atspi"
            and self.native.status == "empty_tree"
            and not tree.get("overflow")
            and not tree.get("unlabeled")
            and not tree.get("modal")
        ):
            async with self.reader_lock:
                await self.native.close()
            self.takeover()
            if self.check() != win:
                raise Stale
            tree = await self._read(win, phase="retry")
        image = b""
        # State checks and a controls inventory require genuine widgets. OCR
        # cannot establish editability or whether a switch is checked.
        if self.plan.verify.check in {"controls", "locate"}:
            # Even an empty or label-only tree is useful for read-only diagnostics.
            self.tree = tree
        widgets = self.plan.verify.check in WIDGET_CHECKS
        if (
            self.plan.visual_field
            and not tree
            and self.native.status
            in {
                "app_not_registered",
                "empty_tree",
            }
        ):
            widgets = False
        if (
            widgets
            and not tree.get("controls")
            and not ((self.workflow or self.plan.allow.click_label) and tree)
        ):
            raise Halt("native")
        if tree and (
            (self.plan.local_lookup and bool(tree.get("unlabeled")))
            or self.workflow
            or tree["controls"]
            or (
                tree["text"]
                and (
                    self.plan.strategy == "native"
                    or self.plan.local_lookup
                    or not POINTER.intersection(self.plan.allow.actions)
                )
            )
        ):
            self.tree = tree
            state["modal"] = tree.get("modal", False)
            state["dialog_scoped"] = tree.get("dialog_scoped", False)
            self.last_native = True
            passages, controls = tree["text"], tree["controls"]
            if "widget_text" in tree:
                state["context"] = self.context(tree)[:14000]
                if self.plan.verify.check == "transition" and self.region == "full":
                    state["captions"] = [tree["text"][i] for i in tree.get("captions", ())]
                if tree.get("live_text"):
                    state["live_labels"] = [tree["text"][i] for i in tree["live_text"]]
                if title := self.conversation_title(tree):
                    state["conversation_title"] = title
            if self.plan.directional:
                state["pageKeys"] = tree.get("pageKeys", False)
            if (
                self.plan.directional
                or self.region != "full"
                or self.plan.verify.check in STREAM_CHECKS
            ) and tree.get("centers"):
                state["spans"] = self.spans(
                    tree,
                    widgets=self.plan.directional
                    or self.plan.verify.check == "observe"
                    or self.plan.inspect_text,
                )
                if tree.get("covered"):
                    passages = [text for _, text in state["spans"]]
            reader, size = tree["reader"], (win.width, win.height)
            if (
                self.plan.verify.check in STREAM_CHECKS
                and self.plan.can_capture
                and self.region != "full"
            ):
                # A custom canvas may be surrounded by a fully exported toolbar.
                # Only supplement a requested region with no usable semantics.
                rect = box(self.region, size)
                if not any(visible(c, rect) for c in controls) and not any(
                    contains(rect, p) for p, _ in state.get("spans", [])
                ):
                    self.frame, _ = await self._capture(win)
                    lines = await self.local_lines(self.frame)
                    fw, fh = self.frame.size
                    state["spans"] = [
                        ([(x + w // 2) * win.width // fw, (y + h // 2) * win.height // fh], name)
                        for name, (x, y, w, h) in lines
                    ]
                    passages = [*passages, *(name for name, _ in lines)]
                    reader += "+ocr"
        else:
            if (
                not self.plan.can_capture
                or widgets
                or (self.passive and self.native.status not in {"app_not_registered", "empty_tree"})
                or (self.plan.verify.check == "locate" and self.plan.verify.area)
            ):
                raise Halt("native")
            self.last_native = False
            self.frame, image = await self._capture(
                win, jpeg=not self.plan.visual_field and self.plan.verify.check not in STREAM_CHECKS
            )
            self.animation = None
            self.motion = None
            if self.plan.allow.click_label and (
                self.workflow or (self.plan.verify.check == "transition" and not self.acted)
            ):
                # Sample natural motion before selecting a local label. The
                # target patch itself may never be masked by background motion.
                self.animation = self.frame
                await asyncio.sleep(0.12)
                self.frame, _ = await self._capture(win)
            previous, self.previous_hints = self.previous_hints, None
            handle = self.plan.allow.control
            if (
                self.plan.visual_field
                and previous
                and self.region == "full"
                and not self.plan.allow.require_text
                and (bounds := previous.resolve(self.frame, handle))
            ):
                # Prove focus and the complete placeholder again even on a
                # digest hit. A distant activity mark must not redirect input.
                if handle.startswith("@caret-"):
                    caret = await self.focus_hint(win, self.frame)
                    if not caret or caret[:2] != (handle, bounds):
                        raise Halt("caret")
                    state["visual_focus"] = (handle, bounds)
                self.hint_reused = True
                lines = [(handle, bounds)]
                state["bound_visual_hint"] = handle
            elif self.plan.verify.check == "observe" or self.plan.visual_field:
                tile = box(self.region, self.frame.size)
                frame = self.frame
                focus = asyncio.create_task(self.focus_hint(win, frame))
                fine = (
                    asyncio.create_task(extra_labels(frame.crop(tile), self.locale))
                    if not self.plan.visual_field
                    else None
                )
                try:
                    lines = await self.local_lines(frame)
                    hints = []
                    if caret := await focus:
                        control, bounds, hint, state["activity_mark"] = caret
                        self.ocr_reads += 1
                        state["visual_focus"] = (control, bounds)
                        hints.append({"control": control, "focused_hint": hint})
                    for label, (x, y, _, _) in await fine if fine else []:
                        hints.append(
                            {
                                "label": label,
                                "at_percent": [
                                    round(100 * (tile[0] + x) / frame.width),
                                    round(100 * (tile[1] + y) / frame.height),
                                ],
                            }
                        )
                    if not caret:
                        hints.extend(
                            {"control": hint_id(frame, bounds), "possible_placeholder": name}
                            for name, bounds in sorted(lines, key=lambda item: -item[1][2])
                            if 5 <= len(name) <= 180
                            and bounds[2] >= 80
                            and not RISK.search(name)
                            and placeholder(frame, bounds)
                        )
                    if PRIVATE.search(str(hints)) or redact_secrets(str(hints)) != str(hints):
                        raise Halt("private")
                    state["visual_hints"] = hints
                finally:
                    focus.cancel()
                    if fine:
                        fine.cancel()
                    await asyncio.gather(focus, *([fine] if fine else []), return_exceptions=True)
            else:
                lines = await self.track_motion(win, self.frame)
                if (
                    self.acted
                    and self.plan.allow.click_label
                    and (self.workflow or self.plan.verify.check == "transition")
                    and self.region == "full"
                    and not self.loading_checked
                ):
                    self.loading_checked = True
                    frame, lines = await self.wait_loading(win, self.frame, lines)
                    if self.frame is not frame:
                        self.frame = frame
                        self.animation = None
                        # Never send the pre-wait frame to a remote model.
                        image = b""
            state["progress_uncertain"] = self.progress_uncertain
            state["loading"] = self.progress_uncertain or (
                self.region == "full" and loading.busy(lines)
            )
            if (
                self.plan.verify.check in {"observe", "transition"}
                and self.region == "full"
                and not state["loading"]
                and self.plan.target.window != "active"
                and (self.plan.verify.check == "observe" or self.plan.allow.click_label)
            ):
                state["visual_icons"] = await self.visual_icons(win, self.frame, lines)
            passages = [s for s, _ in lines]
            if (
                self.plan.directional
                or self.region != "full"
                or self.plan.verify.check in STREAM_CHECKS
            ):
                state["spans"] = [([x + w // 2, y + h // 2], name) for name, (x, y, w, h) in lines]
            # Sparse OCR finds small controls but can split a title across
            # blocks. Re-read the same pixels as a document for evidence only.
            # Never create extra click targets from a competing interpretation.
            verify = self.plan.verify
            required = self.plan.allow.require_text
            if (required and required not in passages) or (
                verify.check == "text"
                and ocr_label(verify.expected) not in "\n".join(passages)
                and (self.region != "full" or self.acted)
            ):
                self.ocr_reads += 1
                extra = await read_text(self.frame, self.locale, sparse=False)
                passages = list(dict.fromkeys([*passages, *(s for s, _ in extra)]))
            controls = [
                {
                    "name": name,
                    "role": "text",
                    "area": "",
                    "bounds": bounds,
                    "disabled": False,
                    "state": {},
                }
                for name, bounds in lines
            ]
            reader, size = "ocr", self.frame.size
        self.takeover()
        if win != self.check():
            raise Stale
        content = "\n".join(passages)
        if PRIVATE.search(content) or redact_secrets(content) != content:
            raise Halt("private")
        if self.settle_until and reader != "ocr" and self.plan.verify.check == "field":
            # A native editor can acknowledge a click before the general
            # repaint deadline. Only the same editor changing value, or the
            # explicitly named empty editor acquiring focus, qualifies.
            previous = editable_focus(self.controls)
            current = editable_focus(controls)
            name = self.plan.allow.control
            if (
                current
                and not self.pending_fill
                and (
                    (
                        previous
                        and previous.get("id") is not None
                        and previous["id"] == current.get("id")
                        and previous["name"] == current["name"]
                        and previous.get("value") != current.get("value")
                    )
                    or (
                        name
                        and name == current["name"]
                        and self.plan.allow.fill
                        and not current.get("value")
                    )
                )
            ):
                self.settle_until = 0.0
        self.controls = controls[:MAX_CONTROLS]
        state.update(
            reader=reader,
            text=content[:14000],
            passages=passages[:40],
            controls=self.controls,
            size=size,
            overflow=len(controls) > MAX_CONTROLS
            or bool(tree.get("overflow"))
            or len(content) > 14000,
            scroll=[{"up": True, "down": True, "area": "window"}],
        )
        if (
            self.frame
            and reader == "ocr"
            and self.plan.verify.check == "observe"
            and self.region == "full"
            and self.plan.target.window != "active"
        ):
            self.next_hints = FieldHints.from_observation(self.frame, state)
        self.observed_at = asyncio.get_running_loop().time()
        return state, image

    def _position(self, win: Window, point: tuple[int, int], size: tuple[int, int]):
        coords = win.point(*point, size)
        if not self.driver.hit(win, *coords):
            raise Halt("occluded")
        return coords

    async def perform(self, action: dict, guard) -> None:
        if self.verify_only or self.native.background:
            raise Halt("interrupted")
        self.input_started = False
        if self.frame is None and not self.tree:
            raise Stale
        before, self.frame = self.frame, None
        tree, self.tree = self.tree, {}
        guard()
        win = self.check()
        if win != self.bound:
            raise Stale
        name = action["action"]
        if name not in self.plan.allow.actions:
            raise Halt("invalid")
        if name == "wait":
            await self.wait_update(0.55)
            return
        point = action.get("point")
        index = action["index"]
        size = before.size if before and not tree else (win.width, win.height)
        if (
            point is not None
            and before is None
            and not (
                self.plan.allow.click_label
                and self.label
                and self.label.point == point
                and name == "click"
                and index == -1
            )
        ):
            raise Halt("invalid")
        if name in POINTER and not point:
            if not 0 <= index < len(self.controls):
                raise Halt("invalid")
            if self.controls[index]["disabled"]:
                raise Halt("invalid")
            x, y, width, height = self.controls[index]["bounds"]
            point = x + width // 2, y + height // 2
        if name == "scroll":
            point = size[0] // 2, size[1] // 2
        field = editable_focus(self.controls) if name == "fill" and tree else None
        if tree:
            if name == "fill" and (not field or field.get("value")):
                raise Halt("editable")
            follow = name == "click" and index >= 0 and not before and not action.get("point")
            # A named click can reach dispatch in the same event-loop turn
            # as inventory. Only elide the redundant pre-hover scan. The
            # post-hover hit test always performs a new read before input.
            scope = self.attention(win) if follow else None
            immediate = (
                scope is not None
                # A row may have moved since inventory even without an OS
                # notification. Resolve its identity before moving the pointer.
                and self.controls[index]["role"] not in ROWS
                and not self.native.changed.is_set()
                and asyncio.get_running_loop().time() - self.observed_at < 0.08
                and scope.project(tree, self.plan) is not None
            )
            fresh = (
                tree
                if immediate
                else await self._recheck(win, tree, follow=follow, phase="pre_" + name)
            )
            if follow and scope and not immediate:
                original = tree["controls"][index]
                matches = [
                    (i, c)
                    for i, c in enumerate(fresh["controls"])
                    if c.get("id") == original.get("id")
                ]
                if len(matches) == 1:
                    index, control = matches[0]
                    if control["bounds"] != original["bounds"]:
                        self.relocations += 1
                        x, y, width, height = control["bounds"]
                        point = x + width // 2, y + height // 2
                    tree = fresh
        if before:
            # A vision proposal uses the whole window coordinate system even
            # when the JPEG is downscaled. Compare in thumbnail coordinates.
            def mapped(pt):
                return (
                    (pt[0] * before.width // size[0], pt[1] * before.height // size[1])
                    if pt
                    else None
                )

            current, _ = await self._capture(win)
            local = self.region != "full" and name in POINTER and not self.plan.allow.require_text
            bounds = box(self.region if local else "full", before.size)

            def differs(pt):
                spot = mapped(pt)
                if (
                    spot
                    and self.animation
                    and self.label
                    and self.label.source in {"ocr_label", "local_shape"}
                    and name == "click"
                    and not self.plan.allow.require_text
                    and not self.strict_review
                ):
                    if not moving_background(self.animation, before, current, spot):
                        return False
                    if (
                        not self.motion
                        or self.label.source != "ocr_label"
                        or self.plan.target.window == "active"
                        or self.plan.verify.check != "transition"
                        or self.workflow
                        or self.region != "full"
                        or RISK.search(self.label.label)
                        or RISK.search(win.title)
                    ):
                        return True
                    labels = [
                        item["bounds"]
                        for item in self.controls
                        if item["name"] == ocr_label(self.label.label)
                    ]
                    return len(labels) != 1 or not self.motion.stable(current, labels[0])
                if local:
                    spot = (spot[0] - bounds[0], spot[1] - bounds[1]) if spot else None
                    return changed(before.crop(bounds), current.crop(bounds), spot)
                return changed(before, current, spot)

            if (
                name == "fill"
                and self.plan.visual_field
                and (not self.visual_bounds or not same_editor(before, current, self.visual_bounds))
            ):
                raise Halt("stale")
            if differs(point) or (name == "drag" and differs(action["end"])):
                raise Stale
        sent = False

        def gate(*, dragging=False):
            try:
                guard()
            except Refresh:
                if sent:
                    raise Halt("interrupted") from None
                raise
            self.takeover(dragging=dragging)
            current = self.check()
            if (current.left, current.top, current.width, current.height) != (
                win.left,
                win.top,
                win.width,
                win.height,
            ):
                self.stop_cause = "window_geometry_changed"
                raise Halt("focus")

        gate()
        if name == "fill":
            if not self.plan.allow.fill or action["value"] != self.plan.allow.fill:
                raise Halt("invalid")
            focus_epoch = self.native.focus_epoch
            layout = getattr(self.driver, "text_keys", None)
            split = getattr(self.driver, "text_chunks", None)
            text = self.plan.allow.fill
            literal = getattr(self.driver, "literal_input", nullcontext)
            with literal():
                for chunk in split(text) if split else [text]:
                    gate()
                    with layout(chunk) if layout else nullcontext(False) as remapped:
                        if remapped:
                            await asyncio.sleep(0.04)
                        for char in chunk:
                            gate()
                            if field and self.native.focus_epoch != focus_epoch:
                                # An in-app focus switch need not change the window
                                # handle. Never continue typing into a new editor.
                                self.stop_cause = "editor_focus_changed"
                                raise Halt("focus")
                            self.input_started = True
                            self.driver.character(char)
                            sent = True
                            await asyncio.sleep(0.012)
                        if remapped:
                            await asyncio.sleep(0.04)
            if field and "value" in field and not field["value"]:
                self.pending_fill = field["id"]
        elif name == "hotkey":
            if action["value"] not in self.plan.allow.hotkeys:
                raise Halt("invalid")
            if self.plan.allow.ordered_arrows and not tree.get("pageKeys"):
                raise Halt("precondition")
            pressed = []
            try:
                for key in action["value"].split("+"):
                    # A modifier already pressed by this chord counts as held input.
                    guard()
                    self.input_started = True
                    self.driver.key(key, True)
                    pressed.append(key)
            finally:
                for key in reversed(pressed):
                    self.driver.key(key, False)
        elif point and name in POINTER | {"scroll"}:
            x, y = self._position(win, point, size)
            end = self._position(win, action["end"], size) if name == "drag" else None
            gate()
            self.driver.move(x, y, False)
            self.cursor = x, y
            await asyncio.sleep(0.045)
            gate()
            # Hover can open menus or replace the button. Hit-test the current
            # accessibility node immediately before dispatch, including after approval.
            if tree and name in POINTER and (index >= 0 or self.label):
                await self._recheck(win, tree, (x, y), index, phase="hit_test")
                gate()
            if before and name in POINTER:
                # Hover itself can swap an opaque or custom-drawn target.
                current, _ = await self._capture(win)
                if differs(point) or (name == "drag" and differs(action["end"])):
                    raise Stale
                gate()
            if self.driver.pointer() != (x, y) or not self.driver.hit(win, x, y):
                self.stop_cause = "pointer_target_changed"
                raise Halt("takeover")
            if name == "scroll":
                for _ in range(3):
                    gate()
                    self.input_started = True
                    self.driver.scroll(action["value"] == "up")
                    sent = True
                    await asyncio.sleep(0.02)
            else:
                for attempt in range(2 if name == "double_click" else 1):
                    if attempt:
                        await asyncio.sleep(0.055)
                    gate()
                    if not self.driver.hit(win, x, y) or self.driver.pointer() != (x, y):
                        self.stop_cause = "pointer_target_changed"
                        raise Halt("takeover")
                    right = name == "right_click"
                    self.input_started = True
                    self.driver.button(right, True)
                    sent = True
                    try:
                        if end:
                            for i in range(1, 17):
                                await asyncio.sleep(0.014)
                                gate(dragging=True)
                                dx, dy = x + (end[0] - x) * i // 16, y + (end[1] - y) * i // 16
                                if not self.driver.hit(win, dx, dy):
                                    self.stop_cause = "drag_target_changed"
                                    raise Halt("takeover")
                                self.driver.move(dx, dy, True)
                                self.cursor = dx, dy
                    finally:
                        # Even on cancellation, release an already-held button.
                        self.driver.button(right, False)
        else:
            raise Halt("invalid")
        if (
            tree
            and name == "click"
            and index >= 0
            and self.plan.allow.fill
            and self.plan.allow.control
            and self.controls[index]["role"] == "entry"
            and self.controls[index]["name"] == self.plan.allow.control
            and not self.controls[index].get("value")
        ):
            self.clicked_editor = self.controls[index]
        elif name == "click":
            self.clicked_editor = None
        self.acted = True
        self.loading_checked = False
        if tree:
            # Verify a fast response early. Until the settle deadline a failed
            # check can trigger another read, never a second input.
            # Closing a menu and mounting its successor can be two separate
            # events. A slow tree walk may consume the entire initial wait.
            transition = self.plan.verify.check == "transition" and name in {"click", "right_click"}
            self.settle_until = asyncio.get_running_loop().time() + (1.5 if transition else 0.30)
            if self.workflow:
                await self.wait_update(0.055)
            else:
                await asyncio.sleep(0.16 if name == "hotkey" and self.plan.directional else 0.055)
        else:
            if (
                before
                and self.plan.allow.click_label
                and (self.workflow or self.plan.verify.check == "transition")
            ):
                await self.settle_frame(win, before, guard)
            else:
                await asyncio.sleep(0.26)


@asynccontextmanager
async def open_desktop(plan: Plan, locale: str):
    try:
        driver = connect()
    except ImportError as exc:
        raise Halt("dependencies") from exc
    except Halt:
        raise
    except Exception as exc:
        raise Halt("display") from exc
    surface = Desktop(plan, locale, driver)
    try:
        yield surface
    finally:
        driver.close()
        await surface.native.close()
