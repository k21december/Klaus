"""
Klaus Discord bot — chat interface for the personal assistant.

STATUS: functional

Preserves the original intent-parsing + Outlook brief flow and adds
a ``klaus do <goal>`` command that routes through the agentic harness.

Can be run as:
    python -m klaus.discord_bot.bot      (new entry point)
    python discord_bot/bot.py            (original entry point still works)
"""

from __future__ import annotations

import json
import logging
import subprocess
from pathlib import Path

import discord
from openai import OpenAI

from klaus.core.config import config
from klaus.core import notifier

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Clients
# ---------------------------------------------------------------------------
DISCORD_TOKEN = config.require("DISCORD_TOKEN")
OPENAI_API_KEY = config.require("OPENAI_API_KEY")

client_ai = OpenAI(api_key=OPENAI_API_KEY)

intents = discord.Intents.default()
intents.message_content = True
client = discord.Client(intents=intents)


# ---------------------------------------------------------------------------
# Outlook execution (preserved from original)
# ---------------------------------------------------------------------------

def run_outlook_brief(date: str | None = None) -> str:
    """Shell out to the Outlook daily brief script.

    Args:
        date: Optional date string to pass via ``--date``.

    Returns:
        The script's stdout, or an error message on failure.
    """
    cmd = ["python3", "outlook_worker/outlook_daily_brief.py"]
    if date:
        cmd += ["--date", date]

    result = subprocess.run(cmd, capture_output=True, text=True)

    if result.returncode != 0:
        return f"Klaus tripped over Outlook:\n```{result.stderr[:1500]}```"

    return result.stdout.strip()


# ---------------------------------------------------------------------------
# AI intent parser (preserved from original)
# ---------------------------------------------------------------------------

def parse_intent(user_message: str) -> dict:
    """Use the LLM to classify the user's message into an intent.

    Args:
        user_message: The raw user message (after stripping the "klaus" prefix).

    Returns:
        A dict with keys ``intent`` and ``date``.
    """
    prompt = f"""
You are an intent parser.

User message:
"{user_message}"

Return ONLY JSON in this format:
{{
  "intent": "...",
  "date": "... or null"
}}

Possible intents:
- outlook_brief
- agentic_goal
- unknown

Examples:
"check my outlook" -> outlook_brief
"what emails do I have" -> outlook_brief
"check my outlook on april 27" -> outlook_brief + date
"do build me a website" -> agentic_goal
"do send an email to ..." -> agentic_goal
"""

    response = client_ai.chat.completions.create(
        model="gpt-4o-mini",
        messages=[{"role": "user", "content": prompt}],
        temperature=0.1,
    )

    try:
        return json.loads(response.choices[0].message.content or "{}")
    except (json.JSONDecodeError, IndexError):
        return {"intent": "unknown", "date": None}


# ---------------------------------------------------------------------------
# Human-like response layer (preserved from original)
# ---------------------------------------------------------------------------

def klaus_voice_intro(intent_data: dict) -> str:
    """Generate a casual intro message based on the parsed intent.

    Args:
        intent_data: Dict with ``intent`` and optional ``date``.

    Returns:
        A short intro string.
    """
    if intent_data["intent"] == "outlook_brief":
        if intent_data.get("date"):
            return f"Alright checking Outlook for {intent_data['date']}. Give me a sec."
        return "Lemme check your Outlook real quick."

    if intent_data["intent"] == "agentic_goal":
        return "On it — let me figure out a plan."

    return "I get what you're saying… kinda. Try asking about Outlook or say 'do <something>'."


def klausify(raw: str) -> str:
    """Reformat raw Outlook brief output into Klaus's casual voice.

    Args:
        raw: Raw text output from the Outlook brief script.

    Returns:
        Reformatted text in Klaus's voice.
    """
    if not raw.strip():
        return "Checked Outlook. Either you're insanely on top of things or nobody wants anything from you today."

    output: list[str] = []

    for line in raw.splitlines():
        clean = line.strip()
        lower = clean.lower()

        if not clean:
            continue

        if lower == "outlook brief:":
            continue

        if "stuff that actually matters" in lower:
            output.append("Here's what actually matters so you don't get blindsided:")
            continue

        if "worth checking" in lower:
            output.append("\nProbably worth a quick look:")
            continue

        if "important notifications" in lower:
            output.append("\nFYI stuff:")
            continue

        if "skipped obvious noise" in lower:
            output.append("\nFiltered out the usual garbage.")
            continue

        if clean.startswith("-"):
            clean = clean.lstrip("-").strip()
            output.append(f"• {clean}")
            continue

        output.append(clean)

    return "\n".join(output)


# ---------------------------------------------------------------------------
# Discord events
# ---------------------------------------------------------------------------

@client.event
async def on_ready() -> None:
    """Log when the bot is online and register with the notifier."""
    log.info("Klaus is online as %s", client.user)
    print(f"Klaus is online as {client.user}")
    notifier.set_discord_client(client)


@client.event
async def on_message(message: discord.Message) -> None:
    """Handle incoming messages."""
    if message.author == client.user:
        return

    text = message.content.strip()

    if not text.lower().startswith("klaus"):
        return

    # Remove "klaus" prefix.
    user_query = text[5:].strip()

    intent_data = parse_intent(user_query)

    await message.channel.send(klaus_voice_intro(intent_data))

    # --- Outlook brief (original flow) ---
    if intent_data["intent"] == "outlook_brief":
        raw = run_outlook_brief(intent_data.get("date"))
        reply = klausify(raw)

        # Wire the notifier: send top-priority count after a brief.
        try:
            from klaus.workers.email import worker as email_worker

            count_str = email_worker.run("get_top_priority_count")
            top_count = int(count_str)
            if top_count > 0:
                notifier.notify(
                    title="Outlook Brief Complete",
                    message=f"You have {top_count} top-priority email(s).",
                    channels=["phone"],  # Don't DM — they're already in Discord.
                )
        except Exception:
            log.exception("Failed to send top-priority notification.")

        await message.channel.send(reply[:1900])
        return

    # --- Agentic goal (new flow) ---
    if intent_data["intent"] == "agentic_goal":
        try:
            from klaus.core.agent import KlausAgent

            agent = KlausAgent()
            result = agent.handle_goal(user_query)
            # Split long results across multiple messages.
            for i in range(0, len(result), 1900):
                await message.channel.send(result[i : i + 1900])
        except Exception as exc:
            log.exception("Agentic goal failed.")
            await message.channel.send(
                f"Ran into a problem:\n```{str(exc)[:1500]}```"
            )
        return

    await message.channel.send(
        "I didn't fully get that yet — try something like "
        "'check my outlook' or 'do <something>'."
    )


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    )

    client.run(DISCORD_TOKEN)
