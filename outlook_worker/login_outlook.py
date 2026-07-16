from pathlib import Path
from playwright.sync_api import sync_playwright

PROFILE_DIR = Path("data/browser_profile")
OUTLOOK_URL = "https://outlook.office.com/mail/"

def main():
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            user_data_dir=str(PROFILE_DIR),
            headless=False,
            viewport={"width": 1400, "height": 900},
        )

        page = context.pages[0] if context.pages else context.new_page()
        page.goto(OUTLOOK_URL)

        print("Browser opened.")
        print("Log into your Northeastern Outlook if needed.")
        print("Once your inbox is visible, come back to Terminal and press Enter.")

        input("Press Enter after Outlook inbox is loaded...")

        context.close()

if __name__ == "__main__":
    main()
