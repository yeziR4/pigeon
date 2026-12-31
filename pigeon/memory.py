"""Pigeon's long memory, kept in Pinecone through the connector gateway.

Two document indexes, because Pinecone embeds every document of an index that has an embedded field:

  words     every message worth keeping, found by its words (full-text search, stemmed). Costs no embedding.
  meaning   the longer, organiser-style messages, found by what they mean (hosted embedding), on the shelf
            "messages"; and on the shelf "taste" every call you made on a card: Done, Tomorrow, Replied,
            Not for me. Before the judge reads a new message, Pigeon looks up your most similar past calls
            and hands them over as precedent. Your taps are the training data; there is no other profile of you.

A question searches both indexes and the two rankings are fused here (reciprocal rank fusion).

The Sprite holds no Pinecone key. It names the index in the gateway path and the gateway does the rest.
"""
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from . import config, gateway, model, store

VERSION = {"X-Pinecone-Api-Version": "2026-10"}
SHELF = "demo-" if config.DEMO else ""
BATCH = 96  # Pinecone's limit per request when a field is embedded on write

CALLS = {
    "done": "DONE (it mattered to them)",
    "sent": "REPLIED (it mattered to them)",
    "snooze": "KEPT FOR LATER (it mattered to them)",
    "dismiss": "NOT FOR ME (noise to them)",
}


def setting(name, default):
    value = config.settings().get(name)
    return default if value in (None, "") else value


def connection() -> str:
    return gateway.find("pinecone", config.settings().get("memory_connection", ""))


def available() -> bool:
    return bool(connection())


TEXT = {"type": "string", "full_text_search": {"language": "en", "stemming": True, "stop_words": True}}


def indexes() -> dict:
    return {"words": setting("memory_words_index", "pigeon-words"), "meaning": setting("memory_index", "pigeon-inbox")}


def schemas() -> dict:
    return {"words": {"text": TEXT},
            "meaning": {"text": TEXT, "gist": {"type": "string", "embed": {"model": setting("memory_embed_model", "multilingual-e5-large")}}}}


def call(path, method="GET", body=None, timeout=40):
    found = connection()
    if not found:
        raise gateway.GatewayError(0, "no Pinecone connector")
    for attempt in range(3):
        try:
            return gateway.call("pinecone", found, path, method, body, headers=VERSION, timeout=timeout)
        except gateway.GatewayError as error:
            # The gateway sometimes cannot reach Pinecone right after the Sprite wakes; writes are keyed, so a repeat is safe.
            if error.status not in (502, 503, 504) or attempt == 2:
                raise
            time.sleep(1.5 * (attempt + 1))


def shelf(which, name, verb, body):
    return call(f"indexes/{indexes()[which]}/namespaces/{SHELF}{name}/documents/{verb}", "POST", body)


def ensure(db) -> bool:
    """Make sure both indexes exist and are ready. Creates them on first use."""
    if not available():
        return False
    names = indexes()
    if store.get(db, "memory_ready") == names:
        return True
    for which, name in names.items():
        try:
            info = call(f"indexes/{name}")
        except gateway.GatewayError as error:
            if error.status != 404:
                raise
            info = call("indexes", "POST", {
                "name": name, "deployment": {"deployment_type": "managed", "cloud": "aws", "region": "us-east-1"},
                "schema": {"fields": schemas()[which]}}) or {}
            store.note(db, "sync", f"Built its memory: Pinecone index “{name}”.")
        for _ in range(20):
            if (info.get("status") or {}).get("ready"):
                break
            time.sleep(3)
            info = call(f"indexes/{name}") or {}
        else:
            return False
    store.put(db, "memory_ready", names)
    return True


# ---- shelf one: messages ----

def worth_keeping(text: str) -> bool:
    return len(text) >= 20 and not (text.startswith("[") and text.endswith("]"))


def remember(db, limit=960) -> dict:
    """File what was read since last time. Capped per wake and per day, so a noisy inbox cannot empty the plan."""
    if not ensure(db):
        return {"kept": 0}
    day = time.strftime("%Y-%m-%d", time.gmtime())
    used = store.get(db, "memory_day", {})
    if used.get("day") != day:
        used = {"day": day, "docs": 0, "gists": 0}
    room = min(limit, int(setting("memory_daily_cap", 12000)) - used["docs"])
    gist_cap = int(setting("memory_embed_cap", 600))
    cursor = store.get(db, "memory_cursor", 0)
    rows = store.rows(db, """SELECT m.*, c.title AS chat_title, c.kind AS chat_kind FROM messages m
        JOIN chats c ON c.source=m.source AND c.chat_id=m.chat_id WHERE m.id>? ORDER BY m.id LIMIT 4000""", cursor)
    docs, seen, last = [], set(), cursor
    for row in rows:
        if len(docs) >= room:
            break
        last = row["id"]
        text = (row["text"] or "").strip()
        if not worth_keeping(text):
            continue
        mark = (row["chat_id"], re.sub(r"\W+", "", text.lower())[:160])
        if mark in seen:
            continue
        seen.add(mark)
        doc = {"_id": f"{row['source']}:{row['chat_id']}:{row['msg_id']}", "text": text[:6000],
               "chat": row["chat_title"] or "", "chat_id": row["chat_id"], "source": row["source"], "kind": row["chat_kind"] or "",
               "sender": row["sender"] or "", "ts": int(row["ts"]), "mine": bool(row["is_out"])}
        # The sample inbox is small and its messages short, so there every real sentence is searchable by meaning.
        if len(text) >= (40 if config.DEMO else 160) and used["gists"] < gist_cap:
            doc["gist"] = text[:1500]
            used["gists"] += 1
        docs.append(doc)
    plain = [{k: v for k, v in doc.items() if k != "gist"} for doc in docs]
    for start in range(0, len(plain), 400):
        shelf("words", "messages", "upsert", {"documents": plain[start:start + 400]})
    deep = [doc for doc in docs if "gist" in doc]
    for start in range(0, len(deep), BATCH):
        shelf("meaning", "messages", "upsert", {"documents": deep[start:start + BATCH]})
    used["docs"] += len(docs)
    store.put(db, "memory_cursor", last)
    store.put(db, "memory_day", used)
    store.bump(db, "memory_kept", len(docs))
    return {"kept": len(docs)}


def search(question: str, top_k=12) -> list:
    """Words in one index, meaning in the other, fused by rank. Either side may fail without sinking the other."""
    words = " ".join(re.findall(r"[\w$#@'-]+", question))[:300]
    fields = ["text", "chat", "sender", "ts", "source", "kind"]
    asks = [("words", {"score_by": [{"type": "text", "fields": ["text"], "query": words}]}),
            ("meaning", {"score_by": [{"type": "embed", "fields": ["gist"], "query": question[:500]}]})]

    def one(ask):
        which, body = ask
        try:
            return (shelf(which, "messages", "search", {**body, "top_k": top_k * 3, "include_fields": fields}) or {}).get("matches", [])
        except gateway.GatewayError:
            return None
    with ThreadPoolExecutor(max_workers=2) as pool:
        rankings = list(pool.map(one, asks))
    if all(r is None for r in rankings):
        raise gateway.GatewayError(0, "neither index answered")
    score, found = {}, {}
    for ranking in rankings:
        for place, hit in enumerate(ranking or []):
            score[hit["_id"]] = score.get(hit["_id"], 0) + 1 / (60 + place)
            found.setdefault(hit["_id"], hit)
    best, said = [], set()
    for ident in sorted(score, key=score.get, reverse=True):
        mark = re.sub(r"\W+", "", (found[ident].get("text") or "").lower())[:120]  # the same notice reposted is one result
        if mark in said:
            continue
        said.add(mark)
        best.append(found[ident])
    return best[:top_k]


ASK = """You answer one person's question using only excerpts from their own Telegram and Discord history.
Answer in at most four short sentences of plain text. After each fact give the excerpt number in square brackets.
Dates: say them in full (for example 30 Dec 2026, 12:00 UTC). Now is {today} (UTC).
If the excerpts do not answer the question, say so plainly and mention the closest thing they do say.
Posts in token and airdrop groups are often bait: report what was said and where, never tell the person to click or claim.

QUESTION: {question}

EXCERPTS
{block}"""


def answer(db, question: str) -> dict:
    question = (question or "").strip()[:400]
    if not question:
        return {"ok": False, "note": "Ask something."}
    if not available():
        return {"ok": False, "note": "Memory is not connected: add the Pinecone connector for this Sprite."}
    try:
        if not ensure(db):
            return {"ok": False, "note": "Memory is still being built. Try again in a minute."}
        hits = search(question)
    except gateway.GatewayError as error:
        return {"ok": False, "note": f"Memory did not answer: {str(error)[:160]}"}
    if not hits:
        return {"ok": True, "answer": "Nothing I have read matches that.", "sources": []}
    lines, sources = [], []
    for n, hit in enumerate(hits, 1):
        when = datetime.fromtimestamp(hit.get("ts") or 0, timezone.utc).strftime("%d %b %Y %H:%M")
        lines.append(f"[{n}] {hit.get('source')} / {hit.get('chat')} / {hit.get('sender')}, {when} UTC: {(hit.get('text') or '')[:700]}")
        sources.append({"n": n, "chat": hit.get("chat"), "sender": hit.get("sender"), "ts": hit.get("ts"), "source": hit.get("source"),
                        "text": (hit.get("text") or "")[:240]})
    today = datetime.now(timezone.utc).strftime("%A %d %B %Y, %H:%M")
    try:
        text = model.ask(ASK.format(today=today, question=question, block="\n".join(lines)), max_tokens=700).strip()
    except model.ModelError as error:
        return {"ok": False, "note": f"Found {len(hits)} messages, but the model did not answer ({str(error)[:100]}).", "sources": sources}
    cited = {int(n) for n in re.findall(r"\[(\d+)\]", text)}
    return {"ok": True, "answer": text, "sources": [s for s in sources if s["n"] in cited] or sources[:3]}


# ---- shelf two: taste ----

def learn(db, item: dict, verdict: str):
    """Store one of your calls. Runs in the background: a tap must never wait on it."""
    if config.DEMO or verdict not in CALLS or not available():
        return

    def work():
        mine = store.connect()
        try:
            if not ensure(mine):
                return
            gist = (item.get("quote") or item.get("title") or "")[:1500]
            shelf("meaning", "taste", "upsert", {"documents": [{
                "_id": f"call:{item['source']}:{item['chat_id']}:{item['msg_id']}", "gist": gist, "text": gist,
                "call": verdict, "title": item.get("title") or "", "chat": item.get("chat_title") or "",
                "kind": item.get("kind") or "", "ts": int(time.time())}]})
            store.bump(mine, "memory_calls", 1)
        except Exception as error:
            store.note(mine, "error", f"Could not store that call in memory: {str(error)[:140]}")
        finally:
            mine.close()
    threading.Thread(target=work, daemon=True).start()


def recall(text: str, top_k=3) -> list:
    reply = shelf("meaning", "taste", "search", {"score_by": [{"type": "embed", "fields": ["gist"], "query": text[:600]}],
                                      "top_k": top_k, "include_fields": ["call", "title", "chat"]})
    # Measured on real chats with multilingual-e5-large: the same notice reposted scores about 0.95, the same kind of
    # notice from another group about 0.85, unrelated posts 0.78 to 0.80.
    floor = float(setting("memory_floor", 0.83))
    return [m for m in (reply or {}).get("matches", []) if (m.get("_score") or 0) >= floor and m.get("call") in CALLS]


def precedents(db, texts: list) -> list:
    """For each text, your past calls on similar messages. Empty lists when there is nothing to go on."""
    if not texts or not available() or not store.get(db, "memory_calls", 0):
        return [[] for _ in texts]

    def one(text):
        try:
            return recall(text)
        except Exception:
            return []
    with ThreadPoolExecutor(max_workers=5) as pool:
        return list(pool.map(one, texts))


def stats(db) -> dict:
    return {"on": available(), "kept": store.get(db, "memory_kept", 0), "calls": store.get(db, "memory_calls", 0)}
