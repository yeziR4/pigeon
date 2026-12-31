"""Your own Telegram account, through Telegram's official client API (Telethon).

This is the one credential that has to live on the Sprite: the client API is not HTTP, so it cannot go through the
connector gateway. The session file sits in the data folder, readable only by the sprite user.
"""
import asyncio
import json
import os
import time
from contextlib import contextmanager
from datetime import datetime, timezone

from . import config, store, voice

CRED = config.DATA / "telegram.json"
SESSION = str(config.DATA / "telegram")
LOCK = config.DATA / "telegram.lock"
FOREVER = 2 ** 31 - 1
# Telegram's own service accounts: login codes and security notices. Never read, never stored, never sent to a model.
SERVICE = {"777000", "42777"}


def creds():
    try:
        data = json.loads(CRED.read_text())
        return int(data["api_id"]), data["api_hash"]
    except (OSError, ValueError, KeyError):
        return None


@contextmanager
def locked(wait=90):
    """One Telegram job at a time: the session file does not like company."""
    deadline = time.time() + wait
    while True:
        try:
            handle = os.open(LOCK, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except FileExistsError:
            try:
                if time.time() - LOCK.stat().st_mtime > 600:
                    LOCK.unlink()
                    continue
            except OSError:
                pass
            if time.time() > deadline:
                raise TimeoutError("Telegram is busy with another job.")
            time.sleep(0.5)
    try:
        yield
    finally:
        os.close(handle)
        try:
            LOCK.unlink()
        except OSError:
            pass


def run(job) -> dict:
    """Run one async job with a connected client. Always returns a dict with ok."""
    found = creds()
    if not found:
        return {"ok": False, "note": "Telegram is not set up on this Sprite yet."}
    try:
        from telethon import TelegramClient
    except ImportError:
        return {"ok": False, "note": "The Telegram library is not installed."}

    async def main():
        client = TelegramClient(SESSION, *found)
        await client.connect()
        try:
            if not await client.is_user_authorized():
                return {"ok": False, "note": "Telegram login has expired. Run the login script again."}
            return await job(client)
        finally:
            await client.disconnect()

    try:
        with locked():
            return asyncio.run(main())
    except Exception as error:
        return {"ok": False, "note": f"Telegram: {type(error).__name__}: {error}"}


def kind_of(dialog):
    if dialog.is_user:
        return "bot" if getattr(dialog.entity, "bot", False) else "dm"
    return "group" if dialog.is_group else "channel"


def is_muted(dialog):
    until = getattr(getattr(dialog.dialog, "notify_settings", None), "mute_until", None)
    if isinstance(until, datetime):
        return until.astimezone(timezone.utc).timestamp() > time.time()
    return bool(until and until > time.time())


def pull(db):
    """Read what is new in every chat into the store."""
    async def job(client):
        from telethon import utils
        now = time.time()
        me = await client.get_me()
        store.put(db, "me", {"name": utils.get_display_name(me), "username": me.username, "id": me.id})
        first = not store.get(db, "tg_ready")
        cursors = store.get(db, "tg_cursors", {})
        skip = {str(me.id), str(config.settings().get("bot_user_id") or "")}
        new = chats = 0
        ears = voice.room(db)   # how many voice notes this wake may download; 0 with no Deepgram connector
        async for dialog in client.iter_dialogs(limit=150 if first else 500):
            if str(dialog.id) in skip or str(dialog.id) in SERVICE:
                continue
            if dialog.is_user and getattr(dialog.entity, "deleted", False):
                continue
            kind = kind_of(dialog)
            store.upsert_chat(db, "telegram", dialog.id, title=dialog.name or "(no name)", kind=kind,
                              unread=dialog.unread_count or 0, muted=int(is_muted(dialog)), archived=int(bool(dialog.archived)),
                              members=getattr(dialog.entity, "participants_count", 0) or 0)
            chats += 1
            top = dialog.message.id if dialog.message else 0
            seen = cursors.get(str(dialog.id), 0)
            if top <= seen:
                continue
            if first or str(dialog.id) not in cursors:
                # A chat this Sprite has not read before: only if it was active in the last two weeks, and only its tail.
                if dialog.date and now - dialog.date.timestamp() > 14 * 86400:
                    cursors[str(dialog.id)] = top
                    continue
                options = {"limit": 40 if kind == "group" else 25}
            else:
                options = {"min_id": seen, "limit": 150}
            async for message in client.iter_messages(dialog.entity, **options):
                text = message.message or ""
                sender = utils.get_display_name(message.sender) if message.sender else dialog.name
                if not text and getattr(message, "voice", None):
                    seconds = int(getattr(message.file, "duration", 0) or 0)
                    members = getattr(dialog.entity, "participants_count", 0) or 0
                    if ears > 0 and seconds <= voice.MAX_SECONDS and voice.wanted(kind, members):
                        try:
                            audio = await client.download_media(message, bytes)
                        except Exception:
                            audio = None
                        if audio:
                            # Not stored as a message yet: voice.hear() adds it, with its words, later in this wake.
                            voice.keep(db, {"source": "telegram", "chat_id": str(dialog.id), "msg_id": str(message.id),
                                            "sender": sender, "sender_id": message.sender_id, "ts": message.date.timestamp(),
                                            "is_out": bool(message.out), "mentions_me": bool(message.mentioned),
                                            "seconds": seconds, "mime": getattr(message.file, "mime_type", "") or "audio/ogg"}, audio)
                            ears -= 1
                            continue
                    text = voice.label(seconds)
                if not text and message.media:
                    text = "[" + type(message.media).__name__.replace("MessageMedia", "").lower() + "]"
                if not text:
                    continue
                if store.add_message(db, "telegram", dialog.id, message.id, sender, message.sender_id, text,
                                     message.date.timestamp(), is_out=bool(message.out), mentions_me=bool(message.mentioned)):
                    new += 1
            cursors[str(dialog.id)] = top
            db.commit()
        store.put(db, "tg_cursors", cursors)
        store.put(db, "tg_ready", True)
        store.bump(db, "read_total", new)
        return {"ok": True, "new": new, "chats": chats}
    return job


def fetch_voice(peer_id, when: float):
    """The voice note you just sent to a chat (your bot's, usually): the bot connector cannot download files, your account can."""
    async def job(client):
        try:
            peer = await client.get_input_entity(int(peer_id))
        except ValueError:
            await client.get_dialogs(limit=100)
            peer = await client.get_input_entity(int(peer_id))
        async for message in client.iter_messages(peer, limit=8):
            if message.out and getattr(message, "voice", None) and abs(message.date.timestamp() - when) < 300:
                audio = await client.download_media(message, bytes)
                return {"ok": bool(audio), "audio": audio, "mime": getattr(message.file, "mime_type", "") or "audio/ogg",
                        "seconds": int(getattr(message.file, "duration", 0) or 0)}
        return {"ok": False, "note": "I could not find that voice note."}
    return job


def send(chat_id, text, reply_to=None):
    async def job(client):
        await client.get_dialogs(limit=200)  # make sure the chat is known to this session
        await client.send_message(int(chat_id), text, reply_to=int(reply_to) if reply_to else None)
        return {"ok": True, "note": "Sent from your Telegram account."}
    return job


def send_file(chat_id, name: str, data: bytes, caption="", reply_to=None):
    """Send a file from your account, with the reply as its caption."""
    async def job(client):
        import io
        await client.get_dialogs(limit=200)
        handle = io.BytesIO(data)
        handle.name = name
        await client.send_file(int(chat_id), handle, caption=caption or None, force_document=True,
                               reply_to=int(reply_to) if reply_to else None)
        return {"ok": True, "note": f"Sent from your Telegram account with {name} attached."}
    return job


def title_of(dialog_filter):
    title = getattr(dialog_filter, "title", "")
    return getattr(title, "text", title) or ""


def set_chat(chat_id, changes: dict):
    """Apply mute / archive / folder changes to one chat. changes uses the store's field names."""
    async def job(client):
        from telethon import functions, types
        await client.get_dialogs(limit=500)
        peer = await client.get_input_entity(int(chat_id))
        if "muted" in changes:
            await client(functions.account.UpdateNotifySettingsRequest(
                peer=types.InputNotifyPeer(peer),
                settings=types.InputPeerNotifySettings(mute_until=FOREVER if changes["muted"] else 0)))
        if "archived" in changes:
            await client.edit_folder(peer, 1 if changes["archived"] else 0)
        if "folder" in changes or "_remove_from" in changes:
            reply = await client(functions.messages.GetDialogFiltersRequest())
            existing = [f for f in getattr(reply, "filters", reply) if hasattr(f, "include_peers")]
            same = lambda a, b: a.to_dict() == b.to_dict()
            leave = changes.get("_remove_from")
            if leave:
                for f in existing:
                    if title_of(f) == leave:
                        f.include_peers = [p for p in f.include_peers if not same(p, peer)]
                        await client(functions.messages.UpdateDialogFilterRequest(id=f.id, filter=f if f.include_peers else None))
            name = changes.get("folder")
            if name:
                target = next((f for f in existing if title_of(f) == name), None)
                if target is None:
                    new_id = max([f.id for f in existing] + [1]) + 1
                    try:
                        title = types.TextWithEntities(text=name, entities=[])
                        target = types.DialogFilter(id=new_id, title=title, pinned_peers=[], include_peers=[peer], exclude_peers=[])
                    except (AttributeError, TypeError):
                        target = types.DialogFilter(id=new_id, title=name, pinned_peers=[], include_peers=[peer], exclude_peers=[])
                elif not any(same(p, peer) for p in target.include_peers):
                    target.include_peers.append(peer)
                await client(functions.messages.UpdateDialogFilterRequest(id=target.id, filter=target))
        return {"ok": True}
    return job
