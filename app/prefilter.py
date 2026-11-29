"""Tekin oldindan filtr (TZ §6.2). Qasddan yumshoq: shubhali post AI'ga ketaveradi."""
import re

from app.textnorm import find_urls, normalize
from app.validate import extract_phones

MIN_TEXT_LEN = 40

# So'z boshida qidiriladigan kalit o'zaklar (normalize qilingan lotin ko'rinishda)
_KEYWORD_STEMS = [
    # o'zbekcha
    "vakansiya", "vakans", "ish", "xodim", "talab", "oylik", "maosh", "lavozim", "kerak",
    "amaliyot", "stajirovka", "stajyor", "stajor", "stajer", "rezyume", "mutaxassis",
    "yollay", "yollash",
    # ruscha (kirill -> lotin qilingan)
    "trebu", "trebo", "zarplat", "rabot", "sotrudnik", "doljnost", "oklad", "nabor",
    "priglasha", "kandidat", "obyazannost", "usloviya", "grafik", "opit", "vakansi",
    # inglizcha
    "hiring", "hire", "job", "position", "salary", "vacanc", "career", "recruit",
    "employ", "apply", "requirement", "responsibilit", "internship", "opening",
]
# Faqat butun so'z sifatida (masalan "intern" -> "internet" emas)
_KEYWORD_WORDS = ["intern", "interns", "zp", "hr", "cv"]

_KEYWORD_RE = re.compile(
    r"\b(?:" + "|".join(sorted(_KEYWORD_STEMS, key=len, reverse=True)) + r")"
    r"|\b(?:" + "|".join(_KEYWORD_WORDS) + r")\b"
)

_USERNAME_RE = re.compile(r"(?<![\w.@])@[A-Za-z][A-Za-z0-9_]{3,31}\b")
_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_TME_RE = re.compile(r"\b(?:t|telegram)\.me/[A-Za-z0-9_+/]+", re.IGNORECASE)
# Yumshoq telefon belgisi: +998 bilan boshlangan har qanday yozuv
_PHONE_HINT_RE = re.compile(r"\+\s?998")


def _has_contact(text: str) -> bool:
    """Telefon, @username, email, t.me yoki boshqa havola bormi."""
    return bool(
        extract_phones(text)
        or _PHONE_HINT_RE.search(text)
        or _USERNAME_RE.search(text)
        or _EMAIL_RE.search(text)
        or _TME_RE.search(text)
        or find_urls(text)
    )


def prefilter(text: str) -> tuple[bool, str | None]:
    """(o'tadimi, o'tmasa sababi o'zbekcha)."""
    raw = (text or "").strip()
    if len(raw) < MIN_TEXT_LEN:
        return False, f"Matn juda qisqa ({MIN_TEXT_LEN} belgidan kam)"
    if _KEYWORD_RE.search(normalize(raw)):
        return True, None
    if _has_contact(raw):
        return True, None
    return False, "Vakansiya kalit so'zi ham, kontakt ham topilmadi"
