"""The Telegram bot that brings you the list and takes your taps.

It talks to Telegram's Bot API through a custom connector, so the bot token is in the gateway and not on the Sprite.
The bot answers one person only: whoever paired it with the key from the setup step.
"""
import html
import time

import json
import re
import secrets

from . import box, config, gateway, memory, store, voice

ICON = {"reply": "✉️", "mention": "📣", "deadline": "⏳", "result": "🏁", "money": "💰"}


def call(method, **params):
    s = config.settings()
    connection = s["bot_connection"] or gateway.find("custom_api", host_hint="telegram")
    if not connection:
        raise gateway.GatewayError(0, "no bot connector")
    reply = gateway.call(s["bot_provider"], connection, s.get("bot_path_prefix", "") + method, "POST", params, timeout=30)
    if isinstance(reply, dict) and reply.get("ok") is False:
        raise gateway.GatewayError(400, reply.get("description"))
    return reply.get("result") if isinstance(reply, dict) else reply


def ready() -> bool:
    return bool(config.settings()["bot_chat_id"])


def say(text, buttons=None, chat_id=None):
    params = {"chat_id": chat_id or config.settings()["bot_chat_id"], "text": text, "parse_mode": "HTML",
              "disable_web_page_preview": True}
    if buttons:
        params["reply_markup"] = {"inline_keyboard": buttons}
    return call("sendMessage", **params)


def say_aloud(audio: bytes, caption="", chat_id=None):
    """Send a voice message. Telegram wants a file upload for this, so the request is a form, not JSON."""
    s = config.settings()
    connection = s["bot_connection"] or gateway.find("custom_api", host_hint="telegram")
    if not connection:
        raise gateway.GatewayError(0, "no bot connector")
    edge = "pigeon" + secrets.token_hex(12)
    parts = []
    for name, value in (("chat_id", str(chat_id or s["bot_chat_id"])), ("caption", caption[:1000])):
        if value:
            parts.append(f'--{edge}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
    parts.append(f'--{edge}\r\nContent-Disposition: form-data; name="voice"; filename="pigeon.mp3"\r\n'
                 f'Content-Type: audio/mpeg\r\n\r\n'.encode() + audio + f"\r\n--{edge}--\r\n".encode())
    reply = gateway.call(s["bot_provider"], connection, s.get("bot_path_prefix", "") + "sendVoice", "POST", data=b"".join(parts),
                         headers={"Content-Type": f"multipart/form-data; boundary={edge}"}, timeout=60)
    if isinstance(reply, dict) and reply.get("ok") is False:
        raise gateway.GatewayError(400, reply.get("description"))
    return reply.get("result") if isinstance(reply, dict) else reply


def due_words(ts):
    hours = (ts - time.time()) / 3600
    if hours < 0:
        return "overdue"
    return f"due in {hours:.0f} h" if hours < 48 else f"due in {hours / 24:.0f} days"


def card(item) -> str:
    e = html.escape
    due = f" · <b>{due_words(item['due_ts'])}</b>" if item.get("due_ts") else ""
    return (f"{ICON.get(item['kind'], '•')} <b>{e(item['title'])}</b>\n"
            f"<i>{e(item.get('chat_title') or '')}</i>{due}\n{e(item['why'] or '')}\n\n“{e((item['quote'] or '')[:300])}”")


def keys(item):
    rows = [[{"text": "Done", "callback_data": f"d:{item['id']}"}, {"text": "Tomorrow", "callback_data": f"s:{item['id']}"},
             {"text": "Not for me", "callback_data": f"x:{item['id']}"}]]
    if item["source"] == "telegram" and item["kind"] in ("reply", "mention", "money"):
        rows.insert(0, [{"text": "Draft a reply", "callback_data": f"r:{item['id']}"}])
    if item["source"] == "telegram" and box.available() and box.wants_file(item.get("quote") or ""):
        rows.insert(0, [{"text": "Find the file in Box", "callback_data": f"b:{item['id']}"}])
    return rows


def ask(db, question):
    """Answer a question from memory, with where it came from."""
    outcome = memory.answer(db, question)
    if not outcome.get("ok"):
        return say(html.escape(outcome.get("note") or "No answer."))
    lines = [html.escape(outcome["answer"])]
    for source in outcome.get("sources", [])[:4]:
        day = time.strftime("%d %b", time.gmtime(source.get("ts") or 0))
        lines.append(f"<i>[{source['n']}] {html.escape(str(source.get('chat') or ''))} · {html.escape(str(source.get('sender') or ''))} · {day}</i>")
    return say("\n".join(lines))


WANTS_BRIEF = re.compile(r"\b(what needs me|needs? my attention|brief|what('s| is) (new|open|on my list|waiting)|anything (new|for me)|my list)\b", re.I)


def brief(db, chat_id=None) -> bool:
    """Read the open list out loud. Falls back to text when there is no voice connector."""
    items = open_items(db)
    me = (store.get(db, "me", {}) or {}).get("name") or ""
    text = voice.brief_text(items, me)
    if not voice.available():
        say(html.escape(text) + "\n\n<i>Add a Deepgram connector and I will say this out loud.</i>", chat_id=chat_id)
        return False
    say_aloud(voice.speak(text), f"{len(items)} open. /list shows the cards." if items else "Nothing needs you.", chat_id=chat_id)
    return True


def daily_brief(db):
    """Once a day, at the first wake after the hour you chose (setting brief_hour, UTC), if anything is open."""
    hour = config.settings().get("brief_hour", "")
    if hour in ("", None) or not ready() or not voice.available():
        return
    now = time.gmtime()
    today = time.strftime("%Y-%m-%d", now)
    if now.tm_hour < int(hour) or store.get(db, "brief_day") == today:
        return
    store.put(db, "brief_day", today)
    if open_items(db):
        brief(db)


def heard(db, message):
    """You sent the bot a voice note. Hear it, then answer it: out loud, and in writing with the sources."""
    if not voice.available():
        return say("I cannot hear voice notes yet: this Sprite has no Deepgram connector.")
    from . import tg
    s = config.settings()
    peer = s.get("bot_user_id") or (call("getMe") or {}).get("id")
    got = tg.run(tg.fetch_voice(peer, float(message.get("date") or time.time())))
    if not got.get("ok"):
        return say(html.escape(got.get("note") or "I could not fetch that voice note."))
    words = voice.transcribe(got["audio"], got.get("mime") or "audio/ogg")["text"]
    if not words:
        return say("I could not make out any words in that.")
    say(f"I heard: <i>{html.escape(words)}</i>")
    if WANTS_BRIEF.search(words):
        return brief(db)
    outcome = memory.answer(db, words)
    if not outcome.get("ok"):
        return say(html.escape(outcome.get("note") or "No answer."))
    lines = []
    for source in outcome.get("sources", [])[:4]:
        day = time.strftime("%d %b", time.gmtime(source.get("ts") or 0))
        lines.append(f"[{source['n']}] {source.get('chat') or ''} · {source.get('sender') or ''} · {day}")
    aloud = re.sub(r"\s*\[\d+\]", "", outcome["answer"])
    say_aloud(voice.speak(aloud), (outcome["answer"] + "\n\n" + "\n".join(lines))[:1000])


def open_items(db, only_new=False):
    return store.rows(db, f"""SELECT i.*, c.title AS chat_title FROM items i LEFT JOIN chats c ON c.source=i.source AND c.chat_id=i.chat_id
        WHERE i.status='open' {'AND i.notified=0' if only_new else ''} ORDER BY i.urgency DESC, COALESCE(i.due_ts, 9e18) LIMIT 12""")


def deliver(db, everything=False) -> int:
    """Send what is new. Returns how many cards went out."""
    if not ready():
        return 0
    fresh = open_items(db, only_new=not everything)
    for item in fresh[:6]:
        say(card(item), keys(item))
    if len(fresh) > 6:
        say(f"…and {len(fresh) - 6} more on the screen. Send /open for a link.")
    db.execute("UPDATE items SET notified=1 WHERE status='open'")
    db.commit()
    return len(fresh)


def handle_update(update: dict, live=True):
    """One incoming update: a webhook call in the web process (live), or one fetched during a wake."""
    db = store.connect()
    try:
        s = config.settings()
        owner = str(s["bot_chat_id"] or "")
        me = str((store.get(db, "me", {}) or {}).get("id") or "")
        message = update.get("message")
        query = update.get("callback_query")
        if message:
            chat = str(message["chat"]["id"])
            text = (message.get("text") or "").strip()
            if text.startswith("/start"):
                key = text[6:].strip()
                # The owner is whoever holds the pairing key, or the Telegram account this Sprite is logged in to.
                if not owner and ((key and key == s["login_key"]) or (me and chat == me)):
                    config.save_settings(bot_chat_id=chat)
                    say("Paired. I'll bring you only what needs you. /now sorts right away, /list shows what is open, /brief reads it to you, /open gives you the screen. Or just ask me something about your chats, in writing or as a voice note.", chat_id=chat)
                    if not deliver(db, everything=True):
                        say("Nothing needs you right now.", chat_id=chat)
                elif not owner:
                    # Not the account this Sprite reads. Keep the request so the owner can confirm it; never pair on its own.
                    who = message.get("from") or {}
                    store.put(db, "pair_request", {"chat": chat, "name": who.get("first_name") or "", "username": who.get("username") or "", "at": time.time()})
                    say("I don't know this account yet. Your pairing request is saved and waits for the owner to confirm it.", chat_id=chat)
                elif chat != owner:
                    say("This pigeon already has an owner.", chat_id=chat)
                return
            if chat != owner:
                if not owner:
                    who = message.get("from") or {}
                    store.put(db, "pair_request", {"chat": chat, "name": who.get("first_name") or "", "username": who.get("username") or "", "at": time.time()})
                return
            if message.get("voice"):
                heard(db, message)
            elif text == "/brief":
                brief(db)
            elif text == "/logbook":
                if config.DEMO or not box.connection():
                    say("I keep a logbook page a day in Box once this Sprite has a Box connector.")
                else:
                    outcome = box.file_page(db, time.strftime("%Y-%m-%d", time.gmtime()))
                    say(f"Filed today's page in your Box: <b>{html.escape(outcome['path'])}</b>")
            elif text == "/now":
                if live:
                    from . import server
                    say("On it." if server.start_sync("you asked the bot") else "Already sorting.")
                else:
                    say("Sorting now.")
            elif text == "/list":
                if not deliver(db, everything=True):
                    say("Nothing needs you.")
            elif text == "/open":
                url = s["public_url"].rstrip("/")
                say(f"{url}/login?k={s['login_key']}" if url else "No public address is set for this Sprite yet.")
            elif text.startswith("/ask"):
                ask(db, text[4:]) if text[4:].strip() else say("Ask me anything about your chats, for example: /ask when does the migration close?")
            elif text and not text.startswith("/"):
                ask(db, text)
            return
        if query:
            if str(query["message"]["chat"]["id"]) != owner:
                return
            verb, _, raw = (query.get("data") or "").partition(":")
            pick = None
            if verb == "f":   # f:<item>:<which of the files found>
                raw, _, pick = raw.partition(":")
            if verb in ("wa", "wn"):
                from . import auth
                call("answerCallbackQuery", callback_query_id=query["id"], text=auth.decide(db, verb == "wa", raw)[:190])
                return
            rows = store.rows(db, "SELECT i.*, c.title AS chat_title FROM items i LEFT JOIN chats c ON c.source=i.source AND c.chat_id=i.chat_id WHERE i.id=?", int(raw or 0))
            note = "Gone."
            if rows:
                item = rows[0]
                if verb == "d":
                    db.execute("UPDATE items SET status='done' WHERE id=?", (item["id"],))
                    memory.learn(db, item, "done")
                    note = "Done."
                elif verb == "x":
                    db.execute("UPDATE items SET status='dismissed' WHERE id=?", (item["id"],))
                    memory.learn(db, item, "dismiss")
                    note = "Noted. Fewer like this."
                elif verb == "s":
                    db.execute("UPDATE items SET status='snoozed', snooze_until=? WHERE id=?", (time.time() + 86400, item["id"]))
                    memory.learn(db, item, "snooze")
                    note = "Back tomorrow."
                elif verb == "r":
                    from . import reply
                    text = reply.draft(db, item)
                    db.execute("UPDATE items SET draft=? WHERE id=?", (text, item["id"]))
                    say(f"Draft for <b>{html.escape(item.get('chat_title') or '')}</b>:\n\n{html.escape(text)}",
                        [[{"text": "Send as me", "callback_data": f"y:{item['id']}"}, {"text": "Discard", "callback_data": f"n:{item['id']}"}]])
                    note = "Draft below."
                elif verb == "b":
                    words = box.query_for(item["quote"] or item["title"])
                    files = box.search(words)
                    store.put(db, f"box_found:{item['id']}", files)
                    if files:
                        size = lambda n: f"{n / 1048576:.1f} MB" if n >= 1048576 else f"{max(1, n // 1024)} KB"
                        say(f"In your Box for “{html.escape(words)}”. Pick one and I will draft the reply with it attached:",
                            [[{"text": f"{f['name'][:40]} · {size(f['size'])}", "callback_data": f"f:{item['id']}:{n}"}] for n, f in enumerate(files)])
                        note = "Found some."
                    else:
                        note = f"Nothing in Box for “{words}”."[:190]
                elif verb == "f":
                    files = store.get(db, f"box_found:{item['id']}", [])
                    chosen = files[int(pick)] if (pick or "").isdigit() and int(pick) < len(files) else None
                    if chosen:
                        from . import reply
                        text = item["draft"] or reply.draft(db, item)
                        db.execute("UPDATE items SET attach=?, draft=? WHERE id=?",
                                   (json.dumps({"id": chosen["id"], "name": chosen["name"], "size": chosen["size"]}), text, item["id"]))
                        say(f"Draft for <b>{html.escape(item.get('chat_title') or '')}</b>, with <b>{html.escape(chosen['name'])}</b> attached:\n\n{html.escape(text)}",
                            [[{"text": "Send as me, with the file", "callback_data": f"y:{item['id']}"}, {"text": "Discard", "callback_data": f"n:{item['id']}"}]])
                        note = "Draft below."
                    else:
                        note = "That list has expired. Tap Find the file in Box again."
                elif verb == "y" and item["draft"]:
                    from . import reply
                    outcome = reply.send(db, item, item["draft"])
                    if outcome.get("ok"):
                        db.execute("UPDATE items SET status='sent' WHERE id=?", (item["id"],))
                        memory.learn(db, item, "sent")
                    note = outcome.get("note") or ("Sent." if outcome.get("ok") else "Not sent.")
                elif verb == "n":
                    db.execute("UPDATE items SET draft='', attach='' WHERE id=?", (item["id"],))
                    note = "Discarded."
                db.commit()
            call("answerCallbackQuery", callback_query_id=query["id"], text=note[:190])
    except Exception as error:
        store.note(db, "error", f"Bot: {type(error).__name__}: {error}")
    finally:
        db.close()


def poll(db) -> int:
    """With no public address there is no webhook, so each wake collects the taps and commands that piled up."""
    if config.settings().get("bot_webhook"):
        return 0
    after = store.get(db, "bot_offset", 0)
    updates = call("getUpdates", offset=after, timeout=0, allowed_updates=["message", "callback_query"]) or []
    for update in updates:
        after = max(after, update["update_id"] + 1)
        handle_update(update, live=False)
    store.put(db, "bot_offset", after)
    return len(updates)


def set_webhook() -> dict:
    s = config.settings()
    if not s["public_url"]:
        return {"ok": False, "note": "Set public_url first."}
    me = call("getMe")
    config.save_settings(bot_user_id=me.get("id"), bot_username=me.get("username"))
    call("setWebhook", url=s["public_url"].rstrip("/") + "/tg/webhook", secret_token=s["webhook_secret"],
         allowed_updates=["message", "callback_query"])
    config.save_settings(bot_webhook=True)
    return {"ok": True, "bot": me.get("username")}
