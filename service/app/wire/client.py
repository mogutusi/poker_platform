# wire 入站协议(ClientMessage):单一事实源(治理见 docs/wire.md)。
#
# 每条报文 1:1 映射成一个 core Command(系统命令 Timeout/Cleanup/Connect/Disconnect 无报文,由 shell 产生)。
# 身份不进报文(wire.md 形状 #5):Receiver 收帧后由 to_command 盖 origin=会话 nick;墙钟由 shell 盖 now
# (core 不读钟,见 commands.StartHand.started_at)。字段名对齐 core 命令,使映射平凡(见 changes/0017)。

from datetime import datetime
from typing import Annotated, Literal, Union

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, TypeAdapter

from app.core import commands
from app.core.commands import Command
from app.core.enums import PlayerActionType, UserStatus
from app.core.room_name import validate_room_name

RoomName = Annotated[str, AfterValidator(validate_room_name)]


class ClientMessage(BaseModel):
    """所有入站报文的基类;具体报文带 `type` 字面量构成可辨识联合(wire.md 形状 #1)。"""

    model_config = ConfigDict(frozen=True)


class SitDown(ClientMessage):
    type: Literal["sit_down"] = "sit_down"
    seat: int  # 要入座的座位号
    wait_for_big_blind: bool = False  # 入局方式:True=等大盲免费、False=付盲即玩(默认,见 rules.md ①)


class BuyIn(ClientMessage):
    type: Literal["buy_in"] = "buy_in"
    expected_points: int = Field(default=0, ge=0, strict=True)
    seat: int = Field(strict=True)
    amount: int = Field(strict=True)  # 有手牌标识时，0 表示撤销本手预约
    after_hand_id: str | None = Field(default=None, min_length=1, max_length=128)
    top_up_version: int = Field(default=0, ge=0, strict=True)


class SetUserStatus(ClientMessage):
    type: Literal["set_user_status"] = "set_user_status"
    status: UserStatus  # 请求的新状态
    seat: int | None = None  # 涉及就座时的目标座位
    config_version: int = Field(default=0, ge=0, strict=True)
    cancel_sit_out: bool = Field(default=False, strict=True)


class TransferHost(ClientMessage):
    type: Literal["transfer_host"] = "transfer_host"
    target: str = Field(min_length=1, max_length=50)


class SetSmallBlind(ClientMessage):
    type: Literal["set_small_blind"] = "set_small_blind"
    amount: int  # 新小盲额，主持人在两手之间修改


class SetBuyIn(ClientMessage):
    type: Literal["set_buy_in"] = "set_buy_in"
    amount: int  # 新房间默认买入额


class LeaveRoom(ClientMessage):
    type: Literal["leave_room"] = "leave_room"
    # 无参数:退房目标房由 world.users[origin].room 推定(身份不进报文)


class StartHand(ClientMessage):
    type: Literal["start_hand"] = "start_hand"
    seat: int  # 发起人座位(started_at 由 shell 盖、deck 生产恒空,皆不进报文)


class PlayerAction(ClientMessage):
    type: Literal["player_action"] = "player_action"
    turn_id: str = Field(min_length=1)  # 原样回传 hand_started / player_acted / state_snapshot 的值
    action: PlayerActionType  # FOLD / CHECK / BET
    bet_amount: int | None = None  # 本街目标总额(BET 时必填;数值合法性由 core betting 校验)


class OpenFreeEntryVote(ClientMessage):
    type: Literal["open_free_entry_vote"] = "open_free_entry_vote"
    # 无参数:为当前 new_here 玩家开一次免盲投票(候选/投票人由房间状态推定,见 rules.md ①)


class VoteFreeEntry(ClientMessage):
    type: Literal["vote_free_entry"] = "vote_free_entry"
    approve: bool  # 该投票人对免盲的表态(全票 approve 才免;任一 reject 即失败)


class JoinRoom(ClientMessage):
    type: Literal["join_room"] = "join_room"
    room: RoomName  # GameLoop 按入队顺序读取账户。


class DirectMessage(ClientMessage):
    type: Literal["direct_message"] = "direct_message"
    to_nick: str  # 收件人昵称(shell 解析 uid + 在线判断;不存在→DMUndelivered);发件人身份不进报文,取连接 nick
    text: str  # 私信正文(非空/长度/限速由 shell 防护;不含 hole_cards/deck);走 shell 路由不进 reduce(见 changes/0038)


class DMMarkRead(ClientMessage):
    type: Literal["dm_mark_read"] = "dm_mark_read"
    peer_nick: str  # 对端昵称(把和 ta 的会话标读;读者身份不进报文,取连接 nick);不存在→error
    read_through: datetime  # 读到此刻为止(含);客户端回传(源自收到的 DMDelivered.created_at);走 shell 路由(见 changes/0039)


class RitVote(ClientMessage):
    type: Literal["rit_vote"] = "rit_vote"
    agree: bool  # 全下后对「发两次」的表态(0115)


class SetSevenDeuce(ClientMessage):
    type: Literal["set_seven_deuce"] = "set_seven_deuce"
    enabled: bool  # 主持人局间设置 7-2 奖励


class SetAutoNext(ClientMessage):
    type: Literal["set_auto_next"] = "set_auto_next"
    enabled: bool  # 主持人局间设置自动下一手


class SetPaused(ClientMessage):
    type: Literal["set_paused"] = "set_paused"
    paused: bool = Field(strict=True)


class NextHandVote(ClientMessage):
    # 「下一手」(0117):该打的人全点了就立刻开。
    type: Literal["next_hand_vote"] = "next_hand_vote"


class ExtendNextHand(ClientMessage):
    # 「+10 秒」(0117)。
    type: Literal["extend_next_hand"] = "extend_next_hand"


class BustChoice(ClientMessage):
    # 输光后的选择(0125):add = 要补筹码(多等一会儿),watch = 起身观战。离开牌桌用 leave_room。
    type: Literal["bust_choice"] = "bust_choice"
    choice: Literal["add", "watch"]


class SetBuyInLimits(ClientMessage):
    # 买入限制(0128):房间设置里改。空座买入在 [buy_in_min, buy_in_max];补码后桌上不超过 buy_in_max。
    # 主持人局间设置买入范围。下限 ≤ 上限由 shell 防护，房间默认买入随之夹进新区间。
    type: Literal["set_buy_in_limits"] = "set_buy_in_limits"
    buy_in_min: int
    buy_in_max: int


class SendEmote(ClientMessage):
    model_config = ConfigDict(extra="forbid")  # 房内仅发送表情 ID，拒绝附加文本或自报身份。
    # 发表情(0126):emote 是表情 id(内置白名单或已上传的公共表情，进入牌局队列前检查)。
    type: Literal["send_emote"] = "send_emote"
    emote: str = Field(pattern=r"^[a-z0-9_-]{1,32}$")


class RabbitHunt(ClientMessage):
    # 兔子牌(0118):看看这手没发出来的公共牌。
    type: Literal["rabbit_hunt"] = "rabbit_hunt"


class ShowCards(ClientMessage):
    # 两手之间亮牌(0116):0 = 左,1 = 右;[0, 1] 全亮。不想亮(盖牌)就什么都不发。
    type: Literal["show_cards"] = "show_cards"
    cards: tuple[int, ...]


# codegen 注册表 + parse 可辨识联合的成员(scripts/gen_wire_ts.py 据此生成);新增报文须登记。
CLIENT_MESSAGES: tuple[type[ClientMessage], ...] = (
    SitDown,
    BuyIn,
    SetUserStatus,
    SetSmallBlind,
    SetBuyIn,
    LeaveRoom,
    StartHand,
    PlayerAction,
    OpenFreeEntryVote,
    VoteFreeEntry,
    JoinRoom,
    DirectMessage,
    DMMarkRead,
    RitVote,
    SetSevenDeuce,
    SetAutoNext,
    SetPaused,
    TransferHost,
    NextHandVote,
    ExtendNextHand,
    ShowCards,
    RabbitHunt,
    BustChoice,
    SendEmote,
    SetBuyInLimits,
)

_ClientMessageUnion = Annotated[
    Union[
        SitDown, BuyIn, SetUserStatus, TransferHost, SetSmallBlind, SetBuyIn, LeaveRoom, StartHand, PlayerAction, OpenFreeEntryVote, VoteFreeEntry, JoinRoom, DirectMessage, DMMarkRead, RitVote, SetSevenDeuce, SetAutoNext, SetPaused, NextHandVote, ExtendNextHand, ShowCards, RabbitHunt, BustChoice, SendEmote, SetBuyInLimits
    ],
    Field(discriminator="type"),
]
_ADAPTER: TypeAdapter[ClientMessage] = TypeAdapter(_ClientMessageUnion)


def parse(data: str | bytes) -> ClientMessage:
    # 解析入站帧载荷(明文 JSON)为 ClientMessage;非法 type/字段由 Pydantic 抛 ValidationError,
    # 调用方(Receiver)兜成 ErrorMessage(见 wire.md / connection.md)。
    return _ADAPTER.validate_json(data)


def to_command(msg: ClientMessage, origin: str, now: datetime) -> Command:
    # ClientMessage → Command:盖 origin(会话身份,不信报文)+ now(shell 墙钟,仅 StartHand 用)。
    match msg:
        case SitDown():
            return commands.SitDown(origin=origin, seat=msg.seat, wait_for_big_blind=msg.wait_for_big_blind)
        case BuyIn():
            return commands.BuyIn(
                origin=origin, seat=msg.seat, amount=msg.amount, expected_points=msg.expected_points,
                after_hand_id=msg.after_hand_id, top_up_version=msg.top_up_version,
            )
        case SetUserStatus():
            return commands.SetUserStatus(
                origin=origin, status=msg.status, seat=msg.seat,
                config_version=msg.config_version, cancel_sit_out=msg.cancel_sit_out,
            )
        case TransferHost():
            return commands.TransferHost(origin=origin, target=msg.target)
        case SetSmallBlind():
            # 纯映射;实际收发路径里 Receiver 先在 `_guard_room_config` 按 gameconfig 上下限防护(0043),
            # 不经此分支。保留作通用映射 + 协议直测;reduce `_set_small_blind` 仍兜 ≤0 + 授权/时机。
            return commands.SetSmallBlind(origin=origin, amount=msg.amount)
        case SetBuyIn():
            return commands.SetBuyIn(origin=origin, amount=msg.amount)
        case LeaveRoom():
            return commands.LeaveRoom(origin=origin)
        case StartHand():
            return commands.StartHand(origin=origin, seat=msg.seat, started_at=now)
        case PlayerAction():
            return commands.PlayerAction(origin=origin, turn_id=msg.turn_id, action=msg.action, bet_amount=msg.bet_amount)
        case OpenFreeEntryVote():
            return commands.OpenFreeEntryVote(origin=origin)
        case VoteFreeEntry():
            return commands.VoteFreeEntry(origin=origin, approve=msg.approve)
        case JoinRoom():
            # JoinRoom 需 DB 富化 uid/loaded(身份/积分不进报文),由 Receiver 异步读 DB 构造,不经此(见 changes/0030 决策 1)。
            raise AssertionError("JoinRoom 须由 Receiver 经 DB 富化构造,不走 to_command")
        case DirectMessage():
            # 私信走 shell 路由(messaging.md §私信):解析 uid + 落库 DMWrite + 在线投 DMDelivered,不进 reduce(见 changes/0038)。
            raise AssertionError("DirectMessage 走 shell 路由,不走 to_command")
        case DMMarkRead():
            # 标记已读走 shell 路由(messaging.md §私信):put 已读游标 + 在线回执 DMRead,不进 reduce(见 changes/0039)。
            raise AssertionError("DMMarkRead 走 shell 路由,不走 to_command")
        case RitVote():
            return commands.RitVote(origin=origin, agree=msg.agree)
        case SetSevenDeuce():
            return commands.SetSevenDeuce(origin=origin, enabled=msg.enabled)
        case SetAutoNext():
            return commands.SetAutoNext(origin=origin, enabled=msg.enabled)
        case SetPaused():
            return commands.SetPaused(origin=origin, paused=msg.paused)
        case NextHandVote():
            return commands.NextHandVote(origin=origin, started_at=now)
        case ExtendNextHand():
            return commands.ExtendNextHand(origin=origin)
        case BustChoice():
            return commands.BustChoice(origin=origin, choice=msg.choice)
        case SetBuyInLimits():
            # 真实路径先过 Receiver 的 _guard_room_config(下限 ≤ 上限、正数);这里是通用映射
            return commands.SetBuyInLimits(origin=origin, buy_in_min=msg.buy_in_min, buy_in_max=msg.buy_in_max)
        case SendEmote():
            # 真实路径先过 Receiver 的表情限速和目录检查;这里是通用映射
            return commands.SendEmote(origin=origin, emote=msg.emote)
        case RabbitHunt():
            return commands.RabbitHunt(origin=origin)
        case ShowCards():
            return commands.ShowCards(origin=origin, cards=tuple(msg.cards))
    raise AssertionError(f"unmapped client message: {type(msg).__name__}")  # 不可达:CLIENT_MESSAGES 穷尽
