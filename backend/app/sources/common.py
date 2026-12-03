"""Shared job-dict helpers used by every source."""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from typing import Any

from bs4 import BeautifulSoup

from app.config import EUROPE_CODES, LOCATION_HINTS

JOB_KEYS = (
    "id",
    "title",
    "company",
    "country",
    "city",
    "url",
    "source",
    "posted_at",
    "description",
    "salary_text",
    "remote",
    "sponsorship_hint",
    "relocation_hint",
)

_SHORT_HINTS = {"uk", "usa", "eu"}


def strip_html(raw: str | None, limit: int = 8000) -> str:
    """Reduce HTML or messy whitespace to plain text."""
    if not raw:
        return ""
    text = raw
    if "<" in raw and ">" in raw:
        try:
            text = BeautifulSoup(raw, "lxml").get_text(" ", strip=True)
        except Exception:
            text = BeautifulSoup(raw, "html.parser").get_text(" ", strip=True)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


def make_id(source: str, url: str, title: str, company: str) -> str:
    """Stable short id for a listing."""
    raw = f"{source}|{url}|{title}|{company}".encode()
    return hashlib.sha1(raw).hexdigest()[:16]


def make_job(**kwargs: Any) -> dict[str, Any]:
    """Return a normalized job dict, filling any missing keys."""
    job: dict[str, Any] = {
        "id": "",
        "title": "",
        "company": "",
        "country": "",
        "city": "",
        "url": "",
        "source": "",
        "posted_at": None,
        "description": "",
        "salary_text": "",
        "remote": False,
        "sponsorship_hint": "unknown",
        "relocation_hint": False,
    }
    job.update(kwargs)
    job["title"] = str(job.get("title") or "").strip()
    job["company"] = str(job.get("company") or "").strip()
    job["country"] = str(job.get("country") or "").strip().lower()
    job["city"] = str(job.get("city") or "").strip()
    job["url"] = str(job.get("url") or "").strip()
    job["source"] = str(job.get("source") or "").strip()
    job["description"] = strip_html(str(job.get("description") or ""))
    job["salary_text"] = str(job.get("salary_text") or "").strip()
    job["remote"] = bool(job.get("remote"))
    hint = str(job.get("sponsorship_hint") or "unknown").lower()
    job["sponsorship_hint"] = hint if hint in {"yes", "no", "unknown"} else "unknown"
    job["relocation_hint"] = bool(job.get("relocation_hint"))
    if job["posted_at"] is not None:
        job["posted_at"] = str(job["posted_at"])
    if not job["id"]:
        job["id"] = make_id(job["source"], job["url"], job["title"], job["company"])
    return job


def iso_from_timestamp(value: Any) -> str | None:
    """Convert an epoch (seconds) or ISO-ish string to an ISO timestamp."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(float(value), tz=timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds")
        except (OverflowError, OSError, ValueError):
            return None
    text = str(value).strip()
    if not text:
        return None
    if text.isdigit():
        return iso_from_timestamp(int(text))
    return text.replace("Z", "")


def _hint_in(text: str, hint: str) -> bool:
    if len(hint) <= 3 or hint in _SHORT_HINTS:
        return re.search(rf"\b{re.escape(hint)}\b", text) is not None
    return hint in text


def fits_country(text: str, country: str, *, remote: bool) -> bool:
    """Whether a location string is relevant to the requested destination.

    Worldwide, India-open, and empty remote locations are kept because the
    audience is people relocating from India. Europe-wide remote roles are
    kept for UK, Germany, Netherlands, and Ireland.
    """
    low = (text or "").lower()
    hints = LOCATION_HINTS.get(country, ())
    if any(_hint_in(low, hint) for hint in hints):
        return True
    worldwide = any(word in low for word in ("worldwide", "anywhere", "global", "earth"))
    india = "india" in low
    if remote and (worldwide or india or low.strip() in {"", "remote"}):
        return True
    if remote and country in EUROPE_CODES and any(word in low for word in ("europe", "european", "emea")):
        return True
    return False


def matches_query(text: str, query: str) -> bool:
    """True when every query token of length >= 2 appears in text."""
    tokens = [tok for tok in re.split(r"\s+", (query or "").lower()) if len(tok) >= 2]
    if not tokens:
        return True
    hay = (text or "").lower()
    return all(tok in hay for tok in tokens)


def text_mentions_relocation(text: str) -> bool:
    """True when the text talks about relocating."""
    return bool(re.search(r"\brelocat", text or "", re.IGNORECASE))


def text_mentions_visa(text: str) -> bool:
    """True when the text mentions a visa or relocation keyword used by HN filtering."""
    return bool(re.search(r"\b(visa|relocation|relocate)\b", text or "", re.IGNORECASE))
