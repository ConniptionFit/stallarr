"""The individual repair steps.

Each function takes the shared context and returns an ActionResult. They are
intentionally small and independent — the escalation logic lives in engine.py.
"""

from __future__ import annotations

import asyncio
import logging

from ..clients.base import ClientError, TorrentClient
from ..config import RecoveryConfig
from ..models import ActionKind, ActionResult, Torrent
from ..trackers.base import Capability, TrackerError, TrackerPlugin
from ..utils import infohash_from_torrent, redact_secrets

log = logging.getLogger(__name__)

#: Strong references to fire-and-forget tasks, which the loop only holds weakly.
_background: set[asyncio.Task] = set()


async def resume(client: TorrentClient, torrent: Torrent, **_) -> ActionResult:
    await client.resume(torrent.infohash)
    return ActionResult(ActionKind.RESUME, True, "resumed torrent")


async def reannounce(client: TorrentClient, torrent: Torrent, **_) -> ActionResult:
    await client.reannounce(torrent.infohash)
    return ActionResult(ActionKind.REANNOUNCE, True, "forced a tracker reannounce")


async def refresh_announce(
    client: TorrentClient, torrent: Torrent, plugin: TrackerPlugin | None = None, **_
) -> ActionResult:
    """Repair the announce URL itself — the fix for passkey and domain changes."""
    if plugin is None or not plugin.can(Capability.ANNOUNCE_URL):
        return ActionResult(ActionKind.REFRESH_ANNOUNCE, False, "tracker cannot supply announce URLs")

    # Every entry for this site, not just the first: a torrent that lists
    # several of its announce URLs would otherwise keep the stale ones. An entry
    # for a *different* site is never touched; with no match we add a tracker.
    entries = [e for e in torrent.real_trackers if plugin.matches_host(e.host)]
    present = {e.url for e in entries}
    changes: list[str] = []

    try:
        if not entries:
            fresh = await plugin.announce_url(torrent.infohash, None)
            if not fresh:
                return ActionResult(
                    ActionKind.REFRESH_ANNOUNCE, False, "announce URL already correct"
                )
            await client.add_tracker(torrent.infohash, fresh)
            changes.append(f"added announce URL {_redact(fresh)}")
        for entry in entries:
            fresh = await plugin.announce_url(torrent.infohash, entry.url)
            if not fresh or fresh == entry.url:
                continue
            if fresh in present:
                # The right URL is already listed; renaming onto it would be
                # refused, and the stale entry is the redundant one.
                await client.remove_trackers(torrent.infohash, [entry.url])
                changes.append(f"removed stale announce URL {_redact(entry.url)}")
            else:
                await client.replace_tracker(torrent.infohash, entry.url, fresh)
                present.add(fresh)
                changes.append(f"rewrote announce URL to {_redact(fresh)}")
    except TrackerError as exc:
        return ActionResult(ActionKind.REFRESH_ANNOUNCE, False, str(exc))

    if not changes:
        return ActionResult(ActionKind.REFRESH_ANNOUNCE, False, "announce URL already correct")

    await client.reannounce(torrent.infohash)
    return ActionResult(ActionKind.REFRESH_ANNOUNCE, True, "; ".join(changes))


async def recheck(client: TorrentClient, torrent: Torrent, **_) -> ActionResult:
    await client.recheck(torrent.infohash)
    return ActionResult(ActionKind.RECHECK, True, "queued a force recheck")


async def lift_share_limits(client: TorrentClient, torrent: Torrent, **_) -> ActionResult:
    """Clear a per-torrent share limit that is stopping the torrent.

    Only reached from the hit-and-run ladder, and deliberately so: this changes
    a setting the user chose. It is justified there because the alternative is
    worse — a torrent that has hit its seeding-time or ratio cap is stopped by
    the client and *re-stopped within seconds* of any resume, so every other
    repair step reports success while the tracker counts down to a penalty.

    The limits go back to "use the global setting" rather than "unlimited", so a
    global cap the user sets later still applies. Whatever is not blocking is
    left exactly as it was.
    """
    blocking = blocking_limits(torrent)
    if not blocking:
        return ActionResult(
            ActionKind.LIFT_SHARE_LIMITS, False, "no share limit is stopping this torrent"
        )

    def lifted(own: float, name: str) -> float | None:
        """New per-torrent value for a limit that is blocking.

        A cap of the torrent's own goes back to "use the global setting". A cap
        that *is* the global one cannot be lifted that way, since "use global" is
        what stops it: the torrent gets "never stop" for that dimension.
        """
        if name not in blocking:
            return own
        return None if own > 0 else -1

    await client.set_share_limits(
        torrent.infohash,
        ratio=lifted(torrent.ratio_limit, "ratio"),
        seeding_minutes=lifted(torrent.seeding_time_limit, "seeding time"),
        inactive_minutes=lifted(torrent.inactive_seeding_time_limit, "inactive time"),
    )
    await client.resume(torrent.infohash)
    return ActionResult(
        ActionKind.LIFT_SHARE_LIMITS,
        True,
        f"cleared {' and '.join(blocking)} limit and resumed",
    )


def blocking_limits(torrent: Torrent) -> list[str]:
    """Which share limits, the torrent's own or the global one, it has met."""
    return torrent.blocking_limits()


async def toggle(
    client: TorrentClient, torrent: Torrent, recovery_cfg: RecoveryConfig | None = None, **_
) -> ActionResult:
    """Stop/start cycle — clears wedged libtorrent session state."""
    delay = recovery_cfg.toggle_pause_seconds if recovery_cfg else 10
    await client.pause(torrent.infohash)

    async def finish() -> None:
        # Off the scan: sleeping here held every later torrent for `delay`
        # seconds. If the process dies in between, the torrent is left stopped
        # under our own tag, which the next scan reads as "stopped unexpectedly"
        # and resumes.
        await asyncio.sleep(delay)
        try:
            await client.resume(torrent.infohash)
            await client.reannounce(torrent.infohash)
        except ClientError as exc:
            log.warning("could not resume %s after the toggle: %s", torrent.name, exc)

    task = asyncio.create_task(finish(), name="stallarr-toggle-resume")
    _background.add(task)
    task.add_done_callback(_background.discard)
    return ActionResult(ActionKind.TOGGLE, True, f"stopped; resuming in {delay}s")


async def replace_torrent(
    client: TorrentClient, torrent: Torrent, plugin: TrackerPlugin | None = None, **_
) -> ActionResult:
    """Re-add from a freshly downloaded .torrent, keeping the data on disk.

    This is the last automatic resort: it fixes corrupt resume data and stale
    metadata. It never deletes files, and it refuses to run unless the fresh
    .torrent has the same infohash — otherwise we would silently swap the
    torrent for a different release.
    """
    if plugin is None or not plugin.can(Capability.TORRENT_FILE):
        return ActionResult(ActionKind.REPLACE_TORRENT, False, "tracker cannot supply .torrent files")

    try:
        data = await plugin.fetch_torrent_file(torrent.infohash, torrent=torrent)
    except TrackerError as exc:
        return ActionResult(ActionKind.REPLACE_TORRENT, False, str(exc))
    if not data:
        return ActionResult(ActionKind.REPLACE_TORRENT, False, "tracker returned no .torrent")

    fresh_hash = infohash_from_torrent(data)
    if fresh_hash != torrent.infohash:
        return ActionResult(
            ActionKind.REPLACE_TORRENT,
            False,
            f"refusing to re-add: downloaded infohash {fresh_hash} != {torrent.infohash}",
        )

    # Export what the client holds now, so a failure can put it back as it was.
    try:
        backup = await client.export_torrent(torrent.infohash)
    except (ClientError, AttributeError):
        backup = data  # same infohash, checked above

    where = torrent.save_path
    await client.delete(torrent.infohash, delete_files=False)
    if not await _wait_until(client, torrent.infohash, present=False):
        return ActionResult(
            ActionKind.REPLACE_TORRENT,
            False,
            "the client did not finish removing the torrent in time; nothing was re-added "
            f"(data is intact at {where}). Check the client",
        )

    add_kwargs = {
        "category": torrent.category,
        "tags": torrent.tags,
        "save_path": torrent.save_path,
        "skip_checking": False,
        "paused": False,
        # The data is already where the old torrent kept it, in its own layout.
        "content_layout": "Original",
    }
    failure = ""
    try:
        await client.add_torrent_file(data, **add_kwargs)
        if not await _wait_until(client, torrent.infohash, present=True):
            failure = "the client accepted the add but the torrent never appeared"
    except ClientError as exc:
        failure = str(exc)

    if failure:
        # Put the exported copy back, then say plainly what happened.
        try:
            await client.add_torrent_file(backup, **add_kwargs)
            restored = await _wait_until(client, torrent.infohash, present=True)
        except ClientError:
            restored = False
        state = "the original was re-added" if restored else "RE-ADD ALSO FAILED, TORRENT IS OUT OF THE CLIENT"
        return ActionResult(
            ActionKind.REPLACE_TORRENT,
            False,
            f"replace failed ({failure}); {state}. Data is intact at {where}",
        )

    note = await _carry_over_limits(client, torrent)
    return ActionResult(
        ActionKind.REPLACE_TORRENT, True, "re-added from a fresh .torrent, data kept" + note
    )


#: How long to wait for qBittorrent's asynchronous removal and add to settle.
_REPLACE_POLL_SECONDS = 30.0
_REPLACE_POLL_INTERVAL = 1.0


async def _wait_until(client: TorrentClient, infohash: str, *, present: bool) -> bool:
    waited = 0.0
    while True:
        try:
            found = await client.get_torrent(infohash) is not None
        except ClientError:
            found = not present
        if found == present:
            return True
        if waited >= _REPLACE_POLL_SECONDS:
            return False
        await asyncio.sleep(_REPLACE_POLL_INTERVAL)
        waited += _REPLACE_POLL_INTERVAL


async def _carry_over_limits(client: TorrentClient, torrent: Torrent) -> str:
    """Re-apply per-torrent share limits the old torrent had. Removing a torrent
    loses them, and a limit the user set deliberately should survive a repair."""
    explicit = (
        torrent.ratio_limit not in (-2, -2.0),
        torrent.seeding_time_limit != -2,
        torrent.inactive_seeding_time_limit != -2,
    )
    if not any(explicit):
        return ""
    try:
        await client.set_share_limits(
            torrent.infohash,
            ratio=torrent.ratio_limit if torrent.ratio_limit != -2 else None,
            seeding_minutes=torrent.seeding_time_limit if torrent.seeding_time_limit != -2 else None,
            inactive_minutes=torrent.inactive_seeding_time_limit,
        )
    except ClientError as exc:
        return f"; WARNING: share limits were not restored ({exc})"
    return "; share limits restored"


async def escalate(
    client: TorrentClient, torrent: Torrent, recovery_cfg: RecoveryConfig | None = None, **_
) -> ActionResult:
    """Give up automatically and hand the torrent to a human."""
    if recovery_cfg and recovery_cfg.tagging_enabled:
        try:
            await client.add_tags(torrent.infohash, [recovery_cfg.escalation_tag])
            await client.remove_tags(torrent.infohash, [recovery_cfg.working_tag])
        except ClientError as exc:
            log.warning("could not tag %s: %s", torrent.name, exc)
    return ActionResult(ActionKind.ESCALATE, True, "exhausted automatic recovery — needs manual attention")


HANDLERS = {
    ActionKind.RESUME: resume,
    ActionKind.REANNOUNCE: reannounce,
    ActionKind.REFRESH_ANNOUNCE: refresh_announce,
    ActionKind.RECHECK: recheck,
    ActionKind.LIFT_SHARE_LIMITS: lift_share_limits,
    ActionKind.TOGGLE: toggle,
    ActionKind.REPLACE_TORRENT: replace_torrent,
    ActionKind.ESCALATE: escalate,
}

#: Steps that need a tracker plugin with a given capability.
REQUIRED_CAPABILITY = {
    ActionKind.REFRESH_ANNOUNCE: Capability.ANNOUNCE_URL,
    ActionKind.REPLACE_TORRENT: Capability.TORRENT_FILE,
}


#: Announce URLs contain passkeys; never write one to a log or webhook. The
#: engine redacts again before persisting, so this is belt and braces — it also
#: keeps the message readable at the point it is composed.
_redact = redact_secrets
