"""Offline tests for name normalization, sponsorship status, and the scanner."""

from __future__ import annotations

from app.services.scan import scan_text
from app.services.sponsors import SponsorIndex, SponsorRecord, classify_sponsorship, normalize_name


def test_normalize_strips_legal_suffixes_and_punctuation() -> None:
    assert normalize_name("Acme Ltd.") == "acme"
    assert normalize_name("Acme Limited") == "acme"
    assert normalize_name("Foo, Inc.") == "foo"
    assert normalize_name("Foo Incorporated") == "foo"
    assert normalize_name("Bar GmbH") == "bar"
    assert normalize_name("Baz B.V.") == "baz"
    assert normalize_name("Baz BV") == "baz"
    assert normalize_name("Widgets PLC") == "widgets"
    assert normalize_name("X Corp") == "x"
    assert normalize_name("X Corporation") == "x"
    assert normalize_name("Northwind LLC") == "northwind"
    assert normalize_name("") == ""


def test_exact_and_fuzzy_sponsor_match() -> None:
    index = SponsorIndex()
    index.add(
        SponsorRecord(
            name="Globex PLC",
            name_normalized=normalize_name("Globex PLC"),
            country="gb",
            route="Skilled Worker",
            source="UK licensed sponsor register",
        )
    )
    index.add(
        SponsorRecord(
            name="Alphabet Research",
            name_normalized=normalize_name("Alphabet Research"),
            country="gb",
            route="Skilled Worker",
            source="UK licensed sponsor register",
        )
    )
    exact = index.match("Globex Ltd", "gb")
    assert exact
    assert exact[0][1] == 100
    assert exact[0][0].name == "Globex PLC"

    fuzzy = index.match("Alphabet Research Labs", "gb")
    assert fuzzy
    assert fuzzy[0][1] >= 90
    assert fuzzy[0][0].name == "Alphabet Research"

    assert index.match("Totally Different Studio", "gb") == []


def test_verified_status_and_evidence() -> None:
    status, evidence = classify_sponsorship(
        country="gb",
        official_match=True,
        h1b_count=0,
        scan_hint="no",
        h1b_years="2024-2026",
    )
    assert status == "verified"
    assert evidence == "Found on UK licensed sponsor register"


def test_likely_from_text_is_not_a_guarantee() -> None:
    status, evidence = classify_sponsorship(
        country="de",
        official_match=False,
        h1b_count=0,
        scan_hint="yes",
        h1b_years="2024-2026",
    )
    assert status == "likely"
    assert "indication" in evidence.lower()
    assert "not a guarantee" in evidence.lower()


def test_likely_from_h1b_threshold() -> None:
    status, evidence = classify_sponsorship(
        country="us",
        official_match=False,
        h1b_count=412,
        scan_hint="unknown",
        h1b_years="2023-2025",
    )
    assert status == "likely"
    assert "412 H-1B approvals 2023-2025" in evidence
    assert "not a guarantee" in evidence.lower()

    below, _ = classify_sponsorship(
        country="ca",
        official_match=False,
        h1b_count=9,
        scan_hint="unknown",
        h1b_years="2024-2026",
    )
    assert below == "unknown"


def test_unlikely_and_unknown() -> None:
    status, evidence = classify_sponsorship(
        country="ie",
        official_match=False,
        h1b_count=0,
        scan_hint="no",
        h1b_years="2024-2026",
    )
    assert status == "unlikely"
    assert "not offered" in evidence.lower() or "work authorization" in evidence.lower()

    status, evidence = classify_sponsorship(
        country="ca",
        official_match=False,
        h1b_count=None,
        scan_hint="unknown",
        h1b_years="2024-2026",
    )
    assert status == "unknown"
    assert "no sponsorship signal" in evidence.lower()


def test_us_verified_includes_count() -> None:
    status, evidence = classify_sponsorship(
        country="us",
        official_match=True,
        h1b_count=40,
        scan_hint="unknown",
        h1b_years="2024-2026",
    )
    assert status == "verified"
    assert evidence.startswith("Found in US H-1B employer data")
    assert "40 H-1B approvals 2024-2026" in evidence


def test_scanner_positive_and_negative() -> None:
    yes = scan_text("We offer visa sponsorship and a relocation package for this senior role.")
    assert yes.hint == "yes"
    assert "visa sponsorship" in yes.positive
    assert any("relocation" in phrase for phrase in yes.positive)

    no = scan_text("We are unable to sponsor. You must be authorized to work in the UK. Citizens only.")
    assert no.hint == "no"
    assert "unable to sponsor" in no.negative
    assert "must be authorized to work" in no.negative
    assert "citizens only" in no.negative


def test_scanner_green_card_requirement_is_negative() -> None:
    result = scan_text("Applicants must have a green card already. Security clearance is required.")
    assert result.hint == "no"
    assert any("green card" in phrase for phrase in result.negative)
    assert "security clearance" in result.negative


def test_scanner_green_card_sponsorship_is_not_negative() -> None:
    result = scan_text("The team provides green card sponsorship after the first year.")
    assert result.hint == "yes"
    assert result.negative == []
    assert "green card sponsorship" in result.positive

    mention = scan_text("Someone asked about the green card lottery in the comments.")
    assert mention.hint == "unknown"
    assert mention.negative == []


def test_scanner_no_visa_sponsorship_does_not_count_as_positive() -> None:
    result = scan_text("This role offers no visa sponsorship and requires the right to work.")
    assert result.hint == "no"
    assert "visa sponsorship" not in result.positive
    assert any("sponsorship" in phrase for phrase in result.negative)


def test_scanner_mixed_signals_are_unknown() -> None:
    result = scan_text("We can sponsor a visa, but the posting also says citizens only.")
    assert result.hint == "unknown"
    assert result.positive
    assert result.negative


def test_scanner_empty() -> None:
    result = scan_text("   ")
    assert result.hint == "unknown"
    assert result.positive == []
    assert result.negative == []
