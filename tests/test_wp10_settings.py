"""WP-10: saving settings rebuilds only what changed and never under a scan."""

from __future__ import annotations

import asyncio

from stallarr import config as config_module
from stallarr.config import Config
from stallarr.service import StallarrService


def _service(monkeypatch, mutate):
    svc = StallarrService(Config())
    built = []

    async def fake_build(**kwargs):
        built.append(kwargs)

    async def fake_refresh():
        built.append("probe")

    new = Config()
    mutate(new)
    monkeypatch.setattr(config_module, "load", lambda: new)
    monkeypatch.setattr(svc, "_build", fake_build)
    monkeypatch.setattr(svc, "refresh_tracker_status", fake_refresh)
    return svc, built


async def test_changing_the_log_level_rebuilds_nothing(monkeypatch):
    svc, built = _service(monkeypatch, lambda c: setattr(c, "log_level", "DEBUG"))

    await svc.reload()

    assert built == []


async def test_changing_a_notification_setting_does_not_touch_the_client_or_trackers(monkeypatch):
    svc, built = _service(monkeypatch, lambda c: setattr(c.notify, "dedupe_hours", 3))

    await svc.reload()

    assert built == []


async def test_changing_qbittorrent_rebuilds_only_the_client(monkeypatch):
    svc, built = _service(monkeypatch, lambda c: setattr(c.qbittorrent, "url", "http://other:8080"))

    await svc.reload()

    assert built == [
        {"client": True, "router": False, "arrs": False, "engine": False, "probe": False}
    ]


async def test_prowlarr_is_not_synced_when_its_settings_did_not_change(monkeypatch):
    svc, _ = _service(monkeypatch, lambda c: setattr(c, "log_level", "DEBUG"))
    called = []

    async def sync():
        called.append(1)
        return False

    monkeypatch.setattr(svc, "_auto_sync_prowlarr", sync)

    await svc.reload()

    assert called == []


async def test_the_rebuild_waits_for_a_scan_in_flight(monkeypatch):
    svc, built = _service(monkeypatch, lambda c: setattr(c.qbittorrent, "url", "http://other:8080"))
    await svc._scan_lock.acquire()

    task = asyncio.create_task(svc.reload())
    await asyncio.sleep(0.05)
    assert built == [], "the client must not be replaced under a running scan"

    svc._scan_lock.release()
    await task
    assert len(built) == 1


async def test_request_reload_returns_at_once_and_folds_repeats(monkeypatch):
    svc, built = _service(monkeypatch, lambda c: setattr(c.qbittorrent, "url", "http://other:8080"))
    await svc._scan_lock.acquire()

    svc.request_reload()
    svc.request_reload()
    svc.request_reload()
    await asyncio.sleep(0.05)
    assert built == []

    svc._scan_lock.release()
    await asyncio.wait_for(svc._reload_task, 2)
    assert 1 <= len(built) <= 2


# --- A-05, A-08, A-09, A-07 --------------------------------------------------

import types  # noqa: E402

from conftest import make_torrent  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from stallarr import db  # noqa: E402
from stallarr.models import Ailment, Diagnosis, Finding, TorrentState  # noqa: E402
from stallarr.web import security  # noqa: E402


def _app(svc):
    from stallarr.main import create_app

    app = create_app()
    app.state.service = svc
    return TestClient(app)


class _Client:
    def __init__(self, torrents):
        self.torrents = torrents

    async def list_torrents(self):
        return self.torrents


def _stub(torrents, diagnoses=(), scanned=()):
    from stallarr.trackers import TrackerRouter

    client = _Client(torrents)

    async def torrent_view(max_age=None):
        return await client.list_torrents()

    return types.SimpleNamespace(
        cfg=Config(),
        ready=True,
        client=client,
        torrent_view=torrent_view,
        router=TrackerRouter({}),
        last_diagnoses=list(diagnoses),
        last_scanned=set(scanned),
        last_scan=types.SimpleNamespace(finished_at=123.0),
    )


async def test_the_torrents_tab_shows_what_the_last_scan_decided():
    await db.init()
    sick = make_torrent(infohash="a" * 40, name="Sick")
    cleared = make_torrent(infohash="b" * 40, name="Cleared")
    # Locally this one would read as a deleted torrent; the scan's lookup said it exists.
    from stallarr.models import TrackerEntry

    cleared.trackers = [
        TrackerEntry(url="https://x.example/announce/k", status=4, message="Torrent not registered with this tracker.")
    ]
    scan_said = Diagnosis(torrent=sick, findings=[Finding(Ailment.HIT_AND_RUN_RISK, "owed")])
    svc = _stub([sick, cleared], [scan_said], scanned={sick.infohash, cleared.infohash})
    security.throttle.reset()

    body = _app(svc).get("/api/torrents").json()

    rows = {r["name"]: r for r in body["torrents"]}
    assert rows["Sick"]["healthy"] is False
    assert rows["Cleared"]["healthy"] is True
    assert body["as_of"] == 123.0


async def test_a_torrent_added_since_the_scan_is_diagnosed_locally():
    await db.init()
    fresh = make_torrent(infohash="c" * 40, name="New", state=TorrentState.PAUSED, raw_state="stoppedUP", tags=["stallarr:repairing"])
    svc = _stub([fresh])

    rows = _app(svc).get("/api/torrents").json()["torrents"]

    assert rows[0]["healthy"] is False


def test_a_rejected_save_does_not_echo_the_value(monkeypatch):
    svc = _stub([])
    svc.request_reload = lambda **_: None

    r = _app(svc).put("/api/config", json={"scan_interval_minutes": "not-a-number-SECRETVALUE"})

    assert r.status_code == 400
    assert "SECRETVALUE" not in r.text


async def test_history_rows_from_the_same_second_keep_their_order():
    await db.init()
    for n in range(3):
        await db.add_history(infohash="o" * 40, name="n", tracker="t", ailment="a", action=f"step{n}", ok=True, dry_run=False, message="")

    rows = await db.get_history(10, infohash="o" * 40)

    assert [r["action"] for r in rows][:3] == ["step2", "step1", "step0"]


def test_the_page_and_static_files_must_be_revalidated():
    svc = _stub([])

    r = _TestStatic(svc)

    assert r.headers["cache-control"] == "no-cache"


def _TestStatic(svc):
    return _app(svc).get("/static/js/core.js")


# --- A-02, A-06 --------------------------------------------------------------


def _config_app(monkeypatch, tmp_path):
    monkeypatch.setattr(config_module, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config_module, "CONFIG_PATH", tmp_path / "config.json")
    svc = _stub([])
    reloads = []
    svc.request_reload = lambda **kw: reloads.append(kw)
    config_module.save(svc.cfg)
    security.throttle.reset()
    return svc, _app(svc), reloads


def test_a_save_made_against_an_older_file_is_refused(monkeypatch, tmp_path):
    _svc, client, _ = _config_app(monkeypatch, tmp_path)
    revision = client.get("/api/config").json()["revision"]

    assert client.put("/api/config", json={"history_retention_days": 20, "_revision": revision}).status_code == 200
    stale = client.put("/api/config", json={"history_retention_days": 25, "_revision": revision})

    assert stale.status_code == 409


def test_an_explicit_empty_string_clears_a_saved_secret(monkeypatch, tmp_path):
    svc, client, _ = _config_app(monkeypatch, tmp_path)
    svc.cfg.notify.ntfy_token = "tk_secret"
    config_module.save(svc.cfg)

    assert client.put("/api/config", json={"notify": {"ntfy_token": ""}}).status_code == 200

    assert config_module.load().notify.ntfy_token == ""


def test_blanking_the_web_password_also_drops_its_hash(monkeypatch, tmp_path):
    from stallarr import passwords

    svc, client, _ = _config_app(monkeypatch, tmp_path)
    svc.cfg.web.password_hash = passwords.hash_password("pw")
    config_module.save(svc.cfg)
    # The instance is guarded, so sign in first.
    assert client.post("/api/auth/login", json={"password": "pw"}).status_code == 200

    assert client.put("/api/config", json={"web": {"password": ""}}).status_code == 200

    assert config_module.load().web.password_hash == ""


def test_removing_a_prowlarr_tracker_stops_the_next_sync_bringing_it_back(monkeypatch, tmp_path):
    from stallarr.config import TrackerConfig
    from stallarr.integrations.prowlarr import Proposal, apply

    svc, client, reloads = _config_app(monkeypatch, tmp_path)
    svc.cfg.trackers["seedpool"] = TrackerConfig(source="prowlarr", url="https://seedpool.org")
    config_module.save(svc.cfg)

    r = client.delete("/api/trackers/seedpool")

    assert r.status_code == 200 and r.json()["excluded"] is True
    saved = config_module.load()
    assert "seedpool" not in saved.trackers
    result = apply(
        saved,
        [Proposal(tracker_id="seedpool", name="Seedpool", url="https://seedpool.org", hosts=["seedpool.org"], values={})],
    )
    assert "seedpool" not in saved.trackers
    assert result["skipped"][0]["tracker_id"] == "seedpool"
    assert reloads


def test_removing_an_unknown_tracker_is_404(monkeypatch, tmp_path):
    _, client, _ = _config_app(monkeypatch, tmp_path)

    assert client.delete("/api/trackers/nope").status_code == 404


def test_every_script_the_page_loads_exists():
    # The dashboard is split into classic scripts listed in index.html; a
    # renamed or missing file would only show up as a blank page.
    import re

    from stallarr.main import STATIC_DIR

    html = (STATIC_DIR / "index.html").read_text()
    scripts = re.findall(r'<script src="/static/([^"]+)"', html)
    assert "js/core.js" in scripts and scripts[-1] == "js/boot.js"
    for path in scripts:
        assert (STATIC_DIR / path).is_file(), path
