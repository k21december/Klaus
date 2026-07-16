from pathlib import Path
from collections import Counter
import json
import re

RAW_FILE = Path("data/email_priority_profile_raw.json")
OUT_FILE = Path("data/email_priority_profile.json")

ORG_NOISE = [
    "global news", "daily digest", "newsletter", "grubhub", "parallels",
    "college ave", "dorm room movers", "team giving day", "a16z speedrun",
    "student life", "housing", "residential", "northeastern university"
]

COURSE_SYSTEM = [
    "math", "phys", "ge1502", "merged", "spring 2026", "canvas", "instructure"
]

IMPORTANT_SYSTEMS = [
    "canvas", "instructure", "registrar", "billing", "financial",
    "duo", "security", "nu alert", "student account", "advising"
]

IMPORTANT_HUMAN_CONTEXT = [
    "harvard", "mgb", "mass general", "brigham", "research", "lab",
    "professor", "advisor", "recruiter", "hiring", "internship",
    "interview", "application", "meeting", "future plans", "i-9"
]

def has_real_letters(s):
    return bool(re.search(r"[A-Za-z]{3,}", s or ""))

def meaningful_subject(subject):
    if not has_real_letters(subject):
        return False
    if len(subject.strip()) < 4:
        return False
    return True

def is_org_or_noise(sender, subject, preview):
    text = f"{sender} {subject} {preview}".lower()
    return any(w in text for w in ORG_NOISE)

def is_course_or_system(sender, subject, preview):
    text = f"{sender} {subject} {preview}".lower()
    return any(w in text for w in COURSE_SYSTEM + IMPORTANT_SYSTEMS)

def is_probably_human(sender):
    s = sender.strip()
    low = s.lower()

    if not has_real_letters(s):
        return False
    if any(w in low for w in ORG_NOISE + COURSE_SYSTEM + IMPORTANT_SYSTEMS):
        return False
    if "+" in s:
        return False

    # Last, First
    if "," in s and len(s.split(",")) == 2:
        return True

    # First Last / First Middle Last
    parts = s.split()
    if 2 <= len(parts) <= 4 and all(re.match(r"^[A-Za-z.'-]+$", p) for p in parts):
        return True

    return False

def classify(row):
    sender = row.get("sender", "")
    subject = row.get("subject", "")
    preview = row.get("preview", "")
    text = f"{sender} {subject} {preview}".lower()

    score = 0
    reasons = []

    human = is_probably_human(sender)
    meaningful = meaningful_subject(subject)
    system = is_course_or_system(sender, subject, preview)
    org_noise = is_org_or_noise(sender, subject, preview)
    important_context = any(w in text for w in IMPORTANT_HUMAN_CONTEXT)

    if human and meaningful:
        score += 70
        reasons.append("real human sender + meaningful subject")
    elif human:
        score += 35
        reasons.append("human sender but weak subject")

    if important_context:
        score += 35
        reasons.append("important context")

    if system:
        score += 20
        reasons.append("important/course/system source")

    if org_noise:
        score -= 55
        reasons.append("marketing/news/org noise")

    if "?" in text or any(w in text for w in ["reply", "follow up", "available", "schedule", "meeting", "check"]):
        score += 20
        reasons.append("may need response")

    if not meaningful:
        score -= 35
        reasons.append("bad/icon-only subject")

    if score >= 85 and human:
        tier = "trusted_human_candidates"
    elif human and score >= 40:
        tier = "human_contact_candidates"
    elif system and score >= 0:
        tier = "important_system_candidates"
    elif org_noise or score < 0:
        tier = "noise_candidates"
    else:
        tier = "low_priority_candidates"

    return score, tier, reasons

def main():
    data = json.loads(RAW_FILE.read_text(encoding="utf-8"))
    rows = data.get("rows", [])

    buckets = {
        "trusted_human_candidates": [],
        "human_contact_candidates": [],
        "important_system_candidates": [],
        "noise_candidates": [],
        "low_priority_candidates": [],
    }

    sender_counts = Counter(row.get("sender", "").strip() for row in rows if row.get("sender", "").strip())

    for row in rows:
        score, tier, reasons = classify(row)
        item = {
            "sender": row.get("sender", ""),
            "subject": row.get("subject", ""),
            "received": row.get("received", ""),
            "preview": row.get("preview", "")[:180],
            "score": score,
            "reasons": reasons,
        }
        buckets[tier].append(item)

    for key in buckets:
        buckets[key].sort(key=lambda x: x["score"], reverse=True)

    profile = {
        "profile_version": 3,
        "source_rows": len(rows),
        "top_senders": sender_counts.most_common(30),
        **buckets,
    }

    OUT_FILE.write_text(json.dumps(profile, indent=2), encoding="utf-8")

    print(f"Saved priority profile to {OUT_FILE}")
    print()

    print("Trusted humans:")
    for x in profile["trusted_human_candidates"][:15]:
        print(f"- {x['sender']} | {x['subject']} | score={x['score']}")

    print()
    print("Human contacts:")
    for x in profile["human_contact_candidates"][:15]:
        print(f"- {x['sender']} | {x['subject']} | score={x['score']}")

    print()
    print("Important systems:")
    for x in profile["important_system_candidates"][:15]:
        print(f"- {x['sender']} | {x['subject']} | score={x['score']}")

    print()
    print("Noise:")
    for x in profile["noise_candidates"][:10]:
        print(f"- {x['sender']} | {x['subject']} | score={x['score']}")

if __name__ == "__main__":
    main()
