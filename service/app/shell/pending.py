"""只合并仍在等待处理的用户命令。跨回合、跨余额版本的重发由 core 判断。"""

import asyncio

from app.core.commands import BuyIn, Command, JoinRoom, NextHandVote, PlayerAction, StartHand


def _key(cmd: Command) -> object:
    # 去掉服务端附加的时间、载入的资料等。同一回合最多排一次行动。
    match cmd:
        case PlayerAction():
            return (PlayerAction, cmd.origin, cmd.turn_id)
        case StartHand():
            return (StartHand, cmd.origin, cmd.seat)
        case NextHandVote():
            return (NextHandVote, cmd.origin)
        case JoinRoom():
            return (JoinRoom, cmd.origin, cmd.room)
        case _:
            # frozen dataclass 的相等性包含命令类型、origin 和完整参数。
            return cmd


class PendingCommands:
    def __init__(self) -> None:
        # 投注/买入在整个排队和提交期间按回合/余额去重。其余只合并同一用户相邻的相同意图，
        # 避免把“进房→退房→再进同房”或“准备→取消→准备”的第三步误当成第一步的重发。
        self._waiting: dict[object, Command] = {}
        self._last: dict[str, Command] = {}

    async def offer(self, inbox: asyncio.Queue[Command], cmd: Command) -> bool:
        if cmd.origin is None:
            await inbox.put(cmd)
            return True
        last = self._last.get(cmd.origin)
        key = _key(cmd)
        if key in self._waiting or (last is not None and _key(last) == key):
            return False
        self._last[cmd.origin] = cmd
        if isinstance(cmd, (PlayerAction, BuyIn)):
            self._waiting[key] = cmd
        try:
            await inbox.put(cmd)
        except BaseException:
            # 满队列背压时可能断线取消，不能让这名用户永久失去此操作。
            self.release(cmd)
            raise
        return True

    def release(self, cmd: Command) -> None:
        if cmd.origin is not None:
            if self._last.get(cmd.origin) is cmd:
                del self._last[cmd.origin]
            key = _key(cmd)
            if self._waiting.get(key) is cmd:
                del self._waiting[key]
