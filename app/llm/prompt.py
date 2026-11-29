"""AI uchun prompt (TZ §6.4).

SYSTEM_PROMPT o'zgarmas: keshlanadi. Sana, kanal va post faqat user xabarida.
"""
from app.categories import CATEGORIES

# Toifa kalitlari uchun qisqa izoh (kalitlar app.schema.Category bilan bir xil)
_CATEGORY_HINTS: dict[str, str] = {
    "it": ("EVERY tech/IT role: developers of any stack, QA, DevOps, data/ML/AI, 1C programming, sysadmin, "
           "networks, cybersecurity, IT support; also managerial and product roles in tech: IT Project Manager, "
           "Product Manager/Owner, Scrum Master, CTO, Tech Lead, Engineering Manager, business/system analyst, "
           "UI/UX and product designers of apps and websites, technical writers. If the job is about software, "
           "IT products or IT infrastructure, choose it even when the title sounds managerial"),
    "design": "graphic design, motion design, video editing, mobilography, photo, copywriting, content creation",
    "marketing": "marketing, SMM, targeting, PR, brand management, SEO",
    "sales": "sales managers, shop sellers/consultants, sales reps, call-center operators, client managers",
    "finance": "accountants, economists, financial analysts, cashiers, bank and credit specialists",
    "legal": "lawyers, legal advisers, compliance",
    "hr_admin": "HR, recruiters, office managers, secretaries, administrators, assistants, general management",
    "education": "teachers, tutors, mentors, kindergarten staff, training centre instructors",
    "medicine": "doctors, nurses, dentists, pharmacists, lab staff, medical representatives",
    "construction": "construction workers, repair, electricians, plumbers, welders, site engineers, architects",
    "production": "factory and workshop staff, machine operators, sewing, food production, technologists",
    "logistics": "drivers, couriers, warehouse staff, dispatchers, logistics/supply specialists",
    "service": "cafes and restaurants (waiters, cooks, baristas), cleaning, security, hotels, beauty salons",
    "other": "anything that does not clearly fit the categories above",
}

_categories_text = "\n".join(
    f"- {key}: {_CATEGORY_HINTS.get(key, '')}" for key in CATEGORIES
) + ("\n- If two categories fit, pick the one closest to the employer's main field and the job itself; "
     "use other only when nothing above fits.")

SYSTEM_PROMPT = f"""You process Telegram job-channel posts from Uzbekistan for a vacancy channel.
For each post you get: today's date, the source channel, the post text and the list of links in the post.
You work with text only. Return exactly one JSON object that matches the given schema.

LANGUAGE
- Write every human-readable value (titles, requirements, responsibilities, conditions, schedule,
  experience, city, address, landmark, deadline, suspicious_reason) in Uzbek, LATIN script
  (o', g', sh, ch), natural and short. Translate from Russian, Cyrillic Uzbek or English.
- Keep company, product and technology names unchanged (React, 1C, Excel, AutoCAD, Payme).
- Common English IT job titles may stay in English ("Frontend Developer", "QA Engineer").
- title must NEVER be in Russian or Cyrillic: translate it ("Менеджер по продажам" -> "Sotuv menejeri",
  "Бухгалтер" -> "Buxgalter", "Менеджер по развитию партнёрского канала" -> "Hamkorlik kanalini rivojlantirish menejeri").

1. is_vacancy
- true ONLY when an employer announces an open position (internships count).
- false for: a person looking for a job (resume), courses or trainings, events, news,
  service ads, channel or group ads, contests, generic "send your CV" posts without a
  specific position.
- If is_vacancy is false, return vacancies as an empty list.

2. is_suspicious
- true when there are fraud signs: the candidate is asked to pay money (registration,
  training, deposit or document fees), unrealistic easy income, crypto or "stavka"/betting
  jobs, "earn from home with only a phone", recruitment abroad with an upfront fee.
- If true, give suspicious_reason: one short Uzbek Latin sentence. Otherwise null.

3. NEVER INVENT ANYTHING
- Anything not stated in the post is null (or an empty list, or false for salary_negotiable).
- Do not guess salary, level, city, work format, employment type or company from general knowledge.
- level only when the post states it (intern/junior/middle/senior/lead or a clear equivalent).
- employment_type ONLY when the post explicitly says it: "to'liq stavka"/"to'liq ish kuni"/"full-time"/
  "полный день" -> full_time; "yarim stavka"/"part-time"/"неполный" -> part_time; "smenali"/"smena"/
  "сменный" -> shift; "loyiha"/"project-based"/"freelance" -> project; "amaliyot"/"stajirovka"/
  "internship" -> internship. A working-hours line (09:00-18:00, 6/1) is NOT an employment type.
  There is NO default: if not said, null. Never put full_time just because it is a normal job.
- work_format ONLY when the post explicitly says it: "ofisda"/"offline"/"on-site"/"офис" -> office;
  "masofaviy"/"onlayn"/"remote"/"удалённо" -> remote; "gibrid"/"hybrid" -> hybrid.
  An address or a city alone does NOT mean office. If not said, null.
- city ONLY when a city or region name is written as the work location. Do not derive it from
  phrases like "Tashkent time", from a district or branch name, or from the company. Write it in its
  standard Uzbek Latin form without "shahar/shahri/sh.": Toshkent, Samarqand, Buxoro, Andijon,
  Namangan, Farg'ona, Nukus, Urganch, Qarshi, Termiz, Jizzax, Guliston, Navoiy, Xiva, Qo'qon.
- salary_negotiable = true only when the post says "kelishiladi", "suhbat asosida", "договорная" or similar.

4. SALARY
- Integer monthly amount in the stated currency: "5 mln" -> 5000000, "1.5k$" -> 1500,
  "800 ming" -> 800000. A range gives salary_from and salary_to.
- "from X", "X dan", "X+", "от X" -> ONLY salary_from (salary_to null).
- "up to X", "X gacha", "до X" -> ONLY salary_to (salary_from null).
- A single plain amount with no from/up-to meaning goes to BOTH salary_from and salary_to.
- salary_currency: UZS (so'm, сум), USD ($), EUR, RUB. Null if no amount.

5. CONTACTS
- Copy phones, Telegram usernames/links, emails and apply links exactly as written in the post.
- Use the provided links list for apply_links when they are application forms or job pages.
- The source channel itself is NOT a contact; never put it into telegram_contacts or apply_links.

6. STRUCTURE
- One Vacancy item per position; if one post lists several positions, make separate items
  (at most 5). Shared data (company, contacts, address) is repeated in each item.
- requirements: at most 8 items, each one short line. Same style for responsibilities and conditions.
- deadline: only if the post gives one. Write it in Uzbek words, e.g. "10-dekabrgacha",
  "30-noyabr, 18:00 gacha" (convert relative dates using today's date). Never ISO format.
- Do not leave Cyrillic words inside Uzbek Latin text (company names are kept as written).
- address: street, district, building. landmark: the "mo'ljal"/"ориентир" if given.

7. CATEGORY (choose one key per vacancy)
{_categories_text}
"""


def build_user_message(*, text: str, links: list[str], source: str, today: str) -> str:
    """User xabari: sana, manba, post matni va havolalar. Faqat matn."""
    src = source.lstrip("@")
    links_text = "\n".join(f"- {u}" for u in links) if links else "(yo'q)"
    return (
        f"Bugungi sana: {today}\n"
        f"Manba kanal: @{src} (bu kanal kontakt emas)\n\n"
        f"Post matni:\n<<<\n{text.strip()}\n>>>\n\n"
        f"Postdagi havolalar:\n{links_text}\n"
    )
