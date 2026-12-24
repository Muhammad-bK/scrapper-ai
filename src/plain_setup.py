"""Try to build a working recipe with no AI call at all (SET-4, SDD 12.3).

Two candidates are tried: a platform template from `recipes/platforms/`, then a recipe that follows the
page's job links and reads the job pages' `JobPosting` data. The checks decide whether one works.
The page is untrusted data: only the path its job links share goes into a recipe.
"""

from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

import yaml

from src.assess import Assessment, job_like_links
from src.extract import parse_document
from src.fetch import Fetcher, FetchResult
from src.models import Recipe
from src.page_store import RecordingFetcher
from src.recipe_io import parse_recipe
from src.validate import ValidationReport, validate_recipe

PLATFORMS_DIR = Path(__file__).resolve().parent.parent / "recipes" / "platforms"
_MAX_SELECTOR_CHARS = 300  # the recipe format's limit for a CSS selector


def link_selector(links: list[str]) -> str | None:
    """A selector for the longest folder path that at least 80% of the links share, else None."""
    shared: Counter[str] = Counter()
    for link in links:
        path = urlsplit(link).path
        shared.update(path[: end + 1] for end, char in enumerate(path) if char == "/")
    # Two prefixes held by 80% of the links always sit inside one another, so the longest is unique.
    prefix = max((p for p, count in shared.items() if count * 5 >= len(links) * 4), key=len, default="/")
    # A quote, a backslash or a control character would break out of the quoted selector value.
    if prefix == "/" or not prefix.isprintable() or '"' in prefix or "\\" in prefix:
        return None
    selector = f'a[href*="{prefix}"]'
    return selector if len(selector) <= _MAX_SELECTOR_CHARS else None


def structured_list_recipe(site_url: str, links: list[str]) -> Recipe | None:
    """Follow the job links and take everything else from the job pages' structured data."""
    selector = link_selector(links)
    if selector is None:
        return None
    return parse_recipe(
        {
            "schema_version": 1,
            "start_urls": [site_url],
            "listing": {
                "format": "html",
                "item": {"css": selector},
                "fields": [
                    {"name": "title", "css": ":self"},
                    {"name": "url", "css": ":self", "attr": "href"},
                ],
                "pagination": {"kind": "none"},
                "anchors": [{"css": selector}],
            },
            "detail": {"format": "html", "fields": [], "structured_data": "prefer"},
            "limits": {"max_pages": 50, "max_requests": 800, "max_megabytes": 100, "max_seconds": 1800},
            "notes": "Built by plain analysis: job links plus structured job data.",
        }
    )


def platform_recipe(site_url: str, platform: str | None) -> Recipe | None:
    """The platform's template filled with this site's address, or None when there is no template."""
    if platform is None:
        return None
    template = PLATFORMS_DIR / f"{platform}.yaml"
    if not template.is_file():
        return None
    text = template.read_text(encoding="utf-8")
    text = text.replace("{site_url}", site_url).replace("{host}", urlsplit(site_url).hostname or "")
    return parse_recipe(yaml.safe_load(text))


def run_plain_setup(
    site: dict, assessment: Assessment, page: FetchResult | None, fetcher: Fetcher
) -> tuple[Recipe, ValidationReport, list[tuple[str, str, str]]] | None:
    """The first candidate that passes the checks with real jobs, its report and the pages they read."""
    candidates = [platform_recipe(site["url"], assessment.platform)]
    if page is not None and assessment.job_links >= 1:
        links = job_like_links(parse_document(page.text, "html"), page.url, site["allowed_hosts"])
        candidates.append(structured_list_recipe(site["url"], links))

    for candidate in candidates:
        if candidate is None:
            continue
        recording = RecordingFetcher(fetcher)
        report = validate_recipe(candidate, site, recording)
        if report.passed and not report.unproven:
            return candidate, report, recording.pages
    return None
