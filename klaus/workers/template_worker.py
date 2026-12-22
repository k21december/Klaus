"""
Template for a custom Klaus tool. Copy this file, then change the four marked
places. docs/custom-tool.md walks through it.

STATUS: example (not registered by default)

Register a copy with ``KLAUS_EXTRA_WORKERS=path/to/your_file.py`` (comma-separate
several). The registry imports the file and registers its module-level
``worker``. Nothing else in Klaus needs to change:

- the planner sees ``describe()`` (what each action does) and ``schemas()``;
- the agent validates arguments against the schema before ``run()``;
- the policy reads each action's scope (read, write, external, money) at
  execution time. Custom tools are owner-only unless a workspace ``allow``
  lists them, and ``money`` or ``write`` + ``external`` actions wait for a
  human approval.
"""

from __future__ import annotations

from typing import Any

from klaus.core.schema import args, with_scopes
from klaus.workers.base import Worker


class TemplateWorker(Worker):
    # 1. A unique lowercase name. The planner calls it as "<name>.<action>".
    name = "template"
    # Bump when an action's arguments or meaning change.
    version = "1"

    # 2. One line per action. The model reads this text, so say what it returns.
    def describe(self) -> dict[str, str]:
        return {"shout": "Return the text in upper case. Parameters: text (str)."}

    # 3. A JSON Schema per action, plus its permission scope.
    def schemas(self) -> dict[str, dict[str, Any]]:
        return with_scopes(
            {"shout": args(("text",), text={"type": "string", "minLength": 1})},
            {"shout": ("read",)},
        )

    # 4. Do the work. Return a string. Raise ValueError for bad input the model
    #    can fix, RetryableError (klaus.workers.base) for a failure worth retrying.
    def run(self, action: str, **kwargs: object) -> str:
        self._assert_action(action)
        return str(kwargs["text"]).upper()


worker = TemplateWorker()
