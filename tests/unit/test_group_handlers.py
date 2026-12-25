from dataclasses import dataclass, field

import pytest

from handlers.group.handlers import (
    ParsedGroupCommand,
    check_group_admin,
    parse_group_text,
)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("/zov reason", ParsedGroupCommand("convene", "reason")),
        ("/zov@bot reason", ParsedGroupCommand("convene", "reason")),
        ("/zovstop", ParsedGroupCommand("stop")),
        ("участники", ParsedGroupCommand("users")),
        ("зовстоп", ParsedGroupCommand("stop")),
        ("сбор встреча", ParsedGroupCommand("convene", "встреча")),
        ("зов встреча", ParsedGroupCommand("convene", "встреча")),
        ("zov meeting", ParsedGroupCommand("convene", "meeting")),
        ("/unzov", ParsedGroupCommand("mute")),
        ("/zovcommands", ParsedGroupCommand("commands")),
    ],
)
def test_parse_group_text_preserves_commands_and_reasons(text, expected):
    assert parse_group_text(text, bot_username="bot") == expected


@pytest.mark.parametrize("text", ["/zov@other reason", "hello"])
def test_parse_group_text_rejects_unrelated_messages(text):
    assert parse_group_text(text, bot_username="bot") is None


def test_parse_group_text_preserves_legacy_zov_prefix_matching():
    assert parse_group_text("zovusersx", bot_username="bot") == ParsedGroupCommand(
        "convene", "sersx"
    )


@pytest.mark.asyncio
async def test_admin_check_returns_status_and_does_not_swallow_telegram_errors():
    class Bot:
        async def get_chat_member(self, chat_id, user_id):
            return type("Member", (), {"status": "administrator"})()

    assert await check_group_admin(Bot(), 100, 42) is True

    class FailingBot:
        async def get_chat_member(self, chat_id, user_id):
            raise RuntimeError("network failure")

    with pytest.raises(RuntimeError, match="network failure"):
        await check_group_admin(FailingBot(), 100, 42)
