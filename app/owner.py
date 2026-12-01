"""Diyorbekni (HR) bir martalik tanib olish va ADMIN qilish. Kanal, guruh va botning egasi Dilshod
bo'lib qoladi (2026-12-01 qarori): egalik hech kimga o'tkazilmaydi.

OWNER_USERNAME (masalan ClayMrx) botga birinchi marta yozganda yoki /start bosganda:
  - uning Telegram ID'si saqlanadi (meta owner_id) va username bo'yicha tekshiruv butunlay o'chadi
    (keyin kimdir shu username'ni olsa ham admin bo'la olmaydi);
  - botda admin bo'ladi: moderatsiya, hisobotlar, monitoring, admin buyruqlari (meta extra_admin_ids);
  - kanal va guruhda admin qilinadi (botda "Yangi admin qo'shish" huquqi bo'lsa). Bo'lmasa yoki u hali a'zo
    bo'lmasa, retry_promotion 7 kun davomida qayta urinadi.
U "Yangi admin qo'shish" huquqini olmaydi (can_promote_members=False). Nomdagi "owner" tarixiy: bu rol egalik emas.
"""
from __future__ import annotations

import html
import json
import logging
import time

from telegram import BotCommand, BotCommandScopeChat
from telegram.error import TelegramError

from app.config import Settings
from app.db import Database

log = logging.getLogger(__name__)


def _esc(x: str) -> str:
    return html.escape(x or "", quote=False)

PROMOTE_RETRY = 600
PROMOTE_GIVE_UP = 7 * 86400

ADMIN_COMMANDS = [("start", "Bot holati va buyruqlar"), ("navbat", "Tekshiruvda kutayotgan e'lonlar"),
                  ("manbalar", "Manba kanallar"), ("stats", "Oxirgi 24 soat statistikasi"),
                  ("daily", "Kunlik hisobot (hozirgacha)"), ("weekly", "Haftalik hisobot (hozirgacha)"),
                  ("monthly", "Oylik hisobot (hozirgacha)"), ("yopish", "Vakansiyani yopish"),
                  ("yangilar", "Yangi foydalanuvchi xabari: yoqish/o'chirish"),
                  ("joylash", "Vakansiya joylash"), ("obuna", "Vakansiya obunasi"),
                  ("mening", "Mening vakansiyalarim")]


def extra_admins(db: Database) -> list[int]:
    try:
        return [int(x) for x in json.loads(db.get_meta("extra_admin_ids") or "[]")]
    except (ValueError, TypeError):
        return []


async def set_admin_commands(bot, ids):
    """Adminlarning buyruqlar menyusini yangilaydi (ishga tushganda; yangi buyruq qo'shilsa ham ko'rinadi)."""
    for uid in ids:
        try:
            await bot.set_my_commands([BotCommand(c, d) for c, d in ADMIN_COMMANDS], scope=BotCommandScopeChat(uid))
        except TelegramError as e:   # admin hali /start bosmagan bo'lishi mumkin
            log.warning("Admin %s uchun buyruqlar o'rnatilmadi: %s", uid, e)


def apply_admin(s: Settings, admins: set[int], uid: int):
    """Xotiradagi ro'yxatlarga qo'shadi (bot qayta ishga tushmasdan darhol ishlaydi)."""
    admins.add(uid)
    for lst in (s.admin_ids, s.report_chat_ids, s.alert_chat_ids, s.moderation_chat_ids):
        if uid not in lst:
            lst.append(uid)


def load_extra_admins(db: Database, s: Settings, admins: set[int]):
    for uid in extra_admins(db):
        apply_admin(s, admins, uid)


def is_owner_candidate(db: Database, s: Settings, user) -> bool:
    if not s.owner_username or db.get_meta("owner_id"):
        return False
    return bool(user and user.username) and user.username.lower() == s.owner_username.lower()


async def promote_everywhere(bot, s: Settings, uid: int) -> dict[str, str]:
    """{'kanal': 'ok' | 'botda huquq yo'q' | 'a'zo emas' | xato, 'guruh': ...}"""
    out = {}
    me = await bot.get_me()
    for name, chat in (("kanal", s.channel_id), ("guruh", s.group_id)):
        try:
            cur = await bot.get_chat_member(chat, uid)
            if cur.status in ("administrator", "creator"):
                out[name] = "ok"
                continue
            if name == "guruh" and cur.status in ("left", "kicked"):
                out[name] = "a'zo emas"
                continue
            mine = await bot.get_chat_member(chat, me.id)
            if not getattr(mine, "can_promote_members", False):
                out[name] = "botda «Yangi admin qo'shish» huquqi yo'q"
                continue
            rights = dict(can_manage_chat=True, can_delete_messages=True, can_invite_users=True,
                          can_restrict_members=True, can_promote_members=False, can_change_info=True,
                          can_manage_video_chats=True)
            if name == "kanal":
                rights.update(can_post_messages=True, can_edit_messages=True)
            else:
                rights.update(can_pin_messages=True, can_manage_topics=True)
            await bot.promote_chat_member(chat, uid, **rights)
            out[name] = "ok"
        except TelegramError as e:
            m = str(e).lower()
            out[name] = ("a'zo emas" if ("participant" in m or "not found" in m or "member" in m)
                         else f"xato: {e}")
    return out


def _status(res: dict[str, str]) -> str:
    return "\n".join(f"{k.capitalize()}: {'✅ admin' if v == 'ok' else '❌ ' + v}" for k, v in res.items())


async def claim(bot, db: Database, s: Settings, user, admins: set[int], now: float | None = None) -> bool:
    """Egasini bir marta tanib, admin qiladi. True = shu chaqiruvda tanildi."""
    if not is_owner_candidate(db, s, user):
        return False
    now = now or time.time()
    uid = user.id
    db.set_meta("owner_id", str(uid))
    db.set_meta("owner_claimed_at", str(now))
    db.set_meta("owner_name", user.first_name or user.username or "")
    ids = extra_admins(db)
    if uid not in ids and uid not in s.admin_ids:
        ids.append(uid)
    db.set_meta("extra_admin_ids", json.dumps(ids))
    others = [a for a in s.admin_ids if a != uid]
    apply_admin(s, admins, uid)
    log.info("Egasi tanildi: @%s (id %s), admin qilindi", user.username, uid)
    try:
        await bot.set_my_commands([BotCommand(c, d) for c, d in ADMIN_COMMANDS], scope=BotCommandScopeChat(uid))
    except TelegramError as e:
        log.warning("Admin buyruqlari o'rnatilmadi: %s", e)
    res = await promote_everywhere(bot, s, uid)
    pending = any(v != "ok" for v in res.values())
    if pending:
        db.set_meta("promote_pending", str(now))
    name = _esc(user.first_name or user.username or "")
    group = s.group_id if str(s.group_id).startswith("@") else "guruh"
    join = ""
    if any(v == "a'zo emas" for v in res.values()):
        join = (f"\n\nKanal va guruhda admin qilishim uchun avval ikkalasiga a'zo bo'ling: @{s.channel_username} va "
                f"{group}. A'zo bo'lganingizdan keyin o'zim admin qilaman.")
    head = (f"🎉 <b>Tabriklayman, {name}! Siz Vacancy Hub UZ admini bo'ldingiz.</b>\n\n"
            "Kanal, guruh va botda adminsiz.\n\n" if not pending else
            f"🎉 <b>Tabriklayman, {name}! Siz Vacancy Hub UZ botida admin bo'ldingiz.</b>\n\n")
    text = (head + "Endi sizga keladi:\n"
            "• yangi vakansiyalar moderatsiyasi (✅ Joylash / ❌ Rad etish)\n"
            "• kunlik, haftalik va oylik hisobotlar\n"
            "• bot to'xtasa yoki xato bersa ogohlantirish\n\n"
            "Asosiy buyruqlar menyuda: /navbat (tekshiruvdagi e'lonlar), /manbalar (manba kanallar), "
            "/yopish (vakansiyani yopish), /daily, /weekly, /monthly (hisobotlar).\n"
            "Botga yangi odam kirganda xabar olish uchun /yangilar ni bosing.")
    if pending:
        text += "\n\n" + _status(res) + join
    try:
        await bot.send_message(uid, text, parse_mode="HTML")
    except TelegramError as e:
        log.warning("Egasiga xush kelibsiz xabari yuborilmadi: %s", e)
    uname = f" (@{_esc(user.username)})" if user.username else ""
    note = (f"👤 <b>{name}{uname} botga kirdi.</b>\nTelegram ID: <code>{uid}</code>\n"
            "Botda admin qilindi: moderatsiya, hisobotlar va ogohlantirishlar endi unga ham boradi.\n\n" + _status(res))
    if pending:
        note += "\n\nKanal yoki guruhda admin qilib bo'lmadi, 7 kun davomida har 10 daqiqada qayta urinaman."
    for a in others:
        try:
            await bot.send_message(a, note, parse_mode="HTML")
        except TelegramError as e:
            log.warning("Adminga egasi haqida xabar yuborilmadi: %s", e)
    return True


async def retry_promotion(bot, db: Database, s: Settings, now: float | None = None) -> bool:
    """promote_pending bo'lsa qayta urinadi. True = endi hammasi joyida."""
    started = db.get_meta("promote_pending")
    owner = db.get_meta("owner_id")
    if not started or not owner:
        return False
    now = now or time.time()
    if now - float(started) > PROMOTE_GIVE_UP:
        db.conn.execute("DELETE FROM meta WHERE key='promote_pending'")
        log.warning("Egasini kanal/guruhda admin qilish 7 kundan keyin to'xtatildi")
        return False
    last = float(db.get_meta("promote_last_try") or 0)
    if now - last < PROMOTE_RETRY:
        return False
    db.set_meta("promote_last_try", str(now))
    res = await promote_everywhere(bot, s, int(owner))
    if all(v == "ok" for v in res.values()):
        db.conn.execute("DELETE FROM meta WHERE key='promote_pending'")
        name = _esc(db.get_meta("owner_name") or "Egasi")
        try:
            await bot.send_message(int(owner), f"🎉 <b>Tabriklayman, {name}! Siz endi Vacancy Hub UZ kanali va guruhida "
                                   "ham adminsiz.</b>", parse_mode="HTML")
        except TelegramError as e:
            log.warning("Egasiga tabrik yuborilmadi: %s", e)
        for a in set(s.admin_ids) - {int(owner)}:
            try:
                await bot.send_message(a, f"✅ {name} endi kanal va guruhda ham admin.", parse_mode="HTML")
            except TelegramError:
                pass
        return True
    return False
