"""Aggregate job sources, attach sponsorship status, and cache results."""

from __future__ import annotations

import json
import logging
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import timedelta
from typing import Any

from sqlalchemy import select

from app.config import ADZUNA_COUNTRIES, CACHE_HOURS, COUNTRY_NAMES, PAGE_SIZE, settings
from app.db import session_scope
from app.models import JobCache, utcnow
from app.services.scan import scan_text
from app.services.sponsors import classify_sponsorship, h1b_years_label, signals_for_job
from app.sources.adzuna import fetch_adzuna
from app.sources.arbeitnow import fetch_arbeitnow
from app.sources.hn_hiring import fetch_hn
from app.sources.remotive import fetch_remotive
from app.sources.rss_boards import fetch_boards

logger = logging.getLogger(__name__)

LEVEL_KEYWORDS: dict[str, tuple[str, ...]] = {
    "intern": ("intern", "internship", "trainee", "apprentice"),
    "junior": ("junior", "jr", "entry-level", "entry level", "graduate"),
    "mid": ("mid-level", "mid level", "intermediate"),
    "senior": ("senior", "sr", "lead", "staff", "principal"),
}

_SOURCES = (fetch_adzuna, fetch_arbeitnow, fetch_remotive, fetch_hn, fetch_boards)
_key_locks: dict[str, threading.Lock] = {}
_key_guard = threading.Lock()


def search_jobs(
    *,
    query: str,
    country: str,
    level: str = "",
    sponsored_only: bool = False,
    verified_only: bool = False,
    remote_only: bool = False,
    page: int = 1,
    sort: str = "newest",
) -> dict[str, Any]:
    """Return a page of jobs for one destination, using a six-hour SQLite cache.

    The cache key is the query plus country (and whether Adzuna is configured).
    Level, sponsorship, remote, and sort filters are applied after the cache
    read so they do not trigger extra upstream calls.
    """
    warnings = _warnings_for(country)
    jobs = _cached_or_fetch(query, country, warnings)
    filtered = _filter_jobs(
        jobs,
        level=level,
        sponsored_only=sponsored_only,
        verified_only=verified_only,
        remote_only=remote_only,
        sort=sort,
    )
    page = max(page, 1)
    start = (page - 1) * PAGE_SIZE
    page_jobs = filtered[start : start + PAGE_SIZE]
    return {
        "total": len(filtered),
        "page": page,
        "page_size": PAGE_SIZE,
        "jobs": [_public_job(job) for job in page_jobs],
        "warnings": warnings,
    }


def _warnings_for(country: str) -> list[str]:
    warnings: list[str] = []
    if country in ADZUNA_COUNTRIES and not settings.adzuna_enabled:
        warnings.append(
            "Adzuna listings were skipped because ADZUNA_APP_ID and ADZUNA_APP_KEY are not set."
        )
    if country == "ie":
        warnings.append("Adzuna does not cover Ireland. Other public sources are still searched.")
    if country in {"de", "ie", "ca"}:
        warnings.append(
            "No simple public sponsor register is loaded for this country. Status comes from job text and, where relevant, US H-1B history."
        )
    return warnings


def _cache_key(query: str, country: str) -> str:
    adzuna = "1" if settings.adzuna_enabled else "0"
    return f"{query.strip().lower()}|{country}|adzuna={adzuna}"


def _lock_for(key: str) -> threading.Lock:
    with _key_guard:
        if key not in _key_locks:
            _key_locks[key] = threading.Lock()
        return _key_locks[key]


def _cached_or_fetch(query: str, country: str, warnings: list[str]) -> list[dict[str, Any]]:
    key = _cache_key(query, country)
    with _lock_for(key):
        cached = _read_cache(key)
        if cached is not None:
            return cached
        jobs = _gather(query, country)
        jobs = _dedupe(jobs)
        jobs = [enrich_job(job) for job in jobs]
        _write_cache(key, jobs, warnings)
        return jobs


def _read_cache(key: str) -> list[dict[str, Any]] | None:
    cutoff = utcnow() - timedelta(hours=CACHE_HOURS)
    with session_scope() as db:
        row = db.scalars(select(JobCache).where(JobCache.cache_key == key)).first()
        if row is None or row.created_at < cutoff:
            return None
        try:
            payload = json.loads(row.payload)
        except json.JSONDecodeError:
            return None
    jobs = payload.get("jobs") if isinstance(payload, dict) else None
    if not isinstance(jobs, list):
        return None
    return jobs


def _write_cache(key: str, jobs: list[dict[str, Any]], warnings: list[str]) -> None:
    body = json.dumps({"jobs": jobs, "warnings": warnings})
    with session_scope() as db:
        row = db.scalars(select(JobCache).where(JobCache.cache_key == key)).first()
        if row is None:
            db.add(JobCache(cache_key=key, payload=body, created_at=utcnow()))
        else:
            row.payload = body
            row.created_at = utcnow()


def _gather(query: str, country: str) -> list[dict[str, Any]]:
    jobs: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=len(_SOURCES)) as pool:
        futures = {pool.submit(_safe_source, fn, query, country): fn for fn in _SOURCES}
        for future in as_completed(futures):
            jobs.extend(future.result())
    return jobs


def _safe_source(fn: Any, query: str, country: str) -> list[dict[str, Any]]:
    try:
        result = fn(query, country)
        return result if isinstance(result, list) else []
    except Exception as exc:
        logger.warning("Job source %s failed: %s", getattr(fn, "__name__", fn), exc)
        return []


def _dedupe(jobs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    kept: list[dict[str, Any]] = []
    for job in jobs:
        url = (job.get("url") or "").strip().lower()
        if url:
            key = url
        else:
            key = "|".join(
                [
                    str(job.get("title") or "").lower(),
                    str(job.get("company") or "").lower(),
                    str(job.get("country") or ""),
                ]
            )
        if key in seen:
            continue
        seen.add(key)
        kept.append(job)
    return kept


def enrich_job(job: dict[str, Any]) -> dict[str, Any]:
    """Attach sponsorship_status and evidence. Safe if matching throws."""
    try:
        description = str(job.get("description") or "")
        title = str(job.get("title") or "")
        scanned = scan_text(f"{title}\n{description}")
        hint = scanned.hint
        source_hint = str(job.get("sponsorship_hint") or "unknown")
        if scanned.hint == "no":
            hint = "no"
        elif hint == "unknown" and source_hint == "yes":
            hint = "yes"
        elif hint == "unknown" and job.get("relocation_hint"):
            hint = "yes"
        country = str(job.get("country") or "")
        official, h1b_count = signals_for_job(str(job.get("company") or ""), country)
        status, evidence = classify_sponsorship(
            country=country,
            official_match=official,
            h1b_count=h1b_count,
            scan_hint=hint,
            h1b_years=h1b_years_label(),
        )
        job["sponsorship_hint"] = hint
        job["sponsorship_status"] = status
        job["sponsorship_evidence"] = evidence
        if scanned.hint == "yes" and any(phrase.startswith("relocat") for phrase in scanned.positive):
            job["relocation_hint"] = True
    except Exception as exc:
        logger.warning("Sponsorship enrich failed for %s: %s", job.get("title"), exc)
        job["sponsorship_status"] = "unknown"
        job["sponsorship_evidence"] = "Sponsorship could not be checked."
    return job


def _filter_jobs(
    jobs: list[dict[str, Any]],
    *,
    level: str,
    sponsored_only: bool,
    verified_only: bool,
    remote_only: bool,
    sort: str,
) -> list[dict[str, Any]]:
    level_key = (level or "").strip().lower()
    selected: list[dict[str, Any]] = []
    for job in jobs:
        if not _level_ok(str(job.get("title") or ""), level_key):
            continue
        status = str(job.get("sponsorship_status") or "unknown")
        if verified_only and status != "verified":
            continue
        if sponsored_only and status not in {"verified", "likely"}:
            continue
        if remote_only and not job.get("remote"):
            continue
        selected.append(job)
    if (sort or "newest").lower() == "newest":
        selected.sort(key=lambda job: str(job.get("posted_at") or ""), reverse=True)
    return selected


def _level_ok(title: str, level: str) -> bool:
    if not level:
        return True
    words = LEVEL_KEYWORDS.get(level)
    if not words:
        return True
    import re

    hay = title.lower()
    return any(re.search(rf"\b{re.escape(word)}\b", hay) for word in words)


def _public_job(job: dict[str, Any]) -> dict[str, Any]:
    description = str(job.get("description") or "")
    if len(description) > 500:
        description = description[:500].rstrip() + "…"
    country = str(job.get("country") or "")
    return {
        "id": str(job.get("id") or ""),
        "title": str(job.get("title") or ""),
        "company": str(job.get("company") or ""),
        "country": country,
        "country_name": COUNTRY_NAMES.get(country, country),
        "city": str(job.get("city") or ""),
        "url": str(job.get("url") or ""),
        "source": str(job.get("source") or ""),
        "posted_at": job.get("posted_at"),
        "description": description,
        "salary_text": str(job.get("salary_text") or ""),
        "remote": bool(job.get("remote")),
        "sponsorship_hint": str(job.get("sponsorship_hint") or "unknown"),
        "relocation_hint": bool(job.get("relocation_hint")),
        "sponsorship_status": str(job.get("sponsorship_status") or "unknown"),
        "sponsorship_evidence": str(job.get("sponsorship_evidence") or ""),
    }
