"""主持仅负责本桌规则。继任按成员加入顺序，不授予任何账户权限。"""

from app.core.commands import TransferHost
from app.core.domain import Room, Work
from app.core.enums import UserStatus
from app.core.errors import Err, ErrorCode
from app.core.handlers.shared import ReduceResult


def _available(room: Room, nick: str) -> bool:
    return room.users_in_room.get(nick, UserStatus.OFFLINE) is not UserStatus.OFFLINE and nick not in room.leaving


def select_host(room: Room) -> str:
    """仅对非空房调用。全员掉线时保留一位名义主持，第一位回桌者自动接任。"""
    if room.host is not None and _available(room, room.host):
        return room.host
    for nick in room.users_in_room:
        if _available(room, nick):
            return nick
    if room.host is not None and room.host in room.users_in_room:
        return room.host
    return next(iter(room.users_in_room))


def require_host(room: Room, nick: str) -> Err | None:
    if not _available(room, nick) or select_host(room) != nick:
        return Err(ErrorCode.NOT_ROOM_HOST, "只有本桌在线主持人可以操作")
    return None


def transfer_host(work: Work, cmd: TransferHost) -> ReduceResult:
    room = work.room
    if room is None or cmd.origin is None or cmd.origin not in room.users_in_room:
        return [], Err(ErrorCode.NOT_IN_ROOM, "不在房间内")
    if err := require_host(room, cmd.origin):
        return [], err
    if cmd.target == cmd.origin or not _available(room, cmd.target):
        return [], Err(ErrorCode.HOST_UNAVAILABLE, "请选择另一位在线成员")
    room.host = cmd.target
    return [], None  # 与离房、断线等自动交接一道在 reduce 末尾发布
