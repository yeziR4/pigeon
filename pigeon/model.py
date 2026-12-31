"""The language model, reached through a connector. Any OpenAI-style chat endpoint works."""
import json
import os

from . import config, gateway

# provider -> (path after the connection id, default model)
KNOWN = {
    "openrouter": ("v1/chat/completions", "openai/gpt-oss-120b"),
    "openai": ("v1/chat/completions", "gpt-5-mini"),
    "cerebras": ("v1/chat/completions", "gpt-oss-120b"),
    "together_ai": ("v1/chat/completions", "openai/gpt-oss-120b"),
    "fireworks": ("inference/v1/chat/completions", "accounts/fireworks/models/gpt-oss-120b"),
}


class ModelError(Exception):
    pass


def route():
    """(provider, connection, path, model name) or None when no model is connected."""
    s = config.settings()
    if s["model_provider"] and s["model_connection"]:
        path, name = KNOWN.get(s["model_provider"], ("chat/completions", "openai/gpt-oss-120b"))
        return s["model_provider"], s["model_connection"], s["model_path"] or path, s["model_name"] or name
    for provider, (path, name) in KNOWN.items():
        connection = gateway.find(provider)
        if connection:
            return provider, connection, s["model_path"] or path, s["model_name"] or name
    # A custom connector pointed at an OpenAI-style host (Groq and the like).
    for c in gateway.connections("custom_api"):
        host = (c.get("upstream_host") or "") + " " + (c.get("display_name") or "").lower()
        if any(word in host for word in ("groq", "llm", "model", "openai", "inference")):
            return "custom_api", c["id"], s["model_path"] or "chat/completions", s["model_name"] or "openai/gpt-oss-120b"
    return None


def _local():
    """Laptop development only: a key in the environment, never used on the Sprite."""
    if os.environ.get("PIGEON_LOCAL_MODEL") and os.environ.get("GROQ_API_KEY"):
        return "https://api.groq.com/openai/v1/chat/completions", os.environ["GROQ_API_KEY"]
    return None


def available() -> bool:
    return bool(_local() or route())


def describe() -> str:
    if _local():
        return "local key (development)"
    found = route()
    return f"{found[0]} connector, {found[3]}" if found else "not connected"


def ask(prompt: str, json_mode=False, max_tokens=1500) -> str:
    body = {"messages": [{"role": "user", "content": prompt}], "temperature": 0, "max_tokens": max_tokens}
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    try:
        local = _local()
        if local:
            body["model"] = os.environ.get("PIGEON_LOCAL_MODEL_NAME", "openai/gpt-oss-120b")
            status, reply = gateway._request(local[0], "POST", body, {"Authorization": f"Bearer {local[1]}"}, timeout=90)
            if status >= 400:
                raise ModelError(f"{status}: {str(reply)[:200]}")
        else:
            found = route()
            if not found:
                raise ModelError("no model connector")
            provider, connection, path, name = found
            body["model"] = name
            if provider == "openrouter" and "gpt-oss" in name:
                body["reasoning"] = {"effort": "low"}  # a thinking model can spend the whole answer budget on thinking
            reply = gateway.call(provider, connection, path, "POST", body, timeout=110)
        return reply["choices"][0]["message"]["content"] or ""
    except gateway.GatewayError as error:
        raise ModelError(str(error)) from error
    except (KeyError, IndexError, TypeError) as error:
        raise ModelError(f"unexpected reply shape: {error}") from error


def ask_json(prompt: str, max_tokens=6000) -> dict:
    for attempt in (1, 2):
        text = ask(prompt, json_mode=True, max_tokens=max_tokens)
        start, end = text.find("{"), text.rfind("}")
        try:
            return json.loads(text[start:end + 1])
        except ValueError as error:
            if attempt == 2:
                raise ModelError(f"reply was not JSON ({len(text)} characters)") from error
