import json
from pathlib import Path

import pytest
from aiogram import types

from domain.mafia.advocate import EMPTY_PLAYERS_TEXT
from handlers.mafia.ui import texts
from handlers.mafia.ui.keyboards import (
    build_keyboard_for_true_mafia,
    get_advocate_menu_kb,
    get_advocate_reset_keyboard,
    get_advocate_start_keyboard,
    get_copy_keyboard,
    get_dump_menu_keyboard,
    get_lists_collect_keyboard,
    get_number_keyboard,
    get_reveal_role_keyboard,
    get_template_selection_keyboard,
    make_reply_buttons,
)
from handlers.mafia.ui.navigation import (
    BACK_CALLBACK,
    BACK_TEXT,
    HOME_CALLBACK,
    HOME_TEXT,
    add_back_button,
)


@pytest.fixture(scope="module")
def contract() -> dict:
    path = (
        Path(__file__).resolve().parents[1]
        / "fixtures"
        / "mafia_behavior_contract.json"
    )
    return json.loads(path.read_text(encoding="utf-8"))


def inline_rows(markup: types.InlineKeyboardMarkup) -> list[list[tuple[str, str | None]]]:
    return [
        [(button.text, button.callback_data) for button in row]
        for row in markup.inline_keyboard
    ]


def test_reveal_texts_match_contract_exactly(contract):
    expected = contract["reveal"]["golden_texts"]
    actual = {
        "start": texts.REVEAL_START_TEXT,
        "role_selection": texts.REVEAL_ROLE_SELECTION_TEXT,
        "dump_loaded": texts.REVEAL_DUMP_LOADED_TEXT,
        "invalid_dump": texts.REVEAL_INVALID_DUMP_TEXT,
        "selected_number_result_prefix": texts.REVEAL_NUMBER_RESULT_PREFIX,
        "forwarded_result_prefix": texts.REVEAL_FORWARDED_RESULT_PREFIX,
        "homeless_first_number": texts.REVEAL_HOMELESS_FIRST_NUMBER_TEXT,
        "homeless_first_forward": texts.REVEAL_HOMELESS_FIRST_FORWARD_TEXT,
        "forwarded_bot_notice": texts.REVEAL_FORWARDED_BOT_NOTICE,
        "forwarded_name_unknown": texts.REVEAL_FORWARDED_NAME_UNKNOWN,
        "missing_forward": texts.REVEAL_MISSING_FORWARD,
        "missing_role": texts.REVEAL_MISSING_ROLE,
        "missing_role_alert": texts.REVEAL_MISSING_ROLE_ALERT,
    }

    assert actual == expected
    assert texts.REVEAL_TEMPLATE_CANDIDATE_TEXT == "Вариант #{number}:\n\n{result}"
    assert texts.REVEAL_TEMPLATE_SELECTED_ALERT == "Вариант выбран!"
    assert texts.MESSAGE_ACCESS_ERROR_ALERT == "Ошибка доступа к сообщению"


def test_lists_texts_match_contract_exactly(contract):
    expected = contract["lists"]["golden_texts"]
    actual = {
        "automatic_preview": texts.LISTS_AUTOMATIC_PREVIEW_TEXT,
        "automatic_empty_alert": texts.LISTS_AUTOMATIC_EMPTY_ALERT,
        "automatic_collect_again": texts.LISTS_AUTOMATIC_COLLECT_AGAIN_TEXT,
        "manual_selected_player": texts.LISTS_MANUAL_SELECTED_PLAYER_TEXT,
        "manual_role_preview": texts.LISTS_MANUAL_ROLE_PREVIEW_TEXT,
        "manual_empty_alert": texts.LISTS_MANUAL_EMPTY_ALERT,
        "manual_ready_prefix": texts.LISTS_MANUAL_READY_PREFIX,
        "manual_ready_complete": texts.LISTS_MANUAL_READY_COMPLETE,
        "manual_reset": texts.LISTS_MANUAL_RESET_TEXT,
        "manual_reset_callback_answer": texts.LISTS_MANUAL_RESET_CALLBACK_ANSWER,
    }

    assert texts.LISTS_START_TEXT == contract["lists"]["start_text"]
    assert actual == expected
    assert texts.LISTS_DUMP_LOADED_TEXT == (
        "✅ Успешно загружено игроков: <b>{count}</b>\n"
        "Выбери игрока, которому присвоишь роль:"
    )
    assert texts.LISTS_AUTOMATIC_RESULT_COUNT == (
        "✅ Игроков в списке: <b>{count}</b>\n\n"
    )
    assert texts.LISTS_PLAYER_NUMBER_REQUIRED_ALERT == "Сначала выбери номер игрока!"
    assert texts.MESSAGE_ACCESS_ERROR_ALERT == "Ошибка доступа к сообщению"


def test_advocate_prompt_texts_match_contract_without_copying_domain_results(contract):
    expected = contract["advocate"]["golden_texts"]
    actual = {
        "start": texts.ADVOCATE_START_TEXT,
        "invalid_list": texts.ADVOCATE_INVALID_LIST_TEXT,
        "valid_list_header": texts.ADVOCATE_VALID_LIST_HEADER,
        "reset": texts.ADVOCATE_RESET_TEXT,
    }

    assert {key: expected[key] for key in actual} == actual
    assert EMPTY_PLAYERS_TEXT == expected["empty_players"]


def test_reveal_role_and_number_keyboards_match_contract(contract):
    role_keyboard = get_reveal_role_keyboard()
    role_screen = contract["reveal"]["role_selection_screen"]
    assert isinstance(role_keyboard, types.InlineKeyboardMarkup)
    assert inline_rows(role_keyboard) == [
        [(button_text, callback_data) for button_text, callback_data in row]
        for row in role_screen["rows"]
    ]
    assert len(role_keyboard.inline_keyboard) == 3

    number_contract = contract["reveal"]["number_keyboard"]
    number_keyboard = get_number_keyboard({1: "Алиса", 30: "Zoe"})
    assert isinstance(number_keyboard, types.InlineKeyboardMarkup)
    assert len(number_keyboard.inline_keyboard) == number_contract["rows"]
    assert [len(row) for row in number_keyboard.inline_keyboard] == (
        number_contract["buttons_per_row"]
    )
    buttons = [button for row in number_keyboard.inline_keyboard for button in row]
    assert len(buttons) == 30
    assert (buttons[0].text, buttons[0].callback_data) == (
        number_contract["label_with_name"],
        "num:1",
    )
    assert (buttons[-1].text, buttons[-1].callback_data) == ("30. Zoe", "num:30")
    assert buttons[1].text == "2"
    assert get_number_keyboard({1: "AliceName"}).inline_keyboard[0][0].text == (
        "1. AliceNa"
    )


def test_lists_keyboards_preserve_roles_and_dump_layout(contract):
    role_keyboard = build_keyboard_for_true_mafia()
    role_contract = contract["lists"]
    assert isinstance(role_keyboard, types.InlineKeyboardMarkup)
    assert [len(row) for row in role_keyboard.inline_keyboard] == (
        role_contract["manual_role_keyboard_row_sizes"]
    )
    assert [
        (button.text, button.callback_data)
        for row in role_keyboard.inline_keyboard
        for button in row
    ] == [
        (role, f"select_role:{role}")
        for role in role_contract["manual_roles"]
    ]

    dump_keyboard = get_dump_menu_keyboard({1: "Алиса", 30: "Zoe"})
    assert isinstance(dump_keyboard, types.InlineKeyboardMarkup)
    assert [len(row) for row in dump_keyboard.inline_keyboard] == (
        role_contract["player_and_action_keyboard_row_sizes"]
    )
    flat_buttons = [
        button for row in dump_keyboard.inline_keyboard for button in row
    ]
    assert [(button.text, button.callback_data) for button in flat_buttons[:30]] == [
        (str(number) if number not in (1, 30) else (
            "1. Алиса" if number == 1 else "30. Zoe"
        ), f"num:{number}")
        for number in range(1, 31)
    ]
    assert inline_rows(dump_keyboard)[-2:] == [
        [("✅ Готово", "dump_list_ready"), ("🔄 Сбросить", "dump_list_reset")],
        [(BACK_TEXT, BACK_CALLBACK)],
    ]

    collect_keyboard = get_lists_collect_keyboard()
    assert inline_rows(collect_keyboard) == [
        [("✅ Готово", "list_ready")],
        [(BACK_TEXT, BACK_CALLBACK)],
    ]


def test_advocate_and_copy_keyboards_preserve_labels_callbacks_and_rows(contract):
    advocate_callbacks = contract["advocate"]["callbacks"]
    advocate_keyboard = get_advocate_menu_kb()
    assert inline_rows(advocate_keyboard) == [
        [("🔄 Сбросить / Новая игра", advocate_callbacks["reset"])],
        [(BACK_TEXT, advocate_callbacks["back"])],
    ]
    assert inline_rows(get_advocate_start_keyboard()) == [
        [(BACK_TEXT, advocate_callbacks["back"])]
    ]
    assert inline_rows(get_advocate_reset_keyboard()) == [
        [(HOME_TEXT, HOME_CALLBACK)]
    ]

    copy_keyboard = get_copy_keyboard("copy payload")
    assert isinstance(copy_keyboard, types.InlineKeyboardMarkup)
    assert inline_rows(copy_keyboard) == [
        [("📋 Скопировать текст", None)],
        [(HOME_TEXT, HOME_CALLBACK)],
    ]
    assert copy_keyboard.inline_keyboard[0][0].copy_text == types.CopyTextButton(
        text="copy payload"
    )
    copy_contract = contract["lists"]["copy_keyboard"]
    assert copy_contract[0][0] == ["📋 Скопировать текст", "copy_text payload"]
    assert copy_contract[1][0] == [HOME_TEXT, HOME_CALLBACK]

    candidate = get_template_selection_keyboard(0, "candidate")
    assert [len(row) for row in candidate.inline_keyboard] == [1, 1, 1]
    assert inline_rows(candidate) == [
        [("📋 Скопировать текст", None)],
        [(HOME_TEXT, HOME_CALLBACK)],
        [("✅ Оставить этот вариант", "select_tmpl:0")],
    ]
    assert candidate.inline_keyboard[0][0].copy_text == types.CopyTextButton(
        text="candidate"
    )


def test_reply_keyboard_helper_matches_contract_shape(contract):
    menu = contract["ui_fsm"]
    reply_keyboard = make_reply_buttons(
        menu["reply_menu_buttons"],
        sizes=tuple(menu["reply_menu_row_sizes"]),
    )

    assert isinstance(reply_keyboard, types.ReplyKeyboardMarkup)
    assert [
        [button.text for button in row]
        for row in reply_keyboard.keyboard
    ] == [menu["reply_menu_buttons"]]
    assert reply_keyboard.resize_keyboard is True


def test_back_navigation_appends_once_without_mutating_input():
    original = types.InlineKeyboardMarkup(
        inline_keyboard=[
            [types.InlineKeyboardButton(text="Continue", callback_data="next")]
        ]
    )

    result = add_back_button(original)
    repeated = add_back_button(result)

    assert inline_rows(original) == [[("Continue", "next")]]
    assert inline_rows(result) == [
        [("Continue", "next")],
        [(BACK_TEXT, BACK_CALLBACK)],
    ]
    assert inline_rows(repeated) == inline_rows(result)
    assert inline_rows(add_back_button(None)) == [[(BACK_TEXT, BACK_CALLBACK)]]
