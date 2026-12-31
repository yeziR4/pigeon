"""Drafting and sending replies, and catching up on one chat. Nothing is sent without a click."""
import json
import time

from . import model, store

DRAFT = """Write the reply {me} should send to the last message below. Sound like {me} does in their own earlier \
messages here (marked ME): same language, same register, same length. Two sentences at most unless the question needs more. \
Do not promise anything the conversation does not support; if a fact is missing, say what you will check. \
No greeting line, no sign-off, no quotation marks. Reply text only.

Chat: {chat}
{thread}"""

CATCH_UP = """Summarise this chat for someone who has not read it, in at most two plain sentences. Say what was decided \
or announced. If nothing matters, say so in five words. No preamble.

Chat: {chat}
{thread}"""


def thread(db, source, chat_id, limit=14, clip=400):
    rows = store.rows(db, "SELECT sender, text, is_out FROM messages WHERE source=? AND chat_id=? ORDER BY ts DESC LIMIT ?",
                      source, chat_id, limit)
    return "\n".join(f"{'ME' if r['is_out'] else (r['sender'] or '?')}: {(r['text'] or '')[:clip]}" for r in reversed(rows))


def draft(db, item) -> str:
    me = (store.get(db, "me", {}) or {}).get("name") or "the owner"
    chat = store.rows(db, "SELECT title FROM chats WHERE source=? AND chat_id=?", item["source"], item["chat_id"])
    try:
        text = model.ask(DRAFT.format(me=me, chat=chat[0]["title"] if chat else "", thread=thread(db, item["source"], item["chat_id"])),
                         max_tokens=300)
    except model.ModelError as error:
        return f"(No draft: {error})"
    store.bump(db, "sent_to_model")
    return text.strip().strip('"')


def attachment(item) -> dict:
    try:
        found = json.loads(item["attach"] or "null") if "attach" in item.keys() else None
    except (ValueError, TypeError):
        found = None
    return found if isinstance(found, dict) and found.get("id") else {}


def send(db, item, text) -> dict:
    if item["source"] == "telegram":
        from . import tg
        chat = store.rows(db, "SELECT kind FROM chats WHERE source='telegram' AND chat_id=?", item["chat_id"])
        in_group = bool(chat) and chat[0]["kind"] == "group"
        attached = attachment(item)
        if attached:
            # The file comes out of Box only now, on your tap, and goes straight into the chat.
            from . import box, gateway
            try:
                got = box.fetch(attached["id"])
            except gateway.GatewayError as error:
                return {"ok": False, "note": f"Could not get {attached.get('name') or 'the file'} from Box ({error.status}). Nothing was sent."}
            outcome = tg.run(tg.send_file(item["chat_id"], got["name"], got["data"], text, item["msg_id"] if in_group else None))
            text = f"{text} [sent with {got['name']}]"
        else:
            outcome = tg.run(tg.send(item["chat_id"], text, item["msg_id"] if in_group else None))
        if outcome.get("ok"):
            store.add_message(db, "telegram", item["chat_id"], f"out-{int(time.time())}", None, None, text, time.time(), is_out=True)
            db.commit()
        return outcome
    from . import discord
    return discord.say(item["chat_id"], text, item["msg_id"])


def catch_up(db, source, chat_id) -> dict:
    chat = store.rows(db, "SELECT title FROM chats WHERE source=? AND chat_id=?", source, chat_id)
    if not chat:
        return {"ok": False, "note": "No such chat."}
    try:
        text = model.ask(CATCH_UP.format(chat=chat[0]["title"], thread=thread(db, source, chat_id, 60, 300)), max_tokens=160)
    except model.ModelError as error:
        return {"ok": False, "note": str(error)}
    store.upsert_chat(db, source, chat_id, summary=text.strip(), summary_ts=time.time())
    store.bump(db, "sent_to_model")
    db.commit()
    return {"ok": True, "summary": text.strip()}
