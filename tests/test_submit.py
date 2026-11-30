"""To'g'ridan-to'g'ri e'lon (bot formasi), "Mening vakansiyalarim", reklama posti."""
import json
from types import SimpleNamespace as NS

import pytest

from app import promo, reports
from app import submit as sb
from app.bot_public import Public
from app.config import Settings
from app.db import Database
from app.publisher import apply_moderation, moderation_header, moderation_keyboard, publish_due, send_moderation_due
from app.reports import TZ
from datetime import datetime

CH, GR = "-1001", "-1002"


def S(**kw):
    base = dict(bot_token="x", channel_id=CH, group_id=GR, admin_ids=[7], admin_chat_id=7,
                channel_username="vacancyhub_uz", moderation=True, publish_delay_seconds=0)
    base.update(kw)
    return Settings(**base)


@pytest.fixture
def db():
    d = Database(":memory:")
    yield d
    d.close()


# ---------------------------------------------------------------- javoblarni tushunish

@pytest.mark.parametrize("text,exp", [
    ("6 000 000", (6_000_000, 6_000_000, "UZS")),
    ("6000000 so'm", (6_000_000, 6_000_000, "UZS")),
    ("6.000.000", (6_000_000, 6_000_000, "UZS")),
    ("5-8 mln", (5_000_000, 8_000_000, "UZS")),
    ("5 mln - 8 mln", (5_000_000, 8_000_000, "UZS")),
    ("5,5 mln", (5_500_000, 5_500_000, "UZS")),
    ("6 mln dan", (6_000_000, None, "UZS")),
    ("10 mln gacha", (None, 10_000_000, "UZS")),
    ("800$", (800, 800, "USD")),
    ("$1,500", (1500, 1500, "USD")),
    ("1000-1500 usd", (1000, 1500, "USD")),
    ("500 ming", (500_000, 500_000, "UZS")),
    ("8", (8_000_000, 8_000_000, "UZS")),
])
def test_parse_salary(text, exp):
    r = sb.parse_salary(text)
    assert (r["salary_from"], r["salary_to"], r["salary_currency"]) == exp


@pytest.mark.parametrize("bad", ["kelishamiz", "5000", ""])
def test_parse_salary_bad(bad):
    with pytest.raises(sb.InputError):
        sb.parse_salary(bad)


def test_parse_contacts():
    r = sb.parse_contacts("@hr_baland, hr@baland.uz, https://forms.gle/abc va t.me/baland_jobs")
    assert r["telegram_contacts"] == ["@baland_jobs", "@hr_baland"] or set(r["telegram_contacts"]) == {"@hr_baland", "@baland_jobs"}
    assert r["emails"] == ["hr@baland.uz"] and r["apply_links"] == ["https://forms.gle/abc"]
    with pytest.raises(sb.InputError):
        sb.parse_contacts("qo'ng'iroq qiling")


def test_parse_phones_and_list():
    assert sb.parse_phones("90 123 45 67, +998935556677") == ["+998 90 123 45 67", "+998 93 555 66 77"]
    with pytest.raises(sb.InputError):
        sb.parse_phones("12345")
    assert sb.parse_list("- Rus tili\n• Excel\n3) Tajriba 1 yil\n\n") == ["Rus tili", "Excel", "Tajriba 1 yil"]


def test_required_and_choices():
    with pytest.raises(sb.InputError):
        sb.apply_answer({}, sb.STEP["title"], skip=True)
    with pytest.raises(sb.InputError):
        sb.apply_answer({}, sb.STEP["category"], choice="nope")
    with pytest.raises(sb.InputError):
        sb.apply_answer({}, sb.STEP["category"], text="IT")      # soha faqat tugmadan
    d = sb.apply_answer({}, sb.STEP["salary"], choice="negotiable")
    assert d["salary_negotiable"] is True
    d = sb.apply_answer({"salary_from": 1}, sb.STEP["salary"], skip=True)
    assert "salary_from" not in d
    d = sb.apply_answer({}, sb.STEP["address"], location=(41.311081, 69.240562))
    assert d["map_url"].startswith("https://yandex.uz/maps/?pt=69.240562,41.311081")
    d = sb.apply_answer({}, sb.STEP["city"], text="Tashkent")
    assert d["city"] == "Toshkent"


def full_data():
    d = {}
    d = sb.apply_answer(d, sb.STEP["title"], text="Sotuv menejeri")
    d = sb.apply_answer(d, sb.STEP["company"], text="Baland MChJ")
    d = sb.apply_answer(d, sb.STEP["category"], choice="sales")
    d = sb.apply_answer(d, sb.STEP["salary"], text="6-9 mln")
    d = sb.apply_answer(d, sb.STEP["city"], choice="Toshkent")
    d = sb.apply_answer(d, sb.STEP["address"], text="Chilonzor, 9-kvartal")
    d = sb.apply_answer(d, sb.STEP["work_format"], choice="office")
    d = sb.apply_answer(d, sb.STEP["requirements"], text="Rus tili\nSotuv tajribasi")
    d = sb.apply_answer(d, sb.STEP["phone"], contact_phone="998901234567")
    return d


def test_preview_is_channel_template():
    html = sb.render_preview(full_data(), S())
    assert "<b>Sotuv menejeri</b>" in html and "Baland MChJ" in html
    assert "6 000 000 – 9 000 000 so'm" in html and "+998 90 123 45 67" in html
    assert "#savdo" in html and ">xarita</a>" in html


def test_has_contact():
    assert not sb.has_contact({"title": "x"})
    assert sb.has_contact({"emails": ["a@b.uz"]})


# ---------------------------------------------------------------- soxta Telegram

class Msg:
    def __init__(self, log, user, text=None, contact=None, location=None):
        self.log, self.from_user, self.text = log, user, text
        self.contact, self.location = contact, location
        self.chat = NS(type="private", id=user.id)
        self.message_id = len(log) + 1
        self.caption = None
        self.forward_origin = None

    async def reply_text(self, text, **kw):
        self.log.append((text, kw.get("reply_markup")))
        return Msg(self.log, self.from_user)

    async def edit_reply_markup(self, **kw):
        pass


class Query:
    def __init__(self, log, user, data):
        self.from_user, self.data, self.answers = user, data, []
        self.message = Msg(log, user)

    async def answer(self, text=None, show_alert=False):
        self.answers.append(text)

    async def edit_message_text(self, *a, **kw):
        pass

    async def edit_message_reply_markup(self, **kw):
        pass


def user(uid=555, name="Aziz"):
    return NS(id=uid, first_name=name, username="aziz_hr", full_name=f"{name} Karimov")


async def say(pub, log, u, text=None, **kw):
    m = Msg(log, u, text=text, **kw)
    upd = NS(effective_user=u, effective_message=m, callback_query=None)
    return await pub.on_message(upd, NS(args=[]))


async def tap(pub, log, u, data):
    q = Query(log, u, data)
    upd = NS(effective_user=u, callback_query=q)
    await pub.on_callback(upd, NS())
    return q


def buttons(markup):
    return [b.callback_data for row in markup.inline_keyboard for b in row] if markup else []


async def test_full_flow_start_to_published(db):
    s, log, u = S(), [], user()
    pub = Public(s, db, {7})
    await pub.start(NS(effective_user=u, effective_message=Msg(log, u)), NS(args=["post"]))
    assert "Assalomu alaykum, Aziz." in log[0][0] and "16 ta savol" in log[1][0]
    assert db.get_draft(u.id)["step"] == "title"
    await say(pub, log, u, "Sotuv menejeri")
    await say(pub, log, u, "Baland")
    await tap(pub, log, u, "sub:p:category:sales")
    await tap(pub, log, u, "sub:s:level")
    await say(pub, log, u, "kelishamiz")                       # noto'g'ri maosh: qayta so'raladi
    assert "⚠️" in log[-2][0] and db.get_draft(u.id)["step"] == "salary"
    await say(pub, log, u, "6-9 mln")
    await tap(pub, log, u, "sub:p:city:Toshkent")
    await say(pub, log, u, sb.BTN_SKIP)                         # manzil (pastki klaviatura tugmasi)
    for key in ("work_format", "employment_type", "schedule", "experience", "requirements",
                "responsibilities", "conditions"):
        assert db.get_draft(u.id)["step"] == key
        await tap(pub, log, u, f"sub:s:{key}")
    await say(pub, log, u, contact=NS(phone_number="+998901234567"))
    await tap(pub, log, u, "sub:s:contacts")
    d = db.get_draft(u.id)
    assert d["step"] == "preview"
    assert "Sotuv menejeri" in log[-1][0] and buttons(log[-1][1]) == ["sub:ok", "sub:edit", "sub:no"]
    # tahrirlash: maoshni o'zgartirib, prevyuga qaytadi
    await tap(pub, log, u, "sub:edit")
    await tap(pub, log, u, "sub:e:salary")
    await say(pub, log, u, "7 mln dan")
    assert db.get_draft(u.id)["step"] == "preview" and "7 000 000 so'm dan" in log[-1][0]
    await tap(pub, log, u, "sub:ok")
    assert "tekshiruvga yuborildi" in log[-1][0]
    assert db.get_draft(u.id) is None
    v = db.conn.execute("SELECT * FROM vacancies").fetchone()
    assert v["status"] == "pending_moderation" and v["submitter_id"] == u.id
    # moderatsiya: HR'ga to'g'ridan-to'g'ri belgisi va bloklash tugmasi bilan boradi
    bot = FakeBot()
    await send_moderation_due(bot, db, s)
    text, kb = bot.sent[0][2], bot.sent[0][3]
    assert "bot orqali kelgan e'lon" in text and "Aziz Karimov (@aziz_hr)" in text
    assert "mod:ban:1" in buttons(kb)
    apply_moderation(db, v["id"], True, "Diyorbek")
    await publish_due(bot, db, s)
    assert [c for c, *_ in bot.sent].count(CH) == 1
    owner_msg = [t for c, _, t, _ in bot.sent if c == u.id]
    assert owner_msg and "Vakansiyangiz joylandi" in owner_msg[0] and "t.me/vacancyhub_uz/" in owner_msg[0]
    # hisobot: to'g'ridan-to'g'ri qatori va yangi foydalanuvchi
    m = reports.compute(db, s, 0, 9e12)
    assert m["direct"] == 1 and m["new_users"] == 1 and m["sources"] == {"direct": 1}
    db.touch_user(7, "HR", None)                       # admin yangi foydalanuvchi hisoblanmaydi
    assert reports.compute(db, s, 0, 9e12)["new_users"] == 1


async def test_auto_mode_still_moderates_direct_submissions(db):
    """MODERATION=false: kanallardan kelganlar o'zi chiqadi, lekin foydalanuvchi e'loni tasdiqsiz chiqmaydi."""
    s, u = S(moderation=False), user()
    d = {"title": "Sotuv menejeri", "company": "Baland", "category": "sales", "contacts": "+998901000001"}
    vid = sb.submit(db, s, u, d)
    assert db.get_vacancy(vid).status == "pending_moderation"
    bot = FakeBot()
    await publish_due(bot, db, s)
    assert CH not in [c for c, *_ in bot.sent]                 # tasdiqsiz kanalga chiqmadi
    await send_moderation_due(bot, db, s)
    assert any("mod:ok:%d" % vid in buttons(kb) for *_, kb in bot.sent)
    apply_moderation(db, vid, True, "Diyorbek")
    await publish_due(bot, db, s)
    assert [c for c, *_ in bot.sent].count(CH) == 1


async def test_contact_required_before_preview(db):
    s, log, u = S(), [], user()
    pub = Public(s, db, set())
    db.save_draft(u.id, "contacts", {"title": "Kassir", "category": "service"})
    await tap(pub, log, u, "sub:s:contacts")
    assert db.get_draft(u.id)["step"] == "phone" and "kamida bitta aloqa" in log[-2][0]


async def test_stale_button_ignored(db):
    s, log, u = S(), [], user()
    pub = Public(s, db, set())
    db.save_draft(u.id, "salary", {"title": "Kassir", "category": "service"})
    q = await tap(pub, log, u, "sub:p:category:it")
    assert q.answers == ["Bu savolga allaqachon javob berilgan"]
    assert db.get_draft(u.id)["data"]["category"] == "service"


async def test_cancel_and_menu(db):
    s, log, u = S(support_username="support_hr"), [], user()
    pub = Public(s, db, set())
    await say(pub, log, u, sb.BTN_POST)
    assert db.get_draft(u.id)
    await say(pub, log, u, sb.BTN_CANCEL)
    assert db.get_draft(u.id) is None and "Bekor qilindi" in log[-1][0]
    await say(pub, log, u, sb.BTN_HELP)
    assert "Qanday ishlaydi" in log[-1][0] and "@support_hr" in log[-1][0]
    await say(pub, log, u, "salom")
    assert "Vakansiya joylash" in log[-1][0] and "Ish qidiryapman" in log[-1][0]


async def test_admin_without_draft_goes_to_close_lookup(db):
    pub = Public(S(), db, {7})
    assert await say(pub, [], user(7), "t.me/vacancyhub_uz/5") is False
    assert await say(pub, [], user(8), "t.me/vacancyhub_uz/5") is True


async def test_daily_limit(db):
    s, log, u = S(submit_daily_limit=2), [], user()
    pub = Public(s, db, set())
    for _ in range(2):
        sb.submit(db, s, u, full_data())
    await say(pub, log, u, sb.BTN_POST)
    assert "2 tagacha" in log[-1][0] and db.get_draft(u.id) is None


async def test_banned_user_ignored(db):
    s, log, u = S(), [], user()
    pub = Public(s, db, set())
    db.touch_user(u.id, "A", None)
    db.set_banned(u.id)
    await say(pub, log, u, sb.BTN_POST)
    assert log == [] and db.get_draft(u.id) is None


def test_draft_expires(db):
    db.save_draft(5, "title", {}, now=1000)
    assert sb.active_draft(db, 5, now=1000 + sb.DRAFT_TTL + 1) is None


async def test_my_list_and_withdraw(db):
    s, u = S(), user()
    vid = sb.submit(db, s, u, full_data())
    items = sb.my_list(db, s, u.id)
    assert "tekshiruvda" in items[0][0] and buttons(items[0][1]) == [f"own:wd:{vid}"]
    pub = Public(s, db, set())
    q = Query([], user(999), f"own:wd:{vid}")
    await pub.on_own_callback(NS(callback_query=q), NS())
    assert q.answers == ["Bu sizning e'loningiz emas"]
    q = Query([], u, f"own:wd:{vid}")
    await pub.on_own_callback(NS(callback_query=q), NS())
    assert db.get_vacancy(vid).status == "withdrawn"
    assert apply_moderation(db, vid, True, "HR")[0] is False      # HR keyin bossa ham joylanmaydi


def test_direct_skips_moderation_header_link_and_keyboard(db):
    s, u = S(), user()
    vid = sb.submit(db, s, u, full_data())
    v = db.get_vacancy(vid)
    assert 'href="tg://user?id=555"' in moderation_header(v)
    assert "mod:ban" not in buttons(moderation_keyboard(1)) and "mod:ban:1" in buttons(moderation_keyboard(1, True))


# ---------------------------------------------------------------- reklama

class FakeBot:
    username = "VacancyHubUzBot"

    def __init__(self):
        self.sent, self.photos, self.deleted = [], [], []
        self._mid = 100

    async def send_message(self, chat_id, text, parse_mode=None, link_preview_options=None,
                           message_thread_id=None, reply_markup=None):
        self._mid += 1
        self.sent.append((chat_id, message_thread_id, text, reply_markup))
        return NS(message_id=self._mid)

    async def create_forum_topic(self, chat_id, name):
        return NS(message_thread_id=900)

    async def send_photo(self, chat_id, photo, caption=None, parse_mode=None, reply_markup=None):
        self._mid += 1
        self.photos.append((chat_id, photo if isinstance(photo, str) else "FILE", caption, reply_markup))
        return NS(message_id=self._mid, photo=[NS(file_id="small"), NS(file_id=f"fid{self._mid}")])

    async def delete_message(self, chat_id, message_id):
        self.deleted.append((chat_id, message_id))


def at(d, h, m=0):
    return datetime(2026, 12, d, h, m, tzinfo=TZ).timestamp()


async def test_promo_daily_deletes_previous(db, tmp_path, monkeypatch):
    poster = tmp_path / "p.png"
    poster.write_bytes(b"png")
    monkeypatch.setattr(promo, "POSTER", str(poster))
    s, bot = S(), FakeBot()
    assert await promo.run_due(bot, db, s, now=at(1, 9, 59)) is False
    assert await promo.run_due(bot, db, s, now=at(1, 10, 0)) is True
    assert await promo.run_due(bot, db, s, now=at(1, 10, 5)) is False        # kuniga bir marta
    chat, photo, caption, kb = bot.photos[0]
    assert chat == CH and photo == "FILE"
    assert kb.inline_keyboard[0][0].url == "https://t.me/VacancyHubUzBot?start=post"
    first = db.get_meta("promo_last_msg_id")
    assert await promo.run_due(bot, db, s, now=at(2, 10, 1)) is True
    assert bot.photos[1][1] == "fid101"                                       # fayl qayta yuklanmaydi
    assert bot.deleted == [(CH, int(first))]
    assert bot.photos[0][2] != bot.photos[1][2]                               # matn almashadi


async def test_promo_disabled_or_late(db, tmp_path, monkeypatch):
    poster = tmp_path / "p.png"
    poster.write_bytes(b"png")
    monkeypatch.setattr(promo, "POSTER", str(poster))
    bot = FakeBot()
    assert await promo.run_due(bot, db, S(promo_enabled=False), now=at(1, 10)) is False
    assert await promo.run_due(bot, db, S(), now=at(1, 16, 30)) is False      # 6 soatdan kech
    assert bot.photos == []


async def test_promo_network_error_retries(db, tmp_path, monkeypatch):
    from telegram.error import NetworkError
    poster = tmp_path / "p.png"
    poster.write_bytes(b"png")
    monkeypatch.setattr(promo, "POSTER", str(poster))

    class Flaky(FakeBot):
        fail = True

        async def send_photo(self, *a, **kw):
            if self.fail:
                self.fail = False
                raise NetworkError("timeout")
            return await super().send_photo(*a, **kw)

    bot = Flaky()
    with pytest.raises(NetworkError):
        await promo.run_due(bot, db, S(), now=at(1, 10))
    assert await promo.run_due(bot, db, S(), now=at(1, 10, 1)) is True
