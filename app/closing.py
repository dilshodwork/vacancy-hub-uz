"""Ish beruvchi so'rovi bilan vakansiyani yopish (HR bot orqali).

HR (admin) botga quyidagilardan birini yuboradi:
  - kanaldagi vakansiya postini forward qiladi;
  - post havolasini tashlaydi (t.me/<kanal>/123, t.me/<guruh>/123, t.me/c/<id>/123);
  - ish beruvchining telefon raqami, emaili yoki @username'ini yozadi.
Bot joylangan vakansiyani topib kartochka ko'rsatadi, "O'chirish" bosilsa kanal va guruhdan
olib tashlaydi (o'chirib bo'lmasa matni "yopilgan" deb almashtiriladi) va status=closed qiladi.
Yopilgan vakansiya manbalarda qayta chiqsa, CLOSED_BLOCK_DAYS kun joylanmaydi (pipeline).
"""
from __future__ import annotations

import hashlib
import html
import re
from dataclasses import dataclass, field
from datetime import datetime

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from app.config import Settings
from app.db import Database, VacancyRow
from app.reports import MONTHS, TZ
from app.validate import _tg_username, extract_phones

LINK_RE = re.compile(r"(?:https?://)?(?:www\.)?(?:t|telegram)\.me/(?:s/)?(c/\d+|[A-Za-z][A-Za-z0-9_]{3,31})/(?:(\d+)/)?(\d+)",
                     re.IGNORECASE)
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
AT_RE = re.compile(r"(?<![\w@.])@([A-Za-z][A-Za-z0-9_]{3,31})\b")

HELP = ("Vakansiyani yopish uchun menga bittasini yuboring:\n\n"
        "1. kanaldagi vakansiya postini forward qilib\n"
        "2. yoki post havolasini (postni bosib turing, «Havolani nusxalash»)\n"
        "3. yoki ish beruvchining telefon raqamini, emailini yoki @username'ini\n\n"
        "Vakansiyani topib ko'rsataman. «O'chirish» ni bossangiz, kanal va guruhdan olib tashlayman.")

RESULT_LABELS = {
    "deleted": "o'chirildi",
    "edited": "o'chirib bo'lmadi, matni «yopilgan» deb almashtirildi",
    "missing": "allaqachon o'chirilgan ekan",
    "none": "u yerga joylanmagan edi",
    "failed": "❌ xato, «O'chirish»ni qayta bosib ko'ring",
}


@dataclass
class Query:
    channel_msg_ids: list[int] = field(default_factory=list)
    group_msg_ids: list[int] = field(default_factory=list)
    contacts: list[str] = field(default_factory=list)     # ko'rsatish uchun (raqam, email, @user)
    hashes: list[str] = field(default_factory=list)
    from_group_forward: bool = False

    @property
    def empty(self) -> bool:
        return not (self.channel_msg_ids or self.group_msg_ids or self.hashes)


def _sha(x: str) -> str:
    return hashlib.sha256(x.encode("utf-8")).hexdigest()


def _internal(chat_id: str) -> str:
    """-1001111111111 -> 1111111111 (t.me/c/ havolalaridagi ko'rinish)."""
    cid = str(chat_id)
    return cid[4:] if cid.startswith("-100") else cid.lstrip("-")


def parse_query(text: str, s: Settings, *, group_username: str | None = None,
                forward_chat_id: int | None = None, forward_msg_id: int | None = None,
                forward_from_bot: bool = False, own_usernames: tuple[str, ...] = ()) -> Query:
    q = Query()
    ch_user = (s.channel_username or "").lower()
    gr_user = (group_username or "").lower()
    if forward_chat_id is not None and forward_msg_id is not None:
        if str(forward_chat_id) == str(s.channel_id):
            q.channel_msg_ids.append(forward_msg_id)
        elif str(forward_chat_id) == str(s.group_id):
            q.group_msg_ids.append(forward_msg_id)
    elif forward_from_bot:
        q.from_group_forward = True   # guruhdagi bot postini forward qilganda Telegram xabar ID'sini bermaydi
    text = text or ""
    for m in LINK_RE.finditer(text):
        where, mid = m.group(1).lower(), int(m.group(3))
        if where in (ch_user, "c/" + _internal(s.channel_id)):
            q.channel_msg_ids.append(mid)
        elif where in (gr_user, "c/" + _internal(s.group_id)) and where:
            q.group_msg_ids.append(mid)
    rest = LINK_RE.sub(" ", text)
    for p in extract_phones(rest):
        digits = re.sub(r"\D", "", p)
        q.contacts.append(p)
        q.hashes.append(_sha(digits))
    for e in EMAIL_RE.findall(rest):
        q.contacts.append(e)
        q.hashes.append(_sha(e.lower()))
    skip = {u.lower() for u in own_usernames if u} | {ch_user, gr_user}
    for name in AT_RE.findall(EMAIL_RE.sub(" ", rest)):
        n = _tg_username("@" + name)
        if n and n.lower() not in skip:
            q.contacts.append("@" + n)
            q.hashes.append(_sha(n.lower()))
    q.hashes = list(dict.fromkeys(q.hashes))
    return q


def find(db: Database, q: Query) -> tuple[list[VacancyRow], list[VacancyRow]]:
    """(joylangan, allaqachon yopilgan) vakansiyalar."""
    found: dict[int, VacancyRow] = {}
    closed: dict[int, VacancyRow] = {}
    lookups = ([{"channel_msg_id": m} for m in q.channel_msg_ids] + [{"group_msg_id": m} for m in q.group_msg_ids]
               + [{"contact_hash": h} for h in q.hashes])
    for kw in lookups:
        for v in db.find_vacancies(**kw):
            found.setdefault(v.id, v)
        for v in db.find_vacancies(**kw, statuses=("closed",)):
            closed.setdefault(v.id, v)
    return list(found.values())[:10], [v for k, v in closed.items() if k not in found][:5]


def _when(ts: float | None) -> str:
    if not ts:
        return "noma'lum"
    d = datetime.fromtimestamp(ts, TZ)
    return f"{d.day}-{MONTHS[d.month - 1]} {d:%H:%M}"


def card(db: Database, s: Settings, v: VacancyRow, group_username: str | None) -> tuple[str, InlineKeyboardMarkup]:
    f = db.vacancy_facts_of(v.id)
    title = html.escape(f.get("title") or "Vakansiya", quote=False)
    lines = [f"💼 <b>{title}</b>"]
    if f.get("company"):
        lines.append(f"🏢 {html.escape(f['company'], quote=False)}")
    if f.get("city"):
        lines.append(f"📍 {html.escape(f['city'], quote=False)}")
    lines.append(f"📅 Joylangan: {_when(f.get('published_at'))}")
    links = []
    if v.channel_msg_id:
        links.append(f'<a href="https://t.me/{s.channel_username}/{v.channel_msg_id}">kanalda</a>')
    if v.group_msg_id:
        g = (f"https://t.me/{group_username}/{v.group_msg_id}" if group_username
             else f"https://t.me/c/{_internal(s.group_id)}/{v.group_msg_id}")
        links.append(f'<a href="{g}">guruhda</a>')
    if links:
        lines.append("🔗 Ko'rish: " + " · ".join(links))
    lines += ["", "Shu vakansiyani kanal va guruhdan o'chiraymi?"]
    kb = InlineKeyboardMarkup([[InlineKeyboardButton("🗑 O'chirish", callback_data=f"cls:do:{v.id}"),
                                InlineKeyboardButton("Bekor qilish", callback_data=f"cls:no:{v.id}")]])
    return "\n".join(lines), kb


def confirm_text(db: Database, v: VacancyRow) -> str:
    """Ish beruvchi «yopish» ni bosganda: qaytarib bo'lmasligini aytib so'raydi."""
    f = db.vacancy_facts_of(v.id)
    title = html.escape(f.get("title") or "Vakansiya", quote=False)
    return (f"<b>{title}</b>\n\nVakansiya kanal va guruhdan o'chiriladi. Buni qaytarib bo'lmaydi.\n"
            "Xodim topilganiga ishonchingiz komilmi?")


def confirm_keyboard(vid: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[InlineKeyboardButton("Ha, yopish", callback_data=f"cls:yes:{vid}"),
                                  InlineKeyboardButton("Yo'q", callback_data=f"cls:back:{vid}")]])


def result_text(db: Database, s: Settings, v: VacancyRow, res: dict[str, str], closed: bool,
                owner_view: bool = False) -> str:
    f = db.vacancy_facts_of(v.id)
    title = html.escape(f.get("title") or "Vakansiya", quote=False)
    if owner_view:
        # ish beruvchiga: «O'chirish» tugmasi ham, manba kanallar ham ko'rinmaydi, shuning uchun alohida matn
        if closed:
            return f"✅ <b>Yopildi:</b> {title}\nVakansiya kanal va guruhdan olib tashlandi."
        return (f"⚠️ <b>To'liq yopilmadi:</b> {title}\nKanal yoki guruhdan olib tashlab bo'lmadi. "
                "Pastdagi tugma bilan qayta urinib ko'ring.")
    head = f"✅ <b>Yopildi:</b> {title}" if closed else f"⚠️ <b>To'liq yopilmadi:</b> {title}"
    lines = [head, f"Kanal: {RESULT_LABELS[res.get('channel', 'none')]}",
             f"Guruh: {RESULT_LABELS[res.get('group', 'none')]}"]
    if closed:
        lines.append(f"\nManba kanallarda qayta chiqsa ham {s.closed_block_days} kun davomida joylanmaydi.")
    return "\n".join(lines)


def closed_text(db: Database, v: VacancyRow) -> str:
    f = db.vacancy_facts_of(v.id)
    title = html.escape(f.get("title") or "Vakansiya", quote=False)
    return f"ℹ️ «{title}» allaqachon yopilgan ({_when(f.get('closed_at'))})."
