"""Folder suggestions for Telegram chats. Only chat titles and kinds go to the model, never messages."""
import json
import time

from . import model, store

PROMPT = """Group these Telegram chats into at most six folders with short plain names (one or two words), the way a \
tidy person would: by what the chat is for. Leave a chat out if it fits nowhere. A folder needs at least two chats.
Answer with JSON only: {{"folders":[{{"name":"...","chats":[numbers]}}]}}

{block}"""


def suggest(db) -> int:
    chats = store.rows(db, "SELECT * FROM chats WHERE source='telegram' AND archived=0 AND folder='' ORDER BY last_ts DESC LIMIT 120")
    if len(chats) < 4 or not model.available():
        return 0
    block = "\n".join(f"{n}. {c['title']} ({c['kind']}{', muted' if c['muted'] else ''})" for n, c in enumerate(chats, 1))
    reply = model.ask_json(PROMPT.format(block=block))
    store.bump(db, "sent_to_model")
    found = 0
    for folder in reply.get("folders", [])[:6]:
        name = str(folder.get("name") or "").strip()[:12]
        members = [chats[n - 1] for n in folder.get("chats", []) if isinstance(n, int) and 0 < n <= len(chats)]
        if not name or len(members) < 2:
            continue
        for chat in members:
            cur = db.execute("INSERT OR IGNORE INTO proposals (source, chat_id, action, value, reason, created_ts) VALUES (?,?,?,?,?,?)",
                             ("telegram", chat["chat_id"], "folder", name, f"Grouped with {len(members) - 1} similar chats.", time.time()))
            found += cur.rowcount
    db.commit()
    return found
