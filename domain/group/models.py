from dataclasses import dataclass
from typing import Literal


UserMode = Literal["both", "dm_only", "chat_only"]
_USER_MODES = frozenset(("both", "dm_only", "chat_only"))


@dataclass(frozen=True, slots=True)
class ConveneUser:
    user_id: int
    username: str | None
    first_name: str | None
    mode: UserMode
    is_muted: bool
    dm_allowed: bool

    def __post_init__(self) -> None:
        if self.mode not in _USER_MODES:
            raise ValueError(f"Unsupported Convene user mode: {self.mode!r}")


@dataclass(frozen=True, slots=True)
class ConveneSnapshot:
    chat_id: int
    users: tuple[ConveneUser, ...]


@dataclass(frozen=True, slots=True)
class ConveneRecipients:
    group_users: tuple[ConveneUser, ...]
    dm_users: tuple[ConveneUser, ...]
