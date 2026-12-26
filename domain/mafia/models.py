from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True, slots=True)
class ParsedPlayerDump:
    matched: bool
    players: tuple[tuple[int, str], ...]

    @property
    def is_valid(self) -> bool:
        return bool(self.players)

    def as_dict(self) -> dict[int, str]:
        return dict(self.players)


@dataclass(frozen=True, slots=True)
class ForwardOrigin:
    kind: str
    sender_first_name: str | None = None
    sender_is_bot: bool = False
    hidden_sender_name: str | None = None
    chat_title: str | None = None
    author_signature: str | None = None


@dataclass(frozen=True, slots=True)
class ForwardedSender:
    name: str | None
    is_bot: bool = False


@dataclass(frozen=True, slots=True)
class RevealText:
    raw: str
    html: str


@dataclass(frozen=True, slots=True)
class ListItem:
    raw: str
    html: str


@dataclass(frozen=True, slots=True)
class ListResult:
    count: int
    raw: str
    html: str
    copy_text: str


@dataclass(frozen=True, slots=True)
class AdvocateSummary:
    kind: Literal["summary", "empty"]
    players: tuple[str, ...]
    excluded: tuple[str, ...]
    text: str
