"""启动、运维命令、迁移共用的数据库边界。"""
from functools import lru_cache
from pathlib import Path

from alembic.script import ScriptDirectory
from sqlalchemy import inspect, text
from sqlalchemy.engine import Connection, URL
from sqlmodel import SQLModel

from app import gameconfig
from app.db.models import DeploymentState


@lru_cache(maxsize=1)
def schema_head() -> str:
    heads = ScriptDirectory(str(Path(__file__).resolve().parents[2] / "alembic")).get_heads()
    if len(heads) != 1:
        raise RuntimeError("Expected a single Alembic head")
    return heads[0]


def check_purpose(conn: Connection) -> None:
    expected = gameconfig.TRIAL_INITIAL_POINTS if gameconfig.OPERATION_MODE == "trial" else 0
    row = conn.execute(text("SELECT mode, initial_points FROM deploymentstate WHERE id = 1")).one_or_none()
    if row != (gameconfig.OPERATION_MODE, expected):
        raise RuntimeError("OPERATION_MODE or opening points do not match this database")


def verify(conn: Connection) -> None:
    schema = inspect(conn)
    tables = set(schema.get_table_names())
    if "alembic_version" in tables:
        if conn.execute(text("SELECT version_num FROM alembic_version")).scalars().all() != [schema_head()]:
            raise RuntimeError("Database revision mismatch. Run alembic upgrade head before starting this service")
    elif gameconfig.APP_ENV == "production":
        raise RuntimeError("Unversioned database. Run alembic upgrade head before starting this service")
    if DeploymentState.__tablename__ not in tables:
        raise RuntimeError("Database purpose missing. Run alembic upgrade head before starting this service")
    check_purpose(conn)
    for name, table in SQLModel.metadata.tables.items():
        if name not in tables or set(table.c.keys()) - {c["name"] for c in schema.get_columns(name)}:
            raise RuntimeError(f"Incomplete schema in {name}. Check migrations and restore before startup")
        unique = {idx.name for idx in table.indexes if idx.unique}
        if unique and unique - {idx["name"] for idx in schema.get_indexes(name) if idx["unique"]}:
            raise RuntimeError(f"Missing unique index in {name}. Check database migrations")


class InstanceLock:
    """同一主机同一部署目录内，禁止同时恢复和运行第二个 World。进程退出由内核释放。"""
    def __init__(self) -> None:
        self._handle = None

    def acquire(self, url: URL) -> None:
        if gameconfig.APP_ENV != "production":
            return
        import fcntl
        import hashlib

        directory = Path(gameconfig.RECOVERY_ROOT) if gameconfig.RECOVERY_ROOT else Path(__file__).resolve().parents[2] / ".poker-recovery"
        directory.mkdir(mode=0o700, exist_ok=True)
        key = hashlib.sha256((url.database or "").encode()).hexdigest()
        handle = (directory / f"{key}.lock").open("a")
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            handle.close()
            raise RuntimeError("This database already has a running service or migration on this host") from exc
        self._handle = handle

    def close(self) -> None:
        if self._handle is not None:
            self._handle.close()
            self._handle = None
