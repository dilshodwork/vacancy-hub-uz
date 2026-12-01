"""hh.uz integratsiyasi testlari (tarmoqsiz: soxta hh mijozi, soxta bot, httpx MockTransport)."""
import copy
import json
from pathlib import Path

import httpx
import pytest
from telegram.error import BadRequest

from app import hh_pipeline
from app.bot import format_stats
from app.config import ConfigError, Settings, load_settings
from app.db import Database
from app.dedup import HH, DedupCandidate, find_duplicate
from app.pipeline import process_item
from app.publisher import moderation_header
from app.schema import Extraction, Vacancy
from app.sources.hh_api import (SOURCE, HHAuthError, HHClient, HHRateLimited, html_to_text, parse_date,
                                vacancy_url)
from app.textnorm import fingerprint

NOW = 1_800_000_000.0
FIX = Path(__file__).parent / "fixtures" / "hh"

DESCRIPTION = (
    "<p><strong>Обязанности:</strong></p><ul><li>Разработка backend сервисов на Python и Django</li>"
    "<li>Проектирование REST API для мобильного приложения доставки</li>"
    "<li>Оптимизация запросов к базе данных PostgreSQL и кэширование в Redis</li></ul>"
    "<p><strong>Требования:</strong></p><ul><li>Опыт коммерческой разработки на Python от двух лет</li>"
    "<li>Уверенное знание SQL, Git и Docker</li><li>Умение писать тесты и проводить код ревью</li></ul>"
    "<p><strong>Условия:</strong></p><ul><li>Офис в центре Ташкента рядом с метро Ойбек</li>"
    "<li>Официальное трудоустройство, обед за счёт компании и ДМС</li></ul>"
)


def hh_vac(id="140000001", **over):
    """Spec'dagi rasmiy namunadan O'zbekiston vakansiyasi."""
    v = json.loads((FIX / "VacanciesVacancyForApplication.json").read_text(encoding="utf-8"))
    v.update({
        "id": id, "name": "Python-разработчик", "archived": False,
        "alternate_url": f"https://hh.uz/vacancy/{id}",
        "area": {"id": "2759", "name": "Ташкент"},
        "employer": {"id": "1", "name": "Express24"},
        "professional_roles": [{"id": "96", "name": "Программист, разработчик"}],
        "salary_range": {"currency": "UZS", "from": 8000000, "to": 12000000, "gross": False,
                         "mode": {"id": "MONTH"}, "frequency": {"id": "MONTHLY"}},
        "salary": None,
        "description": DESCRIPTION,
        "key_skills": [{"name": "Python"}, {"name": "Django"}, {"name": "PostgreSQL"}],
        "work_format": [{"id": "ON_SITE"}], "employment_form": {"id": "FULL"},
        "experience": {"id": "between1And3"}, "address": None, "contacts": None,
        "published_at": "2026-11-28T12:00:00+0300",
    })
    v.update(over)
    return v


def settings(**kw):
    s = Settings(moderation=True, require_contact=True, dedup_days=3, show_source=False, map_provider="yandex",
                 channel_id="@kanal", group_id="-1001", admin_ids=[1], admin_chat_id=1, publish_delay_seconds=0,
                 hh_enabled=True, hh_token="t", hh_user_agent="VacancyHubUZ/1.0 (a@b.uz)")
    for k, v in kw.items():
        setattr(s, k, v)
    return s


@pytest.fixture
def db():
    d = Database(":memory:")
    yield d
    d.close()


def vac_rows(db, source=None):
    q = "SELECT v.*, i.source FROM vacancies v JOIN items i ON i.id=v.item_id"
    rows = db.conn.execute(q + (" WHERE i.source=?" if source else ""), (source,) if source else ()).fetchall()
    return [dict(r) for r in rows]


# ---------------------------------------------------------------- tarmoqsiz yordamchilar

def test_vacancy_url_always_hh_uz():
    assert vacancy_url({"id": "5", "alternate_url": "https://hh.ru/vacancy/5"}) == "https://hh.uz/vacancy/5"
    assert vacancy_url({"id": "5", "alternate_url": "https://tashkent.hh.uz/vacancy/5"}) == "https://tashkent.hh.uz/vacancy/5"
    assert vacancy_url({"id": "7"}) == "https://hh.uz/vacancy/7"


def test_html_to_text_and_dates():
    assert html_to_text("<p>A&amp;B</p><ul><li>bir</li><li>ikki</li></ul>") == "A&B\nbir\nikki"
    assert parse_date("2026-11-28T23:00:01+0300") == parse_date("2026-11-28T20:00:01+0000")


def test_to_vacancy_and_card():
    v = hh_vac(address={"raw": "Ташкент, улица Амира Темура, 1"})
    m = hh_pipeline.to_vacancy(v)
    assert (m.title, m.company, m.city, m.category.value) == ("Python-разработчик", "Express24", "Toshkent", "it")
    assert m.salary_currency.value == "UZS" and m.apply_links == ["https://hh.uz/vacancy/140000001"]
    html = hh_pipeline.render_card(v, m)
    assert html.startswith("<b>Python-разработчик</b>\nExpress24\n")          # nom o'zgartirilmagan
    assert "8 000 000 – 12 000 000 so'm (qo'lga)\n📍 <b>Joy:</b>" in html     # har maydon o'z qatorida
    assert "Ташкент, улица Амира Темура, 1" in html and "Toshkent, Ташкент" not in html
    assert "Ko'nikmalar:</b> Python, Django, PostgreSQL" in html
    assert '<a href="https://hh.uz/vacancy/140000001">hh.uz</a>' in html
    assert "#IT" in html and "#Toshkent" in html
    assert "Обязанности" not in html                       # tavsif kartaga chiqmaydi


def test_shift_salary_and_gross_note():
    v = hh_vac(salary_range={"currency": "USD", "from": 30, "to": None, "gross": True, "mode": {"id": "SHIFT"}})
    label, note = hh_pipeline.salary_label_note(v)
    assert label == "Maosh" and note == "smenasiga, soliq chegirilgunga qadar"
    assert "Maosh:</b> 30$ dan (smenasiga, soliq chegirilgunga qadar)" in hh_pipeline.render_card(v, hh_pipeline.to_vacancy(v))


# ---------------------------------------------------------------- ingest

def test_ingest_salary_goes_to_moderation(db):
    assert hh_pipeline.ingest(db, settings(), hh_vac(), now=NOW) == "pending_moderation"
    r = vac_rows(db)[0]
    assert r["source"] == SOURCE and r["next_check_at"] == NOW + 6 * 3600 and "hh.uz" in r["html"]
    assert hh_pipeline.ingest(db, settings(), hh_vac(), now=NOW) is None   # ikkinchi marta olinmaydi


def test_ingest_hh_moderation_override(db):
    assert hh_pipeline.ingest(db, settings(hh_moderation=False), hh_vac(), now=NOW) == "approved"


def test_ingest_without_salary_is_reference(db):
    assert hh_pipeline.ingest(db, settings(), hh_vac(salary_range=None, salary=None), now=NOW) == "reference"
    assert vac_rows(db)[0]["html"] == ""


def test_ingest_archived_skipped(db):
    assert hh_pipeline.ingest(db, settings(), hh_vac(archived=True), now=NOW) == "skipped"
    assert vac_rows(db) == []


def test_same_title_other_city_not_duplicate(db):
    s = settings()
    assert hh_pipeline.ingest(db, s, hh_vac("1"), now=NOW) == "pending_moderation"
    assert hh_pipeline.ingest(db, s, hh_vac("2", area={"id": "2778", "name": "Самарканд"}), now=NOW) == "pending_moderation"
    assert hh_pipeline.ingest(db, s, hh_vac("3"), now=NOW) == "duplicate"   # o'sha shahar, o'sha kompaniya


# ---------------------------------------------------------------- TG <-> hh nusxalari

class FakeLLM:
    provider, model = "fake", "fake-1"

    def __init__(self, ex):
        self.ex = ex

    async def extract(self, *, text, links, source, today):
        return self.ex


def tg_item(db, text, source="ishmi_ish", post_id=10, now=NOW):
    iid = db.add_item(source=source, source_key=f"tg:{source}/{post_id}", source_url=f"https://t.me/{source}/{post_id}",
                      text=text, links=[], fingerprint=fingerprint(text), now=now)
    return db.get_item(iid)


TG_COPY = ("🔥 Вакансия: Python dasturchi\n\n" + html_to_text(DESCRIPTION) +
           "\n\nМаош: 8-12 млн\n📞 +998 90 123 45 67\n\n👉 @ishmi_ish kanaliga obuna bo'ling")


def tg_ex(title="Python dasturchi", n=1):
    vs = [Vacancy(title=title if i == 0 else f"Boshqa lavozim {i}", category="it", phones=["+998 90 123 45 67"])
          for i in range(n)]
    return Extraction(is_vacancy=True, is_suspicious=False, vacancies=vs)


async def test_tg_copy_of_hh_is_duplicate_and_tracked(db):
    s = settings()
    hh_pipeline.ingest(db, s, hh_vac(), now=NOW)
    it = tg_item(db, TG_COPY)
    await process_item(db, it, FakeLLM(tg_ex()), s, now=NOW + 60)
    tg = vac_rows(db, "ishmi_ish")[0]
    assert tg["status"] == "duplicate" and tg["reason"] == "hh.uz nusxasi: https://hh.uz/vacancy/140000001"
    st = db.stats(NOW - 10)
    assert st["hh_matches"] == [("ishmi_ish", 1)]
    text = format_stats(st)
    assert "hh.uz bilan bir xil chiqqan TG postlar: 1" in text and "@ishmi_ish: 1" in text


async def test_tg_copy_of_reference_still_posted_with_hint(db):
    s = settings()
    hh_pipeline.ingest(db, s, hh_vac(salary_range=None), now=NOW)
    await process_item(db, tg_item(db, TG_COPY), FakeLLM(tg_ex()), s, now=NOW + 60)
    tg = vac_rows(db, "ishmi_ish")[0]
    assert tg["status"] == "pending_moderation"
    assert tg["reason"] == "hh.uz'da ham bor: https://hh.uz/vacancy/140000001"
    header = moderation_header(db.get_vacancy(tg["id"]))
    assert "asl post" in header and "hh.uz vakansiyasiga o'xshaydi" in header
    assert db.stats(NOW)["hh_matches"] == [("ishmi_ish", 1)]


async def test_hh_after_tg_copy_marks_hh_duplicate(db):
    s = settings()
    await process_item(db, tg_item(db, TG_COPY), FakeLLM(tg_ex()), s, now=NOW)
    assert hh_pipeline.ingest(db, s, hh_vac(), now=NOW + 60) == "duplicate"
    hh = vac_rows(db, SOURCE)[0]
    assert hh["reason"] == "TG'da oldin chiqqan: https://t.me/ishmi_ish/10"
    first = db.conn.execute("SELECT first FROM hh_matches").fetchone()[0]
    assert first == "tg"


async def test_multi_vacancy_post_not_matched_by_text(db):
    s = settings()
    hh_pipeline.ingest(db, s, hh_vac(), now=NOW)
    await process_item(db, tg_item(db, TG_COPY), FakeLLM(tg_ex(n=2)), s, now=NOW + 60)
    assert {r["status"] for r in vac_rows(db, "ishmi_ish")} == {"pending_moderation"}


async def test_unrelated_tg_post_not_matched(db):
    s = settings()
    hh_pipeline.ingest(db, s, hh_vac(), now=NOW)
    other = ("Toshkentdagi restoranga ofitsiant kerak. Ish vaqti 10:00 dan 22:00 gacha, tushlik bepul, "
             "maosh har hafta beriladi, tajriba shart emas, yoshi 18 dan 30 gacha. Murojaat: +998 91 111 22 33")
    ex = Extraction(is_vacancy=True, is_suspicious=False,
                    vacancies=[Vacancy(title="Ofitsiant", category="service", phones=["+998 91 111 22 33"])])
    await process_item(db, tg_item(db, other, post_id=11), FakeLLM(ex), s, now=NOW + 60)
    assert vac_rows(db, "ishmi_ish")[0]["status"] == "pending_moderation"
    assert db.stats(NOW)["hh_matches"] == []


def test_find_duplicate_cross_needs_enough_text():
    a = DedupCandidate(1, "a", "", [], "qisqa matn", origin=HH)
    b = DedupCandidate(2, "b", "", [], "qisqa matn", origin="tg")
    assert find_duplicate(b, [a]) is None


# ---------------------------------------------------------------- yig'uvchi (soxta hh)

class FakeHH:
    def __init__(self, pages, details=None):
        self.pages = pages            # page -> list[item]
        self.details = details or {}
        self.searches, self.fetched = [], []

    async def search(self, *, area, date_from, page=0, only_with_salary=False):
        self.searches.append((area, date_from, page, only_with_salary))
        return {"items": self.pages.get(page, []), "pages": len(self.pages)}

    async def vacancy(self, vid):
        self.fetched.append(vid)
        return self.details.get(vid, hh_vac(vid))


async def nosleep(_):
    pass


async def test_collect_first_run_sets_start_point(db):
    hh = FakeHH({0: [hh_vac("1")]})
    assert await hh_pipeline.collect_once(db, settings(), hh, now=NOW, sleep=nosleep) == 0
    assert hh.searches == [] and db.get_last_post_id(SOURCE) == int(NOW)


async def test_collect_pages_and_skips_known(db):
    s = settings(hh_backfill_hours=2)
    p0 = [hh_vac("1", published_at="2027-01-15T08:00:00+0000"), hh_vac("2", area={"id": "2778", "name": "Самарканд"})]
    hh = FakeHH({0: p0, 1: [hh_vac("3", area={"id": "2780", "name": "Нукус"})]})
    assert await hh_pipeline.collect_once(db, s, hh, now=NOW, sleep=nosleep) == 3
    assert [x[2] for x in hh.searches] == [0, 1]
    assert hh.searches[0][0] == "97" and hh.searches[0][3] is False    # reference uchun hammasi olinadi
    assert hh.searches[0][1] == "2027-01-15T05:50:00+0000"               # NOW-2 soat-10 daqiqa
    assert db.get_last_post_id(SOURCE) == int(parse_date("2027-01-15T08:00:00+0000"))
    hh2 = FakeHH({0: p0})
    assert await hh_pipeline.collect_once(db, s, hh2, now=NOW + 300, sleep=nosleep) == 0
    assert hh2.fetched == []                                              # bazadagilar qayta so'ralmaydi


async def test_collect_only_salary_when_reference_off(db):
    s = settings(hh_backfill_hours=1, hh_reference_all=False)
    hh = FakeHH({0: []})
    await hh_pipeline.collect_once(db, s, hh, now=NOW, sleep=nosleep)
    assert hh.searches[0][3] is True


# ---------------------------------------------------------------- arxiv

class FakeBot:
    def __init__(self, delete_error=None):
        self.deleted, self.edited = [], []
        self.delete_error = delete_error

    async def delete_message(self, chat_id, message_id):
        if self.delete_error:
            raise self.delete_error
        self.deleted.append((chat_id, message_id))

    async def edit_message_text(self, chat_id, message_id, text, parse_mode=None):
        self.edited.append((chat_id, message_id, text))


def _published(db, s, vid="1"):
    hh_pipeline.ingest(db, s, hh_vac(vid), now=NOW)
    r = vac_rows(db)[-1]
    db.update_vacancy(r["id"], status="published", channel_msg_id=11, group_msg_id=22)
    return r["id"]


async def test_archive_check_not_due_yet(db):
    s = settings()
    _published(db, s)
    hh = FakeHH({})
    assert await hh_pipeline.archive_check_once(db, s, hh, FakeBot(), now=NOW + 60, sleep=nosleep) == 0
    assert hh.fetched == []


async def test_archive_check_alive_reschedules(db):
    s = settings()
    vid = _published(db, s)
    later = NOW + 7 * 3600
    assert await hh_pipeline.archive_check_once(db, s, FakeHH({}), FakeBot(), now=later, sleep=nosleep) == 0
    assert db.get_vacancy(vid).status == "published"
    assert vac_rows(db)[0]["next_check_at"] == later + 6 * 3600


async def test_archive_check_deletes_published(db):
    s = settings()
    vid = _published(db, s)
    bot = FakeBot()
    hh = FakeHH({}, {"1": hh_vac("1", archived=True)})
    assert await hh_pipeline.archive_check_once(db, s, hh, bot, now=NOW + 7 * 3600, sleep=nosleep) == 1
    assert bot.deleted == [("@kanal", 11), ("-1001", 22)]
    v = db.get_vacancy(vid)
    assert v.status == "archived" and v.reason == "hh.uz'da arxivga tushdi"


async def test_archive_check_edits_when_cannot_delete(db):
    s = settings()
    _published(db, s)
    bot = FakeBot(delete_error=BadRequest("Message can't be deleted"))

    class Gone(FakeHH):
        async def vacancy(self, vid):
            return None
    assert await hh_pipeline.archive_check_once(db, s, Gone({}), bot, now=NOW + 7 * 3600, sleep=nosleep) == 1
    assert [e[:2] for e in bot.edited] == [("@kanal", 11), ("-1001", 22)]
    assert "yopilgan" in bot.edited[0][2]
    assert vac_rows(db)[0]["reason"] == "hh.uz'dan o'chirilgan"


async def test_archive_check_pending_moderation(db):
    s = settings()
    hh_pipeline.ingest(db, s, hh_vac("1"), now=NOW)
    hh = FakeHH({}, {"1": hh_vac("1", archived=True)})
    assert await hh_pipeline.archive_check_once(db, s, hh, FakeBot(), now=NOW + 7 * 3600, sleep=nosleep) == 1
    assert vac_rows(db)[0]["status"] == "archived"


# ---------------------------------------------------------------- HTTP mijoz

def _client(handler):
    return HHClient(token="tok", user_agent="VacancyHubUZ/1.0 (a@b.uz)",
                    client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))


async def test_client_sends_headers_and_params():
    seen = {}

    def h(req):
        seen.update(url=str(req.url), auth=req.headers.get("authorization"), ua=req.headers.get("hh-user-agent"))
        return httpx.Response(200, json={"items": [], "pages": 0})
    await _client(h).search(area="97", date_from="2027-01-01T00:00:00+0000")
    assert "host=hh.uz" in seen["url"] and "area=97" in seen["url"] and "order_by=publication_time" in seen["url"]
    assert seen["auth"] == "Bearer tok" and seen["ua"].startswith("VacancyHubUZ")


@pytest.mark.parametrize("status,body,exc", [
    (403, {"errors": [{"type": "oauth", "value": "bad_authorization"}]}, HHAuthError),
    (403, {"errors": [{"type": "forbidden"}]}, HHAuthError),
    (429, {}, HHRateLimited),
])
async def test_client_errors(status, body, exc):
    with pytest.raises(exc):
        await _client(lambda req: httpx.Response(status, json=body)).vacancy("1")


async def test_client_404_is_none():
    assert await _client(lambda req: httpx.Response(404, json={"errors": [{"type": "not_found"}]})).vacancy("1") is None


# ---------------------------------------------------------------- sozlamalar va baza

def test_config_hh_requires_token_and_email(monkeypatch):
    for k in ("HH_TOKEN", "HH_USER_AGENT"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("HH_ENABLED", "true")
    with pytest.raises(ConfigError) as e:
        load_settings(need_telegram=False, need_llm=False, env_file=None)
    msg = str(e.value)
    assert "HH_TOKEN" in msg and "HH_USER_AGENT" in msg
    monkeypatch.setenv("HH_TOKEN", "x")
    monkeypatch.setenv("HH_USER_AGENT", "VacancyHubUZ/1.0 (a@b.uz)")
    monkeypatch.setenv("HH_AREA", "2759")
    s = load_settings(need_telegram=False, need_llm=False, env_file=None)
    assert s.hh_enabled and s.hh_area == "2759" and s.hh_moderation is None


def test_config_hh_off_by_default(monkeypatch):
    monkeypatch.delenv("HH_ENABLED", raising=False)
    assert load_settings(need_telegram=False, need_llm=False, env_file=None).hh_enabled is False


def test_migration_adds_column(tmp_path):
    import sqlite3
    p = tmp_path / "old.db"
    c = sqlite3.connect(p)
    c.executescript("CREATE TABLE vacancies(id INTEGER PRIMARY KEY AUTOINCREMENT, item_id INTEGER NOT NULL, data TEXT,"
                    " html TEXT, category TEXT, title_norm TEXT, company_norm TEXT, contact_hashes TEXT, status TEXT NOT NULL,"
                    " reason TEXT, moderation_msg TEXT, channel_msg_id INTEGER, group_msg_id INTEGER,"
                    " attempts INTEGER NOT NULL DEFAULT 0, next_attempt_at REAL, created_at REAL NOT NULL, updated_at REAL NOT NULL);")
    c.close()
    d = Database(str(p))
    cols = {r["name"] for r in d.conn.execute("PRAGMA table_info(vacancies)")}
    assert "next_check_at" in cols
    d.close()
