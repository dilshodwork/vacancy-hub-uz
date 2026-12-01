"""Telegram'ga yozish: joylash (TZ §6.8) va moderatsiya (TZ §6.7)."""
import asyncio
import datetime as dtm
import html as htmlmod
import logging
import re
import time

import httpx
from telegram import Bot, InlineKeyboardButton, InlineKeyboardMarkup, LinkPreviewOptions
from telegram.constants import ParseMode
from telegram.error import BadRequest, Forbidden, NetworkError, RetryAfter, TelegramError, TimedOut

from app.categories import TOPIC_ICONS, topic_key, topic_name
from app.config import Settings
from app.db import Database, VacancyRow
from app.render import post_buttons
from app.sources.hh_api import SOURCE as HH_SOURCE
from app.sources.telegram_web import HEADERS as TG_WEB_HEADERS

log = logging.getLogger(__name__)

NO_PREVIEW = LinkPreviewOptions(is_disabled=True)
MAX_PUBLISH_ATTEMPTS = 5
TG_LIMIT = 4096
# Kanalga yuborishda javob kelmadi (TimedOut): xabar yetgan bo'lishi ham mumkin. Keyingi urinish avval
# t.me/s/<kanal> dan shu postni qidiradi va topsa uni qabul qiladi, aks holda qayta yuboradi.
UNCERTAIN_PREFIX = "kanalga yuborish noaniq: "
UNCERTAIN_MIN_DELAY = 90   # t.me/s yangilanishi uchun vaqt


def retry_after_seconds(e: RetryAfter) -> float:
    ra = getattr(e, "_retry_after", None)
    if isinstance(ra, dtm.timedelta):
        return ra.total_seconds()
    try:
        v = e.retry_after
        return v.total_seconds() if isinstance(v, dtm.timedelta) else float(v)
    except Exception:
        return 30.0


async def send_html(bot: Bot, chat_id, text: str, *, thread_id: int | None = None, reply_markup=None,
                    max_wait_retries: int = 3) -> int:
    """HTML xabar yuboradi, RetryAfter bo'lsa ko'rsatilgan vaqtni kutadi. message_id qaytaradi."""
    for attempt in range(max_wait_retries + 1):
        try:
            m = await bot.send_message(chat_id=chat_id, text=text, parse_mode=ParseMode.HTML,
                                       link_preview_options=NO_PREVIEW, message_thread_id=thread_id,
                                       reply_markup=reply_markup)
            return m.message_id
        except RetryAfter as e:
            wait = retry_after_seconds(e) + 1
            if attempt >= max_wait_retries:
                raise
            log.warning("Telegram tezlik cheklovi: %.0f s kutilyapti", wait)
            await asyncio.sleep(wait)
    raise RuntimeError("yetib bo'lmaydi")


def _thread_missing(e: TelegramError) -> bool:
    m = str(e).lower()
    return "thread not found" in m or "topic_deleted" in m or "topic_closed" in m or "message thread" in m


_ICON_IDS: dict[str, str] = {}


def _norm_emoji(e: str) -> str:
    return (e or "").replace("\ufe0f", "")


async def topic_icon_id(bot: Bot, key: str) -> str | None:
    """Topik ikonkasining custom_emoji_id'si (Telegram ro'yxatidan). Topilmasa None (ikonkasiz ochiladi)."""
    want = _norm_emoji(TOPIC_ICONS.get(key, ""))
    if not want:
        return None
    if not _ICON_IDS:
        try:
            for st in await bot.get_forum_topic_icon_stickers():
                if st.custom_emoji_id:
                    _ICON_IDS[_norm_emoji(st.emoji)] = st.custom_emoji_id
        except Exception as e:   # ikonka bo'lmasa ham topik ochilaversin
            log.warning("Topik ikonkalari ro'yxatini olib bo'lmadi: %s", e)
            return None
    return _ICON_IDS.get(want)


async def ensure_topic(bot: Bot, db: Database, s: Settings, category: str) -> int:
    """Toifaga mos topik bor bo'lsa o'sha, yo'q bo'lsa yangisini ochadi (yaqin toifalar bitta topikda).
    Nomda emoji yo'q, belgisi topik ikonkasi sifatida qo'yiladi."""
    key = topic_key(category)
    tid = db.get_topic(key)
    if tid:
        return tid
    icon = await topic_icon_id(bot, key)
    kw = {"icon_custom_emoji_id": icon} if icon else {}
    topic = await bot.create_forum_topic(chat_id=s.group_id, name=topic_name(category), **kw)
    db.set_topic(key, topic.message_thread_id)
    log.info("Guruhda yangi topik yaratildi: %s (thread %s, ikonka %s)", topic_name(category),
             topic.message_thread_id, TOPIC_ICONS.get(key) if icon else "yo'q")
    return topic.message_thread_id


def post_keyboard(bot: Bot, v: VacancyRow) -> InlineKeyboardMarkup | None:
    """Post ostidagi tugmalar: ariza (havola yoki Telegram) va botda obuna."""
    data = v.data or {}
    hh_url = None
    if v.item_source == HH_SOURCE:
        links = [x for x in (data.get("apply_links") or []) if x]
        hh_url = links[0] if links else None
    try:
        bot_username = getattr(bot, "username", None)
    except Exception:   # Bot.initialize() chaqirilmagan bo'lsa PTB xato beradi
        bot_username = None
    rows = post_buttons(data, bot_username=bot_username if isinstance(bot_username, str) else None, hh_url=hh_url)
    if not rows:
        return None
    return InlineKeyboardMarkup([[InlineKeyboardButton(t, url=u) for t, u in row] for row in rows])


def _still_approved(db: Database, v: VacancyRow, where: str) -> bool:
    """Yuborishdan oldin holatni qayta o'qiydi: egasi bekor qilgan, bloklangan yoki hh arxivga tushgan bo'lsa
    joylash to'xtaydi (publish_due qatorni bir marta oladi, yuborishlar orasida esa soniyalar o'tadi)."""
    st = db.vacancy_status(v.id)
    if st == "approved":
        return True
    log.info("Vakansiya #%s %sga yuborilmadi: holati endi %s", v.id, where, st)
    return False


async def _retract_late(bot: Bot, s: Settings, v: VacancyRow):
    """Kanalga chiqib bo'lgandan keyin holat o'zgardi: chiqqan nusxalarni darhol olib tashlaymiz."""
    if v.channel_msg_id or v.group_msg_id:
        res = await retract_detail(bot, s, v)
        log.warning("Vakansiya #%s joylash paytida bekor qilindi, postlar olib tashlandi: %s", v.id, res)


def _plain(html_text: str) -> str:
    """Taqqoslash uchun: teglarsiz, entity'larsiz, bo'shliqlarsiz, kichik harf."""
    t = re.sub(r"<[^>]+>", "", re.sub(r"<br\s*/?>", "\n", html_text or ""))
    return re.sub(r"\s+", "", htmlmod.unescape(t)).lower()


async def fetch_channel_page(username: str) -> str:
    """t.me/s/<kanal> ning oxirgi sahifasi (testlarda almashtiriladi)."""
    async with httpx.AsyncClient(timeout=15, headers=TG_WEB_HEADERS, follow_redirects=True) as c:
        r = await c.get(f"https://t.me/s/{username}")
        r.raise_for_status()
        return r.text


async def find_lost_channel_post(db: Database, s: Settings, v: VacancyRow) -> int | None:
    """Javobi yo'qolgan yuborish: kanalning oxirgi postlari orasidan shu vakansiya matnini qidiradi.
    Topilsa message_id, topilmasa None. Sahifani olib bo'lmasa NetworkError (ko'r-ko'rona qayta yubormaymiz)."""
    if not s.channel_username:
        return None
    try:
        page = await fetch_channel_page(s.channel_username)
    except Exception as e:
        raise NetworkError(f"t.me/s/{s.channel_username} tekshirib bo'lmadi: {e}") from e
    want = _plain(v.html)[:300]
    if not want:
        return None
    marker = f'data-post="{s.channel_username}/'
    for chunk in page.split(marker)[1:]:
        mid_s = chunk.split('"', 1)[0]
        if not mid_s.isdigit():
            continue
        m = re.search(r'tgme_widget_message_text[^>]*>(.*?)</div>', chunk, re.S)
        if m and want in _plain(m.group(1)) and not db.channel_msg_taken(int(mid_s), exclude_id=v.id):
            return int(mid_s)
    return None


async def publish_one(bot: Bot, db: Database, s: Settings, v: VacancyRow) -> bool:
    """Kanal, keyin guruh topigi. Har yuborishdan keyin ID darhol saqlanadi.
    Har yuborishdan oldin holat qayta tekshiriladi; joylash paytida bekor qilinsa chiqqan post o'chiriladi
    va False qaytadi."""
    kb = post_keyboard(bot, v)
    if v.channel_msg_id is None:
        if not _still_approved(db, v, "kanal"):
            return False
        mid = None
        if (v.reason or "").startswith(UNCERTAIN_PREFIX):
            mid = await find_lost_channel_post(db, s, v)
            if mid:
                log.warning("Vakansiya #%s: oldingi yuborish aslida yetgan ekan (kanal post %s), qayta yuborilmadi",
                            v.id, mid)
        if mid is None:
            mid = await send_html(bot, s.channel_id, v.html, reply_markup=kb)
        db.update_vacancy(v.id, channel_msg_id=mid)
        v.channel_msg_id = mid
        await asyncio.sleep(s.publish_delay_seconds)
    if v.group_msg_id is None:
        if not _still_approved(db, v, "guruh"):
            await _retract_late(bot, s, v)
            return False
        tid = await ensure_topic(bot, db, s, v.category)
        try:
            mid = await send_html(bot, s.group_id, v.html, thread_id=tid, reply_markup=kb)
        except BadRequest as e:
            if not _thread_missing(e):
                raise
            log.warning("Topik topilmadi (%s), qayta yaratiladi", topic_name(v.category))
            db.delete_topic(topic_key(v.category))
            tid = await ensure_topic(bot, db, s, v.category)
            mid = await send_html(bot, s.group_id, v.html, thread_id=tid, reply_markup=kb)
        db.update_vacancy(v.id, group_msg_id=mid)
        v.group_msg_id = mid
        await asyncio.sleep(s.publish_delay_seconds)
    if not db.mark_published(v.id, v.data, v.item_source):   # faqat hali approved bo'lsa
        log.info("Vakansiya #%s joylash oxirida holati o'zgargan: %s", v.id, db.vacancy_status(v.id))
        await _retract_late(bot, s, v)
        return False
    log.info("Joylandi: vakansiya #%s (%s)", v.id, v.data.get("title"))
    if v.submitter_id:
        await notify_owner_published(bot, s, v)
    return True


async def notify_owner_published(bot: Bot, s: Settings, v: VacancyRow):
    title = htmlmod.escape(v.data.get("title") or "Vakansiya", quote=False)
    text = (f"✅ <b>Vakansiyangiz joylandi!</b>\n\n💼 {title}\n"
            f'<a href="https://t.me/{s.channel_username}/{v.channel_msg_id}">Kanalda ko\'rish</a>\n\n'
            "Xodim topilgach, «📋 Mening vakansiyalarim» bo'limidan e'lonni yopib qo'ying.")
    try:
        await send_html(bot, v.submitter_id, text)
    except TelegramError as e:
        log.warning("E'lon egasiga (%s) xabar yuborilmadi: %s", v.submitter_id, e)


GROUP_FAILED_PREFIX = "guruhga joylanmadi: "


async def publish_due(bot: Bot, db: Database, s: Settings, now: float | None = None) -> int:
    n = 0
    for v in db.vacancies_due("approved", limit=5, now=now):
        try:
            if await publish_one(bot, db, s, v):
                n += 1
        except TelegramError as e:
            attempts = v.attempts + 1
            if db.vacancy_status(v.id) != "approved":   # shu orada bekor qilingan: holatini buzmaymiz
                await _retract_late(bot, s, v)
                continue
            # kanalga yuborishning natijasi noma'lum: belgini saqlaymiz, keyingi urinish avval kanalni tekshiradi
            unsure = not v.channel_msg_id and (isinstance(e, TimedOut)
                                                or (v.reason or "").startswith(UNCERTAIN_PREFIX))
            reason = (UNCERTAIN_PREFIX + str(e))[:300] if unsure else str(e)
            delay = max(60 * attempts, UNCERTAIN_MIN_DELAY) if unsure else 60 * attempts
            if attempts >= MAX_PUBLISH_ATTEMPTS and v.channel_msg_id and db.mark_published(
                    v.id, v.data, v.item_source, reason=(GROUP_FAILED_PREFIX + str(e))[:300]):
                # kanalda turibdi: yopish, hisobot va obunalar uchun published; guruh xatosi reason'da
                db.update_vacancy(v.id, attempts=attempts)
                log.error("Vakansiya #%s kanalga chiqdi, lekin guruhga %s marta joylanmadi: %s", v.id, attempts, e)
                if v.submitter_id:
                    await notify_owner_published(bot, s, v)
            elif attempts >= MAX_PUBLISH_ATTEMPTS:
                if db.set_vacancy_status_if(v.id, "approved", "publish_failed", reason=reason):
                    db.update_vacancy(v.id, attempts=attempts)
                log.error("Vakansiya #%s joylanmadi (%s marta): %s", v.id, attempts, e)
            else:
                db.update_vacancy(v.id, attempts=attempts, next_attempt_at=time.time() + delay, reason=reason)
                log.warning("Vakansiya #%s joylashda xato, keyinroq qayta: %s", v.id, e)
    return n


STALE_MODERATION = 12 * 3600
MOD_REMIND_EVERY = 24 * 3600
MOD_REMIND_META = "mod_reminder_at"


async def remind_stale_moderation(bot: Bot, db: Database, s: Settings, now: float | None = None) -> bool:
    """12 soatdan ko'p kutayotgan e'lon bo'lsa, moderatorlarga kuniga bir marta eslatadi."""
    now = now or time.time()
    try:
        last = float(db.get_meta(MOD_REMIND_META) or 0)
    except ValueError:
        last = 0.0
    if now - last < MOD_REMIND_EVERY:
        return False
    stale = [v for v in db.pending_moderation_rows(limit=100) if now - (v.created_at or now) >= STALE_MODERATION]
    if not stale:
        return False
    hours = int((now - stale[0].created_at) // 3600)
    text = (f"⏳ <b>Moderatsiyada {len(stale)} ta e'lon kutib qoldi</b>\n"
            f"Eng eskisi #{stale[0].id}, {hours} soatdan beri.\n\n"
            "Ko'rish va kartani qayta olish: /navbat")
    chats = s.moderation_chat_ids or ([s.admin_chat_id] if s.admin_chat_id else [])
    sent = 0
    for chat in chats:
        try:
            await send_html(bot, chat, text)
            sent += 1
        except TelegramError as e:
            log.warning("Moderatsiya eslatmasi yuborilmadi (%s): %s", chat, e)
    if sent:
        db.set_meta(MOD_REMIND_META, str(now))
    return bool(sent)


# ---------------- moderatsiya ----------------

def moderation_keyboard(vac_id: int, direct: bool = False) -> InlineKeyboardMarkup:
    rows = [[
        InlineKeyboardButton("✅ Joylash", callback_data=f"mod:ok:{vac_id}"),
        InlineKeyboardButton("❌ Rad etish", callback_data=f"mod:no:{vac_id}"),
    ]]
    if direct:   # bot orqali kelgan e'lon: spam/firibgarni bloklash mumkin
        rows.append([InlineKeyboardButton("🚫 Rad etish va bloklash", callback_data=f"mod:ban:{vac_id}")])
    return InlineKeyboardMarkup(rows)


def moderation_header(v: VacancyRow) -> str:
    if v.item_source == "direct":
        who = (v.reason or "").split(": ", 1)[-1]
        link = f'<a href="tg://user?id={v.submitter_id}">{htmlmod.escape(who, quote=False)}</a>' if v.submitter_id else who
        return f"🆕 Moderatsiya #{v.id} · bot orqali kelgan e'lon\nKim: {link}"
    label = "hh.uz" if v.item_source == "hh.uz" else "asl post"
    src = f' · <a href="{htmlmod.escape(v.source_url, quote=True)}">{label}</a>' if v.source_url else ""
    hint = ""
    if v.reason and v.reason.startswith("hh.uz'da ham bor: "):
        url = v.reason.split(": ", 1)[1]
        hint = f'\n⚠️ Bu post hh.uz vakansiyasiga o\'xshaydi: <a href="{htmlmod.escape(url, quote=True)}">hh.uz</a>'
    return f"🆕 Moderatsiya #{v.id}{src}{hint}"


CLOSED_TEXT = "❌ <b>Bu vakansiya yopilgan.</b>"


async def retract_detail(bot: Bot, s: Settings, v: VacancyRow) -> dict[str, str]:
    """Joylangan postni kanal va guruhdan o'chiradi; o'chirib bo'lmasa matnini "yopilgan" deb almashtiradi.
    Natija har joy uchun: deleted | edited | missing (allaqachon yo'q) | failed | none (u yerga joylanmagan)."""
    out: dict[str, str] = {}
    for name, chat, mid in (("channel", s.channel_id, v.channel_msg_id), ("group", s.group_id, v.group_msg_id)):
        if not mid:
            out[name] = "none"
            continue
        try:
            await bot.delete_message(chat_id=chat, message_id=mid)
            out[name] = "deleted"
            continue
        except BadRequest as e:
            if "not found" in str(e).lower():
                out[name] = "missing"
                continue
            log.warning("Xabar %s/%s o'chirilmadi (%s), matni almashtiriladi", chat, mid, e)
        except TelegramError as e:
            log.warning("Xabar %s/%s o'chirilmadi: %s", chat, mid, e)
            out[name] = "failed"
            continue
        try:
            await bot.edit_message_text(chat_id=chat, message_id=mid, text=CLOSED_TEXT, parse_mode=ParseMode.HTML)
            out[name] = "edited"
        except BadRequest as e:
            if "not modified" in str(e).lower():
                out[name] = "edited"
            else:
                log.error("Xabar %s/%s na o'chirildi, na tahrirlandi: %s", chat, mid, e)
                out[name] = "failed"
        except TelegramError as e:
            log.warning("Xabar %s/%s tahrirlanmadi: %s", chat, mid, e)
            out[name] = "failed"
    return out


async def retract_published(bot: Bot, s: Settings, v: VacancyRow) -> bool:
    """Joylangan postni kanal va guruhdan o'chiradi. O'chirib bo'lmasa (masalan, huquq yo'q),
    matnini "vakansiya yopilgan" deb almashtiradi. Ikkalasi ham bo'lmasa False."""
    return "failed" not in (await retract_detail(bot, s, v)).values()


PARTIAL_RETRY_FOR = 24 * 3600   # kartochka ba'zi moderatorlarga yetmasa, qolganlariga shuncha vaqt qayta urinadi


async def _send_card(bot: Bot, chat, header: str, text: str, body: str, kb) -> int:
    """Kartochkani bitta chatga yuboradi. Uzun matnda sarlavha alohida ketadi; ikkinchi qism ketmasa
    sarlavha o'chiriladi (yetim sarlavha qolmasin)."""
    if len(text) <= TG_LIMIT:
        return await send_html(bot, chat, text, reply_markup=kb)
    head = await send_html(bot, chat, header)
    try:
        return await send_html(bot, chat, body, reply_markup=kb)
    except TelegramError:
        try:
            await bot.delete_message(chat_id=chat, message_id=head)
        except Exception as e:
            log.warning("Yetim sarlavha o'chirilmadi (%s/%s): %s", chat, head, e)
        raise


async def send_moderation_due(bot: Bot, db: Database, s: Settings, now: float | None = None) -> int:
    """Moderatsiya kartochkasini hamma moderatorga yuboradi (ADMIN_CHAT_ID va egasi).
    moderation_msg = "chat:mid,chat:mid": tugma bosilganda qolgan nusxalardagi tugmalar ham olib tashlanadi.
    Har muvaffaqiyatli yuborishdan keyin moderation_msg darhol saqlanadi; yetmagan chatlarga keyinroq
    faqat o'shalarga qayta yuboriladi (moderation_retry_at)."""
    n = 0
    chats = s.moderation_chat_ids or ([s.admin_chat_id] if s.admin_chat_id else [])
    for v in db.moderation_due(limit=5, now=now):
        t0 = now or time.time()
        have = moderation_copies(v.moderation_msg)
        parts = [f"{c}:{m}" for c, m in have]
        done = {c for c, _ in have}
        missing = [c for c in chats if str(c) not in done]
        if not missing:
            db.update_vacancy(v.id, moderation_retry_at=None)
            continue
        header = moderation_header(v)
        text = f"{header}\n\n{v.html}"
        kb = moderation_keyboard(v.id, v.item_source == "direct")
        new_sent, blocked, retry = 0, 0, None
        for chat in missing:
            if db.vacancy_status(v.id) != "pending_moderation":   # shu orada kimdir tugmani bosdi
                break
            try:
                mid = await _send_card(bot, chat, header, text, v.html, kb)
            except Forbidden:
                blocked += 1
                log.error("Bot moderatorga yoza olmayapti (chat %s): u botga /start yozishi kerak", chat)
                continue
            except BadRequest as e:
                if "chat not found" in str(e).lower():
                    blocked += 1
                    log.error("Moderatsiya chati topilmadi (%s). U botga /start yozishi kerak.", chat)
                else:
                    log.error("Moderatsiya xabari yuborilmadi #%s (%s): %s", v.id, chat, e)
                    retry = 120
                continue
            except TelegramError as e:
                log.warning("Moderatsiya xabari yuborilmadi #%s (%s): %s", v.id, chat, e)
                retry = 60
                continue
            parts.append(f"{chat}:{mid}")
            db.update_vacancy(v.id, moderation_msg=",".join(parts))   # darhol: keyingi chatda xato bo'lsa ham
            new_sent += 1
        if parts:
            if (blocked or retry) and t0 - (v.created_at or t0) < PARTIAL_RETRY_FOR:
                db.update_vacancy(v.id, moderation_retry_at=t0 + (retry or 600))
            else:
                db.update_vacancy(v.id, moderation_retry_at=None)
            if new_sent:
                n += 1
                await asyncio.sleep(1)
        else:
            db.update_vacancy(v.id, next_attempt_at=t0 + (600 if blocked and not retry else retry or 600))
            if blocked and not retry:
                break
    return n


def moderation_copies(v_msg: str | None) -> list[tuple[str, int]]:
    out = []
    for part in (v_msg or "").split(","):
        chat, _, mid = part.rpartition(":")
        if chat and mid.isdigit():
            out.append((chat, int(mid)))
    return out


def apply_moderation(db: Database, vac_id: int, approve: bool, admin_name: str) -> tuple[bool, str]:
    """Tugma bosilganda holatni o'zgartiradi. (o'zgardimi, izoh)."""
    new = "approved" if approve else "rejected"
    changed = db.set_vacancy_status_if(vac_id, "pending_moderation", new, reason=f"moderator: {admin_name}")
    if changed:
        db.update_vacancy(vac_id, moderated_at=time.time())
        return True, ("✅ Joylashga yuborildi" if approve else "❌ Rad etildi") + f" ({admin_name})"
    v = db.get_vacancy(vac_id)
    return False, f"Bu vakansiya allaqachon ko'rib chiqilgan: {v.status if v else 'topilmadi'}"
