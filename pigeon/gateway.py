"""Calls to outside services through the Sprites connector gateway.

The Sprite holds no key for any of these. It names a connection and the gateway,
which runs outside the Sprite, adds the credential and forwards the request.
"""
import json
import time
import urllib.error
import urllib.parse
import urllib.request

from . import config

_listing = {"at": 0.0, "value": None}


class GatewayError(Exception):
    def __init__(self, status, text):
        super().__init__(f"gateway {status}: {str(text)[:300]}")
        self.status = status
        self.text = text


def _request(url, method="GET", body=None, headers=None, timeout=60, data=None, raw=False):
    """body is sent as JSON; data is sent as it is (audio, a form). raw=True hands back the bytes of a good reply."""
    headers = dict(headers or {})
    if body is not None:
        data = json.dumps(body).encode()
        headers.setdefault("Content-Type", "application/json")
    headers.setdefault("User-Agent", "pigeon/1.0")
    request = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            got = response.read()
            status = response.status
    except urllib.error.HTTPError as error:
        got = error.read()
        status = error.code
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise GatewayError(0, error) from error
    if raw and status < 400:
        return status, got
    text = got.decode("utf-8", "replace")
    try:
        return status, json.loads(text) if text else None
    except ValueError:
        return status, text


def listing(fresh=False) -> dict:
    """What this Sprite may use: connections (allowed), restricted, available."""
    if not fresh and _listing["value"] is not None and time.time() - _listing["at"] < 60:
        return _listing["value"]
    try:
        status, body = _request(f"{config.GATEWAY}/list", timeout=15)
    except GatewayError:
        status, body = 0, None
    value = body if status == 200 and isinstance(body, dict) else {"connections": [], "restricted": [], "available": []}
    for key in ("connections", "restricted", "available"):
        if not isinstance(value.get(key), list):
            value[key] = []
    _listing.update(at=time.time(), value=value)
    return value


def connections(provider=None) -> list:
    found = listing()["connections"]
    return [c for c in found if provider is None or c.get("provider") == provider]


def find(provider, wanted_id="", host_hint="") -> str:
    """The id of a usable connection for a provider, or ''."""
    usable = connections(provider)
    if wanted_id:
        return wanted_id if any(c.get("id") == wanted_id for c in usable) or not usable else ""
    if host_hint:
        for c in usable:
            if host_hint in (c.get("upstream_host") or "") or host_hint in (c.get("display_name") or "").lower():
                return c.get("id", "")
        return ""
    return usable[0].get("id", "") if usable else ""


def call(provider, connection, path, method="GET", body=None, query=None, timeout=60, headers=None, data=None, raw=False):
    """Forward one request. Returns the decoded body; raises GatewayError on a refusal."""
    url = f"{config.GATEWAY}/{provider}/{connection}/{path.lstrip('/')}"
    if query:
        url += "?" + urllib.parse.urlencode(query)
    status, reply = _request(url, method=method, body=body, headers=headers, timeout=timeout, data=data, raw=raw)
    if status >= 400 or status == 0:
        raise GatewayError(status, reply)
    return reply
