from dataclasses import FrozenInstanceError

import pytest

from domain.group.convene import (
    build_convene_text,
    chunk_recipients,
    create_snapshot,
    format_mention,
    select_recipients,
)
from domain.group.models import ConveneUser


def user(
    user_id: int,
    *,
    mode: str = "both",
    muted: bool = False,
    dm_allowed: bool = True,
    username: str | None = None,
    first_name: str | None = "User",
) -> ConveneUser:
    return ConveneUser(
        user_id=user_id,
        username=username,
        first_name=first_name,
        mode=mode,
        is_muted=muted,
        dm_allowed=dm_allowed,
    )


def test_convene_models_are_frozen_and_validate_mode():
    participant = user(1)

    with pytest.raises(FrozenInstanceError):
        participant.mode = "dm_only"

    with pytest.raises(ValueError):
        user(2, mode="unsupported")


def test_select_recipients_applies_modes_mute_and_dm_allowlist_in_order():
    both = user(1)
    dm_only = user(2, mode="dm_only")
    chat_only = user(3, mode="chat_only")
    muted = user(4, muted=True)
    not_allowed = user(5, dm_allowed=False)

    recipients = select_recipients((both, dm_only, chat_only, muted, not_allowed))

    assert recipients.group_users == (both, chat_only, not_allowed)
    assert recipients.dm_users == (both, dm_only)


def test_select_recipients_empty_snapshot_is_empty():
    assert select_recipients(()).group_users == ()
    assert select_recipients(()).dm_users == ()


def test_create_snapshot_copies_order_and_is_not_changed_by_source_container():
    original = [user(1), user(2)]
    snapshot = create_snapshot(100, original)
    original.append(user(3))

    assert snapshot.chat_id == 100
    assert snapshot.users == (original[0], original[1])
    assert isinstance(snapshot.users, tuple)


def test_chunk_recipients_preserves_order_and_size():
    users = tuple(user(number) for number in range(1, 13))

    chunks = chunk_recipients(users, chunk_size=5)

    assert tuple(len(chunk) for chunk in chunks) == (5, 5, 2)
    assert tuple(item.user_id for chunk in chunks for item in chunk) == tuple(
        range(1, 13)
    )


def test_chunk_recipients_handles_empty_and_rejects_nonpositive_size():
    assert chunk_recipients(()) == ()
    with pytest.raises(ValueError):
        chunk_recipients((user(1),), 0)
    with pytest.raises(ValueError):
        chunk_recipients((user(1),), -1)


def test_format_mention_escapes_username_and_uses_fallback_name():
    assert format_mention(user(1, username="alice")) == "@alice"
    assert format_mention(user(2, username="<alice>")) == "@&lt;alice&gt;"
    assert (
        format_mention(user(3, first_name=None))
        == '<a href="tg://user?id=3">Пользователь</a>'
    )


def test_format_mention_escapes_first_name_in_link():
    participant = user(1, first_name='<Admin & "test">')

    assert (
        format_mention(participant)
        == '<a href="tg://user?id=1">&lt;Admin &amp; &quot;test&quot;&gt;</a>'
    )


def test_build_convene_text_escapes_reason_and_preserves_user_order():
    participants = (
        user(2, username="second"),
        user(1, first_name="First"),
    )

    text = build_convene_text('<reason> & details', participants)

    assert text == (
        "&lt;reason&gt; &amp; details\n"
        '@second <a href="tg://user?id=1">First</a>'
    )


def test_build_convene_text_omits_blank_reason_and_handles_empty_users():
    participant = user(1, username="alice")

    assert build_convene_text("   ", (participant,)) == "@alice"
    assert build_convene_text(None, ()) == ""
