import html

from domain.group.models import ConveneRecipients, ConveneSnapshot, ConveneUser


def select_recipients(
    users: tuple[ConveneUser, ...],
) -> ConveneRecipients:
    group_users = tuple(
        user for user in users if not user.is_muted and user.mode != "dm_only"
    )
    dm_users = tuple(
        user
        for user in users
        if not user.is_muted
        and user.mode != "chat_only"
        and user.dm_allowed
    )
    return ConveneRecipients(group_users=group_users, dm_users=dm_users)


def create_snapshot(
    chat_id: int,
    users: tuple[ConveneUser, ...],
) -> ConveneSnapshot:
    return ConveneSnapshot(chat_id=chat_id, users=tuple(users))


def chunk_recipients(
    users: tuple[ConveneUser, ...],
    chunk_size: int = 5,
) -> tuple[tuple[ConveneUser, ...], ...]:
    if chunk_size <= 0:
        raise ValueError("chunk_size must be positive")
    return tuple(
        users[start : start + chunk_size]
        for start in range(0, len(users), chunk_size)
    )


def format_mention(user: ConveneUser) -> str:
    if user.username:
        return f"@{html.escape(user.username)}"

    name = html.escape(user.first_name or "Пользователь")
    return f'<a href="tg://user?id={user.user_id}">{name}</a>'


def build_convene_text(
    reason: str | None,
    users: tuple[ConveneUser, ...],
) -> str:
    mentions_text = " ".join(format_mention(user) for user in users)
    safe_reason = html.escape(reason) if reason and reason.strip() else None
    if safe_reason:
        return f"{safe_reason}\n{mentions_text}"
    return mentions_text
