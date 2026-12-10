"""Configuration: JSON file in DATA_DIR, overridable by STALLARR_* env vars.

The WebUI writes this file; env vars win at load time so a compose file can pin
secrets. Unknown keys are preserved on save so a newer schema never eats config.

That precedence has a sharp edge worth knowing about: a field pinned by an env
var *cannot* be changed from the WebUI — the save succeeds, and then the next
load quietly puts the env value back. :func:`env_pinned_paths` exists so the UI
can show those fields as read-only instead of pretending the edit took.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import secrets
import shutil
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from pydantic import BaseModel, Field, field_validator, model_validator

from .models import DEFAULT_LADDER

DATA_DIR = Path(os.environ.get("DATA_DIR") or ("/config" if Path("/config").exists() else "./data"))
CONFIG_PATH = DATA_DIR / "config.json"

_lock = threading.Lock()


_LOG_LEVELS = ("CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG")

log = logging.getLogger(__name__)


class ConfigUnreadable(RuntimeError):
    """config.json exists but could not be read. Never answered with defaults."""


class ConfigReadOnly(RuntimeError):
    """config.json is malformed and was left alone; saving would overwrite it."""


#: Set when config.json parsed badly. While set, the process runs on defaults
#: with recovery off and refuses to write, so the user's file is never replaced.
LOAD_ERROR: str | None = None


class QbitConfig(BaseModel):
    url: str = "http://localhost:8080"
    username: str = ""
    password: str = ""
    verify_ssl: bool = True
    enabled: bool = True


class RuleConfig(BaseModel):
    """Thresholds that decide when a torrent counts as sick."""

    #: A downloading torrent with no progress for this long is stalled.
    stalled_download_minutes: int = Field(45, ge=1)
    #: A seeding torrent with zero peers and no upload for this long is stalled.
    stalled_upload_minutes: int = Field(240, ge=1)
    #: Grace period after a torrent is added before any rule can fire.
    new_torrent_grace_minutes: int = Field(15, ge=0)
    #: Torrents whose last announce is older than this are "not announcing".
    announce_timeout_minutes: int = Field(60, ge=1)
    #: Warn when seed time is within this fraction of the tracker's requirement.
    #: Only inspect these categories (empty = all).
    only_categories: list[str] = Field(default_factory=list)
    ignore_categories: list[str] = Field(default_factory=list)
    #: Torrents carrying any of these tags are skipped entirely.
    ignore_tags: list[str] = Field(default_factory=lambda: ["stallarr:ignore"])
    #: Skip torrents that are still queued by the client.
    ignore_queued: bool = True
    #: How often to re-ask the tracker about a torrent stallarr has given up on.
    #: Escalated torrents are otherwise never looked up again, so a site that
    #: deletes one later — the usual fate of a single episode once a season pack
    #: lands — would go unnoticed, and the torrent would sit in Open Issues under
    #: whatever it was last diagnosed with. 0 disables the re-check.
    recheck_escalated_days: int = Field(7, ge=0)
    #: Ceiling on those re-checks per scan. The age gate above is the real
    #: limiter; this one stops the first scan after a restart from looking up
    #: every escalated torrent at once.
    recheck_escalated_max_per_scan: int = Field(5, ge=0)
    #: A sick torrent is asked about at most once in this many minutes; in
    #: between, the stored answer stands. 0 asks on every scan.
    enrich_ttl_minutes: int = Field(60, ge=0, le=10080)
    #: Ceiling on tracker lookups per tracker per scan, the rest waiting for a
    #: later scan, least recently asked first. 0 means no ceiling.
    enrich_max_per_tracker_per_scan: int = Field(20, ge=0, le=1000)
    #: Treat any paused torrent as a fault. Off by default so stallarr does not
    #: fight you over torrents you paused on purpose; it always acts on pauses
    #: it caused itself.
    flag_user_paused: bool = False


class RecoveryConfig(BaseModel):
    enabled: bool = True
    dry_run: bool = False
    #: Which recovery steps are permitted at all. Removing one disables it
    #: everywhere. The order steps run in is decided per-ailment in
    #: models.AILMENT_ACTIONS, not here.
    ladder: list[str] = Field(default_factory=lambda: [str(step) for step in DEFAULT_LADDER])
    #: Which generation of the ladder this config was written against. A saved
    #: `ladder` is a permission list, so a step added to stallarr later is absent
    #: from it and would be silently disabled forever on every existing install.
    #: `load()` appends steps introduced since this version and bumps it — which
    #: only works because it can tell "did not exist yet" from "deliberately
    #: removed". Defaults to 1 so pre-versioning configs migrate too.
    ladder_version: int = 1
    #: Minimum minutes between two attempts of the same step on one torrent.
    cooldown_minutes: dict[str, int] = Field(
        default_factory=lambda: {
            "resume": 10,
            "reannounce": 30,
            "refresh_announce": 120,
            "recheck": 360,
            "toggle": 60,
            "replace_torrent": 720,
            "redownload": 720,
            "regrab": 60,
            "escalate": 1440,
        }
    )
    #: How many times a step may run before we escalate to the next rung.
    max_attempts_per_step: int = Field(3, ge=1)
    #: Seconds to wait between pause and resume in the TOGGLE step.
    toggle_pause_seconds: int = Field(10, ge=0)
    #: Tag applied to torrents stallarr has given up on.
    escalation_tag: str = "stallarr:needs-help"
    #: Tag applied while a torrent is under active repair.
    working_tag: str = "stallarr:repairing"
    #: Apply tags to torrents in the client.
    tagging_enabled: bool = True

    # --- re-acquiring torrents the client does not hold ------------------------
    # When a tracker says we owe seeding on something that is not in the client,
    # no repair step can help: there is nothing to resume, reannounce or
    # recheck. Re-adding it from the tracker is the only way to seed it, and
    # seeding it is the only way the debt clears.

    #: Fetch a fresh .torrent and add it back when a seeding requirement matches
    #: nothing locally. Off by default: it puts data on your disk that you had
    #: removed, and if the files are gone it costs the download again.
    redownload_missing: bool = False
    #: Ceiling per scan. A tracker layout change that broke name matching would
    #: make every requirement look unmatched; this is what stops that turning
    #: into a bulk download.
    redownload_max_per_scan: int = Field(3, ge=0)
    #: Category for re-added torrents. With `redownload_use_auto_tmm` on, this
    #: also decides where they land — set it to the category the originals used
    #: and qBittorrent will find the existing files instead of downloading again.
    redownload_category: str = ""
    #: Explicit save path. Overrides automatic management when set.
    redownload_save_path: str = ""
    #: Let qBittorrent place the torrent from its category. This is the setting
    #: that makes a re-add free when the data is still on disk.
    redownload_use_auto_tmm: bool = True
    #: Tag applied to re-added torrents, so they are obvious in the client.
    redownload_tag: str = "stallarr-redownloaded"

    #: Delete torrents the tracker has itself deleted. Off by default: it is the
    #: only irreversible thing stallarr does.
    delete_unregistered: bool = False
    #: Delete the data too, not just the torrent entry. Independent of the
    #: switch above so "stop seeding it" and "erase it" stay separate decisions.
    delete_unregistered_files: bool = False
    #: How long a torrent must have been *continuously* diagnosed unregistered
    #: before it can be deleted. This is the main defence against a tracker API
    #: having a bad minute: an empty search result reads exactly like "deleted",
    #: and without a soak period one bad answer would erase a library.
    delete_min_age_hours: int = Field(24, ge=1)
    #: Ceiling on deletions per scan, so a fault that survives the soak period
    #: still costs a handful of torrents rather than all of them.
    delete_max_per_scan: int = Field(5, ge=0)
    #: Refuse to delete anything for a tracker when more than this fraction of
    #: its torrents are unregistered. Deliberately loose, because of what the
    #: two cases actually look like: a tracker whose lookup is broken answers
    #: "not found" for *everything*, landing near 1.0, while a site that simply
    #: prunes hard — superseded singles, trumped rips — lands anywhere from 0.05
    #: to 0.3 and is telling the truth. A threshold set down in that second
    #: range never fires on the fault it exists for and constantly fires on
    #: healthy libraries, which is how a safety rail ends up switched off.
    delete_max_tracker_fraction: float = Field(0.50, ge=0, le=1)
    #: Keep each torrent's .torrent file before deleting it. The data is still
    #: gone, but re-adding is then a file away instead of a re-download from a
    #: tracker that may no longer have it — which matters precisely in the case
    #: none of the other guards cover: a tracker that was genuinely wrong.
    #: Failing to export *cancels* that torrent's deletion rather than
    #: proceeding without a record.
    delete_export_torrents: bool = True
    #: Where those files go. Relative paths resolve inside the data directory.
    delete_export_dir: str = "graveyard"
    #: Exported .torrent files embed the announce passkey, so keeping them
    #: forever keeps a credential on disk forever. 0 keeps them for good.
    delete_export_retention_days: int = Field(0, ge=0)

    # --- downloads that will never finish ---------------------------------------
    # A download nobody is seeding stays "stalled" forever: no ladder step can
    # conjure a seeder. What helps is a *different* release, which only the
    # *arr that grabbed it can pick, and then getting the dead one out of the
    # client — but only where removing it cannot cost a hit-and-run. See
    # recovery/stalled.py for the rules.

    #: How long a download must have moved no data at all before it counts as
    #: dead rather than slow. Measured from the client's own last-activity
    #: stamp, so it survives a stallarr restart.
    stalled_dead_hours: int = Field(12, ge=1)
    #: Tell Sonarr/Radarr to blocklist a dead release and search for another.
    #: Needs at least one entry under `arr`. The *arr is always told to leave
    #: the torrent in the client; removing it is the separate switch below.
    stalled_regrab: bool = False
    #: Remove dead downloads from the client when nothing is owed on them.
    #: Off by default: a removal is not undoable, and "nothing owed" is a
    #: judgement about each site's hit-and-run rules.
    stalled_purge: bool = False
    #: Delete the partial data too. It is an incomplete download of a release
    #: being abandoned, so keeping it only fills the disk.
    stalled_purge_files: bool = True
    #: How much of a torrent may have been downloaded and still count as "owes
    #: nothing", as a percent of its size. 0 means only torrents that received
    #: no data at all. Raise it per tracker (`trackers.<id>.hnr_free_download_pct`)
    #: to match a site's published hit-and-run buffer, not globally.
    stalled_purge_max_downloaded_pct: float = Field(0.0, ge=0, le=100)
    #: Ceiling on dead downloads acted on per scan (re-grabs and removals
    #: together). A connection fault that defeats the other checks still costs
    #: a handful rather than the whole queue.
    stalled_max_per_scan: int = Field(5, ge=0)


class TrackerConfig(BaseModel):
    """Per-tracker settings. `options` holds plugin-specific fields."""

    enabled: bool = False
    #: Site base URL, e.g. https://darkpeers.org. Plugin defaults apply if blank.
    url: str = ""
    #: UNIT3D API token / Torznab apikey / etc.
    api_key: str = ""
    #: Announce passkey, when the site exposes one separately. Announce URLs only.
    passkey: str = ""
    #: UNIT3D's RSS key. Download links only: it is a different secret from the
    #: announce passkey, and the two are not interchangeable.
    rsskey: str = ""
    #: Raw Cookie header for sites without a usable API. Escape hatch for
    #: "copy the whole Cookie line out of devtools"; wins over the split fields
    #: below because it can carry cookies beyond uid/pass that a site needs.
    cookie: str = ""
    #: The same cookie as two separate values, which is how a browser's storage
    #: inspector presents it. Assembling the header ourselves stops the pasted
    #: string being rejected for a missing separator.
    cookie_uid: str = ""
    cookie_pass: str = ""
    #: Extra announce hostnames to match against, beyond the plugin defaults.
    extra_hosts: list[str] = Field(default_factory=list)
    #: Warn when the account ratio on this tracker falls to or below this.
    #: Per-tracker rather than global because the number that matters is the
    #: site's own requirement, and those differ. 0 disables the check.
    min_ratio: float = Field(0.0, ge=0)
    #: Warn when hit-and-run count reaches this. Most sites allow a couple
    #: before acting, so the useful alarm is "approaching", not "any at all".
    max_hit_and_runs: int = Field(0, ge=0)
    #: Let stallarr remove dead downloads from this tracker when nothing is
    #: owed on them. A per-site veto on top of `recovery.stalled_purge`, for a
    #: site whose rules you would rather not reason about.
    purge_stalled: bool = True
    #: How much of a torrent this site lets you download before a hit-and-run
    #: can count, as a percent of its size. Blank uses
    #: `recovery.stalled_purge_max_downloaded_pct`. Take it from the site's own
    #: rules page; many UNIT3D sites publish a small buffer.
    hnr_free_download_pct: float | None = Field(default=None, ge=0, le=100)
    options: dict[str, Any] = Field(default_factory=dict)

    @field_validator("hnr_free_download_pct", mode="before")
    @classmethod
    def _blank_is_inherit(cls, value: Any) -> Any:
        # Blank means "use the global figure", and must not read as 0: a
        # tracker-level 0 is a real, stricter setting.
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        return value

    @field_validator("min_ratio", "max_hit_and_runs", mode="before")
    @classmethod
    def _blank_is_unset(cls, value: Any) -> Any:
        # Both thresholds are optional and 0 means "off". A cleared form box
        # arrives as "" (or null), and failing the save over it is how editing
        # one tracker's API key ends up blocked by another tracker's blank box.
        if value is None or (isinstance(value, str) and not value.strip()):
            return 0
        return value

    # --- config-defined trackers ----------------------------------------------
    # Set only when there is no plugin file for this tracker. Most private sites
    # run stock UNIT3D, so `plugin: "unit3d"` plus a URL and token is a complete,
    # working tracker with no code at all — which is how the Prowlarr import can
    # bring in sites nobody has written a plugin for. Write a plugin file when a
    # site needs real behaviour; these fields are ignored once one exists.

    #: Base plugin to drive this tracker with. See trackers.BASE_PLUGINS.
    plugin: str = ""
    #: Display name. Falls back to the config key.
    name: str = ""
    #: Announce hostnames identifying this tracker, matched as suffixes.
    hosts: list[str] = Field(default_factory=list)
    #: Set by the Prowlarr import so a re-sync knows what it may overwrite.
    source: str = ""


class ArrConfig(BaseModel):
    """One Sonarr, Radarr, Lidarr or Readarr instance.

    Used only to hand a dead download back for a re-grab. Keyed in
    `Config.arr` by any name; `kind` may be left blank when the name starts
    with the app type (`sonarr`, `sonarr4k`, `radarr-anime`).
    """

    enabled: bool = True
    kind: str = ""
    url: str = ""
    api_key: str = ""


class ProwlarrConfig(BaseModel):
    """Prowlarr already knows every tracker you are on, and holds the API keys.

    Importing from it beats retyping them, and a re-sync picks up keys that were
    rotated on the Prowlarr side.
    """

    enabled: bool = False
    url: str = ""
    api_key: str = ""
    #: Tracker ids the user removed. A sync skips them, or the next run would
    #: bring back a tracker that was deleted on purpose (A-02).
    excluded: list[str] = Field(default_factory=list)
    #: Re-import at startup, on every config save, and every
    #: `sync_interval_minutes`, so new trackers and rotated keys land without a
    #: click. Overwrites API keys and URLs with Prowlarr's; never touches
    #: passkeys or cookies, which Prowlarr cannot supply.
    auto_sync: bool = False
    #: Whether a tracker an auto-sync brings in for the first time starts
    #: enabled. Off by default: enabling one starts calls to a private site.
    enable_new_trackers: bool = False
    #: Floored at MIN_PROWLARR_SYNC_MINUTES. Each run is one Prowlarr call plus
    #: one probe per site not yet confirmed as UNIT3D.
    sync_interval_minutes: int = Field(60, ge=1)


#: Probing unconfirmed sites is a request to a private tracker per run, so the
#: recurring sync is not allowed to run hot whatever the config says.
MIN_PROWLARR_SYNC_MINUTES = 15


class NotifyConfig(BaseModel):
    @model_validator(mode="after")
    def _split_ntfy_topic(self) -> NotifyConfig:
        """A full topic URL pasted into the server field becomes server + topic.

        Otherwise the JSON publish goes to the topic path itself and ntfy
        answers with an error page. A path is only treated as a topic when no
        topic is set, or when it ends in the topic already given; a self-hosted
        server under a sub-path with a topic of its own is left alone.
        """
        parts = urlsplit(self.ntfy_url.strip())
        path = parts.path.rstrip("/")
        if not path:
            return self
        head, _, last = path.rpartition("/")
        if not self.ntfy_topic and last:
            self.ntfy_topic = last
            path = head
        elif last == self.ntfy_topic:
            path = head
        else:
            return self
        self.ntfy_url = urlunsplit((parts.scheme, parts.netloc, path, "", ""))
        return self

    discord_webhook_url: str = ""
    discord_enabled: bool = False
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    telegram_enabled: bool = False
    ntfy_enabled: bool = False
    #: Server base URL. Self-hosted instances just change this.
    ntfy_url: str = "https://ntfy.sh"
    ntfy_topic: str = ""
    #: Access token for a protected topic (ntfy calls these `tk_...`).
    ntfy_token: str = ""
    #: Username/password auth, for self-hosted servers that use it. A token
    #: wins when both are set.
    ntfy_username: str = ""
    ntfy_password: str = ""
    #: One digest per scan listing every torrent every tracker still wants
    #: seeded, grouped by tracker. On by default: it is the alert that maps
    #: directly onto losing an account, and the dedupe below means it only fires
    #: again when the list of torrents actually changes.
    seeding_digest_enabled: bool = True
    #: Only notify at or above this severity (2 = WARNING, 3 = CRITICAL).
    min_severity: int = Field(3, ge=1, le=3)
    #: Suppress repeat alerts for the same torrent+ailment for this long.
    dedupe_hours: int = Field(12, ge=1)


class WebConfig(BaseModel):
    host: str = "0.0.0.0"
    port: int = Field(8383, ge=1, le=65535)
    #: Blank disables password login. With SSO configured that is the normal
    #: state; with neither set, the API is open.
    password: str = ""
    #: Salted scrypt hash of the password (see `passwords.py`). Written in place
    #: of `password` the first time a config with a plain one is loaded or
    #: saved; `password` is then blank on disk. An env-supplied password stays
    #: in memory only.
    password_hash: str = ""
    session_secret: str = ""
    #: How long a login lasts. 0 = the default: 30 days for a password login,
    #: 12 hours for SSO, whose group membership is only checked at login.
    session_hours: int = Field(0, ge=0, le=24 * 365)
    #: Extra host names this instance may be reached on. Only consulted while
    #: no authentication is configured; see `web/security.py`.
    allowed_hosts: list[str] = Field(default_factory=list)
    #: Reverse proxies whose X-Forwarded-For is believed, for the source address
    #: in the audit log and the login throttle.
    trusted_proxies: list[str] = Field(default_factory=list)
    #: Bearer token Prometheus presents at /metrics. Blank = open, as before.
    metrics_token: str = ""
    #: External URL the dashboard is reached on. Also the default source of the
    #: OIDC redirect URI, so set it before turning SSO on behind a proxy.
    base_url: str = ""
    #: Serve Prometheus metrics at /metrics, without authentication — Prometheus
    #: has no session to present. Off by default because the labels name the
    #: private trackers you are on, which is more than an open endpoint should
    #: volunteer about a host that may be reachable from the internet.
    metrics_enabled: bool = False

    # --- single sign-on --------------------------------------------------------
    # OIDC authorization-code flow, run by stallarr itself rather than by a
    # reverse proxy: a container is usually reachable on its published port and
    # over the docker network as well as through the proxy, and forward-auth
    # headers protect only the last of those three.

    oidc_enabled: bool = False
    #: Shown on the sign-in button.
    oidc_display_name: str = "Single sign-on"
    #: Issuer base URL — Authentik's is https://<host>/application/o/<slug>/
    oidc_issuer: str = ""
    oidc_client_id: str = ""
    oidc_client_secret: str = ""
    oidc_scopes: str = "openid email profile"
    #: Overrides the redirect URI derived from `base_url`. Needed only when the
    #: dashboard is reached on a different URL than it advertises.
    oidc_redirect_url: str = ""
    #: Restrict access to members of these IdP groups. Empty = anyone the IdP
    #: admits. Requires the `groups` claim; see web/oidc.py::_check_groups.
    oidc_allowed_groups: list[str] = Field(default_factory=list)
    #: Skip the sign-in page and bounce straight to the IdP.
    oidc_auto_redirect: bool = False


class DiscoveryWeights(BaseModel):
    """Knobs on the ratio builder's score. See `discovery/score.py`."""

    #: Weight on leechers / (seeders + 1): demand right now.
    demand: float = Field(1.0, ge=0)
    #: Weight on snatches per day: demand that keeps arriving, the long-tail
    #: signal.
    velocity: float = Field(1.0, ge=0)
    #: How much a paid (non-freeleech) download divides the score by. 1.0
    #: halves a full-price torrent against an otherwise identical freeleech one.
    paid_penalty: float = Field(1.0, ge=0)
    #: Above this many seeders a home connection is rarely picked by leechers,
    #: so the score falls off in proportion.
    crowded_seeders: int = Field(50, ge=0)


class DiscoveryConfig(BaseModel):
    """The ratio builder: find torrents worth seeding long-term, and grab them.

    Off by default, and opt-in per tracker on top of that: browsing a site's
    catalogue is a different kind of traffic from looking up torrents you
    already hold, and some sites' rules forbid automated grabbing outright.
    """

    enabled: bool = False
    #: Trackers to browse, by id. Empty = none, not all: each site is a
    #: separate decision about that site's rules.
    trackers: list[str] = Field(default_factory=list)
    #: Minutes between browse runs. Each run is one request per tracker.
    interval_minutes: int = Field(60, ge=1)
    #: How many ranked candidates to keep for the Discover tab.
    max_candidates: int = Field(50, ge=1)

    # --- what counts as a candidate ---------------------------------------------
    #: Only torrents whose download costs no ratio. Unknown freeleech status is
    #: treated as "not freeleech" under this switch.
    freeleech_only: bool = True
    min_size_gb: float = Field(0.0, ge=0)
    #: 0 = no upper bound.
    max_size_gb: float = Field(100.0, ge=0)

    # --- grabbing ----------------------------------------------------------------
    #: Total size the ratio builder may occupy, counted over torrents in
    #: `category`. 0 refuses every grab: there is no safe default for how much
    #: of someone's disk to fill.
    max_disk_gb: float = Field(0.0, ge=0)
    #: Never let a grab take free space below this.
    min_free_gb: float = Field(50.0, ge=0)
    #: Per tracker, per rolling 24 hours.
    max_grabs_per_day: int = Field(5, ge=0)
    #: qBittorrent category for grabs. Keeping them in their own category is
    #: what keeps *arr "remove completed" (which only touches its own
    #: categories) away from them, and what the disk budget counts.
    category: str = "stallarr-ratio"
    save_path: str = ""
    use_auto_tmm: bool = True
    #: Tags for grabs, for purge tools that filter by tag (qbit_manage share
    #: limit groups, autoremove-torrents). Deliberately not `stallarr:`-prefixed:
    #: that prefix tells the diagnosis rules a pause was stallarr's doing, and a
    #: grab you pause by hand is yours.
    tags: list[str] = Field(default_factory=lambda: ["stallarr-keep", "stallarr-discovered"])
    #: Set per-torrent ratio, seeding-time and inactive-time limits to "never"
    #: on every grab. qBittorrent's own purge is its share-limit action, and it
    #: ignores tags and categories, so this is the protection that needs no
    #: other tool configured.
    unlimited_share_limits: bool = True

    weights: DiscoveryWeights = Field(default_factory=DiscoveryWeights)


class Config(BaseModel):
    scan_interval_minutes: int = Field(10, ge=1)
    log_level: str = "INFO"

    @field_validator("log_level")
    @classmethod
    def _known_log_level(cls, value: str) -> str:
        name = str(value).strip().upper()
        if name not in _LOG_LEVELS:
            raise ValueError(f"log_level must be one of {', '.join(_LOG_LEVELS)}")
        return name

    history_retention_days: int = Field(30, ge=1)
    qbittorrent: QbitConfig = Field(default_factory=QbitConfig)
    rules: RuleConfig = Field(default_factory=RuleConfig)
    recovery: RecoveryConfig = Field(default_factory=RecoveryConfig)
    notify: NotifyConfig = Field(default_factory=NotifyConfig)
    web: WebConfig = Field(default_factory=WebConfig)
    prowlarr: ProwlarrConfig = Field(default_factory=ProwlarrConfig)
    discovery: DiscoveryConfig = Field(default_factory=DiscoveryConfig)
    #: Sonarr/Radarr instances, keyed by a name of your choosing.
    arr: dict[str, ArrConfig] = Field(default_factory=dict)
    #: Keyed by tracker plugin id, e.g. "iptorrents", "darkpeers".
    trackers: dict[str, TrackerConfig] = Field(default_factory=dict)


def url_problems(cfg: Config) -> list[str]:
    """Settings URLs that cannot work. Checked when saving from the UI only:
    an existing file with a bad value must still load."""
    from urllib.parse import urlsplit

    checks = {
        "notify.discord_webhook_url": cfg.notify.discord_webhook_url,
        "notify.ntfy_url": cfg.notify.ntfy_url,
        "qbittorrent.url": cfg.qbittorrent.url,
    }
    problems = []
    for path, value in checks.items():
        if not value:
            continue
        try:
            url = urlsplit(value)
            host = url.hostname
        except ValueError:
            problems.append(f"{path} is not a valid URL")
            continue
        if url.scheme not in ("http", "https") or not host:
            problems.append(f"{path} must start with http:// or https:// and name a host")
    return problems


#: env var suffix -> dotted config path
_ENV_MAP = {
    "QBIT_URL": "qbittorrent.url",
    "QBIT_USERNAME": "qbittorrent.username",
    "QBIT_PASSWORD": "qbittorrent.password",
    "SCAN_INTERVAL_MINUTES": "scan_interval_minutes",
    "LOG_LEVEL": "log_level",
    "DRY_RUN": "recovery.dry_run",
    "WEB_PASSWORD": "web.password",
    "WEB_PORT": "web.port",
    "WEB_BASE_URL": "web.base_url",
    "OIDC_ENABLED": "web.oidc_enabled",
    "OIDC_ISSUER": "web.oidc_issuer",
    "OIDC_CLIENT_ID": "web.oidc_client_id",
    "OIDC_CLIENT_SECRET": "web.oidc_client_secret",
    "OIDC_REDIRECT_URL": "web.oidc_redirect_url",
    "DISCORD_WEBHOOK_URL": "notify.discord_webhook_url",
    "TELEGRAM_BOT_TOKEN": "notify.telegram_bot_token",
    "TELEGRAM_CHAT_ID": "notify.telegram_chat_id",
    "NTFY_URL": "notify.ntfy_url",
    "NTFY_TOPIC": "notify.ntfy_topic",
    "NTFY_TOKEN": "notify.ntfy_token",
    "NTFY_ENABLED": "notify.ntfy_enabled",
    "PROWLARR_URL": "prowlarr.url",
    "PROWLARR_API_KEY": "prowlarr.api_key",
    "PROWLARR_ENABLED": "prowlarr.enabled",
    "PROWLARR_AUTO_SYNC": "prowlarr.auto_sync",
    "PROWLARR_SYNC_INTERVAL_MINUTES": "prowlarr.sync_interval_minutes",
    "SONARR_URL": "arr.sonarr.url",
    "SONARR_API_KEY": "arr.sonarr.api_key",
    "RADARR_URL": "arr.radarr.url",
    "RADARR_API_KEY": "arr.radarr.api_key",
}

#: Tracker fields settable per tracker as STALLARR_TRACKER_<ID>_<FIELD>.
_TRACKER_ENV_FIELDS = (
    "api_key",
    "passkey",
    "rsskey",
    "cookie_uid",
    "cookie_pass",
    "cookie",
    "url",
    "enabled",
)


def _coerce(raw: str) -> Any:
    """Return the raw string and let pydantic coerce it by the field's type.

    Guessing here turned STALLARR_QBIT_PASSWORD=12345678 into an int, which
    then failed validation on a string field.
    """
    return raw


def _assign(data: dict, dotted: str, value: Any) -> None:
    parts = dotted.split(".")
    cursor = data
    for part in parts[:-1]:
        cursor = cursor.setdefault(part, {})
    cursor[parts[-1]] = value


def _env_assignments() -> Iterator[tuple[str, str, Any]]:
    """Yield (dotted path, env var name, value) for every STALLARR_* override.

    Single source of truth for both `_apply_env` and `env_pinned_paths` — if
    these two ever disagree the UI starts lying about which fields it can edit.
    """
    for suffix, dotted in _ENV_MAP.items():
        name = f"STALLARR_{suffix}"
        raw = os.environ.get(name)
        if raw is not None:
            yield dotted, name, _coerce(raw)

    # Per-tracker secrets: STALLARR_TRACKER_<ID>_API_KEY / _PASSKEY / _COOKIE / _URL
    for name, raw in os.environ.items():
        if not name.startswith("STALLARR_TRACKER_"):
            continue
        remainder = name[len("STALLARR_TRACKER_") :].lower()
        for field_name in _TRACKER_ENV_FIELDS:
            if remainder.endswith("_" + field_name):
                tracker_id = remainder[: -(len(field_name) + 1)]
                if tracker_id:
                    yield f"trackers.{tracker_id}.{field_name}", name, _coerce(raw)
                break


def _apply_env(data: dict) -> dict:
    for dotted, _name, value in _env_assignments():
        _assign(data, dotted, value)
    return data


def env_pinned_paths() -> dict[str, str]:
    """Dotted config path -> the env var that pins it.

    A pinned path cannot be changed from the WebUI: `load()` reapplies the env
    value over whatever was saved. The UI reads this to disable those inputs and
    name the variable responsible, rather than accepting an edit it will lose.
    """
    return {dotted: name for dotted, name, _value in _env_assignments()}


def _read_file() -> dict:
    """Read config.json. Retries a transient OSError (network shares), then
    raises ConfigUnreadable. A JSON error raises json.JSONDecodeError. Never
    renames or rewrites the file."""
    last: OSError | None = None
    for attempt in range(3):
        try:
            return json.loads(CONFIG_PATH.read_text("utf-8"))
        except OSError as exc:
            last = exc
            time.sleep(0.2 * (attempt + 1))
    raise ConfigUnreadable(f"cannot read {CONFIG_PATH}: {last}")


def _validate_clamping(data: dict) -> Config:
    """Validate, clamping out-of-range numbers instead of refusing to start.

    A bound added after a value was saved must not turn an upgrade into an
    outage: clamp, warn, and let Settings show the new value.
    """
    from pydantic import ValidationError

    for _ in range(50):
        try:
            return Config.model_validate(data)
        except ValidationError as exc:
            fixed = False
            for err in exc.errors():
                kind = err.get("type")
                ctx = err.get("ctx") or {}
                if kind == "greater_than_equal":
                    bound = ctx.get("ge")
                elif kind == "less_than_equal":
                    bound = ctx.get("le")
                else:
                    continue
                if _set_path(data, err["loc"], bound):
                    log.warning("config %s is out of range; using %s", ".".join(map(str, err["loc"])), bound)
                    fixed = True
            if not fixed:
                raise
    return Config.model_validate(data)


def _set_path(data: dict, loc: tuple, value: Any) -> bool:
    cursor: Any = data
    for part in loc[:-1]:
        if not isinstance(cursor, dict) or part not in cursor:
            return False
        cursor = cursor[part]
    if isinstance(cursor, dict) and loc[-1] in cursor:
        cursor[loc[-1]] = value
        return True
    return False


def load() -> Config:
    global LOAD_ERROR
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    data: dict = {}
    LOAD_ERROR = None
    if CONFIG_PATH.exists():
        try:
            data = _read_file()
        except json.JSONDecodeError as exc:
            # Keep the file exactly as it is. Run on defaults, switched off,
            # and refuse to write until the file is fixed (see save()).
            LOAD_ERROR = f"{CONFIG_PATH.name} is not valid JSON ({exc}); running with recovery off and saving disabled"
            log.error(LOAD_ERROR)
            cfg = Config()
            cfg.recovery.enabled = False
            cfg.recovery.dry_run = True
            cfg.discovery.enabled = False
            if not cfg.web.session_secret:
                cfg.web.session_secret = secrets.token_hex(32)
            return cfg
        if not isinstance(data, dict):
            LOAD_ERROR = f"{CONFIG_PATH.name} is not a JSON object; running with recovery off and saving disabled"
            log.error(LOAD_ERROR)
            cfg = Config()
            cfg.recovery.enabled = False
            cfg.discovery.enabled = False
            cfg.web.session_secret = secrets.token_hex(32)
            return cfg

    cfg = _validate_clamping(_apply_env(data))
    dirty = _migrate_ladder(cfg)
    dirty = hash_web_password(cfg) or dirty
    if cfg.recovery.redownload_tag == LEGACY_REDOWNLOAD_TAG:
        # The old default carried the `stallarr:` prefix, which made a user's
        # pause on a re-downloaded torrent read as stallarr's own.
        cfg.recovery.redownload_tag = "stallarr-redownloaded"
        dirty = True
    if not cfg.web.session_secret:
        cfg.web.session_secret = secrets.token_hex(32)
        dirty = True
    if dirty:
        save(cfg)
    return cfg


#: Steps added to DEFAULT_LADDER after a given `ladder_version`. Add an entry
#: here whenever you add a recovery step, or it will be disabled on every
#: config that already exists.
#: The re-download tag before E-20. Torrents already carrying it keep it, and
#: the code ignores it by name.
LEGACY_REDOWNLOAD_TAG = "stallarr:redownloaded"

_LADDER_ADDITIONS: dict[int, list[str]] = {
    2: ["lift_share_limits"],
}
LADDER_VERSION = max(_LADDER_ADDITIONS, default=1)


def _migrate_ladder(cfg: Config) -> bool:
    """Grant newly-added recovery steps to an older config.

    Only steps introduced *after* the config was written are added, so a step
    the user deliberately removed stays removed. Returns True if anything
    changed and the config should be written back.
    """
    if cfg.recovery.ladder_version >= LADDER_VERSION:
        return False
    for version, steps in sorted(_LADDER_ADDITIONS.items()):
        if version <= cfg.recovery.ladder_version:
            continue
        for step in steps:
            if step not in cfg.recovery.ladder:
                cfg.recovery.ladder.insert(max(len(cfg.recovery.ladder) - 1, 0), step)
    cfg.recovery.ladder_version = LADDER_VERSION
    return True


def _pin_to_previous(payload: dict) -> dict:
    """E-32: an env-pinned value is never written to the file. Keep whatever
    the file held before (or nothing) for every pinned path."""
    pinned = env_pinned_paths()
    if not pinned:
        return payload
    try:
        previous = json.loads(CONFIG_PATH.read_text("utf-8")) if CONFIG_PATH.exists() else {}
    except (OSError, json.JSONDecodeError):
        previous = {}
    for dotted in pinned:
        parts = dotted.split(".")
        old: Any = previous
        for part in parts:
            old = old.get(part) if isinstance(old, dict) else None
        cursor = payload
        for part in parts[:-1]:
            cursor = cursor.get(part) if isinstance(cursor, dict) else None
            if cursor is None:
                break
        if not isinstance(cursor, dict):
            continue
        if old is None:
            cursor.pop(parts[-1], None)
        else:
            cursor[parts[-1]] = old
    return payload


def revision() -> str:
    """A token that changes whenever config.json does.

    The settings form sends it back with a save, and a save made against an
    older one is refused: a tab left open for a day would otherwise overwrite
    everything changed since with its stale copy of every field (A-06).
    """
    try:
        return hashlib.sha256(CONFIG_PATH.read_bytes()).hexdigest()[:16]
    except OSError:
        return ""


def hash_web_password(cfg: Config) -> bool:
    """Replace a plain web password with its scrypt hash. True if it changed.

    A password that arrives through `STALLARR_WEB_PASSWORD` is left alone: it
    lives in the environment and must never be copied to the file (E-32).
    """
    if not cfg.web.password or "web.password" in env_pinned_paths():
        return False
    from .passwords import hash_password

    cfg.web.password_hash = hash_password(cfg.web.password)
    cfg.web.password = ""
    return True


def save(cfg: Config) -> None:
    if LOAD_ERROR:
        raise ConfigReadOnly(LOAD_ERROR)
    hash_web_password(cfg)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with _lock:
        payload = json.dumps(_pin_to_previous(cfg.model_dump(mode="json")), indent=2)
        if CONFIG_PATH.exists():
            try:
                shutil.copy2(CONFIG_PATH, CONFIG_PATH.with_suffix(".json.bak"))
            except OSError as exc:
                log.warning("could not write config backup: %s", exc)
        tmp = CONFIG_PATH.with_suffix(".json.tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
        tmp.replace(CONFIG_PATH)
