"""A tool-probe watch without a script would stay active yet never fire, so validate rejects it."""

import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from shiritaibot.watch import WatchManager
from shiritaibot.watch.models import WatchItem


def make_manager():
    mgr = WatchManager.__new__(WatchManager)
    mgr.probes = Mock()
    mgr.probes.access = SimpleNamespace(context=Mock())
    mgr.probes.validate = AsyncMock()
    mgr.probes.minimum = Mock(return_value=60)
    mgr.app = SimpleNamespace(home=Path("/tmp"))
    return mgr


def make_item(script):
    return WatchItem.model_validate(
        {
            "title": "tool watch",
            "instructions": "report changes",
            "probe": {"type": "tool", "params": {"tool_name": "web_search", "arguments": {}}},
            "script": script,
        }
    )


def test_tool_probe_without_script_is_rejected():
    mgr = make_manager()
    ctx = SimpleNamespace(session="test")
    with pytest.raises(ValueError, match="script is required"):
        asyncio.run(mgr.validate(make_item(""), ctx, bound_workspace="/tmp"))
    mgr.probes.validate.assert_awaited_once()


def test_tool_probe_with_script_passes_validation():
    mgr = make_manager()
    ctx = SimpleNamespace(session="test")
    workspace = asyncio.run(mgr.validate(make_item("True"), ctx, bound_workspace="/tmp"))
    assert workspace == "/tmp"
