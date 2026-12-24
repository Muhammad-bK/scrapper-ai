"""Retention (ticket T-507, SDD 13.4). Every test passes `now`; none waits on a real clock."""

from datetime import UTC, datetime, timedelta

import pytest

from src import worker
from src.collect import needs_detail
from src.db import connection
from src.delivery import pull
from src.identity import list_fingerprint
from src.models import Criteria, KeyStrength, RunKind, TaskKind
from src.retention import apply_retention, retention_due
from src.runs import start_run
from src.scheduler import tick
from src.sites import create_site, create_watch
from src.tasks import claim, complete, enqueue, get_task
from src.vacancies import SeenJob, apply_run_results, known_vacancies

NOW = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
TEXT_COLUMNS = (
    "description", "location", "employment_type", "work_arrangement", "department", "pay", "language",
)  # fmt: skip
NOTHING = {"text_removed": 0, "vacancies_deleted": 0, "runs_deleted": 0, "tasks_deleted": 0}


def ago(days: int) -> datetime:
    return NOW - timedelta(days=days)


@pytest.fixture
def site(db: str) -> int:
    return create_site("https://careers.example.test/jobs", "Example Ltd", ["careers.example.test"])


def add_vacancy(site_id: int, number: int, *, closed_days: int | None, first_seen: datetime = NOW) -> None:
    """One full vacancy with every text column filled, closed `closed_days` ago or left open."""
    listed = {"title": f"Invented role {number}", "url": f"https://careers.example.test/jobs/{number}"}
    fields = {**listed, "description": "A long description of an invented job. " * 20}
    fields.update({name: f"invented {name}" for name in TEXT_COLUMNS if name != "description"})
    job = SeenJob(
        key=f"id:{number}",
        key_strength=KeyStrength.STRONG,
        fields=fields,
        list_fingerprint=list_fingerprint(listed),
        detail_fetched=True,
        detail_ok=True,
    )
    apply_run_results(
        site_id=site_id,
        recipe_version=1,
        company_default="Example Ltd",
        seen=[job],
        dropped=0,
        before_first_complete_run=False,
        now=first_seen,
    )
    if closed_days is not None:
        with connection() as conn:
            conn.execute(
                "UPDATE vacancies SET status = 'closed', last_event = 'closed', closed_at = %s"
                " WHERE vacancy_key = %s",
                (ago(closed_days), job.key),
            )


def vacancy(number: int) -> dict | None:
    with connection() as conn:
        return conn.execute("SELECT * FROM vacancies WHERE vacancy_key = %s", (f"id:{number}",)).fetchone()


def add_run(site_id: int, days: int) -> int:
    run_id = start_run(site_id, None, RunKind.COLLECT)
    with connection() as conn:
        conn.execute("UPDATE runs SET started_at = %s WHERE id = %s", (ago(days), run_id))
    return run_id


def add_task(site_id: int | None, kind: TaskKind, state: str, days: int) -> int:
    task_id = enqueue(kind, site_id)
    finished = ago(days) if state in ("done", "failed") else None
    with connection() as conn:
        conn.execute(
            "UPDATE tasks SET state = %s, created_at = %s, finished_at = %s WHERE id = %s",
            (state, ago(days), finished, task_id),
        )
    return task_id


def retention_tasks() -> list[dict]:
    with connection() as conn:
        return conn.execute("SELECT * FROM tasks WHERE kind = 'retention' ORDER BY id").fetchall()


def date_newest_task(created_at: datetime) -> None:
    """A queued task is stamped with the database's clock; move it to the test's day."""
    with connection() as conn:
        conn.execute(
            "UPDATE tasks SET created_at = %s WHERE id = (SELECT max(id) FROM tasks)", (created_at,)
        )


# --- vacancies ---


def test_a_vacancy_closed_89_days_ago_is_untouched(site: int) -> None:
    add_vacancy(site, 1, closed_days=89)
    before = vacancy(1)

    assert apply_retention(NOW) == NOTHING
    assert vacancy(1) == before


def test_a_vacancy_closed_91_days_ago_loses_its_text_only(site: int) -> None:
    add_vacancy(site, 1, closed_days=91)
    before = vacancy(1)

    assert apply_retention(NOW) == {**NOTHING, "text_removed": 1}

    removed = dict.fromkeys(TEXT_COLUMNS)
    assert vacancy(1) == {**before, **removed, "text_removed_at": NOW}


def test_a_second_run_does_not_touch_the_row_again(site: int) -> None:
    add_vacancy(site, 1, closed_days=91)
    apply_retention(NOW)

    assert apply_retention(NOW + timedelta(days=1)) == NOTHING
    assert vacancy(1)["text_removed_at"] == NOW


def test_a_vacancy_closed_366_days_ago_is_deleted(site: int) -> None:
    add_vacancy(site, 1, closed_days=366)

    # Step 1 empties the text first, then step 2 deletes the row.
    assert apply_retention(NOW) == {**NOTHING, "text_removed": 1, "vacancies_deleted": 1}
    assert vacancy(1) is None


def test_an_open_vacancy_is_never_touched(site: int) -> None:
    add_vacancy(site, 1, closed_days=None, first_seen=ago(730))
    before = vacancy(1)

    assert apply_retention(NOW) == NOTHING
    assert vacancy(1) == before


def test_a_vacancy_without_its_text_is_in_no_pull(site: int) -> None:
    add_vacancy(site, 1, closed_days=91)
    watch_id = create_watch(site, "owner-a", Criteria())
    assert [row["vacancy_key"] for row in pull(watch_id, "owner-a", 0).vacancies] == ["id:1"]

    apply_retention(NOW)

    assert pull(watch_id, "owner-a", 0).vacancies == []



def seen_again(number: int) -> SeenJob:
    """The same invented job, listed exactly as before, with its page read again."""
    listed = {"title": f"Invented role {number}", "url": f"https://careers.example.test/jobs/{number}"}
    return SeenJob(
        key=f"id:{number}",
        key_strength=KeyStrength.STRONG,
        fields={**listed, "description": "The invented job is back and described again. " * 20},
        list_fingerprint=list_fingerprint(listed),
        detail_fetched=True,
        detail_ok=True,
    )


def test_a_returning_vacancy_without_its_text_has_its_page_read_again(site: int) -> None:
    add_vacancy(site, 1, closed_days=91)
    apply_retention(NOW)
    job = seen_again(1)

    assert needs_detail(job.key, job.list_fingerprint, known_vacancies(site))


def test_a_returning_vacancy_gets_its_text_back_and_is_pulled_again(site: int) -> None:
    add_vacancy(site, 1, closed_days=91)
    watch_id = create_watch(site, "owner-a", Criteria())
    apply_retention(NOW)
    assert pull(watch_id, "owner-a", 0).vacancies == []

    apply_run_results(
        site_id=site,
        recipe_version=1,
        company_default="Example Ltd",
        seen=[seen_again(1)],
        dropped=0,
        before_first_complete_run=False,
        now=NOW + timedelta(days=1),
    )

    row = vacancy(1)
    assert row["status"] == "open" and row["last_event"] == "reopened"
    assert row["text_removed_at"] is None
    assert row["description"].startswith("The invented job is back")
    assert [v["vacancy_key"] for v in pull(watch_id, "owner-a", 0).vacancies] == ["id:1"]


# --- runs, tasks and counts ---


def test_old_runs_are_deleted(site: int) -> None:
    add_run(site, 400)
    kept = add_run(site, 100)

    assert apply_retention(NOW) == {**NOTHING, "runs_deleted": 1}
    with connection() as conn:
        assert conn.execute("SELECT id FROM runs").fetchall() == [{"id": kept}]


def test_only_old_finished_tasks_are_deleted(site: int) -> None:
    done = add_task(site, TaskKind.COLLECT, "done", 31)
    failed = add_task(site, TaskKind.COLLECT, "failed", 31)
    recent = add_task(site, TaskKind.COLLECT, "done", 29)
    queued = add_task(site, TaskKind.COLLECT, "queued", 31)

    assert apply_retention(NOW) == {**NOTHING, "tasks_deleted": 2}
    assert get_task(done) is None and get_task(failed) is None
    assert get_task(recent) is not None and get_task(queued) is not None


def test_the_counts_cover_every_step(site: int) -> None:
    add_vacancy(site, 1, closed_days=91)
    add_vacancy(site, 2, closed_days=100)
    add_vacancy(site, 3, closed_days=400)
    add_run(site, 400)
    add_run(site, 500)
    add_task(None, TaskKind.RETENTION, "done", 40)

    assert apply_retention(NOW) == {
        "text_removed": 3,
        "vacancies_deleted": 1,
        "runs_deleted": 2,
        "tasks_deleted": 1,
    }


# --- the daily task ---


def test_retention_is_due_until_a_task_was_queued_that_day(db: str) -> None:
    assert retention_due(NOW) is True
    add_task(None, TaskKind.RETENTION, "done", 1)
    assert retention_due(NOW) is True

    enqueue(TaskKind.RETENTION, None)
    date_newest_task(NOW)

    assert retention_due(NOW) is False
    assert retention_due(NOW.replace(hour=0, minute=0)) is False
    assert retention_due(NOW.replace(hour=23, minute=59)) is False


def test_tick_queues_one_retention_task_a_day(db: str) -> None:
    tick(NOW)
    date_newest_task(NOW)
    tick(NOW + timedelta(hours=1))
    [first] = retention_tasks()
    assert first["state"] == "queued" and first["site_id"] is None

    complete(first["id"], {})
    tick(NOW + timedelta(hours=2))  # finished, but already queued today
    assert len(retention_tasks()) == 1

    tick(NOW + timedelta(days=1))
    assert [task["state"] for task in retention_tasks()] == ["done", "queued"]


@pytest.mark.parametrize("running", [False, True])
def test_tick_queues_no_second_task_while_one_is_open(db: str, running: bool) -> None:
    tick(NOW)
    date_newest_task(NOW)
    if running:
        assert claim() is not None

    tick(NOW + timedelta(days=1))

    assert len(retention_tasks()) == 1


def test_the_worker_runs_a_retention_task_and_stores_the_counts(site: int) -> None:
    add_vacancy(site, 1, closed_days=None)
    task_id = enqueue(TaskKind.RETENTION, None)

    assert worker.work_once() is True

    task = get_task(task_id)
    assert task["state"] == "done", task["error"]
    assert task["result"] == NOTHING
