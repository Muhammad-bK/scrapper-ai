"""A fake AI for tests (AGENTS.md 22). It answers from a script and never makes a network call."""

from pydantic import BaseModel

from src.ai_policy import AiStep
from src.llm import LlmUsage

FAKE_USAGE = LlmUsage(input_tokens=1000, output_tokens=200)


class FakeAi:
    """Answers from a script. Records every prompt it was given."""

    def __init__(self, answers: list[AiStep | Exception]):
        if not answers:
            raise ValueError("the script needs at least one answer")
        self._answers = list(answers)
        self._next = 0
        self.prompts: list[str] = []
        self.models: list[str] = []

    def __call__(
        self,
        prompt: str,
        schema: type[BaseModel],
        temperature: float = 0.0,
        *,
        model: str | None = None,
        max_output_tokens: int = 4000,
    ) -> tuple[AiStep, LlmUsage]:
        self.prompts.append(prompt)
        self.models.append(model or "")
        # When the script runs out, the last answer repeats.
        answer = self._answers[min(self._next, len(self._answers) - 1)]
        self._next += 1
        if isinstance(answer, Exception):
            raise answer
        return answer, FAKE_USAGE.model_copy()
