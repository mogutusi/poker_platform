# wire 出站协议(ServerMessage):单一事实源(治理见 docs/wire.md)。
#
# reduce 投影域状态时**直接构造**这些 Pydantic DTO 作为 Broadcast/Personal 的 msg
# (core 可 import wire DTO,见 models.md);codegen(scripts/gen_wire_ts.py)据此生成
# frontend/src/types/wire.gen.ts,前端只消费、禁手写。
#
# 隐私(wire.md 契约 #5 / core.md 不变量 3):hole_cards/deck 只在**揭示点** DTO 显式携带——
# HoleCards(Personal 私发本人)、ShowdownReveal(HandShowDown 揭示未弃牌者);其余 DTO **结构上无**
# 此字段(结构性缺位即隐私兜底,见 changes/0017)。

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

from app.core.cards import Card
from app.core.enums import HandStatus, PlayerActionType, PlayerStatus, RoomStatus, UserStatus
from app.core.errors import Err, ErrorCode


class _Frozen(BaseModel):
    # wire DTO 一律冻结:报文是投影快照,不可变、不持域活引用(守不变量 7)。
    model_config = ConfigDict(frozen=True)


class ServerMessage(_Frozen):
    """所有出站报文的基类;具体消息带 `type` 字面量构成可辨识联合(wire.md 形状 #1)。"""


# ── 嵌套值对象(无 `type`,只作消息字段)──


class PlayerView(_Frozen):
    seat_position: int  # 座位号
    nickname: str  # 占座者
    points: int  # 本手剩余可下注筹码(锁入后)
    bet_amount: int  # 本街已投入(含盲注 / 入局 post)
    status: PlayerStatus  # ACTIVE / FOLDED / ALLIN


class ShowdownReveal(_Frozen):
    seat_position: int  # 摊牌者座位
    nickname: str  # 摊牌者
    hole_cards: tuple[Card, Card]  # 隐私揭示:仅摊牌(HandShowDown)合法公开未弃牌者底牌
    best_cards: tuple[Card, ...] = ()  # 这手牌用到的 5 张(底牌 + 公共牌里挑最强的 5 张;0114,纯展示)
    hand_name: str = ""  # 这手牌叫什么,如 "Ten high straight"、"Aces full of Jacks"(0114,纯展示)
    best_cards2: tuple[Card, ...] = ()  # 发两次时第二块牌面上用到的 5 张(0115;只发一次为空)
    hand_name2: str = ""  # 发两次时第二块牌面上的牌型名(0115)


class NickAmount(_Frozen):
    nickname: str  # 收款者
    amount: int  # 金额(赢得 / 退还)


class SeatStack(_Frozen):
    seat_position: int  # 座位号(信息性;客户端更新以 nickname 为键,座位号跨手会易主,见 0105)
    nickname: str  # 占座者
    points: int  # 结算后的座位筹码(Player.points 还回 Seat 之后的值,与手牌记录 final_points 同源)


class FreeEntryVoteView(_Frozen):
    # 进行中免盲投票的公开态(与 FreeEntryVoteUpdated 三字段同义同源,由同一个 core 投影算出)。
    # 存在的理由:重连/顶替只发 StateSnapshot,不重发 FreeEntryVoteUpdated,面板会凭空消失(BUG-9)。
    candidates: tuple[str, ...]  # 受这次入局盲影响的 new_here 玩家(通过则免费入局)
    voters: tuple[str, ...]  # 合格投票人 nick(已入局且 READY_TO_PLAY);**每次实时重算**,不是开票时的快照
    approvals: tuple[str, ...]  # 当前已 approve 的投票人(只算仍合格的)


class SeatView(_Frozen):
    seat_position: int  # 座位号
    nickname: str  # 占座者
    status: UserStatus  # 该占座者在房状态(SITTING_IN/READY_TO_PLAY/PLAYING/SITTING_OUT/OFFLINE)
    points: int  # 当前可用筹码:在手时=本手剩余 Player.points,不在手时=Seat.points(seats 为「筹码后手」单一源)
    new_here: bool  # 下一手是否需付盲入局(防躲盲;见 rules.md ①)


# ── 出站消息(各带 `type` 字面量;字段平铺、snake_case、强类型)──


class HandStarted(ServerMessage):
    type: Literal["hand_started"] = "hand_started"
    hand_id: str | None = None
    turn_id: str | None  # 与 acting_position 同步，无人行动时为 null
    hand_seq: int  # 本手房内单调标识(= room.hand_seq)
    button_position: int  # 本手庄家座位
    small_blind: int  # 小盲额
    big_blind: int  # 大盲额(= 2×小盲)
    players: tuple[PlayerView, ...]  # 行动序座位快照([0]=SB、[1]=BB);不含底牌
    acting_position: int | None  # players 下标:preflop 首行动者;无人可行动为 None
    pot: int  # 开局即时总底池(contributed + 各人本街 bet_amount,开局即盲注之和)
    last_bet: int  # 本街需跟到的额度(开局 = 大盲)
    min_raise_to: int  # 自愿加注的合法下限(本街目标总额,rules.md ②);all-in 不受此限


class HoleCards(ServerMessage):
    type: Literal["hole_cards"] = "hole_cards"
    cards: tuple[Card, Card]  # 隐私:仅 Personal 私发本人,不进 Broadcast/日志/落库


class HandStatusChanged(ServerMessage):
    # 携本街完整下注态(不止 status/board):客户端单条即对齐,无须自己推「换街了所以清零」。
    # 那条推断在 preflop 上是错的——开局这条 status=PRE_FLOP 紧跟 HandStarted 而盲注**已经下了**
    # (见 0087:客户端照推断清零,Call 因此整轮 preflop 发的都是 bet(0),被 ILLEGAL_ACTION 拒)。
    type: Literal["hand_status_changed"] = "hand_status_changed"
    status: HandStatus  # 当前街(开局为 PRE_FLOP)
    board: tuple[Card, ...]  # 已发公共牌;PRE_FLOP 为空,逐街追加
    last_bet: int  # 本街需跟到的额度(新街为 0;开局 PRE_FLOP 为大盲)
    min_raise_to: int  # 本街自愿加注的合法下限(rules.md ②);all-in 不受此限
    players: tuple[PlayerView, ...]  # 本街起点的在手玩家快照(bet_amount 已按本街计;不含底牌)


class PlayerActed(ServerMessage):
    type: Literal["player_acted"] = "player_acted"
    turn_id: str | None  # 动作生效后的下一回合
    hand_status: HandStatus  # 换街时下一回合必须等对应的公共牌到达
    seat_position: int  # 行动者座位
    nickname: str  # 行动者
    action: PlayerActionType  # FOLD / CHECK / BET
    bet_amount: int  # 行动后本人本街投入(快照于街结算清零前)
    points: int  # 行动后本人剩余筹码
    status: PlayerStatus  # 行动后本人状态(ACTIVE / FOLDED / ALLIN)
    last_bet: int  # 推进后本街需跟到的额度(进新街为 0)
    min_raise_to: int  # 推进后自愿加注的合法下限(rules.md ②;加注重开会抬高它);all-in 不受此限
    pot: int  # 推进后总底池(contributed + 各人本街 bet_amount)
    acting_position: int | None  # 推进后下一行动者(players 下标);手牌结束为 None


class HandShowDown(ServerMessage):
    type: Literal["hand_show_down"] = "hand_show_down"
    board: tuple[Card, ...]  # 完整 5 张公共牌
    reveals: tuple[ShowdownReveal, ...]  # 仅含两张都公开的玩家。普通摊牌从首亮者起按顺时针排列。
    first_to_show: str | None = None  # 首亮者昵称。全下同时亮牌时为空。
    second_board: tuple[Card, ...] = ()  # 发两次时的第二块完整牌面(0115;只发一次为空)
    # 每块牌面上牌力最大的人(0120,纯展示:高亮赢的那 5 张用;平手可能多人)。只算亮出来的人里比,
    # 不等于谁分到多少钱(边池另算,见 HandEnded)。发两次时 board_winners2 是第二块的。
    board_winners: tuple[str, ...] = ()
    board_winners2: tuple[str, ...] = ()


class HandEnded(ServerMessage):
    type: Literal["hand_ended"] = "hand_ended"
    winnings: tuple[NickAmount, ...]  # 各赢家从子池赢得
    refunds: tuple[NickAmount, ...]  # 未叫注退还(及退化无主池退回)
    # 本手全部参与者结算后的座位筹码(含本手离桌者——他们的 UserLeft 在同批随后到达并释放座位)。
    # 没有它,结算后的座位筹码在 wire 上无承载,客户端要么显示入座时的旧值、要么自己拿
    # winnings/refunds 去加——后者是复算结算的记账(前端不变量 1 禁止,BUG-20)。
    stacks: tuple[SeatStack, ...]


class UserStatusChanged(ServerMessage):
    type: Literal["user_status_changed"] = "user_status_changed"
    nickname: str  # 状态变更者
    status: UserStatus  # 新 UserStatus(如 OFFLINE / SITTING_OUT / READY_TO_PLAY)
    seat_position: int | None  # 占座者的座位号;未就座(大厅/观战)为 None
    new_here: bool | None  # 该座位下一手是否仍需付入局费(防躲盲,见 rules.md ①);未就座为 None,与 seat_position 同语义
    sitting_out_next: bool = False  # 仅本人私发的局中暂离确认置 True，本手状态仍为 PLAYING


class UserJoined(ServerMessage):
    type: Literal["user_joined"] = "user_joined"
    nickname: str  # 新进房者(进房即 WATCHING 观战;Broadcast 给全房,见 lobby.md)


class UserLeft(ServerMessage):
    type: Literal["user_left"] = "user_left"
    nickname: str  # 离房者;Broadcast 给留下者、Personal 回执给本人(见 connection.md/lobby.md)
    seat_position: int | None  # 离开时释放的座位号;未就座者为 None


class PlayerBoughtIn(ServerMessage):
    type: Literal["player_bought_in"] = "player_bought_in"
    nickname: str  # 买入者
    seat_position: int  # 充值的座位号
    amount: int  # 本次从全局积分转入的额度
    seat_points: int  # 买入后座位的可用筹码(快照)


class TopUpStatus(ServerMessage):
    """只发给本人。预约中不改变账户、座位或在手玩家的筹码。"""
    type: Literal["top_up_status"] = "top_up_status"
    hand_id: str
    version: int
    status: Literal["scheduled", "cancelled", "applied", "skipped"]
    amount: int
    requested: int
    reason: str


class RitView(_Frozen):
    # 进行中的「发两次」征求(0115):要表态的人、已同意的人、窗口秒数。重连靠 StateSnapshot 带上它。
    players: tuple[str, ...]
    agreed: tuple[str, ...]
    timeout_s: int


class RitOffered(ServerMessage):
    # 全下后、公共牌还没发完:问仍在局的人要不要发两次(0115)。全员同意才发两次;任一不同意或超时 → 发一次。
    type: Literal["rit_offered"] = "rit_offered"
    players: tuple[str, ...]  # 要表态的人
    timeout_s: int  # 表态窗口秒数


class RitVoted(ServerMessage):
    type: Literal["rit_voted"] = "rit_voted"
    nickname: str
    agree: bool


class RitResolved(ServerMessage):
    type: Literal["rit_resolved"] = "rit_resolved"
    twice: bool  # True = 发两次;False = 只发一次(有人不同意或超时)


class SevenDeuceBounty(ServerMessage):
    # 7-2 奖励(0115):拿 7-2 赢下底池的人亮牌,其余每位发到牌的人付 2 个大盲(筹码不够就付到 0)。
    type: Literal["seven_deuce_bounty"] = "seven_deuce_bounty"
    nickname: str  # 拿奖励的人
    hole_cards: tuple[Card, Card]  # 他的 7-2(领奖必须亮牌)
    per_player: int  # 每人该付多少(2 个大盲)
    payers: tuple["NickAmount", ...]  # 实际谁付了多少
    total: int


class ChipRequestOpened(ServerMessage):
    # 大厅或牌桌内的积分申请。私发给在线的筹码管理员和申请人本人。
    type: Literal["chip_request_opened"] = "chip_request_opened"
    id: int
    nickname: str
    amount: int


class ChipRequestClosed(ServerMessage):
    # 已发放、拒绝或本人撤回。批准时只在实际发放事务成功后推送。
    type: Literal["chip_request_closed"] = "chip_request_closed"
    id: int
    nickname: str
    amount: int
    outcome: Literal["approved", "rejected", "cancelled"]
    by: str = ""  # 谁处理的(管理员 / 本人)


class EmoteShown(ServerMessage):
    # 有人发了表情(0126):全房广播,前端在他座位上放几秒。
    type: Literal["emote_shown"] = "emote_shown"
    nickname: str
    emote: str


class BustedPrompt(ServerMessage):
    # 你输光了(0125,只发给本人):补筹码 / 观战 / 离开,seconds 秒内不选就自动起身观战。
    type: Literal["busted_prompt"] = "busted_prompt"
    seconds: int
    adding: bool = False


class NextHandCountdown(ServerMessage):
    # 两手之间的倒计时(0117)。remaining_ms 是服务器发出这条时还剩多少(客户端按本地时钟往下数,不怕两边钟不准)。
    # active=False = 倒计时取消了(人不够)。votes 里的人点了「下一手」;eligible 全点了就立刻开。
    type: Literal["next_hand_countdown"] = "next_hand_countdown"
    active: bool = True
    remaining_ms: int = 0
    votes: tuple[str, ...] = ()
    eligible: tuple[str, ...] = ()


class RabbitHunted(ServerMessage):
    # 兔子牌(0118):有人点了「兔子牌」,把这手没发出来的公共牌亮给全桌看。board 是这手已发的,cards 是本来会发的。
    type: Literal["rabbit_hunted"] = "rabbit_hunted"
    nickname: str
    board: tuple[Card, ...] = ()
    cards: tuple[Card, ...] = ()


class CardsShown(ServerMessage):
    # 有人亮了底牌(0116):两手之间主动亮,可以只亮一张。没亮的那张为 null。
    type: Literal["cards_shown"] = "cards_shown"
    nickname: str
    seat_position: int | None = None
    left: Card | None = None
    right: Card | None = None


class HostChanged(ServerMessage):
    type: Literal["host_changed"] = "host_changed"
    host: str


class TablePauseChanged(ServerMessage):
    type: Literal["table_pause_changed"] = "table_pause_changed"
    paused: bool  # 只暂停新开手牌，当前手照常进行


class RoomConfigChanged(ServerMessage):
    # 主持人改房规后广播给全房，旧准备状态失效。
    # 携完整当前配置快照(不止改动项)——客户端无需累积、单条即对齐;房配不落库(storage.md),重启回 gameconfig 缺省。
    type: Literal["room_config_changed"] = "room_config_changed"
    config_version: int = 0
    small_blind: int  # 当前小盲额
    big_blind: int  # 当前大盲额(= 2×小盲,派生非存储)
    buy_in: int  # 当前房间默认买入额
    seven_deuce: bool = False  # 7-2 奖励开着没(0115)
    auto_next: bool = True  # 两手之间倒计时自动开下一手开着没(0117)
    buy_in_min: int = 1  # 买入限制(0128)
    buy_in_max: int = 1_000_000_000


class StateSnapshot(ServerMessage):
    # 进房/重连私发(Personal):一次性对齐整桌当前态。逐收件人构造——your_hole_cards 仅自己的底牌,
    # 在手玩家投影为 players(PlayerView 结构上无 hole_cards ⇒ 他人底牌不泄露,见 wire.md 隐私)。
    type: Literal["state_snapshot"] = "state_snapshot"
    hand_id: str | None = None
    top_up_amount: int = 0
    top_up_version: int = 0
    host: str
    paused: bool = False
    config_version: int = 0
    require_manual_start: bool = False
    turn_id: str | None
    # shell 发送快照时向 Timer 查询剩余时间，不传机器本地的单调时钟值。
    remaining_ms: int | None = None  # 行动和发两次共用一个时钟
    next_hand: NextHandCountdown | None = None
    bust_remaining_ms: int | None = None  # 只给本人
    bust_adding: bool = False
    sitting_out_next: bool = False  # 仅收件人自己的本手结束后暂离意图
    room: str  # 房间名
    max_seats: int  # 座位总数(渲染空位:seats 只列已占座,各带 seat_position)
    button_position: int  # 庄家座位
    small_blind: int  # 小盲额
    big_blind: int  # 大盲额(= 2×小盲)
    buy_in: int  # 房间默认买入额(重连也能拿到当前值;SetBuyIn 改后随快照对齐,见 changes/0043)
    buy_in_min: int = 1  # 买入限制(0128):空座买入下限
    buy_in_max: int = 1_000_000_000  # 首次或输光后的买入上限
    room_status: RoomStatus  # PENDING_START / HAND_STARTED
    seats: tuple[SeatView, ...]  # 仅已占座位(各带 seat_position;空座由 max_seats 推)
    watchers: tuple[str, ...]  # 在房观战者(无座位)nick
    hand_status: HandStatus | None  # 进行中手牌的街;无手为 None
    board: tuple[Card, ...]  # 已发公共牌;无手为空
    pot: int  # 总底池(contributed + 各人本街 bet_amount);无手为 0
    last_bet: int  # 本街需跟到的额度;无手为 0
    min_raise_to: int  # 自愿加注的合法下限(rules.md ②);无手为 0;all-in 不受此限
    acting_position: int | None  # players 下标:当前行动者;无手/无人可行动为 None
    players: tuple[PlayerView, ...]  # 行动序在手玩家(不含底牌);无手为空
    your_hole_cards: tuple[Card, Card] | None  # 收件人自己的底牌(仅其在手时);他人底牌结构性缺位
    free_entry_vote: FreeEntryVoteView | None  # 进行中的免盲投票公开态;没有投票为 None(BUG-9:重连不重发投票事件)
    seven_deuce: bool = False  # 7-2 奖励开着没(0115)
    auto_next: bool = True  # 两手之间倒计时自动开下一手开着没(0117)
    action_timeout: int = 45  # 行动倒计时秒数(客户端画时钟)
    rit: RitView | None = None  # 进行中的「发两次」征求(0115);没在问为 None


class DMDelivered(ServerMessage):
    # 私信投递给收件人(messaging.md §私信):在线实时投 / 登录补收(0040)均用此形,前端按 msg_id 去重对齐。
    type: Literal["dm_delivered"] = "dm_delivered"
    msg_id: str  # 私信幂等键(= DMWrite.dedupe_key);前端去重 / 引用 / 跨实时与补收对齐
    from_nick: str  # 发件人(发件连接绑定身份,不信报文自报)
    text: str  # 私信正文;结构上无 hole_cards/deck(脱敏红线)
    created_at: datetime  # 服务端盖墙钟(展示时间 + 未读/已读比较键,见 messaging.md / db.md);JSON 序列化为 ISO 串


class DMUndelivered(ServerMessage):
    # 私信投递硬失败回发件人——仅「对端根本不存在」这种错(messaging.md §私信)。离线不算:落库未读、登录补收。
    type: Literal["dm_undelivered"] = "dm_undelivered"
    to_nick: str  # 投递失败的目标昵称;前端据它把该条外发标失败


class DMRead(ServerMessage):
    # 已读回执回发件人(messaging.md §私信):「reader 把我发给 ta 的消息读到了 read_through」。在线实时 / 登录补收(0040)同形。
    type: Literal["dm_read"] = "dm_read"
    reader_nick: str  # 把消息读到 read_through 的人(= 原收件人)
    read_through: datetime  # 对方已读到此刻为止(含);JSON 序列化为 ISO 串


class FreeEntryVoteUpdated(ServerMessage):
    type: Literal["free_entry_vote_updated"] = "free_entry_vote_updated"
    candidates: tuple[str, ...]  # 受这次入局盲影响的 new_here 玩家(通过则免费入局)
    voters: tuple[str, ...]  # 合格投票人 nick(已入局且 READY_TO_PLAY;全票通过才免)
    approvals: tuple[str, ...]  # 当前已 approve 的投票人(开票为空,逐票累加)


class FreeEntryVoteClosed(ServerMessage):
    type: Literal["free_entry_vote_closed"] = "free_entry_vote_closed"
    passed: bool  # True=全票通过、False=被否决 / 失败
    waived: tuple[str, ...]  # 通过时本手免费入局的玩家快照;失败为空


class ErrorMessage(ServerMessage):
    type: Literal["error"] = "error"
    rejected_turn_id: str | None = None  # 只解锁对应回合，其他操作被拒不影响待确认的行动
    rejected_buy_in: bool = False
    rejected_sit_out: bool = False  # 暂离或回桌请求被拒
    code: ErrorCode  # 机器可读码;前端据它映射本地化文案(wire.md 契约 #6:只回 code)
    detail: str = ""  # 开发上下文(谁/哪个座位/什么状态),非面向玩家文案;供日志/调试,前端按 code 渲染

    @classmethod
    def from_err(
        cls, err: Err, *, rejected_turn_id: str | None = None,
        rejected_buy_in: bool = False, rejected_sit_out: bool = False,
    ) -> "ErrorMessage":
        # Err(core 内部信封)→ ErrorMessage(wire 报文);转换缝在 wire(见 error.md/wire.md)
        return cls(
            code=err.code, detail=err.detail, rejected_turn_id=rejected_turn_id,
            rejected_buy_in=rejected_buy_in, rejected_sit_out=rejected_sit_out,
        )


# codegen 注册表(scripts/gen_wire_ts.py 据此生成 ServerMessage 可辨识联合);新增消息须登记。
SERVER_MESSAGES: tuple[type[ServerMessage], ...] = (
    HandStarted,
    HoleCards,
    HandStatusChanged,
    PlayerActed,
    HandShowDown,
    HandEnded,
    UserStatusChanged,
    UserJoined,
    UserLeft,
    PlayerBoughtIn,
    TopUpStatus,
    HostChanged,
    TablePauseChanged,
    RoomConfigChanged,
    StateSnapshot,
    DMDelivered,
    DMUndelivered,
    DMRead,
    FreeEntryVoteUpdated,
    FreeEntryVoteClosed,
    RitOffered,
    RitVoted,
    RitResolved,
    SevenDeuceBounty,
    ChipRequestOpened,
    ChipRequestClosed,
    CardsShown,
    NextHandCountdown,
    BustedPrompt,
    EmoteShown,
    RabbitHunted,
    ErrorMessage,
)
