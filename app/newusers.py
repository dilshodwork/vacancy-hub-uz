"""Botga yangi foydalanuvchi kelganda adminga bir marta xabar.

Har bir admin o'zi uchun yoqadi yoki o'chiradi: /yangilar buyrug'i yoki xabar ostidagi tugma.
Kimga yoqilgani meta newuser_notify_ids da saqlanadi. Birinchi ishga tushishda .env dagi ADMIN_IDS uchun yoqilgan,
keyin qo'shilgan adminlar (masalan egasi) o'zi /yangilar orqali yoqadi.
"Yangi" = users jadvalida hali yo'q odam, shuning uchun har kishi haqida faqat bir marta yoziladi.
"""
from __future__ import annotations

import html
import json
import logging

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.error import TelegramError

from app import owner
from app.config import Settings
from app.db import Database

log = logging.getLogger(__name__)

META = "newuser_notify_ids"


def subscribers(db: Database, s: Settings) -> list[int]:
    raw = db.get_meta(META)
    if raw is None:
        extra = set(owner.extra_admins(db))
        ids = [a for a in s.admin_ids if a not in extra]
        db.set_meta(META, json.dumps(ids))
        return ids
    try:
        return [int(x) for x in json.loads(raw)]
    except (ValueError, TypeError):
        return []


def is_on(db: Database, s: Settings, uid: int) -> bool:
    return uid in subscribers(db, s)


def set_on(db: Database, s: Settings, uid: int, on: bool):
    ids = [x for x in subscribers(db, s) if x != uid]
    if on:
        ids.append(uid)
    db.set_meta(META, json.dumps(ids))


def toggle_keyboard(on: bool) -> InlineKeyboardMarkup:
    if on:
        return InlineKeyboardMarkup([[InlineKeyboardButton("🔕 O'chirish", callback_data="nu:off")]])
    return InlineKeyboardMarkup([[InlineKeyboardButton("🔔 Yoqish", callback_data="nu:on")]])


def status_text(on: bool) -> str:
    if on:
        return ("🔔 Yangi foydalanuvchi haqida xabar: <b>yoqilgan</b>\n\n"
                "Botga kimdir birinchi marta kirsa, sizga bir marta yozaman.")
    return ("🔕 Yangi foydalanuvchi haqida xabar: <b>o'chirilgan</b>\n\n"
            "Yoqsangiz, botga kimdir birinchi marta kirganda sizga bir marta yozaman.")


def notice_text(user, total: int) -> str:
    name = html.escape(user.first_name or user.username or "Ismsiz", quote=False)
    who = f'<a href="tg://user?id={user.id}">{name}</a>'
    if user.username:
        who += f" (@{html.escape(user.username, quote=False)})"
    return (f"👤 <b>Botga yangi foydalanuvchi qo'shildi</b>\n\n{who}\nID: <code>{user.id}</code>\n"
            f"Botdagi jami foydalanuvchilar: {total}")


async def track(bot, db: Database, s: Settings, admins: set[int], update: Update) -> bool:
    """Har bir shaxsiy chat update'ida chaqiriladi. True = yangi foydalanuvchi, xabar yuborildi (yoki urinildi)."""
    u, chat = update.effective_user, update.effective_chat
    if not u or u.is_bot or not chat or chat.type != "private" or u.id in admins:
        return False
    if not db.touch_user(u.id, u.first_name, u.username):
        return False
    to = [a for a in subscribers(db, s) if a in admins]
    if not to:
        return True
    text = notice_text(u, db.count_users(tuple(admins)))
    for a in to:
        try:
            await bot.send_message(a, text, parse_mode=ParseMode.HTML, reply_markup=toggle_keyboard(True))
        except TelegramError as e:
            log.warning("Yangi foydalanuvchi xabari %s ga yuborilmadi: %s", a, e)
    log.info("Yangi foydalanuvchi: %s (%s ta adminga xabar)", u.id, len(to))
    return True
