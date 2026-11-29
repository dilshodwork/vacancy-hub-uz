"""Egasini bir martalik tanib olish: ID saqlanadi, admin qilinadi, keyin username bo'yicha hech kim kira olmaydi."""
from types import SimpleNamespace as NS

import pytest
from telegram.error import BadRequest

from app import owner
from app.config import Settings
from app.db import Database
from app.publisher import moderation_copies


@pytest.fixture
def db():
    d = Database(":memory:")
    yield d
    d.close()


def S(**kw):
    s = Settings(owner_username="ClayMrx", channel_id="-1001", group_id="-1002", channel_username="vacancyhub_uz")
    s.admin_ids, s.report_chat_ids, s.alert_chat_ids, s.moderation_chat_ids = [1], [1], [1], [1]
    for k, v in kw.items():
        setattr(s, k, v)
    return s


class Bot:
    def __init__(self, can_promote=True, member=True):
        self.can_promote, self.member = can_promote, member
        self.sent, self.promoted, self.commands = [], [], []

    async def get_me(self):
        return NS(id=999)

    async def get_chat_member(self, chat, uid):
        if uid == 999:
            return NS(status="administrator", can_promote_members=self.can_promote)
        if (chat, uid) in self.promoted:
            return NS(status="administrator")
        if not self.member:
            raise BadRequest("User not found")
        return NS(status="member")

    async def promote_chat_member(self, chat, uid, **rights):
        assert rights["can_manage_chat"] and rights["can_promote_members"] is False
        self.promoted.append((chat, uid))

    async def set_my_commands(self, cmds, scope=None):
        self.commands.append(scope.chat_id)

    async def send_message(self, chat, text, **kw):
        self.sent.append((chat, text))


def user(uid=77, username="ClayMrx"):
    return NS(id=uid, username=username, first_name="Diyorbek")


async def test_owner_claimed_once_and_promoted(db):
    s, bot, admins = S(), Bot(), {1}
    assert await owner.claim(bot, db, s, user(username="claymrx"), admins)
    assert db.get_meta("owner_id") == "77" and 77 in admins
    assert 77 in s.admin_ids and 77 in s.report_chat_ids and 77 in s.alert_chat_ids and 77 in s.moderation_chat_ids
    assert set(bot.promoted) == {("-1001", 77), ("-1002", 77)} and bot.commands == [77]
    assert any(c == 77 and "Tabriklayman, Diyorbek! Siz Vacancy Hub UZ admini bo'ldingiz" in t for c, t in bot.sent)
    assert any(c == 1 and "<code>77</code>" in t for c, t in bot.sent)
    assert db.get_meta("promote_pending") is None
    # ikkinchi marta yoki boshqa odam shu username bilan: hech narsa bo'lmaydi
    assert not await owner.claim(bot, db, s, user(uid=88), admins)
    assert 88 not in admins


async def test_wrong_username_ignored(db):
    s, bot, admins = S(), Bot(), {1}
    assert not await owner.claim(bot, db, s, user(username="someone"), admins)
    assert not await owner.claim(bot, db, s, user(username=None), admins)
    assert db.get_meta("owner_id") is None and admins == {1}


async def test_disabled_without_owner_username(db):
    assert not await owner.claim(Bot(), db, S(owner_username=""), user(), {1})


async def test_restart_restores_admin(db):
    s = S()
    await owner.claim(Bot(), db, s, user(), {1})
    s2, admins = S(), set()
    owner.load_extra_admins(db, s2, admins)
    assert 77 in admins and 77 in s2.moderation_chat_ids and 77 in s2.alert_chat_ids


async def test_no_promote_right_then_retry(db):
    s, bot = S(), Bot(can_promote=False)
    await owner.claim(bot, db, s, user(), {1})
    assert bot.promoted == [] and db.get_meta("promote_pending")
    assert any(c == 1 and "qayta urinaman" in t for c, t in bot.sent)
    t0 = float(db.get_meta("promote_pending"))
    assert not await owner.retry_promotion(bot, db, s, now=t0 + 700)  # hali huquq yo'q
    bot.can_promote = True
    assert not await owner.retry_promotion(bot, db, s, now=t0 + 800)  # 10 daqiqa o'tmadi
    assert await owner.retry_promotion(bot, db, s, now=t0 + 1400)
    assert db.get_meta("promote_pending") is None and len(bot.promoted) == 2
    assert any(c == 77 and "Tabriklayman" in t and "kanali va guruhida" in t for c, t in bot.sent)
    assert any(c == 1 and "Diyorbek endi kanal va guruhda ham admin" in t for c, t in bot.sent)
    assert not any(c == 77 and "Diyorbek endi" in t for c, t in bot.sent)


async def test_retry_gives_up_after_7_days(db):
    s, bot = S(), Bot(can_promote=False)
    await owner.claim(bot, db, s, user(), {1})
    t0 = float(db.get_meta("promote_pending"))
    assert not await owner.retry_promotion(bot, db, s, now=t0 + 8 * 86400)
    assert db.get_meta("promote_pending") is None


async def test_not_member_asks_to_join(db):
    bot = Bot(member=False)
    await owner.claim(bot, db, S(), user(), {1})
    assert any(c == 77 and "a'zo bo'ling" in t for c, t in bot.sent)


def test_moderation_copies_parse():
    assert moderation_copies("6351892611:120,77:5") == [("6351892611", 120), ("77", 5)]
    assert moderation_copies("6351892611:120") == [("6351892611", 120)]
    assert moderation_copies(None) == [] and moderation_copies("bad") == []
