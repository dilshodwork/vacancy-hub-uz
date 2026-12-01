"""AI javobini kod bilan tekshirish (TZ §6.5). Tarmoqsiz sof funksiyalar."""
import hashlib
import re

from app.schema import Vacancy

MAX_LIST = 8

# O'zbekiston operator va shahar kodlari (milliy raqamning dastlabki 2 raqami)
UZ_CODES = {
    "20", "33", "50", "55", "77", "88", "90", "91", "93", "94", "95", "97", "98", "99",
    "61", "62", "65", "66", "67", "69", "70", "71", "72", "73", "74", "75", "76", "78", "79",
}

_SEP = r"[ \t\u00a0\-.]{0,2}"
# Telefon ko'rinishi: [+998] (XX)|XX  XXX  XX XX | XXXX
_PHONE_RE = re.compile(
    r"(?<![\d+])"
    r"(?:\+\s?998" + _SEP + r"|998" + _SEP + r")?"
    r"(?:\(\s?\d{2}\s?\)|\d{2})" + _SEP
    + r"\d{3}" + _SEP + r"(?:\d{2}" + _SEP + r"\d{2}|\d{4})"
    r"(?!\d)"
)
# Raqamdan keyin kelsa, bu oylik summasi (telefon emas)
_MONEY_AFTER_RE = re.compile(
    r"\s*(?:so['ʻ‘’`]?m|sum|сум|сўм|uzs|usd|\$|eur|€|rub|руб|₽|mln|млн|ming|тыс)",
    re.IGNORECASE,
)


def normalize_phone(raw: str) -> str | None:
    """-> "+998 90 123 45 67"; O'zbek raqami bo'lmasa None."""
    if not raw:
        return None
    digits = re.sub(r"\D", "", raw)
    if len(digits) == 12 and digits.startswith("998"):
        nat = digits[3:]
    elif len(digits) == 9:
        nat = digits
    else:
        return None
    if nat[:2] not in UZ_CODES or nat[2:] == "0000000":
        return None
    return f"+998 {nat[:2]} {nat[2:5]} {nat[5:7]} {nat[7:9]}"


def extract_phones(text: str) -> list[str]:
    """Matndagi barcha O'zbek raqamlari, normallashgan, takrorsiz."""
    res: list[str] = []
    for m in _PHONE_RE.finditer(text or ""):
        if _MONEY_AFTER_RE.match(text, m.end()):
            continue
        p = normalize_phone(m.group(0))
        if p and p not in res:
            res.append(p)
    return res


def _national(phone: str) -> str:
    return re.sub(r"\D", "", phone)[-9:]


# ---- Telegram ----
_TG_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{3,31}$")
_TG_RESERVED = {"s", "c", "joinchat", "share", "addstickers", "addemoji", "proxy", "iv", "socks", "login"}
_SOURCE_SERVICE = {"bot", "chat", "group", "admin", "reklama", "ads", "support"}


def _tg_username(raw: str) -> str | None:
    """'@name', 't.me/name', 'https://t.me/s/name' -> 'name'."""
    s = (raw or "").strip()
    s = re.sub(r"^(?:https?://)?(?:www\.)?", "", s, flags=re.IGNORECASE)
    m = re.match(r"^(?:t|telegram)\.me/(?:s/)?([A-Za-z0-9_]+)", s, re.IGNORECASE)
    if m:
        name = m.group(1)
    elif s.startswith("@"):
        name = s[1:]
    else:
        name = s
    if not _TG_NAME_RE.match(name) or name.lower() in _TG_RESERVED:
        return None
    return name


def _is_source(name: str, src: str) -> bool:
    """Manba kanalning o'zi yoki uning boti/chati/admini."""
    if not src:
        return False
    n = name.lower()
    if n == src:
        return True
    return n.startswith(src) and n[len(src):].lstrip("_") in _SOURCE_SERVICE


def _tg_in_text(name: str, text: str) -> bool:
    pat = (
        r"(?:(?<![\w.@])@" + re.escape(name)
        + r"|\b(?:t|telegram)\.me/(?:s/)?" + re.escape(name) + r")(?!\w)"
    )
    return re.search(pat, text, re.IGNORECASE) is not None


# ---- Email / havola ----
_EMAIL_RE = re.compile(r"^[\w.+-]+@[\w-]+(?:\.[\w-]+)+$")


def _link_key(u: str) -> str:
    u = u.strip().lower()
    u = re.sub(r"^(?:https?://)?(?:www\.)?", "", u)
    return u.rstrip("/")


def _clean_list(items: list[str]) -> list[str]:
    out = [x.strip() for x in items if isinstance(x, str) and x.strip()]
    return out[:MAX_LIST]


def _opt_str(s: str | None) -> str | None:
    if s is None:
        return None
    s = s.strip()
    return s or None


def _norm_for_words(text: str) -> str:
    """Kalit so'z qidirish uchun: kichik harf, kirill -> lotin, tinish belgilar bo'shliqqa."""
    from app.textnorm import to_latin
    t = to_latin((text or "").lower())
    # Ba'zi kanallar o'zbekchani turkcha harflar bilan yozadi: Toşkent, iş, öqituvçi
    for a, b in (("ş", "sh"), ("ç", "ch"), ("ğ", "g'"), ("ö", "o'"), ("ı", "i"), ("ü", "u")):
        t = t.replace(a, b)
    t = re.sub(r"[ʻʼ‘’`']", "'", t)
    return re.sub(r"[^\w'+ ]+", " ", t)


_CITY_ALIASES = {
    "toshkent": "Toshkent", "tashkent": "Toshkent", "ташкент": "Toshkent", "тошкент": "Toshkent",
    "samarqand": "Samarqand", "samarkand": "Samarqand", "самарканд": "Samarqand",
    "buxoro": "Buxoro", "bukhara": "Buxoro", "бухара": "Buxoro",
    "andijon": "Andijon", "andijan": "Andijon", "андижан": "Andijon",
    "namangan": "Namangan", "наманган": "Namangan",
    "farg'ona": "Farg'ona", "fargona": "Farg'ona", "fergana": "Farg'ona", "фергана": "Farg'ona",
    "nukus": "Nukus", "нукус": "Nukus", "urganch": "Urganch", "urgench": "Urganch", "ургенч": "Urganch",
    "qarshi": "Qarshi", "karshi": "Qarshi", "карши": "Qarshi", "termiz": "Termiz", "termez": "Termiz",
    "jizzax": "Jizzax", "jizzakh": "Jizzax", "navoiy": "Navoiy", "navoi": "Navoiy", "guliston": "Guliston",
    "xiva": "Xiva", "khiva": "Xiva", "qo'qon": "Qo'qon", "kokand": "Qo'qon",
}
_CITY_SUFFIX = re.compile(r"\s*(?:shahri|shahar|sh\.|city|г\.|город|shahr)\s*", re.I)


def normalize_city(city: str | None) -> str | None:
    """'Tashkent', 'Toshkent shahar', 'г. Ташкент' -> 'Toshkent'. Noma'lum shahar o'zgarmaydi."""
    c = _opt_str(city)
    if not c:
        return None
    c = re.sub(r"[ʻʼ‘’`]", "'", c)
    base = _CITY_SUFFIX.sub(" ", c).strip(" ,.")
    return _CITY_ALIASES.get(base.lower(), base or c)


# Bandlik va format faqat matnda aytilgan bo'lsa qoladi (AI ba'zan "odatiy" qiymat qo'yadi)
_EMPLOYMENT_WORDS = {
    "full_time": r"to.?liq (?:stavka|ish kuni|kun|bandlik)|full[ -]?time|poln\w* (?:den|zanyat|raboch)",
    "part_time": r"yarim (?:stavka|kun)|part[ -]?time|nepoln|chastichn|polstavk",
    "shift": r"smena|shift|smenn|vaxta",
    "project": r"loyiha asosida|project|freelance|frilans|proektn|razov",
    "internship": r"amaliyot|stajirovk|stajyor|stajer|intern|praktik",
}
_FORMAT_WORDS = {
    "office": r"ofis|offline|oflayn|office|on[ -]?site|onsite|v ofise",
    "remote": r"masofa|onlayn|online|remote|udal[eyo]+n|distanc|uydan",
    "hybrid": r"gibrid|hybrid",
}


def _stated(value, table: dict, norm_text: str):
    if value is None:
        return None
    key = getattr(value, "value", value)
    pat = table.get(key)
    return value if pat and re.search(pat, norm_text) else None


def _city_if_stated(city: str | None, norm_text: str) -> str | None:
    """Shahar faqat matnda (istalgan yozilishida) bo'lsa qoladi: tuman nomidan taxmin qilinmaydi."""
    if not city:
        return None
    names = {k for k, val in _CITY_ALIASES.items() if val == city} | {city.lower()}
    for name in names:
        stem = re.escape(_norm_for_words(name).strip().replace("'", ""))
        if stem and re.search(r"\b" + stem, norm_text.replace("'", "")):
            return city
    return None


def clean_vacancy(v: Vacancy, *, post_text: str, links: list[str], source_channel: str,
                  single_vacancy: bool, known_channels=()) -> Vacancy:
    """AI o'ylab topgan kontaktlarni olib tashlaydi, oylik va ro'yxatlarni tuzatadi.
    known_channels: biz kuzatadigan boshqa manba kanallar va o'z kanalimiz. Ular (va ularning
    bot/admin/chat akkauntlari) aloqa hisoblanmaydi: e'londa ko'pincha «yana ishlar: @boshqa_kanal» bo'ladi."""
    post_text = post_text or ""
    links = list(links or [])
    combined = post_text + "\n" + "\n".join(links)
    combined_low = combined.lower()
    combined_key = re.sub(r"(?:https?://)?(?:www\.)?", "", combined_low)
    src = (_tg_username(source_channel or "") or (source_channel or "").lstrip("@")).lower()
    others = {str(k).lstrip("@").lower() for k in known_channels or () if k}

    def is_channel(name: str) -> bool:
        return _is_source(name, src) or any(_is_source(name, o) for o in others)

    # Telefon: 9 raqamli milliy qism asl matn (yoki havola) raqamlarida bo'lishi shart
    digit_pools = [re.sub(r"\D", "", post_text)] + [re.sub(r"\D", "", u) for u in links]
    phones: list[str] = []
    for raw in v.phones:
        p = normalize_phone(raw) if isinstance(raw, str) else None
        if p and p not in phones and any(_national(p) in pool for pool in digit_pools):
            phones.append(p)
    if single_vacancy and not phones:
        phones = extract_phones(post_text)

    # Telegram: asl postda bo'lishi kerak, manba kanal olinmaydi
    tgs: list[str] = []
    for raw in v.telegram_contacts:
        name = _tg_username(raw) if isinstance(raw, str) else None
        if not name or is_channel(name) or not _tg_in_text(name, combined):
            continue
        if name.lower() not in {t[1:].lower() for t in tgs}:
            tgs.append("@" + name)

    # Email: asl matnda yoki havolalarda bo'lishi kerak
    emails: list[str] = []
    for raw in v.emails:
        e = raw.strip().removeprefix("mailto:") if isinstance(raw, str) else ""
        if e and _EMAIL_RE.match(e) and e.lower() in combined_low:
            if e.lower() not in {x.lower() for x in emails}:
                emails.append(e)

    # Ariza havolalari: asl matnda yoki havolalarda bo'lishi kerak
    apply_links: list[str] = []
    for raw in v.apply_links:
        u = raw.strip() if isinstance(raw, str) else ""
        key = _link_key(u)
        if not key or key not in combined_key:
            continue
        name = _tg_username(u) if re.match(r"^(?:https?://)?(?:t|telegram)\.me/", u, re.I) else None
        if name and is_channel(name):
            continue
        if not re.match(r"^https?://", u, re.IGNORECASE):
            u = "https://" + u
        if _link_key(u) not in {_link_key(x) for x in apply_links}:
            apply_links.append(u)

    # Telegram kontakt bilan bir xil t.me havolasi ariza havolasi sifatida takrorlanmasin
    tg_set = {t[1:].lower() for t in tgs}
    apply_links = [u for u in apply_links
                   if not (re.match(r"^https?://(?:t|telegram)\.me/", u, re.I)
                           and (_tg_username(u) or "").lower() in tg_set)]

    norm_text = _norm_for_words(post_text)

    # Oylik
    s_from = v.salary_from if v.salary_from is not None and v.salary_from > 0 else None
    s_to = v.salary_to if v.salary_to is not None and v.salary_to > 0 else None
    if s_from is not None and s_to is not None and s_from > s_to:
        s_from, s_to = s_to, s_from
    currency = v.salary_currency if (s_from is not None or s_to is not None) else None

    return v.model_copy(update={
        "title": (v.title or "").strip(),
        "company": _opt_str(v.company),
        "city": _city_if_stated(normalize_city(v.city), norm_text),
        "employment_type": _stated(v.employment_type, _EMPLOYMENT_WORDS, norm_text),
        "work_format": _stated(v.work_format, _FORMAT_WORDS, norm_text),
        "address": _opt_str(v.address),
        "landmark": _opt_str(v.landmark),
        "schedule": _opt_str(v.schedule),
        "experience": _opt_str(v.experience),
        "deadline": _opt_str(v.deadline),
        "salary_from": s_from,
        "salary_to": s_to,
        "salary_currency": currency,
        "requirements": _clean_list(v.requirements),
        "responsibilities": _clean_list(v.responsibilities),
        "conditions": _clean_list(v.conditions),
        "phones": phones[:MAX_LIST],
        "telegram_contacts": tgs[:MAX_LIST],
        "emails": emails[:MAX_LIST],
        "apply_links": apply_links[:MAX_LIST],
    })


def has_contact(v: Vacancy) -> bool:
    """Telefon, Telegram, email yoki ariza havolasidan kamida bittasi bormi."""
    return bool(v.phones or v.telegram_contacts or v.emails or v.apply_links)


def _sha(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def contact_hashes(v: Vacancy) -> list[str]:
    """sha256: telefon (998XXXXXXXXX), telegram (kichik harf, @siz), email (kichik harf)."""
    vals: list[str] = []
    for p in v.phones:
        n = normalize_phone(p)
        if n:
            vals.append(re.sub(r"\D", "", n))
    for t in v.telegram_contacts:
        name = _tg_username(t)
        if name:
            vals.append(name.lower())
    for e in v.emails:
        e = e.strip().lower()
        if e:
            vals.append(e)
    out: list[str] = []
    for x in vals:
        h = _sha(x)
        if h not in out:
            out.append(h)
    return out
