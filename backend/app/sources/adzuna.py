"""Adzuna job search. Returns an empty list when API keys are missing."""

from __future__ import annotations

import logging
from typing import Any

from app.config import ADZUNA_COUNTRIES, settings
from app.services.net import client
from app.sources.common import fits_country, iso_from_timestamp, make_job, strip_html, text_mentions_relocation

logger = logging.getLogger(__name__)

API_ROOT = "https://api.adzuna.com/v1/api/jobs"
MAX_PAGES = 2
PAGE_SIZE = 20


def fetch_adzuna(query: str, country: str) -> list[dict[str, Any]]:
    """Search Adzuna for one country. Never raises; logs and returns [] on failure.

    Adzuna covers gb, us, de, nl, and ca. Ireland is not requested.
    """
    if country not in ADZUNA_COUNTRIES:
        return []
    if not settings.adzuna_enabled:
        logger.info("Adzuna keys missing; skipping Adzuna for %s", country)
        return []

    jobs: list[dict[str, Any]] = []
    try:
        with client() as http:
            for page in range(1, MAX_PAGES + 1):
                url = f"{API_ROOT}/{country}/search/{page}"
                response = http.get(
                    url,
                    params={
                        "app_id": settings.adzuna_app_id,
                        "app_key": settings.adzuna_app_key,
                        "results_per_page": PAGE_SIZE,
                        "what": query or "software",
                        "content-type": "application/json",
                    },
                )
                response.raise_for_status()
                payload = response.json()
                results = payload.get("results") or []
                if not results:
                    break
                for item in results:
                    job = _normalize(item, country)
                    if job:
                        jobs.append(job)
                if len(results) < PAGE_SIZE:
                    break
    except Exception as exc:
        logger.warning("Adzuna failed for %s: %s", country, exc)
        return []
    return jobs


def _salary(item: dict[str, Any]) -> str:
    low = item.get("salary_min")
    high = item.get("salary_max")
    try:
        if low and high:
            return f"{int(float(low))}-{int(float(high))}"
        if low:
            return str(int(float(low)))
        if high:
            return str(int(float(high)))
    except (TypeError, ValueError):
        return ""
    return ""


def _normalize(item: dict[str, Any], country: str) -> dict[str, Any] | None:
    title = str(item.get("title") or "").strip()
    company = ""
    company_obj = item.get("company") or {}
    if isinstance(company_obj, dict):
        company = str(company_obj.get("display_name") or "")
    location = item.get("location") or {}
    city = ""
    if isinstance(location, dict):
        city = str(location.get("display_name") or "")
    description = strip_html(str(item.get("description") or ""))
    blob = f"{title} {city} {description}"
    remote = "remote" in blob.lower()
    if not title:
        return None
    if not fits_country(f"{title} {city}", country, remote=remote) and country:
        # Adzuna already scoped the country, so keep the row when the location
        # string is odd but the API was queried for that country.
        pass
    hint = "unknown"
    if text_mentions_relocation(blob) or "visa" in blob.lower() or "sponsor" in blob.lower():
        hint = "yes"
    return make_job(
        title=title,
        company=company,
        country=country,
        city=city,
        url=str(item.get("redirect_url") or ""),
        source="Adzuna",
        posted_at=iso_from_timestamp(item.get("created")),
        description=description,
        salary_text=_salary(item),
        remote=remote,
        sponsorship_hint=hint,
        relocation_hint=text_mentions_relocation(blob),
    )
