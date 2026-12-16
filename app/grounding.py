"""One user-initiated Search response, isolated from the autosaving gallery."""

from __future__ import annotations

import base64
import html
import re
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlsplit

from fastapi import Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse

from app.api.contracts import TemporaryDisplay
from app.api.errors import WorkbenchError
from app.processing.images import decode_image, inspect_bytes
from app.storage.security import sanitize

# The page is never framed, never has scripting, and cannot send subrequests.
# Google's suggestion snippet is displayed unchanged or rejected altogether.
HEADERS = {
    "Cache-Control": "no-store, private",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Content-Security-Policy": (
        "sandbox allow-popups allow-popups-to-escape-sandbox allow-top-navigation-by-user-activation; "
        "default-src 'none'; style-src 'unsafe-inline'; img-src data:; "
        "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    ),
}


def _safe_link(url: str):
    if not isinstance(url, str) or any(c.isspace() or ord(c) < 32 for c in url):
        return False
    try:
        parsed = urlsplit(url)
        return (
            parsed.scheme == "https" and bool(parsed.hostname) and not parsed.username and not parsed.password
        )
    except ValueError:
        return False


class _Suggestions(HTMLParser):
    """Accept a passive search widget. Do not rewrite its markup or link destinations."""

    def handle_starttag(self, tag, attrs):
        if tag not in {
            "a",
            "div",
            "span",
            "style",
            "p",
            "strong",
            "b",
            "em",
            "br",
            "ul",
            "li",
            "svg",
            "g",
            "path",
            "circle",
            "rect",
            "line",
            "ellipse",
            "polygon",
            "polyline",
            "title",
            "defs",
            "clippath",
            "lineargradient",
            "stop",
            "mask",
        }:
            raise ValueError("Unexpected widget element.")
        for name, value in attrs:
            if name.startswith("on") or name in ("src", "srcset", "ping", "action", "formaction", "download"):
                raise ValueError("Unexpected widget attribute.")
            if name.endswith("href") and not (tag == "a" and _safe_link(value)):
                raise ValueError("Unsafe widget link.")

    def handle_endtag(self, tag):
        self.handle_starttag(tag, ())


# Search diagnostics can quote result text, source URLs, or whole queries.
# An allowlist is necessary even for HTTP errors with no image response.
_SEARCH_FAILURES = {
    "authentication": "Google rejected this key or project. Check the Google connection.",
    "credits": "Check Google billing and quota for this project.",
    "rate_limit": "Google rejected this request due to rate or quota limits.",
    "unavailable": "Google could not find this model for this project.",
    "parameters": "Google rejected the Search request settings.",
    "moderation": "Google declined the temporary Search request for safety reasons.",
    "grounding": "The Google response could not be displayed safely with its suggestions.",
    "connection": "Could not connect to Google.",
    "network": "The connection to Google was interrupted.",
    "timeout": "The Google Search request timed out.",
    "server": "Google reported a server failure.",
    "cancelled": "The temporary request was cancelled locally.",
    "partial_response": "Google returned only part of the temporary response.",
    "malformed_response": "Google returned an unreadable temporary response.",
    "no_image": "Google returned no image for this request.",
    "image_data": "The temporary image could not be decoded.",
    "filesystem": "The Workbench could not record usage. Check local storage.",
    "unknown": "The temporary Search request could not be completed.",
}


def temporary_failure(error: WorkbenchError) -> WorkbenchError:
    """The library may retain the outcome, never a provider-supplied diagnostic."""
    category = error.category if error.category in _SEARCH_FAILURES else "unknown"
    status = error.status_code
    message = _SEARCH_FAILURES[category]
    if error.uncertain:
        message += " A charge may have occurred. Review usage before resubmitting."
    return WorkbenchError(
        category,
        message,
        uncertain=bool(error.uncertain),
        status_code=status if type(status) is int and 100 <= status <= 599 else None,
    )


def _display_error():
    return WorkbenchError(
        "grounding",
        "Google's response could not be displayed safely with its Search suggestions. "
        "Check the recorded usage before submitting again.",
    )


def render_display(view: TemporaryDisplay) -> str:
    if view.grounded and not view.suggestions:
        raise _display_error()
    try:
        for snippet in view.suggestions:
            if not isinstance(snippet, str) or not snippet.strip() or len(snippet) > 1_000_000:
                raise _display_error()
            widget = _Suggestions()
            widget.feed(snippet)
            widget.close()
            if sanitize(snippet, for_export=True) != snippet:
                raise _display_error()
        body = [
            "<!doctype html><html><head><meta charset=utf-8><title>Google Search result</title>"
            "<meta name=viewport content='width=device-width, initial-scale=1'>"
            "<style>body{font:17px/1.6 system-ui;margin:1rem auto;max-width:96vw}"
            ".result{white-space:pre-wrap}.original{display:block;max-width:100%;height:auto}"
            "a{overflow-wrap:anywhere}</style></head><body>"
        ]
        for part in view.parts:
            if part["type"] == "text":
                if sanitize(part["text"], for_export=True) != part["text"]:
                    raise _display_error()
                body.append('<p class="result">' + html.escape(part["text"]) + "</p>")
            elif part["type"] == "image":
                value = view.images[part["index"]].data
                raw, info = (value, inspect_bytes(value)) if isinstance(value, bytes) else decode_image(value)
                data = base64.b64encode(raw).decode("ascii")
                body.append(
                    f'<img class="original" alt="Generated image" src="data:image/{info.format};base64,{data}">'
                )
        for source in view.sources:
            url = source.get("url")
            label = source.get("title") or url
            if (
                not _safe_link(url)
                or not isinstance(label, str)
                or sanitize(source, for_export=True) != source
            ):
                raise _display_error()
            body.append(
                f'<a href="{html.escape(url)}" target="_blank" rel="noopener noreferrer">{html.escape(label)}</a><br>'
            )
        body.extend(view.suggestions)
        body.append("</body></html>")
        return "".join(body)
    except (ValueError, TypeError, AssertionError, IndexError, KeyError):
        raise _display_error() from None


def register_search_route(app, workbench, local_origins):
    """The confirmed POST owns the response. No result URL, disk cache or polling API."""

    @app.post("/workbench/search", include_in_schema=False)
    async def temporary_search(request: Request):
        def problem(message, status=403):
            return HTMLResponse(html.escape(message), status_code=status, headers=HEADERS)

        origin = request.headers.get("origin")
        if (
            origin not in local_origins
            or origin != "http://" + request.headers.get("host", "")
            or request.headers.get("sec-fetch-mode") != "navigate"
            or request.headers.get("sec-fetch-dest") != "document"
            or request.headers.get("sec-fetch-user") != "?1"
            or request.headers.get("sec-fetch-site") != "same-origin"
            or request.headers.get("content-type", "").split(";")[0] != "application/x-www-form-urlencoded"
        ):
            return problem(
                "Open the local Workbench in a modern browser and confirm your Search preview there."
            )
        length = request.headers.get("content-length", "")
        if not re.fullmatch(r"[0-9]{1,3}", length) or int(length) > 256:
            return problem("Invalid Search preview.")
        try:
            data = parse_qs((await request.body()).decode("ascii"), strict_parsing=True, max_num_fields=2)
        except ValueError:
            return problem("Invalid Search preview.")
        plans = data.get("plan", [])
        if data.get("confirm") != ["yes"] or len(plans) != 1 or not re.fullmatch("[0-9a-f]{32}", plans[0]):
            return problem("Review the cost and explicitly confirm the Search request first.")
        try:
            document = await run_in_threadpool(workbench.submit_search, plans[0], True)
        except ValueError as exc:
            return problem(sanitize(str(exc), for_export=True), 409)
        except Exception:
            return problem("Unable to display this request. Check Usage & Costs before retrying.", 500)
        return HTMLResponse(document, headers=HEADERS)
