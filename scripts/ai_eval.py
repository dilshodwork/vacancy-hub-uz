"""AI aniqligi sinovi: saqlangan haqiqiy postlarni pipeline qoidalari bilan AI'dan o'tkazadi.
Telegram'ga hech narsa yubormaydi. Natija: data/samples/ai_eval_<model>.json
python -m scripts.ai_eval --n 30
"""
import argparse
import asyncio
import json
import time
from collections import defaultdict
from datetime import datetime

from app.config import load_settings
from app.llm.base import LLMError, make_client
from app.prefilter import prefilter
from app.render import render_vacancy
from app.textnorm import find_urls, fingerprint
from app.validate import clean_vacancy, has_contact


def pick(posts, n):
    seen, by_src = set(), defaultdict(list)
    for p in posts:
        fp = fingerprint(p["text"])
        if fp in seen or not prefilter(p["text"])[0]:
            continue
        seen.add(fp)
        by_src[p["source"]].append(p)
    out, i = [], 0
    while len(out) < n and any(by_src.values()):
        for src in list(by_src):
            if by_src[src] and len(out) < n:
                out.append(by_src[src].pop(i % 2 * -1))  # navbat bilan boshidan va oxiridan
        i += 1
    return out


async def main():
    a = argparse.ArgumentParser()
    a.add_argument("--n", type=int, default=30)
    a.add_argument("--file", default="data/samples/real_posts.json")
    a.add_argument("--tag", default="")
    args = a.parse_args()
    s = load_settings(need_telegram=False)
    llm = make_client(s)
    posts = pick(json.load(open(args.file, encoding="utf-8")), args.n)
    results, t0 = [], time.time()
    for k, p in enumerate(posts, 1):
        links = json.loads(p["links"]) if isinstance(p["links"], str) else p["links"]
        rec = {"url": p["source_url"], "source": p["source"], "text": p["text"], "links": links}
        try:
            ex = await llm.extract(text=p["text"], links=links, source=p["source"], today=datetime.now().strftime("%Y-%m-%d"))
            rec["raw"] = ex.model_dump(mode="json")
            vacs = ex.vacancies[:5]
            rec["out"] = []
            if ex.is_vacancy and not ex.is_suspicious:
                urls = list(dict.fromkeys(links + find_urls(p["text"])))
                for raw in vacs:
                    v = clean_vacancy(raw, post_text=p["text"], links=links, source_channel=p["source"],
                                      single_vacancy=len(vacs) == 1)
                    rec["out"].append({"clean": v.model_dump(mode="json"), "has_contact": has_contact(v),
                                       "html": render_vacancy(v, source_url=p["source_url"], show_source=True,
                                                              post_urls=urls)})
        except LLMError as e:
            rec["error"] = f"{type(e).__name__}: {e}"
        results.append(rec)
        st = "XATO" if "error" in rec else ("vakansiya" if rec["raw"]["is_vacancy"] else "emas") + \
            (" SHUBHALI" if rec.get("raw", {}).get("is_suspicious") else "")
        print(f"{k:2}/{len(posts)} {p['source_url']:45} {st} {len(rec.get('out', []))}")
        await asyncio.sleep(3)  # tekin tarif: daqiqasiga so'rovlar cheklangan
    path = f"data/samples/ai_eval_{s.llm_model}{args.tag}.json"
    json.dump(results, open(path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"\n{len(results)} ta post, {time.time() - t0:.0f} s. Natija: {path}")


if __name__ == "__main__":
    asyncio.run(main())
