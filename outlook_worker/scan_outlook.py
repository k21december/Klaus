from pathlib import Path
from datetime import datetime
import json
from playwright.sync_api import sync_playwright

PROFILE_DIR = Path("data/browser_profile")
OUTLOOK_URL = "https://outlook.office.com/mail/"
OUTPUT_FILE = Path("data/outlook_visible_scan.json")

def main():
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            user_data_dir=str(PROFILE_DIR),
            headless=False,
            viewport={"width": 1400, "height": 900},
        )

        page = context.pages[0] if context.pages else context.new_page()
        page.goto(OUTLOOK_URL)
        page.wait_for_timeout(8000)

        text = page.locator("body").inner_text(timeout=10000)

        scan = {
            "scanned_at": datetime.now().isoformat(),
            "page_title": page.title(),
            "raw_visible_text": text,
        }

        OUTPUT_FILE.write_text(json.dumps(scan, indent=2), encoding="utf-8")

        print(f"Saved visible Outlook scan to {OUTPUT_FILE}")
        print(f"Characters captured: {len(text)}")

        context.close()

if __name__ == "__main__":
    main()
