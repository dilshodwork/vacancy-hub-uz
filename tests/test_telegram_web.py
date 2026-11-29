"""app/sources/telegram_web.py testlari. Tarmoq yo'q: haqiqiy HTML fixture + httpx.MockTransport."""
from pathlib import Path

import httpx
import pytest

from app.sources import telegram_web as tw
from app.sources.telegram_web import (
    RateLimited,
    RawPost,
    TelegramWebError,
    fetch_new_posts,
    fetch_page,
    parse_page,
)

FIX = Path(__file__).parent / "fixtures"


def load(name: str) -> str:
    return (FIX / f"tg_{name}.html").read_text(encoding="utf-8")


def by_id(posts: list[RawPost]) -> dict[int, RawPost]:
    return {p.post_id: p for p in posts}


@pytest.fixture(autouse=True)
def no_delay(monkeypatch):
    monkeypatch.setattr(tw, "PAGE_DELAY", 0)


def mock_client(pages: dict, calls: list | None = None, status: int = 200, headers=None):
    """pages: {before(None|int): fixture nomi}. Ro'yxatda yo'q so'rov -> 500 (kutilmagan)."""

    def handler(request: httpx.Request) -> httpx.Response:
        before = request.url.params.get("before")
        key = int(before) if before is not None else None
        if calls is not None:
            calls.append(key)
        if status != 200:
            return httpx.Response(status, headers=headers or {}, request=request)
        if key not in pages:
            return httpx.Response(500, request=request)
        return httpx.Response(200, text=load(pages[key]), request=request)

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


# ------------------------------------------------------------ parse_page

def test_parse_ishmi_ish_basic_and_order():
    posts = parse_page(load("ishmi_ish"), "ishmi_ish")
    ids = [p.post_id for p in posts]
    assert len(posts) == 20
    assert ids == sorted(ids) and ids[0] == 9135 and ids[-1] == 9154
    p = by_id(posts)[9135]
    assert p.source == "ishmi_ish"
    assert p.url == "https://t.me/ishmi_ish/9135"
    assert p.key == "tg:ishmi_ish/9135"
    assert p.date == "2026-11-27T11:00:12+00:00"
    assert p.forwarded_from is None
    # <br> -> yangi qator
    assert p.text.startswith("🎬 Videograf kerak\n\n🏢 Kompaniya: Runking Motor Co. Ltd.")
    assert "<br" not in p.text and "\n\n\n" not in p.text
    assert p.links == ["https://tashkent.hh.uz/vacancy/139910258", "https://t.me/ishmi_ish"]


def test_hashtag_search_links_skipped_and_links_full():
    for p in parse_page(load("ishmi_ish"), "ishmi_ish"):
        for link in p.links:
            assert link.startswith(("http://", "https://", "mailto:", "tg:"))
            assert "?q=%23" not in link
        assert len(p.links) == len(set(p.links))


def test_poll_post_has_empty_text():
    p = by_id(parse_page(load("ishmi_ish"), "ishmi_ish"))[9138]
    assert p.text == "" and p.links == []
    assert p.date is not None


def test_forwarded_posts():
    posts = by_id(parse_page(load("pdpcareers"), "pdpcareers"))
    assert posts[3449].forwarded_from == "Digital.edu IT Career"
    assert posts[3449].text.startswith("Bolder Apps xalqaro IT loyihalari uchun Junior Project Manager")
    assert "https://apply.workable.com/bolderapps/j/5B5AAFFE39/" in posts[3449].links
    assert posts[3464].forwarded_from == "HR | Bito Ecosystem"
    assert "https://t.me/hr_contact_4" in posts[3464].links
    assert posts[3450].forwarded_from is None


def test_reply_preview_text_not_taken():
    posts = by_id(parse_page(load("pdpcareers"), "pdpcareers"))
    # 3452 - 3451 ga javob: faqat o'z matni
    assert posts[3452].text == "Uchrashuvga oz qolmoqda joylaringizni band qiling!"
    assert "KOREYADA" not in posts[3452].text
    # 3453 - javob + dumaloq video, o'z matni yo'q
    assert posts[3453].text == ""
    assert posts[3454].text == "Soat 15:00da uchrashuv 133-xonada boshlanadi!"


def test_media_only_and_service_messages_empty():
    posts = by_id(parse_page(load("pdpcareers"), "pdpcareers"))
    assert posts[3455].text == ""  # faqat dumaloq video
    assert posts[3460].text == ""
    assert posts[3467].text == ""  # faqat rasm
    assert posts[3457].text == ""  # "Live stream started" xizmat xabari
    assert posts[3458].text == ""
    # rasm + caption: caption olinadi, rasm havolasi emas
    assert posts[3468].text == "https://lnkd.in/p/drSRdqUs"
    assert posts[3468].links == ["https://lnkd.in/p/drSRdqUs"]
    # roundvideo <time> (0:09) emas, post sanasi
    assert posts[3455].date == "2026-11-25T09:43:00+00:00"


def test_album_text_not_duplicated_and_pin_service():
    posts = by_id(parse_page(load("wiutcareers"), "wiutcareers"))
    assert sorted(posts) == [9830, 9831, 9832, 9833, 9835, 9836, 9844, 9845, 9846]
    album = posts[9836]  # matn div ichida div
    assert album.text.startswith("🎤 On 25th of November, WIUT Career Centre hosted")
    assert album.text.count("On 25th of November") == 1
    assert posts[9845].text == ""  # "... pinned a photo"
    assert posts[9835].forwarded_from == "180dcuzbekistan"


def test_album_member_ids_counted_internally():
    _, max_id = tw._parse(load("wiutcareers"), "wiutcareers")
    assert max_id == 9850  # 9846 albomi 9846..9850


def test_channel_name_case_uses_configured_name():
    html = load("ishmi_ish").replace('data-post="ishmi_ish/', 'data-post="IshMi_Ish/')
    p = parse_page(html, "ishmi_ish")[0]
    assert p.source == "ishmi_ish"
    assert p.url == "https://t.me/ishmi_ish/9135"
    assert p.key == "tg:ishmi_ish/9135"


def test_relative_links_resolved_and_deduped():
    html = """<div class="tgme_channel_history">
    <div class="tgme_widget_message js-widget_message" data-post="Kanal/5">
      <div class="tgme_widget_message_bubble">
        <div class="tgme_widget_message_text js-message_text">Salom<br/>dunyo
          <a href="/hr_admin">x</a> <a href="https://t.me/hr_admin">y</a>
          <a href="mailto:hr@ex.uz">hr@ex.uz</a> <a href="?q=%23ish">#ish</a>
          <a href="javascript:void(0)">z</a></div>
        <div class="tgme_widget_message_footer"><a class="tgme_widget_message_date" href="https://t.me/Kanal/5">
          <time datetime="2026-11-28T10:00:00+00:00" class="time">10:00</time></a></div>
      </div></div></div>"""
    p = parse_page(html, "kanal")[0]
    assert p.text.startswith("Salom\ndunyo")
    assert p.links == ["https://t.me/hr_admin", "mailto:hr@ex.uz"]
    assert p.date == "2026-11-28T10:00:00+00:00"
    assert p.source == "kanal"


def test_empty_html():
    assert parse_page("<html></html>", "x") == []


# ------------------------------------------------------------ fetch_page

async def test_fetch_page_ok_and_params():
    calls = []
    seen_ua = []

    def handler(request):
        calls.append(str(request.url))
        seen_ua.append(request.headers.get("user-agent", ""))
        return httpx.Response(200, text=load("ishmi_ish_before"), request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
        html = await fetch_page(c, "ishmi_ish", before=9135)
    assert "tgme_widget_message" in html
    assert calls == ["https://t.me/s/ishmi_ish?before=9135"]
    assert "Mozilla/5.0" in seen_ua[0]


async def test_fetch_page_429_with_retry_after():
    async with mock_client({}, status=429, headers={"Retry-After": "17"}) as c:
        with pytest.raises(RateLimited) as ei:
            await fetch_page(c, "ishmi_ish")
    assert ei.value.retry_after == 17
    assert isinstance(ei.value, TelegramWebError)


async def test_fetch_page_429_default_retry_after():
    async with mock_client({}, status=429) as c:
        with pytest.raises(RateLimited) as ei:
            await fetch_page(c, "ishmi_ish")
    assert ei.value.retry_after == 60


async def test_disabled_preview_redirect_raises():
    # haqiqiy xatti-harakat: t.me/s/<yo'q kanal> -> 302 Location: https://t.me/<kanal>
    def handler(request):
        if request.url.path.startswith("/s/"):
            return httpx.Response(302, headers={"Location": "https://t.me/nochannel"}, request=request)
        return httpx.Response(200, text="<html>profile</html>", request=request)

    for follow in (False, True):  # mijoz yo'naltirishga ergashsa ham xato
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=follow) as c:
            with pytest.raises(TelegramWebError) as ei:
                await fetch_page(c, "nochannel")
        assert not isinstance(ei.value, RateLimited)


async def test_fetch_page_http_error_and_network_error():
    async with mock_client({}, status=500) as c:
        with pytest.raises(TelegramWebError):
            await fetch_page(c, "x")

    def boom(request):
        raise httpx.ConnectTimeout("timeout", request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(boom)) as c:
        with pytest.raises(TelegramWebError):
            await fetch_page(c, "x")


async def test_fetch_page_200_without_posts_block_raises():
    def handler(request):
        return httpx.Response(200, text="<html><body>tgme_page</body></html>", request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
        with pytest.raises(TelegramWebError):
            await fetch_page(c, "x")


# ------------------------------------------------------------ fetch_new_posts

async def test_first_run_backfill_zero():
    calls = []
    async with mock_client({None: "ishmi_ish"}, calls) as c:
        posts, last = await fetch_new_posts(c, "ishmi_ish", None)
    assert posts == []
    assert last == 9154
    assert calls == [None]


async def test_first_run_backfill_n():
    async with mock_client({None: "ishmi_ish"}) as c:
        posts, last = await fetch_new_posts(c, "ishmi_ish", None, backfill=3)
    assert [p.post_id for p in posts] == [9152, 9153, 9154]
    assert last == 9154


async def test_first_run_backfill_skips_empty_text():
    # 9151 - so'rovnoma (matnsiz), hisobga kirmaydi
    async with mock_client({None: "ishmi_ish"}) as c:
        posts, _ = await fetch_new_posts(c, "ishmi_ish", None, backfill=4)
    assert [p.post_id for p in posts] == [9150, 9152, 9153, 9154]
    assert all(p.text for p in posts)


async def test_first_run_backfill_larger_than_page_pages_back():
    calls = []
    async with mock_client({None: "ishmi_ish", 9135: "ishmi_ish_before"}, calls) as c:
        posts, last = await fetch_new_posts(c, "ishmi_ish", None, backfill=25, max_pages=2)
    assert calls == [None, 9135]
    assert len(posts) == 25
    assert posts[-1].post_id == 9154 and last == 9154
    ids = [p.post_id for p in posts]
    assert ids == sorted(ids)


async def test_first_run_album_last_id():
    async with mock_client({None: "wiutcareers"}) as c:
        posts, last = await fetch_new_posts(c, "wiutcareers", None)
    assert posts == [] and last == 9850


async def test_normal_increment():
    calls = []
    async with mock_client({None: "ishmi_ish"}, calls) as c:
        posts, last = await fetch_new_posts(c, "ishmi_ish", 9148)
    # 9151 matnsiz -> chiqmaydi
    assert [p.post_id for p in posts] == [9149, 9150, 9152, 9153, 9154]
    assert last == 9154
    assert calls == [None]


async def test_no_new_posts():
    async with mock_client({None: "ishmi_ish"}) as c:
        posts, last = await fetch_new_posts(c, "ishmi_ish", 9154)
    assert posts == [] and last == 9154


async def test_last_id_newer_than_page_kept():
    async with mock_client({None: "ishmi_ish"}) as c:
        posts, last = await fetch_new_posts(c, "ishmi_ish", 9999)
    assert posts == [] and last == 9999


async def test_last_id_exactly_before_page_no_paging():
    calls = []
    async with mock_client({None: "ishmi_ish"}, calls) as c:
        posts, last = await fetch_new_posts(c, "ishmi_ish", 9134)
    assert calls == [None]
    assert posts[0].post_id == 9135 and last == 9154


async def test_gap_paging_with_before():
    calls = []
    async with mock_client({None: "ishmi_ish", 9135: "ishmi_ish_before"}, calls) as c:
        posts, last = await fetch_new_posts(c, "ishmi_ish", 9120)
    assert calls == [None, 9135]
    ids = [p.post_id for p in posts]
    assert ids == sorted(ids)
    assert ids[0] == 9122  # 9121 - so'rovnoma
    assert 9121 not in ids and 9120 not in ids
    assert 9134 in ids and 9135 in ids and ids[-1] == 9154
    assert len(ids) == len(set(ids))
    assert last == 9154


async def test_gap_paging_max_pages_cap():
    calls = []
    async with mock_client({None: "ishmi_ish", 9135: "ishmi_ish_before"}, calls) as c:
        posts, last = await fetch_new_posts(c, "ishmi_ish", 9000, max_pages=2)
    # 3-sahifa (before=9114) so'ralmaydi
    assert calls == [None, 9135]
    assert [p.post_id for p in posts][0] == 9114
    assert last == 9154


async def test_gap_paging_max_pages_one():
    calls = []
    async with mock_client({None: "ishmi_ish"}, calls) as c:
        posts, last = await fetch_new_posts(c, "ishmi_ish", 9000, max_pages=1)
    assert calls == [None]
    assert posts[0].post_id == 9135 and last == 9154


async def test_gap_paging_album_page():
    calls = []
    async with mock_client({None: "wiutcareers", 9830: "wiutcareers_before"}, calls) as c:
        posts, last = await fetch_new_posts(c, "wiutcareers", 9815)
    assert calls == [None, 9830]
    ids = [p.post_id for p in posts]
    # 9810 albomi (id <= 9815) va 9845 (pin) chiqmaydi
    assert ids[0] == 9820 and 9810 not in ids and 9845 not in ids
    assert last == 9850


async def test_fetch_new_posts_propagates_rate_limit():
    async with mock_client({}, status=429, headers={"Retry-After": "5"}) as c:
        with pytest.raises(RateLimited):
            await fetch_new_posts(c, "ishmi_ish", 100)
