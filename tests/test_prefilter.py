"""prefilter testlari (TZ §6.2)."""
import pytest

from app.prefilter import MIN_TEXT_LEN, prefilter


def test_short_text_rejected():
    ok, reason = prefilter("Vakansiya, batafsil rasmda")
    assert ok is False and reason
    ok, reason = prefilter("   " + "x" * (MIN_TEXT_LEN - 1) + "   ")
    assert ok is False and reason


def test_empty_rejected():
    assert prefilter("")[0] is False


@pytest.mark.parametrize("text", [
    # o'zbekcha lotin
    "Kompaniyamizga sotuv bo'yicha menejer kerak, tajriba 1 yil, Toshkent shahri.",
    "Bizga yangi xodim qidirilmoqda, ofis Chilonzor tumanida joylashgan, batafsil.",
    "Oylik 5 mln so'm, Chilonzor tumanidagi do'konimizga sotuvchi qidirilmoqda.",
    # o'zbekcha kirill
    "Компаниямизга ҳисобчи лавозимига номзодлар таклиф этилади, Тошкент шаҳри.",
    "Бизнинг жамоага ўқитувчи керак, мактаб Самарқанд шаҳрида жойлашган.",
    # ruscha
    "Требуется бухгалтер в торговую компанию, опыт от 2 лет, город Ташкент.",
    "Зарплата высокая, приглашаем продавцов-консультантов в новый магазин.",
    # inglizcha
    "We are hiring a Frontend Developer to join our product team in Tashkent.",
    "Open position: Data Analyst. Great team, modern office, flexible hours.",
])
def test_keyword_passes(text):
    assert prefilter(text) == (True, None)


@pytest.mark.parametrize("text", [
    "Batafsil ma'lumot uchun qo'ng'iroq qiling: +998 90 123 45 67, Chilonzor.",
    "Savollar bo'yicha murojaat qiling: @aziz_manager, javob tez orada beriladi.",
    "Rezume yo'q, shunchaki yozing: info@company.uz — tez orada javob beramiz.",
    "Batafsil bu yerda: t.me/company_hr — tez orada hammasini bilib olasiz.",
    "Toshkentdagi yangi ofisimiz haqida batafsil: https://company.uz/about-us",
])
def test_contact_only_passes(text):
    assert prefilter(text) == (True, None)


@pytest.mark.parametrize("text", [
    "Bugun ob-havo juda yaxshi, hammaga xayrli kun tilaymiz! Do'stlar bilan sayrga chiqamiz.",
    "Сегодня отличная погода, всем хорошего дня и прекрасного настроения! 🌞🌞🌞",
    "Have a wonderful weekend everyone, see you on Monday with fresh news!",
    "Yangi yil bayrami 2026-12-31 kuni soat 20:00 da boshlanadi, hammani kutamiz!",
])
def test_random_chatter_rejected(text):
    ok, reason = prefilter(text)
    assert ok is False
    assert reason


def test_intern_word_not_internet():
    assert prefilter("Internet tezligi bugun juda past bo'ldi, hammaga uzr so'raymiz.")[0] is False
    assert prefilter("Summer intern program for students at our Tashkent office.")[0] is True
