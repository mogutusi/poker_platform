# world:GameLoop 工作副本的 checkout / commit(见 storage.md)。
# checkout(world, cmd):解析目标房 + 深拷贝(目标房 + users 表)→ Work;reduce 只改副本。
# commit(world, work):成功时把副本装回 world(替换引用,含房间增/删/替换 + users 表替换);失败不 commit = 回滚。

import copy

from app.core.commands import (
    Cleanup,
    Command,
    Connect,
    BustExpired,
    Disconnect,
    GrantChips,
    JoinRoom,
    NextHandDue,
    Timeout,
)
from app.core.domain import Work, World
from app.core.reduce import RIT_TIMER_NICK

# Work 的类型定义已上移到 core/domain(reduce 的操作面,守「core 不 import shell」);
# checkout/commit 仍是 shell 的模块级函数,负责构造/落定工作副本(见 storage.md)。


def _target_room(world: World, cmd: Command) -> str | None:
    # 按命令类型解析目标房(见 storage.md):JoinRoom 自带 room;系统命令看 nick;
    # 其余 wire 命令看 origin。nick 不在 world.users(纯大厅)→ 无房。
    if isinstance(cmd, JoinRoom):
        return cmd.room
    if isinstance(cmd, BustExpired):
        return cmd.room  # 输光后的决定计时(0125):按排队时的房名路由
    if isinstance(cmd, NextHandDue):
        return cmd.room  # 两手之间的倒计时(0117):按排队时的房名路由
    if isinstance(cmd, GrantChips):
        # 批准加筹码(0117):人在哪个房就进哪个房;不在任何房(大厅 / 离线)→ 无房,reduce 直接记账加账户
        target = world.users.get(cmd.target)
        return target.room if target is not None else None
    if isinstance(cmd, Timeout) and cmd.nick == RIT_TIMER_NICK:
        # 「发两次」表态窗口的计时器(0115)不属于任何玩家:按它排队时记下的房名路由(reduce 里再校验 seq/epoch)。
        return cmd.room
    if isinstance(cmd, (Connect, Disconnect, Timeout, Cleanup)):
        nick = cmd.nick
    else:
        nick = cmd.origin
    if nick is None:
        return None
    user = world.users.get(nick)
    return user.room if user is not None else None


def checkout(world: World, cmd: Command) -> Work:
    room_name = _target_room(world, cmd)
    existing = world.rooms.get(room_name) if room_name is not None else None
    return Work(
        room_name=room_name,
        room=copy.deepcopy(existing),
        users=copy.deepcopy(world.users),
    )


def commit(world: World, work: Work) -> None:
    world.users = work.users  # users 表整份替换
    if work.room_name is None:
        return
    if work.room is None:
        world.rooms.pop(work.room_name, None)  # reduce 置 None = 销毁空房
    else:
        world.rooms[work.room_name] = work.room  # 新建或替换,统一写回引用
