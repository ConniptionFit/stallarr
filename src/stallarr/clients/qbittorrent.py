"""qBittorrent WebUI API v2 driver.

Handles the 4.x/5.x naming split: 5.0 renamed pause/resume to stop/start and
kept the old routes as aliases for a while. We probe once and cache the verbs.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import httpx

from ..config import QbitConfig
from ..models import Torrent, TorrentState, TrackerEntry
from .base import ClientError

log = logging.getLogger(__name__)

#: qBittorrent `state` string -> our TorrentState
_STATE_MAP = {
    "error": TorrentState.ERROR,
    "missingFiles": TorrentState.MISSING_FILES,
    "uploading": TorrentState.SEEDING,
    "pausedUP": TorrentState.PAUSED,
    "stoppedUP": TorrentState.PAUSED,
    "queuedUP": TorrentState.QUEUED,
    "stalledUP": TorrentState.STALLED_UP,
    "checkingUP": TorrentState.CHECKING,
    "forcedUP": TorrentState.SEEDING,
    "allocating": TorrentState.DOWNLOADING,
    "downloading": TorrentState.DOWNLOADING,
    "metaDL": TorrentState.DOWNLOADING,
    "pausedDL": TorrentState.PAUSED,
    "stoppedDL": TorrentState.PAUSED,
    "queuedDL": TorrentState.QUEUED,
    "stalledDL": TorrentState.STALLED_DL,
    "checkingDL": TorrentState.CHECKING,
    "forcedDL": TorrentState.DOWNLOADING,
    "checkingResumeData": TorrentState.CHECKING,
    "moving": TorrentState.MOVING,
    "unknown": TorrentState.UNKNOWN,
}


class QbittorrentClient:
    name = "qbittorrent"

    def __init__(self, cfg: QbitConfig) -> None:
        self._cfg = cfg
        self._base = cfg.url.rstrip("/")
        self._client = httpx.AsyncClient(
            base_url=f"{self._base}/api/v2",
            timeout=httpx.Timeout(30.0, connect=10.0),
            verify=cfg.verify_ssl,
            follow_redirects=True,
            headers={"Referer": self._base, "Origin": self._base},
        )
        self._authed = False
        self._lock = asyncio.Lock()
        self._version: str = ""
        #: v5 renamed these; resolved lazily by _resolve_verbs().
        self._start_verb = "resume"
        self._stop_verb = "pause"
        self._verbs_resolved = False

    # --- transport ------------------------------------------------------------

    async def close(self) -> None:
        await self._client.aclose()

    async def connect(self) -> None:
        async with self._lock:
            await self._login()
        await self._resolve_verbs()

    async def _login(self) -> None:
        if not self._cfg.username and not self._cfg.password:
            # Host may be on the WebUI bypass list; treat as already authorised.
            self._authed = True
            return
        # A stale cookie from an expired session must not make a failed login
        # look like a success: only a cookie set by *this* response counts.
        self._client.cookies.clear()
        try:
            resp = await self._client.post(
                "/auth/login",
                data={"username": self._cfg.username, "password": self._cfg.password},
            )
        except httpx.HTTPError as exc:
            raise ClientError(f"cannot reach qBittorrent at {self._base}: {exc}") from exc

        body = resp.text.strip()
        if resp.status_code == 403:
            raise ClientError("qBittorrent refused the login (IP temporarily banned?)")
        if resp.status_code == 401:
            raise ClientError("qBittorrent login failed: wrong username or password (HTTP 401)")

        # Up to 5.1 success is 200 "Ok." and a wrong password is 200 "Fails."
        # with no cookie. From 5.2 success is 200 with an empty body and a wrong
        # password is 401. Either way the session cookie is set by a successful
        # response only, and the jar was emptied above.
        if resp.status_code < 400 and (self._has_session_cookie() or body == "Ok."):
            self._authed = True
            return

        detail = body or f"HTTP {resp.status_code}"
        raise ClientError(f"qBittorrent login failed: {detail}")

    def _has_session_cookie(self) -> bool:
        return any(name.startswith("QBT_SID") for name in self._client.cookies)

    async def _request(self, method: str, path: str, **kwargs) -> httpx.Response:
        if not self._authed:
            async with self._lock:
                if not self._authed:
                    await self._login()
        try:
            resp = await self._client.request(method, path, **kwargs)
        except httpx.HTTPError as exc:
            raise ClientError(f"qBittorrent request {path} failed: {exc}") from exc

        if resp.status_code in (401, 403):
            # Session expired mid-scan; re-auth once and retry.
            self._authed = False
            async with self._lock:
                await self._login()
            try:
                resp = await self._client.request(method, path, **kwargs)
            except httpx.HTTPError as exc:
                raise ClientError(f"qBittorrent request {path} failed: {exc}") from exc

        if resp.status_code >= 400:
            raise ClientError(f"qBittorrent {path} -> HTTP {resp.status_code}: {resp.text[:200]}")
        return resp

    @staticmethod
    def _json(resp: httpx.Response, path: str) -> Any:
        """Decode a JSON answer; a non-JSON 200 is a ClientError, not a crash."""
        try:
            return resp.json()
        except ValueError as exc:
            raise ClientError(f"qBittorrent {path} answered something other than JSON") from exc

    async def _get(self, path: str, params: dict | None = None) -> httpx.Response:
        return await self._request("GET", path, params=params)

    async def _post(self, path: str, data: dict | None = None, **kwargs) -> httpx.Response:
        return await self._request("POST", path, data=data, **kwargs)

    async def version(self) -> str:
        if not self._version:
            resp = await self._get("/app/version")
            self._version = resp.text.strip()
        return self._version

    async def _resolve_verbs(self) -> None:
        """qBittorrent 5.x renamed torrents/resume -> torrents/start."""
        if self._verbs_resolved:
            return
        raw = (await self.version()).lstrip("v")
        major = 0
        try:
            major = int(raw.split(".")[0])
        except (ValueError, IndexError):
            log.debug("could not parse qBittorrent version %r, assuming 4.x verbs", raw)
        if major >= 5:
            self._start_verb, self._stop_verb = "start", "stop"
        self._verbs_resolved = True

    # --- reads ----------------------------------------------------------------

    async def _supports_include_trackers(self) -> bool:
        """`torrents/info?includeTrackers=true` exists from qBittorrent 5.1.0."""
        raw = (await self.version()).lstrip("v")
        try:
            parts = tuple(int(p) for p in raw.split(".")[:2])
        except ValueError:
            return False
        return parts >= (5, 1)

    async def list_torrents(self) -> list[Torrent]:
        """Every torrent with its trackers: one request on 5.1.0 or later,
        one per torrent before that (2,000 torrents was 2,001 requests a scan)."""
        include = await self._supports_include_trackers()
        resp = await self._get("/torrents/info", params={"includeTrackers": "true"} if include else None)
        raw_list = self._json(resp, "/torrents/info")
        torrents = [self._parse(raw) for raw in raw_list]
        missing: list[Torrent] = []
        for torrent, raw in zip(torrents, raw_list, strict=True):
            embedded = raw.get("trackers") if include else None
            if isinstance(embedded, list):
                torrent.trackers = [self._tracker_entry(item) for item in embedded]
            else:
                # Not in the answer (an unexpected build): ask for it the old way.
                missing.append(torrent)
        if missing:
            await self._attach_trackers(missing)
        return torrents

    async def get_torrent(self, infohash: str) -> Torrent | None:
        resp = await self._get("/torrents/info", params={"hashes": infohash})
        raw_list = self._json(resp, "/torrents/info")
        if not raw_list:
            return None
        torrent = self._parse(raw_list[0])
        torrent.trackers = await self.get_trackers(infohash)
        return torrent

    async def _attach_trackers(self, torrents: list[Torrent]) -> None:
        """Tracker lists need one call each; bound the concurrency."""
        semaphore = asyncio.Semaphore(8)

        async def fetch(torrent: Torrent) -> None:
            async with semaphore:
                try:
                    torrent.trackers = await self.get_trackers(torrent.infohash)
                except ClientError as exc:
                    # Unknown, not empty: see Torrent.trackers_known.
                    torrent.trackers_known = False
                    log.warning("tracker fetch failed for %s: %s", torrent.name, exc)

        await asyncio.gather(*(fetch(t) for t in torrents))

    async def get_trackers(self, infohash: str) -> list[TrackerEntry]:
        resp = await self._get("/torrents/trackers", params={"hash": infohash})
        return [self._tracker_entry(raw) for raw in self._json(resp, "/torrents/trackers")]

    @staticmethod
    def _tracker_entry(raw: dict) -> TrackerEntry:
        return TrackerEntry(
            url=raw.get("url", ""),
            status=int(raw.get("status", 1)),
            message=raw.get("msg", "") or "",
            num_peers=int(raw.get("num_peers", 0) or 0),
            num_seeds=int(raw.get("num_seeds", -1) or -1),
            num_leeches=int(raw.get("num_leeches", -1) or -1),
        )

    @staticmethod
    def _parse(raw: dict) -> Torrent:
        raw_state = raw.get("state", "unknown")
        tags = [t.strip() for t in (raw.get("tags") or "").split(",") if t.strip()]
        return Torrent(
            infohash=(raw.get("hash") or "").lower(),
            name=raw.get("name", ""),
            state=_STATE_MAP.get(raw_state, TorrentState.UNKNOWN),
            raw_state=raw_state,
            progress=float(raw.get("progress", 0.0)),
            size=int(raw.get("size", 0)),
            amount_left=int(raw.get("amount_left", 0)),
            downloaded=int(raw.get("downloaded", 0)),
            uploaded=int(raw.get("uploaded", 0)),
            ratio=float(raw.get("ratio", 0.0)),
            num_seeds=int(raw.get("num_seeds", 0)),
            num_leechs=int(raw.get("num_leechs", 0)),
            dlspeed=int(raw.get("dlspeed", 0)),
            upspeed=int(raw.get("upspeed", 0)),
            added_on=int(raw.get("added_on", 0)),
            completion_on=int(raw.get("completion_on", 0)),
            last_activity=int(raw.get("last_activity", 0)),
            time_active=int(raw.get("time_active", 0)),
            seeding_time=int(raw.get("seeding_time", 0)),
            ratio_limit=float(raw.get("ratio_limit", -2) or -2),
            seeding_time_limit=int(raw.get("seeding_time_limit", -2) or -2),
            inactive_seeding_time_limit=int(raw.get("inactive_seeding_time_limit", -2) or -2),
            max_ratio=_num(raw.get("max_ratio"), -1.0),
            max_seeding_time=int(_num(raw.get("max_seeding_time"), -1)),
            max_inactive_seeding_time=int(_num(raw.get("max_inactive_seeding_time"), -1)),
            reannounce_in=int(_num(raw.get("reannounce"), -1)),
            share_limit_action=raw.get("share_limit_action", "") or "",
            share_limits_mode=raw.get("share_limits_mode", "") or "",
            category=raw.get("category", "") or "",
            tags=tags,
            save_path=raw.get("save_path", "") or "",
            content_path=raw.get("content_path", "") or "",
            comment=raw.get("comment", "") or "",
            eta=int(raw.get("eta", 0)),
            availability=float(raw.get("availability", 0.0) or 0.0),
        )

    # --- writes ---------------------------------------------------------------

    async def resume(self, infohash: str) -> None:
        await self._resolve_verbs()
        await self._post(f"/torrents/{self._start_verb}", {"hashes": infohash})

    async def pause(self, infohash: str) -> None:
        await self._resolve_verbs()
        await self._post(f"/torrents/{self._stop_verb}", {"hashes": infohash})

    async def reannounce(self, infohash: str) -> None:
        await self._post("/torrents/reannounce", {"hashes": infohash})

    async def recheck(self, infohash: str) -> None:
        await self._post("/torrents/recheck", {"hashes": infohash})

    #: qBittorrent's sentinels for a share limit: -1 is "no limit ever", -2 is
    #: "defer to the global setting". We use -2 — restoring default behaviour is
    #: less surprising than pinning an override the user never asked for, and it
    #: keeps a global limit they set later in force.
    USE_GLOBAL_LIMIT = -2

    #: qBittorrent's "never" for a share limit.
    NO_LIMIT = -1

    async def set_share_limits(
        self,
        infohash: str,
        *,
        ratio: float | None = None,
        seeding_minutes: int | None = None,
        inactive_minutes: int | None = None,
    ) -> None:
        """Set per-torrent share limits.

        None means "use the global setting" for ratio and seeding time, and
        "keep what the torrent has" for the inactive-time limit.

        From 5.2.0 the endpoint requires `shareLimitAction` and from 5.3.0 also
        `shareLimitsMode`; it rejects the whole call when one is missing, and
        older versions ignore names they do not know. So every field is sent,
        and the ones we are not changing are read back from the torrent.
        `share_limit_action` decides whether hitting a limit stops the torrent
        or deletes it, so it is echoed exactly and never defaulted when the
        torrent reports one. If the torrent cannot be read back nothing is
        sent.
        """
        current = await self.get_torrent(infohash)
        if current is None:
            # Without the torrent's own action and mode there is nothing safe
            # to send: defaults could turn "stop at limit" into "delete".
            raise ClientError(f"cannot set share limits: {infohash[:8]} not found in the client")
        payload: dict[str, Any] = {
            "hashes": infohash,
            "ratioLimit": self.USE_GLOBAL_LIMIT if ratio is None else ratio,
            "seedingTimeLimit": (
                self.USE_GLOBAL_LIMIT if seeding_minutes is None else seeding_minutes
            ),
            "inactiveSeedingTimeLimit": (
                inactive_minutes
                if inactive_minutes is not None
                else current.inactive_seeding_time_limit
            ),
            # Required from 5.2.0 (action) and 5.3.0 (mode); versions that do
            # not know a name ignore it. Echoed, never invented.
            "shareLimitAction": current.share_limit_action or "Default",
            "shareLimitsMode": current.share_limits_mode or "Default",
        }
        await self._post("/torrents/setShareLimits", payload)

    async def add_tracker(self, infohash: str, url: str) -> None:
        await self._post("/torrents/addTrackers", {"hash": infohash, "urls": url})

    async def replace_tracker(self, infohash: str, old_url: str, new_url: str) -> None:
        # 5.2.0 renamed origUrl to url and rejects the call without it. The
        # server only checks that the required names are present, so sending
        # both works on every version.
        await self._post(
            "/torrents/editTracker",
            {"hash": infohash, "origUrl": old_url, "url": old_url, "newUrl": new_url},
        )

    async def remove_trackers(self, infohash: str, urls: list[str]) -> None:
        await self._post("/torrents/removeTrackers", {"hash": infohash, "urls": "|".join(urls)})

    async def add_tags(self, infohash: str, tags: list[str]) -> None:
        if tags:
            await self._post("/torrents/addTags", {"hashes": infohash, "tags": ",".join(tags)})

    async def remove_tags(self, infohash: str, tags: list[str]) -> None:
        if tags:
            await self._post("/torrents/removeTags", {"hashes": infohash, "tags": ",".join(tags)})

    async def add_torrent_file(
        self,
        data: bytes,
        *,
        category: str = "",
        tags: list[str] | None = None,
        save_path: str = "",
        skip_checking: bool = False,
        paused: bool = False,
        use_auto_tmm: bool = False,
        unlimited_share: bool = False,
        content_layout: str = "",
    ) -> None:
        # An explicit path is a decision the caller already made; automatic
        # management would silently move the torrent somewhere else, and
        # qBittorrent ignores `savepath` outright when autoTMM is on.
        auto_tmm = use_auto_tmm and not save_path

        await self._resolve_verbs()
        # v5 accepts "stopped", v4 accepts "paused"; sending both is harmless.
        form: dict[str, str] = {
            "skip_checking": "true" if skip_checking else "false",
            "paused": "true" if paused else "false",
            "stopped": "true" if paused else "false",
            "autoTMM": "true" if auto_tmm else "false",
        }
        if category:
            form["category"] = category
        if tags:
            form["tags"] = ",".join(tags)
        if save_path:
            form["savepath"] = save_path
        if content_layout:
            # "Original" keeps the files where the old torrent had them, which
            # is what lets a re-add find its data again.
            form["contentLayout"] = content_layout
        if unlimited_share:
            # R-04: set at add time, so protection from a share-limit purge does
            # not depend on a second call that 5.3+ may reject. Older versions
            # ignore the names they do not know.
            form["ratioLimit"] = "-1"
            form["seedingTimeLimit"] = "-1"
            form["inactiveSeedingTimeLimit"] = "-1"
        files = {"torrents": ("stallarr.torrent", data, "application/x-bittorrent")}
        resp = await self._request("POST", "/torrents/add", data=form, files=files)
        self._check_add_answer(resp)

    @staticmethod
    def _check_add_answer(resp: httpx.Response) -> None:
        """Up to 5.1 a rejected add is HTTP 200 with the body "Fails."; from
        5.2 it is a JSON count (and 409 when nothing was added)."""
        body = resp.text.strip()
        if body == "Fails.":
            raise ClientError("qBittorrent refused the torrent (answered Fails.)")
        try:
            counts = resp.json()
        except ValueError:
            return
        added = int(counts.get("success_count", 0)) + int(counts.get("pending_count", 0)) if (
            isinstance(counts, dict) and "success_count" in counts
        ) else None
        if added == 0:
            raise ClientError("qBittorrent added no torrent (success_count 0)")

    async def delete(self, infohash: str, delete_files: bool = False) -> None:
        await self._post(
            "/torrents/delete",
            {"hashes": infohash, "deleteFiles": "true" if delete_files else "false"},
        )

    async def free_space(self) -> int | None:
        resp = await self._get("/sync/maindata", params={"rid": "0"})
        try:
            value = resp.json().get("server_state", {}).get("free_space_on_disk")
        except ValueError:
            return None
        return int(value) if isinstance(value, (int, float)) else None

    async def connection_status(self) -> str | None:
        resp = await self._get("/transfer/info")
        try:
            value = resp.json().get("connection_status")
        except ValueError:
            return None
        return str(value) if value else None

    async def export_torrent(self, infohash: str) -> bytes:
        resp = await self._get("/torrents/export", params={"hash": infohash})
        data = resp.content
        # A bencoded dict starts with 'd'. qBittorrent answers 200 with an HTML
        # error page on some failures, and silently writing that to the
        # graveyard would leave a file that looks like a backup and is not one.
        if not data.startswith(b"d"):
            raise ClientError(f"export for {infohash[:8]} was not a .torrent file")
        return data


def _num(value: Any, default: float) -> float:
    """A number from the client, or the default when it is absent or not one."""
    try:
        return float(value) if value is not None else default
    except (TypeError, ValueError):
        return default
