"""Ishga tushirish: python -m app.main  (TZ §5: parallel sikllar, bitta jarayon)."""
import asyncio
import logging
import random
import signal
import sys
import time

import httpx

from app.bot import build_application
from app.config import ConfigError, Settings, load_settings
from app.db import Database
from app import hh_pipeline
from app.sources.hh_api import HHAuthError, HHClient, HHError, HHRateLimited
from app.llm.base import make_client
from app.pipeline import process_batch
from app.publisher import publish_due, remind_stale_moderation, send_moderation_due
from app import alerts, health, owner, promo, reports
from telegram import Update
from app.sources.telegram_web import RateLimited, TelegramWebError, fetch_new_posts
from app.textnorm import fingerprint

log = logging.getLogger("app")


async def collector_once(db: Database, s: Settings, client: httpx.AsyncClient) -> int:
    added = 0
    for ch in db.active_sources():
        try:
            last = db.get_last_post_id(ch)
            posts, new_last = await fetch_new_posts(client, ch, last, backfill=s.backfill_on_start if last is None else 0)
            for p in posts:
                if db.add_item(source=p.source, source_key=p.key, source_url=p.url, text=p.text,
                               links=p.links, fingerprint=fingerprint(p.text)):
                    added += 1
            db.set_last_post_id(ch, new_last)
            if last is None:
                log.info("@%s: boshlang'ich nuqta belgilandi (post %s), %s ta post olindi", ch, new_last, len(posts))
            elif posts:
                log.info("@%s: %s ta yangi post", ch, len(posts))
        except RateLimited as e:
            log.warning("Telegram so'rovlarni chekladi (429), %.0f s kutaman", e.retry_after)
            await asyncio.sleep(e.retry_after)
        except TelegramWebError as e:
            log.error("@%s o'qilmadi: %s", ch, e)
        except Exception:
            log.exception("@%s: kutilmagan xato", ch)
        await asyncio.sleep(random.uniform(2, 5))
    return added


async def loop_forever(name: str, step, pause: float, stop: asyncio.Event):
    """Bitta siklning xatosi butun botni to'xtatmaydi."""
    while not stop.is_set():
        try:
            busy = await step()
        except Exception:
            log.exception("%s siklida xato, davom etaman", name)
            busy = False
        try:
            await asyncio.wait_for(stop.wait(), timeout=0.5 if busy else pause)
        except asyncio.TimeoutError:
            pass


async def run(s: Settings):
    db = Database(s.db_path)
    db.seed_sources(s.source_channels)
    owner.load_extra_admins(db, s, set())
    llm = make_client(s)
    app = build_application(s, db)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:
            pass

    async with app, httpx.AsyncClient(follow_redirects=False) as client:
        me = await app.bot.get_me()
        log.info("Bot @%s ishga tushdi. Rejim: %s. AI: %s/%s. Manbalar: %s%s", me.username,
                 "moderatsiya" if s.moderation else "avtomatik", llm.provider, llm.model, len(db.active_sources()),
                 f" + hh.uz (area {s.hh_area})" if s.hh_enabled else "")
        await check_permissions(app.bot, s, me.id)
        await owner.set_admin_commands(app.bot, list(s.admin_ids))
        await app.start()
        assert app.updater is not None
        # chat_member: obunachilar qo'shilishi/chiqishi (hisobot uchun); u default ro'yxatda yo'q
        await app.updater.start_polling(drop_pending_updates=False, allowed_updates=Update.ALL_TYPES)
        try:
            await reports.ensure_baseline(app.bot, db, s)
        except Exception:
            log.exception("Hisobot uchun boshlang'ich sonni yozib bo'lmadi")

        async def collector():
            await collector_once(db, s, client)
            return False

        async def processor():
            # har post alohida himoyalangan: kutilmagan xato attempts+1 va kechiktirish, 5 martadan keyin failed
            return bool(await process_batch(db, llm, s, limit=5))

        async def moderation_sender():
            # MODERATION=false bo'lsa ham ishlaydi: foydalanuvchi o'zi yuborgan e'lonlar doim tasdiqdan o'tadi
            return bool(await send_moderation_due(app.bot, db, s))

        async def moderation_reminder():
            await remind_stale_moderation(app.bot, db, s)
            return False

        async def publisher():
            return bool(await publish_due(app.bot, db, s))

        async def cleanup():
            n = db.cleanup(s.retention_days)
            if n:
                log.info("Tozalash: %s ta eski yozuv matni o'chirildi", n)
            return False

        async def report_sender():
            await reports.run_due(app.bot, db, s, client)
            await promo.run_due(app.bot, db, s)
            return False

        async def heartbeat():
            health.write_heartbeat(s, db)
            return False

        async def health_check():
            await health.check(app.bot, db, s)
            return False

        async def owner_promote():
            await owner.retry_promotion(app.bot, db, s)
            return False

        async def alerts_sender():
            n = await alerts.run_once(app.bot, db, s)
            db.prune_alert_log(time.time() - 30 * 86400)
            return False

        hh = HHClient(token=s.hh_token, user_agent=s.hh_user_agent, client=client) if s.hh_enabled else None
        hh_pause = {"until": 0.0}

        async def hh_guard(step):
            """hh xatolari botni to'xtatmaydi; token muammosida 30 daqiqa kutadi."""
            if time.time() < hh_pause["until"]:
                return False
            try:
                return await step()
            except HHAuthError as e:
                hh_pause["until"] = time.time() + 1800
                log.error("hh.uz: ruxsat yo'q (%s). HH_TOKEN/HH_USER_AGENT ni tekshiring. 30 daqiqadan keyin qayta.", e)
            except HHRateLimited as e:
                hh_pause["until"] = time.time() + e.retry_after
                log.warning("hh.uz: %s", e)
            except HHError as e:
                log.warning("hh.uz vaqtinchalik xato: %s", e)
            return False

        async def hh_collector():
            await hh_guard(lambda: hh_pipeline.collect_once(db, s, hh))
            return False

        async def hh_archive():
            await hh_guard(lambda: hh_pipeline.archive_check_once(db, s, hh, app.bot))
            return False

        tasks = [
            asyncio.create_task(loop_forever("collector", collector, s.poll_interval_seconds, stop)),
            asyncio.create_task(loop_forever("processor", processor, 5, stop)),
            asyncio.create_task(loop_forever("moderation_sender", moderation_sender, 5, stop)),
            asyncio.create_task(loop_forever("moderation_reminder", moderation_reminder, 600, stop)),
            asyncio.create_task(loop_forever("publisher", publisher, 5, stop)),
            asyncio.create_task(loop_forever("cleanup", cleanup, 6 * 3600, stop)),
            asyncio.create_task(loop_forever("reports", report_sender, 30, stop)),
            asyncio.create_task(loop_forever("alerts", alerts_sender, 15, stop)),
            asyncio.create_task(loop_forever("heartbeat", heartbeat, 60, stop)),
            asyncio.create_task(loop_forever("health", health_check, 300, stop)),
            asyncio.create_task(loop_forever("owner_promote", owner_promote, 60, stop)),
        ]
        if hh:
            tasks += [
                asyncio.create_task(loop_forever("hh_collector", hh_collector, s.hh_poll_seconds, stop)),
                asyncio.create_task(loop_forever("hh_archive", hh_archive, 600, stop)),
            ]
        await stop.wait()
        log.info("To'xtatilyapti...")
        await asyncio.gather(*tasks, return_exceptions=True)
        if app.updater:
            await app.updater.stop()
        await app.stop()
    db.close()


async def check_permissions(bot, s: Settings, bot_id: int):
    """Bot kanal va guruhda admin ekanini tekshiradi; muammo bo'lsa aniq log."""
    for name, chat in (("kanal", s.channel_id), ("guruh", s.group_id)):
        try:
            m = await bot.get_chat_member(chat, bot_id)
            if m.status != "administrator":
                log.error("Bot %s (%s) da admin emas, joylay olmaydi", name, chat)
            elif name == "guruh" and not getattr(m, "can_manage_topics", False):
                log.error("Botga guruhda 'Topiklarni boshqarish' huquqi berilmagan")
            elif name == "kanal" and not getattr(m, "can_post_messages", True):
                log.error("Botga kanalda 'Xabar joylash' huquqi berilmagan")
            if s.hh_enabled and m.status == "administrator" and not getattr(m, "can_delete_messages", False):
                log.warning("Botga %s da 'Xabarlarni o'chirish' huquqi yo'q: arxivga tushgan hh vakansiyasi "
                            "o'chirilmaydi, faqat 'yopilgan' deb tahrirlanadi", name)
        except Exception as e:
            log.error("%s (%s) tekshirib bo'lmadi: %s", name, chat, e)


def setup_logging():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                        stream=sys.stdout)
    for name in ("httpx", "httpx2", "httpcore", "google_genai", "google_genai.models", "anthropic", "openai", "telegram"):
        logging.getLogger(name).setLevel(logging.WARNING)
    logging.getLogger("telegram.ext.Updater").addFilter(_ShortNetworkErrors())


class _ShortNetworkErrors(logging.Filter):
    """Telegram long-polling'dagi vaqtinchalik tarmoq xatolarini bitta qisqa qatorga aylantiradi."""

    def filter(self, record: logging.LogRecord) -> bool:
        exc = record.exc_info[1] if record.exc_info else None
        if exc is not None and type(exc).__name__ in ("NetworkError", "TimedOut"):
            record.msg, record.args, record.exc_info, record.exc_text = (
                "Telegram bilan aloqa uzildi (%s), qayta ulanmoqda", (exc,), None, None)
            record.levelno, record.levelname = logging.WARNING, "WARNING"
        return True


def main():
    setup_logging()
    try:
        s = load_settings()
    except ConfigError as e:
        print(str(e), file=sys.stderr)
        sys.exit(2)
    asyncio.run(run(s))


if __name__ == "__main__":
    main()
