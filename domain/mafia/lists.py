import html
import re
from collections.abc import Mapping

from domain.mafia.models import ListItem, ListResult


REQUIRED_WORDS = (
    "мж",
    "мирный",
    "мир",
    "сч",
    "ком",
    "комис",
    "шериф",
    "док",
    "доктор",
    "маф",
    "мафия",
    "дон",
    "камик",
    "камикадзе",
    "серж",
    "сержант",
    "самоубийца",
    "суик",
    "маньяк",
    "маня",
    "комиссар",
    "защита",
    "щит",
    "били",
    "битая",
    "битый",
    "вылечил",
    "убить",
)
VICTIM_WORDS = ("защита", "щит", "били", "битая", "битый", "вылечил", "убить")
TRUE_MAFIA_ROLES = (
    "мж",
    "сч",
    "мир",
    "суик",
    "комис",
    "камик",
    "серж",
    "док",
    "маня",
    "дон",
    "маф",
    "бомж",
    "люба",
    "убийца",
    "мэр",
    "аферист",
    "маг",
    "стукач",
    "поджиг",
    "оборотень",
    "жур",
)
LIST_TEMPLATE = "• {name} — {role}"
TAG_CLEANER = re.compile(r"<[^>]+>")


def recognize_role(text: str) -> str | None:
    words = [re.sub(r"[^\w]", "", word).lower() for word in text.lower().split()]
    if not any(word in REQUIRED_WORDS for word in words):
        return None

    role = None
    for index, word in enumerate(words):
        if word == "мирный" and index + 1 < len(words) and words[index + 1] == "житель":
            role = "мж"
            break
        if word in VICTIM_WORDS:
            role = "битый"
            break
        if word in REQUIRED_WORDS:
            role = word
    return role


def update_automatic_roles(
    roles: Mapping[str, str],
    *,
    sender_name: str,
    message_text: str,
) -> tuple[dict[str, str], str | None]:
    updated = dict(roles)
    role = recognize_role(message_text)
    if role is not None:
        updated[html.escape(sender_name)] = role
    return updated, role


def build_automatic_preview(roles: Mapping[str, str]) -> str:
    lines = [
        f"• <i><b>{name}</b></i> — {role}"
        for name, role in roles.items()
    ]
    joined_lines = "\n".join(lines)
    return f"<blockquote>{joined_lines}</blockquote>"


def build_automatic_list_result(roles: Mapping[str, str]) -> ListResult:
    lines = [
        f"•<i><b>{name}</b></i> — {role}"
        for name, role in roles.items()
    ]
    raw_text = "\n".join(lines)
    html_text = f"<blockquote>{raw_text}</blockquote>"
    return ListResult(
        count=len(lines),
        raw=raw_text,
        html=html_text,
        copy_text=TAG_CLEANER.sub("", raw_text),
    )


def build_manual_list_item(name: str, role: str) -> ListItem:
    raw_text = LIST_TEMPLATE.format(name=name, role=role)
    safe_values = {
        "name": html.escape(name),
        "role": html.escape(role),
    }
    return ListItem(
        raw=raw_text,
        html=LIST_TEMPLATE.format(**safe_values),
    )


def build_manual_list_result(items: tuple[ListItem, ...]) -> ListResult:
    raw_text = "\n".join(item.raw for item in items)
    html_lines = "\n".join(item.html for item in items)
    return ListResult(
        count=len(items),
        raw=raw_text,
        html=f"<blockquote>{html_lines}</blockquote>",
        copy_text=raw_text,
    )


def build_manual_list_preview(items: tuple[ListItem, ...]) -> str:
    html_lines = "\n".join(item.html for item in items)
    return f"<blockquote>{html_lines}</blockquote>"
