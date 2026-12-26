from dataclasses import dataclass, field

import pytest

from handlers.group.handlers import (
    ParsedGroupCommand,
    check_group_admin,
    handle_bot_membership_changed,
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
async def test_bot_membership_lifecycle_tracks_only_status_transitions():
    class Membership:
        def __init__(self):
            self.calls = []

        async def mark_group_departed(self, chat_id):
            self.calls.append(("departed", chat_id))

        async def restore_group(self, chat_id):
            self.calls.append(("restored", chat_id))

        async def ensure_group(self, chat_id):
            self.calls.append(("ensured", chat_id))

    class Event:
        chat = type("Chat", (), {"id": 100, "type": "group"})()

        def __init__(self, old_status, new_status):
            self.old_chat_member = type("Member", (), {"status": old_status})()
            self.new_chat_member = type("Member", (), {"status": new_status})()

    membership = Membership()
    await handle_bot_membership_changed(
        Event("member", "kicked"), membership=membership
    )
    await handle_bot_membership_changed(
        Event("left", "administrator"), membership=membership
    )
    await handle_bot_membership_changed(
        Event("member", "administrator"), membership=membership
    )
    await handle_bot_membership_changed(
        Event("member", "left"), membership=membership
    )

    assert membership.calls == [
        ("departed", 100),
        ("restored", 100),
        ("ensured", 100),
        ("departed", 100),
    ]


@pytest.mark.asyncio
async def test_ordinary_group_member_departure_is_not_bot_lifecycle():
    from handlers.group.handlers import handle_left_chat_member

    class Membership:
        removed = []

        async def remove_user(self, chat_id, user_id):
            self.removed.append((chat_id, user_id))

    membership = Membership()
    message = type(
        "Message",
        (),
        {
            "chat": type("Chat", (), {"id": 100, "type": "group"})(),
            "left_chat_member": type(
                "Member", (), {"id": 42, "is_bot": False}
            )(),
        },
    )()

    await handle_left_chat_member(message, membership=membership)

    assert membership.removed == [(100, 42)]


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
