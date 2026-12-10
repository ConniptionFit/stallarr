"""WP-6: the repair ladder only acts when a step can change something."""

from __future__ import annotations

import time
import uuid

import pytest
from conftest import make_torrent
from test_engine import FakeClient

from stallarr import db
from stallarr.clients.qbittorrent import QbittorrentClient
from stallarr.config import RecoveryConfig, TrackerConfig
from stallarr.diagnosis.rules import diagnose_local
from stallarr.models import (
    ActionKind,
    Ailment,
    Diagnosis,
    Finding,
    SeedingRequirement,
    TorrentState,
    TrackerEntry,
)
from stallarr.recovery.actions import blocking_limits, lift_share_limits, refresh_announce
from stallarr.recovery.engine import RecoveryEngine
from stallarr.service import _apply_seeding_requirement
from stallarr.trackers import TrackerRouter
from stallarr.trackers.unit3d import Unit3dPlugin as Unit3D
from stallarr.utils import normalise_release


@pytest.fixture(autouse=True)
async def _db():
    await db.init()


def _requirements(name):
    req = SeedingRequirement(torrent_id="1", name=name, gap=1024)
    return {"t": {normalise_release(name): req}}


# --- E-10 -------------------------------------------------------------------


def test_a_complete_running_seed_with_no_peers_is_left_alone():
    torrent = make_torrent(upspeed=0, num_leechs=0)
    diagnosis = Diagnosis(torrent=torrent, tracker_id="t")
    matched = {}

    _apply_seeding_requirement(diagnosis, _requirements(torrent.name), matched)

    assert Ailment.HIT_AND_RUN_RISK not in diagnosis.ailments
    assert matched, "it still counts as matched, so it is not reported as missing"


def test_a_running_torrent_with_another_finding_still_gets_the_requirement():
    torrent = make_torrent(upspeed=0)
    diagnosis = Diagnosis(
        torrent=torrent, findings=[Finding(Ailment.NOT_ANNOUNCING, "x")], tracker_id="t"
    )

    _apply_seeding_requirement(diagnosis, _requirements(torrent.name), {})

    assert diagnosis.primary.ailment is Ailment.HIT_AND_RUN_RISK


def test_an_incomplete_torrent_still_gets_the_requirement():
    torrent = make_torrent(upspeed=0, progress=0.5)
    diagnosis = Diagnosis(torrent=torrent, tracker_id="t")

    _apply_seeding_requirement(diagnosis, _requirements(torrent.name), {})

    assert Ailment.HIT_AND_RUN_RISK in diagnosis.ailments


async def test_resume_and_lift_are_skipped_when_they_cannot_change_anything():
    client = FakeClient()
    eng = RecoveryEngine(client, TrackerRouter({}), RecoveryConfig(cooldown_minutes={}))
    running = make_torrent(infohash=uuid.uuid4().hex[:40], upspeed=0)

    step = eng._next_step(Ailment.HIT_AND_RUN_RISK, {}, None, running)

    assert step not in (ActionKind.RESUME, ActionKind.LIFT_SHARE_LIMITS)


async def test_a_paused_torrent_with_no_limit_still_gets_resume():
    client = FakeClient()
    eng = RecoveryEngine(client, TrackerRouter({}), RecoveryConfig(cooldown_minutes={}))
    stopped = make_torrent(state=TorrentState.PAUSED, raw_state="stoppedUP")

    assert eng._next_step(Ailment.HIT_AND_RUN_RISK, {}, None, stopped) is ActionKind.RESUME


# --- E-11 -------------------------------------------------------------------


def test_a_global_ratio_cap_is_seen_as_blocking():
    torrent = make_torrent(ratio=2.5, ratio_limit=-2.0, max_ratio=2.0)

    assert blocking_limits(torrent) == ["ratio"]


def test_a_global_seeding_time_cap_is_seen_as_blocking():
    torrent = make_torrent(seeding_time=600 * 60, seeding_time_limit=-2, max_seeding_time=600)

    assert blocking_limits(torrent) == ["seeding time"]


def test_an_inactive_cap_is_seen_when_nothing_moved_for_that_long():
    torrent = make_torrent(
        max_inactive_seeding_time=60, last_activity=int(time.time()) - 61 * 60
    )

    assert blocking_limits(torrent) == ["inactive time"]


def test_a_recent_upload_is_not_an_inactive_block():
    torrent = make_torrent(max_inactive_seeding_time=60, last_activity=int(time.time()) - 60)

    assert blocking_limits(torrent) == []


def test_no_limit_blocks_when_none_is_set():
    assert blocking_limits(make_torrent()) == []


async def test_lifting_a_global_cap_sets_never_stop_for_that_dimension():
    """"Use global" is what stops it, so the torrent has to say unlimited."""
    client = FakeClient()
    torrent = make_torrent(
        state=TorrentState.PAUSED, raw_state="stoppedUP", ratio=2.5, ratio_limit=-2.0, max_ratio=2.0
    )

    result = await lift_share_limits(client, torrent)

    assert result.ok
    call = next(c for c in client.calls if c[0] == "set_share_limits")
    assert call[2] == -1


async def test_lifting_the_torrents_own_cap_goes_back_to_global():
    client = FakeClient()
    torrent = make_torrent(
        state=TorrentState.PAUSED, raw_state="stoppedUP", ratio=2.5, ratio_limit=2.0, max_ratio=2.0
    )

    await lift_share_limits(client, torrent)

    call = next(c for c in client.calls if c[0] == "set_share_limits")
    assert call[2] is None


def test_the_client_reads_the_effective_limits():
    raw = {
        "hash": "a" * 40,
        "name": "x",
        "state": "stoppedUP",
        "max_ratio": 2.0,
        "max_seeding_time": 600,
        "max_inactive_seeding_time": -1,
    }
    torrent = QbittorrentClient._parse(raw)
    assert (torrent.max_ratio, torrent.max_seeding_time, torrent.max_inactive_seeding_time) == (
        2.0,
        600,
        -1,
    )


def test_the_stop_reason_names_a_global_limit():
    from stallarr.diagnosis.rules import _share_limit_reason

    torrent = make_torrent(ratio=2.5, max_ratio=2.0)

    assert "limit of 2" in _share_limit_reason(torrent)


# --- U-03: stock UNIT3D announce errors (TrackerException.php) ---------------



def _plugin():
    return Unit3D(TrackerConfig(id="x", url="https://x.example", passkey="k"))


@pytest.mark.parametrize(
    "message,expected",
    [
        ("You last announced 120 s ago. Please respect the min interval.", "rate_limited"),
        ("Your account is not enabled! ( Current `Banned` )", "account"),
        ("Your downloading privileges have been disabled! (Read the rules)", "account"),
        ("Your ratio is too low! You need to wait 300 seconds to start.", "account"),
        ("Your slot limit is reached! You may at most download 3 torrents at the same time", "account"),
        ("You have reached a rate limit. You can only seed/leech a single torrent from upto 3 locations.", "account"),
        ("We believe you're trying to cheat. And your account is disabled.", "account"),
        ("Client qBittorrent/5.2.3 banned due to: leaks passkeys .", "client_banned"),
        ("Client Foo is not acceptable! Please check our Whitelist.", "client_banned"),
        ("You do not have permission to access a pending torrent.", "moderation"),
        ("Torrent not registered with this tracker.", "unregistered"),
        ("Passkey does not exist! Please Re-download the .torrent", "auth"),
    ],
)
def test_unit3d_announce_messages_are_classified(message, expected):
    assert _plugin().classify_message(message) == expected


def _diagnose(message, status=4):
    torrent = make_torrent(
        trackers=[TrackerEntry(url="https://x.example/announce/k", status=status, message=message)],
        time_active=10_000,
    )
    from stallarr.config import RuleConfig

    return diagnose_local(torrent, RuleConfig(), _plugin())


def test_an_account_refusal_is_one_critical_finding_with_no_repair_steps():
    from stallarr.models import AILMENT_ACTIONS

    diagnosis = _diagnose("Your account is not enabled! ( Current `Banned` )")

    assert diagnosis.primary.ailment is Ailment.TRACKER_ACCOUNT
    assert AILMENT_ACTIONS[Ailment.TRACKER_ACCOUNT] == (ActionKind.ESCALATE,)


def test_the_min_interval_message_raises_no_finding():
    diagnosis = _diagnose("You last announced 120 s ago. Please respect the min interval.")

    assert Ailment.TRACKER_DOWN not in diagnosis.ailments
    assert diagnosis.healthy


def test_a_moderated_torrent_is_info_with_no_steps():
    from stallarr.models import AILMENT_ACTIONS, Severity

    diagnosis = _diagnose("You do not have permission to access a pending torrent.")

    assert diagnosis.primary.ailment is Ailment.IN_MODERATION
    assert diagnosis.severity is Severity.INFO
    assert AILMENT_ACTIONS[Ailment.IN_MODERATION] == ()


async def test_an_account_alert_is_sent_once_per_tracker(monkeypatch):
    from stallarr.config import NotifyConfig
    from stallarr.notify import Notifier

    sent = []
    notifier = Notifier(NotifyConfig(discord_enabled=True, discord_webhook_url="https://example.invalid/h"))

    async def fake_send(title, fields, severity):
        sent.append(fields["Torrent"])
        return True

    monkeypatch.setattr(notifier, "_send", fake_send)
    for n in range(3):
        torrent = make_torrent(infohash=uuid.uuid4().hex[:40], name=f"T{n}")
        diagnosis = Diagnosis(
            torrent=torrent,
            findings=[Finding(Ailment.TRACKER_ACCOUNT, "refused")],
            tracker_id="x",
        )
        await notifier.alert(diagnosis, None)

    assert len(sent) == 1


# --- E-12: refresh_announce rewrites every matching entry --------------------



class _Client(FakeClient):
    async def remove_trackers(self, infohash, urls):
        await self._record("remove_trackers", infohash, tuple(urls))


def _unit3d(passkey="NEW"):
    return Unit3D(
        TrackerConfig(id="x", url="https://x.example", passkey=passkey, extra_hosts=["x.example"])
    )


async def test_every_stale_entry_for_the_site_is_rewritten():
    client = _Client()
    torrent = make_torrent(
        trackers=[
            TrackerEntry(url="https://x.example/announce/OLD1", status=4),
            TrackerEntry(url="https://x.example/announce/OLD2", status=4),
        ]
    )

    result = await refresh_announce(client, torrent, plugin=_unit3d())

    assert result.ok
    replaced = [c for c in client.calls if c[0] == "replace_tracker"]
    removed = [c for c in client.calls if c[0] == "remove_trackers"]
    assert len(replaced) == 1, "the first stale entry becomes the right URL"
    assert replaced[0][3] == "https://x.example/announce/NEW"
    assert len(removed) == 1, "the second would collide, so the redundant entry is removed"


async def test_an_unrelated_trackers_url_is_never_overwritten():
    client = _Client()
    torrent = make_torrent(
        trackers=[TrackerEntry(url="https://other.example/announce/zzz", status=2)]
    )

    await refresh_announce(client, torrent, plugin=_unit3d())

    assert all(c[0] != "replace_tracker" for c in client.calls)
    assert any(c[0] == "add_tracker" for c in client.calls)


# --- E-13: reannounce timing -------------------------------------------------


async def test_a_reannounce_inside_the_sites_window_waits_instead_of_escalating():
    eng = RecoveryEngine(_Client(), TrackerRouter({}), RecoveryConfig(cooldown_minutes={}))
    torrent = make_torrent(reannounce_in=1500)  # announced 5 minutes ago

    step = eng._next_step(Ailment.TRACKER_DOWN, {}, _unit3d(), torrent)

    assert step is None


async def test_a_reannounce_is_allowed_when_the_window_has_passed_or_is_unknown():
    eng = RecoveryEngine(_Client(), TrackerRouter({}), RecoveryConfig(cooldown_minutes={}))

    due = make_torrent(reannounce_in=0)
    unknown = make_torrent(reannounce_in=-1)

    assert eng._next_step(Ailment.TRACKER_DOWN, {}, _unit3d(), due) is ActionKind.REANNOUNCE
    assert eng._next_step(Ailment.TRACKER_DOWN, {}, _unit3d(), unknown) is ActionKind.REANNOUNCE


def test_the_client_parses_seconds_to_the_next_announce():
    raw = {"hash": "a" * 40, "name": "x", "state": "uploading", "reannounce": 840}

    assert QbittorrentClient._parse(raw).reannounce_in == 840


def test_the_default_reannounce_cooldown_is_thirty_minutes():
    assert RecoveryConfig().cooldown_minutes["reannounce"] == 30


# --- E-14: a dry run says it once --------------------------------------------


async def test_a_dry_run_logs_one_preview_per_cooldown():
    eng = RecoveryEngine(_Client(), TrackerRouter({}), RecoveryConfig(dry_run=True))
    torrent = make_torrent(
        infohash=uuid.uuid4().hex[:40], state=TorrentState.PAUSED, raw_state="stoppedUP"
    )
    diagnosis = Diagnosis(
        torrent=torrent, findings=[Finding(Ailment.UNEXPECTEDLY_PAUSED, "x")], tracker_id=None
    )

    for _ in range(3):
        await eng.repair(diagnosis)

    rows = await db.get_history(50, infohash=torrent.infohash)
    assert len(rows) == 1


# --- E-17: a stopped torrent's tracker rows are stale ------------------------


def test_a_stopped_torrent_with_failing_trackers_is_not_tracker_down():
    from stallarr.config import RuleConfig

    torrent = make_torrent(
        state=TorrentState.PAUSED,
        raw_state="stoppedUP",
        trackers=[TrackerEntry(url="https://x.example/announce/k", status=4, message="timeout")],
    )

    diagnosis = diagnose_local(torrent, RuleConfig(), _plugin())

    assert Ailment.TRACKER_DOWN not in diagnosis.ailments


def test_a_stopped_torrent_the_site_deleted_is_still_unregistered():
    from stallarr.config import RuleConfig

    torrent = make_torrent(
        state=TorrentState.PAUSED,
        raw_state="stoppedUP",
        trackers=[
            TrackerEntry(
                url="https://x.example/announce/k",
                status=4,
                message="Torrent not registered with this tracker.",
            )
        ],
    )

    diagnosis = diagnose_local(torrent, RuleConfig(), _plugin())

    assert Ailment.UNREGISTERED in diagnosis.ailments


# --- WP-7: obligations and scan state ----------------------------------------

from stallarr.config import Config  # noqa: E402
from stallarr.service import _was_previously_sick  # noqa: E402


def test_a_redownloaded_torrent_does_not_count_as_previously_sick():
    cfg = Config()
    plain = make_torrent(tags=[cfg.recovery.redownload_tag, "stallarr:redownloaded"])

    assert not _was_previously_sick(plain, cfg)
    assert _was_previously_sick(make_torrent(tags=[cfg.recovery.working_tag]), cfg)
    assert _was_previously_sick(make_torrent(tags=[cfg.recovery.escalation_tag]), cfg)


def test_the_new_default_redownload_tag_has_no_stallarr_prefix_and_the_old_one_migrates(
    monkeypatch, tmp_path
):
    from stallarr import config as config_module

    assert Config().recovery.redownload_tag == "stallarr-redownloaded"
    path = tmp_path / "config.json"
    path.write_text('{"recovery": {"redownload_tag": "stallarr:redownloaded"}}')
    monkeypatch.setattr(config_module, "CONFIG_PATH", path, raising=False)
    cfg = config_module.load()
    assert cfg.recovery.redownload_tag == "stallarr-redownloaded"


def test_a_user_pause_on_a_redownloaded_torrent_is_left_alone():
    from stallarr.config import RuleConfig

    torrent = make_torrent(
        state=TorrentState.PAUSED, raw_state="stoppedUP", tags=["stallarr:redownloaded"]
    )

    diagnosis = diagnose_local(torrent, RuleConfig())

    assert Ailment.UNEXPECTEDLY_PAUSED not in diagnosis.ailments


async def test_escalation_survives_losing_the_tag():
    await db.record_attempt("e" * 40, "tracker_down", "escalate")

    assert "e" * 40 in await db.escalated_hashes()
    await db.clear_attempts("e" * 40)
    assert "e" * 40 not in await db.escalated_hashes()
