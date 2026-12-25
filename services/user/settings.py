import html
from datetime import datetime
from zoneinfo import ZoneInfo
from dataclasses import dataclass

from services.mute.service import MuteService
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest, TelegramNotFound

from services.user.ports import (
    GlobalMuteSchedulerPort,
    UserMutePinRepositoryPort,
    UserSettingsRepositoryPort,
    UserTelegramReadPort,
)


MODE_NAMES = {
    "both": "Везде",
    "dm_only": "Только ЛС",
    "chat_only": "Только в чате",
}
SETTINGS_TEXT = "Настройки\n\nПока здесь доступны только режимы чатов."
HELP_CONTACT_TEXT = (
    "Нашли ошибку? Есть идея? Пишите разработчику: @sk1nheady. "
    "Постараюсь ответить как можно скорее."
)
PRIVATE_COMMANDS_TEXT = (
    "Команды в личных сообщениях:\n"
    "/start — главное меню\n"
    "/menu — главное меню\n"
    "/zovsettings — настройки\n"
    "/unzov_all — не звать меня нигде 1 час\n"
    "/zovcommands — этот список\n\n"
)
GLOBAL_MUTE_CONFIRMATION_TEXT = "Глобальный мьют установлен на 1 час."


@dataclass(frozen=True, slots=True)
class UserSettingsService:
    repository: UserSettingsRepositoryPort
    telegram: UserTelegramReadPort
    mute: MuteService
    pin_repository: UserMutePinRepositoryPort | None = None
    scheduler: GlobalMuteSchedulerPort | None = None

    async def register_dm_user(self, user_id: int) -> None:
        await self.repository.add_dm_user(user_id)

    async def get_user_chats(self, user_id: int) -> list[dict]:
        result = []
        for chat in await self.repository.get_user_chats(user_id):
            item = dict(chat)
            item["title"] = await self.telegram.get_chat_title(int(item["chat_id"]))
            result.append(item)
        return result

    async def remove_departed_chats(self, user_id: int) -> None:
        for chat in await self.repository.get_user_chats(user_id):
            chat_id = int(chat["chat_id"])
            status = await self.telegram.get_member_status(chat_id, user_id)
            if status in {"left", "kicked"}:
                await self.repository.remove_user(chat_id, user_id)

    async def set_mode(self, user_id: int, chat_id: int, mode: str) -> bool:
        if mode not in MODE_NAMES:
            return False
        chats = await self.get_user_chats(user_id)
        if not any(int(chat["chat_id"]) == chat_id for chat in chats):
            return False
        await self.repository.set_user_mode(chat_id, user_id, mode)
        return True

    async def set_per_chat_mute(self, user_id: int, chat_id: int) -> int:
        return await self.mute.set_per_chat_mute(chat_id, user_id)

    async def set_global_mute(self, user_id: int) -> int:
        muted_until = await self.mute.set_global_mute(user_id)
        if self.pin_repository is None or self.scheduler is None:
            return muted_until

        sent = await self.telegram.send_message(
            user_id,
            GLOBAL_MUTE_CONFIRMATION_TEXT,
        )
        message_id = int(getattr(sent, "message_id"))
        previous_pin = await self.pin_repository.get_global_mute_pin(user_id)
        await self.telegram.pin_chat_message(
            user_id,
            message_id,
            disable_notification=True,
        )

        try:
            operation_id = await self.pin_repository.create_global_mute_unpin_operation_for_user(
                user_id,
                user_id,
                message_id,
                muted_until,
            )
        except Exception:
            try:
                await self.telegram.unpin_chat_message(user_id, message_id)
            except Exception:
                # Keep the previous durable record when compensation cannot finish.
                pass
            raise

        try:
            self.scheduler.schedule_global_mute_unpin(
                operation_id,
                muted_until,
            )
        except Exception:
            # The durable pin row is restored by scheduler startup.
            raise

        if previous_pin and int(previous_pin["message_id"]) != message_id:
            try:
                await self.telegram.unpin_chat_message(
                    int(previous_pin["chat_id"]),
                    int(previous_pin["message_id"]),
                )
            except TelegramAPIError:
                pass
        return muted_until

    async def clear_global_mute(self, user_id: int) -> None:
        await self.mute.clear_global_mute(user_id)
        if self.pin_repository is not None:
            pin = await self.pin_repository.get_global_mute_pin(user_id)
            if pin:
                operation_id = str(pin.get("operation_id", ""))
                try:
                    await self.telegram.unpin_chat_message(
                        int(pin["chat_id"]),
                        int(pin["message_id"]),
                    )
                except (TelegramBadRequest, TelegramNotFound):
                    pass
                except TelegramAPIError:
                    return
                except Exception:
                    return
                removed = await self.pin_repository.delete_pending_global_mute_unpin_operation(
                    operation_id
                )
                if removed:
                    if self.scheduler is not None:
                        self.scheduler.cancel_global_mute_unpin(operation_id)
                    return
                # An operation already claimed by the scheduler retains its lease
                # and durable state; its completion owns cleanup of the pointer.


def build_main_menu_text() -> str:
    return (
        "Привет! Я ZovBot 👋\n"
        "Я собираю людей в группах, чтобы никто не пропускал сбор.\n\n"
        "Что я умею:\n\n"
        "📣 Созыв в группе — админ пишет Сбор + причина, я зову всех по 5 человек\n\n"
        "💌 Дубль в ЛС — если ты нажал /start, сбор придет и сюда\n\n"
        "⚙️ Режимы на каждый чат — Везде, Только ЛС, Только в чате\n\n"
        "🔕 Не звать 1 час — ставишь паузу, я тебя не трогаю\n\n"
        "Настрой, где тебя звать, кнопками ниже 👇"
    )


def build_chats_menu_text(chats: list[dict], page: int = 0) -> str:
    if not chats:
        return "У тебя пока нет чатов."
    total_pages = max(1, (len(chats) + 4) // 5)
    page = max(0, min(page, total_pages - 1))
    text = "Выбери чат, чтобы настроить его:"
    if total_pages > 1:
        text += f"\n\nСтраница {page + 1} из {total_pages}"
    return text


def chat_settings_text(chat: dict, note: str | None = None) -> str:
    text = f"{chat['title']}: {MODE_NAMES.get(chat['mode'], 'Везде')}"
    return f"{text}\n{note}" if note else text


def settings_display_text(chats: list[dict]) -> str | None:
    if not chats:
        return None
    lines = ["Твои настройки:"]
    for chat in chats:
        title = html.escape(str(chat["title"]))
        mode = MODE_NAMES.get(chat["mode"], "Везде")
        lines.append(f"<blockquote>• {title} — {mode}</blockquote>")
    return "\n".join(lines)


def build_settings_reminder_text(
    chats: list[dict],
    *,
    now: int,
    timezone: str = "UTC",
) -> str | None:
    if not chats:
        return None
    current_zone = ZoneInfo(timezone)
    lines = ["РўРІРѕРё РЅР°СЃС‚СЂРѕР№РєРё:"]
    for chat in chats:
        title = html.escape(str(chat["title"]))
        mode = MODE_NAMES.get(chat["mode"], "Р’РµР·РґРµ")
        line = f"<blockquote>вЂў {title} вЂ” {mode}</blockquote>"
        muted_until = int(chat.get("muted_until", 0))
        if muted_until > now:
            muted_time = datetime.fromtimestamp(
                muted_until,
                tz=current_zone,
            ).strftime("%H:%M")
            line += f", РѕС‚РєР»СЋС‡РµРЅРѕ РґРѕ {muted_time}"
        lines.append(line)
    return "\n".join(lines)
