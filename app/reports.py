"""HR uchun kunlik, haftalik va oylik hisobotlar (Telegram xabari, HTML).

Jadval (Toshkent vaqti, sozlamada o'zgaradi):
  kunlik   har kuni 17:30, davr: kechagi 17:30 dan bugungi 17:30 gacha
  haftalik juma 18:00, davr: o'tgan juma 17:30 dan shu juma 17:30 gacha (shanba..juma, 7 ta kunlik)
  oylik    oyning oxirgi kuni 18:30, davr: shu oyning hamma kunlik hisobotlari
           (o'tgan oyning oxirgi kuni 17:30 dan shu oyning oxirgi kuni 17:30 gacha)
Shunday qilib haftalik va oylik raqamlar kunliklar yig'indisiga teng bo'ladi.

Obunachilar: har hisobotda kanal va guruh a'zolari soni bazaga yoziladi (member_snapshots).
Davrdagi o'sish = hozirgi son - davr boshidagi oxirgi yozuv. Qo'shilgan/chiqqanlar alohida
chat_member hodisalaridan sanaladi (bot admin bo'lgani uchun Telegram ularni yuboradi).

Vakansiya ma'lumoti `vacancies.facts` dan olinadi: u 7 kunlik tozalashda o'chmaydi, shuning uchun
oylik hisobot ham to'liq chiqadi.
"""
from __future__ import annotations

import calendar
import html
import json
import logging
import os
import statistics
import time
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from telegram import LinkPreviewOptions
from telegram.constants import ParseMode
from telegram.error import Forbidden, TelegramError

from app.categories import TOPICS, topic_key, topic_label
from app.config import Settings
from app.db import Database

log = logging.getLogger(__name__)

TZ = timezone(timedelta(hours=5))   # O'zbekistonda yozgi vaqt yo'q, tzdata shart emas
GRACE = 6 * 3600                    # bot o'chib qolsa, hisobot shu vaqt ichida kechikib bo'lsa ham ketadi
SNAP_TOLERANCE = 900                # davr boshidagi snapshot 15 daqiqa kechiksa ham hisoblanadi
STALE_SOURCE = 3 * 3600             # manba 3 soatdan beri o'qilmagan bo'lsa ogohlantirish
MAX_LEN = 4096
BUILD_RETRIES = 3                   # hisobot tayyorlanmasa shu davr uchun shuncha marta urinib ko'riladi

WEEKDAYS = ["dushanba", "seshanba", "chorshanba", "payshanba", "juma", "shanba", "yakshanba"]
WD_SHORT = ["Du", "Se", "Ch", "Pa", "Ju", "Sh", "Ya"]
MONTHS = ["yanvar", "fevral", "mart", "aprel", "may", "iyun", "iyul", "avgust", "sentabr", "oktabr",
          "noyabr", "dekabr"]
LEVELS = {"intern": "stajyor", "junior": "junior", "middle": "middle", "senior": "senior", "lead": "lead"}
FORMATS = {"office": "ofisda", "remote": "masofaviy", "hybrid": "gibrid"}
BARS = "▁▂▃▄▅▆▇█"
KEEP_RAW_DAYS = 7                   # oylikdan keyin ham oxirgi 7 kunlik obunachi yozuvlari qoladi
KIND_TITLES = {"daily": "Kunlik hisobot", "weekly": "Haftalik hisobot", "monthly": "Oylik hisobot"}


# ================================================================ davrlar

@dataclass
class Period:
    kind: str          # daily | weekly | monthly
    key: str           # 2026-11-29 | 2026-W49 | 2026-11
    start: float
    end: float
    fire_at: float     # rejadagi yuborish vaqti
    preview: bool = False


def _hm(v: str) -> tuple[int, int]:
    h, m = v.split(":")
    return int(h), int(m)


def _at(d: date, hhmm: str) -> datetime:
    h, m = _hm(hhmm)
    return datetime(d.year, d.month, d.day, h, m, tzinfo=TZ)


def _last_day(d: date) -> date:
    return d.replace(day=calendar.monthrange(d.year, d.month)[1])


def _prev_month_last(d: date) -> date:
    return d.replace(day=1) - timedelta(days=1)


def periods_for_day(d: date, s: Settings) -> list[Period]:
    """Shu kunda yuborilishi kerak bo'lgan hisobotlar (yuborish vaqti tartibida)."""
    dt = s.daily_report_time
    out = [Period("daily", d.isoformat(), _at(d - timedelta(days=1), dt).timestamp(), _at(d, dt).timestamp(),
                  _at(d, dt).timestamp())]
    if d.weekday() == 4:
        y, w, _ = d.isocalendar()
        out.append(Period("weekly", f"{y}-W{w:02d}", _at(d - timedelta(days=7), dt).timestamp(),
                          _at(d, dt).timestamp(), _at(d, s.weekly_report_time).timestamp()))
    if d == _last_day(d):
        out.append(Period("monthly", f"{d.year}-{d.month:02d}", _at(_prev_month_last(d), dt).timestamp(),
                          _at(d, dt).timestamp(), _at(d, s.monthly_report_time).timestamp()))
    return sorted(out, key=lambda p: p.fire_at)


def due_periods(db: Database, s: Settings, now: float | None = None) -> list[Period]:
    now = now or time.time()
    today = datetime.fromtimestamp(now, TZ).date()
    out = []
    for d in (today - timedelta(days=1), today):
        for p in periods_for_day(d, s):
            if p.fire_at <= now < p.fire_at + GRACE and not db.report_sent(p.kind, p.key):
                out.append(p)
    return out


def preview_period(kind: str, s: Settings, now: float | None = None) -> Period:
    """/daily, /weekly, /monthly buyruqlari uchun: joriy davr boshidan hozirgacha."""
    now = now or time.time()
    nd = datetime.fromtimestamp(now, TZ)
    dt = s.daily_report_time
    if kind == "daily":
        start = now - 86400
    elif kind == "weekly":
        friday = nd.date() - timedelta(days=(nd.weekday() - 4) % 7)
        start = _at(friday, dt).timestamp()
        if start > now:
            start -= 7 * 86400
    else:
        this_last = _at(_last_day(nd.date()), dt).timestamp()
        start = this_last if now >= this_last else _at(_prev_month_last(nd.date()), dt).timestamp()
    return Period(kind, "preview", start, now, now, preview=True)


def previous_period(p: Period, s: Settings) -> tuple[float, float]:
    """Taqqoslash uchun oldingi davr."""
    if p.kind == "monthly" and not p.preview:
        end_d = datetime.fromtimestamp(p.start, TZ).date()        # o'tgan oyning oxirgi kuni
        return _at(_prev_month_last(end_d), s.daily_report_time).timestamp(), p.start
    length = p.end - p.start
    return p.start - length, p.start


# ================================================================ hisob-kitob

def _salary_value(f: dict) -> float | None:
    lo, hi = f.get("salary_from") or 0, f.get("salary_to") or 0
    if lo and hi:
        return (lo + hi) / 2
    return float(lo or hi) or None


def report_day(ts: float, s: Settings) -> date:
    """Vakansiya qaysi kunlik hisobotga tushadi (17:30 dan keyingilar ertangi kunga)."""
    h, m = _hm(s.daily_report_time)
    local = datetime.fromtimestamp(ts, TZ)
    return (local - timedelta(hours=h, minutes=m)).date() + timedelta(days=1)


def compute(db: Database, s: Settings, start: float, end: float) -> dict:
    pubs = db.published_between(start, end)
    sal_cnt = Counter()
    uzs, usd, by_topic_uzs = [], [], {}
    best = {}
    for f in pubs:
        v = _salary_value(f)
        cur = f.get("salary_currency")
        if v:
            sal_cnt["with"] += 1
            if cur == "UZS":
                uzs.append(v)
                by_topic_uzs.setdefault(topic_key(f.get("category") or "other"), []).append(v)
            elif cur == "USD":
                usd.append(v)
            if cur in ("UZS", "USD") and v > best.get(cur, {}).get("value", 0):
                best[cur] = {"value": v, "title": f.get("title") or "", "msg": f.get("channel_msg_id")}
        elif f.get("salary_negotiable"):
            sal_cnt["negotiable"] += 1
    companies = Counter()
    for f in pubs:
        c = (f.get("company") or "").strip()
        if c:
            companies[c] += 1
    return {
        "start": start, "end": end,
        "published": len(pubs),
        "group": sum(1 for f in pubs if f.get("group_msg_id")),
        "topics": Counter(topic_key(f.get("category") or "other") for f in pubs),
        "cities": Counter(f.get("city") for f in pubs if f.get("city")),
        "no_city": sum(1 for f in pubs if not f.get("city")),
        "formats": Counter(f["work_format"] for f in pubs if f.get("work_format")),
        "levels": Counter(f["level"] for f in pubs if f.get("level")),
        "companies": companies,
        "sources": Counter(f.get("source") or "?" for f in pubs),
        "salary": {"with": sal_cnt["with"], "negotiable": sal_cnt["negotiable"],
                   "median_uzs": statistics.median(uzs) if len(uzs) >= 3 else None,
                   "median_usd": statistics.median(usd) if len(usd) >= 3 else None,
                   "topic_median_uzs": {k: statistics.median(v) for k, v in by_topic_uzs.items() if len(v) >= 3},
                   "best": best},
        "by_day": Counter(report_day(f["published_at"], s).isoformat() for f in pubs),
        "posts": [(f["channel_msg_id"], f.get("title") or "") for f in pubs if f.get("channel_msg_id")],
        "moderation": db.moderation_between(start, end),
        "closed": db.closed_between(start, end),
        "direct": sum(1 for f in pubs if f.get("source") == "direct"),
        "new_users": db.new_users_between(start, end, tuple(s.admin_ids)),
        "alerts": db.alert_stats(start, end),
        "pending": db.pending_moderation_count(),
        "items": db.item_counts_between(start, end),
        "vacs": db.vacancy_counts_between(start, end),
    }


async def member_counts(bot, s: Settings) -> tuple[int | None, int | None]:
    out = []
    for chat in (s.channel_id, s.group_id):
        try:
            out.append(await bot.get_chat_member_count(chat))
        except TelegramError as e:
            log.warning("A'zolar sonini olib bo'lmadi (%s): %s", chat, e)
            out.append(None)
    return out[0], out[1]


def subscribers(db: Database, start: float, live: tuple[int | None, int | None], end: float | None = None) -> dict:
    base = db.member_snapshot_for(start, SNAP_TOLERANCE)
    since_ev = db.get_meta("member_events_since")
    ev = db.member_events_between(start, (end or time.time()) + 1)
    res = {"channel": live[0], "group": live[1], "d_channel": None, "d_group": None, "since": None,
           "events": None}
    if base:
        if live[0] is not None and base["channel_members"] is not None:
            res["d_channel"] = live[0] - base["channel_members"]
        if live[1] is not None and base["group_members"] is not None:
            res["d_group"] = live[1] - base["group_members"]
        if base["taken_at"] > start + SNAP_TOLERANCE:
            res["since"] = base["taken_at"]
    if since_ev and float(since_ev) <= start + SNAP_TOLERANCE:
        res["events"] = {"ch_join": ev.get(("channel", "join"), 0), "ch_leave": ev.get(("channel", "leave"), 0),
                         "gr_join": ev.get(("group", "join"), 0), "gr_leave": ev.get(("group", "leave"), 0)}
    return res


async def post_views(client, s: Settings, posts: list[tuple[int, str]], max_pages: int) -> dict[int, int] | None:
    if not posts or client is None:
        return {} if not posts else None
    try:
        from app.sources.telegram_web import fetch_views
        return await fetch_views(client, s.channel_username, [m for m, _ in posts], max_pages=max_pages)
    except Exception as e:  # ko'rishlar o'qilmasa ham hisobot ketadi
        log.warning("Ko'rishlar sonini o'qib bo'lmadi: %s", e)
        return None


# ================================================================ formatlash

def _n(x) -> str:
    return f"{int(round(x)):,}".replace(",", " ")


def _money(v: float, cur: str) -> str:
    if cur == "USD":
        return f"${_n(v)}"
    if v >= 1_000_000:
        mln = v / 1_000_000
        return (f"{mln:.1f}".rstrip("0").rstrip(".").replace(".", ",")) + " mln so'm"
    return f"{_n(v)} so'm"


def _signed(d: int | None) -> str:
    if d is None:
        return ""
    return f" ({'+' if d >= 0 else ''}{d})" if d else " (o'zgarmadi)"


PREV_LABEL = {"daily": "kechaga", "weekly": "o'tgan haftaga", "monthly": "o'tgan oyga"}


def _change(now_v: int, prev_v: int, kind: str = "daily") -> str:
    if prev_v <= 0:
        return ""
    pct = round((now_v - prev_v) * 100 / prev_v)
    if pct == 0:
        return f" · {PREV_LABEL[kind]} teng"
    return f" · {'▲' if pct > 0 else '▼'} {abs(pct)}% {PREV_LABEL[kind]} nisbatan"


def _date(ts: float, with_wd: bool = True) -> str:
    d = datetime.fromtimestamp(ts, TZ)
    s = f"{d.day}-{MONTHS[d.month - 1]}"
    return f"{s}, {WEEKDAYS[d.weekday()]}" if with_wd else s


def _short(ts: float) -> str:
    return datetime.fromtimestamp(ts, TZ).strftime("%d.%m %H:%M")


def _link(s: Settings, msg_id: int, title: str, limit: int = 48) -> str:
    t = title if len(title) <= limit else title[: limit - 1].rstrip() + "…"
    return f'<a href="https://t.me/{s.channel_username}/{msg_id}">{html.escape(t, quote=False)}</a>'


def _inline(counter: Counter, labels: dict | None = None, top: int = 5, extra: str = "") -> str:
    parts = [f"{html.escape(str((labels or {}).get(k, k)), quote=False)} {v}" for k, v in counter.most_common(top)]
    rest = sum(counter.values()) - sum(v for _, v in counter.most_common(top))
    if rest > 0:
        parts.append(f"boshqa {rest}")
    if extra:
        parts.append(extra)
    return " · ".join(parts)


def _spark(values: list[int]) -> str:
    hi = max(values) if values else 0
    if hi <= 0:
        return BARS[0] * len(values)
    return "".join(BARS[min(len(BARS) - 1, round(v * (len(BARS) - 1) / hi))] for v in values)


def _days(start: float, end: float, s: Settings) -> list[date]:
    first, last = report_day(start + 60, s), report_day(end - 60, s)
    out, d = [], first
    while d <= last:
        out.append(d)
        d += timedelta(days=1)
    return out


def render(p: Period, m: dict, prev: dict | None, subs: dict, views: dict[int, int] | None,
           s: Settings, read_times: dict[str, float], now: float | None = None,
           sources: list[str] | None = None) -> str:
    now = now or time.time()
    sources = s.source_channels if sources is None else sources
    big = p.kind != "daily"
    top = 7 if big else 5
    L: list[str] = []

    # ---- sarlavha
    title = KIND_TITLES[p.kind] + (" (oraliq)" if p.preview else "")
    if p.kind == "daily":
        head = _date(p.end)
    elif p.kind == "weekly":
        head = f"{_date(p.start + 86400, False)}dan {_date(p.end, False)}gacha"
    else:
        e = datetime.fromtimestamp(p.end, TZ)
        head = f"{MONTHS[e.month - 1].capitalize()} {e.year}"
    L += [f"📊 <b>{title}</b>", f"<b>{head}</b>", f"<i>{_short(p.start)} dan {_short(p.end)} gacha</i>", ""]

    # ---- auditoriya
    L.append("👥 <b>Auditoriya</b>")
    if subs["channel"] is not None:
        L.append(f"Kanal: <b>{_n(subs['channel'])}</b> obunachi{_signed(subs['d_channel'])}")
    if subs["group"] is not None:
        L.append(f"Guruh: <b>{_n(subs['group'])}</b> a'zo{_signed(subs['d_group'])}")
    ev = subs.get("events")
    if ev and (ev["ch_join"] or ev["ch_leave"]):
        L.append(f"Kanalga qo'shildi {ev['ch_join']}, chiqdi {ev['ch_leave']}")
    if ev and (ev["gr_join"] or ev["gr_leave"]):
        L.append(f"Guruhga qo'shildi {ev['gr_join']}, chiqdi {ev['gr_leave']}")
    pm = subs.get("prev_month")
    if pm and pm.get("d_channel") is not None:
        line = f"O'tgan oy ({pm['label']}) o'sish: kanal {'+' if pm['d_channel'] >= 0 else ''}{pm['d_channel']}"
        if pm.get("d_group") is not None:
            line += f", guruh {'+' if pm['d_group'] >= 0 else ''}{pm['d_group']}"
        L.append(line)
    if m.get("new_users"):
        L.append(f"Botga yangi kirganlar: {m['new_users']}")
    a = m.get("alerts") or {}
    if a.get("active") or a.get("sent"):
        L.append(f"Vakansiya obunasi: {a['active']} faol" + (f" (+{a['new']} yangi)" if a.get("new") else "")
                 + (f", {a['sent']} ta vakansiya {a['users']} kishiga yuborildi" if a.get("sent") else ""))
    if subs.get("since"):
        L.append(f"<i>O'sish hisobi {_short(subs['since'])} dan boshlangan</i>")
    L.append("")

    # ---- vakansiyalar
    pub = m["published"]
    L.append("💼 <b>Vakansiyalar</b>")
    L.append(f"Kanalga joylandi: <b>{pub}</b>{_change(pub, prev['published'], p.kind) if prev else ''}")
    if m.get("direct"):
        L.append(f"Shundan bot orqali to'g'ridan-to'g'ri: <b>{m['direct']}</b>")
    if m.get("closed"):
        L.append(f"Ish beruvchi so'rovi bilan yopildi: <b>{m['closed']}</b>")
    if m["group"] != pub:
        L.append(f"Guruhga joylandi: <b>{m['group']}</b>")
    else:
        L.append(f"Guruhda o'z bo'limlariga: <b>{m['group']}</b>")
    mod = m["moderation"]
    if s.moderation or m["pending"] or mod.get("approved") or mod.get("rejected"):
        line = f"Moderatsiya: {mod['approved']} tasdiqlandi, {mod['rejected']} rad etildi"
        line += f", hozir {m['pending']} ta kutmoqda" if m["pending"] else ", navbat bo'sh"
        L.append(line)
        if mod.get("median_wait"):
            mins = mod["median_wait"] / 60
            L.append(f"Tasdiqlashgacha o'rtacha: {_n(mins)} daqiqa" if mins < 120 else
                     f"Tasdiqlashgacha o'rtacha: {mins / 60:.1f} soat".replace(".", ","))
    if big and m["by_day"]:
        days = _days(p.start, p.end, s)
        vals = [m["by_day"].get(d.isoformat(), 0) for d in days]
        if p.kind == "weekly":
            L.append(" · ".join(f"{WD_SHORT[d.weekday()]} {v}" for d, v in zip(days, vals)))
        else:
            L.append(f"Kunlar bo'yicha: {_spark(vals)}")
            L.append(f"Kuniga o'rtacha: {pub / max(1, len(days)):.1f}".replace(".", ","))
        bi = max(range(len(vals)), key=lambda i: vals[i])
        if vals[bi]:
            L.append(f"Eng faol kun: {_date(_at(days[bi], '12:00').timestamp())} ({vals[bi]} ta)")
    L.append("")

    if pub:
        # ---- sohalar
        L.append("🗂 <b>Sohalar</b>")
        for k, v in m["topics"].most_common(top if big else 6):
            L.append(f"{topic_label(k)}: <b>{v}</b>")
        rest = sum(m["topics"].values()) - sum(v for _, v in m["topics"].most_common(top if big else 6))
        if rest:
            L.append(f"Boshqa sohalar: {rest}")
        L.append("")

        # ---- maosh
        sal = m["salary"]
        L.append("💰 <b>Maosh</b>")
        L.append(f"Maosh yozilgan: {sal['with']} ta ({round(sal['with'] * 100 / pub)}%)"
                 + (f", kelishiladi: {sal['negotiable']}" if sal["negotiable"] else ""))
        if sal["median_uzs"]:
            L.append(f"O'rtacha maosh (median): <b>{_money(sal['median_uzs'], 'UZS')}</b>")
        if sal["median_usd"]:
            L.append(f"Dollarda (median): <b>{_money(sal['median_usd'], 'USD')}</b>")
        if big and sal["topic_median_uzs"]:
            for k, v in sorted(sal["topic_median_uzs"].items(), key=lambda x: -x[1])[:5]:
                L.append(f"• {topic_label(k)}: {_money(v, 'UZS')}")
        if big and sal["best"]:
            b = sal["best"].get("UZS") or sal["best"].get("USD")
            cur = "UZS" if sal["best"].get("UZS") else "USD"
            if b and b.get("msg"):
                L.append(f"Eng yuqori: {_link(s, b['msg'], b['title'])}, {_money(b['value'], cur)}")
        L.append("")

        # ---- shahar, format, daraja
        L.append("📍 <b>Qayerda va qanday</b>")
        if m["cities"]:
            L.append("Shahar: " + _inline(m["cities"], top=top,
                                          extra=f"ko'rsatilmagan {m['no_city']}" if m["no_city"] else ""))
        if m["formats"]:
            L.append("Format: " + _inline(m["formats"], FORMATS))
        if m["levels"]:
            L.append("Daraja: " + _inline(m["levels"], LEVELS))
        L.append("")

        # ---- kompaniyalar (haftalik/oylik)
        if big:
            comp = [(c, n) for c, n in m["companies"].most_common(5) if n >= 2]
            if comp:
                L.append("🏢 <b>Ko'p e'lon bergan kompaniyalar</b>")
                L += [f"{i}. {html.escape(c, quote=False)}: {n}" for i, (c, n) in enumerate(comp, 1)]
                L.append("")

        # ---- ko'rishlar
        if views is None:
            L += ["👁 <b>Ko'rishlar</b>", "<i>Bu safar o'qib bo'lmadi</i>", ""]
        elif views:
            titled = [(mid, t, views[mid]) for mid, t in m["posts"] if mid in views]
            total = sum(v for _, _, v in titled)
            L.append("👁 <b>Ko'rishlar</b>" + (" <i>(bugungi postlar, hali o'sadi)</i>" if not big else ""))
            L.append(f"Jami: <b>{_n(total)}</b>, bitta postga o'rtacha {_n(total / max(1, len(titled)))}")
            for i, (mid, t, v) in enumerate(sorted(titled, key=lambda x: -x[2])[: (5 if big else 3)], 1):
                L.append(f"{i}. {_link(s, mid, t)}: {_n(v)}")
            L.append("")

        # ---- manbalar
        L.append("🔎 <b>Manbalar</b> (joylangan vakansiya)")
        src = m["sources"]
        L.append(_inline(Counter({({"hh.uz": "hh.uz", "direct": "bot orqali"}.get(k) or "@" + k): v
                                   for k, v in src.items()}), top=top))
        if big:
            quiet = [c for c in sources if not src.get(c)]
            if quiet:
                L.append("Bitta ham vakansiya bermagan: " + _names(quiet))
        L.append("")

    # ---- bot ishi (alohida: matn uzun bo'lsa ham bu bo'lim qoladi)
    B: list[str] = []
    it, vc = m["items"], m["vacs"]
    read = sum(it.values())
    B.append("⚙️ <b>Bot ishi</b>")
    B.append(f"O'qilgan postlar: {_n(read)}, ulardan vakansiya ajratildi: {sum(vc.values())}")
    drops = [("vakansiya emas", it.get("not_vacancy", 0) + it.get("skipped", 0) + it.get("suspicious", 0)),
             ("aloqasiz", vc.get("incomplete", 0)), ("takroriy", vc.get("duplicate", 0) + it.get("duplicate", 0))]
    drops = [f"{n} {v}" for n, v in drops if v]
    if drops:
        B.append("Chiqarib tashlandi: " + ", ".join(drops))
    problems = []
    if it.get("failed"):
        problems.append(f"AI xatosi: {it['failed']} ta post")
    if vc.get("publish_failed"):
        problems.append(f"joylanmay qolgan: {vc['publish_failed']}")
    stale = [c for c in sources if now - read_times.get(c, 0) > STALE_SOURCE]
    if stale:
        problems.append("3 soatdan beri o'qilmagan: " + _names(stale))
    B.append("⚠️ " + "; ".join(problems) if problems else "✅ Hamma manbalar o'qilyapti, xato yo'q")

    body, tail = "\n".join(L).strip(), "\n".join(B)
    # juda uzun bo'lsa o'rtadagi bo'limlar oxiridan qisqartiriladi; sarlavha va "Bot ishi" qoladi
    while _utf16(body + "\n\n" + tail) > MAX_LEN and "\n" in body:
        body = body.rsplit("\n", 1)[0].rstrip()
    text = body + "\n\n" + tail
    while _utf16(text) > MAX_LEN and "\n" in text:   # faqat juda g'alati holatda (Bot ishi o'zi uzun)
        text = text.rsplit("\n", 1)[0]
    return text


def _utf16(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


NAMES_CAP = 10


def _names(names: list[str], cap: int = NAMES_CAP) -> str:
    """@a, @b, … ko'pi bilan cap ta, qolgani "va yana K ta"."""
    shown = ", ".join("@" + c for c in names[:cap])
    return shown + (f" va yana {len(names) - cap} ta" if len(names) > cap else "")


# ================================================================ yuborish

async def build(bot, db: Database, s: Settings, p: Period, client=None, *, store: bool = False,
                now: float | None = None) -> tuple[str, dict]:
    now = now or time.time()
    live = await member_counts(bot, s)
    subs = subscribers(db, p.start, live, end=now)
    if p.kind == "monthly":
        subs["prev_month"] = previous_month_summary(s, p)
    if store:
        db.add_member_snapshot(p.kind, live[0], live[1], now=now)
    m = compute(db, s, p.start, p.end)
    ps, pe = previous_period(p, s)
    prev = compute(db, s, ps, pe)
    views = await post_views(client, s, m["posts"], max_pages=10 if p.kind == "daily" else 40)
    text = render(p, m, prev, subs, views, s, db.source_read_times(), now=now,
                  sources=db.active_sources() or s.source_channels)
    data = {"published": m["published"], "group": m["group"], "closed": m["closed"], "direct": m["direct"],
            "new_users": m["new_users"], "alerts": m["alerts"], "topics": dict(m["topics"]),
            "sources": dict(m["sources"]), "subscribers": subs, "pending": m["pending"],
            "views_total": sum((views or {}).values())}
    if p.kind == "monthly":
        data.update(cities=dict(m["cities"]), formats=dict(m["formats"]), levels=dict(m["levels"]),
                    companies=dict(m["companies"].most_common(20)), salary=m["salary"], by_day=dict(m["by_day"]),
                    moderation=m["moderation"], items=m["items"], vacancies=m["vacs"],
                    top_posts=sorted(([mid, t, (views or {}).get(mid, 0)] for mid, t in m["posts"]),
                                     key=lambda x: -x[2])[:10])
    return text, data


# ================================================================ oylik yakun fayli

def _month_label(key: str) -> str:
    y, mo = key.split("-")
    return f"{MONTHS[int(mo) - 1]} {y}"


def monthly_path(s: Settings, key: str) -> str:
    return os.path.join(s.reports_dir, "monthly", f"{key}.json")


def save_monthly_file(s: Settings, p: Period, data: dict, text: str, now: float) -> str:
    """Oyning yakuni: keyingi oy o'sishni solishtirish uchun doim qoladi (keyin PDF ham shundan)."""
    path = monthly_path(s, p.key)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    doc = {"kind": "monthly", "month": p.key, "period_start": p.start, "period_end": p.end, "sent_at": now,
           **data, "text_html": text}
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1, default=str)
    os.replace(tmp, path)
    return path


def previous_month_summary(s: Settings, p: Period) -> dict | None:
    end_d = datetime.fromtimestamp(p.start, TZ).date()     # o'tgan oyning oxirgi kuni
    key = f"{end_d.year}-{end_d.month:02d}"
    try:
        with open(monthly_path(s, key), encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError):
        return None
    sub = doc.get("subscribers") or {}
    return {"key": key, "label": _month_label(key), "d_channel": sub.get("d_channel"), "d_group": sub.get("d_group"),
            "channel": sub.get("channel"), "group": sub.get("group"), "published": doc.get("published")}


async def send_text(bot, s: Settings, text: str) -> int:
    sent = 0
    for chat in s.report_chat_ids:
        try:
            await bot.send_message(chat, text, parse_mode=ParseMode.HTML,
                                   link_preview_options=LinkPreviewOptions(is_disabled=True))
            sent += 1
        except Forbidden:
            log.warning("Hisobot %s ga yuborilmadi: u botga /start bosmagan", chat)
        except TelegramError as e:
            log.error("Hisobot %s ga yuborilmadi: %s", chat, e)
    return sent


async def run_due(bot, db: Database, s: Settings, client=None, now: float | None = None) -> list[str]:
    """Vaqti kelgan hisobotlarni yuboradi. Har davr uchun bir marta (avval bazada band qilinadi)."""
    if not s.reports_enabled:
        return []
    done = []
    for p in due_periods(db, s, now):
        if not db.claim_report(p.kind, p.key, p.start, p.end, now=now):
            continue
        try:
            text, data = await build(bot, db, s, p, client, store=True, now=now)
        except Exception:
            # hali hech kimga yuborilmagan: band bo'shatiladi, 30 s lik sikl GRACE ichida qayta urinadi
            # (bir davr uchun ko'pi bilan BUILD_RETRIES marta, doimiy xato loglarni to'ldirmasin)
            fails = int(db.get_meta(f"report_fail:{p.kind}:{p.key}") or 0) + 1
            db.set_meta(f"report_fail:{p.kind}:{p.key}", str(fails))
            if fails < BUILD_RETRIES:
                db.release_report_claim(p.kind, p.key)
            log.exception("%s hisobotni tayyorlashda xato (%s), urinish %s/%s", p.kind, p.key, fails, BUILD_RETRIES)
            continue
        try:
            n = await send_text(bot, s, text)
            db.save_report_data(p.kind, p.key, data)
            log.info("%s hisobot (%s) %s ta chatga yuborildi", p.kind, p.key, n)
            done.append(p.kind)
            if p.kind == "monthly":
                path = save_monthly_file(s, p, data, text, now or time.time())
                pr = db.prune_after_monthly(p.end, p.end - KEEP_RAW_DAYS * 86400 - 3600)
                log.info("Oylik yakun saqlandi: %s. O'chirildi: %s", path, pr)
        except Exception:
            log.exception("%s hisobotni tayyorlashda xato (%s)", p.kind, p.key)
    return done


async def ensure_baseline(bot, db: Database, s: Settings, now: float | None = None):
    """Birinchi ishga tushishda obunachilar sonini yozib qo'yadi: birinchi kunlik hisobot o'sishni ko'rsata oladi."""
    now = now or time.time()
    db.set_meta_once("member_events_since", str(now))
    if not db.has_member_snapshot():
        ch, gr = await member_counts(bot, s)
        db.add_member_snapshot("baseline", ch, gr, now=now)
        log.info("Hisobot uchun boshlang'ich son yozildi: kanal %s, guruh %s", ch, gr)
