# HR Vakansiya Boti

Ochiq Telegram kanallardan vakansiyalarni o'qiydi, AI yordamida tekshirib, bitta shablonga soladi
va HR kanaliga hamda topikli guruhga (soha bo'yicha) joylaydi. Faqat matn bilan ishlaydi: rasm
o'qilmaydi va joylanmaydi. Aloqa ma'lumoti (telefon, Telegram, email yoki ariza havolasi) bo'lmagan
vakansiya joylanmaydi.

Texnik topshiriq: `docs/TZ.md`.

## 1. Telegram tayyorgarligi

1. Telegram akkauntda ikki bosqichli tasdiqlashni (2FA) yoqing. Kanal va botni keyin egasiga
   o'tkazish uchun 2FA kamida 7 kun yoqilgan bo'lishi kerak.
2. @BotFather'da `/newbot` buyrug'i bilan bot yarating va tokenni oling.
3. HR kanalini oching. Botni admin qiling, "Xabar joylash" huquqi bilan.
4. Guruh oching, Sozlamalar → Topics (Mavzular) ni yoqing. Botni admin qiling, "Xabar yuborish"
   va "Topiklarni boshqarish" huquqlari bilan. A'zolar yozishini o'chirib qo'ying.
5. Guruh ID'sini aniqlang (`-100...`). Buning uchun guruhga @userinfobot (yoki @RawDataBot)
   ni vaqtincha qo'shish mumkin.
6. HR va o'zingizning Telegram ID'ingizni @userinfobot orqali bilib oling.
7. HR botga `/start` yozsin. Busiz bot unga moderatsiya xabarlarini yubora olmaydi.

## 2. AI kaliti

Uchta provayderdan bittasi yetarli. `.env` da `LLM_PROVIDER` ni tanlang va o'sha kalitni yozing:

| Provayder | `LLM_PROVIDER` | Kalit | Qayerdan |
|---|---|---|---|
| Claude | `anthropic` | `ANTHROPIC_API_KEY` | console.anthropic.com |
| ChatGPT | `openai` | `OPENAI_API_KEY` | platform.openai.com |
| Gemini | `gemini` | `GEMINI_API_KEY` | aistudio.google.com |

Model `LLM_MODEL` da beriladi. Bo'sh qoldirilsa, provayderning arzon modeli olinadi.

## 3. Sozlamalar

```bash
cp .env.example .env
chmod 600 .env
```

`.env` ni oching va to'ldiring. Har qatorning ma'nosi faylning o'zida yozilgan. Muhimlari:

- `MODERATION=true`: har vakansiya avval HR'ga "✅ Joylash / ❌ Rad etish" tugmalari bilan keladi.
  AI'ga ishonch hosil bo'lgach `false` qiling, shunda darhol joylanadi.
- `SOURCE_CHANNELS`: manba kanallar. Bo'sh bo'lsa 9 ta standart kanal ishlatiladi.
- `SHOW_SOURCE`: postda "🔎 Manba" havolasi ko'rinsinmi (standart: yo'q).
- `BACKFILL_ON_START`: birinchi ishga tushishda har kanaldan nechta eski post olinsin. `0`
  bo'lsa faqat bundan keyingi yangi postlar olinadi.

Sozlamada xato bo'lsa, bot ishga tushmaydi va nimani to'g'rilash kerakligini yozadi.

## 4. Postni sinab ko'rish (Telegram'siz)

Bitta post matnini faylga saqlang va AI natijasini ko'ring. Telegram'ga hech narsa yuborilmaydi,
faqat AI kaliti kerak:

```bash
python -m app.try_post post.txt --source ishmi_ish --json
```

## 5. Ishga tushirish (Docker)

```bash
docker compose up -d --build
docker compose logs -f
```

Bot server qayta yonganda o'zi ishga tushadi (`restart: unless-stopped`). Baza `data/bot.db`
faylida saqlanadi, qayta ishga tushganda navbat yo'qolmaydi.

Docker'siz (dasturchi uchun):

```bash
python3.13 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m app.main
```

## 5.1 Serverga qo'yish (hozir: Oracle Cloud)

Hozirgi server: Oracle Cloud, Ubuntu 24.04 (ARM), papka `~/hr-vakansiya-bot`. Image serverning o'zida
yig'iladi. Ikki nusxa bir vaqtda ishlamasligi kerak: yangi joyda ishga tushirishdan oldin eskisini
to'xtating.

```bash
# Mac'dan kodni yangilash (.env va baza serverda qoladi)
rsync -az -e "ssh -i ~/.ssh/dalil_oracle" --exclude .venv --exclude .git --exclude data --exclude .env \
  ./ ubuntu@SERVER_IP:~/hr-vakansiya-bot/
ssh -i ~/.ssh/dalil_oracle ubuntu@SERVER_IP "cd ~/hr-vakansiya-bot && docker compose up -d --build"

# Loglar
ssh -i ~/.ssh/dalil_oracle ubuntu@SERVER_IP "docker logs -f --tail 50 hr-vakansiya-bot"
```

Boshqa serverga ko'chirish: eski serverda `docker compose down`, keyin `~/hr-vakansiya-bot` papkasini
(`.env` va `data/bot.db` bilan birga) yangi serverga ko'chiring va `docker compose up -d --build`.

## 6. Bot buyruqlari

- `/start`: holat, rejim, manbalar.
- `/stats`: oxirgi 24 soatda nechta post kelgani, joylangani, dublikat, shubhali va h.k.

## 7. Qayerda nimani o'zgartirish mumkin

| Nima | Qayerda |
|---|---|
| Post shabloni | `templates/vacancy.html.j2` (qayta ishga tushirish kerak) |
| Toifalar, topik nomlari, heshteglar | `app/categories.py` |
| AI ko'rsatmasi (prompt) | `app/llm/prompt.py` |
| Oldindan filtr kalit so'zlari | `app/prefilter.py` |
| Dublikat chegaralari | `app/dedup.py` (`TITLE_SIM`, `COMPANY_SIM`, `TEXT_JACCARD`) |

## 8. Testlar

```bash
.venv/bin/pytest -q
```
