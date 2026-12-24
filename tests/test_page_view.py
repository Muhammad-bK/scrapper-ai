"""The outline of a page that the AI sees (T-404, SDD 12.4)."""

import json

import pytest

from src.page_view import build_page_view, html_view, json_view
from tests.fixture_sites import FIXTURES


def page(name: str) -> str:
    return (FIXTURES / "page_view" / name).read_text(encoding="utf-8")


def view(name: str) -> str:
    return build_page_view(page(name), "text/html; charset=utf-8")


def test_nothing_unsafe_is_in_the_view() -> None:
    out = view("unsafe.html")
    assert "SECRET" not in out
    assert "style" not in out
    assert "onclick" not in out and "onload" not in out
    assert "javascript" not in out.lower()
    assert "Text after a script stays." in out


def test_an_unclosed_embed_does_not_swallow_the_page() -> None:
    out = html_view("<div><embed src='x'><p>first</p></div><p>second</p>", 30000)
    assert "<p>first</p>" in out and "<p>second</p>" in out
    assert "embed" not in out


def test_only_the_listed_attributes_survive() -> None:
    out = view("unsafe.html")
    assert '<div id="main" class="page wide">' in out
    assert '<a class="job-link" href="/job/7">Junior Comet Engineer</a>' in out
    assert '<time itemprop="datePosted" datetime="2026-11-02">2 November</time>' in out
    assert "data-x" not in out and "DATA_VALUE" not in out
    assert "src=" not in out and "SRC_VALUE" not in out


def test_head_keeps_only_the_title() -> None:
    out = view("unsafe.html")
    assert "<title>Jobs at Example Comet Works</title>" in out
    assert "<meta" not in out


def test_layout_is_one_element_per_line_with_two_spaces_per_level() -> None:
    out = html_view("<html><body><ul><li><a href='/a'>A</a></li></ul></body></html>", 30000)
    assert out.splitlines() == [
        "<html>",
        "  <body>",
        "    <ul>",
        "      <li>",
        '        <a href="/a">A</a>',
        "      </li>",
        "    </ul>",
        "  </body>",
        "</html>",
    ]


def test_repeated_structure_is_counted() -> None:
    out = view("long_list.html")
    assert out.count('<li class="job">') == 3 + 1  # three items, and the line about the rest
    assert '[+37 more <li class="job"> like these]' in out
    assert "Invented Role 3<" in out and "Invented Role 4<" not in out


def test_three_alike_are_all_shown_and_classes_are_counted_apart() -> None:
    out = html_view("<div>" + "<p class='a'>x</p>" * 3 + "<p class='b'>y</p>" * 5 + "</div>", 30000)
    assert out.count('<p class="a">') == 3
    assert '[+2 more <p class="b"> like these]' in out
    assert '<p class="a"> like these' not in out


def test_job_data_is_announced_and_not_shown() -> None:
    out = view("job_data.html")
    assert out.splitlines()[0] == "[structured job data: present]"
    assert "LD_BLOCK" not in out and "schema.org" not in out
    assert not view("long_list.html").startswith("[structured")


def test_long_text_and_links_are_cut() -> None:
    out = html_view(f"<p>{'t' * 300}</p><a href='/{'h' * 300}'>x</a>", 30000)
    assert f"<p>{'t' * 80}…</p>" in out
    assert f'href="/{"h" * 199}…"' in out


def test_page_text_cannot_look_like_a_tag() -> None:
    out = html_view("<p>&lt;script&gt;x&lt;/script&gt;</p>", 30000)
    assert "<script>" not in out and "&lt;script&gt;" in out


def test_a_big_page_is_cut() -> None:
    body = "".join(f"<div class='c{i}'>{'word ' * 30}</div>" for i in range(12_000))
    assert len(body) > 2_000_000
    out = html_view(body, 30000)
    assert len(out) <= 30000
    assert out.endswith("[cut]")


@pytest.mark.parametrize(
    "broken",
    ["", "   ", "<!-- only -->", "<div><p>unclosed", "</p></div><<<>", "\x00<a href='x", "<script>x()"],
)
def test_broken_html_does_not_raise(broken: str) -> None:
    assert "x()" not in html_view(broken, 30000)


def test_very_deep_html_does_not_raise() -> None:
    assert len(html_view("<div>" * 5000 + "x", 30000)) <= 30000


@pytest.mark.parametrize("content_type", ["application/json", "Application/LD+JSON; charset=utf-8"])
def test_json_lists_show_two_items(content_type: str) -> None:
    body = json.dumps({"total": 50, "open": True, "next": None, "jobs": [{"id": i} for i in range(50)]})
    assert json.loads(build_page_view(body, content_type)) == {
        "total": 50,
        "open": True,
        "next": None,
        "jobs": [{"id": 0}, {"id": 1}, "[+48 more]"],
    }


def test_json_strings_are_cut() -> None:
    assert json.loads(json_view(json.dumps(["s" * 300]), 30000)) == ["s" * 80 + "…"]


def test_json_stops_below_eight_levels() -> None:
    data: object = "bottom"
    for _ in range(12):
        data = {"a": data}
    out = json_view(json.dumps(data), 30000)
    assert '"[deeper]"' in out and "bottom" not in out
    assert out.count('"a"') == 8


def test_a_big_json_view_is_cut() -> None:
    out = json_view(json.dumps({f"key{i}": i for i in range(10_000)}), 30000)
    assert len(out) <= 30000
    assert out.endswith("[cut]")


@pytest.mark.parametrize("broken", ['{"jobs": [', "not json " * 1000, "[" * 100_000, ""])
def test_broken_json_gives_plain_text(broken: str) -> None:
    out = build_page_view(broken, "application/json")
    assert out == broken.strip()[:2000]


def test_html_sent_as_json_still_loses_its_code() -> None:
    out = build_page_view(page("unsafe.html"), "application/json")
    assert "SECRET_IN_SCRIPT" not in out and "SECRET_IN_COMMENT" not in out
    assert "SECRET_HIDDEN" not in out and "SECRET_ONCLICK" not in out
    assert "Junior Comet Engineer" in out


def test_fixture_list_view_shows_what_its_recipe_uses() -> None:
    out = build_page_view((FIXTURES / "simple_html" / "list_1.html").read_text("utf-8"), "text/html")
    assert 'class="job-row"' in out
    assert 'class="job-link"' in out
