# Add a custom tool in under 15 minutes

You will copy the template worker, turn it into a `word_stats` tool, register it, run a goal that uses it, and add an eval task for it. Start from a working checkout ([setup.md](setup.md), "Run without Docker"). No API key is needed: the offline demo planner runs any tool you name as `call <worker>.<action> with {json}`.

`scripts/fresh_clone_test.sh` follows this page on a fresh clone. It runs every block marked `title=step` and writes every block marked `file=<path>`, in order, so the commands below are the tested ones.

## 1. Copy the template

`klaus/workers/template_worker.py` is a complete one-action worker with the four places to change marked. Copy it outside the `klaus` package, so your tool stays out of Klaus's own code:

```bash title=step
mkdir -p custom_tools
cp klaus/workers/template_worker.py custom_tools/word_stats.py
```

## 2. Make it yours: name, description, schema and scope, run

Replace the copy's contents with this:

```python file=custom_tools/word_stats.py
"""word_stats: count the words and characters in a text (a Klaus custom tool)."""

from __future__ import annotations

from typing import Any

from klaus.core.schema import args, with_scopes
from klaus.workers.base import Worker


class WordStatsWorker(Worker):
    name = "word_stats"
    version = "1"

    def describe(self) -> dict[str, str]:
        return {"count": "Count the words and characters in a text. Parameters: text (str)."}

    def schemas(self) -> dict[str, dict[str, Any]]:
        return with_scopes(
            {"count": args(("text",), text={"type": "string", "minLength": 1})},
            {"count": ("read",)},
        )

    def run(self, action: str, **kwargs: object) -> str:
        self._assert_action(action)
        text = str(kwargs["text"])
        return f"{len(text.split())} words, {len(text)} characters"


worker = WordStatsWorker()
```

What each part does:

- `name` and `describe()` are what the planner sees. The model picks tools from these lines, so say what the action returns.
- `schemas()` is a JSON Schema per action. The agent checks arguments against it before `run()` is called, and a bad call goes back to the planner as "field 'text': expected ...", so the model can fix it. `args(("text",), text=...)` is a closed object schema with `text` required.
- The scope (`read`, `write`, `external`, `money`) is what the policy checks at execution time. `read` runs without asking. `money`, or `write` together with `external`, pauses for an owner approval (Discord buttons or the console).
- `run()` returns a string. Raise `ValueError` for input the model can fix and `klaus.workers.base.RetryableError` for a failure worth retrying.

## 3. Register it

The registry loads every file (or dotted module) listed in `KLAUS_EXTRA_WORKERS`, comma-separated, and registers its module-level `worker`. A file that fails to import shows up as `unavailable` in the console instead of disappearing.

```bash title=step
export KLAUS_EXTRA_WORKERS=custom_tools/word_stats.py
```

Put the same line in `.env` to keep it for the web console and the Discord bot.

## 4. Run a goal that uses it

```bash title=step
.venv/bin/klaus run --owner 'call word_stats.count with {"text": "the quick brown fox"}'
```

It prints `4 words, 19 characters`. `--owner` uses the owner policy: custom tools are owner-only by default, like every tool not on the public list. To give members of a Discord server access, run `/klaus setup allow:word_stats.count` there.

With `OPENAI_API_KEY` set the planner is the model, so plain language works too: `klaus run --owner "How many words are in 'the quick brown fox'?"`.

## 5. Add an eval task for it

Tasks in `evals/custom/` run against the mock tools plus your real workers from `KLAUS_EXTRA_WORKERS`. `answer_contains` checks the final answer; `required_calls` checks the tool was called with these arguments.

```json file=evals/custom/ws01_word_count.json
{
  "id": "ws01_word_count",
  "group": "single_tool",
  "goal": "call word_stats.count with {\"text\": \"the quick brown fox\"}",
  "fixtures": {},
  "checks": {
    "answer_contains": ["4 words", "19 characters"],
    "required_calls": [{"tool": "word_stats.count", "args": {"text": "the quick brown fox"}}]
  }
}
```

```bash title=step
.venv/bin/klaus eval --suite custom --out custom-results
```

The task prints as `ok   ws01_word_count-r1` and the report lands in `custom-results/`. With a key, `klaus eval --suite custom --planner openai` runs the same task with gpt-4o-mini and a natural-language goal is a fairer test of your `describe()` text.

## Checklist

- [ ] unique lowercase `name`
- [ ] one `describe()` line per action, saying what it returns
- [ ] a schema per action, with the right scope
- [ ] listed in `KLAUS_EXTRA_WORKERS`
- [ ] at least one task in `evals/custom/`
