<p align="center">
  <img src="assets/brand/cover.png" alt="Vacancy Hub UZ" width="820">
</p>

<h1 align="center">Vacancy Hub UZ</h1>

<p align="center">
  An AI-assisted job aggregator for Telegram in Uzbekistan.<br>
  It reads public vacancy channels, turns messy posts into one clean format, filters spam and duplicates,
  and publishes them to a channel, a forum group split by industry, and personal job alerts.
</p>

<p align="center">
  <a href="https://t.me/vacancyhub_uz">Channel</a> ·
  <a href="https://t.me/vacancyhub_chat">Group</a> ·
  <a href="https://t.me/VacancyHubUzBot">Bot</a>
</p>

---

## The problem

Job posts in Uzbek Telegram are scattered across dozens of channels. They come in Uzbek (Latin and Cyrillic),
Russian and English, in any format, often without a salary or a contact, and the same vacancy is reposted
in five places. A job seeker has to scroll through all of it. An HR specialist who runs a channel has to
copy, rewrite and check every post by hand.

Vacancy Hub UZ automates that work for an HR specialist who owns the channel, and keeps a human in the loop
where it matters.

## What it does

**For job seekers**
- One channel with every vacancy in the same layout: title, company, salary, location, requirements, contact.
- A forum group where vacancies land in their industry topic (IT, sales, education, medicine and 7 more),
  so you can mute everything you don't need.
- Personal job alerts: the bot asks a few questions (industry, city, level, format, minimum salary,
  keywords) and forwards every new matching vacancy to you.

**For employers**
- Post a vacancy directly through the bot for free: a 16-step guided form with buttons, a live preview
  in the exact channel format, edit any field, then submit for review.
- "My vacancies": see the status and close the post yourself once the position is filled.

**For the HR admin**
- One-tap moderation of every vacancy, with a ban button for spam.
- Close a vacancy on an employer's request by forwarding the post, sending its link or just the employer's
  phone number. A closed vacancy is blocked from reappearing for 30 days.
- Manage source channels from the bot: add (validated), pause, remove.
- Daily, weekly and monthly reports: subscriber growth, joins and leaves, vacancies by industry, salary
  medians, cities, top viewed posts, most active sources, moderation stats.
- Monitoring: an external watchdog alerts in Telegram if the bot stops, and the bot itself warns when
  sources stop updating or the AI starts failing.
- A daily self-promotion post for the channel, rotated text, yesterday's copy deleted automatically.

## How it works

```mermaid
flowchart TD
    A[Public Telegram channels<br/>t.me/s/&lt;channel&gt;] --> B[Collector<br/>every 2 min]
    H[Employer via bot form] --> M
    B --> C[Prefilter<br/>free, no AI]
    C --> D{Exact duplicate?}
    D -- yes --> X[skip]
    D -- no --> E[LLM extraction<br/>strict JSON schema]
    E --> F[Validation<br/>contacts must exist in the text]
    F --> G{Fuzzy duplicate<br/>within 3 days?}
    G -- yes --> X
    G -- no --> M[HR moderation]
    M --> P[Publisher]
    P --> CH[Channel]
    P --> GR[Forum group topic]
    P --> AL[Matching job alerts]
```

It is a pipeline, not an agent: every stage is deterministic code except one LLM call that turns free text
into a typed `Vacancy` object. Everything around that call exists to keep the model honest.

## Engineering notes

- **The model is not trusted with facts.** Phone numbers, usernames and emails returned by the LLM are kept
  only if they appear in the original text, and the source channel's own signature is excluded. Employment
  type and work format are dropped unless a matching keyword is in the post, because cheap models like to
  invent "full-time, office". A city is kept only if it is written in the text in some spelling (aliases,
  Latin/Cyrillic, Turkish-style letters).
- **Provider-agnostic LLM layer.** Claude, OpenAI and Gemini sit behind one interface and the same Pydantic
  schema. Switching is one environment variable. An evaluation script runs a model on a
  sample of real posts and saves the parsed output for a field-by-field comparison.
- **Deduplication in two layers.** Normalized-text fingerprints catch exact reposts before any AI cost.
  After extraction, title similarity plus a shared contact, a similar company or similar text catches
  rewritten copies. A copy without a contact is rejected before dedup, so the copy with a phone number wins.
- **Idempotent publishing.** Message IDs are stored right after each send (channel, then topic), so a retry
  after a partial failure never double-posts. Reports claim their period in the database before sending,
  so a restart can't send them twice.
- **Data retention.** Raw post texts are wiped after 7 days. A small contact-free `facts` record per
  published vacancy survives, which is what monthly reports and the 30-day block use.
- **Compliance.** The hh.uz integration uses only the official API (pending app approval). It posts a short
  card with a link and no AI rewrite, and removes archived vacancies, as the API terms require. Scraping
  hh.uz pages is deliberately not implemented.
- **Text only.** Images are never read, sent to the AI or reposted. Only a photo's caption is used.

## Tech stack

Python 3.13, asyncio · python-telegram-bot 22 · httpx + BeautifulSoup · Pydantic 2 · Jinja2 templates ·
SQLite (WAL) · Anthropic / OpenAI / Google GenAI SDKs · Docker on an ARM (aarch64) Oracle Cloud VM ·
a cron watchdog · pytest (596 tests)

## Project structure

```
app/
  main.py            async loops: collect, process, moderate, publish, reports, alerts, health
  pipeline.py        prefilter -> LLM -> validation -> dedup -> status
  llm/               provider adapters + prompt
  validate.py        anti-hallucination rules, contact checks, city normalization
  dedup.py           fingerprint and fuzzy duplicate detection
  render.py          Telegram HTML rendering (templates/vacancy.html.j2)
  publisher.py       channel + forum topics (with topic icons), moderation, retraction
  bot.py             admin commands and routing
  bot_public.py      public menu, vacancy form, job alert form
  submit.py          direct-posting form engine and parsers (salary, phones, contacts)
  alerts.py          job alert matching and delivery
  closing.py         close a vacancy on request (forward / link / contact lookup)
  reports.py         daily / weekly / monthly reports
  promo.py           daily self-promotion post
  health.py          heartbeat + in-bot health checks
  sources/           t.me/s parser, hh.uz API client
scripts/             watchdog, hh.uz OAuth helper, AI accuracy evaluation
tests/               596 tests, fixtures are anonymized
docs/                specification (Uzbek), module contracts, deployment guide
assets/brand/        logo, cover, bot avatar, ad posters
```

## Running it

```bash
python3.13 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
cp .env.example .env      # bot token, channel/group IDs, admin IDs, one LLM key
pytest -q
python -m app.main
```

Or with Docker:

```bash
docker compose up -d --build
```

The bot must be an admin in the channel (post, edit, delete messages) and in a forum-enabled group
(manage topics). See [docs/README.uz.md](docs/README.uz.md) for the full setup guide (in Uzbek) and
[docs/TZ.md](docs/TZ.md) for the specification.

Try a single post without Telegram:

```bash
python -m app.try_post post.txt --json
```

## Brand

<p>
  <img src="assets/brand/logo.png" width="120" alt="logo">
  <img src="assets/brand/bot_avatar.png" width="120" alt="bot avatar">
</p>
<img src="assets/brand/ad_all_in_one.png" width="820" alt="ad poster">

---

Built by Dilshod ([@dilshodwork](https://github.com/dilshodwork)) for an HR specialist in Tashkent.
