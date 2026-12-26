import html
import re
import unicodedata
from collections.abc import Sequence

from domain.mafia.models import AdvocateSummary


STRICT_PLAYER_PATTERN = re.compile(r"^\d+\.\s*(.+)$")
EMPTY_PLAYERS_TEXT = "Список игроков пуст! Нажмите кнопку сброса."


def parse_initial_players(raw_text: str) -> tuple[str, ...]:
    if not raw_text:
        return ()

    players = []
    for line in raw_text.splitlines():
        match = STRICT_PLAYER_PATTERN.match(line.strip())
        if match:
            player_name = match.group(1).strip()
            if player_name:
                players.append(player_name)
    return tuple(players)


def normalize_text(text: str) -> str:
    if not text:
        return ""

    normalized = unicodedata.normalize("NFKD", text)
    cleaned_chars = [
        char for char in normalized if unicodedata.category(char) != "Mn"
    ]
    normalized = "".join(cleaned_chars).lower()
    cleaned = re.sub(
        r"[!\"#$%&'()*+,\-./:;<=>?@\[\\\]^_`{|}~]",
        "",
        normalized,
    )
    return " ".join(cleaned.split())


def filter_players_by_log(
    current_players: Sequence[str],
    log_text: str,
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    normalized_log = normalize_text(log_text)
    raw_log_lower = log_text.lower()
    remaining_players = []
    excluded_players = []

    for player in current_players:
        if "@" in player:
            username_match = re.search(r"@\w+", player)
            if username_match:
                clean_username = normalize_text(username_match.group(0)[1:])
                if clean_username and clean_username in normalized_log:
                    excluded_players.append(player)
                    continue

        normalized_player = normalize_text(player)
        if normalized_player:
            pattern = (
                r"(?:^|\s)"
                + re.escape(normalized_player)
                + r"(?:$|\s)"
            )
            if re.search(pattern, normalized_log):
                excluded_players.append(player)
                continue

        if player.lower() in raw_log_lower:
            excluded_players.append(player)
            continue

        remaining_players.append(player)

    return tuple(remaining_players), tuple(excluded_players)


def build_advocate_summary(
    current_players: Sequence[str],
    all_excluded: Sequence[str],
) -> AdvocateSummary:
    players = tuple(current_players)
    excluded = tuple(dict.fromkeys(all_excluded))
    if players:
        raw_list = "\n".join(
            f"{index}. {player}" for index, player in enumerate(players, start=1)
        )
        display_list = html.escape(raw_list)
        text = (
            f"❌ <b>Всего исключено ({len(excluded)}):</b> "
            f"{', '.join(html.escape(player) for player in excluded)}\n\n"
            f"🎯 <b>Возможных мафиози ({len(players)}):</b>\n"
            f"<code>{display_list}</code>"
        )
        return AdvocateSummary(
            kind="summary",
            players=players,
            excluded=excluded,
            text=text,
        )

    text = (
        f"❌ <b>Исключены все игроки! ({len(excluded)})</b>\n\n"
        f"Выбыли: {', '.join(html.escape(player) for player in excluded)}"
    )
    return AdvocateSummary(
        kind="summary",
        players=players,
        excluded=excluded,
        text=text,
    )
