from pathlib import Path
from playwright.sync_api import sync_playwright

PROFILE_DIR = Path("data/browser_profile")
OUTLOOK_URL = "https://outlook.office.com/mail/"

SELECTORS = [
    "[role='option']",
    "[role='listitem']",
    "[aria-label*='From']",
    "[data-testid*='message']",
    "[class*='message']",
]

def main():
    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            user_data_dir=str(PROFILE_DIR),
            headless=False,
            viewport={"width": 1400, "height": 900},
        )

        page = context.pages[0] if context.pages else context.new_page()
        page.goto(OUTLOOK_URL)
        page.wait_for_timeout(8000)

        for selector in SELECTORS:
            loc = page.locator(selector)
            count = loc.count()
            print(f"\n=== {selector} ===")
            print(f"count: {count}")

            for i in range(min(count, 8)):
                try:
                    text = loc.nth(i).inner_text(timeout=2000).strip()
                    if text:
                        print(f"--- item {i} ---")
                        print(text[:800])
                except Exception as e:
                    print(f"item {i} failed: {e}")

        context.close()

if __name__ == "__main__":
    main()
