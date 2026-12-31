# Running your own Pigeon

Pigeon runs on one [Fly.io Sprite](https://fly.io/sprites). Every key it needs lives in the Sprites connector
gateway, so nothing secret is typed into a chat, a config file or this repository. You need the `fly` command line
tool with Sprites 2 switched on for your organisation.

In the commands below, replace `my-org` with your organisation's slug and keep `pigeonhole` as the Sprite name, or
change both everywhere.

What you will end up with: one Sprite, up to five connectors, and one Telegram login that you type on your own Sprite.
Each part is optional except the Sprite: with no Discord connector Pigeon sorts Telegram only, with no Pinecone
connector it sorts without memory, with no Deepgram connector voice notes stay as placeholders, and with no model
connector it falls back to the rules alone.

## 0. See it run first (no accounts)

```bash
git clone https://github.com/yeziR4/pigeon && cd pigeon
PIGEON_DEMO=1 python -m pigeon.server      # then open http://localhost:8080
```

This is the invented sample inbox, the same one as the public demo. It needs Python 3.11 or newer (tested on 3.11 and 3.14) and nothing else.

## 1. Create the Sprite and push the code

```bash
fly sprites create -o my-org pigeonhole --skip-console --max-cpus 1 --max-ram-gb 2
fly sprites file push -o my-org -s pigeonhole -r -p ./pigeon /home/sprite/app/pigeon/
fly sprites exec -o my-org -s pigeonhole -- bash -lc 'pip install telethon && mkdir -p /home/sprite/data'
```

## 2. Connectors

Add each one in the Fly dashboard under Sprites > Connectors, and limit it to this Sprite with the name prefix
`pigeonhole`.

| Connector | What to give it | Used for |
|---|---|---|
| **OpenRouter** (or any OpenAI-style endpoint as a Custom API) | A model key | Judging the few messages the rules pick out, drafting replies, answering questions |
| **Custom API** named `telegram-bot` | Base URL `https://api.telegram.org`, URL path template `/bot{token}`, test path `/getMe`, and a bot token from [@BotFather](https://t.me/BotFather) | Bringing you the list, with buttons |
| **Discord** | A bot token (Discord developer portal > your application > Bot). Switch on **Message Content Intent**. | Reading the servers the bot is in |
| **Pinecone** | An API key | Memory: asking your inbox, and learning from your taps |
| **Deepgram** | An API key | Voice: transcribing voice notes, reading you the brief, answering spoken questions |
| **Box** | Press **Continue with Box** and approve (no key to paste) | Files: finding the file someone asked for and sending it with your reply; a logbook page a day in `Pigeon/Logbook` |

Discord bots can only read servers they have been invited to. For servers you do not run, make a private server
of your own, invite the bot to it (scope `bot`, permissions View Channels and Read Message History), and press
**Follow** on the announcement channels you care about so their posts are copied into it.

## 3. Your Telegram account

Telegram's client API is not HTTP, so this one login happens on the Sprite and the session stays on its disk.

1. At https://my.telegram.org open **API development tools** and create an app. Note the `api_id` and `api_hash`.
2. Open a shell on the Sprite and log in. You type the id, hash, phone number and login code there.

```bash
fly sprites console -o my-org -s pigeonhole
cd ~/app && PIGEON_DATA=~/data python3 -m pigeon.setup telegram
```

Telegram's own service chats (login codes and security notices) are never read, stored or sent to a model.

## 4. Start it

```bash
fly sprites services register -o my-org -s pigeonhole http --port 8080 --cwd /home/sprite/app \
  -e PIGEON_DATA=/home/sprite/data -- python3 -m pigeon.server
```

Then, in a shell on the Sprite (`cd ~/app && export PIGEON_DATA=~/data`):

```bash
python3 -m pigeon.setup status                                   # what is connected
python3 -m pigeon.setup set model_name=anthropic/claude-haiku-5.5
python3 -m pigeon.setup set discord_guilds=YOUR_SERVER_ID        # optional: only read these servers (comma-separated)
python3 -m pigeon.setup set brief_hour=7                         # optional: a spoken brief once a day, at 07:00 UTC
python3 -m pigeon.sync --reason "first run"                      # one wake: read, sort, file
```

Wake it on a schedule with a Sprite automation that runs `python3 -m pigeon.sync` every ten minutes.

Check: `python3 -m pigeon.setup status` lists each connector it found, and the first run prints how many messages
it read, how many went to the model and how many need you.

## 5. The bot and the screen

Press **Start** on your bot from the Telegram account you logged in with in step 3: it pairs with that account
only, and sends you whatever is open. Anyone else who writes to the bot is told the request is waiting for the
owner.

For instant button taps and the web screen, make the Sprite's address public and point the bot at it:

```bash
fly sprites config update -o my-org -s pigeonhole --url-auth public
python3 -m pigeon.setup set public_url=https://YOUR-SPRITE.sprites.app
python3 -m pigeon.setup webhook
python3 -m pigeon.setup key        # prints your private sign-in link for the screen
```

The screen stays behind that sign-in link, and the bot's webhook only accepts calls carrying Telegram's secret
header. Without a public address the bot still works: it collects taps each time the Sprite wakes.

## The sample inbox

`PIGEON_DEMO=1 python -m pigeon.server` runs the invented inbox with no accounts and no connectors, locally or on
a Sprite. That is what the public demo runs.
