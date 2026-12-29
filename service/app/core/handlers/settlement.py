"""摊牌、发两次、边池和手尾结算。"""

from app.core.cards import Card, CardRank
from app.core.commands import RitVote
from app.core.deck import BOARD_CARDS, best_hand, evaluate
from app.core.domain import Hand, LastHand, Room, Work
from app.core.enums import HandStatus, PlayerStatus, RoomStatus, UserStatus
from app.core.errors import Err, ErrorCode
from app.core.events import Broadcast, ClearAction, Event, Persist, Personal, TurnChanged
from app.core.handlers.between_hands import open_next_hand
from app.core.handlers.seating import apply_top_ups, evict, prompt_busted
from app.core.handlers.shared import (
    RIT_TIMER_NICK,
    ReduceResult,
    board_cards,
    by_nick,
    run_out_board,
    shown_str,
)
from app.core.records import HandRecordWrite, ParticipantWrite
from app.core.rules import blinds, sidepot
from app.core.turn import hand_key
from app.wire.server import (
    HandEnded,
    HandShowDown,
    NickAmount,
    RitOffered,
    RitResolved,
    RitVoted,
    SeatStack,
    SevenDeuceBounty,
    ShowdownReveal,
    UserStatusChanged,
)


def _first_to_show(hand: Hand, room: Room, reveals: list[ShowdownReveal]) -> ShowdownReveal | None:
    # 此处已排除无人跟注和全下。收街会清零下注额，按成功行动流水找河牌最后一次抬高下注的人。
    for street, nick, action, _ in reversed(hand.log):
        if street != HandStatus.RIVER.value:
            break
        if action in ("bet", "raise"):
            # 若下注者在多人局中主动退桌并自动弃牌，不翻其底牌，也不强迫跟注者替他亮牌。
            return next((r for r in reveals if r.nickname == nick), None)
    # 河牌全过。跳过空座和已弃牌者，庄家本人排最后，单挑时大盲先亮。
    return min(reveals, key=lambda r: (r.seat_position - room.button_position - 1) % len(room.seats))


def settle_and_end(work: Work, hand: Hand, *, reveal: bool, twice: bool = False) -> list[Event]:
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
        run_out_board(hand)  # 补齐未发公共牌(已满则幂等);摊牌需完整 5 张
        board = board_cards(hand)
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
        by_nick(hand, nick).points += amount  # 赢得 + 退还进本手剩余筹码,随后由 finalize 还回座位

    if reveal:
        all_in = any(p.status is PlayerStatus.ALLIN for p in live)
        first = None if all_in else _first_to_show(hand, room, reveals)
        if first is not None:
            reveals.sort(key=lambda r: (r.seat_position - first.seat_position) % len(room.seats))
        winners = {n for n, a in payout.winnings.items() if a > 0}
        for r in reveals:
            if all_in or r is first or r.nickname in winners:
                hand.shown[r.nickname] = {0, 1}
        events.append(
            Broadcast(
                room=work.room_name,
                msg=HandShowDown(
                    board=tuple(board),
                    # 主动亮过一张的跟注者可能仍在 shown 中，不得把另一张也发出去。
                    reveals=tuple(r for r in reveals if hand.shown.get(r.nickname) == {0, 1}),
                    first_to_show=first.nickname if first is not None else None,
                    second_board=tuple(board2),
                    board_winners=_best_of(strength, hand.shown),
                    board_winners2=_best_of(strength2, hand.shown) if twice else (),
                ),
            )
        )

    events += _seven_deuce_bounty(work, hand, payout)  # 在 finalize 之前:奖励也进座位筹码与手牌记录

    departing = {p.nickname for p in hand.players} & set(room.leaving)  # 取在 finalize 清空 leaving 之前
    events += _finalize_hand(work, hand, payout, board2)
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
        winner = by_nick(hand, nick)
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
def offer_rit(work: Work, hand: Hand) -> list[Event]:
    # 全下、公共牌没发完:停下来问仍在局的人要不要发两次。窗口用 Timer 计(占位行动者 RIT_TIMER_NICK)。
    room = work.room
    assert room is not None and work.room_name is not None
    live = [p.nickname for p in hand.players if p.status is not PlayerStatus.FOLDED]
    hand.rit_pending = set(live)
    hand.rit_yes = set()
    hand.rit_base = len(board_cards(hand))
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


def rit_vote(work: Work, cmd: RitVote) -> ReduceResult:
    room = work.room
    hand = room.hand if room is not None else None
    nick = cmd.origin
    if hand is None or hand.rit_pending is None or nick not in hand.rit_pending:
        return [], Err(ErrorCode.NO_RIT_VOTE, f"{nick} 现在不用表态发两次")
    events: list[Event] = [Broadcast(room=work.room_name, msg=RitVoted(nickname=nick, agree=cmd.agree))]
    if work.processed_at and (not cmd.agree or nick not in hand.rit_yes):
        hand.decisions.append(dict(at=work.processed_at.isoformat(), uid=work.users.read(nick).uid,
                                   action="rit_yes" if cmd.agree else "rit_no", reason="player"))
    if not cmd.agree:
        return events + resolve_rit(work, hand, twice=False), None  # 任一人不同意 → 立刻只发一次
    hand.rit_yes.add(nick)
    if hand.rit_yes >= hand.rit_pending:
        return events + resolve_rit(work, hand, twice=True), None
    return events, None


def resolve_rit(work: Work, hand: Hand, *, twice: bool) -> list[Event]:
    hand.rit_pending = None
    return [Broadcast(room=work.room_name, msg=RitResolved(twice=twice))] + settle_and_end(
        work, hand, reveal=True, twice=twice
    )


def _settlement_copies_for_departing(events: list[Event], departing: set[str]) -> list[Event]:
    # 给「本手参与者 ∩ 本手末尾被驱逐者」补一份结算结果的私发(BUG-10)。
    #
    # 为什么必须补:Broadcast 的收件人由 dispatch 在 **commit 之后**按 users_in_room 解析,而离场者
    # 在同一条 reduce 里已被 evict 移出成员表 —— 等到派发时他已不在名单上,于是投了一整个底池的人
    # 看不到它是怎么分的。**把 evict 挪到广播之后没有用**:dispatch 对整批事件用的是同一份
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


def _finalize_hand(work: Work, hand: Hand, payout: sidepot.Payout, board2: list[Card]) -> list[Event]:
    # 收尾:各 Player.points 还回 Seat、清锁筹、PLAYING→SITTING_IN/SITTING_OUT;产 HandEnded + Persist;
    # 最后驱逐本手 leaving(座位此时已含还回的剩余栈/赢得);ClearAction 停行动倒计时。
    assert work.room_name is not None
    room = work.room
    assert room is not None
    participants: list[ParticipantWrite] = []
    settled_status: list[tuple[str, int, UserStatus, bool]] = []  # 手尾状态转移(带 new_here),逐个广播(见下)
    stacks: list[SeatStack] = []  # 结算后的座位筹码,随 HandEnded 上 wire(BUG-20):与 final_points 同循环同源
    for p in hand.players:
        s = room.seats[p.seat_position]
        assert s is not None
        initial = s.in_game_points  # 开局锁入快照
        s.points += p.points  # p.points 已含赢得 / 退还
        s.in_game_points = 0
        final = s.points
        # 含本手离桌者(与 participants 同集合):他们的 UserLeft 在同批随后到达并释放座位,顺序无害
        stacks.append(SeatStack(seat_position=p.seat_position, nickname=p.nickname, points=s.points))
        # 手牌记录含全部参与者(离桌者也参与了本手)
        uid = work.users.read(p.nickname).uid
        participants.append(
            ParticipantWrite(
                uid=uid,
                initial_points=initial,
                final_points=final,
                seat_position=p.seat_position,
                hole_cards="".join(c.to_treys() for c in p.hole_cards) if p.hole_cards else None,
                vpip=p.nickname in hand.vpip,
                showed=p.nickname in hand.showed,
                shown=shown_str(p.hole_cards, hand.shown.get(p.nickname, set())),
                emotes=hand.emotes.get(uid, 0),
                emote_counts=tuple(sorted(hand.emote_counts.get(uid, {}).items())),
            )
        )
        # UserStatus 收尾:离桌者状态不动(随后 evict 移除);局中请求坐出者转 SITTING_OUT;其余 PLAYING→SITTING_IN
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
        dedupe_key=hand_key(work.room_name, hand),
        room=work.room_name,  # denormalized 供 HandRecord.room 列过滤(work.room_name 已在函数顶 assert 非 None)
        start_time=hand.start_time,
        final_pot=sum(pot.amount for pot in payout.pots),
        participants=tuple(participants),
        rules=hand.rules,
        decisions=tuple(hand.decisions),
        settlement={
            "second_board": "".join(c.to_treys() for c in board2),
            "pots": [{"amount": pot.amount, "eligible": [work.users.read(n).uid for n in pot.eligible]}
                     for pot in payout.pots],
            "players": [
                dict(uid=part.uid, initial=part.initial_points, final=part.final_points,
                     contributed=hand.contributed.get(p.nickname, 0),
                     winnings=payout.winnings.get(p.nickname, 0), refund=payout.refunds.get(p.nickname, 0),
                     bounty=part.final_points - part.initial_points + hand.contributed.get(p.nickname, 0)
                            - payout.total.get(p.nickname, 0))
                for p, part in zip(hand.players, participants, strict=True)
            ],
        },
        board="".join(c.to_treys() for c in board_cards(hand)),
        button_position=room.button_position,
        big_blind=blinds.BIG_BLIND_MULTIPLE * room.small_blind,
        actions=tuple(
            (street, work.users.read(nick).uid, kind, amount)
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
        uids={p.nickname: work.users.read(p.nickname).uid for p in hand.players},
        shown={n: set(ix) for n, ix in hand.shown.items()},
        # 兔子牌:公共牌没发满就结束了 → 牌堆接下来那几张就是本来会发的(不烧牌)
        rabbit=list(hand.deck[: max(0, BOARD_CARDS - len(board_cards(hand)))]),
        board=list(board_cards(hand)),
    )
    hand.status = HandStatus.ENDING
    hand.acting_position = None
    room.hand = None
    room.status = RoomStatus.PENDING_START

    events: list[Event] = [Broadcast(room=work.room_name, msg=ended), Persist(payload=record)]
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
        events += evict(work, room, nick)
    room.leaving = set()
    room.sitting_out_next = set()
    # 手牌盈亏、7-2 奖励和离桌退款已固定。补码单列买入，和本手共用一次事务。
    events += apply_top_ups(work, hand)
    events += open_next_hand(work, room)
    events += prompt_busted(work, room, {p.nickname for p in hand.players})
    events.append(ClearAction(room=work.room_name))
    return events
