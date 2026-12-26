import re

from domain.mafia.models import ParsedPlayerDump


DUMP_PATTERN = re.compile(r"(\d{1,2})\s*[\.\)\-:]\s*@?([^\n\r]+)")
MIN_PLAYER_NUMBER = 1
MAX_PLAYER_NUMBER = 30


def parse_player_dump(text: str) -> ParsedPlayerDump:
    matches = DUMP_PATTERN.findall(text)
    players: dict[int, str] = {}
    for raw_number, raw_name in matches:
        number = int(raw_number)
        if MIN_PLAYER_NUMBER <= number <= MAX_PLAYER_NUMBER:
            players[number] = raw_name.strip()
    return ParsedPlayerDump(matched=bool(matches), players=tuple(players.items()))
