from dataclasses import dataclass
from typing import Literal

from domain.mafia.models import ForwardOrigin, RevealText
from domain.mafia.player_dump import parse_player_dump
from domain.mafia.reveal import (
    build_reveal_templates,
    resolve_forward_sender,
)


DumpInputStatus = Literal["valid", "invalid_dump"]
ForwardInputStatus = Literal[
    "player_dump",
    "invalid_dump",
    "missing_origin",
    "bot_sender",
    "unknown_sender",
    "target",
]


@dataclass(frozen=True, slots=True)
class RevealDumpInput:
    status: DumpInputStatus
    players: tuple[tuple[int, str], ...]


@dataclass(frozen=True, slots=True)
class RevealForwardInput:
    status: ForwardInputStatus
    players: tuple[tuple[int, str], ...] = ()
    sender_name: str | None = None


@dataclass(frozen=True, slots=True)
class RevealTargetOutput:
    texts: tuple[RevealText, ...]
    awaiting_second_target: bool


class RevealService:
    def parse_player_input(self, text: str) -> RevealDumpInput:
        parsed = parse_player_dump(text)
        if not parsed.is_valid:
            return RevealDumpInput(status="invalid_dump", players=())
        return RevealDumpInput(status="valid", players=parsed.players)

    def process_forwarded_input(
        self,
        text: str | None,
        caption: str | None,
        origin: ForwardOrigin | None,
    ) -> RevealForwardInput:
        content = text or caption or ""
        parsed = parse_player_dump(content)
        if parsed.matched:
            if not parsed.is_valid:
                return RevealForwardInput(status="invalid_dump")
            return RevealForwardInput(
                status="player_dump",
                players=parsed.players,
            )

        sender = resolve_forward_sender(origin)
        if sender is None:
            return RevealForwardInput(status="missing_origin")
        if sender.is_bot:
            return RevealForwardInput(status="bot_sender")
        if not sender.name:
            return RevealForwardInput(status="unknown_sender")
        return RevealForwardInput(
            status="target",
            sender_name=sender.name,
        )

    def build_target_output(
        self,
        role_key: str,
        target: str,
        *,
        first_target: str | None = None,
    ) -> RevealTargetOutput:
        texts = build_reveal_templates(
            role_key,
            target,
            first_target=first_target,
        )
        return RevealTargetOutput(
            texts=texts,
            awaiting_second_target=role_key == "homeless" and not first_target,
        )
