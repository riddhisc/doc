"""FastAPI application: CORS, health, jobs, sponsor check, and scanner."""

from __future__ import annotations

import logging
import threading
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

from apscheduler.schedulers.background import BackgroundScheduler
from fastapi import FastAPI, Query
from fastapi.middleware.cors import CORSMiddleware

from app.config import canonical_country, settings
from app.db import init_db
from app.schemas import HealthResponse, JobsResponse, ScanRequest, ScanResponse, SponsorCheckResponse
from app.services.jobs import search_jobs
from app.services.scan import scan_text
from app.services.sponsors import check_company, reload_index, safe_refresh

logger = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

_scheduler: BackgroundScheduler | None = None


def _prepare() -> None:
    """Create tables, load any stored sponsors, and refresh in the background."""
    init_db()
    try:
        count = reload_index()
        logger.info("Startup loaded %s sponsor rows", count)
    except Exception as exc:
        logger.warning("Startup sponsor load failed: %s", exc)
    threading.Thread(target=safe_refresh, name="sponsor-refresh", daemon=True).start()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Start the weekly sponsor refresh without blocking requests on failure."""
    global _scheduler
    _prepare()
    scheduler = BackgroundScheduler(daemon=True)
    scheduler.add_job(
        safe_refresh,
        "interval",
        weeks=1,
        id="sponsor-refresh",
        next_run_time=datetime.now(timezone.utc) + timedelta(weeks=1),
    )
    scheduler.start()
    _scheduler = scheduler
    try:
        yield
    finally:
        scheduler.shutdown(wait=False)


app = FastAPI(title="Relocate.Jobs API", version="1.0.0", lifespan=lifespan)

if settings.frontend_origin == "*":
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["*"],
    )
else:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            settings.frontend_origin,
            "http://localhost",
            "http://127.0.0.1",
        ],
        allow_origin_regex=r"https?://(localhost|127\.0\.0\.1)(:\d+)?$",
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["*"],
    )


@app.get("/")
def root() -> dict[str, str]:
    """Point browsers at health and the interactive docs."""
    return {"service": "Relocate.Jobs API", "health": "/api/health", "docs": "/docs"}


@app.get("/api/health", response_model=HealthResponse)
def health() -> HealthResponse:
    """Liveness check that does not call job boards."""
    return HealthResponse(status="ok", service="relocate-jobs")


@app.get("/api/jobs", response_model=JobsResponse)
def jobs(
    q: str = Query(default="", max_length=200),
    country: str = Query(default=""),
    level: str = Query(default=""),
    sponsored_only: bool = Query(default=False),
    remote: bool = Query(default=False),
    page: int = Query(default=1, ge=1),
    verified_only: bool = Query(default=False),
    sort: str = Query(default="newest"),
) -> JobsResponse:
    """Search public job sources and attach a sponsorship status to each role."""
    code = canonical_country(country) or "gb"
    if code not in {"gb", "us", "de", "nl", "ie", "ca"}:
        code = "gb"
    payload = search_jobs(
        query=q,
        country=code,
        level=level,
        sponsored_only=sponsored_only,
        verified_only=verified_only,
        remote_only=remote,
        page=page,
        sort=sort,
    )
    return JobsResponse(**payload)


@app.get("/api/sponsor-check", response_model=SponsorCheckResponse)
def sponsor_check(
    company: str = Query(default="", max_length=200),
    country: str = Query(default=""),
) -> SponsorCheckResponse:
    """Match a company against loaded sponsor registers."""
    code = canonical_country(country)
    if code not in {"gb", "us", "de", "nl", "ie", "ca"}:
        code = ""
    payload = check_company(company, code or None)
    return SponsorCheckResponse(**payload)


@app.post("/api/scan", response_model=ScanResponse)
def scan(body: ScanRequest) -> ScanResponse:
    """Scan a job description for sponsorship and relocation phrases."""
    result = scan_text(body.text)
    return ScanResponse(**result.as_dict())
