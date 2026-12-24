"""A refused address makes no HTTP client: the address is checked first (SDD 6.3, E-05 cases 5 and 6)."""

import httpx
import pytest

import src.fetch
from src.models import Reason
from tests.test_fetch_redirects_robots import HOST, Sites, allow_all, fetch_error, make_fetcher, page


@pytest.mark.parametrize("address", ["127.0.0.1", "10.0.0.5", "169.254.169.254", "::1"])
def test_a_private_address_is_refused_before_any_client_is_made(
    monkeypatch: pytest.MonkeyPatch, address: str
) -> None:
    made: list[object] = []
    real_client = httpx.Client

    def counting_client(*args: object, **kwargs: object) -> httpx.Client:
        made.append(1)
        return real_client(*args, **kwargs)

    monkeypatch.setattr(src.fetch.httpx, "Client", counting_client)
    fetcher = make_fetcher(Sites({(HOST, "/jobs"): page()}), allow_all(HOST), addresses={HOST: address})

    error = fetch_error(fetcher, f"https://{HOST}/jobs")

    assert error.reason == Reason.VALIDATION_FAILED
    assert made == []


def test_a_public_address_still_makes_one_client(monkeypatch: pytest.MonkeyPatch) -> None:
    made: list[object] = []
    real_client = httpx.Client

    def counting_client(*args: object, **kwargs: object) -> httpx.Client:
        made.append(1)
        return real_client(*args, **kwargs)

    monkeypatch.setattr(src.fetch.httpx, "Client", counting_client)
    fetcher = make_fetcher(Sites({(HOST, "/jobs"): page()}), allow_all(HOST))

    fetcher.get(f"https://{HOST}/jobs")

    assert made == [1]
