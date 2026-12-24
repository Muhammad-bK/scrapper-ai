"""Policy code for AI answers (SDD 12.4 `AiStep`, SDD 12.6; SEC-10, SEC-1).

The AI can only ask. This module decides, with plain code, before anything happens.

It never fetches, never calls the AI and never touches the database. Every reason is a fixed
sentence written here: it never repeats the URL, the notes or any other text the AI wrote, because
that text may itself come from a website. Anything this module cannot judge is refused.

This check does not replace the fetcher's own checks. Both run.
"""

from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field

from src.models import Recipe, recipe_hosts
from src.netguard import host_allowed, parse_target

NEED_URL = "A fetch needs a URL."
URL_NOT_ALLOWED = "That URL is not allowed."
HOST_NOT_APPROVED = "That host is not approved for this site."
NO_FETCHES_LEFT = "No page fetches are left."
NEED_RECIPE = "A recipe is needed."
RECIPE_HOST_NOT_APPROVED = "The recipe points to a host that is not approved."
UNKNOWN_ACTION = "That action is not allowed."

# Stands in for a real posting id when the detail template is checked as a URL.
_SAMPLE_POSTING_ID = "1"


class AiStep(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["fetch_page", "submit_recipe"]
    url: str | None = Field(default=None, max_length=2000)
    recipe: Recipe | None = None
    notes: str | None = Field(default=None, max_length=300)


class PolicyResult(BaseModel):
    allowed: bool
    reason: str | None = None  # one plain sentence, written by this module


def _refuse(reason: str) -> PolicyResult:
    return PolicyResult(allowed=False, reason=reason)


def _url_on_allowed_host(url: object, allowed_hosts: list[str]) -> bool:
    """True only when the URL passes the fetcher's address rules and its host is approved."""
    if not isinstance(url, str):
        return False
    try:
        target = parse_target(url)
    except ValueError:
        return False
    return host_allowed(target.host, allowed_hosts)


def _recipe_hosts_allowed(recipe: Recipe, allowed_hosts: list[str]) -> bool:
    hosts = recipe_hosts(recipe)
    if not hosts or not all(host_allowed(host, allowed_hosts) for host in hosts):
        return False
    # recipe_hosts reads hosts the lenient way. Read every URL again with the fetcher's own rules,
    # so a URL that parses one way here and another way in the fetcher is refused now.
    if not all(_url_on_allowed_host(url, allowed_hosts) for url in recipe.start_urls):
        return False
    template = recipe.detail.url_template if recipe.detail is not None else None
    if template is not None:
        # The posting id must sit after the host, so no posting id can change where the URL points.
        if "{" in urlsplit(template).netloc:
            return False
        filled = template.replace("{posting_id}", _SAMPLE_POSTING_ID)
        if not _url_on_allowed_host(filled, allowed_hosts):
            return False
    return True


def check_step(
    step: AiStep, allowed_hosts: list[str], fetches_done: int, max_fetches: int
) -> PolicyResult:
    """Decide whether one AI step may happen. The first rule that applies gives the reason."""
    if step.action == "fetch_page":
        if step.url is None:
            return _refuse(NEED_URL)
        if not isinstance(step.url, str):
            return _refuse(URL_NOT_ALLOWED)
        try:
            target = parse_target(step.url)
        except ValueError:
            return _refuse(URL_NOT_ALLOWED)
        if not host_allowed(target.host, allowed_hosts):
            return _refuse(HOST_NOT_APPROVED)
        if fetches_done >= max_fetches:
            return _refuse(NO_FETCHES_LEFT)
        return PolicyResult(allowed=True)

    if step.action == "submit_recipe":
        if step.recipe is None:
            return _refuse(NEED_RECIPE)
        if not _recipe_hosts_allowed(step.recipe, allowed_hosts):
            return _refuse(RECIPE_HOST_NOT_APPROVED)
        return PolicyResult(allowed=True)

    # Validation already limits the action to the two above. A step built without validation lands here.
    return _refuse(UNKNOWN_ACTION)
