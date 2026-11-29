"""Ish qidiruvchi obunasi (job alert).

Foydalanuvchi botda o'zi haqida savollarga javob beradi (ism, soha, shahar, daraja, format, maosh,
kalit so'zlar). Keyin kanalga yangi vakansiya joylanishi bilan unga mos kelganlari shaxsan yuboriladi:
kanal posti forward qilinadi (pastida "Vacancy Hub UZ'dan" yozuvi ham reklama bo'ladi), forward o'xshamasa
HTML matn yuboriladi. Kuniga ALERT_DAILY_CAP tadan ko'p emas. Botni bloklagan foydalanuvchining
obunasi o'chiriladi.
"""
from __future__ import annotations

import asyncio
import html
import logging
import re
import time
from dataclasses import dataclass, field

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.constants import ParseMode
from telegram.error import BadRequest, Forbidden, RetryAfter, TelegramError

from app.categories import TOPICS
from app.config import Settings
from app.db import Database
from app.submit import CATEGORY_LABELS, CITY_CHOICES, FORMAT_CHOICES, LEVEL_CHOICES, InputError, parse_salary
from app.textnorm import normalize

log = logging.getLogger(__name__)

BTN_ALERT = "🔔 Vakansiya obunasi"
DRAFT_TTL = 2 * 86400
MAX_CATEGORIES = 3
DAILY_CAP = 30
RECENT_DAYS = 3


@dataclass
class AStep:
    key: str
    prompt: str
    kind: str                  # text | multi | salary | keywords
    choices: list = field(default_factory=list)
    cols: int = 2
    max_pick: int = 0          # 0 = cheksiz
    any_label: str = "🤷 Farqi yo'q"


ASTEPS: list[AStep] = [
    AStep("name", "1/7. <b>Ismingiz</b>\nSizga qanday murojaat qilay?", "text"),
    AStep("categories", f"2/7. <b>Qaysi sohada ish qidiryapsiz?</b>\n{MAX_CATEGORIES} tagacha tanlang, keyin "
                        "«✅ Tayyor» ni bosing.", "multi", choices=CATEGORY_LABELS, max_pick=MAX_CATEGORIES),
    AStep("cities", "3/7. <b>Qaysi shaharda?</b>\nBir nechtasini tanlash mumkin. Masofaviy ish ham kerak bo'lsa, "
                    "«🏠 Masofaviy ham» ni belgilang.", "multi",
          choices=CITY_CHOICES + [("remote", "🏠 Masofaviy ham")]),
    AStep("levels", "4/7. <b>Tajribangiz darajasi</b>\nMos keladiganlarini belgilang.", "multi",
          choices=LEVEL_CHOICES, cols=3),
    AStep("formats", "5/7. <b>Qanday formatda ishlamoqchisiz?</b>", "multi", choices=FORMAT_CHOICES, cols=3),
    AStep("min_salary", "6/7. <b>Eng kam qancha maosh kerak?</b>\nMasalan: <i>5 mln</i>, <i>700$</i>. "
                        "Maoshi yozilmagan vakansiyalar baribir yuboriladi.", "salary"),
    AStep("keywords", "7/7. <b>Kalit so'zlar</b> (ixtiyoriy)\nLavozim nomida bo'lishi kerak bo'lgan so'zlarni vergul "
                      "bilan yozing. Masalan: <i>python, qa</i> yoki <i>buxgalter</i>.", "keywords",
          any_label="⏭ Kerak emas"),
]
ASTEP = {s.key: s for s in ASTEPS}
SUMMARY = "summary"


# ================================================================ forma

def active_draft(db: Database, user_id: int, now: float | None = None) -> dict | None:
    d = db.get_seeker_draft(user_id)
    if d and (now or time.time()) - d["updated_at"] > DRAFT_TTL:
        db.delete_seeker_draft(user_id)
        return None
    return d


def start(db: Database, user_id: int, prefill: dict | None = None):
    db.save_seeker_draft(user_id, ASTEPS[0].key, dict(prefill or {}))


def next_key(key: str) -> str:
    keys = [s.key for s in ASTEPS]
    i = keys.index(key)
    return keys[i + 1] if i + 1 < len(keys) else SUMMARY


def step_keyboard(step: AStep, data: dict) -> InlineKeyboardMarkup | None:
    rows = []
    if step.kind == "multi":
        picked = set(data.get(step.key) or [])
        row = []
        for value, label in step.choices:
            mark = "✅ " if value in picked else ""
            row.append(InlineKeyboardButton(mark + label, callback_data=f"al:t:{step.key}:{value}"[:64]))
            if len(row) == step.cols:
                rows.append(row)
                row = []
        if row:
            rows.append(row)
        rows.append([InlineKeyboardButton(step.any_label, callback_data=f"al:a:{step.key}"),
                     InlineKeyboardButton("✅ Tayyor", callback_data=f"al:d:{step.key}")])
    elif step.kind in ("salary", "keywords"):
        rows.append([InlineKeyboardButton(step.any_label, callback_data=f"al:a:{step.key}")])
    return InlineKeyboardMarkup(rows) if rows else None


def toggle(data: dict, step: AStep, value: str) -> dict:
    valid = {v for v, _ in step.choices}
    if value not in valid:
        raise InputError("Tugmalardan birini tanlang")
    d = dict(data)
    cur = list(d.get(step.key) or [])
    if value in cur:
        cur.remove(value)
    else:
        if step.max_pick and len([c for c in cur if c != "remote"]) >= step.max_pick:
            raise InputError(f"Ko'pi bilan {step.max_pick} ta tanlash mumkin")
        cur.append(value)
    d[step.key] = cur
    return d


def set_any(data: dict, step: AStep) -> dict:
    d = dict(data)
    d[step.key] = [] if step.kind in ("multi", "keywords") else None
    return d


def apply_text(data: dict, step: AStep, text: str) -> dict:
    t = (text or "").strip()
    if not t:
        raise InputError("Javobni matn bilan yozing")
    d = dict(data)
    if step.kind == "text":
        if len(t) > 60:
            raise InputError("Ismni qisqaroq yozing")
        d[step.key] = t
    elif step.kind == "salary":
        sal = parse_salary(t)
        val = sal["salary_from"] or sal["salary_to"]
        d["min_salary"] = {"value": val, "currency": sal["salary_currency"]}
    elif step.kind == "keywords":
        words = [w.strip().lower() for w in re.split(r"[,;\n]+", t) if w.strip()]
        if not words:
            raise InputError("Kamida bitta so'z yozing")
        d["keywords"] = [w[:40] for w in words[:10]]
    else:
        raise InputError("Pastdagi tugmalardan tanlang")
    return d


def _labels(values, choices) -> str:
    m = dict(choices)
    return ", ".join(m.get(v, v) for v in values)


def summary_text(p: dict) -> str:
    any_ = "farqi yo'q"
    cities = [c for c in (p.get("cities") or []) if c != "remote"]
    remote = "remote" in (p.get("cities") or [])
    sal = p.get("min_salary")
    sal_t = ""
    if sal:
        v, cur = sal["value"], sal["currency"]
        sal_t = f"${v:,}".replace(",", " ") if cur == "USD" else f"{v:,}".replace(",", " ") + " so'm"
        sal_t += " dan"
    lines = [f"🔔 <b>Obuna: {html.escape(p.get('name') or '', quote=False)}</b>", "",
             f"🗂 Soha: {_labels(p.get('categories') or [], CATEGORY_LABELS) or any_}",
             f"📍 Shahar: {', '.join(cities) or any_}" + (" + masofaviy" if remote and cities else
                                                         (" (faqat masofaviy)" if remote else "")),
             f"🎓 Daraja: {_labels(p.get('levels') or [], LEVEL_CHOICES) or any_}",
             f"🖥 Format: {_labels(p.get('formats') or [], FORMAT_CHOICES) or any_}",
             f"💰 Maosh: {sal_t if sal else any_}",
             f"🔑 Kalit so'zlar: {', '.join(p.get('keywords') or []) or 'yo' + chr(39) + 'q'}"]
    return "\n".join(lines)


def summary_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[InlineKeyboardButton("✅ Saqlash", callback_data="al:save")],
                                 [InlineKeyboardButton("✏️ O'zgartirish", callback_data="al:edit"),
                                  InlineKeyboardButton("❌ Bekor qilish", callback_data="al:cancel")]])


def edit_keyboard() -> InlineKeyboardMarkup:
    labels = [("name", "Ism"), ("categories", "Soha"), ("cities", "Shahar"), ("levels", "Daraja"),
              ("formats", "Format"), ("min_salary", "Maosh"), ("keywords", "Kalit so'zlar")]
    rows = [[InlineKeyboardButton(l, callback_data=f"al:e:{k}") for k, l in labels[i:i + 3]]
            for i in range(0, len(labels), 3)]
    rows.append([InlineKeyboardButton("⬅️ Orqaga", callback_data="al:back")])
    return InlineKeyboardMarkup(rows)


def manage_keyboard(active: bool) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("✏️ O'zgartirish", callback_data="al:change"),
         InlineKeyboardButton("⏸ To'xtatish" if active else "▶️ Yoqish", callback_data="al:pause" if active else "al:resume")],
        [InlineKeyboardButton("🗑 Obunani o'chirish", callback_data="al:del")],
    ])


# ================================================================ moslik

def _latin(s: str) -> str:
    return normalize(s or "")


def matches(p: dict, f: dict) -> bool:
    cats = p.get("categories") or []
    if cats and f.get("category") not in cats:
        return False
    cities = [c for c in (p.get("cities") or []) if c != "remote"]
    remote_ok = "remote" in (p.get("cities") or [])
    is_remote = f.get("work_format") == "remote"
    if cities or remote_ok:
        city_ok = bool(f.get("city")) and f.get("city") in cities
        if not (city_ok or (remote_ok and is_remote)):
            return False
    levels = p.get("levels") or []
    if levels and f.get("level") and f["level"] not in levels:
        return False
    formats = p.get("formats") or []
    if formats and f.get("work_format") and f["work_format"] not in formats:
        return False
    sal = p.get("min_salary")
    if sal and f.get("salary_currency") == sal["currency"]:
        top = max(f.get("salary_from") or 0, f.get("salary_to") or 0)
        if top and top < sal["value"]:
            return False
    kws = p.get("keywords") or []
    if kws:
        title = _latin(f.get("title") or "")
        if not any(_latin(k) in title for k in kws):
            return False
    return True


def recent_matches(db: Database, p: dict, now: float | None = None, limit: int = 5) -> list[dict]:
    since = (now or time.time()) - RECENT_DAYS * 86400
    return [f for f in db.recent_published(since) if matches(p, f)][:limit]


# ================================================================ yuborish

async def deliver(bot, s: Settings, user_id: int, f: dict) -> str:
    """ok | blocked | failed"""
    for attempt in range(2):
        try:
            try:
                await bot.forward_message(chat_id=user_id, from_chat_id=s.channel_id, message_id=f["channel_msg_id"])
            except BadRequest:
                if not f.get("html"):
                    return "failed"
                await bot.send_message(user_id, f["html"], parse_mode=ParseMode.HTML)
            return "ok"
        except Forbidden:
            return "blocked"
        except RetryAfter as e:
            await asyncio.sleep(float(getattr(e, "retry_after", 5)) + 1)
        except TelegramError as e:
            log.warning("Obunachiga (%s) vakansiya yuborilmadi: %s", user_id, e)
            return "failed"
    return "failed"


async def run_once(bot, db: Database, s: Settings, now: float | None = None) -> int:
    """Yangi joylangan vakansiyalarni mos obunachilarga yuboradi. Yuborilgan xabarlar soni."""
    now = now or time.time()
    last = db.get_meta("alerts_last_ts")
    if last is None:                      # birinchi ishga tushish: eski vakansiyalar yuborilmaydi
        db.set_meta("alerts_last_ts", str(now))
        return 0
    vacs = db.published_after(float(last))
    if not vacs:
        return 0
    subs = db.active_subscriptions()
    sent = 0
    for f in vacs:
        for uid, p in subs:
            if not matches(p, f):
                continue
            if db.alerts_sent_since(uid, now - 86400) >= DAILY_CAP:
                continue
            if not db.log_alert(uid, f["id"], now=now):
                continue
            res = await deliver(bot, s, uid, f)
            if res == "ok":
                sent += 1
            elif res == "blocked":
                db.set_subscription_active(uid, False)
                subs = [(u, pp) for u, pp in subs if u != uid]
                log.info("Obunachi %s botni bloklagan, obuna to'xtatildi", uid)
            await asyncio.sleep(0.05)
        db.set_meta("alerts_last_ts", repr(f["published_at"]))
    if sent:
        log.info("Obunachilarga %s ta vakansiya yuborildi", sent)
    return sent
