"""A watch whose persisted state came back empty must rebuild the baseline, never re-fire."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from shiritaibot.core import fingerprint
from shiritaibot.watch import WatchManager
from shiritaibot.watch.models import Observation


def make_row(**over):
    row = {
        "id": "w1",
        "definition_version": 1,  # 有此键时 upgrade_baseline 直接返回
        "status": "active",
        "expires_at": None,
        "script": "",
        "probe": {"type": "http", "params": {"url": "https://example.com/feed"}},
        "needs_baseline": False,
        "fire_on_initial": False,
        "baseline_at": None,
        "baseline_fingerprint": None,
        "state": {},
        "state_size": 0,
        "cursor": "etag-1",
        "last_probe_error": "",
        "errors": 0,
        "fires": 0,
    }
    row.update(over)
    return row


def make_manager(observation):
    mgr = WatchManager.__new__(WatchManager)
    mgr.store = Mock()
    mgr.store.get = AsyncMock(return_value=None)
    mgr.storage = Mock()
    mgr.probes = Mock()
    seen_rows = []
    mgr.probes.observe = AsyncMock(
        side_effect=lambda row, ctx: (seen_rows.append(dict(row)), observation)[1]
    )
    mgr.app = SimpleNamespace(
        config=SimpleNamespace(
            value=SimpleNamespace(
                watch=SimpleNamespace(
                    max_state_bytes=65536, script_max_steps=1000, script_timeout_ms=5000
                )
            )
        ),
        registry=SimpleNamespace(secrets=[]),
    )
    mgr.next_check = Mock(return_value=1234.0)
    mgr.probe_health = Mock()
    mgr.replay_sample = Mock(return_value=None)
    mgr.record = Mock()
    mgr.save = AsyncMock()
    mgr.deliver = AsyncMock()
    mgr.wake = asyncio.Event()
    mgr.seen_rows = seen_rows
    return mgr


def test_state_loss_rebuilds_baseline_without_firing():
    # 曾有过 state（序列化长度 7），某次检查却读到空 state：
    # 必须切换到基线路径全量重取，并抑制本轮触发，而不是把整份快照当新增。
    row = make_row(state={}, state_size=7)
    obs = Observation(
        data={"status": 200, "json": {"seq": [1, 2, 3]}},
        cursor="etag-2",
        default_triggered=True,  # 空脚本回显 default：即使判为命中也必须被基线抑制
    )
    mgr = make_manager(obs)
    asyncio.run(mgr.sample(row, Mock()))

    observed_row = mgr.seen_rows[0]  # 调用时刻的快照
    assert observed_row["cursor"] == ""  # 读取快照前已切基线路径，清空 cursor 全量重取
    assert observed_row["needs_baseline"] is True
    assert row["state_reset_at"]  # 记录 state 重置时间
    assert row["needs_baseline"] is False  # 本轮完成基线重建
    assert row["baseline_at"]
    assert row["baseline_fingerprint"] == fingerprint(obs.data)
    assert row["state_size"] == 0  # 空 state 记 0
    assert row["fires"] == 0  # 没有触发
    assert mgr.record.call_args.args[1] == "baseline"  # 结果是基线，不是 triggered
    mgr.save.assert_awaited_once()


def test_stateless_watch_is_not_flagged_as_state_loss():
    # 不使用 state 的脚本 state 恒为空、state_size 恒为 0，
    # 不能被误判成 state 丢失而每轮重建基线（否则 watch 从此不再触发）。
    row = make_row(state={}, state_size=0)
    obs = Observation(data={"status": 200, "json": {}}, cursor="etag-2")
    mgr = make_manager(obs)
    asyncio.run(mgr.sample(row, Mock()))

    observed_row = mgr.seen_rows[0]  # 调用时刻的快照
    assert observed_row["cursor"] == "etag-1"  # 沿用 cursor，未走基线路径
    assert observed_row["needs_baseline"] is False
    assert "state_reset_at" not in row
    assert row["needs_baseline"] is False
    assert row["baseline_at"] is None
    assert row["state_size"] == 0
    assert mgr.record.call_args.args[1] == "checked"
