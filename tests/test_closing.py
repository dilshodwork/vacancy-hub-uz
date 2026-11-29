"""Ish beruvchi so'rovi bilan vakansiyani yopish: qidiruv, o'chirish, 30 kunlik blok."""
import pytest
from telegram.error import BadRequest, NetworkError

from app import closing, reports
from app.config import Settings
from app.db import Database
from app.pipeline import process_item
from app.publisher import retract_detail
from app.schema import Extraction, Vacancy
from app.textnorm import fingerprint
from app.validate import contact_hashes

CH, GR = "-1001111111111", "-1002222222222"
NOW = 1_800_000_000.0
DAY = 86400


def S(**kw):
    base = dict(bot_token="x", channel_id=CH, group_id=GR, admin_ids=[7], channel_username="vacancyhub_uz",
                moderation=False, require_contact=True)
    base.update(kw)
    return Settings(**base)


@pytest.fixture
def db():
    d = Database(":memory:")
    yield d
    d.close()


_k = {"i": 0}


def published(db, *, phones=("+998 90 123 45 67",), emails=(), tg=(), title="Sotuv menejeri", ch_mid=None,
              gr_mid=None, at=NOW):
    _k["i"] += 1
    i = _k["i"]
    db.add_item(source="ishmi_ish", source_key=f"tg:ishmi_ish/{i}", source_url="u", text="t", links=[],
                fingerprint=f"f{i}")
    iid = db.conn.execute("SELECT id FROM items WHERE source_key=?", (f"tg:ishmi_ish/{i}",)).fetchone()[0]
    v = Vacancy(title=title, category="sales", company="Baland", phones=list(phones), emails=list(emails),
                telegram_contacts=list(tg))
    vid = db.add_vacancy(item_id=iid, data=v.model_dump(mode="json"), html="<b>x</b>", category="sales",
                         title_norm=title.lower(), company_norm="baland", contact_hashes=contact_hashes(v),
                         status="approved", now=at)
    db.update_vacancy(vid, channel_msg_id=ch_mid or 100 + i, group_msg_id=gr_mid or 200 + i)
    db.mark_published(vid, v.model_dump(mode="json"), "ishmi_ish", now=at)
    return vid


# ---------------------------------------------------------------- so'rovni tushunish

def test_parse_links():
    s = S()
    q = closing.parse_query("https://t.me/vacancyhub_uz/45 va t.me/s/vacancyhub_uz/46", s)
    assert q.channel_msg_ids == [45, 46]
    q = closing.parse_query("t.me/vacancyhub_chat/9/77 https://t.me/vacancyhub_chat/78", s, group_username="vacancyhub_chat")
    assert q.group_msg_ids == [77, 78]
    q = closing.parse_query("https://t.me/c/1111111111/45  https://t.me/c/2222222222/15/80", s)
    assert q.channel_msg_ids == [45] and q.group_msg_ids == [80]
    q = closing.parse_query("https://t.me/boshqa_kanal/45", s)
    assert q.empty


def test_parse_forward_from_channel():
    q = closing.parse_query("", S(), forward_chat_id=int(CH), forward_msg_id=31)
    assert q.channel_msg_ids == [31]
    q = closing.parse_query("", S(), forward_chat_id=-100999, forward_msg_id=31)
    assert q.empty
    q = closing.parse_query("", S(), forward_from_bot=True)
    assert q.empty and q.from_group_forward


def test_parse_contacts():
    q = closing.parse_query("raqam: 90 123 45 67, hr@baland.uz, @Baland_HR va @VacancyHubUzBot", S(),
                            own_usernames=("VacancyHubUzBot",))
    assert q.contacts == ["+998 90 123 45 67", "hr@baland.uz", "@Baland_HR"]
    assert len(q.hashes) == 3
    # havoladagi raqam telefon deb olinmaydi
    q = closing.parse_query("https://t.me/vacancyhub_uz/901234567", S())
    assert q.channel_msg_ids == [901234567] and not q.hashes


# ---------------------------------------------------------------- qidiruv

def test_find_by_link_phone_email_username(db):
    a = published(db, ch_mid=45)
    b = published(db, phones=("+998 93 555 66 77",), emails=("hr@baland.uz",), tg=("@Baland_HR",))
    s = S()
    assert [v.id for v in closing.find(db, closing.parse_query("t.me/vacancyhub_uz/45", s))[0]] == [a]
    assert [v.id for v in closing.find(db, closing.parse_query("+998901234567", s))[0]] == [a]
    assert [v.id for v in closing.find(db, closing.parse_query("HR@Baland.uz", s))[0]] == [b]
    assert [v.id for v in closing.find(db, closing.parse_query("@baland_hr", s))[0]] == [b]
    assert closing.find(db, closing.parse_query("+998 97 000 11 22", s)) == ([], [])


def test_one_phone_many_vacancies(db):
    ids = {published(db, title=t) for t in ("Kassir", "Sotuvchi", "Omborchi")}
    found, _ = closing.find(db, closing.parse_query("90 123 45 67", S()))
    assert {v.id for v in found} == ids


def test_closed_reported_separately(db):
    a = published(db, ch_mid=45)
    assert db.close_vacancy(a, "Diyorbek", now=NOW + 10)
    found, closed = closing.find(db, closing.parse_query("t.me/vacancyhub_uz/45", S()))
    assert found == [] and [v.id for v in closed] == [a]
    assert "allaqachon yopilgan" in closing.closed_text(db, closed[0])
    assert not db.close_vacancy(a, "Diyorbek")       # ikkinchi marta yopilmaydi


def test_card_uses_facts_after_cleanup(db):
    a = published(db, ch_mid=45, gr_mid=80, at=NOW - 10 * DAY)
    db.cleanup(7, now=NOW)
    v = db.get_vacancy(a)
    text, kb = closing.card(db, S(), v, "vacancyhub_chat")
    assert "Sotuv menejeri" in text and "Baland" in text
    assert 'href="https://t.me/vacancyhub_uz/45"' in text and 'href="https://t.me/vacancyhub_chat/80"' in text
    assert kb.inline_keyboard[0][0].callback_data == f"cls:do:{a}"


# ---------------------------------------------------------------- o'chirish

class Bot:
    def __init__(self, delete_err=None, edit_err=None):
        self.delete_err, self.edit_err = delete_err or {}, edit_err or {}
        self.deleted, self.edited = [], []

    async def delete_message(self, chat_id, message_id):
        if chat_id in self.delete_err:
            raise self.delete_err[chat_id]
        self.deleted.append((chat_id, message_id))

    async def edit_message_text(self, chat_id, message_id, text, parse_mode=None):
        if chat_id in self.edit_err:
            raise self.edit_err[chat_id]
        self.edited.append((chat_id, message_id, text))


async def test_retract_deletes_both(db):
    v = db.get_vacancy(published(db, ch_mid=45, gr_mid=80))
    bot = Bot()
    assert await retract_detail(bot, S(), v) == {"channel": "deleted", "group": "deleted"}
    assert bot.deleted == [(CH, 45), (GR, 80)]


async def test_retract_old_post_falls_back_to_edit(db):
    v = db.get_vacancy(published(db, ch_mid=45, gr_mid=80))
    bot = Bot(delete_err={CH: BadRequest("Message can't be deleted")}, )
    res = await retract_detail(bot, S(), v)
    assert res == {"channel": "edited", "group": "deleted"}
    assert bot.edited[0][:2] == (CH, 45) and "yopilgan" in bot.edited[0][2]


async def test_retract_already_deleted_and_network_error(db):
    v = db.get_vacancy(published(db, ch_mid=45, gr_mid=80))
    bot = Bot(delete_err={CH: BadRequest("Message to delete not found"), GR: NetworkError("timeout")})
    res = await retract_detail(bot, S(), v)
    assert res == {"channel": "missing", "group": "failed"}
    text = closing.result_text(db, S(), v, res, closed=False)
    assert "To'liq yopilmadi" in text and "qayta bosib" in text


def test_result_text_ok(db):
    v = db.get_vacancy(published(db))
    text = closing.result_text(db, S(), v, {"channel": "deleted", "group": "edited"}, closed=True)
    assert "✅ <b>Yopildi:</b> Sotuv menejeri" in text and "30 kun" in text


# ---------------------------------------------------------------- 30 kunlik blok

class LLM:
    provider, model = "fake", "fake-1"

    def __init__(self, v):
        self.v = v

    async def extract(self, **kw):
        return Extraction(is_vacancy=True, is_suspicious=False, vacancies=[self.v])


def repost(db, i, at):
    text = f"Sotuv menejeri kerak, Baland kompaniyasi. Tel: +998 90 123 45 67 ({i})"
    db.add_item(source="unilance", source_key=f"tg:unilance/{i}", source_url="u2", text=text, links=[],
                fingerprint=fingerprint(text))
    return db.next_items(limit=50, now=at)[-1]


async def test_closed_vacancy_blocked_30_days(db):
    a = published(db, at=NOW - 20 * DAY)
    db.close_vacancy(a, "Diyorbek", now=NOW - 19 * DAY)
    v = Vacancy(title="Sotuv menejeri", category="sales", company="Baland", phones=["+998 90 123 45 67"])
    s = S()
    it = repost(db, 1, NOW)
    await process_item(db, it, LLM(v), s, now=NOW)
    row = db.conn.execute("SELECT status, reason FROM vacancies WHERE item_id=?", (it.id,)).fetchone()
    assert row["status"] == "duplicate" and "yopilgan vakansiya qayta chiqdi" in row["reason"]
    # 30 kundan keyin yana chiqadi
    it2 = repost(db, 2, NOW + 12 * DAY)
    await process_item(db, it2, LLM(v), s, now=NOW + 12 * DAY)
    assert db.conn.execute("SELECT status FROM vacancies WHERE item_id=?", (it2.id,)).fetchone()[0] == "approved"


async def test_other_vacancy_of_same_employer_not_blocked(db):
    a = published(db)
    db.close_vacancy(a, "Diyorbek", now=NOW)
    v = Vacancy(title="Buxgalter", category="finance", company="Baland", phones=["+998 90 123 45 67"])
    it = repost(db, 3, NOW + DAY)
    await process_item(db, it, LLM(v), S(), now=NOW + DAY)
    assert db.conn.execute("SELECT status FROM vacancies WHERE item_id=?", (it.id,)).fetchone()[0] == "approved"


# ---------------------------------------------------------------- hisobot

def test_report_counts_closed(db):
    a = published(db, at=NOW - 3600)
    db.close_vacancy(a, "Diyorbek", now=NOW - 60)
    s = S(moderation=True)
    m = reports.compute(db, s, NOW - DAY, NOW)
    assert m["closed"] == 1
    p = reports.Period("daily", "k", NOW - DAY, NOW, NOW)
    text = reports.render(p, m, None, reports.subscribers(db, p.start, (1, 1)), {}, s, {}, now=NOW)
    assert "Ish beruvchi so'rovi bilan yopildi: <b>1</b>" in text
