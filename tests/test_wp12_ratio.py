"""WP-12: ratio builder budget, browse cadence and freshness."""

from __future__ import annotations

import asyncio

import pytest
from conftest import make_torrent
from test_discovery import (
    NOW,
    BrowsePlugin,
    GrabClient,
    discovery_service,
    grab_cfg,
    listing,
)

from stallarr import db
from stallarr.config import DiscoveryConfig
from stallarr.discovery.grab import GrabRefused, preflight
from stallarr.discovery.score import GB, score
from stallarr.trackers.unit3d import Unit3dPlugin


@pytest.fixture(autouse=True)
async def _clean():
    await db.init()
    await asyncio.to_thread(db._exec, "DELETE FROM browse_log", ())
    await asyncio.to_thread(db._exec, "DELETE FROM discovered", ())


async def test_a_blank_category_refuses_the_grab():
    scored = score(listing(), DiscoveryConfig(), NOW)
    with pytest.raises(GrabRefused):
        await preflight(GrabClient(), scored, grab_cfg(category=""))


async def test_a_grab_moved_to_another_category_still_counts():
    await db.record_grab(
        tracker="faketracker", torrent_id="9", infohash="a" * 40, name="x",
        size=95 * GB, score=1, strategy="s", free_pct=100,
    )
    moved = make_torrent(infohash="a" * 40, size=95 * GB, category="movies")
    scored = score(listing(size=10 * GB), DiscoveryConfig(), NOW)
    with pytest.raises(GrabRefused):
        await preflight(GrabClient([moved]), scored, grab_cfg())


async def test_a_settings_save_does_not_browse_again():
    plugin = BrowsePlugin([listing()])
    svc = discovery_service(plugin, GrabClient())
    await svc.discovery.run()
    svc.discovery._last_browse.clear()
    svc.discovery._browse_loaded = False  # a restart: the floor comes from sqlite
    await svc.discovery.run()
    assert plugin.browses == 1
    await svc.discovery.run(force=True)
    assert plugin.browses == 1  # still inside the minimum gap


async def test_old_listings_are_refused():
    plugin = BrowsePlugin([listing(created_at=0)])
    svc = discovery_service(plugin, GrabClient())
    await svc.discovery.run()
    svc.discovery._listed_at["faketracker"] -= 3 * 3600 * 24
    res = await svc.discovery.grab("faketracker", "101")
    assert res["ok"] is False and "out of date" in res["message"]


async def test_refresh_waits_for_the_slowest_tracker():
    plugin = BrowsePlugin([listing()])
    svc = discovery_service(plugin, GrabClient())
    svc.discovery.cfg.trackers.append("other")
    await svc.discovery.run()
    assert svc.discovery.refresh_allowed_in() > 0


async def test_unit3d_asks_for_free_torrents_only_when_told():
    from stallarr.config import TrackerConfig

    plugin = Unit3dPlugin(TrackerConfig(id="u", base_url="https://u.example", api_key="k"))
    seen = []

    class R:
        status_code = 200
        content = b'{"data": []}'

        def json(self):
            return {"data": []}

    async def get(path, params=None, **kw):
        seen.append(params)
        return R()

    plugin.get = get
    await plugin.browse(freeleech_only=True)
    await plugin.browse(freeleech_only=False)
    assert seen[0]["free[]"] == 100
    assert "free[]" not in seen[1]
