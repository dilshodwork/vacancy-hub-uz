"""Guruh topiklari: nomda emoji yo'q, belgisi Telegram ikonkasi; eski kalitlar moslanadi."""
import re
from types import SimpleNamespace as NS

import pytest

from app import publisher
from app.categories import TOPIC_ICONS, TOPICS, topic_label
from app.config import Settings
from app.db import Database


@pytest.fixture
def db():
    d = Database(":memory:")
    yield d
    d.close()


class Bot:
    def __init__(self, stickers):
        self.stickers, self.created = stickers, []

    async def get_forum_topic_icon_stickers(self):
        return self.stickers

    async def create_forum_topic(self, chat_id, name, icon_custom_emoji_id=None):
        self.created.append((name, icon_custom_emoji_id))
        return NS(message_thread_id=900 + len(self.created))


def test_names_have_no_emoji_and_every_topic_has_icon():
    for key, name in TOPICS.items():
        assert re.match(r"^[A-Za-z']", name), name
        assert key in TOPIC_ICONS
    assert topic_label("it") == "💻 IT va dasturlash"


async def test_new_topic_gets_icon(db, monkeypatch):
    monkeypatch.setattr(publisher, "_ICON_IDS", {})
    bot = Bot([NS(emoji="🩺", custom_emoji_id="111"), NS(emoji="⭐️", custom_emoji_id="222")])
    s = Settings(group_id="-1002")
    tid = await publisher.ensure_topic(bot, db, s, "medicine")
    assert bot.created == [("Tibbiyot va farmatsevtika", "111")] and db.get_topic("medicine") == tid
    assert await publisher.ensure_topic(bot, db, s, "medicine") == tid and len(bot.created) == 1


async def test_icon_missing_still_creates(db, monkeypatch):
    monkeypatch.setattr(publisher, "_ICON_IDS", {})
    bot = Bot([NS(emoji="⭐️", custom_emoji_id="222")])
    await publisher.ensure_topic(bot, db, Settings(group_id="-1002"), "logistics")
    assert bot.created == [("Logistika va haydovchilar", None)]


def test_old_category_key_migrated(tmp_path):
    path = str(tmp_path / "t.db")
    d = Database(path)
    d.conn.execute("INSERT INTO topics(category, thread_id) VALUES('design', 9), ('it', 11)")
    d.close()
    d = Database(path)
    assert d.get_topic("marketing") == 9 and d.get_topic("it") == 11 and d.get_topic("design") is None
    d.close()
