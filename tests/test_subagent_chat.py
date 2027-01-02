import asyncio
import json
import time
from threading import Event
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from shiritaibot.config import SubagentConfig
from shiritaibot.core import NEEDS_INPUT, Context
from shiritaibot.dependencies import RuntimeEnvironment
from shiritaibot.web import create_app


@pytest.fixture
def app_client(tmp_path, monkeypatch):
    monkeypatch.setattr(RuntimeEnvironment, "prepare", AsyncMock())
    app = create_app(tmp_path / "data", token="test")
    with TestClient(app, headers={"Authorization": "Bearer test"}) as client:
        rt = app.state.runtime
        rt.config.value.subagents = [
            SubagentConfig(id="dev"),
            SubagentConfig(id="once", kind="generic", command=["echo"]),
            SubagentConfig(id="off", enabled=False),
        ]
        rt.subagents.emit = AsyncMock()
        yield client, rt


def wait(client, key):
    for _ in range(150):
        data = client.get(f"/api/subagents/{key}/messages").json()
        if data["run"]["status"] not in ("queued", "running"):
            return data
        time.sleep(0.02)
    raise AssertionError(data)


def test_direct(app_client, tmp_path, monkeypatch):
    client, rt = app_client
    paths = []
    ready = Event()
    resume = asyncio.Event()

    async def fake(command, workspace, stdin, **kw):
        paths.append(workspace)
        cb = kw["on_line"]
        cb('{"type":"thread.started","thread_id":"tid"}')
        cb('{"type":"item.started","item":{"type":"command_execution"}}')
        ready.set()
        await asyncio.wait_for(resume.wait(), 5)
        cb(
            json.dumps(
                {
                    "type": "item.completed",
                    "item": {
                        "type": "agent_message",
                        "text": NEEDS_INPUT + " next?" if len(paths) == 1 else "done",
                    },
                }
            )
        )
        return dict(stdout="", stderr="warning", exit_code=0, truncated=False)

    monkeypatch.setattr("shiritaibot.subagent.run_process", fake)
    body = {"instance": "dev", "prompt": "hello", "workspace": str(tmp_path)}
    r = client.post("/api/subagents/runs", json=body)
    assert r.status_code == 200, r.text
    key = r.json()["id"]
    url = f"/api/subagents/{key}"
    assert ready.wait(5)
    assert client.get(url + "/messages").json()["rounds"][0]["events"][0]["kind"] == "tool"
    assert client.post(url + "/send", json={"message": "busy"}).status_code == 400
    client.portal.call(resume.set)
    assert wait(client, key)["run"]["status"] == "needs_input"
    assert client.post(url + "/send", json={"message": "ok", "workspace": "/"}).status_code == 422
    assert client.post(url + "/send", json={"message": "ok"}).status_code == 200
    data = wait(client, key)
    assert [r["prompt"] for r in data["rounds"]] == ["hello", "ok"]
    assert data["rounds"][1]["result"] == "done"
    assert data["rounds"][0]["stderr"] == "warning"
    assert client.get(url + "/messages?from_round=1").json()["rounds"] == data["rounds"][1:]
    assert client.get(url + "/messages?from_round=2").json()["rounds"] == []
    assert client.get(url + "/messages?from_round=-1").status_code == 422
    assert paths == [tmp_path.resolve()] * 2
    rt.subagents.emit.assert_not_awaited()


def test_validation(app_client, tmp_path):
    c, rt = app_client
    assert (
        c.get("/api/subagents/instances", headers={"Authorization": "Bearer wrong"}).status_code
        == 401
    )
    assert [x["id"] for x in c.get("/api/subagents/instances").json()] == ["dev", "once"]
    for path in ["relative", str(tmp_path / "missing"), __file__]:
        assert c.post(
            "/api/subagents/runs", json={"instance": "dev", "prompt": "go", "workspace": path}
        ).status_code in (400, 422)
    assert c.post("/api/subagents/runs", json={"instance": "dev", "prompt": " "}).status_code == 422
    assert not (tmp_path / "missing").exists()
    key = c.post("/api/subagents/runs", json={"instance": "once", "prompt": "go"}).json()["id"]
    assert wait(c, key)["run"]["status"] == "completed"
    assert c.post(f"/api/subagents/{key}/send", json={"message": "ok"}).status_code == 400
    rt.subagents.emit.assert_not_awaited()


def test_delegation(app_client):
    c, rt = app_client
    row = c.portal.call(
        rt.subagents.start, Context("web:owner", "owner", "agent", owner=True), "once", "hello"
    )
    assert wait(c, row["id"])["run"]["mode"] == "delegated"
    rt.subagents.emit.assert_awaited_once()


def test_cancel_capacity(app_client, monkeypatch):
    c, rt = app_client
    rt.config.value.limits.subagent_capacity = 1

    async def wait_forever(*args, **kwargs):
        await asyncio.sleep(30)

    monkeypatch.setattr("shiritaibot.subagent.run_process", wait_forever)
    body = {"instance": "dev", "prompt": "go"}
    key = c.post("/api/subagents/runs", json=body).json()["id"]
    assert c.post("/api/subagents/runs", json=body).status_code == 400
    assert c.post(f"/api/subagents/{key}/cancel").status_code == 200
    assert wait(c, key)["rounds"][0]["status"] == "cancelled"
    assert not rt.subagents.live
    rt.subagents.emit.assert_not_awaited()


@pytest.mark.parametrize(
    "kind,lines,output",
    [
        (
            "antigravity",
            [
                {"event": "init", "conversation_id": "a"},
                {"event": "message", "message": {"content": "partial"}},
                {"event": "result", "result": {"status": "SUCCESS", "response": "ok"}},
            ],
            "ok",
        ),
        (
            "deepseek_harness",
            [
                {"type": "session", "sessionId": "b"},
                {"type": "text", "text": "partial"},
                {"type": "tool_call", "tool": "test", "callId": "i"},
                {"type": "tool_result", "callId": "i", "error": {"code": "DENIED"}},
                {"type": "final", "text": "ok", "reason": {"kind": "completed"}},
            ],
            "ok",
        ),
    ],
)
def test_stream(kind, lines, output):
    from shiritaibot.subagent import OutputParser

    p = OutputParser(kind)
    events = []
    p.progress = lambda kind, text: events.append((kind, text))
    for line in lines:
        p.feed(json.dumps(line))
    assert events[0] == ("text", "partial")
    result = p.finish("")
    assert result["result"] == output
    if kind == "deepseek_harness":
        assert result["denied"]
        assert events[1] == ("tool", "test")


def test_native(app_client, tmp_path):
    c, rt = app_client
    rt.config.value.subagents = [SubagentConfig(id="native", kind="shiritaibot")]

    async def native(key, ctx, instance, path, prompt, system, *, progress):
        assert path == tmp_path.resolve()
        progress("tool", "probe")
        return "answer"

    rt.subagents.native.run = native
    key = c.post(
        "/api/subagents/runs",
        json={"instance": "native", "prompt": "test", "workspace": str(tmp_path)},
    ).json()["id"]
    turn = wait(c, key)["rounds"][0]
    assert turn["result"] == "answer" and turn["events"][0]["text"] == "probe"
    rt.subagents.emit.assert_not_awaited()


def test_cancel_during_final_commit(app_client, monkeypatch):
    c, rt = app_client
    original = rt.store.finish_subagent
    entered = Event()
    release = asyncio.Event()

    async def pending(row, record):
        entered.set()
        await asyncio.wait_for(release.wait(), 5)
        await original(row, record)

    monkeypatch.setattr(rt.store, "finish_subagent", pending)
    key = c.post("/api/subagents/runs", json={"instance": "once", "prompt": "done"}).json()["id"]
    assert entered.wait(5)

    async def cancel_twice():
        stops = [asyncio.create_task(rt.subagents.cancel(key)) for _ in range(2)]
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        release.set()
        await asyncio.gather(*stops)

    c.portal.call(cancel_twice)
    data = c.get(f"/api/subagents/{key}/messages").json()
    assert data["run"]["status"] == data["rounds"][0]["status"] == "completed"
    assert key not in rt.subagents.tasks
    assert not rt.subagents.live


@pytest.mark.parametrize("size", [20013, 260000])
@pytest.mark.parametrize("kind", ["claude_code", "shiritaibot"])
def test_round_retains_long_output(app_client, monkeypatch, size, kind):
    from shiritaibot.subagent import RESULT_LIMIT, TEXT_LIMIT

    c, rt = app_client
    rt.config.value.subagents = [SubagentConfig(id="long", kind=kind)]
    text = "A" * 5000 + "marker" + "Z" * (size - 5006)
    fake = AsyncMock(
        return_value=dict(
            stdout=json.dumps({"result": text, "session_id": "id"}),
            stderr="",
            exit_code=0,
            truncated=False,
        )
    )
    monkeypatch.setattr("shiritaibot.subagent.run_process", fake)
    monkeypatch.setattr(rt.subagents.native, "run", AsyncMock(return_value=text))
    key = c.post("/api/subagents/runs", json={"instance": "long", "prompt": "test"}).json()["id"]
    data = wait(c, key)
    turn = data["rounds"][0]
    assert len(data["run"]["result"]) == RESULT_LIMIT
    assert turn["truncated"] == (size > TEXT_LIMIT)
    if size <= TEXT_LIMIT:
        assert turn["result"] == text
    else:
        assert len(turn["result"]) == TEXT_LIMIT


def test_filter_before_paging_and_legacy_mode(app_client):
    c, rt = app_client

    async def seed():
        await rt.store.put("subagent_run", "old", {"mode": "direct", "status": "needs_input"})
        for i in range(501):
            await rt.store.put("subagent_run", str(i), {"status": "completed"})

    c.portal.call(seed)
    path = "/api/records/subagent_run?page_size=20"
    old = c.get(path + "&page=1&mode=direct&status=needs_input").json()
    assert old["total"] == 1 and old["items"][0]["id"] == "old"
    assert c.get(path + "&page=1&mode=direct&status=completed").json()["total"] == 0
    legacy = c.get(path + "&page=26&mode=delegated").json()
    assert legacy["total"] == 501 and len(legacy["items"]) == 1
    assert c.get(path + "&page=26").json()["items"][-1]["id"] == "old"


def test_distinguish_tool_progress_from_streaming(app_client):
    c, rt = app_client
    rt.config.value.subagents.append(SubagentConfig(id="builtin", kind="shiritaibot"))
    caps = {
        a["kind"]: (a["streaming"], a["tool_progress"])
        for a in c.get("/api/subagents/instances").json()
    }
    assert caps == {"codex": (True, True), "generic": (False, False), "shiritaibot": (False, True)}
