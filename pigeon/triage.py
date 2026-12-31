"""Decide what needs you.

Two stages. Plain rules read every message and pick the few that might matter.
Only those few, each with a little context, go to the model, which decides and
writes the one-line reason. With no model connected the rules still produce a
list, marked as judged by rules.
"""
import json
import re
import time
from datetime import datetime, timezone

from . import memory, model, store

DEADLINE = re.compile(
    r"\b(deadline|due (by|on|date)|submissions? (close|closes|end|ends|due|are due)|clos(es|ing) (on|at|in|today|tomorrow)"
    r"|last (day|chance|call)|ends? (in|on|at|today|tomorrow)|extended (to|until|till)|hours? left|days? left"
    r"|register by|apply by|submit (by|before)|cut-?off)\b", re.I)
RESULT = re.compile(
    r"\b(winners?|congratulations|congrats|results? (are|is)? ?(out|in|live|announced)|shortlist(ed)?|finalists?"
    r"|you('ve| have)? (won|been selected|made it)|selected (teams|projects|participants))\b", re.I)
MONEY = re.compile(
    r"\b(payout|pay ?out|wallet address|claim (your|the)|prize (distribution|claim)|reward(s)? (are|is|will)|kyc"
    r"|invoice|send (us|me) your|payment details|bank details|airdrop claim)\b", re.I)
ASK = re.compile(r"\?|\b(can you|could you|please|pls|let me know|waiting (for|on) (you|your)|any update|reminder|ping)\b", re.I)

KINDS = ("reply", "mention", "deadline", "result", "money")
MAX_CANDIDATES = 60
BATCH = 10


def flags(message: dict, chat: dict) -> list:
    """Why a message might matter, by rules alone. Empty list = ignore."""
    if message["is_out"]:
        return []
    text = message["text"] or ""
    out = []
    if chat["kind"] == "dm":
        out.append("reply")
    if message["mentions_me"] or message["reply_to_me"]:
        out.append("mention")
    if DEADLINE.search(text):
        out.append("deadline")
    if RESULT.search(text):
        out.append("result")
    if MONEY.search(text):
        out.append("money")
    # In a busy group a keyword alone is noise; in a channel or announcement feed it is the point.
    if chat["kind"] == "group" and not (message["mentions_me"] or message["reply_to_me"]):
        # A muted group is still read: most people mute everything, and the deadline they care about is in there.
        # It just has to be a longer message, the kind an organiser writes.
        out = [flag for flag in out if flag in ("result", "money", "deadline")]
        if not out or len(text) < (120 if chat["muted"] else 80):
            return []
    return out


def candidates(db) -> list:
    """Untriaged incoming messages worth a second look, newest first, capped."""
    chats = {(c["source"], c["chat_id"]): c for c in store.rows(db, "SELECT * FROM chats")}
    picked = []
    seen_dm = set()
    seen_text = set()
    fresh = store.rows(db, "SELECT * FROM messages WHERE triaged=0 ORDER BY ts DESC LIMIT 4000")
    for message in fresh:
        chat = chats.get((message["source"], message["chat_id"]))
        if not chat:
            continue
        why = flags(message, chat)
        if not why:
            continue
        key = (message["source"], message["chat_id"])
        if chat["kind"] == "dm":
            # One item per conversation: the latest incoming message, and only if you have not answered since.
            if key in seen_dm or chat["last_out_ts"] >= message["ts"]:
                continue
            seen_dm.add(key)
        else:
            # Group bots post the same notice all day. Read it once.
            print_ = (key, re.sub(r"\W+", "", (message["text"] or "").lower())[:200])
            if print_ in seen_text or db.execute(
                    "SELECT 1 FROM messages WHERE source=? AND chat_id=? AND text=? AND triaged=1 LIMIT 1",
                    (message["source"], message["chat_id"], message["text"])).fetchone():
                continue
            seen_text.add(print_)
        picked.append({"message": message, "chat": chat, "flags": why})
    db.execute("UPDATE messages SET triaged=1 WHERE triaged=0")
    for extra in picked[MAX_CANDIDATES:]:  # over the cap: left for the next wake, not dropped
        db.execute("UPDATE messages SET triaged=0 WHERE id=?", (extra["message"]["id"],))
    db.commit()
    return picked[:MAX_CANDIDATES]


def context(db, message: dict, before=4) -> list:
    rows = store.rows(
        db, "SELECT sender, text, is_out, ts FROM messages WHERE source=? AND chat_id=? AND ts<? ORDER BY ts DESC LIMIT ?",
        message["source"], message["chat_id"], message["ts"], before)
    return list(reversed(rows))


def by_rules(candidate: dict) -> dict:
    message, chat, why = candidate["message"], candidate["chat"], candidate["flags"]
    kind = next((k for k in ("money", "result", "deadline", "mention", "reply") if k in why), "reply")
    text = " ".join((message["text"] or "").split())
    titles = {
        "reply": f"{message['sender'] or chat['title']} is waiting for a reply",
        "mention": f"{message['sender'] or 'Someone'} mentioned you in {chat['title']}",
        "deadline": f"Deadline talk in {chat['title']}",
        "result": f"Results posted in {chat['title']}",
        "money": f"Payout or claim step in {chat['title']}",
    }
    urgent = kind in ("money", "result") or (kind == "reply" and ASK.search(text))
    return {"needs_me": True, "kind": kind, "title": titles[kind], "why": "Matched by keyword; no model has read it.",
            "due": None, "urgency": 3 if urgent else 2, "judged_by": "rules"}


PROMPT = """You sort one person's chat messages. For each numbered message decide whether THIS person has to do \
or know something: answer someone, meet a deadline they are part of, claim or collect something that is theirs, or learn \
a result that affects them.
needs_me is false for: chatter, marketing, giveaways, "join our VIP", free spins, mint alerts, price talk, generic \
announcements, group-bot notices (verify you are human, captcha, "verify or be banned", rules reminders, \
"connect or validate your wallet"), and any offer or deadline from a broadcast channel that is open to everyone and not something the person \
already entered. A channel with tens of thousands of members where the person has never written is almost always noise \
unless the message names them.
Rules that settle the common cases:
- OWN FEED (things the person saved or chose to follow): a contest, hackathon, application or challenge with a closing \
date, a result, or a claim step IS for them. needs_me true, kind deadline/result/money.
- Token community groups: "claim your reward / airdrop / revenue share" posts are promotion or bait: needs_me false. \
The one exception is a hard cut-off after which holders lose something (migration, swap, snapshot): needs_me true, \
urgency 1, and the title starts with "Check if you hold".
- Job ads and recruitment posts: false. Prediction, signal and price channels: false.
- A deadline or result that already passed before now: false.
- PAST CALL lines are the person's own earlier decisions on look-alike messages and outrank the rules above: \
NOT FOR ME means the same kind of message is noise to them; DONE, REPLIED or KEPT FOR LATER means it matters to them.
The person is: {me}. Now is {today} (UTC).

Answer with JSON only: {{"items":[{{"n":1,"needs_me":true,"kind":"reply|mention|deadline|result|money",\
"title":"at most 70 characters, plain words, starts with a verb, says what they must do or know",\
"why":"one short sentence","due":"ISO datetime in UTC if the text states or implies one, else null","urgency":1-3}}]}}
Dates: work them out from the time each message was sent. "today" or "tonight" with no time means 23:59 that day; \
"tomorrow evening" means 20:00 the next day; "before 5" means 17:00. Never invent a date the text does not imply.
Urgency 3 = money, or due inside 48 hours, or someone is blocked waiting on them; 2 = handle this week; 1 = good to know.
One entry per message number.

MESSAGES
{block}"""


def heading(n: int, candidate: dict) -> str:
    """The line that tells the model where a message came from."""
    message, chat = candidate["message"], candidate["chat"]
    sent = datetime.fromtimestamp(message["ts"], timezone.utc).strftime("%a %d %b %H:%M")
    wrote = "the person has written here" if chat["last_out_ts"] else "the person has never written here"
    if chat["source"] == "discord":
        wrote = "the person's OWN FEED: they saved or followed this themselves"
    size = f", {chat['members']:,} members" if chat["members"] else ""
    return (f"[{n}] {chat['source']} / {chat['title']} ({chat['kind']}{size}{', muted' if chat['muted'] else ''}; {wrote}), "
            f"sent {sent} UTC, hints: {', '.join(candidate['flags'])}")


def by_model(db, group: list, me: str):
    lines = []
    past = memory.precedents(db, [c["message"]["text"] or "" for c in group])
    for n, candidate in enumerate(group, 1):
        message, chat = candidate["message"], candidate["chat"]
        lines.append(heading(n, candidate))
        for earlier in context(db, message):
            who = "ME" if earlier["is_out"] else (earlier["sender"] or "?")
            lines.append(f"    earlier, {who}: {(earlier['text'] or '')[:240]}")
        lines.append(f"    MESSAGE, {message['sender'] or '?'}: {(message['text'] or '')[:1200]}")
        for call in past[n - 1]:
            near = "an almost identical" if (call.get("_score") or 0) >= 0.9 else "a similar"
            lines.append(f"    PAST CALL by the person on {near} message: {memory.CALLS[call['call']]}: "
                         f"“{call.get('title') or ''}” in {call.get('chat') or '?'}")
    today = datetime.now(timezone.utc).strftime("%A %d %B %Y, %H:%M")
    reply = model.ask_json(PROMPT.format(me=me, today=today, block="\n".join(lines)))
    out = {}
    for entry in (reply or {}).get("items", []):
        try:
            out[int(entry["n"])] = entry
        except (KeyError, TypeError, ValueError):
            continue
    return out


def parse_due(value):
    if not value or not isinstance(value, str):
        return None
    for shape in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d"):
        try:
            when = datetime.strptime(value.replace("Z", "+0000"), shape)
            if when.tzinfo is None:
                when = when.replace(tzinfo=timezone.utc)
            return when.timestamp()
        except ValueError:
            continue
    return None


def words(title):
    return {w for w in re.findall(r"[a-z0-9]+", (title or "").lower()) if len(w) > 2}


def merge_repeats(db):
    """The same announcement often arrives on Telegram and on Discord. Keep the first, fold the rest into it."""
    kept = []
    for item in store.rows(db, "SELECT id, kind, title, due_ts FROM items WHERE status='open' AND kind IN ('deadline','result','money') ORDER BY id"):
        mine = words(item["title"])
        twin = None
        for other, theirs in kept:
            overlap = len(mine & theirs) / max(1, min(len(mine), len(theirs)))
            same_day = item["due_ts"] and other["due_ts"] and abs(item["due_ts"] - other["due_ts"]) < 86400
            if overlap >= 0.6 or (same_day and overlap >= 0.4):
                twin = other
                break
        if twin:
            db.execute("UPDATE items SET status='repeat' WHERE id=?", (item["id"],))
        else:
            kept.append((item, mine))


def run(db) -> dict:
    """Triage everything new. Returns counts for the activity log."""
    picked = candidates(db)
    me = store.get(db, "me", {}) or {}
    me_line = ", ".join(str(v) for v in (me.get("name"), me.get("username") and "@" + me["username"]) if v) or "the account owner"
    use_model = model.available()
    made = sent_to_model = 0
    for start in range(0, len(picked), BATCH):
        group = picked[start:start + BATCH]
        verdicts = {}
        if use_model:
            try:
                verdicts = by_model(db, group, me_line)
                sent_to_model += len(group)
            except model.ModelError as error:
                # Leave the rest unsorted and try again at the next wake, rather than guessing by keyword.
                waiting = picked[start:]
                db.executemany("UPDATE messages SET triaged=0 WHERE id=?", [(c["message"]["id"],) for c in waiting])
                db.commit()
                store.note(db, "error", f"Model did not answer; {len(waiting)} messages wait for the next wake. ({str(error)[:140]})")
                break
        for n, candidate in enumerate(group, 1):
            verdict = verdicts.get(n)
            if verdict is None:
                verdict = by_rules(candidate)
            else:
                verdict["judged_by"] = "model"
            if not verdict.get("needs_me"):
                continue
            message, chat = candidate["message"], candidate["chat"]
            kind = verdict.get("kind") if verdict.get("kind") in KINDS else candidate["flags"][0]
            cur = db.execute(
                "INSERT OR IGNORE INTO items (source, chat_id, msg_id, kind, title, why, quote, sender, due_ts, urgency, judged_by, created_ts)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (message["source"], message["chat_id"], message["msg_id"], kind,
                 str(verdict.get("title") or "")[:90], str(verdict.get("why") or "")[:200],
                 " ".join((message["text"] or "").split())[:420], message["sender"],
                 parse_due(verdict.get("due")), max(1, min(3, int(verdict.get("urgency") or 2))),
                 verdict["judged_by"], time.time()))
            made += cur.rowcount
    merge_repeats(db)
    # A conversation you have answered since is no longer waiting on you.
    db.execute("""UPDATE items SET status='done' WHERE status='open' AND kind='reply' AND EXISTS (
        SELECT 1 FROM chats c JOIN messages m ON m.source=items.source AND m.chat_id=items.chat_id AND m.msg_id=items.msg_id
        WHERE c.source=items.source AND c.chat_id=items.chat_id AND c.last_out_ts > m.ts)""")
    db.execute("UPDATE items SET status='open' WHERE status='snoozed' AND snooze_until < ?", (time.time(),))
    db.commit()
    store.bump(db, "sent_to_model", sent_to_model)
    return {"candidates": len(picked), "to_model": sent_to_model, "new_items": made}


# ---- try it: sort a few pasted messages, storing nothing ----

PLACES = {  # where the pasted messages are said to come from: source, kind, title, members, has the person written there
    "dm": ("telegram", "dm", "", 2, True),
    "group": ("telegram", "group", "A group chat", 300, True),
    "feed": ("discord", "announcement", "#announcements (followed)", 0, False),
    "channel": ("telegram", "channel", "A public channel", 50000, False),
}
TRIAL_LINES, TRIAL_CHARS = 12, 400
SPEAKER = re.compile(r"^([^:]{1,30}):\s+(\S.*)$")
TO_ME = re.compile(r"(^|\W)@(me|you)\b", re.I)


def trial(text: str, place: str) -> dict:
    """The same rules and the same prompt as a real wake, run on messages someone pasted. Nothing is written anywhere."""
    source, kind, title, members, written = PLACES.get(place, PLACES["dm"])
    now = time.time()
    rows, picked = [], []
    for line in [l.strip() for l in (text or "").splitlines() if l.strip()][:TRIAL_LINES]:
        line = line[:TRIAL_CHARS]
        found = SPEAKER.match(line)
        sender, said = (found.group(1).strip(), found.group(2)) if found else ("Someone", line)
        message = {"text": said, "sender": sender, "is_out": 0, "ts": now - 600,
                   "mentions_me": 1 if TO_ME.search(said) else 0, "reply_to_me": 0}
        chat = {"source": source, "kind": kind, "title": title or sender, "members": members, "muted": 0,
                "last_out_ts": now - 86400 if written else 0}
        why = flags(message, chat)
        row = {"sender": sender, "text": said, "stage": "rules", "kept": False, "kind": "", "title": "", "due_ts": None,
               "urgency": 0, "why": "The rules let it go: no mention of you, question to you, deadline, result or payout."}
        rows.append(row)
        if why:
            picked.append({"message": message, "chat": chat, "flags": why, "row": row})
    verdicts, judged = {}, "rules"
    if picked and model.available():
        lines = []
        for n, candidate in enumerate(picked, 1):
            lines.append(heading(n, candidate))
            lines.append(f"    MESSAGE, {candidate['message']['sender']}: {candidate['message']['text']}")
        today = datetime.now(timezone.utc).strftime("%A %d %B %Y, %H:%M")
        reply = model.ask_json(PROMPT.format(me="the person these messages were sent to (they did not give a name)",
                                             today=today, block="\n".join(lines)), max_tokens=1800)
        for entry in (reply or {}).get("items", []):
            try:
                verdicts[int(entry["n"])] = entry
            except (KeyError, TypeError, ValueError):
                continue
        judged = "model"
    for n, candidate in enumerate(picked, 1):
        verdict = verdicts.get(n)
        stage = "model"
        if verdict is None:
            verdict, stage = by_rules(candidate), "rules"
        try:
            urgency = max(1, min(3, int(verdict.get("urgency") or 2)))
        except (TypeError, ValueError):
            urgency = 2
        candidate["row"].update({
            "stage": stage, "kept": bool(verdict.get("needs_me")),
            "kind": verdict.get("kind") if verdict.get("kind") in KINDS else candidate["flags"][0],
            "title": str(verdict.get("title") or "")[:90], "why": str(verdict.get("why") or "")[:200],
            "due_ts": parse_due(verdict.get("due")), "urgency": urgency})
    return {"ok": True, "rows": rows, "read": len(rows), "to_model": len(picked) if judged == "model" else 0,
            "kept": sum(1 for r in rows if r["kept"]), "judged": judged, "now": now}
