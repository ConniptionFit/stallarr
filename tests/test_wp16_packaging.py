"""WP-16: health states and the backup command."""

import asyncio
import sqlite3
import time
import types

from stallarr import __main__ as entry
from stallarr import db
from stallarr.config import Config


async def test_backup_writes_a_consistent_database_copy(tmp_path):
    await db.init()
    entry.backup(str(tmp_path))
    [folder] = list(tmp_path.iterdir())
    conn = sqlite3.connect(folder / "stallarr.db")
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    finally:
        conn.close()
    assert "history" in tables


def _health_app(**state):
    from fastapi.testclient import TestClient

    from stallarr.main import create_app

    cfg = Config()
    app = create_app()
    service = types.SimpleNamespace(
        ready=True,
        client_status={"connected": True},
        last_scan=types.SimpleNamespace(finished_at=time.time() - 30),
        cfg=cfg,
        _task=None,
    )
    for k, v in state.items():
        setattr(service, k, v)
    app.state.service = service
    return TestClient(app)


def test_health_is_ok_degraded_or_unhealthy():
    assert _health_app().get("/health").json()["status"] == "ok"
    r = _health_app(client_status={"connected": False}).get("/health")
    assert r.status_code == 200 and r.json()["status"] == "degraded"
    old = types.SimpleNamespace(finished_at=time.time() - 4 * 600)
    r = _health_app(last_scan=old).get("/health")
    assert r.status_code == 503 and r.json()["status"] == "unhealthy"
    starting = types.SimpleNamespace(finished_at=0)
    assert _health_app(last_scan=starting).get("/health").json()["status"] == "starting"


async def test_a_dead_scan_task_is_unhealthy():
    async def nothing():
        return None

    task = asyncio.create_task(nothing())
    await task
    r = _health_app(_task=task).get("/health")
    assert r.status_code == 503
