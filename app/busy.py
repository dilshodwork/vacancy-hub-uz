"""Uzoq ish paytida foydalanuvchini kutdirib qo'ymaslik: "yozmoqda…" holati va vaqtinchalik xabar.

    async with busy(bot, chat_id, "⏳ Hisobot tayyorlanmoqda…"):
        text = await reports.build(...)
    await msg.reply_text(text)

Kirishda vaqtinchalik xabar darhol chiqadi (berilgan bo'lsa), "yozmoqda…" har 4 soniyada yangilanadi
(Telegram uni 5 soniyada o'chiradi). Chiqishda, xato bo'lsa ham, vaqtinchalik xabar o'chiriladi.
Bu yordamchi hech qachon asosiy ishni to'xtatmaydi: Telegram xatolari jim yutiladi.
"""
import asyncio
import contextlib
import logging

from telegram.constants import ChatAction

log = logging.getLogger(__name__)

TYPING_EVERY = 4.0


async def _typing_loop(bot, chat_id, thread_id):
    while True:
        try:
            kw = {"message_thread_id": thread_id} if thread_id else {}
            await bot.send_chat_action(chat_id=chat_id, action=ChatAction.TYPING, **kw)
        except asyncio.CancelledError:
            raise
        except Exception as e:   # holat ko'rinmasa ham ish davom etadi
            log.debug("send_chat_action xato (%s): %s", chat_id, e)
            return
        await asyncio.sleep(TYPING_EVERY)


@contextlib.asynccontextmanager
async def busy(bot, chat_id, text: str | None = None, *, thread_id: int | None = None):
    task = asyncio.create_task(_typing_loop(bot, chat_id, thread_id)) if bot is not None and chat_id else None
    placeholder = None
    if text and bot is not None and chat_id:
        try:
            placeholder = await bot.send_message(chat_id=chat_id, text=text)
        except Exception as e:
            log.debug("Vaqtinchalik xabar yuborilmadi (%s): %s", chat_id, e)
    try:
        yield
    finally:
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        if placeholder is not None and bot is not None:
            try:
                await bot.delete_message(chat_id=chat_id, message_id=placeholder.message_id)
            except Exception as e:
                log.debug("Vaqtinchalik xabar o'chirilmadi (%s): %s", chat_id, e)
