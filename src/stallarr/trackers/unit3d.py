"""Shared base for UNIT3D-powered trackers.

UNIT3D is the most common private-tracker codebase, so most new sites need
nothing but a subclass with an id, a URL and announce hostnames. See
darkpeers.py for the canonical example.

API shape (stock UNIT3D, 6.5.0 to 9.2.0):
    Authorization: Bearer <api_token>
    GET /api/torrents/<id>                     -> one torrent (404 when gone)
    GET /api/torrents/filter?name=<text>       -> JSON:API style list
    attributes include: name, seeders, leechers, download_link, times_completed,
                        size, ... There is NO info_hash filter and the records
                        carry no info_hash: an unknown query parameter is
                        ignored and the default listing comes back.

Looking a torrent up therefore goes through the site's own id. UNIT3D writes
`<site>/torrents/<id>` into the comment of every .torrent it serves, and
qBittorrent reports that comment. Only an explicit 404 for that id means the
torrent is gone; anything else that cannot be matched is "could not determine".
Never treat an empty search as deletion: a lookup answer is what a delete rests
on.

Sites drift. Every URL is overridable through the tracker's `options` block, so
a mismatch is a config change rather than a code change:

    "options": {
      "announce_template": "https://tracker.example.org/announce/{passkey}",
      "filter_path": "/api/torrents/filter",
      "show_path": "/api/torrents/{id}",
      "download_template": "{base}/torrent/download/{id}.{rsskey}"
    }

Two different keys, two different jobs: the *passkey* goes in announce URLs, the
*rsskey* in download links. They are separate fields.
"""

from __future__ import annotations

import logging
import re
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse

from ..models import (
    Torrent,
    TrackerFreeleechEntry,
    TrackerHealth,
    TrackerListing,
    TrackerTorrentInfo,
    UserStats,
)
from ..utils import looks_like_torrent, normalise_release
from .base import Capability, TrackerError, TrackerPlugin

log = logging.getLogger(__name__)


class Unit3dPlugin(TrackerPlugin):
    """Base class for UNIT3D sites. Subclasses normally only set class attrs."""

    @property
    def capabilities(self) -> frozenset[Capability]:  # type: ignore[override]
        base = {
            Capability.ANNOUNCE_URL,
            Capability.TORRENT_FILE,
            Capability.TORRENT_INFO,
            Capability.USER_STATS,
            Capability.BROWSE,
        }
        # By-id downloads need a URL we can build without a lookup, which
        # takes either the rsskey or an explicit template.
        if self._rsskey or self.option("download_template"):
            base.add(Capability.TORRENT_FILE_BY_ID)
        # Opt-in only: the "my uploads" filter param and the freeleech field
        # name both vary across UNIT3D forks and are unverified here. See
        # freeleech_status() for what options.freeleech_enabled requires.
        if self.option("freeleech_enabled", False):
            base.add(Capability.FREELEECH_STATUS)
        return frozenset(base)

    #: UNIT3D allows 30 API requests a minute per user, shared with Prowlarr and
    #: the arr apps on the same account, so one every 2 s used the whole budget.
    #: Override per tracker with `options.rate_limit_seconds`.
    rate_limit_seconds = 6.0
    # AnnounceController::checkMinInterval refuses an announce inside 30 minutes.
    min_reannounce_seconds = 1800.0

    #: UNIT3D's account endpoint. Stock across deployments; override per site
    #: with `"options": {"user_stats_path": "..."}` if one has moved it.
    user_stats_path: str = "/api/user"

    #: Announce endpoint. `{passkey}` is substituted; override per site if the
    #: announce host differs from the web host.
    announce_template: str = "{base}/announce/{passkey}"

    def default_headers(self) -> dict[str, str]:
        headers = super().default_headers()
        headers["Accept"] = "application/json"
        if self.cfg.api_key:
            headers["Authorization"] = f"Bearer {self.cfg.api_key}"
        return headers

    # --- helpers --------------------------------------------------------------

    @property
    def _passkey(self) -> str:
        """The announce key. Announce URLs only."""
        return self.cfg.passkey or ""

    @property
    def _rsskey(self) -> str:
        """The RSS key. Download links only. `options.rsskey` is still read."""
        return self.cfg.rsskey or self.option("rsskey", "") or ""

    def _json(self, resp) -> Any:
        try:
            return resp.json()
        except ValueError as exc:
            raise TrackerError(f"{self.id}: expected JSON, got {resp.text[:120]!r}") from exc

    @staticmethod
    def _attributes(payload: Any) -> list[dict]:
        """Flatten JSON:API-ish payloads into a list of attribute dicts."""
        if not isinstance(payload, dict):
            return []
        data = payload.get("data")
        if isinstance(data, dict):
            data = [data]
        if not isinstance(data, list):
            return []

        out = []
        for item in data:
            if not isinstance(item, dict):
                continue
            attrs = item.get("attributes")
            record = dict(attrs) if isinstance(attrs, dict) else dict(item)
            record.setdefault("id", item.get("id"))
            out.append(record)
        return out

    # --- plugin API -----------------------------------------------------------

    async def health(self) -> TrackerHealth:
        if not self.cfg.api_key:
            return TrackerHealth(ok=False, detail="no API token configured")
        try:
            resp = await self.get(
                self.option("filter_path", "/api/torrents/filter"), params={"perPage": 1}
            )
        except TrackerError as exc:
            return TrackerHealth(ok=False, detail=str(exc))
        if resp.status_code in (401, 403):
            return TrackerHealth(ok=False, detail="API token rejected")
        if resp.status_code >= 400:
            return TrackerHealth(ok=False, detail=f"HTTP {resp.status_code}")
        return TrackerHealth(ok=True, detail="API reachable")

    async def announce_url(self, infohash: str, current: str | None = None) -> str | None:
        passkey = self._passkey
        if not passkey:
            return None
        # A URL already in the stock /announce/<key> shape keeps its scheme and
        # host (sites announce from a different domain than they serve the web
        # UI from, and that domain is the known-good one); only the key moves.
        if current:
            match = re.match(r"^(https?://[^/?#]+(?:/[^?#]*)?/announce/)([^/?#]+)(.*)$", current)
            if match:
                rebuilt = f"{match.group(1)}{passkey}{match.group(3)}"
                return None if rebuilt == current else rebuilt
        template = self.option("announce_template", self.announce_template)
        rebuilt = template.format(base=self.base_url, passkey=passkey, infohash=infohash)
        return None if rebuilt == current else rebuilt

    async def torrent_info(
        self, infohash: str, *, torrent: Torrent | None = None
    ) -> TrackerTorrentInfo | None:
        """Look one torrent up by the site's own id. See the module docstring.

        Returns `exists=False` only for an explicit HTTP 404 on the torrent's
        own id. A size or name mismatch, an unreadable comment or an empty
        search is `exists=None`.
        """
        if not self.cfg.api_key:
            return None

        torrent_id = self._id_from_comment(torrent.comment) if torrent else None
        if torrent_id:
            return await self._lookup_by_id(infohash, torrent_id, torrent)
        return await self._lookup_by_name(infohash, torrent)

    def _id_from_comment(self, comment: str) -> str | None:
        """The id in `<site>/torrents/<id>`, when the host is this tracker's."""
        match = re.search(r"https?://[^\s/]+/torrents/(\d+)", comment or "")
        if not match:
            return None
        host = urlparse(match.group(0)).hostname or ""
        return match.group(1) if self.matches_host(host) or host == urlparse(self.base_url).hostname else None

    async def _lookup_by_id(
        self, infohash: str, torrent_id: str, torrent: Torrent | None
    ) -> TrackerTorrentInfo:
        path = self.option("show_path", "/api/torrents/{id}").format(id=torrent_id)
        resp = await self.get(path)
        if resp.status_code in (401, 403):
            raise TrackerError(f"{self.id}: API token rejected (HTTP {resp.status_code})")
        if resp.status_code == 404:
            # The one and only "gone" answer: the site was asked about its own
            # id and said no such torrent.
            return TrackerTorrentInfo(infohash=infohash, torrent_id=torrent_id, exists=False)
        if resp.status_code >= 400:
            raise TrackerError(f"{self.id}: torrent lookup returned HTTP {resp.status_code}")

        records = self._attributes(self._json(resp))
        if not records:
            return TrackerTorrentInfo(infohash=infohash, torrent_id=torrent_id, exists=None)
        record = records[0]
        if torrent is not None and not _same_torrent(record, torrent):
            log.warning(
                "%s: torrent %s does not match the local torrent %r (size or name differs); "
                "treating the lookup as inconclusive",
                self.id,
                torrent_id,
                torrent.name,
            )
            return TrackerTorrentInfo(infohash=infohash, torrent_id=torrent_id, exists=None)
        return self._info_from(infohash, torrent_id, record)

    async def _lookup_by_name(
        self, infohash: str, torrent: Torrent | None
    ) -> TrackerTorrentInfo | None:
        if torrent is None or not torrent.name:
            return None
        path = self.option("filter_path", "/api/torrents/filter")
        resp = await self.get(path, params={"name": torrent.name, "perPage": 25})
        if resp.status_code in (401, 403):
            raise TrackerError(f"{self.id}: API token rejected (HTTP {resp.status_code})")
        if resp.status_code >= 400:
            # A 404 here is the filter *path* missing, not the torrent.
            raise TrackerError(f"{self.id}: torrent search returned HTTP {resp.status_code}")
        for record in self._attributes(self._json(resp)):
            if _same_torrent(record, torrent):
                rid = record.get("id")
                return self._info_from(infohash, str(rid) if rid is not None else None, record)
        # Not found by name is not "gone": names drift and the search is fuzzy.
        return TrackerTorrentInfo(infohash=infohash, exists=None)

    @staticmethod
    def _info_from(infohash: str, torrent_id: str | None, record: dict) -> TrackerTorrentInfo:
        return TrackerTorrentInfo(
            infohash=infohash,
            torrent_id=torrent_id,
            name=record.get("name"),
            seeders=_as_int(record.get("seeders")),
            leechers=_as_int(record.get("leechers")),
            exists=True,
            raw=record,
        )

    async def fetch_torrent_file(
        self, infohash: str, *, torrent: Torrent | None = None
    ) -> bytes | None:
        info = await self.torrent_info(infohash, torrent=torrent)
        if info is None or not info.exists:
            return None

        url = self._download_url(info)
        if not url:
            return None
        return await self.download(url)

    async def fetch_torrent_file_by_id(self, torrent_id: str) -> bytes | None:
        url = self._download_url(TrackerTorrentInfo(infohash="", torrent_id=torrent_id))
        if not url:
            return None
        return await self.download(url)

    async def download(self, url: str) -> bytes:
        """Fetch a .torrent from a URL the site handed out (`download_link`)."""
        resp = await self.get(url)
        if resp.status_code >= 400:
            raise TrackerError(f"{self.id}: download returned HTTP {resp.status_code}")
        if not looks_like_torrent(resp.content):
            raise TrackerError(f"{self.id}: download did not return a .torrent file")
        return resp.content

    #: Browse query for the ratio builder: live torrents, most-wanted first.
    #: One page only. Merge site- or taste-specific filters in through
    #: `options.browse_params` (e.g. `{"free": 100}` for freeleech-only, or
    #: `{"categories[]": 1}`): UNIT3D filters server-side, which is far
    #: cheaper than paging the whole catalogue.
    browse_defaults: dict[str, Any] = {  # noqa: RUF012 - read-only class default
        "perPage": 100,
        "sortField": "leechers",
        "sortDirection": "desc",
        "alive": 1,
    }

    async def browse(self, freeleech_only: bool = False) -> list[TrackerListing]:
        if not self.cfg.api_key:
            return []
        params = dict(self.browse_defaults)
        if freeleech_only:
            # Filter on the server: otherwise the 100 most-leeched torrents at
            # any price are fetched and the free ones may be none (R-06).
            params["free[]"] = 100
        extra = self.option("browse_params", {})
        if isinstance(extra, dict):
            params.update(extra)

        path = self.option("filter_path", "/api/torrents/filter")
        resp = await self.get(path, params=params)
        if resp.status_code in (401, 403):
            raise TrackerError(f"{self.id}: API token rejected (HTTP {resp.status_code})")
        if resp.status_code >= 400:
            raise TrackerError(f"{self.id}: browse returned HTTP {resp.status_code}")

        out = []
        for record in self._attributes(self._json(resp)):
            torrent_id = record.get("id")
            name = record.get("name")
            if torrent_id is None or not name:
                continue
            link = record.get("download_link")
            out.append(
                TrackerListing(
                    tracker=self.id,
                    torrent_id=str(torrent_id),
                    name=str(name),
                    size=_as_bytes(record.get("size")),
                    seeders=_as_int(record.get("seeders")),
                    leechers=_as_int(record.get("leechers")),
                    times_completed=_as_int(record.get("times_completed")),
                    created_at=_as_timestamp(record.get("created_at")),
                    free_pct=_as_pct(_first(record, "freeleech", "free")),
                    double_upload=_as_bool(_first(record, "double_upload", "doubleup")),
                    featured=_as_bool(record.get("featured")),
                    highspeed=_as_bool(record.get("highspeed")),
                    infohash=_as_infohash(record.get("info_hash")),
                    category=_as_label(record.get("category")),
                    download_url=link if isinstance(link, str) and link else None,
                    raw=record,
                )
            )
        return out

    def _download_url(self, info: TrackerTorrentInfo) -> str | None:
        template = self.option("download_template")
        if template and info.torrent_id:
            return template.format(
                base=self.base_url, id=info.torrent_id, passkey=self._passkey, rsskey=self._rsskey
            )

        link = info.raw.get("download_link")
        if isinstance(link, str) and link:
            return link

        if info.torrent_id and self._rsskey:
            return f"{self.base_url}/torrent/download/{info.torrent_id}.{self._rsskey}"
        return None

    async def user_stats(self) -> UserStats | None:
        """Account totals, including the tracker's own hit-and-run count.

        Note UNIT3D returns these pre-formatted for humans ("772.27 GiB",
        "216.3"), not as numbers — hence `_as_bytes` rather than `int()`.
        """
        path = self.option("user_stats_path", self.user_stats_path)
        if not path or not self.cfg.api_key:
            return None
        resp = await self.get(path)
        if resp.status_code >= 400:
            return None
        payload = self._json(resp)
        record = payload.get("data", payload) if isinstance(payload, dict) else {}
        if isinstance(record, dict) and isinstance(record.get("attributes"), dict):
            record = record["attributes"]
        if not isinstance(record, dict):
            return None
        return UserStats(
            uploaded=_as_bytes(record.get("uploaded")),
            downloaded=_as_bytes(record.get("downloaded")),
            ratio=_as_float(record.get("ratio")),
            bonus=_as_float(_first(record, "seedbonus", "bonus")),
            # Spelling varies across UNIT3D versions.
            hit_and_runs=_as_int(_first(record, "hit_and_runs", "hitandruns")),
            seeding=_as_int(record.get("seeding")),
            raw=record,
        )

    async def freeleech_status(self) -> list[TrackerFreeleechEntry]:
        """Our own torrents, with freeleech status where the site reports it.

        Opt-in via `options.freeleech_enabled` — off by default. Two things
        here are unverified against a live UNIT3D instance and vary across
        forks: the "my uploads" filter param (default `uploader`, override
        with `options.freeleech_uploader_param`) and the freeleech attribute's
        field name (default `free`, override with `options.freeleech_field`).
        Check both against the tracker's own UI before trusting this — a wrong
        field name reads as "nothing is freeleech" rather than erroring, since
        `_as_bool` treats an absent/unknown field as `None`, not `False`.
        """
        if not self.option("freeleech_enabled", False):
            return []
        username = self.option("freeleech_username", "")
        if not username or not self.cfg.api_key:
            return []

        path = self.option("filter_path", "/api/torrents/filter")
        param = self.option("freeleech_uploader_param", "uploader")
        resp = await self.get(path, params={param: username, "perPage": 100})
        if resp.status_code >= 400:
            raise TrackerError(f"{self.id}: freeleech lookup returned HTTP {resp.status_code}")

        field = self.option("freeleech_field", "free")
        out = []
        for record in self._attributes(self._json(resp)):
            name = record.get("name")
            if not name:
                continue
            out.append(
                TrackerFreeleechEntry(
                    name=name,
                    torrent_id=str(record.get("id")) if record.get("id") is not None else None,
                    freeleech=_as_bool(record.get(field)),
                    raw=record,
                )
            )
        return out


def _first(record: dict, *keys: str) -> Any:
    """First key that is actually present, spelling variants in preference order.

    Not `a or b`: zero hit-and-runs is the good case, and treating it as missing
    would report a clean account as "unknown".
    """
    for key in keys:
        if record.get(key) is not None:
            return record[key]
    return None


def _as_bool(value: Any) -> bool | None:
    """`None` when the field is missing/unrecognised, never a guessed default.

    A `freeleech_field` override that names the wrong field on some fork
    should read as "unknown" for every torrent, not silently as "not
    freeleech" — the latter looks configured and correct while being wrong.
    """
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        low = value.strip().lower()
        if low in ("true", "yes", "1"):
            return True
        if low in ("false", "no", "0", ""):
            return False
    return None


def _as_pct(value: Any) -> int | None:
    """Freeleech as a 0-100 discount.

    UNIT3D's API resource renders it as a string like "100%", its database as
    an int, and some forks as a bool. Unknown stays None: reading a missing
    field as 0 would price a freeleech torrent at full ratio cost.
    """
    if isinstance(value, bool):
        return 100 if value else 0
    if isinstance(value, (int, float)):
        return max(0, min(int(value), 100))
    if isinstance(value, str):
        number = _as_float(value.strip().rstrip("%"))
        if number is not None:
            return max(0, min(int(number), 100))
        flag = _as_bool(value)
        if flag is not None:
            return 100 if flag else 0
    return None


def _as_timestamp(value: Any) -> int | None:
    """Unix seconds from an ISO-8601 string or a number. None if unparseable."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return int(value)
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return int(parsed.timestamp())


def _as_infohash(value: Any) -> str | None:
    if isinstance(value, str) and len(value.strip()) == 40:
        return value.strip().lower()
    return None


def _as_label(value: Any) -> str | None:
    """Category/type fields arrive as a string or as {"name": ...}."""
    if isinstance(value, str):
        return value or None
    if isinstance(value, dict):
        name = value.get("name")
        return str(name) if name else None
    return None


def _same_torrent(record: dict, torrent: Torrent) -> bool:
    """A site record is ours only if the size and the normalised name agree."""
    size = _as_bytes(record.get("size"))
    if not size or not torrent.size or size != torrent.size:
        return False
    return normalise_release(str(record.get("name") or "")) == normalise_release(torrent.name)


def _as_int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _as_float(value: Any) -> float | None:
    try:
        return float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


_UNITS = {
    "b": 1,
    "kb": 1000,
    "kib": 1024,
    "mb": 1000**2,
    "mib": 1024**2,
    "gb": 1000**3,
    "gib": 1024**3,
    "tb": 1000**4,
    "tib": 1024**4,
    "pb": 1000**5,
    "pib": 1024**5,
}


def _as_bytes(value: Any) -> int | None:
    """Parse a size that may be raw bytes or a formatted string like '772.27 GiB'."""
    if isinstance(value, (int, float)):
        return int(value)
    if not isinstance(value, str):
        return None

    text = value.replace(",", "").strip().lower()
    if not text:
        return None

    number, _, unit = text.partition(" ")
    if not unit:
        # No unit at all means it really was a byte count.
        return _as_int(number)

    scale = _UNITS.get(unit.strip())
    amount = _as_float(number)
    if scale is None or amount is None:
        return None
    return int(amount * scale)
