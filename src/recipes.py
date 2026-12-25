"""Recipe versions and the user's decision on them (SDD 4.3, 5.3, 12.9, 14).

Saving and deciding lock the site row first, so two calls for one site run one after the other.
"""

import psycopg
from psycopg.types.json import Jsonb

from src.db import connection
from src.models import Recipe, RecipeOrigin, RecipeState, SiteState, recipe_hosts
from src.sites import _check_owner_id


def save_recipe(site_id: int, recipe: Recipe, origin: RecipeOrigin) -> dict:
    """Store a recipe as the site's next version, waiting for a decision, and return the new row."""
    with connection() as conn:
        site = _lock_site(conn, site_id)
        if site is None:
            raise ValueError("site not found")
        refused = sorted(recipe_hosts(recipe) - set(site["allowed_hosts"]))
        if refused:
            raise ValueError(f"host not allowed for this site: {refused[0]}")
        row = conn.execute(
            """
            INSERT INTO recipes (site_id, version, state, origin, body)
            SELECT %(site_id)s, COALESCE(MAX(version), 0) + 1, %(state)s, %(origin)s, %(body)s
            FROM recipes WHERE site_id = %(site_id)s
            RETURNING *
            """,
            {
                "site_id": site_id,
                "state": RecipeState.PROPOSED,
                "origin": RecipeOrigin(origin),
                "body": Jsonb(recipe.model_dump(mode="json")),
            },
        ).fetchone()
        if site["state"] in (SiteState.REGISTERED, SiteState.SETTING_UP):
            _move_site(conn, site_id, SiteState.AWAITING_APPROVAL)
    return row


def get_recipe(site_id: int, version: int) -> dict | None:
    with connection() as conn:
        return _find_recipe(conn, site_id, version)


def get_active_recipe(site_id: int) -> dict | None:
    with connection() as conn:
        return conn.execute(
            "SELECT * FROM recipes WHERE site_id = %s AND state = %s", (site_id, RecipeState.ACTIVE)
        ).fetchone()


def latest_recipe(site_id: int) -> dict | None:
    """The site's highest version, whatever its state."""
    with connection() as conn:
        return conn.execute(
            "SELECT * FROM recipes WHERE site_id = %s ORDER BY version DESC LIMIT 1", (site_id,)
        ).fetchone()


def list_recipes(site_id: int) -> list[dict]:
    """Every version of a site's recipe, newest first, without the body, the sample and the check report."""
    with connection() as conn:
        return conn.execute(
            "SELECT id, site_id, version, state, origin, proven, created_at, decided_at"
            " FROM recipes WHERE site_id = %s ORDER BY version DESC",
            (site_id,),
        ).fetchall()


def recipe_from_row(row: dict) -> Recipe:
    return Recipe.model_validate(row["body"])


def store_sample(recipe_id: int, sample: dict, validation: dict | None = None) -> None:
    """Write a recipe's sample and check report. No report clears an earlier one."""
    with connection() as conn:
        cursor = conn.execute(
            "UPDATE recipes SET sample = %s, validation = %s WHERE id = %s",
            (Jsonb(sample), None if validation is None else Jsonb(validation), recipe_id),
        )
        if cursor.rowcount == 0:
            raise ValueError("recipe not found")


def failed_checks(row: dict) -> bool:
    """True when the recipe has a stored check report that did not pass. Such a recipe is not approved."""
    validation = row["validation"]
    return validation is not None and validation.get("passed") is False


def decide_recipe(site_id: int, version: int, approve: bool, owner_id: str) -> dict:
    """Approve or reject a proposed version and return its row."""
    _check_owner_id(owner_id)
    with connection() as conn:
        site = _lock_site(conn, site_id)
        recipe = _find_recipe(conn, site_id, version)
        if site is None or recipe is None:
            raise ValueError("recipe not found")
        if recipe["state"] != RecipeState.PROPOSED:
            raise ValueError("recipe is not waiting for a decision")
        if approve:
            return _approve(conn, recipe, owner_id)
        return _reject(conn, site, recipe, owner_id)


def rollback_recipe(site_id: int, version: int, owner_id: str) -> dict:
    """Make a version that was live before live again, and return its row (SDD 14, RCP-8).

    It needs no sample: the version was approved before. `proven` keeps its value, and vacancies are
    not touched.
    """
    _check_owner_id(owner_id)
    with connection() as conn:
        site = _lock_site(conn, site_id)
        recipe = _find_recipe(conn, site_id, version)
        if site is None or recipe is None:
            raise ValueError("recipe not found")
        if recipe["state"] != RecipeState.SUPERSEDED:
            raise ValueError("only a version that was live before can be restored")
        return _make_active(conn, recipe, recipe["proven"], owner_id)


def _approve(conn: psycopg.Connection, recipe: dict, owner_id: str) -> dict:
    # A recipe whose checks found no job, only the empty marker, has never extracted a real job (12.8).
    validation = recipe["validation"]
    proven = not (validation is not None and validation.get("unproven") is True)
    return _make_active(conn, recipe, proven, owner_id)


def _make_active(conn: psycopg.Connection, recipe: dict, proven: bool, owner_id: str) -> dict:
    """Put this version live and the site back to work. The caller holds the site's lock."""
    site_id = recipe["site_id"]
    # The old one steps down first: the database allows one active recipe per site at any moment.
    conn.execute(
        "UPDATE recipes SET state = %s WHERE site_id = %s AND state = %s",
        (RecipeState.SUPERSEDED, site_id, RecipeState.ACTIVE),
    )
    row = conn.execute(
        """
        UPDATE recipes SET state = %s, proven = %s, decided_at = now(), decided_by = %s
        WHERE id = %s RETURNING *
        """,
        (RecipeState.ACTIVE, proven, owner_id, recipe["id"]),
    ).fetchone()
    _move_site(conn, site_id, SiteState.ACTIVE)
    conn.execute(
        "UPDATE sites SET consecutive_failures = 0, next_run_at = now() WHERE id = %s", (site_id,)
    )
    return row


def _reject(conn: psycopg.Connection, site: dict, recipe: dict, owner_id: str) -> dict:
    row = conn.execute(
        "UPDATE recipes SET state = %s, decided_at = now(), decided_by = %s WHERE id = %s RETURNING *",
        (RecipeState.REJECTED, owner_id, recipe["id"]),
    ).fetchone()
    if site["state"] == SiteState.AWAITING_APPROVAL:
        active = conn.execute(
            "SELECT 1 FROM recipes WHERE site_id = %s AND state = %s", (site["id"], RecipeState.ACTIVE)
        ).fetchone()
        _move_site(conn, site["id"], SiteState.ACTIVE if active else SiteState.REGISTERED)
    conn.execute("DELETE FROM recorded_pages WHERE recipe_id = %s", (recipe["id"],))
    return row


def _lock_site(conn: psycopg.Connection, site_id: int) -> dict | None:
    return conn.execute("SELECT * FROM sites WHERE id = %s FOR UPDATE", (site_id,)).fetchone()


def _find_recipe(conn: psycopg.Connection, site_id: int, version: int) -> dict | None:
    return conn.execute(
        "SELECT * FROM recipes WHERE site_id = %s AND version = %s", (site_id, version)
    ).fetchone()


def _move_site(conn: psycopg.Connection, site_id: int, state: SiteState) -> None:
    """A new state drops the reason that explained the old one."""
    conn.execute(
        "UPDATE sites SET state = %s, state_reason = NULL, updated_at = now() WHERE id = %s",
        (state, site_id),
    )
