"""Ears and a voice, through the Sprites Deepgram connector.

Ears: a Telegram voice note is turned into text on the wake that reads it, so it is sorted, shown and filed in memory
like any written message. Voice: the list of what needs you, read out as one short audio clip.
The Deepgram key lives in the connector gateway. Audio is kept on the Sprite only until it has been transcribed.
"""
import hashlib
import time

from . import config, gateway, store

FOLDER = config.DATA / "voice"
WORD = "Voice note"
MAX_SECONDS = 300      # longer recordings are left as a placeholder
PER_WAKE = 12
TRIES = 3


def setting(name, default):
    value = config.settings().get(name)
    return default if value in (None, "") else value


def connection() -> str:
    return gateway.find("deepgram", config.settings().get("voice_connection", ""))


def available() -> bool:
    return bool(connection())


def clock(seconds) -> str:
    seconds = int(seconds or 0)
    return f"{seconds // 60}:{seconds % 60:02d}"


def label(seconds, note="") -> str:
    """What stands in for a voice note nobody transcribed. In brackets, so memory and search skip it."""
    return f"[voice note {clock(seconds)}{', ' + note if note else ''}]"


def said(seconds, text) -> str:
    return f"{WORD} ({clock(seconds)}): {text}"


def wanted(kind: str, members: int) -> bool:
    """Whose voice notes are worth hearing: people writing to you, and small groups. Never broadcast channels."""
    return kind == "dm" or (kind == "group" and 0 < (members or 0) <= 50)


def _call(path, **options):
    for attempt in (1, 2, 3):
        try:
            return gateway.call("deepgram", connection(), path, "POST", **options)
        except gateway.GatewayError as error:
            if error.status not in (502, 503, 504) or attempt == 3:
                raise
            time.sleep(1.5 * attempt)


def transcribe(audio: bytes, mime="audio/ogg") -> dict:
    """Speech to text. Returns the words, the language it heard and the length in seconds."""
    reply = _call("v1/listen", data=audio, headers={"Content-Type": mime or "audio/ogg"}, timeout=120, query={
        "model": setting("voice_listen_model", "nova-3"), "language": setting("voice_language", "multi"), "smart_format": "true"}) or {}
    channel = ((reply.get("results") or {}).get("channels") or [{}])[0]
    best = (channel.get("alternatives") or [{}])[0]
    languages = best.get("languages") or []
    return {"text": " ".join((best.get("transcript") or "").split()),
            "language": channel.get("detected_language") or (languages[0] if languages else ""),
            "seconds": float((reply.get("metadata") or {}).get("duration") or 0)}


def _clip(text: str):
    text = " ".join((text or "").split())[:1900]   # Deepgram reads at most 2,000 characters a request
    name = hashlib.sha1((setting("voice_speak_model", "aura-2-thalia-en") + "|" + text).encode()).hexdigest()[:20]
    return text, FOLDER / f"said-{name}.mp3"


def spoken(text: str) -> bool:
    """True when this exact text has been read out before, so saying it again costs nothing."""
    return _clip(text)[1].exists()


def speak(text: str) -> bytes:
    """Text to speech, as MP3. The same text is only ever paid for once."""
    text, kept = _clip(text)
    if kept.exists():
        return kept.read_bytes()
    audio = _call("v1/speak", body={"text": text}, raw=True, timeout=90,
                  query={"model": setting("voice_speak_model", "aura-2-thalia-en"), "encoding": "mp3"})
    if not isinstance(audio, (bytes, bytearray)) or len(audio) < 200:
        raise gateway.GatewayError(0, "no audio came back")
    FOLDER.mkdir(parents=True, exist_ok=True)
    for old in sorted(FOLDER.glob("said-*.mp3"), key=lambda f: f.stat().st_mtime)[:-40]:
        old.unlink(missing_ok=True)
    kept.write_bytes(audio)
    return bytes(audio)


# ---- voice notes waiting to be heard ----

def used_today(db) -> dict:
    day = time.strftime("%Y-%m-%d", time.gmtime())
    used = store.get(db, "voice_day", {})
    return used if used.get("day") == day else {"day": day, "notes": 0, "seconds": 0}


def room(db) -> int:
    """How many more voice notes this wake may take in."""
    if not available():
        return 0
    waiting = len(store.get(db, "voice_pending", []))
    return max(0, min(PER_WAKE - waiting, int(setting("voice_daily_cap", 80)) - used_today(db)["notes"] - waiting))


def keep(db, entry: dict, audio: bytes):
    """Hold one downloaded voice note until hear() gets to it. entry: source, chat_id, msg_id, sender, sender_id, ts,
    is_out, mentions_me, seconds, mime."""
    FOLDER.mkdir(parents=True, exist_ok=True)
    path = FOLDER / f"note-{entry['source']}-{entry['chat_id']}-{entry['msg_id']}.audio".replace("/", "_")
    path.write_bytes(audio)
    pending = store.get(db, "voice_pending", [])
    pending.append({**entry, "path": str(path), "tries": 0})
    store.put(db, "voice_pending", pending)


def hear(db) -> dict:
    """Transcribe what is waiting and add each as a message. One that keeps failing becomes a placeholder."""
    pending = store.get(db, "voice_pending", [])
    if not pending:
        return {"heard": 0}
    used = used_today(db)
    still, heard, added = [], 0, 0
    for entry in pending:
        text, done = "", False
        try:
            with open(entry["path"], "rb") as handle:
                audio = handle.read()
            outcome = transcribe(audio, entry.get("mime") or "audio/ogg")
            seconds = entry.get("seconds") or outcome["seconds"]
            text = said(seconds, outcome["text"]) if outcome["text"] else label(seconds, "no words heard")
            used["notes"] += 1
            used["seconds"] += int(seconds or 0)
            heard += 1 if outcome["text"] else 0
            done = True
        except FileNotFoundError:
            text, done = label(entry.get("seconds")), True
        except Exception as error:
            entry["tries"] = entry.get("tries", 0) + 1
            if entry["tries"] >= TRIES or not available():
                text, done = label(entry.get("seconds")), True
                store.note(db, "error", f"Could not transcribe a voice note from {entry.get('sender') or 'someone'}: {str(error)[:120]}")
        if not done:
            still.append(entry)
            continue
        if store.add_message(db, entry["source"], entry["chat_id"], entry["msg_id"], entry.get("sender"), entry.get("sender_id"),
                             text, entry["ts"], is_out=bool(entry.get("is_out")), mentions_me=bool(entry.get("mentions_me"))):
            added += 1
        try:
            import os
            os.unlink(entry["path"])
        except OSError:
            pass
    db.commit()
    store.put(db, "voice_pending", still)
    store.put(db, "voice_day", used)
    store.bump(db, "voice_heard", heard)
    store.bump(db, "read_total", added)
    return {"heard": heard, "added": added}


# ---- the spoken brief ----

ORDINALS = ["First", "Second", "Third", "Fourth", "Fifth"]


def due_spoken(ts) -> str:
    hours = (ts - time.time()) / 3600
    if hours < 0:
        return "It is overdue."
    if hours < 1:
        return "Due within the hour."
    if hours < 36:
        return f"Due in {hours:.0f} hours."
    return f"Due in {hours / 24:.0f} days."


def brief_text(items: list, name="") -> str:
    """The open list as something a person could say in under a minute."""
    hour = time.gmtime().tm_hour
    hello = "Good morning" if 4 <= hour < 12 else "Good afternoon" if hour < 18 else "Good evening"
    hello += f", {name.split()[0]}." if name else "."
    if not items:
        return f"{hello} Nothing needs you right now. Go outside."
    count = len(items)
    lines = [f"{hello} {'One thing needs' if count == 1 else str(count) + ' things need'} you."]
    for place, item in enumerate(items[:5]):
        where = item.get("chat_title") or ""
        line = f"{ORDINALS[place]}: {str(item['title']).rstrip('.')}."
        if where and where.lower() not in str(item["title"]).lower():
            line += f" From {where}."
        if item.get("due_ts"):
            line += " " + due_spoken(item["due_ts"])
        lines.append(line)
    if count > 5:
        lines.append(f"And {count - 5} more on your screen.")
    lines.append("That is the list.")
    return " ".join(lines).replace("#", "").replace("@", "")   # read aloud, a channel name should not start with "hashtag"
