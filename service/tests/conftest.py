import pytest

from app import gameconfig


@pytest.fixture
def dev_accounts(monkeypatch):
    """只有显式声明的本地测试才以示例账号初始化其独立测试库。"""
    monkeypatch.setattr(gameconfig.config, "APP_ENV", "development")
    monkeypatch.setattr(gameconfig.config, "DEV_SEED_USERS", True)
    monkeypatch.setattr(gameconfig.config, "DEV_PASSWORD", gameconfig.DEMO_PASSWORD)
    monkeypatch.setattr(gameconfig.config, "DEV_KUSER", gameconfig.DEMO_KUSER)


@pytest.fixture(autouse=True)
def _any_room_name(monkeypatch):
    # poker.env.example 里 ONLY_ROOM=dev(线上只开一张桌,0116);测试各自建房做隔离,这里放开。
    # 要测「只开一张桌」的用例自己再 setattr 回去。
    monkeypatch.setattr(gameconfig.config, "ONLY_ROOM", "")
