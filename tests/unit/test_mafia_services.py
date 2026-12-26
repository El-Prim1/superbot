import asyncio
from dataclasses import dataclass, field

import pytest

from domain.mafia.advocate import EMPTY_PLAYERS_TEXT
from domain.mafia.models import AdvocateSummary, ForwardOrigin
from services.mafia.advocate import (
    BATCH_DEBOUNCE_DELAY,
    AdvocateService,
)
from services.mafia.lists import ListsService
from services.mafia.ports import AdvocateSession, AdvocateSessionKey
from services.mafia.reveal import RevealService


@dataclass
class MemoryAdvocateSessions:
    values: dict[AdvocateSessionKey, AdvocateSession] = field(default_factory=dict)

    async def get_session(self, session_key):
        return self.values.get(session_key)

    async def save_session(self, session_key, session):
        self.values[session_key] = session


@dataclass
class RecordingAdvocateResponses:
    values: list[tuple[AdvocateSessionKey, AdvocateSummary]] = field(default_factory=list)

    async def publish(self, session_key, summary):
        self.values.append((session_key, summary))


class GatedSleep:
    def __init__(self):
        self.delays: list[float] = []
        self.first_started = asyncio.Event()
        self.second_started = asyncio.Event()
        self.release = asyncio.Event()

    async def __call__(self, delay: float) -> None:
        self.delays.append(delay)
        if len(self.delays) == 1:
            self.first_started.set()
        elif len(self.delays) == 2:
            self.second_started.set()
        await self.release.wait()


@pytest.fixture
def advocate_parts():
    sessions = MemoryAdvocateSessions()
    responses = RecordingAdvocateResponses()
    key = AdvocateSessionKey(
        bot_id=7,
        chat_id=-100,
        user_id=10,
        thread_id=4,
    )
    return sessions, responses, key


def test_reveal_empty_forward_content_continues_to_origin_resolution():
    service = RevealService()
    forwarded = service.process_forwarded_input(
        text=None,
        caption=None,
        origin=None,
    )
    caption_forward = service.process_forwarded_input(
        text=None,
        caption=None,
        origin=ForwardOrigin(kind="hidden_user", hidden_sender_name="Hidden"),
    )

    assert forwarded.status == "missing_origin"
    assert caption_forward.status == "target"
    assert caption_forward.sender_name == "Hidden"


def test_lists_rejects_matched_dump_that_has_no_valid_players():
    result = ListsService().process_input("31. Too many", None, {})

    assert result.kind == "invalid_dump"
    assert result.players == ()


@pytest.mark.asyncio
async def test_advocate_start_rejects_empty_input_and_saves_valid_list(advocate_parts):
    sessions, _, key = advocate_parts
    service = AdvocateService(sessions, RecordingAdvocateResponses())

    assert await service.start_session(key, "1) Alice") is None
    assert key not in sessions.values
    assert await service.start_session(key, "1. Alice\n2. Bob") == ("Alice", "Bob")
    assert sessions.values[key] == AdvocateSession(players=("Alice", "Bob"))


@pytest.mark.asyncio
async def test_advocate_preserves_debounce_and_suppresses_unchanged_redraw(advocate_parts):
    sessions, responses, key = advocate_parts
    await sessions.save_session(key, AdvocateSession(players=("Alice", "Bob")))
    sleep = GatedSleep()
    service = AdvocateService(sessions, responses, sleep=sleep)

    processing = asyncio.create_task(service.process_game_log(key, "Alice"))
    await asyncio.wait_for(sleep.first_started.wait(), timeout=1)
    unchanged = await service.process_game_log(key, "unrelated text")
    sleep.release.set()
    published = await processing

    assert unchanged is False
    assert published is True
    assert sleep.delays == [BATCH_DEBOUNCE_DELAY]
    assert len(responses.values) == 1
    assert responses.values[0][0] == key
    assert responses.values[0][1].players == ("Bob",)
    assert responses.values[0][1].excluded == ("Alice",)


@pytest.mark.asyncio
async def test_advocate_concurrent_changed_events_publish_latest_combined_result(advocate_parts):
    sessions, responses, key = advocate_parts
    await sessions.save_session(
        key,
        AdvocateSession(players=("Alice", "Bob", "Carol")),
    )
    sleep = GatedSleep()
    service = AdvocateService(sessions, responses, sleep=sleep)

    first = asyncio.create_task(service.process_game_log(key, "Alice"))
    await asyncio.wait_for(sleep.first_started.wait(), timeout=1)
    second = asyncio.create_task(service.process_game_log(key, "Bob"))
    await asyncio.wait_for(sleep.second_started.wait(), timeout=1)
    sleep.release.set()
    results = await asyncio.gather(first, second)

    assert sum(results) == 1
    assert sleep.delays == [BATCH_DEBOUNCE_DELAY, BATCH_DEBOUNCE_DELAY]
    assert len(responses.values) == 1
    assert responses.values[0][1].players == ("Carol",)
    assert responses.values[0][1].excluded == ("Alice", "Bob")


@pytest.mark.asyncio
async def test_advocate_does_not_redraw_same_result_after_debounce(advocate_parts):
    sessions, responses, key = advocate_parts
    await sessions.save_session(key, AdvocateSession(players=("Alice", "Bob")))

    async def immediate_sleep(delay: float) -> None:
        assert delay == BATCH_DEBOUNCE_DELAY

    service = AdvocateService(sessions, responses, sleep=immediate_sleep)
    assert await service.process_game_log(key, "Alice") is True
    assert await service.process_game_log(key, "unrelated text") is False
    assert len(responses.values) == 1


@pytest.mark.asyncio
async def test_advocate_all_excluded_result_survives_followup_event(advocate_parts):
    sessions, responses, key = advocate_parts
    await sessions.save_session(key, AdvocateSession(players=("Alice",)))
    sleep = GatedSleep()
    service = AdvocateService(sessions, responses, sleep=sleep)

    processing = asyncio.create_task(service.process_game_log(key, "Alice"))
    await asyncio.wait_for(sleep.first_started.wait(), timeout=1)
    unchanged = await service.process_game_log(key, "unrelated text")
    sleep.release.set()
    await processing

    assert unchanged is False
    assert len(responses.values) == 1
    assert responses.values[0][1].players == ()
    assert responses.values[0][1].text.startswith("❌ <b>Исключены все игроки!")


@pytest.mark.asyncio
async def test_advocate_empty_session_notice_matches_behavior_contract(advocate_parts):
    sessions, responses, key = advocate_parts
    service = AdvocateService(sessions, responses, sleep=lambda _: asyncio.sleep(0))

    assert await service.process_game_log(key, "some log") is True
    assert responses.values[0][1].text == EMPTY_PLAYERS_TEXT
    assert responses.values[0][1].kind == "empty"

