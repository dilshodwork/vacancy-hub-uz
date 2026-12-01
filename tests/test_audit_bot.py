"""2026-12-01 auditining bot tomoni: sahifalash, /navbat, yopishni tasdiqlash, ban, strict callback, matnlar."""
import asyncio
import datetime as dtm
import re
from types import SimpleNamespace as NS

import pytest
from telegram import Chat, InlineKeyboardMarkup, Message, MessageEntity, ReplyKeyboardMarkup, Update, User
from telegram.error import RetryAfter

from app import alerts as al
from app import closing, owner, promo, sources_admin
from app import submit as sb
from app.bot import (PAT_AL, PAT_CLS, PAT_MOD, PAT_SRC, PAT_SUB, VAC_LABELS, admin_status_text, build_application,
                     format_stats, queue_view)
from app.bot_public import Public, rejection_text
from app.config import Settings
from app.db import Database
from app.publisher import moderation_keyboard, send_moderation_due

CH, GR = "-1001", "-1002"


def S(**kw):
    base = dict(bot_token="123:ABC", channel_id=CH, group_id=GR, admin_ids=[7], admin_chat_id=7,
                channel_username="vacancyhub_uz", moderation=True, publish_delay_seconds=0)
    base.update(kw)
    return Settings(**base)


@pytest.fixture
def db():
    d = Database(":memory:")
    yield d
    d.close()


def user(uid=555, name="Aziz", username="hr_contact_1"):
    return NS(id=uid, first_name=name, username=username, full_name=f"{name} Karimov")


class Msg:
    def __init__(self, log, u, text=None, mid=1):
        self.log, self.from_user, self.text = log, u, text
        self.chat = NS(type="private", id=u.id)
        self.message_id = mid
        self.contact = self.location = self.caption = self.forward_origin = None
        self.reply_markup = None

    async def reply_text(self, text, **kw):
        self.log.append((text, kw.get("reply_markup")))
        return Msg(self.log, self.from_user)


class Query:
    def __init__(self, log, u, data, mid=1):
        self.from_user, self.data, self.answers, self.markups, self.edits = u, data, [], [], []
        self.message = Msg(log, u, mid=mid)

    async def answer(self, text=None, show_alert=False):
        self.answers.append(text)

    async def edit_message_text(self, text, **kw):
        self.edits.append((text, kw.get("reply_markup")))

    async def edit_message_reply_markup(self, reply_markup=None):
        self.markups.append(reply_markup)


class FakeBot:
    username = "VacancyHubUzBot"
    id = 999

    def __init__(self):
        self.sent, self.edited, self.deleted = [], [], []

    async def send_message(self, chat_id, text, **kw):
        self.sent.append((chat_id, text, kw))
        return NS(message_id=100 + len(self.sent))

    async def edit_message_reply_markup(self, chat_id, message_id, reply_markup=None):
        self.edited.append((str(chat_id), message_id, reply_markup))

    async def delete_message(self, chat_id, message_id):
        self.deleted.append((chat_id, message_id))


def handler(app, name):
    for hs in app.handlers.values():
        for h in hs:
            if getattr(h.callback, "__name__", "") == name:
                return h
    raise KeyError(name)


def buttons(markup):
    return [b.callback_data for row in markup.inline_keyboard for b in row] if markup else []


def full_data():
    d = {}
    d = sb.apply_answer(d, sb.STEP["title"], text="Sotuv menejeri")
    d = sb.apply_answer(d, sb.STEP["category"], choice="sales")
    d = sb.apply_answer(d, sb.STEP["phone"], contact_phone="+998 90 100 00 01")
    return d


def make_sources(db, n):
    db.seed_sources([f"kanal_{i:03d}_" + "x" * 12 for i in range(n)])


# ---------------------------------------------------------------- 2: /manbalar sahifalari

def test_sources_keyboard_under_100_buttons_with_120_sources(db):
    make_sources(db, 120)
    pages = sources_admin.page_count(120)
    assert pages == 10
    for p in range(pages):
        kb = sources_admin.list_keyboard(db, p)
        n = sum(len(r) for r in kb.inline_keyboard)
        assert n <= 100 and n <= sources_admin.PAGE_SIZE + 5
        assert all(len(b.callback_data.encode()) <= 64 for r in kb.inline_keyboard for b in r)


def test_sources_list_text_under_4096_with_120_sources(db):
    make_sources(db, 120)
    for p in range(sources_admin.page_count(120)):
        text = sources_admin.list_text(db, S(), page=p)
        assert len(text) < 4096
    assert "1-bet, jami 10 bet" in sources_admin.list_text(db, S(), page=0)
    assert "kanal_012_" in sources_admin.list_text(db, S(), page=1)       # 13-kanal ikkinchi sahifada


def test_sources_page_navigation_and_card(db):
    make_sources(db, 30)
    kb = buttons(sources_admin.list_keyboard(db, 1))
    assert "src:pg:0" in kb and "src:pg:2" in kb
    name = db.list_sources()[3]["username"]
    assert sources_admin.page_of(db, name) == 0
    card = buttons(sources_admin.card_keyboard(db, name))
    assert f"src:p:{name}" in card and f"src:d:{name}" in card and "src:pg:0" in card
    assert name in sources_admin.card_text(db, name)


async def test_source_buttons_pause_and_back_to_list(db):
    make_sources(db, 3)
    s = S()
    app = build_application(s, db)
    h = handler(app, "on_source_button").callback
    name = db.list_sources()[0]["username"]
    log = []
    q = Query(log, user(7), f"src:p:{name}")
    await h(NS(callback_query=q), NS(bot=FakeBot()))
    assert not db.find_source(name)["active"] and "to'xtatilgan" in q.edits[-1][0]
    q = Query(log, user(7), f"src:dd:{name}")
    await h(NS(callback_query=q), NS(bot=FakeBot()))
    assert db.find_source(name) is None and "Manba kanallar" in q.edits[-1][0]
    q = Query(log, user(555), "src:pg:0")                 # admin bo'lmagan
    await h(NS(callback_query=q), NS(bot=FakeBot()))
    assert q.answers == ["Sizda ruxsat yo'q"] and q.edits == []


# ---------------------------------------------------------------- 9: "Kanal qo'shish" kutishi

def test_parse_names_ignores_plain_words_in_long_text():
    post = "Sotuv menejeri kerak Artel Toshkent Chilonzor Oylik hr_contact_1"
    assert sources_admin.parse_names(post) == []
    assert sources_admin.parse_names(post + " @hr_contact_2 t.me/ish_kanali") == ["hr_contact_2", "ish_kanali"]
    assert sources_admin.parse_names("ish_kanali") == ["ish_kanali"]                 # qisqa xabarda oddiy nom ham
    many = " ".join(f"@kanal_{i:02d}_ab" for i in range(25))
    assert len(sources_admin.parse_names(many)) == sources_admin.MAX_ADD


def test_pending_source_expires():
    p = sources_admin.PendingAdd()
    p.set(7, now=1000)
    assert p.active(7, now=1000 + 299)
    assert not p.active(7, now=1000 + 301)
    p.set(7, now=2000)
    p.clear(7)
    assert not p.active(7, now=2001)


async def test_add_many_waits_between_checks(db, monkeypatch):
    sleeps = []

    async def fake_sleep(x):
        sleeps.append(x)

    async def fake_check(client, name):
        return True, "ok", name
    monkeypatch.setattr(sources_admin.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(sources_admin, "check_channel", fake_check)
    await sources_admin.add_many(db, S(), None, "@aaa_kanal @bbb_kanal @ccc_kanal", "D")
    assert sleeps == [2.0, 2.0]


async def test_pending_add_cleared_by_command_and_cancel_button(db, monkeypatch):
    calls = []

    async def fake_handle(msg, db_, s_, by, text, delay=2.0):
        calls.append(text)
    monkeypatch.setattr(sources_admin, "handle_add", fake_handle)
    s, log, adm = S(), [], user(7, "Dilshod")
    app = build_application(s, db)
    src, clear, router = (handler(app, n).callback for n in ("on_source_button", "clear_pending", "private_router"))
    created = []
    ctx = NS(bot=FakeBot(), args=[], application=NS(create_task=lambda coro, update=None: created.append(coro)))

    def text_update(text):
        return NS(effective_user=adm, effective_message=Msg(log, adm, text), callback_query=None)

    q = Query(log, adm, "src:add")
    await src(NS(callback_query=q, effective_user=adm), ctx)
    assert "5 daqiqa" in log[-1][0] and buttons(log[-1][1]) == ["src:x"]
    await clear(NS(effective_user=adm, callback_query=None, effective_message=Msg(log, adm, "/stats")), ctx)
    await router(text_update("@ish_kanali"), ctx)                                   # kutish bekor bo'lgan
    assert created == []
    q = Query(log, adm, "src:add")
    await src(NS(callback_query=q, effective_user=adm), ctx)
    await clear(NS(effective_user=adm, callback_query=Query(log, adm, "src:pg:0"), effective_message=None), ctx)
    await router(text_update("@ish_kanali"), ctx)
    assert created == []
    q = Query(log, adm, "src:add")
    await src(NS(callback_query=q, effective_user=adm), ctx)
    await router(text_update("@ish_kanali"), ctx)                                   # haqiqiy javob: vazifa ochiladi
    assert len(created) == 1
    created[0].close()


# ---------------------------------------------------------------- 7, 8: handlerlar

def _cmd_update(text, chat_type):
    ent = MessageEntity(MessageEntity.BOT_COMMAND, 0, len(text.split()[0]))
    chat = Chat(id=-100 if chat_type != "private" else 5, type=chat_type)
    msg = Message(message_id=1, date=dtm.datetime.now(dtm.timezone.utc), chat=chat, text=text, entities=[ent],
                  from_user=User(id=5, first_name="A", is_bot=False))
    msg.set_bot(NS(username="VacancyHubUzBot"))
    return Update(update_id=1, message=msg)


def test_start_in_group_is_ignored(db):
    app = build_application(S(), db)
    cmds = [h for hs in app.handlers.values() for h in hs if type(h).__name__ == "CommandHandler"]
    assert len(cmds) == 10                      # barcha CommandHandler: faqat shaxsiy chatda ishlaydi
    for cmd in ("/start", "/stats", "/daily", "/weekly", "/monthly", "/manbalar", "/yangilar", "/navbat", "/yopish",
                "/joylash", "/mening", "/obuna"):
        assert not any(h.check_update(_cmd_update(cmd, "supergroup")) for h in cmds), cmd
    assert any(h.check_update(_cmd_update("/start", "private")) for h in cmds)
    assert any(h.check_update(_cmd_update("/navbat", "private")) for h in cmds)


def test_report_preview_handler_is_non_blocking(db):
    app = build_application(S(), db)
    assert handler(app, "report_preview").block is False


# ---------------------------------------------------------------- 15: callback andozalari va xato ishlovchisi

@pytest.mark.parametrize("pat,good,bad", [
    (PAT_MOD, ["mod:ok:12", "mod:ban:3", "mod:re:9"], ["mod:x:1", "mod:ok:", "mod:ok:1:2", "mod:ok:a"]),
    (PAT_CLS, ["cls:ask:5", "cls:yes:5", "cls:do:5", "cls:no:5", "cls:back:5"], ["cls:zz:1", "cls:do:x", "cls:do:1:2"]),
    (PAT_SUB, ["sub:ok", "sub:p:category:sales", "sub:s:level", "sub:e:title", "sub:p:city:Farg'ona"],
     ["sub:", "sub:ok:1", "sub:p:x", "sub:e:A-B"]),
    (PAT_AL, ["al:save", "al:t:cities:Toshkent viloyati", "al:a:levels", "al:e:min_salary"], ["al:x", "al:e:", "al:t:a"]),
    (PAT_SRC, ["src:add", "src:pg:3", "src:c:ish_kanali", "src:dd:Ab_1", "src:x"], ["src:pg:x", "src:c:a b", "src:c:"]),
])
def test_callback_patterns_are_strict(pat, good, bad):
    for g in good:
        assert re.search(pat, g), g
    for b in bad:
        assert not re.search(pat, b), b


async def test_crafted_edit_key_does_not_corrupt_draft(db):
    s, log, u = S(), [], user()
    pub = Public(s, db, set())
    db.save_draft(u.id, "preview", full_data())
    q = Query(log, u, "sub:e:bogus")
    await pub.on_callback(NS(callback_query=q), NS())
    assert db.get_draft(u.id)["step"] == "preview" and not db.get_draft(u.id)["editing"]
    db.save_seeker_draft(u.id, al.SUMMARY, {"name": "Aziz"})
    q = Query(log, u, "al:e:bogus")
    await pub.on_alert_callback(NS(callback_query=q), NS())
    assert db.get_seeker_draft(u.id)["step"] == al.SUMMARY
    q = Query(log, u, "al:t:bogus:x")
    await pub.on_alert_callback(NS(callback_query=q), NS())
    assert db.get_seeker_draft(u.id)["step"] == al.SUMMARY


async def test_broken_draft_step_is_cleaned_not_crashing(db):
    pub = Public(S(), db, set())
    u, log = user(), []
    db.save_seeker_draft(u.id, "bogus", {})
    assert await pub.on_message(NS(effective_user=u, effective_message=Msg(log, u, "salom")), NS(args=[]))
    assert db.get_seeker_draft(u.id) is None and "eskirgan" in log[-1][0]


async def test_bad_mod_callback_ignored(db):
    s = S()
    app = build_application(s, db)
    h = handler(app, "on_button").callback
    vid = sb.submit(db, s, user(), full_data())
    for data in ("mod:zz:%d" % vid, "mod:ok:abc", "mod:ok"):
        q = Query([], user(7), data)
        await h(NS(callback_query=q), NS(bot=FakeBot()))
        assert db.get_vacancy(vid).status == "pending_moderation"
        assert q.answers == [None]


async def test_error_handler_answers_callback(db, monkeypatch):
    from telegram import CallbackQuery
    app = build_application(S(), db)
    (on_error,) = app.error_handlers.keys()
    answered = []

    async def fake_answer(self, text=None, show_alert=None, **kw):
        answered.append(text)
    monkeypatch.setattr(CallbackQuery, "answer", fake_answer)
    cq = CallbackQuery(id="1", from_user=User(id=5, first_name="A", is_bot=False), chat_instance="x", data="sub:ok")
    await on_error(Update(update_id=2, callback_query=cq), NS(error=RuntimeError("boom")))
    assert answered and "Xatolik" in answered[0]
    await on_error(object(), NS(error=RuntimeError("boom")))            # Update bo'lmasa ham yiqilmaydi


# ---------------------------------------------------------------- 5: /navbat

async def test_resend_moderation_clears_msg_and_resends(db):
    s = S()
    vid = sb.submit(db, s, user(), full_data())
    bot = FakeBot()
    assert await send_moderation_due(bot, db, s) == 1
    assert db.get_vacancy(vid).moderation_msg
    assert await send_moderation_due(bot, db, s) == 0                  # ikkinchi marta yuborilmaydi
    text, kb = queue_view(db)
    assert f"#{vid}" in text and "Sotuv menejeri" in text and buttons(kb) == [f"mod:re:{vid}"]
    assert [b.text for r in kb.inline_keyboard for b in r] == [f"Qayta yuborish #{vid}"]
    app = build_application(s, db)
    q = Query([], user(7), f"mod:re:{vid}", mid=10)
    await handler(app, "on_button").callback(NS(callback_query=q), NS(bot=bot))
    assert db.get_vacancy(vid).moderation_msg is None and bot.edited       # eski kartochka tugmasi olindi
    assert await send_moderation_due(bot, db, s) == 1                  # qayta yuborildi
    # boshqa holatdagi e'lonni qayta yuborib bo'lmaydi
    db.set_vacancy_status_if(vid, "pending_moderation", "rejected")
    q = Query([], user(7), f"mod:re:{vid}")
    await handler(app, "on_button").callback(NS(callback_query=q), NS(bot=bot))
    assert "rad etildi" in q.answers[0]
    assert queue_view(db)[0] == "Tekshiruvda kutayotgan e'lon yo'q."


async def test_queue_command_admin_only(db):
    s = S()
    sb.submit(db, s, user(), full_data())
    app = build_application(s, db)
    h = handler(app, "queue_cmd").callback
    log = []
    await h(NS(effective_user=user(555), effective_message=Msg(log, user(555))), NS())
    assert log == []
    await h(NS(effective_user=user(7), effective_message=Msg(log, user(7))), NS())
    assert "Tekshiruvda: 1 ta" in log[0][0]


def test_admin_commands_menu_has_queue_and_all_commands():
    names = [c for c, _ in owner.ADMIN_COMMANDS]
    assert "navbat" in names
    for c in ("start", "manbalar", "obuna", "mening", "yangilar", "joylash", "yopish", "stats", "daily", "weekly",
              "monthly"):
        assert c in names
    assert all(len(d) <= 60 for _, d in owner.ADMIN_COMMANDS)


# ---------------------------------------------------------------- 6, 10, 20

def test_summary_escapes_keywords():
    p = {"name": "A<b>", "keywords": ["c++ <senior>", "r&d"], "categories": ["it"]}
    t = al.summary_text(p)
    assert "<senior>" not in t and "&lt;senior&gt;" in t and "r&amp;d" in t and "A&lt;b&gt;" in t
    d = al.apply_text({}, al.ASTEP["keywords"], "<b>, c++ <senior>, &")
    assert all("<" not in k and ">" not in k and "&" not in k for k in d["keywords"])


async def test_summary_with_html_keywords_reaches_keyboard(db):
    pub = Public(S(), db, set())
    u, log = user(), []
    db.save_seeker_draft(u.id, "keywords", {"name": "Aziz"})
    await pub.on_message(NS(effective_user=u, effective_message=Msg(log, u, "<b>, c++ <senior>"), args=[]), NS(args=[]))
    text, kb = log[-1]
    assert "<senior>" not in text and buttons(kb) == ["al:save", "al:edit", "al:cancel"]


def test_matches_city_unknown_is_sent():
    p = {"cities": ["Toshkent"]}
    assert al.matches(p, {"category": "it", "city": None})
    assert not al.matches(p, {"category": "it", "city": "Samarqand"})
    assert "Shahri yozilmagan" in al.ASTEP["cities"].prompt
    assert "Shahri yozilmagan" in al.summary_text(p)


async def test_deliver_retry_after_timedelta(monkeypatch):
    sleeps = []

    async def fake_sleep(x):
        sleeps.append(x)
    monkeypatch.setattr(al.asyncio, "sleep", fake_sleep)

    class Bot:
        def __init__(self, err):
            self.err, self.n = err, 0

        async def forward_message(self, chat_id, from_chat_id, message_id):
            self.n += 1
            if self.n == 1:
                raise self.err

    for err in (RetryAfter(3), RetryAfter(dtm.timedelta(seconds=3))):
        sleeps.clear()
        bot = Bot(err)
        assert await al.deliver(bot, S(), 5, {"channel_msg_id": 1}) == "ok"
        assert sleeps == [4.0]


# ---------------------------------------------------------------- 12, 22, 24, 14

def _published(db, s, submitter=555):
    vid = sb.submit(db, s, user(submitter), full_data())
    db.set_vacancy_status_if(vid, "pending_moderation", "approved")
    db.update_vacancy(vid, channel_msg_id=45, group_msg_id=80)
    v = db.get_vacancy(vid)
    assert db.mark_published(vid, v.data, "direct")
    return vid


async def test_owner_close_requires_confirmation(db):
    s = S()
    vid = _published(db, s)
    app = build_application(s, db)
    h = handler(app, "on_close_button").callback
    bot, log, u = FakeBot(), [], user(555)
    items = sb.my_list(db, s, u.id)
    assert buttons(items[0][1]) == [f"cls:ask:{vid}"]                         # to'g'ridan-to'g'ri o'chirish tugmasi yo'q
    q = Query(log, u, f"cls:ask:{vid}")
    await h(NS(callback_query=q), NS(bot=bot))
    assert bot.deleted == [] and db.get_vacancy(vid).status == "published"
    assert "qaytarib bo'lmaydi" in q.edits[-1][0] and buttons(q.edits[-1][1]) == [f"cls:yes:{vid}", f"cls:back:{vid}"]
    q = Query(log, u, f"cls:do:{vid}")                                        # eski xabardagi bevosita tugma ham so'raydi
    await h(NS(callback_query=q), NS(bot=bot))
    assert bot.deleted == [] and "qaytarib bo'lmaydi" in q.edits[-1][0]
    q = Query(log, u, f"cls:back:{vid}")
    await h(NS(callback_query=q), NS(bot=bot))
    assert buttons(q.edits[-1][1]) == [f"cls:ask:{vid}"]
    q = Query(log, u, f"cls:yes:{vid}")
    await h(NS(callback_query=q), NS(bot=bot))
    assert [d for d in bot.deleted if d[0] in (CH, GR)] == [(CH, 45), (GR, 80)]
    assert db.get_vacancy(vid).status == "closed"
    assert [d for d in bot.deleted if d[0] == 555] != []                       # «⏳ o'chirilmoqda» xabari o'chdi
    text = q.edits[-1][0]
    assert "Yopildi" in text and "Manba" not in text and "O'chirish" not in text and q.edits[-1][1] is None
    other = Query(log, user(999), f"cls:ask:{vid}")                           # begona odam
    await h(NS(callback_query=other), NS(bot=bot))
    assert other.answers == ["Sizda ruxsat yo'q"]


async def test_two_admins_closing_second_sees_already_closed(db):
    s = S()
    vid = _published(db, s)
    app = build_application(s, db)
    h = handler(app, "on_close_button").callback
    bot = FakeBot()
    q1, q2 = Query([], user(7), f"cls:do:{vid}"), Query([], user(7), f"cls:do:{vid}")
    await h(NS(callback_query=q1), NS(bot=bot))
    assert "Yopildi" in q1.edits[-1][0]
    # ikkinchi admin: status hali "published" ko'rinib turgan paytda bosgan holatni modellashtiramiz
    db.conn.execute("UPDATE vacancies SET status='published' WHERE id=?", (vid,))
    db.close_vacancy = lambda *a, **k: False
    await h(NS(callback_query=q2), NS(bot=bot))
    assert "allaqachon yopilgan" in q2.edits[-1][0]


def test_owner_view_result_text_has_no_admin_lines(db):
    s = S()
    vid = _published(db, s)
    v = db.get_vacancy(vid)
    ok = closing.result_text(db, s, v, {"channel": "deleted", "group": "deleted"}, True, owner_view=True)
    bad = closing.result_text(db, s, v, {"channel": "failed", "group": "deleted"}, False, owner_view=True)
    assert "Manba" not in ok and "30 kun" not in ok
    assert "«O'chirish»" not in bad and "qayta" in bad


async def test_ban_rejects_other_pending_submissions(db):
    s = S()
    db.touch_user(555, "Aziz", "hr_contact_1")
    v1 = sb.submit(db, s, user(), full_data())
    v2 = sb.submit(db, s, user(), full_data())
    db.update_vacancy(v1, moderation_msg="7:10")
    db.update_vacancy(v2, moderation_msg="7:11")
    app = build_application(s, db)
    bot = FakeBot()
    q = Query([], user(7), f"mod:ban:{v1}", mid=10)
    q.message.chat = NS(id=7, type="private")
    await handler(app, "on_button").callback(NS(callback_query=q), NS(bot=bot))
    assert db.get_vacancy(v1).status == "rejected" and db.get_vacancy(v2).status == "rejected"
    assert db.is_banned(555)
    assert ("7", 11, None) in bot.edited                                     # ikkinchi kartochkaning tugmasi olindi
    assert any(c == 555 and "cheklandi" in t for c, t, _ in bot.sent)        # egasiga xabar


async def test_withdraw_strips_moderation_buttons(db):
    s = S()
    u = user()
    vid = sb.submit(db, s, u, full_data())
    db.update_vacancy(vid, moderation_msg="7:10,8:20")
    pub = Public(s, db, set())
    bot = FakeBot()
    q = Query([], u, f"own:wd:{vid}")
    await pub.on_own_callback(NS(callback_query=q), NS(bot=bot))
    assert db.get_vacancy(vid).status == "withdrawn"
    assert {("7", 10, None), ("8", 20, None)} <= set(bot.edited)
    assert "bekor qilingan" in q.edits[-1][0]
    assert VAC_LABELS["withdrawn"] in format_stats({"items": {}, "vacancies": {"withdrawn": 2}})


async def test_claim_escapes_name(db):
    s = Settings(owner_username="ClayMrx", channel_id=CH, group_id=GR, channel_username="vacancyhub_uz")
    s.admin_ids, s.report_chat_ids, s.alert_chat_ids, s.moderation_chat_ids = [1], [1], [1], [1]

    class Bot:
        def __init__(self):
            self.sent = []

        async def get_me(self):
            return NS(id=999)

        async def get_chat_member(self, chat, uid):
            return NS(status="member", can_promote_members=False)

        async def set_my_commands(self, *a, **k):
            pass

        async def send_message(self, chat, text, **kw):
            self.sent.append((chat, text))

    bot = Bot()
    u = NS(id=77, username="ClayMrx", first_name="<b>&Dil")
    assert await owner.claim(bot, db, s, u, {1})
    assert bot.sent and all("<b>&Dil" not in t for _, t in bot.sent)
    assert any("&lt;b&gt;&amp;Dil" in t for _, t in bot.sent)
    assert any("/navbat" in t and "/yangilar" in t for c, t in bot.sent if c == 77)


# ---------------------------------------------------------------- 29: menyu tugmasi yarim qolgan formani so'raydi

async def test_menu_button_asks_before_discarding_form(db):
    s, u, log = S(), user(), []
    pub = Public(s, db, set())
    db.save_draft(u.id, "salary", {"title": "Kassir", "category": "service"})
    upd = NS(effective_user=u, effective_message=Msg(log, u, sb.BTN_ALERT), args=[])
    assert await pub.on_message(upd, NS(args=[]))
    assert "Yarim qolgan e'lon" in log[-1][0] and buttons(log[-1][1]) == ["mn:go:alert", "mn:keep"]
    assert db.get_draft(u.id)["step"] == "salary" and db.get_seeker_draft(u.id) is None
    q = Query(log, u, "mn:keep")
    await pub.on_menu_callback(NS(callback_query=q), NS())
    assert "5/16" in log[-1][0] and db.get_draft(u.id)["data"]["title"] == "Kassir"
    await pub.on_message(NS(effective_user=u, effective_message=Msg(log, u, sb.BTN_POST), args=[]), NS(args=[]))
    assert buttons(log[-1][1]) == ["mn:go:post", "mn:keep"]
    q = Query(log, u, "mn:go:alert")
    await pub.on_menu_callback(NS(callback_query=q), NS())
    assert db.get_draft(u.id) is None and db.get_seeker_draft(u.id)["step"] == "name"
    # boshlangan, lekin javobsiz forma so'ramaydi
    await pub.on_message(NS(effective_user=u, effective_message=Msg(log, u, sb.BTN_POST), args=[]), NS(args=[]))
    assert db.get_draft(u.id)["step"] == "title" and db.get_seeker_draft(u.id) is None


async def test_legacy_menu_buttons_still_work(db):
    s, u, log = S(support_username="support_hr"), user(), []
    pub = Public(s, db, set())
    for old, expect in (("ℹ️ Qanday ishlaydi", "Qanday ishlaydi"), ("📋 Mening vakansiyalarim", "Hali vakansiya"),
                        ("🔔 Vakansiya obunasi", "Obunani sozlaymiz")):
        log.clear()
        await pub.on_message(NS(effective_user=u, effective_message=Msg(log, u, old), args=[]), NS(args=[]))
        assert expect in "\n".join(t for t, _ in log), old
    assert db.get_seeker_draft(u.id)
    log.clear()
    await pub.on_message(NS(effective_user=u, effective_message=Msg(log, u, "❌ Bekor qilish"), args=[]), NS(args=[]))
    assert db.get_seeker_draft(u.id) is None
    assert sb.canon_button("➕ Vakansiya joylash") == sb.BTN_POST


# ---------------------------------------------------------------- 30: aloqa sifatida o'z kanalimiz

def test_contacts_exclude_own_channel_group_and_bots():
    r = sb.parse_contacts("@vacancyhub_uz @hr_contact_1 @SomeJobs_bot @vacancyhub_chat")
    assert r["telegram_contacts"] == ["@hr_contact_1"]
    with pytest.raises(sb.InputError):
        sb.parse_contacts("@vacancyhub_uz @VacancyHubUzBot")
    with pytest.raises(sb.InputError):
        sb.parse_contacts("t.me/vacancyhub_uz")


async def test_start_alert_deeplink_for_admin_and_user(db):
    s = S()
    app = build_application(s, db)
    h = handler(app, "start").callback
    for uid, expect in ((7, "Obunani sozlaymiz"), (555, "Obunani sozlaymiz")):
        log = []
        u = user(uid)
        await h(NS(effective_user=u, effective_message=Msg(log, u)), NS(bot=FakeBot(), args=["alert"]))
        assert any(expect in t for t, _ in log), uid
        assert db.get_seeker_draft(uid)["step"] == "name"


def test_admin_status_shows_count_not_list(db):
    make_sources(db, 49)
    text = admin_status_text(db, S(), "Dilshod")
    assert "Manbalar: 49 ta faol (/manbalar)" in text and "kanal_001_" not in text
    for c in ("/navbat", "/obuna", "/mening", "/yangilar", "/manbalar", "/yopish", "/stats", "/daily", "/joylash"):
        assert c in text
    assert len(text) < 900


# ---------------------------------------------------------------- matnlar: uslub qoidalari

EMOJI = re.compile("[\U0001F300-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\u23E9-\u23FA]")


def _all_keyboards():
    kbs = [sb.main_menu(), sb.form_keyboard(), sb.preview_keyboard(), sb.edit_keyboard(), al.summary_keyboard(),
           al.edit_keyboard(), al.manage_keyboard(True), al.manage_keyboard(False), moderation_keyboard(1, True),
           closing.confirm_keyboard(1), sources_admin.confirm_keyboard("abc"), sources_admin.add_cancel_keyboard()]
    kbs += [sb.form_keyboard(sb.STEP["phone"]), sb.form_keyboard(sb.STEP["address"])]
    kbs += [sb.inline_for(st) for st in sb.STEPS if sb.inline_for(st)]
    full = {"categories": [c for c, _ in sb.CATEGORY_LABELS], "cities": ["Toshkent", "remote"],
            "levels": ["junior"], "formats": ["remote"]}
    kbs += [al.step_keyboard(st, full) for st in al.ASTEPS if al.step_keyboard(st, full)]
    return kbs


def test_button_labels_are_short_one_emoji_no_caps():
    for kb in _all_keyboards():
        rows = kb.inline_keyboard if isinstance(kb, InlineKeyboardMarkup) else kb.keyboard
        for row in rows:
            for b in row:
                label = b.text if hasattr(b, "text") else str(b)
                limit = 32 if len(row) == 1 else (20 if len(row) == 2 else 14)
                assert len(label) <= limit, (label, len(row))
                assert len(EMOJI.findall(label)) <= 1, label
                assert not re.search(r"\b[A-Z]{4,}\b", label), label
    assert isinstance(sb.main_menu(), ReplyKeyboardMarkup)


def test_dynamic_keyboards_fit_phone(db):
    make_sources(db, 40)
    for p in range(4):
        for r in sources_admin.list_keyboard(db, p).inline_keyboard:
            for b in r:
                assert len(b.text) <= 32 and len(EMOJI.findall(b.text)) <= 1
    name = db.list_sources()[0]["username"]
    for r in sources_admin.card_keyboard(db, name).inline_keyboard:
        for b in r:
            assert len(b.text) <= 20 or len(r) == 1


def _texts():
    s = Settings(channel_username="vacancyhub_uz", support_username="support_hr")
    pub = Public(s, Database(":memory:"), set())
    yield pub._fmt(sb.WELCOME, name="Aziz")
    yield pub._fmt(sb.HOW)
    yield from (st.prompt for st in sb.STEPS)
    yield from (st.prompt for st in al.ASTEPS)
    yield from promo.CAPTIONS
    yield rejection_text("Sotuv menejeri", False, "support_hr")
    yield rejection_text("Sotuv menejeri", True, "support_hr")
    yield sources_admin.ADD_PROMPT
    yield closing.HELP
    yield from (d for _, d in owner.ADMIN_COMMANDS)
    d = Database(":memory:")
    yield admin_status_text(d, s, "Dilshod")


def test_texts_follow_style_rules():
    for t in _texts():
        assert "—" not in t and "–" not in t, t
        assert not re.search(r"\b[A-Z]{4,}\b", t), t
        assert not re.search(r"Ajoyib|Albatta|xush kelibsiz", t), t


def test_optional_steps_are_marked_and_count_is_honest():
    n = len(sb.STEPS)
    for i, st in enumerate(sb.STEPS, 1):
        assert st.prompt.startswith(f"<b>{i}/{n} ·"), st.key
        if st.key in ("phone", "contacts"):
            assert "ixtiyoriy" not in st.prompt
        elif st.optional:
            assert "(ixtiyoriy)" in st.prompt, st.key
        else:
            assert "ixtiyoriy" not in st.prompt, st.key
    assert [st.key for st in sb.STEPS if not st.optional] == ["title", "category"]
    assert all(st.prompt.startswith(f"<b>{i}/{len(al.ASTEPS)} ·") for i, st in enumerate(al.ASTEPS, 1))


def test_texts_do_not_overclaim():
    s = Settings(channel_username="vacancyhub_uz")
    pub = Public(s, Database(":memory:"), set())
    for t in (pub._fmt(sb.WELCOME, name="A"), pub._fmt(sb.HOW), *promo.CAPTIONS):
        assert not re.search(r"maosh, manzil|har kuni ish qidirayotgan|O'zbekiston bo'yicha|bir necha daqiqa", t), t
    assert "asosan Toshkent" in pub._fmt(sb.WELCOME, name="A")
    assert f"{len(sb.STEPS)} ta" in pub._fmt(sb.HOW)


def test_rejection_texts_have_reasons_and_support():
    t = rejection_text("Kassir <x>", False, "support_hr")
    assert "Odatda sabab" in t and "@support_hr" in t and "&lt;x&gt;" in t and "qaytadan yuborishingiz" in t
    assert "@support_hr" not in rejection_text("Kassir", False, "")
    b = rejection_text("Kassir", True, "support_hr")
    assert "cheklandi" in b and "@support_hr" in b


async def test_banned_start_gets_a_reply(db):
    s, u, log = S(support_username="support_hr"), user(), []
    db.touch_user(u.id, "A", None)
    db.set_banned(u.id)
    pub = Public(s, db, set())
    await pub.start(NS(effective_user=u, effective_message=Msg(log, u)), NS(args=[]))
    assert "cheklangan" in log[0][0] and "@support_hr" in log[0][0]
    log.clear()
    assert await pub.on_message(NS(effective_user=u, effective_message=Msg(log, u, "salom")), NS(args=[]))
    assert log == []


def test_channel_post_deeplink_still_alert():
    from app.render import post_buttons
    rows = post_buttons({}, bot_username="VacancyHubUzBot")
    assert rows[-1][0][1] == "https://t.me/VacancyHubUzBot?start=alert"
