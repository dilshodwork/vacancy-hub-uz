"""dedup testlari (TZ §6.6)."""
from app.dedup import (COMPANY_SIM, TEXT_JACCARD, TITLE_SIM, DedupCandidate, is_duplicate,
                       text_jaccard, title_similarity)
from app.schema import Category, Vacancy
from app.textnorm import norm_company, norm_title
from app.validate import contact_hashes


def cand(item_id, title, company=None, phones=(), tgs=(), emails=(), text=""):
    v = Vacancy(title=title, category=Category.it, company=company, phones=list(phones),
                telegram_contacts=list(tgs), emails=list(emails))
    return DedupCandidate(item_id=item_id, title_norm=norm_title(title),
                          company_norm=norm_company(company), contact_hashes=contact_hashes(v),
                          text=text)


POST_A = ("🔥 Vakansiya: Python Developer\nKompaniya: Alpha Soft\nOylik: 1500$\n"
          "Talablar: Django, PostgreSQL, 2 yil tajriba\nTel: +998 90 123 45 67")
POST_B = ("Assalomu alaykum! Jamoamizga Senior Python dasturchi (developer) izlaymiz. "
          "Tajriba 3 yildan. Ofis Yunusobodda. Murojaat uchun: 90-123-45-67")


def test_thresholds():
    assert (TITLE_SIM, COMPANY_SIM, TEXT_JACCARD) == (0.8, 0.85, 0.6)


def test_title_similarity():
    assert title_similarity("python developer", "python developer") == 1.0
    assert title_similarity("", "python developer") == 0.0
    assert title_similarity("frontend developer", "backend developer") < TITLE_SIM


def test_text_jaccard():
    assert text_jaccard(POST_A, POST_A) == 1.0
    # emoji/registr/kirill farqi ahamiyatsiz
    assert text_jaccard("Сотувчи керак Тошкент шаҳри 🔥", "sotuvchi kerak toshkent shahri") == 1.0
    assert text_jaccard(POST_A, POST_B) < TEXT_JACCARD
    assert text_jaccard("", "abc") == 0.0


def test_rewritten_post_same_phone_is_duplicate():
    old = cand(1, "Python Developer", phones=["+998 90 123 45 67"], text=POST_A)
    new = cand(2, "Senior Python Developer", phones=["901234567"], text=POST_B)
    assert is_duplicate(new, [old]) is True


def test_same_telegram_or_email_is_duplicate():
    old = cand(1, "Buxgalter", tgs=["@aziz_hr"], text="a b c d")
    assert is_duplicate(cand(2, "Бухгалтер", tgs=["t.me/Aziz_HR"], text="x y z w"), [old])
    old = cand(3, "Buxgalter", emails=["hr@firm.uz"], text="a b c d")
    assert is_duplicate(cand(4, "Buxgalter", emails=["HR@firm.uz"], text="x y z w"), [old])


def test_similar_company_is_duplicate():
    old = cand(1, "Sotuv menejeri", company='"Alpha Soft" MChJ', text="birinchi matn shu yerda")
    new = cand(2, "Sotuv menejer", company="Alpha Soft LLC", text="butunlay boshqa yozilgan e'lon")
    assert is_duplicate(new, [old]) is True


def test_similar_text_is_duplicate():
    old = cand(1, "Python Developer", text=POST_A)
    new = cand(2, "Python developer", text=POST_A + " 🚀🚀")
    assert is_duplicate(new, [old]) is True


def test_same_company_other_title_not_duplicate():
    old = cand(1, "Frontend Developer", company="Alpha Soft", phones=["+998 90 123 45 67"], text=POST_A)
    new = cand(2, "Backend Developer", company="Alpha Soft", phones=["+998 90 123 45 67"], text=POST_A)
    assert is_duplicate(new, [old]) is False


def test_same_item_ignored():
    old = cand(7, "Python Developer", phones=["+998 90 123 45 67"], text=POST_A)
    new = cand(7, "Python Developer", phones=["+998 90 123 45 67"], text=POST_A)
    assert is_duplicate(new, [old]) is False
    other = cand(8, "Python Developer", phones=["+998 90 123 45 67"], text=POST_A)
    assert is_duplicate(new, [old, other]) is True


def test_similar_title_without_other_signal_not_duplicate():
    old = cand(1, "Python Developer", company="Alpha", phones=["+998 90 123 45 67"],
               text="Alpha kompaniyasiga python dasturchi kerak, ofis Chilonzorda")
    new = cand(2, "Python Developer", company="Beta Group", phones=["+998 91 765 43 21"],
               text="Beta jamoasi remote ishlash uchun developer izlamoqda, oylik yuqori")
    assert is_duplicate(new, [old]) is False


def test_empty_companies_do_not_match():
    old = cand(1, "Kassir", company=None, text="birinchi e'lon matni bu yerda")
    new = cand(2, "Kassir", company="", text="ikkinchi boshqa matn umuman")
    assert is_duplicate(new, [old]) is False


def test_empty_existing():
    assert is_duplicate(cand(1, "Kassir"), []) is False
