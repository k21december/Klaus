"""
Uber Eats food ordering worker for Klaus.

STATUS: planned — not yet implemented

Intended to automate food ordering through the Uber Eats web application
using Playwright browser automation.  Uber Eats has no public API, so this
worker must automate the web UI directly.

Actions (planned):
    search_restaurants — Search for nearby restaurants.
    get_menu           — Retrieve a restaurant's menu.
    add_to_cart        — Add an item to the cart.
    checkout           — Place the order (requires explicit confirmation).
"""

from __future__ import annotations

from klaus.workers.base import Worker


# TODO(roadmap): Implementation blueprint for the Uber Eats worker.
#
# Architecture:
#   Playwright automation against https://www.ubereats.com.
#   Uses a persistent browser context (data/browser_profile) with a saved
#   Uber Eats login session.
#
# Prerequisites:
#   - User must manually log into Uber Eats once via login_outlook.py-style
#     interactive login script (create a similar login_ubereats.py).
#   - Session cookies persist in data/browser_profile.
#
# search_restaurants(query, location):
#   1. Navigate to ubereats.com.
#   2. Set delivery address if `location` is provided (fill the address bar).
#   3. Enter `query` in the search box, submit.
#   4. Wait for results, parse restaurant cards:
#      - Extract: name, rating, delivery_time, delivery_fee, cuisine tags.
#      - Build a restaurant_id from the URL slug or data attribute.
#   5. Return list of dicts.
#
# get_menu(restaurant_id):
#   1. Navigate to the restaurant's page (ubereats.com/store/<restaurant_id>).
#   2. Wait for menu to load.
#   3. Parse menu sections and items:
#      - Extract: item_name, price, description, item_id (from URL/data attr).
#   4. Return list of dicts.
#
# add_to_cart(item_id, qty):
#   1. Navigate to the item's detail (or click it from the menu page).
#   2. Set quantity to `qty`.
#   3. Click "Add to Order".
#   4. Return confirmation (item name, qty, subtotal).
#
# checkout(confirm):
#   1. Navigate to cart / checkout page.
#   2. Verify order contents, total, delivery address.
#   3. **CRITICAL SAFETY GATE**:
#      a. If confirm is False (default), DO NOT place the order.
#         Return order summary and instruct caller to re-invoke with
#         confirm=True after human review.
#      b. If confirm is True, STILL send a confirmation request via
#         notifier.notify() with full order details (items, total, address).
#      c. Wait for explicit human acknowledgement before clicking
#         "Place Order".
#      d. If no acknowledgement within timeout (e.g. 5 min), abort.
#   4. Return order confirmation or cancellation notice.
#
# Brittleness warning:
#   Uber Eats frequently updates their web UI.  Selectors will break.
#   Maintain a selector map at the top of the module that can be updated
#   without touching business logic.  Consider screenshot-based debugging
#   when selectors fail.
#
# Safety:
#   - NEVER auto-place an order without confirm=True AND notifier confirmation.
#   - Log every action for auditability.
#   - Never store or log payment information.


class UberEatsWorker(Worker):
    """Uber Eats food ordering worker.

    .. warning::
        This worker is planned but not yet implemented.  All actions raise
        ``NotImplementedError``.  See the module-level TODO for the full
        implementation blueprint.
    """

    @property
    def name(self) -> str:
        """Return the worker name."""
        return "ubereats"

    def describe(self) -> dict[str, str]:
        """Return available actions and their descriptions."""
        return {
            "search_restaurants": (
                "[PLANNED] Search for restaurants on Uber Eats.  "
                "Parameters: query (str), location (str).  "
                "Returns: list of {name, rating, delivery_time, ...} dicts."
            ),
            "get_menu": (
                "[PLANNED] Get a restaurant's menu.  "
                "Parameters: restaurant_id (str).  "
                "Returns: list of {item_name, price, description, item_id} dicts."
            ),
            "add_to_cart": (
                "[PLANNED] Add an item to the Uber Eats cart.  "
                "Parameters: item_id (str), qty (int).  "
                "Returns: confirmation string."
            ),
            "checkout": (
                "[PLANNED] Place the Uber Eats order.  Requires confirm=True "
                "AND an interactive notifier confirmation before payment.  "
                "Parameters: confirm (bool, default False).  "
                "Returns: order confirmation or summary for review."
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
            f"ubereats.{action} is planned but not yet implemented — "
            f"see ROADMAP.md and the TODO blueprint in klaus/workers/ubereats.py."
        )


def search_restaurants(query: str, location: str) -> list[dict]:
    """Search for restaurants on Uber Eats.

    Args:
        query: Search terms (cuisine, restaurant name, etc.).
        location: Delivery address or area.

    Returns:
        List of restaurant dicts.

    Raises:
        NotImplementedError: Not yet implemented.
    """
    raise NotImplementedError("planned — see ROADMAP.md")


def get_menu(restaurant_id: str) -> list[dict]:
    """Retrieve a restaurant's menu.

    Args:
        restaurant_id: Identifier for the restaurant (URL slug).

    Returns:
        List of menu item dicts.

    Raises:
        NotImplementedError: Not yet implemented.
    """
    raise NotImplementedError("planned — see ROADMAP.md")


def add_to_cart(item_id: str, qty: int) -> None:
    """Add an item to the Uber Eats cart.

    Args:
        item_id: Identifier for the menu item.
        qty: Quantity to add.

    Raises:
        NotImplementedError: Not yet implemented.
    """
    raise NotImplementedError("planned — see ROADMAP.md")


def checkout(confirm: bool = False) -> str:
    """Place the Uber Eats order with human confirmation.

    Args:
        confirm: Must be True to proceed with ordering.  Even then,
                 a notifier confirmation is required before payment.

    Returns:
        Order confirmation or review summary.

    Raises:
        NotImplementedError: Not yet implemented.
    """
    raise NotImplementedError("planned — see ROADMAP.md")


# ---------------------------------------------------------------------------
# Module-level singleton for auto-registration.
# ---------------------------------------------------------------------------
worker = UberEatsWorker()
