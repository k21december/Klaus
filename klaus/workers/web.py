"""
Web browsing / ordering worker for Klaus.

STATUS: planned — not yet implemented

Intended to provide general-purpose web browsing, form filling, and
ordering capabilities through the Playwright browser automation framework.

Actions (planned):
    search          — Search the web and return results.
    open_page       — Navigate to a URL and return page content.
    fill_and_submit — Fill a web form and submit it.
    place_order     — Place an order on a website (requires confirmation).
"""

from __future__ import annotations

from klaus.workers.base import Worker


# TODO(roadmap): Implementation blueprint for the web worker.
#
# Architecture:
#   Build on the existing Playwright setup already used by outlook_worker.
#   Reuse a persistent browser context (data/browser_profile) so logins
#   carry across sessions.
#
# search(query):
#   1. Navigate to a search engine (e.g. DuckDuckGo or Google).
#   2. Fill the search box, submit, wait for results.
#   3. Parse the results page — extract title, URL, snippet for each result.
#   4. Return a list of dicts: [{title, url, snippet}, ...].
#   5. Consider using a headless context for speed since no login is needed.
#
# open_page(url):
#   1. Navigate to the URL in the persistent context.
#   2. Wait for load, then extract readable text (page.inner_text("body")).
#   3. Optionally run a readability extraction (strip nav/footer noise).
#   4. Return the extracted text (truncated to a reasonable length).
#
# fill_and_submit(url, fields):
#   1. Navigate to the URL.
#   2. For each key/value in `fields`, locate the input element:
#      - Try by name, id, aria-label, placeholder, or visible label text.
#      - Use Playwright's locator strategies with fallback chains.
#   3. Fill each field, then locate and click the submit button.
#   4. Wait for navigation/response and return the resulting page content.
#   5. Log every field filled (but never log passwords/sensitive values).
#
# place_order(url, item_selector, checkout):
#   1. Navigate to the order page.
#   2. Use item_selector (CSS selector or text) to locate and click the item.
#   3. Add to cart, proceed to checkout.
#   4. Fill checkout fields from the `checkout` dict.
#   5. **CRITICAL**: NEVER auto-submit payment.  Instead:
#      a. Pause before the final "Place Order" / "Pay" button.
#      b. Send a confirmation request via notifier.notify() with order details.
#      c. Wait for explicit human confirmation before clicking submit.
#      d. If no confirmation within a timeout, abort and notify the user.
#   6. Return order confirmation text or cancellation notice.
#
# Safety:
#   - All checkout/payment actions require a human-in-the-loop confirmation.
#   - Log every navigation and form interaction for auditability.
#   - Never store or log credit card numbers or passwords.


class WebWorker(Worker):
    """General web browsing and ordering worker.

    .. warning::
        This worker is planned but not yet implemented.  All actions raise
        ``NotImplementedError``.  See the module-level TODO for the full
        implementation blueprint.
    """

    @property
    def name(self) -> str:
        """Return the worker name."""
        return "web"

    def describe(self) -> dict[str, str]:
        """Return available actions and their descriptions."""
        return {
            "search": (
                "[PLANNED] Search the web for a query and return results.  "
                "Parameters: query (str).  "
                "Returns: list of {title, url, snippet} dicts."
            ),
            "open_page": (
                "[PLANNED] Navigate to a URL and return readable page content.  "
                "Parameters: url (str).  "
                "Returns: extracted text string."
            ),
            "fill_and_submit": (
                "[PLANNED] Fill a web form and submit it.  "
                "Parameters: url (str), fields (dict mapping field names to values).  "
                "Returns: resulting page content."
            ),
            "place_order": (
                "[PLANNED] Place an order on a website.  Requires explicit "
                "human confirmation before any payment is submitted.  "
                "Parameters: url (str), item_selector (str), checkout (dict).  "
                "Returns: order confirmation or cancellation notice."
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
            f"web.{action} is planned but not yet implemented — "
            f"see ROADMAP.md and the TODO blueprint in klaus/workers/web.py."
        )


def search(query: str) -> list[dict]:
    """Search the web and return results.

    Args:
        query: Search query string.

    Returns:
        List of result dicts with keys: title, url, snippet.

    Raises:
        NotImplementedError: Not yet implemented.
    """
    raise NotImplementedError("planned — see ROADMAP.md")


def open_page(url: str) -> str:
    """Navigate to a URL and return readable page content.

    Args:
        url: The URL to open.

    Returns:
        Extracted text content of the page.

    Raises:
        NotImplementedError: Not yet implemented.
    """
    raise NotImplementedError("planned — see ROADMAP.md")


def fill_and_submit(url: str, fields: dict) -> str:
    """Fill a web form and submit it.

    Args:
        url: URL of the form page.
        fields: Mapping of field names/selectors to values.

    Returns:
        Resulting page content after submission.

    Raises:
        NotImplementedError: Not yet implemented.
    """
    raise NotImplementedError("planned — see ROADMAP.md")


def place_order(url: str, item_selector: str, checkout: dict) -> str:
    """Place an order on a website with human confirmation.

    Args:
        url: URL of the order page.
        item_selector: CSS selector or text to identify the item.
        checkout: Dict of checkout form fields (address, payment, etc.).

    Returns:
        Order confirmation or cancellation notice.

    Raises:
        NotImplementedError: Not yet implemented.
    """
    raise NotImplementedError("planned — see ROADMAP.md")


# ---------------------------------------------------------------------------
# Module-level singleton for auto-registration.
# ---------------------------------------------------------------------------
worker = WebWorker()
