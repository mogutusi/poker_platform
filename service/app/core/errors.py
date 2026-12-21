from dataclasses import dataclass
from enum import StrEnum


class ErrorCode(StrEnum):
    INTERNAL = "INTERNAL"  # 未预期 bug;reduce 抛异常被 GameLoop 归一
    NO_SUCH_ROOM = "NO_SUCH_ROOM"  # JoinRoom 目标房不存在
    ROOM_FULL = "ROOM_FULL"  # JoinRoom 满座
    ALREADY_IN_ROOM = "ALREADY_IN_ROOM"  # 单房间约束:已在别房
    NOT_IN_ROOM = "NOT_IN_ROOM"  # 命令要求先在房间内
    SEAT_TAKEN = "SEAT_TAKEN"  # SitDown/BuyIn 到已占用座位
    NOT_YOUR_SEAT = "NOT_YOUR_SEAT"  # 操作了不属于自己的座位
    INVALID_STATUS_TRANSITION = "INVALID_STATUS_TRANSITION"  # 不在 USER_STATUS_TRANSITIONS 表
    INSUFFICIENT_POINTS = "INSUFFICIENT_POINTS"  # 买入超过全局积分余额
    NO_RIT_VOTE = "NO_RIT_VOTE"  # 现在没有在问「发两次」,或你不在要表态的人里(0115)
    NOT_ADMIN = "NOT_ADMIN"  # 只有管理员账号能加筹码(0115)
    INVALID_AMOUNT = "INVALID_AMOUNT"  # 加筹码额度非法(0115)
    NO_SUCH_PLAYER = "NO_SUCH_PLAYER"  # 加筹码对象不在这个房间(0115)
    CHIP_REQUEST_PENDING = "CHIP_REQUEST_PENDING"  # 已经有一张待批的加筹码申请(0116)
    NO_SUCH_REQUEST = "NO_SUCH_REQUEST"  # 没有这张申请(已批 / 已拒 / 已撤)(0116)
    NOTHING_TO_SHOW = "NOTHING_TO_SHOW"  # 没有可亮的牌(不在上一手里,或这手已经开始)(0116)
    NO_RABBIT = "NO_RABBIT"  # 没有兔子牌可看(公共牌已发满 / 新一手已开始)(0118)
    TABLE_CLOSED = "TABLE_CLOSED"  # 只开一张桌(0116):别的房名进不去
    INVALID_BUY_IN = "INVALID_BUY_IN"  # 买入额非法(≤0 由 reduce 兜;SetBuyIn 上下限由 shell 按 gameconfig.MIN/MAX_BUY_IN 防护,见 config.md)
    INVALID_SMALL_BLIND = "INVALID_SMALL_BLIND"  # 小盲额非法(≤0 由 reduce 兜;上下限由 shell 按 gameconfig.MIN/MAX_SMALL_BLIND 防护,见 config.md)
    HAND_IN_PROGRESS = "HAND_IN_PROGRESS"  # 手牌进行中不可执行该操作
    NO_HAND = "NO_HAND"  # 该操作需要进行中的手牌
    NOT_YOUR_TURN = "NOT_YOUR_TURN"  # PlayerAction 非当前行动者发起
    ILLEGAL_ACTION = "ILLEGAL_ACTION"  # 动作违反下注规则(rules.md ②)
    NOT_ENOUGH_PLAYERS = "NOT_ENOUGH_PLAYERS"  # StartHand 时在局 ready 玩家 < 2
    NOT_READY = "NOT_READY"  # 该操作要求发起人 READY_TO_PLAY(如 StartHand 发起人)
    NO_VOTE_IN_PROGRESS = "NO_VOTE_IN_PROGRESS"  # VoteFreeEntry 时无进行中投票
    NOT_A_VOTER = "NOT_A_VOTER"  # 非合格投票人却投票
    CANNOT_OPEN_VOTE = "CANNOT_OPEN_VOTE"  # OpenFreeEntryVote 时无 new_here 候选或无合格投票人(rules.md ①)
    INVALID_MESSAGE = "INVALID_MESSAGE"  # 帧非法 JSON / 未知 type / 字段不合法(含房聊/私信空文本);Receiver 解析/防护层直接回发(见 error.md)
    MESSAGE_TOO_LONG = "MESSAGE_TOO_LONG"  # 房聊/私信文本超 *_MAX_TEXT_LEN;Receiver 文本防护拒(messaging.md)
    RATE_LIMITED = "RATE_LIMITED"  # 发送过频被令牌桶限速;Receiver 防护拒(messaging.md 契约 4)
    CANNOT_DM_SELF = "CANNOT_DM_SELF"  # 私信目标 = 发件人自己;shell DM 路由拒(messaging.md §私信)


@dataclass(frozen=True, slots=True)
class Err:
    code: ErrorCode  # 机器可读码;前端据它映射 UI/文案
    detail: str = ""  # 给人看的上下文(谁、哪个座位、什么状态)
