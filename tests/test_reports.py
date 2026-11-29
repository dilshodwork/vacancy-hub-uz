"""Hisobotlar: jadval, davrlar, obunachilar o'sishi, bir marta yuborish, formatlash."""
import json
import os
import tempfile
from datetime import date, datetime, timedelta

import pytest

from app import reports
from app.bot import record_member_event
from app.config import Settings
from app.db import Database
from app.reports import TZ

CH, GR = "-1001", "-1002"


def S(**kw):
    base = dict(bot_token="x", channel_id=CH, group_id=GR, admin_ids=[7], report_chat_ids=[7],
                channel_username="vacancyhub_uz", moderation=True,
                source_channels=["ishmi_ish", "pdpcareers", "unilance"], reports_dir=tempfile.mkdtemp())
    base.update(kw)
    return Settings(**base)


def ts(y, mo, d, h=12, mi=0):
    return datetime(y, mo, d, h, mi, tzinfo=TZ).timestamp()


@pytest.fixture
def db():
    d = Database(":memory:")
    yield d
    d.close()


_n = {"i": 0}


def publish(db, at, *, category="it", city="Toshkent", salary=None, cur="UZS", source="ishmi_ish",
            company=None, title="Python dasturchi", level=None, fmt=None, msg=None, moderated=None):
    _n["i"] += 1
    i = _n["i"]
    db.add_item(source=source, source_key=f"tg:{source}/{i}", source_url="u", text="t", links=[], fingerprint=f"f{i}")
    item_id = db.conn.execute("SELECT id FROM items WHERE source_key=?", (f"tg:{source}/{i}",)).fetchone()[0]
    data = {"title": title, "category": category, "city": city, "company": company, "level": level,
            "work_format": fmt, "salary_from": salary, "salary_currency": cur if salary else None,
            "phones": ["+998901234567"]}
    vid = db.add_vacancy(item_id=item_id, data=data, html="<b>x</b>", category=category, title_norm=title,
                         company_norm="", contact_hashes=[], status="approved", now=at - 600)
    db.update_vacancy(vid, channel_msg_id=msg or 1000 + i, group_msg_id=2000 + i, moderated_at=moderated)
    db.mark_published(vid, data, source, now=at)
    return vid


class FakeBot:
    def __init__(self, ch=100, gr=20):
        self.counts = {CH: ch, GR: gr}
        self.sent = []

    async def get_chat_member_count(self, chat):
        return self.counts[chat]

    async def send_message(self, chat, text, **kw):
        self.sent.append((chat, text))


# ---------------------------------------------------------------- jadval

def test_daily_every_day_weekly_friday_monthly_last_day():
    s = S()
    kinds = lambda d: [p.kind for p in reports.periods_for_day(d, s)]
    assert kinds(date(2026, 12, 1)) == ["daily"]                      # seshanba
    assert kinds(date(2026, 12, 4)) == ["daily", "weekly"]            # juma
    assert kinds(date(2026, 11, 30)) == ["daily", "monthly"]          # dushanba, oy oxiri
    assert kinds(date(2027, 4, 30)) == ["daily", "weekly", "monthly"]  # juma va oy oxiri


def test_period_boundaries_follow_daily_reports():
    s = S()
    ps = {p.kind: p for p in reports.periods_for_day(date(2026, 12, 4), s)}
    assert ps["daily"].start == ts(2026, 12, 3, 17, 30) and ps["daily"].end == ts(2026, 12, 4, 17, 30)
    assert ps["daily"].fire_at == ts(2026, 12, 4, 17, 30)
    # haftalik = jumadan jumagacha: o'tgan juma 17:30 dan shu juma 17:30 gacha, yuborish 18:00
    assert ps["weekly"].start == ts(2026, 11, 27, 17, 30) and ps["weekly"].end == ts(2026, 12, 4, 17, 30)
    assert ps["weekly"].fire_at == ts(2026, 12, 4, 18, 0)
    m = {p.kind: p for p in reports.periods_for_day(date(2026, 11, 30), s)}["monthly"]
    assert m.start == ts(2026, 10, 31, 17, 30) and m.end == ts(2026, 11, 30, 17, 30)
    assert m.fire_at == ts(2026, 11, 30, 18, 30) and m.key == "2026-11"


def test_custom_times():
    s = S(daily_report_time="09:00", weekly_report_time="09:15")
    ps = {p.kind: p for p in reports.periods_for_day(date(2026, 12, 4), s)}
    assert ps["daily"].fire_at == ts(2026, 12, 4, 9, 0)
    assert ps["weekly"].fire_at == ts(2026, 12, 4, 9, 15)


def test_due_only_after_fire_time_and_within_grace(db):
    s = S()
    assert reports.due_periods(db, s, ts(2026, 12, 1, 17, 29)) == []
    assert [p.kind for p in reports.due_periods(db, s, ts(2026, 12, 1, 17, 30))] == ["daily"]
    assert reports.due_periods(db, s, ts(2026, 12, 1, 23, 31)) == []      # 6 soatdan keyin endi yuborilmaydi
    # yarim tundan keyin ham kechagi hisobot (grace ichida) ketadi
    s2 = S(daily_report_time="21:00")
    assert [p.key for p in reports.due_periods(db, s2, ts(2026, 12, 2, 1, 0))] == ["2026-12-01"]


def test_report_day_assignment():
    s = S()
    assert reports.report_day(ts(2026, 11, 29, 18, 0), s) == date(2026, 11, 30)   # yakshanba kechqurun -> dushanba
    assert reports.report_day(ts(2026, 11, 30, 17, 29), s) == date(2026, 11, 30)
    assert reports.report_day(ts(2026, 11, 30, 17, 31), s) == date(2026, 12, 1)


# ---------------------------------------------------------------- yuborish

async def test_run_due_sends_once_and_stores_snapshot(db):
    s, bot = S(), FakeBot(ch=120, gr=30)
    db.add_member_snapshot("daily", 100, 25, now=ts(2026, 11, 30, 17, 30))
    publish(db, ts(2026, 12, 1, 10), salary=8_000_000)
    now = ts(2026, 12, 1, 17, 30) + 20
    assert await reports.run_due(bot, db, s, None, now=now) == ["daily"]
    assert len(bot.sent) == 1
    text = bot.sent[0][1]
    assert "Kunlik hisobot" in text and "<b>120</b> obunachi (+20)" in text and "<b>30</b> a'zo (+5)" in text
    assert "Kanalga joylandi: <b>1</b>" in text
    # qayta chaqirilsa (yoki bot qayta ishga tushsa) ikkinchi marta ketmaydi
    assert await reports.run_due(bot, db, s, None, now=now + 60) == []
    assert len(bot.sent) == 1
    snap = db.member_snapshot_for(now)
    assert snap["kind"] == "daily" and snap["channel_members"] == 120
    row = db.conn.execute("SELECT data FROM reports WHERE kind='daily'").fetchone()
    assert json.loads(row[0])["published"] == 1


async def test_next_daily_uses_previous_daily_number(db):
    """Dilshod aytgan hisob: bugungi o'sish = hozirgi son - kechagi hisobotdagi son."""
    s, bot = S(), FakeBot(ch=120, gr=30)
    await reports.run_due(bot, db, s, None, now=ts(2026, 12, 1, 17, 30))
    bot.counts[CH] = 131
    await reports.run_due(bot, db, s, None, now=ts(2026, 12, 2, 17, 30))
    assert "<b>131</b> obunachi (+11)" in bot.sent[-1][1]


async def test_first_report_counts_from_baseline(db):
    s, bot = S(), FakeBot(ch=50, gr=10)
    await reports.ensure_baseline(bot, db, s, now=ts(2026, 12, 1, 3, 0))
    bot.counts[CH] = 57
    await reports.run_due(bot, db, s, None, now=ts(2026, 12, 1, 17, 30))
    text = bot.sent[-1][1]
    assert "(+7)" in text and "01.12 03:00 dan boshlangan" in text


async def test_no_snapshot_no_delta(db):
    s, bot = S(), FakeBot()
    await reports.run_due(bot, db, s, None, now=ts(2026, 12, 1, 17, 30))
    assert "<b>100</b> obunachi\n" in bot.sent[-1][1]


async def test_weekly_and_monthly_sum_of_dailies(db):
    s, bot = S(), FakeBot()
    # o'tgan juma 17:00 (oldingi haftaga), o'tgan juma 18:00 (shanbaga tushadi), yakshanba, seshanba,
    # juma 17:00, juma 17:45 (keyingi haftaga)
    for at in [ts(2026, 11, 27, 17), ts(2026, 11, 27, 18), ts(2026, 11, 29, 10), ts(2026, 12, 1, 9),
               ts(2026, 12, 4, 17), ts(2026, 12, 4, 17, 45)]:
        publish(db, at)
    p = {x.kind: x for x in reports.periods_for_day(date(2026, 12, 4), s)}["weekly"]
    m = reports.compute(db, s, p.start, p.end)
    assert m["published"] == 4
    assert m["by_day"] == {"2026-11-28": 1, "2026-11-29": 1, "2026-12-01": 1, "2026-12-04": 1}
    text = reports.render(p, m, None, reports.subscribers(db, p.start, (100, 20)), {}, s, {}, now=p.end)
    assert "Sh 1 · Ya 1 · Du 0 · Se 1 · Ch 0 · Pa 0 · Ju 1" in text
    assert "28-noyabrdan 4-dekabrgacha" in text


async def test_report_recipients_and_forbidden(db):
    from telegram.error import Forbidden

    class B(FakeBot):
        async def send_message(self, chat, text, **kw):
            if chat == 8:
                raise Forbidden("blocked")
            self.sent.append((chat, text))

    s, bot = S(report_chat_ids=[7, 8]), B()
    assert await reports.run_due(bot, db, s, None, now=ts(2026, 12, 1, 17, 30)) == ["daily"]
    assert [c for c, _ in bot.sent] == [7]


async def test_disabled(db):
    assert await reports.run_due(FakeBot(), db, S(reports_enabled=False), None, now=ts(2026, 12, 1, 17, 30)) == []


# ---------------------------------------------------------------- hisob-kitob

def test_compute_breakdowns(db):
    s = S()
    day = ts(2026, 12, 1, 10)
    publish(db, day, category="it", salary=10_000_000, company="Uzum", level="junior", fmt="remote")
    publish(db, day, category="it", salary=12_000_000, company="Uzum", source="pdpcareers")
    publish(db, day, category="design", city=None, salary=6_000_000, fmt="office")
    publish(db, day, category="sales", salary=1500, cur="USD")
    m = reports.compute(db, s, day - 3600, day + 3600)
    assert m["published"] == 4
    assert m["topics"] == {"it": 2, "marketing": 1, "sales": 1}      # dizayn marketing bo'limida
    assert m["salary"]["with"] == 4 and m["salary"]["median_uzs"] == 10_000_000
    assert m["salary"]["median_usd"] is None                         # 3 tadan kam
    assert m["salary"]["best"]["UZS"]["value"] == 12_000_000
    assert m["no_city"] == 1 and m["cities"]["Toshkent"] == 3
    assert m["companies"]["Uzum"] == 2
    assert m["sources"] == {"ishmi_ish": 3, "pdpcareers": 1}


def test_facts_survive_cleanup(db):
    publish(db, ts(2026, 11, 1, 10), salary=5_000_000)
    db.cleanup(7, now=ts(2026, 11, 30))
    assert db.conn.execute("SELECT data FROM vacancies").fetchone()[0] == "{}"
    m = reports.compute(db, S(), ts(2026, 10, 31), ts(2026, 11, 2))
    assert m["published"] == 1 and m["salary"]["median_uzs"] is None and m["salary"]["with"] == 1


def test_backfill_old_published(tmp_path):
    path = str(tmp_path / "b.db")
    d = Database(path)
    d.add_item(source="x", source_key="tg:x/1", source_url="u", text="t", links=[], fingerprint="f")
    vid = d.add_vacancy(item_id=1, data={"title": "Kassir", "category": "service"}, html="h", category="service",
                        title_norm="kassir", company_norm="", contact_hashes=[], status="approved", now=1000)
    d.update_vacancy(vid, now=5000, status="published", channel_msg_id=9)   # eski kod: published_at yo'q
    d.close()
    d = Database(path)
    r = d.conn.execute("SELECT published_at, facts FROM vacancies").fetchone()
    assert r[0] == 5000 and json.loads(r[1])["title"] == "Kassir" and json.loads(r[1])["source"] == "x"
    d.close()


def test_moderation_stats(db):
    day = ts(2026, 12, 1, 10)
    publish(db, day, moderated=day - 300)   # yaratilgan: day-600, kutish 300 s
    db.add_item(source="x", source_key="tg:x/r", source_url="u", text="t", links=[], fingerprint="r")
    iid = db.conn.execute("SELECT id FROM items WHERE source_key='tg:x/r'").fetchone()[0]
    rid = db.add_vacancy(item_id=iid, data={}, html="h", category="it", title_norm="a", company_norm="",
                         contact_hashes=[], status="rejected", now=day - 1000)
    db.update_vacancy(rid, moderated_at=day)
    mod = db.moderation_between(day - 3600, day + 3600)
    assert mod["approved"] == 1 and mod["rejected"] == 1
    assert mod["median_wait"] == 1000   # 300 va 1000 dan medianda kattasi (juft son)


def test_apply_moderation_sets_time(db):
    from app.publisher import apply_moderation
    db.add_item(source="x", source_key="tg:x/m", source_url="u", text="t", links=[], fingerprint="m")
    iid = db.conn.execute("SELECT id FROM items WHERE source_key='tg:x/m'").fetchone()[0]
    vid = db.add_vacancy(item_id=iid, data={}, html="h", category="it", title_norm="a", company_norm="",
                         contact_hashes=[], status="pending_moderation")
    apply_moderation(db, vid, True, "HR")
    assert db.conn.execute("SELECT moderated_at FROM vacancies WHERE id=?", (vid,)).fetchone()[0]


# ---------------------------------------------------------------- formatlash

def _render(db, kind="daily", views=None, n=3, **skw):
    s = S(**skw)
    d = date(2026, 12, 4) if kind != "monthly" else date(2026, 11, 30)
    p = {x.kind: x for x in reports.periods_for_day(d, s)}[kind]
    m = reports.compute(db, s, p.start, p.end)
    subs = reports.subscribers(db, p.start, (100, 20))
    return reports.render(p, m, None, subs, views if views is not None else {}, s, {}, now=p.end)


def test_render_views_top_and_links(db):
    a = publish(db, ts(2026, 12, 4, 9), title="Kassir <tez>", msg=55)
    publish(db, ts(2026, 12, 4, 10), title="Haydovchi", msg=56)
    text = _render(db, views={55: 1200, 56: 300})
    assert 'Jami: <b>1 500</b>' in text
    assert '1. <a href="https://t.me/vacancyhub_uz/55">Kassir &lt;tez&gt;</a>: 1 200' in text
    assert a


def test_render_views_failed(db):
    publish(db, ts(2026, 12, 4, 9))
    s = S()
    p = reports.periods_for_day(date(2026, 12, 4), s)[0]
    m = reports.compute(db, s, p.start, p.end)
    text = reports.render(p, m, None, reports.subscribers(db, p.start, (1, 1)), None, s, {}, now=p.end)
    assert "Bu safar o'qib bo'lmadi" in text


def test_render_empty_day_and_stale_source(db):
    s = S()
    p = reports.periods_for_day(date(2026, 12, 4), s)[0]
    m = reports.compute(db, s, p.start, p.end)
    text = reports.render(p, m, None, reports.subscribers(db, p.start, (1, 1)), {}, s,
                          {"ishmi_ish": p.end, "pdpcareers": p.end - 5 * 3600, "unilance": p.end}, now=p.end)
    assert "Kanalga joylandi: <b>0</b>" in text and "🗂" not in text
    assert "3 soatdan beri o'qilmagan: @pdpcareers" in text


def test_render_no_moderation_section_in_auto_mode(db):
    publish(db, ts(2026, 12, 4, 9))
    assert "Moderatsiya:" not in _render(db, moderation=False)
    assert "Moderatsiya:" in _render(db, moderation=True)


def test_weekly_lists_quiet_sources(db):
    publish(db, ts(2026, 12, 2, 9), source="ishmi_ish")
    text = _render(db, "weekly")
    assert "Bitta ham vakansiya bermagan: @pdpcareers, @unilance" in text


def test_monthly_sparkline_and_length_limit(db):
    for day in range(1, 31):
        for k in range(day % 5 + 1):
            publish(db, ts(2026, 11, day, 9, k), category=["it", "sales", "service", "education"][k % 4],
                    salary=5_000_000 + k * 1_000_000, company=f"Kompaniya {k}", city=["Toshkent", "Samarqand"][k % 2],
                    title="Juda uzun lavozim nomi " * 4)
    text = _render(db, "monthly", views={})
    assert "Oylik hisobot" in text and "Noyabr 2026" in text and "Kunlar bo'yicha: " in text
    assert len(text.encode("utf-16-le")) // 2 <= 4096
    assert "—" not in text and "–" not in text


def test_change_vs_previous():
    assert reports._change(12, 10) == " · ▲ 20% kechaga nisbatan"
    assert reports._change(5, 10, "weekly") == " · ▼ 50% o'tgan haftaga nisbatan"
    assert reports._change(5, 0) == ""


def test_money():
    assert reports._money(6_500_000, "UZS") == "6,5 mln so'm"
    assert reports._money(8_000_000, "UZS") == "8 mln so'm"
    assert reports._money(1500, "USD") == "$1 500"


# ---------------------------------------------------------------- obunachi hodisalari

class _M:
    def __init__(self, status, is_member=False):
        self.status, self.is_member = status, is_member


class _Chat:
    def __init__(self, cid, username=None):
        self.id, self.username = cid, username


class _CMU:
    def __init__(self, cid, old, new):
        self.chat, self.old_chat_member, self.new_chat_member = _Chat(cid), _M(old), _M(new)


def test_member_events(db):
    s = S()
    assert record_member_event(db, s, _CMU(-1001, "left", "member")) == "join"
    assert record_member_event(db, s, _CMU(-1001, "member", "left")) == "leave"
    assert record_member_event(db, s, _CMU(-1002, "left", "member")) == "join"
    assert record_member_event(db, s, _CMU(-1001, "member", "administrator")) is None   # lavozim o'zgardi
    assert record_member_event(db, s, _CMU(-999, "left", "member")) is None             # begona chat
    ev = db.member_events_between(0, 9e12)
    assert ev == {("channel", "join"): 1, ("channel", "leave"): 1, ("group", "join"): 1}


async def test_events_shown_only_when_tracked_whole_period(db):
    s, bot = S(), FakeBot()
    await reports.ensure_baseline(bot, db, s, now=ts(2026, 11, 30, 12))
    db.add_member_event("channel", "join", now=ts(2026, 12, 1, 9))
    db.add_member_event("channel", "join", now=ts(2026, 12, 1, 10))
    db.add_member_event("channel", "leave", now=ts(2026, 12, 1, 11))
    await reports.run_due(bot, db, s, None, now=ts(2026, 12, 1, 17, 30))
    assert "Kanalga qo'shildi 2, chiqdi 1" in bot.sent[-1][1]


def test_preview_periods():
    s = S()
    now = ts(2026, 12, 2, 11)   # chorshanba
    w = reports.preview_period("weekly", s, now)
    assert w.start == ts(2026, 11, 27, 17, 30) and w.end == now and w.preview
    # juma 17:30 dan keyin yangi hafta boshlanadi
    assert reports.preview_period("weekly", s, ts(2026, 12, 4, 19)).start == ts(2026, 12, 4, 17, 30)
    assert reports.preview_period("weekly", s, ts(2026, 12, 4, 10)).start == ts(2026, 11, 27, 17, 30)
    mo = reports.preview_period("monthly", s, now)
    assert mo.start == ts(2026, 11, 30, 17, 30)
    assert reports.preview_period("daily", s, now).start == now - 86400


# ---------------------------------------------------------------- oylik yakun fayli va tozalash

async def test_monthly_saves_file_and_prunes_month(db, tmp_path):
    s, bot = S(reports_dir=str(tmp_path)), FakeBot(ch=300, gr=40)
    db.add_member_snapshot("daily", 100, 10, now=ts(2026, 10, 31, 17, 30))
    # noyabr davomida kunlik va haftalik hisobotlar
    for d in range(1, 31):
        await reports.run_due(bot, db, s, None, now=ts(2026, 11, d, 17, 30) + 5)
    publish(db, ts(2026, 11, 10, 9))
    sent = await reports.run_due(bot, db, s, None, now=ts(2026, 11, 30, 18, 30) + 5)
    assert sent == ["monthly"]
    doc = json.load(open(tmp_path / "monthly" / "2026-11.json", encoding="utf-8"))
    assert doc["month"] == "2026-11" and doc["subscribers"]["d_channel"] == 200 and doc["published"] == 1
    assert "Oylik hisobot" in doc["text_html"]
    # noyabrning kunlik/haftalik yozuvlari o'chdi, oylik qoldi
    kinds = [r[0] for r in db.conn.execute("SELECT kind FROM reports")]
    assert kinds == ["monthly"]
    # oxirgi 7 kunlik snapshotlar qoladi: ertangi kunlik hisob kechagi songa tayanadi
    left = [r[0] for r in db.conn.execute("SELECT taken_at FROM member_snapshots WHERE kind='daily' ORDER BY taken_at")]
    assert left and min(left) >= ts(2026, 11, 23, 16, 0) and max(left) == ts(2026, 11, 30, 17, 30) + 5
    bot.counts[CH] = 310
    await reports.run_due(bot, db, s, None, now=ts(2026, 12, 1, 17, 30) + 5)
    assert "<b>310</b> obunachi (+10)" in bot.sent[-1][1]


async def test_next_monthly_shows_previous_month_growth(db, tmp_path):
    s, bot = S(reports_dir=str(tmp_path)), FakeBot(ch=300, gr=40)
    db.add_member_snapshot("daily", 100, 10, now=ts(2026, 10, 31, 17, 30))
    await reports.run_due(bot, db, s, None, now=ts(2026, 11, 30, 17, 30) + 5)
    await reports.run_due(bot, db, s, None, now=ts(2026, 11, 30, 18, 30) + 5)
    bot.counts[CH], bot.counts[GR] = 450, 55
    await reports.run_due(bot, db, s, None, now=ts(2026, 12, 31, 17, 30) + 5)
    await reports.run_due(bot, db, s, None, now=ts(2026, 12, 31, 18, 30) + 5)
    text = bot.sent[-1][1]
    assert "Oylik hisobot" in text and "<b>450</b> obunachi (+150)" in text
    assert "O'tgan oy (noyabr 2026) o'sish: kanal +200, guruh +30" in text
    assert os.path.exists(tmp_path / "monthly" / "2026-12.json") and os.path.exists(tmp_path / "monthly" / "2026-11.json")


async def test_prune_skipped_if_file_cannot_be_written(db, tmp_path):
    blocker = tmp_path / "x"
    blocker.write_text("fayl, papka emas")
    s, bot = S(reports_dir=str(blocker)), FakeBot()
    await reports.run_due(bot, db, s, None, now=ts(2026, 11, 30, 17, 30) + 5)
    await reports.run_due(bot, db, s, None, now=ts(2026, 11, 30, 18, 30) + 5)
    assert db.report_sent("daily", "2026-11-30")      # fayl yozilmadi, demak hech narsa o'chirilmadi
