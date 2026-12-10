"""UNIT3D lookups that can be trusted (U-01, I-01's counterpart, DOC-02).

Stock UNIT3D has no info_hash filter. An unknown query parameter is ignored and
the default listing comes back, so a lookup by infohash returned an unrelated
torrent and read "exists" for everything. These pin the replacement: only an
explicit 404 for the torrent's own id is "gone"; everything else is "could not
tell".
"""

import json
from pathlib import Path

import httpx
import pytest
from conftest import make_torrent

from stallarr.config import TrackerConfig
from stallarr.models import TrackerEntry
from stallarr.trackers.base import TrackerError
from stallarr.trackers.unit3d import Unit3dPlugin

FIX = Path(__file__).parent / "fixtures" / "unit3d"
SHOW = json.loads((FIX / "torrent_show.json").read_text())
FILTER = json.loads((FIX / "torrent_filter.json").read_text())
NAME = SHOW["attributes"]["name"]
SIZE = SHOW["attributes"]["size"]


def plugin_with(handler) -> Unit3dPlugin:
    plugin = Unit3dPlugin(TrackerConfig(enabled=True, url="https://tracker.example", api_key="tok"))
    plugin.rate_limit_seconds = 0
    plugin._client = httpx.AsyncClient(
        base_url="https://tracker.example", transport=httpx.MockTransport(handler)
    )
    return plugin


def local(**kw):
    defaults = {
        "name": NAME,
        "size": SIZE,
        "comment": "https://tracker.example/torrents/4821",
        "trackers": [TrackerEntry(url="https://tracker.example/announce/KEY")],
    }
    defaults.update(kw)
    return make_torrent(**defaults)


async def test_a_filter_that_ignores_unknown_parameters_gives_no_verdict():
    """The old behaviour: the default listing came back and read as "exists"."""
    seen = []

    def handler(request):
        seen.append(request.url)
        return httpx.Response(200, json=FILTER)  # ignores every parameter

    plugin = plugin_with(handler)
    info = await plugin.torrent_info("f" * 40, torrent=local(comment="", name="Not.In.The.Listing.S09"))
    assert info is not None and info.exists is None
    assert "info_hash" not in str(seen[0])


async def test_an_id_that_404s_is_gone():
    plugin = plugin_with(lambda r: httpx.Response(404, json={"message": "not found"}))
    info = await plugin.torrent_info("f" * 40, torrent=local())
    assert info.exists is False and info.torrent_id == "4821"


async def test_an_id_that_matches_exists():
    plugin = plugin_with(lambda r: httpx.Response(200, json={"data": SHOW}))
    info = await plugin.torrent_info("f" * 40, torrent=local())
    assert info.exists is True and info.torrent_id == "4821" and info.seeders == 4


async def test_a_size_mismatch_is_inconclusive_not_gone():
    plugin = plugin_with(lambda r: httpx.Response(200, json={"data": SHOW}))
    info = await plugin.torrent_info("f" * 40, torrent=local(size=SIZE + 1))
    assert info.exists is None


async def test_a_name_mismatch_is_inconclusive():
    plugin = plugin_with(lambda r: httpx.Response(200, json={"data": SHOW}))
    info = await plugin.torrent_info("f" * 40, torrent=local(name="Something.Else.S02"))
    assert info.exists is None


async def test_the_filter_path_returning_404_raises_rather_than_saying_gone():
    plugin = plugin_with(lambda r: httpx.Response(404, text="Not Found"))
    with pytest.raises(TrackerError):
        await plugin.torrent_info("f" * 40, torrent=local(comment=""))


async def test_without_an_id_a_name_and_size_match_is_found():
    plugin = plugin_with(lambda r: httpx.Response(200, json=FILTER))
    info = await plugin.torrent_info("f" * 40, torrent=local(comment=""))
    assert info.exists is True and info.torrent_id == "4821"


async def test_without_an_id_no_match_is_never_gone():
    plugin = plugin_with(lambda r: httpx.Response(200, json={"data": []}))
    info = await plugin.torrent_info("f" * 40, torrent=local(comment=""))
    assert info.exists is None


async def test_a_comment_pointing_at_another_site_is_not_an_id():
    called = []

    def handler(request):
        called.append(request.url.path)
        return httpx.Response(200, json={"data": []})

    plugin = plugin_with(handler)
    await plugin.torrent_info("f" * 40, torrent=local(comment="https://elsewhere.example/torrents/77"))
    assert "/api/torrents/77" not in called


async def test_no_torrent_means_no_lookup():
    plugin = plugin_with(lambda r: httpx.Response(500))
    assert await plugin.torrent_info("f" * 40) is None


async def test_enrich_leaves_findings_alone_on_no_answer():
    from stallarr.config import RuleConfig
    from stallarr.diagnosis import diagnose_local, enrich
    from stallarr.models import Ailment

    plugin = plugin_with(lambda r: httpx.Response(200, json={"data": []}))
    torrent = local(comment="")
    torrent.trackers = [
        TrackerEntry(url="https://tracker.example/announce/KEY", status=4, message="Torrent not registered")
    ]
    diagnosis = diagnose_local(torrent, RuleConfig(), plugin)
    assert Ailment.UNREGISTERED in diagnosis.ailments

    answer = await enrich(diagnosis, plugin, RuleConfig())

    assert answer is None
    assert Ailment.UNREGISTERED in diagnosis.ailments  # not cleared by "no answer"


async def test_enrich_marks_a_404_as_a_lookup_sourced_gone():
    from stallarr.config import RuleConfig
    from stallarr.diagnosis import diagnose_local, enrich
    from stallarr.models import Ailment

    plugin = plugin_with(lambda r: httpx.Response(404, json={}))
    torrent = local()
    torrent.trackers = [TrackerEntry(url="https://tracker.example/announce/KEY", status=4, message="timed out")]
    diagnosis = diagnose_local(torrent, RuleConfig(), plugin)

    assert await enrich(diagnosis, plugin, RuleConfig()) is False
    finding = next(f for f in diagnosis.findings if f.ailment is Ailment.UNREGISTERED)
    assert finding.source == "lookup"


# --- U-02: two keys, two jobs --------------------------------------------------


async def test_the_passkey_builds_announce_urls_and_the_rsskey_builds_downloads():
    plugin = Unit3dPlugin(
        TrackerConfig(enabled=True, url="https://tracker.example", api_key="t", passkey="PASS", rsskey="RSS")
    )
    assert await plugin.announce_url("a" * 40) == "https://tracker.example/announce/PASS"
    from stallarr.models import TrackerTorrentInfo

    url = plugin._download_url(TrackerTorrentInfo(infohash="", torrent_id="55"))
    assert url == "https://tracker.example/torrent/download/55.RSS"


async def test_an_rsskey_alone_does_not_overwrite_a_working_announce_url():
    plugin = Unit3dPlugin(TrackerConfig(enabled=True, url="https://tracker.example", api_key="t", rsskey="RSS"))
    assert await plugin.announce_url("a" * 40, current="https://tracker.example/announce/PASS") is None


async def test_a_key_swap_keeps_the_announce_host():
    plugin = Unit3dPlugin(TrackerConfig(enabled=True, url="https://tracker.example", api_key="t", passkey="NEW"))
    out = await plugin.announce_url("a" * 40, current="https://announce.other.example/announce/OLD")
    assert out == "https://announce.other.example/announce/NEW"
