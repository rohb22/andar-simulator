"""FastAPI entry point for the ANDAR simulator backend (docs/api.md).

Routers are mounted under **no** path prefix: every path is exactly the one in
`docs/api.md`. This module owns the shared error-envelope handlers, so no route
ever returns FastAPI's default `{"detail": ...}` body.

Run from the repo root::

    .venv\\Scripts\\python.exe -m uvicorn app.main:app --app-dir backend
"""

import logging
import os
from contextlib import asynccontextmanager
from functools import lru_cache
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

from app import config as cfg
from app.api import demand as demand_api
from app.api import edits as edits_api
from app.api import intersection as intersection_api
from app.api import jobs as jobs_api
from app.api import network as network_api
from app.api import phases as phases_api
from app.api import play as play_api
from app.api import projects as projects_api
from app.api import results as results_api
from app.jobs import runner as job_runner
from app.models.errors import (
    CODE_INTERNAL,
    CODE_NOT_FOUND,
    CODE_VALIDATION,
    MESSAGE_INVALID_BODY,
    MESSAGE_UNEXPECTED,
    error_response,
)
from app.sim.binaries import sumo_version

logger = logging.getLogger(__name__)


# --- Shared error handlers (docs/api.md "Error envelope") -------------------


def _validation_details(exc: RequestValidationError) -> list[str]:
    """Render pydantic's error list as `locations`, e.g. ``"body.bbox.min_lat: ..."``."""
    details: list[str] = []
    for err in exc.errors():
        loc = ".".join(str(part) for part in err.get("loc", ()))
        msg = str(err.get("msg", "invalid value"))
        details.append(f"{loc}: {msg}" if loc else msg)
    return details


async def request_validation_handler(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    """`RequestValidationError` -> 400 VALIDATION (never FastAPI's default 422)."""
    return error_response(
        400, CODE_VALIDATION, MESSAGE_INVALID_BODY, _validation_details(exc)
    )


async def http_exception_handler(
    request: Request, exc: StarletteHTTPException
) -> JSONResponse:
    """`HTTPException` keeps its status; its detail becomes the envelope message.

    400 -> VALIDATION, 404 -> NOT_FOUND (the common `raise HTTPException(...)`
    cases); endpoint-specific codes (PRECONDITION, JOB_RUNNING, SUMO_FAILED,
    OVERPASS_FAILED, ...) are raised via `error_response` by the endpoints.
    """
    if exc.status_code == 400:
        code = CODE_VALIDATION
    elif exc.status_code == 404:
        code = CODE_NOT_FOUND
    else:
        code = CODE_INTERNAL
    return error_response(exc.status_code, code, str(exc.detail))


async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Catch-all -> 503 INTERNAL, with the traceback in the log and never the body."""
    logger.error(
        "unhandled error on %s %s", request.method, request.url.path, exc_info=exc
    )
    return error_response(503, CODE_INTERNAL, MESSAGE_UNEXPECTED)


# --- App --------------------------------------------------------------------

# Single allowed browser origin; "*" is the documented default for the free
# deployment (docs/api.md, AGENTS §11). No cookies: allow_credentials stays off.
CORS_ORIGIN = os.environ.get("API_CORS_ORIGIN", "*").strip() or "*"


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Start the job pool and close it on shutdown (Phase 3 Task 3.7).

    `job_runner.startup()` also marks jobs a previous process left ``running`` as
    failed ("interrupted by restart"), which is the contract's restart rule and
    what keeps a project from being blocked by a thread that no longer exists.
    """
    job_runner.startup()
    try:
        yield
    finally:
        job_runner.shutdown()


app = FastAPI(
    title="ANDAR Simulator API",
    version="0.1.0",
    description="Traffic simulation and scheme recommender for city intersections.",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[CORS_ORIGIN],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.add_exception_handler(RequestValidationError, request_validation_handler)
app.add_exception_handler(StarletteHTTPException, http_exception_handler)
app.add_exception_handler(Exception, unhandled_exception_handler)


# --- Health -----------------------------------------------------------------


@lru_cache(maxsize=1)
def _sumo_version() -> str:
    """Cache the `sumo --version` probe: it spawns a process and never changes."""
    return sumo_version()


def cpu_workers() -> int:
    """Effective SUMO worker count (AGENTS §11: detect CPUs, never exceed them)."""
    cpus = os.cpu_count() or 1
    return max(1, min(cpus - 1, cfg.MAX_WORKERS))


class HealthResponse(BaseModel):
    status: str
    sumo_version: str
    cpu_workers: int
    profile: str


@app.get("/health", response_model=HealthResponse, tags=["meta"])
def health() -> HealthResponse:
    """Liveness probe plus the SUMO/profile facts the frontend shows (docs/api.md)."""
    return HealthResponse(
        status="ok",
        sumo_version=_sumo_version(),
        cpu_workers=cpu_workers(),
        profile=cfg.PROFILE,
    )


# Routers are added with `app.include_router(<module>.router)` — no path prefix,
# so every route is exactly the path in docs/api.md.
app.include_router(projects_api.router)
app.include_router(network_api.router)
app.include_router(phases_api.router)
app.include_router(edits_api.router)
app.include_router(intersection_api.router)
app.include_router(demand_api.router)
# Jobs (simulate/optimize/polling); results/plans read what a finished job stored.
app.include_router(jobs_api.router)
app.include_router(results_api.router)
# Local desktop only: open the SUMO GUI for a stored period plan.
app.include_router(play_api.router)

# --- Optional same-origin frontend (installed desktop app) ------------------
# The cloud deployment serves the built frontend from Cloudflare Pages and leaves
# this off. The local launcher sets ANDAR_SERVE_FRONTEND=1 so one localhost
# process serves both the API and the React build, with no CORS or second server.


class SPAStaticFiles(StaticFiles):
    """Static files with a BrowserRouter fallback for unknown app routes."""

    async def get_response(self, path: str, scope):
        try:
            return await super().get_response(path, scope)
        except StarletteHTTPException as exc:
            # A missing asset still 404s; a route like /p/<id> gets index.html.
            if exc.status_code == 404 and Path(path).suffix == "":
                return await super().get_response("index.html", scope)
            raise


_FRONTEND_DIST = os.environ.get(
    "ANDAR_FRONTEND_DIST", str(cfg.REPO_ROOT / "frontend" / "dist")
)
if os.environ.get("ANDAR_SERVE_FRONTEND", "").strip() == "1":
    _dist_path = Path(_FRONTEND_DIST)
    if not (_dist_path / "index.html").is_file():
        raise RuntimeError(
            f"ANDAR_SERVE_FRONTEND=1 but no frontend build was found at "
            f"{_dist_path!s} (run `npm run build` in frontend/ or set "
            f"ANDAR_FRONTEND_DIST)"
        )
    app.mount(
        "/",
        SPAStaticFiles(directory=_dist_path, html=True),
        name="frontend",
    )

