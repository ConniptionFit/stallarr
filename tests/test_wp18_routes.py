"""K-03: every guarded route refuses an unauthenticated caller."""

import types

import pytest
from fastapi.testclient import TestClient

from stallarr import passwords
from stallarr.config import Config
from stallarr.main import create_app

GET_ROUTES = [
    "/api/status", "/api/config", "/api/torrents", "/api/history", "/api/logs",
    "/api/discovery", "/api/seeding", "/api/tracker-stats", "/api/unmatched-hosts", "/api/meta",
]
POST_ROUTES = [
    "/api/scan", "/api/discovery/refresh", "/api/prowlarr/import", "/api/prowlarr/preview",
    "/api/prowlarr/test", "/api/discovery/grab",
]


@pytest.fixture
def client():
    cfg = Config()
    cfg.web.password = ""
    cfg.web.password_hash = passwords.hash_password("secret-pass")
    cfg.web.session_secret = "s" * 32
    app = create_app()
    app.state.service = types.SimpleNamespace(
        cfg=cfg, client_status={}, ready=True,
        last_scan=types.SimpleNamespace(finished_at=0),
    )
    return TestClient(app)


@pytest.mark.parametrize("path", GET_ROUTES)
def test_guarded_get_routes_answer_401_without_a_session(client, path):
    assert client.get(path).status_code == 401


@pytest.mark.parametrize("path", POST_ROUTES)
def test_guarded_post_routes_answer_401_without_a_session(client, path):
    assert client.post(path, json={}).status_code == 401


def test_a_wrong_password_is_refused_and_a_right_one_signs_in(client):
    assert client.post("/api/auth/login", json={"password": "nope"}).status_code in (401, 403)
    ok = client.post("/api/auth/login", json={"password": "secret-pass"})
    assert ok.status_code == 200
