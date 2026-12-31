"""FastAPI application: REST API, health check and the web page.

:func:`create_app` builds an app bound to one SQLite file. The store is opened
and the background :class:`~pulseboard.scheduler.Scheduler` is started in the
app lifespan, and both are shut down when the app stops.

Every error response is JSON with a ``detail`` field. Validation errors (422)
carry a readable ``detail`` string plus the raw pydantic ``errors`` list.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from pulseboard.scheduler import DEFAULT_TICK_SECONDS, Scheduler
from pulseboard.schemas import (
    CheckOut,
    IncidentOut,
    MonitorCreate,
    MonitorOut,
    SummaryOut,
)
from pulseboard.store import DuplicateNameError, Store

logger = logging.getLogger(__name__)

DEFAULT_DB_PATH = "pulseboard.db"
STATIC_DIR = Path(__file__).parent / "static"

_FALLBACK_PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Pulseboard</title></head>
<body><h1>Pulseboard</h1><p>The web page is not installed.</p></body></html>
"""


def _format_validation_errors(errors: list[dict[str, Any]]) -> str:
    """Turn pydantic errors into one readable sentence for the UI."""
    messages = []
    for error in errors:
        loc = [str(part) for part in error.get("loc", ()) if part not in ("body",)]
        field = ".".join(loc)
        msg = str(error.get("msg", "invalid value"))
        messages.append(f"{field}: {msg}" if field else msg)
    return "; ".join(messages) or "Invalid request"


def _install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(StarletteHTTPException)
    async def _http_error(request: Request, exc: StarletteHTTPException) -> Response:
        return JSONResponse(
            {"detail": exc.detail}, status_code=exc.status_code, headers=exc.headers
        )

    @app.exception_handler(RequestValidationError)
    async def _validation_error(request: Request, exc: RequestValidationError) -> Response:
        errors = jsonable_encoder(exc.errors())
        return JSONResponse(
            {"detail": _format_validation_errors(errors), "errors": errors},
            status_code=422,
        )

    @app.exception_handler(Exception)
    async def _unexpected_error(request: Request, exc: Exception) -> Response:
        logger.exception("unhandled error for %s %s", request.method, request.url.path)
        return JSONResponse({"detail": "Internal server error"}, status_code=500)


def create_app(
    db_path: str | Path = DEFAULT_DB_PATH,
    *,
    run_scheduler: bool = True,
    tick_seconds: float = DEFAULT_TICK_SECONDS,
) -> FastAPI:
    """Build the Pulseboard app for the given SQLite file.

    ``run_scheduler=False`` serves the API without background checks (tests).
    """

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        store = Store(db_path)
        scheduler = Scheduler(store, tick_seconds=tick_seconds)
        app.state.store = store
        app.state.scheduler = scheduler
        try:
            if run_scheduler:
                await scheduler.start()
            yield
        finally:
            await scheduler.stop()
            store.close()

    app = FastAPI(title="Pulseboard", version="0.1.0", lifespan=lifespan)
    _install_error_handlers(app)

    def store_of(request: Request) -> Store:
        return request.app.state.store

    def wake(request: Request) -> None:
        request.app.state.scheduler.wake()

    def forget(request: Request, monitor_id: int) -> None:
        request.app.state.scheduler.forget(monitor_id)

    def require_monitor(store: Store, monitor_id: int) -> dict[str, Any]:
        monitor = store.get_monitor(monitor_id)
        if monitor is None:
            raise HTTPException(status_code=404, detail=f"Monitor {monitor_id} not found")
        return monitor

    # -- health / page ---------------------------------------------------

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/", include_in_schema=False)
    async def index() -> Response:
        page = STATIC_DIR / "index.html"
        if page.is_file():
            return FileResponse(page, media_type="text/html")
        return HTMLResponse(_FALLBACK_PAGE)

    if STATIC_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    # -- monitors --------------------------------------------------------

    @app.post("/api/monitors", status_code=201, response_model=MonitorOut)
    async def create_monitor(body: MonitorCreate, request: Request) -> dict[str, Any]:
        try:
            monitor = store_of(request).create_monitor(
                name=body.name,
                url=body.url,
                interval_seconds=body.interval_seconds,
                timeout_seconds=body.timeout_seconds,
            )
        except DuplicateNameError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        wake(request)
        return monitor

    @app.get("/api/monitors", response_model=list[MonitorOut])
    async def list_monitors(request: Request) -> list[dict[str, Any]]:
        return store_of(request).list_monitors()

    @app.get("/api/monitors/{monitor_id}", response_model=MonitorOut)
    async def get_monitor(monitor_id: int, request: Request) -> dict[str, Any]:
        return require_monitor(store_of(request), monitor_id)

    @app.delete("/api/monitors/{monitor_id}", status_code=204)
    async def delete_monitor(monitor_id: int, request: Request) -> Response:
        if not store_of(request).delete_monitor(monitor_id):
            raise HTTPException(status_code=404, detail=f"Monitor {monitor_id} not found")
        return Response(status_code=204)

    @app.post("/api/monitors/{monitor_id}/pause", response_model=MonitorOut)
    async def pause_monitor(monitor_id: int, request: Request) -> dict[str, Any]:
        monitor = store_of(request).set_paused(monitor_id, True)
        if monitor is None:
            raise HTTPException(status_code=404, detail=f"Monitor {monitor_id} not found")
        forget(request, monitor_id)
        return monitor

    @app.post("/api/monitors/{monitor_id}/resume", response_model=MonitorOut)
    async def resume_monitor(monitor_id: int, request: Request) -> dict[str, Any]:
        monitor = store_of(request).set_paused(monitor_id, False)
        if monitor is None:
            raise HTTPException(status_code=404, detail=f"Monitor {monitor_id} not found")
        forget(request, monitor_id)
        wake(request)
        return monitor

    @app.get("/api/monitors/{monitor_id}/checks", response_model=list[CheckOut])
    async def list_checks(
        monitor_id: int,
        request: Request,
        limit: int = Query(default=50, ge=1, le=100),
    ) -> list[dict[str, Any]]:
        store = store_of(request)
        require_monitor(store, monitor_id)
        return store.list_checks(monitor_id, limit=limit)

    # -- incidents / summary --------------------------------------------

    @app.get("/api/incidents", response_model=list[IncidentOut])
    async def list_incidents(
        request: Request, open_only: bool = Query(default=False, alias="open")
    ) -> list[dict[str, Any]]:
        return store_of(request).list_incidents(open_only=open_only)

    @app.get("/api/summary", response_model=SummaryOut)
    async def summary(request: Request) -> dict[str, int]:
        return store_of(request).summary()

    return app
