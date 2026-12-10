"""E-27 / PF-03: a sick torrent is asked about once per TTL, and lookups are capped."""

from __future__ import annotations

import asyncio

import pytest
from conftest import make_torrent

from stallarr import db
from stallarr.config import Config
from stallarr.models import TorrentState
from stallarr.service import StallarrService

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
async def _db():
    await db.init()
    await asyncio.to_thread(db._exec, "DELETE FROM tracker_checks", ())


def sick(n: int):
    return make_torrent(infohash=f"{n:040d}", name=f"Sick {n}", state=TorrentState.MISSING_FILES, raw_state="missingFiles")


def svc(**rules):
    cfg = Config()
    for k, v in rules.items():
        setattr(cfg.rules, k, v)
    return StallarrService(cfg)


async def test_cap_defers_the_rest_oldest_first():
    s = svc(enrich_max_per_tracker_per_scan=2)
    ts = [sick(i) for i in range(1, 5)]
    for t in ts[:2]:
        await db.mark_tried(t.infohash)
    lookups, fresh = await s._lookup_plan(ts, set(), set(), set(), {})
    # the two already tried are inside the TTL, so the cap goes to the new ones
    assert lookups == {ts[2].infohash, ts[3].infohash}
    assert not fresh


async def test_a_recent_answer_is_reused_not_asked_again():
    s = svc()
    t = sick(1)
    await db.mark_tried(t.infohash)
    await db.mark_verified(t.infohash, True)
    lookups, fresh = await s._lookup_plan([t], set(), set(), set(), {})
    assert not lookups
    assert fresh == {t.infohash}


async def test_ttl_zero_asks_every_scan():
    s = svc(enrich_ttl_minutes=0)
    t = sick(1)
    await db.mark_verified(t.infohash, True)
    lookups, _ = await s._lookup_plan([t], set(), set(), set(), {})
    assert lookups == {t.infohash}


async def test_rechecks_bypass_the_ttl_and_the_cap():
    s = svc(enrich_max_per_tracker_per_scan=1)
    t = sick(1)
    await db.mark_verified(t.infohash, True)
    lookups, _ = await s._lookup_plan([t], set(), {t.infohash}, set(), {})
    assert t.infohash in lookups
