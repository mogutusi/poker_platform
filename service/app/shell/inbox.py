"""GameLoop 的单消费者 FIFO。观测值只含计数与耗时，不保留命令内容。"""

import asyncio
import logging
import time
from collections import deque
from collections.abc import Callable

from app.core.commands import Command
from app.shell.pending import PendingCommands

log = logging.getLogger(__name__)


class CommandInbox(asyncio.Queue[Command]):
    def __init__(self, maxsize: int) -> None:
        super().__init__(maxsize=maxsize)
        self.pending = PendingCommands()
        self._queued_at: deque[float] = deque()
        self._active: tuple[Command, float] | None = None
        self._retry: Callable[[], None] | None = None
        self._reset_window(time.monotonic())

    def _reset_window(self, now: float) -> None:
        self._window_start = now
        self._high_water = self.qsize()
        self._handled = 0
        self._max_wait = self._max_handle = self._max_tick_lag = 0.0
        self._system_retries = 0

    async def offer(self, cmd: Command) -> bool:
        return await self.pending.offer(self, cmd)

    def put_nowait(self, item: Command) -> None:
        super().put_nowait(item)
        self._queued_at.append(time.monotonic())
        self._high_water = max(self._high_water, self.qsize())

    def get_nowait(self) -> Command:
        cmd = super().get_nowait()
        started_at = time.monotonic()
        self._active = (cmd, started_at)
        self._max_wait = max(self._max_wait, started_at - self._queued_at.popleft())
        # 利用刚腾出的空位。按 FIFO 追加到尾部，在主循环等待本条余额提交之前完成，
        # 避免用户命令反复占满空位导致系统命令一直无法投递。
        if self._retry is not None:
            retry, self._retry = self._retry, None
            try:
                retry()
            except Exception:
                log.exception("system command retry failed, timer will retry on next tick")
        return cmd

    def retry_on_space(self, retry: Callable[[], None]) -> None:
        # 只有一个 Timer。它自己保留尚未入队的条目，无须另起任务或无界队列。
        self._system_retries += 1
        self._retry = retry

    def task_done(self) -> None:
        if self._active is not None:
            cmd, started_at = self._active
            # 等待余额入库期间仍有其它协程在收帧，直到命令处理结束才解除去重。
            self.pending.release(cmd)
            self._max_handle = max(self._max_handle, time.monotonic() - started_at)
            self._active = None
            self._handled += 1
        super().task_done()

    def snapshot(self) -> dict[str, int | float]:
        return {
            "depth": self.qsize(),
            "capacity": self.maxsize,
            "high_water": self._high_water,
            "handled": self._handled,
            "max_wait_ms": round(self._max_wait * 1000, 2),
            "max_handle_ms": round(self._max_handle * 1000, 2),
            "max_tick_lag_ms": round(self._max_tick_lag * 1000, 2),
            "system_retries": self._system_retries,
        }

    def observe_tick(self, lag: float) -> None:
        self._max_tick_lag = max(self._max_tick_lag, lag)
        now = time.monotonic()
        if now - self._window_start >= 60:
            log.info("game queue summary", extra=self.snapshot())
            self._reset_window(now)
