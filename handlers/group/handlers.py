import logging
from dataclasses import dataclass

from aiogram import Bot, F, Router
from aiogram.types import Message

from services.group.orchestration import ConveneOrchestrator
from services.group.ports import GroupMembershipPort
from services.mute.service import MuteService


logger = logging.getLogger(__name__)
GROUP_CHAT_TYPES = {"group", "supergroup"}
COMMANDS_TEXT = (
    "Команды в группах:\n"
    "/zov — начать созыв. Пример: /zov встреча в 20:00\n"
    "/zovstop — остановить созыв\n"
    "/zovusers — узнать количество участников в чате\n"
    "/unzov — не звать меня 1 час в этом чате\n"
    "/zovcommands — этот список\n\n"
    "Текстовые команды в группах работают так же, как команды со слэшем:\n"
    "Сбор/зов — начать созыв. Пример: Сбор встреча в 20:00\n"
    "Zovstop/зовстоп — остановить созыв\n"
    "Участники — узнать количество участников в чате"
)
WELCOME_TEXT = (
    "Привет! Я — Zazyvala. Я собираю всех, кто пишет в чат, "
    "и могу позвать их командой администратора. Команды: /zov — собрать всех, "
    "/zovstop — остановить сбор, /zovusers — сколько нас, "
    "/unzov — не звать меня в течение 1 часа. Настройки и вызов через личные сообщения "
    "— в переписке со мной: напиши мне /start"
)


@dataclass(frozen=True, slots=True)
class ParsedGroupCommand:
    action: str
    reason: str | None = None


def parse_group_text(
    raw_text: str | None,
    *,
    bot_username: str | None = None,
) -> ParsedGroupCommand | None:
    text = (raw_text or "").strip()
    if not text:
        return None

    if text.startswith("/"):
        parts = text.split(maxsplit=1)
        command = parts[0][1:]
        if "@" in command:
            command, mentioned = command.split("@", 1)
            if bot_username and mentioned.lower() != bot_username.lower():
                return None
        reason = parts[1].strip() if len(parts) > 1 else None
        return _command_from_name(command.lower(), reason)

    lowered = text.lower()
    if lowered == "участники":
        return ParsedGroupCommand("users")
    if lowered in {"зовстоп", "zovstop"}:
        return ParsedGroupCommand("stop")
    if lowered in {"сбор", "зов", "zov"}:
        return ParsedGroupCommand("convene")
    if lowered.startswith("сбор"):
        return ParsedGroupCommand("convene", text[len("сбор") + 1 :].strip() or None)
    if lowered.startswith("зов"):
        return ParsedGroupCommand("convene", text[4:].strip() or None)
    if lowered.startswith("zov"):
        return ParsedGroupCommand("convene", text[4:].strip() or None)
    return None


def _command_from_name(command: str, reason: str | None) -> ParsedGroupCommand | None:
    actions = {
        "zov": "convene",
        "zovstop": "stop",
        "zovusers": "users",
        "unzov": "mute",
        "zovcommands": "commands",
    }
    action = actions.get(command)
    return ParsedGroupCommand(action, reason) if action else None


async def check_group_admin(bot: Bot, chat_id: int, user_id: int) -> bool:
    """Return only an actual permission result; Telegram failures propagate."""
    member = await bot.get_chat_member(chat_id, user_id)
    return member.status in {"administrator", "creator"}


async def handle_group_message(
    message: Message,
    bot: Bot,
    *,
    orchestrator: ConveneOrchestrator,
    mute: MuteService,
    membership: GroupMembershipPort,
    bot_username: str | None = None,
) -> None:
    if not is_group_message(message) or not message.from_user:
        return
    if message.from_user.is_bot:
        return

    chat_id = message.chat.id
    user = message.from_user
    await membership.ensure_group(chat_id)
    await mute.clear_per_chat_mute(chat_id, user.id)
    await membership.add_or_update_user(
        chat_id,
        user.id,
        user.username,
        user.first_name or str(user.id),
    )

    command = parse_group_text(message.text, bot_username=bot_username)
    if command is None:
        return
    await _dispatch_command(
        message,
        bot,
        command,
        orchestrator=orchestrator,
        mute=mute,
        membership=membership,
    )


async def _dispatch_command(
    message: Message,
    bot: Bot,
    command: ParsedGroupCommand,
    *,
    orchestrator: ConveneOrchestrator,
    mute: MuteService,
    membership: GroupMembershipPort,
) -> None:
    chat_id = message.chat.id
    user_id = message.from_user.id
    if command.action in {"convene", "stop"}:
        if not await check_group_admin(bot, chat_id, user_id):
            await message.answer("Созыв доступен только администраторам и владельцу чата")
            return

    if command.action == "convene":
        result = await orchestrator.run_convene(
            chat_id,
            message.chat.title or str(chat_id),
            command.reason,
        )
        if result.start.status == "cooldown":
            await message.answer(
                f"Подождите, следующий созыв доступен через {result.start.remaining} секунд"
            )
        elif result.start.status == "already_active":
            await message.answer("Созыв уже проводится.")
    elif command.action == "stop":
        result = await orchestrator.stop_convene(chat_id)
        if result == "inactive":
            await message.answer("В данный момент созыв не проводится.")
        elif result == "already_stopped":
            await message.answer("Созыв уже остановлен.")
    elif command.action == "users":
        count = await membership.get_user_count(chat_id)
        await message.answer(f"Участников в базе этой группы: {count}")
    elif command.action == "mute":
        await mute.set_per_chat_mute(chat_id, user_id)
        await message.answer(
            "Ладно, не буду звать тебя в течение часа. Написал сообщение — вернёшься пораньше."
        )
    elif command.action == "commands":
        await message.answer(COMMANDS_TEXT)


async def handle_new_chat_members(
    message: Message,
    bot: Bot,
    *,
    membership: GroupMembershipPort,
) -> None:
    if not is_group_message(message):
        return
    await membership.ensure_group(message.chat.id)
    for member in message.new_chat_members or []:
        if member.is_bot:
            me = await bot.get_me()
            if member.id == me.id:
                await message.answer(WELCOME_TEXT, disable_web_page_preview=True)
            continue
        await membership.add_or_update_user(
            message.chat.id,
            member.id,
            member.username,
            member.first_name or str(member.id),
        )


async def handle_chat_migration(
    message: Message,
    *,
    membership: GroupMembershipPort,
) -> None:
    if not is_group_message(message):
        return
    if message.migrate_to_chat_id is not None:
        await membership.migrate_chat_id(message.chat.id, message.migrate_to_chat_id)
    elif message.migrate_from_chat_id is not None:
        await membership.migrate_chat_id(message.migrate_from_chat_id, message.chat.id)


async def handle_bot_membership_changed(
    event,
    *,
    membership: GroupMembershipPort,
) -> None:
    if event.chat.type not in GROUP_CHAT_TYPES:
        return
    old_status = event.old_chat_member.status
    new_status = event.new_chat_member.status
    active_statuses = {"member", "administrator", "restricted"}
    absent_statuses = {"left", "kicked"}
    if old_status in active_statuses and new_status in absent_statuses:
        await membership.mark_group_departed(event.chat.id)
    elif old_status in absent_statuses and new_status in active_statuses:
        await membership.restore_group(event.chat.id)
    elif new_status in active_statuses:
        await membership.ensure_group(event.chat.id)
    elif new_status in absent_statuses:
        logger.info("Bot left group %s; retaining data for retention cleanup", event.chat.id)


async def handle_left_chat_member(
    message: Message,
    *,
    membership: GroupMembershipPort,
) -> None:
    if not is_group_message(message):
        return
    member = message.left_chat_member
    if member and not member.is_bot:
        await membership.remove_user(message.chat.id, member.id)


def is_group_message(message: Message) -> bool:
    return message.chat.type in GROUP_CHAT_TYPES


def create_group_router(
    *,
    orchestrator: ConveneOrchestrator,
    mute: MuteService,
    membership: GroupMembershipPort,
    bot_username: str | None = None,
) -> Router:
    router = Router(name="group")

    @router.message(F.chat.type.in_(GROUP_CHAT_TYPES), F.new_chat_members)
    async def new_members(message: Message, bot: Bot) -> None:
        await handle_new_chat_members(message, bot, membership=membership)

    @router.message(F.chat.type.in_(GROUP_CHAT_TYPES), F.migrate_to_chat_id)
    async def migrate_to(message: Message) -> None:
        await handle_chat_migration(message, membership=membership)

    @router.message(F.chat.type.in_(GROUP_CHAT_TYPES), F.migrate_from_chat_id)
    async def migrate_from(message: Message) -> None:
        await handle_chat_migration(message, membership=membership)

    @router.my_chat_member(F.chat.type.in_(GROUP_CHAT_TYPES))
    async def membership_changed(event) -> None:
        await handle_bot_membership_changed(event, membership=membership)

    @router.message(F.chat.type.in_(GROUP_CHAT_TYPES), F.left_chat_member)
    async def left_member(message: Message) -> None:
        await handle_left_chat_member(message, membership=membership)

    @router.message(F.chat.type.in_(GROUP_CHAT_TYPES))
    async def group_message(message: Message, bot: Bot) -> None:
        await handle_group_message(
            message,
            bot,
            orchestrator=orchestrator,
            mute=mute,
            membership=membership,
            bot_username=bot_username,
        )

    return router
