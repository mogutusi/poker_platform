# 游戏可调参数(单一事实源 = poker.env,见 config.md / refactor/README §3)。
#
# GameConfig 在启动时验证必填字段与取值范围，环境变量可覆盖文件及代码默认值。
#
# 加载两层(后者覆盖前者,缺文件静默跳过):
#   1. poker.env.example —— 提交进 git 的基线(canonical dev 值,永远在 → 新检出/CI 即可跑)
#   2. poker.env         —— 本地覆盖(gitignored),按需调参
# 路径锚定本模块目录(不依赖 CWD;测试/alembic/uvicorn 的工作目录不保证是 service/)。
#
# 访问接口:`from app import gameconfig` → `gameconfig.ACTION_TIMEOUT`(经模块 __getattr__ 委托单例 config,
# 见文件末;保持 0018 起的调用接口不变)。与基础设施配置 app/config.py(DATABASE_URL,另一轨)分开。

from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.room_limits import MAX_SEATS, MIN_SEATS
from app.core.room_name import validate_room_name
from app.media_config import MediaConfig

_ENV_DIR = Path(__file__).parent  # app/ 目录;poker.env(.example) 归此(见 config.md / dev.md)


# 仅显式启用本地演示账号时使用。生产不加载共享凭据。
DEMO_PASSWORD = "devpass123"
DEMO_KUSER = "00112233445566778899aabbccddeeff"


class GameConfig(MediaConfig, BaseSettings):
    # env 两层:example(提交基线)→ poker.env(本地覆盖);锚到 app/ 绝对路径,CWD 无关。
    model_config = SettingsConfigDict(
        env_file=(_ENV_DIR / "poker.env.example", _ENV_DIR / "poker.env"),
        env_file_encoding="utf-8",
        extra="ignore",  # env 里多余键(如 DATABASE_URL)不报错——那是 app/config.py 的地盘
        case_sensitive=False,
        hide_input_in_errors=True,
    )

    # ── 定时器(见 timer.md)──
    ACTION_TIMEOUT: float = Field(ge=5, le=120)  # 行动倒计时(秒):轮到某人后多久没动作即投 Timeout(默认 check / fold)
    LIVENESS_TIMEOUT: float = Field(ge=30, le=600)  # 断线占座窗口(秒):断线后超此值投 Cleanup 退筹释座(0070:断线装表/重连拆表;观战者断线即清不经此窗);须 ≫ ACTION_TIMEOUT
    TIMER_TICK_MS: int = Field(ge=100, le=2000)  # Timer 扫描周期(毫秒):到点最多迟一个 tick
    RIT_DECISION_TIMEOUT: float = Field(default=12, ge=3, le=60)  # 全下后「发两次」表态窗口(秒);到点没全同意就只发一次(0115)

    # 仅一名筹码管理员，按不可变的登录名精确匹配。没有额外系统角色。
    CHIP_ADMIN_NAME: str = Field(default="示例管理员", min_length=1, max_length=15)
    CHIP_HOLDING_LIMIT: int = Field(default=100_000, ge=1, le=1_000_000_000)
    OPERATION_MODE: Literal["trial", "live"] = "live"
    TRIAL_INITIAL_POINTS: int = Field(default=20_000, ge=1, le=1_000_000_000)

    @model_validator(mode="after")
    def check_media_frame_budget(self) -> "GameConfig":
        if self.media_library_bytes > self.REST_FRAME_MAX_BYTES:
            raise ValueError("Media quotas exceed REST_FRAME_MAX_BYTES for /media/library")
        return self

    @model_validator(mode="after")
    def check_trial_amount(self) -> "GameConfig":
        if self.OPERATION_MODE == "trial" and self.TRIAL_INITIAL_POINTS > self.CHIP_HOLDING_LIMIT:
            raise ValueError("TRIAL_INITIAL_POINTS exceeds CHIP_HOLDING_LIMIT")
        return self

    @field_validator("CHIP_ADMIN_NAME")
    @classmethod
    def single_login_name(cls, value: str) -> str:
        if value.strip() != value or "," in value or "，" in value or "\x00" in value:
            raise ValueError("CHIP_ADMIN_NAME must be one login name")
        return value

    # 两手之间(0117):每手结束后倒计时多少秒自动开下一手(全员点「下一手」就立刻开);「+10 秒」每次加多少
    NEXT_HAND_DELAY: int = Field(default=15, ge=0, le=120)
    NEXT_HAND_EXTEND: int = Field(default=10, ge=1, le=120)
    # 兼容单桌配置。多个房名用逗号分隔，留空允许动态开桌。
    ONLY_ROOM: str = ""

    @field_validator("ONLY_ROOM")
    @classmethod
    def validate_rooms(cls, value: str) -> str:
        if value:
            for name in value.split(","):
                validate_room_name(name.strip())
        return value

    @property
    def allowed_rooms(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(name.strip() for name in self.ONLY_ROOM.split(",") if name.strip()))

    # ── 背压(见 architecture.md「队列有界」)──
    INBOX_MAX: int = Field(ge=64, le=65536)  # GameLoop inbox 上限;满 = GameLoop 卡死(进程级 bug,落 CRITICAL)
    OUTBOUND_MAX: int = Field(ge=16, le=8192)  # 每连接 outbound 上限;满 = 慢客户端,丢连接 + Disconnect(不阻塞 GameLoop)
    ERROR_DETAIL_MAX_LEN: int = Field(ge=20, le=2000)  # 回发 ErrorMessage.detail 的最大字符数(截断 Pydantic 校验错误文本)

    # ── 私信 DM 文本防护 / 限速(见 messaging.md §私信;shell 进路由前防护)──
    DM_MAX_TEXT_LEN: int = Field(ge=1, le=10000)  # 私信单条正文最大字符数;超则 shell DM 路由拒(MESSAGE_TOO_LONG)
    DM_RATE_BURST: float = Field(ge=1, le=100)  # 私信令牌桶容量(突发上限):静默后最多连发几条
    DM_RATE_PER_SEC: float = Field(gt=0, le=100)  # 私信令牌桶稳态补充速率(每秒可发条数)

    # ── 表情(meme,0126):每连接令牌桶,防刷屏 ──
    EMOTE_RATE_BURST: float = Field(ge=1, le=100)  # 连发上限
    EMOTE_RATE_PER_SEC: float = Field(gt=0, le=100)  # 稳态:每 2 秒一个

    # ── 日志(见 log.md)──
    LOG_LEVEL: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]  # root 级别:DEBUG=全量审计 / INFO=业务里程碑 / WARNING+=异常路径
    LOG_FORMAT: Literal["json", "console"]  # "json"=结构化一行一条(生产,jq 过滤)/ "console"=人类友好单行(本地)
    LOG_FILE: str = ""  # 落地文件路径;空串=只写 stderr(dev 默认)。空串非「代码默认」——env 显式给空亦可,这里允许 env 缺省为空

    # ── delayDB 写回(见 db.md)──
    # 服务进程的运行预算。仅在有本地持久化目录时启用顺序恢复日志。
    RECOVERY_ROOT: str = ""  # 生产数据库的持久目录，留空沿用 service/.poker-recovery
    BALANCE_JOURNAL_ENABLED: bool = True
    JOURNAL_MAX_BYTES: int = Field(default=8 * 1024**2, ge=64 * 1024)
    JOURNAL_MAX_RECORDS: int = Field(default=128, ge=1)
    JOURNAL_MAX_PER_MINUTE: int = Field(default=600, ge=1)
    JOURNAL_ALERT_PERCENT: int = Field(default=75, ge=1, le=100)
    JOURNAL_RETRY_MS: int = Field(default=500, ge=10)
    JOIN_LOCK_TIMEOUT_MS: int = Field(default=150, ge=1)
    JOIN_READ_TIMEOUT_MS: int = Field(default=500, ge=1)
    GAME_LOOP_SLICE_MS: int = Field(default=4, ge=1)
    LOG_FILE_MAX_BYTES: int = Field(default=8 * 1024**2, ge=1024)
    LOG_FILE_BACKUPS: int = Field(default=3, ge=1)
    LOG_MAX_PER_MINUTE: int = Field(default=1200, ge=1)
    STORAGE_SAMPLE_HOURS: int = Field(default=6, ge=1, le=24)
    STORAGE_KEEP_DAYS: int = Field(default=180, ge=2)
    STORAGE_WINDOW_DAYS: int = Field(default=30, ge=1)
    STORAGE_MIN_SAMPLE_DAYS: int = Field(default=7, ge=1)
    STORAGE_WARNING_DAYS: int = Field(default=30, ge=1)
    STORAGE_RESERVE_GIB: int = Field(default=10, ge=1)
    STORAGE_RESERVE_PERCENT: int = Field(default=20, ge=1, le=99)
    ACCOUNT_SYNC_SECONDS: int = Field(default=2, ge=1)
    ACCOUNT_SYNC_TIMEOUT_SECONDS: int = Field(default=3, ge=1)
    RECONCILE_INTERVAL_SECONDS: int = Field(default=300, ge=1)
    DB_LOCK_TIMEOUT_MS: int = Field(default=2000, ge=1)
    DB_STATEMENT_TIMEOUT_MS: int = Field(default=30000, ge=1)

    @field_validator("RECOVERY_ROOT")
    @classmethod
    def check_recovery_root(cls, value: str) -> str:
        if value and (not Path(value).is_absolute() or "\x00" in value or ".." in Path(value).parts):
            raise ValueError("RECOVERY_ROOT must be an absolute path without '..' or empty")
        return value

    @model_validator(mode="after")
    def check_storage_window(self) -> "GameConfig":
        if not self.STORAGE_MIN_SAMPLE_DAYS <= self.STORAGE_WINDOW_DAYS < self.STORAGE_KEEP_DAYS:
            raise ValueError("Require STORAGE_MIN_SAMPLE_DAYS <= STORAGE_WINDOW_DAYS < STORAGE_KEEP_DAYS")
        return self

    DB_FLUSH_INTERVAL_MS: int = Field(ge=50, le=10000)  # PersistWriter 落库周期(毫秒)= 同实体多次变更合并窗 = 仅适用非关键写入
    DB_WRITE_MAX_RETRY: int = Field(ge=1, le=100)  # 连续失败报警阈值，保留并重试
    DB_DRAIN_TIMEOUT_MS: int = Field(ge=0, le=60000)  # 优雅关闭 drain 上限(毫秒):超时转存恢复文件
    DM_READ_RETENTION_SECONDS: int = Field(ge=0, le=31536000)  # 已读私信再留多久(秒)后清(默认 7 天);未读不受限、一直保活(见 messaging.md / db.md)
    DM_CLEANUP_INTERVAL_SECONDS: int = Field(ge=60, le=86400)  # PersistWriter 跑私信保留清理的周期(秒;默认每小时一趟)

    # ── 房间参数配置上下限(SetSmallBlind/SetBuyIn 的合法区间;shell 进 reduce 前防护,见 changes/0043)──
    MIN_SMALL_BLIND: int = Field(ge=1, le=1000000)  # 运行时改小盲的下限(≥1 → 大盲 = 2× ≥ 2)
    MAX_SMALL_BLIND: int = Field(ge=1, le=1000000)  # 运行时改小盲的上限(应 ≥ MIN_SMALL_BLIND,跨字段不强校,信运营)
    MIN_BUY_IN: int = Field(ge=1, le=1000000000)  # 新桌的买入下限(0128;建桌后可在房间设置里改)
    MAX_BUY_IN: int = Field(ge=1, le=1000000000)  # 新桌的买入上限 / 桌上筹码上限(0128;建桌后可在房间设置里改;应 ≥ MIN_BUY_IN)

    # ── 鉴权(auth.md;P5 国密安全信道)──
    PWD_HASH_ROUNDS: int = Field(ge=1, le=100000)  # 密码哈希 SM3 迭代轮数;注册/改密调 auth.passwords.hash_password 时传(拉伸抬高暴力成本)
    WS_HANDSHAKE_SECONDS: float = Field(default=5.0, ge=1, le=30)
    WS_FRAME_MAX_BYTES: int = Field(ge=256, le=1048576)  # 逐帧信道单帧字节上限;SecureChannel.open 拒超大帧(防解析放大)
    SESSION_TTL_SECONDS: int = Field(ge=60, le=86400)  # 已确认会话的空闲窗口
    SESSION_ABSOLUTE_TTL_SECONDS: int = Field(ge=60)  # 从首次登录算起，即使活跃也必须重登
    SESSION_ACTIVITY_INTERVAL_SECONDS: int = Field(ge=1)  # 浏览器有前台活动时的上报间隔
    SESSION_CONFIRM_SECONDS: int = Field(ge=1)  # 登录后首次使用会话密钥的时限
    REST_FRAME_MAX_BYTES: int = Field(ge=256, le=1048576)  # REST 加密信封字节上限;open_envelope 拒超大信封(防解析放大,见 changes/0062)
    REST_REPLAY_WINDOW: int = Field(ge=1, le=4096)  # REST 防重放滑动窗宽度(容忍多深的并发/乱序请求;更旧一律拒,见 changes/0062)
    LOGIN_REPLAY_WINDOW_SECONDS: int = Field(ge=1, le=3600)  # 登录包新鲜窗 W(秒):|now - blob.ts| 超 W 拒;nonce 去重条目 TTL = 2W(须盖住 ts 超前时的整个新鲜期,见 changes/0063)
    KUSER_ROTATION_DAYS: int = Field(ge=1, le=90)  # K_user 轮换周期(天):issue/rotate 把 k_cur_until 排到 now+此值,轮换任务(scripts/kuser_admin.py rotate)挑到期者轮换
    KUSER_GRACE_DAYS: int = Field(ge=0, le=30)  # 旧钥宽限期(天):轮换后 k_prev 仍可登录这么久(附 rotate 提示),给还没手输新钥的人缓冲;0=立即失效

    @model_validator(mode="after")
    def check_session_windows(self) -> "GameConfig":
        if self.SESSION_TTL_SECONDS > self.SESSION_ABSOLUTE_TTL_SECONDS:
            raise ValueError("SESSION_TTL_SECONDS cannot exceed SESSION_ABSOLUTE_TTL_SECONDS")
        if self.SESSION_ACTIVITY_INTERVAL_SECONDS >= self.SESSION_TTL_SECONDS:
            raise ValueError("SESSION_ACTIVITY_INTERVAL_SECONDS must be shorter than SESSION_TTL_SECONDS")
        if self.SESSION_CONFIRM_SECONDS > self.SESSION_TTL_SECONDS:
            raise ValueError("SESSION_CONFIRM_SECONDS cannot exceed SESSION_TTL_SECONDS")
        return self

    # ── REST 查询(rest.md;changes/0050/0051）──
    LEADERBOARD_DEFAULT_LIMIT: int = Field(ge=1, le=1000)  # POST /leaderboard 不带 limit 时默认返回条数
    LEADERBOARD_MAX_LIMIT: int = Field(ge=1, le=1000)  # POST /leaderboard 的 limit 上限(防超大查询;应 ≥ DEFAULT)
    HANDS_DEFAULT_LIMIT: int = Field(ge=1, le=1000)  # GET /hands 不带 limit 时默认返回条数(一页手牌)
    HANDS_MAX_LIMIT: int = Field(ge=1, le=1000)  # GET /hands 的 limit 上限(应 ≥ DEFAULT)
    STATS_BATCH_HANDS: int = Field(ge=1, le=512)
    STATS_BATCH_YIELD_MS: int = Field(ge=0, le=1000)  # 即使为 0，批次间也向事件循环让出执行权
    STATS_GRAPH_POINTS: int = Field(ge=2, le=400)  # 曲线至少保留首尾点
    STATS_RECENT_LIMIT: int = Field(ge=1, le=300)  # 对齐 /stats/me 的响应上限

    # ── 动态房间初始参数与开发账号 ──
    # 动态房(0049):无静态预置,shell 建 JoinRoom 时用下列默认配置建房(谁都可创建 / 空则消失)。
    DEV_ROOM: str  # dev 建议房名(客户端 join_room{room} 自选;非预置)
    DEV_SMALL_BLIND: int = Field(ge=1, le=100000)  # 新建房默认小盲(大盲 = 2×;建后任何在房成员可 SetSmallBlind 调)
    DEV_BUY_IN: int = Field(ge=1, le=100000000)  # 新建房默认买入额(Room.buy_in;实际买入额由 BuyIn 命令带)
    DEV_SEATS: int = Field(ge=MIN_SEATS, le=MAX_SEATS)  # 新建房座位数(Room.seats 长度)
    DEV_USERS: tuple[str, ...] = Field(min_length=1)  # 预置 dev 用户名(env 写 JSON 数组);seed_dev_users 幂等种进 DB,uid = 序号+1(**只可追加,改序会错配已有行**)
    DEV_START_POINTS: int = Field(ge=0, le=100000000)  # 每个 dev 用户的初始全局积分
    # dev 登录脚手架(changes/0060,dev-only 非生产):dev 用户共享口令 + 共享 K_user,使 /user/login 可真跑。
    # 生产走每用户带外 K_user + 各自密码(auth.md),此处明示放宽(dev 客户端要知 K_user 才能加密登录 blob)。
    APP_ENV: Literal["development", "production"] = "development"
    BUILD_ID: str = Field(default="0.1.0", min_length=1, max_length=128, pattern=r"^[a-zA-Z0-9._+-]+$")
    DEV_SEED_USERS: bool = False
    DEV_PASSWORD: str | None = Field(default=None, min_length=1, repr=False)
    DEV_KUSER: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$", repr=False)

    @model_validator(mode="after")
    def isolate_development(self) -> "GameConfig":
        if self.APP_ENV == "production":
            if self.DEV_SEED_USERS or self.DEV_PASSWORD or self.DEV_KUSER:
                raise ValueError("production forbids dev users and shared credentials")
        elif self.DEV_SEED_USERS:
            self.DEV_PASSWORD = self.DEV_PASSWORD or DEMO_PASSWORD
            self.DEV_KUSER = self.DEV_KUSER or DEMO_KUSER
        return self


# 启动期单例:import 即建 → 缺字段/越界当场 ValidationError(config.md「缺了启动即报错」)。
config = GameConfig()


def is_chip_admin(name: str | None) -> bool:
    """只接收经登录验证的 User.name。昵称、座位和房间身份不参与授权。"""
    return name == config.CHIP_ADMIN_NAME


def __getattr__(name: str):
    # PEP 562 模块级 __getattr__:把 `gameconfig.ACTION_TIMEOUT` 透到单例字段,保持 0018 起的访问接口不变
    # (不必把 44 处调用点改成 config.XXX)。未知名 → getattr 自然抛 AttributeError。
    return getattr(config, name)
