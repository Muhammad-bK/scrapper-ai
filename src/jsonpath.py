"""A small, closed path language for reading values out of parsed JSON (SDD 7.3).

`$`, `.key`, `['key']`, `[0]` and `[*]`, and nothing else.
"""

import re
from typing import Any

# One step of a path. A position is capped at nine digits, so turning it into a number cannot fail.
_STEP = re.compile(
    r"\.(?P<name>[A-Za-z0-9_-]+)"
    r"|\['(?P<quoted>[^']*)'\]"
    r"|\[(?P<index>[0-9]{1,9})\]"
    r"|(?P<every>\[\*\])"
)


def _parse(path: str) -> list[str | int | None]:
    """Turn a path into steps: a key, a list position, or None for every item."""
    error = ValueError(f"unsupported JSON path: {path!r}")
    if not path.startswith("$"):
        raise error
    steps: list[str | int | None] = []
    position = 1
    while position < len(path):
        match = _STEP.match(path, position)
        if match is None:
            raise error
        if match["every"]:
            steps.append(None)
        elif match["index"]:
            steps.append(int(match["index"]))
        else:
            steps.append(match["name"] if match["name"] is not None else match["quoted"])
        position = match.end()
    return steps


def check_path(path: str) -> None:
    """Raise ValueError if the path is not supported."""
    _parse(path)


def find(data: Any, path: str) -> list[Any]:
    """Return every value the path reaches, in order. A path that reaches nothing gives []."""
    found = [data]
    for step in _parse(path):
        reached: list[Any] = []
        for node in found:
            if isinstance(step, str):
                if isinstance(node, dict) and step in node:
                    reached.append(node[step])
            elif isinstance(node, list):
                if step is None:
                    reached.extend(node)
                elif step < len(node):
                    reached.append(node[step])
        found = reached
    return found
