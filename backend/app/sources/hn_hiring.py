"""Hacker News monthly "Who is hiring" thread via the Algolia API.

Only comments that mention a visa or relocation are kept.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from app.services.net import client
from app.sources.common import (
    fits_country,
    iso_from_timestamp,
    make_job,
    matches_query,
    strip_html,
    text_mentions_relocation,
    text_mentions_visa,
)

logger = logging.getLogger(__name__)

SEARCH_URL = "https://hn.algolia.com/api/v1/search_by_date"
COMMENT_URL = "https://hn.algolia.com/api/v1/search"
MAX_COMMENTS = 80
MAX_JOBS = 25


def fetch_hn(query: str, country: str) -> list[dict[str, Any]]:
    """Parse the latest Who is hiring thread. Never raises."""
    try:
        story_id = _latest_story_id()
        if not story_id:
            logger.info("No Hacker News Who is hiring thread found")
            return []
        return _comments(story_id, query, country)
    except Exception as exc:
        logger.warning("Hacker News hiring fetch failed: %s", exc)
        return []


def _latest_story_id() -> str | None:
    with client() as http:
        response = http.get(
            SEARCH_URL,
            params={"query": "who is hiring", "tags": "story", "hitsPerPage": 12},
        )
        response.raise_for_status()
        hits = response.json().get("hits") or []
    for hit in hits:
        title = str(hit.get("title") or hit.get("story_title") or "").lower()
        if "who is hiring" in title:
            object_id = hit.get("objectID") or hit.get("story_id")
            if object_id:
                return str(object_id)
    return None


def _comments(story_id: str, query: str, country: str) -> list[dict[str, Any]]:
    with client() as http:
        response = http.get(
            COMMENT_URL,
            params={"tags": f"comment,story_{story_id}", "hitsPerPage": MAX_COMMENTS},
        )
        response.raise_for_status()
        hits = response.json().get("hits") or []
    jobs: list[dict[str, Any]] = []
    for hit in hits:
        text = strip_html(str(hit.get("comment_text") or ""))
        if not text_mentions_visa(text):
            continue
        if query and not matches_query(text, query):
            continue
        company, title = _split_header(text)
        location = _location_line(text)
        remote = "remote" in text.lower()
        if country and not fits_country(f"{location} {text[:400]}", country, remote=remote or True):
            # Who-is-hiring posts are often remote-friendly. Keep them when they
            # do not name a different destination exclusively.
            if _names_other_country(text, country):
                continue
        object_id = str(hit.get("objectID") or "")
        jobs.append(
            make_job(
                title=title,
                company=company,
                country=country,
                city=location,
                url=f"https://news.ycombinator.com/item?id={object_id}" if object_id else "",
                source="Hacker News",
                posted_at=iso_from_timestamp(hit.get("created_at")),
                description=text,
                salary_text="",
                remote=remote,
                sponsorship_hint="yes",
                relocation_hint=text_mentions_relocation(text) or "relocation" in text.lower(),
            )
        )
        if len(jobs) >= MAX_JOBS:
            break
    return jobs


def _split_header(text: str) -> tuple[str, str]:
    line = text.split(".")[0] if text else ""
    line = line[:240]
    parts = [part.strip(" -|") for part in re.split(r"\s*\|\s*", line) if part.strip(" -|")]
    company = parts[0][:120] if parts else "Unknown"
    title = parts[1][:160] if len(parts) > 1 else "Open role"
    return company, title


def _location_line(text: str) -> str:
    line = text.split("|")
    if len(line) >= 3:
        return line[2].strip()[:120]
    return ""


def _names_other_country(text: str, country: str) -> bool:
    """True when the comment names another destination and not this one."""
    from app.config import LOCATION_HINTS

    low = text.lower()
    own = any(hint in low for hint in LOCATION_HINTS.get(country, ()) if len(hint) > 3)
    if own or any(word in low for word in ("worldwide", "anywhere", "global", "remote", "india")):
        return False
    for code, hints in LOCATION_HINTS.items():
        if code == country:
            continue
        strong = [hint for hint in hints if len(hint) > 4]
        if any(hint in low for hint in strong[:6]):
            return True
    return False
