"""
Projects worker for Klaus — project generation and scaffolding.

STATUS: functional

Uses the existing OpenAI client to generate project scaffolds from
natural-language specifications.  No browser automation, no new API keys.

Outputs are written to a ``projects/`` directory at the project root.
Never executes generated code automatically.  Never pushes to any remote
without explicit user confirmation.

Actions:
    generate       — Generate a project scaffold from a specification.
    list_templates — List available project template types.
"""

from __future__ import annotations

import json
import logging
import re
import textwrap
from pathlib import Path
from typing import Any

from openai import OpenAI

from klaus.core.config import config
from klaus.core.schema import NO_ARGS, args, with_scopes
from klaus.workers.base import Worker

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
_PROJECTS_DIR = _PROJECT_ROOT / "projects"

# ---------------------------------------------------------------------------
# Template definitions
# ---------------------------------------------------------------------------
TEMPLATES: dict[str, dict[str, str]] = {
    "website": {
        "description": "Static or dynamic website (HTML/CSS/JS, optionally React/Vite/Next.js).",
        "default_structure": "index.html, styles.css, script.js, README.md",
    },
    "model": {
        "description": "Machine learning model project (Python training script, data loading, eval).",
        "default_structure": "train.py, model.py, data/, requirements.txt, README.md",
    },
    "code": {
        "description": "General code library or application (Python, JS, etc.).",
        "default_structure": "src/, tests/, README.md, requirements.txt or package.json",
    },
    "hardware": {
        "description": "Hardware design document (bill of materials, schematic description, docs).",
        "default_structure": "docs/, bom.md, schematic.md, README.md",
    },
    "api": {
        "description": "REST API project (Flask/FastAPI/Express with endpoints).",
        "default_structure": "app.py or server.js, routes/, models/, README.md, requirements.txt",
    },
}


def _get_openai_client() -> OpenAI:
    """Return an OpenAI client using the configured API key."""
    return OpenAI(api_key=config.require("OPENAI_API_KEY"))


def _sanitise_name(name: str) -> str:
    """Convert a project name to a filesystem-safe slug."""
    slug = re.sub(r"[^\w\s-]", "", name.lower())
    slug = re.sub(r"[\s]+", "-", slug).strip("-")
    return slug or "project"


# ---------------------------------------------------------------------------
# Action implementations
# ---------------------------------------------------------------------------

def _list_templates() -> str:
    """Return available project template types.

    Returns:
        JSON string mapping template name → description.
    """
    result = {
        name: info["description"] for name, info in TEMPLATES.items()
    }
    return json.dumps(result, indent=2)


def _generate(spec: str) -> str:
    """Generate a project scaffold from a natural-language specification.

    Steps:
    1. Sends the spec to OpenAI to produce a file tree with contents.
    2. Parses the response into files.
    3. Writes files to ``projects/<project-name>/``.
    4. Returns a summary of what was generated.

    Args:
        spec: Natural-language project description / requirements.

    Returns:
        Summary string with output path and generated files.
    """
    client = _get_openai_client()

    # Determine the best template type from the spec.
    template_list = "\n".join(
        f"- {name}: {info['description']}"
        for name, info in TEMPLATES.items()
    )

    prompt = textwrap.dedent(f"""\
        Generate a complete project scaffold based on this specification:

        --- SPECIFICATION ---
        {spec}
        --- END SPECIFICATION ---

        Available template types:
        {template_list}

        Produce your response as a JSON object with these keys:
        - "project_name": a short, descriptive name for the project (lowercase, hyphens OK)
        - "template_type": one of {list(TEMPLATES.keys())}
        - "files": a list of objects, each with:
            - "path": relative file path (e.g. "src/main.py")
            - "content": the full file content as a string
        - "summary": a 2-3 sentence description of what was generated

        Rules:
        - Generate REAL, working code — not placeholders or TODOs.
        - Include a README.md with setup instructions.
        - Include dependency files (requirements.txt, package.json, etc.) where appropriate.
        - For Python projects, include a .gitignore.
        - Keep the scaffold focused and practical — not bloated.
        - Respond with ONLY valid JSON, no markdown fences.
    """)

    try:
        response = client.chat.completions.create(
            model="gpt-4o",
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You are a senior software engineer who generates "
                        "clean, well-structured project scaffolds.  Always "
                        "respond with valid JSON only — no markdown fences, "
                        "no commentary outside the JSON."
                    ),
                },
                {"role": "user", "content": prompt},
            ],
            temperature=0.3,
        )

        raw = response.choices[0].message.content or "{}"

        # Strip markdown fences if present.
        raw = raw.strip()
        if raw.startswith("```"):
            raw = raw.split("\n", 1)[-1]
        if raw.endswith("```"):
            raw = raw.rsplit("```", 1)[0]
        raw = raw.strip()

        result = json.loads(raw)

    except json.JSONDecodeError as exc:
        log.error("LLM returned invalid JSON for project generation: %s", exc)
        return f"Error: LLM returned invalid JSON.  Raw response (first 500 chars): {raw[:500]}"
    except Exception as exc:
        return f"Error generating project: {exc}"

    # Extract fields.
    project_name = _sanitise_name(result.get("project_name", "project"))
    files = result.get("files", [])
    summary = result.get("summary", "Project generated.")
    template_type = result.get("template_type", "code")

    if not files:
        return "Error: LLM did not generate any files."

    # Write files to disk.
    project_dir = _PROJECTS_DIR / project_name
    project_dir.mkdir(parents=True, exist_ok=True)

    written = []
    for file_entry in files:
        rel_path = file_entry.get("path", "")
        content = file_entry.get("content", "")
        if not rel_path:
            continue

        # Security: prevent path traversal.
        clean_path = Path(rel_path)
        if ".." in clean_path.parts:
            log.warning("Skipping suspicious path: %s", rel_path)
            continue

        full_path = project_dir / clean_path
        full_path.parent.mkdir(parents=True, exist_ok=True)
        full_path.write_text(content, encoding="utf-8")
        written.append(str(clean_path))
        log.info("Wrote %s", full_path)

    # Build result summary.
    result_lines = [
        f"Project: {project_name}",
        f"Type: {template_type}",
        f"Location: {project_dir}",
        f"Files generated: {len(written)}",
        "",
        "Files:",
    ]
    for f in written:
        result_lines.append(f"  - {f}")
    result_lines.append("")
    result_lines.append(f"Summary: {summary}")

    log.info(
        "Generated project %r (%d files) at %s.",
        project_name,
        len(written),
        project_dir,
    )
    return "\n".join(result_lines)


# ---------------------------------------------------------------------------
# Worker class
# ---------------------------------------------------------------------------

# Permission scope per action (klaus/core/policy.py reads them).
_SCOPES: dict[str, tuple[str, ...]] = {
    "generate": ("write",),
    "list_templates": ("read",),
}


class ProjectsWorker(Worker):
    """Project generation and scaffolding worker.

    Uses OpenAI to generate project scaffolds from natural-language
    specifications.  Writes output to ``projects/<name>/`` at the
    project root.  Never executes generated code.
    """

    @property
    def name(self) -> str:
        """Return the worker name."""
        return "projects"

    def health(self) -> dict[str, str]:
        if config.get("OPENAI_API_KEY"):
            return {
                "status": "ok",
                "detail": "list_templates is offline. generate uses OpenAI.",
            }
        return {
            "status": "degraded",
            "detail": "list_templates works offline. generate needs OPENAI_API_KEY.",
        }

    def describe(self) -> dict[str, str]:
        """Return available actions and their descriptions."""
        return {
            "generate": (
                "Generate a project scaffold from a natural-language "
                "specification.  Uses OpenAI to produce real, working code.  "
                "Parameters: spec (str — project description/requirements).  "
                "Returns: summary with output path and generated files."
            ),
            "list_templates": (
                "List available project template types.  "
                "No parameters.  "
                "Returns: JSON mapping of template names to descriptions."
            ),
        }

    def schemas(self) -> dict[str, dict[str, Any]]:
        """JSON Schema per action; the agent validates arguments before run()."""
        return with_scopes({
            "generate": args(("spec",), spec={"type": "string", "minLength": 1}),
            "list_templates": NO_ARGS,
        }, _SCOPES)

    def run(self, action: str, **kwargs: object) -> str:
        """Execute the named action.

        Args:
            action: One of 'generate', 'list_templates'.
            **kwargs: Action-specific arguments.

        Returns:
            Result string.

        Raises:
            ValueError: If *action* is unknown.
        """
        self._assert_action(action)

        if action == "generate":
            spec = str(kwargs.get("spec", ""))
            if not spec:
                return "Error: 'generate' requires a 'spec' parameter."
            return _generate(spec)

        if action == "list_templates":
            return _list_templates()

        return f"Unhandled action: {action!r}"


# ---------------------------------------------------------------------------
# Module-level singleton for auto-registration.
# ---------------------------------------------------------------------------
worker = ProjectsWorker()
