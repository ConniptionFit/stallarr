"""Request-level protections: cross-site and rebinding checks, security headers,
login throttling and an audit trail.

All of it is in one middleware so a new route cannot forget it.
"""

from __future__ import annotations

import ipaddress
import logging
import time
from urllib.parse import urlsplit

from fastapi import Request
from fastapi.responses import JSONResponse, Response

log = logging.getLogger("stallarr.audit")

STATE_CHANGING = {"POST", "PUT", "PATCH", "DELETE"}

#: Failed logins from one source before it is refused, and for how long.
MAX_FAILURES = 10
LOCKOUT_SECONDS = 300
FAILURE_WINDOW = 600

CSP = "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'"
#: Swagger UI loads its bundle from a CDN and runs an inline bootstrap script.
DOCS_CSP = (
    "default-src 'self' https://cdn.jsdelivr.net; "
    "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
    "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
    "img-src 'self' data: https://fastapi.tiangolo.com; frame-ancestors 'none'"
)


class LoginThrottle:
    """Failed-login counter per source, in memory.

    A restart forgets it, which is fine: it exists to slow guessing, and a
    restart is not something a remote guesser can cause.
    """

    def __init__(self) -> None:
        self._failures: dict[str, list[float]] = {}
        self._locked_until: dict[str, float] = {}

    def retry_after(self, source: str) -> int:
        remaining = self._locked_until.get(source, 0.0) - time.monotonic()
        return int(remaining) + 1 if remaining > 0 else 0

    def failed(self, source: str) -> None:
        now = time.monotonic()
        recent = [t for t in self._failures.get(source, []) if now - t < FAILURE_WINDOW]
        recent.append(now)
        self._failures[source] = recent
        if len(recent) >= MAX_FAILURES:
            self._locked_until[source] = now + LOCKOUT_SECONDS
            self._failures[source] = []

    def succeeded(self, source: str) -> None:
        self._failures.pop(source, None)
        self._locked_until.pop(source, None)

    def reset(self) -> None:
        self._failures.clear()
        self._locked_until.clear()


throttle = LoginThrottle()


def client_address(request: Request, web_cfg) -> str:
    """The caller's address. X-Forwarded-For is believed only from a configured
    proxy; otherwise anyone could pick the address they are throttled under."""
    peer = request.client.host if request.client else "unknown"
    if peer in (web_cfg.trusted_proxies or []):
        forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
        if forwarded:
            return forwarded
    return peer


def _host_only(value: str) -> str:
    value = value.strip().lower()
    if not value:
        return ""
    try:
        return urlsplit(value if "//" in value else f"//{value}").hostname or ""
    except ValueError:
        return ""


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def host_allowed(host_header: str, web_cfg) -> bool:
    """Is this Host one the instance is meant to be reached on?

    IP addresses and single-label names (`localhost`, a container name) are
    always fine: a DNS rebinding page has to use a name it controls, and that
    has dots. Anything else must be the base URL's host or listed.
    """
    host = _host_only(host_header)
    if not host or _is_ip(host) or "." not in host:
        return True
    allowed = {_host_only(web_cfg.base_url)} | {_host_only(h) for h in web_cfg.allowed_hosts}
    return host in allowed


def cross_site(request: Request, web_cfg) -> bool:
    """A state-changing request a different site's page sent."""
    fetch_site = request.headers.get("sec-fetch-site", "").lower()
    if fetch_site == "cross-site":
        return True
    origin = request.headers.get("origin")
    if not origin or origin == "null":
        return origin == "null"
    origin_host = urlsplit(origin).netloc.lower()
    candidates = {
        request.headers.get("host", "").lower(),
        request.headers.get("x-forwarded-host", "").split(",")[0].strip().lower(),
        urlsplit(web_cfg.base_url).netloc.lower() if web_cfg.base_url else "",
    }
    candidates |= {h.lower() for h in web_cfg.allowed_hosts}
    return origin_host not in candidates - {""}


def install(app) -> None:
    from .routes import _authenticated, auth_required

    @app.middleware("http")
    async def guard(request: Request, call_next):
        service = getattr(request.app.state, "service", None)
        web_cfg = service.cfg.web if service is not None else None
        path = request.url.path
        guarded = web_cfg is not None and auth_required(web_cfg)

        if web_cfg is not None:
            # Rebinding only matters when nothing else guards the instance: with
            # a password or SSO the session cookie is not sent to a rebound name.
            if not guarded and not host_allowed(request.headers.get("host", ""), web_cfg):
                return JSONResponse({"detail": "unexpected Host header"}, status_code=400)
            if request.method in STATE_CHANGING and cross_site(request, web_cfg):
                return JSONResponse({"detail": "cross-site request refused"}, status_code=403)

        response: Response = await call_next(request)

        if path == "/" or path.startswith("/static"):
            # The files carry no version in their names. Revalidating each time
            # (cheap, they have ETags) keeps a browser from running the old
            # script against the new API after an update.
            response.headers.setdefault("Cache-Control", "no-cache")
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault(
            "Content-Security-Policy", DOCS_CSP if path == "/api/docs" else CSP
        )

        if web_cfg is not None and request.method in STATE_CHANGING and path.startswith("/api"):
            subject = _authenticated(request, web_cfg) if guarded else "open"
            log.info(
                "%s %s -> %s subject=%s from=%s",
                request.method,
                path,
                response.status_code,
                subject or "anonymous",
                client_address(request, web_cfg),
            )
        return response
