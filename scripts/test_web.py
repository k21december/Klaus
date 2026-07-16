#!/usr/bin/env python3
"""
Smoke test for the web worker — opens example.com, screenshots, closes.

Usage:
    python scripts/test_web.py

This test is safe to run — it only visits example.com and does not
interact with any ordering, job, or payment sites.
"""

import sys
from pathlib import Path

# Ensure the project root is on sys.path so we can import klaus.
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_PROJECT_ROOT))


def main() -> None:
    from klaus.workers.web import worker as web

    print("=" * 60)
    print("Web Worker Smoke Test")
    print("=" * 60)

    # 1. Open example.com.
    print("\n[1/4] Opening https://example.com ...")
    result = web.run("open", url="https://example.com")
    print(f"  → {result}")

    # 2. Get the page title text via selector.
    print("\n[2/4] Getting text of <h1> element ...")
    result = web.run("get_text", selector="h1")
    print(f"  → {result}")

    # 3. Take a screenshot.
    print("\n[3/4] Taking screenshot ...")
    result = web.run("screenshot")
    print(f"  → {result}")

    # 4. Close the browser context.
    print("\n[4/4] Closing browser context ...")
    result = web.run("close")
    print(f"  → {result}")

    print("\n" + "=" * 60)
    print("Smoke test complete!")
    print("=" * 60)


if __name__ == "__main__":
    main()
