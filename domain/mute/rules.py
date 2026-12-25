def is_user_muted(
    *,
    per_chat_muted_until: int,
    global_muted_until: int,
    global_exempted: bool,
    now: int,
) -> bool:
    """Apply ZovBot's per-chat and global mute rules for one group."""
    per_chat_active = per_chat_muted_until > now
    global_active = global_muted_until > now and not global_exempted
    return per_chat_active or global_active
