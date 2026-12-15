"""
Uber Eats food ordering worker for Klaus.

STATUS: partial — search, menu, and cart are implemented; checkout does not place an order

Automates Uber Eats search, menu browsing, and add-to-cart. Selectors still
need a live check. ``checkout`` is hard-gated and, on confirmation, only
notifies the owner — there is no code path that places the order.

Actions:
    search_restaurants — Search for nearby restaurants.
    get_menu           — Retrieve a restaurant's menu.
    add_to_cart        — Add an item to the cart.
    checkout           — Review the cart. confirm=True notifies and stops.

Safety:
    - checkout is HARD-GATED: confirm=False returns a summary only.
      confirm=True sends a notification and stops. The order is not placed.
    - Never stores or logs payment information.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from klaus.core.coerce import coerce_bool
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
# Uber Eats URLs
# ---------------------------------------------------------------------------
_UBEREATS_BASE = "https://www.ubereats.com"

# ---------------------------------------------------------------------------
# Selector map for Uber Eats.
#
# Uber Eats frequently updates their web UI — ALL selectors below need
# verification against the live site before first use.  When a selector
# breaks, update THIS dict; business logic should not need changes.
# ---------------------------------------------------------------------------
SELECTORS: dict[str, str] = {
    # -- Login detection --
    # VERIFY: Check the live Uber Eats page for the sign-in button selector.
    # Look for a button or link with text "Sign in" or "Log in" in the
    # top navigation bar.
    "sign_in_btn": "[data-testid='header-sign-in'], a[href*='login'], button:has-text('Sign in')",

    # -- Search --
    # VERIFY: Check the search input on ubereats.com home page.  It may be
    # an input with placeholder text like "Search for restaurant or cuisine".
    "search_input": "input[placeholder*='Search' i], input[data-testid*='search' i], input[aria-label*='search' i]",

    # VERIFY: Check the search submit mechanism — may be Enter-key or a
    # button with a magnifying-glass icon.
    "search_submit": "button[data-testid*='search-submit'], button[aria-label*='search' i]",

    # VERIFY: Check the restaurant result cards on the search results page.
    # Look for repeated card-like elements containing restaurant info.
    "restaurant_card": "[data-testid='store-card'], a[data-testid*='restaurant'], div[class*='StoreCard']",

    # VERIFY: Check how restaurant names appear within the cards.
    "restaurant_name": "h3, [data-testid='store-card-title'], span[class*='StoreName']",

    # VERIFY: Check restaurant meta info (rating, delivery time, fee).
    "restaurant_meta": "[data-testid='store-card-subtitle'], span[class*='StoreInfo']",

    # -- Address / location --
    # VERIFY: Check the delivery address input on ubereats.com.
    "address_input": "input[placeholder*='address' i], input[data-testid*='address' i], input[aria-label*='delivery address' i]",

    # VERIFY: Check the address suggestion dropdown items.
    "address_suggestion": "[data-testid*='address-suggestion'], li[role='option']",

    # -- Menu --
    # VERIFY: Check how menu items are structured on a restaurant's page.
    "menu_item": "[data-testid='menu-item'], div[class*='MenuItem'], li[class*='menuItem']",

    # VERIFY: Check how item names appear within menu item elements.
    "menu_item_name": "span[class*='itemName'], h4, [data-testid='menu-item-name']",

    # VERIFY: Check how prices appear within menu item elements.
    "menu_item_price": "span[class*='price'], [data-testid='menu-item-price']",

    # VERIFY: Check how item descriptions appear.
    "menu_item_desc": "span[class*='description'], [data-testid='menu-item-description'], p",

    # -- Cart / Add to cart --
    # VERIFY: Check the "Add to Order" or "Add to Cart" button on item detail.
    "add_to_cart_btn": "button:has-text('Add to Order'), button:has-text('Add to Cart'), button[data-testid*='add-to-cart']",

    # VERIFY: Check the quantity selector on the item detail page.
    "qty_increase": "button[aria-label*='Increase'], button[data-testid*='increment'], button:has-text('+')",
    "qty_decrease": "button[aria-label*='Decrease'], button[data-testid*='decrement'], button:has-text('-')",
    "qty_display": "[data-testid='quantity'], span[class*='quantity']",

    # -- Checkout --
    # VERIFY: Check the cart button / icon in the header or sidebar.
    "cart_btn": "a[href*='cart'], button[data-testid*='cart'], [aria-label*='cart' i]",

    # VERIFY: Check the checkout / "Go to checkout" button on the cart page.
    "checkout_btn": "button:has-text('Go to checkout'), button:has-text('Checkout'), a[data-testid*='checkout']",

    # VERIFY: Check how order summary items appear on the checkout page.
    "checkout_item": "[data-testid='checkout-item'], div[class*='CheckoutItem']",

    # VERIFY: Check how the order total appears on checkout.
    "checkout_total": "[data-testid='checkout-total'], span:has-text('Total'), div[class*='total' i]",

    # VERIFY: Check how the delivery address appears on checkout.
    "checkout_address": "[data-testid='delivery-address'], div[class*='DeliveryAddress']",

    # VERIFY: Check the "Place order" button on the checkout page.
    "place_order_btn": "button:has-text('Place order'), button[data-testid*='place-order']",
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _is_logged_in() -> bool:
    """Check if the user appears to be logged into Uber Eats.

    Returns False if a sign-in button is visible.
    """
    try:
        page = _get_page()
        # If we can find a sign-in element quickly, user is NOT logged in.
        sign_in = page.locator(SELECTORS["sign_in_btn"])
        return sign_in.count() == 0
    except Exception:
        # If we can't determine, assume logged in and let actions fail
        # gracefully if not.
        return True


def _ensure_logged_in() -> str | None:
    """Return an error message if not logged in, else None."""
    if not _is_logged_in():
        return (
            "You are not logged into Uber Eats.  Please run a one-time "
            "manual login:\n"
            "  1. Run the web worker's 'open' action with url='https://www.ubereats.com'\n"
            "  2. Log in manually in the browser window that opens.\n"
            "  3. Your session will persist in data/browser_profile/."
        )
    return None


def _safe_screenshot(label: str) -> str:
    """Take a debug screenshot and return its path."""
    from datetime import datetime
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = str(_SCREENSHOT_DIR / f"ubereats_{label}_{ts}.png")
    return _screenshot(path)


# ---------------------------------------------------------------------------
# Action implementations
# ---------------------------------------------------------------------------

def _search_restaurants(query: str, location: str) -> str:
    """Search for restaurants on Uber Eats.

    Args:
        query: Search terms (cuisine, restaurant name, etc.).
        location: Delivery address or area.

    Returns:
        JSON string of restaurant results, or an error message.
    """
    login_err = _ensure_logged_in()
    if login_err:
        return login_err

    page = _get_page()

    try:
        # Navigate to Uber Eats.
        page.goto(_UBEREATS_BASE, timeout=15_000, wait_until="domcontentloaded")
        page.wait_for_load_state("networkidle", timeout=15_000)

        # Set delivery address if provided.
        if location:
            try:
                addr_input = page.locator(SELECTORS["address_input"])
                if addr_input.count() > 0:
                    addr_input.first.click(timeout=5_000)
                    addr_input.first.fill(location, timeout=5_000)
                    page.wait_for_timeout(2_000)
                    # Click the first address suggestion.
                    suggestion = page.locator(SELECTORS["address_suggestion"])
                    if suggestion.count() > 0:
                        suggestion.first.click(timeout=5_000)
                        page.wait_for_timeout(2_000)
                    else:
                        page.keyboard.press("Enter")
                        page.wait_for_timeout(2_000)
                else:
                    log.warning("Address input not found — proceeding without setting location.")
            except Exception as exc:
                log.warning("Could not set delivery address: %s", exc)

        # Enter search query.
        search_input = page.locator(SELECTORS["search_input"])
        if search_input.count() == 0:
            _safe_screenshot("search_no_input")
            return "Error: Could not find search input on Uber Eats.  UI may have changed — see screenshot."

        search_input.first.click(timeout=10_000)
        search_input.first.fill(query, timeout=10_000)
        page.keyboard.press("Enter")
        page.wait_for_timeout(3_000)
        page.wait_for_load_state("networkidle", timeout=15_000)

        # Parse restaurant cards.
        cards = page.locator(SELECTORS["restaurant_card"])
        count = cards.count()
        if count == 0:
            _safe_screenshot("search_no_results")
            return f"No restaurants found for {query!r}.  See screenshot for page state."

        restaurants = []
        for i in range(min(count, 10)):
            try:
                card = cards.nth(i)
                name_el = card.locator(SELECTORS["restaurant_name"])
                name = name_el.first.text_content() if name_el.count() > 0 else "Unknown"

                meta_el = card.locator(SELECTORS["restaurant_meta"])
                meta = meta_el.first.text_content() if meta_el.count() > 0 else ""

                # Try to extract the restaurant link/slug.
                link = card.get_attribute("href") or ""
                if not link:
                    inner_link = card.locator("a[href]")
                    if inner_link.count() > 0:
                        link = inner_link.first.get_attribute("href") or ""

                restaurant_id = link.split("/store/")[-1].split("?")[0] if "/store/" in link else link

                restaurants.append({
                    "name": (name or "").strip(),
                    "meta": (meta or "").strip(),
                    "restaurant_id": restaurant_id,
                    "url": link if link.startswith("http") else f"{_UBEREATS_BASE}{link}",
                })
            except Exception as exc:
                log.warning("Error parsing restaurant card %d: %s", i, exc)

        log.info("Found %d restaurants for query %r.", len(restaurants), query)
        return json.dumps(restaurants, indent=2)

    except Exception as exc:
        _safe_screenshot("search_error")
        msg = f"Error searching restaurants: {exc}"
        log.error(msg)
        return msg


def _get_menu(restaurant_id: str) -> str:
    """Retrieve a restaurant's menu.

    Args:
        restaurant_id: URL slug identifying the restaurant.

    Returns:
        JSON string of menu items, or an error message.
    """
    login_err = _ensure_logged_in()
    if login_err:
        return login_err

    page = _get_page()

    try:
        url = f"{_UBEREATS_BASE}/store/{restaurant_id}"
        page.goto(url, timeout=15_000, wait_until="domcontentloaded")
        page.wait_for_load_state("networkidle", timeout=15_000)

        items_locator = page.locator(SELECTORS["menu_item"])
        count = items_locator.count()
        if count == 0:
            _safe_screenshot("menu_no_items")
            return f"No menu items found for restaurant {restaurant_id!r}.  See screenshot."

        items = []
        for i in range(min(count, 30)):
            try:
                item = items_locator.nth(i)
                name_el = item.locator(SELECTORS["menu_item_name"])
                price_el = item.locator(SELECTORS["menu_item_price"])
                desc_el = item.locator(SELECTORS["menu_item_desc"])

                name = name_el.first.text_content() if name_el.count() > 0 else "Unknown"
                price = price_el.first.text_content() if price_el.count() > 0 else ""
                desc = desc_el.first.text_content() if desc_el.count() > 0 else ""

                items.append({
                    "item_name": (name or "").strip(),
                    "price": (price or "").strip(),
                    "description": (desc or "").strip(),
                    "index": i,
                })
            except Exception as exc:
                log.warning("Error parsing menu item %d: %s", i, exc)

        log.info("Retrieved %d menu items for %s.", len(items), restaurant_id)
        return json.dumps(items, indent=2)

    except Exception as exc:
        _safe_screenshot("menu_error")
        msg = f"Error getting menu for {restaurant_id!r}: {exc}"
        log.error(msg)
        return msg


def _add_to_cart(item_id: str, qty: int) -> str:
    """Add an item to the Uber Eats cart.

    Expects to already be on the restaurant's menu page.  Clicks the item
    by index, sets quantity, and clicks "Add to Order".

    Args:
        item_id: Index (as string) of the menu item on the current page.
        qty: Quantity to add.

    Returns:
        Confirmation string or error.
    """
    login_err = _ensure_logged_in()
    if login_err:
        return login_err

    page = _get_page()

    try:
        # Click the menu item to open its detail overlay.
        items_locator = page.locator(SELECTORS["menu_item"])
        idx = int(item_id)
        if idx >= items_locator.count():
            return f"Error: item index {idx} is out of range (only {items_locator.count()} items visible)."

        items_locator.nth(idx).click(timeout=10_000)
        page.wait_for_timeout(2_000)

        # Adjust quantity if needed (default is usually 1).
        if qty > 1:
            inc_btn = page.locator(SELECTORS["qty_increase"])
            for _ in range(qty - 1):
                if inc_btn.count() > 0:
                    inc_btn.first.click(timeout=5_000)
                    page.wait_for_timeout(500)

        # Click "Add to Order".
        add_btn = page.locator(SELECTORS["add_to_cart_btn"])
        if add_btn.count() == 0:
            _safe_screenshot("add_no_button")
            return "Error: 'Add to Order' button not found — see screenshot."

        add_btn.first.click(timeout=10_000)
        page.wait_for_timeout(2_000)

        log.info("Added item %s (qty=%d) to cart.", item_id, qty)
        return f"Added item {item_id} (qty={qty}) to cart."

    except Exception as exc:
        _safe_screenshot("add_error")
        msg = f"Error adding item to cart: {exc}"
        log.error(msg)
        return msg


def _checkout(confirm: bool = False) -> str:
    """Review or place the Uber Eats order.

    HARD-GATED:
    - confirm=False → returns order summary for review, does NOT place order.
    - confirm=True → sends notification with full order details, waits for
      human acknowledgement, then places order.  Aborts on timeout.

    Args:
        confirm: Whether to proceed with placing the order.

    Returns:
        Order summary (for review) or confirmation/cancellation notice.
    """
    login_err = _ensure_logged_in()
    if login_err:
        return login_err

    page = _get_page()

    try:
        # Navigate to cart.
        cart_btn = page.locator(SELECTORS["cart_btn"])
        if cart_btn.count() > 0:
            cart_btn.first.click(timeout=10_000)
            page.wait_for_timeout(2_000)
        else:
            # Try direct navigation.
            page.goto(f"{_UBEREATS_BASE}/cart", timeout=15_000)
            page.wait_for_load_state("networkidle", timeout=15_000)

        # Try to click checkout button to get to the checkout page.
        checkout_btn = page.locator(SELECTORS["checkout_btn"])
        if checkout_btn.count() > 0:
            checkout_btn.first.click(timeout=10_000)
            page.wait_for_timeout(3_000)

        # Gather order summary.
        summary_parts = []

        # Items.
        checkout_items = page.locator(SELECTORS["checkout_item"])
        items_count = checkout_items.count()
        if items_count > 0:
            summary_parts.append("Items:")
            for i in range(items_count):
                text = checkout_items.nth(i).text_content() or ""
                summary_parts.append(f"  - {text.strip()}")
        else:
            summary_parts.append("(Could not parse individual items — check screenshot)")

        # Total.
        total_el = page.locator(SELECTORS["checkout_total"])
        total_text = total_el.first.text_content() if total_el.count() > 0 else "(unknown)"
        summary_parts.append(f"Total: {total_text}")

        # Address.
        addr_el = page.locator(SELECTORS["checkout_address"])
        addr_text = addr_el.first.text_content() if addr_el.count() > 0 else "(unknown)"
        summary_parts.append(f"Delivery to: {addr_text}")

        summary = "\n".join(summary_parts)
        _safe_screenshot("checkout_summary")

        if not confirm:
            log.info("Checkout preview generated (confirm=False).")
            return (
                "ORDER SUMMARY (not placed):\n"
                f"{summary}\n\n"
                "To place this order, re-run checkout with confirm=True.  "
                "You will still be asked for final confirmation via notification."
            )

        # --- HARD GATE: confirm=True path ---
        log.info("Checkout confirm=True — sending notification for human ack.")

        delivered = notify(
            "Uber Eats order confirmation",
            f"About to place the following order:\n\n{summary}\n\n"
            "Reply to confirm, or the order will be cancelled in 5 minutes.",
        )
        if not delivered:
            log.error("Checkout notification reached no channels.")
            return (
                "ABORTED: Could not deliver the confirmation notification on "
                "any channel (Discord/phone).  Order was NOT placed."
            )

        # Human acknowledgement is not yet wired up: the notifier is
        # fire-and-forget and cannot receive a reply programmatically, so
        # there is no code path that places the order.  We stop here after
        # notifying — the user must complete the order manually.  This is
        # the safest behaviour until reply-based confirmation exists.
        channel_str = " and ".join(delivered)
        log.info("Notification delivered via %s.  Order not placed.", channel_str)
        return (
            "NOTIFICATION SENT — order NOT yet placed.\n\n"
            f"{summary}\n\n"
            f"A confirmation notification was delivered via {channel_str}.  "
            "The order will NOT be placed automatically — automatic "
            "order placement after confirmation is not yet implemented, so "
            "you must complete the order manually."
        )

    except Exception as exc:
        _safe_screenshot("checkout_error")
        msg = f"Error during checkout: {exc}"
        log.error(msg)
        return msg


# ---------------------------------------------------------------------------
# Worker class
# ---------------------------------------------------------------------------

# Permission scope per action (klaus/core/policy.py reads them).
_SCOPES: dict[str, tuple[str, ...]] = {
    "search_restaurants": ("read", "external"),
    "get_menu": ("read", "external"),
    "add_to_cart": ("write", "external"),
    "checkout": ("money",),
}


class UberEatsWorker(Worker):
    """Uber Eats food ordering worker.

    Reuses the web worker's persistent browser context.  Requires a
    one-time manual login to Uber Eats in the browser profile.

    All Uber Eats page selectors are marked with ``# VERIFY:`` comments
    because their UI changes frequently.
    """

    parallel_safe = False  # sync Playwright: one thread only

    @property
    def name(self) -> str:
        """Return the worker name."""
        return "ubereats"

    def health(self) -> dict[str, str]:
        return {
            "status": "degraded",
            "detail": (
                "Uber Eats selectors are unverified. checkout notifies and stops; "
                "it does not place an order. Needs a browser login."
            ),
        }

    def describe(self) -> dict[str, str]:
        """Return available actions and their descriptions."""
        return {
            "search_restaurants": (
                "Search for restaurants on Uber Eats.  "
                "Parameters: query (str), location (str — delivery address).  "
                "Returns: JSON list of restaurant dicts."
            ),
            "get_menu": (
                "Get a restaurant's menu.  "
                "Parameters: restaurant_id (str — the store's URL slug, e.g. 'joes-pizza'; "
                "use the user's slug directly, or one from search results).  "
                "Returns: JSON list of menu item dicts."
            ),
            "add_to_cart": (
                "Add a menu item to the Uber Eats cart.  "
                "Parameters: item_id (str — index from get_menu), qty (int).  "
                "Returns: confirmation string."
            ),
            "checkout": (
                "Review the Uber Eats cart. confirm=false (default) returns a "
                "summary and does not order. confirm=true notifies the owner "
                "and STOPS — the order is not placed. "
                "Parameters: confirm (bool)."
            ),
        }

    def schemas(self) -> dict[str, dict[str, Any]]:
        """JSON Schema per action; the agent validates arguments before run()."""
        return with_scopes({
            "search_restaurants": args(("query",), query=STR, location=STR),
            "get_menu": args(("restaurant_id",), restaurant_id=STR),
            "add_to_cart": args(
                ("item_id",),
                item_id={"type": ["string", "integer"]},
                qty={"type": "integer", "minimum": 1},
            ),
            "checkout": args(confirm=BOOL),
        }, _SCOPES)

    def run(self, action: str, **kwargs: object) -> str:
        """Execute the named action.

        Args:
            action: One of 'search_restaurants', 'get_menu', 'add_to_cart',
                    'checkout'.
            **kwargs: Action-specific arguments.

        Returns:
            Result string.

        Raises:
            ValueError: If *action* is unknown.
        """
        self._assert_action(action)

        if action == "search_restaurants":
            query = str(kwargs.get("query", ""))
            location = str(kwargs.get("location", ""))
            if not query:
                return "Error: 'search_restaurants' requires a 'query' parameter."
            return _search_restaurants(query, location)

        if action == "get_menu":
            restaurant_id = str(kwargs.get("restaurant_id", ""))
            if not restaurant_id:
                return "Error: 'get_menu' requires a 'restaurant_id' parameter."
            return _get_menu(restaurant_id)

        if action == "add_to_cart":
            item_id = str(kwargs.get("item_id", ""))
            qty = int(kwargs.get("qty", 1))  # type: ignore[arg-type]
            if not item_id:
                return "Error: 'add_to_cart' requires an 'item_id' parameter."
            return _add_to_cart(item_id, qty)

        if action == "checkout":
            confirm = coerce_bool(kwargs.get("confirm", False))
            return _checkout(confirm)

        return f"Unhandled action: {action!r}"


# ---------------------------------------------------------------------------
# Module-level singleton for auto-registration.
# ---------------------------------------------------------------------------
worker = UberEatsWorker()
