"""Sozlamalar (.env). TZ §10. Kamchilik bo'lsa o'zbekcha xabar bilan to'xtaydi."""
import os
from dataclasses import dataclass, field

from dotenv import load_dotenv

DEFAULT_SOURCES = (
    "ishmi_ish,Beminnatvakansiya_ishlar,tatu_karyera_markazi,unilance,ustudycareer,"
    "freelance_uzb,pdpcareers,wiutcareers,uzdev_jobs"
)

DEFAULT_MODELS = {
    "anthropic": "claude-haiku-5-5",
    "openai": "gpt-5-mini",
    "gemini": "gemini-flash-latest",
}

KEY_VARS = {"anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY", "gemini": "GEMINI_API_KEY"}


class ConfigError(Exception):
    def __init__(self, problems: list[str]):
        self.problems = problems
        super().__init__("Sozlamalarda kamchilik bor:\n- " + "\n- ".join(problems))


def _bool(v: str | None, default: bool) -> bool:
    if v is None or v.strip() == "":
        return default
    return v.strip().lower() in ("1", "true", "yes", "ha", "on")


@dataclass
class Settings:
    bot_token: str = ""
    llm_provider: str = "anthropic"
    llm_api_key: str = ""
    llm_model: str = ""
    llm_effort: str = "low"
    channel_id: str = ""
    group_id: str = ""
    admin_ids: list[int] = field(default_factory=list)
    admin_chat_id: int | None = None
    source_channels: list[str] = field(default_factory=list)
    moderation: bool = True
    poll_interval_seconds: int = 120
    dedup_days: int = 3
    retention_days: int = 7
    show_source: bool = False
    map_provider: str = "yandex"
    require_contact: bool = True
    backfill_on_start: int = 0
    publish_delay_seconds: float = 4
    db_path: str = "data/bot.db"
    # ---- hh.uz (2-bosqich) ----
    hh_enabled: bool = False
    hh_token: str = ""                 # dev.hh.ru ilova tokeni (scripts/hh_token.py)
    hh_user_agent: str = ""            # "VacancyHubUZ/1.0 (email@...)": hh talabi
    hh_area: str = "97"                # 97 = butun O'zbekiston, 2759 = faqat Toshkent
    hh_only_with_salary: bool = True   # maoshsizlar kanalga chiqmaydi
    hh_reference_all: bool = True      # maoshsizlar ham olinadi, faqat TG nusxalarini solishtirish uchun
    hh_poll_seconds: int = 300
    hh_backfill_hours: int = 0         # birinchi ishga tushishda necha soat orqaga
    hh_archive_check_hours: int = 6    # joylangan hh vakansiyasi arxivga tushdimi, tekshirish oralig'i
    hh_moderation: bool | None = None  # None = MODERATION bilan bir xil
    # ---- hisobotlar (Toshkent vaqti) ----
    reports_enabled: bool = True
    report_chat_ids: list[int] = field(default_factory=list)   # bo'sh = ADMIN_IDS
    alert_chat_ids: list[int] = field(default_factory=list)    # monitoring xabarlari; bo'sh = ADMIN_IDS
    moderation_chat_ids: list[int] = field(default_factory=list)  # moderatsiya kartochkalari (ADMIN_CHAT_ID + egasi)
    owner_username: str = ""            # egasi: birinchi /start da tanib, admin qilinadi (OWNER_USERNAME)
    daily_report_time: str = "17:30"
    weekly_report_time: str = "18:00"   # juma
    monthly_report_time: str = "18:30"  # oyning oxirgi kuni
    channel_username: str = "vacancyhub_uz"  # ko'rishlar t.me/s/<username> dan o'qiladi
    submit_daily_limit: int = 3         # bitta foydalanuvchi 24 soatda nechta e'lon bera oladi
    support_username: str = ""          # foydalanuvchilarga ko'rsatiladigan aloqa (SUPPORT_USERNAME)
    promo_enabled: bool = True          # kanalga har kuni o'z reklamasi
    promo_time: str = "10:00"
    closed_block_days: int = 30         # yopilgan vakansiya manbada qayta chiqsa, shuncha kun joylanmaydi
    reports_dir: str = ""               # oylik yakun fayllari; bo'sh = <DB papkasi>/reports


def load_settings(*, need_telegram: bool = True, need_llm: bool = True, env_file: str | None = ".env") -> Settings:
    """need_telegram=False: try_post uchun (Telegram sozlamalari shart emas)."""
    if env_file:
        load_dotenv(env_file, override=False)
    e = os.environ.get
    problems: list[str] = []
    s = Settings()

    s.llm_provider = (e("LLM_PROVIDER") or "anthropic").strip().lower()
    if s.llm_provider not in KEY_VARS:
        problems.append(f"LLM_PROVIDER noto'g'ri: '{s.llm_provider}'. Mumkin: anthropic, openai, gemini")
    else:
        s.llm_api_key = (e(KEY_VARS[s.llm_provider]) or "").strip()
        if need_llm and not s.llm_api_key:
            problems.append(f"{KEY_VARS[s.llm_provider]} berilmagan (LLM_PROVIDER={s.llm_provider} uchun kerak)")
        s.llm_model = (e("LLM_MODEL") or "").strip() or DEFAULT_MODELS[s.llm_provider]
    s.llm_effort = (e("LLM_EFFORT") or "low").strip().lower()
    if s.llm_effort not in ("low", "medium", "high"):
        problems.append("LLM_EFFORT faqat low, medium yoki high bo'lishi mumkin")

    s.bot_token = (e("BOT_TOKEN") or "").strip()
    s.channel_id = (e("CHANNEL_ID") or "").strip()
    s.group_id = (e("GROUP_ID") or "").strip()
    raw_admins = (e("ADMIN_IDS") or "").strip()
    try:
        s.admin_ids = [int(x) for x in raw_admins.split(",") if x.strip()]
    except ValueError:
        problems.append("ADMIN_IDS faqat raqamlardan iborat bo'lishi kerak, vergul bilan (masalan: 12345,67890)")
    if need_telegram:
        if not s.bot_token:
            problems.append("BOT_TOKEN berilmagan (@BotFather tokeni)")
        if not s.channel_id:
            problems.append("CHANNEL_ID berilmagan (@kanal yoki -100...)")
        if not s.group_id:
            problems.append("GROUP_ID berilmagan (topikli guruh -100...)")
        if not s.admin_ids:
            problems.append("ADMIN_IDS berilmagan (HR Telegram ID'lari)")
    aci = (e("ADMIN_CHAT_ID") or "").strip()
    try:
        s.admin_chat_id = int(aci) if aci else (s.admin_ids[0] if s.admin_ids else None)
    except ValueError:
        problems.append("ADMIN_CHAT_ID raqam bo'lishi kerak")

    s.source_channels = [c.strip().lstrip("@") for c in (e("SOURCE_CHANNELS") or DEFAULT_SOURCES).split(",") if c.strip()]
    s.moderation = _bool(e("MODERATION"), True)
    s.show_source = _bool(e("SHOW_SOURCE"), False)
    s.require_contact = _bool(e("REQUIRE_CONTACT"), True)
    s.map_provider = (e("MAP_PROVIDER") or "yandex").strip().lower()
    if s.map_provider not in ("yandex", "google"):
        problems.append("MAP_PROVIDER faqat yandex yoki google bo'lishi mumkin")

    for name, attr, cast in [
        ("POLL_INTERVAL_SECONDS", "poll_interval_seconds", int),
        ("DEDUP_DAYS", "dedup_days", int),
        ("RETENTION_DAYS", "retention_days", int),
        ("BACKFILL_ON_START", "backfill_on_start", int),
        ("PUBLISH_DELAY_SECONDS", "publish_delay_seconds", float),
        ("CLOSED_BLOCK_DAYS", "closed_block_days", int),
        ("SUBMIT_DAILY_LIMIT", "submit_daily_limit", int),
    ]:
        v = e(name)
        if v is not None and v.strip():
            try:
                setattr(s, attr, cast(v.strip()))
            except ValueError:
                problems.append(f"{name} raqam bo'lishi kerak")
    s.db_path = (e("DB_PATH") or "data/bot.db").strip()

    s.hh_enabled = _bool(e("HH_ENABLED"), False)
    s.hh_token = (e("HH_TOKEN") or "").strip()
    s.hh_user_agent = (e("HH_USER_AGENT") or "").strip()
    s.hh_area = (e("HH_AREA") or "97").strip()
    s.hh_only_with_salary = _bool(e("HH_ONLY_WITH_SALARY"), True)
    s.hh_reference_all = _bool(e("HH_REFERENCE_ALL"), True)
    hm = e("HH_MODERATION")
    s.hh_moderation = _bool(hm, s.moderation) if hm and hm.strip() else None
    for name, attr in [("HH_POLL_SECONDS", "hh_poll_seconds"), ("HH_BACKFILL_HOURS", "hh_backfill_hours"),
                       ("HH_ARCHIVE_CHECK_HOURS", "hh_archive_check_hours")]:
        v = e(name)
        if v is not None and v.strip():
            try:
                setattr(s, attr, int(v.strip()))
            except ValueError:
                problems.append(f"{name} butun son bo'lishi kerak")
    if s.hh_enabled:
        if not s.hh_token:
            problems.append("HH_ENABLED=true, lekin HH_TOKEN berilmagan (python -m scripts.hh_token)")
        if "@" not in s.hh_user_agent:
            problems.append("HH_USER_AGENT berilmagan yoki email yo'q (masalan: VacancyHubUZ/1.0 (siz@gmail.com))")
        if not s.hh_area.isdigit():
            problems.append("HH_AREA raqam bo'lishi kerak (97 = O'zbekiston)")

    s.reports_enabled = _bool(e("REPORTS_ENABLED"), True)
    s.promo_enabled = _bool(e("PROMO_ENABLED"), True)
    pt = (e("PROMO_TIME") or "").strip()
    if pt:
        if _valid_hhmm(pt):
            s.promo_time = pt
        else:
            problems.append("PROMO_TIME SS:DD ko'rinishida bo'lishi kerak (masalan 10:00)")
    s.owner_username = (e("OWNER_USERNAME") or "").strip().lstrip("@")
    # moderatsiya kartalari: ADMIN_CHAT_ID va barcha adminlar (egasi keyin owner.apply_admin bilan qo'shiladi)
    s.moderation_chat_ids = list(dict.fromkeys(([s.admin_chat_id] if s.admin_chat_id else []) + list(s.admin_ids)))
    su = (e("SUPPORT_USERNAME") or "").strip().lstrip("@")
    if su:
        s.support_username = su
    rc = (e("REPORT_CHAT_IDS") or "").strip()
    try:
        s.report_chat_ids = [int(x) for x in rc.split(",") if x.strip()] or list(s.admin_ids)
    except ValueError:
        problems.append("REPORT_CHAT_IDS faqat raqamlardan iborat bo'lishi kerak, vergul bilan")
    ac = (e("ALERT_CHAT_IDS") or "").strip()
    try:
        s.alert_chat_ids = [int(x) for x in ac.split(",") if x.strip()] or list(s.admin_ids)
    except ValueError:
        problems.append("ALERT_CHAT_IDS faqat raqamlardan iborat bo'lishi kerak, vergul bilan")
    for name, attr in [("DAILY_REPORT_TIME", "daily_report_time"), ("WEEKLY_REPORT_TIME", "weekly_report_time"),
                       ("MONTHLY_REPORT_TIME", "monthly_report_time")]:
        v = (e(name) or "").strip()
        if v:
            if not _valid_hhmm(v):
                problems.append(f"{name} SS:DD ko'rinishida bo'lishi kerak (masalan 17:30)")
            else:
                setattr(s, attr, v)
    s.reports_dir = (e("REPORTS_DIR") or "").strip() or os.path.join(os.path.dirname(s.db_path) or ".", "reports")
    cu = (e("CHANNEL_USERNAME") or "").strip().lstrip("@")
    if cu:
        s.channel_username = cu
    elif s.channel_id.startswith("@"):
        s.channel_username = s.channel_id.lstrip("@")

    if problems:
        raise ConfigError(problems)
    return s


def _valid_hhmm(v: str) -> bool:
    try:
        h, m = v.split(":")
        return 0 <= int(h) < 24 and 0 <= int(m) < 60
    except ValueError:
        return False
