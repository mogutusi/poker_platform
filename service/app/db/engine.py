# async engine + session 工厂(P4 三之二)。DATABASE_URL 经 app/config.settings 读(env > .env;0045 收编)。
# OrmPersister 持本模块产的 sessionmaker(自有 session,不复用请求级注入,见 db.md「事务分组 & session」)。

from sqlalchemy import event, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from app import gameconfig
from app.config import settings

# 缺省本地 sqlite(dev/测试);postgres 走 postgresql+psycopg://(psycopg v3 异步,无需 asyncpg)。
DEFAULT_DATABASE_URL = "sqlite+aiosqlite:///./poker.db"


def database_url(url: str | None = None, *, migration: bool = False) -> str:
    """服务、CLI 和 Alembic 共用，连接前检查目标。开发模式区分同步与异步 SQLite。"""
    if gameconfig.APP_ENV == "development":
        return url or settings.DATABASE_URL or ("sqlite:///./poker.db" if migration else DEFAULT_DATABASE_URL)

    raw = settings.DATABASE_URL if url is None else url
    if raw and not any(c.isspace() for c in raw):
        try:
            target = make_url(raw)
            # 支持 TCP 和本机 Unix socket。必须明确库名，避免依赖驱动隐式选择。
            if (target.drivername == "postgresql+psycopg"
                    and target.database and target.database.strip()
                    and (target.port is None or 1 <= target.port <= 65535)):
                return raw
        except (ArgumentError, ValueError):
            # SQLAlchemy 的解析异常可能包含完整连接串。统一返回不带输入值的错误。
            pass
    raise ValueError("APP_ENV=production requires a postgresql+psycopg DATABASE_URL with a database name")


def make_engine(url: str | None = None, **kwargs) -> AsyncEngine:
    # 缺 url 取 database_url();kwargs 透传 create_async_engine(测试传 StaticPool 共享内存库)。
    if gameconfig.APP_ENV == "production":
        kwargs.setdefault("connect_args", {"options": (
            f"-c lock_timeout={gameconfig.DB_LOCK_TIMEOUT_MS} -c statement_timeout={gameconfig.DB_STATEMENT_TIMEOUT_MS}"
        )})
        kwargs["hide_parameters"] = True
    engine = create_async_engine(database_url(url), **kwargs)
    if engine.dialect.name == "sqlite":
        # sqlite 默认不强制外键,每连接需 PRAGMA foreign_keys=ON——使其与 postgres 一致地强制 FK
        # (HandParticipant.uid→user.id / hand_id→handrecord.id,见 db.md);否则脏 FK 静默写入。
        @event.listens_for(engine.sync_engine, "connect")
        def _enable_sqlite_fk(dbapi_conn, _record):  # type: ignore[no-untyped-def]
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            cur.close()

    return engine


def make_sessionmaker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    # expire_on_commit=False:commit 后不主动过期对象、省一次 refresh 往返;本写路径 commit 后不再读对象。
    return async_sessionmaker(engine, expire_on_commit=False)


async def check_database(engine: AsyncEngine) -> None:
    from app.db.deployment import verify
    async with engine.connect() as conn:
        await conn.run_sync(verify)


async def create_all(engine: AsyncEngine) -> None:
    # 已经由 Alembic 管理的库禁止自动建表，否则会抢在版本迁移前创建同名表。
    from app.db.models import ChipRequest, PlayerHandStat
    from sqlmodel import SQLModel

    def bootstrap(conn):
        schema = inspect(conn)
        index = next(i for i in ChipRequest.__table__.indexes if i.name == "uq_chiprequest_pending_uid")
        from app.db.deployment import verify, check_purpose
        if gameconfig.APP_ENV == "production" or schema.has_table("alembic_version"):
            verify(conn)
            return
        bound = schema.has_table("deploymentstate")
        if bound:
            check_purpose(conn)
        elif gameconfig.OPERATION_MODE == "trial" and schema.has_table("user"):
            if conn.scalar(text('SELECT EXISTS (SELECT 1 FROM "user")')):
                raise RuntimeError("Create a separate empty trial database")
        SQLModel.metadata.create_all(conn)
        # 仅旧的无版本开发库可能仍保留 40 KiB 的静图限制。生产、版本化库只允许按版本升级。
        if any(c.get("name") == "ck_mediablob_bytes" and "40960" in c["sqltext"]
               for c in schema.get_check_constraints("mediablob")):
            from alembic.migration import MigrationContext
            from alembic.operations import Operations
            from app.db.models import MediaBlob
            from app.media_config import MEDIA_STORAGE_CEILING

            # SQLite 内联外键的反射可能遗漏 ON DELETE CASCADE。显式使用已知列和外键定义。
            operations = Operations(MigrationContext.configure(conn))
            with operations.batch_alter_table("mediablob", copy_from=MediaBlob.__table__) as batch:
                batch.drop_constraint("ck_mediablob_bytes", type_="check")
                batch.create_check_constraint("ck_mediablob_bytes", f"length(content) BETWEEN 1 AND {MEDIA_STORAGE_CEILING}")
        if not bound:
            initial = gameconfig.TRIAL_INITIAL_POINTS if gameconfig.OPERATION_MODE == "trial" else 0
            conn.execute(text("INSERT INTO deploymentstate (id, mode, initial_points) VALUES (1, :mode, :points)"),
                         {"mode": gameconfig.OPERATION_MODE, "points": initial})
        # 未纳入 Alembic 的旧开发库保留原有逐手统计，启动后按批生成前缀。
        columns = {c["name"] for c in schema.get_columns("playerhandstat")}
        for name, kind in (("ordinal", "INTEGER"), ("net_through", "BIGINT"), ("sd_through", "BIGINT")):
            if name not in columns:
                conn.exec_driver_sql(f"ALTER TABLE playerhandstat ADD COLUMN {name} {kind}")
        next(i for i in PlayerHandStat.__table__.indexes
             if i.name == "uq_playerhandstat_uid_ordinal").create(conn, checkfirst=True)
        # create_all 不补已有表的索引。非版本化的旧开发库也要满足同一约束。
        try:
            index.create(conn, checkfirst=True)
        except IntegrityError as exc:
            raise RuntimeError("Resolve duplicate pending chip requests before starting this service") from exc

    async with engine.begin() as conn:
        await conn.run_sync(bootstrap)
