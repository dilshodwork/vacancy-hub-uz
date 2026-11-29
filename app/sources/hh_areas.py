"""hh.ru O'zbekiston hududlari (GET /areas/97) uchun o'zbekcha lotin nomlar.

hh.ru shahar nomlarini ruscha beradi ("Ташкент", "Фергана"). Bu modul ularni
rasmiy o'zbek lotin yozuviga o'giradi ("Toshkent", "Farg'ona"). O' va g'
oddiy ASCII apostrof (') bilan yoziladi. Tarmoqqa murojaat yo'q.

Har bir qatordagi izoh - hh.ru dagi ruscha nom (odam tekshirishi uchun).
"""

from __future__ import annotations

import re

from app.textnorm import to_latin

# hh area id -> rasmiy o'zbekcha lotin nom
AREA_UZ: dict[str, str] = {
    "97": "O'zbekiston",  # Узбекистан
    "2763": "Oqqo'rg'on",  # Аккурган
    "2764": "Oqtosh",  # Акташ (Узбекистан)
    "2765": "Olot",  # Алат (Узбекистан)
    "2766": "Olmaliq",  # Алмалык
    "2767": "Angren",  # Ангрен
    "2768": "Andijon",  # Андижан
    "2769": "Asaka",  # Асака
    "2770": "Ohangaron",  # Ахангаран
    "2771": "Oxunboboyev",  # Ахунбабаев
    "2772": "Boysun",  # Байсун
    "2773": "Baxt",  # Бахт
    "2774": "Bekobod",  # Бекабад
    "2775": "Beruniy",  # Беруни
    "2776": "Beshariq",  # Бешарык
    "2777": "Beshkent",  # Бешкент
    "2859": "Bo'ka",  # Бука
    "2860": "Bulung'ur",  # Булунгур
    "2861": "Bo'ston",  # Бустан
    "2781": "Buxoro",  # Бухара
    "2862": "Vobkent",  # Вабкент
    "6381": "Vodil",  # Вуадиль
    "2863": "Gagarin",  # Гагарин (Узбекистан)
    "2864": "G'azalkent",  # Газалкент
    "2865": "Gazli",  # Газли
    "2866": "G'alaosiyo",  # Галаасия
    "2867": "G'allaorol",  # Галляарал
    "2868": "G'ijduvon",  # Гиждуван
    "2869": "G'uzor",  # Гузар
    "2870": "Guliston",  # Гулистан
    "17530": "Gurlan",  # Гурлен
    "2871": "Dashtobod",  # Даштабад
    "2872": "Denov",  # Денау
    "2873": "Jomboy",  # Джамбай
    "2874": "Jarqo'rg'on",  # Джаркурган
    "2786": "Jizzax",  # Джизак
    "2875": "Juma",  # Джума
    "2876": "Do'stobod",  # Дустабад
    "2877": "Do'stlik",  # Дустлик
    "2878": "Zarafshon",  # Зарафшан
    "17531": "Zafar",  # Зафар (Бекабадский район)
    "2879": "Ishtixon",  # Иштыхан
    "2880": "Kogon",  # Каган
    "2881": "Qamashi",  # Камаши
    "2882": "Qorako'l",  # Каракуль
    "2883": "Qorasuv",  # Карасу
    "2783": "Qarshi",  # Карши
    "2884": "Koson",  # Касан
    "2885": "Kosonsoy",  # Касансай
    "2886": "Kattaqo'rg'on",  # Каттакурган
    "2887": "Keles",  # Келес
    "2888": "Kitob",  # Китаб
    "2784": "Qo'qon",  # Коканд
    "2889": "Quva",  # Кува
    "2890": "Quvasoy",  # Кувасай
    "2891": "Qumqo'rg'on",  # Кумкурган
    "2892": "Qo'ng'irot",  # Кунград
    "2893": "Qo'rg'ontepa",  # Кургантепа
    "2894": "Qiziltepa",  # Кызылтепа
    "2895": "Mang'it",  # Мангит
    "17532": "Mang'it",  # Мангит (Республика Каракалпакстан)
    "2785": "Marg'ilon",  # Маргилан
    "2896": "Marhamat",  # Мархамат
    "2897": "Muborak",  # Мубарек
    "2898": "Mo'ynoq",  # Муйнак
    "2790": "Navoiy",  # Навои
    "2779": "Namangan",  # Наманган
    "2780": "Nukus",  # Нукус
    "2899": "Nurobod",  # Нурабад
    "2900": "Nurota",  # Нурата
    "2914": "Nurafshon",  # Нурафшон
    "2901": "Payariq",  # Пайарык
    "2902": "Paytug'",  # Пайтуг
    "2903": "Pop",  # Пап
    "2904": "Parkent",  # Паркент
    "2905": "Paxtaobod",  # Пахтаабад
    "2906": "Paxtakor",  # Пахтакор
    "2907": "Pitnak",  # Питнак
    "2908": "Piskent",  # Пскент
    "2909": "Rishton",  # Риштан
    "2910": "Romitan",  # Ромитан
    "2778": "Samarqand",  # Самарканд
    "2911": "Sirdaryo",  # Сырдарья
    "2912": "Taxiatosh",  # Тахиаташ
    "2759": "Toshkent",  # Ташкент
    "2789": "Termiz",  # Термез
    "2913": "Tinchlik",  # Тинчлик
    "2915": "To'raqo'rg'on",  # Туракурган
    "2916": "To'rtko'l",  # Турткуль
    "2788": "Urganch",  # Ургенч
    "2917": "Urgut",  # Ургут
    "2918": "Uchquduq",  # Учкудук
    "2919": "Uchqo'rg'on",  # Учкурган
    "2782": "Farg'ona",  # Фергана
    "17529": "Hazorasp",  # Хазарасп
    "2920": "Haqqulobod",  # Хаккулабад
    "2921": "Xonobod",  # Ханабад
    "2922": "Xiva",  # Хива
    "2923": "Xo'jaobod",  # Ходжаабад
    "2924": "Xo'jayli",  # Ходжейли
    "2925": "Chortoq",  # Чартак
    "2926": "Chelak",  # Челек
    "2927": "Chimboy",  # Чимбай
    "2928": "Chinoz",  # Чиназ
    "2929": "Chiroqchi",  # Чиракчи
    "2787": "Chirchiq",  # Чирчик
    "2930": "Chust",  # Чуст
    "2931": "Sharg'un",  # Шаргунь
    "2932": "Shofirkon",  # Шафиркан
    "2791": "Shahrisabz",  # Шахрисабз
    "2933": "Shahrixon",  # Шахрихан
    "2934": "Sherobod",  # Шерабад
    "2935": "Shirin",  # Ширин
    "2936": "Shumanay",  # Шуманай
    "2937": "Sho'rchi",  # Шурчи
    "2938": "Yaypan",  # Яйпан
    "2939": "Yakkabog'",  # Яккабаг
    "2940": "Yangiyer",  # Янгиер
    "2941": "Yangi Nishon",  # Янги-Нишан
    "2942": "Yangirabod",  # Янгирабад
    "2943": "Yangiyo'l",  # Янгиюль
}

# Qavs ichidagi aniqlashtirish: "Акташ (Узбекистан)" -> "Акташ"
_PAREN_RE = re.compile(r"\s*\([^)]*\)?")
_SPACE_RE = re.compile(r"\s+")


def area_uz(area: dict | None) -> str | None:
    """hh vakansiyasidagi 'area' obyektidan o'zbekcha lotin shahar nomi.

    Ma'lum id bo'lsa AREA_UZ dagi nom qaytadi. Aks holda ruscha nom qavssiz
    olinib, kirilldan lotinga oddiy transliteratsiya qilinadi. Nom bo'lmasa None.
    """
    if not area:
        return None
    area_id = str(area.get("id") or "")
    if area_id in AREA_UZ:
        return AREA_UZ[area_id]
    name = area.get("name")
    if not name or not isinstance(name, str):
        return None
    name = _PAREN_RE.sub("", name).replace(")", "")
    name = _SPACE_RE.sub(" ", name).strip()
    if not name:
        return None
    lat = to_latin(name)
    return lat[0].upper() + lat[1:]
