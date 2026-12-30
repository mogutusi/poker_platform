"""游戏命令路由和跨命令的房间收尾。规则只修改 Work，失败时丢弃整个副本。"""

from app.core.commands import (
    BustChoice,
    BustExpired,
    BuyIn,
    Cleanup,
    Command,
    Connect,
    Disconnect,
    ExtendNextHand,
    GrantChips,
    JoinRoom,
    LeaveRoom,
    NextHandDue,
    NextHandVote,
    OpenFreeEntryVote,
    PlayerAction,
    RabbitHunt,
    RitVote,
    SendEmote,
    SetAutoNext,
    SetBuyIn,
    SetBuyInLimits,
    SetPaused,
    SetSevenDeuce,
    SetSmallBlind,
    SetUserStatus,
    ShowCards,
    SitDown,
    StartHand,
    Timeout,
    TransferHost,
    VoteFreeEntry,
)
from app.core.domain import Work
from app.core.errors import Err, ErrorCode
from app.core.events import Broadcast
from app.core.handlers.between_hands import extend_next_hand
from app.core.handlers.host import select_host, transfer_host
from app.core.handlers.play import (
    cleanup,
    disconnect,
    leave_room,
    next_hand_due,
    next_hand_vote,
    player_action,
    refresh_next_hand,
    start_hand,
    timeout,
)
from app.core.handlers.reveal import rabbit_hunt, show_cards
from app.core.handlers.room import (
    connect,
    join_room,
    send_emote,
    set_auto_next,
    set_buy_in,
    set_buy_in_limits,
    set_paused,
    set_seven_deuce,
    set_small_blind,
)
from app.core.handlers.seating import (
    bust_choice,
    bust_expired,
    buy_in,
    grant,
    set_user_status,
    sit_down,
)
from app.core.handlers.settlement import rit_vote
from app.core.handlers.shared import ReduceResult, seat_of
from app.core.handlers.votes import open_free_entry_vote, vote_free_entry
from app.wire.server import HostChanged


_ROSTER_COMMANDS = (BuyIn, SetUserStatus, LeaveRoom, Cleanup, Disconnect, SitDown)


def reduce(work: Work, cmd: Command) -> ReduceResult:
    # 顶层:分发到 handler,再做「空房销毁」归一(动态房)。
    previous_host = work.room.host if work.room is not None else None
    events, err = _dispatch(work, cmd)
    if err is None and work.room is not None and work.room.busted:
        # 输光的人补上了筹码 / 起身 / 走了:不用再等他决定(0125)
        for nick in list(work.room.busted):
            i = seat_of(work.room, nick)
            seat_now = work.room.seats[i] if i is not None else None
            if seat_now is None or seat_now.points > 0:
                work.room.busted.pop(nick, None)
    if err is None and isinstance(cmd, _ROSTER_COMMANDS) and work.room is not None and work.room_name is not None:
        # 谁能打变了(买入 / 加了筹码 / 坐出回来 / 走了 / 掉线):两手之间的倒计时跟着开 / 收 / 刷新(0117)
        events = events + refresh_next_hand(work, work.room)
    # 空房销毁(动态房:谁都可创建 / 空则消失,见 core.md 房间生命周期):任一成功命令后,若目标房已无成员,
    # 置 work.room=None → commit 销毁该房。集中一处守「已提交的房永不为空」不变量,覆盖 LeaveRoom/Cleanup/手尾驱逐
    # 所有清空路径;在全部 mutation 之后跑、不与 evict 内部耦合。Disconnect(标 OFFLINE 留房)/ 起身(→WATCHING 留房)不清空 → 不销毁。
    if err is None and work.room is not None and work.room_name is not None:
        if not work.room.users_in_room:
            work.room = None
        else:
            # 一条命令可能一起驱逐多人。只发布最终主持，首位进房者从快照取得身份。
            host = select_host(work.room)
            work.room.host = host
            if previous_host is not None and previous_host != host:
                events.append(Broadcast(room=work.room_name, msg=HostChanged(host=host)))
    return events, err


def _dispatch(work: Work, cmd: Command) -> ReduceResult:
    # 按命令类型分发;每个 handler:先校验(返回 Err)→ 改工作副本 → 产出 events。
    match cmd:
        case JoinRoom():
            return join_room(work, cmd)
        case TransferHost():
            return transfer_host(work, cmd)
        case StartHand():
            return start_hand(work, cmd)
        case PlayerAction():
            return player_action(work, cmd)
        case Timeout():
            return timeout(work, cmd)
        case LeaveRoom():
            return leave_room(work, cmd)
        case Connect():
            return connect(work, cmd)
        case Disconnect():
            return disconnect(work, cmd)
        case Cleanup():
            return cleanup(work, cmd)
        case SetUserStatus():
            return set_user_status(work, cmd)
        case SitDown():
            return sit_down(work, cmd)
        case BuyIn():
            return buy_in(work, cmd)
        case OpenFreeEntryVote():
            return open_free_entry_vote(work, cmd)
        case VoteFreeEntry():
            return vote_free_entry(work, cmd)
        case SetSmallBlind():
            return set_small_blind(work, cmd)
        case SetBuyIn():
            return set_buy_in(work, cmd)
        case RitVote():
            return rit_vote(work, cmd)
        case SetSevenDeuce():
            return set_seven_deuce(work, cmd)
        case SetAutoNext():
            return set_auto_next(work, cmd)
        case SetPaused():
            return set_paused(work, cmd)
        case GrantChips():
            return grant(cmd)
        case NextHandVote():
            return next_hand_vote(work, cmd.origin, cmd.started_at)
        case ExtendNextHand():
            return extend_next_hand(work, cmd)
        case NextHandDue():
            return next_hand_due(work, cmd)
        case ShowCards():
            return show_cards(work, cmd)
        case RabbitHunt():
            return rabbit_hunt(work, cmd)
        case SendEmote():
            return send_emote(work, cmd)
        case SetBuyInLimits():
            return set_buy_in_limits(work, cmd)
        case BustChoice():
            return bust_choice(work, cmd)
        case BustExpired():
            return bust_expired(work, cmd)
        case _:
            # 防御性兜底:现有命令全集都有专臂,此分支不可达。仅当日后新增命令类却漏写臂时命中——
            # 归一为内部错误(工作副本被丢弃、world 不动),绝不 raise(守「helper/reduce 不抛」不变量)。
            return [], Err(ErrorCode.INTERNAL, f"reduce 无此命令的 handler:{type(cmd).__name__}")
