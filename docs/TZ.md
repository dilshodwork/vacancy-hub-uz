# HR Vakansiya Boti — To'liq texnik topshiriq (TZ)

> **Bu hujjat kimga:** loyihani noldan quradigan AI agent (va dasturchi) uchun.
> Hujjat buyurtmachi bilan o'tkazilgan muhokamaning to'liq xulosasi: nima qilinadi,
> nega aynan shunday, qaysi qarorlar qabul qilingan va nimalar hali ochiq.
> Hujjat o'z-o'zidan yetarli: boshqa kontekst kerak emas.

---

## 0. Agentga ko'rsatmalar (avval shuni o'qing)

1. **Buyurtmachi bilan o'zbek tilida (lotin) gaplashing.** U texnik mutaxassis emas,
   HR loyihasini quryapti. Har bir qadamni oddiy tilda tushuntiring.
2. **Quyidagi "Qabul qilingan qarorlar" (§3) bo'limini qayta muhokama qilmang.** Ular
   sabablari bilan kelishib olingan. Faqat texnik to'siq chiqsa, sababini aytib taklif bering.
3. **"Ochiq savollar" (§17) bo'yicha qarorni buyurtmachi qiladi.** Tavsiya bering, lekin
   o'zingiz hal qilmang.
4. **Bosqichma-bosqich ishlang** (§16): avval MVP (faqat Telegram), keyin hh.uz va boshqalar.
5. **Har bir bosqichdan keyin buyurtmachiga ko'rsating** (haqiqiy post qanday chiqdi),
   keyin davom eting.
6. **Pul sarflaydigan amallardan oldin** (AI so'rovlari, pullik server) buyurtmachidan
   ruxsat oling va taxminiy narxni ayting.
7. **Tekshirilmagan narsalarni "ishlaydi" demang.** §18 da tekshirilmagan farazlar ro'yxati
   bor: har birini haqiqiy muhitda sinab, natijani buyurtmachiga ayting.

---

## 1. Loyiha nima haqida

HR mutaxassisining o'z Telegram kanali bor. Unga **boshqa ochiq vakansiya kanallaridan va
hh.uz saytidan** vakansiyalarni **avtomatik, real vaqtga yaqin (24/7)** yig'ib, **bitta
yagona shablonga** solib joylab boradigan bot-tizim kerak.

Tizim har bir yangi postda quyidagilarni bajaradi:
1. Post **haqiqatan vakansiyami** yoki yo'qmi, aniqlaydi (reklama, rezyume, yangilik,
   firibgarlik emasmi).
2. Vakansiyadan **faqat postda bor ma'lumotlarni** oladi: lavozim, yo'nalish, daraja,
   oylik, manzil, ish formati, talablar, sharoitlar, aloqa va h.k. **Hech narsa o'ylab
   topilmaydi.**
3. Shu ma'lumotlarni **kelishilgan shablon** bo'yicha qayta tartiblaydi.
4. **Dublikat** bo'lsa (oxirgi 3 kun ichida o'xshash vakansiya joylangan bo'lsa), o'tkazib yuboradi.
5. Natijani HR **kanaliga** va **topikli guruhga** (sohasi bo'yicha) joylaydi.

Vakansiyalar **universal**: faqat IT emas, barcha sohalar.

---

## 2. Asosiy tamoyil: bu "agent" emas, "pipeline"

AI'ga hamma narsani topshirish **kerak emas**. Tizim aniq bosqichli konveyer bo'ladi:
- **Kod** bajaradi: manbalarni o'qish, filtr, dublikat tekshiruvi, shablonga solish,
  joylash, qayta urinishlar.
- **AI (LLM)** faqat bitta ishni qiladi: postni o'qib, "vakansiyami / shubhalimi" degan
  bahoni va ajratilgan ma'lumotni **bitta so'rovda, qat'iy JSON ko'rinishida** qaytaradi.

Sabablari: arzonroq (buyurtmachi byudjeti cheklangan), tezroq, natijani oldindan bilish
mumkin, xatolarni tekshirish oson.

---

## 3. Qabul qilingan qarorlar (sabablari bilan)

| # | Qaror | Sababi |
|---|---|---|
| 1 | **Faqat ochiq Telegram kanallar va hh.uz** ishlatiladi | Buyurtmachi shunday tanladi. Yopiq kanallar kerak emas |
| 2 | Telegram kanallar **akkauntsiz**, `https://t.me/s/<kanal>` veb-sahifasi orqali o'qiladi | Oddiy bot (Bot API) begona kanalni o'qiy olmaydi: botni kanalga faqat admin sifatida, egasi qo'shadi. Userbot (Telethon) uchun alohida telefon raqam kerak va bloklanish xavfi bor. Ochiq kanallar uchun veb-sahifa yetarli |
| 3 | Kechikish **1–3 daqiqa** bo'lishi qabul qilingan | Veb-sahifa so'rab turiladi (polling). Vakansiya uchun bu yetarli |
| 4 | Joylash **oddiy Telegram bot** (Bot API) orqali | Bot HR kanalida va guruhida admin bo'ladi |
| 5 | Joylanadigan joy: **kanal + topikli guruh, parallel** | Kanalda hamma vakansiyalar heshteglar bilan chiqadi. Guruhda har soha o'z topigida bo'ladi: dasturchi buxgalteriya vakansiyalari orasida adashmaydi va kerakmas topiklarni ovozsiz qiladi |
| 6 | Kanal tili: **o'zbekcha (lotin)** | Buyurtmachi tanlovi. Manba ruscha, kirillcha yoki inglizcha bo'lsa ham natija o'zbekcha lotinda chiqadi |
| 7 | **Dublikat qoidasi:** oxirgi **3 kun** ichida o'xshash vakansiya joylangan, navbatda yoki moderatsiyada bo'lsa, yangisi **o'tkazib yuboriladi** (kanalga tushmaydi) | Buyurtmachi tanlovi |
| 8 | Shablon: §8 dagi taklif **ma'qullangan** | — |
| 9 | **Xarita havolasi** faqat ofis manzili berilganda qo'shiladi, aks holda qo'shilmaydi | Buyurtmachi talabi |
| 10 | AI: **API kaliti orqali, provayder sozlamada tanlanadi**: Claude (Anthropic), ChatGPT (OpenAI) yoki Gemini (Google). `LLM_PROVIDER` bitta qator bilan almashtiriladi | Buyurtmachi qaysi provayder kalitini bersa, o'sha ishlatiladi. §11 ga qarang |
| 11 | **Claude Pro ($20) obunasi ishlatilmaydi** | Obuna insonning shaxsan foydalanishi uchun. Avtomatlashtirilgan 24/7 xizmatni unga ulash Anthropic shartlariga zid va akkaunt bloklanishi mumkin. API esa bu hajmda Pro'dan **arzonroq** chiqadi |
| 12 | Shablonga solish va joylashni **kod** qiladi, AI emas | AI xarajatini tejash |
| 13 | Ma'lumotlar bazasi: **SQLite** (bitta fayl) | Dublikat xotirasi (3 kun), qayta ishga tushganda navbat yo'qolmasligi, bitta postni ikki marta ishlamaslik uchun. Alohida server kerak emas, tekin |
| 14 | Server: **arzon yoki tekin, lekin ishonchli** variant (§13) | Buyurtmachi byudjeti cheklangan |
| 15 | Til: **Python** | Telegram, scraping va LLM SDK'lari uchun eng yaxshi ekotizim |
| 16 | Boshida **moderatsiya rejimi** (HR har vakansiyani "✅ Joylash / ❌ Rad etish" bilan tasdiqlaydi), keyin avtomatik rejimga o'tish | AI aniqligiga 1–2 hafta ichida ishonch hosil qilish. Rejim sozlamada almashtiriladi |
| 17 | Kanal, guruh va bot hozir **buyurtmachining yordamchisi akkauntidan** ochiladi, keyin **asl egaga o'tkaziladi** | §14 ga qarang |
| 18 | **Faqat matn bilan ishlanadi.** Rasm o'qilmaydi, AI'ga yuborilmaydi va joylangan postlarga biriktirilmaydi. Rasmli postdan faqat uning matni olinadi | Buyurtmachi talabi. HR kanalidagi hamma e'lonlar faqat matnli |
| 19 | **Aloqa majburiy:** matnda telefon raqami, mas'ulning shaxsiy Telegram username'i (yoki `t.me/` havolasi), email yoki ariza havolasidan kamida bittasi bo'lishi kerak. Aks holda vakansiya kerak emas, tashlab yuboriladi | Buyurtmachi talabi. Bir vakansiya bir kanalda raqam bilan, boshqasida aloqasiz chiqsa, aloqasiz nusxa tushib qoladi, raqamli nusxa joylanadi |

**Umumiy byudjet maqsadi:** oyiga **≈ $20 dan kam** (AI ≈ $5–10 + server $0–5).

---

## 4. Manbalar

### 4.1 Telegram kanallar (MVP — 1-bosqich)

```
@ishmi_ish
@Beminnatvakansiya_ishlar
@tatu_karyera_markazi
@unilance
@ustudycareer
@freelance_uzb
@pdpcareers
@wiutcareers
@uzdev_jobs
```

- Karyera markazlari (TATU, WIUT, PDP) postlari ko'pincha **inglizcha** bo'ladi va bitta postda
  **bir nechta lavozim** uchraydi.
- **Birinchi vazifa:** har bir kanalning `t.me/s/<kanal>` sahifasi ochilishini va postlar
  ko'rinishini tekshirish. Ba'zi kanallarda veb-ko'rinish o'chirilgan bo'lishi mumkin.
  Natijani buyurtmachiga xabar qiling.
- Manbalar ro'yxati sozlamada turadi (`SOURCE_CHANNELS`). Keyinroq bot ichidan
  qo'shish/o'chirish imkoniyati qo'shiladi (3-bosqich).

### 4.2 hh.uz (2-bosqich)

Tekshirilgan (2026-11-29, jonli so'rovlar va rasmiy OpenAPI):

- HeadHunter'ning hamma mamlakat saytlari bitta API'da: `https://api.hh.ru`. Sayt `host=hh.uz`,
  hudud `area` bilan tanlanadi: 97 = O'zbekiston, 2759 = Toshkent (tashkent.hh.uz shu bo'lim).
  Vakansiya ID'lari hh.uz va tashkent.hh.uz da bir xil.
- `GET /vacancies` tokensiz 403 (captcha) qaytaradi. `/areas`, `/professional_roles`,
  `/dictionaries` tokensiz ochiq. Demak dev.hh.ru da ilova kerak; token
  `POST https://api.hh.ru/token` (grant_type=client_credentials), muddatsiz, qayta olinsa eskisi bekor bo'ladi.
- `HH-User-Agent: Ilova/1.0 (email)` majburiy; namunadagi qiymatlar qora ro'yxatda.
- Chuqurlik: page*per_page <= 2000, per_page <= 100. Rate limit hujjatda raqam bilan yo'q (429 ishlanadi).
- Dasturchilar shartnomasi (dev.hh.ru/admin/developer_agreement): 3.11 materialni o'zgartirish
  taqiqlangan va arxivga tushgan vakansiyani o'chirish majburiy; 4.3/4.6 ma'lumotni boshqa bazaga
  yig'ib uchinchi servisga berish taqiqlangan; 3.4 hh tovar belgilarini ishlatish taqiqlangan.

Buyurtmachi qarori (2026-11-29):

- hh vakansiyasi AI'siz, qisqa karta bo'lib chiqadi: nom/kompaniya/ko'nikmalar asl holicha, maosh,
  shahar, format, bandlik, tajriba va "Batafsil va ariza: hh.uz" havolasi. Tavsif kartaga chiqmaydi.
- Arxivga tushgan yoki o'chirilgan hh vakansiyasi kanal va guruhdan o'chiriladi (o'chirib bo'lmasa
  "yopilgan" deb tahrirlanadi). Tekshiruv har HH_ARCHIVE_CHECK_HOURS soatda.
- Faqat maoshi ko'rsatilganlar kanalga chiqadi; butun O'zbekiston (area=97).
- Ilova Dilshodning hh akkauntidan ro'yxatdan o'tkaziladi, keyin topshiriladi.
- 4.6 bo'yicha xavf qoladi (hh kalitni o'chirib qo'yishi mumkin); buyurtmachiga aytilgan.

TG nusxalarini kuzatish: hh vakansiyasining to'liq tavsifi dublikat bazasiga tushadi. TG post hh
tavsifining katta qismini ko'chirgan bo'lsa (3-gram containment >= 0.5, bitta vakansiyali post),
u `duplicate` ("hh.uz nusxasi: <url>") bo'ladi. Maoshsiz hh vakansiyalari `reference` holatida
saqlanadi: ularning TG nusxasi baribir chiqadi, lekin moderatsiyada "hh.uz vakansiyasiga o'xshaydi"
ogohlantirishi ko'rinadi. Hamma mosliklar `hh_matches` jadvalida, /stats kanallar kesimida ko'rsatadi.
Kalibrovka: 20 ta haqiqiy hh tavsifi x 180 TG post, eng yuqori begona moslik 0.075; tavsifning 60% i
ko'chirilsa 0.53-0.97. O'zbekchaga tarjima qilingan nusxa matn bo'yicha ushlanmaydi.

### 4.3 Boshqa saytlar (3-bosqich, ixtiyoriy)

Masalan, olx.uz (ish bo'limi). RSS bo'lsa RSS orqali, bo'lmasa scraper bilan; har sayt
uchun alohida modul. Avval foydalanish shartlari tekshiriladi.

---

## 5. Arxitektura

```
┌──────────────────────── MANBALAR ────────────────────────┐
│ t.me/s/<kanal>  (har 2 daq., kanallar orasida 2–5 s)     │
│ hh.uz API       (2-bosqich, har 2–5 daq.)                │
└───────────────────────────┬──────────────────────────────┘
                            ▼
                 [items navbati — SQLite]
                            ▼
        1. Tekin oldindan filtr (kod, AI'siz)
                            ▼
        2. Aynan bir xil matn tekshiruvi (fingerprint, 3 kun)
                            ▼
        3. Claude: vakansiyami? shubhalimi? + JSON ajratish  ← bitta so'rov
                            ▼
        4. Kod bilan tekshiruv (kontaktlar asl postda bormi va h.k.)
                            ▼
        5. Mazmuniy dublikat tekshiruvi (3 kun)
                            ▼
        6. Moderatsiya (HR'ga tugmalar)  yoki  avtomatik tasdiq
                            ▼
        7. Shablon (Jinja2) → Telegram HTML
                            ▼
        8. Joylash: kanal + guruhdagi mos topik (navbat, tezlik cheklovi)
```

Bitta Python jarayoni (asyncio) ichida parallel ishlaydigan sikllar:

| Sikl | Vazifasi |
|---|---|
| `collector` | Manbalarni o'qib, yangi postlarni `items` jadvaliga qo'shadi |
| `processor` | `items` dagi yangi postlarni 1–5-bosqichlardan o'tkazadi, natijani `vacancies` jadvaliga yozadi |
| `moderation_sender` | Moderatsiyadagi vakansiyalarni HR'ga tugmalar bilan yuboradi |
| `publisher` | Tasdiqlangan vakansiyalarni kanal va guruhga joylaydi |
| `bot polling` | Tugma bosilishi va `/start`, `/stats` buyruqlari |
| `cleanup` | Eski post matnlarini o'chiradi (har 6 soatda) |

**Muhim:** bitta siklning xatosi butun botni to'xtatmasligi kerak. Har bir sikl xatolarni
ushlaydi, logga yozadi va davom etadi.

---

## 6. Bosqichlarning batafsil qoidalari

### 6.1 Telegram veb-sahifasini o'qish (`t.me/s/<kanal>`)

- So'rov: `GET https://t.me/s/<kanal>` (oddiy brauzer User-Agent bilan, timeout 20 s).
  Sahifa oxirgi ~20 ta postni ko'rsatadi.
- HTML tuzilishi (BeautifulSoup):
  - post: `div.tgme_widget_message[data-post="<kanal>/<id>"]`
  - matn: `div.tgme_widget_message_text` (`<br>` → yangi qator; ichidagi `<a href>`
    havolalari alohida ro'yxatga olinadi, masalan yashirin xarita yoki ariza havolasi)
  - forward qilingan post: `.tgme_widget_message_forwarded_from`
  - **Rasm olinmaydi** (§3, 18-qaror). Rasmli postdan faqat matni (caption) olinadi.
  - matni bo'lmagan postlar (faqat rasm, video, xizmat xabari, so'rovnoma) o'tkazib yuboriladi.
- **Har kanal uchun `last_post_id` saqlanadi.**
  - **Birinchi ishga tushishda** eski postlar bilan kanalni to'ldirib yubormaslik uchun
    faqat boshlang'ich nuqta belgilanadi (`BACKFILL_ON_START=N` bo'lsa, oxirgi N ta post olinadi).
  - Keyingi tekshiruvlarda faqat `id > last_post_id` bo'lgan postlar olinadi.
  - Ikki tekshiruv orasida 20 tadan ko'p post chiqqan bo'lsa (oraliq bor bo'lsa),
    `?before=<eng_kichik_id>` bilan orqaroqdagi sahifalar o'qiladi (ko'pi bilan 3 sahifa).
- HTTP 429 bo'lsa, kutib turiladi. Bitta kanal xatosi qolganlarini to'xtatmaydi.
- Har bir post uchun noyob kalit `tg:<kanal>/<id>` saqlanadi (ikki marta navbatga tushmasin).

### 6.2 Tekin oldindan filtr (AI'ga yubormasdan)

Qoidalar **qasddan yumshoq**: haqiqiy vakansiyani yo'qotgandan ko'ra shubhali postni AI'ga
yuborgan ma'qul.
- Matn 40 belgidan qisqa → o'tkazib yuboriladi (rasm bo'lsa ham, masalan "Vakansiya, batafsil rasmda").
- Matnda vakansiyaga xos kalit so'z (so'z boshida, kirill/lotin normallashtirilgan holda:
  vakansiya, ish, xodim, talab, oylik, maosh, lavozim, kerak, amaliyot, stajirovka, hiring,
  job, position, salary, требуется, зарплата, ...) **yoki** kontakt (telefon, @username,
  email, havola) bo'lmasa → o'tkazib yuboriladi.
- Qolgan hamma post keyingi bosqichga o'tadi.

### 6.3 Aynan bir xil matn (AI'dan oldin)

- Matn normallashtiriladi: kichik harf, kirill → lotin, emoji va belgilar olib tashlanadi,
  bo'shliqlar birlashtiriladi. Keyin SHA-256 izi (fingerprint) olinadi.
- Shu iz oxirgi 3 kunda uchragan bo'lsa → `duplicate`, **AI'ga yuborilmaydi**. Bitta post
  10 ta kanalda chiqsa, AI xarajati 1 marta ketadi.

### 6.4 Claude: baholash + ajratish (bitta so'rov)

- **Structured outputs** (`output_config.format`, JSON Schema yoki SDK'dagi Pydantic
  `messages.parse(..., output_format=Model)`) ishlatiladi. Javob har doim sxemaga mos.
- AI'ga yuboriladi: bugungi sana, manba kanal nomi, post matni, postdagi havolalar ro'yxati.
- **Rasm yuborilmaydi** (§3, 18-qaror). AI faqat post matni va havolalar bilan ishlaydi.
- Javob sxemasi:

```text
Extraction:
  is_vacancy: bool
  is_suspicious: bool
  suspicious_reason: string | null        (o'zbekcha qisqa sabab)
  vacancies: Vacancy[]                    (har bir lavozim alohida, ko'pi bilan 5 ta)

Vacancy:
  title: string                           lavozim nomi
  category: enum (§7 ro'yxati)
  level: intern|junior|middle|senior|lead | null
  company: string | null
  salary_from: int | null                 oylik, ko'rsatilgan valyutada
  salary_to: int | null
  salary_currency: UZS|USD|EUR|RUB | null
  salary_negotiable: bool                 faqat "kelishiladi/договорная" deyilgan bo'lsa
  city: string | null
  address: string | null                  ko'cha, tuman, bino
  landmark: string | null                 mo'ljal / ориентир
  work_format: office|remote|hybrid | null
  employment_type: full_time|part_time|project|internship|shift | null
  schedule: string | null                 ish vaqti
  experience: string | null               talab qilinadigan tajriba
  requirements: string[]                  ko'pi bilan 8 ta, bir qatorli
  responsibilities: string[]
  conditions: string[]
  phones: string[]                        postda qanday bo'lsa, shunday
  telegram_contacts: string[]
  emails: string[]
  apply_links: string[]
  deadline: string | null
```

- **Prompt qoidalari (majburiy):**
  - `is_vacancy = true` faqat ish beruvchi ochiq lavozim e'lon qilganda (amaliyot ham
    kiradi). **False** holatlar: ish qidirayotgan odam (rezyume), kurs yoki trening, tadbir,
    yangilik, xizmat reklamasi, kanal reklamasi, konkurs, lavozim ko'rsatilmagan umumiy
    "rezyume yuboring" postlari.
  - `is_suspicious = true` firibgarlik belgilarida: nomzoddan pul so'rash (ro'yxatdan
    o'tish, o'qish, depozit), real bo'lmagan oson daromad, kripto yoki "stavka" ishi,
    "faqat telefon bilan uydan daromad", oldindan to'lov bilan chet elda ishga yollash.
  - **Hech narsa o'ylab topilmaydi.** Postda yo'q narsa `null` yoki bo'sh ro'yxat bo'ladi.
    Oylik, daraja, shahar, format va kompaniya umumiy bilimdan taxmin qilinmaydi.
  - Barcha matn **o'zbekcha lotinda**, tabiiy va qisqa. Kompaniya, mahsulot va texnologiya
    nomlari (React, 1C, Excel, AutoCAD) o'zgarmaydi. Keng tarqalgan inglizcha IT lavozim
    nomlari ("Frontend Developer") inglizcha qolishi mumkin.
  - Oylik butun sonda va oylik qiymatda: "5 mln" → 5000000, "1.5k$" → 1500.
    Bitta summa berilsa, `from` va `to` ikkalasiga yoziladi.
  - Kontaktlar postdagidek ko'chiriladi. Manba kanalning o'zi kontakt sifatida olinmaydi.
- **Model sozlamalari:** model va `effort` sozlamada turadi (§11). Sistem prompt
  `cache_control: ephemeral` bilan keshlanadi (o'zgaruvchan narsalar, masalan sana, faqat
  user xabarida bo'ladi, aks holda kesh buziladi).
- **Javobni o'qish:** `stop_reason` tekshiriladi:
  - `refusal` yoki `max_tokens` → post `failed`, qayta urinilmaydi;
  - tarmoq xatosi, 429, 5xx yoki 529 → keyinroq qayta urinish (60 s × 2^n, ko'pi bilan 1 soat, 5 marta);
  - boshqa 4xx → `failed`.

### 6.5 Kod bilan tekshiruv (AI javobidan keyin)

AI xato qilishi mumkin, shuning uchun kontaktlarni kod tekshiradi:
- **Telefon:** `+998 XX XXX XX XX` ko'rinishiga keltiriladi. Uning 9 raqamli milliy qismi asl
  post matnida (raqamlari ketma-ketligida) bo'lmasa, **olib tashlanadi**. Postda bitta
  lavozim bo'lib, AI telefon qaytarmagan bo'lsa, regex bilan postdagi raqamlar olinadi.
  - Qabul qilinadigan ko'rinishlar: `+998 90 123 45 67`, `998901234567`, `90-123-45-67`,
    `(90) 123 45 67`, `+998(90)123-45-67`.
- **Telegram:** `@username` yoki `t.me/username` asl postda bo'lishi kerak. Manba kanalning o'zi olinmaydi.
- **Email va havolalar:** asl matnda yoki havolalar ro'yxatida bo'lishi kerak.
- **Oylik:** manfiy yoki 0 bo'lsa → `null`. `from > to` bo'lsa, o'rni almashtiriladi.
  Summa bo'lmasa, valyuta ham `null`.
- Ro'yxatlar: bo'sh elementlar olib tashlanadi, har biri ko'pi bilan 8 ta.
- **Aloqa ma'lumoti** (telefon, mas'ulning shaxsiy Telegram username'i yoki `t.me/` havolasi,
  email, ariza havolasi) **umuman yo'q** bo'lsa → `incomplete`, joylanmaydi
  (`REQUIRE_CONTACT=true`, §3 19-qaror). Faqat email bo'lsa ham vakansiya qabul qilinadi.
- **Bir vakansiyaning aloqali va aloqasiz nusxalari** (turli kanallarda): aloqasiz nusxa bu
  bosqichda `incomplete` bo'lib tushadi va §6.6 dublikat tekshiruviga yetmaydi
  (`incomplete` faol hisoblanmaydi). Shuning uchun qaysi nusxa oldin kelishidan qat'i nazar,
  kanalga aloqali nusxa chiqadi. Alohida birlashtirish mantig'i kerak emas.
- `is_vacancy=false` → `not_vacancy`. `is_suspicious=true` → `suspicious`, joylanmaydi, logga yoziladi.

### 6.6 Mazmuniy dublikat (3 kun)

Har bir lavozim oxirgi 3 kun ichidagi **faol** vakansiyalar (moderatsiyada, joylash
navbatida yoki joylangan) bilan solishtiriladi:
- **Lavozim nomi o'xshash** (normallashtirilgan holda `SequenceMatcher ≥ 0.8`) **VA**
  quyidagilardan kamida bittasi:
  - umumiy kontakt bor (telefon, Telegram yoki email izi mos);
  - kompaniya nomi o'xshash (≥ 0.85);
  - post matni o'xshash (so'z 3-gramlari bo'yicha Jaccard ≥ 0.6).
- Bo'lsa → `duplicate`, o'tkazib yuboriladi.
- **Bitta postdagi boshqa lavozimlar** bir-biriga dublikat hisoblanmaydi.
- **Bitta kompaniyaning boshqa lavozimi** (masalan Frontend va Backend) dublikat emas.
- 3 kundan eski vakansiya dublikat hisoblanmaydi (yana joylanadi).
- Chegaralar haqiqiy ma'lumotlarda sozlanadi, kerak bo'lsa o'zgartiriladi.

### 6.7 Moderatsiya

- `MODERATION=true`: har bir tayyor vakansiya HR'ga (admin chatga) tayyor post
  ko'rinishida, sarlavhada "🆕 Moderatsiya #id · asl post" bilan, ikki tugma bilan yuboriladi:
  **✅ Joylash** / **❌ Rad etish**.
  - Tugmani faqat `ADMIN_IDS` dagilar bosa oladi.
  - Bosilgach tugmalar olib tashlanadi va natija yoziladi.
- `MODERATION=false`: tekshiruvdan o'tgan vakansiya darhol joylanadi.
- HR botga `/start` yozmagan bo'lsa, bot unga yoza olmaydi. Bu holda logga aniq xabar
  yoziladi va bot ishlashda davom etadi (to'xtab qolmaydi).
- Bot buyruqlari: `/start` (holat, rejim, manbalar), `/stats` (oxirgi 24 soat: nechta post,
  nechtasi joylandi, dublikat, shubhali va h.k.).

### 6.8 Joylash

- Avval **kanalga**, keyin **guruhdagi toifa topigiga** yuboriladi. Har bir muvaffaqiyatli
  yuborishdan keyin xabar ID'si **darhol saqlanadi**, shunda qayta urinishda ikki marta joylanmaydi.
- **Topiklar avtomatik yaratiladi** (`createForumTopic`): birinchi marta shu toifadagi
  vakansiya kelganda yaratilib, `thread_id` saqlanadi. Topik qo'lda o'chirilgan bo'lsa
  ("thread not found"), qayta yaratiladi.
- Faqat matn (`sendMessage`), rasm biriktirilmaydi. Havola ko'rinishi (link preview)
  o'chiriladi. `parse_mode=HTML`.
- Telegram tezlik cheklovi: joylashlar orasida 3–4 s pauza. `RetryAfter` xatosida
  ko'rsatilgan vaqt kutiladi.

---

## 7. Toifalar (topiklar va heshteglar)

| Kalit | Topik nomi (guruhda) | Heshteg |
|---|---|---|
| it | 💻 IT va dasturlash | #IT |
| design | 🎨 Dizayn va kontent | #dizayn |
| marketing | 📣 Marketing va SMM | #marketing |
| sales | 🛒 Savdo va mijozlar bilan ishlash | #savdo |
| finance | 📊 Buxgalteriya va moliya | #buxgalteriya |
| legal | ⚖️ Yuridik | #yuridik |
| hr_admin | 🗂 Ofis, HR va boshqaruv | #ofis |
| education | 📚 Ta'lim | #talim |
| medicine | 🏥 Tibbiyot va farmatsevtika | #tibbiyot |
| construction | 🏗 Qurilish va ta'mirlash | #qurilish |
| production | 🏭 Ishlab chiqarish | #ishlabchiqarish |
| logistics | 🚚 Logistika va haydovchilar | #logistika |
| service | 🍽 Xizmat ko'rsatish | #xizmat |
| other | 📦 Boshqa | #boshqa |

Bu ro'yxat taklif. Buyurtmachi o'zgartirishi mumkin, shuning uchun u bitta joyda (konfiguratsiyada) tursin.

**Buyurtmachi qarori (topiklar kam bo'lsin):** heshteglar toifa bo'yicha qoladi, lekin guruhdagi topiklar
11 ta: yaqin toifalar bitta topikda. `design` + `marketing` → "🎨 Marketing, dizayn va kontent";
`finance` + `legal` → "📊 Moliya, buxgalteriya va yuridik"; `construction` + `production` →
"🏗 Qurilish va ishlab chiqarish". Topik faqat unga tegishli birinchi vakansiya kelganda ochiladi,
bor topik bo'lsa yangisi ochilmaydi. **IT toifasi keng:** dasturchilardan tashqari IT Project/Product
Manager, CTO, Tech Lead, Scrum Master, tahlilchi, UI/UX (ilova va sayt), QA, DevOps, IT support ham IT topigiga.

---

## 8. Shablon (ma'qullangan)

```
💼 <b>Frontend Developer (Middle)</b>

🏢 <b>Kompaniya:</b> Example LLC
💰 <b>Oylik:</b> 8 000 000 – 12 000 000 so'm
📍 <b>Manzil:</b> Toshkent, Chilonzor tumani, Bunyodkor ko'chasi 1
🧭 <b>Mo'ljal:</b> Bunyodkor metro bekati
🗺 <a href="...">Xaritada ko'rish</a>
🖥 <b>Format:</b> Gibrid (ofis + masofaviy)
⏰ <b>Bandlik:</b> To'liq stavka
🕘 <b>Ish vaqti:</b> Du–Ju, 9:00–18:00
🎓 <b>Tajriba:</b> 2 yildan

📌 <b>Talablar:</b>
• React, TypeScript — 2+ yil
• REST API bilan ishlash

📋 <b>Vazifalar:</b>
• Yangi sahifalarni ishlab chiqish

✅ <b>Sharoitlar:</b>
• Rasmiy ishga joylashish
• Moslashuvchan grafik

📞 <b>Aloqa:</b> +998 90 123 45 67
✈️ <b>Telegram:</b> @example_hr
📧 <b>Email:</b> hr@example.uz
🔗 <a href="...">Ariza topshirish</a>
📅 <b>Muddat:</b> 15-dekabrgacha
🔎 <a href="https://t.me/ishmi_ish/123">Manba</a>

#IT #middle #gibrid #Toshkent
```

### 8.1 Shablon qoidalari

- **Ma'lumot berilmagan qator umuman chiqmaydi.** Bo'sh bloklar va 2 tadan ortiq ketma-ket
  bo'sh qatorlar qolmaydi. Eng kichik holat:
  ```
  💼 <b>Sotuvchi</b>

  📞 <b>Aloqa:</b> +998 90 123 45 67

  #savdo
  ```
- Shablon **alohida faylda** (Jinja2, masalan `templates/vacancy.html.j2`) turadi: HR yoki
  dasturchi kodga tegmasdan tahrirlay olsin.
- **HTML ekranlash:** `&`, `<`, `>`, `"` majburiy ekranlanadi. Apostrof (`so'm`) ekranlanmaydi.
- **Telegram limiti 4096 belgi.** Oshib ketsa, eng uzun ro'yxatdan (vazifalar, talablar,
  sharoitlar) oxirgi elementlar qisqartiriladi.
- **Daraja yozuvlari:** intern → Stajyor, junior → Junior, middle → Middle, senior → Senior, lead → Lead.
  Sarlavhada qavs ichida yoziladi.
- **Format:** office → "Ofisda", remote → "Masofaviy", hybrid → "Gibrid (ofis + masofaviy)".
- **Bandlik:** full_time → "To'liq stavka", part_time → "Yarim stavka", project → "Loyiha asosida",
  internship → "Amaliyot (stajirovka)", shift → "Smenali ish".
- **Oylik ko'rinishi** (ming ajratuvchisi — bo'shliq):
  - ikkalasi bor: `8 000 000 – 12 000 000 so'm`; dollar: `1 000 – 1 500$`
  - faqat "dan": `8 000 000 so'm dan`; faqat "gacha": `12 000 000 so'm gacha`
  - bitta summa: `10 000 000 so'm`
  - summa yo'q, "kelishiladi" deyilgan: `Kelishiladi`
  - hech narsa yo'q: qator chiqmaydi
  - valyutalar: UZS → so'm, USD → $, EUR → €, RUB → rubl
- **Manzil:** `shahar, manzil`. Manzil ichida shahar nomi bo'lsa, takrorlanmaydi.
- **Xarita havolasi (buyurtmachi talabi):**
  1. Ish masofaviy bo'lsa → havola **yo'q**.
  2. Postda tayyor xarita havolasi bo'lsa (google.com/maps, maps.app.goo.gl, goo.gl/maps,
     yandex.uz/maps, yandex.ru/maps, yandex.com/maps, yandex.*/-/, 2gis), **o'sha** olinadi.
  3. Aks holda aniq manzil (`address`) berilgan bo'lsa, qidiruv havolasi yasaladi:
     - Yandex (standart): `https://yandex.uz/maps/?text=<manzil, shahar>`
     - Google: `https://www.google.com/maps/search/?api=1&query=<manzil, shahar>`
  4. Faqat shahar nomi bo'lsa yoki manzil yo'q bo'lsa → havola **yo'q**.
- **Heshteglar:** toifa → daraja → format → (amaliyot bo'lsa `#amaliyot`) → shahar (masofaviy
  bo'lmasa, birinchi so'zi, bosh harf bilan, apostrofsiz). Takrorlanmaydi.
- **Manba havolasi** sozlamaga bog'liq (`SHOW_SOURCE`, §17 dagi ochiq savol).

---

## 9. Ma'lumotlar bazasi (SQLite)

```
source_state(source PK, last_post_id, updated_at)

items(                        -- manbadan kelgan xom postlar (navbat)
  id, source, source_key UNIQUE, source_url, text, links JSON,
  fingerprint, status, reason, attempts, next_attempt_at, created_at, updated_at)

vacancies(                    -- postdan ajratilgan har bir lavozim
  id, item_id, data JSON, category, title_norm, company_norm, contact_hashes JSON,
  status, reason, moderation_msg, channel_msg_id, group_msg_id, created_at, updated_at)

topics(category PK, thread_id)
```

**`items.status`:** `new` → `skipped` | `duplicate` | `not_vacancy` | `suspicious` | `failed` | `accepted` | `rejected`

**`vacancies.status`:** `pending_moderation` | `approved` | `published` | `rejected` |
`duplicate` | `incomplete` | `publish_failed`

**Maxfiylik:**
- Kontaktlar dublikat uchun faqat **hash (iz)** ko'rinishida saqlanadi (`contact_hashes`).
- Post matnlari va vakansiya ma'lumotlari `RETENTION_DAYS` (standart 7) kundan keyin
  o'chiriladi (moderatsiyadagilar bundan mustasno).
- `PRAGMA journal_mode=WAL`.

---

## 10. Sozlamalar (`.env`)

| O'zgaruvchi | Standart | Izoh |
|---|---|---|
| `BOT_TOKEN` | — | @BotFather tokeni (majburiy) |
| `LLM_PROVIDER` | `anthropic` | anthropic / openai / gemini |
| `ANTHROPIC_API_KEY` | — | `LLM_PROVIDER=anthropic` bo'lsa majburiy |
| `OPENAI_API_KEY` | — | `LLM_PROVIDER=openai` bo'lsa majburiy |
| `GEMINI_API_KEY` | — | `LLM_PROVIDER=gemini` bo'lsa majburiy |
| `CHANNEL_ID` | — | `@kanal` yoki `-100...` |
| `GROUP_ID` | — | topikli guruh `-100...` |
| `ADMIN_IDS` | — | HR Telegram ID'lari, vergul bilan |
| `ADMIN_CHAT_ID` | ADMIN_IDS[0] | moderatsiya xabarlari boradigan chat |
| `SOURCE_CHANNELS` | 9 ta kanal | `@` siz, vergul bilan |
| `LLM_MODEL` | provayderga qarab | bo'sh bo'lsa provayderning arzon modeli, §11 |
| `LLM_EFFORT` | `low` | low / medium / high |
| `MODERATION` | `true` | |
| `POLL_INTERVAL_SECONDS` | `120` | |
| `DEDUP_DAYS` | `3` | |
| `RETENTION_DAYS` | `7` | |
| `SHOW_SOURCE` | `false` | buyurtmachi qarori: manba ko'rsatilmaydi |
| `MAP_PROVIDER` | `yandex` | yandex / google |
| `REQUIRE_CONTACT` | `true` | |
| `BACKFILL_ON_START` | `0` | |
| `PUBLISH_DELAY_SECONDS` | `4` | |
| `DB_PATH` | `data/bot.db` | |

Ishga tushishda sozlamalar tekshiriladi. Kamchilik bo'lsa, har biri o'zbekcha aniq xabar
bilan chiqadi va bot ishga tushmaydi.

---

## 11. AI (Claude) bo'yicha

- **Kirish:** faqat **Claude API** (API kaliti, ishlatilganicha to'lov). Pro obuna emas (§3, 11-qaror).
- **Model tanlovi** (sozlamada, bitta qator bilan almashtiriladi):

  | Model | Narx (1M token, kirish/chiqish) | Bir post | Oyiga (kuniga ~300 post) |
  |---|---|---|---|
  | `claude-haiku-5-5` | $0.10 / $0.50 | ≈ 0.1 sent | **≈ $5–10** |
  | `claude-opus-5-5` | $4 / $20 | ≈ 2–4 sent | ≈ $180–360 |

  Hisob taxminiy: bir post ≈ 3000 kirish va ≈ 500 chiqish tokeni. Narxlarni ishga
  tushirishdan oldin Anthropic saytida tekshiring.
- **Standart: `claude-haiku-5-5`**, `effort=low`. Sababi: buyurtmachi byudjeti oyiga
  ≈ $20. **Lekin** avval haqiqiy o'zbekcha postlarda (20–30 ta, turli kanallardan)
  aniqligini sinab, natijani buyurtmachiga ko'rsating. Yetarli bo'lmasa: avval
  `effort=medium`, keyin kuchliroq model. Qarorni buyurtmachi qiladi.
- **Texnik eslatmalar** (Anthropic Python SDK):
  - Haiku 5.5 / Opus 5.5 da `temperature` va boshqa sampling parametrlari **yuborilmaydi** (400 xato).
  - Assistant prefill yo'q.
  - Javobda `thinking` bloklari bo'lishi mumkin. Matnni `type` bo'yicha o'qing, `content[0]`
    bo'yicha emas (SDK'ning `parse()` / `parsed_output` buni hal qiladi).
  - Thinking `max_tokens` ga kiradi, shuning uchun `max_tokens` ni ~8000 qiling.
  - Sistem promptni keshlang (`cache_control`).
  - Xatolar uchun SDK'ning tipli exception'larini ishlating (`RateLimitError`,
    `APIConnectionError`, `APIStatusError`).
- **Xarajatni tejash choralari:** tekin oldindan filtr, AI'dan oldin aynan bir xil matn
  tekshiruvi, bitta so'rovda baholash va ajratish, rasm yuborilmaydi (faqat matn), prompt kesh.

---

## 12. Funksional bo'lmagan talablar

- **24/7.** Docker Compose, `restart: unless-stopped`. Server qayta yonsa, bot o'zi ishga tushadi.
- **Barqarorlik.** Navbat bazada turadi: qayta ishga tushganda hech narsa yo'qolmaydi.
  Vaqtinchalik xatolarda qayta urinish bor. Bitta manba yoki bitta post xatosi tizimni to'xtatmaydi.
- **Telegram'ni bezovta qilmaslik.** Kanallar orasida 2–5 s tasodifiy pauza, ro'yxatni
  aylanib chiqqach 120 s pauza.
- **Loglar.** O'zbekcha va tushunarli. Docker'da log hajmi cheklangan (10 MB × 3).
- **Testlar** (pytest). Telegram va Claude soxta obyektlar bilan almashtiriladi. Kamida
  quyidagilar tekshiriladi:
  - telefon normallashtirish (barcha ko'rinishlar);
  - oldindan filtr;
  - oylik formatlari;
  - to'liq va eng kichik shablon (bo'sh qatorlarsiz);
  - xarita qoidalari (masofaviy / faqat shahar / tayyor havola / google);
  - HTML ekranlash va 4096 limit;
  - `t.me/s` HTML parser (matn, rasmli postning faqat matni, faqat rasmli post o'tkaziladi,
    xizmat xabari, forward);
  - birinchi ishga tushish (eski postlar kanalga tushmaydi), `BACKFILL`, oraliq sahifalar;
  - pipeline: moderatsiyaga tushish, avto rejim, boshqa kanaldagi bir xil matn AI'siz
    dublikat, qayta yozilgan post (o'xshash lavozim + bir xil telefon) dublikat,
    bir kompaniyaning boshqa lavozimi dublikat emas, 3 kundan eski dublikat emas,
    AI o'ylab topgan kontaktlar olib tashlanadi, kontaktsiz → incomplete, faqat email bilan
    → qabul qilinadi, bir vakansiyaning avval aloqasiz, keyin raqamli nusxasi kelsa raqamlisi
    joylanadi (va teskari tartibda ham),
    vakansiya emas / shubhali, bir postda bir nechta lavozim, vaqtinchalik API xatosida
    qayta urinish.
- **Sinov vositasi.** `python -m app.try_post post.txt` bitta postni AI'dan o'tkazib, tayyor
  shablonni ekranga chiqaradi. Telegram'ga hech narsa yubormaydi, faqat API kaliti kerak.
  HR shablonni va AI aniqligini shu bilan sinaydi.
- **Hujjatlar.** O'zbekcha `README.md`: Telegram tayyorgarligi, API kaliti, `.env`,
  Docker bilan ishga tushirish, sozlash joylari.

---

## 13. Server (deploy)

| Variant | Narxi | Izoh |
|---|---|---|
| **Google Cloud e2-micro (Always Free)** | tekin | **Boshlash uchun tavsiya.** 1 GB RAM yetarli. Bank kartasi so'raladi, server AQSh hududida |
| Oracle Cloud Always Free | tekin | Kuchli, lekin ro'yxatdan o'tish ba'zan rad etiladi. "Bo'sh turgan" serverni qaytarib olishi mumkin (bizning bot ko'p vaqt bo'sh turadi) |
| Render / Railway va shu kabi tekin tariflar | tekin | ❌ uxlab qoladi yoki cheklangan, 24/7 uchun yaramaydi |
| Uydagi kompyuter | tekin | elektr yoki internet o'chsa, bot to'xtaydi |
| Hetzner yoki O'zbekistondagi hosting | ≈ $4–5/oy | eng xotirjam variant |

Tekin server beqaror bo'lsa, pullik VPS'ga o'tiladi (kod o'zgarmaydi, Docker bilan ko'chirish oson).
Server **asl ega nomida** ochilgani ma'qul (§14).

---

## 14. Akkauntlar va egalikni o'tkazish

Kanal, guruh va bot hozir buyurtmachining (loyiha quruvchisining) akkauntidan ochiladi,
keyin **asl egaga (HR)** o'tkaziladi:

- **Kanal va guruh.** Yangi egani admin qilib, barcha huquqlarni berish → "Egalikni o'tkazish".
  Talab: o'tkazuvchi akkauntda **ikki bosqichli tasdiqlash (2FA)** yoqilganiga **kamida 7 kun**
  bo'lgan bo'lishi kerak. → **2FA ni hoziroq yoqish kerak.** O'tkazgandan keyin kanal va
  guruh ID'si o'zgarmaydi, bot ishlayveradi.
- **Bot.** @BotFather → `/mybots` → bot → Transfer Ownership (2FA talab qilinishi mumkin).
  O'tkazgandan keyin yangi ega **tokenni yangilashi** (Revoke) va yangi tokenni `.env` ga
  qo'yishi kerak.
- **Moderatsiya.** Asl egani `ADMIN_IDS` ga qo'shish kerak. U botga `/start` yozishi shart.
- **Claude API kaliti va server.** Iloji bo'lsa, **boshidanoq asl ega nomida** ochiladi
  (to'lov uning kartasidan bo'ladi). API hisobini keyin o'tkazish noqulay.

---

## 15. Xavflar va qonuniy masalalar

1. **Manba kanallar egalari** postlari ko'chirilishiga qarshi bo'lishi mumkin. Manbani
   ko'rsatish (`SHOW_SOURCE`) yoki kanal egalari bilan kelishish buyurtmachining qarori.
2. **Shaxsiy ma'lumotlar qonuni (O'zbekiston).** Fuqarolar shaxsiy ma'lumotlarini mamlakat
   ichidagi serverlarda saqlash talabi bor. Yumshatish choralari: kontaktlar faqat hash
   ko'rinishida, matnlar 7 kundan keyin o'chiriladi. Chet el serveridan foydalanish
   bo'yicha **yurist bilan maslahatlashish** tavsiya qilinadi.
3. **Saytlar shartlari** (hh.uz va boshqalar). Avval rasmiy API va shartlar tekshiriladi.
4. **Firibgar vakansiyalar** HR kanali obro'siga ta'sir qiladi. Shubhali postlar joylanmaydi.
5. **Telegram** veb-sahifani o'zgartirishi yoki juda tez-tez so'rovlarni cheklashi mumkin.
   Parser buzilsa, logda ko'rinsin.

---

## 16. Bosqichlar (roadmap)

| Bosqich | Ichida | Taxminiy muddat |
|---|---|---|
| **1. MVP** | 9 ta Telegram kanal, filtr, AI ajratish, tekshiruv, 3 kunlik dublikat, moderatsiya, shablon, kanal + topikli guruh, `/stats`, Docker, testlar, `try_post`, README | 1–2 hafta |
| **2.** | hh.uz (ilova tasdiqlangach), dublikat chegaralarini haqiqiy ma'lumot bo'yicha sozlash, ishonch hosil bo'lgach avtomatik rejim | +1–2 hafta |
| **3.** | Bot ichida admin panel (manba qo'shish/o'chirish, toʻxtatish kalit so'zlari), kengaytirilgan statistika, boshqa saytlar | +2 hafta |
| **4. Kelajakda** | Obunachilar uchun shaxsiy filtr va bildirishnoma ("faqat masofaviy IT middle"), loyihadan daromad qilish yo'li | — |

---

## 17. Buyurtmachidan kutilayotgan narsalar va ochiq savollar

### 17.1 Kerakli narsalar (ishga tushirish uchun)

- [ ] **Telegram akkauntda 2FA yoqish** (egalikni o'tkazish uchun 7 kun kutish kerak, shuning uchun darhol).
- [ ] **@BotFather'da bot yaratish**, tokenni olish.
- [ ] **HR kanalini ochish**, botni "Xabar joylash" huquqi bilan admin qilish.
- [ ] **Topikli guruh ochish** (Sozlamalar → Topics yoqish). Botni "Xabar yuborish" va
      "Topiklarni boshqarish" huquqlari bilan admin qilish. A'zolarning yozishini o'chirish.
      Guruh ID'sini (`-100...`) aniqlash.
- [ ] **HR (va o'zining) Telegram ID'lari** (@userinfobot). Botga `/start` yozish.
- [ ] **console.anthropic.com da API kaliti** (iloji bo'lsa, asl ega nomidan) va $5–10 balans.
- [ ] **Server tanlash va ochish** (tavsiya: Google Cloud e2-micro, iloji bo'lsa ega nomida).
- [ ] **Har xil kanallardan 20–30 ta haqiqiy post namunasi** (AI aniqligini sinash uchun,
      ayniqsa bir nechta lavozimli va ruscha/inglizcha postlar).
- [ ] **hh.uz uchun:** hh akkaunt ochib, dev.hh.ru da ilova ro'yxatdan o'tkazish (2-bosqich).
- [ ] Kodni saqlash uchun **GitHub repozitoriy**.

### 17.2 Ochiq savollar (buyurtmachi qaror qiladi)

1. ~~Manba havolasi~~ **Hal qilindi:** postda ko'rsatilmaydi (`SHOW_SOURCE=false`). Moderatsiya xabarida HR uchun "asl post" havolasi qoladi.
2. **Model:** sinovdan keyin Haiku 5.5 yetarlimi yoki kuchliroq model kerakmi?
3. **Moderatsiya** qancha davom etadi, avtomatik rejimga qachon o'tiladi?
4. **Toifalar ro'yxati** (§7) ma'qulmi yoki o'zgartirish kerakmi?
5. ~~Aloqasi yo'q vakansiyalar~~ **Hal qilindi:** butunlay tashlab yuboriladi (§3, 19-qaror).
6. **Shubhali vakansiyalar** jim o'tkazib yuborilsinmi yoki HR'ga ogohlantirish bilan
   ko'rsatilsinmi? Hozir standart: o'tkazib yuboriladi va logga yoziladi.
7. **Server** qaysi biri va kimning nomida?
8. **Kontaktlarni chet el serverida saqlash** bo'yicha yurist fikri.

---

## 18. Tekshirilmagan farazlar (birinchi navbatda sinab ko'ring)

Muhokama paytida tarmoq cheklangani uchun quyidagilar **haqiqiy muhitda sinalmagan**:

1. `t.me/s/<kanal>` sahifasi 9 ta kanalning har birida ochiladimi va §6.1 dagi HTML
   tuzilishi (class nomlari) hozir ham shundaymi?
2. Telegram 120 soniyalik polling'da cheklov (429) qo'yadimi?
3. ~~Rasm havolalarini yuklab olish~~ Kerak emas: rasm ishlatilmaydi (§3, 18-qaror).
4. Claude `claude-haiku-5-5` o'zbekcha (lotin, kirill), ruscha va inglizcha postlarda
   §6.4 qoidalarini qanchalik aniq bajaradi (ayniqsa "vakansiya emas" va firibgarlikni ajratish)?
5. hh.uz API bo'yicha §4.2 dagi barcha savollar.
6. Dublikat chegaralari (0.8 / 0.85 / 0.6) haqiqiy ma'lumotda to'g'ri ishlaydimi?
7. Bot guruhda `createForumTopic` va `message_thread_id` bilan yuborishni berilgan huquqlar
   bilan bajara oladimi?

---

## 19. Tayyor bo'lish mezonlari (MVP qabul qilinadi, agar)

- [ ] 9 ta kanaldagi yangi vakansiya 5 daqiqa ichida HR'ga moderatsiya uchun (yoki avto
      rejimda kanalga) keladi.
- [ ] Post §8 dagi shablonda, o'zbekcha lotinda, bo'sh qatorlarsiz chiqadi.
- [ ] Postda yo'q ma'lumot (oylik, daraja, manzil, telefon) hech qachon chiqmaydi.
- [ ] Ofis manzili bo'lsa xarita havolasi bor, masofaviy yoki manzilsiz bo'lsa yo'q.
- [ ] Bir xil vakansiya 3 kun ichida ikkinchi marta chiqmaydi (boshqa kanaldan kelsa ham).
- [ ] Vakansiya guruhda o'z sohasidagi topikka tushadi. Topiklar avtomatik yaratiladi.
- [ ] Reklama, rezyume, kurs va firibgarlik postlari joylanmaydi.
- [ ] Bot qayta ishga tushganda eski postlar qayta joylanmaydi va navbat yo'qolmaydi.
- [ ] Bitta kanal yoki API xatosi botni to'xtatmaydi.
- [ ] `/stats` oxirgi 24 soatni to'g'ri ko'rsatadi.
- [ ] Barcha testlar o'tadi. README bo'yicha yangi odam botni ishga tushira oladi.
- [ ] Oylik AI xarajati kuniga ~300 post uchun ≈ $5–10 atrofida (birinchi hafta kuzatiladi).
