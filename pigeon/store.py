"""SQLite store. One file on the Sprite's disk, which survives sleep."""
import json
import sqlite3
import time

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS chats (
  source TEXT NOT NULL, chat_id TEXT NOT NULL,
  title TEXT, kind TEXT,                -- dm | group | channel | announcement
  unread INTEGER DEFAULT 0, muted INTEGER DEFAULT 0, archived INTEGER DEFAULT 0,
  folder TEXT DEFAULT '', members INTEGER DEFAULT 0,
  last_ts REAL DEFAULT 0, last_out_ts REAL DEFAULT 0,
  summary TEXT DEFAULT '', summary_ts REAL DEFAULT 0,
  PRIMARY KEY (source, chat_id)
);
CREATE TABLE IF NOT EXISTS messages (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source TEXT NOT NULL, chat_id TEXT NOT NULL, msg_id TEXT NOT NULL,
  sender TEXT, sender_id TEXT, text TEXT, ts REAL,
  is_out INTEGER DEFAULT 0, mentions_me INTEGER DEFAULT 0, reply_to_me INTEGER DEFAULT 0,
  triaged INTEGER DEFAULT 0,
  UNIQUE (source, chat_id, msg_id)
);
CREATE INDEX IF NOT EXISTS messages_chat ON messages (source, chat_id, ts);
CREATE TABLE IF NOT EXISTS items (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source TEXT, chat_id TEXT, msg_id TEXT,
  kind TEXT,                            -- reply | mention | deadline | result | money
  title TEXT, why TEXT, quote TEXT, sender TEXT,
  due_ts REAL, urgency INTEGER DEFAULT 2,
  judged_by TEXT DEFAULT 'rules',       -- rules | model
  draft TEXT DEFAULT '', status TEXT DEFAULT 'open',   -- open | done | snoozed | sent
  snooze_until REAL DEFAULT 0, created_ts REAL, notified INTEGER DEFAULT 0,
  UNIQUE (source, chat_id, msg_id)
);
CREATE TABLE IF NOT EXISTS proposals (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source TEXT, chat_id TEXT, action TEXT, -- mute | archive | folder
  value TEXT DEFAULT '', reason TEXT, before TEXT DEFAULT '',
  status TEXT DEFAULT 'proposed',       -- proposed | applied | rejected | undone
  created_ts REAL,
  UNIQUE (source, chat_id, action)
);
CREATE TABLE IF NOT EXISTS log (ts REAL, kind TEXT, text TEXT);
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT);
"""


def connect(path=None) -> sqlite3.Connection:
    db = sqlite3.connect(path or config.DB, timeout=30)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript(SCHEMA)
    if "attach" not in [column[1] for column in db.execute("PRAGMA table_info(items)")]:
        try:   # added later: the Box file you chose to send with a reply, as JSON
            db.execute("ALTER TABLE items ADD COLUMN attach TEXT DEFAULT ''")
            db.commit()
        except sqlite3.OperationalError:
            pass
    return db


def get(db, key, default=None):
    row = db.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
    return json.loads(row["value"]) if row else default


def put(db, key, value):
    db.execute("INSERT INTO kv (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
               (key, json.dumps(value)))
    db.commit()


def bump(db, key, by=1):
    value = (get(db, key, 0) or 0) + by
    put(db, key, value)
    return value


def note(db, kind, text):
    db.execute("INSERT INTO log (ts, kind, text) VALUES (?, ?, ?)", (time.time(), kind, text))
    db.execute("DELETE FROM log WHERE ts < ?", (time.time() - 14 * 86400,))
    db.commit()


def upsert_chat(db, source, chat_id, **fields):
    chat_id = str(chat_id)
    db.execute("INSERT OR IGNORE INTO chats (source, chat_id) VALUES (?, ?)", (source, chat_id))
    if fields:
        sets = ", ".join(f"{name}=?" for name in fields)
        db.execute(f"UPDATE chats SET {sets} WHERE source=? AND chat_id=?", (*fields.values(), source, chat_id))


def add_message(db, source, chat_id, msg_id, sender, sender_id, text, ts,
                is_out=False, mentions_me=False, reply_to_me=False) -> bool:
    """Returns True when the message is new."""
    cur = db.execute(
        "INSERT OR IGNORE INTO messages (source, chat_id, msg_id, sender, sender_id, text, ts, is_out, mentions_me, reply_to_me)"
        " VALUES (?,?,?,?,?,?,?,?,?,?)",
        (source, str(chat_id), str(msg_id), sender, str(sender_id or ""), text or "", ts,
         int(is_out), int(mentions_me), int(reply_to_me)))
    if cur.rowcount:
        column = "last_out_ts" if is_out else "last_ts"
        db.execute(f"UPDATE chats SET {column}=MAX({column}, ?) WHERE source=? AND chat_id=?", (ts, source, str(chat_id)))
        if is_out:
            db.execute("UPDATE chats SET last_ts=MAX(last_ts, ?) WHERE source=? AND chat_id=?", (ts, source, str(chat_id)))
    return bool(cur.rowcount)


def rows(db, sql, *args):
    return [dict(row) for row in db.execute(sql, args).fetchall()]


def reset(db):
    for table in ("chats", "messages", "items", "proposals", "log", "kv"):
        db.execute(f"DELETE FROM {table}")
    db.commit()
