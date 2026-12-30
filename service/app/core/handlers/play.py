"""开局、行动推进、超时、离桌和自动开下一手。"""

from datetime import datetime

from app.core.commands import (
    Cleanup,
    Disconnect,
    LeaveRoom,
    NextHandDue,
    PlayerAction,
    StartHand,
    Timeout,
)
from app.core.deck import BOARD_CARDS, shuffled_deck
from app.core.domain import Hand, Player, Room, Work
from app.core.enums import HandStatus, PlayerActionType, PlayerStatus, RoomStatus, UserStatus
from app.core.errors import Err, ErrorCode
from app.core.events import Broadcast, Event, Personal, TurnChanged
from app.core.handlers.between_hands import cancel_next_hand, next_eligible, next_hand_event, open_next_hand
from app.core.handlers.seating import evict
from app.core.handlers.settlement import offer_rit, resolve_rit, settle_and_end
from app.core.handlers.shared import (
    RIT_TIMER_NICK,
    ReduceResult,
    board_cards,
    deal_board,
    new_here_of,
    player_in_hand,
    player_views,
    postflop_first,
    pot_total,
    seat_of,
)
from app.core.handlers.votes import maybe_resolve_entry_vote
from app.core.rules import betting, blinds
from app.core.turn import check_turn, hand_key, turn_id
from app.wire.server import (
    HandStarted,
    HandStatusChanged,
    HoleCards,
    PlayerActed,
    UserStatusChanged,
)


# ── 开局(StartHand)── rules.md ① 开局那半 + core.md §1
def start_hand(work: Work, cmd: StartHand) -> ReduceResult:
    room = work.room
    if room is None:
        return [], Err(ErrorCode.NOT_IN_ROOM, "StartHand:发起人不在任何房间")
    if room.paused:
        return [], Err(ErrorCode.TABLE_PAUSED, "主持人已暂停开局")
    if room.status is not RoomStatus.PENDING_START or room.hand is not None:
        return [], Err(ErrorCode.HAND_IN_PROGRESS, "已有手牌进行中")
    if room.next_hand is not None:
        # 两手之间在倒计时(0117):点 Start 就当是点了「下一手」,别人没点还得等(或等倒计时到)
        return next_hand_vote(work, cmd.origin, cmd.started_at)

    # 发起人须在其声明的座位、且 READY_TO_PLAY
    if not (0 <= cmd.seat < len(room.seats)):
        return [], Err(ErrorCode.NOT_YOUR_SEAT, f"座位号 {cmd.seat} 越界")
    seat = room.seats[cmd.seat]
    if seat is None or seat.nickname != cmd.origin:
        return [], Err(ErrorCode.NOT_YOUR_SEAT, f"座位 {cmd.seat} 不属于 {cmd.origin}")
    if room.users_in_room.get(cmd.origin) is not UserStatus.READY_TO_PLAY:
        return [], Err(ErrorCode.NOT_READY, f"{cmd.origin} 未 READY_TO_PLAY,不能开局")
    eligible = next_eligible(room)
    if cmd.origin not in eligible or any(room.users_in_room[n] is not UserStatus.READY_TO_PLAY for n in eligible):
        return [], Err(ErrorCode.NOT_READY, "请等待所有在线、有筹码且未暂离的玩家准备")

    # 入局资格分类(rules.md ①):core_dealt = 不依赖 BB 位就发牌的座位(established/付盲即玩/bootstrap/waive);
    # paying_entrants ⊆ core_dealt 需付入局 BB;waiters = 选「等大盲免费」、本手是否入局取决于 BB 是否扫到其座。
    core_dealt, paying_entrants, waiters = _eligible_seats(room)
    if len(core_dealt) < 1:
        # 无已入局/付盲座位锚定庄位(FIX-1:advance_button 空集会 raise,破 helper 契约);等大盲者单独不能
        # bootstrap(无「免费空降好位」不变量,rules.md ①)→ 判人数不足等待。
        return [], Err(ErrorCode.NOT_ENOUGH_PLAYERS, "无已入局(established/付盲)玩家锚定庄位")

    # 定位(复用 blinds):庄**只在 core_dealt 上推进**(waiter 永不持庄/小盲),再据庄判等大盲者是否被 BB 扫入。
    button = blinds.advance_button(room.button_position, core_dealt)
    entrant = blinds.sweep_entrant(button, core_dealt, waiters)  # BB 扫到的等大盲者(免费入局,下结构大盲)
    dealt = core_dealt | ({entrant} if entrant is not None else set())
    if len(dealt) < 2:
        return [], Err(ErrorCode.NOT_ENOUGH_PLAYERS, f"在局 ready 玩家不足 2(={len(dealt)})")

    order = blinds.seat_order(button, dealt)  # entrant(若有)即 order[1]=大盲,由 post_blinds 下结构大盲
    n = len(order)
    small_blind = room.small_blind
    big_blind = blinds.BIG_BLIND_MULTIPLE * small_blind

    # 取牌堆并校验够发 2N 张:生产洗牌恒 52;注入牌堆(重放/测试)若过短先返 Err,守 helper
    # 「绝不 raise」契约(core.md)。先校验后改工作副本——此 return 在任何 mutation 之前。
    deck = list(cmd.deck) if cmd.deck is not None else shuffled_deck()
    if len(deck) < 2 * n + BOARD_CARDS:
        # 一手最多需 2N 张底牌 + 5 张公共牌;一次校验到底,使后续发公共牌的 helper 永不缺牌(绝不 raise)。
        # 生产洗牌恒 52 张不受影响;注入过短牌堆(测试/重放)返 Err、丢工作副本。
        return [], Err(ErrorCode.INTERNAL, f"牌堆 {len(deck)} 张不足一手({n} 人)所需")

    # 锁筹:Seat.points → Player.points,存 in_game_points 快照,Seat.points 清零
    players: list[Player] = []
    for idx in order:
        s = room.seats[idx]
        assert s is not None  # order ⊆ dealt ⊆ 已占座位
        s.in_game_points = s.points
        players.append(Player(nickname=s.nickname, seat_position=idx, points=s.points))
        s.points = 0

    room.hand_seq += 1
    hand = Hand(
        status=HandStatus.PRE_FLOP,
        players=players,
        seq=room.hand_seq,
        start_time=cmd.started_at,
        rules=dict(small_blind=small_blind, big_blind=big_blind, buy_in_min=room.buy_in_min,
                   buy_in_max=room.buy_in_max, seven_deuce=room.seven_deuce,
                   next_hand_delay=room.next_hand_delay, action_timeout=room.action_timeout,
                   rit_timeout=room.rit_timeout, seats=len(room.seats), config_version=room.config_version),
    )

    # 下盲(结构盲注)+ 入局 post(付盲即玩,live:投一个 BB 进 bet_amount)
    blinds.post_blinds(hand, small_blind)
    blind_seats = {players[0].seat_position, players[1].seat_position}
    for p in players:
        if p.seat_position in paying_entrants and p.seat_position not in blind_seats:
            _post_entry(p, big_blind)  # 占盲位的入局者以结构盲注充作入局付费,不重复 post

    # 发底牌(不烧牌):轮转取前 2N 张,余下存 hand.deck 供后续街(deck 已在上方校验长度)
    for j, p in enumerate(players):
        p.hole_cards = (deck[j], deck[n + j])
    hand.deck = deck[2 * n:]

    # 置 PLAYING / HAND_STARTED;入局者清 new_here / wait_for_big_blind;消费 waive 快照
    # 先记下重标前的 new_here,供下面「只广播真的变了的座位」比对(0084)
    new_here_before = {i: s.new_here for i, s in enumerate(room.seats) if s is not None}
    dealt_seats = {p.seat_position for p in players}
    for p in players:
        room.users_in_room[p.nickname] = UserStatus.PLAYING
        dealt_seat = room.seats[p.seat_position]
        assert dealt_seat is not None
        dealt_seat.new_here = False
        dealt_seat.wait_for_big_blind = False
    # 防躲盲(rules.md ①「入局与防躲盲」:判据是「上一手是否参与」):本手未被发牌的在座者一律重标 new_here——
    # 涵盖坐出 / 没 ready 干等 / 断线跨手,回来都要付盲或等大盲(等大盲 waiter 本就 new_here,此处幂等)。
    # 必在上面发牌者清 new_here 之后跑,且 eligibility/bootstrap 已在本函数顶读 pre-hand new_here,故不自扰本手。
    for i, s in enumerate(room.seats):
        if s is not None and i not in dealt_seats:
            s.new_here = True
    room.waive_entry_for = set()
    room.entry_vote = None  # 阵容已定:未通过的免盲投票随开局作废(rules.md ①「免盲投票」:没投到不算免),不跨手悬挂
    room.button_position = button
    room.status = RoomStatus.HAND_STARTED
    room.require_manual_start = False
    room.hand = hand
    room.last_hand = None  # 新一手开始:上一手不能再补亮牌了(0116)

    # preflop 首行动 = BB 下一位(heads-up 自然回到 players[0]=button/SB)
    hand.acting_position = betting.next_active_position(hand, 1)

    events = _start_hand_events(work.room_name, room, hand, small_blind, big_blind)
    # `new_here` 变了的座位逐个广播(0084 补 0082·A 记的缺口)。此前这个标志**没有任何事件承载**——它只在
    # `StateSnapshot.SeatView` 里,而重标恰恰发生在这里,于是客户端那份打完一手就过期,免盲开票入口无从判断。
    # 次序同手尾状态广播(0082):排在 HandStarted / HoleCards 之后——先知道这手怎么开的,再知道各座位落到什么状态。
    # 只发**真的变了**的:稳态牌桌每手 0 条,新人入局或有人错过一手时 1–2 条,不刷屏。
    events.extend(
        Broadcast(
            room=work.room_name,
            msg=UserStatusChanged(
                nickname=s.nickname, status=status, seat_position=i, new_here=s.new_here
            ),
        )
        for i, s in enumerate(room.seats)
        if s is not None
        and new_here_before.get(i) != s.new_here
        # 座位在册而 users_in_room 没这人 = 内部不一致,跳过而不是让开局 KeyError
        and (status := room.users_in_room.get(s.nickname)) is not None
    )
    if hand.acting_position is None:
        # born-all-in:全员投盲即 all-in、无人可行动 → 不等动作,立即结算本街、跑公共牌摊牌
        # (完成 0010 §6 待办:街推进入口须接住此手,否则手卡死、无人察觉)。
        events += _close_street(work, hand, big_blind, allow_rit=False)  # 投盲即全下,不是谁选的全下:不问发两次
    return events, None


def _eligible_seats(room: Room) -> tuple[set[int], set[int], set[int]]:
    # 入局资格分类(rules.md ①)。返回 (core_dealt, paying_entrants, waiters):
    #   core_dealt    = 不依赖庄/BB 位即发牌的座位(established/付盲即玩/bootstrap/waive);庄位据它定。
    #   paying_entrants ⊆ core_dealt:需付一个入局 BB(付盲即玩的 new_here)。
    #   waiters       = 选「等大盲免费」者:本手是否入局取决于 BB 是否扫到其座(由 blinds.sweep_entrant 判)。
    # 资格细则:READY_TO_PLAY 且——非 new_here(上一手在局)直接发;bootstrap(整桌无已入局玩家)全员免付发;
    # new_here 在 waive 快照里免付发;new_here 付盲即玩(默认)发并 post 一个 BB;new_here 选等大盲进 waiters。
    ready = [
        (i, s)
        for i, s in enumerate(room.seats)
        if s is not None and s.points > 0 and room.users_in_room.get(s.nickname) is UserStatus.READY_TO_PLAY
    ]
    # bootstrap 看**整桌已占座位**(rules.md ①「入局与防躲盲」:桌上还没有任何已入局玩家),不只 ready 子集:
    # 坐出/未 ready 的已入局(new_here=False)玩家仍堵掉新人的免费入局,守防躲盲不变量(行 46/50)。
    bootstrap = not any(s is not None and not s.new_here for s in room.seats)

    core_dealt: set[int] = set()
    paying_entrants: set[int] = set()
    waiters: set[int] = set()
    for i, s in ready:
        if not s.new_here or bootstrap or s.nickname in room.waive_entry_for:
            core_dealt.add(i)  # 已入局 / bootstrap / 免盲快照:免付入局(waive 优先于等大盲)
        elif not s.wait_for_big_blind:
            core_dealt.add(i)  # 付盲即玩(默认)
            paying_entrants.add(i)
        else:
            waiters.add(i)  # 等大盲:本手是否入局待 sweep_entrant 据庄/BB 判
    return core_dealt, paying_entrants, waiters


def _post_entry(player: Player, big_blind: int) -> None:
    # 入局 post(live):从 points 投一个 BB 进 bet_amount;短码即 all-in;不置 has_acted。
    amount = min(big_blind, player.points)
    player.points -= amount
    player.bet_amount += amount
    if player.points == 0:
        player.status = PlayerStatus.ALLIN


def _start_hand_events(
    room_name: str | None,
    room: Room,
    hand: Hand,
    small_blind: int,
    big_blind: int,
) -> list[Event]:
    # 投影为出站载荷(快照值,无活引用);顺序按 core.md §事件:HandStarted → HoleCards* → HandStatusChanged → TurnChanged
    assert room_name is not None  # 开局必有目标房
    views = player_views(hand)
    started = HandStarted(
        hand_id=hand_key(room_name, hand),
        turn_id=turn_id(room_name, hand),
        hand_seq=hand.seq,
        button_position=room.button_position,
        small_blind=small_blind,
        big_blind=big_blind,
        players=views,
        acting_position=hand.acting_position,
        pot=pot_total(hand),  # 盲注已下:开局底池不是 0(0087 在浏览器里发现界面开局显示底池 0,与快照的 3 矛盾)
        last_bet=hand.last_bet,
        min_raise_to=betting.min_raise_target(hand, big_blind),
    )
    events: list[Event] = [Broadcast(room=room_name, msg=started)]
    for p in hand.players:
        assert p.hole_cards is not None  # 开局已发
        events.append(Personal(nick=p.nickname, msg=HoleCards(cards=p.hole_cards)))
    events.append(
        Broadcast(
            room=room_name,
            # 开局这条带的是**盲注已下**的下注态:last_bet=BB、各家 bet_amount 是刚下的盲。
            msg=HandStatusChanged(
                status=hand.status,
                board=(),
                last_bet=hand.last_bet,
                min_raise_to=betting.min_raise_target(hand, big_blind),
                players=views,
            ),
        )
    )
    if hand.acting_position is not None:
        acting = hand.players[hand.acting_position]
        events.append(
            TurnChanged(room=room_name, acting_nick=acting.nickname, hand_seq=hand.seq, epoch=hand.epoch)
        )
    return events


# ── 玩家动作(PlayerAction)── rules.md ② 行动 + ③ 街推进/摊牌/结算 + core.md §2-4
def player_action(work: Work, cmd: PlayerAction) -> ReduceResult:
    room = work.room
    err = check_turn(work.room_name, room, cmd)
    if err is not None:
        return [], err
    assert room is not None and room.hand is not None and room.hand.acting_position is not None
    hand = room.hand
    actor = hand.players[hand.acting_position]

    big_blind = blinds.BIG_BLIND_MULTIPLE * room.small_blind
    preflop = hand.status is HandStatus.PRE_FLOP
    prev_last_bet = hand.last_bet
    err = betting.apply_action(hand, actor, cmd.action, cmd.bet_amount, big_blind)
    if err is not None:
        return [], err  # 违规动作:丢工作副本、world 不动(失败安全)
    if preflop and cmd.action is PlayerActionType.BET:
        hand.vpip.add(actor.nickname)  # 自愿跟注/加注才算 VPIP;盲注是 post_blinds 下的,不走这里
    return _acted_events(work, hand, actor, cmd.action, big_blind, prev_last_bet), None


def _acted_events(
    work: Work, hand: Hand, actor: Player, action: PlayerActionType, big_blind: int,
    prev_last_bet: int | None = None, *, reason: str = "player",
) -> list[Event]:
    # 行动者动作(自愿 PlayerAction / 超时默认 / 离桌 auto-fold)已落 hand 后的标准产出:
    # 先快照行动结果(街若关闭 settle_street 会清零 bet_amount),再推进,产 Broadcast(PlayerActed) + 推进事件。
    snapshot = (actor.bet_amount, actor.points, actor.status)
    _log_action(work, hand, actor, action, prev_last_bet, reason)  # 推进前记:推进可能换街
    follow = _advance(work, hand, big_blind)
    return [_acted_broadcast(work, hand, actor, action, snapshot, big_blind), *follow]


def _log_action(work: Work, hand: Hand, actor: Player, action: PlayerActionType,
                prev_last_bet: int | None, reason: str) -> None:
    # 统计用的动作流水(0111)。BET 按「这一下之前的 last_bet」分成 call / bet / raise(翻牌前开池也是 raise,
    # 因为大盲已经是第一注)。只有自愿的 PlayerAction 会带 prev_last_bet;超时与离桌只会是 check/fold。
    if action is PlayerActionType.FOLD:
        kind = "fold"
    elif action is PlayerActionType.CHECK:
        kind = "check"
    elif prev_last_bet is not None and actor.bet_amount > prev_last_bet:
        kind = "raise" if prev_last_bet > 0 else "bet"
    else:
        kind = "call"
    hand.log.append((hand.status.value, actor.nickname, kind, actor.bet_amount))
    if work.processed_at:
        decision: dict[str, int | str] = dict(
            at=work.processed_at.isoformat(), uid=work.users.read(actor.nickname).uid,
            street=hand.status.value, action=kind, amount=actor.bet_amount, reason=reason,
        )
        if reason in ("leave_room", "offline_cleanup"):
            # 非行动者退桌不会重置当前玩家的行动计时。
            decision["in_turn"] = hand.acting_position is not None and hand.players[hand.acting_position] is actor
        hand.decisions.append(decision)


def _acted_broadcast(
    work: Work,
    hand: Hand,
    actor: Player,
    action: PlayerActionType,
    snapshot: tuple[int, int, PlayerStatus],
    big_blind: int,
) -> Broadcast:
    # 把行动结果(快照于推进前)+ 推进后底池/行动者投影为 Broadcast(PlayerActed)。
    bet_amount, points, status = snapshot
    assert work.room_name is not None
    return Broadcast(
        room=work.room_name,
        msg=PlayerActed(
            turn_id=turn_id(work.room_name, hand),
            hand_status=hand.status,
            seat_position=actor.seat_position,
            nickname=actor.nickname,
            action=action,
            bet_amount=bet_amount,
            points=points,
            status=status,
            last_bet=hand.last_bet,
            min_raise_to=betting.min_raise_target(hand, big_blind),  # 与校验共用一份公式(0088)
            pot=pot_total(hand),
            acting_position=hand.acting_position,
        ),
    )


def _advance(work: Work, hand: Hand, big_blind: int) -> list[Event]:
    # 一次行动后的推进:只剩一人未弃 / 本街关闭 → 结算分支;否则换下一个 ACTIVE 行动者(epoch+1 + TurnChanged)。
    live = [p for p in hand.players if p.status is not PlayerStatus.FOLDED]
    if len(live) == 1 or betting.street_closed(hand):
        # len(live)==1:其余皆弃 → 无摊牌结束。显式判而非只靠 street_closed:残存者可能 has_acted=False、
        # bet 未跟平 → street_closed 为假却已该结束。两条触发路径:① 离桌 auto-fold 在「本可 check」时也弃
        # (rules.md ④);② 普通弃牌使存活者尚未行动(如 heads-up preflop SB 直接弃,BB 还没用选择权)。
        return _close_street(work, hand, big_blind)
    assert hand.acting_position is not None  # 未关 ⇒ 当前行动者存在(已在 player_action 校验)
    hand.acting_position = betting.next_active_position(hand, hand.acting_position)
    hand.epoch += 1
    assert hand.acting_position is not None  # 未关 ⇒ 必有另一个 ACTIVE(见 rules.md ② street_closed)
    nxt = hand.players[hand.acting_position]
    return [
        TurnChanged(room=work.room_name, acting_nick=nxt.nickname, hand_seq=hand.seq, epoch=hand.epoch)
    ]


def _close_street(work: Work, hand: Hand, big_blind: int, *, allow_rit: bool = True) -> list[Event]:
    # 本街关闭:并入 contributed、重置本街计数,然后按 rules.md ③ 分支。
    betting.settle_street(hand, big_blind)
    live = [p for p in hand.players if p.status is not PlayerStatus.FOLDED]
    if len(live) == 1:
        return settle_and_end(work, hand, reveal=False)  # 只剩一人未弃 → 无摊牌直接结束
    can_act = [p for p in hand.players if p.status is PlayerStatus.ACTIVE]
    if len(can_act) <= 1 or hand.status is HandStatus.RIVER:
        # 其余 all-in(无人再行动)→ 跑完公共牌摊牌;或 RIVER 正常关闭 → 摊牌。
        # 全下且公共牌还没发完:先问要不要发两次(0115),表态完 / 到点再摊牌。
        if allow_rit and hand.river is None and hand.rit_pending is None:
            return offer_rit(work, hand)
        return settle_and_end(work, hand, reveal=True)
    # 否则进下一街,继续下注
    nxt = hand.status.next_status
    assert nxt is not None and nxt is not HandStatus.SHOWDOWN  # RIVER 已在上面分流
    deal_board(hand, nxt)
    hand.status = nxt
    hand.acting_position = postflop_first(hand, room=work.room)
    hand.epoch += 1
    assert hand.acting_position is not None  # ≥2 可行动 ⇒ postflop 首行动者存在
    return [
        Broadcast(
            room=work.room_name,
            # settle_street 已把本街投入并入 contributed 并清零,所以这里带的就是新街的零起点。
            msg=HandStatusChanged(
                status=nxt,
                board=tuple(board_cards(hand)),
                last_bet=hand.last_bet,
                min_raise_to=betting.min_raise_target(hand, big_blind),
                players=player_views(hand),
            ),
        ),
        TurnChanged(
            room=work.room_name,
            acting_nick=hand.players[hand.acting_position].nickname,
            hand_seq=hand.seq,
            epoch=hand.epoch,
        ),
    ]


# ── 局中生命周期(Timeout / Disconnect / LeaveRoom / Cleanup / SetUserStatus)── rules.md ④ + timer.md
def timeout(work: Work, cmd: Timeout) -> ReduceResult:
    # 行动超时:staleness(无手 / epoch 不符 / 行动者非 cmd.nick)→ 忽略(系统命令 origin=None,过期不报错);
    # 仍是该回合该玩家 → 默认动作:能 check 则 check,否则 fold(timer.md「能 check 则 check,否则 fold」)。
    room = work.room
    if room is None or room.hand is None:
        return [], None  # 不在房 / 无手牌 → 过期忽略
    if work.room_name != cmd.room:
        # 人已换房:这条队是别的房排的。`checkout` 按「他现在在哪」解析目标房,不校验就会让 A 房的
        # 陈旧超时落进 B 房——而 seq 只在房内单调,两个房的第 1 手同为 1,补 seq 也堵不住(0072·N4)。
        return [], None
    hand = room.hand
    if hand.seq != cmd.hand_seq:
        # 跨手撞号:epoch 每手从 0 起,上一手的 epoch 和这一手的会重号(BUG-3)。seq 房内单调,一比即知。
        return [], None
    if hand.epoch != cmd.epoch:
        return [], None  # 回合早已推进(epoch 不符)→ 过期忽略
    if hand.rit_pending is not None:
        # 「发两次」表态窗口到期(0115):没等到全员同意 → 只发一次。别的 Timeout 在窗口期一律过期忽略。
        if cmd.nick != RIT_TIMER_NICK:
            return [], None
        if work.processed_at:
            hand.decisions.append(dict(at=work.processed_at.isoformat(), action="run_once", reason="rit_timeout"))
        return resolve_rit(work, hand, twice=False), None
    pos = hand.acting_position
    if pos is None or hand.players[pos].nickname != cmd.nick:
        return [], None  # 行动者已变 → 过期忽略
    actor = hand.players[pos]

    big_blind = blinds.BIG_BLIND_MULTIPLE * room.small_blind
    action = PlayerActionType.CHECK if actor.bet_amount == hand.last_bet else PlayerActionType.FOLD
    err = betting.apply_action(hand, actor, action, None, big_blind)
    assert err is None  # 默认动作必合法(check 当且仅当已跟平,否则 fold);非法即 bug
    reason = "offline_timeout" if room.users_in_room.get(cmd.nick) is UserStatus.OFFLINE else "action_timeout"
    return _acted_events(work, hand, actor, action, big_blind, reason=reason), None


def disconnect(work: Work, cmd: Disconnect) -> ReduceResult:
    # ws 断开:**观战者即时离场**(0070:无座无筹码,重进零成本;OFFLINE 幽灵观战者会拖住空房销毁),
    # 在座者标 OFFLINE 保座(timer.md「断开 ≠ 离场」,清理等 Cleanup);在大厅则无 world 变化。
    # 在局者仍是 Player,轮到他时由行动倒计时 timeout 自动 fold(牌局不卡)。
    room = work.room
    if room is None or cmd.nick not in room.users_in_room:
        return [], None  # 大厅断开:无 world 状态可改
    current = room.users_in_room[cmd.nick]
    if current is UserStatus.OFFLINE:
        return [], None  # 已离线(顶替/重复 Disconnect)→ 幂等忽略
    if current is UserStatus.WATCHING:
        # 观战者必不在手 → _begin_leave 走即时 evict(退场广播 + 投票重算);末人离房由顶层空房归一销毁。
        return _begin_leave(work, room, cmd.nick), None
    if not current.can_change_to(UserStatus.OFFLINE):
        return [], Err(ErrorCode.INVALID_STATUS_TRANSITION, f"{cmd.nick} {current}→OFFLINE 非法")
    pos = seat_of(room, cmd.nick)
    if pos is not None:
        seat = room.seats[pos]
        assert seat is not None
        seat.offline_sitting_out = current is UserStatus.SITTING_OUT or cmd.nick in room.sitting_out_next
    room.users_in_room[cmd.nick] = UserStatus.OFFLINE
    msg = UserStatusChanged(
        nickname=cmd.nick,
        status=UserStatus.OFFLINE,
        seat_position=seat_of(room, cmd.nick),
        new_here=new_here_of(room, cmd.nick),
    )
    # 断线**不**触发免盲投票重算(rules.md ①.15 明写「不为断线单独触发通过」,0020 定):断线可逆——
    # 占座窗口内可重连、重连后仍是 READY_TO_PLAY 投票人,若此刻按「减员」结算等于剥夺其否决权(全票制);
    # 而离场/坐出/起身是主动且不可逆的退出,故只有它们触发。真不回来则 Cleanup 走 evict 时自然重算。
    return [Broadcast(room=work.room_name, msg=msg)], None


def leave_room(work: Work, cmd: LeaveRoom) -> ReduceResult:
    # 退房回大厅:在当前手内 → 标 leaving + 仍 ACTIVE 则即时 auto-fold,手尾结算后驱逐;
    # 不在当前手(观战/坐出/两手之间)→ 立即驱逐。
    room = work.room
    nick = cmd.origin
    if room is None or nick is None or nick not in room.users_in_room:
        return [], Err(ErrorCode.NOT_IN_ROOM, f"{nick} 不在任何房间,无法 LeaveRoom")
    return _begin_leave(work, room, nick), None


def cleanup(work: Work, cmd: Cleanup) -> ReduceResult:
    # 占座到期清理:staleness——仅当仍 OFFLINE 才退筹释座(timer.md;已重连则忽略)。
    room = work.room
    if room is None or cmd.nick not in room.users_in_room:
        return [], None  # 不在房 → 过期忽略
    if room.users_in_room[cmd.nick] is not UserStatus.OFFLINE:
        return [], None  # 已重连(非 OFFLINE)→ 忽略
    return _begin_leave(work, room, cmd.nick), None


def _begin_leave(work: Work, room: Room, nick: str) -> list[Event]:
    # 离房(LeaveRoom 主动 / Cleanup 占座到期)统一处理:在当前手内则标 leaving、仍 ACTIVE 则即时 auto-fold
    # (rules.md ④「即便能 check 也按弃」),手尾 _finalize_hand 结算后 evict;不在当前手则立即 evict。
    hand = room.hand
    player = player_in_hand(hand, nick) if hand is not None else None
    if player is None or hand is None:
        # 观战/坐出/两手之间:座位筹码未锁入,直接驱逐;离场者若是投票人则重算免盲投票(rules.md ①.15)
        return evict(work, room, nick) + maybe_resolve_entry_vote(work, room)

    room.leaving.add(nick)  # 在手内:延到手尾驱逐(已投池中筹码不能抽走,守恒)
    if player.status is not PlayerStatus.ACTIVE:
        return []  # FOLDED 已出局 / ALLIN 已全押(不能再 fold,仍可赢);手尾结算后 evict

    big_blind = blinds.BIG_BLIND_MULTIPLE * room.small_blind
    is_acting = hand.acting_position is not None and hand.players[hand.acting_position] is player
    player.status = PlayerStatus.FOLDED  # auto-fold:即便能 check 也按弃(他要走)
    reason = "offline_cleanup" if room.users_in_room.get(nick) is UserStatus.OFFLINE else "leave_room"
    if is_acting:
        return _acted_events(work, hand, player, PlayerActionType.FOLD, big_blind, reason=reason)

    # 非行动者离桌:当前行动者继续、不推进 turn;仅当因此只剩 1 名未弃者才结束本手。
    # 快照行动结果于结算前(_close_street 的 settle_street 会清零 bet_amount),与 _acted_events 同。
    snapshot = (player.bet_amount, player.points, player.status)
    _log_action(work, hand, player, PlayerActionType.FOLD, None, reason)
    live = [p for p in hand.players if p.status is not PlayerStatus.FOLDED]
    if len(live) == 1:
        follow = _close_street(work, hand, big_blind)
        return [_acted_broadcast(work, hand, player, PlayerActionType.FOLD, snapshot, big_blind), *follow]
    return [_acted_broadcast(work, hand, player, PlayerActionType.FOLD, snapshot, big_blind)]


def refresh_next_hand(work: Work, room: Room) -> list[Event]:
    if room.hand is not None or room.paused or room.next_hand_delay <= 0 or room.require_manual_start:
        return []
    if room.next_hand is None:
        return open_next_hand(work, room) if room.hand_seq > 0 else []
    return _resolve_next_hand_votes(work, room, next_eligible(room), work.processed_at)


def _resolve_next_hand_votes(work: Work, room: Room, eligible: list[str], started_at: datetime) -> list[Event]:
    # 最后一名未准备者暂离、离桌或断线也会让剩余玩家全票通过。
    assert room.next_hand is not None
    if len(eligible) < 2:
        return cancel_next_hand(work, room)
    room.next_hand.votes.intersection_update(eligible)
    if len(room.next_hand.votes) == len(eligible):
        return _auto_start(work, room, started_at)
    return [next_hand_event(work, room)]  # 仅刷新名单和票数，原截止时间不变


def next_hand_vote(work: Work, nick: str | None, started_at: datetime) -> ReduceResult:
    room = work.room
    if room is None or nick is None or nick not in room.users_in_room:
        return [], Err(ErrorCode.NOT_IN_ROOM, f"{nick} 不在房间里")
    if room.paused:
        return [], Err(ErrorCode.TABLE_PAUSED, "主持人已暂停开局")
    if room.next_hand is None or room.hand is not None:
        return [], Err(ErrorCode.NO_HAND, "现在没有在等下一手")
    eligible = next_eligible(room)
    if nick not in eligible:
        return [], Err(ErrorCode.NOT_READY, f"{nick} 这一手不打(没坐下 / 没筹码 / 坐出了)")
    room.next_hand.votes.add(nick)
    return _resolve_next_hand_votes(work, room, eligible, started_at), None


def next_hand_due(work: Work, cmd: NextHandDue) -> ReduceResult:
    room = work.room
    if room is None or work.room_name != cmd.room or room.next_hand is None or room.next_hand.token != cmd.token:
        return [], None  # 过期(已开局 / 又开了新一轮倒计时)→ 忽略
    if room.paused or room.hand is not None:
        room.next_hand = None
        return [], None
    return _auto_start(work, room, cmd.started_at), None


def _auto_start(work: Work, room: Room, started_at: datetime) -> list[Event]:
    # 该打的人自动准备,开下一手。人不够了就收起倒计时,回到各自 Ready + Start。
    eligible = next_eligible(room)
    token_event = next_hand_event(work, room, active=False)
    room.next_hand = None
    if len(eligible) < 2:
        return [token_event]
    events: list[Event] = []
    for nick in eligible:
        if room.users_in_room.get(nick) is UserStatus.SITTING_IN:
            room.users_in_room[nick] = UserStatus.READY_TO_PLAY
            seat_idx = seat_of(room, nick)
            seat = room.seats[seat_idx] if seat_idx is not None else None
            events.append(
                Broadcast(
                    room=work.room_name,
                    msg=UserStatusChanged(
                        nickname=nick,
                        status=UserStatus.READY_TO_PLAY,
                        seat_position=seat_idx,
                        new_here=seat.new_here if seat is not None else False,
                    ),
                )
            )
    starter = eligible[0]
    seat_idx = seat_of(room, starter)
    assert seat_idx is not None
    started, err = start_hand(work, StartHand(origin=starter, seat=seat_idx, started_at=started_at))
    if err is not None:
        return events + [token_event]  # 开不了(比如人数够但都在等大盲):收起倒计时,大家手动开
    return events + started
