"""
Web browsing worker for Klaus — shared browser-automation foundation.

STATUS: functional — pending live-selector verification

Provides a persistent Playwright browser context that other browser-based
workers (ubereats, jobs) reuse, plus general-purpose browsing actions.
Uses the synchronous Playwright API so it doesn't conflict with the
Discord asyncio loop.

Actions:
    open       — Navigate to a URL and return page title + status.
    get_text   — Extract text content of an element by CSS selector.
    get_html   — Return the full HTML of the current page.
    click      — Click an element identified by CSS selector.
    fill       — Fill a form field identified by CSS selector.
    screenshot — Take a screenshot and save to disk.
    close      — Close the browser context.
"""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path
from typing import Any

from playwright.sync_api import BrowserContext, Page, Playwright, sync_playwright

from klaus.core.config import config
from klaus.core.schema import NO_ARGS, STR, args, with_scopes
from klaus.workers.base import Worker

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
_PROFILE_DIR = _PROJECT_ROOT / "data" / "browser_profile"
_SCREENSHOT_DIR = _PROJECT_ROOT / "data"

# ---------------------------------------------------------------------------
# Selector map — site-specific selectors used by this worker and extended
# by other workers (ubereats, jobs).  Keyed by site name → selector name.
# When selectors break, update this dict rather than hunting through code.
# ---------------------------------------------------------------------------
SELECTORS: dict[str, dict[str, str]] = {
    # General-purpose selectors — not site-specific.
    "general": {
        "body": "body",
    },
}

# ---------------------------------------------------------------------------
# Browser context management — lazy singleton.
#
# We keep a single persistent context alive across calls.  Other workers
# import ``_get_page()`` (or use the WebWorker actions) to reuse it.
# ---------------------------------------------------------------------------
_playwright_instance: Playwright | None = None
_browser_context: BrowserContext | None = None


def _get_headless() -> bool:
    """Return whether to run headless, from config or default (False)."""
    val = config.get("WEB_HEADLESS", "false")
    return val.lower() in ("true", "1", "yes")


def _get_context() -> BrowserContext:
    """Return (and lazily create) the persistent browser context.

    The context uses ``data/browser_profile`` so manual logins persist.
    """
    global _playwright_instance, _browser_context

    if _browser_context is not None:
        try:
            # Quick health check — accessing pages on a closed context throws.
            _ = _browser_context.pages
            return _browser_context
        except Exception:
            log.warning("Browser context was stale, re-creating.")
            _browser_context = None
            _playwright_instance = None

    log.info("Launching persistent browser context (headless=%s).", _get_headless())
    _playwright_instance = sync_playwright().start()
    _browser_context = _playwright_instance.chromium.launch_persistent_context(
        user_data_dir=str(_PROFILE_DIR),
        headless=_get_headless(),
        viewport={"width": 1400, "height": 900},
        args=["--disable-blink-features=AutomationControlled"],
    )
    return _browser_context


def _get_page() -> Page:
    """Return the first page in the context, or create one."""
    ctx = _get_context()
    if ctx.pages:
        return ctx.pages[0]
    return ctx.new_page()


def _probe_browser() -> dict[str, str]:
    """Check for a Chromium binary without opening a page."""
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright:
            executable = Path(playwright.chromium.executable_path)
        if executable.exists():
            return {
                "status": "ok",
                "detail": "Playwright Chromium is installed. The first browse launches it.",
            }
    except Exception as exc:
        return {
            "status": "unavailable",
            "detail": f"Playwright is not usable ({exc.__class__.__name__}).",
        }
    return {
        "status": "degraded",
        "detail": "Playwright is installed but Chromium is not. Run `playwright install chromium`.",
    }


def _close_context() -> None:
    """Shut down the browser context and Playwright instance."""
    global _browser_context, _playwright_instance

    if _browser_context is not None:
        try:
            _browser_context.close()
        except Exception:
            log.exception("Error closing browser context.")
        _browser_context = None

    if _playwright_instance is not None:
        try:
            _playwright_instance.stop()
        except Exception:
            log.exception("Error stopping Playwright.")
        _playwright_instance = None

    log.info("Browser context closed.")


# ---------------------------------------------------------------------------
# Action implementations
# ---------------------------------------------------------------------------

def _open(url: str) -> str:
    """Navigate to *url* and return page title + status."""
    try:
        page = _get_page()
        resp = page.goto(url, timeout=15_000, wait_until="domcontentloaded")
        page.wait_for_load_state("networkidle", timeout=10_000)
        status = resp.status if resp else "unknown"
        title = page.title() or "(no title)"
        log.info("Opened %s — status=%s title=%r", url, status, title)
        return f"Opened {url} — HTTP {status}, title: {title}"
    except Exception as exc:
        msg = f"Failed to open {url}: {exc}"
        log.error(msg)
        return msg


def _get_text(selector: str) -> str:
    """Extract the text content of the element matching *selector*."""
    try:
        page = _get_page()
        el = page.wait_for_selector(selector, timeout=10_000)
        if el is None:
            return f"No element found for selector: {selector}"
        text = el.text_content() or ""
        log.info("get_text(%r) → %d chars", selector, len(text))
        return text
    except Exception as exc:
        msg = f"Failed to get text for {selector!r}: {exc}"
        log.error(msg)
        return msg


def _get_html() -> str:
    """Return the full HTML of the current page."""
    try:
        page = _get_page()
        html = page.content()
        log.info("get_html → %d chars", len(html))
        return html
    except Exception as exc:
        msg = f"Failed to get page HTML: {exc}"
        log.error(msg)
        return msg


def _click(selector: str) -> str:
    """Click the element matching *selector*."""
    try:
        page = _get_page()
        page.wait_for_selector(selector, timeout=10_000)
        page.click(selector, timeout=10_000)
        page.wait_for_load_state("domcontentloaded", timeout=10_000)
        log.info("Clicked %r", selector)
        return f"Clicked element: {selector}"
    except Exception as exc:
        msg = f"Failed to click {selector!r}: {exc}"
        log.error(msg)
        return msg


def _fill(selector: str, value: str) -> str:
    """Fill the form field matching *selector* with *value*."""
    try:
        page = _get_page()
        page.wait_for_selector(selector, timeout=10_000)
        page.fill(selector, value, timeout=10_000)
        # Log the field but never the value (could be sensitive).
        log.info("Filled %r (value length: %d)", selector, len(value))
        return f"Filled element: {selector}"
    except Exception as exc:
        msg = f"Failed to fill {selector!r}: {exc}"
        log.error(msg)
        return msg


def _screenshot(path: str | None = None) -> str:
    """Take a screenshot and save it.

    Args:
        path: Optional file path.  Defaults to a timestamped PNG in ``data/``.

    Returns:
        The absolute path to the saved screenshot.
    """
    try:
        page = _get_page()
        if path is None:
            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            path = str(_SCREENSHOT_DIR / f"screenshot_{ts}.png")
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=path, full_page=True)
        log.info("Screenshot saved to %s", path)
        return f"Screenshot saved: {path}"
    except Exception as exc:
        msg = f"Failed to take screenshot: {exc}"
        log.error(msg)
        return msg


# ---------------------------------------------------------------------------
# Worker class
# ---------------------------------------------------------------------------

# Permission scope per action (klaus/core/policy.py reads them).
_SCOPES: dict[str, tuple[str, ...]] = {
    "open": ("read", "external"),
    "get_text": ("read", "external"),
    "get_html": ("read", "external"),
    "click": ("write", "external"),
    "fill": ("write", "external"),
    "screenshot": ("write",),
    "close": ("read",),
}


class WebWorker(Worker):
    """Shared browser-automation worker.

    Provides a persistent Playwright browser context and general-purpose
    browsing actions.  Other browser-based workers (ubereats, jobs) import
    and reuse this worker's context rather than launching their own.
    """

    parallel_safe = False  # sync Playwright: one thread only

    @property
    def name(self) -> str:
        """Return the worker name."""
        return "web"

    def health(self) -> dict[str, str]:
        """Report whether Playwright can see a Chromium binary. Does not launch it."""
        cached = getattr(self, "_health_cache", None)
        if isinstance(cached, dict):
            return cached
        report = _probe_browser()
        self._health_cache = report
        return report

    def describe(self) -> dict[str, str]:
        """Return available actions and their descriptions."""
        return {
            "open": (
                "Navigate to a URL and return the page title and HTTP status.  "
                "Parameters: url (str)."
            ),
            "get_text": (
                "Extract the text content of a page element by CSS selector.  "
                "Parameters: selector (str)."
            ),
            "get_html": (
                "Return the full HTML source of the current page.  "
                "No parameters."
            ),
            "click": (
                "Click a page element identified by CSS selector.  "
                "Parameters: selector (str)."
            ),
            "fill": (
                "Fill a form field identified by CSS selector.  "
                "Parameters: selector (str), value (str)."
            ),
            "screenshot": (
                "Take a screenshot of the current page and save to disk.  "
                "Parameters: path (str, optional — defaults to timestamped "
                "file in data/)."
            ),
            "close": (
                "Close the browser context.  No parameters."
            ),
        }

    def schemas(self) -> dict[str, dict[str, Any]]:
        """JSON Schema per action; the agent validates arguments before run()."""
        return with_scopes({
            "open": args(("url",), url=STR),
            "get_text": args(("selector",), selector=STR),
            "get_html": NO_ARGS,
            "click": args(("selector",), selector=STR),
            "fill": args(("selector", "value"), selector=STR, value=STR),
            "screenshot": args(path=STR),
            "close": NO_ARGS,
        }, _SCOPES)

    def run(self, action: str, **kwargs: object) -> str:
        """Execute the named action.

        Args:
            action: One of 'open', 'get_text', 'get_html', 'click',
                    'fill', 'screenshot', 'close'.
            **kwargs: Action-specific arguments.

        Returns:
            Result string.

        Raises:
            ValueError: If *action* is unknown.
        """
        self._assert_action(action)

        if action == "open":
            url = str(kwargs.get("url", ""))
            if not url:
                return "Error: 'open' requires a 'url' parameter."
            return _open(url)

        if action == "get_text":
            selector = str(kwargs.get("selector", ""))
            if not selector:
                return "Error: 'get_text' requires a 'selector' parameter."
            return _get_text(selector)

        if action == "get_html":
            return _get_html()

        if action == "click":
            selector = str(kwargs.get("selector", ""))
            if not selector:
                return "Error: 'click' requires a 'selector' parameter."
            return _click(selector)

        if action == "fill":
            selector = str(kwargs.get("selector", ""))
            value = str(kwargs.get("value", ""))
            if not selector:
                return "Error: 'fill' requires a 'selector' parameter."
            return _fill(selector, value)

        if action == "screenshot":
            path = kwargs.get("path")
            if path is not None:
                path = str(path)
            return _screenshot(path)

        if action == "close":
            _close_context()
            return "Browser context closed."

        return f"Unhandled action: {action!r}"


# ---------------------------------------------------------------------------
# Module-level singleton for auto-registration.
# ---------------------------------------------------------------------------
worker = WebWorker()
