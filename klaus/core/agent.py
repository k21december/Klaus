"""
Klaus agentic harness — the brain that plans and executes multi-step goals.

STATUS: functional

The ``KlausAgent`` receives a natural-language goal, uses an LLM to decompose
it into an ordered plan of worker actions, executes each step, feeds results
back into context, and handles failures with retry/replan logic.

Usage::

    from klaus.core.agent import KlausAgent
    agent = KlausAgent()
    result = agent.handle_goal("Send me a daily brief of my top emails and agenda")
"""

from __future__ import annotations

import json
import logging
import textwrap
from typing import Any

from openai import OpenAI

from klaus.core.config import config
from klaus.core.registry import WorkerRegistry

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
MAX_ITERATIONS: int = 10
MAX_RETRIES_PER_STEP: int = 3
DEFAULT_MODEL: str = "gpt-4o"

# ---------------------------------------------------------------------------
# System prompt template
# ---------------------------------------------------------------------------
_SYSTEM_PROMPT = textwrap.dedent("""\
    You are Klaus, an agentic personal assistant.  You plan and execute
    multi-step goals by calling tools (workers).

    ## Available workers and their actions

    {tools_description}

    ## Your task

    Given the user's goal and any prior step results, output a JSON array of
    steps to execute.  Each step is an object:

    ```json
    {{
      "worker": "<worker name>",
      "action": "<action name>",
      "kwargs": {{"<arg>": "<value>", ...}},
      "reason": "one-line explanation of why this step is needed"
    }}
    ```

    Rules:
    1. Output ONLY a valid JSON array — no markdown fences, no commentary.
    2. Use only workers and actions listed above.
    3. Order steps logically — later steps may depend on earlier results.
    4. If a previous step failed or was unavailable, adapt your plan.
    5. If the goal is already satisfied by prior results, return an empty
       array ``[]``.
    6. Keep plans short — prefer fewer, well-chosen steps.
""")

_REPLAN_USER = textwrap.dedent("""\
    ## Goal
    {goal}

    ## Completed steps so far
    {history}

    ## Instruction
    Plan the remaining steps to achieve the goal.
    If the goal is fully satisfied, return an empty JSON array [].
""")


class KlausAgent:
    """Agentic harness that plans and executes multi-step goals.

    Args:
        registry: Pre-populated ``WorkerRegistry``.  If ``None``, a new
            registry is created and ``auto_register()`` is called.
        model: OpenAI model name to use for planning.
    """

    def __init__(
        self,
        registry: WorkerRegistry | None = None,
        model: str = DEFAULT_MODEL,
    ) -> None:
        self._model = model
        self._client = OpenAI(api_key=config.require("OPENAI_API_KEY"))

        if registry is None:
            registry = WorkerRegistry()
            registry.auto_register()
        self._registry = registry

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def handle_goal(self, goal: str) -> str:
        """Plan and execute a multi-step goal.

        1. Sends the goal + tool descriptions to the LLM to get a plan.
        2. Executes each planned step via the registry.
        3. Feeds results back into context for the next planning round.
        4. On failure, retries the step (up to ``MAX_RETRIES_PER_STEP``),
           then replans the remaining work.
        5. Stops after ``MAX_ITERATIONS`` total executed steps.

        Args:
            goal: Natural-language description of what to accomplish.

        Returns:
            A consolidated string summarising all step results.
        """
        log.info("=== New goal: %s", goal)

        history: list[dict[str, Any]] = []
        iteration = 0

        while iteration < MAX_ITERATIONS:
            # ---- Ask the LLM to plan (or replan) -----------------------
            plan = self._plan(goal, history)

            if not plan:
                log.info("LLM returned empty plan — goal satisfied.")
                break

            log.info(
                "Plan has %d step(s): %s",
                len(plan),
                [s.get("action") for s in plan],
            )

            # ---- Execute each step in the plan -------------------------
            for step in plan:
                if iteration >= MAX_ITERATIONS:
                    log.warning("Reached MAX_ITERATIONS (%d). Stopping.", MAX_ITERATIONS)
                    history.append({
                        "step": "limit_reached",
                        "note": f"Stopped after {MAX_ITERATIONS} iterations.",
                    })
                    break

                iteration += 1
                result_entry = self._execute_step(step, attempt=1)
                history.append(result_entry)

                # If the step was unavailable (NotImplementedError), we
                # break out to replan without that action.
                if result_entry.get("status") == "unavailable":
                    log.info("Step unavailable — will replan.")
                    break

            else:
                # All steps in this plan executed; check if we need more.
                # Ask the LLM again — it will return [] if done.
                continue

            # We broke out of the for-loop (unavailable / limit).
            # The while-loop will replan on next iteration.
            continue

        # ---- Consolidate results ------------------------------------
        return self._consolidate(goal, history)

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _plan(
        self,
        goal: str,
        history: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Ask the LLM to produce an execution plan (JSON array of steps).

        Args:
            goal: The user's goal.
            history: List of already-completed step results.

        Returns:
            A list of step dicts parsed from the LLM's JSON output.
            Returns an empty list if the LLM signals completion.
        """
        tools_desc = json.dumps(self._registry.list_all(), indent=2)
        system = _SYSTEM_PROMPT.format(tools_description=tools_desc)

        history_text = (
            json.dumps(history, indent=2, default=str) if history else "None yet."
        )
        user_msg = _REPLAN_USER.format(goal=goal, history=history_text)

        log.debug("Planning prompt:\n%s", user_msg[:500])

        response = self._client.chat.completions.create(
            model=self._model,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user_msg},
            ],
            temperature=0.2,
        )

        raw = response.choices[0].message.content or "[]"

        # Strip markdown code fences if the model wraps them.
        raw = raw.strip()
        if raw.startswith("```"):
            raw = raw.split("\n", 1)[-1]  # drop opening fence line
        if raw.endswith("```"):
            raw = raw.rsplit("```", 1)[0]
        raw = raw.strip()

        try:
            plan = json.loads(raw)
        except json.JSONDecodeError:
            log.error("LLM returned invalid JSON plan: %s", raw[:300])
            return []

        if not isinstance(plan, list):
            log.error("LLM plan is not a list: %s", type(plan))
            return []

        return plan

    def _execute_step(
        self,
        step: dict[str, Any],
        attempt: int,
    ) -> dict[str, Any]:
        """Execute a single planned step with retry logic.

        Args:
            step: A dict with keys ``worker``, ``action``, ``kwargs``, ``reason``.
            attempt: Current attempt number (1-based).

        Returns:
            A result dict containing the step info and outcome.
        """
        worker_name = step.get("worker", "unknown")
        action = step.get("action", "unknown")
        kwargs = step.get("kwargs", {})
        reason = step.get("reason", "")

        log.info(
            "Step [%s.%s] (attempt %d): %s",
            worker_name,
            action,
            attempt,
            reason,
        )

        try:
            worker = self._registry.get(worker_name)
        except KeyError as exc:
            log.error("Worker not found: %s", exc)
            return {
                "worker": worker_name,
                "action": action,
                "status": "error",
                "error": str(exc),
            }

        try:
            result = worker.run(action, **kwargs)
            log.info(
                "Step [%s.%s] succeeded (%d chars).",
                worker_name,
                action,
                len(result),
            )
            return {
                "worker": worker_name,
                "action": action,
                "status": "success",
                "result": result,
            }

        except NotImplementedError:
            log.warning(
                "Step [%s.%s] is not yet implemented (planned stub).",
                worker_name,
                action,
            )
            return {
                "worker": worker_name,
                "action": action,
                "status": "unavailable",
                "error": (
                    f"Action {action!r} on worker {worker_name!r} is planned "
                    f"but not yet implemented."
                ),
            }

        except Exception as exc:
            log.exception(
                "Step [%s.%s] failed (attempt %d): %s",
                worker_name,
                action,
                attempt,
                exc,
            )

            if attempt < MAX_RETRIES_PER_STEP:
                log.info("Retrying step [%s.%s]…", worker_name, action)
                return self._execute_step(step, attempt + 1)

            return {
                "worker": worker_name,
                "action": action,
                "status": "error",
                "error": f"Failed after {attempt} attempts: {exc}",
            }

    def _consolidate(
        self,
        goal: str,
        history: list[dict[str, Any]],
    ) -> str:
        """Build a human-readable summary of all executed steps.

        Args:
            goal: The original goal.
            history: List of step result dicts.

        Returns:
            A formatted summary string.
        """
        lines: list[str] = [f"Goal: {goal}", ""]

        for i, entry in enumerate(history, 1):
            status = entry.get("status", "unknown")
            worker = entry.get("worker", "?")
            action = entry.get("action", "?")

            if status == "success":
                result_preview = str(entry.get("result", ""))[:300]
                lines.append(f"Step {i} [{worker}.{action}]: ✓ {result_preview}")
            elif status == "unavailable":
                lines.append(f"Step {i} [{worker}.{action}]: ⊘ (planned, not yet implemented)")
            elif status == "error":
                lines.append(f"Step {i} [{worker}.{action}]: ✗ {entry.get('error', '')}")
            else:
                lines.append(f"Step {i}: {entry}")

        lines.append("")
        successes = sum(1 for e in history if e.get("status") == "success")
        lines.append(
            f"Completed {successes}/{len(history)} steps successfully."
        )

        return "\n".join(lines)
