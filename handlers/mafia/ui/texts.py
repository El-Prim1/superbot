REVEAL_START_TEXT = "<b>🦹 Вскрыться за...</b>\n\nВыбери роль:"
REVEAL_ROLE_SELECTION_TEXT = (
    "Выбрана роль: <b>{role_title}</b>\n\n"
    "• Перешли сообщение игрока {extra_text}"
    "• <b>ИЛИ</b> отправь сюда текстовый список всех игроков (1. Имя, 2. Имя...)"
)
REVEAL_DUMP_LOADED_TEXT = (
    "✅ Успешно загружено игроков: <b>{count}</b>.\n"
    "Теперь выбери нужного игрока на клавиатуре:"
)
REVEAL_INVALID_DUMP_TEXT = (
    "Не удалось распарсить список. Используй формат:\n1. Имя1\n2. Имя2"
)
REVEAL_NUMBER_RESULT_PREFIX = "Заготовка готова! Скопируй в 1 клик 👇\n\n"
REVEAL_FORWARDED_RESULT_PREFIX = "Заготовка готова! Скопируй в 1 тап 👇\n\n"
REVEAL_HOMELESS_FIRST_NUMBER_TEXT = (
    "К кому пришел: <b>{target}</b>\n\n"
    "Теперь выбери <b>кого ты там увидел</b> (второго игрока):"
)
REVEAL_HOMELESS_FIRST_FORWARD_TEXT = (
    "К кому пришел: <b>{target}</b>\n\n"
    "Теперь перешли сообщение того, <b>кого ты там увидел</b>:"
)
REVEAL_FORWARDED_BOT_NOTICE = (
    "Сообщения от ботов не используются для создания заготовки."
)
REVEAL_FORWARDED_NAME_UNKNOWN = "Не удалось определить имя из сообщения."
REVEAL_MISSING_FORWARD = (
    "Пожалуйста, перешли сообщение игрока или отправь список."
)
REVEAL_MISSING_ROLE = "Ошибка контекста. Выбери роль заново."
REVEAL_MISSING_ROLE_ALERT = "Ошибка: роль не выбрана."
REVEAL_TEMPLATE_CANDIDATE_TEXT = "Вариант #{number}:\n\n{result}"
REVEAL_TEMPLATE_SELECTED_ALERT = "Вариант выбран!"
MESSAGE_ACCESS_ERROR_ALERT = "Ошибка доступа к сообщению"

LISTS_START_TEXT = (
    "<b>📋 Сделать список</b>\n\n"
    "• Перешли сообщения людей, которые открылись, а я сделаю список\n"
    "• <b>ИЛИ</b> отправь сюда текстовый список всех игроков (1. Имя, 2. Имя...) "
    "и составь его сам\n"
    "• Как закончишь, нажми <b>✅ Готово</b>"
)
LISTS_DUMP_LOADED_TEXT = (
    "✅ Успешно загружено игроков: <b>{count}</b>\n"
    "Выбери игрока, которому присвоишь роль:"
)
LISTS_AUTOMATIC_PREVIEW_TEXT = (
    "📋 <b>Предпросмотр списка ({count}):</b>\n\n"
    "{preview}\n\n"
    "Перешли следующее сообщение или нажми <b>✅ Готово</b> "
    "для получения копируемого списка."
)
LISTS_AUTOMATIC_EMPTY_ALERT = "Вы еще не переслали ни одного сообщения с ролями!"
LISTS_AUTOMATIC_RESULT_COUNT = "✅ Игроков в списке: <b>{count}</b>\n\n"
LISTS_AUTOMATIC_COLLECT_AGAIN_TEXT = (
    "Список сформирован! Можешь пересылать сообщения для нового списка 😉\n\n"
    "Как закончишь, нажми <b>✅ Готово</b>"
)
LISTS_MANUAL_SELECTED_PLAYER_TEXT = "<i><b>{name}</b></i> является..."
LISTS_MANUAL_ROLE_PREVIEW_TEXT = (
    "✅ Накоплено ролей: <b>{count}</b>\n\n"
    "<b>Текущий список:</b>\n{preview}\n\n"
    "Выбери следующего игрока или нажми <b>✅ Готово</b>:"
)
LISTS_MANUAL_EMPTY_ALERT = "Список пуст! Сначала добавьте роли игрокам."
LISTS_MANUAL_READY_PREFIX = "Список готов! Скопируй в один клик 👇\n\n"
LISTS_MANUAL_READY_COMPLETE = (
    "Список отправлен! Можешь собрать новый или выбрать игроков заново:"
)
LISTS_MANUAL_RESET_TEXT = (
    "🔄 Список очищен. Выбери игрока для присвоения роли:"
)
LISTS_MANUAL_RESET_CALLBACK_ANSWER = "Список сброшен"
LISTS_PLAYER_NUMBER_REQUIRED_ALERT = "Сначала выбери номер игрока!"

ADVOCATE_START_TEXT = (
    "<b>🧑‍⚖️ Помощь Адвокату</b>\n\n"
    "Отправь мне <b>исходный список игроков (1. Имя, 2. Имя...)</b>"
)
ADVOCATE_INVALID_LIST_TEXT = (
    "⚠️ <b>Формат не распознан!</b>\n\n"
    "Список должен содержать строки строго формата:\n"
    "<code>1. Вася\n2. Кирилл\n3. Маша</code>\n\n"
    "Попробуй отправить список ещё раз."
)
ADVOCATE_VALID_LIST_HEADER = (
    "✅ <b>Список сохранен! Всего игроков: {count}</b>\n\n"
    "Теперь пересылай мне сообщения/логи бота.\n"
    "Я буду автоматически исключать задействованных людей.\n\n"
    "<b>Текущий список:</b>\n<code>{numbered_players}</code>"
)
ADVOCATE_RESET_TEXT = "🔄 Сессия сброшена. Отправь новый список игроков:"

AUTO_DELETE_EXEMPT_REPLY_TEXTS = (
    "❓ Что умеет бот?",
    "🏠 Главное меню",
)
