"""Ish qidiruvchi obunasi: profil formasi, moslik, yuborish."""
from types import SimpleNamespace as NS

import pytest
from telegram.error import BadRequest, Forbidden

from app import alerts as al
from app import reports
from app import submit as sb
from app.bot_public import Public
from app.config import Settings
from app.db import Database

CH, GR = "-1001", "-1002"
NOW = 1_800_000_000.0


def S(**kw):
    base = dict(bot_token="x", channel_id=CH, group_id=GR, admin_ids=[7], admin_chat_id=7,
                channel_username="vacancyhub_uz", moderation=True)
    base.update(kw)
    return Settings(**base)


@pytest.fixture
def db():
    d = Database(":memory:")
    yield d
    d.close()


def F(**kw):
    base = dict(title="Python dasturchi", category="it", city="Toshkent", level="junior", work_format="office",
                salary_from=8_000_000, salary_to=12_000_000, salary_currency="UZS")
    base.update(kw)
    return base


# ---------------------------------------------------------------- moslik

def test_matches_basic():
    p = {"categories": ["it"], "cities": ["Toshkent"]}
    assert al.matches(p, F())
    assert not al.matches(p, F(category="sales"))
    assert not al.matches(p, F(city="Samarqand"))
    assert al.matches({}, F(category="sales", city=None))          # hammasi farqi yo'q


def test_matches_remote_option():
    p = {"cities": ["Samarqand", "remote"]}
    assert al.matches(p, F(city=None, work_format="remote"))
    assert al.matches(p, F(city="Toshkent", work_format="remote"))
    assert not al.matches(p, F(city="Toshkent", work_format="office"))
    assert al.matches(p, F(city=None, work_format=None))            # shahri yozilmagan vakansiya mos keladi
    assert al.matches({"cities": ["remote"]}, F(city=None, work_format="remote"))
    assert not al.matches({"cities": ["remote"]}, F(city=None, work_format="office"))   # faqat masofaviy: ofis emas
    assert al.matches({"cities": ["remote"]}, F(city=None, work_format=None))


def test_matches_level_format_unknown_passes():
    p = {"levels": ["intern", "junior"], "formats": ["remote"]}
    assert al.matches(p, F(level=None, work_format=None))
    assert not al.matches(p, F(level="senior", work_format=None))
    assert not al.matches(p, F(level=None, work_format="office"))


def test_matches_salary():
    p = {"min_salary": {"value": 10_000_000, "currency": "UZS"}}
    assert al.matches(p, F())                                      # 12 mln gacha
    assert not al.matches(p, F(salary_from=5_000_000, salary_to=7_000_000))
    assert al.matches(p, F(salary_from=None, salary_to=None, salary_currency=None))   # maoshi yozilmagan
    assert al.matches(p, F(salary_from=500, salary_to=800, salary_currency="USD"))    # boshqa valyuta


def test_matches_keywords():
    p = {"keywords": ["python", "junior"]}
    assert al.matches(p, F(title="Junior Backend"))
    assert al.matches(p, F(title="Python Developer"))
    assert not al.matches(p, F(title="Buxgalter"))
    assert al.matches({"keywords": ["бухгалтер"]}, F(title="Bosh buxgalter"))   # kirill yozuvi ham


def test_toggle_limits():
    step = al.ASTEP["categories"]
    d = {}
    for c in ("it", "sales", "design"):
        d = al.toggle(d, step, c)
    with pytest.raises(sb.InputError):
        al.toggle(d, step, "legal")
    d = al.toggle(d, step, "it")
    assert d["categories"] == ["sales", "design"]
    with pytest.raises(sb.InputError):
        al.toggle(d, step, "nope")
    assert al.set_any(d, step)["categories"] == []


def test_apply_text_salary_and_keywords():
    d = al.apply_text({}, al.ASTEP["min_salary"], "5 mln")
    assert d["min_salary"] == {"value": 5_000_000, "currency": "UZS"}
    d = al.apply_text({}, al.ASTEP["keywords"], "Python, QA ;  sql")
    assert d["keywords"] == ["python", "qa", "sql"]
    with pytest.raises(sb.InputError):
        al.apply_text({}, al.ASTEP["categories"], "IT")


def test_summary_text():
    p = {"name": "Aziz", "categories": ["it"], "cities": ["Toshkent", "remote"], "levels": [],
         "formats": [], "min_salary": {"value": 700, "currency": "USD"}, "keywords": ["python"]}
    t = al.summary_text(p)
    assert "Obuna: Aziz" in t and "IT va dasturlash" in t and "Toshkent + masofaviy" in t
    assert "$700 dan" in t and "Daraja: farqi yo'q" in t and "python" in t


# ---------------------------------------------------------------- forma oqimi

class Msg:
    def __init__(self, log, user, text=None):
        self.log, self.from_user, self.text = log, user, text
        self.chat = NS(type="private", id=user.id)
        self.contact = self.location = self.caption = self.forward_origin = None

    async def reply_text(self, text, **kw):
        self.log.append((text, kw.get("reply_markup")))
        return Msg(self.log, self.from_user)


class Query:
    def __init__(self, log, user, data):
        self.from_user, self.data, self.answers, self.markups = user, data, [], []
        self.message = Msg(log, user)

    async def answer(self, text=None, show_alert=False):
        self.answers.append(text)

    async def edit_message_reply_markup(self, reply_markup=None):
        self.markups.append(reply_markup)


def U(uid=555):
    return NS(id=uid, first_name="Aziz", username="aziz", full_name="Aziz K")


async def say(pub, log, u, text):
    await pub.on_message(NS(effective_user=u, effective_message=Msg(log, u, text)), NS(args=[]))


async def tap(pub, log, u, data):
    q = Query(log, u, data)
    await pub.on_alert_callback(NS(callback_query=q), NS())
    return q


async def test_alert_flow_save_and_recent(db):
    s, log, u = S(), [], U()
    pub = Public(s, db, {7})
    db.add_item(source="x", source_key="tg:x/1", source_url="u", text="t", links=[], fingerprint="f1")
    vid = db.add_vacancy(item_id=1, data=F(), html="<b>Python</b>", category="it", title_norm="python",
                         company_norm="", contact_hashes=[], status="approved", now=NOW)
    db.update_vacancy(vid, channel_msg_id=77)
    db.mark_published(vid, F(), "x")
    await pub.start(NS(effective_user=u, effective_message=Msg(log, u)), NS(args=["alert"]))
    assert "Obunani sozlaymiz" in log[1][0]                     # kanal tugmasidan: uzun salomsiz, to'g'ri obunaga
    assert db.get_seeker_draft(u.id)["step"] == "name"
    await say(pub, log, u, "Aziz")
    q = await tap(pub, log, u, "al:t:categories:it")
    assert any(b.text.startswith("✅ ") for row in q.markups[-1].inline_keyboard for b in row)
    await tap(pub, log, u, "al:d:categories")
    await tap(pub, log, u, "al:t:cities:Toshkent")
    await tap(pub, log, u, "al:d:cities")
    await tap(pub, log, u, "al:a:levels")
    await tap(pub, log, u, "al:a:formats")
    await say(pub, log, u, "kelishamiz")                      # noto'g'ri maosh
    assert "⚠️" in log[-2][0] and db.get_seeker_draft(u.id)["step"] == "min_salary"
    await say(pub, log, u, "5 mln")
    await tap(pub, log, u, "al:a:keywords")
    assert db.get_seeker_draft(u.id)["step"] == "summary" and "Obuna: Aziz" in log[-1][0]
    # o'zgartirish: shaharni qayta tanlab xulosaga qaytadi
    await tap(pub, log, u, "al:edit")
    await tap(pub, log, u, "al:e:cities")
    await tap(pub, log, u, "al:t:cities:remote")
    await tap(pub, log, u, "al:d:cities")
    assert db.get_seeker_draft(u.id)["step"] == "summary" and "Toshkent + masofaviy" in log[-1][0]
    await tap(pub, log, u, "al:save")
    sub = db.get_subscription(u.id)
    assert sub["active"] and sub["profile"]["categories"] == ["it"]
    assert "Obuna saqlandi" in log[-1][0] and "t.me/vacancyhub_uz/77" in log[-1][0]   # oxirgi 3 kundagi mosi
    # menyu tugmasi: saqlangan obunani boshqarish
    await say(pub, log, u, sb.BTN_ALERT)
    assert "Holati: faol" in log[-1][0]
    await tap(pub, log, u, "al:pause")
    assert not db.get_subscription(u.id)["active"]
    await tap(pub, log, u, "al:del")
    assert db.get_subscription(u.id) is None


async def test_change_prefills_profile(db):
    s, log, u = S(), [], U()
    pub = Public(s, db, set())
    db.save_subscription(u.id, {"name": "Aziz", "categories": ["it"]})
    await tap(pub, log, u, "al:change")
    assert db.get_seeker_draft(u.id)["data"]["categories"] == ["it"]


async def test_cancel_clears_seeker_draft(db):
    s, log, u = S(), [], U()
    pub = Public(s, db, set())
    await say(pub, log, u, sb.BTN_ALERT)
    assert db.get_seeker_draft(u.id)
    await say(pub, log, u, sb.BTN_CANCEL)
    assert db.get_seeker_draft(u.id) is None


async def test_vacancy_form_and_alert_form_dont_mix(db):
    s, log, u = S(), [], U()
    pub = Public(s, db, set())
    await say(pub, log, u, sb.BTN_ALERT)
    await say(pub, log, u, sb.BTN_POST)
    assert db.get_seeker_draft(u.id) is None and db.get_draft(u.id)["step"] == "title"
    await say(pub, log, u, "Kassir")
    assert db.get_draft(u.id)["data"]["title"] == "Kassir"


# ---------------------------------------------------------------- yuborish

class Bot:
    def __init__(self, forward_err=None, blocked=()):
        self.forwarded, self.sent = [], []
        self.forward_err, self.blocked = forward_err, set(blocked)

    async def forward_message(self, chat_id, from_chat_id, message_id):
        if chat_id in self.blocked:
            raise Forbidden("bot was blocked by the user")
        if self.forward_err:
            raise self.forward_err
        self.forwarded.append((chat_id, message_id))

    async def send_message(self, chat_id, text, parse_mode=None):
        self.sent.append((chat_id, text))


def publish(db, i, at, **facts):
    db.add_item(source="x", source_key=f"tg:x/{i}", source_url="u", text="t", links=[], fingerprint=f"f{i}")
    iid = db.conn.execute("SELECT id FROM items WHERE source_key=?", (f"tg:x/{i}",)).fetchone()[0]
    f = F(**facts)
    vid = db.add_vacancy(item_id=iid, data=f, html=f"<b>{f['title']}</b>", category=f["category"], title_norm="t",
                         company_norm="", contact_hashes=[], status="approved", now=at - 100)
    db.update_vacancy(vid, channel_msg_id=100 + i)
    db.mark_published(vid, f, "x", now=at)
    return vid


async def test_run_once_first_run_skips_old(db):
    publish(db, 1, NOW - 50)
    db.save_subscription(5, {"categories": ["it"]})
    bot = Bot()
    assert await al.run_once(bot, db, S(), now=NOW) == 0 and bot.forwarded == []
    publish(db, 2, NOW + 10)
    assert await al.run_once(bot, db, S(), now=NOW + 20) == 1
    assert bot.forwarded == [(5, 102)]
    assert await al.run_once(bot, db, S(), now=NOW + 30) == 0      # ikki marta yuborilmaydi


async def test_run_once_matching_and_order_by_publish_time(db):
    s, bot = S(), Bot()
    await al.run_once(bot, db, s, now=NOW)
    db.save_subscription(5, {"categories": ["it"]})
    db.save_subscription(6, {"categories": ["sales"]})
    db.add_item(source="x", source_key="tg:x/late", source_url="u", text="t", links=[], fingerprint="late")
    late = db.add_vacancy(item_id=1, data=F(), html="h", category="it", title_norm="t", company_norm="",
                          contact_hashes=[], status="approved", now=NOW - 1000)   # kichik ID, kech tasdiqlangan
    publish(db, 3, NOW + 10, category="sales")
    assert await al.run_once(bot, db, s, now=NOW + 20) == 1
    db.update_vacancy(late, channel_msg_id=555)
    db.mark_published(late, F(), "x", now=NOW + 30)
    assert await al.run_once(bot, db, s, now=NOW + 40) == 1
    assert bot.forwarded == [(6, 103), (5, 555)]


async def test_forward_fallback_and_blocked(db):
    s = S()
    await al.run_once(Bot(), db, s, now=NOW)
    db.save_subscription(5, {})
    db.save_subscription(6, {})
    publish(db, 4, NOW + 10, title="Kassir")
    bot = Bot(forward_err=BadRequest("message to forward not found"), blocked={6})
    await al.run_once(bot, db, s, now=NOW + 20)
    assert bot.sent == [(5, "<b>Kassir</b>")]
    assert not db.get_subscription(6)["active"] and db.get_subscription(5)["active"]


async def test_daily_cap_and_banned(db, monkeypatch):
    s = S()
    monkeypatch.setattr(al, "DAILY_CAP", 2)
    await al.run_once(Bot(), db, s, now=NOW)
    db.save_subscription(5, {})
    db.touch_user(9, "Spam", None)
    db.set_banned(9)
    db.save_subscription(9, {})
    for i in range(3):
        publish(db, 10 + i, NOW + 10 + i)
    bot = Bot()
    await al.run_once(bot, db, s, now=NOW + 20)
    assert [c for c, _ in bot.forwarded] == [5, 5]


async def test_report_line(db):
    s = S()
    await al.run_once(Bot(), db, s, now=NOW)
    db.save_subscription(5, {}, now=NOW)
    publish(db, 20, NOW + 10)
    await al.run_once(Bot(), db, s, now=NOW + 20)
    m = reports.compute(db, s, NOW - 100, NOW + 100)
    assert m["alerts"] == {"active": 1, "new": 1, "sent": 1, "users": 1}
    p = reports.Period("daily", "k", NOW - 100, NOW + 100, NOW + 100)
    text = reports.render(p, m, None, reports.subscribers(db, p.start, (1, 1)), {}, s, {}, now=NOW + 100)
    assert "Vakansiya obunasi: 1 faol (+1 yangi), 1 ta vakansiya 1 kishiga yuborildi" in text
