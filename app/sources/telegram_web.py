"""t.me/s/<kanal> veb-sahifasidan postlarni o'qish (TZ §6.1, CONTRACTS A).

Faqat matn olinadi: rasm/video o'qilmaydi. Matnsiz post text="" bo'ladi.
"""
from __future__ import annotations

import asyncio
import email.utils
import logging
import random
import time
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from urllib.parse import urljoin, urlsplit

import httpx
from bs4 import BeautifulSoup, Tag

log = logging.getLogger(__name__)

BASE_URL = "https://t.me/s/"
TIMEOUT = 20.0
DEFAULT_RETRY_AFTER = 60.0
PAGE_DELAY = 2.0  # orqaga sahifalar orasidagi pauza (soniya); testlarda 0 qilinadi
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
)
HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "uz,ru;q=0.9,en;q=0.8",
}
_LINK_SCHEMES = ("http", "https", "mailto", "tg")


@dataclass
class RawPost:
    source: str
    post_id: int
    url: str
    text: str
    links: list[str] = field(default_factory=list)
    date: str | None = None
    forwarded_from: str | None = None

    @property
    def key(self) -> str:
        return f"tg:{self.source}/{self.post_id}"


class TelegramWebError(Exception):
    pass


class RateLimited(TelegramWebError):
    def __init__(self, retry_after: float = DEFAULT_RETRY_AFTER, message: str | None = None):
        self.retry_after = float(retry_after)
        super().__init__(message or f"Telegram 429: {self.retry_after:.0f} s kutish kerak")


# ---------------------------------------------------------------- parse

def _has_class(el: Tag, cls: str) -> bool:
    return cls in (el.get("class") or [])


def _own_text_div(msg: Tag) -> Tag | None:
    """Postning o'z matni. Reply/forward oldindan ko'rinishidagi matn emas."""
    for div in msg.select("div.tgme_widget_message_text"):
        if _has_class(div, "js-message_reply_text"):
            continue
        if div.find_parent(class_="tgme_widget_message_reply") is not None:
            continue
        # albomda matn ikki qavat (div ichida div) - tashqisi birinchi keladi
        return div
    return None


def _clean_text(div: Tag) -> str:
    for br in div.find_all("br"):
        br.replace_with("\n")
    raw = div.get_text().replace("\xa0", " ").replace("\r", "")
    lines = [ln.rstrip() for ln in raw.split("\n")]
    return "\n".join(lines).strip()


def _collect_links(div: Tag, channel: str) -> list[str]:
    base = BASE_URL + channel
    out: list[str] = []
    seen: set[str] = set()
    for a in div.find_all("a", href=True):
        href = a["href"].strip()
        if not href or href.startswith("#") or href.startswith("?q="):
            continue  # heshteg qidiruvi havolasi kerak emas
        full = urljoin(base, href)
        if urlsplit(full).scheme.lower() not in _LINK_SCHEMES:
            continue
        if full not in seen:
            seen.add(full)
            out.append(full)
    return out


def _post_date(msg: Tag) -> str | None:
    t = msg.select_one("a.tgme_widget_message_date time[datetime]")
    if t is None:
        t = msg.select_one("time.time[datetime]") or msg.select_one("time[datetime]")
    return t["datetime"] if t is not None else None


def _forwarded(msg: Tag) -> str | None:
    fw = msg.select_one(".tgme_widget_message_forwarded_from")
    if fw is None:
        return None
    name = fw.select_one(".tgme_widget_message_forwarded_from_name")
    txt = (name or fw).get_text(" ", strip=True)
    if name is None and txt.lower().startswith("forwarded from"):
        txt = txt[len("forwarded from"):].strip()
    return txt or None


def _album_max_id(msg: Tag, post_id: int) -> int:
    """Albom bir nechta id egallaydi (data-post - birinchisi). Eng kattasini topamiz."""
    best = post_id
    for a in msg.select("a.grouped_media_wrap[href]"):
        tail = urlsplit(a["href"]).path.rstrip("/").rsplit("/", 1)[-1]
        if tail.isdigit():
            best = max(best, int(tail))
    return best


def _parse(html: str, channel: str) -> tuple[list[RawPost], int | None]:
    """(postlar o'sish tartibida, sahifadagi eng katta id - albom a'zolari bilan)."""
    soup = BeautifulSoup(html, "html.parser")
    posts: dict[int, RawPost] = {}
    max_id: int | None = None
    for msg in soup.select("div.tgme_widget_message[data-post]"):
        dp = msg["data-post"].strip()
        _, _, id_part = dp.rpartition("/")
        if not id_part.isdigit():
            log.debug("data-post noto'g'ri: %r", dp)
            continue
        post_id = int(id_part)
        span = _album_max_id(msg, post_id)
        max_id = span if max_id is None else max(max_id, span)

        text, links = "", []
        if not _has_class(msg, "service_message"):  # xizmat xabari (pin, efir) - matn emas
            div = _own_text_div(msg)
            if div is not None:
                links = _collect_links(div, channel)
                text = _clean_text(div)
        posts[post_id] = RawPost(
            source=channel,
            post_id=post_id,
            url=f"https://t.me/{channel}/{post_id}",
            text=text,
            links=links,
            date=_post_date(msg),
            forwarded_from=_forwarded(msg),
        )
    return [posts[k] for k in sorted(posts)], max_id


def parse_page(html: str, channel: str) -> list[RawPost]:
    return _parse(html, channel)[0]


# ---------------------------------------------------------------- fetch

def _retry_after(value: str | None) -> float:
    if not value:
        return DEFAULT_RETRY_AFTER
    value = value.strip()
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        dt = email.utils.parsedate_to_datetime(value)
        return max(0.0, dt.timestamp() - time.time())
    except (TypeError, ValueError):
        return DEFAULT_RETRY_AFTER


async def fetch_page(client: httpx.AsyncClient, channel: str, before: int | None = None) -> str:
    url = BASE_URL + channel
    params = {"before": str(before)} if before is not None else None
    try:
        resp = await client.get(
            url, params=params, headers=HEADERS, timeout=TIMEOUT, follow_redirects=False
        )
    except httpx.HTTPError as e:
        raise TelegramWebError(f"{channel}: tarmoq xatosi: {e!r}") from e

    if resp.status_code == 429:
        ra = _retry_after(resp.headers.get("Retry-After"))
        log.warning("%s: 429, %.0f s kutiladi", channel, ra)
        raise RateLimited(ra, f"{channel}: Telegram 429, {ra:.0f} s kutish kerak")
    if resp.is_redirect or resp.history:
        loc = resp.headers.get("Location") or str(resp.url)
        raise TelegramWebError(
            f"{channel}: veb-ko'rinish o'chiq yoki kanal topilmadi (yo'naltirish: {loc})"
        )
    if resp.status_code != 200:
        raise TelegramWebError(f"{channel}: HTTP {resp.status_code}")
    if not urlsplit(str(resp.url)).path.startswith("/s/"):
        raise TelegramWebError(f"{channel}: kutilmagan manzil {resp.url}")
    html = resp.text
    if "tgme_channel_history" not in html and "tgme_widget_message" not in html:
        raise TelegramWebError(f"{channel}: sahifada postlar bloki yo'q (veb-ko'rinish o'chiq?)")
    return html


async def fetch_new_posts(
    client,
    channel: str,
    last_post_id: int | None,
    backfill: int = 0,
    max_pages: int = 3,
) -> tuple[list[RawPost], int | None]:
    max_pages = max(1, max_pages)
    html = await fetch_page(client, channel)
    posts, page_max = _parse(html, channel)
    pages = 1
    seen: dict[int, RawPost] = {p.post_id: p for p in posts}
    max_seen = page_max

    # birinchi ishga tushish: faqat boshlang'ich nuqta (+ backfill)
    if last_post_id is None:
        if backfill > 0:
            min_id = posts[0].post_id if posts else None
            while (
                sum(1 for p in seen.values() if p.text) < backfill
                and pages < max_pages
                and min_id is not None
                and min_id > 1
            ):
                await asyncio.sleep(PAGE_DELAY)
                older, _ = _parse(await fetch_page(client, channel, before=min_id), channel)
                pages += 1
                older = [p for p in older if p.post_id < min_id]
                if not older:
                    break
                seen.update({p.post_id: p for p in older})
                min_id = older[0].post_id
        with_text = [seen[k] for k in sorted(seen) if seen[k].text]
        result = with_text[-backfill:] if backfill > 0 else []
        log.info("%s: birinchi ishga tushish, last_post_id=%s, backfill=%d", channel, max_seen, len(result))
        return result, max_seen

    # oddiy holat: id > last_post_id; oraliq bo'lsa orqaga o'qiymiz
    min_id = posts[0].post_id if posts else None
    while min_id is not None and min_id > last_post_id + 1:
        if pages >= max_pages:
            log.warning(
                "%s: oraliq to'liq o'qilmadi (%d..%d), %d sahifa chegarasi",
                channel, last_post_id + 1, min_id - 1, max_pages,
            )
            break
        await asyncio.sleep(PAGE_DELAY)
        older, older_max = _parse(await fetch_page(client, channel, before=min_id), channel)
        pages += 1
        older = [p for p in older if p.post_id < min_id]
        if not older:
            break
        seen.update({p.post_id: p for p in older})
        if older_max is not None:
            max_seen = older_max if max_seen is None else max(max_seen, older_max)
        min_id = older[0].post_id

    new = [seen[k] for k in sorted(seen) if k > last_post_id and seen[k].text]
    new_last = last_post_id if max_seen is None else max(last_post_id, max_seen)
    log.info("%s: %d ta yangi post, last_post_id=%s (%d sahifa)", channel, len(new), new_last, pages)
    return new, new_last


# ---------------------------------------------------------------- views

_VIEW_SUFFIX = {"": 1, "K": 1_000, "M": 1_000_000, "B": 1_000_000_000}


def views_to_int(s: str | None) -> int | None:
    """'856'->856, '1.2K'->1200, '12K'->12000, '3.4M'->3400000; bo'sh/axlat -> None.

    t.me/s haqiqiy HTMLda nuqta bilan keladi ('1.29K', '2.5K'); vergul ('1,2K')
    ham o'nlik ajratkich deb olinadi. Bo'sh joylar (oddiy va nbsp) tashlanadi.
    """
    if s is None:
        return None
    t = s.strip().replace("\xa0", "").replace(" ", "").replace(",", ".").upper()
    if not t:
        return None
    suffix = t[-1] if t[-1] in _VIEW_SUFFIX else ""
    num = t[:-1] if suffix else t
    if not num or num.count(".") > 1 or not num.replace(".", "").isdigit():
        return None
    try:
        value = Decimal(num) * _VIEW_SUFFIX[suffix]
    except InvalidOperation:
        return None
    return int(value)


def _views_page(html: str, channel: str) -> tuple[dict[int, int], set[int]]:
    """(post_id -> ko'rishlar, sahifadagi barcha data-post id lari - xizmat xabarlari ham)."""
    soup = BeautifulSoup(html, "html.parser")
    views: dict[int, int] = {}
    ids: set[int] = set()
    want = channel.lower()
    for msg in soup.select("div.tgme_widget_message[data-post]"):
        dp = msg["data-post"].strip()
        ch_part, _, id_part = dp.rpartition("/")
        if not id_part.isdigit():
            log.debug("data-post noto'g'ri: %r", dp)
            continue
        if ch_part and ch_part.lower() != want:
            continue  # boshqa kanal posti (bo'lishi kutilmaydi)
        post_id = int(id_part)
        ids.add(post_id)
        if _has_class(msg, "service_message"):
            continue  # xizmat xabarida (kanal yaratildi, rasm o'zgardi) hisoblagich yo'q
        span = msg.select_one("span.tgme_widget_message_views")
        n = views_to_int(span.get_text()) if span is not None else None
        if n is not None:
            views[post_id] = n
    return views, ids


def parse_views(html: str, channel: str) -> dict[int, int]:
    """Sahifadagi ko'rishlar hisoblagichi bor har bir post uchun post_id -> ko'rishlar.

    Albom bitta vidjet: kalit - data-post (albomning birinchi id si).
    """
    return _views_page(html, channel)[0]


async def fetch_views(
    client: httpx.AsyncClient,
    channel: str,
    post_ids,
    *,
    max_pages: int = 30,
    delay: tuple[float, float] = (2.0, 4.0),
) -> dict[int, int]:
    """So'ralgan postlarning ko'rishlari (topilganlari; o'chirilgan/yo'q postlar kalitda bo'lmaydi).

    Eng yangi sahifadan (before=None) boshlab, before=<ko'rilgan eng kichik id> bilan
    orqaga o'qiydi. To'xtash: hamma id topildi; eng kichik ko'rilgan id <= min(post_ids);
    sahifa yangi id qo'shmadi; yoki max_pages. Sahifalar orasida random.uniform(*delay)
    soniya kutadi. Bo'sh post_ids -> {} (so'rov yo'q). TelegramWebError/RateLimited
    chaqiruvchiga o'tadi.
    """
    wanted = {int(i) for i in post_ids}
    if not wanted:
        return {}
    target_min = min(wanted)
    max_pages = max(1, max_pages)
    found: dict[int, int] = {}
    seen: set[int] = set()
    before: int | None = None
    pages = 0
    while True:
        if pages:
            await asyncio.sleep(random.uniform(*delay))
        html = await fetch_page(client, channel, before=before)
        pages += 1
        views, ids = _views_page(html, channel)
        new_ids = ids - seen
        if not new_ids:
            break
        seen |= new_ids
        found.update({k: v for k, v in views.items() if k in wanted})
        smallest = min(seen)
        if wanted <= found.keys() or smallest <= target_min or pages >= max_pages:
            break
        before = smallest
    if pages >= max_pages and not wanted <= found.keys() and min(seen, default=0) > target_min:
        log.warning("%s: ko'rishlar to'liq o'qilmadi, %d sahifa chegarasi", channel, max_pages)
    log.info("%s: %d/%d post ko'rishlari topildi (%d sahifa)", channel, len(found), len(wanted), pages)
    return found
