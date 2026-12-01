"""Kanal va guruhdagi joylangan postlarni joriy shablonga o'tkazadi (bir martalik; AI chaqirilmaydi).

Har post matni bazadagi `data` dan qayta chiziladi va `edit_message_text` bilan almashtiriladi, ostiga
yangi tugmalar qo'shiladi. Yangi post chiqmaydi. hh.uz kartalari tegilmaydi.

    python -m scripts.rerender_published --dry-run     # nima o'zgarishini ko'rsatadi
    python -m scripts.rerender_published               # tahrirlaydi
"""
import argparse
import asyncio
import logging

from telegram import Bot
from telegram.constants import ParseMode
from telegram.error import BadRequest, RetryAfter, TelegramError

from app.config import load_settings
from app.db import Database
from app.pipeline import post_urls
from app.publisher import NO_PREVIEW, post_keyboard, retry_after_seconds
from app.render import render_vacancy
from app.sources.hh_api import SOURCE as HH_SOURCE
from app.submit import render_preview, to_vacancy

log = logging.getLogger("rerender")


def new_html(db: Database, s, v) -> str | None:
    if v.item_source == HH_SOURCE or not v.data:
        return None
    if v.item_source == "direct":
        return render_preview(v.data, s)
    item = db.get_item(v.item_id)
    urls = post_urls(item) if item and item.text else []
    return render_vacancy(to_vacancy(v.data), source_url=v.source_url, show_source=s.show_source,
                          map_provider=s.map_provider, post_urls=urls)


async def edit(bot: Bot, chat, mid: int, html: str, kb) -> str:
    for _ in range(4):
        try:
            await bot.edit_message_text(chat_id=chat, message_id=mid, text=html, parse_mode=ParseMode.HTML,
                                        link_preview_options=NO_PREVIEW, reply_markup=kb)
            return "ok"
        except RetryAfter as e:
            await asyncio.sleep(retry_after_seconds(e) + 1)
        except BadRequest as e:
            m = str(e).lower()
            if "not modified" in m:
                return "same"
            if "not found" in m:
                return "missing"
            return f"xato: {e}"
        except TelegramError as e:
            return f"xato: {e}"
    return "xato: tezlik cheklovi"


async def main(dry_run: bool, delay: float, only: int | None):
    s = load_settings()
    db = Database(s.db_path)
    rows = db.conn.execute(
        "SELECT v.*, i.source_url AS source_url, i.text AS item_text, i.source AS item_source "
        "FROM vacancies v JOIN items i ON i.id=v.item_id WHERE v.status='published' "
        "AND v.channel_msg_id IS NOT NULL ORDER BY v.id").fetchall()
    vacs = [db._vac(r) for r in rows if only is None or r["id"] == only]
    stats: dict[str, int] = {}
    async with Bot(s.bot_token) as bot:
        for v in vacs:
            html = new_html(db, s, v)
            if not html:
                stats["skip"] = stats.get("skip", 0) + 1
                continue
            kb = post_keyboard(bot, v)
            if dry_run:
                print(f"#{v.id} ch={v.channel_msg_id} gr={v.group_msg_id} o'zgaradi={html != v.html} "
                      f"tugmalar={len(kb.inline_keyboard) if kb else 0}")
                continue
            res = []
            for chat, mid in ((s.channel_id, v.channel_msg_id), (s.group_id, v.group_msg_id)):
                if not mid:
                    continue
                r = await edit(bot, chat, mid, html, kb)
                res.append(r)
                stats[r if not r.startswith("xato") else "xato"] = stats.get(r if not r.startswith("xato") else "xato", 0) + 1
                await asyncio.sleep(delay)
            if any(r in ("ok", "same") for r in res):
                db.update_vacancy(v.id, html=html)
            print(f"#{v.id}: {res}", flush=True)
    print("JAMI:", len(vacs), stats)


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--delay", type=float, default=3.0)
    ap.add_argument("--only", type=int)
    a = ap.parse_args()
    asyncio.run(main(a.dry_run, a.delay, a.only))
