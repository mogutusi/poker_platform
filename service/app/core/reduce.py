# core 游戏状态机:reduce(work, cmd) -> (events, err)。
# 纯同步、不 await、不碰 IO/DB、不读墙钟(不变量 1);改的是 GameLoop 给的工作副本,
# 成功 commit、失败/异常丢弃(见 core.md / storage.md)。当前命令全集(16 命令)各有 handler(见 reduce());
# case _ 是防御性兜底(未知/未来命令 → Err(INTERNAL),绝不 raise),对现有命令集不可达。

from collections import deque
from datetime import datetime

from app.core.cards import Card, CardRank
from app.core.commands import (
    BustChoice,
    SendEmote,
    SetBuyInLimits,
    BustExpired,
    BuyIn,
    Cleanup,
    Command,
    Connect,
    Disconnect,
    JoinRoom,
    LeaveRoom,
    OpenFreeEntryVote,
    ExtendNextHand,
    GrantChips,
    NextHandDue,
    NextHandVote,
    PlayerAction,
    RabbitHunt,
    RitVote,
    RoomChat,
    SetBuyIn,
    SetAutoNext,
    SetSevenDeuce,
    SetSmallBlind,
    SetUserStatus,
    ShowCards,
    SitDown,
    StartHand,
    Timeout,
    VoteFreeEntry,
)
from app.core.deck import BOARD_CARDS, best_hand, evaluate, shuffled_deck
from app.core.domain import EntryVote, Hand, LastHand, NextHand, Player, Room, Seat, UserState, Work
from app.core.enums import (
    HandStatus,
    PlayerActionType,
    PlayerStatus,
    RoomStatus,
    UserStatus,
)
from app.core.errors import Err, ErrorCode
from app.core.events import Broadcast, BustTimer, ClearAction, Event, NextHandTimer, Personal, Persist, TurnChanged
from app.core.records import ChipGrantWrite, HandRecordWrite, ParticipantWrite, PointsWrite, ShownCardsWrite
from app.wire.server import (  # core 投影直接产 wire DTO(models.md);Broadcast/Personal 的 msg
    BustedPrompt,
    EmoteShown,
    CardsShown,
    ChatMessage,
    ChipsAdded,
    FreeEntryVoteClosed,
    FreeEntryVoteUpdated,
    FreeEntryVoteView,
    HandEnded,
    HandShowDown,
    HandStarted,
    HandStatusChanged,
    HoleCards,
    NickAmount,
    PlayerActed,
    PlayerBoughtIn,
    PlayerView,
    RabbitHunted,
    RitOffered,
    RitResolved,
    RitView,
    RitVoted,
    RoomConfigChanged,
    SeatStack,
    SeatView,
    SevenDeuceBounty,
    ShowdownReveal,
    StateSnapshot,
    UserJoined,
    UserLeft,
    UserStatusChanged,
)
from app.core.rules import betting, blinds, sidepot

# SetUserStatus 玩家可主动发起的目标状态:就座内 ready/sit-out 切换 + 起身离座(→WATCHING)。
# 入座(WATCHING→SITTING_IN)走 SitDown,不在此列。
_SELF_STATUS_TARGETS = frozenset(
    {UserStatus.READY_TO_PLAY, UserStatus.SITTING_IN, UserStatus.SITTING_OUT, UserStatus.WATCHING}
)

ReduceResult = tuple[list[Event], Err | None]

NEXT_HAND_EXTEND_SECONDS = 10  # 「+10 秒」每次加多少(0117;秒数对客户端只是展示,真正的到期时刻在 shell Timer)

# 「发两次」表态窗口在 Timer 里的占位行动者名(0115):Timer 一房一表,窗口期没有真正的行动者,
# 到点投回来的 Timeout 带着它,_timeout 据此认出是表态窗口到期。昵称不可能以 * 开头,不会撞名。
RIT_TIMER_NICK = "*rit*"


def reduce(work: Work, cmd: Command) -> ReduceResult:
    # 顶层:分发到 handler,再做「空房销毁」归一(动态房)。
    events, err = _dispatch(work, cmd)
    if err is None and work.room is not None and work.room.busted:
        # 输光的人补上了筹码 / 起身 / 走了:不用再等他决定(0125)
        for nick in list(work.room.busted):
            i = _seat_of(work.room, nick)
            seat_now = work.room.seats[i] if i is not None else None
            if seat_now is None or seat_now.points > 0:
                work.room.busted.pop(nick, None)
    if err is None and isinstance(cmd, _ROSTER_COMMANDS) and work.room is not None and work.room_name is not None:
        # 谁能打变了(买入 / 加了筹码 / 坐出回来 / 走了 / 掉线):两手之间的倒计时跟着开 / 收 / 刷新(0117)
        events = events + _refresh_next_hand(work, work.room)
    # 空房销毁(动态房:谁都可创建 / 空则消失,见 core.md 房间生命周期):任一成功命令后,若目标房已无成员,
    # 置 work.room=None → commit 销毁该房。集中一处守「已提交的房永不为空」不变量,覆盖 LeaveRoom/Cleanup/手尾驱逐
    # 所有清空路径;在全部 mutation 之后跑、不与 _evict 内部耦合。Disconnect(标 OFFLINE 留房)/ 起身(→WATCHING 留房)不清空 → 不销毁。
    if err is None and work.room is not None and work.room_name is not None and not work.room.users_in_room:
        work.room = None
    return events, err


def _dispatch(work: Work, cmd: Command) -> ReduceResult:
    # 按命令类型分发;每个 handler:先校验(返回 Err)→ 改工作副本 → 产出 events。
    match cmd:
        case JoinRoom():
            return _join_room(work, cmd)
        case StartHand():
            return _start_hand(work, cmd)
        case PlayerAction():
            return _player_action(work, cmd)
        case Timeout():
            return _timeout(work, cmd)
        case LeaveRoom():
            return _leave_room(work, cmd)
        case Connect():
            return _connect(work, cmd)
        case Disconnect():
            return _disconnect(work, cmd)
        case Cleanup():
            return _cleanup(work, cmd)
        case SetUserStatus():
            return _set_user_status(work, cmd)
        case SitDown():
            return _sit_down(work, cmd)
        case BuyIn():
            return _buy_in(work, cmd)
        case OpenFreeEntryVote():
            return _open_free_entry_vote(work, cmd)
        case VoteFreeEntry():
            return _vote_free_entry(work, cmd)
        case RoomChat():
            return _room_chat(work, cmd)
        case SetSmallBlind():
            return _set_small_blind(work, cmd)
        case SetBuyIn():
            return _set_buy_in(work, cmd)
        case RitVote():
            return _rit_vote(work, cmd)
        case SetSevenDeuce():
            return _set_seven_deuce(work, cmd)
        case SetAutoNext():
            return _set_auto_next(work, cmd)
        case GrantChips():
            return _grant(work, cmd)
        case NextHandVote():
            return _next_hand_vote(work, cmd.origin, cmd.started_at)
        case ExtendNextHand():
            return _extend_next_hand(work, cmd)
        case NextHandDue():
            return _next_hand_due(work, cmd)
        case ShowCards():
            return _show_cards(work, cmd)
        case RabbitHunt():
            return _rabbit_hunt(work, cmd)
        case SendEmote():
            return _send_emote(work, cmd)
        case SetBuyInLimits():
            return _set_buy_in_limits(work, cmd)
        case BustChoice():
            return _bust_choice(work, cmd)
        case BustExpired():
            return _bust_expired(work, cmd)
        case _:
            # 防御性兜底:现有命令全集都有专臂,此分支不可达。仅当日后新增命令类却漏写臂时命中——
            # 归一为内部错误(工作副本被丢弃、world 不动),绝不 raise(守「helper/reduce 不抛」不变量)。
            return [], Err(ErrorCode.INTERNAL, f"reduce 无此命令的 handler:{type(cmd).__name__}")


# ── 开局(StartHand)── rules.md ① 开局那半 + core.md §1
def _start_hand(work: Work, cmd: StartHand) -> ReduceResult:
    room = work.room
    if room is None:
        return [], Err(ErrorCode.NOT_IN_ROOM, "StartHand:发起人不在任何房间")
    if room.status is not RoomStatus.PENDING_START or room.hand is not None:
        return [], Err(ErrorCode.HAND_IN_PROGRESS, "已有手牌进行中")
    if room.next_hand is not None:
        # 两手之间在倒计时(0117):点 Start 就当是点了「下一手」,别人没点还得等(或等倒计时到)
        return _next_hand_vote(work, cmd.origin, cmd.started_at)

    # 发起人须在其声明的座位、且 READY_TO_PLAY
    if not (0 <= cmd.seat < len(room.seats)):
        return [], Err(ErrorCode.NOT_YOUR_SEAT, f"座位号 {cmd.seat} 越界")
    seat = room.seats[cmd.seat]
    if seat is None or seat.nickname != cmd.origin:
        return [], Err(ErrorCode.NOT_YOUR_SEAT, f"座位 {cmd.seat} 不属于 {cmd.origin}")
    if room.users_in_room.get(cmd.origin) is not UserStatus.READY_TO_PLAY:
        return [], Err(ErrorCode.NOT_READY, f"{cmd.origin} 未 READY_TO_PLAY,不能开局")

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
        # 座位在册而 users_in_room 没这人 = 内部不一致,跳过而不是让开局 KeyError(同 _room_chat 的防御臂)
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
        if s is not None and room.users_in_room.get(s.nickname) is UserStatus.READY_TO_PLAY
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
    views = _player_views(hand)
    started = HandStarted(
        hand_seq=hand.seq,
        button_position=room.button_position,
        small_blind=small_blind,
        big_blind=big_blind,
        players=views,
        acting_position=hand.acting_position,
        pot=_pot(hand),  # 盲注已下:开局底池不是 0(0087 在浏览器里发现界面开局显示底池 0,与快照的 3 矛盾)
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
def _player_action(work: Work, cmd: PlayerAction) -> ReduceResult:
    room = work.room
    if room is None:
        return [], Err(ErrorCode.NOT_IN_ROOM, "PlayerAction:发起人不在任何房间")
    hand = room.hand
    if hand is None:
        return [], Err(ErrorCode.NO_HAND, "无进行中手牌")
    pos = hand.acting_position
    if pos is None or hand.players[pos].nickname != cmd.origin:
        return [], Err(ErrorCode.NOT_YOUR_TURN, f"非 {cmd.origin} 的行动回合")
    actor = hand.players[pos]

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
    work: Work, hand: Hand, actor: Player, action: PlayerActionType, big_blind: int, prev_last_bet: int | None = None
) -> list[Event]:
    # 行动者动作(自愿 PlayerAction / 超时默认 / 离桌 auto-fold)已落 hand 后的标准产出:
    # 先快照行动结果(街若关闭 settle_street 会清零 bet_amount),再推进,产 Broadcast(PlayerActed) + 推进事件。
    snapshot = (actor.bet_amount, actor.points, actor.status)
    _log_action(hand, actor, action, prev_last_bet)  # 推进前记:推进可能换街
    follow = _advance(work, hand, big_blind)
    return [_acted_broadcast(work, hand, actor, action, snapshot, big_blind), *follow]


def _log_action(hand: Hand, actor: Player, action: PlayerActionType, prev_last_bet: int | None) -> None:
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
    return Broadcast(
        room=work.room_name,
        msg=PlayerActed(
            seat_position=actor.seat_position,
            nickname=actor.nickname,
            action=action,
            bet_amount=bet_amount,
            points=points,
            status=status,
            last_bet=hand.last_bet,
            min_raise_to=betting.min_raise_target(hand, big_blind),  # 与校验共用一份公式(0088)
            pot=_pot(hand),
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
    assert hand.acting_position is not None  # 未关 ⇒ 当前行动者存在(已在 _player_action 校验)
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
        return _settle_and_end(work, hand, reveal=False)  # 只剩一人未弃 → 无摊牌直接结束
    can_act = [p for p in hand.players if p.status is PlayerStatus.ACTIVE]
    if len(can_act) <= 1 or hand.status is HandStatus.RIVER:
        # 其余 all-in(无人再行动)→ 跑完公共牌摊牌;或 RIVER 正常关闭 → 摊牌。
        # 全下且公共牌还没发完:先问要不要发两次(0115),表态完 / 到点再摊牌。
        if allow_rit and hand.river is None and hand.rit_pending is None:
            return _offer_rit(work, hand)
        return _settle_and_end(work, hand, reveal=True)
    # 否则进下一街,继续下注
    nxt = hand.status.next_status
    assert nxt is not None and nxt is not HandStatus.SHOWDOWN  # RIVER 已在上面分流
    _deal_board(hand, nxt)
    hand.status = nxt
    hand.acting_position = _postflop_first(hand, room=work.room)
    hand.epoch += 1
    assert hand.acting_position is not None  # ≥2 可行动 ⇒ postflop 首行动者存在
    return [
        Broadcast(
            room=work.room_name,
            # settle_street 已把本街投入并入 contributed 并清零,所以这里带的就是新街的零起点。
            msg=HandStatusChanged(
                status=nxt,
                board=tuple(_board(hand)),
                last_bet=hand.last_bet,
                min_raise_to=betting.min_raise_target(hand, big_blind),
                players=_player_views(hand),
            ),
        ),
        TurnChanged(
            room=work.room_name,
            acting_nick=hand.players[hand.acting_position].nickname,
            hand_seq=hand.seq,
            epoch=hand.epoch,
        ),
    ]


def _settle_and_end(work: Work, hand: Hand, *, reveal: bool, twice: bool = False) -> list[Event]:
    # 摊牌(reveal)或无摊牌(单人)结算:边池(rules.md ③)→ 分配进 Player.points → 收尾。
    # twice(0115):全员同意发两次 → 第二块牌面只补发征求时还没发的那几张;底池按人对半拆开,
    # 两块牌面各结一半(单数筹码那一份归第一块),两次结果相加。
    room = work.room
    assert room is not None
    live = [p for p in hand.players if p.status is not PlayerStatus.FOLDED]
    events: list[Event] = []
    seat_of = {p.nickname: p.seat_position for p in hand.players}
    reveals: list[ShowdownReveal] = []
    board: list[Card] = []
    board2: list[Card] = []
    if reveal:
        _run_out_board(hand)  # 补齐未发公共牌(已满则幂等);摊牌需完整 5 张
        board = _board(hand)
        if twice:
            board2 = board[: hand.rit_base] + [hand.deck.pop(0) for _ in range(BOARD_CARDS - hand.rit_base)]
        strength: dict[str, int] = {}
        strength2: dict[str, int] = {}
        for p in live:
            assert p.hole_cards is not None  # 在局者开局已发底牌
            strength[p.nickname] = evaluate(board, p.hole_cards)
            made = best_hand(board, p.hole_cards)
            made2: tuple[tuple[Card, ...], str] = ((), "")
            if twice:
                strength2[p.nickname] = evaluate(board2, p.hole_cards)
                made2 = best_hand(board2, p.hole_cards)
            reveals.append(
                ShowdownReveal(
                    seat_position=p.seat_position,
                    nickname=p.nickname,
                    hole_cards=p.hole_cards,
                    best_cards=made[0],
                    hand_name=made[1],
                    best_cards2=made2[0],
                    hand_name2=made2[1],
                )
            )
        hand.status = HandStatus.SHOWDOWN
        hand.showed = {p.nickname for p in live}  # 打到了摊牌(统计用);谁的牌被亮出来见下面 shown
    else:
        strength = {live[0].nickname: 0}  # 仅一名未弃牌者,牌力无需比较
        strength2 = {}

    def settle(contributed: dict[str, int], power: dict[str, int]) -> sidepot.Payout:
        return sidepot.settle(
            contributed=contributed,
            live={p.nickname for p in live},
            strength=power,
            seat_of=seat_of,
            button_position=room.button_position,
            seat_size=len(room.seats),
        )

    if reveal and twice:
        # 每人的投入对半拆:向上取整的一半跟第一块,向下取整的一半跟第二块。取整对每个人同向,
        # 所以两半各自的边池分层和原来一致(谁比谁投得多不会颠倒)。
        first = settle({n: (c + 1) // 2 for n, c in hand.contributed.items()}, strength)
        second = settle({n: c // 2 for n, c in hand.contributed.items()}, strength2)
        payout = _merge_payouts(first, second)
    else:
        payout = settle(hand.contributed, strength)
    for nick, amount in payout.total.items():
        _by_nick(hand, nick).points += amount  # 赢得 + 退还进本手剩余筹码,随后由 finalize 还回座位

    if reveal:
        # 谁亮牌(0116):有人全下 → 全部翻开(全下被跟的牌面朝上,线上通行);否则只亮赢家,输家自动盖牌
        # (想亮的话两手之间自己亮,可以只亮一张)。摊牌结果排在结算前面,客户端先看牌再看钱。
        all_in = any(p.status is PlayerStatus.ALLIN for p in live)
        winners = {n for n, a in payout.winnings.items() if a > 0}
        for r in reveals:
            if all_in or r.nickname in winners:
                hand.shown[r.nickname] = {0, 1}
        events.append(
            Broadcast(
                room=work.room_name,
                msg=HandShowDown(
                    board=tuple(board),
                    reveals=tuple(r for r in reveals if r.nickname in hand.shown),
                    second_board=tuple(board2),
                    board_winners=_best_of(strength, hand.shown),
                    board_winners2=_best_of(strength2, hand.shown) if twice else (),
                ),
            )
        )

    events += _seven_deuce_bounty(work, hand, payout)  # 在 finalize 之前:奖励也进座位筹码与手牌记录

    departing = {p.nickname for p in hand.players} & set(room.leaving)  # 取在 finalize 清空 leaving 之前
    events += _finalize_hand(work, hand, payout)
    return events + _settlement_copies_for_departing(events, departing)


def _best_of(strength: dict[str, int], shown: dict[str, set[int]]) -> tuple[str, ...]:
    # 这块牌面上(亮出来的人里)牌力最大的人;treys 分越小越强,平手都算(0120,纯展示)
    seen = {n: v for n, v in strength.items() if shown.get(n) == {0, 1}}
    if not seen:
        return ()
    best = min(seen.values())
    return tuple(sorted(n for n, v in seen.items() if v == best))


def _merge_payouts(a: sidepot.Payout, b: sidepot.Payout) -> sidepot.Payout:
    # 发两次的两半结算相加(0115)。
    def add(x: dict[str, int], y: dict[str, int]) -> dict[str, int]:
        out = dict(x)
        for k, v in y.items():
            out[k] = out.get(k, 0) + v
        return {k: v for k, v in out.items() if v}

    return sidepot.Payout(
        refunds=add(a.refunds, b.refunds),
        pots=[*a.pots, *b.pots],
        winnings=add(a.winnings, b.winnings),
        total=add(a.total, b.total),
    )


def _seven_deuce_bounty(work: Work, hand: Hand, payout: sidepot.Payout) -> list[Event]:
    # 7-2 奖励(0115,房间开关):拿着 7-2(同花不同花都算)赢到底池的人,从其余每位发到牌的人那里各收 2 个大盲;
    # 谁的筹码不够就付到 0。领奖必须亮牌,所以没摊牌赢下的也会把这手 7-2 亮出来(记进 shown,历史里可见)。
    room = work.room
    assert room is not None
    if not room.seven_deuce:
        return []
    per = 2 * blinds.BIG_BLIND_MULTIPLE * room.small_blind
    events: list[Event] = []
    for nick, won in sorted(payout.winnings.items()):
        if won <= 0:
            continue
        winner = _by_nick(hand, nick)
        if winner.hole_cards is None or {c.rank for c in winner.hole_cards} != {CardRank.SEVEN, CardRank.TWO}:
            continue
        payers: list[NickAmount] = []
        for p in hand.players:
            if p.nickname == nick:
                continue
            pay = min(per, p.points)
            if pay > 0:
                p.points -= pay
                winner.points += pay
                payers.append(NickAmount(nickname=p.nickname, amount=pay))
        hand.shown[nick] = {0, 1}  # 领奖要亮牌(不算打到摊牌,统计不动)
        events.append(
            Broadcast(
                room=work.room_name,
                msg=SevenDeuceBounty(
                    nickname=nick,
                    hole_cards=winner.hole_cards,
                    per_player=per,
                    payers=tuple(payers),
                    total=sum(x.amount for x in payers),
                ),
            )
        )
    return events


# ── 发两次(0115)──
def _offer_rit(work: Work, hand: Hand) -> list[Event]:
    # 全下、公共牌没发完:停下来问仍在局的人要不要发两次。窗口用 Timer 计(占位行动者 RIT_TIMER_NICK)。
    room = work.room
    assert room is not None and work.room_name is not None
    live = [p.nickname for p in hand.players if p.status is not PlayerStatus.FOLDED]
    hand.rit_pending = set(live)
    hand.rit_yes = set()
    hand.rit_base = len(_board(hand))
    hand.acting_position = None
    hand.epoch += 1
    return [
        Broadcast(room=work.room_name, msg=RitOffered(players=tuple(live), timeout_s=room.rit_timeout)),
        TurnChanged(
            room=work.room_name,
            acting_nick=RIT_TIMER_NICK,
            hand_seq=hand.seq,
            epoch=hand.epoch,
            timeout_s=float(room.rit_timeout),
        ),
    ]


def _rit_vote(work: Work, cmd: RitVote) -> ReduceResult:
    room = work.room
    hand = room.hand if room is not None else None
    nick = cmd.origin
    if hand is None or hand.rit_pending is None or nick not in hand.rit_pending:
        return [], Err(ErrorCode.NO_RIT_VOTE, f"{nick} 现在不用表态发两次")
    events: list[Event] = [Broadcast(room=work.room_name, msg=RitVoted(nickname=nick, agree=cmd.agree))]
    if not cmd.agree:
        return events + _resolve_rit(work, hand, twice=False), None  # 任一人不同意 → 立刻只发一次
    hand.rit_yes.add(nick)
    if hand.rit_yes >= hand.rit_pending:
        return events + _resolve_rit(work, hand, twice=True), None
    return events, None


def _resolve_rit(work: Work, hand: Hand, *, twice: bool) -> list[Event]:
    hand.rit_pending = None
    return [Broadcast(room=work.room_name, msg=RitResolved(twice=twice))] + _settle_and_end(
        work, hand, reveal=True, twice=twice
    )


def _settlement_copies_for_departing(events: list[Event], departing: set[str]) -> list[Event]:
    # 给「本手参与者 ∩ 本手末尾被驱逐者」补一份结算结果的私发(BUG-10)。
    #
    # 为什么必须补:Broadcast 的收件人由 dispatch 在 **commit 之后**按 users_in_room 解析,而离场者
    # 在同一条 reduce 里已被 _evict 移出成员表 —— 等到派发时他已不在名单上,于是投了一整个底池的人
    # 看不到它是怎么分的。**把 _evict 挪到广播之后没有用**:dispatch 对整批事件用的是同一份
    # commit 后的成员表,而 commit 是原子的(0091 更正了 BUGS 登记里的那条修法)。
    #
    # 只补描述「这手怎么结的」那两条;他自己的 auto-fold(PlayerActed)是他点离开的直接结果,不补。
    # 内容与广播完全相同(wire DTO 冻结,可安全共享同一个对象),排在原广播之后,不动顺序契约。
    if not departing:
        return []
    outcome = [
        e.msg
        for e in events
        if isinstance(e, Broadcast) and isinstance(e.msg, (HandShowDown, HandEnded))
    ]
    return [Personal(nick=nick, msg=msg) for nick in sorted(departing) for msg in outcome]


def _finalize_hand(work: Work, hand: Hand, payout: sidepot.Payout) -> list[Event]:
    # 收尾:各 Player.points 还回 Seat、清锁筹、PLAYING→SITTING_IN/SITTING_OUT;产 HandEnded + Persist;
    # 最后驱逐本手 leaving(座位此时已含还回的剩余栈/赢得);ClearAction 停行动倒计时。
    assert work.room_name is not None
    room = work.room
    assert room is not None
    participants: list[ParticipantWrite] = []
    settled_status: list[tuple[str, int, UserStatus, bool]] = []  # 手尾状态转移(带 new_here),逐个广播(见下)
    stacks: list[SeatStack] = []  # 结算后的座位筹码,随 HandEnded 上 wire(BUG-20):与 final_points 同循环同源
    topped: list[tuple[str, int, int, int]] = []  # 手尾并进座位的管理员加码:(昵称, 座位, 额度, 加完后的筹码)
    for p in hand.players:
        s = room.seats[p.seat_position]
        assert s is not None
        initial = s.in_game_points  # 开局锁入快照
        s.points += p.points  # p.points 已含赢得 / 退还
        s.in_game_points = 0
        final = s.points  # 记录用的结算值:不含下面补进来的加码(加码不是这手赢的)
        # 管理员在这手进行中给他加的筹码,手尾并进座位(0115)
        topup = room.pending_topups.pop(p.nickname, 0)
        if topup:
            s.points += topup
            topped.append((p.nickname, p.seat_position, topup, s.points))
        # 含本手离桌者(与 participants 同集合):他们的 UserLeft 在同批随后到达并释放座位,顺序无害
        stacks.append(SeatStack(seat_position=p.seat_position, nickname=p.nickname, points=s.points))
        # 手牌记录含全部参与者(离桌者也参与了本手)
        participants.append(
            ParticipantWrite(
                uid=work.users[p.nickname].uid,
                initial_points=initial,
                final_points=final,
                seat_position=p.seat_position,
                hole_cards="".join(c.to_treys() for c in p.hole_cards) if p.hole_cards else None,
                vpip=p.nickname in hand.vpip,
                showed=p.nickname in hand.showed,
                shown=_shown_str(p.hole_cards, hand.shown.get(p.nickname, set())),
            )
        )
        # UserStatus 收尾:离桌者状态不动(随后 _evict 移除);局中请求坐出者转 SITTING_OUT;其余 PLAYING→SITTING_IN
        if p.nickname in room.leaving:
            continue
        if room.users_in_room.get(p.nickname) is UserStatus.PLAYING:
            settled = UserStatus.SITTING_OUT if p.nickname in room.sitting_out_next else UserStatus.SITTING_IN
            room.users_in_room[p.nickname] = settled
            # 这个转移必须广播:客户端只能从事件知道状态变了,而「有座不在手 → 需重新 ready」
            # (connection.md)正是靠它。0082 之前手尾只发 HandEnded,客户端因此一直以为大家还 ready,
            # 界面上开不了第二手也点不到 Ready 按钮。
            # new_here 就地取(此刻座位还在;本手离桌者的驱逐在本函数末尾,那之后就取不到了)
            settled_status.append((p.nickname, p.seat_position, settled, s.new_here))

    record = HandRecordWrite(
        # 键里带上开局时间(0113):hand.seq 每次重启后端都从 1 重数,只用「房名:序号」的话,同一个房间
        # (比如一直用的 dev)重启后的新手牌会撞上库里的旧键,被当成「已落过」静默丢掉。开局时间由 shell 盖、
        # 同一手重放时不变,所以幂等照旧。后缀里不放冒号:前端按最后一个冒号切出房名(rest.ts handRoom)。
        dedupe_key=f"{work.room_name}:{hand.seq}@{hand.start_time:%Y%m%dT%H%M%S%f}",
        room=work.room_name,  # denormalized 供 HandRecord.room 列过滤(work.room_name 已在函数顶 assert 非 None)
        start_time=hand.start_time,
        final_pot=sum(pot.amount for pot in payout.pots),
        participants=tuple(participants),
        board="".join(c.to_treys() for c in _board(hand)),
        button_position=room.button_position,
        big_blind=blinds.BIG_BLIND_MULTIPLE * room.small_blind,
        actions=tuple(
            (street, work.users[nick].uid, kind, amount)
            for street, nick, kind, amount in hand.log
            if nick in work.users
        ),
    )
    ended = HandEnded(
        winnings=tuple(NickAmount(nickname=n, amount=a) for n, a in payout.winnings.items()),
        refunds=tuple(NickAmount(nickname=n, amount=a) for n, a in payout.refunds.items()),
        stacks=tuple(stacks),
    )

    # 留下这一手的底牌,两手之间谁想亮可以亮(0116)
    room.last_hand = LastHand(
        record_key=record.dedupe_key,
        holes={p.nickname: p.hole_cards for p in hand.players if p.hole_cards is not None},
        seats={p.nickname: p.seat_position for p in hand.players},
        uids={p.nickname: work.users[p.nickname].uid for p in hand.players},
        shown={n: set(ix) for n, ix in hand.shown.items()},
        # 兔子牌:公共牌没发满就结束了 → 牌堆接下来那几张就是本来会发的(不烧牌)
        rabbit=list(hand.deck[: max(0, BOARD_CARDS - len(_board(hand)))]),
        board=list(_board(hand)),
    )
    hand.status = HandStatus.ENDING
    hand.acting_position = None
    room.hand = None
    room.status = RoomStatus.PENDING_START

    events: list[Event] = [Broadcast(room=work.room_name, msg=ended), Persist(payload=record)]
    events.extend(
        Broadcast(
            room=work.room_name,
            msg=ChipsAdded(nickname=n, amount=amt, by="", applied="seat", seat_position=seat, stack=stack),
        )
        for n, seat, amt, stack in topped
    )
    # 状态广播排在 HandEnded 之后:客户端先看到「这手怎么结的」,再看到「大家回到了什么状态」。
    events.extend(
        Broadcast(
            room=work.room_name,
            msg=UserStatusChanged(nickname=nick, status=status, seat_position=seat, new_here=new_here),
        )
        for nick, seat, status, new_here in settled_status
    )
    # 驱逐本手离桌者:退座位剩余筹码回全局积分 + 释座 + 移出(sorted 使产出顺序确定,便于断言)
    for nick in sorted(room.leaving):
        events += _evict(work, room, nick)
    room.leaving = set()
    room.sitting_out_next = set()
    events += _open_next_hand(work, room)
    events += _prompt_busted(work, room)
    events.append(ClearAction(room=work.room_name))
    return events


# ── 纯计算 helper(发牌 / 位次 / 底池)──
def _deal_board(hand: Hand, status: HandStatus) -> None:
    # 发该街公共牌(不烧牌):从 hand.deck 顺取。_start_hand 已校验牌堆够 2N+5,故不缺牌。
    if status is HandStatus.FLOP:
        hand.flop = (hand.deck.pop(0), hand.deck.pop(0), hand.deck.pop(0))
    elif status is HandStatus.TURN:
        hand.turn = hand.deck.pop(0)
    elif status is HandStatus.RIVER:
        hand.river = hand.deck.pop(0)


def _run_out_board(hand: Hand) -> None:
    # 一次发齐所有未发公共牌(≤1 人可行动 / born-all-in 时);已发的不动(幂等)。
    if hand.flop is None:
        _deal_board(hand, HandStatus.FLOP)
    if hand.turn is None:
        _deal_board(hand, HandStatus.TURN)
    if hand.river is None:
        _deal_board(hand, HandStatus.RIVER)


def _board(hand: Hand) -> list[Card]:
    # 当前已发公共牌(flop → turn → river 顺序)。
    cards: list[Card] = list(hand.flop) if hand.flop is not None else []
    if hand.turn is not None:
        cards.append(hand.turn)
    if hand.river is not None:
        cards.append(hand.river)
    return cards


def _postflop_first(hand: Hand, *, room: Room | None) -> int | None:
    # postflop 首行动 = 庄家下一位起第一个 ACTIVE(≥3 人为 SB 位;heads-up 为 BB);见 rules.md ①。
    assert room is not None
    button_idx = next(i for i, p in enumerate(hand.players) if p.seat_position == room.button_position)
    return betting.next_active_position(hand, button_idx)


def _player_views(hand: Hand) -> tuple[PlayerView, ...]:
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


def _pot(hand: Hand) -> int:
    # 当前总底池:已并入的 contributed + 各人本街尚未并入的 bet_amount。
    return sum(hand.contributed.values()) + sum(p.bet_amount for p in hand.players)


def _by_nick(hand: Hand, nick: str) -> Player:
    return next(p for p in hand.players if p.nickname == nick)


# ── 局中生命周期(Timeout / Disconnect / LeaveRoom / Cleanup / SetUserStatus)── rules.md ④ + timer.md
def _timeout(work: Work, cmd: Timeout) -> ReduceResult:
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
        return _resolve_rit(work, hand, twice=False), None
    pos = hand.acting_position
    if pos is None or hand.players[pos].nickname != cmd.nick:
        return [], None  # 行动者已变 → 过期忽略
    actor = hand.players[pos]

    big_blind = blinds.BIG_BLIND_MULTIPLE * room.small_blind
    action = PlayerActionType.CHECK if actor.bet_amount == hand.last_bet else PlayerActionType.FOLD
    err = betting.apply_action(hand, actor, action, None, big_blind)
    assert err is None  # 默认动作必合法(check 当且仅当已跟平,否则 fold);非法即 bug
    return _acted_events(work, hand, actor, action, big_blind), None


def _connect(work: Work, cmd: Connect) -> ReduceResult:
    # 接入大厅(连接绑 nick,不绑房间)。三类:
    #   ① 纯大厅(不在 world.users)→ core 无事(进房 + 载入积分走 JoinRoom,lobby.md / user.md);
    #   ② 在房 + OFFLINE → 重连:按 world 真相恢复在线状态 + 广播 UserStatusChanged + 私发 StateSnapshot 对齐;
    #   ③ 在房 + 在线 → 顶替再连(新 ws 接管旧连接,旧连接静默退、未投 Disconnect,故 world 仍记其在线):
    #      只私发 StateSnapshot 让新连接对齐桌面;状态未变 → 不改不广播(对他人无信息变化,connection.md 顶替「用户无感」)。
    # 注:reduce 不感知「连接」,无法区分「顶替再连」与「同连接重复 Connect」;但 shell 每条连接只投一次 Connect
    #     (receiver.py),对已在房在线 nick 的第二次 Connect 必来自新 ws(= 顶替)。重发快照只读、隐私逐收件人
    #     (见 _state_snapshot)、幂等安全——正确性不依赖「证明这是顶替」,而依赖快照本身无害可重发。
    room = work.room
    nick = cmd.nick
    if room is None or nick not in room.users_in_room:
        return [], None  # ① 纯大厅接入
    if room.users_in_room[nick] is not UserStatus.OFFLINE:
        # ③ 顶替再连:状态已对,直接据现状投影(SeatView.status 读 users_in_room),只私发快照对齐新连接
        snap = _state_snapshot(room, work.room_name, for_nick=nick)
        return [Personal(nick=nick, msg=snap)], None
    # ② 重连:OFFLINE → **先**恢复状态(座位/筹码 OFFLINE 期间保留),**再**据恢复后状态投影快照(快照含 SeatView.status)
    restored = _reconnect_status(room, nick)
    room.users_in_room[nick] = restored
    snap = _state_snapshot(room, work.room_name, for_nick=nick)
    changed = UserStatusChanged(
        nickname=nick, status=restored, seat_position=_seat_of(room, nick), new_here=_new_here_of(room, nick)
    )
    return [Broadcast(room=work.room_name, msg=changed), Personal(nick=nick, msg=snap)], None


def _reconnect_status(room: Room, nick: str) -> UserStatus:
    # 重连恢复目标状态(不存断线前状态,从 world 推断):在进行中手牌(是其 Player)→ PLAYING;
    # 有座但不在手 → SITTING_IN(需重新 ready);无座 → WATCHING。皆是合法 OFFLINE→* 转移(见 enums)。
    if room.hand is not None and any(p.nickname == nick for p in room.hand.players):
        return UserStatus.PLAYING
    if _seat_of(room, nick) is not None:
        return UserStatus.SITTING_IN
    return UserStatus.WATCHING


# ── 进房(JoinRoom)── lobby.md / user.md:大厅 → 房间,装入 world.users 为 WATCHING + 私发快照
def _join_room(work: Work, cmd: JoinRoom) -> ReduceResult:
    # 大厅→房间(uid/loaded 由 shell 读 DB 带入,user.md)。房不存在 → 动态建房(谁都可创建,见 core.md 房间生命周期):
    # 用 cmd.create(shell 从 gameconfig 盖)新建空房再加入。单房间约束:已在别房要先 LeaveRoom。
    # 产 Broadcast(UserJoined) 给全房 + Personal(StateSnapshot) 给进房者(观战 → 无自有底牌)。
    nick = cmd.origin
    room_name = work.room_name
    if nick is None:
        return [], Err(ErrorCode.INTERNAL, "JoinRoom 缺 origin")
    if room_name is None:
        return [], Err(ErrorCode.NO_SUCH_ROOM, f"无此房间 {cmd.room}")
    if nick in work.users:
        return [], Err(ErrorCode.ALREADY_IN_ROOM, f"{nick} 已在房间 {work.users[nick].room},先 LeaveRoom")
    room = work.room
    if room is None:  # 房不存在 → 建房(需 shell 带 create 配置;越界由 gameconfig Field 兜)。检在单房间约束之后,失败不建房。
        if cmd.create is None:
            return [], Err(ErrorCode.NO_SUCH_ROOM, f"无此房间 {cmd.room} 且无建房配置")
        room = Room(
            seats=[None] * cmd.create.seats,
            small_blind=cmd.create.small_blind,
            buy_in=cmd.create.buy_in,
            chat_history=deque(maxlen=cmd.create.chat_history_size),  # 房聊环形历史随房生灭(0071)
            action_timeout=cmd.create.action_timeout,
            rit_timeout=cmd.create.rit_timeout,
            next_hand_delay=cmd.create.next_hand_delay,
            next_hand_default=cmd.create.next_hand_delay,
            buy_in_min=cmd.create.buy_in_min,
            buy_in_max=cmd.create.buy_in_max,
        )
        work.room = room  # 装入工作副本 → commit 插入 world.rooms(storage.md)
    # ROOM_FULL 暂不强制(v1:不限观战;座位可用性由 SitDown 的 SEAT_TAKEN 兜,见 lobby.md / changes/0022)
    work.users[nick] = UserState(uid=cmd.uid, nickname=nick, points=cmd.loaded, room=room_name)
    room.users_in_room[nick] = UserStatus.WATCHING
    snap = _state_snapshot(room, room_name, for_nick=nick)  # 进房者观战 → your_hole_cards=None
    return [
        Broadcast(room=room_name, msg=UserJoined(nickname=nick)),
        Personal(nick=nick, msg=snap),
    ], None


def _state_snapshot(room: Room, room_name: str | None, *, for_nick: str) -> StateSnapshot:
    # 整桌当前态投影(逐收件人):seats 仅已占座(各带 chips/status);watchers 无座者;进行中手牌投影 board/pot/players;
    # your_hole_cards 仅收件人自己的底牌(他人底牌结构性缺位,见 wire.md 隐私)。快照值,不持域活引用(不变量 7)。
    assert room_name is not None  # 进房/重连必有目标房
    hand = room.hand
    in_hand: dict[str, Player] = {p.nickname: p for p in hand.players} if hand is not None else {}
    seats = tuple(
        SeatView(
            seat_position=i,
            nickname=s.nickname,
            status=room.users_in_room.get(s.nickname, UserStatus.SITTING_IN),
            points=in_hand[s.nickname].points if s.nickname in in_hand else s.points,
            new_here=s.new_here,
        )
        for i, s in enumerate(room.seats)
        if s is not None
    )
    seated = {s.nickname for s in room.seats if s is not None}
    watchers = tuple(sorted(n for n in room.users_in_room if n not in seated))
    big_blind = blinds.BIG_BLIND_MULTIPLE * room.small_blind
    if hand is None:
        return StateSnapshot(
            room=room_name, max_seats=len(room.seats), button_position=room.button_position,
            small_blind=room.small_blind, big_blind=big_blind, buy_in=room.buy_in, room_status=room.status,
            buy_in_min=room.buy_in_min, buy_in_max=room.buy_in_max,
            seats=seats, watchers=watchers, hand_status=None, board=(), pot=0,
            last_bet=0, min_raise_to=0,  # 无手可下注
            acting_position=None, players=(), your_hole_cards=None,
            free_entry_vote=_entry_vote_view(room),
            seven_deuce=room.seven_deuce, action_timeout=room.action_timeout,
            auto_next=room.next_hand_delay > 0,
        )
    players = _player_views(hand)
    own = in_hand[for_nick].hole_cards if for_nick in in_hand else None
    return StateSnapshot(
        room=room_name, max_seats=len(room.seats), button_position=room.button_position,
        small_blind=room.small_blind, big_blind=big_blind, buy_in=room.buy_in, room_status=room.status,
            buy_in_min=room.buy_in_min, buy_in_max=room.buy_in_max,
        seats=seats, watchers=watchers, hand_status=hand.status, board=tuple(_board(hand)),
        pot=_pot(hand), last_bet=hand.last_bet,
        min_raise_to=betting.min_raise_target(hand, big_blind),
        acting_position=hand.acting_position, players=players, your_hole_cards=own,
        free_entry_vote=_entry_vote_view(room),
        seven_deuce=room.seven_deuce, action_timeout=room.action_timeout,
        auto_next=room.next_hand_delay > 0,
        rit=(
            RitView(
                players=tuple(p.nickname for p in hand.players if p.nickname in hand.rit_pending),
                agreed=tuple(p.nickname for p in hand.players if p.nickname in hand.rit_yes),
                timeout_s=room.rit_timeout,
            )
            if hand.rit_pending is not None
            else None
        ),
    )


def _disconnect(work: Work, cmd: Disconnect) -> ReduceResult:
    # ws 断开:**观战者即时离场**(0070:无座无筹码,重进零成本;OFFLINE 幽灵观战者会拖住空房销毁),
    # 在座者标 OFFLINE 保座(timer.md「断开 ≠ 离场」,清理等 Cleanup);在大厅则无 world 变化。
    # 在局者仍是 Player,轮到他时由行动倒计时 _timeout 自动 fold(牌局不卡)。
    room = work.room
    if room is None or cmd.nick not in room.users_in_room:
        return [], None  # 大厅断开:无 world 状态可改
    current = room.users_in_room[cmd.nick]
    if current is UserStatus.OFFLINE:
        return [], None  # 已离线(顶替/重复 Disconnect)→ 幂等忽略
    if current is UserStatus.WATCHING:
        # 观战者必不在手 → _begin_leave 走即时 _evict(退场广播 + 投票重算);末人离房由顶层空房归一销毁。
        return _begin_leave(work, room, cmd.nick), None
    if not current.can_change_to(UserStatus.OFFLINE):
        return [], Err(ErrorCode.INVALID_STATUS_TRANSITION, f"{cmd.nick} {current}→OFFLINE 非法")
    room.users_in_room[cmd.nick] = UserStatus.OFFLINE
    msg = UserStatusChanged(
        nickname=cmd.nick,
        status=UserStatus.OFFLINE,
        seat_position=_seat_of(room, cmd.nick),
        new_here=_new_here_of(room, cmd.nick),
    )
    # 断线**不**触发免盲投票重算(rules.md ①.15 明写「不为断线单独触发通过」,0020 定):断线可逆——
    # 占座窗口内可重连、重连后仍是 READY_TO_PLAY 投票人,若此刻按「减员」结算等于剥夺其否决权(全票制);
    # 而离场/坐出/起身是主动且不可逆的退出,故只有它们触发。真不回来则 Cleanup 走 _evict 时自然重算。
    return [Broadcast(room=work.room_name, msg=msg)], None


def _leave_room(work: Work, cmd: LeaveRoom) -> ReduceResult:
    # 退房回大厅:在当前手内 → 标 leaving + 仍 ACTIVE 则即时 auto-fold,手尾结算后驱逐;
    # 不在当前手(观战/坐出/两手之间)→ 立即驱逐。
    room = work.room
    nick = cmd.origin
    if room is None or nick is None or nick not in room.users_in_room:
        return [], Err(ErrorCode.NOT_IN_ROOM, f"{nick} 不在任何房间,无法 LeaveRoom")
    return _begin_leave(work, room, nick), None


def _cleanup(work: Work, cmd: Cleanup) -> ReduceResult:
    # 占座到期清理:staleness——仅当仍 OFFLINE 才退筹释座(timer.md;已重连则忽略)。
    room = work.room
    if room is None or cmd.nick not in room.users_in_room:
        return [], None  # 不在房 → 过期忽略
    if room.users_in_room[cmd.nick] is not UserStatus.OFFLINE:
        return [], None  # 已重连(非 OFFLINE)→ 忽略
    return _begin_leave(work, room, cmd.nick), None


def _begin_leave(work: Work, room: Room, nick: str) -> list[Event]:
    # 离房(LeaveRoom 主动 / Cleanup 占座到期)统一处理:在当前手内则标 leaving、仍 ACTIVE 则即时 auto-fold
    # (rules.md ④「即便能 check 也按弃」),手尾 _finalize_hand 结算后 _evict;不在当前手则立即 _evict。
    hand = room.hand
    player = _player_in_hand(hand, nick) if hand is not None else None
    if player is None or hand is None:
        # 观战/坐出/两手之间:座位筹码未锁入,直接驱逐;离场者若是投票人则重算免盲投票(rules.md ①.15)
        return _evict(work, room, nick) + _maybe_resolve_entry_vote(work, room)

    room.leaving.add(nick)  # 在手内:延到手尾驱逐(已投池中筹码不能抽走,守恒)
    if player.status is not PlayerStatus.ACTIVE:
        return []  # FOLDED 已出局 / ALLIN 已全押(不能再 fold,仍可赢);手尾结算后 _evict

    big_blind = blinds.BIG_BLIND_MULTIPLE * room.small_blind
    is_acting = hand.acting_position is not None and hand.players[hand.acting_position] is player
    player.status = PlayerStatus.FOLDED  # auto-fold:即便能 check 也按弃(他要走)
    if is_acting:
        return _acted_events(work, hand, player, PlayerActionType.FOLD, big_blind)  # 行动者:正常推进(含 fold-to-one 结束)

    # 非行动者离桌:当前行动者继续、不推进 turn;仅当因此只剩 1 名未弃者才结束本手。
    # 快照行动结果于结算前(_close_street 的 settle_street 会清零 bet_amount),与 _acted_events 同。
    snapshot = (player.bet_amount, player.points, player.status)
    live = [p for p in hand.players if p.status is not PlayerStatus.FOLDED]
    if len(live) == 1:
        follow = _close_street(work, hand, big_blind)
        return [_acted_broadcast(work, hand, player, PlayerActionType.FOLD, snapshot, big_blind), *follow]
    return [_acted_broadcast(work, hand, player, PlayerActionType.FOLD, snapshot, big_blind)]


def _release_seat(work: Work, room: Room, nick: str) -> Persist | None:
    # 腾座:退座位筹码回全局积分 + 释座,产 Persist(PointsWrite);无座位(观战者)→ None。
    # _evict(离房驱逐)与起身(→WATCHING)共用——任何「腾座」都把座位筹码还回全局(user.md)。
    seat_idx = _seat_of(room, nick)
    if seat_idx is None:
        return None
    seat = room.seats[seat_idx]
    assert seat is not None
    user = work.users[nick]
    user.points += seat.points  # 座位筹码退回全局积分(对局内流转此前已结算回 Seat.points)
    seat.points = 0
    room.seats[seat_idx] = None  # 释座
    return Persist(payload=PointsWrite(uid=user.uid, points=user.points))


def _evict(work: Work, room: Room, nick: str) -> list[Event]:
    # 驱逐离房者:腾座(_release_seat,退筹 Persist 先于 del)→ 移出 users_in_room →
    # del work.users[nick] → UserLeft(Broadcast 给留下者 + Personal 回执本人)。
    seat_idx = _seat_of(room, nick)  # 释座前取座位号供 UserLeft
    events: list[Event] = []
    pw = _release_seat(work, room, nick)
    if pw is not None:
        events.append(pw)
    # 离房即弃免盲(BUG-13/0096):已通过的免盲快照随人离房作废,否则退房再进凭残留 nick 免掉
    # 入局 BB(违反 rules.md ①.9「退房再进躲盲被堵」),改名腾出的旧 nick 还会把免盲转给别人。
    # 与「投票进行中候选离场即失对象」(_finish_entry_vote)同一口径;起身(→WATCHING)人未离房,不没收。
    room.waive_entry_for.discard(nick)
    room.users_in_room.pop(nick, None)
    del work.users[nick]  # 彻底离场回大厅;单房间约束 ⇒ 驱逐无歧义(user.md)
    left = UserLeft(nickname=nick, seat_position=seat_idx)
    # 离开者已不在 users_in_room ⇒ Broadcast 只到留下者;回执本人走 Personal(connection.md)
    events.append(Broadcast(room=work.room_name, msg=left))
    events.append(Personal(nick=nick, msg=left))
    return events


def _sit_down(work: Work, cmd: SitDown) -> ReduceResult:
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
        nickname=nick, status=UserStatus.SITTING_IN, seat_position=cmd.seat, new_here=_new_here_of(room, nick)
    )
    return [Broadcast(room=work.room_name, msg=msg)], None


def _buy_in(work: Work, cmd: BuyIn) -> ReduceResult:
    # 全局积分 → 座位筹码(纯内存转账,user.md);失败丢工作副本即回滚(无需 BuyInFailed)。
    # 校验:自己的座位 + 非局中(手内筹码已锁) + 正额 + 余额够。上下限随 gameconfig 收编后补(P8)。
    room = work.room
    nick = cmd.origin
    if room is None or nick is None or nick not in room.users_in_room:
        return [], Err(ErrorCode.NOT_IN_ROOM, f"{nick} 不在任何房间")
    if not (0 <= cmd.seat < len(room.seats)):
        return [], Err(ErrorCode.NOT_YOUR_SEAT, f"座位号 {cmd.seat} 越界")
    seat = room.seats[cmd.seat]
    if seat is None or seat.nickname != nick:
        return [], Err(ErrorCode.NOT_YOUR_SEAT, f"座位 {cmd.seat} 不属于 {nick}")
    if _player_in_hand(room.hand, nick) is not None:
        # 判据是「是不是本手 Player」而非 users_in_room 状态(0074·H):二者在**手内掉线**时分叉——
        # _disconnect 把在座者置 OFFLINE 但他仍留在 hand.players,按状态判会放行买入,而 _start_hand 早已
        # 把 seat.points 锁进 in_game_points 快照并清零;此时加筹会让手尾 final-initial 凭空多出买入额,
        # 落库 HandRecord 与 REST /hands 的 net 全错。真正要守的不变量就是「筹码已锁入本手」。
        return [], Err(ErrorCode.HAND_IN_PROGRESS, "手牌进行中不能买入(筹码已锁入本手)")
    if cmd.amount <= 0:
        return [], Err(ErrorCode.INVALID_BUY_IN, f"买入额须为正(amount={cmd.amount})")
    # 买入限制(0128):空座买入在 [min, max];桌上还有筹码时是补码,补完不超过 max
    if seat.points == 0 and not (room.buy_in_min <= cmd.amount <= room.buy_in_max):
        return [], Err(ErrorCode.INVALID_BUY_IN, f"买入额须在 {room.buy_in_min}–{room.buy_in_max} 之间")
    if seat.points > 0 and seat.points + cmd.amount > room.buy_in_max:
        return [], Err(
            ErrorCode.INVALID_BUY_IN,
            f"桌上筹码最多 {room.buy_in_max},现在 {seat.points},最多再补 {max(0, room.buy_in_max - seat.points)}",
        )
    user = work.users[nick]
    if cmd.amount > user.points:
        return [], Err(ErrorCode.INSUFFICIENT_POINTS, f"have={user.points} need={cmd.amount}")
    user.points -= cmd.amount
    seat.points += cmd.amount
    persist = Persist(payload=PointsWrite(uid=user.uid, points=user.points))
    msg = PlayerBoughtIn(nickname=nick, seat_position=cmd.seat, amount=cmd.amount, seat_points=seat.points)
    return [Broadcast(room=work.room_name, msg=msg), persist], None


# ── 免盲投票(OpenFreeEntryVote / VoteFreeEntry)── rules.md ①「免盲投票」+ 测试 ①.12-15
def _open_free_entry_vote(work: Work, cmd: OpenFreeEntryVote) -> ReduceResult:
    # 为当前 new_here 玩家开一次免盲投票。门槛:在房 + 有候选 + 有合格投票人(后者兼挡真空通过,见决策 3/5);
    # 已有进行中投票则幂等 no-op(不重置已有 approvals,防反复开票刷票)。
    room = work.room
    nick = cmd.origin
    if room is None or nick is None or nick not in room.users_in_room:
        return [], Err(ErrorCode.NOT_IN_ROOM, f"{nick} 不在任何房间,无法开免盲投票")
    if room.entry_vote is not None:
        return [], None  # 已有投票进行中 → 幂等忽略,保留现有 approvals
    candidates = _free_entry_candidates(room)
    voters = _voters(room)
    if not candidates or not voters:
        return [], Err(
            ErrorCode.CANNOT_OPEN_VOTE, f"无可免盲候选或无合格投票人(candidates={len(candidates)} voters={len(voters)})"
        )
    # 冻结候选:approver 的同意只针对开票这批 new_here。后来就座者不在 vote.candidates → 不蹭车;
    # 原候选离场 → 票失对象(见 _finish_entry_vote)。否则旧 approvals 会被复用去免一个无人投过的新候选(防躲盲)。
    room.entry_vote = EntryVote(candidates=frozenset(candidates))
    msg = FreeEntryVoteUpdated(candidates=tuple(sorted(candidates)), voters=tuple(sorted(voters)), approvals=())
    return [Broadcast(room=work.room_name, msg=msg)], None


def _vote_free_entry(work: Work, cmd: VoteFreeEntry) -> ReduceResult:
    # 合格投票人表态:reject 即失败清空;approve 累加后若全票(非空)则通过快照,否则广播进度。
    room = work.room
    nick = cmd.origin
    if room is None or nick is None or nick not in room.users_in_room:
        return [], Err(ErrorCode.NOT_IN_ROOM, f"{nick} 不在任何房间")
    vote = room.entry_vote
    if vote is None:
        return [], Err(ErrorCode.NO_VOTE_IN_PROGRESS, f"{nick} 投票但当前无进行中免盲投票")
    if nick not in _voters(room):
        return [], Err(ErrorCode.NOT_A_VOTER, f"{nick} 非合格投票人(须已入局且 READY_TO_PLAY)")
    if cmd.approve:
        vote.approvals.add(nick)
    else:
        vote.rejected = True  # 一票否决(rules.md ①「免盲投票」)
    closed = _finish_entry_vote(work, room)
    if closed is not None:
        return closed, None
    # 未终结 → 广播当前进度(候选取「开票冻结集 ∩ 仍在的 new_here」;赞成只算仍合格投票人,剔除已离场的陈旧 approval)
    projection = _entry_vote_projection(room)
    assert projection is not None  # 未终结 ⇒ entry_vote 还在
    candidates_now, voters_now, approvals_now = projection
    msg = FreeEntryVoteUpdated(candidates=candidates_now, voters=voters_now, approvals=approvals_now)
    return [Broadcast(room=work.room_name, msg=msg)], None


def _voters(room: Room) -> set[str]:
    # 合格投票人(rules.md ①「免盲投票」):已入局(非 new_here)且 READY_TO_PLAY 的座位——其 EV 受「放人免费进来」影响。
    return {
        s.nickname
        for s in room.seats
        if s is not None
        and not s.new_here
        and room.users_in_room.get(s.nickname) is UserStatus.READY_TO_PLAY
    }


def _free_entry_candidates(room: Room) -> set[str]:
    # 受这次入局盲影响的新玩家 = 当前 new_here 座位;通过时快照进 waive_entry_for(rules.md ① / ①.14 防蹭车)。
    return {s.nickname for s in room.seats if s is not None and s.new_here}


def _entry_vote_view(room: Room) -> FreeEntryVoteView | None:
    # 同一份投影包成 StateSnapshot 的嵌套值对象(BUG-9:重连/顶替只发快照,不重发投票事件)。
    projection = _entry_vote_projection(room)
    if projection is None:
        return None
    candidates_now, voters_now, approvals_now = projection
    return FreeEntryVoteView(candidates=candidates_now, voters=voters_now, approvals=approvals_now)


def _entry_vote_projection(room: Room) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]] | None:
    # 进行中免盲投票的公开态 (candidates, voters, approvals);无投票为 None。
    # 三处共用(开票广播 / 进度广播 / StateSnapshot 投影),所以候选与赞成的口径不会各说各话:
    # 候选 = 开票冻结集 ∩ 仍在的 new_here(后来者不蹭车、离场者失对象);投票人**每次实时重算**
    # (rules.md ①),赞成只算仍合格的那些。快照因此必须现算,不能存一份(见 changes/0088)。
    vote = room.entry_vote
    if vote is None:
        return None
    voters = _voters(room)
    return (
        tuple(sorted(vote.candidates & _free_entry_candidates(room))),
        tuple(sorted(voters)),
        tuple(sorted(vote.approvals & voters)),
    )


def _finish_entry_vote(work: Work, room: Room) -> list[Event] | None:
    # 投票终结判定:rejected → 失败;候选全离场(冻结集已无在场 new_here)→ 票失对象、失败;
    # voters 非空且全 approve → 通过(免掉仍在的原候选)。三者皆清空 entry_vote;未终结返 None(供静默重算)。
    vote = room.entry_vote
    assert vote is not None
    if vote.rejected:
        room.entry_vote = None
        return [Broadcast(room=work.room_name, msg=FreeEntryVoteClosed(passed=False, waived=()))]
    waived = vote.candidates & _free_entry_candidates(room)  # 冻结候选 ∩ 仍在的 new_here(离场者剔除、后来者不入)
    if not waived:
        # 原候选全离场 / 已被 StartHand 消费 → 投票失去对象,失败清空(与开票门槛对称,不产无意义 passed=True)
        room.entry_vote = None
        return [Broadcast(room=work.room_name, msg=FreeEntryVoteClosed(passed=False, waived=()))]
    voters = _voters(room)
    # 真空守门(决策 3):voters 非空才可能通过——否则 ∅⊆approvals 会瞬间「全票」误免;bootstrap 本就免费、无需投票。
    if voters and voters <= vote.approvals:
        room.waive_entry_for |= waived  # 免掉仍在的原候选(union,不覆盖既有快照);_start_hand 消费并清空
        room.entry_vote = None
        return [Broadcast(room=work.room_name, msg=FreeEntryVoteClosed(passed=True, waived=tuple(sorted(waived))))]
    return None


def _maybe_resolve_entry_vote(work: Work, room: Room) -> list[Event]:
    # 投票人集合变了(离场/坐出/起身/准备)之后重算(rules.md ①.15):
    #   - 因此达成全票 → 通过,产 Closed;
    #   - 否则票还在 → **补一条 FreeEntryVoteUpdated**,把新的公开态告诉全房(0088)。
    # 后半条是 BUG-9 的另一半:客户端的 voters 是收到事件时的那一份,不补发就会永久过期——
    # 最要命的一例是「重连回来的人再点 Ready」:他这才成为合格投票人,而没有任何事件说过这件事,
    # 于是他的面板一直显示「你不是本次的投票人」,全票制下这张票就此卡死。
    if room.entry_vote is None:
        return []
    closed = _finish_entry_vote(work, room)
    if closed is not None:
        return closed
    projection = _entry_vote_projection(room)
    assert projection is not None  # 未终结 ⇒ entry_vote 还在
    candidates_now, voters_now, approvals_now = projection
    return [
        Broadcast(
            room=work.room_name,
            msg=FreeEntryVoteUpdated(
                candidates=candidates_now, voters=voters_now, approvals=approvals_now
            ),
        )
    ]


# ── 房间聊天(RoomChat)── messaging.md §房间聊天:只读命令,产 Broadcast(ChatMessage)
def _room_chat(work: Work, cmd: RoomChat) -> ReduceResult:
    # 校验发送者在房 → 追加进房内环形历史(随房生灭,进/重进房经 FetchRoomChat 拉,0071)→ 广播全房
    # (派发按 users_in_room,含观战者)。除 chat_history 外不改任何游戏状态(messaging.md);
    # 文本非空/长度/限速归 shell 文本防护,core 只认「在不在房」这一游戏判据。
    # 同一 msg 对象入历史与事件:构造后无人再改,不违不变量 7(产出 event 后不改其引用对象)。
    room = work.room
    nick = cmd.origin
    if room is None or nick is None or nick not in room.users_in_room:
        return [], Err(ErrorCode.NOT_IN_ROOM, f"{nick} 不在任何房间,无法房聊")
    msg = ChatMessage(from_nick=nick, text=cmd.text)
    room.chat_history.append(msg)
    return [Broadcast(room=work.room_name, msg=msg)], None


# ── 表情(SendEmote,0126)── 只读:坐着的人才能发(表情挂在座位上),全房广播
def _send_emote(work: Work, cmd: SendEmote) -> ReduceResult:
    room = work.room
    nick = cmd.origin
    if room is None or nick is None or nick not in room.users_in_room:
        return [], Err(ErrorCode.NOT_IN_ROOM, f"{nick} 不在任何房间,无法发表情")
    if _seat_of(room, nick) is None:
        return [], Err(ErrorCode.NOT_YOUR_SEAT, "坐下才能发表情")
    return [Broadcast(room=work.room_name, msg=EmoteShown(nickname=nick, emote=cmd.emote))], None


# ── 房间参数配置(SetSmallBlind / SetBuyIn)── core.md 命令表 / changes/0043(0044 放开授权:去房主)
# 授权 = 任何在房成员(含观战者;无房主概念,见 lobby.md / changes/0044——peer 模型,与开局/投票一致)。
# 仅留两道**非授权**门:在房(命令路由必然)+ 非局中(correctness:改盲会污染已锁入的进行中手牌)。
# 上下限按 gameconfig 由 shell 防护(core 不 import config,见 coding_principle 硬规则 1 / changes/0015);
# reduce 只兜结构(在房 / 非局中 / 正额)。房配不落库(storage.md)→ 无 Persist,只 Broadcast 全房对齐。
def _room_config_guards(room: Room | None, nick: str | None) -> Err | None:
    # SetSmallBlind/SetBuyIn 共用前置校验:在房 → 非局中(无房主,任何成员可改)。任一不过返 Err,否则 None。
    if room is None or nick is None or nick not in room.users_in_room:
        return Err(ErrorCode.NOT_IN_ROOM, f"{nick} 不在任何房间")
    if room.status is not RoomStatus.PENDING_START or room.hand is not None:
        return Err(ErrorCode.HAND_IN_PROGRESS, "手牌进行中不能改房间参数(改盲会污染本手已锁入的下注)")
    return None


def _room_config_changed(room: Room, room_name: str | None) -> Broadcast:
    # 完整当前配置快照广播(big_blind 派生,非存储);客户端单条即对齐,含观战者(按 users_in_room 派发)。
    big_blind = blinds.BIG_BLIND_MULTIPLE * room.small_blind
    msg = RoomConfigChanged(
        small_blind=room.small_blind,
        big_blind=big_blind,
        buy_in=room.buy_in,
        seven_deuce=room.seven_deuce,
        auto_next=room.next_hand_delay > 0,
        buy_in_min=room.buy_in_min,
        buy_in_max=room.buy_in_max,
    )
    return Broadcast(room=room_name, msg=msg)


def _set_small_blind(work: Work, cmd: SetSmallBlind) -> ReduceResult:
    room = work.room
    nick = cmd.origin
    err = _room_config_guards(room, nick)
    if err is not None:
        return [], err
    assert room is not None  # 守卫已排除 None(供类型收窄)
    if cmd.amount <= 0:  # 结构兜底(shell 已按 gameconfig.MIN/MAX_SMALL_BLIND 防过;core 自保不信外部)
        return [], Err(ErrorCode.INVALID_SMALL_BLIND, f"小盲额须为正(amount={cmd.amount})")
    room.small_blind = cmd.amount  # 大盲随之 = 2× 自动派生(无存储字段需同步)
    return [_room_config_changed(room, work.room_name)], None


def _set_buy_in(work: Work, cmd: SetBuyIn) -> ReduceResult:
    room = work.room
    nick = cmd.origin
    err = _room_config_guards(room, nick)
    if err is not None:
        return [], err
    assert room is not None
    if cmd.amount <= 0:  # 结构兜底
        return [], Err(ErrorCode.INVALID_BUY_IN, f"买入额须为正(amount={cmd.amount})")
    # 默认买入得在这桌的买入限制里(0128;限制本身可在房间设置里改,见 _set_buy_in_limits)
    if not (room.buy_in_min <= cmd.amount <= room.buy_in_max):
        return [], Err(ErrorCode.INVALID_BUY_IN, f"默认买入须在 {room.buy_in_min}–{room.buy_in_max} 之间")
    room.buy_in = cmd.amount  # 房间默认买入(客户端买入对话框默认值;core 不读,纯展示提示)
    return [_room_config_changed(room, work.room_name)], None


def _set_buy_in_limits(work: Work, cmd: SetBuyInLimits) -> ReduceResult:
    # 买入限制(0128):任何在房成员可改、局中不能改;改完房间默认买入夹进新区间,广播完整房配
    room = work.room
    err = _room_config_guards(room, cmd.origin)
    if err is not None:
        return [], err
    assert room is not None
    if not (0 < cmd.buy_in_min <= cmd.buy_in_max):  # 结构兜底(shell 已防)
        return [], Err(ErrorCode.INVALID_BUY_IN, f"买入限制无效:{cmd.buy_in_min}–{cmd.buy_in_max}")
    room.buy_in_min, room.buy_in_max = cmd.buy_in_min, cmd.buy_in_max
    room.buy_in = min(max(room.buy_in, room.buy_in_min), room.buy_in_max)
    return [_room_config_changed(room, work.room_name)], None


def _set_seven_deuce(work: Work, cmd: SetSevenDeuce) -> ReduceResult:
    # 7-2 奖励开关(0115):同盲注,任何在房成员可改、局中不能改,改完广播完整房配。
    room = work.room
    err = _room_config_guards(room, cmd.origin)
    if err is not None:
        return [], err
    assert room is not None
    room.seven_deuce = cmd.enabled
    return [_room_config_changed(room, work.room_name)], None


def _set_auto_next(work: Work, cmd: SetAutoNext) -> ReduceResult:
    # 「自动开下一手」开关(0117):同盲注,任何在房成员可改、局中不能改。关掉时正在倒计时的也收起。
    room = work.room
    err = _room_config_guards(room, cmd.origin)
    if err is not None:
        return [], err
    assert room is not None
    room.next_hand_delay = (room.next_hand_default or 15) if cmd.enabled else 0
    events: list[Event] = [_room_config_changed(room, work.room_name)]
    if not cmd.enabled and room.next_hand is not None:
        events.append(_next_hand_event(work, room, active=False))
        room.next_hand = None
    return events, None


def _grant(work: Work, cmd: GrantChips) -> ReduceResult:
    # 管理员批准了加筹码申请(0117,shell 投的系统命令)。人在桌上(world 里)→ 按 _grant_chips 加;
    # 不在(大厅 / 离线)→ 直接给账户加(落库时 points += amount,和记账同一个事务,幂等键 req:<id>)。
    key = f"req:{cmd.request_id}"
    room = work.room
    if cmd.target in work.users and room is not None and cmd.target in room.users_in_room:
        return _grant_chips(work, room, cmd.admin, cmd.admin_uid, cmd.target, cmd.amount, key), None
    return [
        Persist(
            payload=ChipGrantWrite(
                admin_uid=cmd.admin_uid,
                target_uid=cmd.target_uid,
                amount=cmd.amount,
                room="",
                applied="account",
                grant_key=key,
                credit=True,
            )
        )
    ], None


def _grant_chips(
    work: Work, room: Room, admin: str, admin_uid: int, target: str, amount: int, grant_key: str
) -> list[Event]:
    # 把批准的筹码加上(0115 的规则,0116 起只由批准申请触发):
    #   坐着、不在本手里 → 直接加到桌上筹码;坐着、在本手里 → 记下,手尾并进座位(局中不能改筹码);
    #   没坐下 → 加到账户积分(落库)。每一笔都落一条 ChipGrantWrite 记账,并广播给全房。
    assert work.room_name is not None
    events: list[Event] = []
    seat_idx = _seat_of(room, target)
    stack: int | None = None
    if seat_idx is not None and _player_in_hand(room.hand, target) is not None:
        room.pending_topups[target] = room.pending_topups.get(target, 0) + amount
        applied = "after_hand"
    elif seat_idx is not None:
        seat = room.seats[seat_idx]
        assert seat is not None
        seat.points += amount
        stack = seat.points
        applied = "seat"
    else:
        user = work.users[target]
        user.points += amount
        events.append(Persist(payload=PointsWrite(uid=user.uid, points=user.points)))
        applied = "account"
    events.append(
        Broadcast(
            room=work.room_name,
            msg=ChipsAdded(nickname=target, amount=amount, by=admin, applied=applied, seat_position=seat_idx, stack=stack),
        )
    )
    events.append(
        Persist(
            payload=ChipGrantWrite(
                admin_uid=admin_uid,
                target_uid=work.users[target].uid,
                amount=amount,
                room=work.room_name,
                applied=applied,
                grant_key=grant_key,
            )
        )
    )
    return events


def _shown_str(hole: tuple[Card, Card] | None, shown: set[int]) -> str:
    # 别人看得到的底牌,如 "AsKd" / "As??" / "??Kd";一张没亮 → ""(0116)
    if hole is None or not shown:
        return ""
    return "".join(c.to_treys() if i in shown else "??" for i, c in enumerate(hole))


def _rabbit_hunt(work: Work, cmd: RabbitHunt) -> ReduceResult:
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


def _show_cards(work: Work, cmd: ShowCards) -> ReduceResult:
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
        or _seat_of(room, nick) is None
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
        Persist(payload=ShownCardsWrite(record_key=last.record_key, uid=last.uids[nick], cards=_shown_str(hole, already))),
    ], None


# ── 输光了怎么办(0125)──
BUST_DECIDE_SECONDS = 60  # 不选就自动起身观战
BUST_ADD_SECONDS = 180  # 选了「补筹码」:等买入 / 管理员批,多给一些时间


def _prompt_busted(work: Work, room: Room) -> list[Event]:
    # 手尾:坐着、筹码 0 的人(这手输光的)→ 私发「补筹码 / 观战 / 离开」,开 60 秒计时
    events: list[Event] = []
    assert work.room_name is not None
    for seat in room.seats:
        if seat is None or seat.points > 0 or seat.nickname in room.busted:
            continue
        if room.users_in_room.get(seat.nickname) in (None, UserStatus.WATCHING):
            continue
        room.bust_token += 1
        room.busted[seat.nickname] = room.bust_token
        events.append(Personal(nick=seat.nickname, msg=BustedPrompt(seconds=BUST_DECIDE_SECONDS)))
        events.append(
            BustTimer(room=work.room_name, nick=seat.nickname, token=room.bust_token, seconds=BUST_DECIDE_SECONDS)
        )
    return events


def _stand_up_busted(work: Work, room: Room, nick: str) -> list[Event]:
    room.busted.pop(nick, None)
    idx = _seat_of(room, nick)
    if idx is None:
        return []
    events, err = _set_user_status(work, SetUserStatus(origin=nick, status=UserStatus.WATCHING, seat=idx))
    return events if err is None else []


def _bust_choice(work: Work, cmd: BustChoice) -> ReduceResult:
    room = work.room
    nick = cmd.origin
    if room is None or nick is None or nick not in room.busted:
        return [], None  # 早就补上了 / 起身了:无事
    if cmd.choice == "watch":
        return _stand_up_busted(work, room, nick), None
    # add:多给点时间等筹码(买入是立刻的;申请要等管理员)
    assert work.room_name is not None
    room.bust_token += 1
    room.busted[nick] = room.bust_token
    return [
        Personal(nick=nick, msg=BustedPrompt(seconds=BUST_ADD_SECONDS)),
        BustTimer(room=work.room_name, nick=nick, token=room.bust_token, seconds=BUST_ADD_SECONDS),
    ], None


def _bust_expired(work: Work, cmd: BustExpired) -> ReduceResult:
    room = work.room
    if room is None or work.room_name != cmd.room or room.busted.get(cmd.nick) != cmd.token:
        return [], None  # 过期 / 已经处理
    idx = _seat_of(room, cmd.nick)
    seat = room.seats[idx] if idx is not None else None
    if seat is None or seat.points > 0 or _player_in_hand(room.hand, cmd.nick) is not None:
        room.busted.pop(cmd.nick, None)  # 筹码补上了 / 已经不在座
        return [], None
    return _stand_up_busted(work, room, cmd.nick), None


# ── 两手之间的倒计时(0117)──
def _next_eligible(room: Room) -> list[str]:
    # 下一手该打的人:坐着、有筹码、没坐出 / 没掉线(SITTING_IN 或已准备)。按座位号排。
    out: list[str] = []
    for s in room.seats:
        if s is None or s.points <= 0:
            continue
        if room.users_in_room.get(s.nickname) in (UserStatus.SITTING_IN, UserStatus.READY_TO_PLAY):
            out.append(s.nickname)
    return out


def _next_hand_event(work: Work, room: Room, **kw: object) -> NextHandTimer:
    assert work.room_name is not None and room.next_hand is not None
    return NextHandTimer(
        room=work.room_name,
        token=room.next_hand.token,
        votes=tuple(n for n in _next_eligible(room) if n in room.next_hand.votes),
        eligible=tuple(_next_eligible(room)),
        **kw,  # type: ignore[arg-type]
    )


_ROSTER_COMMANDS = (BuyIn, GrantChips, SetUserStatus, LeaveRoom, Cleanup, Disconnect, SitDown)


def _refresh_next_hand(work: Work, room: Room) -> list[Event]:
    # 两手之间「谁能打」变了(0117):
    #   在倒计时、能打的不够两个了 → 收起(各自 Ready + Start);
    #   在倒计时、名单变了 → 广播新名单(剩余时间不变);全员都点过「下一手」→ 不等了(交给下一次点或到点)
    #   没在倒计时、打过至少一手、现在够两个人(比如筹码刚批下来)→ 开一轮倒计时
    if room.hand is not None or room.next_hand_delay <= 0:
        return []
    eligible = _next_eligible(room)
    if room.next_hand is not None:
        if len(eligible) < 2:
            ev = _next_hand_event(work, room, active=False)
            room.next_hand = None
            return [ev]
        return [_next_hand_event(work, room)]
    if room.hand_seq > 0 and len(eligible) >= 2:
        return _open_next_hand(work, room)
    return []


def _open_next_hand(work: Work, room: Room) -> list[Event]:
    # 一手结束:够两个人能打就开始倒计时(房间配置 next_hand_delay 秒;0 = 不自动,旧行为:各自 Ready + Start)。
    if room.next_hand_delay <= 0 or len(_next_eligible(room)) < 2:
        room.next_hand = None
        return []
    room.next_hand_token += 1
    room.next_hand = NextHand(token=room.next_hand_token)
    return [_next_hand_event(work, room, set_seconds=float(room.next_hand_delay))]


def _next_hand_vote(work: Work, nick: str | None, started_at: datetime) -> ReduceResult:
    room = work.room
    if room is None or nick is None or nick not in room.users_in_room:
        return [], Err(ErrorCode.NOT_IN_ROOM, f"{nick} 不在房间里")
    if room.next_hand is None or room.hand is not None:
        return [], Err(ErrorCode.NO_HAND, "现在没有在等下一手")
    eligible = _next_eligible(room)
    if nick not in eligible:
        return [], Err(ErrorCode.NOT_READY, f"{nick} 这一手不打(没坐下 / 没筹码 / 坐出了)")
    room.next_hand.votes.add(nick)
    if set(eligible) <= room.next_hand.votes:
        return _auto_start(work, room, started_at), None  # 全员到齐:不等了
    return [_next_hand_event(work, room)], None


def _extend_next_hand(work: Work, cmd: ExtendNextHand) -> ReduceResult:
    room = work.room
    nick = cmd.origin
    if room is None or nick is None or nick not in room.users_in_room:
        return [], Err(ErrorCode.NOT_IN_ROOM, f"{nick} 不在房间里")
    if room.next_hand is None or room.hand is not None:
        return [], Err(ErrorCode.NO_HAND, "现在没有在等下一手")
    if _seat_of(room, nick) is None:
        return [], Err(ErrorCode.NOT_YOUR_SEAT, f"{nick} 没坐下,不能加时")
    return [_next_hand_event(work, room, add_seconds=float(NEXT_HAND_EXTEND_SECONDS))], None


def _next_hand_due(work: Work, cmd: NextHandDue) -> ReduceResult:
    room = work.room
    if room is None or work.room_name != cmd.room or room.next_hand is None or room.next_hand.token != cmd.token:
        return [], None  # 过期(已开局 / 又开了新一轮倒计时)→ 忽略
    if room.hand is not None:
        room.next_hand = None
        return [], None
    return _auto_start(work, room, cmd.started_at), None


def _auto_start(work: Work, room: Room, started_at: datetime) -> list[Event]:
    # 该打的人自动准备,开下一手。人不够了就收起倒计时,回到各自 Ready + Start。
    eligible = _next_eligible(room)
    token_event = _next_hand_event(work, room, active=False)
    room.next_hand = None
    if len(eligible) < 2:
        return [token_event]
    events: list[Event] = []
    for nick in eligible:
        if room.users_in_room.get(nick) is UserStatus.SITTING_IN:
            room.users_in_room[nick] = UserStatus.READY_TO_PLAY
            seat_idx = _seat_of(room, nick)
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
    seat_idx = _seat_of(room, starter)
    assert seat_idx is not None
    started, err = _start_hand(work, StartHand(origin=starter, seat=seat_idx, started_at=started_at))
    if err is not None:
        return events + [token_event]  # 开不了(比如人数够但都在等大盲):收起倒计时,大家手动开
    return events + started


def _set_user_status(work: Work, cmd: SetUserStatus) -> ReduceResult:
    # 玩家自助状态切换:就座内 ready/sit-out 切换(0014,局中坐出延到手尾)+ 起身离座 →WATCHING(0015,
    # 见下方 _release_seat:腾座退筹)。入座(WATCHING→SITTING_IN)走 SitDown、买入走 BuyIn(各自命令,不在此);
    # 非自助目标(PLAYING/OFFLINE 等系统驱动态)落 INTERNAL 守卫。
    room = work.room
    nick = cmd.origin
    if room is None or nick is None or nick not in room.users_in_room:
        return [], Err(ErrorCode.NOT_IN_ROOM, f"{nick} 不在任何房间")
    current = room.users_in_room[nick]
    new_status = cmd.status

    if current is UserStatus.PLAYING:
        # 局中:只接受「坐出」,延到手尾生效(rules.md ④);本手 PLAYING 不变、照常打完
        if new_status is UserStatus.SITTING_OUT:
            room.sitting_out_next.add(nick)
            return [], None  # 意图已记;手尾 _finalize_hand 转 SITTING_OUT(无即时 wire 回执)
        return [], Err(ErrorCode.INVALID_STATUS_TRANSITION, f"{nick} 局中仅可请求 SITTING_OUT(当前 {new_status})")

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
    seat_idx = _seat_of(room, nick)  # 起身后座位已腾空 → None
    events.append(
        Broadcast(
            room=work.room_name,
            msg=UserStatusChanged(
                nickname=nick, status=new_status, seat_position=seat_idx, new_here=_new_here_of(room, nick)
            ),
        )
    )
    # 该转移可能改变投票人集合(如 voter 坐出/起身退出投票)→ 重算免盲投票(rules.md ①.15)
    events += _maybe_resolve_entry_vote(work, room)
    return events, None


def _seat_of(room: Room, nick: str) -> int | None:
    # 返回 nick 占用的座位下标;未就座(大厅/观战)为 None。
    for i, s in enumerate(room.seats):
        if s is not None and s.nickname == nick:
            return i
    return None


def _new_here_of(room: Room, nick: str) -> bool | None:
    # 该 nick 座位的 new_here(下一手是否仍需付入局费,rules.md ①);未就座为 None,与 seat_position 同语义。
    seat = _seat_of(room, nick)
    return room.seats[seat].new_here if seat is not None else None  # type: ignore[union-attr]


def _player_in_hand(hand: Hand | None, nick: str) -> Player | None:
    # 返回 nick 在当前手内的 Player;不在本手(观战/坐出/两手之间)为 None。
    if hand is None:
        return None
    for p in hand.players:
        if p.nickname == nick:
            return p
    return None
