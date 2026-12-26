from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from domain.mafia.lists import (
    build_automatic_list_result,
    build_automatic_preview,
    build_manual_list_item,
    build_manual_list_preview,
    build_manual_list_result,
    update_automatic_roles,
)
from domain.mafia.models import ForwardOrigin, ListItem, ListResult
from domain.mafia.player_dump import parse_player_dump
from domain.mafia.reveal import resolve_forward_sender


ListsInputKind = Literal["ignored", "invalid_dump", "manual_dump", "automatic"]
ManualRoleStatus = Literal["missing_player", "added"]


@dataclass(frozen=True, slots=True)
class ListsInputResult:
    kind: ListsInputKind
    players: tuple[tuple[int, str], ...] = ()
    roles: tuple[tuple[str, str], ...] = ()
    recognized_role: str | None = None
    preview: str | None = None

    def roles_as_dict(self) -> dict[str, str]:
        return dict(self.roles)


@dataclass(frozen=True, slots=True)
class ManualRoleResult:
    status: ManualRoleStatus
    items: tuple[ListItem, ...]
    preview: str | None = None


class ListsService:
    def process_input(
        self,
        text: str | None,
        origin: ForwardOrigin | None,
        current_roles: Mapping[str, str],
    ) -> ListsInputResult:
        if not text:
            return ListsInputResult(kind="ignored")

        parsed = parse_player_dump(text)
        if parsed.matched:
            if not parsed.is_valid:
                return ListsInputResult(kind="invalid_dump")
            return ListsInputResult(
                kind="manual_dump",
                players=parsed.players,
            )

        sender = resolve_forward_sender(origin)
        if sender is None or sender.is_bot or not sender.name:
            return ListsInputResult(kind="ignored")

        updated_roles, recognized_role = update_automatic_roles(
            current_roles,
            sender_name=sender.name,
            message_text=text,
        )
        return ListsInputResult(
            kind="automatic",
            roles=tuple(updated_roles.items()),
            recognized_role=recognized_role,
            preview=build_automatic_preview(updated_roles),
        )

    def add_manual_role(
        self,
        items: Sequence[ListItem],
        selected_player_name: str | None,
        role: str,
    ) -> ManualRoleResult:
        if not selected_player_name:
            return ManualRoleResult(
                status="missing_player",
                items=tuple(items),
            )
        updated_items = tuple(items) + (
            build_manual_list_item(selected_player_name, role),
        )
        return ManualRoleResult(
            status="added",
            items=updated_items,
            preview=build_manual_list_preview(updated_items),
        )

    def finish_automatic_list(
        self,
        roles: Mapping[str, str],
    ) -> ListResult | None:
        if not roles:
            return None
        return build_automatic_list_result(roles)

    def finish_manual_list(
        self,
        items: Sequence[ListItem],
    ) -> ListResult | None:
        if not items:
            return None
        return build_manual_list_result(tuple(items))
