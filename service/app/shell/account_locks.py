"""进房、改名、资金变更按账号串行。每个操作只持有一个目标 UID 的锁。"""
import asyncio
from weakref import WeakValueDictionary


class AccountLocks:
    def __init__(self) -> None:
        self._locks: WeakValueDictionary[int, asyncio.Lock] = WeakValueDictionary()

    def for_uid(self, uid: int) -> asyncio.Lock:
        # 单事件循环，查找和登记之间没有 await。持有者和等待者都强引用同一把锁。
        lock = self._locks.get(uid)
        if lock is None:
            lock = self._locks[uid] = asyncio.Lock()
        return lock
