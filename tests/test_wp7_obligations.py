"""WP-7: seeding obligations and scan state across a whole scan."""

from __future__ import annotations

import uuid

from conftest import make_torrent
from test_stats import FakeClient

from stallarr import db
from stallarr.config import Config, TrackerConfig
from stallarr.models import SeedingRequirement, Severity, TorrentState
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

    async def alerts(self, *a):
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


# --- WP-8: notifications ------------------------------------------------------

import httpx  # noqa: E402

from stallarr.config import NotifyConfig  # noqa: E402
from stallarr.models import Ailment, Diagnosis, Finding  # noqa: E402
from stallarr.notify import Notifier as RealNotifier  # noqa: E402


def _notifier(handler, **cfg) -> RealNotifier:
    config = NotifyConfig(discord_enabled=True, discord_webhook_url="https://discord.test/hook", **cfg)
    n = RealNotifier(config)
    n._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return n


def _diagnosis(n=0, tracker="x"):
    return Diagnosis(
        torrent=make_torrent(infohash=uuid.uuid4().hex + f"{n:08d}", name=f"T{n}"),
        findings=[Finding(Ailment.TRACKER_AUTH, "bad key")],
        tracker_id=tracker,
    )


async def test_a_failed_delivery_is_not_stamped_and_is_tried_again():
    await db.init()
    calls = []
    status = {"code": 500}

    def handler(request):
        calls.append(request)
        return httpx.Response(status["code"])

    n = _notifier(handler)
    diagnosis = _diagnosis(1)
    await n.alert(diagnosis, None)
    status["code"] = 204
    await n.alert(diagnosis, None)
    await n.alert(diagnosis, None)

    assert len(calls) == 2, "fails once, succeeds on the retry, then dedupes"


async def test_the_test_button_reports_the_real_result():
    n = _notifier(lambda request: httpx.Response(404, text="Unknown Webhook"))

    result = await n.test()

    assert result["discord"].startswith("failed: HTTP 404")


async def test_a_429_is_retried_once_after_the_servers_delay(monkeypatch):
    slept = []

    async def fake_sleep(seconds):
        slept.append(seconds)

    monkeypatch.setattr("stallarr.notify.asyncio.sleep", fake_sleep)
    answers = [httpx.Response(429, json={"retry_after": 2.5}), httpx.Response(204)]
    n = _notifier(lambda request: answers.pop(0))

    result = await n.test()

    assert result == {"discord": "sent"}
    assert slept == [2.5]


async def test_a_long_digest_is_split_inside_discords_limits():
    sent = []
    n = _notifier(lambda request: sent.append(request) or httpx.Response(204))
    fields = {f"Tracker {i}": "x" * 1000 for i in range(20)}

    await n._send("title", fields, Severity.CRITICAL)

    import json

    assert len(sent) > 1
    for request in sent:
        embed = json.loads(request.content)["embeds"][0]
        assert len(embed["fields"]) <= 25
        total = len(embed["title"]) + sum(len(f["name"]) + len(f["value"]) for f in embed["fields"])
        assert total <= 6000


async def test_telegram_uses_html_and_splits_over_4096(monkeypatch):
    import json

    sent = []
    cfg = NotifyConfig(telegram_enabled=True, telegram_bot_token="t", telegram_chat_id="1")
    n = RealNotifier(cfg)
    n._client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: sent.append(json.loads(r.content)) or httpx.Response(200))
    )

    await n._send("a_b <c>", {f"f{i}": "y" * 900 for i in range(10)}, Severity.WARNING)

    assert sent[0]["parse_mode"] == "HTML"
    assert "&lt;c&gt;" in sent[0]["text"]
    assert len(sent) >= 2 and all(len(m["text"]) <= 4096 for m in sent)


async def test_many_alerts_for_one_tracker_become_one_message():
    await db.init()
    sent = []
    n = _notifier(lambda request: sent.append(request) or httpx.Response(204))

    await n.alerts([(_diagnosis(i), None) for i in range(40)])

    assert len(sent) == 1


async def test_a_few_alerts_stay_individual():
    await db.init()
    sent = []
    n = _notifier(lambda request: sent.append(request) or httpx.Response(204))

    await n.alerts([(_diagnosis(i), None) for i in range(3)])

    assert len(sent) == 3


def test_a_pasted_ntfy_topic_url_is_split():
    cfg = NotifyConfig(ntfy_url="https://ntfy.example.com/my-topic")

    assert cfg.ntfy_url == "https://ntfy.example.com"
    assert cfg.ntfy_topic == "my-topic"


def test_a_self_hosted_sub_path_with_its_own_topic_is_left_alone():
    cfg = NotifyConfig(ntfy_url="https://example.com/ntfy", ntfy_topic="alerts")

    assert cfg.ntfy_url == "https://example.com/ntfy"
    assert cfg.ntfy_topic == "alerts"
