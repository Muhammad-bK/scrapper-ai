"""Recipe files load safely, and each problem comes out as one plain line (SET-1, SDD 5.1)."""

import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic import ValidationError

from src.config import PROJECT_ROOT
from src.models import Recipe
from src.recipe_io import load_recipe_file, parse_recipe, recipe_errors

EXAMPLE_FILE = PROJECT_ROOT / "recipes" / "example.yaml"


def example() -> dict[str, Any]:
    return yaml.safe_load(EXAMPLE_FILE.read_text(encoding="utf-8"))


def without_title() -> dict[str, Any]:
    data = example()
    data["listing"]["fields"] = [f for f in data["listing"]["fields"] if f["name"] != "title"]
    return data


def write(folder: Path, text: str) -> Path:
    path = folder / "recipe.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def run(path: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "src.recipe_io", str(path)],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        timeout=60,
    )


def yaml_error(path: Path) -> str:
    with pytest.raises(ValueError) as caught:
        load_recipe_file(path)
    message = str(caught.value)
    assert message.startswith("YAML: ")
    assert "\n" not in message
    return message


def test_example_loads() -> None:
    recipe = load_recipe_file(EXAMPLE_FILE)
    assert isinstance(recipe, Recipe)
    assert recipe == parse_recipe(example())
    assert recipe_errors(example()) == []


def test_example_is_the_one_in_the_design() -> None:
    design = (PROJECT_ROOT / "docs" / "SDD.md").read_text(encoding="utf-8")
    block = design.split("### 5.1 Example")[1].split("```yaml\n")[1].split("```")[0]
    assert EXAMPLE_FILE.read_text(encoding="utf-8") == block


def test_tab_error_is_one_yaml_line(tmp_path: Path) -> None:
    path = write(tmp_path, "schema_version: 1\nlisting:\n\tformat: html\n")
    assert "line 3" in yaml_error(path)
    result = run(path)
    assert result.returncode == 1
    assert len(result.stdout.splitlines()) == 1
    assert result.stdout.startswith("YAML: ")


@pytest.mark.parametrize(
    "text",
    ["a: !!int abc", "a: !!int ''", "a: !!bool maybe", "a: !!timestamp soon", "a: 2026-13-45", "[" * 5000],
)
def test_bad_values_are_yaml_errors(tmp_path: Path, text: str) -> None:
    yaml_error(write(tmp_path, text))


def test_python_object_tag_is_refused_and_nothing_runs(tmp_path: Path) -> None:
    marker = tmp_path / "ran"
    path = write(tmp_path, f"notes: !!python/object/apply:os.system ['touch {marker}']\n")
    assert "python/object/apply" in yaml_error(path)
    assert run(path).returncode == 1
    assert not marker.exists()


def test_broken_rule_names_it() -> None:
    assert recipe_errors(without_title()) == [
        "listing.fields: R9: listing.fields must include title and url"
    ]


def test_one_line_for_each_problem() -> None:
    data = example()
    data["limits"]["max_pages"] = 0
    data["extra\n\x1b[2J"] = 1
    lines = recipe_errors(data)
    assert len(lines) == 2
    assert any(line.startswith("limits.max_pages: ") for line in lines)
    assert all(line.isprintable() for line in lines)


@pytest.mark.parametrize("data", [None, 7, "recipe", [], {}, {1: 2}])
def test_recipe_errors_does_not_raise(data: Any) -> None:
    assert recipe_errors(data)


def test_broken_rule_in_a_file_raises_validation_error(tmp_path: Path) -> None:
    with pytest.raises(ValidationError):
        load_recipe_file(write(tmp_path, yaml.safe_dump(without_title())))


def test_large_file_is_refused_before_it_is_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = write(tmp_path, "#" * 100_001)

    def no_read(*args: object, **kwargs: object) -> None:
        raise AssertionError("the file was opened")

    with monkeypatch.context() as patch:
        patch.setattr(Path, "open", no_read)
        with pytest.raises(ValueError, match="^file is larger than 100,000 bytes$"):
            load_recipe_file(path)
    result = run(path)
    assert result.returncode == 1
    assert result.stdout == "file is larger than 100,000 bytes\n"


def test_file_at_the_limit_is_read(tmp_path: Path) -> None:
    text = EXAMPLE_FILE.read_text(encoding="utf-8")
    path = write(tmp_path, text + "#" * (100_000 - len(text)))
    assert load_recipe_file(path) == load_recipe_file(EXAMPLE_FILE)


def test_command_accepts_the_example() -> None:
    result = run(EXAMPLE_FILE)
    assert (result.returncode, result.stdout) == (0, "OK\n")


def test_command_refuses_a_broken_recipe(tmp_path: Path) -> None:
    result = run(write(tmp_path, yaml.safe_dump(without_title())))
    assert result.returncode == 1
    assert "R9" in result.stdout


def test_command_reports_a_missing_file(tmp_path: Path) -> None:
    result = run(tmp_path / "none.yaml")
    assert result.returncode == 1
    assert result.stdout.startswith("cannot read ")
    assert result.stderr == ""
