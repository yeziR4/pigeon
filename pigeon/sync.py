"""One wake: read what is new, sort it, bring you what needs you, go back to sleep.

Run by a schedule that wakes the Sprite, by the bot's /now, or by the button on the screen.
    python -m pigeon.sync [--reason "on schedule"]
"""
import argparse
import time

from . import bot, box, config, discord, memory, store, tg, triage, voice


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
    heard = 0
    try:
        # Voice notes pulled above are turned into text here, before anything is filed or sorted.
        heard = voice.hear(db).get("added", 0)
        read += heard
    except Exception as error:
        store.note(db, "error", f"Voice: {str(error)[:160]}")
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
                           + (f" {heard} voice note{'s' if heard != 1 else ''} transcribed." if heard else "")
                           + (f" {kept} filed in memory." if kept else ""))
    try:
        box.daily(db)
    except Exception as error:
        store.note(db, "error", f"Could not file the logbook page in Box: {str(error)[:140]}")
    try:
        bot.daily_brief(db)
    except Exception as error:
        store.note(db, "error", f"Could not send the spoken brief: {str(error)[:140]}")
    store.note(db, "sleep", f"Done in {time.time() - started:.0f} s. Asleep.")
    db.close()
    return {"read": read, **sorted_, "notified": sent}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--reason", default="on schedule")
    print(run(parser.parse_args().reason))
