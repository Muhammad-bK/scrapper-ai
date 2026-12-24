"""Sites, watches and shared criteria (SDD 4.1, 9.1)."""

import pytest
from pydantic import ValidationError

from src.db import connection
from src.models import Criteria, SiteState
from src.sites import (
    active_watches,
    create_site,
    create_watch,
    find_site_by_url,
    get_site,
    get_watch,
    get_watch_for_owner,
    is_stopped,
    owner_watches_site,
    set_site_state,
)

SITE_URL = "https://A.example.test/careers/"


# --- Criteria ---


def test_empty_criteria_has_seven_empty_fields() -> None:
    dumped = Criteria().model_dump()
    assert len(dumped) == 7
    assert dumped == {
        "role_keywords": [],
        "excluded_title_keywords": [],
        "locations": [],
        "remote": None,
        "employment_types": [],
        "seniority": [],
        "languages": [],
    }


def test_criteria_entries_are_stripped_and_deduplicated() -> None:
    assert Criteria(role_keywords=[" Python ", "python", ""]).role_keywords == ["Python"]


@pytest.mark.parametrize(
    "field", ["role_keywords", "excluded_title_keywords", "locations", "employment_types", "seniority",
              "languages"]
)
def test_every_list_field_is_cleaned(field: str) -> None:
    assert getattr(Criteria(**{field: ["  a ", "A", " ", "b"]}), field) == ["a", "b"]


def test_fifty_one_entries_raise() -> None:
    assert len(Criteria(locations=[f"place {n}" for n in range(50)]).locations) == 50
    with pytest.raises(ValidationError):
        Criteria(locations=[f"place {n}" for n in range(51)])


def test_an_entry_of_81_characters_raises() -> None:
    assert Criteria(seniority=["x" * 80]).seniority == ["x" * 80]
    with pytest.raises(ValidationError):
        Criteria(seniority=["x" * 81])


def test_unknown_criteria_field_is_rejected() -> None:
    with pytest.raises(ValidationError):
        Criteria(email="someone@example.test")


# --- Sites ---


def test_create_site_stores_the_normalised_url_and_its_host(db: str) -> None:
    site_id = create_site(SITE_URL, "A", [])
    site = get_site(site_id)
    assert site["url"] == "https://a.example.test/careers"
    assert site["name"] == "A"
    assert site["allowed_hosts"] == ["a.example.test"]
    assert site["state"] == "registered"


def test_allowed_hosts_are_lower_cased_and_deduplicated(db: str) -> None:
    site_id = create_site(SITE_URL, "A", ["Jobs.Example.test", "jobs.example.test", "A.example.test"])
    assert get_site(site_id)["allowed_hosts"] == ["jobs.example.test", "a.example.test"]


def test_get_site_of_an_unknown_id_is_none(db: str) -> None:
    assert get_site(12345) is None


def test_the_same_url_written_differently_raises(db: str) -> None:
    create_site(SITE_URL, "A", [])
    with pytest.raises(ValueError, match="site already exists"):
        create_site("https://a.example.test:443/careers#top", "A again", [])


def test_find_site_by_a_differently_written_url(db: str) -> None:
    site_id = create_site(SITE_URL, "A", [])
    assert find_site_by_url("HTTPS://a.EXAMPLE.test/careers?utm_source=x")["id"] == site_id
    assert find_site_by_url("https://b.example.test/careers") is None


def test_set_site_state_changes_state_and_reason(db: str) -> None:
    site_id = create_site(SITE_URL, "A", [])
    before = get_site(site_id)["updated_at"]
    set_site_state(site_id, SiteState.NEEDS_ATTENTION, "structure_changed")
    site = get_site(site_id)
    assert site["state"] == "needs_attention"
    assert site["state_reason"] == "structure_changed"
    assert site["updated_at"] >= before
    set_site_state(site_id, SiteState.ACTIVE)
    site = get_site(site_id)
    assert site["state"] == "active"
    assert site["state_reason"] is None


def test_set_site_state_of_an_unknown_site_raises(db: str) -> None:
    with pytest.raises(ValueError, match="site not found"):
        set_site_state(12345, SiteState.ACTIVE)


# --- Watches ---


def _pause(watch_id: int) -> None:
    with connection() as conn:
        conn.execute("UPDATE watches SET status = 'paused' WHERE id = %s", (watch_id,))


def test_create_watch_then_get_watch_returns_the_stored_criteria(db: str) -> None:
    site_id = create_site(SITE_URL, "A", [])
    criteria = Criteria(role_keywords=["Python", " python "], locations=["Lahore"], remote=True)
    watch_id = create_watch(site_id, "owner-1", criteria)
    watch = get_watch(watch_id)
    assert watch["site_id"] == site_id
    assert watch["owner_id"] == "owner-1"
    assert watch["status"] == "active"
    assert watch["criteria"] == criteria.model_dump()
    assert Criteria.model_validate(watch["criteria"]) == criteria


def test_get_watch_of_an_unknown_id_is_none(db: str) -> None:
    assert get_watch(12345) is None


def test_a_second_watch_for_the_same_owner_raises_but_another_owner_works(db: str) -> None:
    site_id = create_site(SITE_URL, "A", [])
    first = create_watch(site_id, "owner-1", Criteria())
    with pytest.raises(ValueError, match="watch already exists"):
        create_watch(site_id, "owner-1", Criteria(locations=["Karachi"]))
    second = create_watch(site_id, "owner_2", Criteria())
    assert second != first


@pytest.mark.parametrize("owner_id", ["a b", "", "x" * 65, "name@example.test", "ünïcode"])
def test_a_bad_owner_id_raises_before_any_sql(owner_id: str) -> None:
    # No db fixture: the check must fail before a connection is ever opened.
    with pytest.raises(ValueError, match="owner_id"):
        create_watch(1, owner_id, Criteria())


def test_get_watch_for_owner_hides_another_owners_watch(db: str) -> None:
    site_id = create_site(SITE_URL, "A", [])
    watch_id = create_watch(site_id, "owner-1", Criteria(role_keywords=["Python"]))
    assert get_watch_for_owner(watch_id, "owner-1")["id"] == watch_id
    # "Not yours" and "not there" give the same answer.
    assert get_watch_for_owner(watch_id, "someone-else") is None
    assert get_watch_for_owner(12345, "owner-1") is None


def test_get_watch_for_owner_still_returns_a_paused_watch(db: str) -> None:
    site_id = create_site(SITE_URL, "A", [])
    watch_id = create_watch(site_id, "owner-1", Criteria())
    _pause(watch_id)
    assert get_watch_for_owner(watch_id, "owner-1")["status"] == "paused"


def test_active_watches_leaves_out_a_paused_watch(db: str) -> None:
    site_id = create_site(SITE_URL, "A", [])
    other_site = create_site("https://b.example.test/jobs", "B", [])
    kept = create_watch(site_id, "owner-1", Criteria(locations=["Lahore"]))
    paused = create_watch(site_id, "owner-2", Criteria())
    create_watch(other_site, "owner-3", Criteria())
    _pause(paused)
    watches = active_watches(site_id)
    assert [watch["id"] for watch in watches] == [kept]
    assert watches[0]["criteria"] == Criteria(locations=["Lahore"])
    assert isinstance(watches[0]["criteria"], Criteria)


def test_owner_watches_site_counts_a_paused_watch(db: str) -> None:
    site_id = create_site(SITE_URL, "A", [])
    other_site = create_site("https://b.example.test/jobs", "B", [])
    watch_id = create_watch(site_id, "admins", Criteria())
    _pause(watch_id)
    assert owner_watches_site(site_id, "admins") is True
    assert owner_watches_site(site_id, "no-watch") is False
    assert owner_watches_site(other_site, "admins") is False


# --- Stop switches ---


def test_is_stopped_follows_both_switches(db: str) -> None:
    site_id = create_site(SITE_URL, "A", [])
    assert is_stopped(site_id) is False
    with connection() as conn:
        conn.execute("UPDATE sites SET stopped = true WHERE id = %s", (site_id,))
    assert is_stopped(site_id) is True
    with connection() as conn:
        conn.execute("UPDATE sites SET stopped = false WHERE id = %s", (site_id,))
        conn.execute("UPDATE service_state SET value = 'true'::jsonb WHERE key = 'stop_all'")
    assert is_stopped(site_id) is True
    with connection() as conn:
        conn.execute("UPDATE service_state SET value = 'false'::jsonb WHERE key = 'stop_all'")
    assert is_stopped(site_id) is False
