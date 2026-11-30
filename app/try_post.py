"""Bitta postni sinash: python -m app.try_post post.txt [--source kanal]

Postni filtr va AI'dan o'tkazib, tayyor shablonni ekranga chiqaradi.
Telegram'ga hech narsa yubormaydi. Faqat AI kaliti kerak (.env).
"""
import argparse
import asyncio
import json
import sys
from datetime import datetime

from app.config import ConfigError, load_settings
from app.llm.base import LLMError, make_client
from app.pipeline import TASHKENT
from app.prefilter import prefilter
from app.render import render_vacancy
from app.textnorm import find_urls
from app.validate import clean_vacancy, has_contact


async def try_post(text: str, source: str, show_json: bool) -> int:
    s = load_settings(need_telegram=False)
    ok, why = prefilter(text)
    if not ok:
        print(f"⛔ Oldindan filtrdan o'tmadi: {why}")
        return 1
    llm = make_client(s)
    print(f"AI: {llm.provider} / {llm.model}\n")
    try:
        ex = await llm.extract(text=text, links=[], source=source, today=datetime.now(TASHKENT).strftime("%Y-%m-%d"))
    except LLMError as e:
        print(f"❌ AI xatosi: {e}")
        return 1
    if show_json:
        print(json.dumps(ex.model_dump(mode="json"), ensure_ascii=False, indent=2), "\n")
    if ex.is_suspicious:
        print(f"⚠️ Shubhali: {ex.suspicious_reason}")
        return 0
    if not ex.is_vacancy or not ex.vacancies:
        print("ℹ️ Vakansiya emas")
        return 0
    vacs = ex.vacancies[:5]
    urls = find_urls(text)
    for i, raw in enumerate(vacs, 1):
        v = clean_vacancy(raw, post_text=text, links=[], source_channel=source, single_vacancy=len(vacs) == 1)
        print(f"===== {i}/{len(vacs)} =====")
        if s.require_contact and not has_contact(v):
            print("⛔ Aloqa ma'lumoti yo'q, joylanmaydi\n")
        print(render_vacancy(v, source_url=f"https://t.me/{source}/1", show_source=s.show_source,
                             map_provider=s.map_provider, post_urls=urls))
        print()
    return 0


def main():
    p = argparse.ArgumentParser(description="Bitta postni AI'dan o'tkazib, shablonni ko'rsatadi")
    p.add_argument("file", help="post matni yozilgan .txt fayl (yoki - stdin uchun)")
    p.add_argument("--source", default="sinov_kanal", help="manba kanal nomi")
    p.add_argument("--json", action="store_true", help="AI javobini JSON ko'rinishida ham chiqarish")
    a = p.parse_args()
    text = sys.stdin.read() if a.file == "-" else open(a.file, encoding="utf-8").read()
    try:
        sys.exit(asyncio.run(try_post(text, a.source, a.json)))
    except ConfigError as e:
        print(str(e), file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
