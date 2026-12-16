#!/usr/local/bin/python3 -I
"""Check the local WebUI, printing its sign-in link only for docker exec."""

import argparse
import json
import os
import sys
import time
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from urllib.parse import urlencode


def port(value: str) -> int:
    number = int(value)
    if not 1 <= number <= 65535:
        raise argparse.ArgumentTypeError("expected a port between 1 and 65535")
    return number


def ready_token(internal_port: int) -> str | None:
    # Do not follow redirects or use environment proxies for an authenticated probe.
    connection = HTTPConnection("127.0.0.1", internal_port, timeout=2)
    try:
        token = Path("/data/web.token").read_text(encoding="utf-8").strip()
        if not token:
            return None
        connection.request("GET", "/token")
        page = connection.getresponse()
        if page.status != 200 or b'id="root"' not in page.read():
            return None
        connection.request("GET", "/api/health", headers={"Authorization": f"Bearer {token}"})
        health = connection.getresponse()
        if health.status == 200 and json.loads(health.read()).get("status") == "ok":
            return token
    except (OSError, HTTPException, ValueError):
        pass
    finally:
        connection.close()
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=port, help="published port on the Docker host")
    parser.add_argument("--healthcheck", action="store_true", help="probe once without output")
    args = parser.parse_args()
    internal = port(os.environ.get("SHIRITAI_PORT") or "8765")
    deadline = time.monotonic() + 300
    while True:
        token = ready_token(internal)
        if args.healthcheck:
            return 0 if token else 1
        if token:
            fragment = urlencode({"token": token})
            print(f"http://127.0.0.1:{args.port or internal}/token#{fragment}")
            return 0
        if time.monotonic() >= deadline:
            print(
                "WebUI is not ready. Check the container logs and retry login-link.",
                file=sys.stderr,
            )
            return 1
        time.sleep(1)


if __name__ == "__main__":
    sys.exit(main())
