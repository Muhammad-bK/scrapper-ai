# Recipes

A recipe says how to read one careers site: where the job list is, and where each value sits on the
page. It is written as a YAML file. [example.yaml](example.yaml) reads an invented site.

## A recipe is data

A recipe can never run code. It holds only the parts listed here, and anything else is refused. The
file is read with a safe YAML loader, so a tag that asks for a program object is an error.

## The top level

| Part | Meaning |
| --- | --- |
| `schema_version` | The recipe format. Always `1` |
| `start_urls` | One to five list pages to begin from |
| `listing` | How to read the list of jobs. `format` is `html` or `json` |
| `detail` | How to read one job's own page. Without it, `listing` must read `description` |
| `limits` | Hard stops for one run |
| `notes` | A note for people |

## Inside `listing` and `detail`

| Part | Meaning |
| --- | --- |
| `item` | Selects each job on a list page: a CSS selector (HTML) or a path such as `$.jobs[*]` (JSON) |
| `fields` | Each rule reads one value from the item (listing) or the whole page (detail). `:self` is the item |
| `css`, `path`, `main_text` | Where to read. Use exactly one |
| `attr` | Read this attribute instead of the element's text |
| `regex` | Keep the first capture group, or the whole match. No match gives an empty value |
| `template` | Put the value into a fixed string at `{value}`, URL-encoded |
| `date_format` | Read the value as a date in this format. A value that does not fit becomes empty |
| `pagination` | `none`: only the start URLs. `next_link`: follow `next` until missing or already seen. `param`: add `param=start`, then `start+step`, until a page has no new job |
| `count` | The site's own total number of jobs, read from the first page |
| `anchors` | Things that must be on every healthy list page |
| `empty_marker` | What the site shows when it has no jobs |
| `url_template` | (`detail`) The job page address, built with `{posting_id}` |
| `structured_data` | (`detail`) Use the page's `JobPosting` data: `fallback` fills gaps, `prefer` wins, `off` ignores it |

## Check a file

```text
uv run python -m src.recipe_io recipes/example.yaml
```

It prints `OK`, or one line for each problem. A file may be at most 100,000 bytes.
