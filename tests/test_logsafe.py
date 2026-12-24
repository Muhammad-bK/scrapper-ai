import logging

import pytest

from src.logsafe import get_logger, scrub


def test_url_query_string_is_removed() -> None:
    result = scrub("GET https://a.example/jobs?page=2&token=abc failed")
    assert result == "GET https://a.example/jobs failed"


def test_every_url_loses_its_whole_query() -> None:
    result = scrub("HTTP://a.example/x?q=O'Brien then https://b.example/y?z=9")
    assert result == "HTTP://a.example/x then https://b.example/y"


def test_authorization_value_is_removed_to_the_end_of_the_line() -> None:
    assert scrub("Authorization: Bearer abc.def") == "Authorization: [removed]"
    assert scrub("authorization: Basic abc==\nnext") == "authorization: [removed]\nnext"


def test_bearer_value_is_removed() -> None:
    assert scrub("sent Bearer abc.def twice") == "sent Bearer [removed] twice"


@pytest.mark.parametrize("name", ["key", "token", "secret", "password", "api_key", "apikey", "API_KEY"])
def test_named_values_are_removed(name: str) -> None:
    assert scrub(f"{name}=hunter2&next") == f"{name}=[removed]&next"


def test_password_is_removed_and_the_rest_is_kept() -> None:
    assert scrub("password=hunter2 next") == "password=[removed] next"
    assert scrub('password="hunter2" next') == 'password="[removed]" next'


def test_email_address_is_replaced() -> None:
    assert scrub("mail someone@example.com now") == "mail [email] now"


def test_long_text_is_cut() -> None:
    result = scrub("x" * 5000)
    assert result == "x" * 2000 + "…"
    assert scrub("abcdef", max_chars=3) == "abc…"


def test_secret_across_the_cut_is_removed_first() -> None:
    assert "hunter" not in scrub("x" * 1985 + " password=hunter2")


def test_clean_text_is_unchanged() -> None:
    text = "Run 12 found 3 new jobs at https://a.example/jobs in 4.2 s."
    assert scrub(text) == text


def test_get_logger_sets_up_one_handler() -> None:
    first = get_logger("x")
    second = get_logger("x")
    parent = logging.getLogger("scraper")
    assert first is second
    assert first.name == "scraper.x"
    assert len(parent.handlers) == 1
    assert parent.level == logging.INFO
