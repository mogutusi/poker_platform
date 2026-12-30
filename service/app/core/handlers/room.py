"""进房、连接恢复、快照和房间配置。"""

from app.core.commands import (
    Connect,
    JoinRoom,
    SendEmote,
    SetAutoNext,
    SetBuyIn,
    SetBuyInLimits,
    SetPaused,
    SetSevenDeuce,
    SetSmallBlind,
)
from app.core.domain import Player, Room, UserState, Work
from app.core.enums import RoomStatus, UserStatus
from app.core.errors import Err, ErrorCode
from app.core.events import Broadcast, Event, Personal
from app.core.handlers.between_hands import cancel_next_hand, next_eligible
from app.core.handlers.host import require_host, select_host
from app.core.handlers.play import refresh_next_hand
from app.core.handlers.shared import (
    ReduceResult,
    board_cards,
    new_here_of,
    player_views,
    pot_total,
    seat_of,
)
from app.core.handlers.votes import entry_vote_view, maybe_resolve_entry_vote
from app.core.rules import betting, blinds
from app.core.turn import hand_key, turn_id
from app.wire.server import (
    EmoteShown,
    NextHandCountdown,
    RitView,
    RoomConfigChanged,
    SeatView,
    StateSnapshot,
    TablePauseChanged,
    UserJoined,
    UserStatusChanged,
)


def connect(work: Work, cmd: Connect) -> ReduceResult:
    # 接入大厅(连接绑 nick,不绑房间)。三类:
    #   ① 纯大厅(不在 world.users)→ core 无事(进房 + 载入积分走 JoinRoom,lobby.md / user.md);
    #   ② 在房 + OFFLINE → 重连:按 world 真相恢复在线状态 + 广播 UserStatusChanged + 私发 StateSnapshot 对齐;
    #   ③ 在房 + 在线 → 顶替再连(新 ws 接管旧连接,旧连接静默退、未投 Disconnect,故 world 仍记其在线):
    #      只私发 StateSnapshot 让新连接对齐桌面;状态未变 → 不改不广播(对他人无信息变化,connection.md 顶替「用户无感」)。
    # 大厅复用同一条连接进回同房时也会走 ③。按收件人重发快照，不重置回合或计时器。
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
    # 重新计入下一手名单。同一倒计时只刷新参与人，不延长原截止时间。
    timer_events = refresh_next_hand(work, room) if restored == UserStatus.SITTING_IN else []
    snap = _state_snapshot(room, work.room_name, for_nick=nick)
    changed = UserStatusChanged(
        nickname=nick, status=restored, seat_position=seat_of(room, nick), new_here=new_here_of(room, nick)
    )
    return [Broadcast(room=work.room_name, msg=changed), *timer_events, Personal(nick=nick, msg=snap)], None


def _reconnect_status(room: Room, nick: str) -> UserStatus:
    # 重连保留坐出选择:在进行中手牌(是其 Player)→ PLAYING;
    # 有座但不在手 → SITTING_IN(需重新 ready);无座 → WATCHING。皆是合法 OFFLINE→* 转移(见 enums)。
    if room.hand is not None and any(p.nickname == nick for p in room.hand.players):
        return UserStatus.PLAYING
    pos = seat_of(room, nick)
    if pos is not None:
        seat = room.seats[pos]
        assert seat is not None
        return UserStatus.SITTING_OUT if seat.offline_sitting_out else UserStatus.SITTING_IN
    return UserStatus.WATCHING


# ── 进房(JoinRoom)── lobby.md / user.md:大厅 → 房间,装入 world.users 为 WATCHING + 私发快照
def join_room(work: Work, cmd: JoinRoom) -> ReduceResult:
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
        return [], Err(ErrorCode.ALREADY_IN_ROOM, f"{nick} 已在房间 {work.users.read(nick).room},先 LeaveRoom")
    room = work.room
    if room is None:  # 房不存在 → 建房(需 shell 带 create 配置;越界由 gameconfig Field 兜)。检在单房间约束之后,失败不建房。
        if cmd.create is None:
            return [], Err(ErrorCode.NO_SUCH_ROOM, f"无此房间 {cmd.room} 且无建房配置")
        room = Room(
            seats=[None] * cmd.create.seats,
            small_blind=cmd.create.small_blind,
            buy_in=cmd.create.buy_in,
            action_timeout=cmd.create.action_timeout,
            rit_timeout=cmd.create.rit_timeout,
            next_hand_delay=cmd.create.next_hand_delay,
            next_hand_default=cmd.create.next_hand_delay,
            buy_in_min=cmd.create.buy_in_min,
            buy_in_max=cmd.create.buy_in_max,
        )
        work.room = room  # 装入工作副本 → commit 插入 world.rooms(storage.md)
    # ROOM_FULL 暂不强制(v1:不限观战;座位可用性由 SitDown 的 SEAT_TAKEN 兜,见 lobby.md / changes/0022)
    work.users.add(UserState(uid=cmd.uid, nickname=nick, points=cmd.loaded, room=room_name))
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
        eligible = tuple(next_eligible(room))
        countdown = room.next_hand
        return StateSnapshot(
            host=select_host(room), paused=room.paused, config_version=room.config_version,
            require_manual_start=room.require_manual_start,
            turn_id=None,
            next_hand=NextHandCountdown(
                eligible=eligible, votes=tuple(n for n in eligible if n in countdown.votes)
            ) if countdown is not None else None,
            room=room_name, max_seats=len(room.seats), button_position=room.button_position,
            small_blind=room.small_blind, big_blind=big_blind, buy_in=room.buy_in, room_status=room.status,
            buy_in_min=room.buy_in_min, buy_in_max=room.buy_in_max,
            seats=seats, watchers=watchers, hand_status=None, board=(), pot=0,
            last_bet=0, min_raise_to=0,  # 无手可下注
            acting_position=None, players=(), your_hole_cards=None,
            free_entry_vote=entry_vote_view(room),
            seven_deuce=room.seven_deuce, action_timeout=room.action_timeout,
            auto_next=room.next_hand_delay > 0,
        )
    players = player_views(hand)
    viewer = in_hand.get(for_nick)
    return StateSnapshot(
        host=select_host(room), paused=room.paused, config_version=room.config_version,
        turn_id=turn_id(room_name, hand), hand_id=hand_key(room_name, hand),
        top_up_amount=viewer.top_up_amount if viewer else 0,
        top_up_version=viewer.top_up_version if viewer else 0,
        room=room_name, max_seats=len(room.seats), button_position=room.button_position,
        small_blind=room.small_blind, big_blind=big_blind, buy_in=room.buy_in, room_status=room.status,
        buy_in_min=room.buy_in_min, buy_in_max=room.buy_in_max,
        seats=seats, watchers=watchers, hand_status=hand.status, board=tuple(board_cards(hand)),
        pot=pot_total(hand), last_bet=hand.last_bet,
        min_raise_to=betting.min_raise_target(hand, big_blind),
        acting_position=hand.acting_position, players=players, your_hole_cards=viewer.hole_cards if viewer else None,
        sitting_out_next=for_nick in room.sitting_out_next,
        free_entry_vote=entry_vote_view(room),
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


# ── 表情(SendEmote,0126)── 坐着的人才能发，全房广播
def send_emote(work: Work, cmd: SendEmote) -> ReduceResult:
    room = work.room
    nick = cmd.origin
    if room is None or nick is None or nick not in room.users_in_room:
        return [], Err(ErrorCode.NOT_IN_ROOM, f"{nick} 不在任何房间,无法发表情")
    if seat_of(room, nick) is None:
        return [], Err(ErrorCode.NOT_YOUR_SEAT, "坐下才能发表情")
    event = Broadcast(room=work.room_name, msg=EmoteShown(nickname=nick, emote=cmd.emote))
    # Receiver 已校验表情是否存在及速率。中途入座或坐出者没有参与发牌，不计数。
    hand = room.hand
    if hand is not None and any(p.nickname == nick for p in hand.players):
        uid = work.users.read(nick).uid
        hand.emotes[uid] = hand.emotes.get(uid, 0) + 1
        counts = hand.emote_counts.setdefault(uid, {})
        counts[cmd.emote] = counts.get(cmd.emote, 0) + 1
    return [event], None


def set_paused(work: Work, cmd: SetPaused) -> ReduceResult:
    # 暂停只管下一手，不改房规版本、玩家的准备状态和本手的行动计时器。
    room = work.room
    if room is None or cmd.origin is None or cmd.origin not in room.users_in_room:
        return [], Err(ErrorCode.NOT_IN_ROOM, "不在房间内")
    if err := require_host(room, cmd.origin):
        return [], err
    if room.paused == cmd.paused:
        return [], None
    room.paused = cmd.paused
    events: list[Event] = [Broadcast(room=work.room_name, msg=TablePauseChanged(paused=room.paused))]
    events += cancel_next_hand(work, room) if room.paused else refresh_next_hand(work, room)
    return events, None


# 五项设置共用主持身份和局间校验。shell 先检查数值范围，core 按命令实际执行时的房态裁定。
def _room_config_guards(room: Room | None, nick: str | None) -> Err | None:
    if room is None or nick is None or nick not in room.users_in_room:
        return Err(ErrorCode.NOT_IN_ROOM, f"{nick} 不在任何房间")
    if room.status is not RoomStatus.PENDING_START or room.hand is not None:
        return Err(ErrorCode.HAND_IN_PROGRESS, "手牌进行中不能改房间参数(改盲会污染本手已锁入的下注)")
    return require_host(room, nick)


def _room_config_changed(work: Work, room: Room) -> ReduceResult:
    # 规则变更后，旧 Ready 和已经排队的旧倒计时都不能启动新一手。
    room.config_version += 1
    room.require_manual_start = True
    big_blind = blinds.BIG_BLIND_MULTIPLE * room.small_blind
    msg = RoomConfigChanged(
        config_version=room.config_version,
        small_blind=room.small_blind,
        big_blind=big_blind,
        buy_in=room.buy_in,
        seven_deuce=room.seven_deuce,
        auto_next=room.next_hand_delay > 0,
        buy_in_min=room.buy_in_min,
        buy_in_max=room.buy_in_max,
    )
    events: list[Event] = [Broadcast(room=work.room_name, msg=msg)]
    events += cancel_next_hand(work, room)
    for i, seat in enumerate(room.seats):
        if seat is None or room.users_in_room.get(seat.nickname) is not UserStatus.READY_TO_PLAY:
            continue
        room.users_in_room[seat.nickname] = UserStatus.SITTING_IN
        changed = UserStatusChanged(
            nickname=seat.nickname, status=UserStatus.SITTING_IN, seat_position=i, new_here=seat.new_here,
        )
        events.append(Broadcast(room=work.room_name, msg=changed))
    if room.entry_vote is not None:
        # 保留原候选，已投的票针对旧房规，不能由下一位重新准备的人触发通过。
        room.entry_vote.approvals.clear()
        events.extend(maybe_resolve_entry_vote(work, room))
    return events, None


def set_small_blind(work: Work, cmd: SetSmallBlind) -> ReduceResult:
    room = work.room
    nick = cmd.origin
    err = _room_config_guards(room, nick)
    if err is not None:
        return [], err
    assert room is not None  # 守卫已排除 None(供类型收窄)
    if cmd.amount <= 0:  # 结构兜底(shell 已按 gameconfig.MIN/MAX_SMALL_BLIND 防过;core 自保不信外部)
        return [], Err(ErrorCode.INVALID_SMALL_BLIND, f"小盲额须为正(amount={cmd.amount})")
    if room.small_blind == cmd.amount:
        return [], None
    room.small_blind = cmd.amount
    return _room_config_changed(work, room)


def set_buy_in(work: Work, cmd: SetBuyIn) -> ReduceResult:
    room = work.room
    nick = cmd.origin
    err = _room_config_guards(room, nick)
    if err is not None:
        return [], err
    assert room is not None
    if cmd.amount <= 0:  # 结构兜底
        return [], Err(ErrorCode.INVALID_BUY_IN, f"买入额须为正(amount={cmd.amount})")
    # 默认买入得在这桌的买入限制里(0128;限制本身可在房间设置里改,见 set_buy_in_limits)
    if not (room.buy_in_min <= cmd.amount <= room.buy_in_max):
        return [], Err(ErrorCode.INVALID_BUY_IN, f"默认买入须在 {room.buy_in_min}–{room.buy_in_max} 之间")
    if room.buy_in == cmd.amount:
        return [], None
    room.buy_in = cmd.amount
    return _room_config_changed(work, room)


def set_buy_in_limits(work: Work, cmd: SetBuyInLimits) -> ReduceResult:
    # 改完房间默认买入夹进新区间。
    room = work.room
    err = _room_config_guards(room, cmd.origin)
    if err is not None:
        return [], err
    assert room is not None
    if not (0 < cmd.buy_in_min <= cmd.buy_in_max):  # 结构兜底(shell 已防)
        return [], Err(ErrorCode.INVALID_BUY_IN, f"买入限制无效:{cmd.buy_in_min}–{cmd.buy_in_max}")
    if (room.buy_in_min, room.buy_in_max) == (cmd.buy_in_min, cmd.buy_in_max):
        return [], None
    room.buy_in_min, room.buy_in_max = cmd.buy_in_min, cmd.buy_in_max
    room.buy_in = min(max(room.buy_in, room.buy_in_min), room.buy_in_max)
    return _room_config_changed(work, room)


def set_seven_deuce(work: Work, cmd: SetSevenDeuce) -> ReduceResult:
    room = work.room
    err = _room_config_guards(room, cmd.origin)
    if err is not None:
        return [], err
    assert room is not None
    if room.seven_deuce == cmd.enabled:
        return [], None
    room.seven_deuce = cmd.enabled
    return _room_config_changed(work, room)


def set_auto_next(work: Work, cmd: SetAutoNext) -> ReduceResult:
    room = work.room
    err = _room_config_guards(room, cmd.origin)
    if err is not None:
        return [], err
    assert room is not None
    if (room.next_hand_delay > 0) == cmd.enabled:
        return [], None
    room.next_hand_delay = (room.next_hand_default or 15) if cmd.enabled else 0
    return _room_config_changed(work, room)
