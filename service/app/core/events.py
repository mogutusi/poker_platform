from dataclasses import dataclass

from app.wire.server import ServerMessage  # core 可 import wire DTO(models.md);Broadcast/Personal 的 msg 类型


class PersistPayload:
    """声明持久化意图，由 shell 区分余额事务和延迟事件。"""


@dataclass(frozen=True, slots=True)
class Event:
    pass


@dataclass(frozen=True, slots=True)
class Broadcast(Event):
    room: str  # 发给该房间全体在房成员
    msg: ServerMessage  # wire 报文(投影时已按隐私裁剪)


@dataclass(frozen=True, slots=True)
class Personal(Event):
    nick: str  # 单一收件人(底牌 / StateSnapshot / UserLeft 回执)
    msg: ServerMessage  # 只发给该 nick 的 wire 报文


@dataclass(frozen=True, slots=True)
class TurnChanged(Event):
    room: str  # 要(重)起行动倒计时的房间
    acting_nick: str  # 新行动者;Timer 据它构造 Timeout
    hand_seq: int  # 当前 hand.seq(房内单调),与 room/epoch 一起构成 Timeout 的身份(见 changes/0090)
    epoch: int  # 当前 hand.epoch,供 Timeout staleness
    timeout_s: float | None = None  # 这次倒计时多长;None = 行动倒计时(gameconfig.ACTION_TIMEOUT)。发两次表态窗口用它(0115)


@dataclass(frozen=True, slots=True)
class NextHandTimer(Event):
    # 两手之间的倒计时(0117):shell 的 Timer 据它排「到点开下一手」,dispatch 再把剩余时间连同谁点了
    # 「下一手」广播给全房(剩余时间只有 shell 知道,core 不读钟)。
    room: str
    token: int
    set_seconds: float | None = None  # 新开一轮倒计时:多少秒
    add_seconds: float = 0  # 「+10 秒」:在原到期时刻上加
    active: bool = True  # False = 倒计时作废(人不够了),通知客户端收起
    votes: tuple[str, ...] = ()
    eligible: tuple[str, ...] = ()  # 这一手该打的人(全点了就立刻开)


@dataclass(frozen=True, slots=True)
class BustTimer(Event):
    # 输光后的决定计时(0125):shell Timer 到点投 BustExpired(room, nick, token)。
    room: str
    nick: str
    token: int
    seconds: float


@dataclass(frozen=True, slots=True)
class ClearAction(Event):
    room: str  # 停该房行动倒计时(手结束)


@dataclass(frozen=True, slots=True)
class Persist(Event):
    payload: PersistPayload  # 只传快照值，不能持有 Work 的可变引用
