# Pigeon

A carrier pigeon that lives on a Fly.io Sprite and sorts your Telegram and Discord.

It sleeps until something wakes it (a schedule, a tap on its Telegram bot, or you opening the page), reads what is new,
and brings you only what needs you: people waiting on an answer, mentions, deadlines, results, payouts. Everything
else goes into pigeonholes with a line each. It also suggests Telegram tidy-ups (mute, archive, folders) that change
nothing until you apply them and can be undone.

**Try the sample inbox: https://pigeon-demo-b47mi.sprites.app** (every name and message in it is invented; the
real one is private to its owner). Built for [Fly.io Hack-mas](https://fly.io/hackmas/).

![The sample inbox](docs/screen-sample.jpg)

## Try it

The sample page opens with a short guide. There are four things to do, and none needs an account:

1. **Work the list.** Draft a reply and send it, mark a card Done or Not for me, apply a tidy-up and undo it, press
   Wake it now and watch a new message get sorted, press Hear the brief to have the list read to you. The buttons
   work; nothing leaves the page.
2. **Ask the inbox.** The sample is filed in Pinecone on its own shelf. Ask "who is waiting on me for money?" and
   the answer comes back with the messages it is based on.
3. **Sort your own messages.** Paste a few lines, say where they came from (direct messages, a group, a channel you
   follow, a big public channel) and press Sort these. They go through the same rules and the same model prompt as
   a real wake, and every line gets a verdict: kept, with a title, a reason and a due time, or let go, and by which
   stage. Nothing pasted is stored or logged by Pigeon. Or press Record a voice note and say it instead.
4. **Run your own.** See [SETUP.md](SETUP.md).

![The guide a visitor sees first](docs/screen-start.jpg)

The page cannot connect to a visitor's own Telegram or Discord, on purpose. A Telegram login opens the whole
account, so it should only ever sit on a Sprite its owner controls. Pigeon is one person's agent on one person's
Sprite.

## Connectors used

Discord · OpenRouter · Pinecone · Deepgram · Box · Custom API (Telegram Bot API). The Sprite holds none of their keys.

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

## Files (Box)

A lot of what "needs you" in a chat is somebody asking for a file: the deck, the invoice, the signed contract. Sorting
the message is half the job; the other half is going to find the file. Pigeon uses the Sprites Box connector for that.

- **It finds the file someone asked for.** When a message that needs you asks for a file, the card gets a
  **Find the file in Box** button, on the screen and in the Telegram bot. Pigeon works out what is being asked for,
  searches your Box, and shows up to four matches with their folder, size and date. You pick one, it drafts the reply,
  and **Send as me, with the file** downloads that one file from Box and sends it from your own Telegram account with
  the reply as its caption. Nothing is downloaded before that tap, and the file is never written to the Sprite's disk.
- **It keeps a logbook in Box.** At the first wake of each day Pigeon files a page for the day before in
  `Pigeon/Logbook/2026-12-31.md`: everything that needed you with the words that triggered it and what you did about
  it, the voice notes it heard, and every wake. `/logbook` in the bot files today's page on request. It is a plain
  document in your own storage, so what your agent did while you slept is something you can read, search and keep.

The connector forwards reads, downloads and uploads only; it does not forward sharing changes or deletions. So Pigeon
cannot make a public link to a file and cannot remove anything from your Box: a file leaves only as an attachment you
chose to send. The public demo has no Box connected; it searches an invented list of files.

## Voice (Deepgram)

Half of what people ask for on Telegram arrives as a voice note, which a text sorter never sees. Pigeon uses the
Sprites Deepgram connector for ears and for a voice.

- **It hears voice notes.** On each wake, voice notes from direct messages and small groups (50 members or fewer,
  up to five minutes) are transcribed with `nova-3` and stored as `Voice note (0:42): the words`. From there they are
  ordinary messages: the rules and the model sort them, the card shows the words, and the transcript is filed in
  Pinecone, so "what did he say about the payment?" finds it. Big groups and channels are skipped, and the audio is
  deleted from the Sprite once it has been transcribed.
- **It reads you the list.** `/brief` in the bot, or "Hear the brief" on the page, turns what is open into about
  forty seconds of speech (`aura-2`), sent as a Telegram voice message. Set `brief_hour` and it arrives once a day.
- **It answers a spoken question.** Send the bot a voice note ("what needs me today?", "when does the grant close?")
  and it answers out loud, with the written answer and its sources underneath.

On the sample page the "Record a voice note" button sends up to 30 seconds through the same path and sorts what
was said.

## What is on the Sprite and what is not

| Thing | Where it lives |
|---|---|
| Model key, Discord bot token, Telegram bot token, Pinecone key, Deepgram key, Box sign-in | In the Sprites connector gateway. The Sprite calls `…/v1/gateway/<provider>/<connection>/…` with no credential. |
| Your Telegram account session | On the Sprite's disk. Telegram's client API is not HTTP, so it cannot go through the gateway. |
| Messages and the sorted list | A SQLite file on the Sprite's disk, which survives sleep. |
| Searchable copy of the messages, and your past calls | Your own Pinecone project. The key stays in the connector gateway. |

## Layout

`pigeon/server.py` web page and API · `sync.py` one wake · `triage.py` rules then model · `tg.py` Telegram account ·
`discord.py` Discord connector · `bot.py` Telegram bot connector · `tidy.py`, `folders.py` tidy-ups ·
`memory.py` Pinecone memory · `voice.py` Deepgram ears and voice · `box.py` Box files and logbook · `gateway.py` connector calls · `sample.py` the invented demo inbox · `setup.py` setup helper.
`auth.py` is an optional WorkOS sign-in for the screen. It is switched off unless a client id is set, and it has only
been tested against a local stand-in, not against WorkOS itself.

Standard library plus Telethon. Run the sample locally with `PIGEON_DEMO=1 python -m pigeon.server` and open
http://localhost:8080.

See [SETUP.md](SETUP.md) to run your own on a Sprite. MIT licence.
