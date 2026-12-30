import hashlib
from datetime import datetime

import pytest

from deploy.export_verified import verified_files


@pytest.fixture
def release(tmp_path):
    build = tmp_path / "frontend" / ".next"
    page = build / "server" / "app" / "index.html"
    page.parent.mkdir(parents=True)
    (build / "BUILD_ID").write_text("unit")
    page.write_bytes(b"login")
    return {
        "version": 2,
        "issued_at": "2026-01-01T00:00:00Z",
        "build": "unit",
        "entries": [{"type": "html", "path": "/", "size": 5, "sha256": hashlib.sha256(b"login").hexdigest()}],
    }


def test_v2_checks_bytes_without_clock(tmp_path, release, monkeypatch):
    monkeypatch.setattr("deploy.export_verified.time.time", lambda: 0)
    assert list(verified_files(tmp_path, release))[0][2] == b"login"
    monkeypatch.setattr("deploy.export_verified.time.time", lambda: 4_000_000_000)
    assert list(verified_files(tmp_path, release))[0][2] == b"login"
    release["entries"][0]["size"] += 1
    with pytest.raises(ValueError, match="asset differs"):
        list(verified_files(tmp_path, release))


def test_v1_still_enforces_validity(tmp_path, release, monkeypatch):
    release.update(version=1, expires_at="2026-01-02T00:00:00Z")
    start = datetime.fromisoformat(release["issued_at"]).timestamp()
    monkeypatch.setattr("deploy.export_verified.time.time", lambda: start)
    assert list(verified_files(tmp_path, release))
    for now in (start - 1, start + 86400):
        monkeypatch.setattr("deploy.export_verified.time.time", lambda: now)
        with pytest.raises(ValueError, match="window"):
            list(verified_files(tmp_path, release))


@pytest.mark.parametrize("changes", [
    {"version": 1}, {"version": 3}, {"version": True}, {"expires_at": None},
    {"issued_at": "2026-01-01"}, {"issued_at": "2026-01-01T00:00:00+08:00"},
])
def test_reject_mixed_versions_or_invalid_timestamp(tmp_path, release, changes):
    with pytest.raises(ValueError):
        list(verified_files(tmp_path, {**release, **changes}))
