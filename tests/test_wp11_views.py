"""WP-11: dashboard views share one torrent list instead of sweeping per request."""

import asyncio

from conftest import make_torrent

from stallarr.service import StallarrService


class _Client:
    def __init__(self):
        self.calls = 0

    async def list_torrents(self):
        self.calls += 1
        await asyncio.sleep(0.01)
        return [make_torrent()]


def _service():
    svc = StallarrService.__new__(StallarrService)
    svc.client = _Client()
    svc._view_torrents = []
    svc._view_at = 0.0
    svc._view_lock = asyncio.Lock()
    return svc


async def test_concurrent_views_share_one_sweep():
    svc = _service()
    await asyncio.gather(*(svc.torrent_view() for _ in range(10)))
    assert svc.client.calls == 1


async def test_a_fresh_list_is_reused_and_a_stale_one_refreshed():
    svc = _service()
    await svc.torrent_view()
    await svc.torrent_view()
    assert svc.client.calls == 1
    svc._view_at -= 120
    await svc.torrent_view()
    assert svc.client.calls == 2


def test_unmatched_hosts_counts_torrents_no_tracker_claims():
    from stallarr.models import TrackerEntry
    from stallarr.trackers import TrackerRouter

    svc = _service()
    svc.router = TrackerRouter({})
    t = make_torrent()
    t.trackers = [TrackerEntry(url="https://announce.example.org/abc/announce", status=2)]
    svc._view_torrents = [t, t]
    assert svc.unmatched_hosts() == [{"host": "announce.example.org", "torrents": 2}]
