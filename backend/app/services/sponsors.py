"""Sponsor-register loaders and company-name matching.

UK rows come from the Home Office licensed-sponsor CSV. US rows come from a
local summary CSV or a modest direct download, never a multi-gigabyte dump.
Netherlands rows are parsed from the IND public register only when robots.txt
allows the fetch. Germany, Ireland, and Canada have no simple public list.
"""

from __future__ import annotations

import io
import logging
import re
import threading
from dataclasses import dataclass
from datetime import datetime, timezone

import pandas as pd
from bs4 import BeautifulSoup
from rapidfuzz import fuzz, process
from sqlalchemy import delete, select

from app.config import OFFICIAL_LIST_COUNTRIES, h1b_year_window, settings
from app.db import session_scope
from app.models import Sponsor
from app.services.net import fetch_bytes, fetch_text, robots_allowed

logger = logging.getLogger(__name__)

H1B_LIKELY_THRESHOLD = 10
FUZZY_CUTOFF = 90
MAX_SPONSOR_BYTES = 80 * 1024 * 1024

UK_SOURCE = "UK licensed sponsor register"
US_SOURCE = "US H-1B employer data"
NL_SOURCE = "IND recognised sponsors"

UK_PUBLICATION = "https://www.gov.uk/government/publications/register-of-licensed-sponsors-workers"
NL_URLS = (
    "https://ind.nl/en/public-register-recognised-sponsors",
    "https://ind.nl/en/public-register-recognised-sponsors/public-register-regular-labour-and-highly-skilled-migrants",
)

_SUFFIXES = {
    "ltd",
    "limited",
    "inc",
    "incorporated",
    "llc",
    "gmbh",
    "bv",
    "plc",
    "corp",
    "corporation",
}
_STOP = {"the", "and", "of", "a", "an"}

_OFFICIAL_EVIDENCE = {
    "gb": "Found on UK licensed sponsor register",
    "nl": "Found on IND recognised sponsor register",
    "us": "Found in US H-1B employer data",
}


def normalize_name(name: str | None) -> str:
    """Lowercase a company name and strip legal suffixes and punctuation.

    Suffixes removed: Ltd, Limited, Inc, Incorporated, LLC, GmbH, B.V., BV,
    PLC, Corp, Corporation. Matching uses the result for exact hits before
    falling back to fuzzy comparison.
    """
    if not name:
        return ""
    text = name.lower()
    text = text.replace("&", " and ")
    text = re.sub(r"\bb\.?\s*v\.?\b", " ", text)
    text = re.sub(r"[^\w\s]", " ", text, flags=re.UNICODE)
    tokens = [tok for tok in text.split() if tok not in _SUFFIXES and tok not in _STOP]
    return " ".join(tokens).strip()


def h1b_years_label(year: int | None = None) -> str:
    """Format the three-year H-1B window, for example 2024-2026."""
    start, end = h1b_year_window(year)
    return f"{start}-{end}"


def classify_sponsorship(
    *,
    country: str,
    official_match: bool,
    h1b_count: int | None,
    scan_hint: str,
    h1b_years: str | None = None,
) -> tuple[str, str]:
    """Map signals to verified, likely, unlikely, or unknown, plus evidence.

    verified means the company was found on the official list for that country.
    likely is only an indication: job text mentions visa or relocation support,
    or the employer has at least H1B_LIKELY_THRESHOLD recent H-1B approvals
    without being on the destination country's official list. Negative
    description wording yields unlikely unless an official list hit wins.
    """
    count = int(h1b_count or 0)
    years = h1b_years or h1b_years_label()
    if official_match:
        evidence = _OFFICIAL_EVIDENCE.get(country, "Found on an official sponsor register")
        if country == "us" and count:
            evidence = f"{evidence} ({count} H-1B approvals {years})"
        return "verified", evidence
    if scan_hint == "no":
        return (
            "unlikely",
            "Description indicates sponsorship is not offered or existing work authorization is required.",
        )
    bits: list[str] = []
    if scan_hint == "yes":
        bits.append("Job text indicates visa or relocation support. This is an indication, not a guarantee.")
    if count >= H1B_LIKELY_THRESHOLD:
        bits.append(
            f"{count} H-1B approvals {years}. This is an indication of past US filings, not a guarantee of sponsorship."
        )
    if bits:
        return "likely", " ".join(bits)
    return "unknown", "No sponsorship signal found."


@dataclass
class SponsorRecord:
    """In-memory sponsor row used for matching."""

    name: str
    name_normalized: str
    country: str
    route: str
    source: str
    h1b_count: int | None = None


class SponsorIndex:
    """Exact index plus a token bucket for fuzzy matches at or above 90."""

    def __init__(self) -> None:
        self.by_key: dict[tuple[str, str], list[SponsorRecord]] = {}
        self._buckets: dict[tuple[str, str], list[str]] = {}
        self._seen: dict[str, set[str]] = {}

    def add(self, record: SponsorRecord) -> None:
        """Add one sponsor. Duplicate normalized names keep every route."""
        key = (record.country, record.name_normalized)
        self.by_key.setdefault(key, []).append(record)
        seen = self._seen.setdefault(record.country, set())
        if record.name_normalized in seen:
            return
        seen.add(record.name_normalized)
        for token in record.name_normalized.split():
            if len(token) < 2 or token in _STOP:
                continue
            self._buckets.setdefault((record.country, token), []).append(record.name_normalized)

    def match(self, company: str, country: str | None = None) -> list[tuple[SponsorRecord, float]]:
        """Return register hits for a company, exact matches first.

        When country is omitted, every loaded country is searched.
        Scores are 100 for an exact normalized match, otherwise rapidfuzz
        token_set_ratio. Results below 90 are dropped.
        """
        norm = normalize_name(company)
        if not norm:
            return []
        countries = [country] if country else sorted({key[0] for key in self.by_key})
        found: list[tuple[SponsorRecord, float]] = []
        for code in countries:
            if not code:
                continue
            exact = self.by_key.get((code, norm))
            if exact:
                found.extend((row, 100.0) for row in exact)
                continue
            pool = self._candidates(code, norm)
            if not pool:
                continue
            hit = process.extractOne(norm, pool, scorer=fuzz.token_set_ratio, score_cutoff=FUZZY_CUTOFF)
            if not hit:
                continue
            matched_norm = str(hit[0])
            score = float(hit[1])
            found.extend((row, score) for row in self.by_key.get((code, matched_norm), []))
        found.sort(key=lambda item: item[1], reverse=True)
        return found

    def _candidates(self, country: str, norm: str) -> list[str]:
        seen: set[str] = set()
        ordered: list[str] = []
        for token in norm.split():
            if len(token) < 2 or token in _STOP:
                continue
            for name in self._buckets.get((country, token), []):
                if name not in seen:
                    seen.add(name)
                    ordered.append(name)
        if len(ordered) > 800:
            ordered = sorted(ordered, key=lambda name: abs(len(name) - len(norm)))[:800]
        return ordered


_index_lock = threading.Lock()
_index = SponsorIndex()


def get_index() -> SponsorIndex:
    """Return the current in-memory sponsor index."""
    with _index_lock:
        return _index


def set_index(index: SponsorIndex) -> None:
    """Swap in a freshly built index."""
    global _index
    with _index_lock:
        _index = index


def reload_index() -> int:
    """Rebuild the in-memory index from SQLite. Returns the row count."""
    index = SponsorIndex()
    with session_scope() as db:
        rows = list(db.scalars(select(Sponsor)).all())
    for row in rows:
        index.add(
            SponsorRecord(
                name=row.name,
                name_normalized=row.name_normalized,
                country=row.country,
                route=row.route or "",
                source=row.source,
                h1b_count=row.h1b_count,
            )
        )
    set_index(index)
    return len(rows)


def check_company(company: str, country: str | None = None) -> dict[str, object]:
    """Look up a company. h1b_count is filled from US rows even for other countries."""
    index = get_index()
    matches = index.match(company, country or None)
    us_matches = matches if country == "us" else index.match(company, "us")
    counts = [row.h1b_count for row, _score in us_matches if row.h1b_count is not None]
    h1b_count = max(counts) if counts else None
    trimmed = matches[:8]
    return {
        "found": bool(trimmed),
        "matches": [
            {"name": row.name, "route": row.route, "source": row.source, "score": score}
            for row, score in trimmed
        ],
        "h1b_count": h1b_count,
    }


def signals_for_job(company: str, country: str) -> tuple[bool, int]:
    """Return (official_match_for_country, h1b_count)."""
    index = get_index()
    official = False
    if country in OFFICIAL_LIST_COUNTRIES:
        official = bool(index.match(company, country))
    us_matches = index.match(company, "us") if country != "us" else index.match(company, "us")
    if country == "us":
        us_matches = index.match(company, "us")
    counts = [row.h1b_count or 0 for row, _score in us_matches]
    return official, (max(counts) if counts else 0)


def safe_refresh() -> None:
    """Refresh every sponsor source. One failure does not stop the others."""
    for loader in (load_uk, load_us, load_nl):
        try:
            loader()
        except Exception as exc:
            logger.warning("%s failed: %s", loader.__name__, exc)
    try:
        count = reload_index()
        logger.info("Sponsor index reloaded with %s rows", count)
    except Exception as exc:
        logger.warning("Sponsor index reload failed: %s", exc)


def load_uk() -> int:
    """Download the Home Office worker-sponsor CSV and store Skilled Worker rows.

    The publication page is parsed for the current CSV link. A failed download
    leaves any previously stored UK rows in place.
    """
    csv_url = _find_uk_csv_url()
    if not csv_url:
        logger.warning("UK sponsor CSV link was not found on %s", UK_PUBLICATION)
        return 0
    raw = fetch_bytes(csv_url, max_bytes=MAX_SPONSOR_BYTES, read_timeout=90.0)
    frame = _read_csv_bytes(raw)
    name_col = _find_col(frame.columns, ["organisation name", "organization name", "organisation", "organization"])
    route_col = _find_col(frame.columns, ["route"])
    if not name_col:
        logger.warning("UK sponsor CSV has no organisation column: %s", list(frame.columns))
        return 0
    records: list[SponsorRecord] = []
    seen: set[tuple[str, str]] = set()
    for _, row in frame.iterrows():
        name = str(row.get(name_col) or "").strip()
        route = str(row.get(route_col) or "").strip() if route_col else ""
        if route_col and "skilled worker" not in route.lower():
            continue
        norm = normalize_name(name)
        if not norm:
            continue
        key = (norm, route.lower())
        if key in seen:
            continue
        seen.add(key)
        records.append(
            SponsorRecord(name=name[:500], name_normalized=norm, country="gb", route=route[:200] or "Skilled Worker", source=UK_SOURCE)
        )
    _replace_source(UK_SOURCE, records)
    logger.info("Stored %s UK licensed sponsors", len(records))
    return len(records)


def load_us() -> int:
    """Load a US H-1B employer summary from disk or a modest CSV URL.

    Expected columns include an employer name and, when available, a year and
    an approvals count. Files over 80 MB are refused. Place a summary at
    backend/app/data/h1b_employers.csv if you do not set US_H1B_CSV_URL.
    """
    raw: bytes | None = None
    local = settings.data_dir / "h1b_employers.csv"
    if local.exists():
        raw = local.read_bytes()
        if len(raw) > MAX_SPONSOR_BYTES:
            logger.warning("Local H-1B CSV is larger than %s bytes; skipped", MAX_SPONSOR_BYTES)
            raw = None
    elif settings.us_h1b_csv_url:
        try:
            raw = fetch_bytes(settings.us_h1b_csv_url, max_bytes=MAX_SPONSOR_BYTES, read_timeout=90.0)
            local.write_bytes(raw)
        except Exception as exc:
            logger.warning("US H-1B download skipped: %s", exc)
            return 0
    else:
        logger.info(
            "No US H-1B file at %s and US_H1B_CSV_URL is unset. "
            "US matches stay empty until a summary CSV is added. "
            "See the README for the USCIS H-1B Employer Data Hub and DOL disclosure pages.",
            local,
        )
        return 0
    if not raw:
        return 0
    frame = _read_csv_bytes(raw)
    records = _us_records(frame)
    _replace_source(US_SOURCE, records)
    logger.info("Stored %s US H-1B employer rows", len(records))
    return len(records)


def load_nl() -> int:
    """Parse IND recognised-sponsor HTML tables when robots.txt allows it.

    The live register is often a dynamic search page. When no table is present
    the loader logs the URL and leaves stored rows unchanged.
    """
    records: list[SponsorRecord] = []
    fetched = False
    for url in NL_URLS:
        try:
            if not robots_allowed(url):
                logger.info("IND register not scraped; robots.txt disallows %s", url)
                continue
            html = fetch_text(url, scrape=True)
            fetched = True
            records.extend(_parse_ind_tables(html))
            if records:
                break
        except Exception as exc:
            logger.warning("IND fetch failed for %s: %s", url, exc)
    if not records:
        if fetched:
            logger.info(
                "IND pages returned no HTML sponsor table. The public register is documented at %s",
                NL_URLS[0],
            )
        return 0
    deduped: list[SponsorRecord] = []
    seen: set[str] = set()
    for record in records:
        if record.name_normalized in seen:
            continue
        seen.add(record.name_normalized)
        deduped.append(record)
    _replace_source(NL_SOURCE, deduped)
    logger.info("Stored %s IND recognised sponsors", len(deduped))
    return len(deduped)


def _find_uk_csv_url() -> str | None:
    try:
        html = fetch_text(UK_PUBLICATION, scrape=False, read_timeout=30.0)
    except Exception as exc:
        logger.warning("UK sponsor publication page failed: %s", exc)
        return None
    soup = BeautifulSoup(html, "lxml")
    for anchor in soup.find_all("a", href=True):
        href = str(anchor.get("href") or "")
        if ".csv" not in href.lower():
            continue
        if href.startswith("http://") or href.startswith("https://"):
            return href
        if href.startswith("//"):
            return "https:" + href
        if href.startswith("/"):
            return "https://www.gov.uk" + href
    return None


def _parse_ind_tables(html: str) -> list[SponsorRecord]:
    soup = BeautifulSoup(html, "lxml")
    records: list[SponsorRecord] = []
    for table in soup.find_all("table"):
        for tr in table.find_all("tr"):
            cells = [cell.get_text(" ", strip=True) for cell in tr.find_all(["td", "th"])]
            if not cells:
                continue
            name = cells[0].strip().strip('"').strip()
            if len(name) < 2 or name.lower() in {"organisation", "organization", "name", "sponsor", "naam"}:
                continue
            extra = cells[1].strip() if len(cells) > 1 else ""
            # The IND table's second column is often a KvK number, not a visa route.
            route = "Recognised sponsor" if extra.isdigit() or not extra else extra
            norm = normalize_name(name)
            if not norm:
                continue
            records.append(
                SponsorRecord(
                    name=name[:500],
                    name_normalized=norm,
                    country="nl",
                    route=route[:200] or "Recognised sponsor",
                    source=NL_SOURCE,
                )
            )
    return records


def _us_records(frame: pd.DataFrame) -> list[SponsorRecord]:
    name_col = _find_col(
        frame.columns,
        ["employer name", "employer", "company", "organization", "organisation", "petitioner", "name"],
    )
    if not name_col:
        logger.warning("US H-1B CSV has no employer column: %s", list(frame.columns))
        return []
    year_col = _find_col(frame.columns, ["fiscal year", "fiscal_year", "year"])
    count_cols = [
        col
        for label in (
            "initial approval",
            "initial approvals",
            "approvals",
            "approval",
            "h1b_count",
            "h-1b approvals",
            "new employment approval",
        )
        if (col := _find_col(frame.columns, [label]))
    ]
    # Unique while preserving order.
    count_cols = list(dict.fromkeys(count_cols))
    if not count_cols:
        logger.warning(
            "US H-1B CSV has no approvals column. Add approvals or h1b_count. Columns: %s",
            list(frame.columns),
        )
        return []
    work = frame.copy()
    work[name_col] = work[name_col].astype(str).str.strip()
    work = work[work[name_col].str.len() > 1]
    if year_col:
        start, end = h1b_year_window()
        work["_year"] = pd.to_numeric(work[year_col], errors="coerce")
        work = work[work["_year"].between(start, end)]
    work["_count"] = 0
    for col in count_cols:
        work["_count"] = work["_count"] + pd.to_numeric(work[col], errors="coerce").fillna(0)
    grouped = work.groupby(name_col)["_count"].sum()
    records: list[SponsorRecord] = []
    for name, count in grouped.items():
        try:
            approvals = int(count)
        except (TypeError, ValueError):
            continue
        if approvals <= 0:
            continue
        norm = normalize_name(str(name))
        if not norm:
            continue
        records.append(
            SponsorRecord(
                name=str(name)[:500],
                name_normalized=norm,
                country="us",
                route="H-1B",
                source=US_SOURCE,
                h1b_count=approvals,
            )
        )
    return records


def _find_col(columns: object, options: list[str]) -> str | None:
    names = [str(col) for col in list(columns)]
    folded = {re.sub(r"[^a-z0-9]", "", name.lower()): name for name in names}
    for option in options:
        key = re.sub(r"[^a-z0-9]", "", option.lower())
        if key in folded:
            return folded[key]
    for name in names:
        low = name.lower()
        for option in options:
            if option.lower() in low:
                return name
    return None


def _read_csv_bytes(raw: bytes) -> pd.DataFrame:
    for encoding in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            return pd.read_csv(io.BytesIO(raw), encoding=encoding, low_memory=False)
        except Exception:
            continue
    raise ValueError("Could not parse sponsor CSV")


def _replace_source(source: str, records: list[SponsorRecord]) -> None:
    """Replace rows for one source. An empty parse does not delete stored data."""
    if not records:
        logger.info("No rows parsed for %s; existing rows kept", source)
        return
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with session_scope() as db:
        db.execute(delete(Sponsor).where(Sponsor.source == source))
        objects = [
            Sponsor(
                name=record.name[:500],
                name_normalized=record.name_normalized[:500],
                country=record.country,
                route=(record.route or "")[:200],
                source=source[:200],
                h1b_count=record.h1b_count,
                updated_at=now,
            )
            for record in records
        ]
        for start in range(0, len(objects), 2000):
            db.bulk_save_objects(objects[start : start + 2000])
