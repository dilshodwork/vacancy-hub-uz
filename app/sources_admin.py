"""Manba kanallarni bot orqali boshqarish (faqat adminlar): /manbalar.

Ro'yxat sahifalarga bo'lingan (har sahifada PAGE_SIZE ta, Telegram'ning 100 tugma chegarasiga sig'adi).
Kanal tugmasi kichik kartochka ochadi: to'xtatish/yoqish va o'chirish. Pastda "➕ Kanal qo'shish".
Qo'shishdan oldin kanal tekshiriladi: t.me/s/<kanal> ochilishi va postlar ko'rinishi kerak.
Yangi kanal qo'shilgan paytdan boshlab o'qiladi (eski postlar olinmaydi).
"""
from __future__ import annotations

import asyncio
import html
import re
import time
from datetime import datetime

import httpx
from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from app.config import Settings
from app.db import Database
from app.reports import TZ
from app.sources.telegram_web import TelegramWebError, fetch_page, parse_page
from app.validate import _tg_username

PAGE_SIZE = 12
MAX_ADD = 10
PENDING_TTL = 300          # "Kanal qo'shish" bosilgandan keyin 5 daqiqa kutiladi

ADD_PROMPT = ("Kanal username'ini yoki havolasini yuboring: <i>@ish_kanali</i> yoki <i>t.me/ish_kanali</i>.\n"
              f"Bir nechtasini bo'sh joy bilan ajratib yozish mumkin ({MAX_ADD} tagacha). Kanal ochiq bo'lishi kerak.\n\n"
              "Keyingi xabaringiz kanal nomi sifatida o'qiladi. 5 daqiqadan keyin o'zi bekor bo'ladi.")


def add_cancel_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[InlineKeyboardButton("Bekor qilish", callback_data="src:x")]])


class PendingAdd:
    """\"Kanal qo'shish\" bosgan adminlar: vaqt bilan (TTL), har qanday buyruq yoki tugma bosilsa o'chadi."""

    def __init__(self, ttl: float = PENDING_TTL):
        self.ttl, self._at = ttl, {}

    def set(self, uid: int, now: float | None = None):
        self._at[uid] = now or time.time()

    def active(self, uid: int, now: float | None = None) -> bool:
        t = self._at.get(uid)
        if t is None:
            return False
        if (now or time.time()) - t > self.ttl:
            self._at.pop(uid, None)
            return False
        return True

    def clear(self, uid: int):
        self._at.pop(uid, None)


def parse_names(text: str, limit: int = MAX_ADD) -> list[str]:
    toks = [t.strip() for t in re.split(r"[\s,;]+", text or "") if t.strip()]
    strict = len(toks) > 2          # uzun matnda (masalan forward qilingan post) faqat @nom va t.me havolalar olinadi
    out = []
    for tok in toks:
        has_mark = tok.startswith("@") or "t.me/" in tok.lower() or "telegram.me/" in tok.lower()
        if not has_mark:
            if strict:
                continue
            tok = "@" + tok
        name = _tg_username(tok)
        if name and name not in out:
            out.append(name)
        if len(out) >= limit:
            break
    return out


def _ago(ts: float | None, now: float) -> str:
    if not ts:
        return "hali o'qilmagan"
    d = now - ts
    if d < 120:
        return "hozirgina"
    if d < 3600:
        return f"{int(d // 60)} daq oldin"
    if d < 86400:
        return f"{int(d // 3600)} soat oldin"
    return f"{int(d // 86400)} kun oldin"


async def check_channel(client: httpx.AsyncClient, name: str) -> tuple[bool, str, str]:
    """(yaroqli, izoh, kanalning asl username'i). Ochiq, postlari ko'rinadigan kanal bo'lishi kerak."""
    try:
        page = await fetch_page(client, name)
    except TelegramWebError as e:
        return False, "ochiq kanal emas yoki veb-ko'rinishi o'chiq" + (f" ({e})" if "HTTP" in str(e) else ""), name
    m = re.search(r'data-post="([A-Za-z0-9_]+)/\d+"', page)
    canon = m.group(1) if m and m.group(1).lower() == name.lower() else name
    posts = [p for p in parse_page(page, canon) if p.text]
    if not posts:
        return False, "kanalda matnli post ko'rinmadi", canon
    dates = re.findall(r'<time[^>]+datetime="([^"]+)"', page)
    last = ""
    if dates:
        try:
            dt = datetime.fromisoformat(dates[-1].replace("Z", "+00:00")).astimezone(TZ)
            last = f", oxirgi post {dt:%d.%m %H:%M}"
        except ValueError:
            pass
    return True, f"ochiq kanal, sahifada {len(posts)} ta matnli post{last}", canon


def _rows(db: Database) -> list:
    return db.list_sources()


def page_count(n: int) -> int:
    return max(1, -(-n // PAGE_SIZE))


def page_of(db: Database, name: str) -> int:
    for i, r in enumerate(_rows(db)):
        if r["username"].lower() == name.lower():
            return i // PAGE_SIZE
    return 0


def list_text(db: Database, s: Settings, now: float | None = None, page: int = 0) -> str:
    now = now or time.time()
    rows = _rows(db)
    reads = db.source_read_times()
    st = db.source_stats(now - 7 * 86400)
    active = sum(1 for r in rows if r["active"])
    pages = page_count(len(rows))
    page = min(max(page, 0), pages - 1)
    head = f"<b>Manba kanallar</b>: {active} ta faol" + (f", {len(rows) - active} ta to'xtatilgan" if len(rows) > active else "")
    lines = [head, "<i>Oxirgi 7 kun: o'qilgan post / joylangan vakansiya</i>"]
    if pages > 1:
        lines.append(f"<i>{page + 1}-bet, jami {pages} bet</i>")
    lines.append("")
    start = page * PAGE_SIZE
    for i, r in enumerate(rows[start:start + PAGE_SIZE], start + 1):
        n = r["username"]
        x = st.get(n, {})
        mark = "" if r["active"] else "⏸ "
        when = _ago(reads.get(n), now) if r["active"] else "to'xtatilgan"
        lines.append(f"{i}. {mark}<a href=\"https://t.me/{n}\">@{html.escape(n)}</a> · {x.get('posts', 0)} / "
                     f"{x.get('published', 0)} · {when}")
    if not rows:
        lines.append("Ro'yxat bo'sh.")
    else:
        lines += ["", "Kanalni to'xtatish yoki o'chirish uchun uni tanlang."]
    return "\n".join(lines)


def list_keyboard(db: Database, page: int = 0) -> InlineKeyboardMarkup:
    rows = _rows(db)
    pages = page_count(len(rows))
    page = min(max(page, 0), pages - 1)
    kb = []
    start = page * PAGE_SIZE
    for i, r in enumerate(rows[start:start + PAGE_SIZE], start + 1):
        n = r["username"]
        label = f"{i}. " + ("" if r["active"] else "⏸ ") + "@" + n
        kb.append([InlineKeyboardButton(label[:32], callback_data=f"src:c:{n}"[:64])])
    if pages > 1:
        nav = []
        if page > 0:
            nav.append(InlineKeyboardButton("← Oldingi", callback_data=f"src:pg:{page - 1}"))
        nav.append(InlineKeyboardButton(f"{page + 1}/{pages}", callback_data=f"src:pg:{page}"))
        if page < pages - 1:
            nav.append(InlineKeyboardButton("Keyingi →", callback_data=f"src:pg:{page + 1}"))
        kb.append(nav)
    kb.append([InlineKeyboardButton("➕ Kanal qo'shish", callback_data="src:add"),
               InlineKeyboardButton("Yangilash", callback_data=f"src:pg:{page}")])
    return InlineKeyboardMarkup(kb)


def card_text(db: Database, name: str, now: float | None = None) -> str:
    now = now or time.time()
    r = db.find_source(name)
    if not r:
        return "Bu kanal ro'yxatda yo'q."
    n = r["username"]
    x = db.source_stats(now - 7 * 86400).get(n, {})
    when = _ago(db.source_read_times().get(n), now) if r["active"] else "to'xtatilgan"
    return (f"<a href=\"https://t.me/{n}\">@{html.escape(n)}</a>\n"
            f"Holati: {'faol' if r['active'] else 'to' + chr(39) + 'xtatilgan'}\n"
            f"Oxirgi 7 kunda: {x.get('posts', 0)} post o'qildi, {x.get('published', 0)} vakansiya joylandi\n"
            f"Oxirgi o'qish: {when}")


def card_keyboard(db: Database, name: str) -> InlineKeyboardMarkup:
    r = db.find_source(name)
    n = r["username"] if r else name
    active = bool(r and r["active"])
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("To'xtatish" if active else "Yoqish", callback_data=f"src:{'p' if active else 'r'}:{n}"[:64]),
         InlineKeyboardButton("🗑 O'chirish", callback_data=f"src:d:{n}"[:64])],
        [InlineKeyboardButton("← Ro'yxat", callback_data=f"src:pg:{page_of(db, n)}")]])


def confirm_keyboard(name: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[InlineKeyboardButton("Ha, o'chirilsin", callback_data=f"src:dd:{name}"[:64]),
                                  InlineKeyboardButton("Bekor qilish", callback_data=f"src:c:{name}"[:64])]])


async def add_many(db: Database, s: Settings, client: httpx.AsyncClient, text: str, by: str,
                   delay: float = 2.0) -> str:
    names = parse_names(text)
    if not names:
        return "Kanal nomini tanib bo'lmadi. Masalan: @ish_kanali"
    own = {s.channel_username.lower()}
    out = []
    checked = False
    for n in names:
        if n.lower() in own:
            out.append(f"❌ @{n}: bu bizning kanalimiz")
            continue
        ex = db.find_source(n)
        if ex:
            if not ex["active"]:
                db.set_source_active(ex["username"], True)
                out.append(f"▶️ @{ex['username']}: ro'yxatda bor edi, qayta yoqildi")
            else:
                out.append(f"ℹ️ @{ex['username']}: allaqachon kuzatilyapti")
            continue
        if checked and delay:
            await asyncio.sleep(delay)         # t.me ga ketma-ket so'rov yubormaslik (429 xavfi)
        checked = True
        ok, note, canon = await check_channel(client, n)
        if not ok:
            out.append(f"❌ @{n}: {note}")
            continue
        db.add_source(canon, by)
        out.append(f"✅ @{canon} qo'shildi: {note}. Endi yangi postlari o'qiladi.")
    return "\n".join(out)


async def handle_add(msg, db: Database, s: Settings, by: str, text: str, delay: float = 2.0):
    """Admin yuborgan kanal nomlarini tekshirib qo'shadi va natijani yozadi (alohida vazifada ishlaydi)."""
    from telegram import LinkPreviewOptions
    from telegram.constants import ParseMode
    from app.busy import busy
    try:
        bot = msg.get_bot()
    except Exception:   # testlardagi soxta xabar
        bot = None
    chat_id = getattr(getattr(msg, "chat", None), "id", None)
    async with busy(bot, chat_id, "⏳ Kanallar tekshirilmoqda…"):
        async with httpx.AsyncClient(follow_redirects=False) as client:
            res = await add_many(db, s, client, text, by, delay=delay)
    await msg.reply_text(res, link_preview_options=LinkPreviewOptions(is_disabled=True))
    await msg.reply_text(list_text(db, s), parse_mode=ParseMode.HTML, reply_markup=list_keyboard(db),
                         link_preview_options=LinkPreviewOptions(is_disabled=True))
