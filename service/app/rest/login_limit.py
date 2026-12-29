"""单进程登录准入。只在事件循环操作状态，无需数据库锁或按 IP 分配额度。"""

import asyncio
import math
from collections import OrderedDict
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from time import monotonic

from fastapi import HTTPException

_PROCESSING = 2  # 包含数据库读取，密码计算另受共享 run_cpu 限制
_WAITING = 8
_PASSWORD_FAILURES = 5
_COOLDOWN_SECONDS = 30
_TRACKED_NAMES = 1024  # 只记录已通过 K_user 校验的真实账号


def busy(seconds: float = 1) -> HTTPException:
    return HTTPException(
        status_code=429,
        detail="login busy",
        headers={"Retry-After": str(max(1, math.ceil(seconds)))},
    )


class LoginLimit:
    def __init__(self, clock: Callable[[], float] = monotonic):
        self._clock = clock
        self._slots = asyncio.Semaphore(_PROCESSING)
        self._pending: set[str] = set()
        self._failures: OrderedDict[str, tuple[int, float]] = OrderedDict()

    @asynccontextmanager
    async def admit(self, name: str) -> AsyncIterator[None]:
        # 申请时无 await。一个账号最多占用一个处理或排队名额。
        _, until = self._failures.get(name, (0, 0.0))
        if until:
            left = until - self._clock()
            if left > 0:
                raise busy(left)
            self._failures.pop(name)
        if name in self._pending or len(self._pending) >= _PROCESSING + _WAITING:
            raise busy()
        self._pending.add(name)
        try:
            async with self._slots:
                yield
        finally:
            self._pending.remove(name)  # 包括排队取消、数据库异常和客户端断开

    def failed_password(self, name: str) -> None:
        count, _ = self._failures.pop(name, (0, 0.0))
        count += 1
        until = self._clock() + _COOLDOWN_SECONDS if count >= _PASSWORD_FAILURES else 0.0
        self._failures[name] = (count, until)
        if len(self._failures) > _TRACKED_NAMES:
            self._failures.popitem(last=False)

    def succeeded(self, name: str) -> None:
        self._failures.pop(name, None)
