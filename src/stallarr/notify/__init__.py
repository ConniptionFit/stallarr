"""Discord / Telegram / ntfy alerts with severity filtering and dedupe."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import html
import logging
from urllib.parse import urlsplit

import httpx

from .. import db
from ..config import NotifyConfig
from ..models import ActionKind, ActionResult, Ailment, Diagnosis, Severity
from ..utils import redact_secrets, truncate

log = logging.getLogger(__name__)

_COLOURS = {
    Severity.CRITICAL: 0xE24C4B,
    Severity.WARNING: 0xE0A800,
    Severity.INFO: 0x4B9FE2,
    Severity.OK: 0x3FB950,
}

#: ntfy priority per severity. Deliberately tops out at 4 (high) rather than 5:
#: priority 5 bypasses Do Not Disturb, and a stuck torrent does not warrant
#: waking someone at 3am. Anyone who disagrees can raise it on the ntfy side
#: with a topic-level rule.
_NTFY_PRIORITY = {
    Severity.CRITICAL: 4,
    Severity.WARNING: 3,
    Severity.INFO: 2,
    Severity.OK: 3,
}

#: ntfy renders these as emoji next to the title.
_NTFY_TAGS = {
    Severity.CRITICAL: "rotating_light",
    Severity.WARNING: "warning",
    Severity.INFO: "information_source",
    Severity.OK: "white_check_mark",
}


class Notifier:
    def __init__(self, cfg: NotifyConfig, base_url: str = "") -> None:
        self.cfg = cfg
        self.base_url = base_url.rstrip("/")
        self._client = httpx.AsyncClient(timeout=15.0)

    async def close(self) -> None:
        await self._client.aclose()

    @property
    def enabled(self) -> bool:
        return bool(self._channels())

    def _channels(self) -> list[str]:
        """Channels that are both switched on and actually configured.

        A channel enabled but missing its topic or token is not a channel; it
        would silently drop every alert. Keeping this in one place means
        `enabled`, `_send` and `test` can never disagree about that.
        """
        active = []
        if self.cfg.discord_enabled and self.cfg.discord_webhook_url:
            active.append("discord")
        if self.cfg.telegram_enabled and self.cfg.telegram_bot_token and self.cfg.telegram_chat_id:
            active.append("telegram")
        if self.cfg.ntfy_enabled and self.cfg.ntfy_url and self.cfg.ntfy_topic:
            active.append("ntfy")
        return active

    async def alert(self, diagnosis: Diagnosis, result: ActionResult | None) -> None:
        """Send an alert if this event clears the severity and dedupe gates."""
        finding = diagnosis.primary
        if finding is None or not self.enabled:
            return
        if int(diagnosis.severity) < self.cfg.min_severity:
            return

        # A deletion is a different event from the "unregistered" alert that
        # preceded it and is never deduped: it shares infohash and ailment, and
        # only passed before because the soak was longer than the dedupe window.
        deleted = result is not None and result.kind is ActionKind.DELETE and not result.dry_run
        key = f"{diagnosis.torrent.infohash}:{finding.ailment}"
        if finding.ailment is Ailment.TRACKER_ACCOUNT:
            # The account is refused for every torrent on the site alike; one
            # alert per tracker, not one per torrent it holds.
            key = f"{diagnosis.tracker_id or 'unknown'}:{finding.ailment}"
        if not deleted and await db.notified_recently(key, self.cfg.dedupe_hours * 3600):
            return

        title = f"{_icon(diagnosis.severity)} {_label(finding.ailment)}"
        fields = {
            "Torrent": truncate(diagnosis.torrent.name, 120),
            "Tracker": diagnosis.tracker_id or "unknown",
            "Detail": finding.detail,
        }
        if result is not None:
            outcome = "✅" if result.ok else "❌"
            prefix = "Would run" if result.dry_run else "Action"
            fields[prefix] = f"{outcome} `{result.kind}` — {result.message}"
        else:
            fields["Action"] = _NO_STEP

        # Stamped only once a channel took it. Stamping first meant one failed
        # delivery silenced the alert for the whole dedupe window (N-01).
        if await self._send(title, fields, diagnosis.severity) and not deleted:
            await db.stamp_notified(key)

    async def alerts(self, items: list[tuple[Diagnosis, ActionResult | None]]) -> None:
        """Alert for one scan's worth of findings, grouped when there are many.

        A passkey reset on a tracker with hundreds of torrents is hundreds of
        identical CRITICAL alerts; past `GROUP_THRESHOLD` of one tracker and
        ailment they become one message listing a few and counting the rest.
        """
        if not self.enabled:
            return
        groups: dict[tuple[str, str], list[tuple[Diagnosis, ActionResult | None]]] = {}
        for item in items:
            finding = item[0].primary
            if finding is None or int(item[0].severity) < self.cfg.min_severity:
                continue
            groups.setdefault((item[0].tracker_id or "unknown", str(finding.ailment)), []).append(
                item
            )

        for (tracker, ailment), group in groups.items():
            deleting = any(
                r is not None and r.kind is ActionKind.DELETE and not r.dry_run for _, r in group
            )
            if len(group) <= GROUP_THRESHOLD or deleting:
                for diagnosis, result in group:
                    await self.alert(diagnosis, result)
                continue
            await self._group_alert(tracker, ailment, group)

    async def _group_alert(
        self,
        tracker: str,
        ailment: str,
        group: list[tuple[Diagnosis, ActionResult | None]],
    ) -> None:
        # Deduped on which torrents are affected, like the seeding digest, so a
        # growing list re-alerts and a steady one does not.
        identity = sorted(d.torrent.infohash for d, _ in group)
        key = f"group:{tracker}:{ailment}:" + hashlib.sha256("\n".join(identity).encode()).hexdigest()
        if await db.notified_recently(key, self.cfg.dedupe_hours * 3600):
            return
        first = group[0][0]
        finding = first.primary
        assert finding is not None
        names = "\n".join(f"• {truncate(d.torrent.name, 80)}" for d, _ in group[:8])
        if len(group) > 8:
            names += f"\n…and {len(group) - 8} more"
        fields = {
            "Tracker": tracker,
            "Torrents": f"{len(group)} affected",
            "Detail": finding.detail,
            "Examples": names,
        }
        title = f"{_icon(first.severity)} {_label(ailment)} on {len(group)} torrents"
        if await self._send(title, fields, first.severity):
            await db.stamp_notified(key)

    async def seeding_digest(self, rows: list[dict[str, str]]) -> None:
        """One alert covering every torrent every tracker still wants seeded.

        Deliberately a digest and not per-torrent. These arrive in batches — a
        site publishes its whole hit-and-run list at once — and eight separate
        notifications for one situation is how people mute a channel.

        Dedupe keys on *which* torrents are owed, not on their state. A torrent
        going from stopped to seeding while still owing data is progress, not
        news; a torrent appearing or disappearing is news, and re-alerts at once.
        """
        if not (self.cfg.seeding_digest_enabled and self.enabled and rows):
            return
        if int(Severity.CRITICAL) < self.cfg.min_severity:
            return

        identity = sorted(f"{r['tracker']}|{r['name']}" for r in rows)
        key = "seeding:" + hashlib.sha256("\n".join(identity).encode()).hexdigest()
        if await db.notified_recently(key, self.cfg.dedupe_hours * 3600):
            return

        by_tracker = _group_by_tracker(rows)
        title = (
            f"🔴 Seeding required — {len(rows)} torrent(s) "
            f"on {len(by_tracker)} tracker(s)"
        )
        if await self._send(title, _digest_fields(by_tracker), Severity.CRITICAL):
            await db.stamp_notified(key)

    async def client_offline(self) -> None:
        """One alert when the client loses its network connection.

        Deduped like any other alert, so a connection that stays down is one
        message per dedupe window, not one per scan.
        """
        if not self.enabled or int(Severity.CRITICAL) < self.cfg.min_severity:
            return
        key = "client:disconnected"
        if await db.notified_recently(key, self.cfg.dedupe_hours * 3600):
            return
        sent = await self._send(
            "🔴 qBittorrent has no network connection",
            {"Action": "Repairs are paused until it reconnects. Check the VPN or port forward."},
            Severity.CRITICAL,
        )
        if sent:
            await db.stamp_notified(key)

    async def client_online(self) -> None:
        """Resolves `client_offline`, so it ignores `min_severity` like seeding_cleared."""
        if not self.enabled:
            return
        await self._send(
            "✅ qBittorrent is connected again",
            {"Action": "Repairs have resumed."},
            Severity.OK,
        )

    async def seeding_cleared(self) -> None:
        """Say so when the last obligation clears.

        Exempt from `min_severity` on purpose. It resolves an alert that was
        already delivered, and suppressing it would leave someone believing a
        hit-and-run is still counting down — worse than the noise of one line.
        """
        if not (self.cfg.seeding_digest_enabled and self.enabled):
            return
        await self._send(
            "✅ Seeding requirements cleared",
            {"Status": "No tracker is asking for more seeding right now."},
            Severity.OK,
        )

    async def _send(self, title: str, fields: dict[str, str], severity: Severity) -> bool:
        """Deliver to every channel; True when at least one took it."""
        results = await self._deliver(title, fields, severity)
        return any(error is None for error in results.values())

    async def _deliver(
        self, title: str, fields: dict[str, str], severity: Severity
    ) -> dict[str, str | None]:
        """channel -> None on success, else why it failed."""
        results: dict[str, str | None] = {}
        for channel in self._channels():
            if channel == "discord":
                results[channel] = await self._discord(title, fields, _COLOURS.get(severity, 0x888888))
            elif channel == "telegram":
                results[channel] = await self._telegram(title, fields)
            elif channel == "ntfy":
                results[channel] = await self._ntfy(title, fields, severity)
        return results

    async def _post(self, name: str, url: str, **kwargs) -> str | None:
        """POST once, retrying once on HTTP 429 after the server's own delay.

        Returns None on success, otherwise a short reason. Never raises:
        InvalidURL and header-encoding errors are not `httpx.HTTPError`, and one
        escaping here used to end the scan.
        """
        for attempt in (0, 1):
            try:
                resp = await self._client.post(url, **kwargs)
            except Exception as exc:  # noqa: BLE001
                reason = redact_secrets(str(exc)) or type(exc).__name__
                log.warning("%s failed: %s", name, reason)
                return reason
            if resp.status_code == 429 and attempt == 0:
                await asyncio.sleep(min(_retry_after(resp), _MAX_RETRY_WAIT))
                continue
            if resp.status_code >= 400:
                reason = f"HTTP {resp.status_code}: {redact_secrets(resp.text[:200])}"
                log.warning("%s returned %s", name, reason)
                return reason
            return None
        return "rate limited"

    async def _discord(self, title: str, fields: dict[str, str], colour: int) -> str | None:
        """One embed per batch of fields that fits Discord's limits.

        Discord (docs.discord.com, Message resource, embed limits): title 256,
        field name 256, field value 1024, footer 2048, 25 fields, and 6000
        characters across the whole embed. A message over any of them is
        rejected outright, so a long digest is split rather than sent whole.
        """
        batches = _discord_batches(title, fields)
        failure: str | None = None
        for index, batch in enumerate(batches, 1):
            embed = {
                "title": truncate(
                    title if len(batches) == 1 else f"{title} ({index}/{len(batches)})", 256
                ),
                "color": colour,
                "fields": [{"name": n, "value": v, "inline": False} for n, v in batch],
                "footer": {"text": "stallarr"},
            }
            if self.base_url:
                embed["url"] = self.base_url
            error = await self._post("discord webhook", self.cfg.discord_webhook_url, json={"embeds": [embed]})
            failure = failure or error
        return failure

    async def _telegram(self, title: str, fields: dict[str, str]) -> str | None:
        """HTML parse mode: only &, < and > need escaping, unlike legacy Markdown
        where an underscore in a release name breaks the whole message. Text is
        capped at 4096 characters by the Bot API, so long messages are split."""
        lines = [f"<b>{html.escape(title, quote=False)}</b>"]
        lines += [
            f"<b>{html.escape(name, quote=False)}:</b> {html.escape(value, quote=False)}"
            for name, value in fields.items()
        ]
        url = f"https://api.telegram.org/bot{self.cfg.telegram_bot_token}/sendMessage"
        failure: str | None = None
        for chunk in _chunk_lines(lines, _TELEGRAM_MAX):
            payload = {
                "chat_id": self.cfg.telegram_chat_id,
                "text": chunk,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            }
            error = await self._post("telegram send", url, json=payload)
            failure = failure or error
        return failure

    async def _ntfy(self, title: str, fields: dict[str, str], severity: Severity) -> str | None:
        """Publish via ntfy's JSON endpoint rather than its header protocol.

        The header form (`X-Title: …`) cannot carry the emoji and release names
        that end up in these messages: HTTP headers are latin-1, and httpx
        raises on anything outside it. The JSON body is UTF-8 and sidesteps the
        problem entirely.
        """
        body = {
            "topic": self.cfg.ntfy_topic,
            "title": truncate(title, 250),
            "message": "\n".join(f"{name}: {value}" for name, value in fields.items()),
            "priority": _NTFY_PRIORITY.get(severity, 3),
            "tags": [_NTFY_TAGS.get(severity, "loudspeaker")],
        }
        if self.base_url:
            # Tapping the notification opens the dashboard.
            body["click"] = self.base_url

        try:
            headers = self._ntfy_auth()
        except Exception as exc:  # noqa: BLE001
            return redact_secrets(str(exc))
        return await self._post("ntfy publish", _ntfy_endpoint(self.cfg.ntfy_url), json=body, headers=headers)

    def _ntfy_auth(self) -> dict[str, str]:
        """Bearer token, else basic auth. A token wins when both are set."""
        if self.cfg.ntfy_token:
            return {"Authorization": f"Bearer {self.cfg.ntfy_token}"}
        if self.cfg.ntfy_username or self.cfg.ntfy_password:
            raw = f"{self.cfg.ntfy_username}:{self.cfg.ntfy_password}".encode()
            return {"Authorization": f"Basic {base64.b64encode(raw).decode()}"}
        return {}

    async def test(self) -> dict[str, str]:
        """Fire a test message to every enabled channel; used by the WebUI.

        Reports what each channel actually answered, not that a send was
        attempted.
        """
        fields = {"Status": "If you can read this, notifications are wired up correctly."}
        channels = self._channels()
        if not channels:
            return {"error": "no notification channel is enabled and fully configured"}

        results = await self._deliver("🔔 stallarr test", fields, Severity.OK)
        return {name: "sent" if error is None else f"failed: {error}" for name, error in results.items()}


#: One tracker and ailment with more torrents than this is one grouped alert.
GROUP_THRESHOLD = 5

#: Longest wait honoured for an HTTP 429 retry; the alert is not worth a scan's time.
_MAX_RETRY_WAIT = 30.0

#: Telegram Bot API sendMessage text limit (characters).
_TELEGRAM_MAX = 4096

#: Said when no step ran. A cooldown is the common case, and "exhausted" alone
#: made people think nothing was happening.
_NO_STEP = "no step due now: waiting for the next attempt, or recovery is exhausted or disabled"

#: Discord's whole-embed ceiling is 6000 characters; this leaves room for the
#: footer, the title suffix and counting differences.
_DISCORD_BUDGET = 5500


def _retry_after(resp: httpx.Response) -> float:
    """Seconds the server asked us to wait: the header, else the JSON body
    (Discord `retry_after`, Telegram `parameters.retry_after`)."""
    try:
        return float(resp.headers["retry-after"])
    except (KeyError, ValueError):
        pass
    try:
        body = resp.json()
        value = body.get("retry_after") or (body.get("parameters") or {}).get("retry_after")
        return float(value) if value else 1.0
    except (ValueError, AttributeError, TypeError):
        return 1.0


def _discord_batches(title: str, fields: dict[str, str]) -> list[list[tuple[str, str]]]:
    """Split fields into embeds that each stay inside every Discord limit."""
    batches: list[list[tuple[str, str]]] = [[]]
    used = len(title) + 40
    for name, value in fields.items():
        name, value = truncate(name, 256) or "—", truncate(value, 1024) or "—"
        cost = len(name) + len(value)
        if batches[-1] and (len(batches[-1]) >= 25 or used + cost > _DISCORD_BUDGET):
            batches.append([])
            used = len(title) + 40
        batches[-1].append((name, value))
        used += cost
    return batches


def _chunk_lines(lines: list[str], limit: int) -> list[str]:
    """Join lines into messages no longer than `limit`, breaking between lines
    (and inside a single line only when that line alone is too long)."""
    chunks: list[str] = []
    current = ""
    for line in lines:
        while len(line) > limit:
            if current:
                chunks.append(current)
                current = ""
            chunks.append(line[:limit])
            line = line[limit:]
        if current and len(current) + 1 + len(line) > limit:
            chunks.append(current)
            current = line
        else:
            current = f"{current}\n{line}" if current else line
    if current:
        chunks.append(current)
    return chunks or [""]


#: Discord caps an embed field at 1024 characters and an embed at 25 fields.
#: One tracker is one field, so these keep a long list inside both without the
#: message being silently rejected — a dropped alert is worse than a trimmed one.
_DIGEST_MAX_PER_TRACKER = 12
_DIGEST_MAX_TRACKERS = 20


def _group_by_tracker(rows: list[dict[str, str]]) -> dict[str, list[dict[str, str]]]:
    """Group by tracker name, sorted by tracker then by torrent name.

    Case-insensitive, so a lowercase plugin id and a capitalised display name
    order the way a reader expects rather than the way ASCII does.
    """
    grouped: dict[str, list[dict[str, str]]] = {}
    for row in sorted(
        rows, key=lambda r: (r["tracker_name"].casefold(), r["name"].casefold())
    ):
        grouped.setdefault(row["tracker_name"], []).append(row)
    return grouped


def _digest_fields(by_tracker: dict[str, list[dict[str, str]]]) -> dict[str, str]:
    fields: dict[str, str] = {}
    for tracker_name, items in list(by_tracker.items())[:_DIGEST_MAX_TRACKERS]:
        lines = [
            f"• {truncate(item['name'], 70)} — {item['detail']} · {item['status']}"
            for item in items[:_DIGEST_MAX_PER_TRACKER]
        ]
        if len(items) > _DIGEST_MAX_PER_TRACKER:
            lines.append(f"…and {len(items) - _DIGEST_MAX_PER_TRACKER} more")
        fields[f"{tracker_name} ({len(items)})"] = "\n".join(lines)

    hidden = len(by_tracker) - _DIGEST_MAX_TRACKERS
    if hidden > 0:
        fields["…"] = f"and {hidden} more tracker(s)"
    return fields


def _ntfy_endpoint(url: str) -> str:
    """The JSON publish endpoint, with any credentials stripped off.

    ntfy also accepts auth as `?auth=<token>` in the query string, and people
    paste URLs in that form. We send credentials as a header instead, so any
    query string here is at best redundant and at worst a token that would end
    up in an httpx error message. Userinfo (`https://user:pass@host`) goes the
    same way. The path is kept — self-hosted instances live under one.
    """
    parts = urlsplit(url.strip())
    host = parts.hostname or ""
    if parts.port:
        host = f"{host}:{parts.port}"
    scheme = parts.scheme or "https"
    return f"{scheme}://{host}{parts.path}".rstrip("/")


def _icon(severity: Severity) -> str:
    return {Severity.CRITICAL: "🔴", Severity.WARNING: "🟠", Severity.INFO: "🔵"}.get(severity, "⚪")


def _label(ailment: str) -> str:
    return str(ailment).replace("_", " ").title()


__all__ = ["Notifier"]
