# lifespan:shell 装配 + 加密 ws 端点(见 connection.md「lifespan」)。
# 接真 async DB(sqlite+aiosqlite)——幂等种子 dev 用户进 DB + OrmPersister 落库。
# 用户登录换会话 → 连 /ws?sid= → 进大厅 → 主动 join_room → GameLoop 读 DB 载入(per-join,0030);房间动态创建。
# 运行:cd service && .venv/bin/uvicorn app.shell.lifespan:app → POST /user/login 换 sid,再连 ws://<host>/ws?sid=
# 明文 `/dev/ws?nick=` 已于 0086 退役:它无鉴权,谁连上都能冒充那个 nick;前端加解密落地后退役条件即满足。

import asyncio
import logging
import time
from contextlib import asynccontextmanager
from functools import lru_cache
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, Query, WebSocket, WebSocketDisconnect, Response
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app import gameconfig
from app.auth.channel import SecureChannel
from app.auth.ws_handshake import new_challenge, verify_proof
from app.auth.passwords import hash_password
from app.config import settings
from app.core.domain import World
from app.db.engine import create_all, make_engine, make_sessionmaker
from app.db.accounts import sync_accounts
from app.db.capacity import sample
from app.db.deployment import InstanceLock
from app.db.models import User, ChipSupply, WalletEntry
from app.db.reconciliation import initialize_supply, lock_supply, verify_and_guard
from app.rest.body_limit import BodyLimit
from app.rest.media import make_media_router
from app.db.queries import load_identity_by_name
from app.db.ledger import Ledger
from app.db.stat_projection import StatWorker, backfill_percent
from app.shell.finance import BalanceWriter
from app.shell.inbox import CommandInbox
from app.shell.recovery import RecoveryFile, recovery_directory
from app.db.orm_persister import OrmPersister
from app.auth.session import Session, SessionStore
from app.rest.hands import make_hands_router
from app.rest.leaderboard import make_leaderboard_router
from app.rest.stats import make_stats_router
from app.rest.admin import make_admin_router
from app.rest.chips import make_chips_router
from app.wire.server import ServerMessage
from app.rest.lobby import make_lobby_router
from app.rest.login import make_login_router
from app.rest.profile import make_nickname_router, make_profile_router
from app.shell.connection import WS_CLOSE_UNAUTHENTICATED, Connection, ConnectionManager
from app.shell.dispatch import Dispatcher
from app.shell.gameloop import GameLoop
from app.shell.logsetup import log_suppressed, setup_logging
from app.shell.persist import PersistWriter, WriteBuffer
from app.shell.presence import Presence
from app.shell.receiver import run_receiver
from app.shell.timer import Timer

log = logging.getLogger(__name__)


def _dev_uid(index: int) -> int:
    return index + 1  # dev 用户主键 = 预置序号 + 1(id 自 1 起,避免 0;种子/载入一致)


@lru_cache(maxsize=1)
def _dev_password_hash() -> str:
    # dev 共享口令的哈希:进程内算一次缓存(100k 轮 ≈0.16s;dev 用户共享口令 → 共享 salt$rounds$digest 无害),
    # 免每次 setup 重算拖慢 dev 测(changes/0060)。
    return hash_password(gameconfig.DEV_PASSWORD, gameconfig.PWD_HASH_ROUNDS)


async def seed_dev_users(sessionmaker: async_sessionmaker[AsyncSession]) -> None:
    # 幂等种子:dev 用户进 DB(id=序号+1 / nickname / points / 鉴权列)。新用户 INSERT;pre-P5 已存在但 name=NULL 的
    # dev 行**回填**鉴权列(login-enable,不重置 points/nickname——承接 OrmPersister 落库积分);已启用(name 非 NULL)则跳过。
    # 鉴权列 = dev 脚手架:name=昵称、口令=DEV_PASSWORD(共享哈希)、k_cur=DEV_KUSER(共享,dev-only,见 changes/0060)。
    # k_cur_until 留 NULL = 不排程(0066):dev 共享钥不被轮换 cron 轮走(轮走则 DEV_KUSER 登录失效);ver 记 1 对账。
    if gameconfig.APP_ENV != "development" or not gameconfig.DEV_SEED_USERS:
        return
    async with sessionmaker() as session:
        async with session.begin():
            points = (gameconfig.TRIAL_INITIAL_POINTS if gameconfig.OPERATION_MODE == "trial"
                      else gameconfig.DEV_START_POINTS)
            supply = await lock_supply(session)
            blocked = supply is None and await session.get(ChipSupply, 1) is not None
            for i, nick in enumerate(gameconfig.DEV_USERS):
                uid = _dev_uid(i)
                user = await session.get(User, uid)
                if user is None:
                    if blocked:
                        raise RuntimeError("Development seed blocked by frozen supply")
                    session.add(User(
                        id=uid, nickname=nick, points=points,
                        name=nick, hash_password=_dev_password_hash(),
                        k_cur=gameconfig.DEV_KUSER, k_cur_ver=1,
                    ))
                    if points and (gameconfig.OPERATION_MODE == "trial" or supply is not None):
                        if supply is not None:
                            supply.issued += points
                        await session.flush()
                        session.add(WalletEntry(uid=uid, kind="initial_credit", reference=f"dev:seed:{uid}",
                                                points_before=0, points=points, table_before=0, table_points=0,
                                                created_at=datetime.now(timezone.utc)))
                elif user.name is None and user.nickname == nick:  # pre-P5 dev 行:补鉴权列 login-enable(不动 points/nickname)
                    user.name = nick
                    user.hash_password = _dev_password_hash()
                    user.k_cur = gameconfig.DEV_KUSER
                    user.k_cur_ver = 1


def build_dev_world() -> World:
    # 空 world:无静态预置房(动态房——谁都可创建 / 空则消失,见 core.md 房间生命周期 / changes/0049)。
    # 用户连接 → 进大厅(Connect no-op)→ 主动 join_room{room} → GameLoop 读 DB 载入 + 盖建房默认配置 →
    # 房不存在则 reduce 建房、加入;最后一人离开该房则销毁(per-join 载入 0030,动态房 0049)。
    return World()


def _origin_allowed(ws: WebSocket, allowed: list[str]) -> bool:
    # 浏览器只接受同源或与 REST 一致的显式来源。无 Origin 的脚本客户端也必须持钥。
    origins = ws.headers.getlist("origin")
    if not origins:
        return True
    if len(origins) != 1 or not origins[0].startswith(("http://", "https://")):
        return False
    scheme = "https" if ws.scope["scheme"] == "wss" else "http"
    host = ws.headers.get("host")
    return origins[0] in allowed or bool(host and origins[0] == f"{scheme}://{host}")


async def _prove_session(ws: WebSocket, session: Session, sid: str) -> bytes | None:
    challenge = new_challenge()
    async with asyncio.timeout(gameconfig.WS_HANDSHAKE_SECONDS):
        await ws.send_bytes(challenge)
        try:
            proof = await ws.receive_bytes()
        except KeyError:  # Starlette 对文本帧没有 bytes 字段
            return None
    if not isinstance(proof, bytes):
        return None
    return verify_proof(session.token, sid, challenge, proof)


def _channel_for(session: Session) -> SecureChannel:
    # 取本会话逐帧信道:首次握手派生、缓存在 Session 上,跨重连复用同一实例 → seq 逐会话连续(挡跨重连重放,
    # 见 auth.md「seq 按会话计」/ changes/0061 决策 1)。同步无 await ⇒ 检查-派生-赋值原子,并发握手无竞态。
    if session.channel is None:
        session.channel = SecureChannel.derive(session.token, gameconfig.WS_FRAME_MAX_BYTES)
    return session.channel


def _watchdog(task: "asyncio.Task") -> None:
    # 常驻协程的死亡告警(0083 / BUG-7):GameLoop/Timer/PersistWriter 三条循环只应因关闭时的 cancel 而结束。
    # 任何其它退出都意味着「进程还在、ws 还连着,但状态机已经哑了」——这是最难察觉的故障,必须留 CRITICAL。
    # 正常关闭走 cancel,不落噪声。
    if task.cancelled():
        return
    exc = task.exception()  # 已排除 cancelled ⇒ 不会抛
    if exc is not None:
        log.critical("shell task %s died: %r", task.get_name(), exc, exc_info=exc)
    else:
        log.critical("shell task %s exited unexpectedly", task.get_name())


class DevShell:
    # 持有 dev shell 全部组件/协程。__init__ 只建脱 IO 部件;setup() 异步建表/种子/载入 + 建 world 依赖部件。
    def __init__(self, engine: AsyncEngine | None = None) -> None:
        self.engine = engine if engine is not None else make_engine()
        self.sessionmaker = make_sessionmaker(self.engine)
        self.inbox = CommandInbox(gameconfig.INBOX_MAX)
        self.conns = ConnectionManager()
        self.persist = WriteBuffer()
        # 接真 OrmPersister(替 NullPersister):周期 swap → 落 DB;stop 时 drain。
        recovery = recovery_directory(self.engine.url)
        self.balances = BalanceWriter(Ledger(self.sessionmaker), recovery)
        # 内存 SQLite 共用单连接，测试按需投影，文件库和 PostgreSQL 在结算后主动更新。
        self.stats = StatWorker(self.sessionmaker) if recovery is not None else None
        self._stats_task: asyncio.Task | None = None
        self._account_task: asyncio.Task | None = None
        self._maintenance_task: asyncio.Task | None = None
        self._journal_task: asyncio.Task | None = None
        self.instance_lock = InstanceLock()
        self.storage_warning = False
        self.funds_paused = False
        self._production = gameconfig.APP_ENV == "production"
        if self.stats:
            self.balances.stats_dirty = self.stats.dirty
        self.persistwriter = PersistWriter(
            self.persist, OrmPersister(self.sessionmaker), recovery=RecoveryFile(recovery, "deferred.json")
        )
        self.timer = Timer(self.inbox)
        self.session_store = SessionStore(gameconfig.SESSION_TTL_SECONDS)  # ws 会话表:/user/login 铸,ws 握手查(P5)
        # world 及其依赖(dispatcher/gameloop)在 setup() 从 DB 载入后建。
        self.world: World | None = None
        self.dispatcher: Dispatcher | None = None
        self.gameloop: GameLoop | None = None
        self.presence: Presence | None = None  # 只读聚合(在线/在房/状态);供后续 lobby/DM/改昵称消费
        # 命名 task 引用:stop() 按关闭反序分阶段 cancel(生产者先于消费者 drain,见 connection.md / changes/0046)。
        self._gameloop_task: asyncio.Task | None = None
        self._timer_task: asyncio.Task | None = None
        self._grant_task: asyncio.Task | None = None
        self._persistwriter_task: asyncio.Task | None = None

    async def setup(self) -> None:
        # 异步启动:建表(dev 引导,无 Alembic)→ 幂等种子 dev 用户进 DB(供 join_room 载入)→ 建空 world + dispatcher + gameloop。
        self.instance_lock.acquire(self.engine.url)
        try:
            await self._prepare_database()
        except BaseException:
            self.instance_lock.close()
            await self.engine.dispose()
            raise
        self.world = build_dev_world()
        self.dispatcher = Dispatcher(self.world, self.conns, self.persist, self.timer, self.inbox)
        self.gameloop = GameLoop(self.world, self.inbox, self.dispatcher, self.balances)
        self.presence = Presence(self.world)  # 只读聚合,持稳定 world 引用(commit 原地改其 .users/.rooms)

    async def _prepare_database(self) -> None:
        await create_all(self.engine)
        if self._production:
            from app.db.recovery_binding import bind_recovery_directory
            legacy = recovery_directory(self.engine.url)
            assert legacy and self.balances.journal
            bound = await bind_recovery_directory(self.sessionmaker, legacy)
            self.balances.file = RecoveryFile(bound, "settlement.json")
            self.balances.journal.directory = bound / "journal"
            self.persistwriter.recovery = RecoveryFile(bound, "deferred.json")
        await seed_dev_users(self.sessionmaker)
        await initialize_supply(self.sessionmaker)
        await self.balances.recover()
        await self.persistwriter.recover()
        if self._production:
            await self._check_funds(deep=True)
            await self._sample_storage()

    async def _check_funds(self, *, deep: bool = False) -> None:
        report = await verify_and_guard(self.sessionmaker, deep=deep)
        self.funds_paused = not report.ok
        if self.funds_paused:
            log.critical("funds paused issue=%s difference=%d", report.issue, report.difference)

    async def _sample_storage(self) -> None:
        location = Path(__file__).resolve().parents[2]
        report = await sample(self.sessionmaker, location)
        if self._production and self.balances.journal and gameconfig.RECOVERY_ROOT:
            from app.db.capacity import low_space
            self.storage_warning = report["warning"] or await low_space(self.balances.journal.directory.parent)
        else:
            self.storage_warning = report["warning"]
        if self.storage_warning:
            log.warning("low storage headroom: %s", report)

    async def _maintenance(self) -> None:
        next_sample = time.monotonic() + gameconfig.STORAGE_SAMPLE_HOURS * 3600
        while True:
            await asyncio.sleep(gameconfig.RECONCILE_INTERVAL_SECONDS)
            try:
                await self._check_funds()
                if time.monotonic() >= next_sample:
                    await self._sample_storage()
                    next_sample = time.monotonic() + gameconfig.STORAGE_SAMPLE_HOURS * 3600
            except Exception:
                log.exception("maintenance failed, will retry")

    async def _account_changes(self) -> None:
        while True:
            await asyncio.sleep(gameconfig.ACCOUNT_SYNC_SECONDS)
            try:
                async with asyncio.timeout(gameconfig.ACCOUNT_SYNC_TIMEOUT_SECONDS):
                    await sync_accounts(self.sessionmaker, self.session_store)
            except Exception:
                log.exception("cannot verify active accounts, revoking sessions")
                self.session_store.revoke_all()

    def start(self) -> None:
        # 启动游戏、计时、延迟写、发放补偿和统计协程，
        # 各挂一个 watchdog:非取消而退出即落 CRITICAL(0083 / BUG-7)。
        assert self.gameloop is not None, "DevShell.start() 前须先 await setup()"
        journal = self.balances.journal
        if journal and gameconfig.BALANCE_JOURNAL_ENABLED:
            self.balances.buffered = True
            journal.stats_dirty = self.balances.stats_dirty
            self.persistwriter.wait_settlements = journal.barrier
            self._journal_task = asyncio.create_task(journal.run(), name="settlement-journal")
        self._gameloop_task = asyncio.create_task(self.gameloop.run(), name="gameloop")
        self._timer_task = asyncio.create_task(self.timer.run(), name="timer")
        self._persistwriter_task = asyncio.create_task(self.persistwriter.run(), name="persistwriter")
        self._grant_task = asyncio.create_task(self.balances.retry_grants(self.inbox), name="grants")
        if self.stats:
            self._stats_task = asyncio.create_task(self.stats.run(), name="statistics")
        if self._production:
            self._account_task = asyncio.create_task(self._account_changes(), name="account-status")
            self._maintenance_task = asyncio.create_task(self._maintenance(), name="maintenance")
        for t in self.resident_tasks():
            t.add_done_callback(_watchdog)

    def resident_tasks(self) -> tuple[asyncio.Task | None, ...]:
        tasks = self._gameloop_task, self._timer_task, self._persistwriter_task, self._grant_task
        if self._journal_task is not None:
            tasks += (self._journal_task,)
        if self._production:
            tasks += (self._account_task, self._maintenance_task)
        return (*tasks, self._stats_task) if self.stats else tasks

    def health(self) -> dict:
        journal = self.balances.journal
        detail = journal.status() if journal and self.balances.buffered else {}
        stalled = self.balances.failed_at or (journal.failed_at if journal else None)
        ready = (
            all(t is not None and not t.done() for t in self.resident_tasks())
            and not detail.get("stalled")
            and not self.balances.delivery_failed and stalled is None
            and self.persistwriter.failures < gameconfig.DB_WRITE_MAX_RETRY
        )
        return {
            "ready": ready,
            "settlement_journal": detail,
            "log_suppressed": log_suppressed(),
            "storage_warning": self.storage_warning,
            "funds_paused": self.funds_paused,
            "queue": self.inbox.snapshot(),
            "deferred_pending": len(self.persist),
            "deferred_failures": self.persistwriter.failures,
            "balance_failures": self.balances.failure_count,
            "statistics_failures": self.stats.failures if self.stats else 0,
            "statistics_backfill_percent": backfill_percent(self.sessionmaker),
            "balance_stalled_ms": round((time.monotonic() - stalled) * 1000) if stalled is not None else 0,
        }

    async def _cancel_and_await(self, *tasks: "asyncio.Task | None") -> None:
        # cancel 一组 task 并收割(意外死亡记 ERROR 但不阻断关闭——尽力 drain)。
        # **两种 CancelledError 必须分开**(0083 / BUG-5):此前一律吞掉,连「取消是冲 stop() 自己来的」也吞,
        # 于是关闭超时与强制中止形同虚设——上层再怎么 cancel,stop() 都赖着不走。
        # 判据取两条相与:`current.cancelling() > 0` = 确实有人 cancel 了我(3.11+ 精确计数);
        # `not t.cancelled()` = 子任务并非「被我 cancel 掉」这一预期结局。任一成立就上抛。
        for t in tasks:
            if t is not None:
                t.cancel()
        for t in tasks:
            if t is None:
                continue
            try:
                await t
            except asyncio.CancelledError:
                current = asyncio.current_task()
                if (current is not None and current.cancelling() > 0) or not t.cancelled():
                    raise  # 取消冲我来的 → 上抛,让关闭超时真的能中止 stop()
            except Exception:
                log.exception("task %s crashed during shutdown", t.get_name())

    async def stop(self) -> None:
        try:
            await self._drain()
        finally:
            try:
                await self.engine.dispose()
            finally:
                self.instance_lock.close()

    async def _drain(self) -> None:
        await self._cancel_and_await(self._maintenance_task, self._account_task)
        # 先停生产者。不要在事务等待中抢走命令，给当前唯一消费者时间排空。
        await self._cancel_and_await(self._timer_task, self._grant_task, self._stats_task)
        if self.gameloop is not None:
            if self._gameloop_task is None and not self.inbox.empty():
                self._gameloop_task = asyncio.create_task(self.gameloop.run(), name="shutdown-drain")
            try:
                await asyncio.wait_for(self.inbox.join(), timeout=gameconfig.DB_DRAIN_TIMEOUT_MS / 1000)
            except TimeoutError:
                log.critical("shutdown: queue not drained, unconfirmed commands=%d", self.inbox.qsize())
            finally:
                await self._cancel_and_await(self._gameloop_task)
        if self._journal_task and self.balances.journal:
            try:
                async with asyncio.timeout(gameconfig.DB_DRAIN_TIMEOUT_MS / 1000):
                    await self.balances.journal.barrier()
            except TimeoutError:
                log.critical("shutdown: pending settlement files retained for replay")
            finally:
                await self._cancel_and_await(self._journal_task)
        await self._cancel_and_await(self._persistwriter_task)
        await self.persistwriter.drain()
        for nick in self.conns.online_nicks():
            conn = self.conns.get(nick)
            if conn is not None and conn.sender_task is not None:
                conn.sender_task.cancel()


def create_app() -> FastAPI:
    shell = DevShell()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        setup_logging(gameconfig.LOG_LEVEL, gameconfig.LOG_FORMAT, gameconfig.LOG_FILE)  # 启动序:先配日志(connection.md)
        await shell.setup()  # 异步建表 + 种子 + 载入 + 建 world/gameloop(serving 前完成)
        shell.start()
        log.info("service ready env=%s seeded=%s", gameconfig.APP_ENV, gameconfig.DEV_SEED_USERS)
        try:
            yield
        finally:
            # 关闭无条件跑到 stop()(0083 / BUG-5):此前 `yield` 裸着,关闭路径上一旦抛异常或被取消,
            # stop() 被整体跳过 → drain 根本不执行,写缓冲里未落库的积分全丢、engine 连接池泄漏。
            # 「关闭必须 drain」是 connection.md / db.md 的关闭契约,不能挂在「关闭一切顺利」这个前提上。
            await shell.stop()

    app = FastAPI(lifespan=lifespan, title="Poker service")
    app.state.shell = shell
    app.add_middleware(BodyLimit)

    @app.get("/health/ready")
    async def readiness(response: Response):
        health = shell.health()
        if not health["ready"]:
            response.status_code = 503
        return health

    # 跨源放行:前端在 3000、后端在 8000,浏览器会先发预检,不回 CORS 头就整个请求被拦。
    # 来源白名单走 app/config(基础设施轨),不硬编码;留空表示同源部署、不需要 CORS。
    origins = [o.strip() for o in settings.CORS_ORIGINS.split(",") if o.strip()]
    if origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=origins,  # 明确列举,不用 "*":带凭据的请求下通配是无效的,也不该放任
            allow_methods=["POST"],
            allow_headers=["Content-Type"],
            expose_headers=["Retry-After"],  # 允许已配置来源的登录页读取 429 的冷却时间
        )
    # REST 大厅房间列表(唯一读 committed world 的 REST,见 app/rest/lobby.py);world 迟绑(setup() 后才建)。
    app.include_router(make_lobby_router(lambda: shell.world, shell.session_store))
    # REST 排行榜(读 DB 结算积分,见 app/rest/leaderboard.py);sessionmaker 迟绑(setup() 前已在 __init__ 建好)。
    app.include_router(make_leaderboard_router(lambda: shell.sessionmaker, shell.session_store, views=shell.balances.views))
    # 个人统计(0111):VPIP/PFR/3-Bet…、起手牌热力图、最近手牌;只看自己(见 app/rest/stats.py)。
    app.include_router(make_stats_router(lambda: shell.sessionmaker, shell.session_store))
    # 管理员加筹码账本(0115):只有 CHIP_ADMIN_NAME 能读(见 app/rest/admin.py)。
    app.include_router(make_admin_router(lambda: shell.sessionmaker, shell.session_store))

    def _notify(name: str, msg: ServerMessage) -> None:
        conn = shell.conns.by_account(name)
        if conn is not None:
            try:
                conn.outbound.put_nowait(msg)
            except asyncio.QueueFull:
                pass  # 慢客户端:错过这条推送无妨,界面会定时拉

    # 加筹码申请(0117):库里记申请,批准投 GrantChips 进 GameLoop;推送私发给申请人和在线管理员
    app.include_router(
        make_chips_router(
            lambda: shell.sessionmaker,
            shell.session_store,
            notify=_notify,
            submit=lambda cmd: shell.inbox.put_nowait(cmd),
            join_gate=shell.balances.join_gate,
            views=shell.balances.views,
            in_room=lambda uid: uid in shell.balances.views or any(u.uid == uid for u in shell.world.users.values()),
        )
    )
    # REST 手牌历史(读 DB,游标分页,见 app/rest/hands.py)。
    app.include_router(make_hands_router(lambda: shell.sessionmaker, shell.session_store))
    # 登录端点(P5:K_user 护密码、铸会话、K_user 加密下发 session,见 app/rest/login.py)。sessionmaker/session_store 迟绑。
    app.include_router(make_login_router(lambda: shell.sessionmaker, shell.session_store))
    # 用户资料(P5 REST 加密信封首个消费者:POST /user/me 走会话密钥信封,见 app/rest/profile.py / changes/0062)。
    app.include_router(make_media_router(lambda: shell.sessionmaker, shell.session_store))
    app.include_router(make_profile_router(lambda: shell.sessionmaker, shell.session_store, views=shell.balances.views))
    # 改昵称(仅大厅;presence 在 setup() 后才建 → 迟绑 getter,见 changes/0065)。
    app.include_router(
        make_nickname_router(
            lambda: shell.sessionmaker, shell.session_store, lambda: shell.presence, shell.conns,
            join_gate=shell.balances.join_gate,
            views=shell.balances.views,
        )
    )

    @app.websocket("/ws")
    async def secure_ws(ws: WebSocket, sid: str = Query(...)):  # type: ignore[valid-type]
        # sid 仅定位会话。认证期间不创建 Connection，不动已有信道和收发序号。
        await ws.accept()
        if not _origin_allowed(ws, origins):
            await ws.close(code=WS_CLOSE_UNAUTHENTICATED)
            return
        session = shell.session_store.lookup(sid, time.time())
        if session is None:
            await ws.close(code=WS_CLOSE_UNAUTHENTICATED)
            return
        try:
            ready = await _prove_session(ws, session, sid)
        except TimeoutError:
            ready = None
        except (WebSocketDisconnect, RuntimeError, OSError):
            return
        if ready is None or shell.session_store.lookup(sid, time.time()) is not session:
            await ws.close(code=WS_CLOSE_UNAUTHENTICATED)
            return
        # 校验身份时排除改昵称正在提交的窗口。只有证明有效的连接才进数据库。
        try:
            async with asyncio.timeout(max(1.0, gameconfig.DB_DRAIN_TIMEOUT_MS / 1000)), shell.balances.join_gate.for_uid(session.uid):
                identity = await load_identity_by_name(shell.sessionmaker, session.name)
        except Exception:
            log.exception("ws identity check unavailable")
            await ws.close(code=1011)
            return

        def may_connect() -> bool:
            member = shell.world.users.get(session.nickname) if shell.world else None
            other = shell.conns.get(session.nickname)
            return (
                shell.session_store.lookup(sid, time.time()) is session
                and (member is None or member.uid == session.uid)
                and (other is None or other.uid == session.uid)
            )

        if identity != (session.uid, session.nickname) or not may_connect():
            await ws.close(code=WS_CLOSE_UNAUTHENTICATED)
            return
        try:
            async with asyncio.timeout(gameconfig.WS_HANDSHAKE_SECONDS):
                await ws.send_bytes(ready)
        except TimeoutError:
            await ws.close(code=1011)
            return
        except (WebSocketDisconnect, RuntimeError, OSError):
            return
        # 发送确认也可能挂起。最后一次验身到注册同步执行，吊销或过期的连接不能挤掉现有连接。
        if not may_connect():
            await ws.close(code=WS_CLOSE_UNAUTHENTICATED)
            return
        session.confirmed = True
        conn = Connection.create(
            nick=session.nickname, session_id=sid, ws=ws, channel=_channel_for(session), session=session
        )
        await run_receiver(
            conn, shell.conns, shell.inbox, shell.timer, shell.sessionmaker, shell.world, shell.persist,
        )

    return app


app = create_app()  # uvicorn 入口:app.shell.lifespan:app
