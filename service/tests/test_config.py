# 基础设施配置收编(0045):app/config.Settings —— DATABASE_URL env 驱动 + 安全 dev 默认。
# 不验真实值(随本地 .env / 环境漂移),只验机制:缺省 None、env 覆盖、engine 方言回落。

from contextlib import nullcontext
from pathlib import Path
import runpy
from types import SimpleNamespace

import pytest
import sqlalchemy
from alembic import context
from alembic.config import Config

import app.config
from app import gameconfig
from app.config import Settings
from app.db import engine


def test_database_url_defaults_to_none_without_env(monkeypatch):
    # 无 env 变量、不读 .env 文件 → None(免 .env 也能跑:消费方套方言默认)。
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert Settings(_env_file=None).DATABASE_URL is None


def test_database_url_env_override(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@h:5432/poker")
    assert Settings(_env_file=None).DATABASE_URL == "postgresql+psycopg://u:p@h:5432/poker"


def test_engine_url_falls_back_to_async_sqlite(monkeypatch):
    # engine.database_url():DATABASE_URL 缺省 → 异步 sqlite 默认(注意是 +aiosqlite,非 alembic 的同步 sqlite)。
    monkeypatch.setattr(app.config.settings, "DATABASE_URL", None)
    assert engine.database_url() == engine.DEFAULT_DATABASE_URL
    assert engine.database_url().startswith("sqlite+aiosqlite")
    assert engine.database_url(migration=True) == "sqlite:///./poker.db"


def test_engine_url_uses_configured(monkeypatch):
    monkeypatch.setattr(app.config.settings, "DATABASE_URL", "postgresql+psycopg://u:p@h/db")
    assert engine.database_url() == "postgresql+psycopg://u:p@h/db"


def test_engine_url_empty_string_falls_back(monkeypatch):
    # 空串(如 .env 里 `DATABASE_URL=`)falsy → 回落默认(`or` 兜 None 与 "")。
    monkeypatch.setattr(app.config.settings, "DATABASE_URL", "")
    assert engine.database_url() == engine.DEFAULT_DATABASE_URL


@pytest.fixture
def production(monkeypatch):
    monkeypatch.setattr(gameconfig.config, "APP_ENV", "production")
    monkeypatch.setattr(app.config.settings, "DATABASE_URL", None)

    def unexpected(*args, **kwargs):
        pytest.fail("database validation must precede engine creation")

    monkeypatch.setattr(engine, "create_async_engine", unexpected)
    monkeypatch.setattr(sqlalchemy, "engine_from_config", unexpected)


@pytest.mark.parametrize("raw", [
    None, "", "   ", "sqlite:///wrong.db", "sqlite+aiosqlite://", "mysql://db/unit",
    "postgresql://db/unit", "postgresql+asyncpg://db/unit", "postgresql+psycopg://",
    "postgresql+psycopg://db/", "postgresql+psycopg://db:bad/unit",
    "postgresql+psycopg://db:70000/unit", "postgresql+psycopg://db/unit name",
    "invalid-connection-marker",
])
def test_production_rejects_invalid_target_before_engine_creation(production, monkeypatch, raw):
    monkeypatch.setattr(app.config.settings, "DATABASE_URL", raw)
    with pytest.raises(ValueError, match="DATABASE_URL") as exc:
        engine.make_engine()
    assert "invalid-connection-marker" not in str(exc.value) and exc.value.__context__ is None
    with pytest.raises(ValueError, match="DATABASE_URL"):
        engine.database_url(migration=True)


def test_production_checks_explicit_overrides_and_hides_sql_parameters(production, monkeypatch):
    raw = "postgresql+psycopg://db.invalid/unit"
    monkeypatch.setattr(app.config.settings, "DATABASE_URL", raw)
    for override in ("", "sqlite+aiosqlite://"):
        with pytest.raises(ValueError, match="DATABASE_URL"):
            engine.make_engine(override)

    def capture(url, **kwargs):
        assert url == raw and kwargs["hide_parameters"]
        return SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))

    monkeypatch.setattr(engine, "create_async_engine", capture)
    engine.make_engine()
    assert engine.database_url("postgresql+psycopg:///unit") == "postgresql+psycopg:///unit"


async def test_storage_cli_refuses_missing_production_database(production):
    from scripts.storage_report import main

    with pytest.raises(ValueError, match="DATABASE_URL"):
        await main()


@pytest.mark.parametrize("offline", [True, False])
def test_alembic_production_uses_the_same_database_guard(production, monkeypatch, offline):
    from app.db.deployment import InstanceLock

    connection = SimpleNamespace(engine=SimpleNamespace(url=object()))
    acquired = []
    monkeypatch.setattr(InstanceLock, "acquire", lambda self, url: acquired.append(url))
    monkeypatch.setattr(sqlalchemy, "inspect", lambda conn: SimpleNamespace(has_table=lambda name: False))
    path = Path(__file__).parents[1] / "alembic" / "env.py"
    monkeypatch.setattr(context, "config", Config(), raising=False)
    monkeypatch.setattr(context, "is_offline_mode", lambda: offline)
    monkeypatch.setattr(context, "begin_transaction", nullcontext)
    monkeypatch.setattr(context, "run_migrations", lambda: None)
    observed = []
    monkeypatch.setattr(context, "configure", lambda **kw: observed.append(kw))
    with pytest.raises(ValueError, match="DATABASE_URL"):
        runpy.run_path(str(path))
    assert not observed

    raw = "postgresql+psycopg://db.invalid/unit?application_name=unit%20test"
    monkeypatch.setattr(app.config.settings, "DATABASE_URL", raw)

    def capture(section, **kwargs):
        assert section["sqlalchemy.url"] == raw and kwargs["hide_parameters"]
        return SimpleNamespace(connect=lambda: nullcontext(connection))

    monkeypatch.setattr(sqlalchemy, "engine_from_config", capture)
    runpy.run_path(str(path))
    if offline:
        assert observed[0]["url"] == raw
        assert not acquired
    else:
        assert observed[0]["connection"] is connection
        assert acquired == [connection.engine.url]


def test_env_file_read_when_no_env_var(tmp_path, monkeypatch):
    # 无 os.environ 时读 .env 文件值(0045 接 .env 的核心:文件确实被加载)。
    envfile = tmp_path / ".env"
    envfile.write_text("DATABASE_URL=sqlite:///from_file.db\n", encoding="utf-8")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert Settings(_env_file=str(envfile)).DATABASE_URL == "sqlite:///from_file.db"


def test_env_var_beats_env_file(tmp_path, monkeypatch):
    # 不变量 d:os.environ 优先于 .env 文件(pydantic-settings 源优先级;dev.md「os.environ 优先覆盖 .env」)。
    # 钉死该优先级——防未来改成「先 load_dotenv 再读」之类让文件反压 env 的回归。
    envfile = tmp_path / ".env"
    envfile.write_text("DATABASE_URL=sqlite:///from_file.db\n", encoding="utf-8")
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://env:wins@h/db")
    assert Settings(_env_file=str(envfile)).DATABASE_URL == "postgresql+psycopg://env:wins@h/db"
