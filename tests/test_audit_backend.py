"""Audit 2026-12-01, backend tuzatishlari (topilmalar 1, 3, 4, 13, 17, 18, 19, 21, 25, 27, 28, health matni,
UI uchun yangi db yordamchilari). Soxta AI va soxta Telegram; fixturalar anonim."""
import asyncio
import time
from datetime import date, datetime, timezone
from types import SimpleNamespace as NS

import httpx
import pytest
from telegram.error import BadRequest, NetworkError

from app import health, pipeline, reports
from app import submit as sb
from app.config import Settings
from app.db import Database
from app.pipeline import MAX_ATTEMPTS, process_batch, process_item
from app.publisher import GROUP_FAILED_PREFIX, publish_due, send_moderation_due
from app.schema import Extraction, Vacancy
from app.textnorm import fingerprint

NOW = 1_800_000_000.0
DAY = 86400
PHONE_1, PHONE_2 = "+998 90 100 00 01", "+998 90 100 00 02"
TWO_VACS = f"Vakansiya! Sotuv menejeri va kassir kerak. Tel: {PHONE_1}, {PHONE_2}"


def settings(**kw):
    s = Settings(moderation=True, require_contact=True, dedup_days=3, show_source=True, map_provider="yandex",
                 channel_id="@kanal", group_id="-1001", admin_ids=[1], admin_chat_id=1, publish_delay_seconds=0,
                 channel_username="vacancyhub_uz")
    for k, v in kw.items():
        setattr(s, k, v)
    return s


@pytest.fixture
def db():
    d = Database(":memory:")
    yield d
    d.close()


_n = [0]


def add(db, text, source="kanal_a", now=NOW):
    _n[0] += 1
    iid = db.add_item(source=source, source_key=f"tg:{source}/{_n[0]}", source_url=f"https://t.me/{source}/{_n[0]}",
                      text=text, links=[], fingerprint=fingerprint(text), now=now)
    return db.get_item(iid)


def vac(title, phone, category="sales"):
    return Vacancy(title=title, category=category, phones=[phone])


class FakeLLM:
    provider, model = "fake", "fake-1"

    def __init__(self, answers, error_for=None):
        self.answers, self.error_for, self.calls = answers, error_for or {}, 0

    async def extract(self, *, text, links, source, today):
        self.calls += 1
        for key, err in self.error_for.items():
            if key in text:
                raise err
        for key, ex in self.answers.items():
            if key in text:
                return ex
        raise AssertionError("javob topilmadi")


def vac_rows(db, item_id):
    return [(r["data"], r["status"]) for r in
            db.conn.execute("SELECT data, status FROM vacancies WHERE item_id=? ORDER BY id", (item_id,))]


# ================================================================ 1. processor / process_item

async def test_process_item_crash_mid_loop_is_idempotent(db, monkeypatch):
    it = add(db, TWO_VACS)
    llm = FakeLLM({"Sotuv": Extraction(is_vacancy=True, is_suspicious=False, vacancies=[vac("Sotuv menejeri", PHONE_1),
                                                                   vac("Kassir", PHONE_2)])})
    real, calls = pipeline.render_vacancy, {"n": 0}

    def flaky(*a, **kw):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("boom")
        return real(*a, **kw)

    monkeypatch.setattr(pipeline, "render_vacancy", flaky)
    s = settings(moderation=False)
    assert await process_batch(db, llm, s, now=NOW) == 1
    row = db.conn.execute("SELECT status, attempts, next_attempt_at FROM items WHERE id=?", (it.id,)).fetchone()
    assert row["status"] == "new" and row["attempts"] == 1 and row["next_attempt_at"] > NOW
    assert vac_rows(db, it.id) == []                       # yarim natija yozilmagan
    assert await process_batch(db, llm, s, now=NOW + 1) == 0   # kechiktirish: darhol qayta olinmaydi
    assert await process_batch(db, llm, s, now=NOW + 3600) == 1
    rows = vac_rows(db, it.id)
    assert len(rows) == 2 and [st for _, st in rows] == ["approved", "approved"]
    assert db.get_item(it.id).status == "accepted" and db.get_item(it.id).attempts == 1
    assert llm.calls == 2


async def test_processor_continues_after_poison_item(db):
    poison = add(db, f"Vakansiya: zaharli post. Tel: {PHONE_1}")
    good = add(db, f"Vakansiya: sotuvchi kerak. Tel: {PHONE_2}", source="kanal_b")
    llm = FakeLLM({"sotuvchi": Extraction(is_vacancy=True, is_suspicious=False, vacancies=[vac("Sotuvchi", PHONE_2)])},
                  error_for={"zaharli": ValueError("SDK o'rab olmagan xato")})
    await process_batch(db, llm, settings(), now=NOW)
    assert db.get_item(good.id).status == "accepted"
    assert db.get_item(poison.id).status == "new" and db.get_item(poison.id).attempts == 1
    t = NOW
    for _ in range(MAX_ATTEMPTS - 1):
        t += 3600
        await process_batch(db, llm, settings(), now=t)
    p = db.get_item(poison.id)
    assert p.status == "failed" and p.attempts == MAX_ATTEMPTS - 1
    assert "kutilmagan xato" in db.conn.execute("SELECT reason FROM items WHERE id=?", (poison.id,)).fetchone()[0]


async def test_process_item_skips_item_with_existing_vacancies(db):
    it = add(db, TWO_VACS)
    db.add_vacancy(item_id=it.id, data={"title": "x"}, html="h", category="sales", title_norm="x", company_norm="",
                   contact_hashes=[], status="approved", now=NOW)
    llm = FakeLLM({})
    assert await process_item(db, it, llm, settings(), now=NOW) == "accepted"
    assert llm.calls == 0 and len(vac_rows(db, it.id)) == 1


def test_transaction_rolls_back(db):
    it = add(db, TWO_VACS)
    with pytest.raises(RuntimeError):
        with db.transaction():
            db.add_vacancy(item_id=it.id, data={}, html="h", category="sales", title_norm="x", company_norm="",
                           contact_hashes=[], status="approved", now=NOW)
            raise RuntimeError("x")
    assert vac_rows(db, it.id) == [] and not db.conn.in_transaction


# ================================================================ soxta Telegram

class Bot:
    def __init__(self):
        self.sent, self.deleted, self._mid = [], [], 100
        self.fail = {}          # chat -> exception (har safar) yoki (exception, 1) (bir marta)
        self.gate = None        # (chat, asyncio.Event): shu chatga yuborish event'gacha kutadi
        self.on_send = None     # callback(chat) yuborilgandan keyin

    async def send_message(self, chat_id, text, parse_mode=None, link_preview_options=None,
                           message_thread_id=None, reply_markup=None):
        f = self.fail.get(chat_id)
        if f is not None:
            if isinstance(f, tuple):
                del self.fail[chat_id]
                raise f[0]
            raise f
        if self.gate and self.gate[0] == chat_id:
            await self.gate[1].wait()
        self._mid += 1
        self.sent.append((chat_id, message_thread_id, text))
        if self.on_send:
            self.on_send(chat_id)
        return NS(message_id=self._mid)

    async def create_forum_topic(self, chat_id, name, **kw):
        return NS(message_thread_id=501)

    async def delete_message(self, chat_id, message_id):
        self.deleted.append((chat_id, message_id))


def approved(db, *, submitter=None, title="Sotuvchi", status="approved"):
    it = add(db, f"Vakansiya: {title} kerak. Tel: {PHONE_1}")
    vid = db.add_vacancy(item_id=it.id, data={"title": title, "category": "sales"}, html=f"<b>{title}</b>",
                         category="sales", title_norm=title.lower(), company_norm="", contact_hashes=[],
                         status=status, now=NOW)
    if submitter:
        db.update_vacancy(vid, submitter_id=submitter)
    return vid


# ================================================================ 3. bekor qilish va joylash poygasi

async def test_withdraw_during_publish_does_not_publish(db):
    vid = approved(db, submitter=555)
    bot, gate = Bot(), asyncio.Event()
    bot.gate = ("@kanal", gate)
    task = asyncio.create_task(publish_due(bot, db, settings()))
    await asyncio.sleep(0)
    assert db.set_vacancy_status_if(vid, "approved", "withdrawn", "egasi bekor qildi")   # foydalanuvchi bosdi
    gate.set()
    assert await task == 0
    v = db.get_vacancy(vid)
    assert v.status == "withdrawn"
    assert [c for c, *_ in bot.sent] == ["@kanal"]                 # guruhga yuborilmadi, egasiga xabar yo'q
    assert bot.deleted == [("@kanal", v.channel_msg_id)]          # kanaldagi nusxa darhol o'chirildi
    assert db.conn.execute("SELECT published_at FROM vacancies WHERE id=?", (vid,)).fetchone()[0] is None


async def test_status_change_after_group_send_retracts_both(db):
    vid = approved(db)
    bot = Bot()
    bot.on_send = lambda chat: chat == "-1001" and db.set_vacancy_status_if(vid, "approved", "archived")
    assert await publish_due(bot, db, settings()) == 0
    v = db.get_vacancy(vid)
    assert v.status == "archived"
    assert sorted(bot.deleted) == sorted([("@kanal", v.channel_msg_id), ("-1001", v.group_msg_id)])


async def test_not_approved_is_not_sent_at_all(db):
    vid = approved(db, submitter=555)
    assert [v.id for v in db.reject_pending_by_submitter(555, "bloklandi")] == [vid]
    bot = Bot()
    from app.publisher import publish_one
    assert await publish_one(bot, db, settings(), db.get_vacancy(vid)) is False
    assert bot.sent == []


def test_mark_published_only_from_approved(db):
    vid = approved(db, status="withdrawn")
    assert db.mark_published(vid, {"title": "x"}, "kanal_a", now=NOW) is False
    assert db.get_vacancy(vid).status == "withdrawn"
    vid2 = approved(db)
    assert db.mark_published(vid2, {"title": "x"}, "kanal_a", now=NOW) is True
    assert db.get_vacancy(vid2).status == "published"


# ================================================================ 4. guruh xatosi kanal postidan keyin

async def test_group_failure_after_channel_post_stays_closable(db):
    vid = approved(db, submitter=555)
    bot = Bot()
    bot.fail["-1001"] = BadRequest("Bad Request: not enough rights to send text messages")
    for _ in range(5):
        db.update_vacancy(vid, next_attempt_at=None)
        await publish_due(bot, db, settings())
    v = db.get_vacancy(vid)
    assert v.status == "published" and v.reason.startswith(GROUP_FAILED_PREFIX)
    assert v.channel_msg_id and v.group_msg_id is None and v.attempts == 5
    assert [c for c, *_ in bot.sent].count("@kanal") == 1                     # kanalga bir marta
    assert [x.id for x in db.find_vacancies(channel_msg_id=v.channel_msg_id)] == [vid]   # /yopish topadi
    assert any(c == 555 and "joylandi" in t for c, _, t in bot.sent)          # egasiga xabar
    assert db.published_between(0, time.time() + 10)[0]["id"] == vid          # hisobotga tushadi
    assert "publish" in health.problems(db, now=time.time(), started_at=time.time())


async def test_channel_failure_still_publish_failed(db):
    vid = approved(db)
    bot = Bot()
    bot.fail["@kanal"] = BadRequest("Bad Request: chat not found")
    for _ in range(5):
        db.update_vacancy(vid, next_attempt_at=None)
        await publish_due(bot, db, settings())
    assert db.get_vacancy(vid).status == "publish_failed"


# ================================================================ 13. yangi foydalanuvchilar

def test_new_users_between_empty_exclude_counts_all(db):
    db.touch_user(11, "A", "hr_contact_1", now=NOW)
    db.touch_user(12, "B", "hr_contact_2", now=NOW)
    assert db.new_users_between(NOW - 1, NOW + 1) == 2
    assert db.new_users_between(NOW - 1, NOW + 1, ()) == 2
    assert db.new_users_between(NOW - 1, NOW + 1, (11,)) == 1


# ================================================================ 17. moderatsiya: qisman yuborish

def pending(db, html="<b>Kassir</b>"):
    it = add(db, f"Vakansiya: kassir kerak. Tel: {PHONE_2}")
    return db.add_vacancy(item_id=it.id, data={"title": "Kassir"}, html=html, category="sales", title_norm="kassir",
                          company_norm="", contact_hashes=[], status="pending_moderation", now=NOW)


async def test_moderation_partial_send_retries_missing_chat(db):
    vid = pending(db)
    s, bot = settings(moderation_chat_ids=[1, 2]), Bot()
    bot.fail[2] = (NetworkError("timeout"), 1)
    assert await send_moderation_due(bot, db, s, now=NOW) == 1
    v = db.get_vacancy(vid)
    assert v.moderation_msg == f"1:{bot._mid}"
    assert await send_moderation_due(bot, db, s, now=NOW + 10) == 0          # retry vaqti hali kelmagan
    assert await send_moderation_due(bot, db, s, now=NOW + 61) == 1
    assert [c for c, *_ in bot.sent] == [1, 2]                                # 1-chatga qayta ketmadi
    assert db.get_vacancy(vid).moderation_msg.count(",") == 1
    assert await send_moderation_due(bot, db, s, now=NOW + 3600) == 0         # hammasi yetdi
    assert db.conn.execute("SELECT moderation_retry_at FROM vacancies WHERE id=?", (vid,)).fetchone()[0] is None


async def test_moderation_saves_each_chat_immediately(db):
    vid = pending(db)
    s, bot = settings(moderation_chat_ids=[1, 2]), Bot()
    seen = []
    bot.on_send = lambda chat: seen.append(db.get_vacancy(vid).moderation_msg)
    await send_moderation_due(bot, db, s, now=NOW)
    assert seen[0] is None and seen[1] is not None and seen[1].startswith("1:")   # 2-yuborishdan oldin saqlangan


async def test_moderation_long_card_orphan_header_deleted(db):
    vid = pending(db, html="<b>Kassir</b>\n" + "x" * 4100)
    s, bot = settings(moderation_chat_ids=[1]), Bot()

    calls = {"n": 0}
    orig = bot.send_message

    async def second_fails(**kw):
        calls["n"] += 1
        if calls["n"] == 2:
            raise NetworkError("timeout")
        return await orig(**kw)

    bot.send_message = second_fails
    assert await send_moderation_due(bot, db, s, now=NOW) == 0
    assert bot.deleted == [(1, 101)] and db.get_vacancy(vid).moderation_msg is None


# ================================================================ 18. hisobot bandi xatoda bo'shatiladi

def RS(**kw):
    import tempfile
    base = dict(bot_token="x", channel_id="-1001", group_id="-1002", admin_ids=[7], report_chat_ids=[7],
                channel_username="vacancyhub_uz", moderation=True, source_channels=["kanal_a"],
                reports_dir=tempfile.mkdtemp())
    base.update(kw)
    return Settings(**base)


def ts(y, mo, d, h=12, mi=0):
    return datetime(y, mo, d, h, mi, tzinfo=reports.TZ).timestamp()


class RBot:
    def __init__(self):
        self.sent = []

    async def get_chat_member_count(self, chat):
        return 10

    async def send_message(self, chat, text, **kw):
        self.sent.append((chat, text))


async def test_report_build_error_releases_claim(db, monkeypatch):
    real, state = reports.build, {"fail": 1}

    async def flaky(*a, **kw):
        if state["fail"]:
            state["fail"] -= 1
            raise RuntimeError("compute xatosi")
        return await real(*a, **kw)

    monkeypatch.setattr(reports, "build", flaky)
    s, bot, now = RS(), RBot(), ts(2026, 12, 1, 17, 30)
    assert await reports.run_due(bot, db, s, None, now=now) == []
    assert not db.report_sent("daily", "2026-12-01")                       # band bo'shatildi
    assert await reports.run_due(bot, db, s, None, now=now + 30) == ["daily"]
    assert len(bot.sent) == 1


async def test_report_build_error_gives_up_after_retries(db, monkeypatch):
    async def broken(*a, **kw):
        raise RuntimeError("doim xato")

    monkeypatch.setattr(reports, "build", broken)
    s, bot, now = RS(), RBot(), ts(2026, 12, 1, 17, 30)
    for i in range(reports.BUILD_RETRIES + 2):
        await reports.run_due(bot, db, s, None, now=now + 30 * i)
    assert db.report_sent("daily", "2026-12-01")                           # 3 urinishdan keyin to'xtadi
    assert db.get_meta("report_fail:daily:2026-12-01") == str(reports.BUILD_RETRIES)


# ================================================================ 19. uzun manba ro'yxatlari

def _weekly(db, s, n_sources):
    sources = [f"manba_kanal_{i:03d}" for i in range(n_sources)]
    p = {x.kind: x for x in reports.periods_for_day(date(2026, 12, 4), s)}["weekly"]
    db.add_item(source="manba_kanal_000", source_key="tg:m/1", source_url="u", text="t", links=[], fingerprint="f1")
    vid = db.add_vacancy(item_id=1, data={"title": "Kassir", "category": "sales"}, html="h", category="sales",
                         title_norm="kassir", company_norm="", contact_hashes=[], status="approved", now=p.end - 600)
    db.update_vacancy(vid, channel_msg_id=1001)
    db.mark_published(vid, {"title": "Kassir", "category": "sales"}, "manba_kanal_000", now=p.end - 300)
    m = reports.compute(db, s, p.start, p.end)
    subs = reports.subscribers(db, p.start, (100, 20))
    return p, m, subs, sources


def test_weekly_report_keeps_bot_status_with_80_sources(db):
    s = RS()
    p, m, subs, sources = _weekly(db, s, 80)
    text = reports.render(p, m, None, subs, {}, s, {}, now=p.end, sources=sources)
    assert len(text.encode("utf-16-le")) // 2 <= reports.MAX_LEN
    assert "⚙️ <b>Bot ishi</b>" in text and "3 soatdan beri o'qilmagan" in text
    assert "Bitta ham vakansiya bermagan: " in text
    assert text.count("va yana 69 ta") == 1 and text.count("va yana 70 ta") == 1   # 79 jim, 80 eskirgan
    assert "@manba_kanal_079" not in text


def test_report_truncates_middle_not_bot_section(db, monkeypatch):
    s = RS()
    p, m, subs, sources = _weekly(db, s, 5)
    full = reports.render(p, m, None, subs, {}, s, {}, now=p.end, sources=sources)
    monkeypatch.setattr(reports, "MAX_LEN", len(full) - 200)
    short = reports.render(p, m, None, subs, {}, s, {}, now=p.end, sources=sources)
    assert len(short) <= len(full) - 200
    assert short.startswith("📊") and "⚙️ <b>Bot ishi</b>" in short and short.endswith(full.rsplit("\n", 1)[1])


# ================================================================ 21. submit qaytgan item ID

def test_submit_uses_returned_item_id(db):
    from tests.test_submit import S as SS, full_data
    u = NS(id=555, first_name="Aziz", username="hr_contact_1", full_name="Aziz Karimov")
    s = SS()
    v1 = sb.submit(db, s, u, full_data(), now=NOW)
    v2 = sb.submit(db, s, u, full_data(), now=NOW)          # aynan shu millisekund
    i1, i2 = db.get_vacancy(v1).item_id, db.get_vacancy(v2).item_id
    assert i1 != i2
    keys = {r[0]: r[1] for r in db.conn.execute("SELECT id, source_key FROM items")}
    assert keys[i1] == f"direct:555:{int(NOW * 1000)}" and keys[i2] == f"direct:555:{int(NOW * 1000)}:1"
    assert db.get_vacancy(v2).status == "pending_moderation" and db.get_vacancy(v2).submitter_id == 555


# ================================================================ 25. try_post sanasi

async def test_try_post_uses_tashkent_date(monkeypatch):
    from app import try_post as tp
    seen = {}

    class LLM:
        provider, model = "fake", "fake-1"

        async def extract(self, *, text, links, source, today):
            seen["today"] = today
            return Extraction(is_vacancy=False, is_suspicious=False, vacancies=[])

    class FakeDT:
        @staticmethod
        def now(tz=None):
            base = datetime(2026, 12, 1, 20, 30, tzinfo=timezone.utc)     # Toshkentda 2-dekabr 01:30
            return base.astimezone(tz) if tz else base.replace(tzinfo=None)

    monkeypatch.setattr(tp, "load_settings", lambda need_telegram=False: Settings())
    monkeypatch.setattr(tp, "make_client", lambda s: LLM())
    monkeypatch.setattr(tp, "datetime", FakeDT)
    assert await tp.try_post(TWO_VACS, "kanal_a", False) == 0
    assert seen["today"] == "2026-12-02"


# ================================================================ 27. eski formalar tozalanadi

def test_cleanup_purges_stale_drafts(db):
    db.save_draft(1, "phone", {"phones": [PHONE_1]}, now=NOW - 3 * DAY)
    db.save_draft(2, "phone", {"phones": [PHONE_2]}, now=NOW - 3600)
    db.save_seeker_draft(3, "cities", {"name": "hr_contact_3"}, now=NOW - 3 * DAY)
    db.save_seeker_draft(4, "cities", {"name": "hr_contact_4"}, now=NOW - 3600)
    assert db.cleanup(7, now=NOW) == 2
    assert db.get_draft(1) is None and db.get_draft(2) is not None
    assert db.get_seeker_draft(3) is None and db.get_seeker_draft(4) is not None


# ================================================================ 28. bo'sh iz

def test_fingerprint_none_for_symbol_only_text(db):
    assert fingerprint("🔥🔥 !!! ✅ ...") is None and fingerprint("") is None
    assert fingerprint("Sotuvchi kerak") is not None
    a = add(db, "🔥🔥🔥")
    b = add(db, "✅✅ !!!")
    assert a.fingerprint is None and b.fingerprint is None
    db.set_item_status(a.id, "accepted")
    assert db.fingerprint_seen(None, since=0, before_id=b.id + 1) is False
    assert db.fingerprint_seen("", since=0, before_id=b.id + 1) is False


# ================================================================ health matni (User-facing 7)

def test_health_ai_counts_only_last_hour(db):
    for i in range(3):
        it = add(db, f"Vakansiya {i}: sotuvchi kerak. Tel: {PHONE_1}")
        db.schedule_item_retry(it.id, 2, NOW + 60, "429", now=NOW - 2 * 3600)    # eski qayta urinish
    assert "ai" not in health.problems(db, now=NOW, started_at=NOW)
    for i in range(3):
        it = add(db, f"Vakansiya yangi {i}: kassir kerak. Tel: {PHONE_2}")
        db.schedule_item_retry(it.id, 2, NOW + 60, "429", now=NOW - 60)
    text = health.problems(db, now=NOW, started_at=NOW)["ai"]
    assert "Oxirgi soatda 3 ta post xato berib, qayta urinishda" in text and "AI'dan o'tmadi" not in text


# ================================================================ UI uchun db yordamchilari

def test_pending_moderation_rows_order_and_limit(db):
    a = pending(db)
    b = pending(db)
    db.update_vacancy(a, now=NOW)
    db.conn.execute("UPDATE vacancies SET created_at=? WHERE id=?", (NOW + 10, a))
    approved(db)
    rows = db.pending_moderation_rows()
    assert [r.id for r in rows] == [b, a] and rows[0].item_source == "kanal_a"
    assert [r.id for r in db.pending_moderation_rows(limit=1)] == [b]


async def test_reset_moderation_msg_resends(db):
    vid = pending(db)
    s, bot = settings(moderation_chat_ids=[1]), Bot()
    await send_moderation_due(bot, db, s, now=NOW)
    assert await send_moderation_due(bot, db, s, now=NOW + 5) == 0
    assert db.reset_moderation_msg(vid) is True
    assert db.get_vacancy(vid).moderation_msg is None
    assert await send_moderation_due(bot, db, s, now=NOW + 6) == 1 and len(bot.sent) == 2
    assert db.reset_moderation_msg(approved(db)) is False                  # faqat pending


def test_reject_pending_by_submitter(db):
    p = approved(db, submitter=555, status="pending_moderation")
    a = approved(db, submitter=555)                                         # approved, hali kanalga chiqmagan
    live = approved(db, submitter=555)
    db.update_vacancy(live, channel_msg_id=900)                             # kanalga yuborilgan: tegilmaydi
    pub = approved(db, submitter=555, status="published")
    other = approved(db, submitter=777, status="pending_moderation")
    out = db.reject_pending_by_submitter(555, "bloklandi", now=NOW)
    assert sorted(v.id for v in out) == sorted([p, a])
    assert all(v.status == "rejected" and v.reason == "bloklandi" for v in out)
    st = {v: db.vacancy_status(v) for v in (p, a, live, pub, other)}
    assert st == {p: "rejected", a: "rejected", live: "approved", pub: "published", other: "pending_moderation"}
    assert db.reject_pending_by_submitter(555, "bloklandi") == []


# ================================================================ 11. javobi yo'qolgan kanal yuborishi

def _lost_reply_bot(db):
    """Kanalga xabar YETADI, lekin javob o'rniga TimedOut keladi (bir marta)."""
    from telegram.error import TimedOut
    bot, state = Bot(), {"done": False}

    def boom(chat):
        if chat == "@kanal" and not state["done"]:
            state["done"] = True
            raise TimedOut()
    bot.on_send = boom
    return bot


def _page(mid, html):
    return (f'<div class="tgme_widget_message" data-post="vacancyhub_uz/{mid}">'
            f'<div class="tgme_widget_message_text js-message_text" dir="auto">{html}</div></div>')


async def test_timed_out_channel_send_is_not_blindly_resent(db, monkeypatch):
    from app import publisher
    vid = approved(db, title="Kassir")
    db.update_vacancy(vid, html="<b>Kassir</b>\nSavdo markazi\n\n<b>Maosh:</b> 5 000 000 so'm")
    bot = _lost_reply_bot(db)
    await publish_due(bot, db, settings())
    v = db.get_vacancy(vid)
    assert v.channel_msg_id is None and v.reason.startswith(publisher.UNCERTAIN_PREFIX)
    nxt = db.conn.execute("SELECT next_attempt_at FROM vacancies WHERE id=?", (vid,)).fetchone()[0]
    assert nxt >= time.time() + publisher.UNCERTAIN_MIN_DELAY - 5
    lost_mid = bot._mid

    async def page(username):
        assert username == "vacancyhub_uz"
        return _page(lost_mid - 1, "<b>Boshqa</b>") + _page(lost_mid, "<b>Kassir</b><br/>Savdo markazi<br/><br/>"
                                                                       "<b>Maosh:</b> 5 000 000 so&#39;m")
    monkeypatch.setattr(publisher, "fetch_channel_page", page)
    db.update_vacancy(vid, next_attempt_at=None)
    assert await publish_due(bot, db, settings()) == 1
    v = db.get_vacancy(vid)
    assert v.status == "published" and v.channel_msg_id == lost_mid
    assert [c for c, *_ in bot.sent].count("@kanal") == 1          # kanalga qayta yuborilmadi
    assert [c for c, *_ in bot.sent].count("-1001") == 1


async def test_timed_out_channel_send_resent_when_not_in_channel(db, monkeypatch):
    from app import publisher
    vid = approved(db, title="Oshpaz")
    bot = Bot()
    from telegram.error import TimedOut
    bot.fail["@kanal"] = (TimedOut(), 1)                             # xabar umuman yetmagan
    await publish_due(bot, db, settings())

    async def page(username):
        return _page(90, "<b>Boshqa vakansiya</b>")
    monkeypatch.setattr(publisher, "fetch_channel_page", page)
    db.update_vacancy(vid, next_attempt_at=None)
    assert await publish_due(bot, db, settings()) == 1
    assert [c for c, *_ in bot.sent].count("@kanal") == 1
    assert db.get_vacancy(vid).status == "published"


async def test_uncertain_send_waits_when_channel_page_unavailable(db, monkeypatch):
    from app import publisher
    vid = approved(db, title="Haydovchi")
    db.update_vacancy(vid, reason=publisher.UNCERTAIN_PREFIX + "Timed out")

    async def page(username):
        raise httpx.ConnectError("yo'q")
    monkeypatch.setattr(publisher, "fetch_channel_page", page)
    bot = Bot()
    await publish_due(bot, db, settings())
    v = db.get_vacancy(vid)
    assert bot.sent == [] and v.status == "approved"
    assert v.reason.startswith(publisher.UNCERTAIN_PREFIX)           # belgi saqlandi, keyin yana tekshiradi


def test_channel_msg_taken(db):
    a, b = approved(db), approved(db, title="Kassir")
    db.update_vacancy(a, channel_msg_id=77)
    assert db.channel_msg_taken(77, exclude_id=b) and not db.channel_msg_taken(77, exclude_id=a)
    assert not db.channel_msg_taken(78)


# ================================================================ 12 soatlik moderatsiya eslatmasi

async def test_stale_moderation_reminder_once_a_day(db):
    from app.publisher import STALE_MODERATION, remind_stale_moderation
    s, bot = settings(moderation_chat_ids=[1, 2]), Bot()
    pending(db)
    assert await remind_stale_moderation(bot, db, s, now=NOW + 3600) is False      # hali 12 soat emas
    assert await remind_stale_moderation(bot, db, s, now=NOW + STALE_MODERATION + 60) is True
    assert [c for c, *_ in bot.sent] == [1, 2] and "/navbat" in bot.sent[0][2] and "1 ta" in bot.sent[0][2]
    assert await remind_stale_moderation(bot, db, s, now=NOW + STALE_MODERATION + 7200) is False   # kuniga bir
    assert await remind_stale_moderation(bot, db, s, now=NOW + STALE_MODERATION + DAY + 120) is True
    assert len(bot.sent) == 4


async def test_stale_moderation_reminder_silent_when_queue_empty(db):
    from app.publisher import remind_stale_moderation
    bot = Bot()
    assert await remind_stale_moderation(bot, db, settings(), now=NOW + DAY) is False
    assert bot.sent == []


# ================================================================ 30a. boshqa manba kanallar aloqa emas

def test_known_channels_are_not_contacts():
    from app.validate import clean_vacancy
    text = ("Sotuvchi kerak. Murojaat: @hr_contact_1. Yana ishlar: @ishbor, e'lon berish: @ishbor_bot, "
            "https://t.me/ishbor_admin va bizning kanal @vacancyhub_uz. Ariza bot: @MudarrisHR_bot")
    raw = Vacancy(title="Sotuvchi", category="sales",
                  telegram_contacts=["@hr_contact_1", "@ishbor", "@ishbor_bot", "@vacancyhub_uz", "@MudarrisHR_bot"],
                  apply_links=["https://t.me/ishbor_admin"])
    v = clean_vacancy(raw, post_text=text, links=[], source_channel="kanal_a", single_vacancy=True,
                      known_channels=["ishbor", "Kanal_B", "vacancyhub_uz"])
    assert v.telegram_contacts == ["@hr_contact_1", "@MudarrisHR_bot"]   # ish beruvchining boti qoladi
    assert v.apply_links == []
    # known_channels berilmasa avvalgidek
    v2 = clean_vacancy(raw, post_text=text, links=[], source_channel="kanal_a", single_vacancy=True)
    assert "@ishbor" in v2.telegram_contacts
