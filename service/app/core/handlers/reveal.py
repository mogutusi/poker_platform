"""主动亮牌和兔子牌。"""

from app.core.commands import RabbitHunt, ShowCards
from app.core.domain import Work
from app.core.enums import PlayerStatus, UserStatus
from app.core.errors import Err, ErrorCode
from app.core.events import Broadcast, Persist
from app.core.handlers.shared import ReduceResult, seat_of, shown_str
from app.core.records import ShownCardsWrite
from app.wire.server import CardsShown, RabbitHunted


def rabbit_hunt(work: Work, cmd: RabbitHunt) -> ReduceResult:
    # 兔子牌(0118):两手之间,房里任何人都能点;亮给全桌看一次(再点不重复)。只看,不改任何结果和记录。
    room = work.room
    nick = cmd.origin
    if room is None or nick is None or nick not in room.users_in_room:
        return [], Err(ErrorCode.NOT_IN_ROOM, f"{nick} 不在房间里")
    last = room.last_hand
    if room.hand is not None or last is None or not last.rabbit:
        return [], Err(ErrorCode.NO_RABBIT, "现在没有兔子牌可看")
    if last.rabbit_hunted:
        return [], None
    last.rabbit_hunted = True
    return [
        Broadcast(
            room=work.room_name,
            msg=RabbitHunted(nickname=nick, board=tuple(last.board), cards=tuple(last.rabbit)),
        )
    ], None


def show_cards(work: Work, cmd: ShowCards) -> ReduceResult:
    # 亮牌(0116 / 0117 / 0119)。两种时机:
    #   手牌进行中:只剩两个人(单挑)时,还在局的人可以亮**一张**给对面看,也可以收回(cards=() = 收回),
    #               收回后只能再亮同一张(不能换另一张,免得前后亮出两张)。结束时亮着的那张照样留在桌上、记进手牌历史。
    #   两手之间:上一手发到牌、**还坐在桌上打**(没起身 / 没暂离)的人,可以亮一张或两张;亮了不收回。
    #             新一手开始就不能亮了。
    room = work.room
    nick = cmd.origin
    if room is None or nick is None or nick not in room.users_in_room:
        return [], Err(ErrorCode.NOT_IN_ROOM, f"{nick} 不在房间里")
    picked = set(cmd.cards)
    if not picked <= {0, 1}:
        return [], Err(ErrorCode.NOTHING_TO_SHOW, f"亮哪张?只能是 0(左)/ 1(右),收到 {cmd.cards}")
    hand = room.hand
    if hand is not None:
        live = [p for p in hand.players if p.status is not PlayerStatus.FOLDED]
        me = next((p for p in live if p.nickname == nick), None)
        if me is None or len(live) != 2 or me.hole_cards is None or nick in room.leaving:
            return [], Err(ErrorCode.NOTHING_TO_SHOW, "手牌进行中只有单挑时,还在局的人才能亮牌")
        if len(picked) > 1:
            return [], Err(ErrorCode.NOTHING_TO_SHOW, "手牌进行中只能亮一张")
        locked = hand.show_locked.get(nick)
        if picked and locked is not None and picked != {locked}:
            return [], Err(ErrorCode.NOTHING_TO_SHOW, "这手已经亮过另一张了,只能再亮那一张")
        if picked:
            hand.show_locked[nick] = next(iter(picked))
        if hand.shown.get(nick, set()) == picked:
            return [], None  # 没变:幂等
        if picked:
            hand.shown[nick] = set(picked)
        else:
            hand.shown.pop(nick, None)  # 收回
        return [
            Broadcast(
                room=work.room_name,
                msg=CardsShown(
                    nickname=nick,
                    seat_position=me.seat_position,
                    left=me.hole_cards[0] if 0 in picked else None,
                    right=me.hole_cards[1] if 1 in picked else None,
                ),
            )
        ], None
    if not picked:
        return [], Err(ErrorCode.NOTHING_TO_SHOW, "手牌结束后亮了就不能收回")
    last = room.last_hand
    status = room.users_in_room.get(nick)
    if (
        last is None
        or nick not in last.holes
        or seat_of(room, nick) is None
        or status in (UserStatus.SITTING_OUT, UserStatus.WATCHING, UserStatus.OFFLINE)
    ):
        return [], Err(ErrorCode.NOTHING_TO_SHOW, f"{nick} 现在没有可亮的牌(离座 / 暂离后不能再亮)")
    already = last.shown.setdefault(nick, set())
    if picked <= already:
        return [], None  # 已经亮过了:幂等
    already |= picked
    hole = last.holes[nick]
    return [
        Broadcast(
            room=work.room_name,
            msg=CardsShown(
                nickname=nick,
                seat_position=last.seats.get(nick),
                left=hole[0] if 0 in already else None,
                right=hole[1] if 1 in already else None,
            ),
        ),
        Persist(payload=ShownCardsWrite(record_key=last.record_key, uid=last.uids[nick], cards=shown_str(hole, already))),
    ], None
