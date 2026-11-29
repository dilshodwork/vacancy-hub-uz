"""Bot buyruqlari va moderatsiya tugmalari (TZ §6.7)."""
import logging
import time

import httpx
from telegram import ChatMemberUpdated, LinkPreviewOptions, Update
from telegram.constants import ParseMode
from telegram.ext import (Application, CallbackQueryHandler, ChatMemberHandler, CommandHandler, ContextTypes,
                          MessageHandler, TypeHandler, filters)

from app.config import Settings
from app.db import Database
from app.publisher import apply_moderation, moderation_copies, retract_detail
from app import closing, newusers, owner, reports, sources_admin
from app.bot_public import Public, notify_rejected
from app import submit as sb

log = logging.getLogger(__name__)

ITEM_LABELS = {
    "new": "navbatda", "skipped": "filtrdan o'tmadi", "duplicate": "aynan bir xil matn",
    "not_vacancy": "vakansiya emas", "suspicious": "shubhali", "failed": "AI xatosi", "accepted": "ajratildi",
}
VAC_LABELS = {
    "pending_moderation": "moderatsiyada", "approved": "joylash navbatida", "published": "joylandi",
    "rejected": "rad etildi", "duplicate": "dublikat", "incomplete": "aloqasiz", "publish_failed": "joylanmadi",
    "reference": "maoshsiz, faqat solishtirish uchun", "archived": "hh.uz'da yopildi",
    "closed": "ish beruvchi so'rovi bilan yopildi",
}


def format_stats(st: dict) -> str:
    items, vacs = st["items"], st["vacancies"]
    lines = ["📊 <b>Oxirgi 24 soat</b>", "", f"Postlar: {sum(items.values())}"]
    lines += [f"• {ITEM_LABELS.get(k, k)}: {n}" for k, n in sorted(items.items(), key=lambda x: -x[1])]
    lines += ["", f"Vakansiyalar: {sum(vacs.values())}"]
    lines += [f"• {VAC_LABELS.get(k, k)}: {n}" for k, n in sorted(vacs.items(), key=lambda x: -x[1])]
    hh, matches = st.get("hh") or {}, st.get("hh_matches") or []
    if hh:
        lines += ["", f"Shundan hh.uz: {sum(hh.values())}"]
        lines += [f"• {VAC_LABELS.get(k, k)}: {n}" for k, n in sorted(hh.items(), key=lambda x: -x[1])]
    if matches:
        lines += ["", f"hh.uz bilan bir xil chiqqan TG postlar: {sum(n for _, n in matches)}"]
        lines += [f"• @{src}: {n}" for src, n in matches[:10]]
    return "\n".join(lines)


_IN = ("member", "administrator", "creator")


def _is_in(m) -> bool:
    return m.status in _IN or (m.status == "restricted" and getattr(m, "is_member", False))


def record_member_event(db: Database, s: Settings, cm: ChatMemberUpdated) -> str | None:
    """Kanal/guruhga qo'shilish yoki chiqishni sanaydi (kim ekanligi saqlanmaydi)."""
    chat = cm.chat
    ids = {str(chat.id), "@" + (chat.username or "").lower()}
    if s.channel_id.lower() in ids:
        where = "channel"
    elif s.group_id.lower() in ids:
        where = "group"
    else:
        return None
    was, now_in = _is_in(cm.old_chat_member), _is_in(cm.new_chat_member)
    if was == now_in:
        return None
    kind = "join" if now_in else "leave"
    db.add_member_event(where, kind)
    return kind


def build_application(s: Settings, db: Database) -> Application:
    app = Application.builder().token(s.bot_token).build()
    admins = set(s.admin_ids)

    public = Public(s, db, admins)

    async def start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        u, msg = update.effective_user, update.effective_message
        if not msg:
            return
        if u and u.id not in admins and await owner.claim(ctx.bot, db, s, u, admins):
            db.touch_user(u.id, u.first_name, u.username)
            await msg.reply_text("Menyu tayyor 👇", reply_markup=sb.main_menu())
            return
        if not u or u.id not in admins:
            await public.start(update, ctx)
            return
        db.touch_user(u.id, u.first_name, u.username)
        mode = ("moderatsiya (har vakansiyani siz tasdiqlaysiz)" if s.moderation
                else "avtomatik (foydalanuvchi o'zi yuborgan e'lonlar tasdiq bilan)")
        text = (f"Salom, {u.first_name}! Bot ishlayapti.\n\n"
                f"Rejim: {mode}\nAI: {s.llm_provider} / {s.llm_model}\n"
                f"Manbalar ({len(db.active_sources())}): " + ", ".join("@" + c for c in db.active_sources())
                + (f"\nhh.uz: yoqilgan (area {s.hh_area})" if s.hh_enabled else "")
                + "\n\n/stats: oxirgi 24 soat statistikasi"
                + "\n/daily, /weekly, /monthly: hisobotni hozir ko'rish"
                + "\n/yopish: ish beruvchi so'rovi bilan vakansiyani o'chirish"
                + "\n/manbalar: manba kanallarni ko'rish, qo'shish va o'chirish"
                + "\n/yangilar: botga yangi foydalanuvchi kelganda xabar (yoqish/o'chirish)"
                + "\n/joylash: o'zingiz vakansiya joylash (foydalanuvchilar ko'radigan forma)")
        await msg.reply_text(text, reply_markup=sb.main_menu())
        if ctx.args and ctx.args[0] == "post":
            await public.begin(msg, u)

    async def post_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        u, msg = update.effective_user, update.effective_message
        if u and msg and msg.chat.type == "private":
            db.touch_user(u.id, u.first_name, u.username)
            await public.begin(msg, u)

    async def mine_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        u, msg = update.effective_user, update.effective_message
        if u and msg and msg.chat.type == "private" and not db.is_banned(u.id):
            await public.mine(msg, u)

    pending_source: set[int] = set()     # "➕ Kanal qo'shish" bosgan adminlar

    async def private_router(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        u, msg = update.effective_user, update.effective_message
        if u and u.id not in admins and await owner.claim(ctx.bot, db, s, u, admins):
            return
        if u and msg and u.id in admins and u.id in pending_source and msg.text and not msg.text.startswith("/"):
            if msg.text.strip() == sb.BTN_CANCEL:
                pending_source.discard(u.id)
                await msg.reply_text("Bekor qilindi.", reply_markup=sb.main_menu())
                return
            pending_source.discard(u.id)
            await msg.reply_text("Tekshiryapman...")
            async with httpx.AsyncClient(follow_redirects=False) as client:
                res = await sources_admin.add_many(db, s, client, msg.text, u.full_name)
            log.info("Manba qo'shish (%s): %s", u.full_name, res.replace("\n", " | "))
            await msg.reply_text(res, link_preview_options=LinkPreviewOptions(is_disabled=True))
            await msg.reply_text(sources_admin.list_text(db, s), parse_mode=ParseMode.HTML,
                                 reply_markup=sources_admin.list_keyboard(db),
                                 link_preview_options=LinkPreviewOptions(is_disabled=True))
            return
        if not await public.on_message(update, ctx):
            await close_lookup(update, ctx)

    async def sources_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        u, msg = update.effective_user, update.effective_message
        if not u or not msg or u.id not in admins:
            return
        await msg.reply_text(sources_admin.list_text(db, s), parse_mode=ParseMode.HTML,
                             reply_markup=sources_admin.list_keyboard(db),
                             link_preview_options=LinkPreviewOptions(is_disabled=True))

    async def on_source_button(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        q = update.callback_query
        if not q or not q.data:
            return
        if q.from_user.id not in admins:
            await q.answer("Sizda ruxsat yo'q", show_alert=True)
            return
        parts = q.data.split(":", 2)
        action, name = parts[1], (parts[2] if len(parts) > 2 else "")
        note = None
        if action == "add":
            pending_source.add(q.from_user.id)
            await q.answer()
            await q.message.reply_text(sources_admin.ADD_PROMPT, parse_mode=ParseMode.HTML)
            return
        if action == "d":
            await q.answer()
            await q.edit_message_reply_markup(reply_markup=sources_admin.confirm_keyboard(name))
            return
        if action in ("p", "r"):
            db.set_source_active(name, action == "r")
            note = f"@{name} " + ("qayta yoqildi" if action == "r" else "to'xtatildi")
        elif action == "dd":
            db.remove_source(name)
            note = f"@{name} ro'yxatdan o'chirildi"
        if note:
            log.info("Manba: %s (%s)", note, q.from_user.full_name)
        await q.answer(note or "Yangilandi")
        try:
            await q.edit_message_text(sources_admin.list_text(db, s), parse_mode=ParseMode.HTML,
                                      reply_markup=sources_admin.list_keyboard(db),
                                      link_preview_options=LinkPreviewOptions(is_disabled=True))
        except Exception:   # matn o'zgarmagan bo'lsa Telegram xato beradi
            pass

    async def stats(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        u, msg = update.effective_user, update.effective_message
        if not u or not msg or u.id not in admins:
            return
        await msg.reply_text(format_stats(db.stats(time.time() - 86400)), parse_mode=ParseMode.HTML)

    async def on_button(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        q = update.callback_query
        if not q or not q.data or not q.data.startswith("mod:"):
            return
        if q.from_user.id not in admins:
            await q.answer("Sizda ruxsat yo'q", show_alert=True)
            return
        _, action, vid = q.data.split(":")
        changed, note = apply_moderation(db, int(vid), action == "ok", q.from_user.full_name)
        await q.answer(note if not changed else "Bajarildi")
        if changed and action in ("no", "ban"):
            submitter = db.submitter_of(int(vid))
            if submitter and action == "ban":
                db.set_banned(submitter)
                note += ". Foydalanuvchi bloklandi"
            await notify_rejected(ctx.bot, db, int(vid), action == "ban", s.support_username)
        try:
            await q.edit_message_reply_markup(reply_markup=None)
            m = q.message
            if m is not None and hasattr(m, "reply_text"):
                await m.reply_text(note, reply_to_message_id=m.message_id)
        except Exception as e:  # xabar eski bo'lsa ham bot to'xtamasin
            log.warning("Moderatsiya xabarini yangilab bo'lmadi: %s", e)
        # boshqa moderatorlardagi nusxalar: tugmalar olib tashlanadi, kim nima qilgani yoziladi
        v = db.get_vacancy(int(vid))
        here = (str(q.message.chat.id), q.message.message_id) if q.message else None
        for chat, mid in moderation_copies(v.moderation_msg if v else None):
            if (chat, mid) == here:
                continue
            try:
                await ctx.bot.edit_message_reply_markup(chat_id=chat, message_id=mid, reply_markup=None)
                if changed:
                    await ctx.bot.send_message(chat, note, reply_to_message_id=mid)
            except Exception as e:
                log.debug("Moderatsiya nusxasi yangilanmadi (%s:%s): %s", chat, mid, e)

    async def report_preview(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        """/daily, /weekly, /monthly: joriy davr bo'yicha oraliq hisobot (bazaga yozilmaydi)."""
        u, msg = update.effective_user, update.effective_message
        if not u or not msg or u.id not in admins:
            return
        kind = (msg.text or "").split()[0].lstrip("/").split("@")[0]
        p = reports.preview_period(kind, s)
        async with httpx.AsyncClient(follow_redirects=False) as client:
            text, _ = await reports.build(ctx.bot, db, s, p, client)
        await msg.reply_text(text, parse_mode=ParseMode.HTML, link_preview_options=LinkPreviewOptions(is_disabled=True))

    async def group_username(bot) -> str | None:
        if "group_username" not in app.bot_data:
            try:
                app.bot_data["group_username"] = (await bot.get_chat(s.group_id)).username
            except Exception as e:
                log.warning("Guruh username'ini olib bo'lmadi: %s", e)
                return None
        return app.bot_data["group_username"]

    async def close_help(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        u, msg = update.effective_user, update.effective_message
        if u and msg and u.id in admins:
            await msg.reply_text(closing.HELP)

    async def close_lookup(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        """Admin shaxsiy chatda forward, havola yoki kontakt yuborsa: vakansiyani topib kartochka ko'rsatadi."""
        u, msg = update.effective_user, update.effective_message
        if not u or not msg or u.id not in admins:
            return
        origin = msg.forward_origin
        fchat = fmid = None
        from_bot = False
        if origin is not None and origin.type == "channel":
            fchat, fmid = origin.chat.id, origin.message_id
        elif origin is not None:
            from_bot = getattr(getattr(origin, "sender_user", None), "id", None) == ctx.bot.id
        gu = await group_username(ctx.bot)
        q = closing.parse_query(msg.text or msg.caption or "", s, group_username=gu, forward_chat_id=fchat,
                                forward_msg_id=fmid, forward_from_bot=from_bot,
                                own_usernames=(ctx.bot.username or "",))
        if q.empty:
            if q.from_group_forward:
                await msg.reply_text("Guruhdagi postni forward qilganda Telegram uning raqamini bermaydi. "
                                     "Kanaldagi postni forward qiling yoki havolasini yuboring.")
            elif origin is not None:
                await msg.reply_text("Bu post bizning kanaldan emas. Vacancy Hub UZ kanalidagi postni forward qiling.")
            else:
                await msg.reply_text(closing.HELP)
            return
        found, already = closing.find(db, q)
        for v in already:
            await msg.reply_text(closing.closed_text(db, v))
        if not found:
            if not already:
                what = ", ".join(q.contacts) if q.contacts else "shu post"
                await msg.reply_text(f"Joylangan vakansiya topilmadi ({what}).\n\n" + closing.HELP)
            return
        if len(found) > 1:
            await msg.reply_text(f"{len(found)} ta vakansiya topildi. Yopiladiganini tanlang:")
        for v in found:
            text, kb = closing.card(db, s, v, gu)
            await msg.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=kb,
                                 link_preview_options=LinkPreviewOptions(is_disabled=True))

    async def on_close_button(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        q = update.callback_query
        if not q or not q.data:
            return
        _, action, vid = q.data.split(":")
        if q.from_user.id not in admins and db.submitter_of(int(vid)) != q.from_user.id:
            await q.answer("Sizda ruxsat yo'q", show_alert=True)
            return
        if action == "no":
            await q.answer("Bekor qilindi")
            await q.edit_message_reply_markup(reply_markup=None)
            return
        v = db.get_vacancy(int(vid))
        if v is None or v.status != "published":
            await q.answer("Bu vakansiya allaqachon yopilgan yoki topilmadi", show_alert=True)
            await q.edit_message_reply_markup(reply_markup=None)
            return
        await q.answer("O'chiryapman...")
        res = await retract_detail(ctx.bot, s, v)
        ok = "failed" not in res.values()
        if ok:
            db.close_vacancy(v.id, q.from_user.full_name)
            log.info("Vakansiya #%s yopildi (%s): %s", v.id, q.from_user.full_name, res)
        else:
            log.warning("Vakansiya #%s to'liq yopilmadi: %s", v.id, res)
        await q.edit_message_text(closing.result_text(db, s, v, res, ok), parse_mode=ParseMode.HTML,
                                  reply_markup=None if ok else q.message.reply_markup)

    async def on_member(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        cm = update.chat_member
        if cm is not None:
            record_member_event(db, s, cm)

    async def track_new_user(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        try:
            await newusers.track(ctx.bot, db, s, admins, update)
        except Exception:   # xabar yuborilmasa ham asosiy ishlov davom etsin
            log.exception("Yangi foydalanuvchini qayd qilib bo'lmadi")

    async def newusers_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        u, msg = update.effective_user, update.effective_message
        if not u or not msg or u.id not in admins:
            return
        on = newusers.is_on(db, s, u.id)
        await msg.reply_text(newusers.status_text(on), parse_mode=ParseMode.HTML,
                             reply_markup=newusers.toggle_keyboard(on))

    async def on_newusers_button(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        q = update.callback_query
        if not q or not q.data:
            return
        if q.from_user.id not in admins:
            await q.answer("Sizda ruxsat yo'q", show_alert=True)
            return
        on = q.data == "nu:on"
        newusers.set_on(db, s, q.from_user.id, on)
        log.info("Yangi foydalanuvchi xabari %s: %s", "yoqildi" if on else "o'chirildi", q.from_user.full_name)
        await q.answer("Yoqildi" if on else "O'chirildi")
        m = q.message
        try:
            if m is not None and (getattr(m, "text", None) or "").startswith("👤"):
                # yangi foydalanuvchi xabarining o'zi: matn qoladi, faqat tugma almashadi
                await q.edit_message_reply_markup(reply_markup=newusers.toggle_keyboard(on))
            else:
                await q.edit_message_text(newusers.status_text(on), parse_mode=ParseMode.HTML,
                                          reply_markup=newusers.toggle_keyboard(on))
        except Exception:
            pass

    # group -1: boshqa ishlovchilardan oldin, har bir shaxsiy chat update'ida yangi odamni tekshiradi
    app.add_handler(TypeHandler(Update, track_new_user), group=-1)
    app.add_handler(CommandHandler("yangilar", newusers_cmd))
    app.add_handler(CallbackQueryHandler(on_newusers_button, pattern=r"^nu:(on|off)$"))
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler(["daily", "weekly", "monthly"], report_preview))
    app.add_handler(ChatMemberHandler(on_member, ChatMemberHandler.CHAT_MEMBER))
    app.add_handler(CommandHandler("yopish", close_help))
    app.add_handler(CallbackQueryHandler(on_close_button, pattern=r"^cls:"))
    app.add_handler(CommandHandler("joylash", post_cmd))
    app.add_handler(CommandHandler("mening", mine_cmd))
    app.add_handler(CallbackQueryHandler(public.on_callback, pattern=r"^sub:"))
    app.add_handler(CallbackQueryHandler(public.on_own_callback, pattern=r"^own:"))
    app.add_handler(CallbackQueryHandler(public.on_alert_callback, pattern=r"^al:"))

    async def alert_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        u, msg = update.effective_user, update.effective_message
        if u and msg and msg.chat.type == "private" and not db.is_banned(u.id):
            db.touch_user(u.id, u.first_name, u.username)
            await public.alert_menu(msg, u)

    app.add_handler(CommandHandler("obuna", alert_cmd))
    app.add_handler(CommandHandler("manbalar", sources_cmd))
    app.add_handler(CallbackQueryHandler(on_source_button, pattern=r"^src:"))
    app.add_handler(MessageHandler(filters.ChatType.PRIVATE & ~filters.COMMAND, private_router))
    app.add_handler(CommandHandler("stats", stats))
    app.add_handler(CallbackQueryHandler(on_button, pattern=r"^mod:"))
    return app
