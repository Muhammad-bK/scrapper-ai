"""Turns page content into clean plain text (SDD 7.5). It does not interpret meaning."""

import re
import unicodedata

import lxml.html
import trafilatura
from lxml import etree

_CONTROLS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")  # every control character but tab and newline
_SPACES = re.compile(r"[ \t]+")
_BLANK_LINES = re.compile(r"\n{3,}")
_WHITE_SPACE = re.compile(r"\s+")
_AROUND_NEWLINE = re.compile(r" *\n *")
_TAG = re.compile(r"<[a-zA-Z/][^>]*>")

_DROPPED = frozenset({"script", "style", "noscript", "template"})
_BLOCKS = frozenset(
    "p div br li ul ol h1 h2 h3 h4 h5 h6 tr table section article header footer blockquote pre".split()
)


def clean_text(value: str, max_chars: int | None = None) -> str:
    """Normalise to NFC, drop control characters, squeeze white space, trim and cut."""
    text = _CONTROLS.sub("", unicodedata.normalize("NFC", value))
    text = _AROUND_NEWLINE.sub("\n", _SPACES.sub(" ", text))
    text = _BLANK_LINES.sub("\n\n", text).strip()
    return text if max_chars is None else text[:max_chars]


def html_to_text(html: str) -> str:
    """The visible text of an HTML page or fragment, with block elements on their own lines."""
    if not html.strip():
        return ""
    # Bytes, because lxml refuses a str that declares its own encoding.
    parser = lxml.html.HTMLParser(encoding="utf-8", remove_comments=True, remove_pis=True)
    try:
        root = lxml.html.fromstring(html.replace("\x00", "").encode("utf-8", "replace"), parser=parser)
    except etree.ParserError:  # nothing but comments and the like
        return ""

    parts: list[str] = []
    bullet = False  # an li is open and has had no text yet

    def add(text: str | None) -> None:
        nonlocal bullet
        if not text:
            return
        text = _WHITE_SPACE.sub(" ", text)  # line breaks in the source are not line breaks on the page
        if bullet and text.strip():
            text = "- " + text.lstrip()
            bullet = False
        parts.append(text)

    walk = etree.iterwalk(root, events=("start", "end"))
    for event, element in walk:
        tag = element.tag
        if event == "start":
            if tag in _DROPPED:
                walk.skip_subtree()
                continue
            if tag in _BLOCKS:
                parts.append("\n")
            if tag == "li":
                bullet = True
            add(element.text)
        else:
            if tag in _BLOCKS:
                parts.append("\n")
            if tag == "li":
                bullet = False
            add(element.tail)

    return clean_text("".join(parts))


def main_text(page_html: str) -> str | None:
    """The main body of a page as trafilatura finds it, or None when it finds none."""
    extracted = trafilatura.extract(page_html)
    if extracted is None:
        return None
    return clean_text(extracted) or None


def looks_like_html(value: str) -> bool:
    # Search only up to the last ">": with no ">" after a "<", _TAG would rescan the rest of the text for
    # every "<", which is quadratic on a long run of unclosed tags (hostile-page suite, SEC-4).
    end = value.rfind(">")
    if end < 0:
        return False
    return _TAG.search(value, 0, end + 1) is not None
