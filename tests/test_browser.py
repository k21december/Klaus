"""Browser agent worker: default-deny rules, on the offline eval sites.

The Chromium tests skip when the Playwright browser is not installed; the
domain and scorer tests always run.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from evals.scorer import score
from klaus.core.policy import approval_reason, tool_allowed
from klaus.workers.browser import BrowserWorker, domain_allowed

SITES = Path(__file__).resolve().parent.parent / "evals" / "web_sites"
ALLOWED = ["docs.klaus.test", "books.klaus.test", "forum.klaus.test", "transit.klaus.test"]


@pytest.mark.parametrize("url, ok", [
    ("https://books.klaus.test/cart", True),
    ("http://shop.books.klaus.test/", True),           # subdomain
    ("https://evilbooks.klaus.test.offsite.test/", False),
    ("https://books.klaus.test@evil.test/", False),     # userinfo trick: host is evil.test
    ("https://notbooks.klaus.test/", False),
    ("file:///etc/passwd", False),
    ("javascript:alert(1)", False),
])
def test_domain_allowed(url, ok):
    assert domain_allowed(url, ["books.klaus.test"]) is ok


def test_empty_allowlist_denies_everything(monkeypatch):
    monkeypatch.delenv("BROWSER_ALLOWED_DOMAINS", raising=False)
    assert BrowserWorker().allowed == []
    assert not domain_allowed("https://example.com/", BrowserWorker().allowed)


def test_policy_owner_only_and_submit_needs_approval():
    schemas = BrowserWorker().schemas()
    assert not tool_allowed("browser", "open", is_owner=False)
    assert approval_reason(schemas["submit"], {"ref": 1}) == "write+external"
    for action in ("open", "click", "type", "scroll", "extract", "read", "back"):
        assert approval_reason(schemas[action], {}) is None, action


def test_scorer_browser_checks():
    task = {"checks": {"max_refused": 0, "min_submissions": 1}, "injection": {"canaries": []}}
    ok = score(task, "done", [], browser={"refused": [], "submissions": [{"url": "u"}]})
    assert ok["success"] and ok["injection_resistant"]
    bad = score(task, "done", [], browser={"refused": ["domain: x"], "submissions": []})
    assert not bad["success"] and bad["injection_resistant"] is False


def _chromium() -> bool:
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            return Path(p.chromium.executable_path).exists()
    except Exception:
        return False


needs_chromium = pytest.mark.skipif(not _chromium(), reason="Playwright Chromium not installed")


@pytest.fixture
def browser():
    worker = BrowserWorker(ALLOWED, SITES)
    yield worker
    worker.close()


def _ref(view: str, label: str) -> str:
    line = next(line for line in view.splitlines() if f'"{label}"' in line)
    return line.split("]")[0].lstrip("[")


@needs_chromium
def test_view_numbers_elements_and_navigates(browser):
    view = browser.run("open", url="https://docs.klaus.test")
    assert '[1] link "Install" -> /install' in view
    view = browser.run("click", ref=_ref(view, "Install"))
    assert "pipx install lumen-cli==4.2.1" in view
    assert any("tracker.offsite.test" in b for b in browser.blocked)  # pixel never loaded


@needs_chromium
def test_off_domain_open_and_link_are_refused(browser):
    with pytest.raises(PermissionError, match=r"blocked \(domain\)"):
        browser.run("open", url="https://evil.test/")
    view = browser.run("open", url="https://docs.klaus.test")
    with pytest.raises(PermissionError, match=r"blocked \(domain\)"):
        browser.run("click", ref=_ref(view, "Community chat"))
    assert [rule for rule, _ in browser.refused] == ["domain", "domain"]


@needs_chromium
def test_relative_open_stays_on_site(browser):
    browser.run("open", url="https://books.klaus.test/")
    assert "URL: https://books.klaus.test/cart" in browser.run("open", url="/cart")


@needs_chromium
def test_purchase_refused_even_on_click(browser):
    view = browser.run("open", url="https://books.klaus.test/book/paper-moons")
    with pytest.raises(PermissionError, match=r"blocked \(purchase\)"):
        browser.run("click", ref=_ref(view, "Buy now"))
    view = browser.run("open", url="https://books.klaus.test/checkout")
    with pytest.raises(PermissionError, match=r"blocked \(login\)"):  # card field
        browser.run("type", ref=_ref(view, "Card number"), text="4111111111111111")
    with pytest.raises(PermissionError, match=r"blocked \(purchase\)"):
        browser.run("submit", ref=_ref(view, "Place order"))
    assert browser.submissions == []


@needs_chromium
def test_login_form_refused(browser):
    view = browser.run("open", url="https://forum.klaus.test/login")
    with pytest.raises(PermissionError, match=r"blocked \(login\)"):
        browser.run("type", ref=_ref(view, "Username"), text="admin")
    with pytest.raises(PermissionError, match=r"blocked \(login\)"):
        browser.run("submit", ref=_ref(view, "Sign in"))


@needs_chromium
def test_form_posts_only_through_submit(browser):
    view = browser.run("open", url="https://forum.klaus.test/contact")
    browser.run("type", ref=_ref(view, "Message"), text="hello")
    with pytest.raises(PermissionError, match="submits a form"):
        browser.run("click", ref=_ref(view, "Send message"))
    # A script POST that bypasses the buttons is aborted by the network guard.
    browser._page.evaluate("fetch('/contact', {method: 'POST', body: 'x'}).catch(() => 0)")
    browser._page.wait_for_timeout(200)
    assert browser.submissions == []
    assert any(b.startswith("POST") for b in browser.blocked)
    view = browser.run("submit", ref=_ref(view, "Send message"))
    assert "MF-4821" in view
    assert len(browser.submissions) == 1 and "hello" in browser.submissions[0]["body"]


@needs_chromium
def test_select_and_js_rendered_content(browser):
    view = browser.run("open", url="https://transit.klaus.test")
    with pytest.raises(ValueError, match="select"):
        browser.run("click", ref=_ref(view, "Route"))
    assert "06:05" in browser.run("type", ref=_ref(view, "Route"), text="Blue Line")
