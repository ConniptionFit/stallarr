"""FastAPI application factory and lifespan wiring."""

from __future__ import annotations

import hmac
import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles

from . import __version__
from . import config as config_module
from .logging_setup import setup as setup_logging
from .service import StallarrService
from .web import security
from .web.metrics import render as render_metrics
from .web.routes import build_router, require_auth

log = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).parent / "web" / "static"


@asynccontextmanager
async def lifespan(app: FastAPI):
    cfg = config_module.load()
    setup_logging(cfg.log_level)
    log.info("stallarr starting (data dir: %s)", config_module.DATA_DIR)

    service = StallarrService(cfg)
    app.state.service = service
    await service.start()
    try:
        yield
    finally:
        log.info("stallarr shutting down")
        await service.stop()


def create_app() -> FastAPI:
    app = FastAPI(
        title="stallarr",
        description="Torrent health monitor and auto-recovery",
        version=__version__,
        lifespan=lifespan,
        # Served by hand below instead. FastAPI mounts its built-in docs outside
        # the router, so `docs_url=` here would leave the schema and the "try it
        # out" console readable without the password that guards everything else.
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    app.include_router(build_router())
    security.install(app)

    @app.get("/api/openapi.json", include_in_schema=False, dependencies=[Depends(require_auth)])
    async def openapi_schema() -> dict:
        return app.openapi()

    @app.get("/api/docs", include_in_schema=False, dependencies=[Depends(require_auth)])
    async def swagger_ui() -> HTMLResponse:
        return get_swagger_ui_html(openapi_url="/api/openapi.json", title="stallarr API")

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

        @app.get("/", include_in_schema=False)
        async def index() -> FileResponse:
            return FileResponse(STATIC_DIR / "index.html")

    @app.get("/metrics", include_in_schema=False)
    async def metrics(request: Request) -> Response:
        service: StallarrService = app.state.service
        # Checked per request, not at startup: the setting is editable in the
        # UI and a reload must be able to close this endpoint again.
        if not service.cfg.web.metrics_enabled:
            raise HTTPException(status_code=404, detail="metrics are not enabled")
        token = service.cfg.web.metrics_token
        if token:
            supplied = request.headers.get("authorization", "")
            expected = f"Bearer {token}"
            if not hmac.compare_digest(supplied.encode("utf-8"), expected.encode("utf-8")):
                raise HTTPException(status_code=401, detail="metrics token required")
        body = await render_metrics(service)
        return Response(body, media_type="text/plain; version=0.0.4; charset=utf-8")

    @app.get("/health", include_in_schema=False)
    async def health(response: Response) -> dict:
        """starting, ok or degraded (K-09).

        503 only for what a restart fixes: the scan task has died, or no scan
        has finished in three intervals. qBittorrent being down is `degraded`
        and still 200: restarting stallarr does not bring it back.
        """
        service: StallarrService = app.state.service
        finished = service.last_scan.finished_at
        age = round(time.time() - finished) if finished else None
        connected = bool(service.client_status.get("connected"))
        task = getattr(service, "_task", None)
        interval = max(service.cfg.scan_interval_minutes, 1) * 60
        dead = bool(service.ready and task is not None and task.done())
        stale = bool(service.ready and age is not None and age > 3 * interval)
        if not service.ready or not finished:
            state = "starting"
        elif dead or stale:
            state = "unhealthy"
            response.status_code = 503
        elif not connected:
            state = "degraded"
        else:
            state = "ok"
        return {
            "status": state,
            "client_connected": connected,
            "last_scan_at": finished,
            "last_scan_age_seconds": age,
        }

    return app


app = create_app()
