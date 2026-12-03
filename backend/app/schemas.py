"""Pydantic response and request models."""

from __future__ import annotations

from pydantic import BaseModel, Field


class JobOut(BaseModel):
    """One normalized job returned to the frontend."""

    id: str
    title: str
    company: str
    country: str
    country_name: str = ""
    city: str = ""
    url: str = ""
    source: str = ""
    posted_at: str | None = None
    description: str = ""
    salary_text: str = ""
    remote: bool = False
    sponsorship_hint: str = "unknown"
    relocation_hint: bool = False
    sponsorship_status: str = "unknown"
    sponsorship_evidence: str = ""


class JobsResponse(BaseModel):
    """Paginated job search payload."""

    total: int
    page: int
    page_size: int
    jobs: list[JobOut]
    warnings: list[str] = Field(default_factory=list)


class SponsorMatch(BaseModel):
    """A company hit against a sponsor register."""

    name: str
    route: str = ""
    source: str = ""
    score: float


class SponsorCheckResponse(BaseModel):
    """Result of a company sponsorship lookup."""

    found: bool
    matches: list[SponsorMatch]
    h1b_count: int | None = None


class ScanRequest(BaseModel):
    """Job-description text to scan for sponsorship phrases."""

    text: str = Field(default="", max_length=20000)


class ScanResponse(BaseModel):
    """Phrases found in a job description and the resulting hint."""

    hint: str
    positive: list[str] = Field(default_factory=list)
    negative: list[str] = Field(default_factory=list)


class HealthResponse(BaseModel):
    """Liveness payload."""

    status: str
    service: str
