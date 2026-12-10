# Changelog

All notable changes. Versions follow `stallarr/__init__.py`; there are no tagged
releases yet, so a git commit is the version marker.

## Unreleased (December 2026 review fixes)

### Safety
- Deletion rails: soak measured from the first continuous "unregistered", lookup verdicts confirmed again against a control lookup, per-scan cap, dry run.
- qBittorrent request shapes verified against 4.6.7, 5.1.4, 5.2.3 and 5.3.1 (a fake server enforces each contract).
- Repairs hold, and an alert goes out, while qBittorrent reports no connection.

### Security
- Passwords are stored as scrypt hashes. **Every session is signed out once** after upgrade.
- Per-source login throttle, Host and cross-site Origin checks, CSP and other security headers, `/metrics` bearer token, audit log.
- Secrets are redacted from logs, history and error text by name and by value.
- Config saves carry a revision; a stale tab gets HTTP 409 instead of overwriting.

### Behaviour
- Tracker lookups are reused for an hour and capped per tracker per scan; qBittorrent 5.1+ lists trackers in one request; dashboard views share one torrent list refreshed at most every 60 s.
- Alerts are grouped above five per tracker and ailment, sent from a background task, and de-duplicated only after a successful send.
- Ratio builder: blank category refuses, moved grabs still count against the disk budget, browses are rate-floored in sqlite, freeleech filtered on the server, stale listings refused, grabs confirmed.
- Prowlarr: probe verdicts cached for 7 days, new trackers are enabled only if you opt in, trackers that left Prowlarr are reported, unmatched announce hosts are listed.
- `/health` reports `starting`, `ok`, `degraded` or `unhealthy` (503).

### Interface
- Tabs are in the URL, keyboard operable and announced; in-page confirmations; connection chip; tables are not rebuilt under the pointer; labels bound to inputs.
- Higher contrast, visible focus, shapes as well as colours for severity, reduced motion respected.

### Packaging
- Hashed dependency lock (`requirements.lock`), `.dockerignore`, hardened compose example, `python -m stallarr backup <dir>`.
