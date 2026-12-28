"""One wake: read what is new, sort it, bring you what needs you, go back to sleep.

Run by a schedule that wakes the Sprite, by the bot's /now, or by the button on the screen.
    python -m pigeon.sync [--reason "on schedule"]
"""
import argparse
import time

from . import bot, config, discord, memory, store, tg, triage


def run(reason="on schedule") -> dict:
    db = store.connect()
    started = time.time()
    store.note(db, "wake", f"Woke {reason}")
    read, parts = 0, []
    if tg.creds():
        outcome = tg.run(tg.pull(db))
        if outcome.get("ok"):
            read += outcome["new"]
            parts.append(f"Telegram {outcome['new']}")
        else:
            store.note(db, "error", outcome.get("note", "Telegram failed"))
    if config.settings()["discord_guilds"]:
        outcome = discord.pull(db)
        if outcome.get("new") is not None:
            read += outcome["new"]
            parts.append(f"Discord {outcome['new']}")
        if outcome.get("note"):
            store.note(db, "error", outcome["note"])
    kept = 0
    try:
        kept = memory.remember(db)["kept"]
    except Exception as error:
        store.note(db, "error", f"Memory: {str(error)[:160]}")
    db.commit()
    try:
        bot.poll(db)
    except Exception as error:
        store.note(db, "error", f"Could not reach the bot: {error}")
    sorted_ = triage.run(db)
    sent = 0
    try:
        sent = bot.deliver(db)
    except Exception as error:
        store.note(db, "error", f"Could not reach the bot: {error}")
    open_now = db.execute("SELECT COUNT(*) FROM items WHERE status='open'").fetchone()[0]
    store.note(db, "sync", f"Read {read} new messages ({', '.join(parts) or 'no sources connected'}). "
                           f"{sorted_['to_model']} went to the model. {sorted_['new_items']} new for you, {open_now} open."
                           + (f" {kept} filed in memory." if kept else ""))
    store.note(db, "sleep", f"Done in {time.time() - started:.0f} s. Asleep.")
    db.close()
    return {"read": read, **sorted_, "notified": sent}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--reason", default="on schedule")
    print(run(parser.parse_args().reason))
