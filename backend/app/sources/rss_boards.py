"""Public RSS boards, plus HTML scraping only when robots.txt allows it.

LinkedIn, Indeed, Glassdoor, and Naukri are never requested.
"""

from __future__ import annotations

import logging
from typing import Any

import feedparser
from bs4 import BeautifulSoup

from app.services.net import client, fetch_text, robots_allowed
from app.sources.common import (
    fits_country,
    iso_from_timestamp,
    make_job,
    matches_query,
    strip_html,
    text_mentions_relocation,
)

logger = logging.getLogger(__name__)

# Legitimate public RSS feeds. These are fetched as feeds, not scraped HTML.
RSS_FEEDS: tuple[str, ...] = (
    "https://weworkremotely.com/categories/remote-programming-jobs.rss",
    "https://weworkremotely.com/categories/remote-devops-sysadmin-jobs.rss",
)

# Example HTML page. Fetched only after robots.txt allows RelocateJobs/1.0.
SCRAPE_CANDIDATES: tuple[str, ...] = (
    "https://weworkremotely.com/categories/remote-programming-jobs",
)

MAX_PER_FEED = 30


def fetch_boards(query: str, country: str) -> list[dict[str, Any]]:
    """Collect RSS items and any robots-allowed HTML listings. Never raises."""
    jobs: list[dict[str, Any]] = []
    for url in RSS_FEEDS:
        try:
            jobs.extend(_read_feed(url, query, country))
        except Exception as exc:
            logger.warning("RSS feed failed %s: %s", url, exc)
    for url in SCRAPE_CANDIDATES:
        try:
            if not robots_allowed(url):
                logger.info("Skipping HTML scrape; robots.txt disallows %s", url)
                continue
            jobs.extend(_scrape_listing_page(url, query, country))
        except Exception as exc:
            logger.warning("HTML scrape failed %s: %s", url, exc)
    return jobs


def _read_feed(url: str, query: str, country: str) -> list[dict[str, Any]]:
    with client() as http:
        response = http.get(url, headers={"Accept": "application/rss+xml, application/xml, text/xml, */*"})
        response.raise_for_status()
        parsed = feedparser.parse(response.content)
    jobs: list[dict[str, Any]] = []
    for entry in parsed.entries[:MAX_PER_FEED]:
        title = strip_html(str(getattr(entry, "title", "") or ""))
        summary = strip_html(str(getattr(entry, "summary", "") or getattr(entry, "description", "") or ""))
        link = str(getattr(entry, "link", "") or "")
        company, role = _split_title(title)
        location = ""
        if hasattr(entry, "location"):
            location = str(entry.location or "")
        remote = True
        blob = f"{title} {summary} {location}"
        if query and not matches_query(blob, query):
            continue
        if country and not fits_country(f"{title} {location} {summary[:280]}", country, remote=remote):
            continue
        posted = getattr(entry, "published", None) or getattr(entry, "updated", None)
        jobs.append(
            make_job(
                title=role or title,
                company=company,
                country=country,
                city=location or "Remote",
                url=link,
                source="RSS",
                posted_at=iso_from_timestamp(posted),
                description=summary,
                salary_text="",
                remote=remote,
                sponsorship_hint="yes" if text_mentions_relocation(blob) or "visa" in blob.lower() else "unknown",
                relocation_hint=text_mentions_relocation(blob),
            )
        )
    return jobs


def _split_title(title: str) -> tuple[str, str]:
    """We Work Remotely titles often look like 'Company: Role'."""
    if ":" in title:
        company, role = title.split(":", 1)
        return company.strip()[:120], role.strip()[:160]
    return "", title[:160]


def _scrape_listing_page(url: str, query: str, country: str) -> list[dict[str, Any]]:
    """Parse a simple public listing page. Caller must have checked robots.txt."""
    html = fetch_text(url, scrape=True)
    soup = BeautifulSoup(html, "lxml")
    jobs: list[dict[str, Any]] = []
    for anchor in soup.select("a"):
        href = anchor.get("href") or ""
        text = anchor.get_text(" ", strip=True)
        if "/remote-jobs/" not in href or len(text) < 8:
            continue
        if text.lower() in {"view company", "apply now"}:
            continue
        full = href if href.startswith("http") else f"https://weworkremotely.com{href}"
        company, role = _split_title(text)
        blob = text
        if query and not matches_query(blob, query):
            continue
        if country and not fits_country(blob, country, remote=True):
            continue
        jobs.append(
            make_job(
                title=role or text[:160],
                company=company,
                country=country,
                city="Remote",
                url=full,
                source="Board page",
                posted_at=None,
                description="",
                salary_text="",
                remote=True,
                sponsorship_hint="unknown",
                relocation_hint=False,
            )
        )
        if len(jobs) >= MAX_PER_FEED:
            break
    return jobs
