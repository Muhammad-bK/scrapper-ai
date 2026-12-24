"""Recipe versions and decisions (tickets T-203 and T-407)."""

from concurrent.futures import ThreadPoolExecutor

import pytest

from src.db import connection
from src.models import Recipe, RecipeOrigin, SiteState
from src.recipes import (
    decide_recipe,
    failed_checks,
    get_active_recipe,
    get_recipe,
    recipe_from_row,
    save_recipe,
    store_sample,
)
from src.sites import create_site, get_site, set_site_state

HOST = "careers.example.test"


def _recipe(host: str = HOST) -> Recipe:
    return Recipe.model_validate(
        {
            "schema_version": 1,
            "start_urls": [f"https://{host}/jobs"],
            "listing": {
                "format": "html",
                "item": {"css": "li.job"},
                "fields": [
                    {"name": "title", "css": "a"},
                    {"name": "url", "css": "a", "attr": "href"},
                    {"name": "description", "css": "p"},
                ],
                "anchors": [{"css": "ul.jobs"}],
            },
        }
    )


@pytest.fixture
def site_id(db: str) -> int:
    return create_site(f"https://{HOST}/jobs", "Example", [HOST])


def _save(site_id: int) -> dict:
    return save_recipe(site_id, _recipe(), RecipeOrigin.HAND)


def _record_page(recipe_id: int) -> None:
    with connection() as conn:
        conn.execute(
            """
            INSERT INTO recorded_pages (recipe_id, url_hash, url_shown, role, content_type, body)
            VALUES (%s, 'hash', 'url', 'list', 'text/html', 'body')
            """,
            (recipe_id,),
        )


def _recorded_recipe_ids() -> list[int]:
    with connection() as conn:
        rows = conn.execute("SELECT recipe_id FROM recorded_pages ORDER BY recipe_id").fetchall()
    return [row["recipe_id"] for row in rows]


def _fail_site(site_id: int) -> None:
    set_site_state(site_id, SiteState.NEEDS_ATTENTION, "structure_changed")
    with connection() as conn:
        conn.execute("UPDATE sites SET consecutive_failures = 3 WHERE id = %s", (site_id,))


def test_first_save_is_version_one_and_waits_for_approval(site_id: int) -> None:
    row = _save(site_id)
    assert (row["version"], row["state"], row["origin"]) == (1, "proposed", "hand")
    assert row["proven"] is False
    assert get_site(site_id)["state"] == "awaiting_approval"


def test_second_save_is_version_two(site_id: int) -> None:
    _save(site_id)
    assert _save(site_id)["version"] == 2


def test_versions_are_counted_per_site(site_id: int) -> None:
    _save(site_id)
    other = create_site(f"https://{HOST}/other", "Other", [HOST])
    assert _save(other)["version"] == 1


def test_a_setting_up_site_moves_to_awaiting_approval(site_id: int) -> None:
    set_site_state(site_id, SiteState.SETTING_UP)
    _save(site_id)
    assert get_site(site_id)["state"] == "awaiting_approval"


def test_saving_leaves_other_site_states_alone(site_id: int) -> None:
    _fail_site(site_id)
    _save(site_id)
    site = get_site(site_id)
    assert (site["state"], site["state_reason"]) == ("needs_attention", "structure_changed")


def test_save_for_an_unknown_site_raises(db: str) -> None:
    with pytest.raises(ValueError, match="site not found"):
        _save(999)


def test_a_host_outside_the_allowed_list_writes_nothing(site_id: int) -> None:
    with pytest.raises(ValueError, match="host not allowed for this site: other.example.test"):
        save_recipe(site_id, _recipe("other.example.test"), RecipeOrigin.HAND)
    assert get_recipe(site_id, 1) is None
    assert get_site(site_id)["state"] == "registered"


def test_a_saved_recipe_reads_back_equal(site_id: int) -> None:
    _save(site_id)
    assert recipe_from_row(get_recipe(site_id, 1)) == _recipe()


def test_no_active_recipe_before_approval(site_id: int) -> None:
    _save(site_id)
    assert get_active_recipe(site_id) is None


def test_approval_makes_the_recipe_and_the_site_active(site_id: int) -> None:
    _save(site_id)
    row = decide_recipe(site_id, 1, True, "u1")
    assert (row["state"], row["proven"], row["decided_by"]) == ("active", True, "u1")
    assert row["decided_at"] is not None
    assert get_active_recipe(site_id) == row
    site = get_site(site_id)
    assert site["state"] == "active"
    assert site["next_run_at"] is not None


def test_approving_a_newer_version_supersedes_the_older_one(site_id: int) -> None:
    _save(site_id)
    decide_recipe(site_id, 1, True, "u1")
    _save(site_id)
    decide_recipe(site_id, 2, True, "u1")
    assert get_recipe(site_id, 1)["state"] == "superseded"
    assert get_active_recipe(site_id)["version"] == 2


@pytest.mark.parametrize("state", [SiteState.ACTIVE, SiteState.AWAITING_APPROVAL])
def test_rejecting_while_another_is_active_leaves_the_site_active(site_id: int, state: SiteState) -> None:
    _save(site_id)
    decide_recipe(site_id, 1, True, "u1")
    _save(site_id)
    set_site_state(site_id, state)
    row = decide_recipe(site_id, 2, False, "u2")
    assert (row["state"], row["proven"], row["decided_by"]) == ("rejected", False, "u2")
    assert row["decided_at"] is not None
    assert get_site(site_id)["state"] == "active"
    assert get_active_recipe(site_id)["version"] == 1


def test_rejecting_the_only_version_registers_the_site_again(site_id: int) -> None:
    _save(site_id)
    decide_recipe(site_id, 1, False, "u1")
    assert get_site(site_id)["state"] == "registered"


def test_rejecting_deletes_only_that_recipes_recorded_pages(site_id: int) -> None:
    first = _save(site_id)
    second = _save(site_id)
    _record_page(first["id"])
    _record_page(second["id"])
    decide_recipe(site_id, 2, False, "u1")
    assert _recorded_recipe_ids() == [first["id"]]


def test_approving_keeps_the_recorded_pages(site_id: int) -> None:
    row = _save(site_id)
    _record_page(row["id"])
    decide_recipe(site_id, 1, True, "u1")
    assert _recorded_recipe_ids() == [row["id"]]


def test_rejecting_a_repair_leaves_a_failing_site_alone(site_id: int) -> None:
    _save(site_id)
    decide_recipe(site_id, 1, True, "u1")
    _fail_site(site_id)
    _save(site_id)
    decide_recipe(site_id, 2, False, "u1")
    site = get_site(site_id)
    assert (site["state"], site["consecutive_failures"]) == ("needs_attention", 3)


def test_approving_a_repair_makes_a_failing_site_active(site_id: int) -> None:
    _save(site_id)
    decide_recipe(site_id, 1, True, "u1")
    _fail_site(site_id)
    _save(site_id)
    decide_recipe(site_id, 2, True, "u1")
    site = get_site(site_id)
    assert (site["state"], site["state_reason"], site["consecutive_failures"]) == ("active", None, 0)


@pytest.mark.parametrize("first", [True, False])
def test_deciding_the_same_version_twice_raises(site_id: int, first: bool) -> None:
    _save(site_id)
    decide_recipe(site_id, 1, first, "u1")
    with pytest.raises(ValueError, match="recipe is not waiting for a decision"):
        decide_recipe(site_id, 1, not first, "u1")


def test_deciding_an_unknown_version_or_site_raises(site_id: int) -> None:
    _save(site_id)
    with pytest.raises(ValueError, match="recipe not found"):
        decide_recipe(site_id, 99, True, "u1")
    with pytest.raises(ValueError, match="recipe not found"):
        decide_recipe(999, 1, True, "u1")


def test_an_owner_id_that_is_not_opaque_is_refused(site_id: int) -> None:
    _save(site_id)
    with pytest.raises(ValueError, match="owner_id"):
        decide_recipe(site_id, 1, True, "someone@example.test")
    assert get_recipe(site_id, 1)["state"] == "proposed"


def test_approvals_at_the_same_time_leave_one_active_recipe(site_id: int) -> None:
    versions = [_save(site_id)["version"] for _ in range(4)]
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda version: decide_recipe(site_id, version, True, "u1"), versions))
    states = sorted(get_recipe(site_id, version)["state"] for version in versions)
    assert states == ["active", "superseded", "superseded", "superseded"]


def test_saves_at_the_same_time_get_different_versions(site_id: int) -> None:
    with ThreadPoolExecutor(max_workers=4) as pool:
        rows = list(pool.map(_save, [site_id] * 4))
    assert sorted(row["version"] for row in rows) == [1, 2, 3, 4]


def test_a_stored_sample_reads_back(site_id: int) -> None:
    row = _save(site_id)
    store_sample(row["id"], {"jobs": [{"title": "Invented Job"}]})
    stored = get_recipe(site_id, 1)
    assert stored["sample"] == {"jobs": [{"title": "Invented Job"}]}
    assert stored["validation"] is None
    store_sample(row["id"], {"jobs": []}, {"passed": True})
    assert get_recipe(site_id, 1)["validation"] == {"passed": True}


def test_store_sample_for_an_unknown_recipe_raises(db: str) -> None:
    with pytest.raises(ValueError, match="recipe not found"):
        store_sample(999, {})


@pytest.mark.parametrize(
    ("validation", "proven"),
    [
        (None, True),
        ({"passed": True, "unproven": False}, True),
        ({"passed": True, "unproven": True}, False),
    ],
)
def test_approval_is_proven_unless_the_checks_found_only_the_empty_marker(
    site_id: int, validation: dict | None, proven: bool
) -> None:
    row = _save(site_id)
    store_sample(row["id"], {"jobs": []}, validation)
    decided = decide_recipe(site_id, 1, True, "u1")
    assert (decided["state"], decided["proven"]) == ("active", proven)


@pytest.mark.parametrize(
    ("validation", "failed"),
    [
        (None, False),
        ({"passed": True, "unproven": False}, False),
        ({"passed": True, "unproven": True}, False),
        ({"passed": False, "unproven": False}, True),
    ],
)
def test_failed_checks_reads_the_stored_report(site_id: int, validation: dict | None, failed: bool) -> None:
    row = _save(site_id)
    store_sample(row["id"], {"jobs": []}, validation)
    assert failed_checks(get_recipe(site_id, 1)) is failed
