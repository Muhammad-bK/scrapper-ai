import logging

import pytest

from src.logsafe import AccessLogFilter, get_logger, protect_access_log, safe_request_path, scrub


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


# --- uvicorn's access log ---


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("/v1/sites?owner_id=profile-7f3a", "/v1/sites"),
        ("/v1/watches/12/pull?owner_id=profile-7f3a&cursor=40", "/v1/watches/12/pull"),
        ("/v1/owners/profile-7f3a", "/v1/owners/[owner]"),
        ("/v1/owners/profile-7f3a?x=1", "/v1/owners/[owner]"),
        ("/health", "/health"),
    ],
)
def test_a_request_path_loses_its_query_and_owner_id(path: str, expected: str) -> None:
    assert safe_request_path(path) == expected


def test_the_access_log_line_keeps_no_owner_id(caplog: pytest.LogCaptureFixture) -> None:
    import src.api  # noqa: F401  (importing the service puts the filter in place)

    access = logging.getLogger("uvicorn.access")
    assert sum(isinstance(f, AccessLogFilter) for f in access.filters) == 1
    with caplog.at_level(logging.INFO, logger="uvicorn.access"):
        # The same call and format uvicorn uses for each request.
        line = '%s - "%s %s HTTP/%s" %d'
        access.info(line, "127.0.0.1:5000", "DELETE", "/v1/owners/profile-7f3a", "1.1", 200)
        access.info(line, "127.0.0.1:5000", "GET", "/v1/sites/3?owner_id=profile-7f3a", "1.1", 200)
    text = caplog.text
    assert "profile-7f3a" not in text
    assert "owner_id" not in text
    assert '"DELETE /v1/owners/[owner] HTTP/1.1" 200' in text
    assert '"GET /v1/sites/3 HTTP/1.1" 200' in text


def test_protecting_twice_adds_one_filter() -> None:
    protect_access_log()
    protect_access_log()
    access = logging.getLogger("uvicorn.access")
    assert sum(isinstance(f, AccessLogFilter) for f in access.filters) == 1


@pytest.mark.parametrize(
    "text",
    [
        '{"token": "abc123secret", "n": 1}',
        "{'api_key': 'abc123secret'}",
        '{"Password":"abc123secret"}',
        '{"client_secret" : "abc123secret"}',
    ],
)
def test_a_quoted_secret_value_is_removed(text: str) -> None:
    result = scrub(text)
    assert "abc123secret" not in result
    assert "[removed]" in result


def test_a_quoted_ordinary_value_is_kept() -> None:
    assert scrub('{"title": "Invented role", "keyword": "x"}') == '{"title": "Invented role", "keyword": "x"}'


def test_settings_repr_hides_the_database_addresses() -> None:
    from src.config import Settings

    settings = Settings(database_url="postgresql://u:pw-hidden@h/db", test_database_url="postgresql://u:pw2@h/p")
    assert "pw-hidden" not in repr(settings)
    assert "pw2" not in repr(settings)
