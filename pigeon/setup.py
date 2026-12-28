"""Setup helper, run on the Sprite.
    python -m pigeon.setup status            what is connected
    python -m pigeon.setup key               the pairing key and sign-in link
    python -m pigeon.setup set name=value    change a setting (discord_guilds takes comma-separated ids)
    python -m pigeon.setup webhook           point the Telegram bot at this Sprite
    python -m pigeon.setup telegram          log in to your Telegram account (asks for the code; nothing is echoed back)
"""
import getpass
import json
import sys

from . import bot, config, gateway, model, store, tg


def status():
    s = config.settings()
    listing = gateway.listing(fresh=True)
    print("connectors this Sprite may use:", ", ".join(f"{c.get('provider')} ({c.get('display_name')})" for c in listing["connections"]) or "none")
    for c in listing["restricted"]:
        print("  blocked:", c.get("provider"), "-", c.get("access_reason"))
    print("model:", model.describe())
    print("telegram account:", "logged in" if tg.creds() and store.get(store.connect(), "tg_ready") else ("credentials saved" if tg.creds() else "not set up"))
    print("discord servers:", s["discord_guilds"] or "none set")
    print("bot paired:", bool(s["bot_chat_id"]), "| public address:", s["public_url"] or "not set")


def telegram():
    from telethon.sync import TelegramClient
    found = tg.creds()
    if not found:
        api_id = input("api_id from my.telegram.org: ").strip()
        api_hash = getpass.getpass("api_hash (hidden): ").strip()
        tg.CRED.write_text(json.dumps({"api_id": int(api_id), "api_hash": api_hash}))
        tg.CRED.chmod(0o600)
        found = tg.creds()
    client = TelegramClient(tg.SESSION, *found)
    client.start(phone=lambda: input("Phone number with country code: ").strip(),
                 password=lambda: getpass.getpass("Two-step password (hidden): "),
                 code_callback=lambda: input("Login code Telegram just sent you: ").strip())
    me = client.get_me()
    client.disconnect()
    print(f"Logged in as {me.first_name}. The session file stays on this Sprite's disk.")


def main(argv):
    command = argv[0] if argv else "status"
    if command == "status":
        status()
    elif command == "key":
        from . import server
        key = server.login_key()
        s = config.settings()
        print("Send this to your bot to pair it:  /start", key)
        if s["public_url"]:
            print("Sign-in link:", s["public_url"].rstrip("/") + "/login?k=" + key)
    elif command == "set":
        changes = {}
        for pair in argv[1:]:
            name, _, value = pair.partition("=")
            if name not in config.DEFAULTS and name not in ("discord_user_id", "bot_path_prefix"):
                sys.exit(f"Unknown setting: {name}")
            default = config.DEFAULTS.get(name, "")
            changes[name] = [v for v in value.split(",") if v] if isinstance(default, list) else (float(value) if isinstance(default, (int, float)) else value)
        config.save_settings(**changes)
        print("saved:", ", ".join(changes))
    elif command == "webhook":
        print(bot.set_webhook())
    elif command == "telegram":
        telegram()
    else:
        print(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
