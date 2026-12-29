"""通用类型、座位查询和牌面投影。"""

from app.core.cards import Card
from app.core.domain import Hand, Player, Room
from app.core.enums import HandStatus
from app.core.errors import Err
from app.core.events import Event
from app.core.rules import betting
from app.wire.server import PlayerView


ReduceResult = tuple[list[Event], Err | None]


# 「发两次」表态窗口在 Timer 里的占位行动者名(0115):Timer 一房一表,窗口期没有真正的行动者,
# 到点投回来的 Timeout 带着它,timeout 据此认出是表态窗口到期。昵称不可能以 * 开头,不会撞名。
RIT_TIMER_NICK = "*rit*"


def shown_str(hole: tuple[Card, Card] | None, shown: set[int]) -> str:
    # 别人看得到的底牌,如 "AsKd" / "As??" / "??Kd";一张没亮 → ""(0116)
    if hole is None or not shown:
        return ""
    return "".join(c.to_treys() if i in shown else "??" for i, c in enumerate(hole))


# ── 纯计算 helper(发牌 / 位次 / 底池)──
def deal_board(hand: Hand, status: HandStatus) -> None:
    # 发该街公共牌(不烧牌):从 hand.deck 顺取。start_hand 已校验牌堆够 2N+5,故不缺牌。
    if status is HandStatus.FLOP:
        hand.flop = (hand.deck.pop(0), hand.deck.pop(0), hand.deck.pop(0))
    elif status is HandStatus.TURN:
        hand.turn = hand.deck.pop(0)
    elif status is HandStatus.RIVER:
        hand.river = hand.deck.pop(0)


def run_out_board(hand: Hand) -> None:
    # 一次发齐所有未发公共牌(≤1 人可行动 / born-all-in 时);已发的不动(幂等)。
    if hand.flop is None:
        deal_board(hand, HandStatus.FLOP)
    if hand.turn is None:
        deal_board(hand, HandStatus.TURN)
    if hand.river is None:
        deal_board(hand, HandStatus.RIVER)


def board_cards(hand: Hand) -> list[Card]:
    # 当前已发公共牌(flop → turn → river 顺序)。
    cards: list[Card] = list(hand.flop) if hand.flop is not None else []
    if hand.turn is not None:
        cards.append(hand.turn)
    if hand.river is not None:
        cards.append(hand.river)
    return cards


def postflop_first(hand: Hand, *, room: Room | None) -> int | None:
    # postflop 首行动 = 庄家下一位起第一个 ACTIVE(≥3 人为 SB 位;heads-up 为 BB);见 rules.md ①。
    assert room is not None
    button_idx = next(i for i, p in enumerate(hand.players) if p.seat_position == room.button_position)
    return betting.next_active_position(hand, button_idx)


def player_views(hand: Hand) -> tuple[PlayerView, ...]:
    # 在手玩家的出站投影(行动序、快照值、结构上无底牌)。HandStarted / HandStatusChanged /
    # StateSnapshot 三处同一份投影,别各抄一遍——抄一遍就多一处会漏改的地方。
    return tuple(
        PlayerView(
            seat_position=p.seat_position,
            nickname=p.nickname,
            points=p.points,
            bet_amount=p.bet_amount,
            status=p.status,
        )
        for p in hand.players
    )


def pot_total(hand: Hand) -> int:
    # 当前总底池:已并入的 contributed + 各人本街尚未并入的 bet_amount。
    return sum(hand.contributed.values()) + sum(p.bet_amount for p in hand.players)


def by_nick(hand: Hand, nick: str) -> Player:
    return next(p for p in hand.players if p.nickname == nick)


def seat_of(room: Room, nick: str) -> int | None:
    # 返回 nick 占用的座位下标;未就座(大厅/观战)为 None。
    for i, s in enumerate(room.seats):
        if s is not None and s.nickname == nick:
            return i
    return None


def new_here_of(room: Room, nick: str) -> bool | None:
    # 该 nick 座位的 new_here(下一手是否仍需付入局费,rules.md ①);未就座为 None,与 seat_position 同语义。
    seat = seat_of(room, nick)
    return room.seats[seat].new_here if seat is not None else None  # type: ignore[union-attr]


def player_in_hand(hand: Hand | None, nick: str) -> Player | None:
    # 返回 nick 在当前手内的 Player;不在本手(观战/坐出/两手之间)为 None。
    if hand is None:
        return None
    for p in hand.players:
        if p.nickname == nick:
            return p
    return None
