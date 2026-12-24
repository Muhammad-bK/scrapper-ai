"""Turns a fetched page into a small, safe outline for the AI (SDD 12.4). The AI never sees the raw page.

The page is untrusted data. The outline keeps its structure and short samples of its text, never
script code, style rules, comments, hidden form values or event handlers.
"""

import json
import re
from collections import Counter
from html import escape
from typing import Any

from src.extract import parse_document
from src.textclean import clean_text, html_to_text

_JOB_DATA_LINE = "[structured job data: present]"
_CUT = "[cut]"
_TEXT_CHARS = 80
_HREF_CHARS = 200
_SHOWN_ALIKE = 3
_SHOWN_ITEMS = 2
_JSON_LEVELS = 8
_PLAIN_CHARS = 2_000

_DROPPED = frozenset({"script", "style", "noscript", "template", "svg", "iframe", "object", "embed"})
_KEPT_ATTRIBUTES = ("id", "class", "href", "itemprop", "datetime")
_VOID = frozenset("area base br col hr img input link meta source track wbr".split())
_CODE_SCHEMES = ("javascript:", "vbscript:", "data:")  # an href that carries code, like a handler

_WHITE_SPACE = re.compile(r"\s+")
_IGNORED_IN_SCHEME = re.compile(r"[\x00-\x20]+")  # browsers skip these inside "java\tscript:"
_MARKUP = re.compile(r"<[a-zA-Z/!]")


def build_page_view(body: str, content_type: str, max_chars: int = 30000) -> str:
    """The outline of a response body: a JSON skeleton for JSON, otherwise an HTML outline."""
    kind = content_type.split(";")[0].strip().lower()
    if kind == "application/json" or kind.endswith("+json"):
        return json_view(body, max_chars)
    return html_view(body, max_chars)


def html_view(html: str, max_chars: int) -> str:
    """The page as indented HTML with few attributes, short texts and repeated structure counted."""
    try:
        root = parse_document(html, "html")
    except ValueError:  # empty, or nothing but comments
        return ""
    # The parser does not know that embed has no content, so it puts the rest of the page inside it.
    for embed in list(root.iter("embed")):
        if embed.getparent() is not None:
            embed.drop_tag()

    lines = [_JOB_DATA_LINE] if _has_job_data(root) else []
    size = 0
    # A stack, not recursion: (depth, element) still to write, or (depth, finished line).
    stack: list[tuple[int, Any]] = [(0, root)] if _is_shown(root) else []
    while stack and size <= max_chars:
        depth, node = stack.pop()
        indent = "  " * depth
        if isinstance(node, str):
            lines.append(indent + node)
            size += len(lines[-1]) + 1
            continue

        opening = _opening_tag(node)
        inside = _contents(node)
        if not inside:
            closing = "" if node.tag in _VOID else f"</{node.tag}>"
            stack.append((depth, opening + closing))
        elif len(inside) == 1 and isinstance(inside[0], str):
            stack.append((depth, f"{opening}{inside[0]}</{node.tag}>"))
        else:
            stack.append((depth, f"</{node.tag}>"))
            stack.extend((depth + 1, item) for item in reversed(inside))
            stack.append((depth, opening))

    return _cut("\n".join(lines), max_chars)


def json_view(text: str, max_chars: int) -> str:
    """A skeleton of a JSON document. Text that is not valid JSON gives its start as plain text."""
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):
        # An error page sent as JSON can be HTML, so markup is reduced to its visible text first.
        plain = html_to_text(text) if _MARKUP.search(text) else clean_text(text)
        return plain[: min(_PLAIN_CHARS, max_chars)]
    view = json.dumps(_skeleton(data, 1), indent=1, ensure_ascii=False)
    # JSON can spell a lone surrogate, which cannot be encoded or sent on.
    return _cut(view.encode("utf-8", "replace").decode("utf-8"), max_chars)


def _skeleton(value: Any, level: int) -> Any:
    if isinstance(value, str):
        return _shorten(value, _TEXT_CHARS)
    if not isinstance(value, dict | list):
        return value
    if level > _JSON_LEVELS:
        return "[deeper]"
    if isinstance(value, dict):
        return {key: _skeleton(item, level + 1) for key, item in value.items()}
    shown = [_skeleton(item, level + 1) for item in value[:_SHOWN_ITEMS]]
    if len(value) > _SHOWN_ITEMS:
        shown.append(f"[+{len(value) - _SHOWN_ITEMS} more]")
    return shown


def _has_job_data(root: Any) -> bool:
    return any(
        script.get("type", "").split(";")[0].strip().lower() == "application/ld+json"
        and '"JobPosting"' in (script.text or "")
        for script in root.iter("script")
    )


def _is_shown(element: Any) -> bool:
    tag = element.tag
    if not isinstance(tag, str) or tag in _DROPPED:
        return False
    return not (tag == "input" and element.get("type", "").strip().lower() == "hidden")


def _contents(element: Any) -> list[Any]:
    """What goes between the tags, in page order: child elements and ready-made text lines."""
    in_head = element.tag == "head"  # only the title of a head is kept
    children = [c for c in element if _is_shown(c) and (not in_head or c.tag == "title")]
    alike = Counter((c.tag, c.get("class")) for c in children)
    seen: Counter[tuple[str, str | None]] = Counter()
    kept = set(children)

    inside: list[Any] = []

    def add_text(text: str | None) -> None:
        line = _text_line(text)
        if line and not in_head:
            inside.append(line)

    add_text(element.text)
    for child in element:  # every child, because text after a removed one still belongs to the page
        if child in kept:
            key = (child.tag, child.get("class"))
            seen[key] += 1
            if alike[key] <= _SHOWN_ALIKE or seen[key] <= _SHOWN_ALIKE:
                inside.append(child)
            elif seen[key] == _SHOWN_ALIKE + 1:
                inside.append(_more_line(*key, alike[key] - _SHOWN_ALIKE))
        add_text(child.tail)
    return inside


def _more_line(tag: str, class_name: str | None, count: int) -> str:
    attribute = "" if class_name is None else f' class="{_attribute_value("class", class_name)}"'
    return f"[+{count} more <{tag}{attribute}> like these]"


def _opening_tag(element: Any) -> str:
    parts = [element.tag]
    for name in _KEPT_ATTRIBUTES:
        value = element.get(name)
        if value is None:
            continue
        if name == "href" and _IGNORED_IN_SCHEME.sub("", value).lower().startswith(_CODE_SCHEMES):
            continue
        parts.append(f'{name}="{_attribute_value(name, value)}"')
    return f"<{' '.join(parts)}>"


def _attribute_value(name: str, value: str) -> str:
    value = clean_text(_WHITE_SPACE.sub(" ", value))
    return escape(_shorten(value, _HREF_CHARS) if name == "href" else value)


def _text_line(text: str | None) -> str:
    """One piece of page text on one line, escaped so that it cannot look like a tag."""
    if not text:
        return ""
    return escape(_shorten(clean_text(_WHITE_SPACE.sub(" ", text)), _TEXT_CHARS), quote=False)


def _shorten(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit] + "…"


def _cut(view: str, max_chars: int) -> str:
    if len(view) <= max_chars:
        return view
    return (view[: max(max_chars - len(_CUT), 0)] + _CUT)[:max_chars]
