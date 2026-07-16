from pathlib import Path
import json
import re

SCAN_FILE = Path("data/outlook_visible_scan.json")

def load_lines():
    data = json.loads(SCAN_FILE.read_text(encoding="utf-8"))
    text = data["raw_visible_text"]
    lines = [line.strip() for line in text.splitlines() if line.strip()]

    start_index = 0
    for i, line in enumerate(lines):
        if "Other Emails" in line or line == "Today" or line == "Yesterday":
            start_index = i
            break

    return lines[start_index:]

def looks_like_time(line):
    return bool(re.search(r"\b\d{1,2}:\d{2}\s?(AM|PM)\b", line, re.I)) or bool(re.search(r"\b(Mon|Tue|Wed|Thu|Fri|Sat|Sun)\b", line))

def parse_emails(lines):
    emails = []
    i = 0

    while i < len(lines) - 3:
        # Look for pattern:
        # initials/icon
        # sender
        # subject
        # time/date
        if looks_like_time(lines[i + 3]):
            sender = lines[i + 1]
            subject = lines[i + 2]
            received = lines[i + 3]
            preview = lines[i + 4] if i + 4 < len(lines) else ""

            emails.append({
                "sender": sender,
                "subject": subject,
                "received": received,
                "preview": preview[:300]
            })

            i += 5
        else:
            i += 1

    return emails

def main():
    lines = load_lines()
    emails = parse_emails(lines)

    print(f"Parsed emails: {len(emails)}")
    print()

    for idx, email in enumerate(emails[:15], 1):
        print(f"{idx}. {email['sender']}")
        print(f"   Subject: {email['subject']}")
        print(f"   Received: {email['received']}")
        print(f"   Preview: {email['preview']}")
        print()

if __name__ == "__main__":
    main()
