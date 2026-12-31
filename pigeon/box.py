"""Your files, through the Sprites Box connector.

Two jobs. When someone asks you to send them a file, Pigeon looks for it in your Box and, on your tap, sends the file
itself from your Telegram account with the reply. And once a day it files a page of its logbook in Box: what it read,
what needed you and what you did about it.

The connector forwards reads, downloads and uploads only. It does not forward sharing changes or deletions, so Pigeon
cannot expose a file by link and cannot remove anything: a file leaves Box only as an attachment you chose to send.
"""
import calendar
import json
import re
import secrets
import time

from . import config, gateway, model, store

MAX_SEND = 45 * 1024 * 1024    # the connector allows 64 MiB a download; Telegram is happier under 50
FIELDS = "id,name,size,modified_at,parent"
# "can you send me the deck", "please share the invoice", "forward the contract": a file is being asked for.
WANTS = re.compile(
    r"\b(send|share|forward|attach|email|resend|drop|upload|pass)\b[^.?!\n]{0,60}\b(file|doc|docs|document|deck|slides?|"
    r"presentation|pdf|invoice|receipt|contract|agreement|cv|resume|report|spreadsheet|sheet|budget|proposal|logo|"
    r"brief|plan|template|form|certificate|statement|quote|draft|copy|scan|screenshot|photo|picture|recording)\b", re.I)
FILLER = {"the", "a", "an", "me", "my", "your", "our", "us", "you", "can", "could", "please", "pls", "send", "share", "forward",
          "attach", "over", "that", "this", "it", "to", "of", "for", "and", "before", "by", "when", "have", "get", "file",
          "doc", "document", "copy", "latest", "again", "hi", "hey", "hello", "thanks", "thank", "would", "will", "is", "are",
          "on", "in", "at", "with", "from", "need", "i", "we", "do", "just", "also", "so", "if", "as", "be", "sam", "email",
          "resend", "drop", "upload", "pass", "today", "tomorrow", "call", "meeting", "morning", "evening", "tonight"}


def setting(name, default):
    value = config.settings().get(name)
    return default if value in (None, "") else value


def connection() -> str:
    return gateway.find("box", config.settings().get("box_connection", ""))


def available() -> bool:
    return config.DEMO or bool(connection())


def wants_file(text: str) -> bool:
    return bool(WANTS.search(text or ""))


def call(path, method="GET", body=None, query=None, **options):
    """One call to Box's API. Paths are Box's own, after /2.0/."""
    for attempt in (1, 2, 3):
        try:
            return gateway.call("box", connection(), setting("box_api_path", "2.0/") + path.lstrip("/"), method,
                                body=body, query=query, **options)
        except gateway.GatewayError as error:
            if error.status not in (502, 503, 504) or attempt == 3:
                raise
            time.sleep(1.5 * attempt)


# ---- finding the file someone asked for ----

ASK = """Someone asked this person to send them a file. From the message, give the 1 to 4 words most likely to appear in \
that file's name (the subject, not words like "send", "file" or "please"). If no particular file is being asked for, \
give null.
Answer with JSON only: {{"query": "words" or null}}

MESSAGE: {text}"""


def plain_words(text: str) -> str:
    """Search words without a model: what is left of the sentence that names the file."""
    found = WANTS.search(text or "")
    near = text[found.start():found.end() + 60] if found else (text or "")
    words = [w for w in re.findall(r"[A-Za-z0-9][\w'-]*", near) if w.lower() not in FILLER and len(w) > 1]
    return " ".join(words[:4])


def query_for(text: str) -> str:
    text = " ".join((text or "").split())[:500]
    if text.startswith("Voice note ("):
        text = text.split("): ", 1)[-1]
    if not config.DEMO and model.available():
        try:
            words = (model.ask_json(ASK.format(text=text), max_tokens=60) or {}).get("query")
            if isinstance(words, str) and words.strip():
                return " ".join(words.split()[:5])[:80]
        except model.ModelError:
            pass
    return plain_words(text)


def shape(entry: dict) -> dict:
    return {"id": str(entry.get("id") or ""), "name": entry.get("name") or "", "size": int(entry.get("size") or 0),
            "modified": (entry.get("modified_at") or "")[:10], "folder": ((entry.get("parent") or {}).get("name") or "")}


def search(words: str, limit=4) -> list:
    """Files in Box whose name or contents match. Tries all the words first, then fewer."""
    words = " ".join((words or "").split())
    if not words:
        return []
    if config.DEMO:
        from . import sample
        return sample.box_search(words, limit)
    tried = [words] + ([" ".join(words.split()[:2])] if len(words.split()) > 2 else []) + \
            ([words.split()[0]] if len(words.split()) > 1 else [])
    for attempt in tried:
        reply = call("search", query={"query": attempt, "type": "file", "limit": limit, "fields": FIELDS}) or {}
        found = [shape(e) for e in reply.get("entries", []) if e.get("type", "file") == "file"]
        if found:
            return found[:limit]
    return []


def fetch(file_id: str) -> dict:
    """Download one file. Returns its name and bytes."""
    info = call(f"files/{int(file_id)}", query={"fields": "id,name,size"}) or {}
    if int(info.get("size") or 0) > MAX_SEND:
        raise gateway.GatewayError(413, f"{info.get('name')} is too large to send from here")
    data = call(f"files/{int(file_id)}/content", raw=True, timeout=180)
    if not isinstance(data, (bytes, bytearray)):
        raise gateway.GatewayError(0, "Box did not return the file")
    return {"name": info.get("name") or f"file-{file_id}", "data": bytes(data)}


# ---- filing things in Box ----

def folder(db, names: list) -> str:
    """The id of a folder path under the root, created on first use. Ids are remembered."""
    known = store.get(db, "box_folders", {})
    parent = "0"
    for depth in range(len(names)):
        key = "/".join(names[:depth + 1])
        if key not in known:
            try:
                made = call("folders", "POST", {"name": names[depth], "parent": {"id": parent}}) or {}
                known[key] = str(made.get("id"))
            except gateway.GatewayError as error:
                clash = ((error.text or {}).get("context_info") or {}).get("conflicts") if isinstance(error.text, dict) else None
                clash = clash[0] if isinstance(clash, list) and clash else clash
                if error.status != 409 or not isinstance(clash, dict) or not clash.get("id"):
                    raise
                known[key] = str(clash["id"])
            store.put(db, "box_folders", known)
        parent = known[key]
    return parent


def _form(attributes: dict, name: str, data: bytes, kind: str):
    edge = "pigeon" + secrets.token_hex(12)
    body = (f'--{edge}\r\nContent-Disposition: form-data; name="attributes"\r\n\r\n{json.dumps(attributes)}\r\n'
            f'--{edge}\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\nContent-Type: {kind}\r\n\r\n').encode() \
        + data + f"\r\n--{edge}--\r\n".encode()
    return body, {"Content-Type": f"multipart/form-data; boundary={edge}"}


def upload(folder_id: str, name: str, data: bytes, kind="text/markdown") -> str:
    """Put a file in a folder; a file of that name already there gets a new version. Returns the file id."""
    path = setting("box_upload_path", "upload/files/content")
    body, headers = _form({"name": name, "parent": {"id": str(folder_id)}}, name, data, kind)
    try:
        reply = gateway.call("box", connection(), path, "POST", data=body, headers=headers, timeout=120) or {}
    except gateway.GatewayError as error:
        clash = ((error.text or {}).get("context_info") or {}).get("conflicts") if isinstance(error.text, dict) else None
        clash = clash[0] if isinstance(clash, list) and clash else clash
        if error.status != 409 or not isinstance(clash, dict) or not clash.get("id"):
            raise
        body, headers = _form({"name": name}, name, data, kind)
        reply = gateway.call("box", connection(), path.replace("files/content", f"files/{clash['id']}/content"), "POST",
                             data=body, headers=headers, timeout=120) or {}
    return str(((reply.get("entries") or [{}])[0]).get("id") or "")


# ---- the logbook page ----

DONE = {"done": "done", "sent": "replied", "dismissed": "not for me", "snoozed": "kept for later", "open": "still open",
        "repeat": "same as another"}


def page(db, day: str) -> str:
    """One day of the logbook as a plain document: what woke it, what needed you, what you did."""
    start = calendar.timegm(time.strptime(day, "%Y-%m-%d"))
    end = start + 86400
    stamp = lambda ts: time.strftime("%H:%M", time.gmtime(ts))
    lines = [f"# Pigeon logbook, {day}", "", "Times are UTC. Written by Pigeon on its Sprite and filed here once a day.", ""]
    items = store.rows(db, """SELECT i.*, c.title AS chat_title FROM items i LEFT JOIN chats c ON c.source=i.source AND c.chat_id=i.chat_id
        WHERE i.created_ts>=? AND i.created_ts<? AND i.status!='repeat' ORDER BY i.created_ts""", start, end)
    lines += [f"## What needed you ({len(items)})", ""]
    for item in items:
        lines.append(f"- {stamp(item['created_ts'])} **{item['title']}** ({item['kind']}, {item['chat_title'] or item['source']}): "
                     f"{DONE.get(item['status'], item['status'])}")
        lines.append(f"  - Why: {item['why']}")
        lines.append(f"  - Said: “{(item['quote'] or '')[:300]}”")
    if not items:
        lines.append("Nothing.")
    heard = store.rows(db, """SELECT m.*, c.title AS chat_title FROM messages m JOIN chats c ON c.source=m.source AND c.chat_id=m.chat_id
        WHERE m.ts>=? AND m.ts<? AND m.text LIKE 'Voice note (%' ORDER BY m.ts""", start, end)
    if heard:
        lines += ["", f"## Voice notes heard ({len(heard)})", ""]
        lines += [f"- {stamp(m['ts'])} {('you' if m['is_out'] else (m['sender'] or '?'))} in {m['chat_title']}: {m['text'][:600]}" for m in heard]
    wakes = store.rows(db, "SELECT ts, kind, text FROM log WHERE ts>=? AND ts<? AND kind IN ('sync','error') ORDER BY ts", start, end)
    lines += ["", f"## Wakes ({sum(1 for w in wakes if w['kind'] == 'sync')})", ""]
    lines += [f"- {stamp(w['ts'])} {'ERROR: ' if w['kind'] == 'error' else ''}{w['text']}" for w in wakes] or ["None recorded."]
    return "\n".join(lines) + "\n"


def file_page(db, day: str) -> dict:
    place = [setting("box_folder", "Pigeon"), "Logbook"]
    name = f"{day}.md"
    file_id = upload(folder(db, place), name, page(db, day).encode("utf-8"))
    return {"ok": True, "path": "/".join(place + [name]), "id": file_id}


def daily(db):
    """At the first wake of a new day, file the page for the day that just ended."""
    if config.DEMO or not connection():
        return None
    yesterday = time.strftime("%Y-%m-%d", time.gmtime(time.time() - 86400))
    if store.get(db, "box_page_day") == yesterday:
        return None
    born = store.get(db, "born") or 0
    if born and time.strftime("%Y-%m-%d", time.gmtime(born)) > yesterday:
        store.put(db, "box_page_day", yesterday)
        return None
    outcome = file_page(db, yesterday)
    store.put(db, "box_page_day", yesterday)
    store.note(db, "sync", f"Filed yesterday's logbook page in Box: {outcome['path']}")
    return outcome
