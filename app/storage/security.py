from __future__ import annotations

import os
import re
from typing import Any

# Normalize wire names as well as SDK snake_case and HTTP header names.
SECRET_KEYS = {
    "authorization",
    "proxyauthorization",
    "accesstoken",
    "refreshtoken",
    "idtoken",
    "apitoken",
    "bearertoken",
    "password",
    "secret",
    "clientsecret",
    "privatekey",
    "credentials",
    "cookie",
    "setcookie",
    "thoughtsignature",
    "b64json",
    "partialimageb64",
    "inlinedata",
    "base64",
    "imagebytes",
    "imagebase64",
    "bytesbase64encoded",
}
PRIVATE_KEYS = {"interactionid", "previousinteractionid", "conversationid"}
KEY_PATTERN = re.compile(
    r"(?<![A-Za-z0-9_])(?:sk-[A-Za-z0-9_-]{16,}|AIza[A-Za-z0-9_-]{30,}|AQ\.[A-Za-z0-9_.-]{24,})"
)
AUTH_PATTERN = re.compile(
    r"""(?i)(?:[?&]key=|\b(?:[a-z_-]{0,32}api[_-]?key|authorization|client[_-]?secret|"""
    r"""(?:access|refresh|id|api)[_-]?token)["']?\s*[:=]\s*["']?(?:(?:Bearer|Basic)\s+)?)[^\s,;"'&]+"""
    r"""|\bBearer\s+[A-Za-z0-9_.~+/=-]{16,}"""
)
PRIVATE_PATTERN = re.compile(
    r"""(?i)\b(?:previous[_-]?)?(?:interaction|conversation)[_-]?id["']?\s*[:=]\s*["']?[^\s,;"'&]+"""
)
DATA_URI = re.compile(r"data:image/[^,;\s]+;base64,[A-Za-z0-9+/=_-]+", re.I)
IMAGE_PREFIXES = ("iVBORw0KGgo", "/9j/", "UklGR")
_SESSION_SECRETS: set[str] = set()
_SESSION_HANDLES: set[str] = set()


def register_private_handle(value: str) -> None:
    if value:
        _SESSION_HANDLES.add(value)


def register_secret(value: str) -> None:
    if value:
        _SESSION_SECRETS.add(value)


def _name(key: Any) -> str:
    return re.sub("[^a-z0-9]", "", str(key).lower())


def sanitize(value: Any, *, for_export: bool = False) -> Any:
    """Keep provider diagnostics and counts without credentials or raw media.

    Stored interaction IDs are needed for explicit continuation in this library.
    Their fields and any echoed values stay out of portable files and UI details.
    """
    secrets = _SESSION_SECRETS.copy()
    for variable in ("OPENAI_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY"):
        if key := os.getenv(variable, "").strip():
            secrets.add(key)

    handles: set[str] = _SESSION_HANDLES.copy()

    def find_handles(item, depth=0):
        if depth > 48:
            return
        if isinstance(item, dict):
            for key, child in item.items():
                if _name(key) in PRIVATE_KEYS and isinstance(child, str) and child:
                    handles.add(child)
                else:
                    find_handles(child, depth + 1)
        elif isinstance(item, (list, tuple)):
            for child in item:
                find_handles(child, depth + 1)

    if for_export:
        find_handles(value)
    ordered = sorted(secrets, key=len, reverse=True)
    longest_first = sorted(handles, key=len, reverse=True)
    handle_pattern = "|".join(re.escape(handle) for handle in longest_first if len(handle) >= 8)
    echoes = re.compile(handle_pattern) if handle_pattern else None

    def redact(text: str) -> str:
        if text in handles:
            return "[REDACTED]"
        for secret in ordered:
            if len(secret) >= 8 or text == secret:
                text = text.replace(secret, "[REDACTED]")
        if for_export:
            text = PRIVATE_PATTERN.sub("[REDACTED]", text)
        if echoes:
            text = echoes.sub("[REDACTED]", text)
        text = KEY_PATTERN.sub("[REDACTED]", text)
        text = AUTH_PATTERN.sub("[REDACTED]", text)
        return DATA_URI.sub("[binary omitted]", text)

    def clean(item, depth=0):
        if depth > 48:
            return "[nested metadata omitted]"
        if isinstance(item, dict):
            result = {}
            for key, child in item.items():
                name = _name(key)
                if name in SECRET_KEYS or name.endswith("apikey") or (for_export and name in PRIVATE_KEYS):
                    continue
                if name in PRIVATE_KEYS and isinstance(child, str) and child in handles:
                    # A saved handle remains available for explicit continuation only.
                    result[key] = child
                    continue
                # Preserve OpenAI's data list while omitting Google image part payloads.
                if (
                    name == "data"
                    and isinstance(child, str)
                    and (
                        "mime_type" in item
                        or "mimeType" in item
                        or item.get("type") == "image"
                        or child.startswith(IMAGE_PREFIXES)
                    )
                ):
                    continue
                result[redact(key) if isinstance(key, str) else key] = clean(child, depth + 1)
            return result
        if isinstance(item, (list, tuple)):
            return [clean(child, depth + 1) for child in item]
        if isinstance(item, (bytes, bytearray, memoryview)):
            return "[binary omitted]"
        return redact(item) if isinstance(item, str) else item

    return clean(value)
