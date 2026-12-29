# reduce 生成的持久化意图。shell 将账户、牌谱和发放意图合成一笔余额事务，补亮走延迟写入。
# 隐私(core.md 不变量 3,changes/0110 修订):记录存结果(uid + 初始/最终筹码 + 池额)+ 公共牌 + 每人底牌,
# **牌堆仍不落库**。底牌落库是为了手牌历史里能看自己那手;读侧(rest/hands.py)只把底牌给本人,
# 其他人只能看到实际公开的牌(shown)。个人统计始终按会话 UID 隔离。

from dataclasses import dataclass
from datetime import datetime

from app.core.events import PersistPayload


@dataclass(frozen=True)
class ParticipantWrite:
    uid: int  # 不可变账号主键(= UserState.uid);记录按它,不按可变 nickname
    initial_points: int  # 开局锁入本手的筹码(in_game_points 快照)
    final_points: int  # 结算后还回座位的筹码
    seat_position: int | None = None  # 本手所坐的座位(手牌历史里推算 BTN/SB/BB… 位置用)
    hole_cards: str | None = None  # 底牌 treys 串,如 "AsKd";隐私:读侧只给本人 / 摊牌亮过的人
    vpip: bool = False  # 翻牌前是否自愿入池(统计 VPIP 用)
    showed: bool = False  # 是否打到了摊牌(统计 WTSD / 摊牌盈亏用;不等于别人看得到他的牌)
    shown: str = ""  # 别人看得到的底牌(0116),如 "AsKd" / "As??" / "??Kd";空 = 盖牌
    emotes: int | None = None  # 兼容旧结算日志，None 表示该手未采集
    emote_counts: tuple[tuple[str, int], ...] = ()  # 旧日志仅有总数，不推断表情种类


@dataclass(frozen=True)
class ShownCardsWrite(PersistPayload):
    # 两手之间补亮的牌(0116,事件写):记到那一手上,手牌历史里别人就能看到。cards 同 ParticipantWrite.shown。
    record_key: str
    uid: int
    cards: str


@dataclass(frozen=True)
class PointsWrite(PersistPayload):
    # 买入、起身、退桌等产生的账户余额。shell 用旧值计算增量并校验筹码守恒。
    uid: int  # 不可变账号主键(= UserState.uid);落库按它,不按可变 nickname
    points: int  # 该账号当前全局积分余额(全量快照值,非增量)


@dataclass(frozen=True)
class HandRecordWrite(PersistPayload):
    dedupe_key: str  # hand_key(room, hand) 包含开局时间，重建房间后手号可能重用
    room: str  # 房名(= work.room_name);denormalized 供 HandRecord.room 列过滤,免从 dedupe_key 解析(见 changes/0052)
    start_time: datetime  # 开局墙钟(shell 经 StartHand 带入,core 只携带、不读时钟)
    final_pot: int  # 本手各子池金额之和(不含退还的未叫注)
    participants: tuple[ParticipantWrite, ...]
    end_time: datetime | None = None  # shell 构造结算事务时盖时间
    board: str = ""  # 公共牌 treys 串连写(0–5 张,如 "Ah7c2dTsKs");公开信息
    button_position: int | None = None  # 本手庄位座位号
    big_blind: int | None = None  # 本手大盲额(统计 bb/100 用)
    actions: tuple[tuple[str, int, str, int], ...] = ()  # 动作流水 (街, uid, 动作, 本街目标额);0111,统计用
    rules: dict[str, int | bool] | None = None
    decisions: tuple[dict[str, int | str], ...] = ()
    settlement: dict | None = None
    build: str = ""


@dataclass(frozen=True)
class ChipGrantWrite(PersistPayload):
    # 管理员加筹码的一笔账(0115):线下收了钱、线上手动加码,每一笔都要能对账。
    admin_uid: int
    target_uid: int
    amount: int
    room: str
    applied: str  # 新发放一律为 account。保留 seat / after_hand 历史账目供查询和恢复。
    grant_key: str = ""  # 由不可变申请号得到 req:<id>
    created_at: datetime | None = None  # shell 构造事务时盖时间
    # 人不在桌上(大厅 / 离线,0117):账户积分在库里,落这笔账的同一事务里 points += amount(幂等键防重复加)
    credit: bool = False
