"""Remotive and Remote OK feeds, filtered for India-open or worldwide remote roles."""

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

REMOTIVE_URL = "https://remotive.com/api/remote-jobs"
REMOTEOK_URL = "https://remoteok.com/api"
MAX_JOBS = 40


def fetch_remotive(query: str, country: str) -> list[dict[str, Any]]:
    """Fetch Remotive and Remote OK. Each feed fails independently."""
    jobs: list[dict[str, Any]] = []
    jobs.extend(_remotive(query, country))
    jobs.extend(_remoteok(query, country))
    return jobs


def _open_to_india(candidate_location: str, country: str, remote: bool) -> bool:
    """Keep roles a candidate in India can actually apply to."""
    return fits_country(candidate_location, country, remote=remote)


def _remotive(query: str, country: str) -> list[dict[str, Any]]:
    jobs: list[dict[str, Any]] = []
    try:
        with client() as http:
            params = {"search": query} if query else None
            response = http.get(REMOTIVE_URL, params=params)
            response.raise_for_status()
            payload = response.json()
        for item in payload.get("jobs") or []:
            title = str(item.get("title") or "").strip()
            company = str(item.get("company_name") or "").strip()
            location = str(item.get("candidate_required_location") or "").strip()
            description = strip_html(str(item.get("description") or ""))
            if not title:
                continue
            if query and not matches_query(f"{title} {company} {description}", query):
                continue
            if not _open_to_india(location, country, remote=True):
                continue
            blob = f"{title} {description} {location}"
            jobs.append(
                make_job(
                    title=title,
                    company=company,
                    country=country,
                    city=location,
                    url=str(item.get("url") or ""),
                    source="Remotive",
                    posted_at=iso_from_timestamp(item.get("publication_date")),
                    description=description,
                    salary_text=str(item.get("salary") or ""),
                    remote=True,
                    sponsorship_hint="yes" if text_mentions_relocation(blob) or "visa" in blob.lower() else "unknown",
                    relocation_hint=text_mentions_relocation(blob),
                )
            )
            if len(jobs) >= MAX_JOBS:
                break
    except Exception as exc:
        logger.warning("Remotive failed: %s", exc)
        return []
    return jobs


def _remoteok(query: str, country: str) -> list[dict[str, Any]]:
    jobs: list[dict[str, Any]] = []
    try:
        with client() as http:
            response = http.get(REMOTEOK_URL)
            response.raise_for_status()
            payload = response.json()
        if not isinstance(payload, list):
            return []
        for item in payload:
            if not isinstance(item, dict) or not item.get("position"):
                continue
            title = str(item.get("position") or "").strip()
            company = str(item.get("company") or "").strip()
            location = str(item.get("location") or "").strip()
            description = strip_html(str(item.get("description") or ""))
            tags = " ".join(str(tag) for tag in (item.get("tags") or []))
            blob = f"{title} {company} {location} {tags} {description}"
            if query and not matches_query(blob, query):
                continue
            if not _open_to_india(f"{location} {tags}", country, remote=True):
                continue
            jobs.append(
                make_job(
                    title=title,
                    company=company,
                    country=country,
                    city=location or "Remote",
                    url=str(item.get("url") or item.get("apply_url") or ""),
                    source="Remote OK",
                    posted_at=iso_from_timestamp(item.get("epoch") or item.get("date")),
                    description=description,
                    salary_text=str(item.get("salary") or ""),
                    remote=True,
                    sponsorship_hint="yes" if text_mentions_relocation(blob) or "visa" in blob.lower() else "unknown",
                    relocation_hint=text_mentions_relocation(blob),
                )
            )
            if len(jobs) >= MAX_JOBS:
                break
    except Exception as exc:
        logger.warning("Remote OK failed: %s", exc)
        return []
    return jobs
