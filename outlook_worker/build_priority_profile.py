from pathlib import Path
from datetime import datetime
import json
import re
from playwright.sync_api import sync_playwright

PROFILE_DIR = Path("data/browser_profile")
OUTLOOK_URL = "https://outlook.office.com/mail/"
OUTPUT_FILE = Path("data/email_priority_profile_raw.json")

MAX_SCROLLS = 40
WAIT_MS = 1200

def clean_line(s):
    return re.sub(r"\s+", " ", s.strip())

def parse_row_text(text):
    lines = [clean_line(x) for x in text.splitlines() if clean_line(x)]

    while lines and (len(lines[0]) <= 3 or not any(c.isalpha() for c in lines[0])):
        lines.pop(0)

    if len(lines) < 3:
        return None

    return {
        "sender": lines[0],
        "subject": lines[1],
        "received": lines[2],
        "preview": " ".join(lines[3:])[:500] if len(lines) > 3 else "",
    }

def main():
    rows = []
    seen = set()

    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            user_data_dir=str(PROFILE_DIR),
            headless=False,
            viewport={"width": 1400, "height": 900},
        )

        page = context.pages[0] if context.pages else context.new_page()
        page.goto(OUTLOOK_URL)
        page.wait_for_timeout(8000)

        print("Scanning Outlook rows...")
        print("Do not touch the browser while this runs.")

        for scroll_num in range(MAX_SCROLLS):
            options = page.locator("[role='option']")
            count = options.count()

            for i in range(count):
                try:
                    text = options.nth(i).inner_text(timeout=2000)
                    row = parse_row_text(text)
                    if not row:
                        continue

                    key = f"{row['sender']}|{row['subject']}|{row['received']}"
                    if key not in seen:
                        seen.add(key)
                        rows.append(row)

                except Exception:
                    pass

            print(f"Scroll {scroll_num + 1}/{MAX_SCROLLS}: collected {len(rows)} emails")

            # Force hover over last visible email row, then scroll
            try:
                if count > 0:
                    options.nth(count - 1).hover()
                    page.mouse.wheel(0, 2500)
            except Exception:
                page.keyboard.press("PageDown")

            page.wait_for_timeout(WAIT_MS)

        context.close()

    output = {
        "scanned_at": datetime.now().isoformat(),
        "row_count": len(rows),
        "rows": rows,
    }

    OUTPUT_FILE.write_text(json.dumps(output, indent=2), encoding="utf-8")

    print()
    print(f"Saved raw priority profile scan to {OUTPUT_FILE}")
    print(f"Total emails collected: {len(rows)}")

if __name__ == "__main__":
    main()
