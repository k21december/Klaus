"""
Klaus Discord bot — chat interface for the personal assistant.

STATUS: functional

Preserves the original intent-parsing + Outlook brief flow and adds
a ``klaus do <goal>`` command that routes through the agentic harness.

Run it with:
    python -m klaus.discord_bot.bot

The module can be imported without DISCORD_TOKEN or OPENAI_API_KEY. Those
are required only when the bot process actually starts, and intent parsing
falls back to keywords when no OpenAI key is configured.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import subprocess
import sys
from pathlib import Path

import discord
from discord import app_commands
from openai import OpenAI

from klaus.core import notifier
from klaus.core.approvals import Approvals, timeout_s
from klaus.core.config import config
from klaus.core.context import current_user_id
from klaus.core.policy import PUBLIC_TOOLS, Workspace, load_workspace, policy_for

log = logging.getLogger(__name__)

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
_MONTHS = (
    "january",
    "february",
    "march",
    "april",
    "may",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
)

intents = discord.Intents.default()
intents.message_content = True
client = discord.Client(intents=intents)
tree = app_commands.CommandTree(client)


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
    cmd = [sys.executable, "outlook_worker/outlook_daily_brief.py"]
    if date:
        cmd += ["--date", date]

    result = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        cwd=_PROJECT_ROOT,
    )

    if result.returncode != 0:
        return f"Klaus tripped over Outlook:\n```{result.stderr[:1500]}```"

    return result.stdout.strip()


# ---------------------------------------------------------------------------
# AI intent parser (preserved from original)
# ---------------------------------------------------------------------------

def _ai_client() -> OpenAI | None:
    """Return an OpenAI client when a key is configured, else ``None``."""
    key = config.get("OPENAI_API_KEY")
    if not key:
        return None
    return OpenAI(api_key=key)


def keyword_intent(user_message: str) -> dict:
    """Classify a message without calling an LLM.

    Outlook briefs stay on the original path. Everything else, including
    messages that start with ``do``, is an agentic goal.
    """
    text = user_message.strip()
    lower = text.lower()
    date = None
    for month in _MONTHS:
        idx = lower.find(month)
        if idx == -1:
            continue
        tail = text[idx:].split()
        if len(tail) > 1 and re.match(r"\d", tail[1]):
            date = f"{tail[0]} {tail[1].strip(',.')}"
        else:
            date = tail[0]
        break

    outlookish = any(word in lower for word in ("outlook", "inbox")) or (
        "email" in lower and not any(word in lower for word in ("send", "compose", "write"))
    )
    if outlookish and not lower.startswith("do "):
        return {"intent": "outlook_brief", "date": date}
    if not text:
        return {"intent": "unknown", "date": None}
    return {"intent": "agentic_goal", "date": None}


def parse_intent(user_message: str) -> dict:
    """Use the LLM to classify the user's message into an intent.

    Falls back to :func:`keyword_intent` when no API key is configured or
    the request fails.

    Args:
        user_message: The raw user message (after stripping the "klaus" prefix).

    Returns:
        A dict with keys ``intent`` and ``date``.
    """
    client_ai = _ai_client()
    if client_ai is None:
        return keyword_intent(user_message)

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

    try:
        response = client_ai.chat.completions.create(
            model="gpt-4o-mini",
            messages=[{"role": "user", "content": prompt}],
            temperature=0.1,
        )
        return json.loads(response.choices[0].message.content or "{}")
    except (json.JSONDecodeError, IndexError, AttributeError, OSError, RuntimeError):
        log.warning("Intent parser failed; using keywords.")
        return keyword_intent(user_message)
    except Exception:
        log.exception("Intent parser failed; using keywords.")
        return keyword_intent(user_message)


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

ERROR_REPLY = "Sorry, something went wrong on my side. The details are in the bot log."
OWNER_ONLY_REPLY = "Outlook and other host tools are only available to the owner of this Klaus."


def is_discord_owner(author_id: object) -> bool:
    """Exact match of the author's id against ``DISCORD_OWNER_ID``.

    Unset means nobody on Discord is the owner, so a bot invited to a shared
    server never hands out the operator's inbox by default.
    """
    owner_id = (config.get("DISCORD_OWNER_ID") or "").strip()
    return bool(owner_id) and str(author_id) == owner_id


class ApprovalView(discord.ui.View):
    """Approve/Deny buttons under an ``approval_required`` message.

    Only ``DISCORD_OWNER_ID`` may press them; anyone else gets an ephemeral
    refusal and the request stays pending. The decision goes through the
    same ``Approvals.decide`` as the web endpoint, so the first one wins.
    """

    def __init__(self, approvals: Approvals, approval_id: str, timeout: float) -> None:
        super().__init__(timeout=timeout)
        self.approvals = approvals
        self.approval_id = approval_id

    async def _decide(self, interaction: discord.Interaction, approved: bool) -> None:
        if not is_discord_owner(interaction.user.id):
            await interaction.response.send_message(
                "Only the owner of this Klaus can approve or deny.", ephemeral=True)
            return
        changed = self.approvals.decide(
            self.approval_id, approved, f"discord:{interaction.user.id}")
        verdict = "Approved" if approved else "Denied"
        await interaction.response.send_message(
            verdict if changed else "Already decided or timed out.")
        self.stop()

    @discord.ui.button(label="Approve", style=discord.ButtonStyle.success)
    async def approve(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        await self._decide(interaction, True)

    @discord.ui.button(label="Deny", style=discord.ButtonStyle.danger)
    async def deny(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        await self._decide(interaction, False)


_approvals: Approvals | None = None


def approvals() -> Approvals:
    """One broker per bot process, on the same SQLite file as the web app."""
    global _approvals
    if _approvals is None:
        from klaus.core.history import TaskHistory

        _approvals = Approvals(TaskHistory())
    return _approvals


def discord_approver(message: discord.Message, loop: asyncio.AbstractEventLoop):
    """Approver for a run in a worker thread: post the buttons on the loop, then block."""
    broker = approvals()
    guild = getattr(message, "guild", None)

    def post(request: dict) -> None:
        text = (f"Approval needed ({request['reason']}): "
                f"{request['worker']}.{request['action']} {json.dumps(request['args'])[:500]}")

        async def send() -> None:  # a View must be built on the event loop
            await message.channel.send(text, view=ApprovalView(broker, request["id"], timeout_s()))

        asyncio.run_coroutine_threadsafe(send(), loop).result(30)

    return broker.approver(workspace=str(guild.id) if guild else "dm", on_pending=post)


@client.event
async def on_ready() -> None:
    """Log when the bot is online and register with the notifier."""
    log.info("Klaus is online as %s", client.user)
    print(f"Klaus is online as {client.user}")
    notifier.set_discord_client(client)
    try:
        await tree.sync()  # registers /klaus setup with Discord
    except discord.DiscordException:
        log.exception("Could not sync slash commands.")


def message_workspace(message: discord.Message) -> Workspace:
    """The workspace for this message: the guild id, or "dm" outside a guild."""
    from klaus.core.history import TaskHistory

    guild = getattr(message, "guild", None)
    return load_workspace(str(guild.id) if guild else "dm", TaskHistory())


def discord_policy(message: discord.Message, owner: bool, workspace: Workspace | None = None):
    """Tool policy for this message in its workspace."""
    return policy_for(owner, workspace or message_workspace(message))


def workspace_agent(workspace: Workspace):
    """A KlausAgent and Budget for this workspace: its planner model and limits,
    falling back to the deployment defaults when the config leaves them empty."""
    from dataclasses import replace

    from klaus.core.agent import Budget, KlausAgent

    agent = KlausAgent(model=workspace.planner_model) if workspace.planner_model else KlausAgent()
    if not workspace.budgets:
        return agent, None
    limits = {k: (int(v) if k != "max_usd" else float(v)) for k, v in workspace.budgets.items()}
    return agent, replace(Budget.from_env(), **limits)


# ---------------------------------------------------------------------------
# /klaus setup: per-server onboarding
# ---------------------------------------------------------------------------

def can_configure(user_id: object, workspace: Workspace) -> bool:
    """The Klaus operator (DISCORD_OWNER_ID) or the workspace owner it named.
    Being workspace owner lets you change this config; it never grants host tools."""
    return is_discord_owner(user_id) or (
        bool(workspace.owner_id) and str(user_id) == workspace.owner_id)


def setup_workspace(
    guild_id: str,
    user_id: str,
    *,
    owner_id: str | None = None,
    model: str | None = None,
    max_usd: float | None = None,
    max_steps: int | None = None,
    allow: str | None = None,
    history=None,
) -> str:
    """Create or update this server's workspace config and describe it.

    Starts from the stored config (or the file default, i.e. today's
    behaviour) and changes only the options given. Raises ``PermissionError``
    when the caller may not configure it and ``ValueError`` for bad options.
    """
    from klaus.core.history import TaskHistory

    history = history or TaskHistory()
    current = load_workspace(guild_id, history)
    if not can_configure(user_id, current):
        raise PermissionError("Only the owner of this Klaus can run /klaus setup.")
    cfg = current.to_config()
    cfg["owner_id"] = str(owner_id or current.owner_id or user_id)
    if model:
        cfg["planner_model"] = model.strip()
    budgets = dict(cfg["budgets"])
    if max_usd is not None:
        budgets["max_usd"] = max_usd
    if max_steps is not None:
        budgets["max_steps"] = max_steps
    cfg["budgets"] = budgets
    if allow is not None:
        cfg["allow"] = sorted({a.strip() for a in allow.split(",") if a.strip()})
    workspace = Workspace.from_config(guild_id, cfg)  # validates before storing
    history.set_workspace_config(guild_id, workspace.to_config(), f"discord:{user_id}")
    return describe_workspace(workspace)


def describe_workspace(ws: Workspace) -> str:
    member_tools = sorted(
        [f"{w}.*" if acts is None else f"{w}.{a}" for w, acts in PUBLIC_TOOLS.items()
         for a in (acts or [None])] + list(ws.allow))
    budgets = ", ".join(f"{k}={v}" for k, v in sorted(ws.budgets.items())) or "deployment default"
    return "\n".join([
        f"Klaus is set up for this server (workspace {ws.name}).",
        f"Workspace owner: <@{ws.owner_id}>",
        f"Planner model: {ws.planner_model or 'deployment default'}",
        f"Budgets per goal: {budgets}",
        f"Owner scopes: {', '.join(sorted(ws.owner_scopes))}",
        f"Member scopes: {', '.join(sorted(ws.member_scopes))}",
        f"Members can use: {', '.join(member_tools)}",
        f"Denied here: {', '.join(sorted(ws.deny)) or 'nothing extra'}",
        "Host tools (email, web, notion, ubereats, jobs, agenda) stay with the Klaus owner.",
    ])


klaus_commands = app_commands.Group(name="klaus", description="Klaus workspace commands")


@klaus_commands.command(name="setup", description="Create or update Klaus's config for this server")
@app_commands.describe(
    model="Planner model for this server (e.g. gpt-4o-mini)",
    max_usd="Max model spend per goal, in USD",
    max_steps="Max tool steps per goal",
    allow="Extra tools for members, comma-separated worker.action or worker.*",
    owner="Who may change this config later (default: you)",
)
async def setup_command(
    interaction: discord.Interaction,
    model: str | None = None,
    max_usd: float | None = None,
    max_steps: int | None = None,
    allow: str | None = None,
    owner: discord.User | None = None,
) -> None:
    if interaction.guild is None:
        await interaction.response.send_message("Run /klaus setup inside a server.", ephemeral=True)
        return
    try:
        reply = await asyncio.to_thread(
            setup_workspace, str(interaction.guild.id), str(interaction.user.id),
            owner_id=str(owner.id) if owner else None, model=model, max_usd=max_usd,
            max_steps=max_steps, allow=allow)
    except PermissionError as exc:
        reply = str(exc)
    except ValueError as exc:
        reply = f"Setup failed: {exc}"
    await interaction.response.send_message(reply, ephemeral=True)


tree.add_command(klaus_commands)


@client.event
async def on_message(message: discord.Message) -> None:
    """Handle incoming messages."""
    # Ignore every bot, including ourselves, so two bots can't loop on each other.
    if message.author.bot or message.author == client.user:
        return

    text = message.content.strip()

    if not text.lower().startswith("klaus"):
        return

    # Remove "klaus" prefix.
    user_query = text[5:].strip()

    intent_data = parse_intent(user_query)
    owner = is_discord_owner(message.author.id)

    # --- Outlook brief (original flow), owner only ---
    if intent_data["intent"] == "outlook_brief" and not owner:
        await message.channel.send(OWNER_ONLY_REPLY)
        return

    await message.channel.send(klaus_voice_intro(intent_data))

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
            workspace = message_workspace(message)
            agent, budget = workspace_agent(workspace)
            # Non-owners keep their own notes instead of reading the owner's.
            token = current_user_id.set("local" if owner else f"discord:{message.author.id}")
            try:
                # In a thread, so the event loop stays free to deliver button clicks
                # while an approval blocks the run.
                result = await asyncio.to_thread(
                    agent.handle_goal, user_query,
                    tool_policy=discord_policy(message, owner, workspace), budget=budget,
                    approver=discord_approver(message, asyncio.get_running_loop()))
            finally:
                current_user_id.reset(token)
            # Split long results across multiple messages.
            for i in range(0, len(result), 1900):
                await message.channel.send(result[i : i + 1900])
        except Exception:
            # Full error goes to the log only; exception text can hold paths or secrets.
            log.exception("Agentic goal failed.")
            await message.channel.send(ERROR_REPLY)
        return

    await message.channel.send(
        "I didn't fully get that yet — try something like "
        "'check my outlook' or 'do <something>'."
    )


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main() -> None:
    """Start the Discord bot, or exit with a clear message if it is unconfigured."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    )
    token = config.get("DISCORD_TOKEN")
    if not token:
        # SystemExit(str) prints one line to stderr and exits 1, no traceback.
        raise SystemExit(
            "DISCORD_TOKEN is not set; add it to .env (the web console does not need it)."
        )
    if not config.get("OPENAI_API_KEY"):
        log.warning(
            "OPENAI_API_KEY is not set. Intent parsing will use keywords "
            "and the agent will use the offline demo planner."
        )
    client.run(token)


if __name__ == "__main__":
    main()
