# Alembic 环境(重构后:重定向到新架构 app/db/ 模型)。用法见 docs/db-migrations.md。
#
# 在线和离线迁移与服务、CLI 共用同一数据库校验。生产必须显式指定 PostgreSQL。

from logging.config import fileConfig

from sqlalchemy import engine_from_config, inspect, pool
from app.db.deployment import InstanceLock, check_purpose
from sqlmodel import SQLModel

from alembic import context
from app.db.engine import database_url

import app.db.models  # noqa: F401  仅此一行注册新架构表到 SQLModel.metadata(单一事实源)

config = context.config
# ConfigParser 使用 % 做插值，保留 URL 中已有的百分号编码。
config.set_main_option("sqlalchemy.url", database_url(migration=True).replace("%", "%%"))

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = SQLModel.metadata


def run_migrations_offline() -> None:
    # 离线:不连库,只据 metadata 出 SQL(`alembic upgrade head --sql`)。
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    # 在线:连库执行迁移(`alembic upgrade head` / autogenerate 比对)。
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
        hide_parameters=True,
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            render_as_batch=True,  # sqlite ALTER 走 batch 重建;postgres 无害
        )
        lock = InstanceLock()
        command = getattr(config.cmd_opts, "cmd", None)
        writing = not command or command[0].__name__ in {"upgrade", "downgrade", "stamp"}
        if writing:
            lock.acquire(connection.engine.url)
        try:
            with context.begin_transaction():
                if inspect(connection).has_table("deploymentstate"):
                    check_purpose(connection)
                context.run_migrations()
        finally:
            lock.close()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
