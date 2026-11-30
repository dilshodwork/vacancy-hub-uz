"""Pipeline, baza, joylash va moderatsiya testlari (soxta AI va soxta Telegram bilan)."""
import time

import pytest
from telegram.error import BadRequest, Forbidden

from app.config import Settings
from app.db import Database
from app.llm.base import LLMPermanentError, LLMTransientError
from app.pipeline import MAX_ATTEMPTS, process_item
from app.publisher import apply_moderation, publish_due, send_moderation_due
from app.schema import Extraction, Vacancy
from app.textnorm import fingerprint

NOW = 1_800_000_000.0
DAY = 86400


class FakeLLM:
    provider, model = "fake", "fake-1"

    def __init__(self, answers=None, error=None):
        self.answers = answers or {}
        self.error = error
        self.calls = 0

    async def extract(self, *, text, links, source, today):
        self.calls += 1
        if self.error:
            raise self.error
        for key, ex in self.answers.items():
            if key in text:
                return ex
        raise AssertionError("javob topilmadi: " + text[:40])


def vac(title="Sotuvchi", **kw):
    kw.setdefault("category", "sales")
    return Vacancy(title=title, **kw)


def ext(*vs, is_vacancy=True, sus=False):
    return Extraction(is_vacancy=is_vacancy, is_suspicious=sus, suspicious_reason="pul so'raydi" if sus else None,
                      vacancies=list(vs))


def settings(**kw):
    s = Settings(moderation=True, require_contact=True, dedup_days=3, show_source=True, map_provider="yandex",
                 channel_id="@kanal", group_id="-1001", admin_ids=[1], admin_chat_id=1, publish_delay_seconds=0)
    for k, v in kw.items():
        setattr(s, k, v)
    return s


@pytest.fixture
def db():
    d = Database(":memory:")
    yield d
    d.close()


_n = [0]


def add(db, text, source="kanal_a", now=NOW, links=None):
    _n[0] += 1
    iid = db.add_item(source=source, source_key=f"tg:{source}/{_n[0]}", source_url=f"https://t.me/{source}/{_n[0]}",
                      text=text, links=links or [], fingerprint=fingerprint(text), now=now)
    return db.get_item(iid)


def statuses(db, item_id):
    return [r["status"] for r in db.conn.execute("SELECT status FROM vacancies WHERE item_id=? ORDER BY id", (item_id,))]


SOTUVCHI = "Vakansiya! Do'konimizga sotuvchi kerak. Oylik kelishiladi. Tel: +998 90 123 45 67"


async def test_moderation_mode(db):
    it = add(db, SOTUVCHI)
    llm = FakeLLM({"sotuvchi": ext(vac(phones=["+998 90 123 45 67"]))})
    assert await process_item(db, it, llm, settings(), now=NOW) == "accepted"
    assert statuses(db, it.id) == ["pending_moderation"]


async def test_auto_mode(db):
    it = add(db, SOTUVCHI)
    llm = FakeLLM({"sotuvchi": ext(vac(phones=["+998 90 123 45 67"]))})
    await process_item(db, it, llm, settings(moderation=False), now=NOW)
    assert statuses(db, it.id) == ["approved"]


async def test_same_text_other_channel_no_ai(db):
    llm = FakeLLM({"sotuvchi": ext(vac(phones=["+998 90 123 45 67"]))})
    a = add(db, SOTUVCHI, "kanal_a")
    b = add(db, "🔥 " + SOTUVCHI.upper(), "kanal_b")
    await process_item(db, a, llm, settings(), now=NOW)
    assert await process_item(db, b, llm, settings(), now=NOW) == "duplicate"
    assert llm.calls == 1


async def test_rewritten_post_same_phone_is_duplicate(db):
    llm = FakeLLM({
        "sotuvchi kerak": ext(vac("Sotuvchi-konsultant", phones=["+998 90 123 45 67"])),
        "sotuvchi-konsultant": ext(vac("Sotuvchi konsultanti", phones=["+998 90 123 45 67"])),
    })
    a = add(db, SOTUVCHI)
    b = add(db, "Ishga taklif: sotuvchi-konsultant izlaymiz, tajriba shart emas. 90-123-45-67", "kanal_b")
    await process_item(db, a, llm, settings(), now=NOW)
    await process_item(db, b, llm, settings(), now=NOW)
    assert statuses(db, b.id) == ["duplicate"]


async def test_same_company_other_title_not_duplicate(db):
    llm = FakeLLM({
        "Frontend": ext(vac("Frontend Developer", category="it", company="Example LLC", emails=["hr@example.uz"])),
        "Backend": ext(vac("Backend Developer", category="it", company="Example LLC", emails=["hr@example.uz"])),
    })
    a = add(db, "Vakansiya: Frontend Developer, Example LLC. Rezyume: hr@example.uz")
    b = add(db, "Vakansiya: Backend Developer, Example LLC. Rezyume: hr@example.uz")
    await process_item(db, a, llm, settings(), now=NOW)
    await process_item(db, b, llm, settings(), now=NOW)
    assert statuses(db, b.id) == ["pending_moderation"]


async def test_older_than_dedup_window_not_duplicate(db):
    llm = FakeLLM({"sotuvchi": ext(vac(phones=["+998 90 123 45 67"]))})
    a = add(db, SOTUVCHI, now=NOW - 4 * DAY)
    await process_item(db, a, llm, settings(), now=NOW - 4 * DAY)
    b = add(db, SOTUVCHI + " Shoshiling!", "kanal_b", now=NOW)
    await process_item(db, b, llm, settings(), now=NOW)
    assert statuses(db, b.id) == ["pending_moderation"]


async def test_invented_contacts_removed_then_incomplete(db):
    text = "Vakansiya: omborchi kerak, Chilonzor. Ish vaqti 9:00-18:00"
    llm = FakeLLM({"omborchi": ext(vac("Omborchi", category="logistics", phones=["+998 99 999 99 99"],
                                       telegram_contacts=["@uydirma_hr"], emails=["fake@x.uz"]))})
    it = add(db, text)
    await process_item(db, it, llm, settings(), now=NOW)
    assert statuses(db, it.id) == ["incomplete"]
    row = db.conn.execute("SELECT data FROM vacancies WHERE item_id=?", (it.id,)).fetchone()
    assert "99 999" not in row["data"] and "uydirma" not in row["data"] and "fake@" not in row["data"]


async def test_email_only_is_enough(db):
    text = "Vakansiya: Buxgalter kerak. Rezyume yuboring: buh@firma.uz"
    llm = FakeLLM({"Buxgalter": ext(vac("Buxgalter", category="finance", emails=["buh@firma.uz"]))})
    it = add(db, text)
    await process_item(db, it, llm, settings(), now=NOW)
    assert statuses(db, it.id) == ["pending_moderation"]


@pytest.mark.parametrize("order", ["contactless_first", "phone_first"])
async def test_same_vacancy_with_and_without_phone(db, order):
    no_phone = "Vakansiya: Kassir kerak, Yunusobod filiali. Oylik 4 mln so'm. Batafsil kanalimizda"
    with_phone = "Vakansiya: Kassir kerak, Yunusobod filiali. Oylik 4 mln. Murojaat: +998 93 555 44 33"
    llm = FakeLLM({
        "kanalimizda": ext(vac("Kassir")),
        "Murojaat": ext(vac("Kassir", phones=["+998 93 555 44 33"])),
    })
    texts = [no_phone, with_phone] if order == "contactless_first" else [with_phone, no_phone]
    items = [add(db, t, f"kanal_{i}") for i, t in enumerate(texts)]
    for it in items:
        await process_item(db, it, llm, settings(), now=NOW)
    by_text = {it.text: statuses(db, it.id) for it in items}
    assert by_text[with_phone] == ["pending_moderation"]
    assert by_text[no_phone] == ["incomplete"]


async def test_not_vacancy_and_suspicious(db):
    llm = FakeLLM({
        "kurs": ext(is_vacancy=False),
        "depozit": ext(vac("Operator", phones=["+998 90 111 22 33"]), sus=True),
    })
    a = add(db, "Ish topishga yordam beruvchi kurs! Ro'yxatdan o'ting: @kurs_admin")
    b = add(db, "Ish bor! Uydan ishlang, kuniga 100$. Avval depozit 20$. +998 90 111 22 33")
    assert await process_item(db, a, llm, settings(), now=NOW) == "not_vacancy"
    assert await process_item(db, b, llm, settings(), now=NOW) == "suspicious"
    assert statuses(db, b.id) == []


async def test_multiple_positions_in_one_post(db):
    text = ("We are hiring at Acme: Frontend Developer and Backend Developer and QA Engineer. "
            "Apply: careers@acme.uz")
    vs = [vac(t, category="it", company="Acme", emails=["careers@acme.uz"])
          for t in ("Frontend Developer", "Backend Developer", "QA Engineer")]
    llm = FakeLLM({"hiring": ext(*vs)})
    it = add(db, text)
    await process_item(db, it, llm, settings(), now=NOW)
    assert statuses(db, it.id) == ["pending_moderation"] * 3


async def test_transient_error_retries_then_fails(db):
    it = add(db, SOTUVCHI)
    llm = FakeLLM(error=LLMTransientError("529 overloaded"))
    assert await process_item(db, it, llm, settings(), now=NOW) == "new"
    row = db.conn.execute("SELECT attempts,next_attempt_at FROM items WHERE id=?", (it.id,)).fetchone()
    assert row["attempts"] == 1 and row["next_attempt_at"] == NOW + 60
    assert db.next_items(now=NOW + 10) == []
    for _ in range(MAX_ATTEMPTS - 1):
        it = db.get_item(it.id)
        await process_item(db, it, llm, settings(), now=NOW)
    assert db.get_item(it.id).status == "failed"


async def test_permanent_error_fails(db):
    it = add(db, SOTUVCHI)
    llm = FakeLLM(error=LLMPermanentError("refusal"))
    assert await process_item(db, it, llm, settings(), now=NOW) == "failed"


async def test_prefilter_skips_without_ai(db):
    it = add(db, "Hammaga salom! Bugun havo yaxshi, dam oling 😊 ertaga ko'rishamiz")
    llm = FakeLLM()
    assert await process_item(db, it, llm, settings(), now=NOW) == "skipped"
    assert llm.calls == 0


# ---------------- Telegram (soxta bot) ----------------

class Msg:
    def __init__(self, mid):
        self.message_id = mid


class Topic:
    def __init__(self, tid):
        self.message_thread_id = tid


class FakeBot:
    def __init__(self):
        self.sent = []
        self.topics = 0
        self.fail_group_once = None
        self.forbidden = False
        self._mid = 100

    async def send_message(self, chat_id, text, parse_mode=None, link_preview_options=None,
                           message_thread_id=None, reply_markup=None):
        if self.forbidden:
            raise Forbidden("bot can't initiate conversation with a user")
        if chat_id == "-1001" and self.fail_group_once:
            e, self.fail_group_once = self.fail_group_once, None
            raise e
        self._mid += 1
        self.sent.append((chat_id, message_thread_id, text, reply_markup))
        return Msg(self._mid)

    async def create_forum_topic(self, chat_id, name):
        self.topics += 1
        return Topic(500 + self.topics)


async def _approved(db, moderation=False):
    it = add(db, SOTUVCHI)
    llm = FakeLLM({"sotuvchi": ext(vac(phones=["+998 90 123 45 67"]))})
    await process_item(db, it, llm, settings(moderation=moderation), now=NOW)
    return db.conn.execute("SELECT id FROM vacancies WHERE item_id=?", (it.id,)).fetchone()["id"]


async def test_publish_channel_then_topic(db):
    vid = await _approved(db)
    bot = FakeBot()
    assert await publish_due(bot, db, settings()) == 1
    assert [s[0] for s in bot.sent] == ["@kanal", "-1001"]
    assert bot.sent[1][1] == 501 and bot.topics == 1
    v = db.get_vacancy(vid)
    assert v.status == "published" and v.channel_msg_id and v.group_msg_id


async def test_publish_retry_does_not_double_post(db):
    vid = await _approved(db)
    bot = FakeBot()
    bot.fail_group_once = BadRequest("Bad Request: not enough rights")
    await publish_due(bot, db, settings())
    assert db.get_vacancy(vid).status == "approved"
    db.update_vacancy(vid, next_attempt_at=None)
    await publish_due(bot, db, settings())
    chats = [s[0] for s in bot.sent]
    assert chats.count("@kanal") == 1 and chats.count("-1001") == 1
    assert db.get_vacancy(vid).status == "published"


async def test_deleted_topic_is_recreated(db):
    await _approved(db)
    bot = FakeBot()
    db.set_topic("sales", 999)
    bot.fail_group_once = BadRequest("Bad Request: message thread not found")
    await publish_due(bot, db, settings())
    assert db.get_topic("sales") == 501
    assert bot.sent[-1][1] == 501


async def test_moderation_send_and_buttons(db):
    vid = await _approved(db, moderation=True)
    bot = FakeBot()
    assert await send_moderation_due(bot, db, settings()) == 1
    chat, _, text, kb = bot.sent[0]
    assert chat == 1 and text.startswith(f"🆕 Moderatsiya #{vid}") and kb is not None
    assert await send_moderation_due(bot, db, settings()) == 0  # ikkinchi marta yuborilmaydi
    ok, _ = apply_moderation(db, vid, True, "HR")
    assert ok and db.get_vacancy(vid).status == "approved"
    ok2, note = apply_moderation(db, vid, False, "HR2")
    assert not ok2 and "allaqachon" in note


async def test_moderation_forbidden_does_not_crash(db):
    vid = await _approved(db, moderation=True)
    bot = FakeBot()
    bot.forbidden = True
    assert await send_moderation_due(bot, db, settings()) == 0
    v = db.conn.execute("SELECT moderation_msg,next_attempt_at FROM vacancies WHERE id=?", (vid,)).fetchone()
    assert v["moderation_msg"] is None and v["next_attempt_at"] > time.time()


def test_cleanup_keeps_pending(db):
    it = add(db, SOTUVCHI, now=NOW - 10 * DAY)
    db.add_vacancy(item_id=it.id, data={"title": "x"}, html="<b>x</b>", category="sales", title_norm="x",
                   company_norm="", contact_hashes=[], status="pending_moderation", now=NOW - 10 * DAY)
    old = add(db, "eski post matni vakansiya +998 90 000 00 00", now=NOW - 10 * DAY)
    db.cleanup(7, now=NOW)
    assert db.get_item(it.id).text == SOTUVCHI
    assert db.get_item(old.id).text == ""


async def test_related_categories_share_one_topic(db):
    from app.categories import TOPICS
    bot = FakeBot()
    for title, cat in (("Grafik dizayner", "design"), ("SMM menejer", "marketing"), ("Yurist", "legal"),
                       ("Buxgalter", "finance")):
        it = add(db, f"Vakansiya: {title} kerak. Tel: +998 90 {len(title):03d} 45 67")
        llm = FakeLLM({title: ext(vac(title, category=cat, phones=[f"+998 90 {len(title):03d} 45 67"]))})
        await process_item(db, it, llm, settings(moderation=False), now=NOW)
    await publish_due(bot, db, settings())
    assert bot.topics == 2
    assert db.get_topic("marketing") and db.get_topic("finance") and db.get_topic("design") is None
    assert len(TOPICS) == 11


async def test_publish_adds_alert_button_when_bot_has_username(db):
    vid = await _approved(db)
    bot = FakeBot()
    bot.username = "VacancyHubUzBot"
    assert await publish_due(bot, db, settings()) == 1
    for chat, _tid, _text, kb in bot.sent:
        urls = [b.url for row in kb.inline_keyboard for b in row]
        assert urls == ["https://t.me/VacancyHubUzBot?start=alert"]   # faqat telefon: ariza tugmasi yo'q
    assert db.get_vacancy(vid).status == "published"


async def test_publish_without_username_sends_no_keyboard(db):
    await _approved(db)
    bot = FakeBot()
    await publish_due(bot, db, settings())
    assert all(kb is None for *_x, kb in bot.sent)
