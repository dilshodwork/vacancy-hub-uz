"""Manbalarni bot orqali boshqarish, bot ichidagi sog'liq tekshiruvi va serverdagi qo'riqchi."""
import importlib.util
import json
import os
import time
from types import SimpleNamespace as NS

import pytest

from app import health, sources_admin
from app.config import Settings
from app.db import Database

NOW = 1_800_000_000.0


def S(**kw):
    base = dict(bot_token="x", channel_id="-1001", group_id="-1002", admin_ids=[7], alert_chat_ids=[7, 8],
                channel_username="vacancyhub_uz", source_channels=["ishmi_ish", "pdpcareers"])
    base.update(kw)
    return Settings(**base)


@pytest.fixture
def db():
    d = Database(":memory:")
    yield d
    d.close()


# ---------------------------------------------------------------- manbalar

def test_seed_only_once(db):
    db.seed_sources(["a_kanal", "b_kanal"])
    db.seed_sources(["c_kanal"])
    assert db.active_sources() == ["a_kanal", "b_kanal"]


def test_add_pause_remove(db):
    db.seed_sources(["ishmi_ish"])
    db.set_last_post_id("ishmi_ish", 900)
    assert db.add_source("yangi_kanal", "Dilshod")
    assert not db.add_source("yangi_kanal", "Dilshod")
    assert db.set_source_active("YANGI_kanal", False)
    assert db.active_sources() == ["ishmi_ish"]
    assert db.remove_source("ishmi_ish")
    assert db.get_last_post_id("ishmi_ish") is None        # qayta qo'shilsa eski joydan emas
    assert [r["username"] for r in db.list_sources()] == ["yangi_kanal"]


def test_parse_names():
    assert sources_admin.parse_names("@ish_kanali https://t.me/s/Boshqa_Kanal, t.me/uchinchi_kanal\nqwerty1") == \
        ["ish_kanali", "Boshqa_Kanal", "uchinchi_kanal"]          # 3 tadan ko'p so'zda oddiy so'zlar olinmaydi
    assert sources_admin.parse_names("qwerty1 ish_kanali") == ["qwerty1", "ish_kanali"]   # qisqa xabarda oddiy nom ham
    assert sources_admin.parse_names("@ab") == []


PAGE = ('<div class="tgme_channel_history"><div class="tgme_widget_message" data-post="Ish_Kanali/10">'
        '<div class="tgme_widget_message_text">Sotuvchi kerak, tel 901234567</div>'
        '<time datetime="2026-11-29T05:00:00+00:00"></time></div></div>')


async def test_add_many(db, monkeypatch):
    async def fake_fetch(client, name, before=None):
        if name.lower() == "yopiq_kanal":
            from app.sources.telegram_web import TelegramWebError
            raise TelegramWebError("veb-ko'rinish o'chiq")
        return PAGE
    monkeypatch.setattr(sources_admin, "fetch_page", fake_fetch)
    db.seed_sources(["ishmi_ish"])
    db.add_source("toxtagan", "x")
    db.set_source_active("toxtagan", False)
    res = await sources_admin.add_many(db, S(), None, "@ish_kanali @yopiq_kanal @ishmi_ish @toxtagan @vacancyhub_uz", "D",
                                       delay=0)
    assert "✅ @Ish_Kanali qo'shildi" in res and "oxirgi post 29.11 10:00" in res
    assert "❌ @yopiq_kanal: ochiq kanal emas" in res
    assert "ℹ️ @ishmi_ish: allaqachon kuzatilyapti" in res
    assert "▶️ @toxtagan: ro'yxatda bor edi, qayta yoqildi" in res
    assert "❌ @vacancyhub_uz: bu bizning kanalimiz" in res
    assert db.active_sources() == ["ishmi_ish", "toxtagan", "Ish_Kanali"]


def test_list_text_and_keyboard(db):
    db.seed_sources(["ishmi_ish", "pdpcareers"])
    db.set_source_active("pdpcareers", False)
    db.set_last_post_id("ishmi_ish", 5, now=NOW - 300)
    text = sources_admin.list_text(db, S(), now=NOW)
    assert "1 ta faol, 1 ta to'xtatilgan" in text and "5 daq oldin" in text and "⏸ <a" in text
    cbs = [b.callback_data for row in sources_admin.list_keyboard(db).inline_keyboard for b in row]
    assert cbs == ["src:c:ishmi_ish", "src:c:pdpcareers", "src:add", "src:pg:0"]


async def test_collector_uses_db_sources(db, monkeypatch):
    from app import main
    seen = []

    async def fake_fetch(client, ch, last, backfill=0):
        seen.append(ch)
        return [], 1
    monkeypatch.setattr(main, "fetch_new_posts", fake_fetch)
    monkeypatch.setattr(main.random, "uniform", lambda a, b: 0)
    db.seed_sources(["a_kanal", "b_kanal"])
    db.set_source_active("b_kanal", False)
    db.add_source("c_kanal", "D")
    await main.collector_once(db, S(), None)
    assert seen == ["a_kanal", "c_kanal"]


# ---------------------------------------------------------------- sog'liq

class Bot:
    def __init__(self):
        self.sent = []

    async def send_message(self, chat, text, parse_mode=None):
        self.sent.append((chat, text))


async def test_health_sources_stale_and_recovery(db):
    db.seed_sources(["ishmi_ish"])
    db.set_last_post_id("ishmi_ish", 1, now=NOW - 2 * 3600)
    bot, s = Bot(), S()
    assert await health.check(bot, db, s, now=NOW, started_at=NOW - 5 * 3600) == ["sources"]
    assert [c for c, _ in bot.sent] == [7, 8] and "o'qilmayapti" in bot.sent[0][1]
    assert await health.check(bot, db, s, now=NOW + 600, started_at=NOW - 5 * 3600) == []      # 3 soat kutadi
    db.set_last_post_id("ishmi_ish", 2, now=NOW + 700)
    assert await health.check(bot, db, s, now=NOW + 800, started_at=NOW - 5 * 3600) == ["sources:ok"]
    assert "yana o'qilyapti" in bot.sent[-1][1]


async def test_health_not_right_after_start(db):
    db.seed_sources(["ishmi_ish"])
    assert health.problems(db, now=NOW, started_at=NOW - 600) == {}


async def test_health_ai_and_publish(db):
    for i in range(3):
        db.add_item(source="x", source_key=f"k{i}", source_url="u", text="t", links=[], fingerprint=f"f{i}")
        db.set_item_status(i + 1, "failed", "429", now=NOW - 60)
    db.add_vacancy(item_id=1, data={}, html="h", category="it", title_norm="a", company_norm="", contact_hashes=[],
                   status="publish_failed", now=NOW - 60)
    found = health.problems(db, now=NOW, started_at=NOW)
    assert set(found) == {"ai", "publish"} and "3 ta post" in found["ai"]


def test_heartbeat_file(db, tmp_path):
    s = S(db_path=str(tmp_path / "bot.db"))
    health.write_heartbeat(s, db, now=NOW)
    assert json.load(open(tmp_path / "heartbeat"))["ts"] == NOW


# ---------------------------------------------------------------- qo'riqchi (serverdagi skript)

def load_watchdog(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("watchdog", os.path.join(os.path.dirname(__file__), "..", "scripts", "watchdog.py"))
    wd = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(wd)
    (tmp_path / ".env").write_text("BOT_TOKEN=secret\nADMIN_IDS=7,8\n")
    monkeypatch.setattr(wd, "ROOT", str(tmp_path))
    monkeypatch.setattr(wd, "HEARTBEAT", str(tmp_path / "heartbeat"))
    monkeypatch.setattr(wd, "STATE", str(tmp_path / "watchdog" / "state.json"))
    sent = []
    monkeypatch.setattr(wd, "send", lambda env, text: sent.append(text) or 2)
    return wd, sent


def beat(tmp_path, age):
    (tmp_path / "heartbeat").write_text(json.dumps({"ts": time.time() - age}))


def test_watchdog_down_needs_two_checks_then_recovers(tmp_path, monkeypatch):
    wd, sent = load_watchdog(tmp_path, monkeypatch)
    monkeypatch.setattr(wd, "container_state", lambda: (False, "konteyner holati: exited"))
    beat(tmp_path, 30)
    assert wd.main() == 1 and sent == []                 # birinchi muvaffaqiyatsizlik: hali xabar yo'q
    assert wd.main() == 1 and len(sent) == 1 and "to'xtadi" in sent[0] and "exited" in sent[0]
    assert wd.main() == 1 and len(sent) == 1             # takror xabar 3 soatdan keyin
    monkeypatch.setattr(wd, "container_state", lambda: (True, "running"))
    assert wd.main() == 0 and "qayta ishlayapti" in sent[-1]
    assert wd.main() == 0 and len(sent) == 2


def test_watchdog_short_blip_no_alert(tmp_path, monkeypatch):
    wd, sent = load_watchdog(tmp_path, monkeypatch)
    beat(tmp_path, 30)
    monkeypatch.setattr(wd, "container_state", lambda: (False, "konteyner topilmadi"))
    wd.main()
    monkeypatch.setattr(wd, "container_state", lambda: (True, "running"))
    wd.main()
    assert sent == []
    assert json.load(open(tmp_path / "watchdog" / "state.json"))["fails"] == 0


def test_watchdog_stale_heartbeat(tmp_path, monkeypatch):
    wd, sent = load_watchdog(tmp_path, monkeypatch)
    monkeypatch.setattr(wd, "container_state", lambda: (True, "running"))
    beat(tmp_path, 9 * 60)
    wd.main()
    wd.main()
    assert len(sent) == 1 and "osilib qolgan" in sent[0]
    assert wd.recipients(wd.read_env()) == ["7", "8"]
