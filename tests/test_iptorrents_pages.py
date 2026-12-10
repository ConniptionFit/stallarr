"""I-01: an empty result counts only when the page proves it is the expected one.

The pages below are SYNTHETIC samples built from the markers the parser reads.
IPTorrents pages cannot be fetched without an account; real saved pages (with
passkey, user name and id replaced by placeholders) should replace these.
"""

import httpx
import pytest

from stallarr.config import TrackerConfig
from stallarr.trackers.base import TrackerError
from stallarr.trackers.iptorrents import IPTorrents

RESULTS_EMPTY = '<html><body><form action="/t"><input type="text" name="q" value=""></form><table id="torrents"></table></body></html>'
RESULTS_HIT = RESULTS_EMPTY.replace(
    '<table id="torrents"></table>',
    '<table id="torrents"><tr><td><a href="/download.php/123/x.torrent">dl</a><td class="t_seeders">3<td class="t_leechers">1</table>',
)
CHALLENGE = "<html><head><title>Just a moment...</title></head><body>Checking your browser</body></html>"
MAINTENANCE = "<html><body><h1>Down for maintenance</h1></body></html>"
SEEDING_EMPTY = "<html><body><h1>Seeding Required</h1><table></table></body></html>"


def plugin_answering(body: str) -> IPTorrents:
    plugin = IPTorrents(TrackerConfig(enabled=True, cookie="uid=1; pass=x"))
    plugin.rate_limit_seconds = 0
    plugin._client = httpx.AsyncClient(
        base_url=plugin.base_url, transport=httpx.MockTransport(lambda r: httpx.Response(200, text=body))
    )
    return plugin


async def test_a_real_empty_results_page_means_gone():
    info = await plugin_answering(RESULTS_EMPTY).torrent_info("a" * 40)
    assert info.exists is False


async def test_a_hit_means_exists():
    info = await plugin_answering(RESULTS_HIT).torrent_info("a" * 40)
    assert info.exists is True and info.torrent_id == "123"


@pytest.mark.parametrize("page", [CHALLENGE, MAINTENANCE])
async def test_an_unrecognised_page_is_never_gone(page):
    with pytest.raises(TrackerError):
        await plugin_answering(page).torrent_info("a" * 40)


async def test_an_empty_seeding_page_with_its_marker_means_nothing_owed():
    assert await plugin_answering(SEEDING_EMPTY).seeding_requirements() == []


@pytest.mark.parametrize("page", [CHALLENGE, MAINTENANCE])
async def test_an_unrecognised_seeding_page_does_not_settle_obligations(page):
    with pytest.raises(TrackerError):
        await plugin_answering(page).seeding_requirements()


async def test_the_markers_can_be_overridden_per_site():
    plugin = plugin_answering(MAINTENANCE)
    plugin.cfg.options["search_marker"] = "maintenance"
    assert (await plugin.torrent_info("a" * 40)).exists is False
