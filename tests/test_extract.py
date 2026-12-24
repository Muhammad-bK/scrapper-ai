import time

import pytest

from src.extract import (
    extract_value,
    iso_date_or_none,
    marker_present,
    parse_document,
    read_count,
    select_items,
)
from src.models import Extractor, Marker

BASE = "https://careers.example.test/search?page=1"

PAGE = """<html><body>
<table id="results">
  <tr class="job" data-id="101">
    <td><a class="title" href="/job/101">  Senior
        Baker </a></td>
    <td class="posted">2026-12-01</td>
  </tr>
  <tr class="job" data-id="102"><td><a class="title" href="/job/102">Miller</a></td></tr>
  <tr class="job" data-id="103"><td><a class="title" href="/job/103">Porter</a></td></tr>
</table>
<div class="description"><p>First paragraph.</p><script>steal()</script><p>Second paragraph.</p></div>
<span class="total">1,234 jobs</span>
<span class="none">no jobs</span>
</body></html>"""


@pytest.fixture
def doc():
    return parse_document(PAGE, "html")


def html_value(node, css, field=None, **rule):
    return extract_value(node, Extractor(css=css, **rule), "html", BASE, field)


def json_value(data, path, field=None, **rule):
    return extract_value(data, Extractor(path=path, **rule), "json", BASE, field)


def test_text_has_white_space_collapsed(doc):
    assert html_value(doc, "a.title") == "Senior Baker"


@pytest.mark.parametrize("field", ["url", None])
def test_href_is_made_absolute(doc, field):
    assert html_value(doc, "a.title", field, attr="href") == "https://careers.example.test/job/101"


def test_posting_id_cut_from_a_link_stays_an_id(doc):
    assert html_value(doc, "a.title", "posting_id", attr="href", regex=r"/job/(\d+)") == "101"


def test_self_reads_the_items_own_attribute(doc):
    row = select_items(doc, Extractor(css="tr.job"), "html")[1]
    assert html_value(row, ":self", attr="data-id") == "102"


def test_nothing_matched_or_no_attribute_gives_none(doc):
    assert html_value(doc, "h1.missing") is None
    assert html_value(doc, "a.title", attr="data-missing") is None
    assert html_value(doc, "a.title", "url", attr="data-missing") is None


def test_regex_group_whole_match_and_no_match(doc):
    assert html_value(doc, "a.title", attr="href", regex=r"/job/(\d+)") == "101"
    assert html_value(doc, "a.title", attr="href", regex=r"/job/\d+") == "/job/101"
    assert html_value(doc, "a.title", attr="href", regex=r"/role/(\d+)") is None
    assert html_value(doc, "a.title", attr="href", regex=r"/job/(x)?") is None


def test_slow_regex_gives_none_quickly():
    started = time.monotonic()
    assert json_value({"t": "a" * 40 + "b"}, "$.t", regex="(a+)+$") is None
    assert time.monotonic() - started < 1


def test_template_url_encodes_the_value():
    value = json_value({"id": "a b"}, "$.id", template="https://x.example.test/jobs/{value}")
    assert value == "https://x.example.test/jobs/a%20b"


def test_url_field_resolves_json_values_and_template_results():
    assert json_value({"u": "/job/7"}, "$.u", "url") == "https://careers.example.test/job/7"
    assert json_value({"id": 7}, "$.id", "url", template="/job/{value}") == (
        "https://careers.example.test/job/7"
    )


def test_a_broken_url_gives_none():
    page = parse_document('<div><a href="http://[broken">x</a></div>', "html")
    assert html_value(page, "a", "url", attr="href") is None
    assert json_value({"u": "http://[broken"}, "$.u", "url") is None


def test_description_keeps_paragraphs_and_drops_script(doc):
    value = html_value(doc, "div.description", "description")
    assert "First paragraph." in value.split("\n")
    assert "Second paragraph." in value.split("\n")
    assert "steal" not in value


@pytest.mark.parametrize(
    ("raw", "date_format", "expected"),
    [
        ("2026-12-01", None, "2026-12-01"),
        ("yesterday", None, None),
        ("01.12.2026", "%d.%m.%Y", "2026-12-01"),
        ("01.12.2026 09:30", "%d.%m.%Y %H:%M", "2026-12-01T09:30:00"),
        ("December 1", "%d.%m.%Y", None),
    ],
)
def test_posted_at(raw, date_format, expected):
    assert json_value({"d": raw}, "$.d", "posted_at", date_format=date_format) == expected


def test_iso_date_or_none():
    assert iso_date_or_none("2026-12-01T10:00:00+05:00") == "2026-12-01T10:00:00+05:00"
    assert iso_date_or_none("2026-13-01") is None
    assert iso_date_or_none("") is None


def test_long_values_are_cut():
    data = {"t": "x" * 60_000}
    assert len(json_value({"t": "x" * 2000}, "$.t", "title")) == 1000
    assert len(json_value(data, "$.t", "description")) == 50_000


def test_json_values():
    assert json_value({"title": "X"}, "$.title") == "X"
    assert json_value({"n": 42}, "$.n") == "42"
    assert json_value({"b": True}, "$.b") == "true"
    for nothing in ({"v": 1}, [1], None, "", "   "):
        assert json_value({"v": nothing}, "$.v") is None
    assert json_value({}, "$.v") is None


def test_json_lone_surrogate_does_not_crash():
    data = parse_document('{"id": "a\\ud800"}', "json")
    assert json_value(data, "$.id", template="/j/{value}") == "/j/a%3F"


def test_json_description_with_html_becomes_text():
    value = json_value({"d": "<p>A</p><p>B</p>"}, "$.d", "description")
    assert [line for line in value.split("\n") if line] == ["A", "B"]


@pytest.mark.parametrize("fmt", ["html", "json"])
def test_main_text_is_refused(fmt):
    with pytest.raises(ValueError, match="main_text is handled by the detail pass"):
        extract_value({}, Extractor(main_text=True), fmt, BASE, "description")


def test_marker_css(doc):
    assert marker_present(doc, PAGE, Marker(css="table#results"), "html")
    assert not marker_present(doc, PAGE, Marker(css="table#other"), "html")


def test_marker_path():
    data = {"jobs": [], "total": 0, "name": "", "meta": {}, "gone": None}
    assert marker_present(data, "", Marker(path="$.total"), "json")
    for path in ("$.jobs", "$.name", "$.meta", "$.gone", "$.missing"):
        assert not marker_present(data, "", Marker(path=path), "json")


def test_marker_text(doc):
    assert marker_present(doc, PAGE, Marker(text="senior"), "html")
    assert not marker_present(doc, PAGE, Marker(text="No jobs match your search"), "html")


def test_read_count(doc):
    assert read_count(doc, Extractor(css="span.total"), "html") == 1234
    assert read_count(doc, Extractor(css="span.none"), "html") is None
    assert read_count(doc, Extractor(css="span.missing"), "html") is None
    assert read_count({"total": 12}, Extractor(path="$.total"), "json") == 12


def test_select_items(doc):
    assert len(select_items(doc, Extractor(css="tr.job"), "html")) == 3
    assert select_items({"jobs": [1, 2]}, Extractor(path="$.jobs[*]"), "json") == [1, 2]


@pytest.mark.parametrize(
    ("text", "fmt"),
    [("", "html"), ("  \n", "html"), ("<!-- only -->", "html"), ("{", "json"), ("[" * 100_000, "json")],
)
def test_unreadable_documents_raise_value_error(text, fmt):
    with pytest.raises(ValueError):
        parse_document(text, fmt)


def test_external_entities_are_not_resolved(tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("SECRET")
    page = (
        '<?xml version="1.0" encoding="utf-8"?>'
        f'<!DOCTYPE html [<!ENTITY x SYSTEM "file://{secret}">]><html><body><p>&x;</p></body></html>'
    )
    assert "SECRET" not in parse_document(page, "html").text_content()
