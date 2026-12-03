"""Arbeitnow public job board API (Germany and wider Europe)."""

from __future__ import annotations

import logging
from typing import Any

from app.services.net import client
from app.sources.common import (
    fits_country,
    iso_from_timestamp,
    make_job,
    matches_query,
    strip_html,
    text_mentions_relocation,
)

logger = logging.getLogger(__name__)

API_URL = "https://www.arbeitnow.com/api/job-board-api"
MAX_PAGES = 2


def fetch_arbeitnow(query: str, country: str) -> list[dict[str, Any]]:
    """Fetch Arbeitnow jobs and keep rows relevant to the destination.

    Jobs flagged for visa sponsorship or relocation are kept with a positive
    hint. Other rows are still returned when they match the query and country,
    with whatever hint the text supports. Never raises.
    """
    jobs: list[dict[str, Any]] = []
    try:
        with client() as http:
            for page in range(1, MAX_PAGES + 1):
                response = http.get(API_URL, params={"page": page})
                response.raise_for_status()
                payload = response.json()
                rows = payload.get("data") or []
                if not rows:
                    break
                for item in rows:
                    job = _normalize(item, query, country)
                    if job:
                        jobs.append(job)
    except Exception as exc:
        logger.warning("Arbeitnow failed: %s", exc)
        return []
    return jobs


def _visa_flag(item: dict[str, Any]) -> bool:
    if item.get("visa_sponsorship") is True:
        return True
    tags = item.get("tags") or []
    blob = " ".join(str(tag) for tag in tags).lower()
    return "visa" in blob or "relocation" in blob or "sponsor" in blob


def _normalize(item: dict[str, Any], query: str, country: str) -> dict[str, Any] | None:
    title = str(item.get("title") or "").strip()
    company = str(item.get("company_name") or "").strip()
    location = str(item.get("location") or "").strip()
    description = strip_html(str(item.get("description") or ""))
    remote = bool(item.get("remote")) or "remote" in f"{title} {location}".lower()
    if not title:
        return None
    hay = f"{title} {company} {description}"
    if query and not matches_query(hay, query):
        return None
    if country and not fits_country(f"{title} {location}", country, remote=remote):
        return None
    visa = _visa_flag(item)
    relocation = text_mentions_relocation(f"{title} {description} {location}") or visa
    hint = "yes" if visa or relocation else "unknown"
    return make_job(
        title=title,
        company=company,
        country=country,
        city=location,
        url=str(item.get("url") or ""),
        source="Arbeitnow",
        posted_at=iso_from_timestamp(item.get("created_at")),
        description=description,
        salary_text="",
        remote=remote,
        sponsorship_hint=hint,
        relocation_hint=relocation,
    )
