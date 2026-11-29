"""hh.uz ilova tokenini olish va tekshirish. Token ekranga chiqmaydi.

    python -m scripts.hh_token           # .env dagi HH_CLIENT_ID/HH_CLIENT_SECRET bilan token olib, HH_TOKEN ga yozadi
    python -m scripts.hh_token --check   # HH_TOKEN bilan O'zbekiston vakansiyalari ko'rinyaptimi

Eslatma (hh qoidasi): ilova tokeni bir marta olinadi va muddatsiz. Qayta olinsa eskisi bekor
bo'ladi, 5 daqiqada bir martadan tez-tez so'rab bo'lmaydi.
"""
import os
import re
import sys

import httpx
from dotenv import load_dotenv

ENV = ".env"
API = "https://api.hh.ru"


def _ua() -> str:
    ua = (os.environ.get("HH_USER_AGENT") or "").strip()
    if "@" not in ua:
        sys.exit("HH_USER_AGENT .env da yo'q yoki email ko'rsatilmagan. Masalan: VacancyHubUZ/1.0 (siz@gmail.com)")
    return ua


def _write_env(key: str, value: str):
    text = open(ENV, encoding="utf-8").read() if os.path.exists(ENV) else ""
    line = f"{key}={value}"
    if re.search(rf"^{key}=.*$", text, flags=re.M):
        text = re.sub(rf"^{key}=.*$", lambda _: line, text, flags=re.M)
    else:
        text = text.rstrip("\n") + "\n" + line + "\n"
    with open(ENV, "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(ENV, 0o600)


def get_token():
    cid = (os.environ.get("HH_CLIENT_ID") or "").strip()
    sec = (os.environ.get("HH_CLIENT_SECRET") or "").strip()
    if not cid or not sec:
        sys.exit("HH_CLIENT_ID va HH_CLIENT_SECRET .env da bo'lishi kerak (dev.hh.ru/admin dagi ilova sahifasidan)")
    r = httpx.post(f"{API}/token", data={"grant_type": "client_credentials", "client_id": cid, "client_secret": sec},
                   headers={"HH-User-Agent": _ua(), "User-Agent": _ua()}, timeout=30)
    if r.status_code != 200:
        sys.exit(f"Token olinmadi: HTTP {r.status_code} {r.text[:300]}")
    tok = r.json().get("access_token") or ""
    if not tok:
        sys.exit("Javobda access_token yo'q")
    _write_env("HH_TOKEN", tok)
    print(f"Token olindi ({len(tok)} belgi) va .env ga HH_TOKEN qilib yozildi.")


def check():
    tok = (os.environ.get("HH_TOKEN") or "").strip()
    if not tok:
        sys.exit("HH_TOKEN yo'q")
    area = (os.environ.get("HH_AREA") or "97").strip()
    r = httpx.get(f"{API}/vacancies", params={"host": "hh.uz", "area": area, "per_page": 1, "only_with_salary": "true"},
                  headers={"Authorization": f"Bearer {tok}", "HH-User-Agent": _ua(), "User-Agent": _ua()}, timeout=30)
    print("HTTP", r.status_code)
    if r.status_code == 200:
        d = r.json()
        it = (d.get("items") or [{}])[0]
        print(f"Ishlayapti: maoshi bor vakansiyalar soni (area {area}): {d.get('found')}")
        print("Namuna:", it.get("name"), "|", (it.get("employer") or {}).get("name"), "|", it.get("alternate_url"))
    else:
        print(r.text[:300])
        sys.exit(1)


if __name__ == "__main__":
    load_dotenv(ENV, override=False)
    check() if "--check" in sys.argv else get_token()
