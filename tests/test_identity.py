import hashlib

import pytest

from src.identity import assign_keys, canonical_url, list_fingerprint, normalize_site_url
from src.models import KeyStrength

MESSY = "HTTPS://Careers.Example.org/Job/1/?utm_source=x&b=2&a=1#top"


def test_canonical_url_cleans_and_sorts() -> None:
    assert canonical_url(MESSY) == "https://careers.example.org/Job/1?a=1&b=2"


def test_canonical_url_keeps_the_root_path() -> None:
    assert canonical_url("https://a.example.test/") == "https://a.example.test/"


def test_canonical_url_removes_tracking_parameters() -> None:
    assert canonical_url("https://a.example.test/j?ref=abc&id=7") == "https://a.example.test/j?id=7"
    all_tracking = "https://a.example.test/j?utm_campaign=c&gclid=1&fbclid=2&source=3&src=4"
    assert canonical_url(all_tracking) == "https://a.example.test/j"


def test_canonical_url_sorts_by_name_then_value_without_re_encoding() -> None:
    url = "https://a.example.test/j?t=b%20c&a1=0&t=a+d&a=2"
    assert canonical_url(url) == "https://a.example.test/j?a=2&a1=0&t=a+d&t=b%20c"


@pytest.mark.parametrize(
    "url",
    [MESSY, "https://a.example.test/", "https://a.example.test/x//?b=&a&&c=%26", "https://a.example.test//"],
)
def test_canonical_url_twice_is_the_same_as_once(url: str) -> None:
    assert canonical_url(canonical_url(url)) == canonical_url(url)


def test_normalize_site_url_removes_the_default_port() -> None:
    assert normalize_site_url("https://a.example.test:443/careers/") == "https://a.example.test/careers"
    assert normalize_site_url("HTTP://A.Example.Test:80/careers") == "http://a.example.test/careers"


def test_normalize_site_url_keeps_other_ports() -> None:
    assert normalize_site_url("http://a.example.test:443/c") == "http://a.example.test:443/c"
    assert normalize_site_url("https://a.example.test:8443/c") == "https://a.example.test:8443/c"


def test_list_fingerprint_ignores_field_order() -> None:
    first = list_fingerprint({"title": "Baker", "location": "Munich"})
    assert first == list_fingerprint({"location": "Munich", "title": "Baker"})
    assert first == hashlib.sha256(b"location=Munich\ntitle=Baker").hexdigest()


def test_list_fingerprint_changes_with_a_value() -> None:
    assert list_fingerprint({"title": "Baker"}) != list_fingerprint({"title": "Cook"})


def job(title: str = "Baker", url: str = "https://a.example.test/job/1", **more: str) -> dict[str, str]:
    return {"title": title, "url": url, **more}


def test_posting_id_gives_a_strong_key() -> None:
    assert assign_keys([job(posting_id="101")]) == [("id:101", KeyStrength.STRONG)]


@pytest.mark.parametrize("extra", [{}, {"posting_id": ""}])
def test_unique_url_gives_a_medium_key(extra: dict[str, str]) -> None:
    url = "HTTPS://A.example.test/job/1/?utm_source=x"
    assert assign_keys([job(url=url, **extra)]) == [
        ("url:https://a.example.test/job/1", KeyStrength.MEDIUM)
    ]


def test_shared_url_gives_different_weak_keys() -> None:
    first, second = assign_keys([job("Baker"), job("Cook")])
    digest = hashlib.sha256(b"Baker\n\nhttps://a.example.test/job/1").hexdigest()
    assert first == (f"weak:{digest[:32]}", KeyStrength.WEAK)
    assert second[1] == KeyStrength.WEAK
    assert first[0] != second[0]


def test_equal_jobs_get_numbered_keys() -> None:
    same = job(location="Munich")
    keys = [key for key, _strength in assign_keys([same, same, same])]
    assert keys[1:] == [f"{keys[0]}#2", f"{keys[0]}#3"]


def test_numbered_keys_never_collide_with_a_posting_id() -> None:
    jobs = [job(posting_id="7#2"), job(posting_id="7"), job(posting_id="7")]
    assert [key for key, _strength in assign_keys(jobs)] == ["id:7#2", "id:7", "id:7#3"]


def test_result_keeps_length_and_order() -> None:
    jobs = [job(posting_id="2"), job(url="https://a.example.test/job/9"), job(posting_id="1")]
    assert [key for key, _strength in assign_keys(jobs)] == [
        "id:2",
        "url:https://a.example.test/job/9",
        "id:1",
    ]
    assert assign_keys([]) == []
