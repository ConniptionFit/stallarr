# Security policy

## Reporting a vulnerability

Please report it privately through GitHub: **Security, Report a vulnerability**
on <https://github.com/ConniptionFit/stallarr>. Do not open a public issue for
anything that exposes credentials or lets a request reach the API without signing
in. Expect an acknowledgement within a few days.

## What to know

- `config.json` holds every credential (tracker keys, qBittorrent, notification
  tokens). Keep it at mode 0600 and out of backups you share.
- With no password and no OIDC, anyone who can reach the port has the whole API.
  The dashboard shows a banner until one is set.
- Behind a reverse proxy, set `web.trusted_proxies` so the login throttle sees the
  real client address.
