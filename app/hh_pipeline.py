"""hh.uz vakansiyalari konveyeri (AI'siz). TZ §4.2.

hh vakansiyasi tuzilgan ma'lumot bilan keladi, shuning uchun AI chaqirilmaydi: karta hh
maydonlaridan yasaladi, toifa kasb roli bo'yicha olinadi. hh API shartlari (3.11):
material o'zgartirilmaydi, arxivga tushgan vakansiya kanaldan o'chiriladi.

Maoshsiz vakansiyalar (HH_ONLY_WITH_SALARY) kanalga chiqmaydi, lekin HH_REFERENCE_ALL
yoqilgan bo'lsa `reference` holatida saqlanadi. Ular faqat TG kanallar hh.uz'dan ko'chirgan
postlarni topish uchun kerak.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time

from app.config import Settings
from app.db import REFERENCE_STATUS, Database
from app.dedup import HH, DedupCandidate, find_duplicate
from app.pipeline import candidates
from app.publisher import retract_published
from app.render import render_hh_card
from app.schema import Category, Currency, EmploymentType, Vacancy, WorkFormat
from app.sources.hh_api import (MAX_DEPTH, PER_PAGE, SOURCE, HHClient, format_date, parse_date,
                                phone_digits, plain_text, salary_of, vacancy_url)
from app.sources.hh_areas import area_uz
from app.sources.hh_roles import category_for
from app.textnorm import fingerprint, norm_company, norm_title
from app.validate import contact_hashes, normalize_phone

log = logging.getLogger(__name__)

OVERLAP_SECONDS = 600          # date_from 5 daqiqaga yaxlitlanadi, shuning uchun 10 daqiqa ustma-ust olamiz
REQUEST_PAUSE = 1.0            # hh so'rovlari orasida (sekundiga 1 tadan ko'p emas)

CURRENCIES = {"UZS": Currency.UZS, "USD": Currency.USD, "EUR": Currency.EUR, "RUR": Currency.RUB, "RUB": Currency.RUB}
WORK_FORMATS = {"ON_SITE": WorkFormat.office, "REMOTE": WorkFormat.remote, "HYBRID": WorkFormat.hybrid}
EMPLOYMENT = {"FULL": EmploymentType.full_time, "PART": EmploymentType.part_time,
              "PROJECT": EmploymentType.project, "FLY_IN_FLY_OUT": EmploymentType.shift,
              "SIDE_JOB": EmploymentType.part_time,
              # eski `employment` lug'ati
              "full": EmploymentType.full_time, "part": EmploymentType.part_time,
              "project": EmploymentType.project, "probation": EmploymentType.internship}
EXPERIENCE = {"noExperience": "Talab qilinmaydi", "between1And3": "1 yildan 3 yilgacha",
              "between3And6": "3 yildan 6 yilgacha", "moreThan6": "6 yildan ortiq"}
# salary_range.mode: (yorliq, izoh)
SALARY_MODES = {"MONTH": ("Oylik", None), "SHIFT": ("Maosh", "smenasiga"), "HOUR": ("Maosh", "soatiga"),
                "FLY_IN_FLY_OUT": ("Maosh", "vaxta uchun"), "SERVICE": ("Maosh", "ish uchun")}


def _first_id(x) -> str | None:
    if isinstance(x, list):
        x = x[0] if x else None
    return (x or {}).get("id") if isinstance(x, dict) else None


def _schedule(v: dict) -> str | None:
    """'5/2, 8 soat' kabi. Faqat aniq o'girib bo'ladigan qiymatlar."""
    parts = []
    for d in v.get("work_schedule_by_days") or []:
        name = (d.get("name") or "").strip()
        if re.fullmatch(r"[\d/ ]+", name):
            parts.append(name.replace(" ", ""))
    for h in v.get("working_hours") or []:
        m = re.fullmatch(r"HOURS_(\d+)", h.get("id") or "")
        if m:
            parts.append(f"{m.group(1)} soat")
    return ", ".join(dict.fromkeys(parts)) or None


def salary_label_note(v: dict) -> tuple[str, str | None]:
    sr = salary_of(v) or {}
    label, note = SALARY_MODES.get(_first_id(sr.get("mode")) or "MONTH", ("Oylik", None))
    notes = [note] if note else []
    if sr.get("gross") is True:
        notes.append("soliq chegirilgunga qadar")
    elif sr.get("gross") is False:
        notes.append("qo'lga")
    return label, ", ".join(notes) or None


def to_vacancy(v: dict) -> Vacancy:
    """hh vakansiyasi -> bizning Vacancy (nom va kompaniya asl holicha)."""
    sr = salary_of(v) or {}
    emp_id = _first_id(v.get("employment_form")) or _first_id(v.get("employment"))
    emp = EMPLOYMENT.get(emp_id) if emp_id else None
    if v.get("internship"):
        emp = EmploymentType.internship
    return Vacancy(
        title=(v.get("name") or "").strip() or "Vakansiya",
        category=Category(category_for(v.get("professional_roles"))),
        company=((v.get("employer") or {}).get("name") or None),
        salary_from=sr.get("from") or None,
        salary_to=sr.get("to") or None,
        salary_currency=CURRENCIES.get(sr.get("currency") or ""),
        city=area_uz(v.get("area")),
        work_format=WORK_FORMATS.get(_first_id(v.get("work_format")) or ""),
        employment_type=emp,
        experience=EXPERIENCE.get(_first_id(v.get("experience")) or ""),
        apply_links=[vacancy_url(v)],
    )


def hh_contact_hashes(v: dict) -> list[str]:
    phones = [p for p in (normalize_phone("+" + d) for d in phone_digits(v)) if p]
    email = (v.get("contacts") or {}).get("email")
    return contact_hashes(Vacancy(title="x", category=Category.other, phones=phones, emails=[email] if email else []))


def render_card(v: dict, model: Vacancy) -> str:
    label, note = salary_label_note(v)
    addr = (v.get("address") or {})
    address = addr.get("raw") or ", ".join(x for x in (addr.get("street"), addr.get("building")) if x) or None
    return render_hh_card(model, url=vacancy_url(v), salary_label=label, salary_note=note,
                          schedule=_schedule(v), skills=[k.get("name", "") for k in v.get("key_skills") or []],
                          address=address, city_names=tuple(x for x in [(v.get("area") or {}).get("name")] if x))


def ingest(db: Database, s: Settings, v: dict, now: float | None = None) -> str | None:
    """Bitta to'liq hh vakansiyasini bazaga oladi. Natija holati yoki None (allaqachon bor)."""
    now = now or time.time()
    url = vacancy_url(v)
    text = plain_text(v)
    item_id = db.add_item(source=SOURCE, source_key=f"hh:{v.get('id')}", source_url=url, text=text,
                          links=[url], fingerprint=fingerprint(text) if text else None, now=now)
    if item_id is None:
        return None
    if v.get("archived"):
        db.set_item_status(item_id, "skipped", "hh.uz'da arxivda", now=now)
        return "skipped"

    model = to_vacancy(v)
    tn, cn, ch = norm_title(model.title), norm_company(model.company), hh_contact_hashes(v)
    since = now - s.dedup_days * 86400
    moderation = s.moderation if s.hh_moderation is None else s.hh_moderation
    cand = DedupCandidate(item_id=item_id, title_norm=tn, company_norm=cn, contact_hashes=ch, text=text,
                          origin=HH, url=url, source=SOURCE, city=model.city)

    if s.hh_only_with_salary and salary_of(v) is None:
        status, reason, html = REFERENCE_STATUS, "maosh ko'rsatilmagan: faqat solishtirish uchun", ""
        # maoshsiz hh vakansiyasining TG nusxasi oldin chiqqan bo'lsa ham kuzatamiz
        tg = find_duplicate(cand, [c for c in candidates(db, since) if c.origin != HH])
        if tg:
            _record(db, tg, cand, first="tg", now=now)
    else:
        html = render_card(v, model)
        dup = find_duplicate(cand, candidates(db, since))
        if dup:
            status = "duplicate"
            reason = (f"TG'da oldin chiqqan: {dup.url}" if dup.origin != HH else f"hh.uz'da o'xshashi bor: {dup.url}")
            if dup.origin != HH:
                _record(db, dup, cand, first="tg", now=now)
        else:
            status, reason = ("pending_moderation" if moderation else "approved"), None

    vac_id = db.add_vacancy(item_id=item_id, data=model.model_dump(mode="json"), html=html,
                            category=model.category.value, title_norm=tn, company_norm=cn, contact_hashes=ch,
                            status=status, reason=reason, now=now)
    if status in ("pending_moderation", "approved"):
        db.update_vacancy(vac_id, next_check_at=now + s.hh_archive_check_hours * 3600, now=now)
    db.set_item_status(item_id, "accepted", status, now=now)
    log.info("hh.uz '%s' -> %s (%s)", model.title, status, url)
    return status


def _record(db: Database, tg, hh, *, first: str, now: float):
    db.add_hh_match(tg_item_id=tg.item_id, hh_item_id=hh.item_id, tg_source=tg.source, tg_url=tg.url,
                    hh_url=hh.url, first=first, now=now)


async def collect_once(db: Database, s: Settings, hh: HHClient, now: float | None = None,
                       sleep=asyncio.sleep) -> int:
    """Oxirgi tekshiruvdan beri chiqqan hh vakansiyalarini oladi. Qo'shilganlar sonini qaytaradi.

    Holat source_state'da: last_post_id = oxirgi ko'rilgan published_at (unix). Sikl o'rtasida
    xato bo'lsa holat yangilanmaydi va keyingi safar qayta o'qiladi (bazadagilar o'tkazib yuboriladi).
    """
    now = now or time.time()
    last = db.get_last_post_id(SOURCE)
    if last is None:
        if s.hh_backfill_hours <= 0:
            db.set_last_post_id(SOURCE, int(now), now=now)
            log.info("hh.uz: boshlang'ich nuqta belgilandi, keyingi tekshiruvdan yangilari olinadi")
            return 0
        last = int(now - s.hh_backfill_hours * 3600)
    only_salary = s.hh_only_with_salary and not s.hh_reference_all
    date_from = format_date(last - OVERLAP_SECONDS)
    newest, added, page = float(last), 0, 0
    while True:
        data = await hh.search(area=s.hh_area, date_from=date_from, page=page, only_with_salary=only_salary)
        for it in data.get("items") or []:
            ts = parse_date(it.get("published_at"))
            if ts:
                newest = max(newest, ts)
            if db.has_item(f"hh:{it.get('id')}"):
                continue
            await sleep(REQUEST_PAUSE)
            full = await hh.vacancy(str(it.get("id")))
            if full and ingest(db, s, full, now=now):
                added += 1
        page += 1
        if page >= int(data.get("pages") or 0) or page * PER_PAGE >= MAX_DEPTH:
            break
        await sleep(REQUEST_PAUSE)
    db.set_last_post_id(SOURCE, int(min(newest, now)), now=now)
    if added:
        log.info("hh.uz: %s ta yangi vakansiya", added)
    return added


async def archive_check_once(db: Database, s: Settings, hh: HHClient, bot, now: float | None = None,
                             sleep=asyncio.sleep, limit: int = 20) -> int:
    """Arxivga tushgan (yoki o'chirilgan) hh vakansiyalarini kanal va guruhdan oladi.
    Shu safar yopilganlar sonini qaytaradi."""
    now = now or time.time()
    closed = 0
    for v in db.hh_due_for_check(SOURCE, now=now, limit=limit):
        vid = v.data.get("_source_key", "").split(":", 1)[-1]
        await sleep(REQUEST_PAUSE)
        full = await hh.vacancy(vid)
        if full is not None and not full.get("archived"):
            db.update_vacancy(v.id, next_check_at=now + s.hh_archive_check_hours * 3600, now=now)
            continue
        why = "hh.uz'da arxivga tushdi" if full is not None else "hh.uz'dan o'chirilgan"
        if v.status == "published":
            if not await retract_published(bot, s, v):
                db.update_vacancy(v.id, next_check_at=now + 3600, now=now)   # keyinroq qayta
                continue
            db.update_vacancy(v.id, status="archived", reason=why, now=now)
        elif not db.set_vacancy_status_if(v.id, v.status, "archived", reason=why):
            continue   # shu orada holati o'zgardi (masalan, joylandi): keyingi safar
        closed += 1
        log.info("hh.uz vakansiyasi #%s yopildi (%s): %s", v.id, why, v.source_url)
    return closed
