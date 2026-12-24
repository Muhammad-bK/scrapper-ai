import pytest

from src.jsonpath import check_path, find

DATA = {"total": 3, "jobs": [{"id": "a", "tags": ["x", "y"]}, {"id": "b"}], "odd key": {"v": 1}}


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("$", [DATA]),
        ("$.total", [3]),
        ("$.jobs[*].id", ["a", "b"]),
        ("$.jobs[0].tags[1]", ["y"]),
        ("$.jobs[*].tags[*]", ["x", "y"]),
        ("$['odd key'].v", [1]),
        ("$.missing.deeper", []),
        ("$.jobs[9]", []),
        ("$.total[0]", []),
        ("$.total.deeper", []),
        ("$.total[*]", []),
        ("$.jobs.id", []),
        ("$['jobs'][1]['id']", ["b"]),
    ],
)
def test_find(path: str, expected: list) -> None:
    check_path(path)
    assert find(DATA, path) == expected


def test_keys_with_dashes_and_other_characters() -> None:
    data = {"job-id_2": 1, "a.b[0]": 2, "0": 3}
    assert find(data, "$.job-id_2") == [1]
    assert find(data, "$['a.b[0]']") == [2]
    assert find(data, "$.0") == [3]
    assert find(data, "$[0]") == []


@pytest.mark.parametrize(
    "path",
    [
        "jobs",
        "$..id",
        "$.jobs[?(@.id)]",
        "$.jobs[-1]",
        "$.jobs[0:2]",
        "$.*",
        "",
        "$.",
        "$jobs",
        "$.jobs[]",
        "$.jobs[0,1]",
        '$["odd key"]',
        "$['odd key'",
        "$['a'b']",
        "$.jobs.length()",
        "$.odd key",
        "$.total\n",
        " $.total",
        "$.jobs[1234567890]",
    ],
)
def test_unsupported_paths(path: str) -> None:
    with pytest.raises(ValueError, match="unsupported JSON path: "):
        check_path(path)
    with pytest.raises(ValueError, match="unsupported JSON path: "):
        find(DATA, path)
