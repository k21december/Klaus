from pathlib import Path
import json
import argparse
from playwright.sync_api import sync_playwright
from build_priority_profile import parse_row_text

PROFILE_DIR = Path("data/browser_profile")
OUTLOOK_URL = "https://outlook.office.com/mail/"
OVERRIDES_FILE = Path("data/email_priority_overrides.json")

MAX_SCROLLS = 8
WAIT_MS = 1200

def load_overrides():
    return json.loads(OVERRIDES_FILE.read_text(encoding="utf-8"))

def score_email(email, overrides):
    sender = email["sender"]
    text = f"{email['sender']} {email['subject']} {email['preview']}".lower()

    score = 0

    if sender in overrides["always_important_senders"]:
        score += 100

    if any(k in text for k in overrides["always_important_keywords"]):
        score += 60

    if sender in overrides["important_system_senders"]:
        score += 45

    if sender in overrides["always_noise_senders"]:
        score -= 100

    if "?" in text or any(k in text for k in ["reply", "meeting", "available", "schedule", "follow up", "check"]):
        score += 25

    if score >= 100:
        tier = "top_priority"
    elif score >= 60:
        tier = "needs_review"
    elif score >= 25:
        tier = "important_notification"
    elif score >= 0:
        tier = "low_priority"
    else:
        tier = "skipped_noise"

    return score, tier

def get_recent_emails():
    emails = []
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

        for _ in range(MAX_SCROLLS):
            options = page.locator("[role='option']")
            count = options.count()

            for i in range(count):
                try:
                    row = parse_row_text(options.nth(i).inner_text(timeout=2000))
                    if not row:
                        continue

                    key = f"{row['sender']}|{row['subject']}|{row['received']}"
                    if key not in seen:
                        seen.add(key)
                        emails.append(row)
                except:
                    pass

            if count > 0:
                options.nth(count - 1).hover()
                page.mouse.wheel(0, 2000)

            page.wait_for_timeout(WAIT_MS)

        context.close()

    return emails

def display_subject(e):
    subject = e.get("subject", "").strip()
    preview = e.get("preview", "").strip()

    has_letters = any(c.isalpha() for c in subject)
    if not has_letters and preview:
        return preview[:80]

    return subject

def format_brief(ranked):
    top = [e for e in ranked if e["tier"] == "top_priority"]
    review = [e for e in ranked if e["tier"] == "needs_review"]
    systems = [e for e in ranked if e["tier"] == "important_notification"]
    skipped = [e for e in ranked if e["tier"] == "skipped_noise"]

    lines = []
    lines.append("Outlook brief:")
    lines.append("")

    if top:
        lines.append("Stuff that actually matters:")
        for e in top[:5]:
            lines.append(f"- {e['sender']}: {display_subject(e)} ({e['received']})")
        lines.append("")

    if review:
        lines.append("Worth checking:")
        for e in review[:5]:
            lines.append(f"- {e['sender']}: {display_subject(e)} ({e['received']})")
        lines.append("")

    if systems:
        lines.append("Important notifications:")
        for e in systems[:5]:
            lines.append(f"- {e['sender']}: {display_subject(e)} ({e['received']})")
        lines.append("")

    if not top and not review and not systems:
        lines.append("Inbox is chill. Suspiciously chill.")
        lines.append("")

    lines.append(f"Skipped obvious noise: {len(skipped)} emails")

    return "\n".join(lines)

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--date", default=None)
    args = parser.parse_args()

    if args.date:
        print(f"Outlook brief for {args.date}:")
        print("")

    overrides = load_overrides()
    emails = get_recent_emails()

    ranked = []
    for email in emails:
        score, tier = score_email(email, overrides)
        ranked.append({
            **email,
            "score": score,
            "tier": tier
        })

    ranked.sort(key=lambda x: x["score"], reverse=True)

    Path("data/outlook_daily_ranked.json").write_text(
        json.dumps(ranked, indent=2),
        encoding="utf-8"
    )

    print(format_brief(ranked))

if __name__ == "__main__":
    main()
