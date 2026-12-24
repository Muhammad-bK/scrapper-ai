"""The recipe models accept the SDD 5.1 example and reject everything outside SDD 5.2 and 5.3."""

import copy
import typing
from collections.abc import Callable
from typing import Any

import pytest
from pydantic import BaseModel, ValidationError

from src.models import (
    Detail,
    Extractor,
    FieldName,
    FieldRule,
    Limits,
    Listing,
    Marker,
    Pagination,
    Recipe,
    recipe_hosts,
)

# The example from SDD 5.1, written as a Python dict.
EXAMPLE: dict[str, Any] = {
    "schema_version": 1,
    "start_urls": ["https://careers.example.org/search"],
    "listing": {
        "format": "html",
        "item": {"css": "tr.job-row"},
        "fields": [
            {"name": "title", "css": "a.job-link"},
            {"name": "url", "css": "a.job-link", "attr": "href"},
            {"name": "location", "css": "td.location"},
            {"name": "posting_id", "css": "a.job-link", "attr": "href", "regex": "/job/(\\d+)"},
        ],
        "pagination": {"kind": "param", "param": "startrow", "start": 0, "step": 25},
        "count": {"css": "span.total", "regex": "(\\d+)"},
        "anchors": [{"css": "table#results"}],
        "empty_marker": {"text": "No jobs match your search"},
    },
    "detail": {
        "format": "html",
        "fields": [
            {"name": "description", "css": "div.job-description"},
            {"name": "posted_at", "css": "meta[itemprop=datePosted]", "attr": "content"},
        ],
        "structured_data": "fallback",
    },
    "limits": {"max_pages": 50, "max_requests": 800, "max_megabytes": 100, "max_seconds": 1800},
    "notes": "Hand-written. List shows 25 jobs per page.",
}


def example() -> dict[str, Any]:
    return copy.deepcopy(EXAMPLE)


def rejected(data: dict[str, Any]) -> str:
    with pytest.raises(ValidationError) as caught:
        Recipe.model_validate(data)
    return str(caught.value)


def json_listing() -> dict[str, Any]:
    data = example()
    data["listing"] = {
        "format": "json",
        "item": {"path": "$.jobs[*]"},
        "fields": [
            {"name": "title", "path": "$.title"},
            {"name": "url", "path": "$.url"},
        ],
        "anchors": [{"path": "$.jobs"}],
    }
    return data


# --- The valid example ---


def test_example_loads() -> None:
    recipe = Recipe.model_validate(example())
    assert recipe.listing.pagination.kind == "param"
    assert recipe.detail is not None
    assert recipe.detail.fields[0].name == "description"


def test_round_trip_gives_equal_object() -> None:
    recipe = Recipe.model_validate(example())
    assert Recipe.model_validate(recipe.model_dump()) == recipe


def test_json_round_trip_gives_equal_object() -> None:
    recipe = Recipe.model_validate(example())
    assert Recipe.model_validate_json(recipe.model_dump_json()) == recipe


def test_json_listing_loads() -> None:
    Recipe.model_validate(json_listing())


def test_defaults_from_the_sdd() -> None:
    data = example()
    del data["limits"]
    del data["listing"]["pagination"]
    data["detail"] = {"fields": [{"name": "description", "main_text": True}]}
    recipe = Recipe.model_validate(data)
    assert recipe.limits == Limits(max_pages=50, max_requests=800, max_megabytes=100, max_seconds=1800)
    assert recipe.listing.pagination == Pagination(kind="none", start=1, step=1)
    assert recipe.detail is not None
    assert recipe.detail.format == "html"
    assert recipe.detail.structured_data == "fallback"


def test_recipe_hosts_for_example() -> None:
    assert recipe_hosts(Recipe.model_validate(example())) == {"careers.example.org"}


def test_recipe_hosts_lower_case_and_url_template() -> None:
    data = example()
    data["start_urls"] = ["https://Careers.Example.ORG/search", "http://jobs.example.org:8080/a"]
    data["detail"]["url_template"] = "https://API.example.net/job/{posting_id}"
    hosts = recipe_hosts(Recipe.model_validate(data))
    assert hosts == {"careers.example.org", "jobs.example.org", "api.example.net"}


# --- Closed shape: unknown keys ---


@pytest.mark.parametrize(
    "place",
    [
        lambda d: d,
        lambda d: d["listing"],
        lambda d: d["listing"]["fields"][0],
        lambda d: d["listing"]["item"],
        lambda d: d["listing"]["pagination"],
        lambda d: d["listing"]["anchors"][0],
        lambda d: d["detail"],
        lambda d: d["detail"]["fields"][0],
        lambda d: d["limits"],
    ],
    ids=["top", "listing", "field", "item", "pagination", "anchor", "detail", "detail_field", "limits"],
)
def test_unknown_key_rejected(place: Callable[[dict[str, Any]], dict[str, Any]]) -> None:
    data = example()
    place(data)["script"] = "anything"
    assert "Extra inputs are not permitted" in rejected(data)


@pytest.mark.parametrize("model", [Extractor, FieldRule, Marker, Pagination, Listing, Detail, Limits, Recipe])
def test_every_model_forbids_extra(model: type[BaseModel]) -> None:
    assert model.model_config.get("extra") == "forbid"


# --- Rules R1 to R13 (SDD 5.3) ---


def test_r1_extractor_needs_one_source() -> None:
    data = example()
    data["listing"]["item"] = {}
    assert "R1" in rejected(data)


def test_r1_extractor_not_two_sources() -> None:
    data = example()
    data["listing"]["item"] = {"css": "tr", "path": "$.jobs[*]"}
    assert "R1" in rejected(data)


def test_r1_css_and_main_text() -> None:
    data = example()
    data["detail"]["fields"][0]["main_text"] = True
    assert "R1" in rejected(data)


def test_r2_attr_without_css() -> None:
    data = json_listing()
    data["listing"]["fields"][1]["attr"] = "href"
    assert "R2" in rejected(data)


def test_r3_main_text_on_other_detail_field() -> None:
    data = example()
    data["detail"]["fields"].append({"name": "company", "main_text": True})
    assert "R3" in rejected(data)


def test_r3_main_text_on_description_allowed() -> None:
    data = example()
    data["detail"]["fields"][0] = {"name": "description", "main_text": True}
    Recipe.model_validate(data)


def test_r4_regex_must_compile() -> None:
    data = example()
    data["listing"]["fields"][3]["regex"] = "/job/(\\d+"
    assert "R4" in rejected(data)


def test_r5_template_needs_value_once() -> None:
    data = example()
    data["listing"]["fields"][1]["template"] = "https://careers.example.org/job"
    assert "R5" in rejected(data)
    data["listing"]["fields"][1]["template"] = "https://careers.example.org/{value}/{value}"
    assert "R5" in rejected(data)


def test_r5_template_with_value_once_allowed() -> None:
    data = example()
    data["listing"]["fields"][1]["template"] = "https://careers.example.org/job/{value}"
    Recipe.model_validate(data)


def test_r6_date_format_on_detail_field() -> None:
    data = example()
    data["detail"]["fields"][0]["date_format"] = "%Y-%m-%d"
    assert "R6" in rejected(data)


def test_r6_date_format_on_listing_field() -> None:
    data = example()
    data["listing"]["fields"][2]["date_format"] = "%Y-%m-%d"
    assert "R6" in rejected(data)


def test_r6_date_format_on_item() -> None:
    data = example()
    data["listing"]["item"]["date_format"] = "%Y-%m-%d"
    assert "R6" in rejected(data)


@pytest.mark.parametrize("name", ["posted_at", "updated_at", "closes_at"])
def test_r6_date_format_on_date_fields_allowed(name: str) -> None:
    data = example()
    data["listing"]["fields"].append({"name": name, "css": "td.date", "date_format": "%d/%m/%Y"})
    Recipe.model_validate(data)


def test_r7_marker_needs_exactly_one() -> None:
    data = example()
    data["listing"]["anchors"] = [{"css": "table#results", "text": "Results"}]
    assert "R7" in rejected(data)
    data["listing"]["anchors"] = [{}]
    assert "R7" in rejected(data)


def test_r8_html_listing_field_uses_css() -> None:
    data = example()
    data["listing"]["fields"][2] = {"name": "location", "path": "$.location"}
    assert "R8" in rejected(data)


def test_r8_html_listing_pagination_next_uses_css() -> None:
    data = example()
    data["listing"]["pagination"] = {"kind": "next_link", "next": {"path": "$.next"}}
    assert "R8" in rejected(data)


def test_r8_json_listing_item_uses_path() -> None:
    data = json_listing()
    data["listing"]["item"] = {"css": "tr.job-row"}
    assert "R8" in rejected(data)


def test_r8_json_listing_count_uses_path() -> None:
    data = json_listing()
    data["listing"]["count"] = {"css": "span.total"}
    assert "R8" in rejected(data)


def test_r8_listing_field_main_text() -> None:
    data = example()
    data["listing"]["fields"][2] = {"name": "location", "main_text": True}
    assert "R8" in rejected(data)


def test_r9_listing_needs_title_and_url() -> None:
    data = example()
    data["listing"]["fields"] = [f for f in data["listing"]["fields"] if f["name"] != "url"]
    assert "R9" in rejected(data)


def test_r9_duplicate_listing_field() -> None:
    data = example()
    data["listing"]["fields"].append({"name": "location", "css": "td.place"})
    assert "R9" in rejected(data)


def test_r9_duplicate_detail_field() -> None:
    data = example()
    data["detail"]["fields"].append({"name": "description", "css": "div.more"})
    assert "R9" in rejected(data)


def test_r10_next_link_needs_next() -> None:
    data = example()
    data["listing"]["pagination"] = {"kind": "next_link"}
    assert "R10" in rejected(data)


def test_r10_param_needs_param() -> None:
    data = example()
    del data["listing"]["pagination"]["param"]
    assert "R10" in rejected(data)


def test_r11_no_detail_needs_description() -> None:
    data = example()
    del data["detail"]
    assert "R11" in rejected(data)
    data["listing"]["fields"].append({"name": "description", "css": "td.summary"})
    Recipe.model_validate(data)


def test_r12_url_template_needs_posting_id_placeholder() -> None:
    data = example()
    data["detail"]["url_template"] = "https://careers.example.org/job/{id}"
    assert "R12" in rejected(data)


def test_r12_url_template_no_other_placeholder() -> None:
    data = example()
    data["detail"]["url_template"] = "https://careers.example.org/{lang}/job/{posting_id}"
    assert "R12" in rejected(data)


def test_r12_url_template_needs_posting_id_field() -> None:
    data = example()
    data["listing"]["fields"] = [f for f in data["listing"]["fields"] if f["name"] != "posting_id"]
    data["detail"]["url_template"] = "https://careers.example.org/job/{posting_id}"
    assert "R12" in rejected(data)


def test_r12_valid_url_template_allowed() -> None:
    data = example()
    data["detail"]["url_template"] = "https://careers.example.org/job/{posting_id}"
    Recipe.model_validate(data)


@pytest.mark.parametrize(
    "url", ["ftp://careers.example.org/", "careers.example.org/search", "javascript:alert(1)", "https://"]
)
def test_r13_start_url_scheme(url: str) -> None:
    data = example()
    data["start_urls"] = [url]
    assert "R13" in rejected(data)


# --- Types and limits from SDD 5.2 ---


def test_schema_version_2_rejected() -> None:
    data = example()
    data["schema_version"] = 2
    rejected(data)


def test_salary_field_rejected() -> None:
    data = example()
    data["listing"]["fields"].append({"name": "salary", "css": "td.salary"})
    assert "name" in rejected(data)


def test_field_names_match_sdd() -> None:
    assert set(typing.get_args(FieldName)) == {
        "title", "url", "description", "company", "location", "posting_id",
        "posted_at", "updated_at", "closes_at", "employment_type",
        "work_arrangement", "department", "pay", "language",
    }  # fmt: skip


def test_css_301_characters_rejected() -> None:
    data = example()
    data["listing"]["item"]["css"] = "a" * 301
    assert "at most 300 characters" in rejected(data)
    data["listing"]["item"]["css"] = "a" * 300
    Recipe.model_validate(data)


def test_max_requests_5000_rejected() -> None:
    data = example()
    data["limits"]["max_requests"] = 5000
    assert "max_requests" in rejected(data)


@pytest.mark.parametrize(
    ("where", "key", "value"),
    [
        ("limits", "max_pages", 201),
        ("limits", "max_pages", 0),
        ("limits", "max_megabytes", 501),
        ("limits", "max_seconds", 9),
        ("limits", "max_seconds", 3601),
        ("pagination", "start", 100001),
        ("pagination", "start", -1),
        ("pagination", "step", 0),
        ("pagination", "step", 1001),
        ("pagination", "param", "p" * 41),
        ("top", "notes", "n" * 501),
        ("field", "path", "p" * 201),
        ("field", "attr", "a" * 51),
        ("field", "regex", "r" * 201),
        ("field", "template", "{value}" + "t" * 294),
        ("field", "date_format", "%" * 41),
        ("anchor", "text", "x" * 201),
        ("detail", "url_template", "https://careers.example.org/{posting_id}" + "x" * 261),
    ],
)
def test_sdd_limits_enforced(where: str, key: str, value: object) -> None:
    data = example()
    target = {
        "limits": data["limits"],
        "pagination": data["listing"]["pagination"],
        "top": data,
        "field": data["listing"]["fields"][2],
        "anchor": data["listing"]["anchors"][0],
        "detail": data["detail"],
    }[where]
    target[key] = value
    rejected(data)


def test_start_urls_count_limits() -> None:
    data = example()
    data["start_urls"] = []
    rejected(data)
    data["start_urls"] = [f"https://careers.example.org/{i}" for i in range(6)]
    rejected(data)


def test_listing_fields_count_limits() -> None:
    data = example()
    data["listing"]["fields"] = data["listing"]["fields"][:1]
    rejected(data)


def test_anchor_count_limits() -> None:
    data = example()
    data["listing"]["anchors"] = []
    rejected(data)
    data["listing"]["anchors"] = [{"css": f"div.a{i}"} for i in range(6)]
    rejected(data)


def test_unknown_pagination_kind_rejected() -> None:
    data = example()
    data["listing"]["pagination"]["kind"] = "infinite_scroll"
    rejected(data)


def test_unknown_listing_format_rejected() -> None:
    data = example()
    data["listing"]["format"] = "xml"
    rejected(data)
