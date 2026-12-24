# T-409 · Policy code for AI answers

| | |
| --- | --- |
| Milestone | 4 · AI set-up |
| Stage | S2 |
| Depends on | T-101, T-103 |
| Requirements | SEC-10, SEC-1 |
| Design | SDD 12.4 (`AiStep`), 12.6 |
| Size | Small |
| Network | No |

## Goal

Check every answer of the AI with plain code before anything happens. The AI can only ask. This code decides.

## Files

- Create: `src/ai_policy.py`, `tests/test_ai_policy.py`

## Build

```python
class AiStep(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["fetch_page", "submit_recipe"]
    url: str | None = Field(default=None, max_length=2000)
    recipe: Recipe | None = None
    notes: str | None = Field(default=None, max_length=300)

class PolicyResult(BaseModel):
    allowed: bool
    reason: str | None = None     # one plain sentence, written by this module

def check_step(step: AiStep, allowed_hosts: list[str], fetches_done: int, max_fetches: int) -> PolicyResult: ...
```

The hosts of a recipe come from `recipe_hosts(recipe)` in `src/models.py` (T-101), which returns a set. Import it. Do not write it again.

`check_step` refuses in these cases. The first one that applies gives the reason.

| Action | Refused when | Reason |
| --- | --- | --- |
| `fetch_page` | `url` is missing | "A fetch needs a URL." |
| `fetch_page` | `parse_target(url)` raises (not http or https, a user name, another port) | "That URL is not allowed." |
| `fetch_page` | The host is not in `allowed_hosts` | "That host is not approved for this site." |
| `fetch_page` | `fetches_done >= max_fetches` | "No page fetches are left." |
| `submit_recipe` | `recipe` is missing | "A recipe is needed." |
| `submit_recipe` | A host from `recipe_hosts` is not in `allowed_hosts` | "The recipe points to a host that is not approved." |

Otherwise the step is allowed.

Rules for this module:

- It never fetches, never calls the AI and never touches the database.
- A reason never repeats the URL or any other text the AI wrote. Text from the AI may itself come from a website.
- This check does not replace the fetcher's own checks. Both run. The fetcher still refuses private addresses, robots.txt rules and everything else.

## Tests

With `allowed_hosts = ["careers.example.test"]`:

- A fetch of `https://careers.example.test/jobs` is allowed.
- A fetch with no URL is refused.
- `http://169.254.169.254/latest/meta-data` is refused.
- `https://evil.example.test/` is refused.
- `ftp://careers.example.test/x`, `https://user:pw@careers.example.test/` and `https://careers.example.test:8443/` are refused.
- `https://CAREERS.example.test/jobs` is allowed. Host names ignore case.
- With `fetches_done == max_fetches`, a fetch is refused.
- `submit_recipe` with no recipe is refused.
- A recipe with a start URL on another host is refused. So is one with a `detail.url_template` on another host.
- The `simple_html` fixture recipe is allowed.
- `AiStep` refuses an unknown action, an unknown key, and notes longer than 300 characters.
- No reason string contains the URL that was passed in.

## Done when

- [x] `uv run pytest tests/test_ai_policy.py` passes
- [x] `uv run ruff check src tests` reports no problems
- [x] `src/ai_policy.py` imports nothing from `src.fetch`, `src.llm` or `src.db`

## Not in this ticket

- The loop that uses these checks (T-411)
