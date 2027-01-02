import unittest
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright
from test_workspace_entry import TEST_CONFIG, StaticFiles


class MemoryStarMapTest(unittest.TestCase):
    def test_timeline_preserves_camera(self):
        dist = Path(__file__).resolve().parents[1] / "dist"
        server = self.enterContext(
            ThreadingHTTPServer(("127.0.0.1", 0), partial(StaticFiles, directory=dist))
        )
        Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        pw = self.enterContext(sync_playwright())
        browser = self.enterContext(pw.chromium.launch())
        page = browser.new_page(reduced_motion="reduce")
        page.add_init_script("""
            sessionStorage.setItem("shiritaibot-token", "fixture");
            localStorage.setItem("shiritaibot.onboarding.v1", JSON.stringify({status:"completed",version:1}));
            localStorage.setItem("shiritaibot.ui-language", "en");
        """)
        star = {"type": "entity", "status": "active", "weight": 1}
        nodes = [
            {**star, "id": "1", "text": "First", "time": 100000},
            {**star, "id": "2", "text": "Second", "time": 200000},
        ]
        responses = {
            "/api/health": {"instance_id": "test", "version": "1"},
            "/api/config": TEST_CONFIG,
            "/api/memory/graph": {"nodes": nodes, "edges": [], "truncated": False},
        }
        page.route(
            "**/api/**",
            lambda route: route.fulfill(json=responses.get(urlsplit(route.request.url).path, [])),
        )
        page.goto(f"http://127.0.0.1:{server.server_port}/#/memory-star-map")
        canvas = page.locator(".star-field canvas")
        cutoff = page.get_by_role("slider", name="Memory cutoff")
        initial = canvas.screenshot()
        canvas.drag_to(
            canvas, source_position={"x": 60, "y": 80}, target_position={"x": 150, "y": 120}
        )
        canvas.press("Shift+ArrowRight")
        canvas.press("=")
        cutoff.focus()
        moved = canvas.screenshot()
        self.assertNotEqual(moved, initial)

        # Compare the same set of stars before and after changing the cutoff.
        cutoff.press("Home")
        expect(page.locator(".star-result")).to_have_text("Stars: 1")
        self.assertNotEqual(canvas.screenshot(), moved)
        cutoff.press("End")
        expect(page.locator(".star-result")).to_have_text("Stars: 2")
        self.assertTrue(canvas.screenshot() == moved, "The timeline changed the camera")

        page.get_by_role("button", name="Reset view").click()
        self.assertTrue(canvas.screenshot() == initial, "Reset did not restore the initial view")
