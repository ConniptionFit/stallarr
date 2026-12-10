"""End to end through the scan: a lookup verdict is remembered, confirmed again
and checked against a control before anything is deleted (E-02, E-03)."""

from __future__ import annotations

import asyncio
import time

import pytest
from conftest import make_torrent

from stallarr import db
from stallarr.config import Config, TrackerConfig
from stallarr.models import TrackerEntry, TrackerTorrentInfo
from stallarr.recovery import RecoveryEngine
from stallarr.service import StallarrService
from stallarr.trackers import TrackerRouter
from stallarr.trackers.base import Capability, TrackerPlugin

pytestmark = pytest.mark.asyncio

SICK = "5" * 40
HEALTHY = "6" * 40


class LookupPlugin(TrackerPlugin):
    id = "lk"
    name = "Lookup"
    hosts = ("lk.example",)
    capabilities = frozenset({Capability.TORRENT_INFO})

    def __init__(self):
        super().__init__(TrackerConfig(enabled=True))
        self.answers: dict[str, bool | None] = {}
        self.asked: list[str] = []

    async def torrent_info(self, infohash, *, torrent=None):
        self.asked.append(infohash)
        return TrackerTorrentInfo(infohash=infohash, exists=self.answers.get(infohash, True))


class Client:
    def __init__(self, torrents):
        self.torrents = torrents
        self.deleted: list[tuple[str, bool]] = []

    async def list_torrents(self):
        gone = {h for h, _ in self.deleted}
        return [t for t in self.torrents if t.infohash not in gone]

    async def delete(self, infohash, delete_files=False):
        self.deleted.append((infohash, delete_files))

    async def export_torrent(self, infohash):
        return b"d4:infod4:name1:xee"

    async def free_space(self):
        return None

    def __getattr__(self, name):
        async def noop(*_a, **_k):
            return None

        return noop


@pytest.fixture(autouse=True)
async def _db():
    await db.init()
    for table in ("condemned", "history", "attempts", "deletions", "tracker_checks"):
        await asyncio.to_thread(db._exec, f"DELETE FROM {table}", ())


def build(tmp_path):
    sick = make_torrent(
        infohash=SICK,
        name="Sick.One",
        tags=["stallarr:needs-help"],
        trackers=[TrackerEntry(url="https://lk.example/announce/k", status=4, message="timed out")],
    )
    healthy = [
        make_torrent(
            infohash=f"{i}" * 40,
            name=f"Fine.{i}",
            trackers=[TrackerEntry(url="https://lk.example/announce/k", status=2, num_seeds=3)],
        )
        for i in range(1, 5)
    ]
    healthy.append(
        make_torrent(
            infohash=HEALTHY,
            name="Control",
            trackers=[TrackerEntry(url="https://lk.example/announce/k", status=2, num_seeds=3)],
        )
    )
    cfg = Config()
    cfg.recovery.enabled = True
    cfg.recovery.delete_unregistered = True
    cfg.recovery.delete_min_age_hours = 1
    cfg.recovery.delete_export_dir = str(tmp_path / "graveyard")
    cfg.rules.recheck_escalated_days = 1
    svc = StallarrService(cfg)
    plugin = LookupPlugin()
    svc.router = TrackerRouter({plugin.id: plugin})
    svc.client = Client([sick, *healthy])
    svc.engine = RecoveryEngine(svc.client, svc.router, cfg.recovery)
    return svc, plugin


async def age_condemned(hours):
    await asyncio.to_thread(
        db._exec, "UPDATE condemned SET first_at = ?", (int(time.time() - hours * 3600),)
    )


async def test_the_verdict_persists_is_confirmed_and_then_deletes(tmp_path):
    svc, plugin = build(tmp_path)
    plugin.answers[SICK] = False

    await svc.scan()  # the recheck asks, the answer is "gone"
    assert svc.client.deleted == []
    assert SICK in await db.gone_map()
    assert [r["infohash"] for r in await db.list_condemned()] == [SICK]

    plugin.asked.clear()
    await svc.scan()  # not due again, but the verdict is carried: the soak must not restart
    assert [r["infohash"] for r in await db.list_condemned()] == [SICK]
    assert svc.client.deleted == []

    await age_condemned(2)
    plugin.asked.clear()
    await svc.scan()  # soak over: re-asked, control looked up, deleted
    assert SICK in plugin.asked  # asked again, in the deleting scan
    assert len(plugin.asked) == 2  # plus exactly one control lookup of a healthy torrent
    assert svc.client.deleted == [(SICK, False)]


async def test_an_exists_answer_lifts_the_verdict(tmp_path):
    svc, plugin = build(tmp_path)
    plugin.answers[SICK] = False
    await svc.scan()
    await age_condemned(2)
    plugin.answers[SICK] = True

    await svc.scan()

    assert svc.client.deleted == []
    assert SICK not in await db.gone_map()
    assert await db.list_condemned() == []


async def test_a_timeout_on_the_confirmation_blocks_the_deletion(tmp_path):
    svc, plugin = build(tmp_path)
    plugin.answers[SICK] = False
    await svc.scan()
    await age_condemned(2)
    plugin.answers[SICK] = None  # could not tell

    await svc.scan()

    assert svc.client.deleted == []
    assert SICK in await db.gone_map()  # the earlier verdict still stands, unconfirmed


async def test_a_lookup_that_says_gone_about_everything_deletes_nothing(tmp_path):
    svc, plugin = build(tmp_path)
    plugin.answers[SICK] = False
    await svc.scan()
    await age_condemned(2)
    for i in "1234":
        plugin.answers[i * 40] = False
    plugin.answers[HEALTHY] = False  # whichever healthy torrent is the control

    await svc.scan()

    assert svc.client.deleted == []
    assert any("lookup cannot be trusted" in str(b["reason"]) for b in svc.deletion_blocks)
