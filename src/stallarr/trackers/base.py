"""Tracker plugin contract.

A plugin's whole job is to answer questions the torrent client cannot:

  * "is this torrent still registered on the site?"
  * "what is my current announce URL?"      (passkey rotation, domain moves)
  * "give me a fresh .torrent for this hash"
  * "am I about to eat a hit-and-run?"
  * "what are my account stats?"

Every method is optional. Declare what you actually implement in
``capabilities`` and the recovery engine will skip the steps you can't support
instead of failing. See ADDING_A_TRACKER.md for the full walkthrough.
"""

from __future__ import annotations

import asyncio
import logging
import time
from enum import StrEnum
from typing import Any

import httpx

from .. import __version__
from ..config import TrackerConfig
from ..models import (
    SeedingRequirement,
    Torrent,
    TrackerFreeleechEntry,
    TrackerHealth,
    TrackerListing,
    TrackerTorrentInfo,
    UserStats,
)
from ..utils import normalise_host, redact_secrets

log = logging.getLogger(__name__)


class TrackerError(RuntimeError):
    pass


class Capability(StrEnum):
    #: build a working announce URL from the configured passkey
    ANNOUNCE_URL = "announce_url"
    #: fetch the .torrent file for a given infohash
    TORRENT_FILE = "torrent_file"
    #: fetch the .torrent file for one of the *site's* torrent ids. Separate
    #: from TORRENT_FILE because the caller is different: this one serves
    #: torrents the client does not hold, so there is no infohash to look up —
    #: only the id the tracker itself put in its seeding-requirement row.
    TORRENT_FILE_BY_ID = "torrent_file_by_id"
    #: look a torrent up on the site (seeders, existence, seed-time)
    TORRENT_INFO = "torrent_info"
    #: report account-level stats
    USER_STATS = "user_stats"
    #: report hit-and-run exposure for a torrent
    HNR = "hnr"
    #: list the torrents the site says we still owe seeding on
    SEEDING_REQUIREMENTS = "seeding_requirements"
    #: list our own torrents with their freeleech status
    FREELEECH_STATUS = "freeleech_status"
    #: list the site's torrents with swarm stats, for the ratio builder. One
    #: request per tracker per discovery run, on its own slow schedule; never
    #: called from the health scan.
    BROWSE = "browse"


#: Tracker messages that mean "this torrent is gone, stop retrying".
UNREGISTERED_MARKERS = (
    "unregistered torrent",
    "torrent not registered",
    "torrent not found",
    "not registered with this tracker",
    "unknown torrent",
    "info hash not found",
    "invalid infohash",
    "torrent has been deleted",
    "torrent is deleted",
    "trumped",
    "nuked",
    "dupe",
)

#: Tracker messages that mean "your credentials are wrong", not "the site is down".
#: The announce answered, and the answer is "not now" rather than "broken".
#: Stock UNIT3D wording (app/Exceptions/TrackerException.php, codes 162).
RATE_LIMITED_MARKERS = ("min interval", "respect the min", "slow down")

#: The account or the client is refused. Nothing done to one torrent changes it.
#: UNIT3D codes 127, 128, 126, 125, 141, 142, 163, 164, 170, 138, 160, 161.
ACCOUNT_MARKERS = (
    "your account is not enabled",
    "downloading privileges have been disabled",
    "account is disabled",
    "ratio is too low",
    "slot limit is reached",
    "rate limit. you can only seed/leech",
    "cannot seed the same torrent from more than",
    "already downloading the same torrent",
)
CLIENT_BANNED_MARKERS = (
    "is not acceptable",
    "banned due to",
    "your client is too old",
)

#: UNIT3D code 151: a pending or rejected torrent the account may not announce.
MODERATION_MARKERS = ("do not have permission to access a",)

AUTH_MARKERS = (
    "passkey",
    "invalid passkey",
    "unauthorized",
    "unauthorised",
    "not authorized",
    "authentication failed",
    "invalid user",
    "user not found",
    "account disabled",
    "invalid announce key",
    "missing passkey",
)


def classify_common(low: str) -> str | None:
    """Classify an already lower-cased announce message against the shared lists.

    Order matters: a softer "not now" or "not you" reading has to win over the
    generic auth markers, because "passkey" appears in plenty of messages that a
    URL rewrite cannot fix.
    """
    if any(marker in low for marker in RATE_LIMITED_MARKERS):
        return "rate_limited"
    if any(marker in low for marker in MODERATION_MARKERS):
        return "moderation"
    if any(marker in low for marker in CLIENT_BANNED_MARKERS):
        return "client_banned"
    if any(marker in low for marker in ACCOUNT_MARKERS):
        return "account"
    if any(marker in low for marker in AUTH_MARKERS):
        return "auth"
    return None


class TrackerPlugin:
    """Base class. Subclass, set the class attributes, override what you can do."""

    #: Stable identifier used as the config key. Lowercase, no spaces.
    id: str = ""
    #: Human-readable name for the UI.
    name: str = ""
    #: Default site base URL, used when config leaves `url` blank.
    default_url: str = ""
    #: Announce hostnames that identify this tracker. Matched as suffixes, so
    #: "iptorrents.com" also matches "sg.iptorrents.com".
    hosts: tuple[str, ...] = ()
    #: What this plugin can actually do.
    capabilities: frozenset[Capability] = frozenset()
    #: Minimum seconds between HTTP requests — private trackers ban hammering.
    rate_limit_seconds: float = 2.0
    #: Shortest gap the site accepts between two announces of one torrent, and
    #: how often the client announces on its own. A forced announce inside the
    #: gap is refused and shows as a failing tracker that stallarr caused.
    #: 0 disables the check.
    min_reannounce_seconds: float = 0.0
    announce_interval_seconds: float = 1800.0
    #: Which credential fields this plugin actually reads. The settings form is
    #: built from this, so a UNIT3D site stops showing cookie boxes it will
    #: never look at — and a new plugin gets the right form with no frontend
    #: change, which is the whole point of the one-file rule.
    credential_fields: tuple[str, ...] = ("api_key", "passkey", "rsskey")

    def __init__(self, cfg: TrackerConfig) -> None:
        self.cfg = cfg
        self.base_url = (cfg.url or self.default_url).rstrip("/")
        self._client: httpx.AsyncClient | None = None
        self._throttle = asyncio.Lock()
        self._last_request = 0.0
        #: Monotonic time before which no request is sent (set by HTTP 429).
        self._paused_until = 0.0
        #: How many 429s this plugin has taken since start.
        self.rate_limited = 0

    # --- identity -------------------------------------------------------------

    @property
    def all_hosts(self) -> tuple[str, ...]:
        extra = tuple(normalise_host(h) for h in self.cfg.extra_hosts if h.strip())
        return self.hosts + extra

    def matches_host(self, host: str) -> bool:
        host = normalise_host(host)
        if not host:
            return False
        return any(host == known or host.endswith("." + known) for known in self.all_hosts)

    def can(self, capability: Capability) -> bool:
        return capability in self.capabilities

    def option(self, key: str, default: Any = None) -> Any:
        return self.cfg.options.get(key, default)

    # --- HTTP ----------------------------------------------------------------

    def default_headers(self) -> dict[str, str]:
        # Some sites tie a session to the browser's User-Agent (IPTorrents does),
        # so it is overridable per tracker. The default names the version once,
        # from the package, rather than repeating a literal.
        headers = {
            "User-Agent": self.option("user_agent")
            or f"stallarr/{__version__} (+torrent health monitor)",
            "Accept": "application/json, text/html;q=0.8",
        }
        if self.cookie_header:
            headers["Cookie"] = self.cookie_header
        return headers

    @property
    def cookie_header(self) -> str:
        """The Cookie header, from either the raw paste or the split fields.

        A raw header wins: it is the "copy the whole line out of devtools" path
        and may carry session cookies beyond uid/pass. Otherwise both halves are
        required — `uid` alone is not a session, and sending it would look
        configured while failing every request.

        The `uid=` / `pass=` prefixes are stripped if present, because a value
        copied out of a cookie table is as likely to arrive with them as without.
        """
        raw = self.cfg.cookie.strip().strip(";")
        if raw:
            return raw
        uid = self.cfg.cookie_uid.strip().strip(";").removeprefix("uid=")
        secret = self.cfg.cookie_pass.strip().strip(";").removeprefix("pass=")
        if uid and secret:
            return f"uid={uid}; pass={secret}"
        return ""

    @property
    def http(self) -> httpx.AsyncClient:
        if self._client is None:
            headers = self.default_headers()
            # httpx drops a Cookie *header* on every redirect, same origin
            # included, so the follow-up arrives logged out. A cookie jar scoped
            # to the site's host survives the redirect (I-02).
            cookie = headers.pop("Cookie", "")
            self._client = httpx.AsyncClient(
                base_url=self.base_url,
                timeout=httpx.Timeout(30.0, connect=15.0),
                follow_redirects=True,
                headers=headers,
            )
            host = httpx.URL(self.base_url).host if self.base_url else ""
            for pair in cookie.split(";"):
                name, sep, value = pair.strip().partition("=")
                if sep and name and host:
                    self._client.cookies.set(name, value, domain=host)
        return self._client

    async def request(self, method: str, url: str, **kwargs) -> httpx.Response:
        """Rate-limited request. Always use this instead of self.http directly."""
        wait = self._paused_until - time.monotonic()
        if wait > 0:
            raise TrackerError(f"{self.id}: rate limited, paused for another {wait:.0f}s")
        spacing = float(self.option("rate_limit_seconds", self.rate_limit_seconds))
        async with self._throttle:
            gap = time.monotonic() - self._last_request
            if gap < spacing:
                await asyncio.sleep(spacing - gap)
            self._last_request = time.monotonic()
        try:
            resp = await self.http.request(method, url, **kwargs)
            if resp.status_code == 429:
                self.rate_limited += 1
                try:
                    pause = float(resp.headers.get("retry-after", ""))
                except ValueError:
                    pause = 60.0
                self._paused_until = time.monotonic() + max(pause, 1.0)
                raise TrackerError(f"{self.id}: HTTP 429, paused for {pause:.0f}s")
            return resp
        except TrackerError:
            raise
        except httpx.HTTPError as exc:
            # `url` is not always a bare path: fetch_torrent_file passes the
            # site's own download link, which on UNIT3D embeds the rsskey. This
            # message reaches ActionResult -> history -> notifications, so it
            # has to be clean before the exception is even raised.
            detail = redact_secrets(f"{method} {url} failed: {exc}")
            raise TrackerError(f"{self.id}: {detail}") from exc

    async def get(self, url: str, **kwargs) -> httpx.Response:
        return await self.request("GET", url, **kwargs)

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    # --- overridable behaviour -----------------------------------------------

    def classify_message(self, message: str) -> str | None:
        """Map a tracker's announce error to 'unregistered' / 'auth' / None.

        Override when a site uses wording the shared marker lists don't cover.
        """
        low = (message or "").lower()
        if not low:
            return None
        if any(marker in low for marker in UNREGISTERED_MARKERS):
            return "unregistered"
        return classify_common(low)

    async def health(self) -> TrackerHealth:
        """Cheap reachability check shown on the dashboard."""
        if not self.base_url:
            return TrackerHealth(ok=False, detail="no site URL configured")
        started = time.monotonic()
        try:
            resp = await self.get("/")
        except TrackerError as exc:
            return TrackerHealth(ok=False, detail=str(exc))
        latency = int((time.monotonic() - started) * 1000)
        # A site that bounces to its login page answers 200 there, so a status
        # under 400 alone proves nothing: the final URL has to stay on the
        # path we asked for.
        if resp.status_code < 400 and resp.url.path.rstrip("/") != "":
            return TrackerHealth(
                ok=False,
                detail=f"redirected to {resp.url.path} (login or maintenance page?)",
                latency_ms=latency,
            )
        ok = resp.status_code < 400
        return TrackerHealth(ok=ok, detail=f"HTTP {resp.status_code}", latency_ms=latency)

    async def announce_url(self, infohash: str, current: str | None = None) -> str | None:
        """The announce URL this torrent *should* be using, or None if unsupported.

        `current` is the URL the client has now, when there is one. Prefer
        rewriting it over building a URL from scratch: sites rotate announce
        domains, and the domain already on the torrent is the known-good one.
        Return None when nothing needs to change.
        """
        return None

    async def torrent_info(
        self, infohash: str, *, torrent: Torrent | None = None
    ) -> TrackerTorrentInfo | None:
        """What the site knows about this torrent, or None if unknown/unsupported.

        `exists=False` means the site *said* the torrent is gone. A timeout, an
        unexpected page or an empty search is "could not determine": return
        `exists=None` (or raise TrackerError), never False. Deleting a user's
        torrent rests on this answer.
        """
        return None

    async def fetch_torrent_file(
        self, infohash: str, *, torrent: Torrent | None = None
    ) -> bytes | None:
        """Raw .torrent bytes for re-adding a broken torrent."""
        return None

    async def fetch_torrent_file_by_id(self, torrent_id: str) -> bytes | None:
        """Raw .torrent bytes for one of the site's own torrent ids.

        Used to re-acquire a torrent that is missing from the client entirely,
        where `fetch_torrent_file` cannot help: there is no local torrent, so
        there is no infohash to search for. A seeding-requirement row carries
        the site's id precisely so this is possible.
        """
        return None

    async def user_stats(self) -> UserStats | None:
        return None

    async def seeding_requirements(self) -> list[SeedingRequirement]:
        """Torrents the site says we still owe seeding on.

        One call per tracker per scan, not one per torrent — that is what makes
        this affordable where per-torrent enrichment is not. Return `[]` when
        the site has no such page; never raise for "nothing owed".
        """
        return []

    async def freeleech_status(self) -> list[TrackerFreeleechEntry]:
        """Our own torrents on this site, with freeleech status where known.

        One call per tracker per scan, same budget as `seeding_requirements`.
        Return `[]` when the site has no such listing or nothing to report;
        never raise for "nothing here".
        """
        return []

    async def browse(self, freeleech_only: bool = False) -> list[TrackerListing]:
        """A page of the site's torrents with swarm stats, best candidates first.

        One request per call. The ratio builder calls it at most once per
        tracker per discovery run, so the plugin's rate limit is never the
        only thing standing between it and a ban. Return `[]` when the site
        has no usable listing.
        """
        return []

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<{type(self).__name__} id={self.id!r} base={self.base_url!r}>"
