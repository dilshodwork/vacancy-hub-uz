"""Post -> vakansiya konveyeri (TZ §5, §6.2–6.6). Telegram'ga hech narsa yubormaydi."""
import logging
import time
from datetime import datetime, timezone, timedelta

from app.config import Settings
from app.db import REFERENCE_STATUS, Database, Item, VacancyRow
from app.dedup import HH, DedupCandidate, find_duplicate
from app.llm.base import LLMClient, LLMPermanentError, LLMTransientError
from app.prefilter import prefilter
from app.render import render_vacancy
from app.textnorm import find_urls, norm_company, norm_title
from app.validate import clean_vacancy, contact_hashes, has_contact

log = logging.getLogger(__name__)

MAX_ATTEMPTS = 5
MAX_VACANCIES_PER_POST = 5
TASHKENT = timezone(timedelta(hours=5))


def retry_delay(attempt: int) -> float:
    """60 s × 2^n, ko'pi bilan 1 soat."""
    return min(60 * (2 ** attempt), 3600)


def post_urls(item: Item) -> list[str]:
    seen, out = set(), []
    for u in list(item.links) + find_urls(item.text):
        if u not in seen:
            seen.add(u)
            out.append(u)
    return out


def candidate_from_row(r: VacancyRow, multi: bool = False) -> DedupCandidate:
    hh = r.item_source == "hh.uz"
    return DedupCandidate(item_id=r.item_id, title_norm=r.title_norm, company_norm=r.company_norm,
                          contact_hashes=r.contact_hashes, text=r.item_text, origin=HH if hh else "tg",
                          url=r.source_url or "", source=r.item_source, city=(r.data or {}).get("city"),
                          status=r.status, multi=multi)


def candidates(db: Database, since: float, statuses: tuple[str, ...] | None = None) -> list[DedupCandidate]:
    """Bazadagi faol vakansiyalar dublikat nomzodi sifatida. Bitta postdan bir nechta
    vakansiya chiqqan bo'lsa multi=True (hh bilan matn bo'yicha solishtirilmaydi)."""
    rows = db.active_candidates(since) if statuses is None else db.active_candidates(since, statuses)
    per_item: dict[int, int] = {}
    for r in rows:
        per_item[r.item_id] = per_item.get(r.item_id, 0) + 1
    return [candidate_from_row(r, multi=per_item[r.item_id] > 1) for r in rows]


async def process_item(db: Database, item: Item, llm: LLMClient, s: Settings, now: float | None = None) -> str:
    """Bitta postni ishlaydi va item'ning yangi holatini qaytaradi.

    Hammasi-yoki-hech-narsa: vakansiyalar avval xotirada yig'iladi, keyin hamma add_vacancy va item holati
    bitta tranzaksiyada yoziladi. O'rtada xato bo'lsa bazada yarim natija qolmaydi, qayta urinish
    takroriy vakansiya (va AUTO rejimda ikki marta joylash) bermaydi."""
    now = now or time.time()
    since = now - s.dedup_days * 86400

    if db.has_vacancies_for_item(item.id):
        # oldingi urinish vakansiyalarni yozib bo'lgan: AI'ni qayta chaqirmaymiz, takror yozmaymiz
        db.set_item_status(item.id, "accepted", "allaqachon ishlangan", now=now)
        log.warning("Post allaqachon ishlangan, qayta ishlanmadi: %s", item.source_url)
        return "accepted"

    ok, why = prefilter(item.text)
    if not ok:
        db.set_item_status(item.id, "skipped", why)
        return "skipped"

    if item.fingerprint and db.fingerprint_seen(item.fingerprint, since=since, before_id=item.id):
        db.set_item_status(item.id, "duplicate", "aynan shu matn oxirgi kunlarda bo'lgan")
        log.info("Aynan bir xil matn, AI'siz o'tkazildi: %s", item.source_url)
        return "duplicate"

    today = datetime.fromtimestamp(now, TASHKENT).strftime("%Y-%m-%d")
    try:
        ex = await llm.extract(text=item.text, links=item.links, source=item.source, today=today)
    except LLMTransientError as e:
        attempts = item.attempts + 1
        if attempts >= MAX_ATTEMPTS:
            db.set_item_status(item.id, "failed", f"AI vaqtinchalik xato, {attempts} marta: {e}")
            log.error("AI %s marta javob bermadi, post tashlandi: %s", attempts, item.source_url)
            return "failed"
        delay = retry_delay(attempts - 1)
        db.schedule_item_retry(item.id, attempts, now + delay, f"vaqtinchalik xato: {e}")
        log.warning("AI vaqtinchalik xato (%s), %.0f s dan keyin qayta: %s", e, delay, item.source_url)
        return "new"
    except LLMPermanentError as e:
        db.set_item_status(item.id, "failed", f"AI xatosi: {e}")
        log.error("AI xatosi, post tashlandi: %s (%s)", item.source_url, e)
        return "failed"

    if ex.is_suspicious:
        db.set_item_status(item.id, "suspicious", ex.suspicious_reason or "shubhali")
        log.warning("Shubhali post joylanmadi: %s (%s)", item.source_url, ex.suspicious_reason)
        return "suspicious"
    if not ex.is_vacancy or not ex.vacancies:
        db.set_item_status(item.id, "not_vacancy")
        return "not_vacancy"

    vacs = ex.vacancies[:MAX_VACANCIES_PER_POST]
    single = len(vacs) == 1
    urls = post_urls(item)
    existing = candidates(db, since)
    refs = candidates(db, since, (REFERENCE_STATUS,))
    closed = candidates(db, now - s.closed_block_days * 86400, ("closed",))
    counts: dict[str, int] = {}
    rows: list[dict] = []
    hh_matches: list[tuple[DedupCandidate, DedupCandidate]] = []
    known = [r["username"] for r in db.list_sources()] + [s.channel_username]
    for raw in vacs:
        v = clean_vacancy(raw, post_text=item.text, links=item.links, source_channel=item.source,
                          single_vacancy=single, known_channels=known)
        tn, cn, ch = norm_title(v.title), norm_company(v.company), contact_hashes(v)
        html = render_vacancy(v, source_url=item.source_url, show_source=s.show_source,
                              map_provider=s.map_provider, post_urls=urls)
        if s.require_contact and not has_contact(v):
            status, reason = "incomplete", "aloqa ma'lumoti yo'q"
        else:
            cand = DedupCandidate(item_id=item.id, title_norm=tn, company_norm=cn, contact_hashes=ch,
                                  text=item.text, url=item.source_url, source=item.source, city=v.city,
                                  multi=not single)
            dup = find_duplicate(cand, existing)
            if dup and dup.origin == HH:
                status, reason = "duplicate", f"hh.uz nusxasi: {dup.url}"
                hh_matches.append((cand, dup))
            elif dup:
                status, reason = "duplicate", "o'xshash vakansiya oxirgi kunlarda bor"
            elif closed and find_duplicate(cand, closed):
                status, reason = "duplicate", f"yopilgan vakansiya qayta chiqdi ({s.closed_block_days} kunlik blok)"
            else:
                status, reason = ("pending_moderation" if s.moderation else "approved"), None
                ref = find_duplicate(cand, refs) if refs else None
                if ref:   # hh.uz'da maoshsiz turibdi: TG posti chiqadi, HR moderatsiyada ko'radi
                    reason = f"hh.uz'da ham bor: {ref.url}"
                    hh_matches.append((cand, ref))
                existing.append(cand)
        rows.append(dict(item_id=item.id, data=v.model_dump(mode="json"), html=html, category=v.category.value,
                         title_norm=tn, company_norm=cn, contact_hashes=ch, status=status, reason=reason, now=now))
        counts[status] = counts.get(status, 0) + 1
        log.info("Vakansiya '%s' -> %s (%s)", v.title, status, item.source_url)

    with db.transaction():
        for row in rows:
            db.add_vacancy(**row)
        for tg, hh in hh_matches:
            _record_hh(db, tg, hh, now)
        db.set_item_status(item.id, "accepted", ", ".join(f"{k}:{n}" for k, n in counts.items()), now=now)
    return "accepted"


def record_item_error(db: Database, item: Item, e: BaseException, now: float | None = None) -> str:
    """process_item kutilmagan xato bersa: attempts+1 va kechiktirib qayta; MAX_ATTEMPTS dan keyin failed.
    Shunda bitta "zaharli" post navbatni to'xtatmaydi va har 0.5 s da AI chaqiruvini yemaydi."""
    now = now or time.time()
    attempts = item.attempts + 1
    if attempts >= MAX_ATTEMPTS:
        db.set_item_status(item.id, "failed", f"kutilmagan xato, {attempts} marta: {e!r}"[:500], now=now)
        log.error("Post %s marta xato berdi, tashlandi: %s (%r)", attempts, item.source_url, e)
        return "failed"
    delay = retry_delay(attempts - 1)
    db.schedule_item_retry(item.id, attempts, now + delay, f"kutilmagan xato: {e!r}"[:500], now=now)
    log.exception("Postni ishlashda kutilmagan xato, %.0f s dan keyin qayta: %s", delay, item.source_url)
    return "new"


async def process_batch(db: Database, llm: LLMClient, s: Settings, limit: int = 5, now: float | None = None) -> int:
    """Navbatdagi postlarni ishlaydi; har biri alohida himoyalangan. Olingan postlar soni."""
    items = db.next_items(limit=limit, now=now)
    for it in items:
        try:
            await process_item(db, it, llm, s, now=now)
        except Exception as e:
            record_item_error(db, it, e, now=now)
    return len(items)


def _record_hh(db: Database, tg: DedupCandidate, hh: DedupCandidate, now: float):
    db.add_hh_match(tg_item_id=tg.item_id, hh_item_id=hh.item_id, tg_source=tg.source, tg_url=tg.url,
                    hh_url=hh.url, first="hh", now=now)
