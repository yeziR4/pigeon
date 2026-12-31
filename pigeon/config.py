"""Paths and settings. Everything that differs between the Sprite and a laptop lives here."""
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = Path(os.environ.get("PIGEON_DATA", Path.home() / "pigeon-data"))
DATA.mkdir(parents=True, exist_ok=True)
DB = DATA / "pigeon.db"
SETTINGS = DATA / "settings.json"

# Inside a Sprite the connector gateway answers here with no credentials at all.
GATEWAY = os.environ.get("PIGEON_GATEWAY", "http://sprite.internal/v1/gateway")
PORT = int(os.environ.get("PORT", "8080"))
DEMO = os.environ.get("PIGEON_DEMO", "") not in ("", "0")

# What an awake Sprite costs, from fly.io/pricing (per hour).
CPU_HOUR = 0.0385
GB_HOUR = 0.021875

DEFAULTS = {
    # model, reached through a connector: an OpenAI-style chat endpoint
    "model_provider": "",      # e.g. "custom_api" or "openrouter"; empty = look one up
    "model_connection": "",
    "model_path": "",          # e.g. "v1/chat/completions"
    "model_name": "",
    # telegram bot (delivers the digest, takes button taps), through a custom connector
    "bot_provider": "custom_api",
    "bot_connection": "",
    "bot_chat_id": "",         # your own chat with the bot
    "webhook_secret": "",
    # discord, through the Discord connector
    "discord_connection": "",
    "discord_guilds": [],      # guild ids to read; empty = every guild the bot can see
    # the Sprite, for the cost line
    "cpus": 1,
    "ram_gb": 1,
    "public_url": "",
    "login_key": "",
    "quiet_minutes": 0,
    # Pinecone memory. Empty names fall back to the defaults in memory.py; the caps keep a noisy inbox inside the free plan.
    "memory_connection": "", "memory_index": "", "memory_words_index": "", "memory_embed_model": "",
    "memory_daily_cap": 12000, "memory_embed_cap": 1000, "memory_floor": 0.83,
    # Deepgram, through its connector: hears voice notes, reads the brief aloud. brief_hour (UTC, 0-23) sends it once a day.
    "voice_connection": "", "voice_listen_model": "", "voice_speak_model": "", "voice_language": "",
    "voice_daily_cap": 80, "brief_hour": "",
    # Box, through its connector: finds the file someone asked for, files a logbook page a day.
    "box_connection": "", "box_folder": "", "box_api_path": "", "box_upload_path": "",
    # WorkOS sign-in. The client id is public; the API key lives in a custom connector, never here.
    "workos_client_id": "", "workos_connection": "", "owner_workos_id": "", "owner_workos_email": "", "session_secret": "",
    "bot_webhook": False, "bot_user_id": "", "bot_username": "", "bot_path_prefix": "",        # do not ping the bot more often than this
}


def settings() -> dict:
    out = dict(DEFAULTS)
    if SETTINGS.exists():
        try:
            out.update(json.loads(SETTINGS.read_text(encoding="utf-8")))
        except ValueError:
            pass
    return out


def save_settings(**changes) -> dict:
    current = settings()
    current.update(changes)
    SETTINGS.write_text(json.dumps(current, indent=2), encoding="utf-8")
    return current
