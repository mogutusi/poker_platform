"""把一次命令的持久化意图分为紧急事务和可延迟的事件。"""
from dataclasses import replace
from datetime import datetime, timezone
from uuid import uuid4

from app import gameconfig
from app.core.commands import Command, GrantChips
from app.core.domain import Room, Work, World
from app.core.events import Event, Persist
from app.core.records import ChipGrantWrite, HandRecordWrite, PointsWrite
from app.db.ledger import BalanceChange, Settlement


def _stacks(room: Room | None) -> dict[str, int]:
    # 局中以本手开始前的锁筹快照为准。发牌、行动不改这个值。
    if room is None:
        return {}
    return {
        s.nickname: s.points + s.in_game_points
        for s in room.seats if s
    }


def prepare(world: World, work: Work, cmd: Command, events: list[Event]) -> tuple[Settlement | None, list[Event]]:
    urgent = (PointsWrite, HandRecordWrite, ChipGrantWrite)
    records = [e.payload for e in events if isinstance(e, Persist) and isinstance(e.payload, urgent)]
    if not records:
        return None, events
    now = datetime.now(timezone.utc)
    room = work.room_name or ""
    before, after = _stacks(world.rooms.get(room)), _stacks(work.room)
    # 只看该桌相关用户。已经离房的用户也在旧 world 中，能取到原始 uid 和余额。
    accounts = {p.uid: p.points for p in records if isinstance(p, PointsWrite)}
    hand = next((replace(p, end_time=now, build=gameconfig.BUILD_ID)
                 for p in records if isinstance(p, HandRecordWrite)), None)
    grant = next((p for p in records if isinstance(p, ChipGrantWrite)), None)
    changes = []
    for nick in sorted(set(before) | set(after)):
        user = world.users[nick]
        old, new = before.get(nick, 0), after.get(nick, 0)
        delta = accounts.pop(user.uid, user.points) - user.points
        if delta or old != new:
            changes.append(BalanceChange(user.uid, old, new, delta, user.points))
    if accounts:
        raise ValueError("account write with no matching table participant")
    member = None
    if grant:
        # 发分只修改收款人的工作副本。排队期间可能改名、进出房，不能按旧昵称找人。
        member = next((u for u in world.users.values() if u.uid == grant.target_uid), None)
        held = 0
        if member is not None:
            room = member.room
            held = _stacks(world.rooms[room]).get(member.nickname, 0)
            work.users.write(member.nickname, points=member.points + grant.amount)
        changes.append(BalanceChange(grant.target_uid, held, held, grant.amount, member.points if member else None))
        grant = replace(grant, created_at=now, credit=False)
    batch = Settlement(
        uuid4().hex, "settlement" if hand else type(cmd).__name__, room, now, tuple(changes),
        hand, grant, cmd.request_id if isinstance(cmd, GrantChips) else None,
        target_in_room=member is not None,
    )
    return batch, [e for e in events if not (isinstance(e, Persist) and isinstance(e.payload, urgent))]
