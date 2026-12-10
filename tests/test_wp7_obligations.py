"""WP-7: seeding obligations and scan state across a whole scan."""

from __future__ import annotations

from conftest import make_torrent
from test_stats import FakeClient

from stallarr import db
from stallarr.config import Config, TrackerConfig
from stallarr.models import SeedingRequirement, TorrentState
from stallarr.service import StallarrService
from stallarr.trackers import TrackerRouter
from stallarr.trackers.base import Capability, TrackerPlugin

NAME = "Some.Release.2024.1080p"


class Plugin(TrackerPlugin):
    id = "darkpeers"
    name = "DarkPeers"
    hosts = ("darkpeers.org",)
    capabilities = frozenset({Capability.SEEDING_REQUIREMENTS})

    def __init__(self):
        super().__init__(TrackerConfig(enabled=True))
        self.rows: list[SeedingRequirement] | Exception = []

    async def seeding_requirements(self):
        if isinstance(self.rows, Exception):
            raise self.rows
        return self.rows


class Engine:
    async def on_recovered(self, diagnosis):
        pass

    async def repair(self, diagnosis):
        return None


class Notifier:
    def __init__(self):
        self.cleared = 0
        self.digests = 0

    async def seeding_digest(self, rows):
        self.digests += 1

    async def seeding_cleared(self):
        self.cleared += 1

    async def alert(self, *a):
        pass

    async def client_offline(self):
        pass

    async def client_online(self):
        pass


def _service(torrents):
    plugin = Plugin()
    svc = StallarrService(Config())
    svc.client = FakeClient(torrents)
    svc.router = TrackerRouter({plugin.id: plugin})
    svc.engine = Engine()
    svc.notifier = Notifier()
    return svc, plugin


def _row():
    return SeedingRequirement(torrent_id="9", name=NAME, gap=1024)


async def test_a_tracker_timeout_does_not_send_a_cleared_alert():
    await db.init()
    svc, plugin = _service([make_torrent(name=NAME, upspeed=0)])
    plugin.rows = [_row()]
    await svc._scan_once()
    assert svc.seeding_report

    plugin.rows = RuntimeError("timeout")
    await svc._scan_once()

    assert svc.notifier.cleared == 0
    assert svc.seeding_report, "the last known rows stay while the tracker is silent"


async def test_an_answered_empty_list_does_clear():
    await db.init()
    svc, plugin = _service([make_torrent(name=NAME, upspeed=0)])
    plugin.rows = [_row()]
    await svc._scan_once()

    plugin.rows = []
    await svc._scan_once()

    assert svc.notifier.cleared == 1
    assert not svc.seeding_report


async def test_a_skipped_torrent_still_matches_its_requirement():
    await db.init()
    torrent = make_torrent(name=NAME, upspeed=0, tags=["stallarr:ignore"])
    svc, plugin = _service([torrent])
    plugin.rows = [_row()]

    summary = await svc._scan_once()

    assert summary.skipped == 1
    assert not svc.seeding_unmatched, "it is in the client, only not diagnosed"
    assert all(r["status"] != "not in the client" for r in svc.seeding_report)


async def test_an_obligation_of_a_silent_tracker_is_stale_not_outstanding():
    import asyncio
    import time

    await db.init()
    await asyncio.to_thread(db._exec, "DELETE FROM seeding_obligations", ())
    await db.record_seeding_obligations("gone-site", [("k1", "Old.Release")])
    await db.record_seeding_obligations("live-site", [("k2", "New.Release")])
    await asyncio.to_thread(
        db._exec,
        "UPDATE seeding_obligations SET last_seen = ? WHERE tracker = 'gone-site'",
        (int(time.time()) - 30 * 86400,),
    )

    metrics = await db.seeding_metrics(7)

    assert metrics["stale"] == 1
    assert metrics["outstanding"] == 1


async def test_repair_now_applies_the_last_scans_seeding_requirement():
    await db.init()
    torrent = make_torrent(name=NAME, upspeed=0, state=TorrentState.PAUSED, raw_state="stoppedUP")
    svc, plugin = _service([torrent])
    plugin.rows = [_row()]
    await svc._scan_once()

    class Repairing(Engine):
        async def repair(self, diagnosis):
            from stallarr.models import ActionKind, ActionResult

            return ActionResult(ActionKind.RESUME, True, "resumed")

    svc.engine = Repairing()
    svc.client.get_torrent = lambda h: _async(torrent)

    outcome = await svc.repair_now(torrent.infohash)

    assert outcome["action"] == "resume", outcome


async def _async(value):
    return value
