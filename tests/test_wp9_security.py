"""WP-9: security hardening of the web layer."""

from __future__ import annotations

import types

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel

from stallarr import config as config_module
from stallarr import passwords
from stallarr.config import ArrConfig, Config, TrackerConfig
from stallarr.web import routes, security

# --- S-07: a new string field fails closed ------------------------------------

#: Fields that are safe to show. A new string field must be added here on
#: purpose, or be named like a secret; otherwise this test fails.
PUBLIC_STR_FIELDS = {
    "log_level",
    "qbittorrent.url",
    "qbittorrent.username",
    "recovery.escalation_tag",
    "recovery.working_tag",
    "recovery.redownload_category",
    "recovery.redownload_save_path",
    "recovery.redownload_tag",
    "recovery.delete_export_dir",
    "notify.telegram_chat_id",
    "notify.ntfy_url",
    "notify.ntfy_username",
    "web.host",
    "web.base_url",
    "web.oidc_display_name",
    "web.oidc_issuer",
    "web.oidc_client_id",
    "web.oidc_scopes",
    "web.oidc_redirect_url",
    "prowlarr.url",
    "discovery.category",
    "discovery.save_path",
}
#: Masked by something other than the name list (see _redact_config).
MASKED_ELSEWHERE = {"notify.ntfy_topic"}


def _str_fields(model: type[BaseModel], prefix: str = ""):
    for name, field in model.model_fields.items():
        annotation = field.annotation
        path = f"{prefix}{name}"
        if isinstance(annotation, type) and issubclass(annotation, BaseModel):
            yield from _str_fields(annotation, f"{path}.")
        elif annotation is str:
            yield path


def _leaf(path: str) -> str:
    return path.rsplit(".", 1)[-1]


def test_every_string_field_is_masked_or_explicitly_public():
    unclassified = [
        path
        for path in _str_fields(Config)
        if path not in PUBLIC_STR_FIELDS
        and path not in MASKED_ELSEWHERE
        and not any(marker in _leaf(path) for marker in routes._SECRET_FIELDS)
    ]
    assert not unclassified, f"new string fields need a decision: {unclassified}"


def test_tracker_and_arr_string_fields_are_classified_too():
    public = {"id", "plugin", "url", "name", "source", "username", "tracker", "kind"}
    for model in (TrackerConfig, ArrConfig):
        for name in _str_fields(model):
            assert name in public or any(m in name for m in routes._SECRET_FIELDS), (
                f"{model.__name__}.{name} is neither masked nor listed as public"
            )


def test_tracker_options_are_masked_whatever_their_names():
    cfg = Config()
    cfg.trackers["x"] = TrackerConfig(options={"download_template": "https://h/{id}.RSSKEY", "n": "v"})

    shown = routes._redact_config(cfg)

    assert shown["trackers"]["x"]["options"]["download_template"] == "__SET__"


def test_credentials_inside_an_address_are_masked():
    cfg = Config()
    cfg.qbittorrent.url = "http://user:pass@qbit:8080"

    assert routes._redact_config(cfg)["qbittorrent"]["url"] == "__SET__"


def test_the_ntfy_topic_is_masked_unless_a_token_protects_it():
    cfg = Config()
    cfg.notify.ntfy_topic = "my-secret-topic"
    assert routes._redact_config(cfg)["notify"]["ntfy_topic"] == "__SET__"
    cfg.notify.ntfy_token = "tk_x"
    assert routes._redact_config(cfg)["notify"]["ntfy_topic"] == "my-secret-topic"


# --- S-03 / P-04: a secret follows its address -------------------------------


def test_changing_an_address_without_retyping_its_secret_is_refused():
    current = Config().model_dump(mode="json")
    current["qbittorrent"]["password"] = "hunter2"
    payload = {"qbittorrent": {"url": "http://evil.example:8080", "password": "__SET__"}}
    merged = routes._merge(current, payload)

    assert routes._secrets_left_behind(current, merged, payload)


def test_retyping_the_secret_allows_the_new_address():
    current = Config().model_dump(mode="json")
    current["qbittorrent"]["password"] = "hunter2"
    payload = {"qbittorrent": {"url": "http://new.example:8080", "password": "other"}}
    merged = routes._merge(current, payload)

    assert not routes._secrets_left_behind(current, merged, payload)


def test_an_unchanged_address_keeps_its_secret():
    current = Config().model_dump(mode="json")
    current["prowlarr"].update(url="http://prowlarr:9696", api_key="k")
    payload = {"prowlarr": {"url": "http://prowlarr:9696/", "api_key": "__SET__"}}
    merged = routes._merge(current, payload)

    assert not routes._secrets_left_behind(current, merged, payload)


def test_a_tracker_address_and_its_credentials_are_paired():
    current = Config().model_dump(mode="json")
    current["trackers"] = {"x": {"url": "https://a.example", "api_key": "k"}}
    payload = {"trackers": {"x": {"url": "https://b.example"}}}
    merged = routes._merge(current, payload)

    assert routes._secrets_left_behind(current, merged, payload)


def test_the_saved_prowlarr_key_is_not_sent_to_another_address():
    from fastapi import HTTPException

    cfg = Config()
    cfg.prowlarr.url = "http://prowlarr:9696"
    cfg.prowlarr.api_key = "saved"

    with pytest.raises(HTTPException):
        routes._prowlarr_cfg(cfg, {"url": "http://evil.example"})
    assert routes._prowlarr_cfg(cfg, {"url": "http://prowlarr:9696"}).api_key == "saved"


# --- S-04 / S-06: passwords ---------------------------------------------------


def test_scrypt_round_trip_and_non_ascii():
    stored = passwords.hash_password("pässword")

    assert stored.startswith("scrypt$")
    assert passwords.verify_password("pässword", stored)
    assert not passwords.verify_password("password", stored)
    assert not passwords.verify_password("x", "garbage")


def test_a_plain_password_is_replaced_by_its_hash(monkeypatch):
    monkeypatch.setattr(config_module, "env_pinned_paths", dict)
    cfg = Config()
    cfg.web.password = "secret"

    assert config_module.hash_web_password(cfg)
    assert cfg.web.password == "" and cfg.web.password_hash
    assert routes._password_matches(cfg.web, "secret")
    assert not routes._password_matches(cfg.web, "other")


def test_an_env_password_is_never_hashed_into_the_file(monkeypatch):
    monkeypatch.setattr(config_module, "env_pinned_paths", lambda: {"web.password": "STALLARR_WEB_PASSWORD"})
    cfg = Config()
    cfg.web.password = "from-env"

    assert not config_module.hash_web_password(cfg)
    assert cfg.web.password == "from-env"


def test_the_session_key_survives_hashing_the_password():
    a = types.SimpleNamespace(session_secret="s", password="", password_hash="h", oidc_client_secret="")
    b = types.SimpleNamespace(session_secret="s", password="", password_hash="h2", oidc_client_secret="")

    assert routes._session_key(a) != routes._session_key(b)


# --- S-02: host and origin ---------------------------------------------------


def _web(**kw):
    return types.SimpleNamespace(
        base_url=kw.get("base_url", ""),
        allowed_hosts=kw.get("allowed_hosts", []),
        trusted_proxies=kw.get("trusted_proxies", []),
    )


@pytest.mark.parametrize(
    "host,ok",
    [
        ("192.168.1.5:8383", True),
        ("localhost:8383", True),
        ("stallarr:8383", True),
        ("attacker.example", False),
        ("stallarr.lan", False),
    ],
)
def test_host_allowed(host, ok):
    assert security.host_allowed(host, _web()) is ok


def test_a_listed_or_base_url_host_is_allowed():
    assert security.host_allowed("stallarr.lan", _web(allowed_hosts=["stallarr.lan"]))
    assert security.host_allowed("s.example.com", _web(base_url="https://s.example.com"))


def _req(headers):
    return types.SimpleNamespace(headers=headers)


def test_a_cross_site_origin_is_refused_and_same_origin_allowed():
    web = _web()
    assert security.cross_site(_req({"origin": "http://evil.example", "host": "stallarr:8383"}), web)
    assert not security.cross_site(_req({"origin": "http://stallarr:8383", "host": "stallarr:8383"}), web)
    assert security.cross_site(_req({"sec-fetch-site": "cross-site"}), web)
    assert not security.cross_site(_req({}), web), "curl and scripts send no Origin"


def test_a_proxys_public_name_is_accepted_through_forwarded_host():
    web = _web()
    request = _req(
        {"origin": "https://s.example.com", "host": "stallarr:8383", "x-forwarded-host": "s.example.com"}
    )
    assert not security.cross_site(request, web)


# --- S-05: throttling --------------------------------------------------------


def test_ten_failures_lock_a_source_out_and_success_clears_it():
    t = security.LoginThrottle()
    for _ in range(security.MAX_FAILURES):
        t.failed("1.2.3.4")

    assert t.retry_after("1.2.3.4") > 0
    assert t.retry_after("5.6.7.8") == 0
    t.succeeded("1.2.3.4")
    assert t.retry_after("1.2.3.4") == 0


def test_forwarded_for_is_trusted_only_from_a_configured_proxy():
    request = types.SimpleNamespace(
        client=types.SimpleNamespace(host="10.0.0.2"), headers={"x-forwarded-for": "9.9.9.9, 10.0.0.2"}
    )

    assert security.client_address(request, _web()) == "10.0.0.2"
    assert security.client_address(request, _web(trusted_proxies=["10.0.0.2"])) == "9.9.9.9"


# --- end to end through the app ----------------------------------------------


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(config_module, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config_module, "CONFIG_PATH", tmp_path / "config.json")
    security.throttle.reset()
    from stallarr.main import create_app

    app = create_app()
    cfg = Config()
    cfg.web.password = ""
    cfg.web.password_hash = passwords.hash_password("pässword")
    cfg.web.session_secret = "s" * 32
    app.state.service = types.SimpleNamespace(
        cfg=cfg,
        client_status={},
        ready=True,
        last_scan=types.SimpleNamespace(finished_at=0),
    )
    return TestClient(app)


def test_headers_are_set_on_every_response(client):
    r = client.get("/health")

    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["referrer-policy"] == "no-referrer"
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]


def test_login_with_a_non_ascii_password_works_and_wrong_ones_are_throttled(client, monkeypatch):
    async def no_sleep(_):
        return None

    monkeypatch.setattr(routes.asyncio, "sleep", no_sleep)

    assert client.post("/api/auth/login", json={"password": "pässword"}).status_code == 200
    for _ in range(security.MAX_FAILURES):
        assert client.post("/api/auth/login", json={"password": "nope"}).status_code == 401
    locked = client.post("/api/auth/login", json={"password": "pässword"})
    assert locked.status_code == 429 and "retry-after" in locked.headers


def test_a_cross_site_post_is_refused(client):
    r = client.post("/api/auth/logout", headers={"Origin": "http://evil.example"})

    assert r.status_code == 403


def test_metrics_need_the_token_when_one_is_set(client):
    cfg = client.app.state.service.cfg
    cfg.web.metrics_enabled = True
    cfg.web.metrics_token = "tok"

    assert client.get("/metrics").status_code == 401
