"""Sponsorship phrase scanner for job descriptions.

Negative hits are requirement-style wording (no sponsorship, must already
have work authorization, must have a green card). A bare mention of green
card sponsorship is not treated as a negative signal.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# Longer phrases are listed first so overlap cleanup keeps the specific match.
NEGATIVE_PHRASES: tuple[str, ...] = (
    "no visa sponsorship",
    "without visa sponsorship",
    "do not provide sponsorship",
    "does not provide sponsorship",
    "not offer sponsorship",
    "not provide sponsorship",
    "will not sponsor",
    "won't sponsor",
    "unable to sponsor",
    "cannot sponsor",
    "can't sponsor",
    "do not sponsor",
    "does not sponsor",
    "not able to sponsor",
    "no sponsorship",
    "without sponsorship",
    "must already be authorized to work",
    "must already be authorised to work",
    "must be authorized to work",
    "must be authorised to work",
    "must already have the right to work",
    "right to work",
    "citizens only",
    "us citizens only",
    "uk citizens only",
    "security clearance",
    "must already have a green card",
    "must already have green card",
    "must have a green card",
    "must have green card",
    "green card required",
    "green card is required",
    "green card holders only",
)

POSITIVE_PHRASES: tuple[str, ...] = (
    "visa sponsorship",
    "sponsorship available",
    "green card sponsorship",
    "will sponsor",
    "can sponsor",
    "we sponsor",
    "relocation assistance",
    "relocation support",
    "relocation package",
    "relocation",
    "skilled worker",
    "h-1b",
    "h1b",
    "blue card",
    "relocate",
)

_GREEN_CARD_REQUIREMENT = re.compile(
    r"("
    r"must (already )?have( a)? green card"
    r"|green card (is )?required"
    r"|green card holders only"
    r"|requires? (an existing|a) green card(?! sponsorship)"
    r")",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ScanResult:
    """Matched phrases and a yes / no / unknown hint."""

    hint: str
    positive: list[str]
    negative: list[str]

    def as_dict(self) -> dict[str, object]:
        """Serialize for the API."""
        return {"hint": self.hint, "positive": self.positive, "negative": self.negative}


def _occurrences_outside(text: str, phrase: str, blockers: list[str]) -> bool:
    """True when phrase occurs at least once outside any blocker span."""
    start = 0
    while True:
        index = text.find(phrase, start)
        if index < 0:
            return False
        inside = False
        end = index + len(phrase)
        for blocker in blockers:
            bstart = 0
            while True:
                bindex = text.find(blocker, bstart)
                if bindex < 0:
                    break
                if bindex <= index and end <= bindex + len(blocker):
                    inside = True
                    break
                bstart = bindex + 1
            if inside:
                break
        if not inside:
            return True
        start = index + 1


def _compact(phrases: list[str]) -> list[str]:
    """Drop a match that is only a substring of a longer match."""
    kept: list[str] = []
    for phrase in sorted(set(phrases), key=len, reverse=True):
        if any(phrase != other and phrase in other for other in kept):
            continue
        kept.append(phrase)
    return sorted(kept)


def scan_text(text: str | None) -> ScanResult:
    """Scan job text and return matched phrases plus a hint.

    hint is "no" when only negative phrases match, "yes" when only positive
    phrases match, and "unknown" when the text is empty or the signals conflict.
    """
    raw = text or ""
    lowered = raw.lower()
    if not lowered.strip():
        return ScanResult(hint="unknown", positive=[], negative=[])

    negatives = [phrase for phrase in NEGATIVE_PHRASES if phrase in lowered]
    for match in _GREEN_CARD_REQUIREMENT.finditer(raw):
        phrase = match.group(0).lower()
        if phrase not in negatives:
            negatives.append(phrase)

    positives: list[str] = []
    for phrase in POSITIVE_PHRASES:
        if phrase in lowered and _occurrences_outside(lowered, phrase, negatives):
            positives.append(phrase)

    negatives = _compact(negatives)
    positives = _compact(positives)

    if negatives and not positives:
        hint = "no"
    elif positives and not negatives:
        hint = "yes"
    else:
        hint = "unknown"
    return ScanResult(hint=hint, positive=positives, negative=negatives)
