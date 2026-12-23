"""SQLite store: documents, lines, review items, promo rows, usage and runs."""
import json
import sqlite3
import threading
from datetime import datetime

from .config import DATA

DB_FILE = DATA / "pearly.db"
_lock = threading.Lock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  original_name TEXT, store_folder TEXT, current_path TEXT, backup_path TEXT,
  site TEXT, company TEXT, state TEXT, supplier TEXT, doc_type TEXT,
  doc_no TEXT, doc_date TEXT, check_date_value TEXT, amount REAL,
  status TEXT, reason TEXT, ocr_engine TEXT, processed_at TEXT
);
CREATE TABLE IF NOT EXISTS lines (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  doc_id INTEGER, idx INTEGER, code TEXT, description TEXT, qty REAL,
  invoice_value REAL, promo_value REAL, diff REAL, result TEXT, note TEXT,
  promo_desc TEXT, promo_type TEXT, repaired TEXT, basis TEXT
);
CREATE TABLE IF NOT EXISTS review (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  doc_id INTEGER, line_idx INTEGER, kind TEXT, message TEXT,
  data TEXT, status TEXT DEFAULT 'open', created_at TEXT
);
CREATE TABLE IF NOT EXISTS promo_rows (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  period TEXT, source_file TEXT, block_title TEXT, supplier TEXT,
  buy_start TEXT, buy_end TEXT, is_combo INTEGER, apn TEXT, code TEXT,
  description TEXT, size TEXT, qty REAL, levy REAL, cost_per_outer REAL,
  state_tag TEXT, via TEXT
);
CREATE TABLE IF NOT EXISTS usage (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT, service TEXT, purpose TEXT, pages INTEGER, tokens_in INTEGER,
  tokens_out INTEGER, cost_usd REAL
);
CREATE TABLE IF NOT EXISTS approvals (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  kind TEXT, title TEXT, data TEXT, status TEXT DEFAULT 'open', created_at TEXT,
  decided_by TEXT, decided_at TEXT, doc_id INTEGER
);
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT UNIQUE, pin_hash TEXT, role TEXT DEFAULT 'staff', active INTEGER DEFAULT 1, created_at TEXT
);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT, user TEXT, action TEXT, detail TEXT
);
CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  started TEXT, finished TEXT, found INTEGER, ok INTEGER, errors INTEGER,
  no_pc INTEGER, pending INTEGER, failed INTEGER, log TEXT
);
"""


def connect():
    DATA.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_FILE, check_same_thread=False)
    con.row_factory = sqlite3.Row
    return con


NEW_COLUMNS = {   # added in v0.2
    "documents": ["store_dir TEXT", "docket_no TEXT", "docket_date TEXT", "docket_doc_id INTEGER",
                  "error_unit TEXT", "ai_used INTEGER DEFAULT 0", "source_file TEXT", "pages TEXT",
                  "checked_by TEXT", "attempted_at TEXT", "seconds REAL"],
    "lines": ["ai_read INTEGER DEFAULT 0"],
}


def init():
    with _lock, connect() as con:
        con.executescript(SCHEMA)
        for table, cols in NEW_COLUMNS.items():
            have = {r[1] for r in con.execute(f"PRAGMA table_info({table})")}
            for c in cols:
                if c.split()[0] not in have:
                    con.execute(f"ALTER TABLE {table} ADD COLUMN {c}")


def query(sql, args=()):
    with _lock, connect() as con:
        return [dict(r) for r in con.execute(sql, args).fetchall()]


def execute(sql, args=()):
    with _lock, connect() as con:
        cur = con.execute(sql, args)
        con.commit()
        return cur.lastrowid


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def add_review(doc_id, line_idx, kind, message, data=None):
    return execute(
        "INSERT INTO review(doc_id,line_idx,kind,message,data,status,created_at) VALUES (?,?,?,?,?,'open',?)",
        (doc_id, line_idx, kind, message, json.dumps(data or {}), now()))


def log_event(user, action, detail=""):
    execute("INSERT INTO events(ts,user,action,detail) VALUES (?,?,?,?)", (now(), user or "", action, detail))


def add_approval(kind, title, data, doc_id=None):
    """Avoid duplicates: the same open item (kind + title) is only listed once."""
    if query("SELECT 1 FROM approvals WHERE kind=? AND title=? AND status='open'", (kind, title)):
        return None
    return execute("INSERT INTO approvals(kind,title,data,status,created_at,doc_id) VALUES (?,?,?,'open',?,?)",
                   (kind, title, json.dumps(data or {}), now(), doc_id))
