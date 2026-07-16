"""
Projects worker for Klaus — "do projects for me" automation.

STATUS: planned — not yet implemented

Intended to draft, scaffold, and manage project outputs including websites,
ML models, code libraries, and hardware design documents.  Delegates heavy
lifting to coding agents / subprocesses and writes results to a local
``projects/`` workspace.

Actions (planned):
    draft_project  — Generate a project draft from a specification.
    scaffold_repo  — Create a repo skeleton with boilerplate.
"""

from __future__ import annotations

from klaus.workers.base import Worker


# TODO(roadmap): Implementation blueprint for the projects worker.
#
# Architecture:
#   This worker acts as a coordinator that delegates actual code/content
#   generation to external tools, then organises the output.
#
# draft_project(spec, kind):
#   `kind` is one of: "website", "model", "code", "hardware".
#
#   1. Parse the specification string into structured requirements.
#   2. Based on `kind`, select the appropriate generation strategy:
#
#      "website":
#        - Use an LLM (OpenAI API) to generate HTML/CSS/JS from the spec.
#        - Write files to projects/<project_name>/src/.
#        - Optionally scaffold a Vite or Next.js project.
#
#      "model":
#        - Generate a Python training script from the spec.
#        - Include data loading, model definition, training loop, eval.
#        - Write to projects/<project_name>/ with requirements.txt.
#
#      "code":
#        - Shell out to a coding CLI agent (e.g. aider, or call an LLM
#          with a file-generation system prompt).
#        - Generate a file tree matching the spec.
#        - Write to projects/<project_name>/.
#
#      "hardware":
#        - Generate a design document / bill of materials / schematic
#          description from the spec using an LLM.
#        - Write markdown + diagrams to projects/<project_name>/.
#
#   3. Return a summary of what was generated + the path to the output.
#
# scaffold_repo(name, spec):
#   1. Create projects/<name>/ directory.
#   2. Generate boilerplate files based on the spec:
#      - README.md (from spec), .gitignore, LICENSE, basic structure.
#   3. Optionally initialise a git repo (git init) — but NEVER push
#      or commit without explicit user confirmation.
#   4. Return the path and a summary of the scaffolded structure.
#
# Safety:
#   - NEVER push code to any remote (GitHub, GitLab, etc.) without
#     explicit user confirmation via notifier.
#   - NEVER execute generated code automatically — only write it to disk.
#   - All outputs go to the local projects/ directory, never to system
#     paths or the Klaus source tree.
#   - Log all file writes for auditability.


class ProjectsWorker(Worker):
    """Project generation and scaffolding worker.

    .. warning::
        This worker is planned but not yet implemented.  All actions raise
        ``NotImplementedError``.  See the module-level TODO for the full
        implementation blueprint.
    """

    @property
    def name(self) -> str:
        """Return the worker name."""
        return "projects"

    def describe(self) -> dict[str, str]:
        """Return available actions and their descriptions."""
        return {
            "draft_project": (
                "[PLANNED] Generate a project draft from a specification.  "
                "Parameters: spec (str — project description), "
                "kind (str — one of 'website', 'model', 'code', 'hardware').  "
                "Returns: summary string with output path."
            ),
            "scaffold_repo": (
                "[PLANNED] Create a repository skeleton with boilerplate.  "
                "Parameters: name (str — project name), spec (str — description).  "
                "Returns: path and structure summary."
            ),
        }

    def run(self, action: str, **kwargs: object) -> str:
        """Raise NotImplementedError for all actions (planned stub).

        Args:
            action: Action name.
            **kwargs: Action arguments.

        Raises:
            NotImplementedError: Always — this worker is not yet built.
            ValueError: If *action* is not recognised.
        """
        self._assert_action(action)
        raise NotImplementedError(
            f"projects.{action} is planned but not yet implemented — "
            f"see ROADMAP.md and the TODO blueprint in klaus/workers/projects.py."
        )


def draft_project(spec: str, kind: str) -> str:
    """Generate a project draft from a specification.

    Args:
        spec: Natural-language project description / requirements.
        kind: Type of project — one of ``"website"``, ``"model"``,
              ``"code"``, ``"hardware"``.

    Returns:
        Summary of generated output and the file path.

    Raises:
        NotImplementedError: Not yet implemented.
    """
    raise NotImplementedError("planned — see ROADMAP.md")


def scaffold_repo(name: str, spec: str) -> str:
    """Create a repository skeleton with boilerplate.

    Args:
        name: Name of the project / repository.
        spec: Description of the project for README and structure.

    Returns:
        Path to the scaffolded directory and a structure summary.

    Raises:
        NotImplementedError: Not yet implemented.
    """
    raise NotImplementedError("planned — see ROADMAP.md")


# ---------------------------------------------------------------------------
# Module-level singleton for auto-registration.
# ---------------------------------------------------------------------------
worker = ProjectsWorker()
