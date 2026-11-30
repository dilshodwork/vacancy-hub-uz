"""Matnni normallashtirish (TZ §6.3, §6.6). Tarmoqsiz sof funksiyalar."""
import hashlib
import re
import unicodedata

# O'zbek va rus kirill harflari -> lotin (kichik harflar; kattasi alohida hisoblanadi)
_CYR = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "yo",
    "ж": "j", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "x", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sh", "ъ": "'",
    "ы": "i", "ь": "", "э": "e", "ю": "yu", "я": "ya",
    # o'zbekcha maxsus harflar
    "ў": "o'", "қ": "q", "ғ": "g'", "ҳ": "h",
    # ukraincha/qozoqcha uchrashi mumkin bo'lganlar
    "і": "i", "ї": "yi", "є": "ye", "ұ": "u", "ү": "u", "ң": "ng", "ө": "o", "һ": "h",
}

_VOWELS = set("аеёиоуыэюяўaeiou")
_APOSTROPHES = "ʻʼ‘’`´ʹ′"
_APOS_RE = re.compile(f"[{_APOSTROPHES}]")
_NON_WORD_RE = re.compile(r"[^\w\s]|_")
_SPACE_RE = re.compile(r"\s+")


def to_latin(s: str) -> str:
    """O'zbek va rus kirillini lotinga o'giradi. Lotin matn o'zgarmaydi."""
    if not s:
        return ""
    out: list[str] = []
    for i, ch in enumerate(s):
        low = ch.lower()
        lat = _CYR.get(low)
        if lat is None:
            out.append(ch)
            continue
        prev = s[i - 1] if i > 0 else ""
        nxt = s[i + 1] if i + 1 < len(s) else ""
        # "е" so'z boshida yoki ъ/ь dan keyin -> "ye" (Етти -> Yetti)
        if low == "е" and (not prev.isalpha() or prev.lower() in "ъь"):
            lat = "ye"
        if ch != low and lat:
            # BUTUN KATTA so'zda hammasi katta (ШАРТ -> SHART), aks holda Sh
            all_caps = nxt.isupper() or (not nxt.isalpha() and prev.isupper())
            lat = lat.upper() if all_caps else lat[0].upper() + lat[1:]
        out.append(lat)
    return "".join(out)


def normalize(s: str) -> str:
    """Kichik harf, kirill -> lotin, emoji/tinish belgilarsiz, bitta bo'shliq."""
    if not s:
        return ""
    s = unicodedata.normalize("NFKC", s).lower()
    s = to_latin(s)
    s = _APOS_RE.sub("'", s).replace("'", "")  # o'/g' solishtirishda apostrof shart emas
    s = _NON_WORD_RE.sub(" ", s)
    return _SPACE_RE.sub(" ", s).strip()


def fingerprint(text: str) -> str | None:
    """Normallashgan matnning SHA-256 izi (hex). Normallashgandan keyin bo'sh qoladigan matn
    (faqat emoji/belgi) uchun None: sha256("") hamma bunday postlarda bir xil bo'lardi."""
    norm = normalize(text)
    if not norm:
        return None
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()


# Lavozim nomidagi shovqin so'zlar (daraja, "kerak" va h.k.)
_TITLE_NOISE = {
    "junior", "jr", "middle", "mid", "senior", "sr", "lead", "intern", "trainee",
    "stajyor", "stajor", "stajer", "stajyer", "mladshiy", "starshiy", "vedushiy",
    "vakansiya", "vacancy", "kerak", "talab", "qilinadi", "trebuetsya", "trebuyutsya",
    "hiring", "required", "urgent", "srochno", "shoshilinch",
}


def norm_title(s: str) -> str:
    """Dublikat uchun lavozim nomi: normalize + daraja va shovqin so'zlarsiz."""
    words = [w for w in normalize(s).split() if w not in _TITLE_NOISE]
    return " ".join(words)


# Kompaniya huquqiy shakli qo'shimchalari
_COMPANY_NOISE = {
    "llc", "ltd", "inc", "corp", "co", "gmbh", "plc", "jsc", "mchj", "ooo", "oao",
    "zao", "pao", "ao", "ip", "xk", "chp", "chk", "qk", "aj", "yatt", "xususiy",
    "korxona", "korxonasi", "masuliyati", "cheklangan", "jamiyati", "jamiyat",
    "aksiyadorlik", "company", "kompaniya", "kompaniyasi", "firma", "firmasi",
}


def norm_company(s: str | None) -> str:
    """Kompaniya nomi LLC/MChJ/OOO kabi qo'shimchalarsiz; None -> ""."""
    if not s:
        return ""
    words = [w for w in normalize(s).split() if w not in _COMPANY_NOISE]
    return " ".join(words)


_URL_RE = re.compile(r"https?://[^\s<>\"'«»\[\]{}]+", re.IGNORECASE)
_URL_TRAIL = ".,;:!?)»\"'"


def find_urls(text: str) -> list[str]:
    """Matndagi http(s) havolalar (takrorsiz, tartib saqlanadi)."""
    res: list[str] = []
    for m in _URL_RE.finditer(text or ""):
        url = m.group(0).rstrip(_URL_TRAIL)
        if url and url not in res and len(url) > len("https://"):
            res.append(url)
    return res
