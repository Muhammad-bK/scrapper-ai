"""Loggers, and the one function that removes secrets from text (SEC-8, SDD 17)."""

import logging
import re

# A URL ends at white space, a double quote or an angle bracket. An apostrophe can be part of a query.
_URL = re.compile(r'https?://[^\s"<>]+', re.IGNORECASE)
_AUTHORIZATION = re.compile(r"(authorization:)[^\r\n]*", re.IGNORECASE)
_BEARER = re.compile(r"(bearer )\S+", re.IGNORECASE)
# "key=" also covers "api_key=" and "apikey=". An opening quote is kept, and the value inside it removed.
_SECRET = re.compile(r"""((?:key|token|secret|password)=["']?)[^\s&"']+""", re.IGNORECASE)
# The look-behind starts a match only at the start of a word, so long text is scanned once.
_EMAIL = re.compile(r"(?<![\w.+%'-])[\w.+%'-]+@[\w-]+(?:\.[\w-]+)+")


def scrub(text: str, max_chars: int = 2000) -> str:
    """Return the text without query strings, secrets or email addresses, cut to max_chars."""
    text = _URL.sub(lambda match: match[0].partition("?")[0], text)
    text = _AUTHORIZATION.sub(r"\1 [removed]", text)
    text = _BEARER.sub(r"\1[removed]", text)
    text = _SECRET.sub(r"\1[removed]", text)
    text = _EMAIL.sub("[email]", text)
    if len(text) > max_chars:
        return text[:max_chars] + "…"
    return text


def get_logger(name: str) -> logging.Logger:
    """Return the logger "scraper.<name>". The first call sets up the shared handler."""
    parent = logging.getLogger("scraper")
    if not parent.handlers:
        handler = logging.StreamHandler()  # standard error
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
        parent.addHandler(handler)
        parent.setLevel(logging.INFO)
    return logging.getLogger("scraper." + name)
