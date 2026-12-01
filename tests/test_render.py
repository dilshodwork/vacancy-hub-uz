"""app/render.py testlari (TZ §8, §8.1)."""
import re

import pytest

from app.render import (
    MAX_LEN,
    esc,
    find_map_link,
    format_salary,
    hashtags,
    map_link,
    render_vacancy,
)
from app.schema import Vacancy

MAP_URL = "https://yandex.uz/maps/-/CDabc123"
APPLY_URL = "https://forms.example.uz/apply"
SOURCE_URL = "https://t.me/ishmi_ish/123"


def V(**kw) -> Vacancy:
    base = {"title": "Sotuvchi", "category": "sales"}
    base.update(kw)
    return Vacancy(**base)


def full_vacancy() -> Vacancy:
    return Vacancy(
        title="Frontend Developer",
        category="it",
        level="middle",
        company="Example LLC",
        salary_from=8_000_000,
        salary_to=12_000_000,
        salary_currency="UZS",
        city="Toshkent",
        address="Chilonzor tumani, Bunyodkor ko'chasi 1",
        landmark="Bunyodkor metro bekati",
        work_format="hybrid",
        employment_type="full_time",
        schedule="Du–Ju, 9:00–18:00",
        experience="2 yildan",
        requirements=["React, TypeScript — 2+ yil", "REST API bilan ishlash"],
        responsibilities=["Yangi sahifalarni ishlab chiqish"],
        conditions=["Rasmiy ishga joylashish", "Moslashuvchan grafik"],
        phones=["+998 90 123 45 67"],
        telegram_contacts=["@example_hr"],
        emails=["hr@example.uz"],
        apply_links=[APPLY_URL],
        deadline="15-dekabrgacha",
    )


FULL_EXPECTED = f"""<b>Frontend Developer (Middle)</b>
Example LLC

💰 <b>Maosh:</b> 8 000 000 – 12 000 000 so'm
📍 <b>Joy:</b> Toshkent, Chilonzor tumani, Bunyodkor ko'chasi 1 · <a href="{MAP_URL}">xarita</a>
🧭 <b>Mo'ljal:</b> Bunyodkor metro bekati
🏢 <b>Format:</b> Gibrid · To'liq stavka
🕘 <b>Ish vaqti:</b> Du–Ju, 9:00–18:00
🎓 <b>Tajriba:</b> 2 yildan

📌 <b>Talablar</b>
• React, TypeScript — 2+ yil
• REST API bilan ishlash

🛠 <b>Vazifalar</b>
• Yangi sahifalarni ishlab chiqish

🎁 <b>Sharoitlar</b>
• Rasmiy ishga joylashish
• Moslashuvchan grafik

📞 <b>Aloqa:</b> +998 90 123 45 67, @example_hr
✉️ <b>Email:</b> hr@example.uz
📝 <b>Ariza:</b> <a href="{APPLY_URL}">havola</a>
⏳ <b>Muddat:</b> 15-dekabrgacha
<a href="{SOURCE_URL}">Manba</a>
<i>Murojaatda Vacancy Hub'dan topganingizni ayting.</i>

#IT #middle #gibrid #Toshkent"""

MINIMAL_EXPECTED = """<b>Sotuvchi</b>

📞 <b>Aloqa:</b> +998 90 123 45 67
<i>Murojaatda Vacancy Hub'dan topganingizni ayting.</i>

#savdo"""


def assert_clean(text: str):
    """Umumiy qoidalar: 2+ ketma-ket bo'sh qator yo'q, chetlarda bo'shliq yo'q, limit."""
    assert "\n\n\n" not in text
    assert text == text.strip()
    assert all(ln == ln.rstrip() for ln in text.split("\n"))
    assert len(text) <= MAX_LEN


# ---------------------------------------------------------------- to'liq va minimal

def test_full_template_matches_tz_example():
    out = render_vacancy(full_vacancy(), source_url=SOURCE_URL, show_source=True,
                         post_urls=[APPLY_URL, MAP_URL])
    assert out == FULL_EXPECTED
    assert_clean(out)


def test_minimal_exact():
    out = render_vacancy(V(phones=["+998 90 123 45 67"]), source_url=None, show_source=True)
    assert out == MINIMAL_EXPECTED


def test_minimal_with_source():
    out = render_vacancy(V(phones=["+998 90 123 45 67"]), source_url=SOURCE_URL, show_source=True)
    assert out == (
        "<b>Sotuvchi</b>\n\n"
        "📞 <b>Aloqa:</b> +998 90 123 45 67\n"
        f'<a href="{SOURCE_URL}">Manba</a>\n'
        "<i>Murojaatda Vacancy Hub'dan topganingizni ayting.</i>\n\n"
        "#savdo"
    )


def test_show_source_false_hides_manba():
    out = render_vacancy(full_vacancy(), source_url=SOURCE_URL, show_source=False,
                         post_urls=[MAP_URL])
    assert "Manba" not in out
    assert SOURCE_URL not in out
    assert out == FULL_EXPECTED.replace(f'<a href="{SOURCE_URL}">Manba</a>\n', "")


def test_partial_blocks_no_empty_lines():
    # faqat talablar bor, vazifa va sharoit yo'q; info blokida faqat oylik
    v = V(salary_negotiable=True, requirements=["Muloqot qobiliyati"], emails=["a@b.uz"])
    out = render_vacancy(v, source_url=None, show_source=False)
    assert out == (
        "<b>Sotuvchi</b>\n\n"
        "💰 <b>Maosh:</b> Kelishiladi\n\n"
        "📌 <b>Talablar</b>\n"
        "• Muloqot qobiliyati\n\n"
        "✉️ <b>Email:</b> a@b.uz\n"
        "<i>Murojaatda Vacancy Hub'dan topganingizni ayting.</i>\n\n"
        "#savdo"
    )


def test_no_contact_block_when_empty():
    out = render_vacancy(V(), source_url=None, show_source=True)
    assert out == "<b>Sotuvchi</b>\n\n#savdo"


@pytest.mark.parametrize("kw", [
    {},
    {"company": "X"},
    {"conditions": ["a"]},
    {"responsibilities": ["a"], "phones": ["+998 90 123 45 67"]},
    {"city": "Toshkent", "work_format": "remote"},
    {"deadline": "ertaga"},
    {"experience": "1 yil", "conditions": ["c"], "apply_links": ["https://x.uz"]},
    {"title": "  Kassir  ", "company": "  ", "schedule": "", "requirements": ["", "  "]},
])
def test_never_triple_newline(kw):
    for show in (True, False):
        out = render_vacancy(V(**kw), source_url=SOURCE_URL, show_source=show)
        assert_clean(out)
        assert "<b></b>" not in out
        # qiymatsiz qator yo'q: ':</b>' bilan tugagan qator faqat ro'yxat sarlavhasi bo'ladi
        lines = out.split("\n")
        for i, ln in enumerate(lines):
            if ln.endswith(":</b>"):
                assert i + 1 < len(lines) and lines[i + 1].startswith("• ")


def test_title_level_labels():
    assert render_vacancy(V(level="intern"), source_url=None, show_source=False).startswith(
        "<b>Sotuvchi (Stajyor)</b>")
    assert render_vacancy(V(level="lead"), source_url=None, show_source=False).startswith(
        "<b>Sotuvchi (Lead)</b>")
    # sarlavhada daraja allaqachon bo'lsa, qavsda takrorlanmaydi
    out = render_vacancy(V(title="Senior Python Developer", category="it", level="senior"),
                         source_url=None, show_source=False)
    assert out.startswith("<b>Senior Python Developer</b>")


def test_format_and_employment_labels():
    out = render_vacancy(V(work_format="office", employment_type="internship"),
                         source_url=None, show_source=False)
    assert "🏢 <b>Format:</b> Ofisda · Amaliyot (stajirovka)" in out
    out = render_vacancy(V(work_format="remote", employment_type="shift"),
                         source_url=None, show_source=False)
    assert "🏢 <b>Format:</b> Masofaviy · Smenali ish" in out
    out = render_vacancy(V(employment_type="part_time"), source_url=None, show_source=False)
    assert "Yarim stavka" in out
    out = render_vacancy(V(employment_type="project"), source_url=None, show_source=False)
    assert "Loyiha asosida" in out


def test_multiple_contacts_joined():
    v = V(phones=["+998 90 123 45 67", "+998 91 765 43 21"],
          telegram_contacts=["@hr_one", "https://t.me/hr_two"],
          emails=["a@x.uz", "b@x.uz"],
          apply_links=["https://first.uz/a", "https://second.uz/b"])
    out = render_vacancy(v, source_url=None, show_source=False)
    assert "📞 <b>Aloqa:</b> +998 90 123 45 67, +998 91 765 43 21, @hr_one, @hr_two" in out
    assert "✉️ <b>Email:</b> a@x.uz, b@x.uz" in out
    # faqat birinchi ariza havolasi
    assert out.count("📝 <b>Ariza:</b>") == 1
    assert 'href="https://first.uz/a"' in out
    assert "second.uz" not in out


# ---------------------------------------------------------------- oylik

@pytest.mark.parametrize("kw,expected", [
    ({"salary_from": 8_000_000, "salary_to": 12_000_000, "salary_currency": "UZS"},
     "8 000 000 – 12 000 000 so'm"),
    ({"salary_from": 1000, "salary_to": 1500, "salary_currency": "USD"}, "1 000 – 1 500$"),
    ({"salary_from": 8_000_000, "salary_currency": "UZS"}, "8 000 000 so'm dan"),
    ({"salary_to": 12_000_000, "salary_currency": "UZS"}, "12 000 000 so'm gacha"),
    ({"salary_from": 10_000_000, "salary_to": 10_000_000, "salary_currency": "UZS"},
     "10 000 000 so'm"),
    ({"salary_from": 1000, "salary_currency": "USD"}, "1 000$ dan"),
    ({"salary_from": 800, "salary_to": 1200, "salary_currency": "EUR"}, "800 – 1 200€"),
    ({"salary_from": 50_000, "salary_to": 80_000, "salary_currency": "RUB"}, "50 000 – 80 000 rubl"),
    ({"salary_negotiable": True}, "Kelishiladi"),
    ({"salary_negotiable": True, "salary_from": 5_000_000, "salary_currency": "UZS"},
     "5 000 000 so'm dan"),
    ({}, None),
    ({"salary_currency": "UZS"}, None),
])
def test_format_salary(kw, expected):
    assert format_salary(V(**kw)) == expected


def test_salary_line_absent_when_none():
    out = render_vacancy(V(phones=["+998 90 123 45 67"]), source_url=None, show_source=False)
    assert "Oylik" not in out


# ---------------------------------------------------------------- manzil

def test_address_city_not_repeated():
    out = render_vacancy(V(city="Toshkent", address="toshkent sh., Yunusobod 4"),
                         source_url=None, show_source=False)
    assert "📍 <b>Joy:</b> toshkent sh., Yunusobod 4" in out
    out = render_vacancy(V(city="Samarqand"), source_url=None, show_source=False)
    assert "📍 <b>Joy:</b> Samarqand" in out
    out = render_vacancy(V(address="Yunusobod 4"), source_url=None, show_source=False)
    assert "📍 <b>Joy:</b> Yunusobod 4" in out


# ---------------------------------------------------------------- xarita

@pytest.mark.parametrize("url", [
    "https://www.google.com/maps/place/Tashkent",
    "https://google.com/maps?q=41.3,69.2",
    "https://maps.app.goo.gl/AbCdEf",
    "https://goo.gl/maps/xyz",
    "https://yandex.uz/maps/10335/tashkent/?ll=69.2",
    "https://yandex.ru/maps/-/CCUabc",
    "https://yandex.com/maps/org/123",
    "https://yandex.kz/-/CDq1",
    "https://2gis.uz/tashkent/firm/123",
    "https://go.2gis.com/abc",
    "yandex.uz/maps/-/CDabc",
])
def test_find_map_link_positive(url):
    found = find_map_link(["https://example.uz", url])
    assert found is not None
    assert found.endswith(url.split("://")[-1])


@pytest.mark.parametrize("url", [
    "https://example.uz/maps",
    "https://t.me/ishmi_ish/1",
    "https://google.com/search?q=maps",
    "https://goo.gl/abc",
    "https://yandex.uz/search?text=x",
    "",
])
def test_find_map_link_negative(url):
    assert find_map_link([url]) is None


def test_find_map_link_first_and_empty():
    assert find_map_link([]) is None
    assert find_map_link(["https://2gis.uz/a", MAP_URL]) == "https://2gis.uz/a"


def test_map_remote_none():
    v = V(work_format="remote", city="Toshkent", address="Chilonzor 1")
    assert map_link(v, [MAP_URL], "yandex") is None
    out = render_vacancy(v, source_url=None, show_source=False, post_urls=[MAP_URL])
    assert "Xaritada" not in out


def test_map_only_city_none():
    v = V(city="Toshkent", work_format="office")
    assert map_link(v, [], "yandex") is None
    assert map_link(V(), [], "google") is None


def test_map_ready_link_preferred():
    v = V(city="Toshkent", address="Chilonzor 1")
    assert map_link(v, ["https://x.uz", MAP_URL], "google") == MAP_URL
    # manzil bo'lmasa ham tayyor havola olinadi
    assert map_link(V(city="Toshkent"), [MAP_URL], "yandex") == MAP_URL


def test_map_yandex_search():
    v = V(city="Toshkent", address="Chilonzor tumani, Bunyodkor 1")
    url = map_link(v, [], "yandex")
    assert url == ("https://yandex.uz/maps/?text="
                   "Chilonzor%20tumani%2C%20Bunyodkor%201%2C%20Toshkent")


def test_map_google_search_and_escaped_href():
    v = V(city="Toshkent", address="Chilonzor 1")
    url = map_link(v, [], "google")
    assert url == "https://www.google.com/maps/search/?api=1&query=Chilonzor%201%2C%20Toshkent"
    out = render_vacancy(v, source_url=None, show_source=False, map_provider="google")
    assert ('<a href="https://www.google.com/maps/search/?api=1&amp;query='
            'Chilonzor%201%2C%20Toshkent">xarita</a>') in out


def test_map_city_inside_address_not_repeated():
    v = V(city="Toshkent", address="Toshkent, Chilonzor 1")
    assert map_link(v, [], "yandex") == "https://yandex.uz/maps/?text=Toshkent%2C%20Chilonzor%201"


# ---------------------------------------------------------------- ekranlash

def test_esc():
    assert esc('a & b < c > d "e" so\'m') == "a &amp; b &lt; c &gt; d &quot;e&quot; so'm"
    assert esc(None) == ""


def test_escaping_in_render():
    v = V(title='Sotuvchi <script>', company='"Ali & Vali" MChJ', landmark="Ko'k bozor",
          requirements=["<b>bold</b>"], apply_links=['https://x.uz/?a=1&b="2"'])
    out = render_vacancy(v, source_url="https://t.me/a/1?x=1&y=2", show_source=True)
    assert "<script>" not in out
    assert "<b>Sotuvchi &lt;script&gt;</b>" in out
    assert "\n&quot;Ali &amp; Vali&quot; MChJ\n" in out
    assert "🧭 <b>Mo'ljal:</b> Ko'k bozor" in out  # apostrof ekranlanmaydi
    assert "• &lt;b&gt;bold&lt;/b&gt;" in out
    assert 'href="https://x.uz/?a=1&amp;b=&quot;2&quot;"' in out
    assert 'href="https://t.me/a/1?x=1&amp;y=2"' in out
    assert "&#39;" not in out and "&#x27;" not in out


# ---------------------------------------------------------------- heshteglar

def test_hashtags_order_full():
    assert hashtags(full_vacancy()) == "#IT #middle #gibrid #Toshkent"


def test_hashtags_intern_internship_no_dupes():
    v = V(category="finance", level="intern", employment_type="internship",
          work_format="office", city="Farg'ona viloyati")
    assert hashtags(v) == "#buxgalteriya #stajyor #ofisda #amaliyot #Fargona"
    tags = hashtags(v).split()
    assert len(tags) == len(set(tags))


def test_hashtags_city_variants():
    assert hashtags(V(city="farg'ona")) == "#savdo #Fargona"
    assert hashtags(V(city="Farg‘ona")) == "#savdo #Fargona"
    assert hashtags(V(city="TOSHKENT shahri")) == "#savdo #Toshkent"
    assert hashtags(V(city="Toshkent", work_format="remote")) == "#savdo #masofaviy"
    assert hashtags(V(employment_type="internship")) == "#savdo #amaliyot"
    assert hashtags(V(category="hr_admin", work_format="office")) == "#ofis #ofisda"


def test_hashtags_no_dupes_when_city_equals_tag():
    # shahar nomi toifa heshtegi bilan bir xil chiqsa ham takrorlanmaydi
    tags = hashtags(V(category="it", city="it")).split()
    assert tags == ["#IT"]


# ---------------------------------------------------------------- uzunlik limiti

def test_limit_trims_longest_list():
    long_item = "Juda uzun talab matni " * 6  # ~130 belgi
    v = full_vacancy().model_copy(update={
        "requirements": [f"{i} {long_item}" for i in range(40)],
        "responsibilities": [f"{i} vazifa" for i in range(5)],
        "conditions": ["Rasmiy ishga joylashish"],
    })
    out = render_vacancy(v, source_url=SOURCE_URL, show_source=True, post_urls=[MAP_URL])
    assert len(out) <= MAX_LEN
    assert len(out.encode("utf-16-le")) // 2 <= MAX_LEN
    assert_clean(out)
    # qisqa ro'yxatlar to'liq qoldi, uzun ro'yxat oxiridan kesildi
    for i in range(5):
        assert f"• {i} vazifa" in out
    assert "• 0 Juda uzun" in out
    assert "• 39 Juda uzun" not in out
    # oxirgi qismlar (aloqa, heshteg) saqlanadi
    assert out.endswith("#IT #middle #gibrid #Toshkent")
    assert "📞 <b>Aloqa:</b>" in out
    # ochiq teglar yo'q
    assert out.count("<b>") == out.count("</b>")
    assert out.count("<a ") == out.count("</a>")


def test_limit_trims_all_lists_in_turn():
    v = V(phones=["+998 90 123 45 67"],
          requirements=["r" * 300] * 8,
          responsibilities=["s" * 300] * 8,
          conditions=["c" * 300] * 8)
    out = render_vacancy(v, source_url=None, show_source=False)
    assert len(out) <= MAX_LEN
    assert_clean(out)
    assert out.endswith("#savdo")


def test_limit_safe_truncate_without_breaking_tags():
    # ro'yxatlar yo'q, lekin bitta maydon juda uzun -> xavfsiz qisqartirish
    v = V(company="A&B " * 2000, phones=["+998 90 123 45 67"])
    out = render_vacancy(v, source_url=SOURCE_URL, show_source=True)
    assert len(out.encode("utf-16-le")) // 2 <= MAX_LEN
    assert out.count("<b>") == out.count("</b>")
    assert "\n\n\n" not in out
    # entity bo'linmagan
    assert not re.search(r"&(?!amp;|lt;|gt;|quot;)", out)
    assert "…" in out


def test_short_post_untouched_by_limit():
    out = render_vacancy(full_vacancy(), source_url=SOURCE_URL, show_source=True,
                         post_urls=[MAP_URL])
    assert "…" not in out


# ---------------------------------------------------------------- post tugmalari

from app.render import ALERT_LABEL, APPLY_LABEL, HH_LABEL, WRITE_LABEL, post_buttons


def test_buttons_apply_link_first_then_alert():
    rows = post_buttons({"apply_links": ["first.uz/a", "https://second.uz"], "telegram_contacts": ["@hr_one"]},
                        bot_username="@VacancyHubUzBot")
    assert rows == [[(APPLY_LABEL, "https://first.uz/a")],
                    [(ALERT_LABEL, "https://t.me/VacancyHubUzBot?start=alert")]]


def test_buttons_telegram_when_no_link():
    rows = post_buttons({"apply_links": ["mailto:a@b.uz", "tel:+998901000001"],
                         "telegram_contacts": ["https://t.me/hr_contact_1"]})
    assert rows == [[(WRITE_LABEL, "https://t.me/hr_contact_1")]]


def test_buttons_phone_only_has_no_apply():
    assert post_buttons({"phones": ["+998 90 100 00 01"]}, bot_username="VacancyHubUzBot") == [
        [(ALERT_LABEL, "https://t.me/VacancyHubUzBot?start=alert")]]
    assert post_buttons({"phones": ["+998 90 100 00 01"]}) == []


def test_buttons_hh_label():
    rows = post_buttons({"apply_links": ["https://hh.uz/vacancy/1"]}, hh_url="https://hh.uz/vacancy/1")
    assert rows == [[(HH_LABEL, "https://hh.uz/vacancy/1")]]


def test_button_labels_fit_phone():
    # 390 px kenglikda bitta tugma qatoriga ~40 belgi sig'adi
    for label in (APPLY_LABEL, WRITE_LABEL, HH_LABEL, ALERT_LABEL):
        assert len(label) <= 36


def test_attribution_only_with_contact():
    assert "Vacancy Hub'dan" not in render_vacancy(V(), source_url=None, show_source=False)
    assert "Vacancy Hub'dan" in render_vacancy(V(emails=["a@b.uz"]), source_url=None, show_source=False)


def test_feed_preview_is_title_then_company():
    out = render_vacancy(V(company="Baland MChJ", salary_from=5_000_000, salary_currency="UZS"),
                         source_url=None, show_source=False)
    assert out.split("\n")[:2] == ["<b>Sotuvchi</b>", "Baland MChJ"]
