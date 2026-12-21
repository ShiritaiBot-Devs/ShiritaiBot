"""HTTP watch probes must accept compressed responses instead of forcing identity."""

import asyncio
import gzip
import ipaddress
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

import pytest

import shiritaibot.watch.probes as probes


class Handler(BaseHTTPRequestHandler):
    seen_headers: dict[str, str] = {}

    def log_message(self, *args):
        pass

    def do_GET(self):
        Handler.seen_headers["accept-encoding"] = self.headers.get("Accept-Encoding", "")
        body = json.dumps({"ok": True, "path": self.path}).encode()
        if self.path == "/gzip":
            payload = gzip.compress(body)
            self.send_response(200)
            self.send_header("Content-Encoding", "gzip")
        elif self.path == "/unknown":
            payload = body
            self.send_response(200)
            self.send_header("Content-Encoding", "lzma")
        else:
            payload = body
            self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


@pytest.fixture(scope="module")
def server():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_port}"
    httpd.shutdown()


async def _public(url, params, private):
    return [ipaddress.ip_address("127.0.0.1")]


def test_gzip_response_is_decoded(server):
    with patch.object(probes, "public_addresses", _public):
        observation = asyncio.run(probes.http({"url": server + "/gzip"}, "", False))
    assert observation.data["status"] == 200
    assert observation.data["json"] == {"ok": True, "path": "/gzip"}
    assert "gzip" in Handler.seen_headers["accept-encoding"]


def test_identity_response_still_works(server):
    with patch.object(probes, "public_addresses", _public):
        observation = asyncio.run(probes.http({"url": server + "/plain"}, "", False))
    assert observation.data["json"] == {"ok": True, "path": "/plain"}


def test_unknown_encoding_is_rejected(server):
    with patch.object(probes, "public_addresses", _public):
        with pytest.raises(ValueError, match="unsupported HTTP response encoding"):
            asyncio.run(probes.http({"url": server + "/unknown"}, "", False))
