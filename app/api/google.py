"""Google Gemini Developer API. Only the workbench may retry a rejected request."""

from __future__ import annotations

import base64
import logging
import threading
from pathlib import Path
from typing import Any, Callable

from google import genai
from google.genai import types
from google.genai.client import DebugConfig

from app.api.contracts import APIResult
from app.api.errors import WorkbenchError
from app.api.google_response import google_error, parse_content, parse_interaction, retry_delay
from app.config import Settings
from app.models.capabilities import Registry
from app.models.spec import GenerationSpec, GoogleOptions
from app.processing.images import MAX_IMAGE_BYTES, ImageDataError, inspect_bytes
from app.storage.security import register_secret

DEVELOPER_API = "https://generativelanguage.googleapis.com"


def developer_client(
    api_key: str, settings: Settings, *, response_hook: Callable | None = None
) -> genai.Client:
    # Explicit key and endpoint. Never inherit the Enterprise endpoint, ambient
    # credentials, debug recording, or the SDK's default retry policy.
    if not api_key or not api_key.strip():
        raise WorkbenchError(
            "authentication",
            "Configure your Gemini Developer API key under Provider connections / API-key settings.",
        )
    register_secret(api_key)
    # Prevent GOOGLE_GENAI_DEBUG from dumping prompts and HTTP headers.
    logging.getLogger("google.genai").setLevel(logging.WARNING)
    return genai.Client(
        enterprise=False,
        api_key=api_key,
        debug_config=DebugConfig(client_mode=None),
        http_options=types.HttpOptions(
            api_version="v1beta",
            base_url=DEVELOPER_API,
            timeout=max(1, int(settings.timeout_seconds * 1000)),
            retry_options=types.HttpRetryOptions(attempts=1),
            client_args={"event_hooks": {"response": [response_hook]}} if response_hook else None,
        ),
    )


def available_models(api_key: str) -> set[str]:
    """List models visible to this key. This does not qualify generation or billing."""
    client = developer_client(api_key, Settings(timeout_seconds=20))
    try:
        return {
            model.name.removeprefix("models/")
            for model in client.models.list(config={"page_size": 100})
            if model.name
        }
    except Exception as exc:
        raise google_error(exc, paid=False) from None
    finally:
        client.close()


def _options(spec: GenerationSpec) -> GoogleOptions:
    if spec.provider != "google" or spec.google is None:
        raise ValueError("Choose a Google model and its generation settings.")
    return spec.google


def effective_prompt(spec: GenerationSpec) -> str:
    """Exactly what will be submitted. Only explicit analysis tasks add instructions."""
    options = _options(spec)
    if options.task == "image":
        return spec.prompt
    instructions = {
        "layers": (
            f"Split the source into exactly {options.layer_count} aligned full-canvas PNG images. "
            "Return the filled-in opaque background first, then each isolated element in stacking "
            "order with transparent surroundings. Preserve original placement, scale and framing. "
            "Do not combine the layers into a grid."
        ),
        "segment": (
            "Isolate each requested subject on its own transparent PNG canvas. Keep the source "
            "color, scale and position, including fine edges. Make everything else transparent."
        ),
        "segmentation_map": (
            "Return a pixel-aligned RGB segmentation map. Fill each requested region with a distinct "
            "solid color on black. Exclude labels, shading and source texture."
        ),
        "depth": (
            "Return a pixel-aligned RGB depth map with a continuous gradient. Use these color stops "
            "in meters. Black 0, dark red 0.38, red 0.80, orange 1.28, yellow 1.83, lime 2.47, "
            "green 3.23, aquamarine 4.14, cyan 5.28, sky blue 6.73, blue 8.71, violet 11.6, "
            "magenta 16.5, pink 27.4, pale pink 50, white infinity. Exclude textures and shadows."
        ),
        "normals": (
            "Return a pixel-aligned camera-space surface normal map. X points right, Y points up "
            "and Z points toward the camera. Encode unit normals as RGB using 127.5 times "
            "(1 - X, 1 + Y, 1 + Z). Omit textures and lighting."
        ),
    }
    if options.task not in instructions:
        raise ValueError("Unknown Gemini image task.")
    return f"{instructions[options.task]}\n\n{spec.prompt}"


def _references(spec: GenerationSpec, paths: list[Path]) -> list[tuple[str, bytes]]:
    options = _options(spec)
    if len(paths) != len(spec.reference_ids):
        raise ValueError("Reference IDs and files do not match.")
    # For a native follow-up the first reference is already in the interaction.
    selected = paths[1:] if options.conversation == "continue" else paths
    result = []
    try:
        for path in selected:
            if path.stat().st_size > MAX_IMAGE_BYTES:
                raise ImageDataError("Reference exceeds the inline image size limit.")
            raw = path.read_bytes()
            info = inspect_bytes(raw)
            result.append((f"image/{info.format}", raw))
    except ImageDataError as exc:
        raise WorkbenchError("parameters", f"Invalid Google image reference. {exc}") from None
    except OSError:
        raise WorkbenchError("filesystem", "Check access to the reference images. No request sent.") from None
    return result


def content_request(spec: GenerationSpec, paths: list[Path], *, jsonl: bool = False) -> dict:
    """Shared generateContent wire format for standard requests and Batch JSONL."""
    options = _options(spec)
    if options.conversation != "off" or options.task != "image" or options.background != "auto":
        raise ValueError("This configuration needs Google's standard Interactions endpoint.")
    # The synchronous SDK expects bytes and does the base64 conversion itself.
    parts = [
        {"inlineData": {"mimeType": mime, "data": base64.b64encode(data).decode("ascii") if jsonl else data}}
        for mime, data in _references(spec, paths)
    ]
    parts.append({"text": effective_prompt(spec)})
    config: dict[str, Any] = {"responseModalities": ["TEXT", "IMAGE"] if options.include_text else ["IMAGE"]}
    image_config = {}
    if options.aspect_ratio != "auto":
        image_config["aspectRatio"] = options.aspect_ratio
    # The original and Lite models have a fixed tier, not an imageSize control.
    if spec.model not in {"gemini-2.5-flash-image", "gemini-3.1-flash-lite-image"}:
        image_config["imageSize"] = options.image_size
    if image_config:
        config["imageConfig"] = image_config
    if options.thinking_level:
        config["thinkingConfig"] = {"thinkingLevel": options.thinking_level.upper()}
    request = {"contents": [{"role": "user", "parts": parts}], "generationConfig": config}
    if options.grounding:
        request["tools"] = [{"googleSearch": {}}]
    return request


def _interaction_request(spec: GenerationSpec, paths: list[Path], previous_id: str | None) -> dict:
    options = _options(spec)
    image = {"type": "image", "image_size": options.image_size}
    if options.aspect_ratio != "auto":
        image["aspect_ratio"] = options.aspect_ratio
    if options.background != "auto":
        image["background"] = options.background
    if options.task == "segment":
        if options.background == "opaque":
            raise ValueError("Object extraction needs a transparent canvas.")
        image["background"] = "transparent"
    if options.task != "image" or options.background == "transparent":
        image["mime_type"] = "image/png"
    inputs = [
        {"type": "image", "mime_type": mime, "data": base64.b64encode(data).decode("ascii")}
        for mime, data in _references(spec, paths)
    ]
    inputs.append({"type": "text", "text": effective_prompt(spec)})
    request: dict[str, Any] = {
        "model": spec.model,
        "input": inputs,
        "response_format": [{"type": "text"}, image] if options.include_text else image,
        "store": options.conversation in ("start", "continue"),
        "automatic_continuation": False,
    }
    if options.conversation == "continue":
        if not previous_id or not paths:
            raise ValueError("Select a saved Gemini conversation image as the first reference.")
        request["previous_interaction_id"] = previous_id
    if options.thinking_level:
        request["generation_config"] = {"thinking_level": options.thinking_level}
    if options.grounding:
        request["tools"] = [{"type": "google_search"}]
    return request


class GoogleImageAPI:
    def __init__(
        self,
        api_key: str,
        registry: Registry,
        settings: Settings,
        client=None,
        *,
        previous_interaction_id: str | None = None,
    ):
        self.registry = registry
        self.settings = settings
        self.previous_interaction_id = previous_interaction_id
        self.owns_client = client is None
        self.client = developer_client(api_key, settings) if client is None else client

    def close(self) -> None:
        if self.owns_client:
            self.client.close()

    def run(
        self,
        spec: GenerationSpec,
        reference_paths: list[Path],
        cancel: threading.Event,
        on_attempt: Callable[[int], None],
        on_preview: Callable[[str], None],
    ) -> APIResult:
        return self._run(spec, reference_paths, cancel, on_attempt, temporary=False)

    def run_search(self, spec, cancel, on_attempt) -> APIResult:
        """One explicitly requested browser display. No stored turns or edit sources."""
        return self._run(spec, [], cancel, on_attempt, temporary=True)

    def _run(self, spec, reference_paths, cancel, on_attempt, *, temporary: bool) -> APIResult:
        _options(spec)
        self.registry.validate(spec, temporary_search=temporary)
        endpoint = self.registry.get(spec.model)["standard_api"]
        if endpoint == "interactions":
            request = _interaction_request(spec, reference_paths, self.previous_interaction_id)
            submit = self.client.interactions.create
        elif endpoint == "generateContent":
            body = content_request(spec, reference_paths)
            request = {
                "model": spec.model,
                "contents": [types.Content.model_validate(content) for content in body["contents"]],
                "config": types.GenerateContentConfig(
                    **body["generationConfig"],
                    tools=body.get("tools"),
                    automatic_continuation=False,
                    automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
                ),
            }
            submit = self.client.models.generate_content
        else:
            raise ValueError("Unrecognized Gemini generation endpoint.")

        attempt = 0
        while not cancel.is_set():
            attempt += 1
            on_attempt(attempt)
            if cancel.is_set():
                break
            try:
                result = submit(**request)
            except Exception as exc:
                error = google_error(exc, paid=True)
                if not error.retryable or attempt > self.settings.max_retries:
                    raise error from None
                delay = retry_delay(exc, attempt)
                if delay is None:
                    raise error from None
                cancel.wait(delay)
                continue
            # Nothing downstream of an SDK response is a reason to pay again.
            try:
                if endpoint == "interactions":
                    return parse_interaction(result, attempt, stored=request["store"], temporary=temporary)
                return parse_content(result, attempt, temporary=temporary)
            except Exception:
                raise WorkbenchError(
                    "malformed_response",
                    "Google replied but the response could not be decoded. Check usage before resubmitting.",
                    uncertain=True,
                ) from None
        raise WorkbenchError("cancelled", "Locally cancelled before sending a Google request.")
