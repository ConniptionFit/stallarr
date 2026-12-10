"""WP-1: config load/save must never lose the user's file (E-31, E-32, E-33)
and the login route must survive non-ASCII passwords (S-04)."""

import json
import stat
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from stallarr import config as config_module
from stallarr.config import Config


@pytest.fixture
def cfg_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(config_module, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config_module, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(config_module, "LOAD_ERROR", None)
    monkeypatch.setattr(config_module.time, "sleep", lambda _s: None)
    for key in list(__import__("os").environ):
        if key.startswith("STALLARR_"):
            monkeypatch.delenv(key)
    return tmp_path


def test_malformed_json_is_left_alone_and_nothing_is_written(cfg_dir):
    path = cfg_dir / "config.json"
    path.write_text('{"web": {"password": "secret"', "utf-8")
    before = path.read_bytes()

    cfg = config_module.load()

    assert path.read_bytes() == before
    assert not (cfg_dir / "config.json.corrupt").exists()
    assert config_module.LOAD_ERROR
    assert cfg.recovery.enabled is False
    with pytest.raises(config_module.ConfigReadOnly):
        config_module.save(cfg)
    assert path.read_bytes() == before


def test_transient_read_error_is_retried(cfg_dir, monkeypatch):
    path = cfg_dir / "config.json"
    path.write_text(json.dumps({"scan_interval_minutes": 7}), "utf-8")
    real = type(path).read_text
    calls = {"n": 0}

    def flaky(self, *a, **k):
        if self.name == "config.json":
            calls["n"] += 1
            if calls["n"] < 3:
                raise OSError("stale file handle")
        return real(self, *a, **k)

    monkeypatch.setattr(type(path), "read_text", flaky)
    assert config_module.load().scan_interval_minutes == 7


def test_persistent_read_error_fails_startup_without_touching_the_file(cfg_dir, monkeypatch):
    path = cfg_dir / "config.json"
    path.write_text("{}", "utf-8")
    real = type(path).read_text

    def broken(self, *a, **k):
        if self.name == "config.json":
            raise OSError("input/output error")
        return real(self, *a, **k)

    monkeypatch.setattr(type(path), "read_text", broken)
    with pytest.raises(config_module.ConfigUnreadable):
        config_module.load()
    assert path.read_bytes() == b"{}"
    assert not (cfg_dir / "config.json.corrupt").exists()


def test_save_keeps_a_backup_and_writes_private_file(cfg_dir):
    cfg = Config()
    config_module.save(cfg)
    cfg.scan_interval_minutes = 22
    config_module.save(cfg)

    assert json.loads((cfg_dir / "config.json.bak").read_text())["scan_interval_minutes"] == 10
    assert stat.S_IMODE((cfg_dir / "config.json").stat().st_mode) == 0o600


def test_env_pinned_values_are_not_written_to_the_file(cfg_dir, monkeypatch):
    (cfg_dir / "config.json").write_text(
        json.dumps({"qbittorrent": {"password": "from-file"}}), "utf-8"
    )
    monkeypatch.setenv("STALLARR_QBIT_PASSWORD", "env-only")
    monkeypatch.setenv("STALLARR_WEB_PASSWORD", "env-web")

    cfg = config_module.load()
    assert cfg.qbittorrent.password == "env-only"
    cfg.scan_interval_minutes = 15
    config_module.save(cfg)

    saved = json.loads((cfg_dir / "config.json").read_text())
    assert saved["qbittorrent"]["password"] == "from-file"
    assert "password" not in saved["web"]
    assert saved["scan_interval_minutes"] == 15
    assert "env-only" not in (cfg_dir / "config.json").read_text()


@pytest.mark.parametrize(
    "path",
    [
        ("scan_interval_minutes",),
        ("history_retention_days",),
        ("recovery", "max_attempts_per_step"),
        ("recovery", "delete_min_age_hours"),
        ("notify", "dedupe_hours"),
    ],
)
@pytest.mark.parametrize("bad", [0, -1])
def test_numeric_settings_reject_zero_and_negative(path, bad):
    data: dict = {}
    cursor = data
    for part in path[:-1]:
        cursor = cursor.setdefault(part, {})
    cursor[path[-1]] = bad
    with pytest.raises(ValidationError):
        Config.model_validate(data)


def test_fractions_and_log_level_are_validated():
    with pytest.raises(ValidationError):
        Config.model_validate({"recovery": {"delete_max_tracker_fraction": 1.5}})
    with pytest.raises(ValidationError):
        Config.model_validate({"log_level": "LOUD"})
    assert Config.model_validate({"log_level": "debug"}).log_level == "DEBUG"


def test_zero_stays_legal_where_it_has_a_meaning():
    cfg = Config.model_validate(
        {"rules": {"recheck_escalated_days": 0}, "discovery": {"max_disk_gb": 0}}
    )
    assert cfg.rules.recheck_escalated_days == 0
    assert cfg.discovery.max_disk_gb == 0


def test_an_old_file_with_out_of_range_values_still_loads_clamped(cfg_dir):
    (cfg_dir / "config.json").write_text(
        json.dumps({"history_retention_days": 0, "recovery": {"delete_min_age_hours": -5}}),
        "utf-8",
    )
    cfg = config_module.load()
    assert cfg.history_retention_days == 1
    assert cfg.recovery.delete_min_age_hours == 1


# --- S-04 --------------------------------------------------------------------


def _login_client(password: str) -> TestClient:
    from stallarr.web.routes import build_router

    app = FastAPI()
    app.state.service = SimpleNamespace(cfg=Config.model_validate({"web": {"password": password}}))
    app.include_router(build_router())
    return TestClient(app)


@pytest.fixture(autouse=False)
def fast_sleep(monkeypatch):
    import asyncio

    async def _no_sleep(_s):
        return None

    monkeypatch.setattr(asyncio, "sleep", _no_sleep)


def test_non_ascii_password_login_works_and_wrong_one_is_401(fast_sleep):
    client = _login_client("pässword")
    assert client.post("/api/auth/login", json={"password": "pässword"}).status_code == 200
    assert client.post("/api/auth/login", json={"password": "passwörd"}).status_code == 401
    assert client.post("/api/auth/login", json={"password": "plain"}).status_code == 401


def test_non_ascii_cookie_token_is_rejected_not_an_exception():
    import time

    from stallarr.web.routes import _session_subject

    assert _session_subject("key", f"{int(time.time()) + 60}.ä.ö") is None
