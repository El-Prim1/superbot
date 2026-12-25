from infrastructure.telegram.keyboards import (
    back_to_menu_keyboard,
    chat_detail_keyboard,
    chats_menu_keyboard,
    convene_dm_keyboard,
    global_mute_confirmation_keyboard,
    main_menu_keyboard,
    settings_keyboard,
    settings_placeholder_keyboard,
)


def rows(keyboard):
    return [
        [(button.text, button.callback_data) for button in row]
        for row in keyboard.inline_keyboard
    ]


def test_main_and_navigation_keyboards_preserve_source_layout():
    assert rows(main_menu_keyboard()) == [
        [("📋 Мои чаты и режимы", "menu:chats")],
        [("😴 Глобальный мьют", "menu:mute")],
        [("⚙️ Настройки", "menu:settings")],
        [("❓ Помощь", "menu:help")],
    ]
    assert rows(back_to_menu_keyboard()) == [[("⬅️ Назад в меню", "menu:back")]]
    assert rows(settings_placeholder_keyboard()) == [
        [("Мои чаты и режимы", "menu:chats")],
        [("⬅️ Назад в меню", "menu:back")],
    ]


def test_chat_detail_keyboard_preserves_modes_and_navigation():
    assert rows(chat_detail_keyboard(123)) == [
        [("Везде", "menu:mode:both:123")],
        [("Только в личных сообщениях", "menu:mode:dm_only:123")],
        [("Только в чате", "menu:mode:chat_only:123")],
        [("Не звать здесь 1 час", "menu:mute_chat:123")],
        [("⬅️ Назад к списку чатов", "menu:chats")],
        [("⬅️ Назад в меню", "menu:back")],
    ]


def test_chats_menu_paginates_five_chats_and_preserves_controls():
    chats = [
        {"chat_id": index, "title": f"Chat {index}", "mode": "both"}
        for index in range(1, 7)
    ]

    assert rows(chats_menu_keyboard(chats, page=0)) == [
        [("Chat 1 — Везде", "menu:chat:1")],
        [("Chat 2 — Везде", "menu:chat:2")],
        [("Chat 3 — Везде", "menu:chat:3")],
        [("Chat 4 — Везде", "menu:chat:4")],
        [("Chat 5 — Везде", "menu:chat:5")],
        [("Вперёд ➡️", "menu:page:1")],
        [("😴 Не звать меня 1 час", "menu:mute")],
        [("⚙️ Настройки", "menu:settings")],
        [("❓ Помощь", "menu:help")],
    ]
    assert rows(chats_menu_keyboard(chats, page=1))[0] == [
        ("Chat 6 — Везде", "menu:chat:6")
    ]
    assert rows(chats_menu_keyboard(chats, page=1))[1] == [
        ("⬅️ Назад", "menu:page:0")
    ]


def test_settings_keyboards_preserve_mode_callbacks_and_global_mute():
    chats = [{"chat_id": 123, "mode": "both"}]

    assert rows(settings_keyboard(chats, include_back=True)) == [
        [
            ("Везде", "mode:both:123"),
            ("Только в личных сообщениях", "mode:dm_only:123"),
            ("Только в чате", "mode:chat_only:123"),
        ],
        [("😴 Не звать нигде 1 час", "global_mute")],
        [("⬅️ Назад в меню", "menu:back")],
    ]
    assert rows(global_mute_confirmation_keyboard()) == [
        [("Да, поставить паузу на 1 час", "menu:mute_yes")],
        [("Нет, назад", "menu:back")],
    ]


def test_convene_dm_keyboard_callback_contract_is_unchanged():
    assert rows(convene_dm_keyboard(456)) == [
        [
            ("🔕 Только в личных сообщениях", "mode:dm_only:456"),
            ("💬 Только в чате", "mode:chat_only:456"),
        ],
        [("😴 Не звать 1 час", "mute:1h:456")],
    ]
