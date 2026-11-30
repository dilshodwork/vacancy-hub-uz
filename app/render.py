"""Vakansiyani Telegram HTML postiga aylantirish (TZ §8, CONTRACTS §C).

Shablon templates/vacancy.html.j2 faylida turadi (HR tahrirlashi uchun).
Bu modul faqat ma'lumotni tayyorlaydi, shablonni chizadi va natijani tozalaydi:
bo'sh qatorlar birlashtiriladi, uzunlik 4096 belgidan oshmaydi.
"""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote, urlparse

from jinja2 import Environment, FileSystemLoader, StrictUndefined

from app.categories import hashtag
from app.schema import EmploymentType, Level, Vacancy, WorkFormat

MAX_LEN = 4096

# Loyiha ildizi: app/render.py -> app -> ildiz
PROJECT_ROOT = Path(__file__).resolve().parent.parent
TEMPLATES_DIR = PROJECT_ROOT / "templates"
TEMPLATE_NAME = "vacancy.html.j2"

LEVEL_LABELS = {
    Level.intern: "Stajyor",
    Level.junior: "Junior",
    Level.middle: "Middle",
    Level.senior: "Senior",
    Level.lead: "Lead",
}
LEVEL_TAGS = {
    Level.intern: "#stajyor",
    Level.junior: "#junior",
    Level.middle: "#middle",
    Level.senior: "#senior",
    Level.lead: "#lead",
}
FORMAT_LABELS = {
    WorkFormat.office: "Ofisda",
    WorkFormat.remote: "Masofaviy",
    WorkFormat.hybrid: "Gibrid",
}
FORMAT_TAGS = {
    WorkFormat.office: "#ofisda",
    WorkFormat.remote: "#masofaviy",
    WorkFormat.hybrid: "#gibrid",
}
EMPLOYMENT_LABELS = {
    EmploymentType.full_time: "To'liq stavka",
    EmploymentType.part_time: "Yarim stavka",
    EmploymentType.project: "Loyiha asosida",
    EmploymentType.internship: "Amaliyot (stajirovka)",
    EmploymentType.shift: "Smenali ish",
}
# Valyuta: (belgi, summadan keyin bo'shliq kerakmi)
CURRENCY_SIGNS = {
    "UZS": ("so'm", True),
    "USD": ("$", False),
    "EUR": ("€", False),
    "RUB": ("rubl", True),
}

# Apostrof va uning turli ko'rinishlari (heshteg uchun olib tashlanadi)
_APOSTROPHES = "'`ʻʼ‘’ʹ′"


# ---------------------------------------------------------------- yordamchilar

def esc(s) -> str:
    """HTML ekranlash: & < > " ekranlanadi, apostrof (so'm) o'zgarmaydi."""
    if s is None:
        return ""
    s = str(s)
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def _clean(s: str | None) -> str | None:
    """Bo'shliqlarni kesadi; bo'sh satr -> None."""
    if s is None:
        return None
    s = str(s).strip()
    return s or None


def _clean_list(items) -> list[str]:
    return [x for x in (_clean(i) for i in (items or [])) if x]


def _enum_val(x):
    return x.value if hasattr(x, "value") else x


def _num(n: int) -> str:
    """8000000 -> '8 000 000' (oddiy bo'shliq bilan)."""
    return f"{int(n):,}".replace(",", " ")


def _utf16_len(s: str) -> int:
    """Telegram uzunlikni UTF-16 birliklarida sanaydi; emoji 2 birlik bo'lishi mumkin.
    HTML matnning o'zini sanaymiz (teglar bilan) — bu ehtiyotkor (kattaroq) baho."""
    return len(s.encode("utf-16-le")) // 2


# ---------------------------------------------------------------- oylik

def format_salary(v: Vacancy) -> str | None:
    """TZ §8.1 bo'yicha oylik ko'rinishi; ma'lumot bo'lmasa None."""
    lo, hi = v.salary_from, v.salary_to
    lo = lo if lo and lo > 0 else None
    hi = hi if hi and hi > 0 else None
    if lo and hi and lo > hi:
        lo, hi = hi, lo

    if lo is None and hi is None:
        return "Kelishiladi" if v.salary_negotiable else None

    cur = _enum_val(v.salary_currency)
    sign, spaced = CURRENCY_SIGNS.get(cur, ("", False))

    def with_cur(text: str) -> str:
        if not sign:
            return text
        return f"{text} {sign}" if spaced else f"{text}{sign}"

    if lo and hi:
        if lo == hi:
            return with_cur(_num(lo))
        return with_cur(f"{_num(lo)} – {_num(hi)}")
    if lo:
        return f"{with_cur(_num(lo))} dan"
    return f"{with_cur(_num(hi))} gacha"


# ---------------------------------------------------------------- xarita

def _parse_url(url: str):
    url = (url or "").strip()
    if not url:
        return None
    if "://" not in url:
        url = "https://" + url
    try:
        p = urlparse(url)
    except ValueError:
        return None
    if p.scheme not in ("http", "https") or not p.hostname:
        return None
    return p


def _is_map_url(url: str) -> bool:
    p = _parse_url(url)
    if p is None:
        return False
    host = p.hostname.lower()
    if host.startswith("www."):
        host = host[4:]
    path = p.path or "/"
    labels = host.split(".")

    # Google: google.com/maps (va google.<tld>/maps), maps.google.com
    if labels[0] == "google" and len(labels) >= 2 and (path == "/maps" or path.startswith("/maps/")):
        return True
    if host.startswith("maps.google."):
        return True
    # Qisqa Google havolalari
    if host == "maps.app.goo.gl":
        return True
    if host == "goo.gl" and (path == "/maps" or path.startswith("/maps/")):
        return True
    # Yandex: yandex.<tld>/maps yoki yandex.<tld>/-/ (qisqa havola)
    if labels[0] == "yandex" and len(labels) >= 2:
        if path == "/maps" or path.startswith("/maps/") or path.startswith("/-/"):
            return True
    # 2GIS: 2gis.<tld> yoki go.2gis.com kabi subdomenlar
    if "2gis" in labels:
        return True
    return False


def find_map_link(urls) -> str | None:
    """Postdagi birinchi tayyor xarita havolasi (TZ §8.1 domenlari) yoki None."""
    for u in urls or ():
        if u and _is_map_url(u):
            u = u.strip()
            return u if "://" in u else "https://" + u
    return None


def _contains_ci(haystack: str, needle: str) -> bool:
    return needle.casefold() in haystack.casefold()


def map_link(v: Vacancy, post_urls, provider: str) -> str | None:
    """Xarita havolasi: masofaviy -> yo'q; tayyor havola -> o'sha;
    aniq manzil -> qidiruv havolasi; faqat shahar yoki hech narsa -> yo'q."""
    if v.work_format == WorkFormat.remote:
        return None
    ready = find_map_link(post_urls)
    if ready:
        return ready
    address = _clean(v.address)
    if not address:
        return None
    city = _clean(v.city)
    query = address if (not city or _contains_ci(address, city)) else f"{address}, {city}"
    q = quote(query, safe="")
    if (provider or "").strip().lower() == "google":
        return f"https://www.google.com/maps/search/?api=1&query={q}"
    return f"https://yandex.uz/maps/?text={q}"


# ---------------------------------------------------------------- heshteglar

def _city_tag(city: str | None) -> str | None:
    city = _clean(city)
    if not city:
        return None
    word = re.split(r"[\s,;/()\-]+", city)[0]
    for ch in _APOSTROPHES:
        word = word.replace(ch, "")
    word = re.sub(r"[^\w]", "", word)  # heshtegda faqat harf/raqam/_
    if not word:
        return None
    return "#" + word[:1].upper() + word[1:].lower()


def hashtags(v: Vacancy) -> str:
    """Tartib: toifa, daraja, format, #amaliyot, shahar (masofaviy bo'lmasa). Takrorsiz."""
    tags: list[str | None] = [hashtag(_enum_val(v.category))]
    if v.level:
        tags.append(LEVEL_TAGS.get(v.level))
    if v.work_format:
        tags.append(FORMAT_TAGS.get(v.work_format))
    if v.employment_type == EmploymentType.internship or v.level == Level.intern:
        tags.append("#amaliyot")
    if v.work_format != WorkFormat.remote:
        tags.append(_city_tag(v.city))

    out: list[str] = []
    seen: set[str] = set()
    for t in tags:
        if t and t.casefold() not in seen:
            seen.add(t.casefold())
            out.append(t)
    return " ".join(out)


# ---------------------------------------------------------------- render

@lru_cache(maxsize=1)
def _env() -> Environment:
    env = Environment(
        loader=FileSystemLoader(str(TEMPLATES_DIR)),
        autoescape=False,  # ekranlash shablonda |esc bilan aniq qilinadi
        trim_blocks=True,
        lstrip_blocks=True,
        undefined=StrictUndefined,
        keep_trailing_newline=False,
    )
    env.filters["esc"] = esc
    return env


def _location(v: Vacancy) -> str | None:
    """'shahar, manzil'; manzilda shahar nomi bo'lsa takrorlanmaydi."""
    city, address = _clean(v.city), _clean(v.address)
    if city and address:
        return address if _contains_ci(address, city) else f"{city}, {address}"
    return address or city


def _title_level(title: str, level) -> str | None:
    """Daraja sarlavhada qavs ichida; sarlavhada allaqachon shu so'z bo'lsa takrorlanmaydi."""
    label = LEVEL_LABELS.get(level) if level else None
    if not label:
        return None
    if re.search(rf"\b{re.escape(label)}\b", title, flags=re.IGNORECASE):
        return None
    return label


def _telegram(item: str) -> str:
    """t.me/username havolasini @username ko'rinishiga keltiradi; boshqasini o'zgartirmaydi."""
    m = re.fullmatch(r"(?:https?://)?(?:www\.)?(?:t\.me|telegram\.me)/([A-Za-z][A-Za-z0-9_]{3,})/?", item)
    if m:
        return "@" + m.group(1)
    return item


def _href(url: str | None) -> str | None:
    url = _clean(url)
    if not url:
        return None
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", url) and not url.startswith(("tg:", "mailto:")):
        url = "https://" + url
    return url


def work_line(v: Vacancy) -> str | None:
    """Format va bandlik bitta qatorda: 'Ofisda · To'liq stavka'."""
    parts = [FORMAT_LABELS.get(v.work_format) if v.work_format else None,
             EMPLOYMENT_LABELS.get(v.employment_type) if v.employment_type else None]
    parts = [p for p in parts if p]
    return " · ".join(parts) if parts else None


ATTRIBUTION = "Murojaatda Vacancy Hub'dan topganingizni ayting."
APPLY_LABEL = "Ariza topshirish"
WRITE_LABEL = "Telegramda yozish"
HH_LABEL = "hh.uz'da ochish"
ALERT_LABEL = "🔔 Mos vakansiyalarga obuna bo'lish"

_USERNAME_RE = re.compile(r"@([A-Za-z][A-Za-z0-9_]{3,31})")


def _button_url(url: str | None) -> str | None:
    """Inline tugma faqat http(s) havolani oladi (tel:, mailto: emas)."""
    u = (url or "").strip()
    if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:(?!\d)", u) and not u.lower().startswith(("http://", "https://")):
        return None     # mailto:, tel:, tg: va boshqalar
    p = _parse_url(u)
    if p is None or "." not in (p.hostname or ""):
        return None
    return u if "://" in u else "https://" + u


def post_buttons(data: dict, *, bot_username: str | None = None,
                 hh_url: str | None = None) -> list[list[tuple[str, str]]]:
    """Post ostidagi tugmalar: [(matn, url)] qatorlari, har qatorda bitta (telefonda kesilmaydi).

    1) hh kartasi: hh.uz sahifasi. Aks holda birinchi ariza havolasi, bo'lmasa birinchi
       Telegram aloqasi. Faqat telefon yoki email bo'lsa ariza tugmasi yo'q.
    2) Botda obuna (?start=alert), bot nomi ma'lum bo'lsa."""
    rows: list[list[tuple[str, str]]] = []
    first: tuple[str, str] | None = None
    if hh_url:
        u = _button_url(hh_url)
        if u:
            first = (HH_LABEL, u)
    else:
        for link in _clean_list(data.get("apply_links")):
            u = _button_url(link)
            if u:
                first = (APPLY_LABEL, u)
                break
        if first is None:
            for t in _clean_list(data.get("telegram_contacts")):
                m = _USERNAME_RE.fullmatch(_telegram(t) if not t.startswith("@") else t)
                if m:
                    first = (WRITE_LABEL, f"https://t.me/{m.group(1)}")
                    break
    if first:
        rows.append([first])
    bu = (bot_username or "").strip().lstrip("@")
    if bu:
        rows.append([(ALERT_LABEL, f"https://t.me/{bu}?start=alert")])
    return rows


def _join(items: list[str]) -> str | None:
    return ", ".join(items) if items else None


def _collapse(text: str) -> str:
    """Qator oxiridagi bo'shliqlar olinadi, ketma-ket bo'sh qatorlar bittaga tushiriladi."""
    lines = [ln.rstrip() for ln in text.replace("\r\n", "\n").split("\n")]
    text = "\n".join(lines)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip("\n").strip()


def _render(ctx: dict, template: str = TEMPLATE_NAME) -> str:
    return _collapse(_env().get_template(template).render(**ctx))


HH_TEMPLATE_NAME = "hh_vacancy.html.j2"


def render_hh_card(v: Vacancy, *, url: str, salary_label: str = "Maosh", salary_note: str | None = None,
                   schedule: str | None = None, skills: list[str] | tuple = (), address: str | None = None,
                   city_names: tuple[str, ...] = ()) -> str:
    """hh.uz vakansiyasining qisqa kartasi (AI'siz). Ko'nikmalar ko'pi bilan 8 ta, asl holicha.
    city_names: shaharning boshqa yozilishlari (hh'dagi ruscha nomi); manzilda bo'lsa shahar takrorlanmaydi."""
    city = _clean(v.city)
    addr = _clean(address)
    if city and addr:
        has_city = any(_contains_ci(addr, n) for n in (city, *city_names) if n)
        location = addr if has_city else f"{city}, {addr}"
    else:
        location = addr or city
    sk = _clean_list(list(skills or []))[:8]
    ctx = {
        "title": _clean(v.title) or "Vakansiya",
        "company": _clean(v.company),
        "salary_label": salary_label,
        "salary": format_salary(v),
        "salary_note": _clean(salary_note),
        "location": location,
        "work_line": work_line(v),
        "schedule": _clean(schedule),
        "experience": _clean(v.experience),
        "skills": ", ".join(sk) if sk else None,
        "url": url,
        "tags": hashtags(v),
    }
    text = _render(ctx, HH_TEMPLATE_NAME)
    while _utf16_len(text) > MAX_LEN and sk:
        sk = sk[:-1]
        ctx["skills"] = ", ".join(sk) if sk else None
        text = _render(ctx, HH_TEMPLATE_NAME)
    return text if _utf16_len(text) <= MAX_LEN else _safe_truncate(text, MAX_LEN)


_TOKEN_RE = re.compile(r"<[^>]*>|&[#\w]+;|[^<&]+|[<&]")


def _safe_truncate(html: str, limit: int) -> str:
    """HTML teglarini buzmasdan qisqartirish: teg va entity bo'linmaydi,
    ochiq qolgan teglar yopiladi, oxiriga '…' qo'yiladi."""
    if _utf16_len(html) <= limit:
        return html
    ell = "…"
    out: list[str] = []
    stack: list[str] = []  # ochiq teglar nomlari
    size = 0

    def closing_len() -> int:
        return sum(len(f"</{t}>") for t in stack)

    for tok in _TOKEN_RE.findall(html):
        if tok.startswith("<") and tok.endswith(">") and len(tok) > 1:
            m = re.match(r"</?\s*([a-zA-Z0-9-]+)", tok)
            name = m.group(1).lower() if m else ""
            is_close = tok.startswith("</")
            extra = _utf16_len(tok) + (0 if is_close else len(f"</{name}>"))
            if size + extra + closing_len() + len(ell) > limit:
                break
            out.append(tok)
            size += _utf16_len(tok)
            if is_close:
                if name in stack:
                    # oxirgi mos ochiq tegni yopamiz
                    idx = len(stack) - 1 - stack[::-1].index(name)
                    stack.pop(idx)
            elif name and not tok.endswith("/>"):
                stack.append(name)
            continue
        if tok.startswith("&") and tok.endswith(";"):
            if size + _utf16_len(tok) + closing_len() + len(ell) > limit:
                break
            out.append(tok)
            size += _utf16_len(tok)
            continue
        # oddiy matn: belgima-belgi sig'adiganicha
        room = limit - size - closing_len() - len(ell)
        if _utf16_len(tok) <= room:
            out.append(tok)
            size += _utf16_len(tok)
            continue
        part = []
        used = 0
        for ch in tok:
            w = _utf16_len(ch)
            if used + w > room:
                break
            part.append(ch)
            used += w
        out.append("".join(part))
        size += used
        break

    result = "".join(out).rstrip() + ell + "".join(f"</{t}>" for t in reversed(stack))
    return result


def render_vacancy(v: Vacancy, *, source_url: str | None, show_source: bool,
                   map_provider: str = "yandex", post_urls=()) -> str:
    """Telegram HTML post. Bo'sh qatorlar chiqmaydi, ketma-ket ikki bo'sh qator yo'q,
    uzunlik <= 4096 (UTF-16 birliklarida, teglar bilan birga sanaladi).

    Ariza havolalaridan faqat birinchisi chiqadi (bitta 'Ariza: havola' qatori)."""
    title = _clean(v.title) or "Vakansiya"
    phones = _clean_list(v.phones)
    telegram = [_telegram(t) for t in _clean_list(v.telegram_contacts)]
    emails = _clean_list(v.emails)
    apply_links = _clean_list(v.apply_links)

    ctx = {
        "title": title,
        "level_label": _title_level(title, v.level),
        "company": _clean(v.company),
        "salary": format_salary(v),
        "location": _location(v),
        "landmark": _clean(v.landmark),
        "map_url": map_link(v, list(post_urls or ()), map_provider),
        "work_line": work_line(v),
        "schedule": _clean(v.schedule),
        "experience": _clean(v.experience),
        "requirements": _clean_list(v.requirements),
        "responsibilities": _clean_list(v.responsibilities),
        "conditions": _clean_list(v.conditions),
        "contacts": _join(phones + telegram),
        "emails": _join(emails),
        "apply_url": _href(apply_links[0]) if apply_links else None,
        "deadline": _clean(v.deadline),
        "source_url": _clean(source_url) if show_source else None,
        "attribution": ATTRIBUTION if (phones or telegram or emails or apply_links) else None,
        "tags": hashtags(v),
    }

    text = _render(ctx)
    # Limitdan oshsa: eng uzun ro'yxatning (belgilar soni bo'yicha) oxirgi elementini olib tashlaymiz
    list_keys = ("responsibilities", "requirements", "conditions")
    while _utf16_len(text) > MAX_LEN:
        candidates = [k for k in list_keys if ctx[k]]
        if not candidates:
            break
        longest = max(candidates, key=lambda k: (sum(len(i) for i in ctx[k]), len(ctx[k])))
        ctx[longest] = ctx[longest][:-1]
        text = _render(ctx)

    if _utf16_len(text) > MAX_LEN:
        text = _safe_truncate(text, MAX_LEN)
    return text
