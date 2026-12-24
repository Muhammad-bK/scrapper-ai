"""Reading `JobPosting` JSON-LD blocks (SDD 7.4). Every page here is hand-written."""

import json
from pathlib import Path
from typing import Any

import pytest

from src.structured import fields_from_posting, find_job_postings

FIXTURES = Path(__file__).resolve().parent.parent / "data" / "fixtures"
POSTING = {"@type": "JobPosting", "title": "Baker"}


def block(text: str) -> str:
    return f'<script type="application/ld+json">{text}</script>'


def page(*blocks: str) -> str:
    return f"<!DOCTYPE html><html><head>{''.join(blocks)}</head><body><p>Jobs</p></body></html>"


def json_page(data: Any) -> str:
    return page(block(json.dumps(data)))


def test_one_block_gives_one_posting() -> None:
    assert find_job_postings(json_page(POSTING)) == [POSTING]


def test_a_top_level_list() -> None:
    assert find_job_postings(json_page([{"@type": "Organization"}, POSTING])) == [POSTING]


def test_a_top_level_graph() -> None:
    assert find_job_postings(json_page({"@graph": [{"@type": "WebPage"}, POSTING]})) == [POSTING]


def test_type_may_be_a_list() -> None:
    posting = {"@type": ["JobPosting", "Thing"]}
    assert find_job_postings(json_page(posting)) == [posting]


@pytest.mark.parametrize(
    "data",
    [
        {"mainEntity": POSTING},
        [[POSTING]],
        [{"@graph": [POSTING]}],
        {"@graph": [{"@graph": [POSTING]}]},
        {"@graph": POSTING},
        "JobPosting",
        None,
        {"@type": {"JobPosting": 1}},
    ],
)
def test_nothing_deeper_or_of_another_shape(data: Any) -> None:
    assert find_job_postings(json_page(data)) == []


@pytest.mark.parametrize(
    "bad",
    ["{not json", "", "[" * 100_000, '{"a": ' + "9" * 5_000 + "}"],
    ids=["broken", "empty", "deep", "huge-number"],
)
def test_a_bad_block_is_skipped(bad: str) -> None:
    assert find_job_postings(page(block(bad), block(json.dumps(POSTING)))) == [POSTING]


def test_a_block_over_the_size_limit_is_skipped() -> None:
    text = json.dumps(POSTING)
    assert find_job_postings(page(block(text.ljust(500_000)))) == [POSTING]
    assert find_job_postings(page(block(text.ljust(500_001)))) == []


@pytest.mark.parametrize(
    "html", ["", "   ", "<!-- only a comment -->", page(), page("<script>var a;</script>")]
)
def test_no_json_ld(html: str) -> None:
    assert find_job_postings(html) == []


def test_a_page_that_declares_its_encoding() -> None:
    html = '<?xml version="1.0" encoding="utf-8"?>' + json_page({**POSTING, "title": "Bäcker"})
    assert find_job_postings(html)[0]["title"] == "Bäcker"


def address(locality: str, region: str | None, country: Any) -> dict:
    return {
        "@type": "Place",
        "address": {"addressLocality": locality, "addressRegion": region, "addressCountry": country},
    }


def test_a_full_posting_gives_all_nine_fields() -> None:
    posting = {
        "@type": "JobPosting",
        "title": "  Night   Baker ",
        "description": "Bake bread.",
        "datePosted": "2026-12-01",
        "validThrough": "2027-01-31T23:59:00+01:00",
        "employmentType": "FULL_TIME",
        "hiringOrganization": {"@type": "Organization", "name": "Example Crumb Works"},
        "jobLocation": address("Munich", "BY", {"@type": "Country", "name": "DE"}),
        "identifier": {"@type": "PropertyValue", "value": "B-17"},
        "jobLocationType": "TELECOMMUTE",
    }
    assert fields_from_posting(posting) == {
        "title": "Night Baker",
        "description": "Bake bread.",
        "posted_at": "2026-12-01",
        "closes_at": "2027-01-31T23:59:00+01:00",
        "employment_type": "FULL_TIME",
        "company": "Example Crumb Works",
        "location": "Munich, BY, DE",
        "posting_id": "B-17",
        "work_arrangement": "TELECOMMUTE",
    }


def test_employment_types_are_joined() -> None:
    fields = fields_from_posting({"employmentType": ["FULL_TIME", "PART_TIME"]})
    assert fields == {"employment_type": "FULL_TIME, PART_TIME"}


def test_two_locations() -> None:
    places = [address("Munich", "BY", "DE"), address("Berlin", None, "DE")]
    assert fields_from_posting({"jobLocation": places}) == {"location": "Munich, BY, DE | Berlin, DE"}


def test_plain_values_are_used_as_they_are() -> None:
    posting = {
        "hiringOrganization": "Example Crumb Works",
        "jobLocation": {"address": "1 Oven Lane, Munich"},
        "identifier": 4711,
    }
    assert fields_from_posting(posting) == {
        "company": "Example Crumb Works",
        "location": "1 Oven Lane, Munich",
        "posting_id": "4711",
    }


def test_a_date_that_is_not_iso_is_left_out() -> None:
    assert fields_from_posting({"datePosted": "last week"}) == {}


def test_a_html_description_becomes_text() -> None:
    fields = fields_from_posting({"description": "<p>Bake <b>bread</b>.</p><ul><li>Early starts</li></ul>"})
    assert fields == {"description": "Bake bread.\n\n- Early starts"}


def test_long_values_are_cut() -> None:
    fields = fields_from_posting(
        {
            "title": "t" * 2_000,
            "description": "d" * 60_000,
            "hiringOrganization": "c" * 2_000,
            "jobLocation": [{"address": "x" * 600}] * 3,
        }
    )
    assert {field: len(value) for field, value in fields.items()} == {
        "title": 1_000,
        "description": 50_000,
        "company": 1_000,
        "location": 1_000,
    }


def test_unclosed_tags_stay_plain_text() -> None:
    value = "a > b " + "<a" * 200_000
    assert fields_from_posting({"description": value})["description"] == value[:50_000]


def test_an_empty_posting() -> None:
    assert fields_from_posting({}) == {}


@pytest.mark.parametrize("value", [None, True, "", "  ", [], {}, [None, {}], {"name": {}, "value": []}])
def test_values_of_the_wrong_shape_are_left_out(value: Any) -> None:
    keys = [
        "title",
        "description",
        "datePosted",
        "validThrough",
        "employmentType",
        "hiringOrganization",
        "jobLocation",
        "identifier",
        "jobLocationType",
    ]
    assert fields_from_posting(dict.fromkeys(keys, value)) == {}
    assert fields_from_posting({"jobLocation": {"address": value}, "identifier": {"value": value}}) == {}


def test_a_lone_surrogate_can_still_be_stored() -> None:
    [posting] = find_job_postings(page(block('{"@type": "JobPosting", "title": "Baker \\ud800"}')))
    assert fields_from_posting(posting) == {"title": "Baker ?"}


def test_fixture_job_104() -> None:
    html = (FIXTURES / "simple_html" / "job_104.html").read_text(encoding="utf-8")
    [posting] = find_job_postings(html)
    fields = fields_from_posting(posting)
    assert fields["employment_type"] == "PART_TIME"
    assert fields["closes_at"] == "2027-01-31"
