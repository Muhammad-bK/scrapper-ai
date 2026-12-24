import unicodedata

import pytest

from src.textclean import clean_text, html_to_text, looks_like_html, main_text


def lines(text: str) -> list[str]:
    return [line for line in text.split("\n") if line]


def test_white_space_is_squeezed_and_ends_stripped():
    assert clean_text("  a \t b \n\n\n\n c  ") == "a b\n\nc"


def test_cut_at_max_chars():
    assert clean_text("x" * 10, max_chars=4) == "xxxx"


def test_control_characters_are_removed():
    assert clean_text("a\x00b\x07c") == "abc"


def test_unicode_is_normalised_to_nfc():
    assert clean_text(unicodedata.normalize("NFD", "é")) == "é"


def test_paragraphs_are_on_different_lines():
    assert lines(html_to_text("<p>One</p><p>Two</p>")) == ["One", "Two"]
    assert lines(html_to_text("<p>One</p>\n  <p>Two</p>")) == ["One", "Two"]


def test_list_items_get_a_dash():
    assert lines(html_to_text("<ul><li>A</li><li>B</li></ul>")) == ["- A", "- B"]


def test_dash_stays_with_text_wrapped_in_a_block():
    assert lines(html_to_text("<ul><li>\n <p>A</p></li></ul>")) == ["- A"]


def test_source_line_breaks_are_not_kept():
    assert html_to_text("<p>One\n   two</p>") == "One two"


def test_scripts_styles_and_comments_are_dropped():
    assert html_to_text("<div>Hi<script>alert(1)</script><style>p{}</style></div>") == "Hi"
    assert html_to_text("<div><noscript>no</noscript><template>t</template><!-- c -->Hi</div>") == "Hi"


def test_text_after_a_dropped_element_is_kept():
    assert html_to_text("<div>a <script>x()</script>b<!-- c --> d</div>") == "a b d"


@pytest.mark.parametrize("value", ["", "  \n\t ", "<!-- only a comment -->", "<script>x()</script>"])
def test_nothing_to_show_gives_an_empty_string(value):
    assert html_to_text(value) == ""


def test_plain_words_pass_through():
    assert html_to_text("plain words") == "plain words"


def test_encoding_declaration_is_accepted():
    assert html_to_text('<?xml version="1.0" encoding="utf-8"?><p>Café</p>') == "Café"


def test_looks_like_html():
    assert looks_like_html("<p>x</p>")
    assert not looks_like_html("3 < 5 and 6 > 2")


def test_main_text_of_an_article():
    sentence = "The harbour team is hiring a crane planner for the night shift."
    body = "".join(
        f"<p>{sentence} Paragraph {n} describes the work, the hours and the people in detail.</p>"
        for n in range(12)
    )
    text = main_text(f"<html><body><article><h1>Crane planner</h1>{body}</article></body></html>")
    assert text is not None
    assert sentence in text


def test_main_text_of_an_empty_page():
    assert main_text("<html></html>") is None
