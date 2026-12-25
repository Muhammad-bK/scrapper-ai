"""Guards for two project rules: one door to websites, and no AI on a schedule (AGENTS.md 1, 5, 6, 9).

The checks read the source files as text. Two of them start a fresh interpreter to see what an import
really loads.
"""

import ast
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"

# Later tickets may not add to this list without the owner's approval.
LLM_IMPORTERS = {"src/ai_setup.py", "src/setup_flow.py", "src/repair.py"}

NO_AI_MODULES = [
    "src.collect",
    "src.engine",
    "src.fetch",
    "src.vacancies",
    "src.runs",
    "src.matching",
    "src.scheduler",
    "src.retention",
    "src.replay",
]

FORBIDDEN_TEXT = {
    "async def": re.compile(r"\basync\s+def\b"),
    "subprocess": re.compile(r"subprocess"),
    "eval(": re.compile(r"\beval\s*\("),
    "exec(": re.compile(r"\bexec\s*\("),
    "os.system": re.compile(r"\bos\.system\b"),
}


def source_files() -> list[Path]:
    return sorted(SRC.rglob("*.py"))


def relative(path: Path) -> str:
    return path.relative_to(ROOT).as_posix()


def imported_modules(path: Path) -> set[str]:
    """Every module a file imports, written out in full ("from src import llm" gives "src.llm")."""
    names: set[str] = set()
    package = relative(path.parent).replace("/", ".")
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"), filename=str(path))):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                parts = package.split(".")
                base = ".".join(parts[: len(parts) - node.level + 1])
                module = f"{base}.{node.module}" if node.module else base
            else:
                module = node.module or ""
            names.add(module)
            names.update(f"{module}.{alias.name}" for alias in node.names)
    return names


def imports(path: Path, module: str) -> bool:
    return any(name == module or name.startswith(module + ".") for name in imported_modules(path))


def run_fresh(code: str) -> str:
    result = subprocess.run(
        [sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=60, check=False
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def test_the_checks_see_the_source_files() -> None:
    assert SRC / "llm.py" in source_files()
    assert imports(SRC / "llm.py", "google")
    assert imports(SRC / "llm.py", "src.config")


def test_only_llm_imports_the_ai_sdk() -> None:
    others = [path for path in source_files() if path != SRC / "llm.py"]
    assert [relative(path) for path in others if imports(path, "google")] == []
    for path in others:
        text = path.read_text(encoding="utf-8")
        assert "import google" not in text and "from google" not in text, relative(path)


def test_ai_sdk_is_imported_inside_generate_structured_only() -> None:
    tree = ast.parse((SRC / "llm.py").read_text(encoding="utf-8"))
    top_level = [node for node in tree.body if isinstance(node, ast.Import | ast.ImportFrom)]
    assert not any(
        (isinstance(node, ast.ImportFrom) and (node.module or "").startswith("google"))
        or (isinstance(node, ast.Import) and any(a.name.startswith("google") for a in node.names))
        for node in top_level
    )
    [function] = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "generate_structured"]
    inner = [
        node for node in ast.walk(function) if isinstance(node, ast.ImportFrom) and node.module == "google"
    ]
    assert len(inner) == 1


def test_only_allowed_modules_import_llm() -> None:
    importers = {relative(path) for path in source_files() if imports(path, "src.llm")}
    assert importers <= LLM_IMPORTERS


def test_importing_llm_does_not_load_the_ai_sdk() -> None:
    loaded = run_fresh("import sys, src.llm; print([m for m in sys.modules if m.startswith('google.genai')])")
    assert loaded == "[]"


@pytest.mark.parametrize("module", NO_AI_MODULES)
def test_collection_modules_do_not_load_llm(module: str) -> None:
    if not (ROOT / (module.replace(".", "/") + ".py")).exists():
        pytest.skip(f"{module} does not exist yet")
    loaded = run_fresh(
        f"import sys, {module}; print('src.llm' in sys.modules, 'google.genai' in sys.modules)"
    )
    assert loaded == "False False"


def test_only_fetch_imports_httpx() -> None:
    offenders = [relative(path) for path in source_files() if imports(path, "httpx")]
    assert set(offenders) <= {"src/fetch.py"}


@pytest.mark.parametrize("word", sorted(FORBIDDEN_TEXT))
def test_no_forbidden_text_in_src(word: str) -> None:
    pattern = FORBIDDEN_TEXT[word]
    offenders = [
        relative(path) for path in source_files() if pattern.search(path.read_text(encoding="utf-8"))
    ]
    assert offenders == []
