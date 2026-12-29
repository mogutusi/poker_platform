import logging
from types import SimpleNamespace

from app.core.commands import BuyIn, Connect
from app.shell import inbox as inbox_module
from app.shell.inbox import CommandInbox


async def test_metrics_have_bounded_window_and_no_command_details(monkeypatch, caplog):
    now = 1000.0
    monkeypatch.setattr(inbox_module, "time", SimpleNamespace(monotonic=lambda: now))
    inbox = CommandInbox(maxsize=2)
    cmd = Connect(origin=None, nick="sensitive")
    await inbox.put(cmd)
    inbox.put_nowait(cmd)
    now += 0.025
    assert await inbox.get() is cmd
    now += 0.003
    inbox.task_done()
    inbox.observe_tick(0.06)
    expected = {
        "depth": 1, "capacity": 2, "high_water": 2, "handled": 1, "max_wait_ms": 25,
        "max_handle_ms": 3, "max_tick_lag_ms": 60, "system_retries": 0,
    }
    assert inbox.snapshot() == expected
    now += 60
    with caplog.at_level(logging.INFO):
        inbox.observe_tick(0.001)
        inbox.observe_tick(0)
    assert len(caplog.records) == 1
    assert all(getattr(caplog.records[0], k) == v for k, v in expected.items())
    assert "sensitive" not in str(vars(caplog.records[0]))
    assert inbox.snapshot()["high_water"] == 1 and inbox.snapshot()["handled"] == 0


async def test_in_flight_command_stays_pending_until_task_done():
    inbox = CommandInbox(maxsize=2)
    cmd = BuyIn(origin="alice", seat=0, amount=5000)
    assert await inbox.offer(cmd)
    assert await inbox.get() is cmd
    # GameLoop 等待余额落库期间，同一操作仍然禁止重复入队。
    assert not await inbox.offer(BuyIn(origin="alice", seat=0, amount=5000))
    assert inbox.empty()
    inbox.task_done()
    assert await inbox.offer(cmd)
    assert await inbox.get() is cmd
    inbox.task_done()
    await inbox.join()
