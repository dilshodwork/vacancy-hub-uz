"""textnorm testlari."""
from app.textnorm import find_urls, fingerprint, norm_company, norm_title, normalize, to_latin


def test_to_latin_uzbek_letters():
    assert to_latin("ўқитувчи") == "o'qituvchi"
    assert to_latin("ғалаба") == "g'alaba"
    assert to_latin("ҳисобчи") == "hisobchi"
    assert to_latin("шаҳар чорраҳа") == "shahar chorraha"
    assert to_latin("ёшлар юриш ярим") == "yoshlar yurish yarim"
    assert to_latin("цех") == "tsex"
    assert to_latin("маъмур") == "ma'mur"


def test_to_latin_russian():
    assert to_latin("требуется") == "trebuetsya"
    assert to_latin("зарплата") == "zarplata"
    assert to_latin("вакансия") == "vakansiya"
    assert to_latin("сотрудник") == "sotrudnik"
    assert to_latin("щука") == "shuka"


def test_to_latin_case_and_ye():
    assert to_latin("Шаҳар") == "Shahar"
    assert to_latin("ШАРТ") == "SHART"
    assert to_latin("Етти") == "Yetti"
    assert to_latin("Latin matn 123") == "Latin matn 123"


def test_normalize_basic():
    assert normalize("  Vakansiya!!! 🔥🔥  Ishga   TAKLIF  ") == "vakansiya ishga taklif"
    assert normalize("O‘qituvchi, oʻqituvchi, o`qituvchi, o'qituvchi") == "oqituvchi oqituvchi oqituvchi oqituvchi"
    assert normalize("") == ""


def test_normalize_fancy_unicode():
    # Telegram'dagi qalin harflar (NFKC)
    assert normalize("𝐕𝐚𝐤𝐚𝐧𝐬𝐢𝐲𝐚") == "vakansiya"


def test_fingerprint_equal_across_emoji_case_script():
    a = "🔥 ЎҚИТУВЧИ КЕРАК! Шаҳар мактаби."
    b = "O‘qituvchi kerak — shahar maktabi 🚀"
    c = "o'qituvchi   KERAK shahar MAKTABI"
    assert fingerprint(a) == fingerprint(b) == fingerprint(c)
    assert len(fingerprint(a)) == 64
    assert fingerprint("boshqa matn") != fingerprint(a)


def test_norm_title_drops_levels():
    assert norm_title("Senior Python Developer") == "python developer"
    assert norm_title("Junior Python developer!") == "python developer"
    assert norm_title("Python Developer (Middle)") == "python developer"
    assert norm_title("Требуется бухгалтер") == "buxgalter"


def test_norm_company():
    assert norm_company(None) == ""
    assert norm_company('"Uzum Market" MChJ') == "uzum market"
    assert norm_company("ООО «Артель»") == "artel"
    assert norm_company("Artel LLC") == "artel"
    assert norm_company("Artel") == norm_company("ООО Artel")


def test_find_urls():
    text = "Ariza: https://forms.gle/abc123. Sayt (https://example.uz/jobs?id=5), yana https://forms.gle/abc123"
    assert find_urls(text) == ["https://forms.gle/abc123", "https://example.uz/jobs?id=5"]
    assert find_urls("havola yo'q, t.me/foo ham emas") == []
