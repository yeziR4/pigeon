"""The web screen and its API. Standard library only, so it starts fast after a cold wake."""
import hashlib
import hmac
import json
import secrets
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import config, gateway, memory, model, sample, store

STATIC = config.ROOT / "static"
HEARTBEAT = config.DATA / "heartbeat"
TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css", ".js": "text/javascript", ".svg": "image/svg+xml"}
_sync = {"proc": None}
_demo = {"touched": 0.0, "asks": [], "lock": threading.Lock()}
DEMO_IDLE = 15 * 60       # the sample is put back this long after the last visitor touched it
DEMO_ASKS_PER_HOUR = 40   # the sample's Ask box spends the owner's model credit, so it is capped


# ---- sleep tracking: a suspended process stops ticking, so a jump in the wall clock is a nap ----

def record_nap(start, end, how):
    db = store.connect()
    naps = store.get(db, "naps", [])
    naps.append([start, end, how])
    store.put(db, "naps", naps[-400:])
    store.put(db, "last_wake", end)
    minutes = (end - start) / 60
    length = f"{minutes / 60:.1f} h" if minutes >= 90 else f"{minutes:.0f} min"
    store.note(db, "wake", f"Woke after {length} asleep" + (" (cold start)" if how == "cold" else ""))
    db.close()


def watch_clock():
    try:
        last = float(HEARTBEAT.read_text())
        if time.time() - last > 20:
            record_nap(last, time.time(), "cold")
    except (OSError, ValueError):
        pass
    beat = 0
    while True:
        before = time.time()
        time.sleep(1)
        now = time.time()
        if now - before > 8:
            record_nap(before, now, "warm")
        beat += 1
        if beat % 5 == 0:
            try:
                HEARTBEAT.write_text(str(now))
            except OSError:
                pass


def awake_stats(db):
    now = time.time()
    since = max(now - 86400, store.get(db, "born", now))
    asleep = 0.0
    count = 0
    for start, end, _how in store.get(db, "naps", []):
        overlap = min(end, now) - max(start, since)
        if overlap > 0:
            asleep += overlap
            count += 1
    window = max(now - since, 1)
    awake = max(window - asleep, 0)
    s = config.settings()
    rate = s["cpus"] * config.CPU_HOUR + s["ram_gb"] * config.GB_HOUR
    return {"window_s": window, "awake_s": awake, "naps": count, "last_wake": store.get(db, "last_wake", store.get(db, "born", now)),
            "cost": awake / 3600 * rate, "rate": rate}


# ---- the public sample: one inbox shared by every visitor ----

def demo_file():
    """Put the sample inbox into Pinecone (its own `demo-` shelves) when this Sprite has the connector."""
    try:
        if memory.available():
            db = store.connect()
            try:
                memory.remember(db)
            finally:
                db.close()
    except Exception as error:
        print(f"demo memory: {type(error).__name__}: {error}", flush=True)


def demo_load(db):
    now = time.time()
    sample.load(db)
    # The wake history is simulated too: a wake every ten minutes for a day.
    store.put(db, "born", now - 86400)
    store.put(db, "naps", [[now - 86400 + 600 * n + 45, now - 86400 + 600 * (n + 1), "warm"] for n in range(143)])
    _demo["touched"] = 0.0
    threading.Thread(target=demo_file, daemon=True).start()


def demo_fresh(db):
    """Put the sample back once the last visitor has gone, and reload it hourly so its deadlines stay ahead of the clock."""
    now = time.time()
    with _demo["lock"]:
        loaded = store.get(db, "demo_loaded", 0)
        idle = now - _demo["touched"] > DEMO_IDLE
        if not loaded or (idle and (_demo["touched"] or now - loaded > 3600)):
            demo_load(db)


def demo_may_ask() -> bool:
    now = time.time()
    with _demo["lock"]:
        _demo["asks"] = [t for t in _demo["asks"] if now - t < 3600]
        if len(_demo["asks"]) >= DEMO_ASKS_PER_HOUR:
            return False
        _demo["asks"].append(now)
        return True


# ---- state ----

def state(db):
    now = time.time()
    items = store.rows(db, """SELECT i.*, c.title AS chat_title, c.kind AS chat_kind FROM items i
        LEFT JOIN chats c ON c.source=i.source AND c.chat_id=i.chat_id
        WHERE i.status IN ('open','snoozed') ORDER BY (i.status='snoozed'), i.urgency DESC, COALESCE(i.due_ts, 9e18), i.created_ts DESC""")
    handled = db.execute("SELECT COUNT(*) FROM items WHERE status IN ('done','sent')").fetchone()[0]
    chats = store.rows(db, """SELECT c.*,
        (SELECT COUNT(*) FROM messages m WHERE m.source=c.source AND m.chat_id=c.chat_id AND m.ts>? AND m.is_out=0) AS new_24h,
        (SELECT COUNT(*) FROM items i WHERE i.source=c.source AND i.chat_id=c.chat_id AND i.status='open') AS needs,
        (SELECT text FROM messages m WHERE m.source=c.source AND m.chat_id=c.chat_id ORDER BY ts DESC LIMIT 1) AS last_text
        FROM chats c ORDER BY needs DESC, c.last_ts DESC LIMIT 300""", now - 86400)
    proposals = store.rows(db, """SELECT p.*, c.title AS chat_title, c.members FROM proposals p
        LEFT JOIN chats c ON c.source=p.source AND c.chat_id=p.chat_id WHERE p.status IN ('proposed','applied') ORDER BY p.action, p.id""")
    listing = {"connections": []} if config.DEMO else gateway.listing()
    s = config.settings()
    telegram_ready = bool(store.get(db, "tg_ready"))
    sources = {
        "telegram": {"on": config.DEMO or telegram_ready, "detail": "your account, read on this Sprite" if (config.DEMO or telegram_ready) else "not logged in yet"},
        "discord": {"on": config.DEMO or bool(gateway.find("discord", s["discord_connection"])), "detail": "bot, through the Discord connector"},
        "model": {"on": config.DEMO or model.available(), "detail": "sample verdicts" if config.DEMO else model.describe()},
        "bot": {"on": config.DEMO or bool(s["bot_chat_id"]), "detail": "Telegram bot, through a connector"},
        "memory": {"on": memory.available(), "detail": "Pinecone, through a connector: search and your past calls"},
    }
    return {
        "mode": "demo" if config.DEMO else "live", "now": now,
        "me": store.get(db, "me", {}),
        "sources": sources, "connectors": [{"provider": c.get("provider"), "name": c.get("display_name")} for c in listing["connections"]],
        "memory": memory.stats(db),
        "items": items, "handled": handled, "chats": chats, "proposals": proposals,
        "log": store.rows(db, "SELECT * FROM log ORDER BY ts DESC, rowid DESC LIMIT 14"),
        "stats": {"read_total": store.get(db, "read_total", 0), "sent_to_model": store.get(db, "sent_to_model", 0),
                  "chats": len(chats), "syncing": syncing(), **awake_stats(db)},
    }


def syncing():
    proc = _sync["proc"]
    return bool(proc and proc.poll() is None)


def start_sync(reason="button"):
    if syncing():
        return False
    _sync["proc"] = subprocess.Popen([sys.executable, "-m", "pigeon.sync", "--reason", reason], cwd=str(config.ROOT.parent))
    return True


# ---- actions ----

def act(db, parts, body):
    """POST /api/...  Returns a JSON-able dict."""
    demo = config.DEMO
    if parts == ["sync"]:
        if demo:
            new = sample.tick(db)
            threading.Thread(target=demo_file, daemon=True).start()
            return {"ok": True, "new": new}
        return {"ok": start_sync("you pressed the button")}
    if parts == ["demo", "reset"] and demo:
        demo_load(db)
        return {"ok": True}
    if parts == ["ask"]:
        question = str(body.get("q") or "")
        if demo:
            if not demo_may_ask():
                return {"ok": False, "note": "The sample has answered a lot of questions this hour. Try again a little later."}
            question = question[:200]
        return memory.answer(db, question)
    if len(parts) == 3 and parts[0] == "items":
        item = store.rows(db, "SELECT i.*, c.title AS chat_title FROM items i LEFT JOIN chats c ON c.source=i.source AND c.chat_id=i.chat_id WHERE i.id=?", int(parts[1]))
        if not item:
            return {"ok": False, "note": "No such item."}
        item, verb = item[0], parts[2]
        if verb == "done":
            db.execute("UPDATE items SET status='done' WHERE id=?", (item["id"],))
            memory.learn(db, item, "done")
        elif verb == "dismiss":
            db.execute("UPDATE items SET status='dismissed' WHERE id=?", (item["id"],))
            memory.learn(db, item, "dismiss")
        elif verb == "reopen":
            db.execute("UPDATE items SET status='open', snooze_until=0 WHERE id=?", (item["id"],))
        elif verb == "snooze":
            hours = float(body.get("hours", 24))
            db.execute("UPDATE items SET status='snoozed', snooze_until=? WHERE id=?", (time.time() + hours * 3600, item["id"]))
            memory.learn(db, item, "snooze")
        elif verb == "draft":
            if demo:
                text = sample.DRAFTS.get(item["chat_id"], "Thanks for the heads-up. I'm on it.")
            else:
                from . import reply
                text = reply.draft(db, item)
            db.execute("UPDATE items SET draft=? WHERE id=?", (text, item["id"]))
            db.commit()
            return {"ok": True, "draft": text}
        elif verb == "send":
            text = (body.get("text") or "").strip()
            if not text:
                return {"ok": False, "note": "Nothing to send."}
            if demo:
                db.execute("UPDATE items SET status='sent', draft=? WHERE id=?", (text, item["id"]))
                db.commit()
                return {"ok": True, "note": "Demo: marked as sent. Nothing left this page."}
            from . import reply
            outcome = reply.send(db, item, text)
            if outcome.get("ok"):
                db.execute("UPDATE items SET status='sent', draft=? WHERE id=?", (text, item["id"]))
                db.commit()
                memory.learn(db, item, "sent")
            return outcome
        else:
            return {"ok": False, "note": "Unknown action."}
        db.commit()
        return {"ok": True}
    if parts and parts[0] == "tidy":
        from . import tidy
        if parts == ["tidy", "scan"]:
            return {"ok": True, "found": 0} if demo else tidy.scan(db)
        if len(parts) == 3:
            return tidy.change(db, int(parts[1]), parts[2], demo)
        if parts == ["tidy", "apply-all"]:
            done = [tidy.change(db, row["id"], "apply", demo) for row in store.rows(db, "SELECT id FROM proposals WHERE status='proposed'")]
            return {"ok": all(d.get("ok") for d in done), "applied": sum(1 for d in done if d.get("ok"))}
    if len(parts) == 4 and parts[0] == "chats" and parts[3] == "catchup":
        if demo:
            return {"ok": True}
        from . import reply
        return reply.catch_up(db, parts[1], parts[2])
    return {"ok": False, "note": "Unknown action."}


# ---- http ----

def login_key():
    s = config.settings()
    if not s["login_key"]:
        s = config.save_settings(login_key=secrets.token_urlsafe(18), webhook_secret=secrets.token_urlsafe(24))
    return s["login_key"]


def cookie_value():
    return hmac.new(login_key().encode(), b"pigeonhole", hashlib.sha256).hexdigest()[:40]


class Handler(BaseHTTPRequestHandler):
    server_version = "pigeon"

    def log_message(self, *args):
        pass

    def send_body(self, status, body, kind="application/json", headers=None):
        raw = body if isinstance(body, bytes) else (json.dumps(body) if not isinstance(body, str) else body).encode()
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(raw)

    def allowed(self):
        if config.DEMO:
            return True
        cookies = self.headers.get("Cookie", "")
        return hmac.compare_digest(dict(p.strip().split("=", 1) for p in cookies.split(";") if "=" in p).get("pg", ""), cookie_value())

    def do_GET(self):
        url = urlparse(self.path)
        if url.path == "/healthz":
            return self.send_body(200, {"ok": True})
        if url.path == "/login":
            given = parse_qs(url.query).get("k", [""])[0]
            if not config.DEMO and hmac.compare_digest(given, login_key()):
                return self.send_body(302, "", "text/plain", {
                    "Location": "/", "Set-Cookie": f"pg={cookie_value()}; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age=2592000"})
            return self.send_body(403, "That link is not valid. Ask the bot for a new one with /open.", "text/plain; charset=utf-8")
        if not self.allowed():
            return self.send_body(401, (STATIC / "locked.html").read_bytes(), TYPES[".html"])
        if url.path == "/api/state":
            db = store.connect()
            try:
                if config.DEMO:
                    demo_fresh(db)
                return self.send_body(200, state(db))
            finally:
                db.close()
        name = "index.html" if url.path == "/" else url.path.lstrip("/")
        target = (STATIC / name).resolve()
        if STATIC in target.parents and target.is_file():
            return self.send_body(200, target.read_bytes(), TYPES.get(target.suffix, "application/octet-stream"))
        self.send_body(404, {"ok": False})

    def do_POST(self):
        url = urlparse(self.path)
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(min(length, 200_000)) if length else b""
        try:
            body = json.loads(raw) if raw else {}
        except ValueError:
            body = {}
        if url.path == "/tg/webhook":
            secret = config.settings()["webhook_secret"]
            if config.DEMO or not secret or not hmac.compare_digest(self.headers.get("X-Telegram-Bot-Api-Secret-Token", ""), secret):
                return self.send_body(403, {"ok": False})
            from . import bot
            threading.Thread(target=bot.handle_update, args=(body,), daemon=True).start()
            return self.send_body(200, {"ok": True})
        if not self.allowed():
            return self.send_body(401, {"ok": False, "note": "Not signed in."})
        if not url.path.startswith("/api/"):
            return self.send_body(404, {"ok": False})
        db = store.connect()
        if config.DEMO:
            _demo["touched"] = time.time()
        try:
            result = act(db, [p for p in url.path[5:].split("/") if p], body if isinstance(body, dict) else {})
        except Exception as error:  # one bad action must not take the screen down
            result = {"ok": False, "note": f"{type(error).__name__}: {error}"}
        finally:
            db.close()
        self.send_body(200, result)


def main():
    db = store.connect()
    if store.get(db, "born") is None:
        store.put(db, "born", time.time())
    if config.DEMO:
        demo_load(db)
    db.close()
    if not config.DEMO:
        login_key()
    threading.Thread(target=watch_clock, daemon=True).start()
    print(f"pigeon on :{config.PORT} ({'demo' if config.DEMO else 'live'})", flush=True)
    ThreadingHTTPServer(("0.0.0.0", config.PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
