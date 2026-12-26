import json
from pathlib import Path

import pytest

from domain.mafia.advocate import (
    build_advocate_summary,
    filter_players_by_log,
    normalize_text,
    parse_initial_players,
)
from domain.mafia.lists import (
    TRUE_MAFIA_ROLES,
    build_automatic_list_result,
    build_manual_list_item,
    build_manual_list_result,
    recognize_role,
)
from domain.mafia.models import ForwardOrigin, ListItem
from domain.mafia.player_dump import parse_player_dump
from domain.mafia.reveal import ROLE_NAMES
from services.mafia.lists import ListsService
from services.mafia.reveal import RevealService


@pytest.fixture(scope="module")
def contract() -> dict:
    path = Path(__file__).resolve().parents[1] / "fixtures" / "mafia_behavior_contract.json"
    return json.loads(path.read_text(encoding="utf-8"))


def test_player_dump_matches_reveal_and_lists_contract(contract):
    reveal_service = RevealService()
    lists_service = ListsService()

    for case in contract["reveal"]["player_dump_cases"]:
        parsed = parse_player_dump(case["input"])
        expected = case["handler_parser_expected"]
        assert parsed.as_dict() == {int(number): name for number, name in expected.items()}
        outcome = reveal_service.parse_player_input(case["input"])
        assert outcome.status == ("valid" if expected else "invalid_dump")

    for case in contract["lists"]["player_dump_cases"]:
        parsed = parse_player_dump(case["input"])
        expected = case["expected"]
        assert parsed.as_dict() == {int(number): name for number, name in expected.items()}
        outcome = lists_service.process_input(
            case["input"],
            ForwardOrigin(kind="user", sender_first_name="Forwarder"),
            {},
        )
        if not parsed.matched:
            assert outcome.kind == "automatic"
        elif not parsed.is_valid:
            assert outcome.kind == "invalid_dump"
        else:
            assert outcome.kind == "manual_dump"


def test_player_dump_accepts_every_player_number_from_one_through_thirty():
    text = "\n".join(f"{number}. Player{number}" for number in range(1, 31))
    parsed = parse_player_dump(text)

    assert parsed.is_valid
    assert tuple(number for number, _ in parsed.players) == tuple(range(1, 31))


def test_reveal_template_outputs_match_golden_texts_and_escape_html(contract):
    service = RevealService()
    outputs = contract["reveal"]["template_outputs_for_target_Алиса"]
    assert ROLE_NAMES == contract["reveal"]["role_names"]

    for role_key in ("sherif", "mistress", "doctor"):
        result = service.build_target_output(role_key, "Алиса")
        expected = outputs[role_key]
        if isinstance(expected, dict):
            expected = [expected]
        assert [{"raw": item.raw, "html": item.html} for item in result.texts] == expected

    homeless = service.build_target_output(
        "homeless",
        "Борис",
        first_target="Алиса",
    )
    expected_homeless = outputs["homeless"]
    assert len(homeless.texts) == 1
    assert homeless.texts[0].raw == expected_homeless["raw"]
    assert homeless.texts[0].html == expected_homeless["html"]
    assert homeless.awaiting_second_target is False
    assert service.build_target_output("homeless", "Борис").texts == ()

    escaping = contract["reveal"]["html_escaping_case"]
    escaped = service.build_target_output("sherif", escaping["target"]).texts[0]
    assert escaped.raw == escaping["expected_raw"]
    assert escaped.html == escaping["expected_html"]


@pytest.mark.parametrize(
    ("origin", "expected_name", "expected_status"),
    [
        (ForwardOrigin(kind="user", sender_first_name="Alice"), "Alice", "target"),
        (ForwardOrigin(kind="user", sender_is_bot=True), None, "bot_sender"),
        (ForwardOrigin(kind="hidden_user", hidden_sender_name="Hidden"), "Hidden", "target"),
        (ForwardOrigin(kind="channel", chat_title="Channel"), "Channel", "target"),
        (ForwardOrigin(kind="chat"), "Аноним", "target"),
        (ForwardOrigin(kind="user"), None, "unknown_sender"),
        (None, None, "missing_origin"),
    ],
)
def test_reveal_forward_origins_and_caption_only_input(origin, expected_name, expected_status):
    result = RevealService().process_forwarded_input(
        text=None,
        caption="Пересланная подпись",
        origin=origin,
    )

    assert result.status == expected_status
    assert result.sender_name == expected_name


def test_reveal_forward_dump_precedes_origin_and_empty_matched_dump_is_invalid():
    service = RevealService()
    origin = ForwardOrigin(kind="user", sender_first_name="Forwarder")

    parsed = service.process_forwarded_input("1. Alice", None, origin)
    invalid = service.process_forwarded_input("31. Too many", None, origin)

    assert parsed.status == "player_dump"
    assert parsed.players == ((1, "Alice"),)
    assert invalid.status == "invalid_dump"


def test_lists_automatic_roles_match_contract(contract):
    for case in contract["lists"]["automatic_role_cases"]:
        assert recognize_role(case["message_text"]) == case["expected_role"]

    service = ListsService()
    ignored = service.process_input("мирный житель", None, {})
    roleless = service.process_input(
        "обычный текст",
        ForwardOrigin(kind="user", sender_first_name="Alice"),
        {},
    )
    assert ignored.kind == "ignored"
    assert roleless.kind == "automatic"
    assert roleless.recognized_role is None
    automatic = service.process_input(
        "мирный житель",
        ForwardOrigin(kind="user", sender_first_name="Alice"),
        {},
    )
    assert automatic.roles == (("Alice", "мж"),)
    assert automatic.preview == "<blockquote>• <i><b>Alice</b></i> — мж</blockquote>"


def test_lists_manual_role_html_and_completion(contract):
    assert list(TRUE_MAFIA_ROLES) == contract["lists"]["manual_roles"]
    case = contract["lists"]["manual_item_html_case"]
    item = build_manual_list_item(case["name"], case["role"])
    assert item.raw == case["expected_raw"]
    assert item.html == case["expected_html"]

    service = ListsService()
    added = service.add_manual_role((), case["name"], case["role"])
    assert added.status == "added"
    assert added.items == (item,)
    assert service.finish_manual_list(added.items) == build_manual_list_result((item,))
    assert service.add_manual_role((), None, case["role"]).status == "missing_player"
    assert service.finish_automatic_list({}) is None


def test_lists_automatic_and_manual_results_preserve_order_and_copy_text():
    roles = {"Alice": "мж", "Bob": "мафия"}
    automatic = build_automatic_list_result(roles)
    items = (
        ListItem(raw="• Alice — мж", html="• Alice — мж"),
        ListItem(raw="• Bob — мафия", html="• Bob — мафия"),
    )
    manual = build_manual_list_result(items)

    assert automatic.count == 2
    assert automatic.raw.index("Alice") < automatic.raw.index("Bob")
    assert automatic.copy_text == "•Alice — мж\n•Bob — мафия"
    assert manual.count == 2
    assert manual.raw == "• Alice — мж\n• Bob — мафия"


def test_advocate_initial_parser_matches_contract(contract):
    for case in contract["advocate"]["strict_input_cases"]:
        assert list(parse_initial_players(case["input"])) == case["expected_players"]


def test_advocate_normalization_filtering_and_edge_cases_match_contract(contract):
    advocate = contract["advocate"]
    normalization = advocate["normalization_cases"][0]
    assert normalize_text(normalization["input"]) == normalization["expected"]

    case = advocate["filter_case"]
    remaining, excluded = filter_players_by_log(case["players"], case["log"])
    assert list(remaining) == case["expected_remaining"]
    assert list(excluded) == case["expected_excluded"]

    for edge in advocate["filter_edge_cases"]:
        remaining, excluded = filter_players_by_log(edge["players"], edge["log"])
        assert list(remaining) == edge["expected_remaining"]
        assert list(excluded) == edge["expected_excluded"]


def test_advocate_summary_text_matches_contract_goldens(contract):
    goldens = contract["advocate"]["golden_texts"]
    remaining = build_advocate_summary(("Bob",), ("Alice",))
    all_excluded = build_advocate_summary((), ("Alice", "Bob"))

    assert remaining.text == goldens["some_remaining"].format(
        excluded_count=1,
        excluded="Alice",
        remaining_count=1,
        numbered_players="1. Bob",
    )
    assert all_excluded.text == goldens["all_excluded"].format(
        count=2,
        names="Alice, Bob",
    )
