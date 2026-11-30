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
BTN_MINE = "📋 Vakansiyalarim"
BTN_HELP = "❓ Yordam"
BTN_ALERT = "🔔 Ish qidiryapman"
BTN_CANCEL = "❌ Bekor qilish"
BTN_SKIP = "⏭ O'tkazib yuborish"
BTN_PHONE = "📱 Raqamimni yuborish"
BTN_LOCATION = "📍 Lokatsiyani yuborish"

# Telefonlarda eski pastki klaviatura turibdi: eski yozuvlar ham o'sha tugmalar sifatida qabul qilinadi.
LEGACY_BUTTONS = {
    "🔔 Vakansiya obunasi": BTN_ALERT,
    "📋 Mening vakansiyalarim": BTN_MINE,
    "ℹ️ Qanday ishlaydi": BTN_HELP,
}


def canon_button(text: str) -> str:
    """Eski menyu yozuvini yangisiga aylantiradi, boshqa matnni o'zgartirmaydi."""
    return LEGACY_BUTTONS.get(text, text)


# Tugmada emoji + qisqa nom (ikkitadan qatorda sig'sin), xulosada to'liq nom.
CATEGORY_LABELS = [
    ("it", "💻 IT"), ("design", "🎨 Dizayn"), ("marketing", "📣 Marketing"),
    ("sales", "🛒 Savdo"), ("finance", "📊 Moliya"), ("legal", "⚖️ Yuridik"),
    ("hr_admin", "🗂 Ofis, HR"), ("education", "📚 Ta'lim"), ("medicine", "🏥 Tibbiyot"),
    ("construction", "🏗 Qurilish"), ("production", "🏭 Ishlab chiqarish"), ("logistics", "🚚 Logistika"),
    ("service", "🍽 Xizmat"), ("other", "📦 Boshqa"),
]
CATEGORY_NAMES = {
    "it": "IT va dasturlash", "design": "Dizayn", "marketing": "Marketing va SMM",
    "sales": "Savdo, mijozlar bilan ishlash", "finance": "Moliya, buxgalteriya", "legal": "Yuridik",
    "hr_admin": "Ofis, HR, boshqaruv", "education": "Ta'lim", "medicine": "Tibbiyot, farmatsevtika",
    "construction": "Qurilish", "production": "Ishlab chiqarish", "logistics": "Logistika, haydovchi",
    "service": "Xizmat ko'rsatish", "other": "Boshqa",
}
LEVEL_CHOICES = [("intern", "Stajyor"), ("junior", "Junior"), ("middle", "Middle"), ("senior", "Senior"),
                 ("lead", "Lead")]
FORMAT_CHOICES = [("office", "🏢 Ofisda"), ("remote", "🏠 Masofaviy"), ("hybrid", "🔀 Gibrid")]


def plain_label(label: str) -> str:
    """«🏠 Masofaviy» -> «Masofaviy» (tanlanganda emoji o'rniga ✅ qo'yiladi: tugmada bitta belgi)."""
    head, _, tail = label.partition(" ")
    return tail if tail and not any(ch.isalnum() for ch in head) else label
EMPLOYMENT_CHOICES = [("full_time", "To'liq stavka"), ("part_time", "Yarim stavka"), ("shift", "Smenali"),
                      ("project", "Loyiha asosida"), ("internship", "Amaliyot")]
CITY_CHOICES = [(c, c) for c in ("Toshkent", "Toshkent viloyati", "Samarqand", "Buxoro", "Andijon", "Namangan",
                                 "Farg'ona", "Qashqadaryo", "Navoiy", "Xorazm")]

WELCOME = (
    "Assalomu alaykum, {name}.\n\n"
    "@{channel} Telegram kanallaridagi ochiq vakansiyalarni bir joyga yig'adi, asosan Toshkent bo'yicha. "
    "Har bir postda aloqa bo'ladi.\n\n"
    "🔔 Ish qidirsangiz: mos vakansiya chiqqanda sizga yuboraman.\n"
    "➕ Xodim kerak bo'lsa: e'loningizni bepul joylang."
)
HOW = (
    "<b>Qanday ishlaydi</b>\n\n"
    "<b>Ish qidiryapsizmi?</b>\n"
    "«{alert}» ni bosing va 7 ta savolga javob bering: soha, shahar, daraja, maosh. Mos vakansiya kanalga "
    "chiqsa, uni shu chatga yuboraman. Kuniga {cap} tagacha, obunani istalgan payt to'xtatasiz.\n\n"
    "<b>Xodim kerakmi?</b>\n"
    "«{btn}» ni bosing. {n} ta savol bor, lekin faqat lavozim, soha va aloqa majburiy, qolganini "
    "o'tkazib yuborish mumkin. Oxirida e'lon qanday ko'rinishini ko'rasiz. Tekshiruvdan keyin u "
    "@{channel} kanalida va guruhdagi soha bo'limida chiqadi, havolasini sizga yuboraman.\n\n"
    "Joylash bepul. 24 soat ichida {limit} tagacha e'lon berish mumkin. "
    "Aloqa sifatida telefon, Telegram, email yoki ariza havolasidan kamida bittasi kerak."
    "{support_line}"
)


@dataclass
class Step:
    key: str
    prompt: str
    kind: str                     # text | choice | salary | city | location | list | phone | contacts
    optional: bool = True
    choices: list = field(default_factory=list)
    skip_label: str = "O'tkazib yuborish"
    max_len: int = 300
    cols: int = 2


STEPS: list[Step] = [
    Step("title", "<b>1/16 · Lavozim nomi</b>\nMasalan: <i>Sotuv menejeri</i>, <i>Python dasturchi</i>, <i>Kassir</i>",
         "text", optional=False, max_len=100),
    Step("company", "<b>2/16 · Kompaniya nomi</b> (ixtiyoriy)", "text", skip_label="Ko'rsatilmasin", max_len=100),
    Step("category", "<b>3/16 · Soha</b>\nE'lon guruhda shu bo'limga tushadi.", "choice", optional=False,
         choices=CATEGORY_LABELS),
    Step("level", "<b>4/16 · Daraja</b> (ixtiyoriy)", "choice", choices=LEVEL_CHOICES, cols=3),
    Step("salary", "<b>5/16 · Oylik maosh</b> (ixtiyoriy)\nMasalan: <i>6 000 000</i>, <i>5-8 mln</i>, <i>800$</i>, "
                   "<i>6 mln dan</i>", "salary", choices=[("negotiable", "Kelishiladi")],
         skip_label="Ko'rsatilmasin"),
    Step("city", "<b>6/16 · Shahar</b> (ixtiyoriy)\nTugmadan tanlang yoki yozing.", "city", choices=CITY_CHOICES,
         skip_label="Shaharga bog'liq emas", max_len=60),
    Step("address", "<b>7/16 · Manzil</b> (ixtiyoriy)\nKo'cha, tuman yoki mo'ljalni yozing, yoki lokatsiya "
                    "yuboring.", "location", max_len=200),
    Step("work_format", "<b>8/16 · Ish formati</b> (ixtiyoriy)", "choice", choices=FORMAT_CHOICES, cols=3),
    Step("employment_type", "<b>9/16 · Bandlik</b> (ixtiyoriy)", "choice", choices=EMPLOYMENT_CHOICES),
    Step("schedule", "<b>10/16 · Ish vaqti</b> (ixtiyoriy)\nMasalan: <i>Du-Ju, 9:00-18:00</i>", "text", max_len=120),
    Step("experience", "<b>11/16 · Tajriba</b> (ixtiyoriy)\nMasalan: <i>1 yildan</i>, <i>talab qilinmaydi</i>",
         "text", max_len=120),
    Step("requirements", "<b>12/16 · Talablar</b> (ixtiyoriy)\nHar birini yangi qatordan yozing.", "list"),
    Step("responsibilities", "<b>13/16 · Vazifalar</b> (ixtiyoriy)\nHar birini yangi qatordan yozing.", "list"),
    Step("conditions", "<b>14/16 · Sharoitlar</b> (ixtiyoriy)\nMasalan: rasmiy ishga olish, tushlik, bonus. "
                       "Har birini yangi qatordan yozing.", "list"),
    Step("phone", "<b>15/16 · Telefon raqam</b>\nRaqamni yozing yoki pastdagi tugmani bosing. "
                  "Aloqadan kamida bittasi majburiy: telefon, Telegram yoki email.", "phone"),
    Step("contacts", "<b>16/16 · Telegram, email yoki ariza havolasi</b>\nMasalan: <i>@hr_kompaniya</i>, "
                     "<i>hr@kompaniya.uz</i>. Bir nechtasini vergul bilan yozing. Telefon yozgan bo'lsangiz, "
                     "o'tkazib yuborish mumkin.", "contacts"),
]
STEP = {s.key: s for s in STEPS}
EDIT_LABELS = [("title", "Lavozim"), ("company", "Kompaniya"), ("category", "Soha"), ("level", "Daraja"),
               ("salary", "Maosh"), ("city", "Shahar"), ("address", "Manzil"), ("work_format", "Format"),
               ("employment_type", "Bandlik"), ("schedule", "Ish vaqti"), ("experience", "Tajriba"),
               ("requirements", "Talablar"), ("responsibilities", "Vazifalar"), ("conditions", "Sharoitlar"),
               ("phone", "Telefon"), ("contacts", "Telegram")]
PREVIEW = "preview"


class InputError(ValueError):
    pass


# ================================================================ klaviaturalar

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
        [InlineKeyboardButton("✅ Tekshiruvga yuborish", callback_data="sub:ok")],
        [InlineKeyboardButton("✏️ Tahrirlash", callback_data="sub:edit"),
         InlineKeyboardButton("Bekor qilish", callback_data="sub:no")],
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
    rows.append([InlineKeyboardButton("← Orqaga", callback_data="sub:back")])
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

# Bizning kanal, guruh va bot aloqa hisoblanmaydi (Public.__init__ sozlamadan to'ldiradi).
OWN_USERNAMES: set[str] = {"vacancyhub_uz", "vacancyhub_chat", "vacancyhubuzbot"}


def register_own_usernames(*names: str | None):
    for n in names:
        n = (n or "").strip().lstrip("@").lower()
        if n and not n.lstrip("-").isdigit():
            OWN_USERNAMES.add(n)


def _is_own(name: str) -> bool:
    n = name.lstrip("@").lower()
    return n in OWN_USERNAMES or n.endswith("bot")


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
    own = [x for x in tg if _is_own(x)]
    tg = [x for x in tg if not _is_own(x)]
    if own and not (emails or tg or links):
        raise InputError("Bu bizning kanal yoki bot, nomzodlar sizga u orqali yoza olmaydi. O'zingizning "
                         "Telegram username'ingizni yozing, masalan: @hr_kompaniya")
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
    who = f"{user.full_name}" + (f" (@{uname})" if uname else "") + f", id {user.id}"
    data = v.model_dump(mode="json")
    with db.transaction():   # item, vakansiya va forma o'chishi birga: yarim yozuv qolmaydi
        base_key, item_id = f"direct:{user.id}:{int(now * 1000)}", None
        for n in range(5):   # bir millisekundda ikkinchi e'lon: kalitga qo'shimcha, boshqa item'ga bog'lanmaydi
            item_id = db.add_item(source=DIRECT_SOURCE, source_key=base_key + (f":{n}" if n else ""),
                                  source_url=f"tg://user?id={user.id}", text=plain, links=[], fingerprint=None,
                                  now=now)
            if item_id is not None:
                break
        if item_id is None:
            raise RuntimeError(f"direct item yozilmadi (takroriy kalit), user {user.id}")
        db.set_item_status(item_id, "accepted", "to'g'ridan-to'g'ri e'lon", now=now)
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

OWN_STATUS = {"pending_moderation": "tekshiruvda", "approved": "joylanmoqda", "published": "kanalda",
              "rejected": "rad etildi", "closed": "yopilgan", "withdrawn": "bekor qilingan",
              "publish_failed": "joylanmadi"}


def my_item(db: Database, s: Settings, v) -> tuple[str, InlineKeyboardMarkup | None]:
    f = db.vacancy_facts_of(v.id)
    title = html.escape(f.get("title") or v.data.get("title") or "Vakansiya", quote=False)
    line = f"<b>{title}</b>\nHolati: {OWN_STATUS.get(v.status, v.status)}"
    kb = None
    if v.status == "published" and v.channel_msg_id:
        line += f'\n<a href="https://t.me/{s.channel_username}/{v.channel_msg_id}">Kanalda ko\'rish</a>'
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("Xodim topildi, yopish", callback_data=f"cls:ask:{v.id}")]])
    elif v.status in ("pending_moderation", "approved"):
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("Qaytarib olish", callback_data=f"own:wd:{v.id}")]])
    return line, kb


def my_list(db: Database, s: Settings, user_id: int) -> list[tuple[str, InlineKeyboardMarkup | None]]:
    return [my_item(db, s, v) for v in db.user_vacancies(user_id)]
