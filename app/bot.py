"""Bot buyruqlari va moderatsiya tugmalari (TZ §6.7)."""
import html
import logging
import time

import httpx
from telegram import ChatMemberUpdated, InlineKeyboardButton, InlineKeyboardMarkup, LinkPreviewOptions, Update
from telegram.constants import ParseMode
from telegram.error import BadRequest, TelegramError
from telegram.ext import (Application, CallbackQueryHandler, ChatMemberHandler, CommandHandler, ContextTypes,
                          MessageHandler, TypeHandler, filters)

from app.config import Settings
from app.db import Database
from app.busy import busy
from app.publisher import apply_moderation, moderation_copies, retract_detail
from app import closing, newusers, owner, reports, sources_admin
from app.bot_public import Public, notify_rejected
from app import submit as sb

log = logging.getLogger(__name__)
NO_PREVIEW = LinkPreviewOptions(is_disabled=True)

ITEM_LABELS = {
    "new": "navbatda", "skipped": "filtrdan o'tmadi", "duplicate": "aynan bir xil matn",
    "not_vacancy": "vakansiya emas", "suspicious": "shubhali", "failed": "AI xatosi", "accepted": "ajratildi",
}
VAC_LABELS = {
    "pending_moderation": "moderatsiyada", "approved": "joylash navbatida", "published": "joylandi",
    "rejected": "rad etildi", "duplicate": "dublikat", "incomplete": "aloqasiz", "publish_failed": "joylanmadi",
    "reference": "maoshsiz, faqat solishtirish uchun", "archived": "hh.uz'da yopildi",
    "closed": "ish beruvchi so'rovi bilan yopildi", "withdrawn": "egasi bekor qildi",
}

# Telegram callback_data uchun qat'iy andozalar: boshqa ko'rinishdagi ma'lumot ishlovchiga yetib kelmaydi
PAT_MOD = r"^mod:(ok|no|ban|re):\d+$"
PAT_CLS = r"^cls:(ask|yes|do|no|back):\d+$"
PAT_OWN = r"^own:wd:\d+$"
PAT_SUB = r"^sub:(ok|edit|back|no)$|^sub:p:[a-z_]{1,24}:[^:]{1,40}$|^sub:s:[a-z_]{1,24}$|^sub:e:[a-z_]{1,24}$"
PAT_AL = (r"^al:(save|edit|back|cancel|change|pause|resume|del)$|^al:(a|d|e):[a-z_]{1,24}$"
          r"|^al:t:[a-z_]{1,24}:[^:]{1,40}$")
PAT_SRC = r"^src:(add|ls|x)$|^src:pg:\d{1,3}$|^src:(c|p|r|d|dd):[A-Za-z0-9_]{1,32}$"
PAT_MENU = r"^mn:(keep|go:(post|alert))$"
PAT_NU = r"^nu:(on|off)$"


def _age(ts: float | None, now: float | None = None) -> str:
    if not ts:
        return "noma'lum"
    d = (now or time.time()) - ts
    if d < 3600:
        return f"{max(int(d // 60), 1)} daq"
    if d < 86400:
        return f"{int(d // 3600)} soat"
    return f"{int(d // 86400)} kun"


def queue_view(db: Database, now: float | None = None, limit: int = 10) -> tuple[str, InlineKeyboardMarkup | None]:
    """/navbat: tekshiruvdagi e'lonlar va har biri uchun «Qayta yuborish» tugmasi."""
    rows = db.pending_moderation_rows(limit=limit)
    if not rows:
        return "Tekshiruvda kutayotgan e'lon yo'q.", None
    total = db.pending_moderation_count()
    lines = [f"<b>Tekshiruvda: {total} ta</b>", ""]
    kb = []
    for v in rows:
        title = html.escape(db.vacancy_facts_of(v.id).get("title") or "Vakansiya", quote=False)
        card = "kartochka yuborilgan" if v.moderation_msg else "kartochka hali yuborilmagan"
        lines.append(f"#{v.id} {title}\n{_age(v.created_at, now)} oldin, {card}")
        kb.append([InlineKeyboardButton(f"Qayta yuborish #{v.id}", callback_data=f"mod:re:{v.id}")])
    if total > len(rows):
        lines += ["", f"Eng eskilari ko'rsatildi, yana {total - len(rows)} ta bor."]
    lines += ["", "Kartochka chatdan o'chib ketgan bo'lsa, «Qayta yuborish» ni bosing."]
    return "\n".join(lines), InlineKeyboardMarkup(kb)


async def strip_cards(bot, v, note: str | None = None, skip: tuple[str, int] | None = None):
    """Moderatorlardagi kartochkalarning tugmalarini olib tashlaydi (kerak bo'lsa izoh yozadi)."""
    for chat, mid in moderation_copies(v.moderation_msg if v else None):
        if skip and (chat, mid) == skip:
            continue
        try:
            await bot.edit_message_reply_markup(chat_id=chat, message_id=mid, reply_markup=None)
            if note:
                await bot.send_message(chat, note, reply_to_message_id=mid)
        except TelegramError as e:
            log.debug("Moderatsiya nusxasi yangilanmadi (%s:%s): %s", chat, mid, e)


async def edit_or_ignore(q, text: str, kb, parse_mode=ParseMode.HTML):
    """Xabarni yangilaydi. Matn o'zgarmagan bo'lsa Telegram xato beradi: faqat shuni e'tiborsiz qoldiramiz."""
    try:
        await q.edit_message_text(text, parse_mode=parse_mode, reply_markup=kb, link_preview_options=NO_PREVIEW)
    except BadRequest as e:
        if "not modified" in str(e).lower():
            return
        raise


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


def admin_status_text(db: Database, s: Settings, name: str) -> str:
    """Admin /start: qisqa holat (manbalar soni, ro'yxati emas) va hamma buyruqlar."""
    mode = ("har bir vakansiya tasdiq bilan" if s.moderation
            else "avtomatik, faqat bot orqali kelgan e'lonlar tasdiq bilan")
    lines = [f"Assalomu alaykum, {name}. Bot ishlayapti.", "",
             f"Rejim: {mode}", f"AI: {s.llm_provider} / {s.llm_model}",
             f"Manbalar: {len(db.active_sources())} ta faol (/manbalar)"]
    if s.hh_enabled:
        lines.append(f"hh.uz: yoqilgan (area {s.hh_area})")
    waiting = db.pending_moderation_count()
    if waiting:
        lines.append(f"Tekshiruvda: {waiting} ta (/navbat)")
    lines += ["", "Buyruqlar:",
              "/navbat: tekshiruvda kutayotgan e'lonlar",
              "/stats: oxirgi 24 soat statistikasi",
              "/daily /weekly /monthly: hisobotni hozir ko'rish",
              "/manbalar: manba kanallar",
              "/yopish: vakansiyani yopish",
              "/yangilar: yangi foydalanuvchi xabari",
              "/joylash: vakansiya joylash",
              "/obuna: vakansiya obunasi",
              "/mening: mening vakansiyalarim"]
    return "\n".join(lines)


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
            await msg.reply_text("Menyu tayyor.", reply_markup=sb.main_menu())
            return
        if not u or u.id not in admins:
            await public.start(update, ctx)
            return
        db.touch_user(u.id, u.first_name, u.username)
        await msg.reply_text(admin_status_text(db, s, u.first_name or ""), reply_markup=sb.main_menu())
        if ctx.args and ctx.args[0] in ("post", "alert"):
            # kanal postidagi tugmadan kelgan admin ham oddiy foydalanuvchidek yo'naltiriladi
            if ctx.args[0] == "post":
                await public.begin(msg, u)
            else:
                await public.alert_menu(msg, u)

    async def post_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        u, msg = update.effective_user, update.effective_message
        if u and msg and msg.chat.type == "private":
            db.touch_user(u.id, u.first_name, u.username)
            if not db.is_banned(u.id) and not await public._guard_discard(msg, u, "post"):
                await public.begin(msg, u)

    async def mine_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        u, msg = update.effective_user, update.effective_message
        if u and msg and msg.chat.type == "private" and not db.is_banned(u.id):
            await public.mine(msg, u)

    pending = sources_admin.PendingAdd()     # "Kanal qo'shish" bosgan adminlar (5 daqiqa muddat bilan)

    async def private_router(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        u, msg = update.effective_user, update.effective_message
        if u and u.id not in admins and await owner.claim(ctx.bot, db, s, u, admins):
            return
        if u and msg and u.id in admins and msg.text and not msg.text.startswith("/") and pending.active(u.id):
            if msg.forward_origin is not None:       # forward qilingan post kanal nomi emas: yopish qidiruviga o'tadi
                pending.clear(u.id)
            elif sb.canon_button(msg.text.strip()) == sb.BTN_CANCEL:
                pending.clear(u.id)
                await msg.reply_text("Bekor qilindi.", reply_markup=sb.main_menu())
                return
            else:
                pending.clear(u.id)
                # t.me tekshiruvlari sekin: boshqa foydalanuvchilarni to'xtatmaslik uchun alohida vazifada
                ctx.application.create_task(sources_admin.handle_add(msg, db, s, u.full_name, msg.text),
                                            update=update)
                return
        if not await public.on_message(update, ctx):
            await close_lookup(update, ctx)

    async def sources_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        u, msg = update.effective_user, update.effective_message
        if not u or not msg or u.id not in admins:
            return
        await msg.reply_text(sources_admin.list_text(db, s), parse_mode=ParseMode.HTML,
                             reply_markup=sources_admin.list_keyboard(db), link_preview_options=NO_PREVIEW)

    async def queue_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        u, msg = update.effective_user, update.effective_message
        if not u or not msg or u.id not in admins:
            return
        text, kb = queue_view(db)
        await msg.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=kb)

    async def on_source_button(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        q = update.callback_query
        if not q or not q.data:
            return
        if q.from_user.id not in admins:
            await q.answer("Sizda ruxsat yo'q", show_alert=True)
            return
        parts = q.data.split(":", 2)
        action, arg = parts[1], (parts[2] if len(parts) > 2 else "")
        uid = q.from_user.id

        async def show_list(page: int):
            await edit_or_ignore(q, sources_admin.list_text(db, s, page=page), sources_admin.list_keyboard(db, page))

        async def show_card(name: str):
            if not db.find_source(name):
                await show_list(0)
                return
            await edit_or_ignore(q, sources_admin.card_text(db, name), sources_admin.card_keyboard(db, name))

        if action == "x":
            pending.clear(uid)
            await q.answer("Bekor qilindi")
            await q.edit_message_reply_markup(reply_markup=None)
            return
        if action == "add":
            pending.set(uid)
            await q.answer()
            await q.message.reply_text(sources_admin.ADD_PROMPT, parse_mode=ParseMode.HTML,
                                       reply_markup=sources_admin.add_cancel_keyboard())
            return
        if action in ("pg", "ls"):
            await q.answer()
            await show_list(int(arg) if arg.isdigit() else 0)
            return
        if action == "c":
            await q.answer()
            await show_card(arg)
            return
        if action == "d":
            await q.answer()
            await q.edit_message_reply_markup(reply_markup=sources_admin.confirm_keyboard(arg))
            return
        if action in ("p", "r"):
            if not db.set_source_active(arg, action == "r"):
                await q.answer("Kanal topilmadi")
                await show_list(0)
                return
            note = f"@{arg} " + ("qayta yoqildi" if action == "r" else "to'xtatildi")
            log.info("Manba: %s (%s)", note, q.from_user.full_name)
            await q.answer(note)
            await show_card(arg)
            return
        if action == "dd":
            page = sources_admin.page_of(db, arg)
            db.remove_source(arg)
            note = f"@{arg} ro'yxatdan o'chirildi"
            log.info("Manba: %s (%s)", note, q.from_user.full_name)
            await q.answer(note)
            await show_list(page)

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
        parts = q.data.split(":")
        if len(parts) != 3 or not parts[2].isdigit() or parts[1] not in ("ok", "no", "ban", "re"):
            await q.answer()
            return
        action, vid = parts[1], int(parts[2])
        if action == "re":
            await resend_card(q, ctx, vid)
            return
        changed, note = apply_moderation(db, vid, action == "ok", q.from_user.full_name)
        if not changed:
            v = db.get_vacancy(vid)
            note = ("Bu vakansiya allaqachon ko'rib chiqilgan: "
                    + (VAC_LABELS.get(v.status, v.status) if v else "topilmadi"))
        await q.answer(note if not changed else "Bajarildi")
        if changed and action in ("no", "ban"):
            async with busy(ctx.bot, q.message.chat.id if q.message else None):
                submitter = db.submitter_of(vid)
                if submitter and action == "ban":
                    db.set_banned(submitter)
                    others = db.reject_pending_by_submitter(submitter, "bloklandi")
                    note += ". Foydalanuvchi bloklandi"
                    if others:
                        note += f", yana {len(others)} ta e'lon rad etildi"
                    for other in others:
                        await strip_cards(ctx.bot, other, "Foydalanuvchi bloklandi, bu e'lon rad etildi")
                await notify_rejected(ctx.bot, db, vid, action == "ban", s.support_username)
        try:
            await q.edit_message_reply_markup(reply_markup=None)
            m = q.message
            if m is not None and hasattr(m, "reply_text"):
                await m.reply_text(note, reply_to_message_id=m.message_id)
        except TelegramError as e:  # xabar eski bo'lsa ham bot to'xtamasin
            log.warning("Moderatsiya xabarini yangilab bo'lmadi: %s", e)
        # boshqa moderatorlardagi nusxalar: tugmalar olib tashlanadi, kim nima qilgani yoziladi
        v = db.get_vacancy(vid)
        here = (str(q.message.chat.id), q.message.message_id) if q.message else None
        await strip_cards(ctx.bot, v, note if changed else None, skip=here)

    async def resend_card(q, ctx, vid: int):
        """/navbat: kartochka yo'qolgan e'lonni moderatorlarga qayta yuboradi (send_moderation_due bajaradi)."""
        v = db.get_vacancy(vid)
        if v is None or v.status != "pending_moderation":
            label = VAC_LABELS.get(v.status, v.status) if v else "topilmadi"
            await q.answer(f"Bu e'lon endi kutmayapti: {label}", show_alert=True)
            return
        await strip_cards(ctx.bot, v)                 # eski nusxalar ikkita bo'lib qolmasin
        db.reset_moderation_msg(vid)
        log.info("Moderatsiya kartochkasi qayta yuborilmoqda: #%s (%s)", vid, q.from_user.full_name)
        await q.answer("Qayta yuboriladi, bir daqiqa kuting", show_alert=True)

    async def report_preview(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        """/daily, /weekly, /monthly: joriy davr bo'yicha oraliq hisobot (bazaga yozilmaydi)."""
        u, msg = update.effective_user, update.effective_message
        if not u or not msg or u.id not in admins:
            return
        kind = (msg.text or "").split()[0].lstrip("/").split("@")[0]
        p = reports.preview_period(kind, s)
        label = {"daily": "Kunlik", "weekly": "Haftalik", "monthly": "Oylik"}.get(kind, "Oraliq")
        async with busy(ctx.bot, msg.chat_id, f"⏳ {label} hisobot tayyorlanmoqda…"):
            async with httpx.AsyncClient(follow_redirects=False) as client:
                text, _ = await reports.build(ctx.bot, db, s, p, client)
        await msg.reply_text(text, parse_mode=ParseMode.HTML, link_preview_options=NO_PREVIEW)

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
        parts = q.data.split(":")
        if len(parts) != 3 or not parts[2].isdigit():
            await q.answer()
            return
        action, vid = parts[1], int(parts[2])
        is_admin = q.from_user.id in admins
        if not is_admin and db.submitter_of(vid) != q.from_user.id:
            await q.answer("Sizda ruxsat yo'q", show_alert=True)
            return
        if action == "no":
            await q.answer("Bekor qilindi")
            await q.edit_message_reply_markup(reply_markup=None)
            return
        v = db.get_vacancy(vid)
        # ish beruvchi (admin emas) oldin tasdiqlaydi; eski xabardagi bevosita «do» ham tasdiqqa o'tadi
        owner_flow = action in ("ask", "yes", "back") or (action == "do" and not is_admin)
        if action == "back" and v is not None:
            text, kb = sb.my_item(db, s, v)
            await q.answer()
            await edit_or_ignore(q, text, kb)
            return
        if v is None or v.status != "published":
            await q.answer("Bu vakansiya allaqachon yopilgan yoki topilmadi", show_alert=True)
            await q.edit_message_reply_markup(reply_markup=None)
            return
        if action in ("ask", "do") and owner_flow:
            await q.answer()
            await edit_or_ignore(q, closing.confirm_text(db, v), closing.confirm_keyboard(vid))
            return
        await q.answer("O'chiryapman...")
        try:   # natija chiqquncha kartada jarayon ko'rinsin
            await q.edit_message_reply_markup(reply_markup=None)
        except TelegramError:
            pass
        async with busy(ctx.bot, q.message.chat.id if q.message else None, "⏳ Post kanal va guruhdan o'chirilmoqda…"):
            res = await retract_detail(ctx.bot, s, v)
        ok = "failed" not in res.values()
        changed = False
        if ok:
            changed = db.close_vacancy(v.id, q.from_user.full_name)
            log.info("Vakansiya #%s yopildi (%s): %s", v.id, q.from_user.full_name, res)
        else:
            log.warning("Vakansiya #%s to'liq yopilmadi: %s", v.id, res)
        if ok and not changed:      # ikkinchi admin bir vaqtda bosgan: birinchisi allaqachon yopgan
            text, kb = closing.closed_text(db, db.get_vacancy(vid) or v), None
        else:
            text = closing.result_text(db, s, v, res, ok, owner_view=owner_flow)
            kb = None if ok else (sb.my_item(db, s, v)[1] if owner_flow else q.message.reply_markup)
        await edit_or_ignore(q, text, kb)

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
        except BadRequest as e:
            if "not modified" not in str(e).lower():
                raise

    async def on_error(update, ctx: ContextTypes.DEFAULT_TYPE):
        """Kutilmagan xatoni yozib qo'yadi va foydalanuvchi tugma bosgan bo'lsa «aylanib turgan» tugmani to'xtatadi."""
        log.error("Ishlovchida kutilmagan xato", exc_info=ctx.error)
        if not isinstance(update, Update):
            return
        try:
            if update.callback_query is not None:
                await update.callback_query.answer("Xatolik bo'ldi. Qaytadan urinib ko'ring.", show_alert=True)
            elif update.effective_message is not None and update.effective_chat is not None \
                    and update.effective_chat.type == "private":
                await update.effective_message.reply_text("Xatolik bo'ldi. Qaytadan urinib ko'ring.")
        except TelegramError:
            pass

    async def clear_pending(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        """Har qanday buyruq yoki tugma «Kanal qo'shish» kutishini bekor qiladi (qo'shish tugmasining o'zi bundan mustasno)."""
        u = update.effective_user
        if not u:
            return
        cq, msg = update.callback_query, update.effective_message
        if cq is not None:
            if cq.data != "src:add":
                pending.clear(u.id)
        elif msg is not None and (msg.text or "").startswith("/"):
            pending.clear(u.id)

    PRIVATE = filters.ChatType.PRIVATE
    # group -2: kutilayotgan "kanal qo'shish" holatini tozalash; group -1: yangi foydalanuvchini sanash
    app.add_handler(TypeHandler(Update, clear_pending), group=-2)
    app.add_handler(TypeHandler(Update, track_new_user), group=-1)
    app.add_handler(CommandHandler("yangilar", newusers_cmd, filters=PRIVATE))
    app.add_handler(CallbackQueryHandler(on_newusers_button, pattern=PAT_NU))
    app.add_handler(CommandHandler("start", start, filters=PRIVATE))
    # hisobot oldindan ko'rish uzoq davom etadi (t.me sahifalari): boshqa foydalanuvchilarni to'xtatmasin
    app.add_handler(CommandHandler(["daily", "weekly", "monthly"], report_preview, filters=PRIVATE, block=False))
    app.add_handler(ChatMemberHandler(on_member, ChatMemberHandler.CHAT_MEMBER))
    app.add_handler(CommandHandler("yopish", close_help, filters=PRIVATE))
    app.add_handler(CallbackQueryHandler(on_close_button, pattern=PAT_CLS))
    app.add_handler(CommandHandler("joylash", post_cmd, filters=PRIVATE))
    app.add_handler(CommandHandler("mening", mine_cmd, filters=PRIVATE))
    app.add_handler(CallbackQueryHandler(public.on_callback, pattern=PAT_SUB))
    app.add_handler(CallbackQueryHandler(public.on_own_callback, pattern=PAT_OWN))
    app.add_handler(CallbackQueryHandler(public.on_alert_callback, pattern=PAT_AL))
    app.add_handler(CallbackQueryHandler(public.on_menu_callback, pattern=PAT_MENU))

    async def alert_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        u, msg = update.effective_user, update.effective_message
        if u and msg and msg.chat.type == "private" and not db.is_banned(u.id):
            db.touch_user(u.id, u.first_name, u.username)
            if not await public._guard_discard(msg, u, "alert"):
                await public.alert_menu(msg, u)

    app.add_handler(CommandHandler("obuna", alert_cmd, filters=PRIVATE))
    app.add_handler(CommandHandler("manbalar", sources_cmd, filters=PRIVATE))
    app.add_handler(CommandHandler("navbat", queue_cmd, filters=PRIVATE))
    app.add_handler(CallbackQueryHandler(on_source_button, pattern=PAT_SRC))
    app.add_handler(MessageHandler(PRIVATE & ~filters.COMMAND, private_router))
    app.add_handler(CommandHandler("stats", stats, filters=PRIVATE))
    app.add_handler(CallbackQueryHandler(on_button, pattern=PAT_MOD))
    app.add_error_handler(on_error)
    return app
