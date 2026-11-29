"""Manba kanallarni bot orqali boshqarish (faqat adminlar): /manbalar.

Ro'yxat statistikasi bilan ko'rinadi, har kanal uchun ⏸/▶️ va 🗑 tugmalari, pastida "➕ Kanal qo'shish".
Qo'shishdan oldin kanal tekshiriladi: t.me/s/<kanal> ochilishi va postlar ko'rinishi kerak.
Yangi kanal qo'shilgan paytdan boshlab o'qiladi (eski postlar olinmaydi).
"""
from __future__ import annotations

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

ADD_PROMPT = ("Qo'shmoqchi bo'lgan kanalning username'ini yoki havolasini yuboring.\n"
              "Masalan: <i>@ish_kanali</i> yoki <i>https://t.me/ish_kanali</i>. Bir nechtasini bitta xabarda ham "
              "yuborish mumkin.\n\nKanal ochiq bo'lishi kerak (postlari t.me orqali ko'rinadigan).")


def parse_names(text: str) -> list[str]:
    out = []
    for tok in re.split(r"[\s,;]+", text or ""):
        tok = tok.strip()
        if not tok:
            continue
        if not (tok.startswith("@") or "t.me/" in tok.lower() or "telegram.me/" in tok.lower()):
            tok = "@" + tok
        name = _tg_username(tok)
        if name and name not in out:
            out.append(name)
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


def list_text(db: Database, s: Settings, now: float | None = None) -> str:
    now = now or time.time()
    rows = db.list_sources()
    reads = db.source_read_times()
    st = db.source_stats(now - 7 * 86400)
    active = sum(1 for r in rows if r["active"])
    lines = [f"📡 <b>Manba kanallar</b>: {active} ta faol" + (f", {len(rows) - active} ta to'xtatilgan" if len(rows) > active else ""),
             "<i>Oxirgi 7 kun: o'qilgan post / joylangan vakansiya</i>", ""]
    for i, r in enumerate(rows, 1):
        n = r["username"]
        x = st.get(n, {})
        mark = "" if r["active"] else "⏸ "
        when = _ago(reads.get(n), now) if r["active"] else "to'xtatilgan"
        lines.append(f"{i}. {mark}<a href=\"https://t.me/{n}\">@{html.escape(n)}</a> · {x.get('posts', 0)} / "
                     f"{x.get('published', 0)} · {when}")
    if not rows:
        lines.append("Ro'yxat bo'sh.")
    lines += ["", "Kanalni to'xtatish yoki o'chirish uchun pastdagi tugmalardan foydalaning."]
    return "\n".join(lines)


def list_keyboard(db: Database) -> InlineKeyboardMarkup:
    rows = []
    for r in db.list_sources():
        n = r["username"]
        rows.append([InlineKeyboardButton(("⏸ " if r["active"] else "▶️ ") + "@" + n,
                                          callback_data=f"src:{'p' if r['active'] else 'r'}:{n}"[:64]),
                     InlineKeyboardButton("🗑", callback_data=f"src:d:{n}"[:64])])
    rows.append([InlineKeyboardButton("➕ Kanal qo'shish", callback_data="src:add"),
                 InlineKeyboardButton("🔄 Yangilash", callback_data="src:ls")])
    return InlineKeyboardMarkup(rows)


def confirm_keyboard(name: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[InlineKeyboardButton("🗑 Ha, o'chirilsin", callback_data=f"src:dd:{name}"[:64]),
                                  InlineKeyboardButton("Bekor qilish", callback_data="src:ls")]])


async def add_many(db: Database, s: Settings, client: httpx.AsyncClient, text: str, by: str) -> str:
    names = parse_names(text)
    if not names:
        return "Kanal nomini tanib bo'lmadi. Masalan: @ish_kanali"
    own = {s.channel_username.lower()}
    out = []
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
        ok, note, canon = await check_channel(client, n)
        if not ok:
            out.append(f"❌ @{n}: {note}")
            continue
        db.add_source(canon, by)
        out.append(f"✅ @{canon} qo'shildi: {note}. Endi yangi postlari o'qiladi.")
    return "\n".join(out)
