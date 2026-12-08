"""Discord intent parsing without a network call."""

from klaus.discord_bot.bot import keyword_intent, parse_intent


def test_keyword_outlook_and_goals() -> None:
    brief = keyword_intent("check my outlook on april 27")
    assert brief["intent"] == "outlook_brief"
    assert brief["date"] == "april 27"
    assert keyword_intent("what emails do I have")["intent"] == "outlook_brief"
    assert keyword_intent("do send an email to sam")["intent"] == "agentic_goal"
    assert keyword_intent("send an email to sam")["intent"] == "agentic_goal"
    assert keyword_intent("")["intent"] == "unknown"


def test_parse_intent_uses_keywords_when_client_missing(monkeypatch) -> None:
    monkeypatch.setattr("klaus.discord_bot.bot._ai_client", lambda: None)
    parsed = parse_intent("check my inbox")
    assert parsed["intent"] == "outlook_brief"
