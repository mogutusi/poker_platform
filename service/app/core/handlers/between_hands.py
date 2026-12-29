"""两手之间的准备状态及倒计时事件。"""

from app.core.commands import ExtendNextHand
from app.core.domain import NextHand, Room, Work
from app.core.enums import UserStatus
from app.core.errors import Err, ErrorCode
from app.core.events import Event, NextHandTimer
from app.core.handlers.shared import ReduceResult, seat_of


NEXT_HAND_EXTEND_SECONDS = 10  # 「+10 秒」每次加多少(0117;秒数对客户端只是展示,真正的到期时刻在 shell Timer)


# ── 两手之间的倒计时(0117)──
def next_eligible(room: Room) -> list[str]:
    # 下一手该打的人:坐着、有筹码、没坐出 / 没掉线(SITTING_IN 或已准备)。按座位号排。
    out: list[str] = []
    for s in room.seats:
        if s is None or s.points <= 0:
            continue
        if room.users_in_room.get(s.nickname) in (UserStatus.SITTING_IN, UserStatus.READY_TO_PLAY):
            out.append(s.nickname)
    return out


def next_hand_event(work: Work, room: Room, **kw: object) -> NextHandTimer:
    assert work.room_name is not None and room.next_hand is not None
    return NextHandTimer(
        room=work.room_name,
        token=room.next_hand.token,
        votes=tuple(n for n in next_eligible(room) if n in room.next_hand.votes),
        eligible=tuple(next_eligible(room)),
        **kw,  # type: ignore[arg-type]
    )


def cancel_next_hand(work: Work, room: Room) -> list[Event]:
    if room.next_hand is None:
        return []
    event = next_hand_event(work, room, active=False)
    # 丢弃本轮投票。恢复时 open_next_hand 分配新 token，已入队的到期命令也会失效。
    room.next_hand = None
    return [event]


def refresh_next_hand(work: Work, room: Room) -> list[Event]:
    # 两手之间「谁能打」变了(0117):
    #   在倒计时、能打的不够两个了 → 收起(各自 Ready + Start);
    #   在倒计时、名单变了 → 广播新名单(剩余时间不变);全员都点过「下一手」→ 不等了(交给下一次点或到点)
    #   没在倒计时、打过至少一手、现在够两个人(比如筹码刚批下来)→ 开一轮倒计时
    if room.hand is not None or room.paused or room.next_hand_delay <= 0 or room.require_manual_start:
        return []
    eligible = next_eligible(room)
    if room.next_hand is not None:
        if len(eligible) < 2:
            return cancel_next_hand(work, room)
        return [next_hand_event(work, room)]
    if room.hand_seq > 0 and len(eligible) >= 2:
        return open_next_hand(work, room)
    return []


def open_next_hand(work: Work, room: Room) -> list[Event]:
    # 一手结束:够两个人能打就开始倒计时(房间配置 next_hand_delay 秒;0 = 不自动,旧行为:各自 Ready + Start)。
    if room.paused or room.require_manual_start or room.next_hand_delay <= 0 or len(next_eligible(room)) < 2:
        room.next_hand = None
        return []
    room.next_hand_token += 1
    room.next_hand = NextHand(token=room.next_hand_token)
    return [next_hand_event(work, room, set_seconds=float(room.next_hand_delay))]


def extend_next_hand(work: Work, cmd: ExtendNextHand) -> ReduceResult:
    room = work.room
    nick = cmd.origin
    if room is None or nick is None or nick not in room.users_in_room:
        return [], Err(ErrorCode.NOT_IN_ROOM, f"{nick} 不在房间里")
    if room.paused:
        return [], Err(ErrorCode.TABLE_PAUSED, "主持人已暂停开局")
    if room.next_hand is None or room.hand is not None:
        return [], Err(ErrorCode.NO_HAND, "现在没有在等下一手")
    if seat_of(room, nick) is None:
        return [], Err(ErrorCode.NOT_YOUR_SEAT, f"{nick} 没坐下,不能加时")
    return [next_hand_event(work, room, add_seconds=float(NEXT_HAND_EXTEND_SECONDS))], None
