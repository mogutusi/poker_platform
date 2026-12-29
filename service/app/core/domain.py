from dataclasses import dataclass, field, replace
from datetime import datetime

from app.core.cards import Card
from app.core.enums import HandStatus, PlayerStatus, RoomStatus, UserStatus
from app.core.room_limits import validate_seat_count


@dataclass(frozen=True)
class UserState:
    uid: int  # 不可变账号主键(= User.id);落库/记录按它,不按可变的 nickname
    nickname: str  # 可变显示名;也是 world.users 的键(只能在大厅改)
    points: int  # 可用账户余额，资金事务提交后发布
    room: str  # 当前房间;恒有值——大厅用户只活在 ConnectionManager,不进 world.users


@dataclass
class Player:
    nickname: str  # 本手内的身份
    seat_position: int  # 占用的 Room.seats 下标
    points: int  # 本手剩余筹码(可下注额)
    status: PlayerStatus = PlayerStatus.ACTIVE  # ACTIVE / FOLDED / ALLIN
    bet_amount: int = 0  # 本街已投入;街结束并入 contributed 并清零
    has_acted: bool = False  # 本街是否已自愿行动;街开始/被加注重开时置 False
    hole_cards: tuple[Card, Card] | None = None  # 缺省保密，手尾记入个人明细，按亮牌规则公开
    # 仅本人可见，随本手一起销毁。取消后也递增版本，避免旧请求重放。
    top_up_amount: int = 0
    top_up_version: int = 0


@dataclass
class Hand:
    status: HandStatus  # 当前街(PRE_FLOP..ENDING)
    players: list[Player]  # 行动顺序:[0]=小盲、[1]=大盲(两人局 [0]=庄=小盲)
    seq: int  # 等于开局时 room.hand_seq，与开局时间、房名共同确定一手牌
    start_time: datetime  # shell 盖入的墙钟;core 只存不读(不据墙钟分支)
    acting_position: int | None = None  # players[acting_position] = 当前行动者
    last_bet: int = 0  # 本街需跟到的额度
    last_raise_size: int = 0  # 最近一次加注的增量,供 min-raise
    deck: list[Card] = field(default_factory=list)  # 隐私:未发的牌堆
    contributed: dict[str, int] = field(default_factory=dict)  # nick → 本手累计投入
    flop: tuple[Card, Card, Card] | None = None  # 前 3 张公共牌;None = 未发
    turn: Card | None = None  # 第 4 张公共牌;None = 未发
    river: Card | None = None  # 第 5 张公共牌;None = 未发
    epoch: int = 0  # 每次行动推进/街切换自增;Timeout staleness 判据
    vpip: set[str] = field(default_factory=set)  # 翻牌前**自愿**往池里放过钱的人(跟注/加注;盲注不算),供统计
    showed: set[str] = field(default_factory=set)  # 打到摊牌的玩家，包括最后盖牌的人。实际公开的牌由 shown 记录。
    # 动作流水用于统计和判定河牌首亮者，内容为 (街, 昵称, fold/check/call/bet/raise, 本街目标额)。
    log: list[tuple[str, str, str, int]] = field(default_factory=list)
    # 复核资料只进手尾记录，不向其他玩家投影。时间由 shell 传入，规则在开局时冻结。
    rules: dict[str, int | bool] = field(default_factory=dict)
    decisions: list[dict[str, int | str]] = field(default_factory=list)
    emotes: dict[int, int] = field(default_factory=dict)  # 仅参与本手的 UID，记录已接受的表情广播次数
    emote_counts: dict[int, dict[str, int]] = field(default_factory=dict)  # UID → 表情 ID → 本手次数
    # 发两次(0115):全下后、公共牌没发完时向仍在局的人征求同意。None = 没在问;否则 = 要表态的人。
    rit_pending: set[str] | None = None
    rit_yes: set[str] = field(default_factory=set)  # 已同意的人;等于 rit_pending 即发两次
    rit_base: int = 0  # 征求时已发的公共牌张数:第二轮只补发其后的牌
    # 昵称 → 公开的底牌位置 (0 左 / 1 右)。普通摊牌首亮者和赢家自动亮，全下摊牌时所有未弃牌者亮。
    shown: dict[str, set[int]] = field(default_factory=dict)
    # 单挑中途亮过哪一张(0120):亮过一次就锁定这一张,收回后只能再亮同一张,不能换另一张(免得前后亮出两张)
    show_locked: dict[str, int] = field(default_factory=dict)


@dataclass
class NextHand:
    # 两手之间的倒计时(0117)
    token: int
    votes: set[str] = field(default_factory=set)  # 点了「下一手」的人


@dataclass
class LastHand:
    # 上一手结束时留下的东西(0116):谁拿着什么底牌、已经亮了哪几张,供两手之间的「亮牌」用。
    record_key: str  # 这手的手牌记录键(HandRecordWrite.dedupe_key):补亮的牌要记到这手上
    holes: dict[str, tuple[Card, Card]]
    seats: dict[str, int]
    uids: dict[str, int]
    shown: dict[str, set[int]]
    # 兔子牌(0118):这手没发出来的公共牌(牌堆接下来那几张,不烧牌所以就是本来会发的);公共牌发满了为空
    rabbit: list[Card] = field(default_factory=list)
    rabbit_hunted: bool = False
    board: list[Card] = field(default_factory=list)  # 这手已发的公共牌(兔子牌接在它后面)


@dataclass
class Seat:
    nickname: str  # 占座者
    points: int  # 不在手牌时桌上可用筹码
    in_game_points: int = 0  # 手牌进行中锁进 Hand 的本金(快照,用于结算/记录)
    new_here: bool = True  # 上一手未参与;入局需付盲即玩 / 等大盲
    wait_for_big_blind: bool = False  # 选「等大盲免费入局」而非「付盲即玩」(wire 标志)
    offline_sitting_out: bool = False  # 保留断线前已坐出或本手后坐出的选择


@dataclass
class EntryVote:
    candidates: frozenset[str]  # 开票时冻结的 new_here 候选;同意只针对这批人——后来就座者不蹭、原候选离场则票失对象(rules.md ①)
    approvals: set[str] = field(default_factory=set)  # 已 approve 的投票人 nick
    rejected: bool = False  # 任一 reject 即失败


@dataclass(frozen=True)
class BustWindow:
    token: int
    adding: bool = False  # 已选择补码，不能通过重发或重连再次延长时限


@dataclass
class Room:
    seats: list[Seat | None]  # 按建房配置定长，None 为空座
    small_blind: int  # 小盲额;大盲 = 2 * small_blind
    buy_in: int  # 本房默认买入额
    # 空座或输光后按房间范围重新买入。有筹码的座位只能补到全桌最高。
    buy_in_min: int = 1
    buy_in_max: int = 1_000_000_000
    users_in_room: dict[str, UserStatus] = field(default_factory=dict)  # 在房 nick → 状态机
    host: str | None = None  # 非空房恰好一位主持人。房内不能改昵称，离房即交接。
    config_version: int = 0  # Ready 只对玩家看到的那一版房规生效
    require_manual_start: bool = False  # 改规则后需重新准备并开局一次，才能恢复自动下一手
    paused: bool = False  # 暂停开局，不改自动开局设置或当前手牌
    hand: Hand | None = None  # 当前手牌;两手之间为 None
    status: RoomStatus = RoomStatus.PENDING_START  # PENDING_START / HAND_STARTED
    button_position: int = 0  # 庄家座位号
    hand_seq: int = 0  # 房间内手牌单调计数
    entry_vote: EntryVote | None = None  # 进行中的免盲投票
    waive_entry_for: set[str] = field(default_factory=set)  # 快照:下一手免费入局的 new_here 集合
    leaving: set[str] = field(default_factory=set)  # 局中 LeaveRoom/Cleanup 已标记、待手尾结算后驱逐
    sitting_out_next: set[str] = field(default_factory=set)  # 局中请求 SITTING_OUT、延到手尾生效(留房、下手不发)
    seven_deuce: bool = False  # 7-2 奖励(0115):拿 7-2 赢下底池,其余每位发到牌的人付 2 个大盲
    # 两手之间的倒计时(0117):None = 没在倒计时;否则 token + 已点「下一手」的人。0 秒 = 关掉(测试 / 旧行为)
    next_hand: "NextHand | None" = None
    next_hand_token: int = 0
    next_hand_delay: int = 0  # 每手结束后等几秒开下一手(0 = 关);房间设置「自动开下一手」开关改它
    # 输光了的人。补上筹码 / 起身 / 离开就删掉。
    busted: dict[str, BustWindow] = field(default_factory=dict)
    bust_token: int = 0
    next_hand_default: int = 0  # 建房时 shell 从 gameconfig 盖的秒数(线上 15):开关打开时用它
    last_hand: "LastHand | None" = None  # 上一手的底牌(0116):两手之间玩家可以选择亮牌;新一手开始清掉
    action_timeout: int = 45  # 行动倒计时秒数(建房时 shell 从 gameconfig 盖;客户端画时钟用)
    rit_timeout: int = 12  # 发两次表态窗口秒数(同上)

    def __post_init__(self) -> None:
        validate_seat_count(len(self.seats))


@dataclass
class World:
    rooms: dict[str, Room] = field(default_factory=dict)  # 房间名 → Room
    users: dict[str, UserState] = field(default_factory=dict)  # nick → UserState(仅在房用户)


class UserChanges:
    """每条命令的用户读写视图。共享不可变的原值，只有写入的用户才创建新值。"""

    def __init__(self, users: dict[str, UserState]) -> None:
        self._base = users
        self._changes: dict[str, UserState | None] = {}  # None 表示删除

    def get(self, nick: str) -> UserState | None:
        if nick in self._changes:
            return self._changes[nick]
        return self._base.get(nick)

    def __contains__(self, nick: str) -> bool:
        return self.get(nick) is not None

    def read(self, nick: str) -> UserState:
        user = self.get(nick)
        if user is None:
            raise KeyError(nick)
        return user

    def write(self, nick: str, *, points: int) -> UserState:
        # 在房期间 uid、昵称和房名不变，只有积分可变。
        user = replace(self.read(nick), points=points)
        self._changes[nick] = user
        return user

    def add(self, user: UserState) -> None:
        if user.nickname in self:
            raise ValueError("user already present")
        self._changes[user.nickname] = user

    def remove(self, nick: str) -> None:
        if nick not in self:
            raise KeyError(nick)
        self._changes[nick] = None

    def apply_to(self, users: dict[str, UserState]) -> None:
        for nick, user in self._changes.items():
            if user is None:
                users.pop(nick, None)
            else:
                users[nick] = user


@dataclass
class Work:
    # reduce 的工作副本:目标房深拷贝 + 按用户暂存的变更。成功 commit、失败丢弃。
    # 类型属 core(reduce 的操作面);构造/落定由 shell/world 的 checkout/commit 负责(见 storage.md)。
    room_name: str | None  # 目标房键(None = 纯大厅命令,无房)
    room: Room | None  # 目标房深拷贝;None = world 中无此房(reduce 可新建)
    users: UserChanges
    processed_at: datetime | None = None  # 本条命令开始处理时的服务器墙钟
