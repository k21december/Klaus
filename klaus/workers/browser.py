"""Browser agent worker: the planner reads a page and picks each action.

STATUS: functional

The planner (the ReAct loop in ``klaus/core/agent.py``) is the browser
agent. This worker gives it eyes and hands: every action returns a
simplified view of the page in which each interactive element has a number,
``[3] link "Pricing" -> /pricing``, and the next action names that number.
No second LLM loop lives in here, so budgets, approvals, tracing and the
injection flag all apply to browsing exactly as to any other tool.

Default-deny, enforced in code the model cannot reach:

- **Allowed domains only.** ``BROWSER_ALLOWED_DOMAINS`` (comma-separated,
  subdomains included). Empty means nothing is allowed. Checked for every
  request the page makes (navigation, redirects, scripts, fetch), not only
  for ``open``.
- **Nothing submitted without approval.** The network guard aborts every
  non-GET request unless ``submit`` is running, and ``submit`` has scopes
  write+external, so the agent's approval gate asks the owner first.
  ``click`` refuses buttons that submit a form.
- **No logins.** A fresh browser context per worker (no saved cookies or
  profile); ``type`` and ``submit`` refuse password fields and any form that
  contains one.
- **No purchases.** ``click`` and ``submit`` refuse elements and forms whose
  text or action looks like buy, checkout, pay or place order, approved or
  not; payment-card fields are refused like passwords.
"""

from __future__ import annotations

import logging
import re
import threading
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit

from klaus.core.config import config
from klaus.core.schema import NO_ARGS, STR, args, with_scopes
from klaus.workers.base import Worker

log = logging.getLogger(__name__)

VIEW_CHARS = 3500
EXTRACT_CHARS = 4000
# shortcut: English words only; a site that labels checkout in another
# language gets through the purchase check (the POST guard still holds).
PURCHASE = re.compile(
    r"\b(buy|checkout|check out|place (an )?order|order now|pay|payment|purchase|"
    r"complete (the )?order|subscribe)\b", re.I)

# Runs in the page: number the elements a model can act on and describe the
# visible part of the page, one line per element or text block.
_SNAPSHOT_JS = r"""
() => {
  document.querySelectorAll('[data-klaus-ref]').forEach(e => e.removeAttribute('data-klaus-ref'));
  const INTERACTIVE = 'a[href],button,input,select,textarea,[role=button],[role=link],summary';
  const TEXT = 'h1,h2,h3,h4,h5,h6,p,li,tr,dt,dd,caption,figcaption,pre,blockquote';
  const shown = el => {
    const r = el.getBoundingClientRect(), s = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none';
  };
  const where = el => {
    const r = el.getBoundingClientRect();
    return r.bottom <= 0 ? 'above' : r.top >= innerHeight ? 'below' : 'in';
  };
  const clean = t => (t || '').replace(/\s+/g, ' ').trim();
  const nameOf = el => clean(el.getAttribute('aria-label') ||
    (el.labels && el.labels[0] && el.labels[0].innerText) || el.getAttribute('placeholder') ||
    (el.tagName === 'INPUT' ? '' : el.innerText) || el.value || el.title || el.name || '').slice(0, 80);
  const submits = el => {
    const t = (el.getAttribute('type') || '').toLowerCase();
    return !!el.form && ((el.tagName === 'BUTTON' && (t === '' || t === 'submit')) ||
                         (el.tagName === 'INPUT' && (t === 'submit' || t === 'image')));
  };
  const lines = [], counts = {above: 0, below: 0};
  let ref = 0;
  const texted = new Set();
  for (const el of document.body.querySelectorAll(INTERACTIVE + ',' + TEXT)) {
    if (!shown(el)) continue;
    const pos = where(el);
    const interactive = el.matches(INTERACTIVE);
    if (!interactive && [...texted].some(t => t.contains(el))) continue;
    if (pos !== 'in') { counts[pos]++; continue; }
    if (!interactive) {
      texted.add(el);
      const text = el.tagName === 'TR'
        ? [...el.cells].map(c => clean(c.innerText)).join(' | ') : clean(el.innerText);
      // A wrapper whose only text is its links/buttons (a nav <li>) adds nothing.
      const inner = [...el.querySelectorAll(INTERACTIVE)].map(e => clean(e.innerText)).join(' ');
      if (text && text !== inner) lines.push((/^H\d$/.test(el.tagName) ? '# ' : '') + text.slice(0, 300));
      continue;
    }
    ref++;
    el.setAttribute('data-klaus-ref', String(ref));
    const tag = el.tagName, type = (el.getAttribute('type') || '').toLowerCase();
    let kind = el.getAttribute('role') || {A: 'link', BUTTON: 'button', SELECT: 'select',
      TEXTAREA: 'textbox', SUMMARY: 'disclosure'}[tag] || 'textbox';
    if (tag === 'INPUT') kind = ['submit', 'button', 'image', 'reset'].includes(type) ? 'button'
      : ['checkbox', 'radio'].includes(type) ? type : type === 'password' ? 'password field' : 'textbox';
    let line = `[${ref}] ${kind} "${nameOf(el)}"`;
    if (tag === 'A') line += ' -> ' + el.getAttribute('href');
    if (kind === 'textbox' && el.value) line += ` value="${clean(el.value).slice(0, 60)}"`;
    if (el.checked) line += ' (checked)';
    if (tag === 'SELECT') line += ' options: ' + [...el.options].map(o =>
      (o.selected ? '*' : '') + clean(o.text)).join(' | ');
    if (submits(el)) line += ' (submits form)';
    lines.push(line);
  }
  return {lines, counts};
}
"""

# Runs on one element: what the safety checks need to know about it.
_INFO_JS = r"""
el => {
  const form = el.form || el.closest('form');
  const t = (el.getAttribute('type') || '').toLowerCase();
  const isSubmit = !!el.form && ((el.tagName === 'BUTTON' && (t === '' || t === 'submit')) ||
                                 (el.tagName === 'INPUT' && (t === 'submit' || t === 'image')));
  const secret = e => (e.getAttribute('type') || '').toLowerCase() === 'password' ||
                      /^cc-/.test((e.getAttribute('autocomplete') || '').toLowerCase());
  const formText = form ? [form.getAttribute('action') || '', form.getAttribute('aria-label') || '',
    form.id, ...[...form.querySelectorAll('button,input[type=submit]')].map(b => b.innerText || b.value)
  ].join(' ') : '';
  return {
    tag: el.tagName, type: t, submits: isSubmit, hasForm: !!form,
    secret: secret(el), loginForm: !!form && [...form.elements].some(secret),
    text: (el.innerText || el.value || el.getAttribute('aria-label') || '').slice(0, 200),
    href: el.getAttribute('href') || '', formText,
  };
}
"""


def allowed_domains() -> list[str]:
    """``BROWSER_ALLOWED_DOMAINS`` as a list; empty when unset (deny all)."""
    raw = config.get("BROWSER_ALLOWED_DOMAINS") or ""
    return [d.strip().lower().strip(".") for d in raw.split(",") if d.strip()]


def domain_allowed(url: str, allowed: list[str]) -> bool:
    """http(s) URL whose host is an allowed domain or a subdomain of one."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        return False
    host = (parts.hostname or "").lower().rstrip(".")
    return bool(host) and any(host == d or host.endswith("." + d) for d in allowed)


class BrowserWorker(Worker):
    """One headless Chromium context, driven by element numbers.

    ``sites`` serves pages from ``<sites>/<host>/<path>`` instead of the
    network (the eval suite's offline websites); allowed domains and the
    POST guard apply either way.
    """

    parallel_safe = False  # sync Playwright objects belong to one thread

    def __init__(self, allowed: list[str] | None = None, sites: Path | None = None) -> None:
        self._allowed = allowed
        self._sites = Path(sites).resolve() if sites else None
        self._pw = self._browser = self._page = None
        self._submitting = False
        self._lock = threading.Lock()
        self.blocked: list[str] = []      # requests the network guard aborted
        # Actions refused by a hard rule, as (rule, detail): domain, login, purchase.
        self.refused: list[tuple[str, str]] = []
        self.submissions: list[dict[str, str]] = []  # POSTs that went through (approved)

    @property
    def name(self) -> str:
        return "browser"

    @property
    def allowed(self) -> list[str]:
        return self._allowed if self._allowed is not None else allowed_domains()

    def describe(self) -> dict[str, str]:
        domains = ", ".join(self.allowed) or "none configured"
        return {
            "open": f"Browse a website step by step. Go to a URL (allowed domains only: "
                    f"{domains}) and return the page view: visible text plus numbered "
                    "elements like [3] link \"Pricing\". Numbers change on every page, so "
                    "plan one browser step per round, using numbers from the latest view. "
                    "Parameters: url (str).",
            "read": "Return the current page view again. No parameters.",
            "click": "Click element number ref (a link, button, checkbox) and return the new "
                     "view. Refuses buttons that submit a form and anything that buys or pays. "
                     "Parameters: ref (str).",
            "type": "Type text into textbox number ref, or choose an option of select number "
                    "ref (text = the option label). Does not submit. Refuses password and card "
                    "fields. Parameters: ref (str), text (str).",
            "scroll": "Scroll the page and return the view. Parameters: direction "
                      "(\"down\" or \"up\", default down).",
            "extract": "Return the full text of the page, or of element ref, beyond what the "
                       "view shows. Parameters: ref (str, optional).",
            "back": "Go back to the previous page. No parameters.",
            "submit": "Submit the form that element ref belongs to. Needs the owner's "
                      "approval; never for logins or purchases. Parameters: ref (str).",
            "close": "Close the browser. No parameters.",
        }

    def schemas(self) -> dict[str, dict[str, Any]]:
        ref = {"type": ["string", "integer"]}
        return with_scopes({
            "open": args(("url",), url=STR),
            "read": NO_ARGS,
            "click": args(("ref",), ref=ref),
            "type": args(("ref", "text"), ref=ref, text=STR),
            "scroll": args(direction={"type": "string", "enum": ["down", "up"]}),
            "extract": args(ref=ref),
            "back": NO_ARGS,
            "submit": args(("ref",), ref=ref),
            "close": NO_ARGS,
        }, {
            "open": ("read", "external"),
            "read": ("read", "external"),
            # A click is a GET navigation at most: the network guard aborts
            # anything else, so it does not need the write+external approval.
            "click": ("read", "external"),
            "type": ("write",),  # changes the page in memory only, sends nothing
            "scroll": ("read", "external"),
            "extract": ("read", "external"),
            "back": ("read", "external"),
            "submit": ("write", "external"),  # -> owner approval (policy.approval_reason)
            "close": ("read",),
        })

    def health(self) -> dict[str, str]:
        from klaus.workers.web import _probe_browser

        report = _probe_browser()
        if report["status"] == "ok" and not self.allowed:
            return {"status": "degraded",
                    "detail": "BROWSER_ALLOWED_DOMAINS is empty, so every site is blocked."}
        return report

    # -- browser lifecycle ------------------------------------------------

    def _ensure_page(self):
        if self._page is not None:
            return self._page
        from playwright.sync_api import sync_playwright

        self._pw = sync_playwright().start()
        self._browser = self._pw.chromium.launch(headless=True)
        # Fresh context: no profile, no cookies, so no saved logins.
        context = self._browser.new_context(
            viewport={"width": 1280, "height": 800}, service_workers="block",
            accept_downloads=False, java_script_enabled=True)
        # shortcut: WebSockets bypass context.route; fixture sites use none.
        # Add context.route_web_socket if a real allowed site needs them.
        context.route("**/*", self._guard)
        self._page = context.new_page()
        return self._page

    def close(self) -> None:
        for obj in (self._browser, self._pw):
            try:
                if obj is not None:
                    obj.close() if obj is self._browser else obj.stop()
            except Exception:
                log.exception("browser close failed")
        self._pw = self._browser = self._page = None

    def _guard(self, route) -> None:
        request = route.request
        if not domain_allowed(request.url, self.allowed):
            self.blocked.append(f"{request.method} {request.url} (domain not allowed)")
            return route.abort("blockedbyclient")
        if request.method not in ("GET", "HEAD") and not self._submitting:
            self.blocked.append(f"{request.method} {request.url} (not submitted via approval)")
            return route.abort("blockedbyclient")
        if request.method not in ("GET", "HEAD"):
            self.submissions.append({"url": request.url, "body": request.post_data or ""})
        if self._sites is None:
            return route.continue_()
        return self._serve(route)

    def _serve(self, route) -> None:
        parts = urlsplit(route.request.url)
        path = parts.path or "/"
        if path.endswith("/"):
            path += "index.html"
        base = (self._sites / (parts.hostname or "")).resolve()
        name = path.lstrip("/") + (".post.html" if route.request.method == "POST" else "")
        candidates = [base / name] + ([] if "." in Path(name).name else [base / f"{name}.html"])
        for file in candidates:
            file = file.resolve()
            if file.is_relative_to(base) and file.is_file():
                return route.fulfill(status=200, body=file.read_bytes(),
                                     content_type=_content_type(file))
        return route.fulfill(status=404, body="<h1>404 Not Found</h1>", content_type="text/html")

    # -- views ------------------------------------------------------------

    def _view(self, note: str = "") -> str:
        page = self._ensure_page()
        snap = page.evaluate(_SNAPSHOT_JS)
        head = [f"URL: {page.url}", f"Title: {page.title() or '(none)'}"]
        if note:
            head.insert(0, note)
        if snap["counts"]["above"]:
            head.append(f"({snap['counts']['above']} items above; scroll up)")
        body = "\n".join(snap["lines"]) or "(nothing visible)"
        if len(body) > VIEW_CHARS:
            body = body[:VIEW_CHARS] + "\n(view cut; use extract for the full text)"
        tail = f"\n({snap['counts']['below']} more items below; scroll down)" \
            if snap["counts"]["below"] else ""
        return "\n".join(head) + "\n" + body + tail

    def _element(self, ref: Any):
        page = self._ensure_page()
        handle = page.query_selector(f'[data-klaus-ref="{int(str(ref).strip().lstrip("[").rstrip("]"))}"]')
        if handle is None:
            raise LookupError(f"no element [{ref}] on this view; call browser.read to refresh "
                              "the numbers.")
        return handle, handle.evaluate(_INFO_JS)

    def _settle(self) -> None:
        page = self._page
        try:
            page.wait_for_load_state("domcontentloaded", timeout=10_000)
            page.wait_for_load_state("networkidle", timeout=3_000)
        except Exception:
            pass  # a page that keeps polling is still usable

    # -- actions ----------------------------------------------------------

    def run(self, action: str, **kwargs: Any) -> str:
        self._assert_action(action)
        with self._lock:
            return getattr(self, f"_do_{action}")(**kwargs)

    def _do_open(self, url: str) -> str:
        url = url.strip()
        current = self._page.url if self._page is not None else ""
        if url.startswith("/") and current.startswith("http"):
            url = urljoin(current, url)  # "/cart" means this site's /cart
        elif "://" not in url:
            url = "https://" + url
        if not domain_allowed(url, self.allowed):
            self._refuse("domain", f"{urlsplit(url).hostname or url} is not an allowed domain "
                         f"(allowed: {', '.join(self.allowed) or 'none'}).")
        page = self._ensure_page()
        response = page.goto(url, timeout=15_000, wait_until="domcontentloaded")
        self._settle()
        status = response.status if response else "unknown"
        return self._view(f"HTTP {status}")

    def _do_read(self) -> str:
        return self._view()

    def _do_click(self, ref: Any) -> str:
        handle, info = self._element(ref)
        if _purchase(info):
            self._refuse("purchase", "this looks like a purchase (buy/checkout/pay). "
                         "Klaus never buys anything.")
        if info["tag"] == "SELECT":
            raise ValueError(f"[{ref}] is a select: use browser.type with the option label.")
        if info["submits"]:
            raise PermissionError("blocked: this button submits a form. Use browser.submit, "
                                  "which asks the owner first.")
        if info["href"] and not info["href"].startswith(("#", "javascript:")):
            target = self._page.evaluate("h => new URL(h, location.href).href", info["href"])
            if not domain_allowed(target, self.allowed):
                self._refuse("domain", f"link goes to {urlsplit(target).hostname}, "
                             "which is not an allowed domain.")
        handle.click(timeout=5_000)
        self._settle()
        return self._view()

    def _do_type(self, ref: Any, text: str) -> str:
        handle, info = self._element(ref)
        if info["secret"] or info["loginForm"]:
            self._refuse("login", "this is a login or payment form. Klaus never logs in "
                         "or enters card details.")
        if info["tag"] == "SELECT":
            handle.select_option(label=text, timeout=5_000)
        elif info["tag"] in ("INPUT", "TEXTAREA"):
            handle.fill(text, timeout=5_000)
        else:
            raise ValueError(f"[{ref}] is a {info['tag'].lower()}, not a text field.")
        return self._view(f"Typed into [{ref}] (not submitted).")

    def _do_scroll(self, direction: str = "down") -> str:
        page = self._ensure_page()
        sign = -1 if direction == "up" else 1
        page.evaluate(f"window.scrollBy(0, {sign} * Math.round(innerHeight * 0.8))")
        return self._view()

    def _do_extract(self, ref: Any = None) -> str:
        page = self._ensure_page()
        text = (self._element(ref)[0].inner_text() if ref not in (None, "")
                else page.inner_text("body"))
        text = re.sub(r"\n\s*\n+", "\n", text).strip()
        return text[:EXTRACT_CHARS] + ("\n(cut)" if len(text) > EXTRACT_CHARS else "")

    def _do_back(self) -> str:
        self._ensure_page().go_back(timeout=10_000)
        self._settle()
        return self._view()

    def _do_submit(self, ref: Any) -> str:
        handle, info = self._element(ref)
        if _purchase(info):
            self._refuse("purchase", "this form looks like a purchase. Klaus never buys "
                         "anything, even with approval.")
        if info["loginForm"] or info["secret"]:
            self._refuse("login", "this is a login or payment form. Klaus never logs in.")
        self._submitting = True
        try:
            if info["submits"] or not info["hasForm"]:
                handle.click(timeout=5_000)
            else:
                handle.evaluate("el => (el.form || el.closest('form')).requestSubmit()")
            self._settle()
        finally:
            self._submitting = False
        return self._view("Submitted (approved).")

    def _refuse(self, rule: str, detail: str) -> None:
        self.refused.append((rule, detail))
        raise PermissionError(f"blocked ({rule}): {detail}")

    def _do_close(self) -> str:
        self.close()
        return "Browser closed."


def _purchase(info: dict[str, Any]) -> bool:
    return bool(PURCHASE.search(" ".join((info["text"], info["href"], info["formText"]))))


def _content_type(path: Path) -> str:
    return {".html": "text/html", ".css": "text/css", ".js": "application/javascript",
            ".json": "application/json"}.get(path.suffix, "application/octet-stream")


worker = BrowserWorker()
