"""Ommaviy foydalanuvchilar uchun bot qismi: salomlashuv, menyu, vakansiya formasi, "Mening vakansiyalarim".

Adminlar (ADMIN_IDS) ham shu formadan foydalana oladi; admin bo'lmaganlar uchun bu botning yagona yuzi.
"""
from __future__ import annotations

import html
import logging

from telegram import LinkPreviewOptions, ReplyKeyboardRemove, Update
from telegram.constants import ParseMode
from telegram.error import TelegramError
from telegram.ext import ContextTypes

from app import alerts as al
from app import submit as sb
from app.config import Settings
from app.db import Database

log = logging.getLogger(__name__)
NO_PREVIEW = LinkPreviewOptions(is_disabled=True)


class Public:
    def __init__(self, s: Settings, db: Database, admins: set[int]):
        self.s, self.db, self.admins = s, db, admins

    # ------------------------------------------------------------ yordamchilar
    def _fmt(self, tpl: str, **kw) -> str:
        sup = self.s.support_username
        return tpl.format(channel=self.s.channel_username, btn=sb.BTN_POST, limit=self.s.submit_daily_limit,
                          support_line=f"\n\nSavol bo'lsa: @{sup}" if sup else "", **kw)

    async def _prompt(self, msg, step: sb.Step, *, after_reply_kb: bool = False):
        """Savolni yuboradi. Telefon/lokatsiyada pastki klaviatura, qolganida inline tugmalar."""
        if sb.uses_reply_keyboard(step):
            await msg.reply_text(step.prompt, parse_mode=ParseMode.HTML, reply_markup=sb.form_keyboard(step))
            return
        if after_reply_kb:   # oldingi qadamdagi telefon/lokatsiya tugmasini olib tashlash
            await msg.reply_text("✔️ Qabul qilindi", reply_markup=sb.form_keyboard())
        await msg.reply_text(step.prompt, parse_mode=ParseMode.HTML, reply_markup=sb.inline_for(step))

    async def _preview(self, msg, d: dict):
        await msg.reply_text("👀 <b>Vakansiyangiz kanalda shunday ko'rinadi:</b>", parse_mode=ParseMode.HTML,
                             reply_markup=sb.form_keyboard())
        await msg.reply_text(sb.render_preview(d, self.s), parse_mode=ParseMode.HTML, link_preview_options=NO_PREVIEW,
                             reply_markup=sb.preview_keyboard())

    async def _advance(self, msg, user_id: int, d: dict, current: str, editing: bool):
        prev_step = sb.STEP.get(current)
        nxt = sb.PREVIEW if editing else sb.next_step(current)
        if nxt == sb.PREVIEW and not sb.has_contact(d):
            self.db.save_draft(user_id, "phone", d, editing=editing)
            await msg.reply_text("Nomzodlar siz bilan bog'lanishi uchun kamida bitta aloqa kerak: telefon, "
                                 "Telegram yoki email.")
            await self._prompt(msg, sb.STEP["phone"])
            return
        self.db.save_draft(user_id, nxt, d, editing=False if nxt == sb.PREVIEW else editing)
        if nxt == sb.PREVIEW:
            await self._preview(msg, d)
        else:
            await self._prompt(msg, sb.STEP[nxt], after_reply_kb=bool(prev_step and sb.uses_reply_keyboard(prev_step)))

    # ------------------------------------------------------------ /start va menyu
    async def start(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        u, msg = update.effective_user, update.effective_message
        if not u or not msg or self.db.is_banned(u.id):
            return
        self.db.touch_user(u.id, u.first_name, u.username)
        name = html.escape(u.first_name or u.username or "do'st", quote=False)
        await msg.reply_text(self._fmt(sb.WELCOME, name=name), parse_mode=ParseMode.HTML,
                             reply_markup=sb.main_menu(), link_preview_options=NO_PREVIEW)
        if ctx.args and ctx.args[0] == "post":
            await self.begin(msg, u)
        elif ctx.args and ctx.args[0] == "alert":
            await self.alert_menu(msg, u)

    # ------------------------------------------------------------ obuna (job alert)
    async def alert_menu(self, msg, u):
        sub = self.db.get_subscription(u.id)
        if sub:
            state = "✅ faol" if sub["active"] else "⏸ to'xtatilgan"
            await msg.reply_text(al.summary_text(sub["profile"]) + f"\n\nHolati: {state}", parse_mode=ParseMode.HTML,
                                 reply_markup=al.manage_keyboard(sub["active"]))
            return
        await self.alert_begin(msg, u)

    async def alert_begin(self, msg, u, prefill: dict | None = None):
        self.db.delete_draft(u.id)
        al.start(self.db, u.id, prefill)
        await msg.reply_text("🔔 Obunani sozlaymiz. 7 ta qisqa savol, keyin mos vakansiyalarni o'zim yuborib turaman.\n"
                             f"To'xtatish uchun «{sb.BTN_CANCEL}» ni bosing.", reply_markup=sb.form_keyboard())
        await self._alert_prompt(msg, al.ASTEPS[0], prefill or {})

    async def _alert_prompt(self, msg, step: "al.AStep", data: dict):
        await msg.reply_text(step.prompt, parse_mode=ParseMode.HTML, reply_markup=al.step_keyboard(step, data))

    async def _alert_next(self, msg, user_id: int, data: dict, current: str, editing: bool):
        nxt = al.SUMMARY if editing else al.next_key(current)
        self.db.save_seeker_draft(user_id, nxt, data, editing=False if nxt == al.SUMMARY else editing)
        if nxt == al.SUMMARY:
            await msg.reply_text(al.summary_text(data) + "\n\nShu ma'lumotlar bo'yicha vakansiya yuboraymi?",
                                 parse_mode=ParseMode.HTML, reply_markup=al.summary_keyboard())
        else:
            await self._alert_prompt(msg, al.ASTEP[nxt], data)

    async def on_alert_callback(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        q = update.callback_query
        if not q or not q.data:
            return
        u, msg = q.from_user, q.message
        if self.db.is_banned(u.id):
            await q.answer()
            return
        parts = q.data.split(":")
        action = parts[1]
        # boshqaruv tugmalari (saqlangan obuna)
        if action in ("change", "pause", "resume", "del"):
            sub = self.db.get_subscription(u.id)
            if not sub:
                await q.answer("Obuna topilmadi", show_alert=True)
                return
            if action == "change":
                await q.answer()
                await _drop_markup(q)
                await self.alert_begin(msg, u, prefill=sub["profile"])
            elif action in ("pause", "resume"):
                self.db.set_subscription_active(u.id, action == "resume")
                await q.answer("To'xtatildi" if action == "pause" else "Yoqildi")
                await q.edit_message_reply_markup(reply_markup=al.manage_keyboard(action == "resume"))
            else:
                self.db.delete_subscription(u.id)
                await q.answer("O'chirildi")
                await _drop_markup(q)
                await msg.reply_text("Obuna o'chirildi. Xohlasangiz istalgan payt qaytadan sozlashingiz mumkin.",
                                     reply_markup=sb.main_menu())
            return
        d = al.active_draft(self.db, u.id)
        if d is None:
            await q.answer("Bu forma eskirgan. Qaytadan boshlang.", show_alert=True)
            await _drop_markup(q)
            return
        if action in ("t", "a", "d"):
            key = parts[2]
            if d["step"] != key:
                await q.answer("Bu savolga allaqachon javob berilgan")
                return
            step = al.ASTEP[key]
            if action == "t":
                try:
                    data = al.toggle(d["data"], step, parts[3])
                except sb.InputError as e:
                    await q.answer(str(e), show_alert=True)
                    return
                self.db.save_seeker_draft(u.id, key, data, editing=d["editing"])
                await q.answer()
                await q.edit_message_reply_markup(reply_markup=al.step_keyboard(step, data))
                return
            data = al.set_any(d["data"], step) if action == "a" else d["data"]
            await q.answer()
            await _drop_markup(q)
            await self._alert_next(msg, u.id, data, key, d["editing"])
            return
        if d["step"] != al.SUMMARY:
            await q.answer("Avval savollarni tugating")
            return
        if action == "save":
            self.db.save_subscription(u.id, d["data"])
            self.db.delete_seeker_draft(u.id)
            await q.answer("Saqlandi")
            await _drop_markup(q)
            recent = al.recent_matches(self.db, d["data"])
            text = ("✅ <b>Obuna saqlandi!</b>\n\nEndi sizga mos yangi vakansiya kanalga chiqishi bilan uni shu yerga "
                    "yuboraman. Sozlamani «🔔 Vakansiya obunasi» bo'limida o'zgartirish yoki to'xtatish mumkin.")
            if recent:
                text += f"\n\nOxirgi {al.RECENT_DAYS} kunda sizga mos {len(recent)} ta vakansiya bor:"
                for f in recent:
                    t = html.escape(f.get("title") or "Vakansiya", quote=False)
                    text += f'\n• <a href="https://t.me/{self.s.channel_username}/{f["channel_msg_id"]}">{t}</a>'
            await msg.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=sb.main_menu(),
                                 link_preview_options=NO_PREVIEW)
            log.info("Yangi obuna: %s (%s)", u.full_name, u.id)
        elif action == "cancel":
            self.db.delete_seeker_draft(u.id)
            await q.answer("Bekor qilindi")
            await _drop_markup(q)
            await msg.reply_text("Bekor qilindi.", reply_markup=sb.main_menu())
        elif action == "edit":
            await q.answer()
            await q.edit_message_reply_markup(reply_markup=al.edit_keyboard())
        elif action == "back":
            await q.answer()
            await q.edit_message_reply_markup(reply_markup=al.summary_keyboard())
        elif action == "e":
            key = parts[2]
            self.db.save_seeker_draft(u.id, key, d["data"], editing=True)
            await q.answer()
            await _drop_markup(q)
            await self._alert_prompt(msg, al.ASTEP[key], d["data"])

    async def begin(self, msg, u):
        if self.db.is_banned(u.id):
            return
        if sb.limit_reached(self.db, self.s, u.id):
            await msg.reply_text(f"Bir kunda {self.s.submit_daily_limit} tagacha e'lon berish mumkin. "
                                 "Ertaga yana urinib ko'ring.", reply_markup=sb.main_menu())
            return
        self.db.delete_seeker_draft(u.id)
        sb.start_draft(self.db, u.id)
        await msg.reply_text("Boshladik. Savollarga birma-bir javob bering, oxirida e'lonni ko'rib tasdiqlaysiz.\n"
                             f"To'xtatish uchun istalgan payt «{sb.BTN_CANCEL}» ni bosing.",
                             reply_markup=sb.form_keyboard())
        await self._prompt(msg, sb.STEPS[0])

    async def mine(self, msg, u):
        items = sb.my_list(self.db, self.s, u.id)
        if not items:
            await msg.reply_text("Siz hali vakansiya joylamagansiz.", reply_markup=sb.main_menu())
            return
        await msg.reply_text(f"📋 <b>Sizning vakansiyalaringiz</b> (oxirgi {len(items)} ta):", parse_mode=ParseMode.HTML,
                             reply_markup=sb.main_menu())
        for text, kb in items:
            await msg.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=kb, link_preview_options=NO_PREVIEW)

    # ------------------------------------------------------------ xabarlar
    async def on_message(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> bool:
        """Shaxsiy chatdagi xabar. True = shu yerda ishlandi (admin qidiruviga o'tkazilmaydi)."""
        u, msg = update.effective_user, update.effective_message
        if not u or not msg:
            return True
        if self.db.is_banned(u.id):
            return True
        self.db.touch_user(u.id, u.first_name, u.username)
        text = (msg.text or "").strip()
        if text == sb.BTN_CANCEL:
            self.db.delete_draft(u.id)
            self.db.delete_seeker_draft(u.id)
            await msg.reply_text("Bekor qilindi.", reply_markup=sb.main_menu())
            return True
        menu = (sb.BTN_POST, sb.BTN_MINE, sb.BTN_HELP, sb.BTN_ALERT)
        ad = al.active_draft(self.db, u.id)
        if ad and ad["step"] != al.SUMMARY and text not in menu:
            step = al.ASTEP[ad["step"]]
            try:
                data = al.apply_text(ad["data"], step, text)
            except sb.InputError as e:
                await msg.reply_text(f"⚠️ {e}")
                await self._alert_prompt(msg, step, ad["data"])
                return True
            await self._alert_next(msg, u.id, data, step.key, ad["editing"])
            return True
        if text == sb.BTN_ALERT:
            await self.alert_menu(msg, u)
            return True
        d = sb.active_draft(self.db, u.id)
        if d and d["step"] != sb.PREVIEW and text not in menu:
            await self._answer(msg, u.id, d, text=text or None,
                               location=(msg.location.latitude, msg.location.longitude) if msg.location else None,
                               contact_phone=msg.contact.phone_number if msg.contact else None,
                               skip=text == sb.BTN_SKIP)
            return True
        if text == sb.BTN_POST:
            await self.begin(msg, u)
            return True
        if text == sb.BTN_MINE:
            await self.mine(msg, u)
            return True
        if text == sb.BTN_HELP:
            await msg.reply_text(self._fmt(sb.HOW), parse_mode=ParseMode.HTML, reply_markup=sb.main_menu())
            return True
        if ad and ad["step"] == al.SUMMARY:
            await msg.reply_text("Obuna tayyor. Xulosa ostidagi «✅ Saqlash» yoki «❌ Bekor qilish» ni bosing.")
            return True
        if d and d["step"] == sb.PREVIEW:
            await msg.reply_text("E'lon tayyor. Prevyu ostidagi tugmalardan birini bosing: joylash, tahrirlash yoki "
                                 "bekor qilish.")
            return True
        if u.id in self.admins:
            return False       # admin: vakansiyani yopish qidiruvi
        await msg.reply_text(f"Vakansiya joylash uchun «{sb.BTN_POST}» tugmasini bosing.", reply_markup=sb.main_menu())
        return True

    async def _answer(self, msg, user_id: int, d: dict, **kw):
        step = sb.STEP[d["step"]]
        try:
            data = sb.apply_answer(d["data"], step, **kw)
        except sb.InputError as e:
            await msg.reply_text(f"⚠️ {e}")
            await self._prompt(msg, step)
            return
        await self._advance(msg, user_id, data, step.key, d["editing"])

    # ------------------------------------------------------------ tugmalar
    async def on_callback(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        q = update.callback_query
        if not q or not q.data:
            return
        u = q.from_user
        if self.db.is_banned(u.id):
            await q.answer()
            return
        parts = q.data.split(":")
        action = parts[1]
        d = sb.active_draft(self.db, u.id)
        msg = q.message
        if d is None:
            await q.answer("Bu forma eskirgan. Qaytadan boshlang.", show_alert=True)
            await _drop_markup(q)
            return
        if action in ("p", "s"):
            key = parts[2]
            if d["step"] != key:
                await q.answer("Bu savolga allaqachon javob berilgan")
                return
            step = sb.STEP[key]
            try:
                data = sb.apply_answer(d["data"], step, choice=parts[3] if action == "p" else None, skip=action == "s")
            except sb.InputError as e:
                await q.answer(str(e), show_alert=True)
                return
            await q.answer()
            label = dict(step.choices).get(parts[3]) if action == "p" else step.skip_label
            try:
                await q.edit_message_text(f"{step.prompt}\n\n<b>➜ {html.escape(label or '', quote=False)}</b>",
                                          parse_mode=ParseMode.HTML)
            except TelegramError:
                pass
            await self._advance(msg, u.id, data, key, d["editing"])
            return
        if d["step"] != sb.PREVIEW and action in ("ok", "edit", "back", "no"):
            await q.answer("Avval savollarni tugating")
            return
        if action == "ok":
            if sb.limit_reached(self.db, self.s, u.id):
                await q.answer(f"Bir kunda {self.s.submit_daily_limit} tagacha e'lon berish mumkin", show_alert=True)
                return
            vid = sb.submit(self.db, self.s, u, d["data"])
            await q.answer("Yuborildi")
            await _drop_markup(q)
            await msg.reply_text("✅ <b>Rahmat! E'lon tekshiruvga yuborildi.</b>\n\nTekshiruvdan keyin u kanalda va "
                                 "guruhdagi soha bo'limida chiqadi, sizga havolasini yuboraman.",
                                 parse_mode=ParseMode.HTML, reply_markup=sb.main_menu())
            log.info("To'g'ridan-to'g'ri e'lon #%s: %s (%s)", vid, u.full_name, u.id)
        elif action == "no":
            self.db.delete_draft(u.id)
            await q.answer("Bekor qilindi")
            await _drop_markup(q)
            await msg.reply_text("E'lon bekor qilindi.", reply_markup=sb.main_menu())
        elif action == "edit":
            await q.answer()
            await q.edit_message_reply_markup(reply_markup=sb.edit_keyboard())
        elif action == "back":
            await q.answer()
            await q.edit_message_reply_markup(reply_markup=sb.preview_keyboard())
        elif action == "e":
            key = parts[2]
            self.db.save_draft(u.id, key, d["data"], editing=True)
            await q.answer()
            await _drop_markup(q)
            await self._prompt(msg, sb.STEP[key])

    async def on_own_callback(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        """own:wd:<vid> egasi tekshiruvdagi e'lonini qaytarib oladi."""
        q = update.callback_query
        if not q or not q.data:
            return
        vid = int(q.data.split(":")[2])
        if self.db.submitter_of(vid) != q.from_user.id:
            await q.answer("Bu sizning e'loningiz emas", show_alert=True)
            return
        ok = (self.db.set_vacancy_status_if(vid, "pending_moderation", "withdrawn", "egasi bekor qildi")
              or self.db.set_vacancy_status_if(vid, "approved", "withdrawn", "egasi bekor qildi"))
        await q.answer("Bekor qilindi" if ok else "Kech qoldi: e'lon allaqachon ko'rib chiqilgan", show_alert=not ok)
        await _drop_markup(q)


async def _drop_markup(q):
    try:
        await q.edit_message_reply_markup(reply_markup=None)
    except TelegramError:
        pass


async def notify_rejected(bot, db: Database, vid: int, banned: bool, support: str):
    uid = db.submitter_of(vid)
    if not uid:
        return
    f = db.vacancy_facts_of(vid)
    title = html.escape(f.get("title") or "Vakansiya", quote=False)
    text = (f"❌ «{title}» e'loni kanalga joylanmadi." if banned else
            f"❌ Afsuski, «{title}» e'loni kanalga joylanmadi. U kanal qoidalariga to'g'ri kelmadi."
            + (f"\n\nSavol bo'lsa: @{support}" if support else ""))
    try:
        await bot.send_message(uid, text, reply_markup=ReplyKeyboardRemove() if banned else None)
    except TelegramError as e:
        log.warning("E'lon egasiga (%s) rad xabari yuborilmadi: %s", uid, e)
