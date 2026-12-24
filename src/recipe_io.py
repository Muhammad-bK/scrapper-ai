"""Reads a hand-written recipe file and says what is wrong with it (SET-1, SDD 5.1).

Run with `uv run python -m src.recipe_io <file>`. A recipe is data: only `yaml.safe_load` reads it.
"""

import argparse
import sys
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from src.models import Recipe

MAX_FILE_BYTES = 100_000
_MAX_LINE_CHARS = 300

# PyYAML lets these escape for a bad value, for example `!!int abc` or a date like 2026-13-45.
_YAML_FAILURES = (
    yaml.YAMLError,
    ValueError,
    TypeError,
    KeyError,
    IndexError,
    AttributeError,
    OverflowError,
    RecursionError,
)


def _one_line(text: str) -> str:
    # Parts of an error come from the file, so no line breaks or terminal control codes get through.
    printable = "".join(char if char.isprintable() else " " for char in text)
    return " ".join(printable.split())[:_MAX_LINE_CHARS]


def _error_lines(error: ValidationError) -> list[str]:
    lines: list[str] = []
    for problem in error.errors():
        where = ".".join(str(part) for part in problem["loc"])
        message = problem["msg"].removeprefix("Value error, ")
        # A rule checked on a whole model may name the exact part, as in "R9: listing.fields ...".
        rule, _, rest = message.partition(": ")
        named = rest.split(" ", 1)[0]
        if rule.startswith("R") and "." in named and (not where or named.startswith(f"{where}.")):
            where = named
        lines.append(_one_line(f"{where or 'recipe'}: {message}"))
    return lines


def _yaml_reason(error: Exception) -> str:
    if isinstance(error, yaml.MarkedYAMLError) and error.problem:
        mark = error.problem_mark
        place = f" (line {mark.line + 1})" if mark else ""
        return _one_line(f"{error.problem}{place}")
    if isinstance(error, RecursionError):
        return "nested too deeply"
    return _one_line(str(error)) or "a value could not be read"


def parse_recipe(data: Any) -> Recipe:
    return Recipe.model_validate(data)


def load_recipe_file(path: Path) -> Recipe:
    too_large = f"file is larger than {MAX_FILE_BYTES:,} bytes"
    if path.stat().st_size > MAX_FILE_BYTES:
        raise ValueError(too_large)
    with path.open("rb") as handle:
        content = handle.read(MAX_FILE_BYTES + 1)
    # A pipe or a device reports size 0, so the length is checked again.
    if len(content) > MAX_FILE_BYTES:
        raise ValueError(too_large)
    try:
        data = yaml.safe_load(content)
    except _YAML_FAILURES as exc:
        raise ValueError(f"YAML: {_yaml_reason(exc)}") from exc
    return parse_recipe(data)


def recipe_errors(data: Any) -> list[str]:
    try:
        parse_recipe(data)
    except ValidationError as exc:
        return _error_lines(exc)
    return []


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m src.recipe_io", description="Check a recipe file.")
    parser.add_argument("file", type=Path, help="the recipe, as YAML")
    path = parser.parse_args(argv).file
    try:
        load_recipe_file(path)
    except ValidationError as exc:
        print("\n".join(_error_lines(exc)))
        return 1
    except ValueError as exc:
        print(exc)
        return 1
    except OSError as exc:
        print(_one_line(f"cannot read {path}: {exc.strerror}"))
        return 1
    print("OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
