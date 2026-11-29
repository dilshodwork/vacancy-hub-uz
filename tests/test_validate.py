"""validate testlari (TZ §6.5)."""
import hashlib

import pytest

from app.schema import Category, Currency, Vacancy
from app.validate import clean_vacancy, contact_hashes, extract_phones, has_contact, normalize_phone

NORM = "+998 90 123 45 67"


def make(**kw) -> Vacancy:
    kw.setdefault("title", "Sotuvchi")
    kw.setdefault("category", Category.sales)
    return Vacancy(**kw)


def clean(v, text, links=None, source="ishmi_ish", single=True):
    return clean_vacancy(v, post_text=text, links=links or [], source_channel=source,
                         single_vacancy=single)


# ---- normalize_phone ----
@pytest.mark.parametrize("raw", [
    "+998 90 123 45 67",
    "998901234567",
    "90-123-45-67",
    "(90) 123 45 67",
    "+998(90)123-45-67",
    "901234567",
    "+998901234567",
    "+998 90 123-45-67",
    "90 123 4567",
])
def test_normalize_phone_formats(raw):
    assert normalize_phone(raw) == NORM


@pytest.mark.parametrize("raw", [
    "", "12345", "+7 912 345 67 89", "0012345678", "123456789012", "+998 12 345 67 89",
    "900000000",
])
def test_normalize_phone_rejects(raw):
    assert normalize_phone(raw) is None


def test_normalize_phone_landline():
    assert normalize_phone("+998 71 200 00 01") == "+998 71 200 00 01"


# ---- extract_phones ----
def test_extract_phones_all_formats():
    text = (
        "Aloqa: +998 90 123 45 67, 998911234567\n"
        "yoki 93-123-45-67, (94) 123 45 67, +998(95)123-45-67 va 971234567."
    )
    assert extract_phones(text) == [
        "+998 90 123 45 67", "+998 91 123 45 67", "+998 93 123 45 67",
        "+998 94 123 45 67", "+998 95 123 45 67", "+998 97 123 45 67",
    ]


def test_extract_phones_dedup():
    assert extract_phones("+998901234567 yoki 90 123 45 67") == [NORM]


@pytest.mark.parametrize("text", [
    "Oylik 5000000 so'm",
    "Oylik 500 000 000 so'm",
    "Oylik 950500000 so'm",
    "Sana: 12.05.2026, soat 09:30",
    "ID 123456789012345 buyurtma",
    "Karta 8600 1234 5678 9012",
    "Ish haqi 3 500 000 - 5 000 000 sum",
])
def test_extract_phones_ignores_non_phones(text):
    assert extract_phones(text) == []


# ---- clean_vacancy: telefon ----
def test_ai_invented_phone_removed():
    text = "Sotuvchi kerak. Tel: +998 90 123 45 67"
    v = make(phones=["+998 90 123 45 67", "+998 99 765 43 21"])
    out = clean(v, text)
    assert out.phones == [NORM]


def test_phone_kept_with_different_separators():
    v = make(phones=["+998901234567"])
    assert clean(v, "Tel: 90.123.45.67", single=False).phones == [NORM]
    assert clean(v, "Tel: (90) 123-45-67", single=False).phones == [NORM]


def test_invalid_phone_dropped():
    v = make(phones=["call me", "12345"])
    assert clean(v, "Sotuvchi kerak, call me 12345", single=False).phones == []


def test_regex_fallback_for_single_vacancy():
    text = "Sotuvchi kerak. Murojaat: 90-123-45-67 yoki +998 91 765 43 21"
    out = clean(make(), text, single=True)
    assert out.phones == [NORM, "+998 91 765 43 21"]


def test_no_regex_fallback_for_multi_vacancy():
    text = "Sotuvchi va kassir kerak. Murojaat: 90-123-45-67"
    assert clean(make(), text, single=False).phones == []


def test_fallback_when_ai_phones_were_all_invented():
    text = "Sotuvchi kerak. Murojaat: 90-123-45-67"
    out = clean(make(phones=["+998 99 000 11 22"]), text, single=True)
    assert out.phones == [NORM]


def test_phone_from_links_kept():
    v = make(phones=["+998901234567"])
    out = clean(v, "Sotuvchi kerak, WhatsApp orqali yozing", links=["https://wa.me/998901234567"],
                single=False)
    assert out.phones == [NORM]


# ---- clean_vacancy: telegram ----
def test_telegram_invented_removed_and_normalized():
    text = "Rezyume yuboring: @Aziz_HR yoki https://t.me/jobs_manager"
    v = make(telegram_contacts=["@aziz_hr", "t.me/jobs_manager", "@fake_person", "https://t.me/s/ghost_user"])
    out = clean(v, text)
    assert out.telegram_contacts == ["@aziz_hr", "@jobs_manager"]


def test_telegram_prefix_not_enough():
    # @aziz matnda yo'q, faqat @aziz_hr bor
    out = clean(make(telegram_contacts=["@aziz"]), "Yozing: @aziz_hr")
    assert out.telegram_contacts == []


def test_telegram_email_domain_not_username():
    out = clean(make(telegram_contacts=["@company"]), "Email: hr@company.uz")
    assert out.telegram_contacts == []


def test_telegram_from_links():
    out = clean(make(telegram_contacts=["@hr_manager"]), "Batafsil havolada",
                links=["https://t.me/hr_manager"])
    assert out.telegram_contacts == ["@hr_manager"]


def test_source_channel_excluded():
    text = "Sotuvchi kerak. @ishmi_ish kanaliga obuna bo'ling, reklama: @ishmi_ish_bot. HR: @aziz_hr"
    v = make(telegram_contacts=["@ishmi_ish", "@ISHMI_ISH_bot", "@aziz_hr"])
    out = clean(v, text, source="ishmi_ish")
    assert out.telegram_contacts == ["@aziz_hr"]
    out = clean(v, text, source="@Ishmi_Ish")
    assert out.telegram_contacts == ["@aziz_hr"]


def test_source_channel_link_excluded_from_apply_links():
    text = "Batafsil: https://t.me/ishmi_ish/123 va https://forms.gle/abc"
    v = make(apply_links=["https://t.me/ishmi_ish/123", "https://forms.gle/abc"])
    out = clean(v, text, source="ishmi_ish")
    assert out.apply_links == ["https://forms.gle/abc"]


def test_telegram_dedup_case_insensitive():
    out = clean(make(telegram_contacts=["@Aziz_HR", "@aziz_hr"]), "Yozing: @aziz_hr")
    assert out.telegram_contacts == ["@Aziz_HR"]


# ---- clean_vacancy: email / havola ----
def test_email_and_links_checked():
    text = "Rezyume: HR@Company.uz, ariza: forms.gle/abc"
    v = make(emails=["hr@company.uz", "fake@mail.ru"],
             apply_links=["https://forms.gle/abc", "https://invented.uz/apply"])
    out = clean(v, text)
    assert out.emails == ["hr@company.uz"]
    assert out.apply_links == ["https://forms.gle/abc"]


def test_apply_link_from_links_list():
    v = make(apply_links=["https://hh.uz/vacancy/1"])
    out = clean(v, "Batafsil havolada", links=["https://hh.uz/vacancy/1"])
    assert out.apply_links == ["https://hh.uz/vacancy/1"]


def test_email_from_links_list():
    out = clean(make(emails=["jobs@firm.uz"]), "Batafsil", links=["mailto:jobs@firm.uz"])
    assert out.emails == ["jobs@firm.uz"]


# ---- has_contact ----
def test_email_only_has_contact():
    out = clean(make(emails=["hr@company.uz"]), "Sotuvchi kerak. Rezyume: hr@company.uz", single=True)
    assert out.phones == [] and out.telegram_contacts == []
    assert has_contact(out) is True


def test_no_contact():
    out = clean(make(phones=["+998901234567"], telegram_contacts=["@ghost_user"]),
                "Sotuvchi kerak, batafsil rasmda", single=True)
    assert has_contact(out) is False
    assert has_contact(make()) is False


def test_has_contact_each_kind():
    assert has_contact(make(phones=[NORM]))
    assert has_contact(make(telegram_contacts=["@aziz_hr"]))
    assert has_contact(make(apply_links=["https://forms.gle/x"]))


# ---- oylik ----
def test_salary_non_positive_to_none():
    out = clean(make(salary_from=0, salary_to=-5, salary_currency=Currency.UZS), "x")
    assert out.salary_from is None and out.salary_to is None
    assert out.salary_currency is None


def test_salary_swap():
    out = clean(make(salary_from=8_000_000, salary_to=5_000_000, salary_currency=Currency.UZS), "x")
    assert (out.salary_from, out.salary_to) == (5_000_000, 8_000_000)
    assert out.salary_currency == Currency.UZS


def test_salary_partial_keeps_currency():
    out = clean(make(salary_from=0, salary_to=1500, salary_currency=Currency.USD), "x")
    assert (out.salary_from, out.salary_to, out.salary_currency) == (None, 1500, Currency.USD)


def test_currency_none_without_amount():
    out = clean(make(salary_currency=Currency.USD), "x")
    assert out.salary_currency is None


# ---- ro'yxatlar ----
def test_lists_cleaned_and_capped():
    reqs = ["  ", "", "Excel", " 1C  "] + [f"talab {i}" for i in range(10)]
    out = clean(make(requirements=reqs, responsibilities=["", " "], conditions=[f"s{i}" for i in range(9)]), "x")
    assert out.requirements[:2] == ["Excel", "1C"]
    assert len(out.requirements) == 8
    assert out.responsibilities == []
    assert len(out.conditions) == 8


def test_returns_new_object():
    v = make(phones=["+998 99 000 11 22"], requirements=[" a "])
    out = clean(v, "boshqa matn", single=False)
    assert out is not v
    assert v.phones == ["+998 99 000 11 22"] and v.requirements == [" a "]


# ---- contact_hashes ----
def _h(s):
    return hashlib.sha256(s.encode()).hexdigest()


def test_contact_hashes():
    v = make(phones=[NORM], telegram_contacts=["@Aziz_HR"], emails=["HR@Company.UZ"])
    assert contact_hashes(v) == [_h("998901234567"), _h("aziz_hr"), _h("hr@company.uz")]


def test_contact_hashes_same_for_formats():
    a = make(phones=["+998 90 123 45 67"], telegram_contacts=["t.me/aziz_hr"])
    b = make(phones=["901234567"], telegram_contacts=["@AZIZ_HR"])
    assert contact_hashes(a) == contact_hashes(b)
    assert contact_hashes(make()) == []


# --- AI sinovidan keyin qo'shilgan qoidalar ---
from app.validate import normalize_city


def test_normalize_city_variants():
    for raw in ("Tashkent", "Toshkent shahar", "Toshkent shahri", "г. Ташкент", "toshkent sh."):
        assert normalize_city(raw) == "Toshkent"
    assert normalize_city("Farg\u2018ona") == "Farg'ona"
    assert normalize_city("Chimboy") == "Chimboy"
    assert normalize_city("  ") is None


def test_tg_apply_link_not_duplicated_with_contact():
    from app.schema import Vacancy
    text = "Vakansiya: kassir kerak. Murojaat: @zilola_admi"
    v = Vacancy(title="Kassir", category="sales", telegram_contacts=["@zilola_admi"],
                apply_links=["https://t.me/zilola_admi"])
    c = clean_vacancy(v, post_text=text, links=["https://t.me/zilola_admi"], source_channel="ustudycareer",
                      single_vacancy=True)
    assert c.telegram_contacts == ["@zilola_admi"] and c.apply_links == []


def _v(**kw):
    from app.schema import Vacancy
    return Vacancy(title="X", category="sales", phones=["+998 90 123 45 67"], **kw)


def test_employment_and_format_dropped_when_not_stated():
    text = "Sotuvchi kerak. Manzil: Namangan. Ish vaqti 09:00-18:00. Tel: +998 90 123 45 67"
    c = clean_vacancy(_v(employment_type="full_time", work_format="office"), post_text=text, links=[],
                      source_channel="k", single_vacancy=True)
    assert c.employment_type is None and c.work_format is None


def test_employment_and_format_kept_when_stated():
    cases = [
        ("Ish vaqti: 6/1, To\u02bbliq stavka. Offline. +998 90 123 45 67", "full_time", "office"),
        ("Smenali ish, 2 smena. Masofaviy emas, ofisda. +998 90 123 45 67", "shift", "office"),
        ("Part-time, remote. +998 90 123 45 67", "part_time", "remote"),
        ("\u0423\u0434\u0430\u043b\u0451\u043d\u043d\u043e, \u043f\u043e\u043b\u043d\u044b\u0439 \u0434\u0435\u043d\u044c. +998 90 123 45 67", "full_time", "remote"),
        ("Hybrid format: office + remote. +998 90 123 45 67", None, "hybrid"),
    ]
    for text, emp, fmt in cases:
        c = clean_vacancy(_v(employment_type=emp, work_format=fmt), post_text=text, links=[],
                          source_channel="k", single_vacancy=True)
        assert (c.employment_type and c.employment_type.value) == emp, text
        assert (c.work_format and c.work_format.value) == fmt, text


def test_city_dropped_when_only_district_given():
    text = "Grafik dizayner kerak. Chilonzor. Tel: +998 93 111 22 33"
    c = clean_vacancy(_v(city="Toshkent"), post_text=text, links=[], source_channel="k", single_vacancy=True)
    assert c.city is None


def test_city_kept_in_any_spelling():
    for text in ("Ish joyi: Toshkent shahri. +998 90 123 45 67", "Location: Tashkent. +998 90 123 45 67",
                 "\u0413\u043e\u0440\u043e\u0434: \u0422\u0430\u0448\u043a\u0435\u043d\u0442. +998 90 123 45 67",
                 "Manzil: Farg\u2018ona viloyati. +998 90 123 45 67", "Manzil: To\u015fkent. +998 90 123 45 67"):
        c = clean_vacancy(_v(city="Tashkent" if "Farg" not in text else "Farg'ona"), post_text=text, links=[],
                          source_channel="k", single_vacancy=True)
        assert c.city in ("Toshkent", "Farg'ona"), text
