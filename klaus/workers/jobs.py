"""
Jobs worker for Klaus — automated job-application workflow on Handshake.

STATUS: partial — search and cover-letter prep are implemented; submission does not complete

Automates Handshake search and OpenAI cover-letter preparation. Selectors
still need a live check. ``submit_application`` is hard-gated and, on
confirmation, only notifies the owner — it does not fill or submit the form.

Reuses the web worker's persistent browser context.  Handshake uses school
SSO — assumes a one-time manual login that persists in the browser profile.

Actions:
    find_postings       — Search Handshake for matching postings.
    prepare_application — Assemble tailored cover letter and resume notes
                          via OpenAI (preparation only — never submits).
    submit_application  — Preview only. confirm=True notifies and stops.

Safety:
    - submit_application is HARD-GATED: confirm=False returns a preview.
      confirm=True sends a notification and stops. The form is never submitted.
    - Logs every application to data/job_applications_log.json.
    - Never stores or logs passwords; relies on saved browser sessions.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any

from openai import OpenAI

from klaus.core.coerce import coerce_bool
from klaus.core.config import config
from klaus.core.notifier import notify
from klaus.core.schema import BOOL, STR, args, with_scopes
from klaus.workers.base import Worker
from klaus.workers.web import (
    _SCREENSHOT_DIR,
    _get_page,
    _screenshot,
)

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
_APPLICATIONS_LOG = _PROJECT_ROOT / "data" / "job_applications_log.json"

# ---------------------------------------------------------------------------
# Handshake URLs
# ---------------------------------------------------------------------------
_HANDSHAKE_BASE = "https://app.joinhandshake.com"

# ---------------------------------------------------------------------------
# Selector map for Handshake.
#
# Handshake uses school SSO and updates their UI periodically.  ALL
# selectors below need verification against the live site.  When a
# selector breaks, update THIS dict; business logic should not change.
# ---------------------------------------------------------------------------
SELECTORS: dict[str, str] = {
    # -- Login / session detection --
    # VERIFY: Check how Handshake indicates a logged-out state.
    # Typically redirects to a login page or shows a "Sign In" button.
    "login_indicator": "a[href*='login'], button:has-text('Sign In'), [data-testid*='login']",

    # VERIFY: Check the element that confirms a logged-in state (e.g.
    # user avatar, profile link, or navigation element only visible
    # when authenticated).
    "logged_in_indicator": "[data-testid='user-menu'], a[href*='profile'], nav[aria-label*='user' i]",

    # -- Job search --
    # VERIFY: Check the Handshake jobs search page URL and input field.
    "search_input": "input[placeholder*='Search' i], input[name*='search' i], input[aria-label*='search' i]",

    # VERIFY: Check filter controls on the Handshake jobs search page.
    # Filters may include location, job type, etc.
    "filter_location": "input[placeholder*='location' i], input[aria-label*='location' i]",
    "filter_job_type": "select[name*='type' i], [data-testid*='job-type']",

    # VERIFY: Check the search submit button or mechanism.
    "search_submit": "button[type='submit'], button:has-text('Search'), button[aria-label*='search' i]",

    # VERIFY: Check job posting cards/rows on the search results page.
    "posting_card": "[data-testid='job-card'], div[class*='job-card'], a[class*='posting']",

    # VERIFY: Check how the job title appears within a posting card.
    "posting_title": "h3, a[class*='title'], [data-testid='job-title']",

    # VERIFY: Check how the company name appears within a posting card.
    "posting_company": "span[class*='company'], [data-testid='company-name'], div[class*='employer']",

    # VERIFY: Check how location appears within a posting card.
    "posting_location": "span[class*='location'], [data-testid='job-location']",

    # VERIFY: Check how the posting date appears.
    "posting_date": "span[class*='date'], [data-testid='posted-date'], time",

    # -- Posting detail page --
    # VERIFY: Check how the full job description appears on a detail page.
    "job_description": "[data-testid='job-description'], div[class*='description'], div[class*='job-details']",

    # -- Application form --
    # VERIFY: Check the "Apply" button on a job posting detail page.
    "apply_btn": "button:has-text('Apply'), a:has-text('Apply'), [data-testid='apply-button']",

    # VERIFY: Check the cover letter textarea/input on the application form.
    "cover_letter_field": "textarea[name*='cover' i], textarea[aria-label*='cover letter' i], [data-testid='cover-letter']",

    # VERIFY: Check the resume upload input on the application form.
    "resume_upload": "input[type='file'], input[accept*='.pdf'], [data-testid='resume-upload']",

    # VERIFY: Check the submit button on the application form.
    "submit_btn": "button:has-text('Submit'), button[type='submit'][class*='primary'], [data-testid='submit-application']",

    # VERIFY: Check confirmation message after successful submission.
    "submit_confirmation": "[data-testid='success-message'], div:has-text('Application submitted'), div[class*='success']",
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _is_logged_in() -> bool:
    """Check if the user is logged into Handshake.

    Returns False if a login indicator is prominent or the logged-in
    indicator is absent.
    """
    try:
        page = _get_page()
        # Navigate to Handshake if not already there.
        current = page.url
        if "joinhandshake.com" not in current:
            page.goto(_HANDSHAKE_BASE, timeout=15_000, wait_until="domcontentloaded")
            page.wait_for_load_state("networkidle", timeout=15_000)

        # Check for login redirect.
        if "login" in page.url.lower() or "sso" in page.url.lower():
            return False

        # Check for logged-in indicator.
        logged_in = page.locator(SELECTORS["logged_in_indicator"])
        return logged_in.count() > 0
    except Exception:
        return True  # Assume logged in; let actions fail gracefully.


def _ensure_logged_in() -> str | None:
    """Return an error message if not logged in, else None."""
    if not _is_logged_in():
        return (
            "You are not logged into Handshake.  Please run a one-time "
            "manual login:\n"
            "  1. Run the web worker's 'open' action with "
            f"url='{_HANDSHAKE_BASE}'\n"
            "  2. Complete your school's SSO login in the browser window.\n"
            "  3. Your session will persist in data/browser_profile/."
        )
    return None


def _safe_screenshot(label: str) -> str:
    """Take a debug screenshot and return its path."""
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = str(_SCREENSHOT_DIR / f"jobs_{label}_{ts}.png")
    return _screenshot(path)


def _log_application(entry: dict) -> None:
    """Append an application entry to the log file.

    Creates the file if it doesn't exist.
    """
    try:
        if _APPLICATIONS_LOG.exists():
            data = json.loads(_APPLICATIONS_LOG.read_text(encoding="utf-8"))
        else:
            data = []

        data.append(entry)
        _APPLICATIONS_LOG.write_text(
            json.dumps(data, indent=2, default=str),
            encoding="utf-8",
        )
        log.info("Logged application to %s", _APPLICATIONS_LOG)
    except Exception as exc:
        log.error("Failed to log application: %s", exc)


def _get_openai_client() -> OpenAI:
    """Return an OpenAI client using the configured API key."""
    return OpenAI(api_key=config.require("OPENAI_API_KEY"))


# ---------------------------------------------------------------------------
# Action implementations
# ---------------------------------------------------------------------------

def _find_postings(query: str, filters: dict) -> str:
    """Search Handshake for matching job postings.

    Args:
        query: Job search query (title, keywords, etc.).
        filters: Filter criteria — location, job_type, etc.

    Returns:
        JSON string of posting results, or an error message.
    """
    login_err = _ensure_logged_in()
    if login_err:
        return login_err

    page = _get_page()

    try:
        # Navigate to the Handshake jobs page.
        jobs_url = f"{_HANDSHAKE_BASE}/postings"
        page.goto(jobs_url, timeout=15_000, wait_until="domcontentloaded")
        page.wait_for_load_state("networkidle", timeout=15_000)

        # Fill the search box.
        search_input = page.locator(SELECTORS["search_input"])
        if search_input.count() == 0:
            _safe_screenshot("search_no_input")
            return "Error: Could not find search input on Handshake.  See screenshot."

        search_input.first.click(timeout=10_000)
        search_input.first.fill(query, timeout=10_000)

        # Apply location filter if provided.
        location = filters.get("location", "")
        if location:
            try:
                loc_input = page.locator(SELECTORS["filter_location"])
                if loc_input.count() > 0:
                    loc_input.first.click(timeout=5_000)
                    loc_input.first.fill(str(location), timeout=5_000)
                    page.wait_for_timeout(1_000)
            except Exception as exc:
                log.warning("Could not set location filter: %s", exc)

        # Submit search.
        page.keyboard.press("Enter")
        page.wait_for_timeout(3_000)
        page.wait_for_load_state("networkidle", timeout=15_000)

        # Parse posting cards.
        cards = page.locator(SELECTORS["posting_card"])
        count = cards.count()
        if count == 0:
            _safe_screenshot("search_no_results")
            return f"No postings found for {query!r}.  See screenshot."

        postings = []
        for i in range(min(count, 15)):
            try:
                card = cards.nth(i)

                title_el = card.locator(SELECTORS["posting_title"])
                title = title_el.first.text_content() if title_el.count() > 0 else "Unknown"

                company_el = card.locator(SELECTORS["posting_company"])
                company = company_el.first.text_content() if company_el.count() > 0 else ""

                loc_el = card.locator(SELECTORS["posting_location"])
                loc = loc_el.first.text_content() if loc_el.count() > 0 else ""

                date_el = card.locator(SELECTORS["posting_date"])
                date = date_el.first.text_content() if date_el.count() > 0 else ""

                # Extract URL from the card link.
                link = card.get_attribute("href") or ""
                if not link:
                    inner_link = card.locator("a[href]")
                    if inner_link.count() > 0:
                        link = inner_link.first.get_attribute("href") or ""

                posting_id = link.split("/postings/")[-1].split("?")[0] if "/postings/" in link else str(i)

                postings.append({
                    "title": (title or "").strip(),
                    "company": (company or "").strip(),
                    "location": (loc or "").strip(),
                    "date_posted": (date or "").strip(),
                    "posting_id": posting_id,
                    "url": link if link.startswith("http") else f"{_HANDSHAKE_BASE}{link}",
                })
            except Exception as exc:
                log.warning("Error parsing posting card %d: %s", i, exc)

        log.info("Found %d postings for query %r.", len(postings), query)
        return json.dumps(postings, indent=2)

    except Exception as exc:
        _safe_screenshot("search_error")
        msg = f"Error searching postings: {exc}"
        log.error(msg)
        return msg


def _prepare_application(posting: dict, resume_path: str) -> str:
    """Assemble tailored application materials for a posting via OpenAI.

    Uses the posting text and the user's resume to generate a cover letter
    and highlight relevant resume points.  Preparation only — never submits.

    Args:
        posting: A posting dict (from ``find_postings``).
        resume_path: Path to the user's resume file.

    Returns:
        JSON string of prepared materials, or an error message.
    """
    # Load the resume.
    resume_file = Path(resume_path)
    if not resume_file.exists():
        return f"Error: Resume file not found at {resume_path}"

    try:
        resume_text = resume_file.read_text(encoding="utf-8")
    except Exception:
        # Try reading as binary (e.g. PDF) — extract what we can.
        try:
            resume_text = resume_file.read_bytes().decode("utf-8", errors="ignore")
        except Exception as exc:
            return f"Error reading resume file: {exc}"

    # If we have a posting URL but no description, try to scrape it.
    posting_text = posting.get("description", "")
    if not posting_text and posting.get("url"):
        try:
            login_err = _ensure_logged_in()
            if not login_err:
                page = _get_page()
                page.goto(posting["url"], timeout=15_000, wait_until="domcontentloaded")
                page.wait_for_load_state("networkidle", timeout=15_000)

                desc_el = page.locator(SELECTORS["job_description"])
                if desc_el.count() > 0:
                    posting_text = desc_el.first.text_content() or ""
                else:
                    posting_text = page.locator("body").text_content() or ""
                    # Truncate to avoid sending massive pages to the LLM.
                    posting_text = posting_text[:5000]
        except Exception as exc:
            log.warning("Could not scrape posting description: %s", exc)
            posting_text = json.dumps(posting, indent=2)

    if not posting_text:
        posting_text = json.dumps(posting, indent=2)

    # Build the prompt.
    title = posting.get("title", "the position")
    company = posting.get("company", "the company")

    prompt = (
        f"I'm applying for the position of {title} at {company}.\n\n"
        f"--- JOB POSTING ---\n{posting_text}\n\n"
        f"--- MY RESUME ---\n{resume_text}\n\n"
        "Please produce:\n"
        "1. A tailored cover letter (professional, concise, ~300 words) "
        "that highlights my most relevant experience for this specific role.\n"
        "2. A bullet-point list of the most relevant resume points I should "
        "emphasize for this application.\n"
        "3. Any suggestions for improving my application.\n\n"
        "Format your response as JSON with keys: 'cover_letter', "
        "'relevant_points' (list of strings), 'suggestions' (list of strings)."
    )

    try:
        client = _get_openai_client()
        response = client.chat.completions.create(
            model="gpt-4o",
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You are a career advisor helping write job application "
                        "materials.  Be professional, specific, and concise.  "
                        "Always respond with valid JSON."
                    ),
                },
                {"role": "user", "content": prompt},
            ],
            temperature=0.4,
        )

        raw = response.choices[0].message.content or "{}"

        # Strip markdown fences if present.
        raw = raw.strip()
        if raw.startswith("```"):
            raw = raw.split("\n", 1)[-1]
        if raw.endswith("```"):
            raw = raw.rsplit("```", 1)[0]
        raw = raw.strip()

        materials = json.loads(raw)
        materials["posting_summary"] = {
            "title": title,
            "company": company,
            "url": posting.get("url", ""),
        }

        log.info(
            "Prepared application materials for %s at %s.", title, company
        )
        return json.dumps(materials, indent=2)

    except json.JSONDecodeError:
        # If the LLM didn't return valid JSON, return the raw text.
        log.warning("LLM returned non-JSON response for prepare_application.")
        return json.dumps({
            "cover_letter": raw,
            "relevant_points": [],
            "suggestions": [],
            "posting_summary": {
                "title": title,
                "company": company,
            },
            "note": "LLM response was not valid JSON — raw text in cover_letter.",
        }, indent=2)

    except Exception as exc:
        msg = f"Error preparing application materials: {exc}"
        log.error(msg)
        return msg


def _submit_application(
    posting: dict,
    materials: dict,
    confirm: bool = False,
) -> str:
    """Submit a job application on Handshake.

    HARD-GATED:
    - confirm=False → returns a preview of what would be submitted.
    - confirm=True → sends notification with full preview, waits for
      human acknowledgement, then submits.  Aborts on timeout.

    Args:
        posting: A posting dict (from ``find_postings``).
        materials: A materials dict (from ``prepare_application``).
        confirm: Whether to proceed with submission.

    Returns:
        Submission preview, confirmation, or cancellation notice.
    """
    title = posting.get("title", "Unknown Position")
    company = posting.get("company", "Unknown Company")
    url = posting.get("url", "")
    cover_letter = materials.get("cover_letter", "")
    resume_path = materials.get("resume_path", "")

    # Build a preview.
    preview_parts = [
        f"Position: {title}",
        f"Company: {company}",
        f"URL: {url}",
        f"Resume: {resume_path or '(none)'}",
        "",
        "Cover Letter:",
        cover_letter[:500] + ("..." if len(cover_letter) > 500 else ""),
    ]

    if materials.get("relevant_points"):
        preview_parts.append("\nKey Points:")
        for point in materials["relevant_points"][:5]:
            preview_parts.append(f"  • {point}")

    preview = "\n".join(preview_parts)

    if not confirm:
        log.info("Application preview generated (confirm=False).")
        return (
            "APPLICATION PREVIEW (not submitted):\n\n"
            f"{preview}\n\n"
            "To submit, re-run submit_application with confirm=True.  "
            "You will still be asked for final confirmation via notification."
        )

    # --- HARD GATE: confirm=True path ---
    login_err = _ensure_logged_in()
    if login_err:
        return login_err

    log.info("Submit confirm=True — sending notification for human ack.")

    delivered = notify(
        f"Job application: {title} at {company}",
        f"About to submit the following application:\n\n{preview}\n\n"
        "Reply to confirm, or the submission will be cancelled.",
    )
    if not delivered:
        log.error("Submission notification reached no channels.")
        return (
            "ABORTED: Could not deliver the confirmation notification on any "
            "channel (Discord/phone).  Application was NOT submitted."
        )

    # The notification was delivered, but human acknowledgement is not yet
    # wired up and there is no code path that fills or submits the form, so
    # we STOP here.  The user must complete the application manually.  Log
    # the attempt so it is visible in the applications log.
    channel_str = " and ".join(delivered)
    _log_application({
        "timestamp": datetime.now().isoformat(),
        "title": title,
        "company": company,
        "url": url,
        "status": "pending_confirmation",
        "materials_preview": cover_letter[:200],
    })

    return (
        "NOTIFICATION SENT — application NOT yet submitted.\n\n"
        f"{preview}\n\n"
        f"A confirmation notification was delivered via {channel_str}.  "
        "The application will NOT be submitted automatically — automatic "
        "submission after confirmation is not yet implemented, so you must "
        "complete the application manually."
    )


# ---------------------------------------------------------------------------
# Worker class
# ---------------------------------------------------------------------------

# Permission scope per action (klaus/core/policy.py reads them).
_SCOPES: dict[str, tuple[str, ...]] = {
    "find_postings": ("read", "external"),
    "prepare_application": ("write",),
    "submit_application": ("write", "external"),
}


class JobsWorker(Worker):
    """Automated job-application workflow worker for Handshake.

    Reuses the web worker's persistent browser context.  Requires a
    one-time manual login via the school's SSO in the browser profile.

    All Handshake selectors are marked with ``# VERIFY:`` comments.
    """

    parallel_safe = False  # sync Playwright: one thread only

    @property
    def name(self) -> str:
        """Return the worker name."""
        return "jobs"

    def health(self) -> dict[str, str]:
        return {
            "status": "degraded",
            "detail": (
                "Handshake selectors are unverified. submit_application notifies "
                "and stops; it does not submit the form. Needs a browser login."
            ),
        }

    def describe(self) -> dict[str, str]:
        """Return available actions and their descriptions."""
        return {
            "find_postings": (
                "Search Handshake for matching job postings.  "
                "Parameters: query (str), filters (dict with optional keys: "
                "location, job_type).  "
                "Returns: JSON list of posting dicts."
            ),
            "prepare_application": (
                "Assemble tailored cover letter and resume highlights "
                "via OpenAI for a specific posting.  Preparation only — "
                "never submits.  "
                "Parameters: posting (dict from find_postings), "
                "resume_path (str — path to resume file).  "
                "Returns: JSON materials dict."
            ),
            "submit_application": (
                "Preview a Handshake application. confirm=false (default) "
                "returns a preview only. confirm=true notifies the owner and "
                "STOPS — the form is not filled and nothing is submitted. "
                "Parameters: posting (dict), materials (dict), confirm (bool)."
            ),
        }

    def schemas(self) -> dict[str, dict[str, Any]]:
        """JSON Schema per action; the agent validates arguments before run()."""
        return with_scopes({
            "find_postings": args(
                query=STR,
                filters=args(location=STR, job_type=STR),
            ),
            "prepare_application": args(
                ("posting",), posting={"type": "object"}, resume_path=STR
            ),
            "submit_application": args(
                ("posting",),
                posting={"type": "object"},
                materials={"type": "object"},
                confirm=BOOL,
            ),
        }, _SCOPES)

    def run(self, action: str, **kwargs: object) -> str:
        """Execute the named action.

        Args:
            action: One of 'find_postings', 'prepare_application',
                    'submit_application'.
            **kwargs: Action-specific arguments.

        Returns:
            Result string.

        Raises:
            ValueError: If *action* is unknown.
        """
        self._assert_action(action)

        if action == "find_postings":
            query = str(kwargs.get("query", ""))
            filters = kwargs.get("filters", {})
            if not isinstance(filters, dict):
                filters = {}
            if not query:
                return "Error: 'find_postings' requires a 'query' parameter."
            return _find_postings(query, filters)

        if action == "prepare_application":
            posting = kwargs.get("posting", {})
            if not isinstance(posting, dict):
                return "Error: 'prepare_application' requires a 'posting' dict."
            resume_path = str(kwargs.get("resume_path", ""))
            if not resume_path:
                return "Error: 'prepare_application' requires a 'resume_path'."
            return _prepare_application(posting, resume_path)

        if action == "submit_application":
            posting = kwargs.get("posting", {})
            if not isinstance(posting, dict):
                return "Error: 'submit_application' requires a 'posting' dict."
            materials = kwargs.get("materials", {})
            if not isinstance(materials, dict):
                return "Error: 'submit_application' requires a 'materials' dict."
            confirm = coerce_bool(kwargs.get("confirm", False))
            return _submit_application(posting, materials, confirm)

        return f"Unhandled action: {action!r}"


# ---------------------------------------------------------------------------
# Module-level singleton for auto-registration.
# ---------------------------------------------------------------------------
worker = JobsWorker()
