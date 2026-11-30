"""Ommaviy foydalanuvchilar uchun bot qismi: salomlashuv, menyu, vakansiya formasi, "Mening vakansiyalarim".

Adminlar (ADMIN_IDS) ham shu formadan foydalana oladi; admin bo'lmaganlar uchun bu botning yagona yuzi.
"""
from __future__ import annotations

import html
import logging

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, LinkPreviewOptions, ReplyKeyboardRemove, Update
from telegram.constants import ParseMode
from telegram.error import TelegramError
from telegram.ext import ContextTypes

from app import alerts as al
from app import submit as sb
from app.config import Settings
from app.db import Database
from app.publisher import moderation_copies

log = logging.getLogger(__name__)
NO_PREVIEW = LinkPreviewOptions(is_disabled=True)


class Public:
    def __init__(self, s: Settings, db: Database, admins: set[int]):
        self.s, self.db, self.admins = s, db, admins
        gid = str(s.group_id or "")
        sb.register_own_usernames(s.channel_username, gid if gid.startswith("@") else None)

    # ------------------------------------------------------------ yordamchilar
    def _fmt(self, tpl: str, **kw) -> str:
        sup = self.s.support_username
        return tpl.format(channel=self.s.channel_username, btn=sb.BTN_POST, alert=sb.BTN_ALERT,
                          limit=self.s.submit_daily_limit, cap=al.DAILY_CAP, n=len(sb.STEPS),
                          support_line=f"\n\nSavol bo'lsa: @{sup}" if sup else "", **kw)

    async def _prompt(self, msg, step: sb.Step, *, after_reply_kb: bool = False):
        """Savolni yuboradi. Telefon/lokatsiyada pastki klaviatura, qolganida inline tugmalar."""
        if sb.uses_reply_keyboard(step):
            await msg.reply_text(step.prompt, parse_mode=ParseMode.HTML, reply_markup=sb.form_keyboard(step))
            return
        if after_reply_kb:   # oldingi qadamdagi telefon/lokatsiya tugmasini olib tashlash
            await msg.reply_text("Qabul qilindi.", reply_markup=sb.form_keyboard())
        await msg.reply_text(step.prompt, parse_mode=ParseMode.HTML, reply_markup=sb.inline_for(step))

    async def _preview(self, msg, d: dict):
        await msg.reply_text("<b>E'lon tayyor.</b> Kanalda shunday ko'rinadi. Tasdiqlasangiz, tekshiruvga "
                             "yuboriladi.", parse_mode=ParseMode.HTML, reply_markup=sb.form_keyboard())
        await msg.reply_text(sb.render_preview(d, self.s), parse_mode=ParseMode.HTML, link_preview_options=NO_PREVIEW,
                             reply_markup=sb.preview_keyboard())

    async def _advance(self, msg, user_id: int, d: dict, current: str, editing: bool):
        prev_step = sb.STEP.get(current)
        nxt = sb.PREVIEW if editing else sb.next_step(current)
        if nxt == sb.PREVIEW and not sb.has_contact(d):
            self.db.save_draft(user_id, "phone", d, editing=editing)
            await msg.reply_text("Nomzodlar siz bilan bog'lana olishi uchun kamida bitta aloqa kerak: telefon, "
                                 "Telegram, email yoki ariza havolasi.")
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
        if not u or not msg:
            return
        if self.db.is_banned(u.id):
            sup = self.s.support_username
            await msg.reply_text("Bu hisobdan foydalanish cheklangan." + (f" Savol bo'lsa: @{sup}" if sup else ""),
                                 reply_markup=ReplyKeyboardRemove())
            return
        self.db.touch_user(u.id, u.first_name, u.username)
        name = html.escape(u.first_name or u.username or "do'st", quote=False)
        args = getattr(ctx, "args", None) or []
        if args and args[0] in ("post", "alert"):
            # kanal postidagi tugmadan kelgan: uzun salomsiz, to'g'ri kerakli joyga
            await msg.reply_text(f"Assalomu alaykum, {name}.", parse_mode=ParseMode.HTML, reply_markup=sb.main_menu())
            if await self._guard_discard(msg, u, args[0]):
                return
            if args[0] == "post":
                await self.begin(msg, u)
            else:
                await self.alert_menu(msg, u)
            return
        await msg.reply_text(self._fmt(sb.WELCOME, name=name), parse_mode=ParseMode.HTML,
                             reply_markup=sb.main_menu(), link_preview_options=NO_PREVIEW)

    # ------------------------------------------------------------ obuna (job alert)
    async def alert_menu(self, msg, u):
        sub = self.db.get_subscription(u.id)
        if sub:
            state = "faol" if sub["active"] else "to'xtatilgan"
            await msg.reply_text(al.summary_text(sub["profile"]) + f"\n\nHolati: {state}", parse_mode=ParseMode.HTML,
                                 reply_markup=al.manage_keyboard(sub["active"]))
            return
        await self.alert_begin(msg, u)

    async def alert_begin(self, msg, u, prefill: dict | None = None):
        self.db.delete_draft(u.id)
        al.start(self.db, u.id, prefill)
        await msg.reply_text(f"Obunani sozlaymiz: {len(al.ASTEPS)} ta qisqa savol, ko'pini «Farqi yo'q» bilan "
                             f"o'tkazib yuborish mumkin. To'xtatish uchun «{sb.BTN_CANCEL}» ni bosing.",
                             reply_markup=sb.form_keyboard())
        await self._alert_prompt(msg, al.ASTEPS[0], prefill or {})

    async def _alert_prompt(self, msg, step: "al.AStep", data: dict):
        await msg.reply_text(step.prompt, parse_mode=ParseMode.HTML, reply_markup=al.step_keyboard(step, data))

    async def _alert_summary(self, msg, data: dict):
        await msg.reply_text(al.summary_text(data) + "\n\nSaqlaymizmi?", parse_mode=ParseMode.HTML,
                             reply_markup=al.summary_keyboard())

    async def _alert_next(self, msg, user_id: int, data: dict, current: str, editing: bool):
        nxt = al.SUMMARY if editing else al.next_key(current)
        self.db.save_seeker_draft(user_id, nxt, data, editing=False if nxt == al.SUMMARY else editing)
        if nxt == al.SUMMARY:
            await self._alert_summary(msg, data)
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
        action = parts[1] if len(parts) > 1 else ""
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
                await msg.reply_text("Obuna o'chirildi. Xohlasangiz, istalgan payt qaytadan sozlaysiz.",
                                     reply_markup=sb.main_menu())
            return
        d = al.active_draft(self.db, u.id)
        if d is None:
            await q.answer("Bu forma eskirgan. Qaytadan boshlang.", show_alert=True)
            await _drop_markup(q)
            return
        if action in ("t", "a", "d"):
            key = parts[2] if len(parts) > 2 else ""
            if key not in al.ASTEP:
                await q.answer()
                return
            if d["step"] != key:
                await q.answer("Bu savolga allaqachon javob berilgan")
                return
            step = al.ASTEP[key]
            if action == "t":
                try:
                    data = al.toggle(d["data"], step, parts[3] if len(parts) > 3 else "")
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
        if action == "e":
            key = parts[2] if len(parts) > 2 else ""
            if key not in al.ASTEP or d["step"] != al.SUMMARY:
                await q.answer("Avval savollarni tugating" if key in al.ASTEP else None)
                return
            self.db.save_seeker_draft(u.id, key, d["data"], editing=True)
            await q.answer()
            await _drop_markup(q)
            await self._alert_prompt(msg, al.ASTEP[key], d["data"])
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
            text = (f"<b>Obuna saqlandi.</b>\n\nMos vakansiya kanalga chiqsa, shu yerga yuboraman "
                    f"(kuniga {al.DAILY_CAP} tagacha). O'zgartirish yoki to'xtatish: «{sb.BTN_ALERT}».")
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
        else:
            await q.answer()

    async def begin(self, msg, u):
        if self.db.is_banned(u.id):
            return
        if sb.limit_reached(self.db, self.s, u.id):
            await msg.reply_text(f"24 soat ichida {self.s.submit_daily_limit} tagacha e'lon berish mumkin. "
                                 "Keyinroq qayta urinib ko'ring.", reply_markup=sb.main_menu())
            return
        self.db.delete_seeker_draft(u.id)
        sb.start_draft(self.db, u.id)
        await msg.reply_text(f"E'lonni tayyorlaymiz: {len(sb.STEPS)} ta savol, faqat lavozim, soha va aloqa "
                             f"majburiy. Oxirida e'lonni ko'rib tasdiqlaysiz. To'xtatish: «{sb.BTN_CANCEL}».",
                             reply_markup=sb.form_keyboard())
        await self._prompt(msg, sb.STEPS[0])

    async def mine(self, msg, u):
        items = sb.my_list(self.db, self.s, u.id)
        if not items:
            await msg.reply_text(f"Hali vakansiya joylamagansiz. «{sb.BTN_POST}» dan boshlang.",
                                 reply_markup=sb.main_menu())
            return
        await msg.reply_text(f"<b>Vakansiyalarim</b> (oxirgi {len(items)} ta)", parse_mode=ParseMode.HTML,
                             reply_markup=sb.main_menu())
        for text, kb in items:
            await msg.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=kb, link_preview_options=NO_PREVIEW)

    # ------------------------------------------------------------ yarim qolgan forma
    def _in_progress(self, user_id: int) -> str | None:
        """'vac' | 'alert' | None: boshlangan va javob berilgan forma bo'lsa."""
        d = sb.active_draft(self.db, user_id)
        if d and (d["data"] or d["step"] == sb.PREVIEW):
            return "vac"
        ad = al.active_draft(self.db, user_id)
        if ad and ad["data"]:
            return "alert"
        return None

    async def _ask_discard(self, msg, kind: str, target: str):
        what = "e'lon" if kind == "vac" else "obuna"
        await msg.reply_text(f"Yarim qolgan {what} bor. Yangisini boshlasangiz, u o'chadi.",
                             reply_markup=InlineKeyboardMarkup([[
                                 InlineKeyboardButton("Yangisini boshlash", callback_data=f"mn:go:{target}"),
                                 InlineKeyboardButton("Davom etish", callback_data="mn:keep")]]))

    async def _guard_discard(self, msg, u, target: str) -> bool:
        """Menyu tugmasi yarim qolgan formani o'chirib yuborishi mumkin bo'lsa so'raydi. True = so'raldi."""
        kind = self._in_progress(u.id)
        if not kind:
            return False
        if target == "alert" and kind == "alert" and self.db.get_subscription(u.id):
            return False       # saqlangan obuna boshqaruvi qoralamaga tegmaydi
        await self._ask_discard(msg, kind, target)
        return True

    async def _resume(self, msg, u) -> bool:
        d = sb.active_draft(self.db, u.id)
        if d:
            if d["step"] == sb.PREVIEW:
                await self._preview(msg, d["data"])
            else:
                await self._prompt(msg, sb.STEP[d["step"]])
            return True
        ad = al.active_draft(self.db, u.id)
        if ad:
            if ad["step"] == al.SUMMARY:
                await self._alert_summary(msg, ad["data"])
            else:
                await self._alert_prompt(msg, al.ASTEP[ad["step"]], ad["data"])
            return True
        return False

    async def on_menu_callback(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        """mn:go:post|alert (yangisini boshlash) yoki mn:keep (davom etish)."""
        q = update.callback_query
        if not q or not q.data:
            return
        u, msg = q.from_user, q.message
        if self.db.is_banned(u.id):
            await q.answer()
            return
        parts = q.data.split(":")
        await q.answer()
        await _drop_markup(q)
        if parts[1] == "keep":
            if not await self._resume(msg, u):
                await msg.reply_text("Forma topilmadi. Menyudan qaytadan boshlang.", reply_markup=sb.main_menu())
            return
        self.db.delete_draft(u.id)
        self.db.delete_seeker_draft(u.id)
        if parts[2] == "post":
            await self.begin(msg, u)
        else:
            await self.alert_menu(msg, u)

    # ------------------------------------------------------------ xabarlar
    async def on_message(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> bool:
        """Shaxsiy chatdagi xabar. True = shu yerda ishlandi (admin qidiruviga o'tkazilmaydi)."""
        u, msg = update.effective_user, update.effective_message
        if not u or not msg:
            return True
        if self.db.is_banned(u.id):
            return True
        self.db.touch_user(u.id, u.first_name, u.username)
        text = sb.canon_button((msg.text or "").strip())      # telefondagi eski tugma yozuvlari ham ishlaydi
        if text == sb.BTN_CANCEL:
            self.db.delete_draft(u.id)
            self.db.delete_seeker_draft(u.id)
            await msg.reply_text("Bekor qilindi.", reply_markup=sb.main_menu())
            return True
        menu = (sb.BTN_POST, sb.BTN_MINE, sb.BTN_HELP, sb.BTN_ALERT)
        ad = al.active_draft(self.db, u.id)
        if ad and ad["step"] != al.SUMMARY and text not in menu:
            step = al.ASTEP[ad["step"]] if ad["step"] in al.ASTEP else None
            if step is None:                       # buzilgan qoralama: tozalab, boshidan boshlash
                self.db.delete_seeker_draft(u.id)
                await msg.reply_text("Forma eskirgan. Menyudan qaytadan boshlang.", reply_markup=sb.main_menu())
                return True
            try:
                data = al.apply_text(ad["data"], step, text)
            except sb.InputError as e:
                await msg.reply_text(f"⚠️ {e}")
                await self._alert_prompt(msg, step, ad["data"])
                return True
            await self._alert_next(msg, u.id, data, step.key, ad["editing"])
            return True
        if text in (sb.BTN_ALERT, sb.BTN_POST):
            if await self._guard_discard(msg, u, "alert" if text == sb.BTN_ALERT else "post"):
                return True
        if text == sb.BTN_ALERT:
            await self.alert_menu(msg, u)
            return True
        d = sb.active_draft(self.db, u.id)
        if d and d["step"] != sb.PREVIEW and text not in menu:
            if d["step"] not in sb.STEP:
                self.db.delete_draft(u.id)
                await msg.reply_text("Forma eskirgan. Menyudan qaytadan boshlang.", reply_markup=sb.main_menu())
                return True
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
            await msg.reply_text("Obuna tayyor. Yuqoridagi xulosa ostidagi «Saqlash» yoki «Bekor qilish» ni bosing. "
                                 "Xulosa ko'rinmasa, «Bekor qilish» ni bosib qaytadan boshlang.")
            return True
        if d and d["step"] == sb.PREVIEW:
            await msg.reply_text("E'lon tayyor. Ko'rinishi ostidagi tugmalardan birini bosing: yuborish, "
                                 "tahrirlash yoki bekor qilish.")
            return True
        if u.id in self.admins:
            return False       # admin: vakansiyani yopish qidiruvi
        await msg.reply_text(f"Menyudan tanlang: «{sb.BTN_ALERT}» yoki «{sb.BTN_POST}».", reply_markup=sb.main_menu())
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
        action = parts[1] if len(parts) > 1 else ""
        d = sb.active_draft(self.db, u.id)
        msg = q.message
        if d is None:
            await q.answer("Bu forma eskirgan. Qaytadan boshlang.", show_alert=True)
            await _drop_markup(q)
            return
        key = ""
        if action in ("p", "s", "e"):
            key = parts[2] if len(parts) > 2 else ""
            if key not in sb.STEP:                 # noto'g'ri kalit qoralamani buzmasin
                await q.answer()
                return
        if action in ("p", "s"):
            if d["step"] != key:
                await q.answer("Bu savolga allaqachon javob berilgan")
                return
            step = sb.STEP[key]
            choice = parts[3] if action == "p" and len(parts) > 3 else None
            try:
                data = sb.apply_answer(d["data"], step, choice=choice, skip=action == "s")
            except sb.InputError as e:
                await q.answer(str(e), show_alert=True)
                return
            await q.answer()
            label = dict(step.choices).get(choice) if action == "p" else step.skip_label
            try:
                await q.edit_message_text(f"{step.prompt}\n\n<b>➜ {html.escape(label or '', quote=False)}</b>",
                                          parse_mode=ParseMode.HTML)
            except TelegramError:
                pass
            await self._advance(msg, u.id, data, key, d["editing"])
            return
        if d["step"] != sb.PREVIEW and action in ("ok", "edit", "back", "no", "e"):
            await q.answer("Avval savollarni tugating")
            return
        if action == "ok":
            if sb.limit_reached(self.db, self.s, u.id):
                await q.answer(f"24 soat ichida {self.s.submit_daily_limit} tagacha e'lon berish mumkin",
                               show_alert=True)
                return
            vid = sb.submit(self.db, self.s, u, d["data"])
            await q.answer("Yuborildi")
            await _drop_markup(q)
            await msg.reply_text("<b>E'lon tekshiruvga yuborildi.</b>\n\nTasdiqlansa, kanalda va guruhdagi soha "
                                 f"bo'limida chiqadi, havolasini sizga yuboraman. Holatini «{sb.BTN_MINE}» da ko'rasiz.",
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
            self.db.save_draft(u.id, key, d["data"], editing=True)
            await q.answer()
            await _drop_markup(q)
            await self._prompt(msg, sb.STEP[key])
        else:
            await q.answer()

    async def on_own_callback(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        """own:wd:<vid> egasi tekshiruvdagi e'lonini qaytarib oladi."""
        q = update.callback_query
        if not q or not q.data:
            return
        parts = q.data.split(":")
        if len(parts) != 3 or not parts[2].isdigit():
            await q.answer()
            return
        vid = int(parts[2])
        if self.db.submitter_of(vid) != q.from_user.id:
            await q.answer("Bu sizning e'loningiz emas", show_alert=True)
            return
        ok = (self.db.set_vacancy_status_if(vid, "pending_moderation", "withdrawn", "egasi bekor qildi")
              or self.db.set_vacancy_status_if(vid, "approved", "withdrawn", "egasi bekor qildi"))
        await q.answer("Qaytarib olindi" if ok else "Kech qoldi: e'lon allaqachon ko'rib chiqilgan", show_alert=not ok)
        v = self.db.get_vacancy(vid)
        if ok and v is not None:
            try:
                text, kb = sb.my_item(self.db, self.s, v)
                await q.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=kb,
                                          link_preview_options=NO_PREVIEW)
            except (TelegramError, AttributeError):
                await _drop_markup(q)
            await self._strip_moderation_cards(getattr(ctx, "bot", None), v)
        else:
            await _drop_markup(q)

    async def _strip_moderation_cards(self, bot, v):
        """Egasi e'lonni qaytarib olgach, moderatorlardagi kartochkalarda tugma qolmasin."""
        if bot is None:
            return
        for chat, mid in moderation_copies(v.moderation_msg):
            try:
                await bot.edit_message_reply_markup(chat_id=chat, message_id=mid, reply_markup=None)
                await bot.send_message(chat, "Egasi e'lonni qaytarib oldi.", reply_to_message_id=mid)
            except TelegramError as e:
                log.debug("Moderatsiya nusxasi yangilanmadi (%s:%s): %s", chat, mid, e)


async def _drop_markup(q):
    try:
        await q.edit_message_reply_markup(reply_markup=None)
    except TelegramError:
        pass


def rejection_text(title: str, banned: bool, support: str) -> str:
    title = html.escape(title or "Vakansiya", quote=False)
    if banned:
        return (f"«{title}» e'loni kanalga chiqmadi.\n\nBu hisobdan e'lon yuborish cheklandi."
                + (f" Xato deb o'ylasangiz, yozing: @{support}" if support else ""))
    return (f"«{title}» e'loni kanalga chiqmadi.\n\n"
            "Odatda sabab shulardan biri: aloqa yoki lavozim aniq emas, matn vakansiya emas (reklama, xizmat "
            "taklifi), bunday e'lon allaqachon bor.\n\n"
            "Tuzatib, qaytadan yuborishingiz mumkin." + (f"\nSavol bo'lsa: @{support}" if support else ""))


async def notify_rejected(bot, db: Database, vid: int, banned: bool, support: str):
    uid = db.submitter_of(vid)
    if not uid:
        return
    f = db.vacancy_facts_of(vid)
    text = rejection_text(f.get("title") or "Vakansiya", banned, support)
    try:
        await bot.send_message(uid, text, parse_mode=ParseMode.HTML, reply_markup=ReplyKeyboardRemove() if banned else None)
    except TelegramError as e:
        log.warning("E'lon egasiga (%s) rad xabari yuborilmadi: %s", uid, e)
