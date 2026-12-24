import logging
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import BaseModel

from src import config
from src.config import Settings, get_settings, reset_settings_cache
from src.llm import LlmError, LlmUsage, generate_structured

FAKE_KEY = "fake-key-0123456789abcdef"


class Answer(BaseModel):
    title: str
    count: int


class FakeProvider:
    """Stands in for google.genai.Client. Records every call and never reaches the network."""

    def __init__(self) -> None:
        self.api_keys: list[str] = []
        self.calls: list[dict[str, Any]] = []
        self.response: Any = SimpleNamespace(
            text='{"title": "Clerk", "count": 3}',
            usage_metadata=SimpleNamespace(prompt_token_count=120, candidates_token_count=15),
        )
        self.error: Exception | None = None
        self.models = self

    def client(self, *, api_key: str) -> "FakeProvider":
        self.api_keys.append(api_key)
        return self

    def generate_content(self, *, model: str, contents: str, config: dict[str, Any]) -> Any:
        self.calls.append({"model": model, "contents": contents, "config": config})
        if self.error is not None:
            raise self.error
        return self.response


@pytest.fixture(autouse=True)
def clean_environment(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> Iterator[None]:
    if request.node.get_closest_marker("paid"):
        # The owner's real call reads the owner's real settings.
        reset_settings_cache()
        yield
        reset_settings_cache()
        return
    # A developer's own .env and shell must not change what these tests see, and no real key is used.
    monkeypatch.setattr(config, "PROJECT_ROOT", tmp_path)
    for field in Settings.model_fields:
        monkeypatch.delenv(field.upper(), raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", FAKE_KEY)
    reset_settings_cache()
    yield
    reset_settings_cache()


@pytest.fixture
def provider(monkeypatch: pytest.MonkeyPatch) -> FakeProvider:
    fake = FakeProvider()
    monkeypatch.setattr("google.genai.Client", fake.client)
    return fake


def test_good_answer_returns_object_and_token_counts(provider: FakeProvider) -> None:
    answer, usage = generate_structured("Read this page.", Answer)
    assert answer == Answer(title="Clerk", count=3)
    assert isinstance(answer, Answer)
    assert usage == LlmUsage(input_tokens=120, output_tokens=15)
    assert provider.api_keys == [FAKE_KEY]


def test_config_and_model_are_passed(provider: FakeProvider) -> None:
    generate_structured("Read this page.", Answer, 0.4, model="some-strong-model", max_output_tokens=777)
    [call] = provider.calls
    assert call["model"] == "some-strong-model"
    assert call["config"] == {
        "response_mime_type": "application/json",
        "response_json_schema": Answer.model_json_schema(),
        "temperature": 0.4,
        "max_output_tokens": 777,
    }


def test_defaults(provider: FakeProvider) -> None:
    generate_structured("Read this page.", Answer)
    [call] = provider.calls
    assert call["model"] == get_settings().llm_model
    assert call["config"]["temperature"] == 0.0
    assert call["config"]["max_output_tokens"] == 4000


def test_model_setting_is_used(monkeypatch: pytest.MonkeyPatch, provider: FakeProvider) -> None:
    monkeypatch.setenv("LLM_MODEL", "another-model")
    reset_settings_cache()
    generate_structured("Read this page.", Answer)
    assert provider.calls[0]["model"] == "another-model"


def test_exactly_the_prompt_is_sent(provider: FakeProvider) -> None:
    prompt = "  Line one.\nLine two with ünïcode and {braces}.  "
    generate_structured(prompt, Answer)
    [call] = provider.calls
    assert call["contents"] == prompt
    assert FAKE_KEY not in repr(call)


def test_missing_usage_counts_are_none(provider: FakeProvider) -> None:
    provider.response = SimpleNamespace(
        text='{"title": "Clerk", "count": 3}', usage_metadata=SimpleNamespace(prompt_token_count=9)
    )
    assert generate_structured("p", Answer)[1] == LlmUsage(input_tokens=9, output_tokens=None)
    provider.response = SimpleNamespace(text='{"title": "Clerk", "count": 3}', usage_metadata=None)
    assert generate_structured("p", Answer)[1] == LlmUsage(input_tokens=None, output_tokens=None)


def test_provider_exception_is_sent_and_holds_no_key(provider: FakeProvider) -> None:
    provider.error = RuntimeError(
        f"400 bad request https://example.test/v1/models?key={FAKE_KEY} api_key={FAKE_KEY} raw {FAKE_KEY}"
    )
    with pytest.raises(LlmError) as caught:
        generate_structured("Read this page.", Answer)
    assert caught.value.sent is True
    assert "400 bad request" in str(caught.value)
    assert FAKE_KEY not in str(caught.value)
    assert caught.value.__cause__ is None
    assert caught.value.__suppress_context__ is True


@pytest.mark.parametrize("text", ['{"title": "Clerk"}', "not json", "", None])
def test_answer_that_does_not_fit_is_sent_and_keeps_usage(provider: FakeProvider, text: str | None) -> None:
    provider.response = SimpleNamespace(
        text=text, usage_metadata=SimpleNamespace(prompt_token_count=50, candidates_token_count=7)
    )
    with pytest.raises(LlmError) as caught:
        generate_structured("Read this page.", Answer)
    assert str(caught.value) == "the answer did not fit the expected shape"
    assert caught.value.sent is True
    assert caught.value.usage == LlmUsage(input_tokens=50, output_tokens=7)


def test_missing_key_is_not_sent(monkeypatch: pytest.MonkeyPatch, provider: FakeProvider) -> None:
    monkeypatch.delenv("GEMINI_API_KEY")
    reset_settings_cache()
    with pytest.raises(LlmError) as caught:
        generate_structured("Read this page.", Answer)
    assert str(caught.value) == "GEMINI_API_KEY is not set"
    assert caught.value.sent is False
    assert provider.api_keys == []
    assert provider.calls == []


def test_other_provider_is_not_sent(monkeypatch: pytest.MonkeyPatch, provider: FakeProvider) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "other")
    reset_settings_cache()
    with pytest.raises(LlmError) as caught:
        generate_structured("Read this page.", Answer)
    assert str(caught.value) == "unsupported provider"
    assert caught.value.sent is False
    assert provider.calls == []


def test_logs_hold_model_and_counts_only(caplog: pytest.LogCaptureFixture, provider: FakeProvider) -> None:
    caplog.set_level(logging.DEBUG)
    prompt = "Secret prompt words"
    generate_structured(prompt, Answer, model="logged-model")
    text = caplog.text
    assert "logged-model" in text
    assert "120" in text and "15" in text
    assert prompt not in text
    assert "Clerk" not in text
    assert FAKE_KEY not in text


@pytest.mark.paid
def test_real_call() -> None:
    """Owner only: one real, paid call. Skipped by default (pyproject.toml addopts)."""

    class Word(BaseModel):
        word: str

    if not get_settings().gemini_api_key:
        pytest.skip("GEMINI_API_KEY is not set")
    answer, usage = generate_structured("Reply with one English word that names a common fruit.", Word)
    assert isinstance(answer, Word)
    assert answer.word
    assert usage.input_tokens is not None
