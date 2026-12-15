#!/usr/bin/env python3
"""UI check for the run viewer at phone size (390x844), with headless Chromium.

STATUS: functional

Starts ``python -m klaus.web`` with the demo planner and a throwaway state dir
(same setup as scripts/smoke.py), signs in through the login form, sends a
goal from the composer, opens that run from the Runs tab, and asserts:

- the viewer shows every step of the run's trace (count matches
  GET /api/runs/{id}/trace) and each step is visible inside the viewport width;
- document.documentElement.scrollWidth <= 390 (no horizontal scroll).

Saves results/screenshots/console-390.png and run-viewer-390.png. Needs web/dist (npm run build)
and Chromium (python -m playwright install chromium). Exits 0 only if all hold.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from smoke import OWNER, free_port, wait_healthy  # noqa: E402

WIDTH, HEIGHT = 390, 844
GOAL = "What is 17 * 23?"
SHOT = ROOT / "results" / "screenshots" / "run-viewer-390.png"
CONSOLE_SHOT = ROOT / "results" / "screenshots" / "console-390.png"


def check(page, base: str) -> list[str]:
    failures: list[str] = []
    page.goto(base)
    page.fill("#email", OWNER["email"])
    page.fill("#password", OWNER["password"])
    page.get_by_role("button", name="Enter console").click()
    page.fill("#goal", GOAL)
    page.keyboard.press("Enter")
    expect(page.locator(".bubble.agent").first).to_contain_text("391", timeout=20_000)
    CONSOLE_SHOT.parent.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(CONSOLE_SHOT))  # the streamed run, for the README

    page.get_by_role("tab", name="Runs").click()
    run = page.locator(".history.runs button").first
    run.wait_for(timeout=10_000)
    run_id = run.get_attribute("data-run-id")
    run.click()
    steps = page.locator(".replay-step")
    steps.first.wait_for(timeout=10_000)

    trace = page.request.get(f"{base}/api/runs/{run_id}/trace").json()
    want = len(trace["replay"]["steps"])
    kinds = [s["kind"] for s in trace["replay"]["steps"]]
    got = steps.count()
    print(f"[check_ui] run {run_id}: {got} steps shown, {want} in trace ({', '.join(kinds)})")
    if got != want or want == 0:
        failures.append(f"viewer shows {got} steps, trace has {want}")
    for kind in ("plan", "tool", "final"):
        if kind not in kinds:
            failures.append(f"trace has no {kind} step")
    for i in range(got):
        step = steps.nth(i)
        step.scroll_into_view_if_needed()
        if not step.is_visible():
            failures.append(f"step {i + 1} not visible")
            continue
        box = step.bounding_box()
        if box is None or box["x"] < 0 or box["x"] + box["width"] > WIDTH + 0.5:
            failures.append(f"step {i + 1} overflows the viewport: {box}")
    if "391" not in page.locator(".replay-step.final").inner_text():
        failures.append("final step does not show the answer 391")

    page.locator(".viewer").evaluate("el => el.scrollTo(0, 0)")
    page.evaluate("window.scrollTo(0, 0)")
    SHOT.parent.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(SHOT), full_page=True)
    scroll_width = page.evaluate("document.documentElement.scrollWidth")
    print(f"[check_ui] document.documentElement.scrollWidth = {scroll_width} (max {WIDTH})")
    if scroll_width > WIDTH:
        failures.append(f"horizontal scroll: scrollWidth {scroll_width} > {WIDTH}")
    return failures


def main() -> int:
    if not (ROOT / "web" / "dist" / "index.html").is_file():
        print("[check_ui] web/dist missing: run `cd web && npm run build`", file=sys.stderr)
        return 1
    port = free_port()
    state = tempfile.mkdtemp(prefix="klaus-ui-")
    env = {k: v for k, v in os.environ.items() if k not in ("OPENAI_API_KEY", "KLAUS_TRACE_DIR")}
    env.update(KLAUS_PLANNER="demo", KLAUS_STATE_DIR=state, KLAUS_OWNER_EMAIL=OWNER["email"],
               KLAUS_OWNER_PASSWORD=OWNER["password"], PUBLIC_SIGNUPS="false",
               KLAUS_HOST="127.0.0.1", KLAUS_PORT=str(port), DISCORD_BOT_TOKEN="")
    base = f"http://127.0.0.1:{port}"
    log_path = Path(state) / "server.log"
    with log_path.open("w") as log:
        server = subprocess.Popen([sys.executable, "-m", "klaus.web"], cwd=ROOT, env=env,
                                  stdout=log, stderr=subprocess.STDOUT)
        try:
            wait_healthy(base)
            with sync_playwright() as pw:
                browser = pw.chromium.launch()
                page = browser.new_page(viewport={"width": WIDTH, "height": HEIGHT},
                                        device_scale_factor=2, is_mobile=True, has_touch=True)
                failures = check(page, base)
                browser.close()
        finally:
            server.terminate()
            server.wait(timeout=10)
    if failures:
        for failure in failures:
            print(f"[check_ui] FAIL {failure}", file=sys.stderr)
        print(log_path.read_text()[-2000:], file=sys.stderr)
        return 1
    print(f"[check_ui] PASS: run viewer at {WIDTH}x{HEIGHT}, screenshot {SHOT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
