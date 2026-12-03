"""SQLAlchemy models for the job cache and sponsor registers."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


def utcnow() -> datetime:
    """Naive UTC timestamp. SQLite does not preserve timezone info."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class JobCache(Base):
    """Cached job-search payload for a query and country, kept for six hours."""

    __tablename__ = "job_cache"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    cache_key: Mapped[str] = mapped_column(String(400), unique=True, index=True)
    payload: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


class Sponsor(Base):
    """One sponsor-register row or aggregated H-1B employer summary."""

    __tablename__ = "sponsors"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(500))
    name_normalized: Mapped[str] = mapped_column(String(500), index=True)
    country: Mapped[str] = mapped_column(String(8), index=True)
    route: Mapped[str] = mapped_column(String(200), default="")
    source: Mapped[str] = mapped_column(String(200), index=True)
    h1b_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
