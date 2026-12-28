"""Tidy-up suggestions for Telegram: mute, archive, folders. Nothing is applied without a click, and each change keeps
what it replaced so it can be undone."""
import json
import time

from . import store

DAY = 86400


def scan(db) -> dict:
    """Suggest changes from what the store already knows about each Telegram chat."""
    now = time.time()
    found = 0
    for chat in store.rows(db, "SELECT * FROM chats WHERE source='telegram'"):
        key = (chat["source"], chat["chat_id"])
        if chat["kind"] == "dm":
            continue
        recent = db.execute("SELECT COUNT(*) FROM messages WHERE source=? AND chat_id=? AND ts>? AND is_out=0", (*key, now - 7 * DAY)).fetchone()[0]
        needed = db.execute("SELECT COUNT(*) FROM items WHERE source=? AND chat_id=?", key).fetchone()[0]
        silent_days = (now - chat["last_out_ts"]) / DAY if chat["last_out_ts"] else None
        wrote = "you have never written here" if silent_days is None else f"you last wrote {silent_days:.0f} days ago"
        suggestions = []
        if not chat["muted"] and not needed and recent >= 20 and (silent_days is None or silent_days > 30):
            suggestions.append(("mute", "", f"{recent} messages this week, none needed you, and {wrote}."))
        if not chat["archived"] and not needed and (now - chat["last_ts"]) > 30 * DAY:
            suggestions.append(("archive", "", f"Nothing new for {(now - chat['last_ts']) / DAY:.0f} days."))
        if not chat["archived"] and not needed and chat["muted"] and chat["unread"] >= 200:
            suggestions.append(("archive", "", f"Muted, with {chat['unread']} unread you are not going to read."))
        for action, value, reason in suggestions:
            cur = db.execute("INSERT OR IGNORE INTO proposals (source, chat_id, action, value, reason, created_ts) VALUES (?,?,?,?,?,?)",
                             (*key, action, value, reason, now))
            found += cur.rowcount
    db.commit()
    try:
        from . import folders
        found += folders.suggest(db)
    except Exception as error:  # folder suggestions need the model; the rest stands without them
        store.note(db, "error", f"No folder suggestions: {error}")
    return {"ok": True, "found": found}


def change(db, proposal_id: int, verb: str, demo: bool) -> dict:
    rows = store.rows(db, "SELECT * FROM proposals WHERE id=?", proposal_id)
    if not rows:
        return {"ok": False, "note": "No such suggestion."}
    p = rows[0]
    key = (p["source"], p["chat_id"])
    if verb == "reject":
        db.execute("UPDATE proposals SET status='rejected' WHERE id=?", (p["id"],))
        db.commit()
        return {"ok": True}
    chat = store.rows(db, "SELECT * FROM chats WHERE source=? AND chat_id=?", *key)
    chat = chat[0] if chat else {"muted": 0, "archived": 0, "folder": ""}
    if verb == "apply" and p["status"] == "proposed":
        before = {"muted": chat["muted"], "archived": chat["archived"], "folder": chat["folder"]}
        after = {"mute": {"muted": 1}, "archive": {"archived": 1}, "folder": {"folder": p["value"]}}[p["action"]]
    elif verb == "undo" and p["status"] == "applied":
        before = {}
        saved = json.loads(p["before"] or "{}")
        field = {"mute": "muted", "archive": "archived", "folder": "folder"}[p["action"]]
        after = {field: saved.get(field, "" if field == "folder" else 0)}
        if field == "folder":
            after["_remove_from"] = p["value"]
    else:
        return {"ok": False, "note": "Nothing to do."}
    if not demo:
        from . import tg
        outcome = tg.run(tg.set_chat(p["chat_id"], after))
        if not outcome.get("ok"):
            return outcome
    after.pop("_remove_from", None)
    store.upsert_chat(db, *key, **after)
    if verb == "apply":
        db.execute("UPDATE proposals SET status='applied', before=? WHERE id=?", (json.dumps(before), p["id"]))
    else:
        db.execute("UPDATE proposals SET status='proposed' WHERE id=?", (p["id"],))
    db.commit()
    return {"ok": True}
