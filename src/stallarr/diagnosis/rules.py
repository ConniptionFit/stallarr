"""Turn a torrent's client-side state into a list of concrete ailments.

Diagnosis is deliberately two-phase:

  * :func:`diagnose_local` uses only data the torrent client already gave us, so
    it costs nothing and runs on every torrent every scan.
  * :func:`enrich` asks the tracker plugin follow-up questions, and only runs
    for torrents that already look suspicious. Private trackers ban you for
    hammering their API, and most torrents are fine.
"""

from __future__ import annotations

import logging
import time

from ..config import RuleConfig
from ..models import (
    TRACKER_DISABLED,
    TRACKER_NOT_CONTACTED,
    Ailment,
    Diagnosis,
    Finding,
    Torrent,
    TorrentState,
)
from ..trackers.base import TrackerError, TrackerPlugin

log = logging.getLogger(__name__)


def should_skip(torrent: Torrent, rules: RuleConfig, ignored: set[str]) -> str | None:
    """Return a reason string if this torrent is out of scope, else None."""
    if torrent.infohash in ignored:
        return "manually ignored"
    if not torrent.trackers_known:
        return "tracker list unavailable this scan"
    if rules.only_categories and torrent.category not in rules.only_categories:
        return "category not in only_categories"
    if torrent.category in rules.ignore_categories:
        return "category ignored"
    if any(tag in rules.ignore_tags for tag in torrent.tags):
        return "ignore tag present"
    if rules.ignore_queued and torrent.state is TorrentState.QUEUED:
        return "queued by client"
    if torrent.state in (TorrentState.CHECKING, TorrentState.MOVING):
        return f"client is busy ({torrent.raw_state})"
    return None


def diagnose_local(
    torrent: Torrent,
    rules: RuleConfig,
    plugin: TrackerPlugin | None = None,
    now: float | None = None,
) -> Diagnosis:
    now = now or time.time()
    diagnosis = Diagnosis(torrent=torrent, tracker_id=plugin.id if plugin else None)

    # Freshly added torrents get a grace period; everything looks stalled for
    # the first few minutes while metadata and peers come in.
    age = now - torrent.added_on if torrent.added_on else 1e9
    if age < rules.new_torrent_grace_minutes * 60:
        return diagnosis

    findings = diagnosis.findings
    _check_client_state(torrent, findings)
    _check_trackers(torrent, plugin, findings)
    _check_paused(torrent, rules, findings)
    _check_announcing(torrent, rules, findings)
    _check_stalls(torrent, rules, now, findings)
    return diagnosis


def _check_client_state(torrent: Torrent, findings: list[Finding]) -> None:
    if torrent.state is TorrentState.MISSING_FILES:
        findings.append(Finding(Ailment.MISSING_FILES, "client reports missing files on disk"))
    elif torrent.state is TorrentState.ERROR:
        findings.append(Finding(Ailment.CLIENT_ERROR, f"client error state ({torrent.raw_state})"))


def _check_trackers(torrent: Torrent, plugin: TrackerPlugin | None, findings: list[Finding]) -> None:
    real = torrent.real_trackers
    if not real:
        return

    verdicts = {
        id(entry): (
            plugin.classify_message(entry.message) if plugin else _default_classify(entry.message)
        )
        for entry in real
    }
    for entry in real:
        verdict = verdicts[id(entry)]
        # A stopped torrent is not announcing, so whatever its tracker rows say
        # is the last answer from before it stopped. Only "this torrent is gone"
        # still means something; the rest would send repairs at a torrent the
        # user, or a share limit, stopped on purpose.
        if torrent.is_paused and verdict != "unregistered":
            continue
        if verdict not in ("unregistered", "auth", "account", "client_banned", "moderation"):
            continue
        # One dead tracker on a multi-tracker torrent is not grounds to condemn
        # it, or to rewrite its announce URL, while another entry still works.
        if any(other.working for other in real if other is not entry):
            continue
        detail = f"{entry.host}: {entry.message}"
        if verdict == "unregistered":
            findings.append(Finding(Ailment.UNREGISTERED, detail, source="announce"))
        elif verdict == "auth":
            findings.append(Finding(Ailment.TRACKER_AUTH, detail))
        elif verdict == "moderation":
            findings.append(Finding(Ailment.IN_MODERATION, detail))
        else:
            findings.append(Finding(Ailment.TRACKER_ACCOUNT, detail))
        return

    # A site telling us to wait is not a site that is down; our own announce
    # inside its window is what produced the message.
    counted = [e for e in real if verdicts[id(e)] != "rate_limited"]

    # Only call the tracker down when *every* real tracker is failing; a torrent
    # with one dead backup tracker is still perfectly healthy.
    if counted and not torrent.is_paused and all(not entry.working for entry in counted):
        detail = next((e.message for e in counted if e.message), "no working tracker")
        findings.append(
            Finding(Ailment.TRACKER_DOWN, f"all {len(counted)} tracker(s) failing: {detail}")
        )


def _default_classify(message: str) -> str | None:
    from ..trackers.base import UNREGISTERED_MARKERS, classify_common

    low = (message or "").lower()
    if not low:
        return None
    if any(marker in low for marker in UNREGISTERED_MARKERS):
        return "unregistered"
    return classify_common(low)


def _check_paused(torrent: Torrent, rules: RuleConfig, findings: list[Finding]) -> None:
    if not torrent.is_paused:
        return
    # A torrent the user paused on purpose is not a fault. We only flag pauses
    # we can attribute to ourselves, unless the operator opts in explicitly.
    #
    # "Attribute to ourselves" is a guess, and a weak one: the escalation tag is
    # permanent, so after a torrent is escalated *every* later pause looks
    # self-inflicted — including the client stopping it at its own share limit.
    # Naming that cause when we can see it is the difference between a report
    # someone can act on and one that sends them looking for a bug in stallarr.
    ours = any(
        tag.startswith("stallarr:") and tag != "stallarr:redownloaded" for tag in torrent.tags
    )
    if not (ours or rules.flag_user_paused):
        return

    reason = _share_limit_reason(torrent)
    detail = f"paused ({torrent.raw_state})"
    if reason:
        detail = f"stopped by the client: {reason}"
    findings.append(Finding(Ailment.UNEXPECTEDLY_PAUSED, detail))


def _share_limit_reason(torrent: Torrent) -> str:
    """Why the client stopped this torrent, when a share limit explains it.

    qBittorrent enforces per-torrent ratio and seeding-time caps by *stopping*
    the torrent, and reports no distinct state for it — a capped torrent and a
    hand-paused one are both `stoppedUP`. Resuming one is futile: it is stopped
    again within seconds.
    """
    blocking = torrent.blocking_limits()
    if not blocking:
        return ""
    ratio, seeding, inactive = torrent.effective_limits()
    if "ratio" in blocking:
        return f"ratio {torrent.ratio:.2f} reached its limit of {ratio:g}"
    if "seeding time" in blocking:
        days = seeding / 1440
        return f"seeding time reached its limit of {int(seeding)} min ({days:.1f} days)"
    return f"inactive for over {int(inactive)} min, the inactive seeding limit"


def _check_announcing(torrent: Torrent, rules: RuleConfig, findings: list[Finding]) -> None:
    if torrent.is_paused:
        return
    real = torrent.real_trackers
    if not real:
        return
    # qBittorrent has no per-tracker "last announce" field, so we infer: a
    # torrent that has been active for longer than the announce interval and
    # still shows no contacted tracker never got its announce out.
    if torrent.time_active < rules.announce_timeout_minutes * 60:
        return
    if all(entry.status in (TRACKER_NOT_CONTACTED, TRACKER_DISABLED) for entry in real):
        findings.append(
            Finding(
                Ailment.NOT_ANNOUNCING,
                f"active {torrent.time_active // 60}m with no tracker contacted",
            )
        )


def idle_for(torrent: Torrent, now: float) -> float:
    """Seconds since this torrent last moved any data, in either direction.

    A torrent that has never moved a byte has no activity stamp to measure
    from, and reading that as "idle for 0 seconds" made the deadest possible
    download — added, never connected to anyone — the one case that could
    never be flagged as stalled. Its age is the honest stand-in.
    """
    last = max(torrent.last_activity, torrent.added_on)
    return max(now - last, 0) if last else 0


def _check_stalls(torrent: Torrent, rules: RuleConfig, now: float, findings: list[Finding]) -> None:
    if torrent.is_paused:
        return
    idle_seconds = idle_for(torrent, now)

    if not torrent.is_complete:
        if torrent.dlspeed == 0 and idle_seconds > rules.stalled_download_minutes * 60:
            findings.append(
                Finding(
                    Ailment.STALLED_DOWNLOAD,
                    f"{torrent.progress:.1%} done, no data for {int(idle_seconds // 60)}m",
                )
            )
        return

    # Seeding with nobody to seed to is normal and must not be flagged. The
    # real fault is: the tracker says leechers exist, but we are connected to
    # none of them — that means our announce is not reaching them.
    if torrent.upspeed > 0 or torrent.num_leechs > 0:
        return
    if idle_seconds <= rules.stalled_upload_minutes * 60:
        return

    swarm_leechers = max((e.num_leeches for e in torrent.real_trackers), default=-1)
    trackers_broken = bool(torrent.real_trackers) and all(not e.working for e in torrent.real_trackers)

    if swarm_leechers > 0:
        findings.append(
            Finding(
                Ailment.STALLED_UPLOAD,
                f"tracker reports {swarm_leechers} leecher(s) but we have 0 peers "
                f"for {int(idle_seconds // 60)}m",
            )
        )
    elif trackers_broken:
        findings.append(
            Finding(
                Ailment.STALLED_UPLOAD,
                f"idle {int(idle_seconds // 60)}m with no working tracker",
            )
        )


async def enrich(
    diagnosis: Diagnosis, plugin: TrackerPlugin | None, rules: RuleConfig
) -> bool | None:
    """Confirm or refine a suspicious diagnosis using the tracker plugin.

    Mutates `diagnosis` in place. Never raises: a tracker being unreachable is
    itself useful information, not a reason to abort the scan.

    Returns what the tracker said about the torrent:

    * `True`  - the site has it.
    * `False` - the site said it is gone (an explicit answer, see
      `TrackerPlugin.torrent_info`).
    * `None`  - no answer: a timeout, an unsupported plugin, or a lookup that
      could not tell. Findings are left exactly as they were and the caller must
      not stamp the torrent as checked, or a failure would push it to the back
      of the recheck queue.
    """
    from ..trackers.base import Capability

    if plugin is None or not plugin.can(Capability.TORRENT_INFO):
        return None

    torrent = diagnosis.torrent
    try:
        info = await plugin.torrent_info(torrent.infohash, torrent=torrent)
    except TrackerError as exc:
        log.debug("tracker lookup failed for %s: %s", torrent.name, exc)
        return None
    if info is None or info.exists is None:
        return None

    if info.exists is False:
        # Authoritative: the site does not have this torrent any more. Replace
        # softer findings with the terminal one so we stop retrying.
        if Ailment.UNREGISTERED not in diagnosis.ailments:
            diagnosis.findings = [
                f for f in diagnosis.findings if f.ailment is not Ailment.TRACKER_DOWN
            ]
            diagnosis.findings.append(
                Finding(
                    Ailment.UNREGISTERED,
                    f"{plugin.name} no longer lists this torrent",
                    source="lookup",
                )
            )
        return False

    # The torrent exists, so a "tracker down" reading was a transient blip.
    diagnosis.findings = [f for f in diagnosis.findings if f.ailment is not Ailment.UNREGISTERED]

    return True
