import asyncio
import json
from collections import deque
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest

from shiritaibot.adapters.hub import AdapterHub, split_reply
from shiritaibot.agent import AgentRuntime
from shiritaibot.auth import Permissions
from shiritaibot.config import Settings
from shiritaibot.core import Context, EventBus, ReplyTiming
from shiritaibot.llm import ProviderManager
from shiritaibot.store import Store
from shiritaibot.tools import ToolRegistry


def test_single_separators_preserve_punctuation_and_skip_empty_lines():
    assert split_reply("甲，乙。。丙。\r\n\n3.14, hello... ok.\nexample.com", Settings().reply_separators) == [
        "甲，", "乙。。丙。", "3.14,", "hello... ok.", "example.com",
    ]
    assert split_reply("甲，乙！丙\n丁", "！") == ["甲，乙！", "丙\n丁"]


def queued(text, timing=ReplyTiming(), **settings):
    async def run():
        store = SimpleNamespace(put=AsyncMock())
        hub = AdapterHub(SimpleNamespace(value=Settings(**settings)), None, store)
        with timing.activate():
            await hub.enqueue("private:qq:123", text)
        return [call.args[2] for call in store.put.await_args_list]

    return asyncio.run(run())


def test_fold_priority_and_exclusive_segment_threshold():
    text = "甲，乙。丙"
    assert [row["text"] for row in queued(text)] == [text]
    cfg = dict(segmented_replies=True, onebot_forward_threshold=1)
    assert [row["text"] for row in queued(text, **cfg)] == ["甲，", "乙。", "丙"]
    assert [row["text"] for row in queued(text, **cfg, reply_segment_threshold=3)] == [text]
    cfg["onebot_forward_long_messages"] = True
    assert queued(text, **cfg)[0]["forward"] == [{"text": text}]
    cfg["onebot_forward_threshold"] = len(text)
    assert len(queued(text, **cfg)) == 3


@pytest.mark.parametrize(("mode", "size", "streamed", "delay"), [
    ("fixed", 10, False, 1.25),
    ("standard_delay", 9, False, 0.6),
    ("standard_delay", 10, False, 2.6),
    ("standard_delay", 10, True, 0),
    ("fixed", 10, True, 0),
])
def test_delay_between_segments(mode, size, streamed, delay):
    first, second = queued(
        "你好，世界", ReplyTiming(size, streamed), segmented_replies=True,
        reply_delay_mode=mode, reply_delay_seconds=1.25,
    )
    assert "segment_delay" not in first
    assert second["segment_delay"] == pytest.approx(delay)


def test_flush_waits_for_receipt_without_blocking_another_chat(monkeypatch):
    async def run():
        clock = [100.0]
        monkeypatch.setattr("shiritaibot.adapters.hub.now", lambda: SimpleNamespace(timestamp=lambda: clock[0]))
        records = {}
        sent = []

        async def put(table, key, row, scope):
            records[key] = dict(row, id=key, scope=scope)

        async def pending(*args):
            return [dict(row) for row in records.values() if row["status"] == "pending"]

        async def send(action, params):
            sent.append((params["message"][0]["data"]["text"], clock[0]))
            clock[0] += 0.1
            return {"message_id": len(sent)}

        async def sleep(seconds):
            if len(sent) == 5:
                raise asyncio.CancelledError
            clock[0] += seconds
            assert clock[0] < 110

        store = SimpleNamespace(put=put, with_status=pending, get=AsyncMock(side_effect=lambda _, key: records[key]))
        cfg = Settings(segmented_replies=True, reply_delay_seconds=2)
        hub = AdapterHub(SimpleNamespace(value=cfg), None, store)
        hub.instances["qq"] = SimpleNamespace(status="connected", call=send, log=Mock(), self_id="9")
        await hub.enqueue("private:qq:1", "甲，乙。戊")
        with ReplyTiming(streaming=True).activate():
            await hub.enqueue("private:qq:2", "丙，丁")
        monkeypatch.setattr(asyncio, "sleep", sleep)
        with pytest.raises(asyncio.CancelledError):
            await hub.flush()
        assert [s for s, _ in sent] == ["甲，", "丙，", "丁", "乙。", "戊"]
        assert [at for _, at in sent] == pytest.approx([100, 100.1, 100.2, 102.1, 104.2])

    asyncio.run(run())


@pytest.mark.parametrize("streamed", [True, False])
def test_actual_provider_response_controls_wait(tmp_path, streamed):
    def respond(request):
        assert json.loads(request.content)["stream"]
        message = {"content": "你好，世界"}
        if not streamed:
            return httpx.Response(200, json={"choices": [{"message": message}]})
        event = json.dumps({"choices": [{"delta": message, "finish_reason": "stop"}]})
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, text=f"data: {event}\n\n")

    async def run():
        cfg = Settings.model_validate({
            "providers": [{"id": "provider", "base_url": "https://provider.example.test"}],
            "models": [{"id": "chat", "provider": "provider", "model": "chat"}],
            "routes": {"chat": ["chat"]},
            "policy": {"private_default": {"mode": "chat"}},
            "segmented_replies": True,
            "reply_delay_mode": "standard_delay",
        })
        config = SimpleNamespace(value=cfg)
        store = Store(tmp_path, EventBus())
        await store.open()
        llm = ProviderManager(config, SimpleNamespace(resolve=AsyncMock(return_value="")), store)
        await llm.client.aclose()
        llm.client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
        try:
            hub = AdapterHub(config, None, store)
            registry = ToolRegistry(Permissions(config, store), store)
            runtime = AgentRuntime(config, store, llm, registry, None, hub.enqueue)
            ctx = Context("private:qq:10", "10")
            await runtime.turn(SimpleNamespace(steering=deque()), ctx, "1234567890")
            first, second = await store.with_status("outbox", ("pending",))
            assert [first["text"], second["text"]] == ["你好，", "世界"]
            assert second["segment_delay"] == pytest.approx(0 if streamed else 2.6)
        finally:
            await llm.close()
            await store.close()

    asyncio.run(run())
