"""Bot ichidagi sog'liq tekshiruvi va heartbeat.

heartbeat: har daqiqada <DB papkasi>/heartbeat fayliga vaqt yoziladi. Serverdagi scripts/watchdog.py
shu faylning yangiligini va konteyner holatini tekshiradi: bot to'xtasa yoki osilib qolsa, u xabar beradi
(bot o'zi to'xtaganda o'zi xabar bera olmaydi).

Bot ishlab turgan, lekin ishi buzilgan holatlarni shu modul aniqlaydi va adminlarga yozadi:
  sources  - 1 soatdan beri birorta manba kanal o'qilmadi (t.me ochilmayapti yoki tarmoq yo'q)
  ai       - oxirgi soatda 3+ post AI'dan o'tmadi yoki oxirgi soatda 3+ post qayta urinishda (limit tugagan bo'lishi mumkin)
  publish  - oxirgi soatda vakansiya kanalga (yoki kanalga chiqib, guruhga) joylanmay qoldi
Har muammo uchun xabar 3 soatda ko'pi bilan bir marta, hal bo'lganda "tiklandi" xabari.
"""
from __future__ import annotations

import json
import logging
import os
import time

from telegram.error import TelegramError

from app.config import Settings
from app.db import Database

log = logging.getLogger(__name__)

COOLDOWN = 3 * 3600
SOURCE_STALE = 3600
STARTED_AT = time.time()

TEXTS = {
    "sources": ("⚠️ <b>Manba kanallar o'qilmayapti</b>\nOxirgi muvaffaqiyatli o'qish: {ago}. Yangi vakansiyalar "
                "kelmayapti. Odatda t.me vaqtincha ochilmay qolganda yoki serverda internet uzilganda bo'ladi."),
    "ai": ("⚠️ <b>AI xato beryapti</b>\nOxirgi soatda {detail}. Ko'pincha bepul kalit limiti tugaganda shunday "
           "bo'ladi, vakansiyalar kanalga chiqmay qoladi."),
    "publish": "⚠️ <b>Vakansiya kanalga joylanmadi</b>\nOxirgi soatda {n} ta vakansiya kanal yoki guruhga joylanmay "
               "qoldi. Botning kanal va guruhdagi huquqlarini tekshiring.",
}
OK_TEXTS = {
    "sources": "✅ Manba kanallar yana o'qilyapti.",
    "ai": "✅ AI yana ishlayapti.",
    "publish": "✅ Vakansiyalar yana joylanyapti.",
}


def heartbeat_path(s: Settings) -> str:
    return os.path.join(os.path.dirname(os.path.abspath(s.db_path)), "heartbeat")


def write_heartbeat(s: Settings, db: Database, now: float | None = None):
    now = now or time.time()
    reads = [t for t in db.source_read_times().values() if t]
    path = heartbeat_path(s)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump({"ts": now, "last_read": max(reads) if reads else None}, f)
    os.replace(tmp, path)


def _ago(sec: float) -> str:
    if sec < 3600:
        return f"{int(sec // 60)} daqiqa oldin"
    return f"{sec / 3600:.1f} soat oldin".replace(".", ",")


def problems(db: Database, now: float | None = None, started_at: float = STARTED_AT) -> dict[str, str]:
    now = now or time.time()
    out: dict[str, str] = {}
    active = db.active_sources()
    reads = [t for n, t in db.source_read_times().items() if n in active and t]
    if active and now - started_at > SOURCE_STALE:
        last = max(reads) if reads else 0
        if now - last > SOURCE_STALE:
            out["sources"] = TEXTS["sources"].format(ago=_ago(now - last) if last else "hech qachon")
    hour = now - 3600
    failed = db.conn.execute("SELECT COUNT(*) FROM items WHERE status='failed' AND updated_at>=?", (hour,)).fetchone()[0]
    # faqat oxirgi soatda urinilganlar: eski, osilib qolgan qayta urinishlar "oxirgi soatda" deb sanalmaydi
    retrying = db.conn.execute("SELECT COUNT(*) FROM items WHERE status='new' AND attempts>=2 AND updated_at>=?",
                               (hour,)).fetchone()[0]
    if failed >= 3 or retrying >= 3:
        detail = [f"{failed} ta post AI'dan o'tmadi"] if failed else []
        if retrying:
            detail.append(f"{retrying} ta post xato berib, qayta urinishda")
        out["ai"] = TEXTS["ai"].format(detail=", ".join(detail))
    # publish_failed, yoki kanalga chiqib guruhga chiqmaganlar (published, reason "guruhga joylanmadi: ...")
    pf = db.conn.execute("SELECT COUNT(*) FROM vacancies WHERE updated_at>=? AND (status='publish_failed' OR "
                         "(status='published' AND reason LIKE 'guruhga joylanmadi:%'))", (hour,)).fetchone()[0]
    if pf:
        out["publish"] = TEXTS["publish"].format(n=pf)
    return out


async def _send(bot, s: Settings, text: str):
    for chat in s.alert_chat_ids:
        try:
            await bot.send_message(chat, text, parse_mode="HTML")
        except TelegramError as e:
            log.warning("Ogohlantirish %s ga yuborilmadi: %s", chat, e)


async def check(bot, db: Database, s: Settings, now: float | None = None, started_at: float = STARTED_AT) -> list[str]:
    """Muammolarni tekshiradi, kerak bo'lsa xabar yuboradi. Yuborilgan xabar kalitlari."""
    now = now or time.time()
    found = problems(db, now, started_at)
    sent = []
    for key, text in found.items():
        last = float(db.get_meta(f"health:{key}") or 0)
        if now - last >= COOLDOWN:
            await _send(bot, s, text)
            db.set_meta(f"health:{key}", str(now))
            sent.append(key)
            log.warning("Sog'liq: %s", key)
    for key in OK_TEXTS:
        if key not in found and db.get_meta(f"health:{key}"):
            await _send(bot, s, OK_TEXTS[key])
            db.conn.execute("DELETE FROM meta WHERE key=?", (f"health:{key}",))
            sent.append(key + ":ok")
    return sent
