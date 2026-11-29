"""Kanalning o'z reklamasi: har kuni PROMO_TIME (10:00) da poster + "➕ Vakansiya joylash" tugmasi.

Yangisi chiqqach kechagi reklama o'chiriladi (lentada bir xil postlar to'planib qolmasin).
Bir kunda bir marta (reports jadvalida kind='promo' bilan band qilinadi), bot o'chib qolsa 6 soat ichida kechikib chiqadi.
Matn kunma-kun almashadi.
"""
from __future__ import annotations

import logging
import os
import time
from datetime import datetime, timedelta

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.constants import ParseMode
from telegram.error import BadRequest, TelegramError

from app.config import Settings
from app.db import Database
from app.reports import GRACE, TZ, _at

log = logging.getLogger(__name__)

POSTER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets", "brand", "promo_poster.png")

CAPTIONS = [
    "<b>Kompaniyangizga xodim kerakmi?</b>\n\n"
    "Vakansiyangizni Vacancy Hub UZ kanaliga bepul joylang. Bot bir nechta savol beradi, e'lonni kanal "
    "uslubida tayyorlaydi, siz ko'rib tasdiqlaysiz.\n\n"
    "👇 Boshlash uchun tugmani bosing",

    "<b>E'lon berish bir necha daqiqa oladi</b>\n\n"
    "Lavozim, maosh, manzil va aloqani yozasiz, qolganini bot o'zi tartibga soladi. Tekshiruvdan keyin e'lon "
    "kanalda va guruhdagi soha bo'limida chiqadi.\n\n"
    "Joylash bepul 👇",

    "<b>Ish beruvchilar uchun</b>\n\n"
    "Bu kanalni har kuni ish qidirayotgan odamlar o'qiydi. Vakansiyangizni shu yerga o'zingiz joylang: "
    "maosh, sharoit va aloqa bir xil, tushunarli ko'rinishda chiqadi.\n\n"
    "👇 Tugmani bosing va savollarga javob bering",
]


def caption_for(day_index: int) -> str:
    return CAPTIONS[day_index % len(CAPTIONS)]


def keyboard(bot_username: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[InlineKeyboardButton("➕ Vakansiya joylash",
                                                       url=f"https://t.me/{bot_username}?start=post")]])


async def run_due(bot, db: Database, s: Settings, now: float | None = None) -> bool:
    if not s.promo_enabled:
        return False
    now = now or time.time()
    today = datetime.fromtimestamp(now, TZ).date()
    fire = _at(today, s.promo_time).timestamp()
    if not (fire <= now < fire + GRACE):
        return False
    key = today.isoformat()
    if db.report_sent("promo", key):
        return False
    if not os.path.exists(POSTER):
        log.error("Reklama posteri topilmadi: %s", POSTER)
        return False
    caption, kb = caption_for(today.toordinal()), keyboard(bot.username)
    file_id = db.get_meta("promo_file_id")
    m = None
    if file_id:
        try:
            m = await bot.send_photo(s.channel_id, photo=file_id, caption=caption, parse_mode=ParseMode.HTML,
                                     reply_markup=kb)
        except BadRequest as e:          # eski file_id ishlamay qolsa, faylni qayta yuklaymiz
            log.warning("Saqlangan poster file_id ishlamadi (%s), fayl qayta yuklanadi", e)
    if m is None:
        with open(POSTER, "rb") as f:
            m = await bot.send_photo(s.channel_id, photo=f, caption=caption, parse_mode=ParseMode.HTML,
                                     reply_markup=kb)
    db.claim_report("promo", key, fire, fire, now=now)   # muvaffaqiyatli chiqqandan keyin: tarmoq xatosida qayta urinadi
    if m.photo:
        db.set_meta("promo_file_id", m.photo[-1].file_id)
    prev = db.get_meta("promo_last_msg_id")
    db.set_meta("promo_last_msg_id", str(m.message_id))
    if prev and prev != str(m.message_id):
        try:
            await bot.delete_message(s.channel_id, int(prev))
        except TelegramError as e:
            log.warning("Kechagi reklama (%s) o'chirilmadi: %s", prev, e)
    log.info("Reklama posti chiqdi: %s (kechagisi %s)", m.message_id, prev or "yo'q")
    return True
