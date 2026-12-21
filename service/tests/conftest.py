import pytest

from app import gameconfig


@pytest.fixture(autouse=True)
def _any_room_name(monkeypatch):
    # poker.env.example 里 ONLY_ROOM=dev(线上只开一张桌,0116);测试各自建房做隔离,这里放开。
    # 要测「只开一张桌」的用例自己再 setattr 回去。
    monkeypatch.setattr(gameconfig.config, "ONLY_ROOM", "")
