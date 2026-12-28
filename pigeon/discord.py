"""Discord, through the Sprites Discord connector: a bot that reads the servers it has been added to.

The useful trick for servers you do not run: make a private server of your own, and use Discord's "Follow" button on
other servers' announcement channels to pipe them into it. The bot reads them there. Each followed source becomes its
own pigeonhole.
"""
from datetime import datetime

from . import config, gateway, store

TEXT, ANNOUNCEMENT = 0, 5
CROSSPOST = 1 << 1


def when(stamp: str) -> float:
    return datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()


def body_of(message: dict) -> str:
    parts = [message.get("content") or ""]
    for embed in message.get("embeds") or []:
        parts += [embed.get("title") or "", embed.get("description") or ""]
    return "\n".join(p for p in parts if p).strip()


class Api:
    def __init__(self, connection):
        self.connection = connection
        self.prefix = "api/v10/"

    def get(self, path, **query):
        return gateway.call("discord", self.connection, self.prefix + path, query=query or None)

    def post(self, path, body):
        return gateway.call("discord", self.connection, self.prefix + path, "POST", body)


def api():
    connection = gateway.find("discord", config.settings()["discord_connection"])
    return Api(connection) if connection else None


def pull(db) -> dict:
    s = config.settings()
    discord = api()
    if not discord:
        return {"ok": False, "note": "No Discord connector this Sprite may use."}
    if not s["discord_guilds"]:
        return {"ok": False, "note": "No Discord server ids in settings yet."}
    my_id = str(s.get("discord_user_id") or "")
    cursors = store.get(db, "dc_cursors", {})
    new = chats = 0
    errors = []
    for guild_id in s["discord_guilds"]:
        try:
            guild = discord.get(f"guilds/{guild_id}")
            channels = discord.get(f"guilds/{guild_id}/channels")
        except gateway.GatewayError as error:
            errors.append(f"server {guild_id}: {error}")
            continue
        for channel in channels:
            if channel.get("type") not in (TEXT, ANNOUNCEMENT):
                continue
            seen = cursors.get(channel["id"])
            try:
                messages = discord.get(f"channels/{channel['id']}/messages", **({"after": seen, "limit": 100} if seen else {"limit": 30}))
            except gateway.GatewayError as error:
                if error.status not in (403, 404):
                    errors.append(f"#{channel.get('name')}: {error}")
                continue
            for message in sorted(messages, key=lambda m: int(m["id"])):
                author = message.get("author") or {}
                followed = bool(message.get("flags", 0) & CROSSPOST) or bool(message.get("webhook_id") and message.get("message_reference"))
                if followed:
                    chat_id, title, kind = f"{channel['id']}:{author.get('id')}", author.get("username") or channel["name"], "announcement"
                else:
                    chat_id, title = channel["id"], f"{guild.get('name')} #{channel['name']}"
                    kind = "announcement" if channel["type"] == ANNOUNCEMENT else "group"
                text = body_of(message)
                if not text:
                    continue
                store.upsert_chat(db, "discord", chat_id, title=title, kind=kind)
                mentioned = bool(my_id) and any(str(u.get("id")) == my_id for u in message.get("mentions") or [])
                if store.add_message(db, "discord", chat_id, message["id"], author.get("global_name") or author.get("username"),
                                     author.get("id"), text, when(message["timestamp"]),
                                     is_out=bool(my_id) and str(author.get("id")) == my_id, mentions_me=mentioned):
                    new += 1
                cursors[channel["id"]] = message["id"]
            chats += 1
        db.commit()
    store.put(db, "dc_cursors", cursors)
    store.bump(db, "read_total", new)
    return {"ok": not errors or new > 0, "new": new, "chats": chats, "note": "; ".join(errors[:3])}


def say(chat_id: str, text: str, reply_to=None) -> dict:
    """Post as the bot. Followed announcement feeds cannot be answered: they are one-way."""
    if ":" in chat_id:
        return {"ok": False, "note": "This is a followed announcement feed. Answer in the original server."}
    discord = api()
    if not discord:
        return {"ok": False, "note": "No Discord connector."}
    body = {"content": text[:1900]}
    if reply_to:
        body["message_reference"] = {"message_id": str(reply_to)}
    try:
        discord.post(f"channels/{chat_id}/messages", body)
    except gateway.GatewayError as error:
        return {"ok": False, "note": str(error)}
    return {"ok": True, "note": "Posted by your bot (Discord does not let a program post as you)."}
