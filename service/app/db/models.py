# SQLModel ORM，Alembic 迁移的事实源。余额和牌谱走 Ledger，私信和补亮走延迟写回。
# 参与者详情和逐手统计含私牌。改模型 → 新迁移见 docs/db-migrations.md。

from datetime import datetime
from typing import Optional

from sqlalchemy import BigInteger, CheckConstraint, Column, DateTime, Index, LargeBinary, Text, text
from sqlmodel import Field, SQLModel

from app.media_config import MEDIA_STORAGE_CEILING


class User(SQLModel, table=True):
    # 账号:uid = 不可变主键(= UserState.uid;记录/积分按它,不按可变 nickname)。
    id: Optional[int] = Field(default=None, primary_key=True)  # uid;自增主键
    nickname: str = Field(max_length=50, unique=True, index=True)  # 可变显示名(仅大厅可改)
    points: int = Field(default=0)  # 可用账户余额，桌上余额另存于 TableBalance
    # 国密鉴权列(P5,changes/0056;双钥轮换扩列 changes/0066)。均可空:既有行记 NULL = 未启用登录
    # (name 唯一 → 不能给常量 server_default 回填,故走可空)。这些列纯 DB/shell 鉴权字段,不进
    # world/UserState(auth.md/user.md 红线);脱敏红线:hash_password/k_cur/k_prev 不进日志。
    name: Optional[str] = Field(default=None, max_length=15, unique=True, index=True)  # 登录账号(不可变,唯一;登录按它查 + 选 K_user)
    hash_password: Optional[str] = Field(default=None, max_length=128)  # 密码哈希 "salt$rounds$digest"(0053 格式;salt/轮数已内嵌,无需另列)
    # K_user 双钥(auth.md §K_user 定期轮换):当前钥 + 上一把(宽限期内仍可登录);登录先试 k_cur 再试 k_prev。
    # *_until 一律 epoch 秒(float)——auth 全链时基是 float(SessionStore/now()/blob.ts),免 DateTime 在 sqlite 丢 tz 之坑。
    k_cur: Optional[str] = Field(default=None, max_length=64)  # 当前 SM4 密钥(hex,16B=32hex;解登录 blob 用;0056 的 k_user 重命名而来)
    k_cur_ver: Optional[int] = Field(default=None)  # 当前钥版本号(首发=1,轮换 +1);管理员记账用,不进登录协议(changes/0066 决策 1)
    k_cur_until: Optional[float] = Field(default=None)  # 当前钥「到期应轮换」时刻(epoch 秒);轮换任务挑 <=now 的轮换;NULL=不排程(dev 种子行);登录不查它(免 cron 迟跑锁死全员,changes/0066 决策 2)
    k_prev: Optional[str] = Field(default=None, max_length=64)  # 上一把 SM4 密钥(hex);宽限期内仍可登录(附 rotate 提示),给「还没换新钥的人」缓冲
    k_prev_ver: Optional[int] = Field(default=None)  # 上一把的版本号(= 轮换前的 k_cur_ver)
    k_prev_until: Optional[float] = Field(default=None)  # 旧钥宽限截止(epoch 秒);登录查它:过期即拒(这是真正的安全边界)


class DeploymentState(SQLModel, table=True):
    __table_args__ = (
        CheckConstraint("id = 1", name="ck_deployment_singleton"),
        CheckConstraint("mode IN ('trial','live')", name="ck_deployment_mode"),
    )
    id: int = Field(default=1, primary_key=True, sa_column_kwargs={"autoincrement": False})
    mode: str = Field(max_length=8)
    initial_points: int


class RecoveryBinding(SQLModel, table=True):
    """每个库一条身份记录。目录标记原子发布后才可确认绑定。"""
    __table_args__ = (CheckConstraint("id = 1", name="ck_recoverybinding_singleton"),)
    id: int = Field(default=1, primary_key=True, sa_column_kwargs={"autoincrement": False})
    database_uuid: str = Field(max_length=36)
    bound: bool = False


class AccountAction(SQLModel, table=True):
    """服务器本地的停用/启用操作。每人最后一条决定当前状态。"""
    __table_args__ = (Index("ix_accountaction_uid_id", "uid", "id"),)
    id: int | None = Field(default=None, primary_key=True)
    uid: int = Field(foreign_key="user.id")
    disabled: bool
    operator: str = Field(max_length=128)
    changed_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))


class DailyCode(SQLModel, table=True):
    """已停用。仅保留迁移 23bfde908d54 的表结构以兼容旧库，运行时不读写。"""
    day: str = Field(primary_key=True, max_length=10)
    code: str = Field(max_length=16)


class CapacitySample(SQLModel, table=True):
    day: int = Field(primary_key=True, sa_column_kwargs={"autoincrement": False})  # UTC epoch day
    db_bytes: int = Field(sa_column=Column(BigInteger, nullable=False))
    free_bytes: int = Field(sa_column=Column(BigInteger, nullable=False))
    total_bytes: int = Field(sa_column=Column(BigInteger, nullable=False))
    latest_hand_id: int


class TableBalance(SQLModel, table=True):
    """每位玩家最近一次已确认的桌上筹码。"""
    uid: int = Field(foreign_key="user.id", primary_key=True, sa_column_kwargs={"autoincrement": False})
    room: str = Field(max_length=128)
    points: int


class ChipSupply(SQLModel, table=True):
    """单库一行。历史期初只在首次迁移确定，后续只按发行或实际扣款累计。"""
    __table_args__ = (CheckConstraint("id = 1", name="ck_chipsupply_singleton"),)
    id: int = Field(default=1, primary_key=True, sa_column_kwargs={"autoincrement": False})
    opening: int = Field(sa_column=Column(BigInteger, nullable=False))
    issued: int = Field(sa_column=Column(BigInteger, nullable=False))
    withdrawn: int = Field(sa_column=Column(BigInteger, nullable=False))
    legacy: bool
    baseline_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))
    frozen_at: datetime | None = Field(default=None, sa_column=Column(DateTime(timezone=True)))
    frozen_reason: str | None = Field(default=None, max_length=64)
    reviewed_at: datetime | None = Field(default=None, sa_column=Column(DateTime(timezone=True)))


class BalanceReceipt(SQLModel, table=True):
    """按业务边界记账。重试沿用同一个操作号，避免不确定提交重复生效。"""
    operation_id: str = Field(max_length=64, primary_key=True)
    room: str = Field(max_length=128)
    kind: str = Field(max_length=32)
    created_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))
    changes: str = Field(sa_column=Column(Text, nullable=False))


class WalletEntry(SQLModel, table=True):
    """每个有余额变化的 UID 一行。账户、桌上都保留前后值，和对应业务在同一事务中追加。"""
    __table_args__ = (
        Index("ix_walletentry_uid_id", "uid", "id"),
        Index("ix_walletentry_public_credit_id", "id",
              postgresql_where=text("kind = 'initial_credit'"),
              sqlite_where=text("kind = 'initial_credit'")),
    )
    id: int | None = Field(default=None, primary_key=True)
    uid: int = Field(foreign_key="user.id")
    actor_uid: int | None = Field(default=None, foreign_key="user.id")
    kind: str = Field(max_length=32)
    reference: str = Field(max_length=128)
    points_before: int
    points: int
    table_before: int
    table_points: int
    created_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))


class Withdrawal(SQLModel, table=True):
    """线下提现。申请冻结，付款扣账，确认只解除冻结。拒绝仅限未付。"""
    __table_args__ = (
        Index("uq_withdrawal_active", "uid", unique=True,
              sqlite_where=text("status IN ('pending','paid')"),
              postgresql_where=text("status IN ('pending','paid')")),
        Index("uq_withdrawal_client", "uid", "client_id", unique=True),
        Index("uq_withdrawal_payment", "payment_reference", unique=True),
    )
    id: int | None = Field(default=None, primary_key=True)
    uid: int = Field(foreign_key="user.id")
    client_id: str = Field(max_length=64)
    amount: int
    status: str = Field(default="pending", max_length=16)
    created_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))
    resolved_by: int | None = Field(default=None, foreign_key="user.id")
    resolved_at: datetime | None = Field(default=None, sa_column=Column(DateTime(timezone=True)))
    payment_reference: str | None = Field(default=None, max_length=100)
    rejection_reason: str | None = Field(default=None, max_length=100)
    confirmed_at: datetime | None = Field(default=None, sa_column=Column(DateTime(timezone=True)))
    confirmed_by: int | None = Field(default=None, foreign_key="user.id")


class DirectGrant(SQLModel, table=True):
    """直发也走 ChipRequest 的可靠投递，另存管理员输入的原因和重试键。"""
    request_id: int = Field(foreign_key="chiprequest.id", primary_key=True, sa_column_kwargs={"autoincrement": False})
    client_id: str = Field(max_length=64, unique=True)
    reason: str = Field(max_length=100)


class HandAudit(SQLModel, table=True):
    """仅供服务端复核。公开历史不返回内部规则和动作流水。"""
    hand_id: int = Field(foreign_key="handrecord.id", primary_key=True, sa_column_kwargs={"autoincrement": False})
    build: str = Field(max_length=128)
    rules: str = Field(sa_column=Column(Text, nullable=False))
    decisions: str = Field(sa_column=Column(Text, nullable=False))
    settlement: str = Field(sa_column=Column(Text, nullable=False))


class HandRecord(SQLModel, table=True):
    # 一手牌结果记录(事件写,追加;对齐 core.records.HandRecordWrite)。
    id: Optional[int] = Field(default=None, primary_key=True)  # 自增主键
    dedupe_key: str = Field(max_length=128, unique=True, index=True)  # = f"{room}:{seq}@{开局时间}";幂等 INSERT 唯一键(0113 起带开局时间)
    room: str = Field(max_length=128, index=True)  # 房名(denormalized;供 GET /hands?room= 健壮过滤,免 dedupe_key LIKE,见 changes/0052)
    start_time: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))  # 开局墙钟(shell 经 StartHand 带入)
    end_time: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))  # 手结束墙钟(shell 派发 Persist 时盖)
    final_pot: int  # 各子池金额之和(不含退还的未叫注)


class HandParticipant(SQLModel, table=True):
    # 一手牌的一个参与者(对齐 core.records.ParticipantWrite);(hand_id, uid) 复合主键 = 一手内一人一行。
    __table_args__ = (Index("ix_handparticipant_uid_hand", "uid", "hand_id"),)
    hand_id: int = Field(foreign_key="handrecord.id", primary_key=True)  # 所属手牌(FK → handrecord.id)
    uid: int = Field(foreign_key="user.id", primary_key=True)  # 参与者不可变账号主键(FK → user.id)
    initial_points: int  # 开局锁入本手的筹码(in_game_points 快照)
    final_points: int  # 结算后还回座位的筹码


class HandEmoteCount(SQLModel, table=True):
    """仅记录实际发过的表情。上传表情删除后仍保留原 ID 和历史次数。"""
    __table_args__ = (
        CheckConstraint("count > 0", name="ck_handemotecount_positive"),
        Index("ix_handemotecount_uid_hand", "uid", "hand_id"),
    )
    hand_id: int = Field(foreign_key="handrecord.id", primary_key=True)
    uid: int = Field(foreign_key="user.id", primary_key=True)
    emote: str = Field(primary_key=True, max_length=32)
    count: int


class HandDetail(SQLModel, table=True):
    # 一手牌的牌面与盲注(0110;一手一行,和 HandRecord 同事务写)。单独成表而不是给 HandRecord 加列:
    # 启动时 create_all 会自动建出缺的表,已有的 poker.db 不用先跑迁移就能用(加列则必须 alembic upgrade)。
    hand_id: int = Field(foreign_key="handrecord.id", primary_key=True)
    board: str = Field(default="", max_length=10)  # 公共牌 treys 串连写,0–5 张(如 "Ah7c2dTsKs");公开信息
    button_position: Optional[int] = Field(default=None)  # 庄位座位号
    big_blind: Optional[int] = Field(default=None)  # 本手大盲额(统计 bb/100)


class HandParticipantDetail(SQLModel, table=True):
    # 每位参与者一行。本人可见两张底牌，其他人只能看到在 HandShown 里公开的部分。
    hand_id: int = Field(foreign_key="handrecord.id", primary_key=True)
    uid: int = Field(foreign_key="user.id", primary_key=True)
    seat_position: Optional[int] = Field(default=None)
    hole_cards: Optional[str] = Field(default=None, max_length=4)  # treys 串,如 "AsKd"
    vpip: bool = Field(default=False)  # 翻牌前自愿入池
    showed: bool = Field(default=False)  # 进入摊牌，包括盖牌。不能用作公开底牌的依据。
    emotes: int | None = None  # 本手成功广播的表情数，旧手未采集时保持 NULL


class HandActionLog(SQLModel, table=True):
    # 一手牌的动作流水(0111,统计 PFR / 3-bet / c-bet / AF 用)。JSON 数组 [[街, uid, 动作, 本街目标额], ...]。
    # 全是桌上公开的信息(谁在哪条街做了什么),没有牌面。单独成表同 0110:启动时 create_all 自动建出。
    hand_id: int = Field(foreign_key="handrecord.id", primary_key=True)
    actions: str = Field(default="[]", sa_column=Column(Text, nullable=False))


class HandShown(SQLModel, table=True):
    # 别人看得到的底牌，包括首亮者、赢家、全下摊牌者、7-2 领奖者，以及玩家选择亮出的牌。
    # cards 形如 "AsKd" / "As??" / "??Kd"。没有这一行 = 盖牌。单独成表:启动时 create_all 自动建出。
    hand_id: int = Field(foreign_key="handrecord.id", primary_key=True)
    uid: int = Field(foreign_key="user.id", primary_key=True)
    cards: str = Field(max_length=4)


class ChipRequest(SQLModel, table=True):
    __table_args__ = (
        Index("uq_chiprequest_pending_uid", "uid", unique=True,
              sqlite_where=text("status = 'pending'"), postgresql_where=text("status = 'pending'")),
    )
    # 玩家的加筹码申请(0117):在别处付了钱就开一张,管理员确认收款后批准 / 拒绝。大厅和牌桌上都能申请。
    # 记在库里:重启不丢。状态 pending → issuing → approved 或 pending → rejected / cancelled(只从 pending 走一次)。
    id: Optional[int] = Field(default=None, primary_key=True)
    uid: int = Field(foreign_key="user.id", index=True)
    amount: int
    status: str = Field(default="pending", max_length=16, index=True)
    created_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))
    resolved_at: Optional[datetime] = Field(default=None, sa_column=Column(DateTime(timezone=True), nullable=True))
    resolved_by: Optional[int] = Field(default=None, foreign_key="user.id")


class ChipGrant(SQLModel, table=True):
    # 管理员加筹码的账(0115,事件写,追加)。线下收钱、线上加码:每一笔谁加给谁、多少、什么时候、加到哪,都在这里。
    # 单独成表:启动时 create_all 自动建出(同 0110),老库不用先跑迁移。
    id: Optional[int] = Field(default=None, primary_key=True)
    grant_key: str = Field(max_length=64, unique=True, index=True)  # 幂等键(shell 派发时盖)
    admin_uid: int = Field(foreign_key="user.id")
    target_uid: int = Field(foreign_key="user.id", index=True)
    amount: int
    room: str = Field(max_length=128)
    applied: str = Field(max_length=16)  # seat / after_hand / account
    created_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))


class DMMessage(SQLModel, table=True):
    # 一条私信(事件写,追加;对齐 dm_records.DMWrite)。DB 权威(非内存权威):发即落库 = 未读,
    # 读由 0039 的游标推进;在线实时投递只是叠加其上的优化(见 messaging.md §私信)。隐私:正文不含底牌/牌堆。
    id: Optional[int] = Field(default=None, primary_key=True)  # 自增主键
    dedupe_key: str = Field(max_length=128, unique=True, index=True)  # = msg_id;幂等 INSERT 唯一键
    from_uid: int = Field(foreign_key="user.id")  # 发件人不可变账号主键(FK → user.id)
    to_uid: int = Field(foreign_key="user.id", index=True)  # 收件人(FK → user.id;0039 按 to_uid 查未读,故索引)
    text: str  # 私信正文(无 max_length;单条长度由 shell DM_MAX_TEXT_LEN 防护)
    created_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), nullable=False)
    )  # shell 盖墙钟;排序 + 0039 未读/已读比较与保留清理键


class DMReadCursor(SQLModel, table=True):
    # 已读游标(状态写,按 (reader_uid, peer_uid) 复合主键覆盖;对齐 dm_records.DMReadCursorWrite)。
    # 一表两用(messaging.md):未读 = DMMessage.created_at > 本表 read_through_ts;发件人已读回执 = 查 peer_uid=自己 的行。
    reader_uid: int = Field(foreign_key="user.id", primary_key=True)  # 读者(收件人)不可变账号主键(FK → user.id)
    peer_uid: int = Field(foreign_key="user.id", primary_key=True)  # 对端(发件人)不可变账号主键(FK → user.id)
    read_through_ts: datetime = Field(
        sa_column=Column(DateTime(timezone=True), nullable=False)
    )  # 读到此刻为止(含);状态写,但**只前进不后退**——落库时比旧值更晚才写(0098,见 orm_persister._upsert_dm_cursor)


class PlayerHandStat(SQLModel, table=True):
    """每手每人一行可重建的统计。机会型指标为 1 / 0 / NULL，分别代表达成、未达成和无机会或无记录。"""

    __table_args__ = (
        Index("ix_playerhandstat_uid_time", "uid", "end_time"),
        Index("ix_playerhandstat_uid_hand", "uid", "hand_id"),
        Index("uq_playerhandstat_uid_ordinal", "uid", "ordinal", unique=True),
    )
    hand_id: int = Field(foreign_key="handrecord.id", primary_key=True)
    uid: int = Field(foreign_key="user.id", primary_key=True)
    end_time: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False, index=True))
    net: int
    net_bb: float | None
    showed: bool
    position: str | None = Field(max_length=8)
    combo: str | None = Field(max_length=3)
    hole_cards: str | None = Field(default=None, max_length=4, repr=False)  # 本人的两张私牌，保留花色与顺序
    emotes: int | None = None
    think_us: int = Field(default=0, sa_type=BigInteger, sa_column_kwargs={"server_default": "0"})
    think_samples: int = Field(default=0, sa_column_kwargs={"server_default": "0"})
    seven_deuce_win: int | None = None  # 有结算依据时每手记 0/1
    recorded_vpip: int | None  # 离线核对保留结算时记录的 VPIP，个人页优先按动作流水算
    vpip: int | None
    pfr: int | None
    three_bet: int | None
    fold_to_three_bet: int | None
    cbet: int | None
    saw_flop: int | None
    wtsd: int | None
    wsd: int | None
    wwsf: int | None
    aggressive: int
    calls: int
    # 旧投影升级时暂为空，回填进度、曲线与计数同事务推进。
    ordinal: int | None = None
    net_through: int | None = Field(default=None, sa_type=BigInteger)
    sd_through: int | None = Field(default=None, sa_type=BigInteger)


class RivalShare(SQLModel, table=True):
    """按赢家净赢占比分摊的输家损失。先累计双向金额，再对净值取整。"""

    hand_id: int = Field(foreign_key="handrecord.id", primary_key=True)
    winner: int = Field(foreign_key="user.id", primary_key=True)
    loser: int = Field(foreign_key="user.id", primary_key=True)
    amount: float


class StatProgress(SQLModel, table=True):
    """统计写入游标。私牌和自然月汇总各自独立地补齐已统计过的旧牌局。"""
    id: int = Field(primary_key=True, sa_column_kwargs={"autoincrement": False})
    through: int
    day_start: int = Field(sa_type=BigInteger)
    day_contiguous: bool
    # 升级前已汇总手牌的底牌回填上界。与 through 独立，从新往旧推进，0 表示无需回填。
    hole_cards_pending: int = Field(default=0, sa_column_kwargs={"server_default": "0"})
    month_pending: int = Field(default=0, sa_column_kwargs={"server_default": "0"})
    audit_pending: int = Field(default=0, sa_column_kwargs={"server_default": "0"})


class StatCounts(SQLModel):
    """公开的累计量和有效样本数，不含私牌、起手组合或牌力。"""
    hands: int
    net: int = Field(sa_type=BigInteger)
    sd: int = Field(sa_type=BigInteger)
    won: int
    bb: float
    bb_hands: int
    aggressive: int
    calls: int
    recorded_vpip: int
    recorded_vpip_d: int
    vpip: int
    vpip_d: int
    pfr: int
    pfr_d: int
    three_bet: int
    three_bet_d: int
    fold_to_three_bet: int
    fold_to_three_bet_d: int
    cbet: int
    cbet_d: int
    saw_flop: int
    saw_flop_d: int
    wtsd: int
    wtsd_d: int
    wsd: int
    wsd_d: int
    wwsf: int
    wwsf_d: int
    emotes: int = Field(default=0, sa_type=BigInteger, sa_column_kwargs={"server_default": "0"})
    emote_hands: int = Field(default=0, sa_column_kwargs={"server_default": "0"})
    think_us: int = Field(default=0, sa_type=BigInteger, sa_column_kwargs={"server_default": "0"})
    think_samples: int = Field(default=0, sa_column_kwargs={"server_default": "0"})
    seven_deuce_wins: int = Field(default=0, sa_column_kwargs={"server_default": "0"})
    seven_deuce_hands: int = Field(default=0, sa_column_kwargs={"server_default": "0"})


class PositionTotal(StatCounts, table=True):
    """日界为北京时间零点。daily=False 是全期，空位置表示缺失座次的早期牌局。"""
    daily: bool = Field(primary_key=True)
    uid: int = Field(foreign_key="user.id", primary_key=True)
    position: str = Field(primary_key=True, max_length=8)


class MonthlyTotal(StatCounts, table=True):
    """每个北京时间自然月每名玩家一行。月份编码为 YYYYMM。"""
    month: int = Field(primary_key=True)
    uid: int = Field(foreign_key="user.id", primary_key=True)


class ComboTotal(SQLModel, table=True):
    daily: bool = Field(primary_key=True)
    uid: int = Field(foreign_key="user.id", primary_key=True)
    combo: str = Field(primary_key=True, max_length=3)
    hands: int
    net: int = Field(sa_type=BigInteger)
    won: int
    vpip: int
    vpip_d: int


class RivalTotal(SQLModel, table=True):
    daily: bool = Field(primary_key=True)
    winner: int = Field(foreign_key="user.id", primary_key=True)
    loser: int = Field(foreign_key="user.id", primary_key=True)
    amount: float


class MediaImage(SQLModel, table=True):
    """只存列表所需元数据。每个账号至多有一张当前头像。"""

    __table_args__ = (
        CheckConstraint("kind IN ('avatar', 'emote')", name="ck_mediaimage_kind"),
        Index("uq_mediaimage_avatar", "owner_uid", unique=True,
              postgresql_where=text("kind = 'avatar'"), sqlite_where=text("kind = 'avatar'")),
    )
    id: str = Field(primary_key=True, max_length=26)
    owner_uid: int = Field(foreign_key="user.id", index=True)
    kind: str = Field(max_length=6)
    created_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))


class MediaBlob(SQLModel, table=True):
    """图片按 ID 单独读取。删除图片元数据时由数据库同时删除处理后的内容。"""

    __table_args__ = (CheckConstraint(f"length(content) BETWEEN 1 AND {MEDIA_STORAGE_CEILING}", name="ck_mediablob_bytes"),)
    id: str = Field(primary_key=True, max_length=26, foreign_key="mediaimage.id", ondelete="CASCADE")
    content: bytes = Field(sa_column=Column(LargeBinary, nullable=False))


class MediaFavorite(SQLModel, table=True):
    """内置表情来自客户端资源，不在图片表中，上传表情删除时事务内同步清收藏。"""

    uid: int = Field(foreign_key="user.id", primary_key=True)
    emote: str = Field(primary_key=True, max_length=32, index=True)
