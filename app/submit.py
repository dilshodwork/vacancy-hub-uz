"""To'g'ridan-to'g'ri e'lon: foydalanuvchi bot orqali o'z vakansiyasini joylaydi.

Oqim: /start -> "➕ Vakansiya joylash" -> savollar (STEPS) -> prevyu (kanaldagi ko'rinish) ->
"✅ Ha" -> HR moderatsiyasi (oddiy moderatsiya tugmalari) -> kanal + guruh -> egasiga xabar.
Forma holati `drafts` jadvalida turadi, bot qayta ishga tushsa ham yo'qolmaydi.
Bu modul Telegram'ga bog'liq emas (faqat tugma obyektlari): bot.py javobni shu yerga uzatadi.
"""
from __future__ import annotations

import html
import re
import time
from dataclasses import dataclass, field

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, KeyboardButton, ReplyKeyboardMarkup

from app.config import Settings
from app.db import Database
from app.render import render_vacancy
from app.schema import Vacancy
from app.textnorm import norm_company, norm_title
from app.validate import _tg_username, contact_hashes, normalize_city, normalize_phone

DIRECT_SOURCE = "direct"
DRAFT_TTL = 2 * 86400          # 2 kundan eski tugallanmagan forma unutiladi

BTN_POST = "➕ Vakansiya joylash"
BTN_MINE = "📋 Mening vakansiyalarim"
BTN_HELP = "ℹ️ Qanday ishlaydi"
BTN_CANCEL = "❌ Bekor qilish"
BTN_SKIP = "⏭ O'tkazib yuborish"
BTN_PHONE = "📱 Raqamimni yuborish"
BTN_LOCATION = "📍 Lokatsiyani yuborish"

CATEGORY_LABELS = [
    ("it", "💻 IT va dasturlash"), ("design", "🎨 Dizayn"), ("marketing", "📣 Marketing va SMM"),
    ("sales", "🛒 Savdo, mijozlar bilan ishlash"), ("finance", "📊 Moliya, buxgalteriya"), ("legal", "⚖️ Yuridik"),
    ("hr_admin", "🗂 Ofis, HR, boshqaruv"), ("education", "📚 Ta'lim"), ("medicine", "🏥 Tibbiyot, farmatsevtika"),
    ("construction", "🏗 Qurilish"), ("production", "🏭 Ishlab chiqarish"), ("logistics", "🚚 Logistika, haydovchi"),
    ("service", "🍽 Xizmat ko'rsatish"), ("other", "📦 Boshqa"),
]
LEVEL_CHOICES = [("intern", "Stajyor"), ("junior", "Junior"), ("middle", "Middle"), ("senior", "Senior"),
                 ("lead", "Lead / rahbar")]
FORMAT_CHOICES = [("office", "🏢 Ofisda"), ("remote", "🏠 Masofaviy"), ("hybrid", "🔀 Gibrid")]
EMPLOYMENT_CHOICES = [("full_time", "To'liq stavka"), ("part_time", "Yarim stavka"), ("shift", "Smenali"),
                      ("project", "Loyiha asosida"), ("internship", "Amaliyot")]
CITY_CHOICES = [(c, c) for c in ("Toshkent", "Toshkent viloyati", "Samarqand", "Buxoro", "Andijon", "Namangan",
                                 "Farg'ona", "Qashqadaryo", "Navoiy", "Xorazm")]

WELCOME = (
    "Assalomu alaykum, {name}! 👋\n"
    "<b>Vacancy Hub UZ</b> botiga xush kelibsiz.\n\n"
    "Bu bot @{channel} kanalining yordamchisi. Kanalda O'zbekiston bo'yicha ochiq vakansiyalar har kuni "
    "bir joyga yig'iladi va bir xil tartibda chiqadi: lavozim, maosh, manzil, talablar va aloqa.\n\n"
    "🔔 <b>Ish qidiryapsizmi?</b>\n"
    "O'zingiz haqida bir nechta savolga javob bering: soha, shahar, tajriba, maosh. Shunga mos yangi vakansiya "
    "chiqishi bilan uni sizga shaxsan yuboraman.\n\n"
    "➕ <b>Ish beruvchimisiz?</b>\n"
    "Kompaniyangiz vakansiyasini <b>bepul</b> joylang. Savollarga javob berasiz, men e'lonni kanal uslubida "
    "tayyorlab ko'rsataman, siz tasdiqlaysiz.\n\n"
    "Pastdagi menyudan kerakli bo'limni tanlang."
)
HOW = (
    "<b>Vakansiya qanday joylanadi</b>\n\n"
    "1. «{btn}» tugmasini bosasiz.\n"
    "2. Bot birma-bir so'raydi: lavozim, kompaniya, soha, maosh, shahar, manzil, ish sharoiti va aloqa. "
    "Majburiy bo'lmagan savollarni o'tkazib yuborish mumkin.\n"
    "3. Bot e'lon kanalda qanday ko'rinishini ko'rsatadi. Xato bo'lsa, istalgan qismini tahrirlaysiz.\n"
    "4. «✅ Ha, joylansin» ni bosasiz. E'lon qisqa tekshiruvdan keyin @{channel} kanalida va guruhdagi o'z soha "
    "bo'limida chiqadi, sizga havolasi yuboriladi.\n\n"
    "Joylash bepul. Bir kunda {limit} tagacha e'lon berish mumkin.\n"
    "Kamida bitta aloqa (telefon, Telegram yoki email) majburiy, nomzodlar sizga shu orqali yozadi."
    "{support_line}"
)


@dataclass
class Step:
    key: str
    prompt: str
    kind: str                     # text | choice | salary | city | location | list | phone | contacts
    optional: bool = True
    choices: list = field(default_factory=list)
    skip_label: str = BTN_SKIP
    max_len: int = 300
    cols: int = 2


STEPS: list[Step] = [
    Step("title", "1/16. <b>Lavozim nomi</b>\nMasalan: <i>Sotuv menejeri</i>, <i>Python dasturchi</i>, <i>Kassir</i>",
         "text", optional=False, max_len=100),
    Step("company", "2/16. <b>Kompaniya nomi</b>", "text", skip_label="⏭ Ko'rsatilmasin", max_len=100),
    Step("category", "3/16. <b>Soha</b>\nVakansiya guruhda shu bo'limga tushadi.", "choice", optional=False,
         choices=CATEGORY_LABELS),
    Step("level", "4/16. <b>Daraja</b>", "choice", choices=LEVEL_CHOICES, cols=3),
    Step("salary", "5/16. <b>Oylik maosh</b>\nMasalan: <i>6 000 000</i>, <i>5-8 mln</i>, <i>800$</i>, "
                   "<i>6 mln dan</i>", "salary", choices=[("negotiable", "🤝 Kelishiladi")],
         skip_label="⏭ Ko'rsatilmasin"),
    Step("city", "6/16. <b>Shahar</b>\nTugmadan tanlang yoki yozing.", "city", choices=CITY_CHOICES,
         skip_label="⏭ Shaharga bog'liq emas", max_len=60),
    Step("address", "7/16. <b>Manzil</b>\nKo'cha, tuman yoki mo'ljalni yozing. Yoki pastdagi tugma bilan "
                    "📍 lokatsiya yuboring.", "location", max_len=200),
    Step("work_format", "8/16. <b>Ish formati</b>", "choice", choices=FORMAT_CHOICES, cols=3),
    Step("employment_type", "9/16. <b>Bandlik</b>", "choice", choices=EMPLOYMENT_CHOICES),
    Step("schedule", "10/16. <b>Ish vaqti</b>\nMasalan: <i>Du-Ju, 9:00-18:00</i>", "text", max_len=120),
    Step("experience", "11/16. <b>Tajriba</b>\nMasalan: <i>1 yildan</i>, <i>talab qilinmaydi</i>", "text", max_len=120),
    Step("requirements", "12/16. <b>Talablar</b>\nHar birini yangi qatordan yozing.", "list"),
    Step("responsibilities", "13/16. <b>Vazifalar</b>\nHar birini yangi qatordan yozing.", "list"),
    Step("conditions", "14/16. <b>Sharoitlar</b>\nMasalan: rasmiy ishga joylashish, tushlik, bonuslar. "
                       "Har birini yangi qatordan yozing.", "list"),
    Step("phone", "15/16. <b>Telefon raqam</b>\nNomzodlar shu raqamga qo'ng'iroq qiladi. Raqamni yozing yoki "
                  "pastdagi tugmani bosing.", "phone"),
    Step("contacts", "16/16. <b>Telegram, email yoki ariza havolasi</b>\nMasalan: <i>@hr_kompaniya</i>, "
                     "<i>hr@kompaniya.uz</i>. Bir nechtasini vergul bilan yozish mumkin.", "contacts"),
]
STEP = {s.key: s for s in STEPS}
EDIT_LABELS = [("title", "Lavozim"), ("company", "Kompaniya"), ("category", "Soha"), ("level", "Daraja"),
               ("salary", "Maosh"), ("city", "Shahar"), ("address", "Manzil"), ("work_format", "Format"),
               ("employment_type", "Bandlik"), ("schedule", "Ish vaqti"), ("experience", "Tajriba"),
               ("requirements", "Talablar"), ("responsibilities", "Vazifalar"), ("conditions", "Sharoitlar"),
               ("phone", "Telefon"), ("contacts", "Telegram/email")]
PREVIEW = "preview"


class InputError(ValueError):
    pass


# ================================================================ klaviaturalar

BTN_ALERT = "🔔 Vakansiya obunasi"


def main_menu() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup([[BTN_ALERT, BTN_POST], [BTN_MINE, BTN_HELP]], resize_keyboard=True, is_persistent=True)


def form_keyboard(step: Step | None = None) -> ReplyKeyboardMarkup:
    """Pastki klaviatura: telefon/lokatsiya qadamida maxsus tugma va o'tkazish, qolganida faqat bekor qilish."""
    rows = []
    if step is not None and step.kind == "phone":
        rows += [[KeyboardButton(BTN_PHONE, request_contact=True)], [BTN_SKIP]]
    if step is not None and step.kind == "location":
        rows += [[KeyboardButton(BTN_LOCATION, request_location=True)], [BTN_SKIP]]
    rows.append([BTN_CANCEL])
    return ReplyKeyboardMarkup(rows, resize_keyboard=True, one_time_keyboard=False)


def uses_reply_keyboard(step: Step) -> bool:
    return step.kind in ("phone", "location")


def inline_for(step: Step) -> InlineKeyboardMarkup | None:
    rows, row = [], []
    for value, label in step.choices:
        row.append(InlineKeyboardButton(label, callback_data=f"sub:p:{step.key}:{value}"[:64]))
        if len(row) == step.cols:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    if step.optional:
        rows.append([InlineKeyboardButton(step.skip_label, callback_data=f"sub:s:{step.key}")])
    return InlineKeyboardMarkup(rows) if rows else None


def preview_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ Ha, joylansin", callback_data="sub:ok")],
        [InlineKeyboardButton("✏️ Tahrirlash", callback_data="sub:edit"),
         InlineKeyboardButton("❌ Yo'q", callback_data="sub:no")],
    ])


def edit_keyboard() -> InlineKeyboardMarkup:
    rows, row = [], []
    for key, label in EDIT_LABELS:
        row.append(InlineKeyboardButton(label, callback_data=f"sub:e:{key}"))
        if len(row) == 3:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([InlineKeyboardButton("⬅️ Prevyuga qaytish", callback_data="sub:back")])
    return InlineKeyboardMarkup(rows)


# ================================================================ javoblarni tushunish

_MULT = {"mln": 1_000_000, "million": 1_000_000, "млн": 1_000_000, "m": 1_000_000,
         "ming": 1_000, "k": 1_000, "тыс": 1_000, "min": 1_000}
_NUM_RE = re.compile(r"(\d+(?:[.,]\d+)?(?:[ \u00a0]\d{3})*)\s*(mln|million|млн|ming|тыс|min|k|m)?\b", re.IGNORECASE)


def parse_salary(text: str) -> dict:
    t = (text or "").lower().replace("so'm", " ").replace("сум", " ").replace("sum", " ")
    while re.search(r"(\d)[.,](\d{3})(?!\d)", t):        # 6.000.000 / 1,500 -> ming ajratuvchi
        t = re.sub(r"(\d)[.,](\d{3})(?!\d)", r"\1\2", t)
    cur = "UZS"
    if "$" in t or "usd" in t or "dollar" in t or "доллар" in t:
        cur = "USD"
    elif "€" in t or "eur" in t or "evro" in t:
        cur = "EUR"
    elif "rub" in t or "rubl" in t or "₽" in t:
        cur = "RUB"
    nums = []
    for m in _NUM_RE.finditer(t):
        raw = m.group(1).replace("\u00a0", " ")
        if re.fullmatch(r"\d{1,3}(?: \d{3})+", raw):
            val = float(raw.replace(" ", ""))
        else:
            val = float(raw.replace(" ", "").replace(",", "."))
        nums.append([val, (m.group(2) or "").lower()])
    if not nums:
        raise InputError("Maoshni raqam bilan yozing, masalan: 6 000 000 yoki 5-8 mln")
    last_mult = nums[-1][1]
    out = []
    for val, mult in nums[:2]:
        mult = mult or last_mult
        if mult:
            val *= _MULT.get(mult, 1)
        elif cur == "UZS" and val <= 200:
            val *= 1_000_000          # "5-8" so'mda = mln
        elif cur == "UZS" and val < 100_000:
            raise InputError("Summani to'liq yozing, masalan: 600 000 yoki 6 mln")
        out.append(int(round(val)))
    lo = out[0]
    hi = out[1] if len(out) > 1 else None
    if hi is None:
        if re.search(r"\b(gacha|до|up to)\b", t):
            return {"salary_from": None, "salary_to": lo, "salary_currency": cur}
        if re.search(r"\b(dan|от|from)\b", t) or t.strip().endswith("+"):
            return {"salary_from": lo, "salary_to": None, "salary_currency": cur}
        hi = lo
    if lo > hi:
        lo, hi = hi, lo
    return {"salary_from": lo, "salary_to": hi, "salary_currency": cur}


def parse_list(text: str) -> list[str]:
    items = []
    for line in re.split(r"[\n;]+", text or ""):
        line = re.sub(r"^\s*(?:[-•*▪️✅▫️·]+|\d+[.)])\s*", "", line).strip()
        if line:
            items.append(line[:200])
    if not items:
        raise InputError("Kamida bitta band yozing")
    return items[:10]


EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)


def parse_contacts(text: str) -> dict:
    t = text or ""
    emails = EMAIL_RE.findall(t)
    rest = EMAIL_RE.sub(" ", t)
    tg, links = [], []
    for u in URL_RE.findall(rest):
        name = _tg_username(u)
        if re.match(r"https?://(t|telegram)\.me/", u, re.IGNORECASE) and name:
            tg.append("@" + name)
        else:
            links.append(u.rstrip(".,)"))
    rest = URL_RE.sub(" ", rest)
    for tok in re.findall(r"(?:@|t\.me/)[A-Za-z][A-Za-z0-9_]{3,31}", rest):
        name = _tg_username(tok)
        if name:
            tg.append("@" + name)
    if not (emails or tg or links):
        raise InputError("Telegram (@username), email yoki havolani tanib bo'lmadi. Masalan: @hr_kompaniya")
    return {"telegram_contacts": list(dict.fromkeys(tg)), "emails": list(dict.fromkeys(emails)),
            "apply_links": list(dict.fromkeys(links))}


def parse_phones(text: str) -> list[str]:
    phones = []
    for part in re.split(r"[,;/\n]| va ", text or ""):
        p = normalize_phone(part)
        if p and p not in phones:
            phones.append(p)
    if not phones:
        raise InputError("Raqamni O'zbekiston formatida yozing, masalan: +998 90 123 45 67")
    return phones[:3]


# ================================================================ forma holati

def start_draft(db: Database, user_id: int, now: float | None = None):
    db.save_draft(user_id, STEPS[0].key, {}, now=now)


def active_draft(db: Database, user_id: int, now: float | None = None) -> dict | None:
    d = db.get_draft(user_id)
    if d and (now or time.time()) - d["updated_at"] > DRAFT_TTL:
        db.delete_draft(user_id)
        return None
    return d


def next_step(key: str) -> str:
    i = [s.key for s in STEPS].index(key)
    return STEPS[i + 1].key if i + 1 < len(STEPS) else PREVIEW


def apply_answer(data: dict, step: Step, *, text: str | None = None, choice: str | None = None,
                 skip: bool = False, location: tuple[float, float] | None = None,
                 contact_phone: str | None = None) -> dict:
    """Javobni data'ga yozadi. Noto'g'ri javobda InputError."""
    d = dict(data)
    k = step.key
    if skip:
        if not step.optional:
            raise InputError("Bu savol majburiy")
        for f in _fields_of(k):
            d.pop(f, None)
        return d
    if step.kind in ("choice", "salary", "city") and choice is not None:
        valid = {v for v, _ in step.choices}
        if choice not in valid:
            raise InputError("Tugmalardan birini tanlang")
        if k == "salary":
            d.update(salary_negotiable=True, salary_from=None, salary_to=None, salary_currency=None)
        else:
            d[k] = choice
        return d
    if step.kind == "choice":
        raise InputError("Pastdagi tugmalardan birini tanlang")
    if step.kind == "location" and location:
        lat, lon = location
        d["map_url"] = f"https://yandex.uz/maps/?pt={lon:.6f},{lat:.6f}&z=17&l=map"
        return d
    if step.kind == "phone" and contact_phone:
        d["phones"] = parse_phones(contact_phone)
        return d
    t = (text or "").strip()
    if not t:
        raise InputError("Javobni matn bilan yozing")
    if len(t) > max(step.max_len, 1500 if step.kind == "list" else 0):
        raise InputError(f"Juda uzun. {step.max_len} belgigacha yozing")
    if step.kind == "text":
        if k == "title" and len(t) < 3:
            raise InputError("Lavozim nomini to'liqroq yozing")
        d[k] = t
    elif step.kind == "salary":
        d.update(parse_salary(t), salary_negotiable=False)
    elif step.kind == "city":
        d["city"] = normalize_city(t) or t
    elif step.kind == "location":
        d["address"] = t
    elif step.kind == "list":
        d[k] = parse_list(t)
    elif step.kind == "phone":
        d["phones"] = parse_phones(t)
    elif step.kind == "contacts":
        d.update(parse_contacts(t))
    return d


def _fields_of(key: str) -> tuple[str, ...]:
    return {"salary": ("salary_from", "salary_to", "salary_currency", "salary_negotiable"),
            "address": ("address", "map_url"), "phone": ("phones",),
            "contacts": ("telegram_contacts", "emails", "apply_links")}.get(key, (key,))


def has_contact(d: dict) -> bool:
    return bool(d.get("phones") or d.get("telegram_contacts") or d.get("emails") or d.get("apply_links"))


def to_vacancy(d: dict) -> Vacancy:
    fields = {k: v for k, v in d.items() if k in Vacancy.model_fields and v not in (None, "", [])}
    fields.setdefault("category", "other")
    return Vacancy(**fields)


def render_preview(d: dict, s: Settings) -> str:
    v = to_vacancy(d)
    return render_vacancy(v, source_url=None, show_source=False, map_provider=s.map_provider,
                          post_urls=[d["map_url"]] if d.get("map_url") else [])


def submit(db: Database, s: Settings, user, d: dict, now: float | None = None) -> int:
    """Moderatsiya navbatiga qo'yadi. Vakansiya ID'sini qaytaradi."""
    now = now or time.time()
    v = to_vacancy(d)
    html_text = render_preview(d, s)
    uname = getattr(user, "username", None)
    plain = re.sub(r"<[^>]+>", "", html_text)
    db.add_item(source=DIRECT_SOURCE, source_key=f"direct:{user.id}:{int(now * 1000)}",
                source_url=f"tg://user?id={user.id}", text=plain, links=[], fingerprint=None)
    item_id = db.conn.execute("SELECT max(id) FROM items WHERE source=?", (DIRECT_SOURCE,)).fetchone()[0]
    db.set_item_status(item_id, "accepted", "to'g'ridan-to'g'ri e'lon", now=now)
    who = f"{user.full_name}" + (f" (@{uname})" if uname else "") + f", id {user.id}"
    data = v.model_dump(mode="json")
    vid = db.add_vacancy(item_id=item_id, data=data, html=html_text, category=v.category.value,
                         title_norm=norm_title(v.title), company_norm=norm_company(v.company),
                         contact_hashes=contact_hashes(v), status="pending_moderation",
                         reason=f"to'g'ridan-to'g'ri: {who}", now=now)
    db.update_vacancy(vid, submitter_id=user.id, now=now)
    db.delete_draft(user.id)
    return vid


def limit_reached(db: Database, s: Settings, user_id: int, now: float | None = None) -> bool:
    return db.submissions_since(user_id, (now or time.time()) - 86400) >= s.submit_daily_limit


# ================================================================ "Mening vakansiyalarim"

OWN_STATUS = {"pending_moderation": "⏳ tekshiruvda", "approved": "⏳ joylanmoqda", "published": "✅ kanalda",
              "rejected": "❌ rad etildi", "closed": "🔒 yopilgan", "withdrawn": "↩️ bekor qilingan",
              "publish_failed": "⚠️ joylanmadi"}


def my_list(db: Database, s: Settings, user_id: int) -> list[tuple[str, InlineKeyboardMarkup | None]]:
    out = []
    for v in db.user_vacancies(user_id):
        f = db.vacancy_facts_of(v.id)
        title = html.escape(f.get("title") or v.data.get("title") or "Vakansiya", quote=False)
        line = f"💼 <b>{title}</b>\nHolati: {OWN_STATUS.get(v.status, v.status)}"
        kb = None
        if v.status == "published" and v.channel_msg_id:
            line += f'\n<a href="https://t.me/{s.channel_username}/{v.channel_msg_id}">Kanalda ko\'rish</a>'
            kb = InlineKeyboardMarkup([[InlineKeyboardButton("🗑 Xodim topildi, yopish", callback_data=f"cls:do:{v.id}")]])
        elif v.status in ("pending_moderation", "approved"):
            kb = InlineKeyboardMarkup([[InlineKeyboardButton("↩️ Bekor qilish", callback_data=f"own:wd:{v.id}")]])
        out.append((line, kb))
    return out
