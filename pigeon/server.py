"""The web screen and its API. Standard library only, so it starts fast after a cold wake."""
import hashlib
import hmac
import html
import json
import secrets
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import auth, box, config, gateway, memory, model, sample, store, voice

STATIC = config.ROOT / "static"
HEARTBEAT = config.DATA / "heartbeat"
TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css", ".js": "text/javascript", ".svg": "image/svg+xml"}
_sync = {"proc": None}
_demo = {"touched": {}, "asks": [], "lock": threading.Lock()}
VISITORS = config.DATA / "visitors"   # the public sample: one small database per signed-in visitor
MAX_VISITORS = 400
DEMO_IDLE = 15 * 60       # the sample is put back this long after the last visitor touched it
DEMO_ASKS_PER_HOUR = 40   # the sample's Ask box spends the owner's model credit, so it is capped
DEMO_TRIES_PER_HOUR = 30  # so is its "sort your own messages" box
DEMO_VOICE_PER_HOUR = 30  # and its record button and spoken brief, which spend Deepgram credit
HEAR_BYTES = 1_500_000    # about a minute and a half of recorded speech
AUDIO = ("audio/webm", "audio/ogg", "audio/mp4", "audio/mpeg", "audio/wav", "audio/x-wav", "audio/aac", "video/webm", "video/mp4")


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
    # Once a day is enough: the sample never changes, and every visitor's reset would otherwise file it again.
    with _demo["lock"]:
        if time.time() - _demo.get("filed", 0.0) < 86400:
            return
        _demo["filed"] = time.time()
    try:
        if memory.available():
            db = store.connect()
            try:
                store.put(db, "memory_cursor", 0)
                memory.remember(db)
            finally:
                db.close()
        else:
            _demo["filed"] = 0.0
    except Exception as error:
        _demo["filed"] = 0.0
        print(f"demo memory: {type(error).__name__}: {error}", flush=True)


def demo_load(db, who=""):
    """Fill a database with the sample: the shared one, or a signed-in visitor's own copy."""
    now = time.time()
    viewer = store.get(db, "viewer")
    sample.load(db)
    if viewer:
        store.put(db, "viewer", viewer)
    # The wake history is simulated too: a wake every ten minutes for a day.
    store.put(db, "born", now - 86400)
    store.put(db, "naps", [[now - 86400 + 600 * n + 45, now - 86400 + 600 * (n + 1), "warm"] for n in range(143)])
    _demo["touched"].pop(who, None)
    if not who:
        threading.Thread(target=demo_file, daemon=True).start()


def demo_fresh(db, who=""):
    """Keep the sample's deadlines ahead of the clock. The shared copy is also put back once its last visitor has gone;
    a visitor's own copy is left alone until it is six hours old."""
    now = time.time()
    with _demo["lock"]:
        loaded = store.get(db, "demo_loaded", 0)
        touched = _demo["touched"].get(who, 0.0)
        idle = now - touched > DEMO_IDLE
        stale = now - loaded > (6 * 3600 if who else 3600)
        if not loaded or (idle and (stale or (touched and not who))):
            demo_load(db, who)


def visitor_db(uid):
    """A signed-in visitor's own copy of the sample. The oldest copies make room when there are too many."""
    VISITORS.mkdir(exist_ok=True)
    path = VISITORS / f"{uid}.db"
    if not path.exists():
        files = sorted(VISITORS.glob("*.db"), key=lambda f: f.stat().st_mtime)
        for old in files[:max(0, len(files) - MAX_VISITORS + 1)]:
            for leftover in (old, old.with_name(old.name + "-wal"), old.with_name(old.name + "-shm")):
                try:
                    leftover.unlink()
                except OSError:
                    pass
    return path


def demo_may(what: str, cap: int) -> bool:
    """The sample's Ask and Try boxes spend the owner's model credit, so each has an hourly cap shared by all visitors."""
    now = time.time()
    with _demo["lock"]:
        times = [t for t in _demo.get(what, []) if now - t < 3600]
        allowed = len(times) < cap
        if allowed:
            times.append(now)
        _demo[what] = times
        return allowed


# ---- state ----

def state(db, viewer=None):
    now = time.time()
    items = store.rows(db, """SELECT i.*, c.title AS chat_title, c.kind AS chat_kind FROM items i
        LEFT JOIN chats c ON c.source=i.source AND c.chat_id=i.chat_id
        WHERE i.status IN ('open','snoozed') ORDER BY (i.status='snoozed'), i.urgency DESC, COALESCE(i.due_ts, 9e18), i.created_ts DESC""")
    files_on = box.available()
    for item in items:
        try:
            item["attach"] = json.loads(item.get("attach") or "null")
        except ValueError:
            item["attach"] = None
        item["wants_file"] = files_on and item["source"] == "telegram" and box.wants_file(item.get("quote") or "")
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
        "voice": {"on": voice.available(), "detail": "Deepgram, through a connector: hears voice notes, reads you the brief"},
        "box": {"on": box.available(), "detail": "an invented set of files" if config.DEMO else "Box, through a connector: finds the file someone asked for, keeps the logbook"},
        "memory": {"on": memory.available(), "detail": "Pinecone, through a connector: search and your past calls"},
    }
    return {
        "mode": "demo" if config.DEMO else "live", "now": now,
        "can_try": model.available(),
        "can_hear": voice.available(), "voice_heard": store.get(db, "voice_heard", 0),
        "me": store.get(db, "me", {}), "viewer": viewer or {},
        "sources": sources, "connectors": [{"provider": c.get("provider"), "name": c.get("display_name")} for c in listing["connections"]],
        "memory": memory.stats(db),
        "items": items, "handled": handled, "chats": chats, "proposals": proposals,
        "log": store.rows(db, "SELECT * FROM log ORDER BY ts DESC, rowid DESC LIMIT 14"),
        "stats": {"read_total": store.get(db, "read_total", 0), "sent_to_model": store.get(db, "sent_to_model", 0),
                  "chats": len(chats), "syncing": syncing(), **awake_stats(db)},
    }


def brief_audio(db):
    """The open list, read aloud. Returns (status, bytes or dict)."""
    if not voice.available():
        return 404, {"ok": False, "note": "No voice connector on this Sprite."}
    from . import bot
    text = voice.brief_text(bot.open_items(db), (store.get(db, "me", {}) or {}).get("name") or "")
    if config.DEMO and not voice.spoken(text) and not demo_may("voice", DEMO_VOICE_PER_HOUR):
        return 429, {"ok": False, "note": "The sample has done a lot of talking this hour. Try again a little later."}
    try:
        return 200, voice.speak(text)
    except gateway.GatewayError as error:
        return 502, {"ok": False, "note": f"The voice did not answer ({error.status})."}


def hear_audio(audio: bytes, kind: str) -> dict:
    """Speech someone recorded on the page, turned into text. The audio is not written to disk."""
    if not voice.available():
        return {"ok": False, "note": "No voice connector on this Sprite."}
    kind = (kind or "").split(";")[0].strip().lower()
    if kind not in AUDIO or len(audio) < 800:
        return {"ok": False, "note": "That did not look like a recording."}
    if config.DEMO and not demo_may("voice", DEMO_VOICE_PER_HOUR):
        return {"ok": False, "note": "The sample has listened to a lot of recordings this hour. Try again a little later."}
    try:
        outcome = voice.transcribe(audio, kind)
    except gateway.GatewayError as error:
        return {"ok": False, "note": f"Could not transcribe that ({error.status})."}
    if not outcome["text"]:
        return {"ok": False, "note": "No words heard. Try again a little closer to the microphone."}
    return {"ok": True, "text": outcome["text"][:400], "seconds": round(outcome["seconds"]), "line": voice.said(outcome["seconds"], outcome["text"])[:400]}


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
        demo_load(db, (store.get(db, "viewer") or {}).get("id", ""))
        return {"ok": True}
    if parts == ["ask"]:
        question = str(body.get("q") or "")
        if demo:
            if not demo_may("asks", DEMO_ASKS_PER_HOUR):
                return {"ok": False, "note": "The sample has answered a lot of questions this hour. Try again a little later."}
            question = question[:200]
        return memory.answer(db, question)
    if parts == ["try"]:
        # Sort a few pasted messages with the real rules and the real prompt. Nothing is stored or logged.
        from . import triage
        if not model.available():
            return {"ok": False, "note": "No model is connected to this Sprite."}
        if demo and not demo_may("tries", DEMO_TRIES_PER_HOUR):
            return {"ok": False, "note": "The sample has sorted a lot of messages this hour. Try again a little later."}
        try:
            return triage.trial(str(body.get("text") or "")[:6000], str(body.get("place") or "dm"))
        except model.ModelError:
            return {"ok": False, "note": "The model did not answer. Try again in a minute."}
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
        elif verb == "box":
            # Someone asked for a file: look for it in Box. Nothing is downloaded or sent here.
            if not box.available():
                return {"ok": False, "note": "No Box connector on this Sprite."}
            words = str(body.get("q") or "")[:80] or box.query_for(item["quote"] or item["title"])
            try:
                files = box.search(words)
            except gateway.GatewayError as error:
                return {"ok": False, "note": f"Box did not answer ({error.status})."}
            return {"ok": True, "query": words, "files": files}
        elif verb == "attach":
            chosen = body.get("file") if isinstance(body.get("file"), dict) else {}
            if not str(chosen.get("id") or "").isdigit():
                db.execute("UPDATE items SET attach='' WHERE id=?", (item["id"],))
                db.commit()
                return {"ok": True, "attach": None}
            kept = {"id": str(chosen["id"]), "name": str(chosen.get("name") or "")[:200], "size": int(chosen.get("size") or 0)}
            text = item["draft"]
            if not text:
                if demo:
                    text = sample.DRAFTS.get(item["chat_id"], "Here it is.")
                else:
                    from . import reply
                    text = reply.draft(db, item)
            db.execute("UPDATE items SET attach=?, draft=? WHERE id=?", (json.dumps(kept), text, item["id"]))
            db.commit()
            return {"ok": True, "attach": kept, "draft": text}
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
                with_file = (json.loads(item.get("attach") or "null") or {}).get("name")
                return {"ok": True, "note": "Demo: marked as sent" + (f" with {with_file} attached" if with_file else "") + ". Nothing left this page."}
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
            for one in (value if isinstance(value, list) else [value]):
                self.send_header(name, one)
        self.end_headers()
        self.wfile.write(raw)

    def cookies(self):
        return dict(p.strip().split("=", 1) for p in self.headers.get("Cookie", "").split(";") if "=" in p)

    def who(self):
        """The WorkOS account this browser is signed in as, or ''."""
        return auth.session(self.cookies().get("pgs", "")) if auth.enabled() else ""

    def has_link(self):
        return hmac.compare_digest(self.cookies().get("pg", ""), cookie_value())

    def allowed(self):
        if config.DEMO or self.has_link():
            return True
        uid, owner = self.who(), auth.owner()
        return bool(uid and owner and hmac.compare_digest(uid, owner))

    def open_db(self):
        """The shared database, or on the public sample a signed-in visitor's own copy."""
        uid = self.who() if config.DEMO else ""
        return (store.connect(visitor_db(uid)), uid) if uid else (store.connect(), "")

    def viewer(self, db):
        uid = self.who()
        out = {"auth": auth.enabled(), "signed_in": bool(uid), "email": "", "name": ""}
        if uid and config.DEMO:
            out.update({k: v for k, v in (store.get(db, "viewer") or {}).items() if k in ("email", "name")})
        elif not config.DEMO:
            s = config.settings()
            out["linked"] = bool(s["owner_workos_id"])
            if uid and uid == s["owner_workos_id"]:
                out["email"] = s["owner_workos_email"]
        return out

    def page(self, status, text, link=("/", "Back")):
        body = (f'<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Pigeon</title>'
                f'<body style="margin:0;background:#f3eee2;color:#1c1a17;font:16px/1.5 system-ui,sans-serif;display:grid;place-items:center;min-height:100vh">'
                f'<div style="max-width:440px;padding:24px;text-align:center"><h1 style="font:600 34px Georgia,serif;margin:0 0 8px">Pigeon</h1>'
                f'<p>{html.escape(text)}</p><p><a href="{link[0]}" style="color:#1d3f94">{html.escape(link[1])}</a></p></div></body></html>')
        self.send_body(status, body, TYPES[".html"])

    def locked(self):
        """The page a stranger sees on a live Pigeon."""
        page = (STATIC / "locked.html").read_text(encoding="utf-8")
        extra = ""
        if auth.enabled():
            uid = self.who()
            db = store.connect()
            try:
                waiting = auth.pending(db)
            finally:
                db.close()
            button = '<a href="/auth/login" style="display:inline-block;margin-top:6px;padding:9px 18px;background:#1c1a17;color:#fffdf8;border-radius:3px;text-decoration:none;font-weight:500">Sign in</a>'
            if uid and waiting and waiting["uid"] == uid:
                extra = '<meta http-equiv="refresh" content="4"><p><b>Check your Telegram.</b> Pigeon has asked its owner to allow this sign-in. This page opens by itself once they do.</p>'
            elif uid and auth.owner():
                extra = '<p>You are signed in, but this Pigeon belongs to someone else. <a href="/auth/logout" style="color:#1d3f94">Sign out</a></p>'
            else:
                extra = f'<p>Or sign in with the account you linked to it.</p>{button}'
        return page.replace("<!--signin-->", extra).encode()

    def redirect_uri(self):
        base = config.settings()["public_url"].rstrip("/")
        if not base:
            host = self.headers.get("Host", "")
            base = ("http://" if host.split(":")[0] in ("localhost", "127.0.0.1") else "https://") + host
        return base + "/auth/callback"

    def sign_in(self, query):
        """GET /auth/callback: the browser is back from AuthKit."""
        if query.get("error"):
            return self.page(400, "The sign-in was cancelled or refused: " + (query.get("error_description") or query["error"])[0][:200])
        try:
            user = auth.finish(query.get("code", [""])[0], query.get("state", [""])[0], self.cookies().get("pgv", ""))
            checked = auth.confirm(user)
        except auth.AuthError as error:
            return self.page(403, str(error), ("/auth/login", "Try again"))
        cookie = [f"pgs={auth.session_for(user['id'])}; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age={auth.SESSION_DAYS * 86400}",
                  "pgv=; Path=/auth; HttpOnly; Secure; SameSite=Lax; Max-Age=0"]
        if config.DEMO:
            db = store.connect(visitor_db(user["id"]))
            try:
                store.put(db, "viewer", {"id": user["id"], "email": user["email"], "name": user["name"], "checked": checked})
            finally:
                db.close()
            return self.send_body(302, "", "text/plain", {"Location": "/", "Set-Cookie": cookie})
        owner = auth.owner()
        if not owner and user["verified"] and self.has_link():
            auth.make_owner(user)   # this browser already holds the owner's sign-in link
            owner = user["id"]
        if owner and owner == user["id"]:
            return self.send_body(302, "", "text/plain", {"Location": "/", "Set-Cookie": cookie})
        if owner:
            return self.page(403, "This Pigeon belongs to someone else. Signing in with a different account will not open it.")
        if not user["verified"]:
            return self.page(403, "WorkOS has not verified that email address yet. Verify it and sign in again.")
        db = store.connect()
        try:
            asked = auth.ask_owner(db, user)
        except gateway.GatewayError:
            asked = False
        finally:
            db.close()
        if asked:
            return self.send_body(302, "", "text/plain", {"Location": "/", "Set-Cookie": cookie})
        self.page(403, "Nobody has linked an account to this Pigeon yet. Open it once with the sign-in link from its bot (/open), then sign in here.")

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
        if url.path == "/auth/login":
            if not auth.enabled():
                return self.page(404, "Sign-in with WorkOS is not set up on this Pigeon.")
            link, kept = auth.begin(self.redirect_uri())
            return self.send_body(302, "", "text/plain", {
                "Location": link, "Set-Cookie": f"pgv={kept}; Path=/auth; HttpOnly; Secure; SameSite=Lax; Max-Age=600"})
        if url.path == "/auth/callback":
            if not auth.enabled():
                return self.page(404, "Sign-in with WorkOS is not set up on this Pigeon.")
            return self.sign_in(parse_qs(url.query))
        if url.path == "/auth/logout":
            return self.send_body(302, "", "text/plain", {"Location": "/", "Set-Cookie": [
                "pgs=; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age=0", "pg=; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age=0"]})
        if not self.allowed():
            return self.send_body(401, self.locked(), TYPES[".html"])
        if url.path == "/api/state":
            db, who = self.open_db()
            try:
                if config.DEMO:
                    demo_fresh(db, who)
                return self.send_body(200, state(db, self.viewer(db)))
            finally:
                db.close()
        if url.path == "/api/brief.mp3":
            db, who = self.open_db()
            try:
                status, body = brief_audio(db)
            finally:
                db.close()
            return self.send_body(status, body, "audio/mpeg" if status == 200 else "application/json")
        name = "index.html" if url.path == "/" else url.path.lstrip("/")
        target = (STATIC / name).resolve()
        if STATIC in target.parents and target.is_file():
            return self.send_body(200, target.read_bytes(), TYPES.get(target.suffix, "application/octet-stream"))
        self.send_body(404, {"ok": False})

    def do_POST(self):
        url = urlparse(self.path)
        length = int(self.headers.get("Content-Length") or 0)
        if url.path == "/api/hear":
            if not self.allowed():
                return self.send_body(401, {"ok": False, "note": "Not signed in."})
            if not 0 < length <= HEAR_BYTES:
                self.close_connection = True   # the upload is not read, so this connection cannot be reused
                return self.send_body(413, {"ok": False, "note": "Keep the recording under a minute."})
            return self.send_body(200, hear_audio(self.rfile.read(length), self.headers.get("Content-Type", "")))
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
        db, who = self.open_db()
        if config.DEMO:
            _demo["touched"][who] = time.time()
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
