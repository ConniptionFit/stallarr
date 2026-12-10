"""WP-5: keys, cookies, pacing (U-04, I-02, I-03, I-04, I-05, B-03)."""

import httpx
import pytest

import stallarr
from stallarr.config import TrackerConfig
from stallarr.trackers.base import TrackerError, TrackerPlugin
from stallarr.trackers.iptorrents import IPTorrents, _visible_text
from stallarr.trackers.unit3d import Unit3dPlugin
from stallarr.utils import normalise_release


def test_one_version_everywhere():
    import tomllib
    from pathlib import Path

    pyproject = tomllib.loads((Path(__file__).parents[1] / "pyproject.toml").read_text())
    assert pyproject["project"]["version"] == stallarr.__version__
    plugin = TrackerPlugin(TrackerConfig())
    assert f"stallarr/{stallarr.__version__}" in plugin.default_headers()["User-Agent"]


def test_user_agent_is_overridable_per_tracker():
    plugin = TrackerPlugin(TrackerConfig(options={"user_agent": "Mozilla/5.0 test"}))
    assert plugin.default_headers()["User-Agent"] == "Mozilla/5.0 test"


async def test_the_cookie_survives_a_redirect():
    """I-02: httpx drops a Cookie header on every redirect."""
    seen = []

    def handler(request):
        seen.append((request.url.path, request.headers.get("cookie", "")))
        if request.url.path == "/t":
            return httpx.Response(302, headers={"location": "/t/"})
        return httpx.Response(200, text="ok")

    plugin = IPTorrents(TrackerConfig(enabled=True, cookie="uid=1; pass=abc"))
    plugin.rate_limit_seconds = 0
    plugin._client = None
    real = httpx.AsyncClient

    def client_with_transport(*a, **k):
        return real(*a, transport=httpx.MockTransport(handler), **k)

    httpx_mod = __import__("stallarr.trackers.base", fromlist=["httpx"]).httpx
    orig = httpx_mod.AsyncClient
    httpx_mod.AsyncClient = client_with_transport
    try:
        await plugin.get("/t")
    finally:
        httpx_mod.AsyncClient = orig

    assert [p for p, _ in seen] == ["/t", "/t/"]
    assert all("uid=1" in c and "pass=abc" in c for _, c in seen)


async def test_http_429_pauses_the_plugin_for_retry_after():
    calls = []

    def handler(request):
        calls.append(request.url.path)
        return httpx.Response(429, headers={"retry-after": "120"})

    plugin = Unit3dPlugin(TrackerConfig(enabled=True, url="https://t.example", api_key="k"))
    plugin.rate_limit_seconds = 0
    plugin._client = httpx.AsyncClient(base_url="https://t.example", transport=httpx.MockTransport(handler))

    with pytest.raises(TrackerError):
        await plugin.get("/api/user")
    with pytest.raises(TrackerError, match="paused"):
        await plugin.get("/api/user")

    assert calls == ["/api/user"]  # the second call never left the process
    assert plugin.rate_limited == 1


def test_unit3d_paces_requests_at_six_seconds_by_default():
    assert Unit3dPlugin.rate_limit_seconds == 6.0


def test_stats_are_read_from_visible_text_not_markup():
    page = (
        '<html><head><link rel="stylesheet" href="/css/hr.42.css"><style>.ratio{width:777px}</style></head>'
        "<body><div>Ratio: <b>1.25</b></div><div>Uploaded: 1.5 TB</div></body></html>"
    )
    text = _visible_text(page)
    assert "42" not in text and "777" not in text
    assert "Ratio: 1.25" in text


def test_ascii_names_normalise_exactly_as_before():
    assert normalise_release("Some.Show.S01E02.1080p.WEB-DL.mkv") == "someshows01e021080pwebdl"


def test_non_ascii_names_no_longer_collide():
    assert normalise_release("Фильм.2020") != normalise_release("Кино.2020")
    assert normalise_release("Caf&eacute;.2020") == normalise_release("Café.2020")
