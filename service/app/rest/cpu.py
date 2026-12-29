"""只在工作线程运行无共享可变状态的计算。牌局、数据库会话和会话表留在主循环。"""

from collections.abc import Callable
from typing import TypeVar

from anyio import CapacityLimiter, to_thread

_T = TypeVar("_T")
_capacity = CapacityLimiter(2)


async def run_cpu(func: Callable[..., _T], *args: object) -> _T:
    # 统计和账号共用两个并发名额，避免多人同时上线时挤占整个线程池。
    return await to_thread.run_sync(func, *args, limiter=_capacity)
