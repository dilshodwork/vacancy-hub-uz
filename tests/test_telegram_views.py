"""Ko'rishlar soni (views_to_int, parse_views, fetch_views) testlari. Tarmoq yo'q."""
from pathlib import Path

import httpx
import pytest

from app.sources import telegram_web as tw
from app.sources.telegram_web import (
    RateLimited,
    fetch_views,
    parse_views,
    views_to_int,
)

FIX = Path(__file__).parent / "fixtures"
CH = "vacancyhub_uz"
DUMMY: httpx.AsyncClient = None  # type: ignore[assignment]  # fetch_page soxta, klient ishlatilmaydi


def load(name: str) -> str:
    return (FIX / f"tg_{name}.html").read_text(encoding="utf-8")


# ------------------------------------------------------------ views_to_int

@pytest.mark.parametrize(
    "s, expected",
    [
        ("856", 856),
        ("0", 0),
        ("1.2K", 1200),
        ("1.29K", 1290),
        ("2.5K", 2500),
        ("12K", 12000),
        ("3.4M", 3_400_000),
        ("1,2K", 1200),
        ("1.2k", 1200),
        (" 856 ", 856),
        ("1 234", 1234),
        ("1.5B", 1_500_000_000),
    ],
)
def test_views_to_int_ok(s, expected):
    assert views_to_int(s) == expected


@pytest.mark.parametrize("s", [None, "", "   ", "K", "abc", "1.2.3K", "1.2X", "-5", "1e3", "12KK"])
def test_views_to_int_garbage(s):
    assert views_to_int(s) is None


# ------------------------------------------------------------ parse_views (haqiqiy HTML)

def test_parse_views_real_vacancyhub():
    v = parse_views(load("vacancyhub_views"), CH)
    assert v  # sahifada hisoblagichli postlar bor
    assert 1 not in v  # 1 - "kanal yaratildi" xizmat xabari, hisoblagich yo'q
    assert all(isinstance(k, int) and isinstance(n, int) and n >= 0 for k, n in v.items())
    assert 2 in v and 13 in v


def test_parse_views_real_k_suffix():
    v = parse_views(load("pdpcareers"), "pdpcareers")
    assert v[3449] == 1290 and v[3450] == 1060 and v[3456] == 983
    assert 3457 not in v and 3458 not in v  # xizmat xabarlari
    v = parse_views(load("wiutcareers"), "wiutcareers")
    assert v[9832] == 2500 and 9845 not in v


def _widget(ch: str, pid: int, views: str | None, service: bool = False) -> str:
    cls = "tgme_widget_message js-widget_message" + (" service_message" if service else "")
    span = f'<span class="tgme_widget_message_views">{views}</span>' if views is not None else ""
    return (
        f'<div class="tgme_widget_message_wrap"><div class="{cls}" data-post="{ch}/{pid}">'
        f'<div class="tgme_widget_message_text">post {pid}</div>'
        f'<div class="tgme_widget_message_footer">{span}</div></div></div>'
    )


def page(*widgets: str) -> str:
    return '<html><body><section class="tgme_channel_history">' + "".join(widgets) + "</section></body></html>"


def test_parse_views_synthetic_edge_cases():
    html = page(
        _widget(CH, 10, "856"),
        _widget(CH, 11, None, service=True),
        _widget(CH, 12, "3.4M"),
        _widget(CH, 13, None),  # hisoblagichsiz oddiy post
        _widget(CH, 14, "???"),  # axlat
        _widget("boshqa_kanal", 15, "5"),
    )
    assert parse_views(html, CH) == {10: 856, 12: 3_400_000}


# ------------------------------------------------------------ fetch_views

# ikki sahifali sintetik kanal: yangi sahifa 21..30, eski sahifa 11..20 (19 o'chirilgan)
NEW = page(*[_widget(CH, i, f"{i}") for i in range(21, 31)])
OLD = page(
    _widget(CH, 11, None, service=True),
    *[_widget(CH, i, f"{i}.5K") for i in range(12, 21) if i != 19],
)
PAGES = {None: NEW, 21: OLD, 11: page()}


@pytest.fixture
def fake_fetch(monkeypatch):
    calls: list = []

    async def fake(client, channel, before=None):
        calls.append(before)
        assert channel == CH
        return PAGES[before]

    monkeypatch.setattr(tw, "fetch_page", fake)
    return calls


async def test_fetch_views_first_page_only(fake_fetch):
    got = await fetch_views(DUMMY, CH, [25, 30], delay=(0, 0))
    assert got == {25: 25, 30: 30}
    assert fake_fetch == [None]


async def test_fetch_views_pages_back(fake_fetch):
    got = await fetch_views(DUMMY, CH, [12, 22, 30], delay=(0, 0))
    assert got == {12: 12500, 22: 22, 30: 30}
    assert fake_fetch == [None, 21]  # 12 eski sahifada topildi -> to'xtaydi


async def test_fetch_views_missing_id_absent_and_stops_at_min(fake_fetch):
    # 19 o'chirilgan, 11 - xizmat xabari: ikkalasi ham natijada yo'q
    got = await fetch_views(DUMMY, CH, {19, 11, 20}, delay=(0, 0))
    assert got == {20: 20500}
    # eski sahifadagi eng kichik id 11 <= min(ids) -> uchinchi sahifa so'ralmaydi
    assert fake_fetch == [None, 21]


async def test_fetch_views_stops_when_page_adds_nothing(fake_fetch):
    got = await fetch_views(DUMMY, CH, [5, 25], delay=(0, 0))
    assert got == {25: 25}
    assert fake_fetch == [None, 21, 11]  # 3-sahifa bo'sh -> to'xtaydi


async def test_fetch_views_max_pages(fake_fetch):
    got = await fetch_views(DUMMY, CH, [5, 25], max_pages=1, delay=(0, 0))
    assert got == {25: 25}
    assert fake_fetch == [None]


async def test_fetch_views_empty_ids_no_request(fake_fetch):
    assert await fetch_views(DUMMY, CH, [], delay=(0, 0)) == {}
    assert await fetch_views(DUMMY, CH, set(), delay=(0, 0)) == {}
    assert fake_fetch == []


async def test_fetch_views_sleeps_between_pages_only(fake_fetch, monkeypatch):
    sleeps: list = []

    async def fake_sleep(s):
        sleeps.append(s)

    monkeypatch.setattr(tw.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(tw.random, "uniform", lambda a, b: 3.0)
    await fetch_views(DUMMY, CH, [5], delay=(2.0, 4.0))
    assert fake_fetch == [None, 21, 11]
    assert sleeps == [3.0, 3.0]  # birinchi sahifadan oldin kutilmaydi


async def test_fetch_views_real_http_fixture_and_429():
    html = load("vacancyhub_views")

    def ok(request: httpx.Request) -> httpx.Response:
        assert request.url.params.get("before") is None
        return httpx.Response(200, text=html, request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(ok)) as client:
        got = await fetch_views(client, CH, [2, 13, 999], delay=(0, 0))
    assert set(got) == {2, 13}  # 999 yo'q; 1 (eng kichik) sahifada -> to'xtaydi

    def limited(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, headers={"Retry-After": "7"}, request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(limited)) as client:
        with pytest.raises(RateLimited) as ei:
            await fetch_views(client, CH, [2], delay=(0, 0))
    assert ei.value.retry_after == 7
