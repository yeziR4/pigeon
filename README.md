# Pigeon

A carrier pigeon that lives on a Fly.io Sprite and sorts your Telegram and Discord.

It sleeps until something wakes it (a schedule, a tap on its Telegram bot, or you opening the page), reads what is new,
and brings you only what needs you: people waiting on an answer, mentions, deadlines, results, payouts. Everything
else goes into pigeonholes with a line each. It also suggests Telegram tidy-ups (mute, archive, folders) that change
nothing until you apply them and can be undone.

**Try the sample inbox: https://pigeon-demo-b47mi.sprites.app** (every name and message in it is invented; the
real one is private to its owner). Built for [Fly.io Hack-mas](https://fly.io/hackmas/).

![The sample inbox](docs/screen-sample.jpg)

## Connectors used

Discord · OpenRouter · Pinecone · Custom API (Telegram Bot API). The Sprite holds none of their keys.

## How it works

- **Reads** Telegram through Telegram's own client API as you, and Discord through a bot using the Sprites Discord
  connector (your own servers, plus announcement channels you Follow into a private server).
- **Sorts** in two stages. Plain rules read every message and pick the few that might matter. Only those, with a
  little context, go to a model, which decides and writes the reason. The page shows both counts.
- **Brings** the list to a Telegram bot with buttons (Done, Tomorrow, Not for me, Draft a reply) and to the web page.
- **Never sends as you without a tap.** Drafts are drafts until you press Send.

## Memory (Pinecone)

Pigeon keeps what it reads in Pinecone, through the Sprites Pinecone connector, and uses it for two things.

- **Ask your inbox.** Send the bot a plain question, or use the Ask box on the page ("when does that migration
  close?"). Pigeon searches by words and by meaning, merges the two rankings, and answers in a few sentences with the
  chat and date of each source.
- **It learns from your taps.** Every Done, Tomorrow, reply and Not for me is stored as a past call. When a new
  message looks like one you already judged, the model is shown your call and the title you gave it, so the noise you
  dismissed stays dismissed and the kind of thing you acted on keeps coming.

Pinecone embeds every document of an index that has an embedded field, so there are two indexes:

| Index | Holds | Searched by |
|---|---|---|
| `pigeon-words` | Every message, full text with stemming | Words |
| `pigeon-inbox` | Longer announcement-style messages (shelf `messages`) and your calls (shelf `taste`), embedded with `multilingual-e5-large` | Meaning |

Filing is capped per wake and per day so a noisy inbox cannot use up the plan. A past call only counts when the new
message scores 0.83 or more against it; measured on real messages, a reposted notice scores about 0.95, the same kind
of notice from another group about 0.85, and unrelated posts under 0.81.

## What is on the Sprite and what is not

| Thing | Where it lives |
|---|---|
| Model key, Discord bot token, Telegram bot token, Pinecone key | In the Sprites connector gateway. The Sprite calls `…/v1/gateway/<provider>/<connection>/…` with no credential. |
| Your Telegram account session | On the Sprite's disk. Telegram's client API is not HTTP, so it cannot go through the gateway. |
| Messages and the sorted list | A SQLite file on the Sprite's disk, which survives sleep. |
| Searchable copy of the messages, and your past calls | Your own Pinecone project. The key stays in the connector gateway. |

## Layout

`pigeon/server.py` web page and API · `sync.py` one wake · `triage.py` rules then model · `tg.py` Telegram account ·
`discord.py` Discord connector · `bot.py` Telegram bot connector · `tidy.py`, `folders.py` tidy-ups ·
`memory.py` Pinecone memory · `gateway.py` connector calls · `sample.py` the invented demo inbox · `setup.py` setup helper.

Standard library plus Telethon. Run the sample locally with `PIGEON_DEMO=1 python -m pigeon.server` and open
http://localhost:8080.

See [SETUP.md](SETUP.md) to run your own on a Sprite. MIT licence.
