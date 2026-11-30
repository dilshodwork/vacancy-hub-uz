# Modullar interfeysi (ichki kelishuv)

TZ: docs/TZ.md (asl nusxa: /Users/dilshodsbook/Downloads/HR_VAKANSIYA_BOT_TZ.md).
Python 3.13, venv: .venv (kutubxonalar o'rnatilgan, requirements.txt).
Testlar: `.venv/bin/pytest tests/test_<modul>.py -q`. Log va foydalanuvchiga xabarlar o'zbekcha (lotin).
Umumiy fayllar (o'zgartirmang, kerak bo'lsa hisobotda ayting): app/config.py, app/schema.py, app/categories.py.

Muhim qaror: FAQAT MATN. Rasm o'qilmaydi, AI'ga yuborilmaydi, joylanmaydi.
Aloqa (telefon, shaxsiy @username yoki t.me havola, email, ariza havolasi) bo'lmasa vakansiya kerak emas.

## A. app/sources/telegram_web.py  (t.me/s o'qish, TZ §6.1)

```python
@dataclass
class RawPost:
    source: str                 # sozlamadagi kanal nomi (masalan "ishmi_ish")
    post_id: int
    url: str                    # https://t.me/<source>/<post_id>
    text: str                   # toza matn, <br> -> "\n"; matn bo'lmasa ""
    links: list[str]            # matn ichidagi <a href> (to'liq URL), takrorsiz, tartib saqlanadi
    date: str | None            # <time datetime="..."> (ISO)
    forwarded_from: str | None
    @property
    def key(self) -> str: ...   # f"tg:{source}/{post_id}"

class TelegramWebError(Exception): ...
class RateLimited(TelegramWebError):
    retry_after: float          # soniya

def parse_page(html: str, channel: str) -> list[RawPost]
    # post_id bo'yicha o'sish tartibida; matnsiz postlar ham qaytadi (text="")
async def fetch_page(client: httpx.AsyncClient, channel: str, before: int | None = None) -> str
    # GET https://t.me/s/<channel>[?before=N], brauzer User-Agent, timeout 20s.
    # 429 -> RateLimited; boshqa xato/yo'naltirish (veb-ko'rinish o'chiq) -> TelegramWebError
async def fetch_new_posts(client, channel: str, last_post_id: int | None,
                          backfill: int = 0, max_pages: int = 3) -> tuple[list[RawPost], int | None]
    # Qaytaradi: (yangi postlar o'sish tartibida, faqat text != "" bo'lganlar; yangi last_post_id)
    # last_post_id None (birinchi ishga tushish): faqat oxirgi `backfill` ta post (0 bo'lsa bo'sh ro'yxat),
    #   yangi last_post_id = sahifadagi eng katta id.
    # Aks holda: id > last_post_id. Sahifadagi eng kichik id > last_post_id + 1 bo'lsa (oraliq),
    #   ?before=<eng_kichik_id> bilan orqaga o'qiladi, jami ko'pi bilan max_pages sahifa.
    # Yangi last_post_id = max(last_post_id, ko'rilgan barcha id). Matnsiz postlar ham hisobga kiradi.
```

## B. Sof funksiyalar (tarmoqsiz)

### app/textnorm.py
```python
def to_latin(s: str) -> str          # o'zbek va rus kirillini lotinga
def normalize(s: str) -> str         # kichik harf, to_latin, emoji/tinish belgilari olib tashlanadi, bo'shliqlar birlashadi
def fingerprint(text: str) -> str | None    # sha256(normalize(text)) hex; normalize bo'sh bo'lsa None
def norm_title(s: str) -> str        # dublikat uchun lavozim nomi (normalize + daraja so'zlari kabi shovqinsiz)
def norm_company(s: str | None) -> str  # LLC/MChJ/OOO kabi qo'shimchalarsiz; None -> ""
def find_urls(text: str) -> list[str]   # matndagi http(s) havolalar
```

### app/prefilter.py  (TZ §6.2)
```python
MIN_TEXT_LEN = 40
def prefilter(text: str) -> tuple[bool, str | None]   # (o'tadimi, o'tmasa sababi o'zbekcha)
```

### app/validate.py  (TZ §6.5)
```python
def normalize_phone(raw: str) -> str | None     # -> "+998 90 123 45 67"; O'zbek raqami bo'lmasa None
def extract_phones(text: str) -> list[str]      # matndagi barcha O'zbek raqamlari, normallashgan, takrorsiz
def clean_vacancy(v: Vacancy, *, post_text: str, links: list[str], source_channel: str,
                  single_vacancy: bool) -> Vacancy
    # AI o'ylab topgan kontaktlarni olib tashlaydi (asl matnda/havolalarda yo'q bo'lsa),
    # manba kanalning o'zini kontaktdan chiqaradi, single_vacancy va telefon yo'q bo'lsa regex bilan oladi,
    # oylikni tuzatadi (<=0 -> None, from>to almashtiriladi, summa yo'q -> valyuta None),
    # ro'yxatlar: bo'sh elementlar yo'q, har biri ko'pi bilan 8 ta. Yangi obyekt qaytaradi.
def has_contact(v: Vacancy) -> bool             # phones / telegram_contacts / emails / apply_links dan biri
def contact_hashes(v: Vacancy) -> list[str]     # sha256: telefon raqamlari, telegram (kichik harf, @siz), email (kichik harf)
```

### app/dedup.py  (TZ §6.6)
```python
@dataclass
class DedupCandidate:
    item_id: int
    title_norm: str
    company_norm: str
    contact_hashes: list[str]
    text: str                     # asl post matni
TITLE_SIM = 0.8; COMPANY_SIM = 0.85; TEXT_JACCARD = 0.6
def title_similarity(a: str, b: str) -> float          # SequenceMatcher
def text_jaccard(a: str, b: str) -> float               # normalize qilingan so'z 3-gramlari
def is_duplicate(new: DedupCandidate, existing: list[DedupCandidate]) -> bool
    # existing ichida new.item_id bilan bir xil item_id lar e'tiborga olinmaydi (bitta postdagi lavozimlar)
```

## C. app/render.py + templates/vacancy.html.j2  (TZ §8)
```python
MAX_LEN = 4096
def esc(s: str) -> str                                  # & < > " ekranlanadi, apostrof emas
def format_salary(v: Vacancy) -> str | None
def find_map_link(urls: list[str]) -> str | None        # TZ §8.1 dagi xarita domenlari
def map_link(v: Vacancy, post_urls: list[str], provider: str) -> str | None
def hashtags(v: Vacancy) -> str
def render_vacancy(v: Vacancy, *, source_url: str | None, show_source: bool,
                   map_provider: str = "yandex", post_urls: list[str] = ()) -> str
    # Telegram HTML, bo'sh qator chiqmaydi, ketma-ket 2 tadan ko'p bo'sh qator yo'q, <= 4096 belgi.
    # post_urls = postdagi <a href> + matndagi URL'lar (pipeline beradi).
```

## D. app/llm/  (TZ §6.4, §11; uchta provayder)
```python
# app/llm/base.py
class LLMError(Exception): ...
class LLMTransientError(LLMError): ...   # tarmoq, 429, 5xx, 529 -> keyinroq qayta urinish
class LLMPermanentError(LLMError): ...   # refusal, max_tokens, boshqa 4xx, sxemaga mos kelmagan javob
class LLMClient(Protocol):
    provider: str
    model: str
    async def extract(self, *, text: str, links: list[str], source: str, today: str) -> Extraction: ...
def make_client(settings: Settings) -> LLMClient   # settings.llm_provider bo'yicha

# app/llm/prompt.py
SYSTEM_PROMPT: str                       # o'zgarmas (keshlanadi), sana user xabarida
def build_user_message(*, text: str, links: list[str], source: str, today: str) -> str

# app/llm/anthropic_client.py, openai_client.py, gemini_client.py
```

## E. Orkestr (Argus): app/db.py, app/pipeline.py, app/publisher.py, app/bot.py, app/main.py, app/try_post.py, Docker, README


## F. hh.uz (2-bosqich, AI'siz)

```python
# app/sources/hh_api.py
class HHError(Exception); class HHAuthError(HHError); class HHRateLimited(HHError): retry_after
@dataclass class HHClient(token, user_agent, client: httpx.AsyncClient, host="hh.uz"):
    async def search(*, area, date_from, page=0, only_with_salary=False) -> dict   # GET /vacancies
    async def vacancy(vacancy_id) -> dict | None                                    # 404 -> None
vacancy_url(v) -> str      # har doim hh.uz domeni
plain_text(v) -> str       # nom + kompaniya + tavsif (dublikat uchun)
salary_of(v) -> dict | None

# app/sources/hh_roles.py:  category_for(professional_roles) -> Category qiymati
# app/sources/hh_areas.py:  area_uz(area) -> o'zbekcha lotin shahar nomi

# app/hh_pipeline.py
to_vacancy(v) -> Vacancy;  render_card(v, model) -> str (templates/hh_vacancy.html.j2)
ingest(db, s, v, now) -> status | None
    # items.source="hh.uz", source_key="hh:<id>"; maoshsiz -> "reference" (html bo'sh);
    # dublikat -> "duplicate"; aks holda pending_moderation/approved + next_check_at
async collect_once(db, s, hh, now, sleep) -> int     # source_state["hh.uz"].last_post_id = oxirgi published_at (unix)
async archive_check_once(db, s, hh, bot, now, sleep) -> int   # arxiv/404 -> retract_published, status "archived"

# app/dedup.py: find_duplicate(new, existing) -> DedupCandidate | None
#   DedupCandidate: origin ("tg"/"hh"), url, source, city, status, multi
#   TG<->hh: text_containment >= HH_CONTAINMENT (ikkalasi ham multi emas); hh<->hh: shahar boshqa bo'lsa emas
# app/db.py: hh_matches jadvali, add_hh_match, hh_match_stats, hh_due_for_check, vacancies.next_check_at
# app/publisher.py: retract_published(bot, s, v) -> bool   # o'chiradi, bo'lmasa "yopilgan" deb tahrirlaydi
```
