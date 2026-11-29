"""hh.uz vakansiyalari (rasmiy API: https://api.hh.ru, host=hh.uz). TZ §4.2.

HeadHunter'ning hamma mamlakat saytlari bitta API'da: qaysi sayt kerakligi `host=hh.uz`,
hudud esa `area` (97 = O'zbekiston, 2759 = Toshkent) bilan beriladi.
Vakansiyalar ro'yxati token bo'lmasa 403 (captcha) qaytaradi, shuning uchun dev.hh.ru
ilovasining tokeni (client_credentials) kerak.
"""
from __future__ import annotations

import html as htmlmod
import re
from dataclasses import dataclass
from datetime import datetime, timezone

import httpx

API = "https://api.hh.ru"
HOST = "hh.uz"
SOURCE = "hh.uz"          # items.source qiymati
PER_PAGE = 100
MAX_DEPTH = 2000          # hh: page*per_page 2000 dan oshmaydi


class HHError(Exception):
    """Vaqtinchalik xato (tarmoq, 5xx): keyingi siklda qayta urinadi."""


class HHAuthError(HHError):
    """Token noto'g'ri/bekor qilingan yoki captcha so'raldi: odam aralashuvi kerak."""


class HHRateLimited(HHError):
    def __init__(self, retry_after: float = 60.0):
        super().__init__(f"hh so'rovlarni chekladi, {retry_after:.0f} s")
        self.retry_after = retry_after


@dataclass
class HHClient:
    token: str
    user_agent: str
    client: httpx.AsyncClient
    host: str = HOST

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self.token}", "HH-User-Agent": self.user_agent,
                "User-Agent": self.user_agent, "Accept": "application/json"}

    async def _get(self, path: str, params: dict | None = None) -> dict | None:
        p = {"host": self.host, **(params or {})}
        try:
            r = await self.client.get(API + path, params=p, headers=self._headers(), timeout=30)
        except httpx.HTTPError as e:
            raise HHError(f"tarmoq xatosi: {type(e).__name__}") from e
        if r.status_code == 200:
            return r.json()
        if r.status_code == 404:
            return None
        body = r.text[:300]
        if r.status_code == 429:
            ra = r.headers.get("Retry-After")
            raise HHRateLimited(float(ra) if ra and ra.isdigit() else 60.0)
        if r.status_code in (401, 403):
            raise HHAuthError(f"HTTP {r.status_code}: {_error_types(r)}")
        if r.status_code == 400 and "bad_user_agent" in body:
            raise HHAuthError("HH_USER_AGENT qabul qilinmadi (bad_user_agent)")
        if r.status_code >= 500:
            raise HHError(f"HTTP {r.status_code}")
        raise HHError(f"HTTP {r.status_code}: {body}")

    async def search(self, *, area: str, date_from: str, page: int = 0,
                     only_with_salary: bool = False) -> dict:
        params = {"area": area, "date_from": date_from, "order_by": "publication_time",
                  "per_page": PER_PAGE, "page": page}
        if only_with_salary:
            params["only_with_salary"] = "true"
        data = await self._get("/vacancies", params)
        return data or {"items": [], "pages": 0}

    async def vacancy(self, vacancy_id: str) -> dict | None:
        """To'liq vakansiya; yo'q bo'lsa (o'chirilgan) None."""
        return await self._get(f"/vacancies/{vacancy_id}")


def _error_types(r: httpx.Response) -> str:
    try:
        errs = r.json().get("errors") or []
        return ", ".join(f"{e.get('type')}:{e.get('value')}" if e.get("value") else str(e.get("type"))
                         for e in errs) or r.text[:200]
    except Exception:
        return r.text[:200]


# ---------------------------------------------------------------- yordamchilar (tarmoqsiz)

def format_date(ts: float) -> str:
    """unix -> hh date_from formati (YYYY-MM-DDThh:mm:ss+0000)."""
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+0000")


def parse_date(s: str | None) -> float | None:
    """'2026-11-28T23:00:01+0300' -> unix."""
    if not s:
        return None
    try:
        return datetime.strptime(s, "%Y-%m-%dT%H:%M:%S%z").timestamp()
    except ValueError:
        try:
            return datetime.fromisoformat(s).timestamp()
        except ValueError:
            return None


def vacancy_url(v: dict, host: str = HOST) -> str:
    """Vakansiyaning hh.uz dagi sahifasi (API host=hh.uz bilan shu domenni qaytaradi)."""
    url = v.get("alternate_url") or f"https://{host}/vacancy/{v.get('id')}"
    return re.sub(r"^https?://(?:[\w-]+\.)?hh\.ru/", f"https://{host}/", url)


_TAG = re.compile(r"<[^>]+>")
_BLOCK = re.compile(r"</?(?:p|br|li|ul|ol|div|h\d)[^>]*>", re.I)


def html_to_text(s: str | None) -> str:
    if not s:
        return ""
    s = _BLOCK.sub("\n", s)
    s = htmlmod.unescape(_TAG.sub("", s))
    lines = [re.sub(r"[ \t\u00a0]+", " ", ln).strip() for ln in s.split("\n")]
    return "\n".join(ln for ln in lines if ln)


def plain_text(v: dict) -> str:
    """Dublikat qidirish uchun matn: nom, kompaniya, tavsif (asl holicha)."""
    parts = [v.get("name") or "", (v.get("employer") or {}).get("name") or "", html_to_text(v.get("description"))]
    return "\n".join(p for p in parts if p).strip()


def salary_of(v: dict) -> dict | None:
    """salary_range (yangi) yoki salary (eski). Summa bo'lmasa None."""
    sr = v.get("salary_range") or v.get("salary")
    if not sr or not (sr.get("from") or sr.get("to")):
        return None
    return sr


def has_salary(v: dict) -> bool:
    return salary_of(v) is not None


def phone_digits(v: dict) -> list[str]:
    """Kontakt telefonlari raqam ko'rinishida (faqat hash uchun; postga chiqmaydi)."""
    out = []
    for p in ((v.get("contacts") or {}).get("phones") or []):
        d = re.sub(r"\D", "", f"{p.get('country') or ''}{p.get('city') or ''}{p.get('number') or ''}")
        if d:
            out.append(d)
    return out
