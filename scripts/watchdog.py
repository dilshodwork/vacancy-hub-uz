#!/usr/bin/env python3
"""Serverdagi qo'riqchi: bot to'xtasa yoki osilib qolsa, adminlarga Telegram'da xabar beradi.

Bot ichidan emas, serverning o'zidan (cron, har 2 daqiqa) ishlaydi, shuning uchun bot jarayoni o'lganda ham
ishlaydi. Faqat Python standart kutubxonasi, Docker konteyneridan tashqarida.

Tekshiradi:
  1. `hr-vakansiya-bot` konteyneri ishlayaptimi (docker inspect)
  2. data/heartbeat 5 daqiqadan eski emasmi (bot har daqiqada yangilaydi)
Holat o'zgarganda xabar: "to'xtadi" (keyin to'xtab turgan bo'lsa har 3 soatda eslatma) va "qayta ishlayapti".
Kimga: .env dagi ALERT_CHAT_IDS, bo'lmasa ADMIN_IDS. Token hech qayerga chop etilmaydi.

O'rnatish (serverda):  crontab -e
  */2 * * * * cd /home/ubuntu/hr-vakansiya-bot && /usr/bin/python3 scripts/watchdog.py >> watchdog/watchdog.log 2>&1
"""
import json
import os
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONTAINER = "hr-vakansiya-bot"
HEARTBEAT = os.path.join(ROOT, "data", "heartbeat")
STATE = os.path.join(ROOT, "watchdog", "state.json")
STALE = 5 * 60
REMIND = 3 * 3600
TZ = timezone(timedelta(hours=5))


def read_env() -> dict:
    env = {}
    with open(os.path.join(ROOT, ".env")) as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def recipients(env: dict) -> list[str]:
    raw = env.get("ALERT_CHAT_IDS") or env.get("ADMIN_IDS") or ""
    ids = [x.strip() for x in raw.split(",") if x.strip()]
    for extra in extra_admins():          # bot orqali qo'shilgan admin (egasi)
        if extra not in ids:
            ids.append(extra)
    return ids


def extra_admins() -> list[str]:
    try:
        import sqlite3
        con = sqlite3.connect(f"file:{os.path.join(ROOT, 'data', 'bot.db')}?mode=ro", uri=True, timeout=5)
        row = con.execute("SELECT value FROM meta WHERE key='extra_admin_ids'").fetchone()
        con.close()
        return [str(int(x)) for x in json.loads(row[0])] if row else []
    except Exception:
        return []


def send(env: dict, text: str) -> int:
    ok = 0
    for chat in recipients(env):
        data = urllib.parse.urlencode({"chat_id": chat, "text": text, "parse_mode": "HTML"}).encode()
        try:
            urllib.request.urlopen(f"https://api.telegram.org/bot{env['BOT_TOKEN']}/sendMessage", data=data, timeout=20)
            ok += 1
        except Exception as e:  # tokenni chiqarmaslik uchun faqat turi
            print(f"{now_s()} yuborilmadi {chat}: {type(e).__name__}", flush=True)
    return ok


def now_s() -> str:
    return datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S")


def container_state() -> tuple[bool, str]:
    try:
        out = subprocess.run(["docker", "inspect", "-f", "{{.State.Status}}|{{.State.Restarting}}|{{.RestartCount}}",
                              CONTAINER], capture_output=True, text=True, timeout=30)
    except Exception as e:
        return False, f"docker javob bermadi ({type(e).__name__})"
    if out.returncode != 0:
        return False, "konteyner topilmadi"
    status, restarting, count = (out.stdout.strip().split("|") + ["", "", ""])[:3]
    if status != "running" or restarting == "true":
        return False, f"konteyner holati: {status}" + (" (qayta ishga tushyapti)" if restarting == "true" else "")
    return True, f"running, restart {count}"


def heartbeat_age() -> float | None:
    try:
        with open(HEARTBEAT) as f:
            return time.time() - float(json.load(f)["ts"])
    except Exception:
        try:
            return time.time() - os.path.getmtime(HEARTBEAT)
        except OSError:
            return None


def load_state() -> dict:
    try:
        with open(STATE) as f:
            return json.load(f)
    except Exception:
        return {"down": False}


def save_state(st: dict):
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    tmp = STATE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(st, f)
    os.replace(tmp, STATE)


def main() -> int:
    env = read_env()
    st = load_state()
    now = time.time()
    running, info = container_state()
    age = heartbeat_age()
    reason = None
    if not running:
        reason = info
    elif age is None:
        reason = "bot heartbeat faylini yozmayapti"
    elif age > STALE:
        reason = f"{int(age // 60)} daqiqadan beri javob bermayapti (osilib qolgan)"

    if reason:
        if not st.get("down"):
            fails = st.get("fails", 0) + 1
            if fails < 2:                 # deploy paytidagi qisqa uzilishda soxta xabar bo'lmasin
                st.update(fails=fails, first_fail=st.get("first_fail") or now)
                save_state(st)
                print(f"{now_s()} fail 1: {reason}", flush=True)
                return 1
            st = {"down": True, "since": st.get("first_fail") or now, "last_alert": now, "reason": reason}
            send(env, f"🔴 <b>Vacancy Hub UZ boti to'xtadi</b>\nSabab: {reason}\nVaqt: {now_s()}\n\n"
                      "Docker uni o'zi qayta ishga tushirishga harakat qiladi. Tiklanganda yana xabar beraman.")
            print(f"{now_s()} DOWN: {reason}", flush=True)
        elif now - st.get("last_alert", 0) >= REMIND:
            mins = int((now - st["since"]) // 60)
            send(env, f"🔴 Bot hali ham ishlamayapti ({mins} daqiqadan beri).\nSabab: {reason}")
            st["last_alert"] = now
            print(f"{now_s()} STILL DOWN: {reason}", flush=True)
        save_state(st)
        return 1
    if st.get("down"):
        mins = int((now - st.get("since", now)) // 60)
        send(env, f"✅ <b>Bot qayta ishlayapti</b>\n{mins} daqiqa to'xtab turdi. Vaqt: {now_s()}")
        print(f"{now_s()} UP after {mins} min", flush=True)
    save_state({"down": False, "fails": 0, "checked": now})
    return 0


if __name__ == "__main__":
    if "--test" in sys.argv:          # faqat holatni ko'rsatadi, xabar yubormaydi
        print("container:", container_state(), "heartbeat age:", heartbeat_age(),
              "recipients:", len(recipients(read_env())))
        sys.exit(0)
    sys.exit(main())
