"""入座、退座、筹码归属和输光后的选择。"""

from app.core.commands import BustChoice, BustExpired, BuyIn, GrantChips, SetUserStatus, SitDown
from app.core.domain import BustWindow, Hand, Room, Seat, Work
from app.core.enums import UserStatus
from app.core.errors import Err, ErrorCode
from app.core.events import Broadcast, BustTimer, Event, Persist, Personal
from app.core.handlers.shared import ReduceResult, new_here_of, player_in_hand, seat_of
from app.core.handlers.votes import maybe_resolve_entry_vote
from app.core.records import ChipGrantWrite, PointsWrite
from app.core.turn import hand_key
from app.wire.server import BustedPrompt, PlayerBoughtIn, TopUpStatus, UserLeft, UserStatusChanged


# SetUserStatus 玩家可主动发起的目标状态:就座内 ready/sit-out 切换 + 起身离座(→WATCHING)。
# 入座(WATCHING→SITTING_IN)走 SitDown,不在此列。
_SELF_STATUS_TARGETS = frozenset(
    {UserStatus.READY_TO_PLAY, UserStatus.SITTING_IN, UserStatus.SITTING_OUT, UserStatus.WATCHING}
)


def _release_seat(work: Work, room: Room, nick: str) -> Persist | None:
    # 腾座:退座位筹码回全局积分 + 释座,产 Persist(PointsWrite);无座位(观战者)→ None。
    # evict(离房驱逐)与起身(→WATCHING)共用——任何「腾座」都把座位筹码还回全局(user.md)。
    seat_idx = seat_of(room, nick)
    if seat_idx is None:
        return None
    seat = room.seats[seat_idx]
    assert seat is not None
    user = work.users.write(nick, points=work.users.read(nick).points + seat.points)
    seat.points = 0
    room.seats[seat_idx] = None  # 释座
    return Persist(payload=PointsWrite(uid=user.uid, points=user.points))


def evict(work: Work, room: Room, nick: str) -> list[Event]:
    # 驱逐离房者:腾座(_release_seat,退筹 Persist 先于 del)→ 移出 users_in_room →
    # 移除用户 → UserLeft(Broadcast 给留下者 + Personal 回执本人)。
    seat_idx = seat_of(room, nick)  # 释座前取座位号供 UserLeft
    events: list[Event] = []
    pw = _release_seat(work, room, nick)
    if pw is not None:
        events.append(pw)
    # 离房即弃免盲(BUG-13/0096):已通过的免盲快照随人离房作废,否则退房再进凭残留 nick 免掉
    # 入局 BB(违反 rules.md ①.9「退房再进躲盲被堵」),改名腾出的旧 nick 还会把免盲转给别人。
    # 与「投票进行中候选离场即失对象」(_finish_entry_vote)同一口径;起身(→WATCHING)人未离房,不没收。
    room.waive_entry_for.discard(nick)
    room.users_in_room.pop(nick, None)
    work.users.remove(nick)  # 彻底离场回大厅;单房间约束 ⇒ 驱逐无歧义(user.md)
    left = UserLeft(nickname=nick, seat_position=seat_idx)
    # 离开者已不在 users_in_room ⇒ Broadcast 只到留下者;回执本人走 Personal(connection.md)
    events.append(Broadcast(room=work.room_name, msg=left))
    events.append(Personal(nick=nick, msg=left))
    return events


def sit_down(work: Work, cmd: SitDown) -> ReduceResult:
    # 观战 → 就座:占一个空座,新建 Seat(new_here=True → 下一手付盲即玩/等大盲,防躲盲,见 rules.md ①)。
    room = work.room
    nick = cmd.origin
    if room is None or nick is None or nick not in room.users_in_room:
        return [], Err(ErrorCode.NOT_IN_ROOM, f"{nick} 不在任何房间")
    current = room.users_in_room[nick]
    if current is not UserStatus.WATCHING:
        return [], Err(ErrorCode.INVALID_STATUS_TRANSITION, f"{nick} 当前 {current},仅观战者可入座")
    if not (0 <= cmd.seat < len(room.seats)):
        return [], Err(ErrorCode.NOT_YOUR_SEAT, f"座位号 {cmd.seat} 越界")
    if room.seats[cmd.seat] is not None:
        return [], Err(ErrorCode.SEAT_TAKEN, f"座位 {cmd.seat} 已被占用")
    if not current.can_change_to(UserStatus.SITTING_IN):
        return [], Err(ErrorCode.INVALID_STATUS_TRANSITION, f"{nick} {current}→SITTING_IN 非法")
    # new_here=True(防躲盲);wait_for_big_blind 由玩家在 SitDown 声明入局方式(rules.md ①);买入后再 ready
    room.seats[cmd.seat] = Seat(nickname=nick, points=0, wait_for_big_blind=cmd.wait_for_big_blind)
    room.users_in_room[nick] = UserStatus.SITTING_IN
    msg = UserStatusChanged(
        nickname=nick, status=UserStatus.SITTING_IN, seat_position=cmd.seat, new_here=new_here_of(room, nick)
    )
    return [Broadcast(room=work.room_name, msg=msg)], None


def _largest_stack(room: Room) -> int:
    # 和座位快照口径一致。本手的下注、底池、锁定本金和预约金额均非剩余筹码。
    live = {p.nickname: p.points for p in room.hand.players} if room.hand else {}
    return max((live.get(s.nickname, s.points) for s in room.seats if s), default=0)


def _reserve_top_up(work: Work, room: Room, nick: str, cmd: BuyIn) -> ReduceResult:
    hand = room.hand
    assert work.room_name is not None
    if hand is None or cmd.after_hand_id != hand_key(work.room_name, hand):
        return [], Err(ErrorCode.STALE_STACK, "该手已结束，请重新确认筹码")
    player = player_in_hand(hand, nick)
    if player is None or player.seat_position != cmd.seat or nick in room.leaving:
        return [], Err(ErrorCode.NOT_YOUR_SEAT, "只有仍在座的本手玩家可以预约补码")
    if cmd.top_up_version != player.top_up_version:
        return [], Err(ErrorCode.STALE_STACK, "补码预约已变更")
    # 撤销只核对预约版本。即使其间刚下注、已全下或已成为全桌第一，也允许撤销。
    if cmd.amount == 0:
        if not player.top_up_amount:
            return [], Err(ErrorCode.STALE_STACK, "没有待取消的补码")
    else:
        if player.points != cmd.expected_points:
            return [], Err(ErrorCode.STALE_STACK, "手中筹码已变动，请重新确认")
        if cmd.amount < 0 or player.points + cmd.amount > _largest_stack(room):
            return [], Err(ErrorCode.INVALID_BUY_IN, "补码最多补到全桌当前最高筹码")
        if cmd.amount > work.users.read(nick).points:
            return [], Err(ErrorCode.INSUFFICIENT_POINTS, "账户积分不足")
    player.top_up_amount = cmd.amount
    player.top_up_version += 1
    return [Personal(nick=nick, msg=TopUpStatus(
        hand_id=cmd.after_hand_id, version=player.top_up_version,
        status="scheduled" if cmd.amount else "cancelled",
        requested=cmd.amount, amount=cmd.amount, reason="",
    ))], None


def buy_in(work: Work, cmd: BuyIn) -> ReduceResult:
    # 全局积分 → 座位筹码。这里只改工作副本，shell 在余额事务成功后发布。
    # 校验座位所有者、是否锁筹、预期座位余额、买入限制和可用积分。
    room = work.room
    nick = cmd.origin
    if room is None or nick is None or nick not in room.users_in_room:
        return [], Err(ErrorCode.NOT_IN_ROOM, f"{nick} 不在任何房间")
    if not (0 <= cmd.seat < len(room.seats)):
        return [], Err(ErrorCode.NOT_YOUR_SEAT, f"座位号 {cmd.seat} 越界")
    seat = room.seats[cmd.seat]
    if seat is None or seat.nickname != nick:
        return [], Err(ErrorCode.NOT_YOUR_SEAT, f"座位 {cmd.seat} 不属于 {nick}")
    if cmd.after_hand_id is not None:
        return _reserve_top_up(work, room, nick, cmd)
    if cmd.top_up_version:
        return [], Err(ErrorCode.STALE_STACK, "预约缺少手牌标识")
    if player_in_hand(room.hand, nick) is not None or (room.hand is not None and seat.points > 0):
        # 判据是「是不是本手 Player」而非 users_in_room 状态(0074·H):二者在**手内掉线**时分叉——
        # disconnect 把在座者置 OFFLINE 但他仍留在 hand.players,按状态判会放行买入,而 start_hand 早已
        # 把 seat.points 锁进 in_game_points 快照并清零;此时加筹会让手尾 final-initial 凭空多出买入额,
        # 落库 HandRecord 与 REST /hands 的 net 全错。真正要守的不变量就是「筹码已锁入本手」。
        return [], Err(ErrorCode.HAND_IN_PROGRESS, "手牌进行中不能买入(筹码已锁入本手)")
    if seat.points != cmd.expected_points:
        return [], Err(ErrorCode.STALE_STACK, "座位筹码已变动，请确认当前筹码后再买入")
    if cmd.amount <= 0:
        return [], Err(ErrorCode.INVALID_BUY_IN, f"买入额须为正(amount={cmd.amount})")
    # 首次入座或输光按房规买入。尚有筹码时只允许补至桌上最高。
    if seat.points == 0 and not (room.buy_in_min <= cmd.amount <= room.buy_in_max):
        return [], Err(ErrorCode.INVALID_BUY_IN, f"买入额须在 {room.buy_in_min}–{room.buy_in_max} 之间")
    if seat.points > 0 and seat.points + cmd.amount > _largest_stack(room):
        return [], Err(ErrorCode.INVALID_BUY_IN, "补码最多补到全桌当前最高筹码")
    if cmd.amount > work.users.read(nick).points:
        return [], Err(ErrorCode.INSUFFICIENT_POINTS, "账户积分不足")
    return _transfer_to_seat(work, seat, cmd.seat, cmd.amount), None


def _transfer_to_seat(work: Work, seat: Seat, index: int, amount: int) -> list[Event]:
    assert work.room_name is not None
    nick = seat.nickname
    balance = work.users.read(nick).points
    assert 0 < amount <= balance and seat.in_game_points == 0
    user = work.users.write(nick, points=balance - amount)
    seat.points += amount
    persist = Persist(payload=PointsWrite(uid=user.uid, points=user.points))
    msg = PlayerBoughtIn(nickname=nick, seat_position=index, amount=amount, seat_points=seat.points)
    return [Broadcast(room=work.room_name, msg=msg), persist]


def apply_top_ups(work: Work, hand: Hand) -> list[Event]:
    """手牌输赢已固定，离桌者已退筹。先冻结全桌上限，再按同一标准执行本手预约。"""
    room = work.room
    assert room is not None and room.hand is None and work.room_name is not None
    highest = _largest_stack(room)
    events: list[Event] = []
    for p in hand.players:
        requested = p.top_up_amount
        seat = room.seats[p.seat_position]
        if not requested or seat is None or seat.nickname != p.nickname:
            continue
        # 输光按首次买入处理。保座断线或暂离不改变预约，也不会自动改成准备状态。
        amount = min(requested, highest - seat.points if seat.points else room.buy_in_max)
        reason = ""
        if amount == 0:
            reason = "结算后已是全桌最高，未扣分"
        elif seat.points == 0 and amount < room.buy_in_min:
            amount, reason = 0, "输光后预约金额低于最低买入，未扣分"
        elif amount > work.users.read(p.nickname).points:
            amount, reason = 0, "账户积分不足，未扣分"
        else:
            if amount < requested:
                reason = "按全桌最高筹码补入" if seat.points else "按房间买入上限补入"
            events.extend(_transfer_to_seat(work, seat, p.seat_position, amount))
        events.append(Personal(nick=p.nickname, msg=TopUpStatus(
            hand_id=hand_key(work.room_name, hand), version=p.top_up_version,
            status="applied" if amount else "skipped", amount=amount, requested=requested, reason=reason,
        )))
    return events


def grant(cmd: GrantChips) -> ReduceResult:
    # 审批和直发共用账户入账记录，永远不碰座位、手牌和准备状态。
    return [Persist(payload=ChipGrantWrite(
        admin_uid=cmd.admin_uid, target_uid=cmd.target_uid, amount=cmd.amount,
        room="", applied="account", grant_key=f"req:{cmd.request_id}", credit=True,
    ))], None


# ── 输光了怎么办(0125)──
BUST_DECIDE_SECONDS = 60  # 不选就自动起身观战


BUST_ADD_SECONDS = 180  # 选了「补筹码」:给本人从账户买入的时间


def prompt_busted(work: Work, room: Room, participants: set[str]) -> list[Event]:
    # 手尾:坐着、筹码 0 的人(这手输光的)→ 私发「补筹码 / 观战 / 离开」,开 60 秒计时
    events: list[Event] = []
    assert work.room_name is not None
    for seat in room.seats:
        if seat is None or seat.nickname not in participants or seat.points > 0 or seat.nickname in room.busted:
            continue
        if room.users_in_room.get(seat.nickname) in (None, UserStatus.WATCHING):
            continue
        room.bust_token += 1
        room.busted[seat.nickname] = BustWindow(room.bust_token)
        events.append(Personal(nick=seat.nickname, msg=BustedPrompt(seconds=BUST_DECIDE_SECONDS)))
        events.append(
            BustTimer(room=work.room_name, nick=seat.nickname, token=room.bust_token, seconds=BUST_DECIDE_SECONDS)
        )
    return events


def _stand_up_busted(work: Work, room: Room, nick: str) -> list[Event]:
    room.busted.pop(nick, None)
    idx = seat_of(room, nick)
    if idx is None:
        return []
    events, err = set_user_status(work, SetUserStatus(origin=nick, status=UserStatus.WATCHING, seat=idx))
    return events if err is None else []


def bust_choice(work: Work, cmd: BustChoice) -> ReduceResult:
    room = work.room
    nick = cmd.origin
    if room is None or nick is None or nick not in room.busted:
        return [], None  # 早就补上了 / 起身了:无事
    if cmd.choice == "watch":
        return _stand_up_busted(work, room, nick), None
    if room.busted[nick].adding:
        return [], None
    # add:给本人从账户买入的时间
    assert work.room_name is not None
    room.bust_token += 1
    room.busted[nick] = BustWindow(room.bust_token, adding=True)
    return [
        Personal(nick=nick, msg=BustedPrompt(seconds=BUST_ADD_SECONDS, adding=True)),
        BustTimer(room=work.room_name, nick=nick, token=room.bust_token, seconds=BUST_ADD_SECONDS),
    ], None


def bust_expired(work: Work, cmd: BustExpired) -> ReduceResult:
    room = work.room
    if room is None or work.room_name != cmd.room:
        return [], None
    window = room.busted.get(cmd.nick)
    if window is None or window.token != cmd.token:
        return [], None  # 过期 / 已经处理
    idx = seat_of(room, cmd.nick)
    seat = room.seats[idx] if idx is not None else None
    if seat is None or seat.points > 0 or player_in_hand(room.hand, cmd.nick) is not None:
        room.busted.pop(cmd.nick, None)  # 筹码补上了 / 已经不在座
        return [], None
    return _stand_up_busted(work, room, cmd.nick), None


def set_user_status(work: Work, cmd: SetUserStatus) -> ReduceResult:
    # 玩家自助状态切换:就座内 ready/sit-out 切换(0014,局中坐出延到手尾)+ 起身离座 →WATCHING(0015,
    # 见下方 _release_seat:腾座退筹)。入座(WATCHING→SITTING_IN)走 SitDown、买入走 BuyIn(各自命令,不在此);
    # 非自助目标(PLAYING/OFFLINE 等系统驱动态)落 INTERNAL 守卫。
    room = work.room
    nick = cmd.origin
    if room is None or nick is None or nick not in room.users_in_room:
        return [], Err(ErrorCode.NOT_IN_ROOM, f"{nick} 不在任何房间")
    current = room.users_in_room[nick]
    new_status = cmd.status
    if cmd.cancel_sit_out:
        # 与手尾结算交错时，已坐出的玩家直接走下方正常回桌流程。迟到的撤销不能取消准备。
        if new_status is not UserStatus.SITTING_IN or current not in (UserStatus.PLAYING, UserStatus.SITTING_OUT):
            return [], Err(ErrorCode.INVALID_STATUS_TRANSITION, "当前无法撤销暂离")
        if cmd.seat is not None and cmd.seat != seat_of(room, nick):
            return [], Err(ErrorCode.NOT_YOUR_SEAT, "座位已变更")
    if new_status is UserStatus.READY_TO_PLAY:
        if cmd.config_version != room.config_version:
            return [], Err(ErrorCode.STALE_CONFIG, "房规已变动，请确认后重新准备")
        idx = seat_of(room, nick)
        seat = room.seats[idx] if idx is not None else None
        if seat is not None and current is not UserStatus.PLAYING and seat.points <= 0:
            return [], Err(ErrorCode.NOT_READY, "请先买入筹码")

    if current is UserStatus.PLAYING:
        # 普通 SITTING_IN 还可能是迟到的取消准备，不能用它撤销预约。
        if new_status is UserStatus.SITTING_OUT:
            room.sitting_out_next.add(nick)
        elif cmd.cancel_sit_out and nick in room.sitting_out_next:
            room.sitting_out_next.remove(nick)
        else:
            return [], Err(ErrorCode.INVALID_STATUS_TRANSITION, "局中仅可预约暂离或撤销已有预约")
        # 只向本人确认，身份、手牌、行动顺序和计时器保持原状。
        confirmed = UserStatusChanged(
            nickname=nick, status=current, seat_position=seat_of(room, nick),
            new_here=new_here_of(room, nick), sitting_out_next=nick in room.sitting_out_next,
        )
        return [Personal(nick=nick, msg=confirmed)], None

    if new_status not in _SELF_STATUS_TARGETS:
        return [], Err(ErrorCode.INTERNAL, f"SetUserStatus {current}→{new_status}:非自助可请求目标(PLAYING/OFFLINE 系统驱动;入座走 SitDown、买入走 BuyIn)")
    if not current.userself_can_change_to(new_status):
        return [], Err(ErrorCode.INVALID_STATUS_TRANSITION, f"{nick} {current}→{new_status} 非法")
    events: list[Event] = []
    if new_status is UserStatus.WATCHING:
        # 起身离座:腾座 + 退座位筹码回全局积分(user.md「腾座即退筹」第三出入口);非局中才到此(PLAYING 臂已拦)
        pw = _release_seat(work, room, nick)
        if pw is not None:
            events.append(pw)
    room.users_in_room[nick] = new_status
    seat_idx = seat_of(room, nick)  # 起身后座位已腾空 → None
    events.append(
        Broadcast(
            room=work.room_name,
            msg=UserStatusChanged(
                nickname=nick, status=new_status, seat_position=seat_idx, new_here=new_here_of(room, nick)
            ),
        )
    )
    # 该转移可能改变投票人集合(如 voter 坐出/起身退出投票)→ 重算免盲投票(rules.md ①.15)
    events += maybe_resolve_entry_vote(work, room)
    return events, None
