"""Vakansiya toifalari, guruh topiklari va kanal heshteglari.

Toifa (category) AI tanlaydi va heshteg uchun ishlatiladi. Topiklar kamroq: yaqin toifalar
bitta topikda turadi, shunda guruhda topiklar ko'payib ketmaydi. Topik faqat shu topikka
tegishli birinchi vakansiya kelganda ochiladi.
Kalitlar app.schema.Category bilan bir xil bo'lishi shart.
"""

# Guruhdagi topiklar: topik kaliti -> nomi. Nomda emoji yo'q: belgisi Telegram'ning topik ikonkasi
# (TOPIC_ICONS, getForumTopicIconStickers ro'yxatidan) sifatida qo'yiladi.
TOPICS: dict[str, str] = {
    "it": "IT va dasturlash",
    "marketing": "Marketing, dizayn va kontent",
    "sales": "Savdo va mijozlar bilan ishlash",
    "finance": "Moliya, buxgalteriya va yuridik",
    "hr_admin": "Ofis, HR va boshqaruv",
    "education": "Ta'lim",
    "medicine": "Tibbiyot va farmatsevtika",
    "construction": "Qurilish va ishlab chiqarish",
    "logistics": "Logistika va haydovchilar",
    "service": "Xizmat ko'rsatish",
    "other": "Boshqa",
}

# Topik ikonkasi (Telegram ruxsat bergan to'plamdagi emoji). Birinchi to'rttasini Dilshod o'zi tanlagan.
TOPIC_ICONS: dict[str, str] = {
    "it": "💻", "marketing": "🔮", "sales": "💰", "education": "📚",
    "finance": "🧮", "hr_admin": "💼", "medicine": "🩺", "construction": "🏠",
    "logistics": "🚗", "service": "🍽", "other": "📁",
}


def topic_label(key: str) -> str:
    """Hisobot va matnlar uchun: ikonka + nom."""
    return f"{TOPIC_ICONS.get(key, '')} {TOPICS.get(key, key)}".strip()


# Toifa -> (topik kaliti, heshteg)
CATEGORIES: dict[str, tuple[str, str]] = {
    "it": ("it", "#IT"),
    "design": ("marketing", "#dizayn"),
    "marketing": ("marketing", "#marketing"),
    "sales": ("sales", "#savdo"),
    "finance": ("finance", "#buxgalteriya"),
    "legal": ("finance", "#yuridik"),
    "hr_admin": ("hr_admin", "#ofis"),
    "education": ("education", "#talim"),
    "medicine": ("medicine", "#tibbiyot"),
    "construction": ("construction", "#qurilish"),
    "production": ("construction", "#ishlabchiqarish"),
    "logistics": ("logistics", "#logistika"),
    "service": ("service", "#xizmat"),
    "other": ("other", "#boshqa"),
}


def topic_key(category: str) -> str:
    return CATEGORIES.get(category, CATEGORIES["other"])[0]


def topic_name(category: str) -> str:
    """Toifa (yoki topik kaliti) bo'yicha guruhdagi topik nomi."""
    return TOPICS[topic_key(category)]


def hashtag(category: str) -> str:
    return CATEGORIES.get(category, CATEGORIES["other"])[1]
