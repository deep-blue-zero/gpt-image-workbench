"""Normalize the two Gemini response formats without persisting prompts, thoughts, or inline data."""

from __future__ import annotations

from typing import Any

import httpx

from app.api.contracts import APIResult, OutputArtifact, TemporaryDisplay, UsageRecord, valid_count
from app.api.errors import WorkbenchError
from app.storage.security import sanitize


def _mapping(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _items(value: Any) -> list:
    return value if isinstance(value, list) else []


def _fields(value: Any, *keys: str) -> dict:
    value = _mapping(value)
    return {key: value[key] for key in keys if value.get(key) is not None}


def _redacted_details(value: dict) -> dict:
    # Error envelopes may echo request bodies. Keep the error's diagnostics,
    # never the request/headers, image fields, or provider continuation tokens.
    info = _fields(value, "status", "code", "message", "reason", "type")
    details = _items(value.get("details"))
    if details:
        info["details"] = [
            _fields(d, "@type", "reason", "domain", "message", "retryDelay", "violations", "fieldViolations")
            for d in details
        ]
    return sanitize(info)


def _safety(code: str, message: str = "") -> bool:
    kind = str(getattr(code, "value", code)).upper().replace("-", "_").split("/")[-1]
    if kind in {
        "SAFETY",
        "IMAGE_SAFETY",
        "BLOCKLIST",
        "PROHIBITED_CONTENT",
        "IMAGE_PROHIBITED_CONTENT",
        "RECITATION",
        "IMAGE_RECITATION",
        "SPII",
        "MODEL_ARMOR",
        "CONTENT_FILTER",
        "SAFETY_VIOLATION",
        "CONTENT_POLICY_VIOLATION",
        "SAFETY_FILTER",
        "PROMPT_BLOCKED",
    }:
        return True
    return any(
        phrase in message.lower()
        for phrase in ("blocked for safety", "blocked by safety", "violates our policies", "safety policy")
    )


def _refusal(details: dict, **fields: Any) -> WorkbenchError:
    return WorkbenchError(
        "moderation",
        "Google blocked the image request. Inspect the provider's refusal details.",
        moderation_details=sanitize(details),
        **sanitize(fields),
    )


def google_error(exc: Exception, *, paid: bool) -> WorkbenchError:
    """No exception repr or request dump is safe to log. Only retry definite non-acceptance."""
    if isinstance(exc, WorkbenchError):
        return exc
    status = getattr(exc, "status_code", None) or getattr(exc, "code", None)
    status = status if isinstance(status, int) else None
    raw = _mapping(getattr(exc, "body", None) or getattr(exc, "details", None))
    info = _redacted_details(_mapping(raw.get("error")) or raw)
    name = info.get("status") or getattr(exc, "status", None) or info.get("code")
    code = str(name or "")
    message = str(info.get("message") or "")
    headers = getattr(getattr(exc, "response", None), "headers", {})
    request_id = headers.get("x-request-id") or headers.get("x-goog-request-id")
    fields = sanitize(
        {
            "status_code": status,
            "request_id": request_id,
            "code": code or None,
            "provider_type": str(info.get("type") or "") or None,
            "provider_message": message or None,
        }
    )
    # A gateway failure mentioning authentication or billing is not a rejection.
    if (
        status in (408, 504)
        or isinstance(exc, httpx.TimeoutException)
        or type(exc).__name__ == "APITimeoutError"
    ):
        advice = " The charge may be unknown. Check activity before resubmitting." if paid else ""
        return WorkbenchError("timeout", "The Google request timed out." + advice, uncertain=paid, **fields)
    if status is not None and status >= 500:
        advice = " The charge may be unknown. Check activity before resubmitting." if paid else ""
        return WorkbenchError(
            "server", "Google reported a server failure." + advice, uncertain=paid, **fields
        )
    if _safety(code, message):
        return _refusal(info, **fields)
    detail = str(info).lower()
    # The standard 429 text mentions checking billing even for transient
    # requests-per-minute throttles. Only classify explicit billing problems.
    if ("billing" in detail and status != 429) or any(
        x in detail
        for x in ("insufficient credits", "prepay", "quota limit: 0", "limit: 0,", "billing disabled")
    ):
        return WorkbenchError(
            "credits", "Check billing and available quota for this Google AI Studio project.", **fields
        )
    if status in (401, 403) or "api_key_invalid" in detail or "api key" in message.lower():
        return WorkbenchError(
            "authentication", "Check the Gemini API key, project permissions and model access.", **fields
        )
    if status == 429:
        return WorkbenchError(
            "rate_limit",
            "Google rejected the request for rate or quota limits. Check project limits.",
            retryable=True,
            **fields,
        )
    if status == 404:
        return WorkbenchError(
            "unavailable",
            "Google could not find this model, stored interaction, batch or file. "
            "Check the selected model and project.",
            **fields,
        )
    if status in (400, 413, 422):
        return WorkbenchError(
            "parameters",
            "Google rejected the request. Check model controls, reference formats and size.",
            **fields,
        )
    cause = exc.__cause__
    if isinstance(exc, httpx.ConnectError) or isinstance(cause, httpx.ConnectError):
        return WorkbenchError("connection", "Could not connect to Google.", retryable=True, **fields)
    category, description = "malformed_response", "Google's response could not be read."
    if isinstance(exc, httpx.RequestError) or type(exc).__name__ == "APIConnectionError":
        category, description = "network", "The connection to Google failed."
    if paid:
        description += " The charge may be unknown. Check activity before resubmitting."
    return WorkbenchError(category, description, uncertain=paid, **fields)


def retry_delay(exc: Exception, attempt: int) -> float | None:
    """Honor Google's minimum delay or stop if a long quota wait is required."""
    headers = getattr(getattr(exc, "response", None), "headers", {})
    suggested = headers.get("retry-after")
    if not suggested:
        data = _mapping(getattr(exc, "body", None) or getattr(exc, "details", None))
        info = _mapping(data.get("error")) or data
        for item in _items(info.get("details")):
            if value := _mapping(item).get("retryDelay"):
                suggested = str(value).removesuffix("s")
                break
    try:
        delay = float(suggested or 0)
    except (TypeError, ValueError):
        return None
    return max(2 ** (attempt - 1), delay) if 0 <= delay <= 60 else None


def normalize_usage(raw: dict, *, interactions: bool, queries: list[str]) -> UsageRecord:
    """Retain separate output and thought counts. Missing usage is not zero usage."""
    names = {
        "input_tokens": ("total_input_tokens", "promptTokenCount"),
        "output_tokens": ("total_output_tokens", "candidatesTokenCount"),
        "reasoning_tokens": ("total_thought_tokens", "thoughtsTokenCount"),
        "tool_tokens": ("total_tool_use_tokens", "toolUsePromptTokenCount"),
        "cached_tokens": ("total_cached_tokens", "cachedContentTokenCount"),
        "total_tokens": ("total_tokens", "totalTokenCount"),
    }
    result: UsageRecord = {}
    for name, (interaction_name, content_name) in names.items():
        value = raw.get(interaction_name if interactions else content_name)
        if valid_count(value):
            result[name] = value
    for kind, content_field in (("input", "promptTokensDetails"), ("output", "candidatesTokensDetails")):
        values = _items(raw.get(f"{kind}_tokens_by_modality" if interactions else content_field))
        totals: dict[str, int] = {}
        for item in values:
            raw_modality = _mapping(item).get("modality", "")
            modality = str(getattr(raw_modality, "value", raw_modality)).lower()
            count = _mapping(item).get("tokens" if interactions else "tokenCount")
            if modality in ("text", "image") and valid_count(count):
                key = f"{modality}_tokens"
                totals[key] = totals.get(key, 0) + count
        if totals:
            result[f"{kind}_tokens_details"] = totals
    # A single grounding call can issue several queries. Prefer the actual list.
    if queries:
        result["search_queries"] = len(queries)
    else:
        amounts = [
            item["count"]
            for item in _items(raw.get("grounding_tool_count"))
            if _mapping(item).get("type") == "google_search" and valid_count(item.get("count"))
        ]
        if amounts:
            result["search_queries"] = sum(amounts)
    return result


class _Output:
    """Accumulate output parts in provider order, including partial successes."""

    def __init__(self, temporary: bool) -> None:
        self.temporary = temporary
        self.suggestions: list[str] = []
        self.sources: list[dict] = []
        self.parts: list[dict] = []
        self.artifacts: list[OutputArtifact] = []
        self.errors: list[dict] = []
        self.queries: list[str] = []
        self.grounded = False
        self.malformed = False

    def text(self, part: dict) -> None:
        if isinstance(part.get("text"), str):
            self.parts.append({"type": "text", "text": part["text"]})
        for annotation in _items(part.get("annotations")):
            if _mapping(annotation).get("type") == "url_citation":
                self.grounded = True
                self.sources.append(_fields(annotation, "url", "title"))

    def image(self, part: dict) -> None:
        for annotation in _items(part.get("annotations")):
            if _mapping(annotation).get("type") == "url_citation":
                self.grounded = True
                self.sources.append(
                    {
                        "url": annotation.get("url") or annotation.get("image_url"),
                        "title": annotation.get("title"),
                    }
                )
        data = part.get("data")
        mime = part.get("mime_type") or part.get("mimeType")
        if not isinstance(data, (str, bytes)) or not data or (mime and not str(mime).startswith("image/")):
            self.malformed = True
            return
        self.parts.append({"type": "image", "index": len(self.artifacts), "mime_type": mime})
        self.artifacts.append(OutputArtifact(data, mime, {"part": len(self.parts) - 1}))

    def finish(
        self,
        metadata: dict,
        usage: dict,
        attempts: int,
        *,
        interactions: bool,
        request_id: str | None = None,
        refused: dict | None = None,
    ) -> APIResult:
        metadata.update(
            parts=self.parts,
            commentary="\n".join(p["text"] for p in self.parts if p["type"] == "text"),
            raw_usage=usage,
            usage=normalize_usage(usage, interactions=interactions, queries=self.queries),
        )
        # This is an autosaving workflow. Never persist Search-grounded
        # outputs, snippets or links if the provider unexpectedly supplies any.
        if not self.temporary and (self.grounded or metadata["usage"].get("search_queries")):
            error = WorkbenchError(
                "grounding", "Google returned Search-grounded material, which cannot be autosaved."
            )
            return APIResult(
                sanitize({"usage": metadata["usage"], "parts": [], "commentary": ""}),
                None,
                attempts,
                error=error,
            )
        if self.errors:
            metadata["errors"] = self.errors
        error = None
        if refused:
            error = _refusal(refused, code=refused.get("code"), provider_message=refused.get("message"))
        elif self.errors or self.malformed:
            first = self.errors[0] if self.errors else {}
            error = WorkbenchError(
                "partial_response" if self.artifacts else "malformed_response",
                "Google did not complete all requested output. See the returned diagnostics.",
                code=str(first.get("code") or "") or None,
                provider_message=first.get("message"),
            )
        elif not self.artifacts:
            error = WorkbenchError(
                "no_image", "Google returned no image. Inspect the commentary and finish reason."
            )
        if self.temporary:
            # Keep every byte of the actual result out of the normal metadata,
            # gallery, exports and serialized status. Only counts leave this scope.
            temporary = TemporaryDisplay(
                tuple(self.parts),
                tuple(self.artifacts),
                tuple(self.suggestions),
                tuple(self.sources),
                self.grounded or bool(metadata["usage"].get("search_queries")),
            )
            return APIResult(
                {"usage": metadata["usage"], "temporary_search": True},
                sanitize(request_id),
                attempts,
                error=error,
                temporary=temporary,
            )
        return APIResult(sanitize(metadata), sanitize(request_id), attempts, tuple(self.artifacts), error)


def parse_interaction(
    response: Any, attempts: int = 1, *, stored: bool = False, temporary: bool = False
) -> APIResult:
    raw = response if isinstance(response, dict) else response.model_dump(mode="json", exclude_none=True)
    output = _Output(temporary)
    metadata = _fields(raw, "status", "model", "created", "updated")
    if stored and isinstance(raw.get("id"), str):
        metadata["interaction_id"] = raw["id"]
    for info in _items(raw.get("errors")):
        output.errors.append(_redacted_details(_mapping(info)))
    for step in _items(raw.get("steps")):
        kind = _mapping(step).get("type")
        if kind == "google_search_call":
            output.grounded = True
            queries = _mapping(step.get("arguments")).get("queries")
            output.queries.extend(q for q in _items(queries) if isinstance(q, str))
        elif kind == "google_search_result":
            output.grounded = True
            for item in _items(step.get("result")):
                widget = _mapping(item).get("search_suggestions")
                if widget:
                    output.suggestions.append(widget)
        elif kind == "model_output":
            if step.get("error"):
                output.errors.append(_redacted_details(_mapping(step["error"])))
            for part in _items(step.get("content")):
                if _mapping(part).get("type") == "text":
                    output.text(part)
                elif _mapping(part).get("type") == "image":
                    output.image(part)
    if raw.get("status") != "completed" and not output.errors:
        output.errors.append({"code": raw.get("status") or "missing_status"})
    refusal = next(
        (info for info in output.errors if _safety(str(info.get("code")), str(info.get("message")))),
        None,
    )
    return output.finish(metadata, _mapping(raw.get("usage")), attempts, interactions=True, refused=refusal)


def parse_content(response: Any, attempts: int = 1, *, temporary: bool = False) -> APIResult:
    # Preserve decoded SDK bytes. JSON-mode pydantic dumps can convert these
    # into URL-safe base64. A Batch JSONL response already contains base64.
    raw = (
        response
        if isinstance(response, dict)
        else response.model_dump(mode="python", by_alias=True, exclude_none=True)
    )
    output = _Output(temporary)
    metadata = _fields(raw, "modelVersion", "responseId", "promptFeedback")
    metadata["candidates"] = []
    feedback = _mapping(raw.get("promptFeedback"))
    block = feedback.get("blockReason")
    refusal = None
    if block and block != "BLOCK_REASON_UNSPECIFIED":
        refusal = {**feedback, "code": block, "message": feedback.get("blockReasonMessage")}
    for candidate in _items(raw.get("candidates")):
        candidate = _mapping(candidate)
        result = _fields(candidate, "index", "finishReason", "finishMessage", "safetyRatings")
        metadata["candidates"].append(result)
        reason, message = result.get("finishReason"), result.get("finishMessage")
        if reason and reason not in ("STOP", "NO_IMAGE", "FINISH_REASON_UNSPECIFIED"):
            if _safety(reason):
                refusal = {**result, "code": reason, "message": message}
            else:
                output.errors.append({"code": reason, "message": message})
        for part in _items(_mapping(candidate.get("content")).get("parts")):
            if not isinstance(part, dict) or part.get("thought"):
                continue
            if "text" in part:
                output.text(part)
            if "inlineData" in part:
                output.image(_mapping(part["inlineData"]))
            if "fileData" in part:
                output.malformed = True  # Never dereference arbitrary response URLs.
        grounding = _mapping(candidate.get("groundingMetadata"))
        if grounding:
            output.grounded = True
            html = _mapping(grounding.get("searchEntryPoint")).get("renderedContent")
            if html:
                output.suggestions.append(html)
            for chunk in _items(grounding.get("groundingChunks")):
                source = _mapping(_mapping(chunk).get("web"))
                if source:
                    output.sources.append({"url": source.get("uri"), "title": source.get("title")})
                image = _mapping(_mapping(chunk).get("image"))
                for field in ("sourceUri", "imageUri"):
                    if image.get(field):
                        output.sources.append(
                            {
                                "url": image[field],
                                "title": image.get("title") if field == "sourceUri" else None,
                            }
                        )
        output.queries.extend(q for q in _items(grounding.get("webSearchQueries")) if isinstance(q, str))
    if not raw.get("candidates") and not feedback:
        output.malformed = True
    return output.finish(
        metadata,
        _mapping(raw.get("usageMetadata")),
        attempts,
        interactions=False,
        request_id=raw.get("responseId"),
        refused=refusal,
    )
