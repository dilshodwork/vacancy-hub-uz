"""Mazmuniy dublikat (TZ §6.6). Tarmoqsiz sof funksiyalar."""
from dataclasses import dataclass
from difflib import SequenceMatcher

from app.textnorm import normalize

HH = "hh"   # hh.uz dan kelgan nomzodning origin qiymati


@dataclass
class DedupCandidate:
    item_id: int
    title_norm: str
    company_norm: str
    contact_hashes: list[str]
    text: str                     # asl post matni (hh uchun: vakansiya tavsifi)
    origin: str = "tg"            # "tg" yoki "hh"
    url: str = ""                 # asl post yoki hh.uz vakansiya havolasi
    source: str = ""              # TG kanal nomi yoki "hh.uz"
    city: str | None = None
    status: str = ""
    multi: bool = False           # bitta postdan bir nechta vakansiya (matn bo'yicha hh bilan solishtirilmaydi)


TITLE_SIM = 0.8
COMPANY_SIM = 0.85
TEXT_JACCARD = 0.6
# TG post hh.uz tavsifini ko'chirganmi: qisqaroq matnning shuncha qismi uzunrog'ida bor
HH_CONTAINMENT = 0.5
HH_MIN_SHINGLES = 12              # juda qisqa matnlar shu usulda solishtirilmaydi (tasodifiy moslik)


def title_similarity(a: str, b: str) -> float:
    """SequenceMatcher nisbati; bittasi bo'sh bo'lsa 0."""
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()


def _shingles(text: str) -> set[tuple[str, ...]]:
    words = normalize(text).split()
    if not words:
        return set()
    if len(words) < 3:
        return {tuple(words)}
    return {tuple(words[i:i + 3]) for i in range(len(words) - 2)}


def text_jaccard(a: str, b: str) -> float:
    """Normallashgan so'z 3-gramlari bo'yicha Jaccard."""
    sa, sb = _shingles(a), _shingles(b)
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


def text_containment(a: str, b: str) -> float:
    """Qisqaroq matnning qancha qismi uzunrog'ida bor (0..1).
    Ikkalasida ham kamida HH_MIN_SHINGLES ta 3-gram bo'lmasa 0."""
    sa, sb = _shingles(a), _shingles(b)
    if len(sa) < HH_MIN_SHINGLES or len(sb) < HH_MIN_SHINGLES:
        return 0.0
    return len(sa & sb) / min(len(sa), len(sb))


def _title_and_more(new: DedupCandidate, e: DedupCandidate, new_hashes: set[str]) -> bool:
    if title_similarity(new.title_norm, e.title_norm) < TITLE_SIM:
        return False
    if new_hashes & set(e.contact_hashes):
        return True
    if (new.company_norm and e.company_norm
            and SequenceMatcher(None, new.company_norm, e.company_norm).ratio() >= COMPANY_SIM):
        return True
    return text_jaccard(new.text, e.text) >= TEXT_JACCARD


def find_duplicate(new: DedupCandidate, existing: list[DedupCandidate]) -> DedupCandidate | None:
    """Birinchi mos kelgan nomzod, bo'lmasa None.

    TG-TG: lavozim o'xshash VA (umumiy kontakt | kompaniya o'xshash | matn o'xshash).
    TG-hh: tavsif ko'chirilgan bo'lsa (containment) ham dublikat. AI TG lavozimini o'zbekchaga
      o'girishi mumkin, shuning uchun bu yerda faqat lavozim nomiga tayanib bo'lmaydi.
    hh-hh: TG-TG qoidasi, lekin shahar boshqa bo'lsa dublikat emas (bitta kompaniya bir
      lavozimni bir nechta shaharga alohida joylaydi).
    """
    new_hashes = set(new.contact_hashes)
    for e in existing:
        if e.item_id == new.item_id:
            continue  # bitta postdagi lavozimlar
        both_hh = new.origin == HH and e.origin == HH
        cross = (new.origin == HH) != (e.origin == HH)
        if both_hh and new.city and e.city and new.city != e.city:
            continue
        if cross and not (new.multi or e.multi) and text_containment(new.text, e.text) >= HH_CONTAINMENT:
            return e
        if _title_and_more(new, e, new_hashes):
            return e
    return None


def is_duplicate(new: DedupCandidate, existing: list[DedupCandidate]) -> bool:
    """Lavozim o'xshash VA (umumiy kontakt | kompaniya o'xshash | matn o'xshash)."""
    return find_duplicate(new, existing) is not None
