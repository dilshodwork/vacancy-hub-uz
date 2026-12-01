"""«Yozmoqda…» holati va vaqtinchalik xabar: natija chiqqanda o'chadi, xato bo'lsa ham."""
import asyncio
from types import SimpleNamespace as NS

import pytest

from app import busy as busy_mod
from app.busy import busy


class Bot:
    def __init__(self, fail_action=False):
        self.actions, self.sent, self.deleted, self.fail_action = [], [], [], fail_action

    async def send_chat_action(self, chat_id, action, **kw):
        if self.fail_action:
            raise RuntimeError("yo'q")
        self.actions.append((chat_id, action))

    async def send_message(self, chat_id, text):
        self.sent.append((chat_id, text))
        return NS(message_id=77)

    async def delete_message(self, chat_id, message_id):
        self.deleted.append((chat_id, message_id))


async def test_placeholder_shown_then_deleted_and_typing_repeats(monkeypatch):
    monkeypatch.setattr(busy_mod, "TYPING_EVERY", 0.01)
    bot = Bot()
    async with busy(bot, 5, "⏳ Hisobot tayyorlanmoqda…"):
        assert bot.sent == [(5, "⏳ Hisobot tayyorlanmoqda…")] and bot.deleted == []
        await asyncio.sleep(0.05)
    assert bot.deleted == [(5, 77)]
    assert len(bot.actions) >= 2 and bot.actions[0] == (5, "typing")


async def test_placeholder_deleted_even_on_error():
    bot = Bot()
    with pytest.raises(ValueError):
        async with busy(bot, 5, "⏳ …"):
            raise ValueError("ish xatosi")
    assert bot.deleted == [(5, 77)]


async def test_typing_failure_does_not_break_work():
    bot = Bot(fail_action=True)
    async with busy(bot, 5):
        await asyncio.sleep(0)
        done = True
    assert done and bot.sent == [] and bot.deleted == []


async def test_no_bot_is_noop():
    async with busy(None, None, "x"):
        pass
