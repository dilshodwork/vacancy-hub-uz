"""SQLite baza (TZ §9). Bitta fayl, WAL rejimi.

Vaqtlar unix soniyada (float).

Kontaktlar: dublikat qidirish uchun `vacancies.contact_hashes` da faqat hash. Lekin xom kontakt
(telefon, email) ham bor: `items.text` va `vacancies.data`/`html` da retention_days (7 kun) davomida
turadi, keyin `cleanup()` o'chiradi (moderatsiya/joylash navbatidagilar bundan mustasno). Tugallanmagan
formalar (`drafts`, `seeker_drafts`) DRAFT_TTL_DAYS (2 kun) dan keyin `cleanup()` da o'chadi.
`facts` da kontakt yo'q, u hisobotlar uchun doim qoladi.
"""
import json
import os
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import dataclass

DRAFT_TTL_DAYS = 2   # submit.DRAFT_TTL / alerts.DRAFT_TTL bilan bir xil: shundan eski forma kerak emas

SCHEMA = """
CREATE TABLE IF NOT EXISTS source_state(
  source TEXT PRIMARY KEY,
  last_post_id INTEGER,
  updated_at REAL
);
CREATE TABLE IF NOT EXISTS items(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source TEXT NOT NULL,
  source_key TEXT NOT NULL UNIQUE,
  source_url TEXT,
  text TEXT,
  links TEXT,
  fingerprint TEXT,
  status TEXT NOT NULL DEFAULT 'new',
  reason TEXT,
  attempts INTEGER NOT NULL DEFAULT 0,
  next_attempt_at REAL,
  created_at REAL NOT NULL,
  updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_items_status ON items(status, next_attempt_at);
CREATE INDEX IF NOT EXISTS ix_items_fp ON items(fingerprint, created_at);
CREATE TABLE IF NOT EXISTS vacancies(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  item_id INTEGER NOT NULL REFERENCES items(id),
  data TEXT,
  html TEXT,
  category TEXT,
  title_norm TEXT,
  company_norm TEXT,
  contact_hashes TEXT,
  status TEXT NOT NULL,
  reason TEXT,
  moderation_msg TEXT,
  channel_msg_id INTEGER,
  group_msg_id INTEGER,
  attempts INTEGER NOT NULL DEFAULT 0,
  next_attempt_at REAL,
  created_at REAL NOT NULL,
  updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_vac_status ON vacancies(status, created_at);
CREATE TABLE IF NOT EXISTS topics(
  category TEXT PRIMARY KEY,
  thread_id INTEGER NOT NULL
);
-- TG post va hh.uz vakansiyasi bir xil chiqqan holatlar (kim kimdan ko'chirgani kuzatiladi)
CREATE TABLE IF NOT EXISTS hh_matches(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tg_item_id INTEGER NOT NULL,
  hh_item_id INTEGER NOT NULL,
  tg_source TEXT,
  tg_url TEXT,
  hh_url TEXT,
  first TEXT,              -- 'hh' yoki 'tg': qaysi biri bazaga oldin tushgan
  created_at REAL NOT NULL,
  UNIQUE(tg_item_id, hh_item_id)
);
CREATE INDEX IF NOT EXISTS ix_hh_matches_time ON hh_matches(created_at);
-- Hisobotlar uchun: kanal/guruh a'zolari soni (har hisobotda va birinchi ishga tushishda)
CREATE TABLE IF NOT EXISTS member_snapshots(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  taken_at REAL NOT NULL,
  kind TEXT NOT NULL,          -- baseline | daily | weekly | monthly
  channel_members INTEGER,
  group_members INTEGER
);
CREATE INDEX IF NOT EXISTS ix_snap_time ON member_snapshots(taken_at);
-- Kim qo'shildi/chiqdi (faqat hodisa turi va vaqti, foydalanuvchi saqlanmaydi)
CREATE TABLE IF NOT EXISTS member_events(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  chat TEXT NOT NULL,          -- channel | group
  kind TEXT NOT NULL,          -- join | leave
  at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_mevents_time ON member_events(at);
-- Yuborilgan hisobotlar (bir davr uchun bir marta)
CREATE TABLE IF NOT EXISTS reports(
  kind TEXT NOT NULL,
  period_key TEXT NOT NULL,
  period_start REAL,
  period_end REAL,
  sent_at REAL,
  data TEXT,
  PRIMARY KEY(kind, period_key)
);
-- Botga /start bosgan foydalanuvchilar (to'g'ridan-to'g'ri e'lon berish uchun)
CREATE TABLE IF NOT EXISTS users(
  user_id INTEGER PRIMARY KEY,
  first_name TEXT,
  username TEXT,
  started_at REAL NOT NULL,
  last_seen REAL,
  banned INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_users_started ON users(started_at);
-- Vakansiya formasi: qaysi savolda turgani va javoblar (bot qayta ishga tushsa ham saqlanadi)
CREATE TABLE IF NOT EXISTS drafts(
  user_id INTEGER PRIMARY KEY,
  step TEXT NOT NULL,
  data TEXT NOT NULL,
  editing INTEGER NOT NULL DEFAULT 0,
  updated_at REAL NOT NULL
);
-- Ish qidiruvchi obunasi: mos yangi vakansiyalar shaxsan yuboriladi
CREATE TABLE IF NOT EXISTS subscriptions(
  user_id INTEGER PRIMARY KEY,
  profile TEXT NOT NULL,         -- JSON: name, categories, cities, remote_ok, levels, formats, min_salary, keywords
  active INTEGER NOT NULL DEFAULT 1,
  created_at REAL NOT NULL,
  updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS seeker_drafts(
  user_id INTEGER PRIMARY KEY,
  step TEXT NOT NULL,
  data TEXT NOT NULL,
  editing INTEGER NOT NULL DEFAULT 0,
  updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS alert_log(
  user_id INTEGER NOT NULL,
  vac_id INTEGER NOT NULL,
  sent_at REAL NOT NULL,
  PRIMARY KEY(user_id, vac_id)
);
CREATE INDEX IF NOT EXISTS ix_alert_time ON alert_log(sent_at);
-- Manba kanallar (bot orqali qo'shiladi/o'chiriladi; birinchi ishga tushishda SOURCE_CHANNELS dan to'ldiriladi)
CREATE TABLE IF NOT EXISTS sources(
  username TEXT PRIMARY KEY,
  active INTEGER NOT NULL DEFAULT 1,
  added_by TEXT,
  added_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS meta(
  key TEXT PRIMARY KEY,
  value TEXT
);
"""

# Eski bazaga qo'shiladigan ustunlar (jadval, ustun, turi)
MIGRATIONS = [
    ("vacancies", "next_check_at", "REAL"),   # hh: arxivga tushganini keyingi tekshirish vaqti
    ("vacancies", "published_at", "REAL"),    # kanalga joylangan vaqt (hisobotlar uchun)
    ("vacancies", "moderated_at", "REAL"),    # HR tugmani bosgan vaqt
    ("vacancies", "facts", "TEXT"),           # hisobot uchun qisqa ma'lumot (kontaktsiz, tozalanmaydi)
    ("vacancies", "closed_at", "REAL"),       # HR ish beruvchi so'rovi bilan yopgan vaqt
    ("vacancies", "submitter_id", "INTEGER"), # bot orqali o'zi joylagan foydalanuvchi (to'g'ridan-to'g'ri e'lon)
    ("vacancies", "moderation_retry_at", "REAL"),  # kartochka ba'zi moderatorlarga yetmagan: qolganlariga qayta
]

# facts ichiga yoziladigan maydonlar: kontakt va matn yo'q, shuning uchun 7 kunlik tozalashda qoladi
FACT_FIELDS = ("title", "category", "company", "city", "level", "work_format", "employment_type",
               "salary_from", "salary_to", "salary_currency", "salary_negotiable")


def vacancy_facts(data: dict, source: str | None) -> dict:
    f = {k: data.get(k) for k in FACT_FIELDS if data.get(k) not in (None, "", [])}
    f["source"] = source or ""
    return f

ACTIVE_STATUSES = ("pending_moderation", "approved", "published")
# hh.uz dan olingan, lekin kanalga chiqmaydigan (maoshsiz) vakansiyalar: faqat TG nusxasini topish uchun
REFERENCE_STATUS = "reference"


@dataclass
class Item:
    id: int
    source: str
    source_key: str
    source_url: str
    text: str
    links: list[str]
    fingerprint: str | None
    status: str
    attempts: int
    created_at: float


@dataclass
class VacancyRow:
    id: int
    item_id: int
    data: dict
    html: str
    category: str
    title_norm: str
    company_norm: str
    contact_hashes: list[str]
    status: str
    moderation_msg: str | None
    channel_msg_id: int | None
    group_msg_id: int | None
    attempts: int
    source_url: str | None = None
    item_text: str = ""
    item_source: str = ""
    reason: str | None = None
    created_at: float = 0.0
    submitter_id: int | None = None


class Database:
    def __init__(self, path: str):
        if path != ":memory:":
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self.conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.executescript(SCHEMA)
        for table, col, typ in MIGRATIONS:
            cols = {r["name"] for r in self.conn.execute(f"PRAGMA table_info({table})")}
            if col not in cols:
                self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
        self._backfill_facts()
        self._fix_topic_keys()

    def _fix_topic_keys(self):
        """Eski bazada topik toifa nomi bilan yozilgan bo'lishi mumkin (masalan 'design'), kod esa
        topik kaliti bilan qidiradi ('marketing'). Moslab qo'yamiz, aks holda takroriy topik ochilardi."""
        from app.categories import CATEGORIES, TOPICS
        for key, tid in self.conn.execute("SELECT category, thread_id FROM topics").fetchall():
            if key in TOPICS:
                continue
            target = CATEGORIES.get(key, (None,))[0]
            if target and not self.conn.execute("SELECT 1 FROM topics WHERE category=?", (target,)).fetchone():
                self.conn.execute("UPDATE topics SET category=? WHERE category=?", (target, key))

    def _backfill_facts(self):
        """Hisobotlardan oldin joylangan vakansiyalar: vaqt = oxirgi yangilanish, facts = data'dan."""
        rows = self.conn.execute(
            "SELECT v.id, v.data, v.updated_at, i.source FROM vacancies v JOIN items i ON i.id=v.item_id "
            "WHERE v.status='published' AND (v.published_at IS NULL OR v.facts IS NULL)").fetchall()
        for r in rows:
            data = json.loads(r["data"] or "{}")
            self.conn.execute(
                "UPDATE vacancies SET published_at=COALESCE(published_at, ?), facts=COALESCE(facts, ?) WHERE id=?",
                (r["updated_at"], json.dumps(vacancy_facts(data, r["source"]), ensure_ascii=False), r["id"]))

    def close(self):
        self.conn.close()

    @contextmanager
    def transaction(self):
        """BEGIN IMMEDIATE … COMMIT; xato bo'lsa ROLLBACK. Ichma-ich chaqirilsa tashqisiga qo'shiladi.
        Ichida await bo'lmasin: ulanish bitta, boshqa korutina yozuvi shu tranzaksiyaga tushib qoladi."""
        if self.conn.in_transaction:
            yield
            return
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self.conn.execute("ROLLBACK")
            raise
        self.conn.execute("COMMIT")

    # ---- source_state ----
    def get_last_post_id(self, source: str) -> int | None:
        r = self.conn.execute("SELECT last_post_id FROM source_state WHERE source=?", (source,)).fetchone()
        return r["last_post_id"] if r else None

    def set_last_post_id(self, source: str, last_id: int | None, now: float | None = None):
        if last_id is None:
            return
        self.conn.execute(
            "INSERT INTO source_state(source,last_post_id,updated_at) VALUES(?,?,?) "
            "ON CONFLICT(source) DO UPDATE SET last_post_id=excluded.last_post_id, updated_at=excluded.updated_at",
            (source, last_id, now or time.time()),
        )

    # ---- items ----
    def add_item(self, *, source: str, source_key: str, source_url: str, text: str,
                 links: list[str], fingerprint: str | None, now: float | None = None) -> int | None:
        """Yangi post navbatga. Allaqachon bo'lsa None."""
        now = now or time.time()
        cur = self.conn.execute(
            "INSERT OR IGNORE INTO items(source,source_key,source_url,text,links,fingerprint,status,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,'new',?,?)",
            (source, source_key, source_url, text, json.dumps(links, ensure_ascii=False), fingerprint, now, now),
        )
        return cur.lastrowid if cur.rowcount else None

    def _item(self, r) -> Item:
        return Item(id=r["id"], source=r["source"], source_key=r["source_key"], source_url=r["source_url"],
                    text=r["text"] or "", links=json.loads(r["links"] or "[]"), fingerprint=r["fingerprint"],
                    status=r["status"], attempts=r["attempts"], created_at=r["created_at"])

    def has_item(self, source_key: str) -> bool:
        return self.conn.execute("SELECT 1 FROM items WHERE source_key=?", (source_key,)).fetchone() is not None

    def get_item(self, item_id: int) -> Item | None:
        r = self.conn.execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone()
        return self._item(r) if r else None

    def next_items(self, limit: int = 10, now: float | None = None) -> list[Item]:
        now = now or time.time()
        rows = self.conn.execute(
            "SELECT * FROM items WHERE status='new' AND (next_attempt_at IS NULL OR next_attempt_at<=?) "
            "ORDER BY id LIMIT ?", (now, limit)).fetchall()
        return [self._item(r) for r in rows]

    def set_item_status(self, item_id: int, status: str, reason: str | None = None, now: float | None = None):
        self.conn.execute("UPDATE items SET status=?, reason=?, updated_at=? WHERE id=?",
                          (status, reason, now or time.time(), item_id))

    def schedule_item_retry(self, item_id: int, attempts: int, next_at: float, reason: str, now: float | None = None):
        self.conn.execute("UPDATE items SET attempts=?, next_attempt_at=?, reason=?, updated_at=? WHERE id=?",
                          (attempts, next_at, reason, now or time.time(), item_id))

    def fingerprint_seen(self, fingerprint: str | None, *, since: float, before_id: int) -> bool:
        """Shu iz `since` dan beri oldinroq kelgan postda bormi (muvaffaqiyatsizlar hisobga olinmaydi).
        Bo'sh iz (None/"") hech qachon mos kelmaydi."""
        if not fingerprint:
            return False
        r = self.conn.execute(
            "SELECT 1 FROM items WHERE fingerprint=? AND created_at>=? AND id<? AND status NOT IN ('failed','skipped') LIMIT 1",
            (fingerprint, since, before_id)).fetchone()
        return r is not None

    # ---- vacancies ----
    def add_vacancy(self, *, item_id: int, data: dict, html: str, category: str, title_norm: str,
                    company_norm: str, contact_hashes: list[str], status: str, reason: str | None = None,
                    now: float | None = None) -> int:
        now = now or time.time()
        cur = self.conn.execute(
            "INSERT INTO vacancies(item_id,data,html,category,title_norm,company_norm,contact_hashes,status,reason,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (item_id, json.dumps(data, ensure_ascii=False), html, category, title_norm, company_norm,
             json.dumps(contact_hashes), status, reason, now, now))
        return int(cur.lastrowid or 0)

    def _vac(self, r) -> VacancyRow:
        keys = r.keys()
        return VacancyRow(
            id=r["id"], item_id=r["item_id"], data=json.loads(r["data"] or "{}"), html=r["html"] or "",
            category=r["category"], title_norm=r["title_norm"] or "", company_norm=r["company_norm"] or "",
            contact_hashes=json.loads(r["contact_hashes"] or "[]"), status=r["status"],
            moderation_msg=r["moderation_msg"], channel_msg_id=r["channel_msg_id"], group_msg_id=r["group_msg_id"],
            attempts=r["attempts"],
            source_url=r["source_url"] if "source_url" in keys else None,
            item_text=(r["item_text"] or "") if "item_text" in keys else "",
            item_source=(r["item_source"] or "") if "item_source" in keys else "",
            reason=r["reason"], created_at=r["created_at"] or 0.0,
            submitter_id=r["submitter_id"] if "submitter_id" in keys else None,
        )

    def has_vacancies_for_item(self, item_id: int) -> bool:
        return self.conn.execute("SELECT 1 FROM vacancies WHERE item_id=? LIMIT 1", (item_id,)).fetchone() is not None

    def vacancy_status(self, vac_id: int) -> str | None:
        r = self.conn.execute("SELECT status FROM vacancies WHERE id=?", (vac_id,)).fetchone()
        return r[0] if r else None

    def get_vacancy(self, vac_id: int) -> VacancyRow | None:
        r = self.conn.execute(
            "SELECT v.*, i.source_url AS source_url, i.text AS item_text, i.source AS item_source FROM vacancies v JOIN items i ON i.id=v.item_id WHERE v.id=?",
            (vac_id,)).fetchone()
        return self._vac(r) if r else None

    def active_candidates(self, since: float, statuses: tuple[str, ...] = ACTIVE_STATUSES) -> list[VacancyRow]:
        q = ",".join("?" * len(statuses))
        rows = self.conn.execute(
            f"SELECT v.*, i.source_url AS source_url, i.text AS item_text, i.source AS item_source FROM vacancies v JOIN items i ON i.id=v.item_id "
            f"WHERE v.status IN ({q}) AND v.created_at>=?", (*statuses, since)).fetchall()
        return [self._vac(r) for r in rows]

    # ---- hh.uz ----
    def hh_due_for_check(self, source: str, now: float | None = None, limit: int = 20) -> list[VacancyRow]:
        """Arxivga tushganini tekshirish vaqti kelgan, hali tirik hh vakansiyalari."""
        now = now or time.time()
        rows = self.conn.execute(
            "SELECT v.*, i.source_url AS source_url, i.text AS item_text, i.source AS item_source, i.source_key AS source_key "
            "FROM vacancies v JOIN items i ON i.id=v.item_id "
            "WHERE i.source=? AND v.status IN ('pending_moderation','approved','published') "
            "AND (v.next_check_at IS NULL OR v.next_check_at<=?) ORDER BY v.next_check_at IS NOT NULL, v.next_check_at LIMIT ?",
            (source, now, limit)).fetchall()
        out = []
        for r in rows:
            v = self._vac(r)
            v.data = {**v.data, "_source_key": r["source_key"]}
            out.append(v)
        return out

    def add_hh_match(self, *, tg_item_id: int, hh_item_id: int, tg_source: str, tg_url: str, hh_url: str,
                     first: str, now: float | None = None):
        self.conn.execute(
            "INSERT OR IGNORE INTO hh_matches(tg_item_id,hh_item_id,tg_source,tg_url,hh_url,first,created_at) "
            "VALUES(?,?,?,?,?,?,?)", (tg_item_id, hh_item_id, tg_source, tg_url, hh_url, first, now or time.time()))

    def hh_match_stats(self, since: float) -> list[tuple[str, int]]:
        """TG kanal -> hh.uz bilan mos kelgan postlar soni (ko'pidan kamiga)."""
        return [(r[0], r[1]) for r in self.conn.execute(
            "SELECT tg_source, COUNT(DISTINCT tg_item_id) FROM hh_matches WHERE created_at>=? "
            "GROUP BY tg_source ORDER BY 2 DESC", (since,)).fetchall()]

    def vacancies_due(self, status: str, *, unsent_moderation: bool = False, limit: int = 10,
                      now: float | None = None) -> list[VacancyRow]:
        now = now or time.time()
        extra = " AND v.moderation_msg IS NULL" if unsent_moderation else ""
        rows = self.conn.execute(
            "SELECT v.*, i.source_url AS source_url, i.text AS item_text, i.source AS item_source FROM vacancies v JOIN items i ON i.id=v.item_id "
            f"WHERE v.status=? AND (v.next_attempt_at IS NULL OR v.next_attempt_at<=?){extra} ORDER BY v.id LIMIT ?",
            (status, now, limit)).fetchall()
        return [self._vac(r) for r in rows]

    def moderation_due(self, limit: int = 5, now: float | None = None) -> list[VacancyRow]:
        """Moderatsiya kartochkasi hali hech kimga yuborilmagan, yoki ba'zi moderatorlarga yetmagan
        (moderation_retry_at vaqti kelgan) pending vakansiyalar."""
        now = now or time.time()
        rows = self.conn.execute(
            "SELECT v.*, i.source_url AS source_url, i.text AS item_text, i.source AS item_source FROM vacancies v "
            "JOIN items i ON i.id=v.item_id WHERE v.status='pending_moderation' AND ("
            "(v.moderation_msg IS NULL AND (v.next_attempt_at IS NULL OR v.next_attempt_at<=?)) OR "
            "(v.moderation_msg IS NOT NULL AND v.moderation_retry_at IS NOT NULL AND v.moderation_retry_at<=?)) "
            "ORDER BY v.id LIMIT ?", (now, now, limit)).fetchall()
        return [self._vac(r) for r in rows]

    def update_vacancy(self, vac_id: int, now: float | None = None, **fields):
        if not fields:
            return
        fields["updated_at"] = now or time.time()
        cols = ", ".join(f"{k}=?" for k in fields)
        self.conn.execute(f"UPDATE vacancies SET {cols} WHERE id=?", (*fields.values(), vac_id))

    def set_vacancy_status_if(self, vac_id: int, expected: str, new: str, reason: str | None = None) -> bool:
        """Atomar o'tish (ikki admin bir vaqtda bossa ham bir marta)."""
        cur = self.conn.execute("UPDATE vacancies SET status=?, reason=?, updated_at=? WHERE id=? AND status=?",
                                (new, reason, time.time(), vac_id, expected))
        return cur.rowcount == 1

    # ---- topics ----
    def get_topic(self, category: str) -> int | None:
        r = self.conn.execute("SELECT thread_id FROM topics WHERE category=?", (category,)).fetchone()
        return r["thread_id"] if r else None

    def set_topic(self, category: str, thread_id: int):
        self.conn.execute("INSERT INTO topics(category,thread_id) VALUES(?,?) "
                          "ON CONFLICT(category) DO UPDATE SET thread_id=excluded.thread_id", (category, thread_id))

    def delete_topic(self, category: str):
        self.conn.execute("DELETE FROM topics WHERE category=?", (category,))

    # ---- statistika va tozalash ----
    def stats(self, since: float) -> dict:
        items = dict(self.conn.execute(
            "SELECT status, COUNT(*) FROM items WHERE created_at>=? GROUP BY status", (since,)).fetchall())
        vacs = dict(self.conn.execute(
            "SELECT status, COUNT(*) FROM vacancies WHERE created_at>=? GROUP BY status", (since,)).fetchall())
        hh = dict(self.conn.execute(
            "SELECT v.status, COUNT(*) FROM vacancies v JOIN items i ON i.id=v.item_id "
            "WHERE v.created_at>=? AND i.source='hh.uz' GROUP BY v.status", (since,)).fetchall())
        return {"items": items, "vacancies": vacs, "hh": hh, "hh_matches": self.hh_match_stats(since)}

    # ---- vakansiyani yopish (ish beruvchi so'rovi) ----
    def find_vacancies(self, *, channel_msg_id: int | None = None, group_msg_id: int | None = None,
                       contact_hash: str | None = None, statuses: tuple[str, ...] = ("published",)) -> list[VacancyRow]:
        q = ",".join("?" * len(statuses))
        base = ("SELECT v.*, i.source_url AS source_url, i.text AS item_text, i.source AS item_source "
                f"FROM vacancies v JOIN items i ON i.id=v.item_id WHERE v.status IN ({q}) ")
        if channel_msg_id is not None:
            rows = self.conn.execute(base + "AND v.channel_msg_id=? ORDER BY v.id DESC", (*statuses, channel_msg_id))
        elif group_msg_id is not None:
            rows = self.conn.execute(base + "AND v.group_msg_id=? ORDER BY v.id DESC", (*statuses, group_msg_id))
        elif contact_hash:
            rows = self.conn.execute(base + "AND v.contact_hashes LIKE ? ORDER BY v.id DESC LIMIT 10",
                                     (*statuses, f'%"{contact_hash}"%'))
        else:
            return []
        return [self._vac(r) for r in rows.fetchall()]

    def vacancy_facts_of(self, vac_id: int) -> dict:
        r = self.conn.execute("SELECT facts, data, published_at, closed_at FROM vacancies WHERE id=?", (vac_id,)).fetchone()
        if not r:
            return {}
        f = json.loads(r["facts"] or "{}") or json.loads(r["data"] or "{}")
        f.update(published_at=r["published_at"], closed_at=r["closed_at"])
        return f

    def close_vacancy(self, vac_id: int, by: str, now: float | None = None) -> bool:
        now = now or time.time()
        cur = self.conn.execute("UPDATE vacancies SET status='closed', reason=?, closed_at=?, updated_at=? "
                                "WHERE id=? AND status='published'", (f"yopildi: {by}", now, now, vac_id))
        return cur.rowcount == 1

    def closed_between(self, start: float, end: float) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM vacancies WHERE closed_at>=? AND closed_at<?",
                                 (start, end)).fetchone()[0]

    # ---- foydalanuvchilar va forma ----
    def touch_user(self, user_id: int, first_name: str | None, username: str | None, now: float | None = None) -> bool:
        """True = yangi foydalanuvchi."""
        now = now or time.time()
        cur = self.conn.execute("INSERT OR IGNORE INTO users(user_id,first_name,username,started_at,last_seen) "
                                "VALUES(?,?,?,?,?)", (user_id, first_name, username, now, now))
        if cur.rowcount == 0:
            self.conn.execute("UPDATE users SET first_name=?, username=?, last_seen=? WHERE user_id=?",
                              (first_name, username, now, user_id))
        return cur.rowcount == 1

    def is_banned(self, user_id: int) -> bool:
        r = self.conn.execute("SELECT banned FROM users WHERE user_id=?", (user_id,)).fetchone()
        return bool(r and r[0])

    def set_banned(self, user_id: int, banned: bool = True):
        self.conn.execute("UPDATE users SET banned=? WHERE user_id=?", (1 if banned else 0, user_id))

    def new_users_between(self, start: float, end: float, exclude: tuple[int, ...] = ()) -> int:
        # NOT IN (NULL) hech narsani qaytarmaydi, shuning uchun bo'sh ro'yxatda shart qo'yilmaydi
        where = f" AND user_id NOT IN ({','.join('?' * len(exclude))})" if exclude else ""
        return self.conn.execute("SELECT COUNT(*) FROM users WHERE started_at>=? AND started_at<?" + where,
                                 (start, end, *exclude)).fetchone()[0]

    def count_users(self, exclude: tuple[int, ...] = ()) -> int:
        # NOT IN (NULL) hech narsani qaytarmaydi, shuning uchun bo'sh ro'yxatda shartsiz sanaladi
        where = f" WHERE user_id NOT IN ({','.join('?' * len(exclude))})" if exclude else ""
        return self.conn.execute("SELECT COUNT(*) FROM users" + where, tuple(exclude)).fetchone()[0]

    def get_draft(self, user_id: int) -> dict | None:
        r = self.conn.execute("SELECT * FROM drafts WHERE user_id=?", (user_id,)).fetchone()
        if not r:
            return None
        return {"step": r["step"], "data": json.loads(r["data"]), "editing": bool(r["editing"]),
                "updated_at": r["updated_at"]}

    def save_draft(self, user_id: int, step: str, data: dict, editing: bool = False, now: float | None = None):
        self.conn.execute("INSERT INTO drafts(user_id,step,data,editing,updated_at) VALUES(?,?,?,?,?) "
                          "ON CONFLICT(user_id) DO UPDATE SET step=excluded.step, data=excluded.data, "
                          "editing=excluded.editing, updated_at=excluded.updated_at",
                          (user_id, step, json.dumps(data, ensure_ascii=False), 1 if editing else 0, now or time.time()))

    def delete_draft(self, user_id: int):
        self.conn.execute("DELETE FROM drafts WHERE user_id=?", (user_id,))

    def submissions_since(self, user_id: int, since: float) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM vacancies WHERE submitter_id=? AND created_at>=?",
                                 (user_id, since)).fetchone()[0]

    def user_vacancies(self, user_id: int, limit: int = 10) -> list[VacancyRow]:
        rows = self.conn.execute(
            "SELECT v.*, i.source_url AS source_url, i.text AS item_text, i.source AS item_source "
            "FROM vacancies v JOIN items i ON i.id=v.item_id WHERE v.submitter_id=? ORDER BY v.id DESC LIMIT ?",
            (user_id, limit)).fetchall()
        return [self._vac(r) for r in rows]

    def submitter_of(self, vac_id: int) -> int | None:
        r = self.conn.execute("SELECT submitter_id FROM vacancies WHERE id=?", (vac_id,)).fetchone()
        return r[0] if r else None

    # ---- manba kanallar ----
    def seed_sources(self, names: list[str], now: float | None = None):
        if self.conn.execute("SELECT 1 FROM sources LIMIT 1").fetchone():
            return
        for n in names:
            self.conn.execute("INSERT OR IGNORE INTO sources(username,active,added_by,added_at) VALUES(?,1,'sozlama',?)",
                              (n, now or time.time()))

    def list_sources(self) -> list[dict]:
        return [dict(r) for r in self.conn.execute("SELECT * FROM sources ORDER BY added_at, username")]

    def active_sources(self) -> list[str]:
        return [r[0] for r in self.conn.execute("SELECT username FROM sources WHERE active=1 ORDER BY added_at, username")]

    def find_source(self, name: str) -> dict | None:
        r = self.conn.execute("SELECT * FROM sources WHERE lower(username)=lower(?)", (name,)).fetchone()
        return dict(r) if r else None

    def add_source(self, name: str, by: str, now: float | None = None) -> bool:
        cur = self.conn.execute("INSERT OR IGNORE INTO sources(username,active,added_by,added_at) VALUES(?,1,?,?)",
                                (name, by, now or time.time()))
        return cur.rowcount == 1

    def set_source_active(self, name: str, active: bool) -> bool:
        return self.conn.execute("UPDATE sources SET active=? WHERE lower(username)=lower(?)",
                                 (1 if active else 0, name)).rowcount == 1

    def remove_source(self, name: str) -> bool:
        n = self.conn.execute("DELETE FROM sources WHERE lower(username)=lower(?)", (name,)).rowcount
        # qayta qo'shilsa eski joydan emas, o'sha paytdan boshlab o'qilsin
        self.conn.execute("DELETE FROM source_state WHERE lower(source)=lower(?)", (name,))
        return n == 1

    def source_stats(self, since: float) -> dict[str, dict]:
        out: dict[str, dict] = {}
        for src, n in self.conn.execute("SELECT source, COUNT(*) FROM items WHERE created_at>=? GROUP BY source", (since,)):
            out.setdefault(src, {})["posts"] = n
        for src, n in self.conn.execute(
                "SELECT i.source, COUNT(*) FROM vacancies v JOIN items i ON i.id=v.item_id "
                "WHERE v.published_at>=? GROUP BY i.source", (since,)):
            out.setdefault(src, {})["published"] = n
        return out

    # ---- ish qidiruvchi obunasi ----
    def get_seeker_draft(self, user_id: int) -> dict | None:
        r = self.conn.execute("SELECT * FROM seeker_drafts WHERE user_id=?", (user_id,)).fetchone()
        if not r:
            return None
        return {"step": r["step"], "data": json.loads(r["data"]), "editing": bool(r["editing"]),
                "updated_at": r["updated_at"]}

    def save_seeker_draft(self, user_id: int, step: str, data: dict, editing: bool = False, now: float | None = None):
        self.conn.execute("INSERT INTO seeker_drafts(user_id,step,data,editing,updated_at) VALUES(?,?,?,?,?) "
                          "ON CONFLICT(user_id) DO UPDATE SET step=excluded.step, data=excluded.data, "
                          "editing=excluded.editing, updated_at=excluded.updated_at",
                          (user_id, step, json.dumps(data, ensure_ascii=False), 1 if editing else 0, now or time.time()))

    def delete_seeker_draft(self, user_id: int):
        self.conn.execute("DELETE FROM seeker_drafts WHERE user_id=?", (user_id,))

    def save_subscription(self, user_id: int, profile: dict, now: float | None = None):
        now = now or time.time()
        self.conn.execute("INSERT INTO subscriptions(user_id,profile,active,created_at,updated_at) VALUES(?,?,1,?,?) "
                          "ON CONFLICT(user_id) DO UPDATE SET profile=excluded.profile, active=1, updated_at=excluded.updated_at",
                          (user_id, json.dumps(profile, ensure_ascii=False), now, now))

    def get_subscription(self, user_id: int) -> dict | None:
        r = self.conn.execute("SELECT * FROM subscriptions WHERE user_id=?", (user_id,)).fetchone()
        if not r:
            return None
        return {"profile": json.loads(r["profile"]), "active": bool(r["active"]), "created_at": r["created_at"]}

    def set_subscription_active(self, user_id: int, active: bool):
        self.conn.execute("UPDATE subscriptions SET active=?, updated_at=? WHERE user_id=?",
                          (1 if active else 0, time.time(), user_id))

    def delete_subscription(self, user_id: int):
        self.conn.execute("DELETE FROM subscriptions WHERE user_id=?", (user_id,))

    def active_subscriptions(self) -> list[tuple[int, dict]]:
        return [(r[0], json.loads(r[1])) for r in self.conn.execute(
            "SELECT s.user_id, s.profile FROM subscriptions s LEFT JOIN users u ON u.user_id=s.user_id "
            "WHERE s.active=1 AND COALESCE(u.banned,0)=0")]

    def published_after(self, ts: float, limit: int = 50) -> list[dict]:
        """ts dan keyin joylanganlar, joylangan vaqt tartibida (moderatsiya sabab ID tartibi boshqacha bo'ladi)."""
        rows = self.conn.execute(
            "SELECT id, facts, channel_msg_id, group_msg_id, published_at, html FROM vacancies "
            "WHERE published_at>? AND status='published' AND channel_msg_id IS NOT NULL ORDER BY published_at LIMIT ?",
            (ts, limit)).fetchall()
        return [dict(json.loads(r["facts"] or "{}"), id=r["id"], channel_msg_id=r["channel_msg_id"],
                     published_at=r["published_at"], html=r["html"]) for r in rows]

    def recent_published(self, since: float) -> list[dict]:
        rows = self.conn.execute(
            "SELECT id, facts, channel_msg_id, published_at FROM vacancies WHERE status='published' "
            "AND channel_msg_id IS NOT NULL AND published_at>=? ORDER BY published_at DESC", (since,)).fetchall()
        return [dict(json.loads(r["facts"] or "{}"), id=r["id"], channel_msg_id=r["channel_msg_id"],
                     published_at=r["published_at"]) for r in rows]

    def max_vacancy_id(self) -> int:
        return self.conn.execute("SELECT COALESCE(MAX(id),0) FROM vacancies").fetchone()[0]

    def log_alert(self, user_id: int, vac_id: int, now: float | None = None) -> bool:
        cur = self.conn.execute("INSERT OR IGNORE INTO alert_log(user_id,vac_id,sent_at) VALUES(?,?,?)",
                                (user_id, vac_id, now or time.time()))
        return cur.rowcount == 1

    def alerts_sent_since(self, user_id: int, since: float) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM alert_log WHERE user_id=? AND sent_at>=?",
                                 (user_id, since)).fetchone()[0]

    def alert_stats(self, start: float, end: float) -> dict:
        sent = self.conn.execute("SELECT COUNT(*), COUNT(DISTINCT user_id) FROM alert_log WHERE sent_at>=? AND sent_at<?",
                                 (start, end)).fetchone()
        active = self.conn.execute("SELECT COUNT(*) FROM subscriptions WHERE active=1").fetchone()[0]
        new = self.conn.execute("SELECT COUNT(*) FROM subscriptions WHERE created_at>=? AND created_at<?",
                                (start, end)).fetchone()[0]
        return {"active": active, "new": new, "sent": sent[0], "users": sent[1]}

    def prune_alert_log(self, older_than: float) -> int:
        return self.conn.execute("DELETE FROM alert_log WHERE sent_at<?", (older_than,)).rowcount

    # ---- hisobotlar ----
    def mark_published(self, vac_id: int, data: dict, source: str | None, now: float | None = None,
                       reason: str | None = None) -> bool:
        """approved -> published. Holat shu orada o'zgargan bo'lsa (egasi bekor qildi, hh arxivga tushdi)
        hech narsa yozilmaydi va False qaytadi."""
        now = now or time.time()
        cur = self.conn.execute(
            "UPDATE vacancies SET status='published', reason=?, published_at=?, facts=?, updated_at=? "
            "WHERE id=? AND status='approved'",
            (reason, now, json.dumps(vacancy_facts(data, source), ensure_ascii=False), now, vac_id))
        return cur.rowcount == 1

    def published_between(self, start: float, end: float) -> list[dict]:
        """Shu oraliqda kanalga joylanganlar: facts + vaqt + xabar ID'lari."""
        rows = self.conn.execute(
            "SELECT id, facts, published_at, channel_msg_id, group_msg_id FROM vacancies "
            "WHERE published_at>=? AND published_at<? AND channel_msg_id IS NOT NULL ORDER BY published_at",
            (start, end)).fetchall()
        out = []
        for r in rows:
            f = json.loads(r["facts"] or "{}")
            f.update(id=r["id"], published_at=r["published_at"], channel_msg_id=r["channel_msg_id"],
                     group_msg_id=r["group_msg_id"])
            out.append(f)
        return out

    def moderation_between(self, start: float, end: float) -> dict:
        rows = self.conn.execute(
            "SELECT status, created_at, moderated_at FROM vacancies WHERE moderated_at>=? AND moderated_at<?",
            (start, end)).fetchall()
        rejected = sum(1 for r in rows if r["status"] == "rejected")
        waits = sorted(w for w in (r["moderated_at"] - r["created_at"] for r in rows if r["created_at"]) if w >= 0)
        return {"approved": len(rows) - rejected, "rejected": rejected,
                "median_wait": waits[len(waits) // 2] if waits else None}

    def pending_moderation_count(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM vacancies WHERE status='pending_moderation'").fetchone()[0]

    def item_counts_between(self, start: float, end: float) -> dict:
        return dict(self.conn.execute(
            "SELECT status, COUNT(*) FROM items WHERE created_at>=? AND created_at<? AND source!='hh.uz' "
            "GROUP BY status", (start, end)).fetchall())

    def vacancy_counts_between(self, start: float, end: float) -> dict:
        return dict(self.conn.execute(
            "SELECT status, COUNT(*) FROM vacancies WHERE created_at>=? AND created_at<? GROUP BY status",
            (start, end)).fetchall())

    def source_read_times(self) -> dict[str, float]:
        return {r["source"]: r["updated_at"] or 0 for r in self.conn.execute("SELECT source, updated_at FROM source_state")}

    def add_member_snapshot(self, kind: str, channel_members: int | None, group_members: int | None,
                            now: float | None = None):
        self.conn.execute("INSERT INTO member_snapshots(taken_at,kind,channel_members,group_members) VALUES(?,?,?,?)",
                          (now or time.time(), kind, channel_members, group_members))

    def has_member_snapshot(self) -> bool:
        return self.conn.execute("SELECT 1 FROM member_snapshots LIMIT 1").fetchone() is not None

    def member_snapshot_for(self, t: float, tolerance: float = 900) -> dict | None:
        """Davr boshidagi a'zolar soni: t (+ozgina vaqt) gacha olingan oxirgi snapshot;
        bunday bo'lmasa t dan keyingi birinchisi (hisob shu paytdan boshlangan)."""
        r = self.conn.execute("SELECT * FROM member_snapshots WHERE taken_at<=? ORDER BY taken_at DESC LIMIT 1",
                              (t + tolerance,)).fetchone()
        if r is None:
            r = self.conn.execute("SELECT * FROM member_snapshots WHERE taken_at>? ORDER BY taken_at LIMIT 1",
                                  (t,)).fetchone()
        return dict(r) if r else None

    def add_member_event(self, chat: str, kind: str, now: float | None = None):
        self.conn.execute("INSERT INTO member_events(chat,kind,at) VALUES(?,?,?)", (chat, kind, now or time.time()))

    def member_events_between(self, start: float, end: float) -> dict:
        """{(chat, kind): n}"""
        return {(r[0], r[1]): r[2] for r in self.conn.execute(
            "SELECT chat, kind, COUNT(*) FROM member_events WHERE at>=? AND at<? GROUP BY chat, kind", (start, end))}

    def get_meta(self, key: str) -> str | None:
        r = self.conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return r[0] if r else None

    def set_meta(self, key: str, value: str):
        self.conn.execute("INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                          (key, value))

    def set_meta_once(self, key: str, value: str):
        self.conn.execute("INSERT OR IGNORE INTO meta(key,value) VALUES(?,?)", (key, value))

    def report_sent(self, kind: str, key: str) -> bool:
        return self.conn.execute("SELECT 1 FROM reports WHERE kind=? AND period_key=?", (kind, key)).fetchone() is not None

    def claim_report(self, kind: str, key: str, start: float, end: float, now: float | None = None) -> bool:
        """Hisobotni yuborishdan OLDIN band qiladi: qayta ishga tushganda ikki marta ketmaydi."""
        cur = self.conn.execute("INSERT OR IGNORE INTO reports(kind,period_key,period_start,period_end,sent_at) "
                                "VALUES(?,?,?,?,?)", (kind, key, start, end, now or time.time()))
        return cur.rowcount == 1

    def release_report_claim(self, kind: str, key: str) -> bool:
        """Hisobot tayyorlanmay qolgan bo'lsa (data hali yozilmagan) bandni bo'shatadi: keyingi sikl qayta urinadi."""
        return self.conn.execute("DELETE FROM reports WHERE kind=? AND period_key=? AND data IS NULL",
                                 (kind, key)).rowcount == 1

    def save_report_data(self, kind: str, key: str, data: dict):
        self.conn.execute("UPDATE reports SET data=? WHERE kind=? AND period_key=?",
                          (json.dumps(data, ensure_ascii=False, default=str), kind, key))

    def prune_after_monthly(self, month_end: float, keep_from: float) -> dict:
        """Oylik hisobot yuborilgandan keyin: shu oyning kunlik/haftalik hisobot yozuvlari o'chadi.
        Obunachi snapshotlari va qo'shilish hodisalari keep_from dan eskilari o'chadi (oxirgi 7 kun
        joriy haftalik va ertangi kunlik hisob uchun kerak). Oylik snapshotlar va oylik yozuv qoladi."""
        r = self.conn.execute("DELETE FROM reports WHERE kind IN ('daily','weekly','promo') AND period_end<=?",
                              (month_end + 60,)).rowcount
        sn = self.conn.execute("DELETE FROM member_snapshots WHERE kind!='monthly' AND taken_at<?",
                               (keep_from,)).rowcount
        ev = self.conn.execute("DELETE FROM member_events WHERE at<?", (keep_from,)).rowcount
        return {"reports": r, "snapshots": sn, "events": ev}

    def cleanup(self, retention_days: int, now: float | None = None) -> int:
        """Eski matnlarni o'chiradi (moderatsiyadagilar va ularning postlari bundan mustasno).
        DRAFT_TTL_DAYS dan eski tugallanmagan formalar ham o'chadi (ularda xom telefon/email bor)."""
        now = now or time.time()
        cutoff = now - retention_days * 86400
        draft_cutoff = now - DRAFT_TTL_DAYS * 86400
        drafts = self.conn.execute("DELETE FROM drafts WHERE updated_at<?", (draft_cutoff,)).rowcount
        drafts += self.conn.execute("DELETE FROM seeker_drafts WHERE updated_at<?", (draft_cutoff,)).rowcount
        n = self.conn.execute(
            "UPDATE items SET text='', links='[]' WHERE created_at<? AND text!='' AND id NOT IN "
            "(SELECT item_id FROM vacancies WHERE status IN ('pending_moderation','approved'))", (cutoff,)).rowcount
        n += self.conn.execute(
            "UPDATE vacancies SET data='{}', html='' WHERE created_at<? AND html!='' "
            "AND status NOT IN ('pending_moderation','approved')", (cutoff,)).rowcount
        return n + drafts

    # ---- moderatsiya navbati (UI uchun: /navbat, qayta yuborish, bloklash) ----
    def pending_moderation_rows(self, limit: int = 20) -> list[VacancyRow]:
        """Moderatsiyada kutayotganlar, eng eskisi birinchi."""
        rows = self.conn.execute(
            "SELECT v.*, i.source_url AS source_url, i.text AS item_text, i.source AS item_source "
            "FROM vacancies v JOIN items i ON i.id=v.item_id WHERE v.status='pending_moderation' "
            "ORDER BY v.created_at, v.id LIMIT ?", (limit,)).fetchall()
        return [self._vac(r) for r in rows]

    def channel_msg_taken(self, mid: int, exclude_id: int | None = None) -> bool:
        """Shu kanal message_id boshqa vakansiyaga yozilganmi (javobi yo'qolgan postni qabul qilishdan oldin)."""
        return self.conn.execute("SELECT 1 FROM vacancies WHERE channel_msg_id=? AND id!=? LIMIT 1",
                                 (mid, exclude_id if exclude_id is not None else -1)).fetchone() is not None

    def reset_moderation_msg(self, vid: int) -> bool:
        """Kartochkani qayta yuborish uchun: moderation_msg=NULL (va kutish vaqtlari), shunda
        send_moderation_due uni hamma moderatorga yangidan yuboradi. Faqat pending bo'lsa; True = o'zgardi."""
        return self.conn.execute(
            "UPDATE vacancies SET moderation_msg=NULL, moderation_retry_at=NULL, next_attempt_at=NULL, updated_at=? "
            "WHERE id=? AND status='pending_moderation'", (time.time(), vid)).rowcount == 1

    def reject_pending_by_submitter(self, user_id: int, reason: str, now: float | None = None) -> list[VacancyRow]:
        """Bloklangan foydalanuvchining hali kanalga chiqmagan e'lonlari (pending_moderation, yoki approved va
        kanalga yuborilmagan) -> rejected. O'zgargan qatorlar (yangi holat bilan) qaytadi: kartochkalardagi
        tugmalarni olib tashlash uchun moderation_msg kerak."""
        now = now or time.time()
        rows = self.conn.execute(
            "SELECT v.*, i.source_url AS source_url, i.text AS item_text, i.source AS item_source "
            "FROM vacancies v JOIN items i ON i.id=v.item_id WHERE v.submitter_id=? AND "
            "(v.status='pending_moderation' OR (v.status='approved' AND v.channel_msg_id IS NULL)) ORDER BY v.id",
            (user_id,)).fetchall()
        out = []
        with self.transaction():
            for r in rows:
                cur = self.conn.execute(
                    "UPDATE vacancies SET status='rejected', reason=?, moderated_at=COALESCE(moderated_at, ?), "
                    "updated_at=? WHERE id=? AND status=? AND channel_msg_id IS NULL",
                    (reason, now, now, r["id"], r["status"]))
                if cur.rowcount == 1:
                    v = self._vac(r)
                    v.status, v.reason = "rejected", reason
                    out.append(v)
        return out
