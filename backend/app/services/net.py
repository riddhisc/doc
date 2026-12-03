"""HTTP helpers with a polite User-Agent, timeouts, and scrape rate limiting."""

from __future__ import annotations

import logging
import threading
import time
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

import httpx

from app.config import HTTP_TIMEOUT, USER_AGENT

logger = logging.getLogger(__name__)

HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "application/json, text/html, application/rss+xml, application/xml, text/csv, */*;q=0.8",
}

_rate_lock = threading.Lock()
_last_scrape = 0.0


def rate_limit() -> None:
    """Block so HTML scrapes and robots checks stay at or below one request per second."""
    global _last_scrape
    with _rate_lock:
        now = time.monotonic()
        wait = 1.0 - (now - _last_scrape)
        if wait > 0:
            time.sleep(wait)
        _last_scrape = time.monotonic()


def client(timeout: float = HTTP_TIMEOUT, read_timeout: float | None = None) -> httpx.Client:
    """Return an httpx client that follows redirects."""
    read = timeout if read_timeout is None else read_timeout
    return httpx.Client(
        timeout=httpx.Timeout(timeout, read=read),
        headers=HEADERS,
        follow_redirects=True,
    )


def fetch_text(url: str, *, scrape: bool = False, read_timeout: float | None = None) -> str:
    """GET a URL and return response text.

    Scrape calls wait on the one-request-per-second limiter. Raises httpx.HTTPError
    or ValueError on failure so callers can isolate the source.
    """
    if scrape:
        rate_limit()
    with client(read_timeout=read_timeout) as http:
        response = http.get(url)
        response.raise_for_status()
        return response.text


def fetch_bytes(url: str, *, max_bytes: int, read_timeout: float = 60.0) -> bytes:
    """Download a URL, refusing payloads larger than max_bytes.

    Job APIs use a short timeout. Sponsor files may use a longer read timeout
    because the UK register CSV is tens of megabytes. Multi-gigabyte dumps
    are aborted once max_bytes is exceeded and are never written into the repo.
    """
    buf = bytearray()
    with client(read_timeout=read_timeout) as http:
        with http.stream("GET", url) as response:
            response.raise_for_status()
            for chunk in response.iter_bytes():
                buf.extend(chunk)
                if len(buf) > max_bytes:
                    raise ValueError(f"Skipped {url}: larger than {max_bytes} bytes")
    return bytes(buf)


def robots_allowed(url: str) -> bool:
    """Return True when robots.txt allows USER_AGENT to fetch url.

    A missing robots.txt (HTTP 404) is treated as allowed. Network errors and
    other HTTP failures are treated as not allowed so a scrape is skipped.
    """
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return False
    robots_url = f"{parsed.scheme}://{parsed.netloc}/robots.txt"
    try:
        rate_limit()
        with client() as http:
            response = http.get(robots_url)
        if response.status_code == 404:
            return True
        if response.status_code >= 400:
            logger.info("robots.txt for %s returned %s; skipping scrape", parsed.netloc, response.status_code)
            return False
        parser = RobotFileParser()
        parser.parse(response.text.splitlines())
        return bool(parser.can_fetch(USER_AGENT, url))
    except Exception as exc:
        logger.warning("robots.txt check failed for %s: %s", url, exc)
        return False
