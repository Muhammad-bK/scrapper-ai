from typing import Any

import pytest

from src import db


def test_every_connection_has_a_connect_time_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    class Stop(Exception):
        pass

    def fake_connect(url: str, **kwargs: Any) -> None:
        seen.update(kwargs, url=url)
        raise Stop

    monkeypatch.setattr(db.psycopg, "connect", fake_connect)
    with pytest.raises(Stop), db.connection("postgresql://nobody@127.0.0.1:1/nothing"):
        pass
    assert seen["connect_timeout"] == db.CONNECT_TIMEOUT_SECONDS == 10
    assert seen["url"] == "postgresql://nobody@127.0.0.1:1/nothing"
