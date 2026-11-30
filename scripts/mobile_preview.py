"""Telefon ko'rinishini tekshirish uchun: namunaviy postlarni Telegram pufagiga o'xshash HTML'ga chizadi."""
import html, sys
sys.path.insert(0, '.')
from app.render import render_vacancy, render_hh_card, post_buttons
from app.schema import Vacancy

full = Vacancy(title="Sotuv menejeri", company="Baland Savdo MChJ", category="sales", level="junior",
               salary_from=6_000_000, salary_to=9_000_000, salary_currency="UZS", city="Toshkent",
               address="Chilonzor tumani, 9-kvartal", landmark="Novza metro bekati", work_format="office",
               employment_type="full_time", schedule="Du–Sha, 9:00–18:00", experience="1 yildan",
               requirements=["Savdoda 1 yillik tajriba", "Rus tilini bilish", "Muloqotga ochiqlik"],
               responsibilities=["Mijozlar bilan telefon orqali ishlash", "CRM'da bitimlarni yuritish"],
               conditions=["Rasmiy ishga joylashish", "Oylik + bonus", "Bepul tushlik"],
               phones=["+998 90 100 00 01"], telegram_contacts=["@hr_contact_1"])
short = Vacancy(title="Kassir", company="Korzinka", category="service", salary_negotiable=True,
                city="Samarqand", work_format="office", employment_type="shift",
                phones=["+998 90 100 00 02"])
it = Vacancy(title="Backend Developer (Python)", company="Uzum", category="it", level="middle",
             salary_from=1500, salary_to=2500, salary_currency="USD", work_format="hybrid", city="Toshkent",
             employment_type="full_time", experience="3 yil",
             requirements=["Python, FastAPI, PostgreSQL", "Docker, CI/CD"],
             apply_links=["https://uzum.uz/careers/123"], emails=["hr@example.uz"])

def bubble(h, rows):
    body = h.replace("\n", "<br>")
    btns = "".join(f'<div class="btn">{html.escape(t)}</div>' for row in rows for t, _u in row)
    return f'<div class="msg"><div class="b">{body}</div>{btns}</div>'

posts = []
for v, links in ((full, []), (short, []), (it, ["https://uzum.uz/careers/123"])):
    h = render_vacancy(v, source_url=None, show_source=False, post_urls=links)
    posts.append(bubble(h, post_buttons(v.model_dump(mode="json"), bot_username="VacancyHubUzBot")))
page = f"""<!doctype html><html><head><meta name=viewport content="width=390">
<style>body{{margin:0;background:#8fb08a;font-family:-apple-system,'SF Pro Text',Helvetica,Arial;}}
.msg{{margin:10px 8px 14px 8px;max-width:340px}}
.b{{background:#fff;border-radius:14px;padding:8px 12px;font-size:16px;line-height:1.32;color:#000}}
a{{color:#168acd;text-decoration:none}}
.btn{{background:rgba(0,0,0,.25);color:#fff;border-radius:10px;margin-top:4px;text-align:center;padding:9px 4px;font-size:15px;font-weight:500;
white-space:nowrap;overflow:hidden;text-overflow:ellipsis}}</style></head><body>{''.join(posts)}</body></html>"""
open(sys.argv[1], "w").write(page)
print(sys.argv[1])
