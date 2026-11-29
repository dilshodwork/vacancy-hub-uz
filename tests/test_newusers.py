"""Yangi foydalanuvchi haqida adminga bir martalik xabar va uni yoqish/o'chirish."""
import json
from types import SimpleNamespace as NS

import pytest
from telegram.error import Forbidden

from app import newusers
from app.config import Settings
from app.db import Database


@pytest.fixture
def db():
    d = Database(":memory:")
    yield d
    d.close()


def S():
    s = Settings()
    s.admin_ids = [1]
    return s


class Bot:
    def __init__(self, fail=()):
        self.sent, self.fail = [], set(fail)

    async def send_message(self, chat, text, **kw):
        if chat in self.fail:
            raise Forbidden("bot was blocked")
        self.sent.append((chat, text, kw))


def upd(uid=50, chat_type="private", username="hr_contact_1", first_name="Ali", is_bot=False):
    return NS(effective_user=NS(id=uid, username=username, first_name=first_name, is_bot=is_bot),
              effective_chat=NS(type=chat_type))


async def test_new_user_notified_once(db):
    s, bot = S(), Bot()
    assert await newusers.track(bot, db, s, {1}, upd()) is True
    assert await newusers.track(bot, db, s, {1}, upd()) is False      # ikkinchi marta yozilmaydi
    assert len(bot.sent) == 1
    chat, text, kw = bot.sent[0]
    assert chat == 1 and "yangi foydalanuvchi qo'shildi" in text and "@hr_contact_1" in text
    assert "<code>50</code>" in text and "jami foydalanuvchilar: 1" in text
    assert kw["reply_markup"].inline_keyboard[0][0].callback_data == "nu:off"


async def test_existing_user_not_announced(db):
    s, bot = S(), Bot()
    db.touch_user(50, "Ali", None)                                   # funksiyadan oldin kelgan foydalanuvchi
    assert await newusers.track(bot, db, s, {1}, upd()) is False and bot.sent == []


async def test_toggle_off_and_on(db):
    s, bot = S(), Bot()
    assert newusers.is_on(db, s, 1)                                   # .env dagi admin uchun yoqilgan
    newusers.set_on(db, s, 1, False)
    await newusers.track(bot, db, s, {1}, upd(uid=50))
    assert bot.sent == [] and db.count_users() == 1                   # o'chiq bo'lsa ham foydalanuvchi saqlanadi
    newusers.set_on(db, s, 1, True)
    await newusers.track(bot, db, s, {1}, upd(uid=51))
    assert [c for c, *_ in bot.sent] == [1]


async def test_ignores_admins_groups_and_bots(db):
    s, bot = S(), Bot()
    assert await newusers.track(bot, db, s, {1}, upd(uid=1)) is False
    assert await newusers.track(bot, db, s, {1}, upd(uid=60, chat_type="supergroup")) is False
    assert await newusers.track(bot, db, s, {1}, upd(uid=61, is_bot=True)) is False
    assert bot.sent == []


async def test_extra_admin_off_by_default_and_can_opt_in(db):
    s, bot = S(), Bot()
    db.set_meta("extra_admin_ids", json.dumps([77]))
    s.admin_ids = [1, 77]                                             # egasi keyin qo'shilgan
    assert newusers.is_on(db, s, 1) and not newusers.is_on(db, s, 77)
    newusers.set_on(db, s, 77, True)
    await newusers.track(bot, db, s, {1, 77}, upd())
    assert sorted(c for c, *_ in bot.sent) == [1, 77]


async def test_blocked_admin_does_not_break(db):
    s, bot = S(), Bot(fail={1})
    assert await newusers.track(bot, db, s, {1}, upd()) is True and bot.sent == []


async def test_html_escaped_and_no_username(db):
    s, bot = S(), Bot()
    await newusers.track(bot, db, s, {1}, upd(username=None, first_name="<Ali & Co>"))
    text = bot.sent[0][1]
    assert "&lt;Ali &amp; Co&gt;" in text and "(@" not in text
