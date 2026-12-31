"""Sign-in with WorkOS AuthKit.

The browser is sent to AuthKit and comes back with a one-time code. The code is exchanged with PKCE, so no WorkOS
secret is ever on the Sprite. The WorkOS API key sits in a Sprites custom connector and is used for one thing:
asking WorkOS itself, from the server side, whether the person who just signed in exists there and is verified.

On a live Pigeon exactly one WorkOS account may open the screen. It becomes the owner in one of two ways: it signs in
from a browser that already holds the owner's sign-in link, or the owner taps Allow on the question the bot sends
to their Telegram. On the public sample, signing in gives each visitor a copy of the sample inbox of their own.
"""
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request

from . import config, gateway, store

API = os.environ.get("PIGEON_WORKOS", "https://api.workos.com").rstrip("/")
SESSION_DAYS = 30
REQUEST_MINUTES = 15
USER_ID = re.compile(r"[A-Za-z0-9_]{6,64}")


class AuthError(Exception):
    pass


def client_id() -> str:
    return config.settings().get("workos_client_id", "")


def enabled() -> bool:
    return bool(client_id())


def _secret() -> bytes:
    s = config.settings()
    if not s.get("session_secret"):
        s = config.save_settings(session_secret=secrets.token_urlsafe(32))
    return s["session_secret"].encode()


def _sign(text: str) -> str:
    return hmac.new(_secret(), text.encode(), hashlib.sha256).hexdigest()[:48]


# ---- the round trip to AuthKit ----

def begin(redirect_uri: str):
    """Where to send the browser, and what to keep in its cookie until it comes back."""
    state, verifier = secrets.token_urlsafe(16), secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    query = urllib.parse.urlencode({
        "response_type": "code", "client_id": client_id(), "redirect_uri": redirect_uri, "provider": "authkit",
        "state": state, "code_challenge": challenge, "code_challenge_method": "S256"})
    return f"{API}/user_management/authorize?{query}", f"{state}.{verifier}"


def finish(code: str, state: str, kept: str) -> dict:
    """Swap the one-time code for the person who signed in. Raises AuthError with a line fit to show them."""
    kept_state, _, verifier = (kept or "").partition(".")
    if not code or not state or not verifier or not hmac.compare_digest(state, kept_state):
        raise AuthError("That sign-in did not start in this browser, or it took too long. Try again.")
    body = json.dumps({"client_id": client_id(), "grant_type": "authorization_code", "code": code, "code_verifier": verifier}).encode()
    request = urllib.request.Request(f"{API}/user_management/authenticate", data=body, method="POST",
                                     headers={"Content-Type": "application/json", "User-Agent": "pigeon/1.0"})
    try:
        with urllib.request.urlopen(request, timeout=20) as reply:
            data = json.loads(reply.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as error:
        try:
            detail = json.loads(error.read().decode("utf-8", "replace"))
            detail = detail.get("error_description") or detail.get("message") or detail.get("error") or ""
        except ValueError:
            detail = ""
        raise AuthError(f"WorkOS refused the sign-in ({error.code}). {str(detail)[:160]}".strip())
    except (urllib.error.URLError, TimeoutError, ValueError) as error:
        raise AuthError(f"Could not reach WorkOS: {str(error)[:120]}")
    user = data.get("user") or {}
    uid = str(user.get("id") or "")
    if not USER_ID.fullmatch(uid):
        raise AuthError("WorkOS did not say who signed in.")
    name = " ".join(part for part in (user.get("first_name"), user.get("last_name")) if part)
    return {"id": uid, "email": str(user.get("email") or ""), "name": name, "verified": bool(user.get("email_verified"))}


def connection() -> str:
    wanted = config.settings().get("workos_connection", "")
    return gateway.find("custom_api", wanted) if wanted else gateway.find("custom_api", host_hint="workos")


def confirm(user: dict) -> str:
    """Ask WorkOS, through the connector, about the account that just signed in.

    'confirmed' when WorkOS knows it under the same address, 'unchecked' when this Sprite has no WorkOS connector.
    """
    found = connection()
    if not found:
        return "unchecked"
    record = None
    for attempt in range(2):
        try:
            record = gateway.call("custom_api", found, f"user_management/users/{user['id']}", timeout=20)
            break
        except gateway.GatewayError as error:
            if error.status in (401, 403, 404):
                raise AuthError("WorkOS does not know that account.")
            if attempt:
                raise AuthError("Could not check the account with WorkOS just now. Try again in a moment.")
            time.sleep(1.5)
    if not isinstance(record, dict) or record.get("id") != user["id"] or (record.get("email") or "").lower() != user["email"].lower():
        raise AuthError("WorkOS does not know that account.")
    user["verified"] = bool(record.get("email_verified"))
    return "confirmed"


# ---- sessions: a signed cookie, nothing kept on the server ----

def session_for(uid: str) -> str:
    text = f"{uid}.{int(time.time()) + SESSION_DAYS * 86400}"
    return f"{text}.{_sign(text)}"


def session(token: str) -> str:
    """The WorkOS user id a session cookie stands for, or ''."""
    uid, _, rest = (token or "").partition(".")
    until, _, mark = rest.partition(".")
    if not USER_ID.fullmatch(uid) or not until.isdigit() or int(until) < time.time():
        return ""
    return uid if hmac.compare_digest(mark, _sign(f"{uid}.{until}")) else ""


# ---- a live Pigeon has one owner ----

def owner() -> str:
    return config.settings().get("owner_workos_id", "")


def make_owner(user: dict):
    config.save_settings(owner_workos_id=user["id"], owner_workos_email=user.get("email", ""))


def pending(db):
    request = store.get(db, "auth_request")
    if request and time.time() - request.get("at", 0) < REQUEST_MINUTES * 60:
        return request
    return None


def ask_owner(db, user: dict) -> bool:
    """Nobody owns this screen yet and the visitor has no sign-in link: ask on Telegram. True when the question went out."""
    from . import bot
    if owner() or not bot.ready():
        return False
    waiting = pending(db)
    if waiting and waiting["uid"] != user["id"] and time.time() - waiting["at"] < 120:
        return False  # one question at a time
    if waiting and waiting["uid"] == user["id"]:
        return True
    request = {"uid": user["id"], "email": user["email"], "name": user["name"], "at": time.time(), "nonce": secrets.token_hex(4)}
    store.put(db, "auth_request", request)
    import html
    who = html.escape(f"{user['name']} ({user['email']})" if user["name"] else user["email"])
    bot.say(f"🔑 <b>{who}</b> just signed in with WorkOS and wants to open your Pigeon screen.\n\n"
            "Allow only if that was you. Whoever you allow becomes the one account that can open it.",
            [[{"text": "Allow, that's me", "callback_data": f"wa:{request['nonce']}"},
              {"text": "Not me", "callback_data": f"wn:{request['nonce']}"}]])
    return True


def decide(db, allow: bool, nonce: str) -> str:
    """The owner's tap on that question."""
    request = pending(db)
    if not request or request.get("nonce") != nonce:
        return "That request is no longer waiting."
    store.put(db, "auth_request", None)
    if not allow:
        return "Refused. Nothing changed."
    if owner():
        return "This screen already has an owner."
    make_owner({"id": request["uid"], "email": request.get("email", "")})
    store.note(db, "sync", "The owner allowed a WorkOS account to open the screen.")
    return "Allowed. That account now opens your screen."
