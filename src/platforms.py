"""Recognise well-known job platforms from a URL or a page (SDD 12.2).

The answer is a label only. It decides nothing by itself.
"""

PAGE_TEXT_LIMIT = 200_000

# The order matters: when several platforms match, the first one wins.
PLATFORM_MARKS: dict[str, list[str]] = {
    "greenhouse": ["boards.greenhouse.io", "job-boards.greenhouse.io", "greenhouse.io/embed"],
    "lever": ["jobs.lever.co"],
    "workday": ["myworkdayjobs.com", "myworkdaysite.com"],
    "smartrecruiters": ["jobs.smartrecruiters.com", "careers.smartrecruiters.com"],
    "personio": [".jobs.personio.de", ".jobs.personio.com"],
    "ashby": ["jobs.ashbyhq.com"],
    "recruitee": [".recruitee.com"],
    "successfactors": ["successfactors.com", "successfactors.eu"],
    "softgarden": ["softgarden.io"],
    "teamtailor": ["teamtailor.com"],
    "workable": ["apply.workable.com"],
    "bamboohr": ["bamboohr.com/careers", "bamboohr.com/jobs"],
    "icims": ["icims.com"],
    "taleo": ["taleo.net"],
    "join": ["join.com/companies"],
    "rexx": ["rexx-systems.com"],
}


def _first_match(text: str) -> str | None:
    for platform, marks in PLATFORM_MARKS.items():
        if any(mark in text for mark in marks):
            return platform
    return None


def detect_platform(url: str, page_text: str = "") -> str | None:
    """Return the platform named by the URL, else by the start of the page, else None."""
    return _first_match(url.lower()) or _first_match(page_text[:PAGE_TEXT_LIMIT].lower())
