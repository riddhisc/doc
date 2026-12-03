"""Environment settings and destination-country maps."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parents[1]
APP_DIR = Path(__file__).resolve().parent
DATA_DIR = APP_DIR / "data"

load_dotenv(BACKEND_DIR / ".env")

# Canonical codes used in the API and the sponsor table.
COUNTRY_ALIASES: dict[str, str] = {
    "gb": "gb",
    "uk": "gb",
    "united kingdom": "gb",
    "great britain": "gb",
    "britain": "gb",
    "us": "us",
    "usa": "us",
    "u.s.": "us",
    "u.s.a.": "us",
    "united states": "us",
    "united states of america": "us",
    "de": "de",
    "germany": "de",
    "deutschland": "de",
    "nl": "nl",
    "netherlands": "nl",
    "holland": "nl",
    "ie": "ie",
    "ireland": "ie",
    "ca": "ca",
    "canada": "ca",
}

COUNTRY_NAMES: dict[str, str] = {
    "gb": "United Kingdom",
    "us": "United States",
    "de": "Germany",
    "nl": "Netherlands",
    "ie": "Ireland",
    "ca": "Canada",
}

# Adzuna country path segments. Ireland is not offered by Adzuna.
ADZUNA_COUNTRIES: frozenset[str] = frozenset({"gb", "us", "de", "nl", "ca"})

# Countries that have a loader aimed at an official public sponsor list.
OFFICIAL_LIST_COUNTRIES: frozenset[str] = frozenset({"gb", "us", "nl"})

LOCATION_HINTS: dict[str, tuple[str, ...]] = {
    "gb": (
        "united kingdom",
        "great britain",
        "london",
        "england",
        "scotland",
        "wales",
        "manchester",
        "britain",
        "edinburgh",
        "birmingham",
        "bristol",
        "uk",
    ),
    "us": (
        "united states",
        "usa",
        "u.s.",
        "new york",
        "san francisco",
        "seattle",
        "austin",
        "boston",
        "california",
        "chicago",
        "texas",
        "remote us",
    ),
    "de": (
        "germany",
        "deutschland",
        "berlin",
        "munich",
        "münchen",
        "hamburg",
        "frankfurt",
        "cologne",
        "köln",
        "stuttgart",
    ),
    "nl": (
        "netherlands",
        "holland",
        "amsterdam",
        "rotterdam",
        "utrecht",
        "eindhoven",
        "the hague",
    ),
    "ie": ("ireland", "dublin", "cork", "galway"),
    "ca": (
        "canada",
        "toronto",
        "vancouver",
        "montreal",
        "montréal",
        "ottawa",
        "calgary",
    ),
}

EUROPE_CODES: frozenset[str] = frozenset({"gb", "de", "nl", "ie"})

PAGE_SIZE = 20
CACHE_HOURS = 6
H1B_LIKELY_THRESHOLD = 10
USER_AGENT = "RelocateJobs/1.0 (sponsorship-aware job search; +https://github.com)"
HTTP_TIMEOUT = 15.0


def canonical_country(value: str | None) -> str:
    """Map a country name or alias to gb, us, de, nl, ie, or ca.

    Unknown values are returned stripped and lowercased so callers can
    detect them. An empty input returns an empty string.
    """
    raw = (value or "").strip().lower()
    if not raw:
        return ""
    return COUNTRY_ALIASES.get(raw, raw)


def h1b_year_window(year: int | None = None) -> tuple[int, int]:
    """Return the inclusive fiscal-year window covering the last three years."""
    from datetime import date

    end = year if year is not None else date.today().year
    return end - 2, end


@dataclass(frozen=True)
class Settings:
    """Runtime configuration loaded from the environment."""

    adzuna_app_id: str
    adzuna_app_key: str
    frontend_origin: str
    database_url: str
    us_h1b_csv_url: str
    data_dir: Path

    @property
    def adzuna_enabled(self) -> bool:
        """True when both Adzuna credentials are present."""
        return bool(self.adzuna_app_id and self.adzuna_app_key)


def _default_database_url() -> str:
    path = (BACKEND_DIR / "relocate.db").resolve().as_posix()
    return f"sqlite:///{path}"


def get_settings() -> Settings:
    """Load settings from the environment and backend/.env."""
    load_dotenv(BACKEND_DIR / ".env")
    return Settings(
        adzuna_app_id=os.getenv("ADZUNA_APP_ID", "").strip(),
        adzuna_app_key=os.getenv("ADZUNA_APP_KEY", "").strip(),
        frontend_origin=os.getenv("FRONTEND_ORIGIN", "*").strip() or "*",
        database_url=os.getenv("DATABASE_URL", "").strip() or _default_database_url(),
        us_h1b_csv_url=os.getenv("US_H1B_CSV_URL", "").strip(),
        data_dir=DATA_DIR,
    )


settings = get_settings()
