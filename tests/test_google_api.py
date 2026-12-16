"""Contract tests against the installed official SDK. Every HTTP request is intercepted."""

from __future__ import annotations

import base64
import io
import json
import time
from threading import Event
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from google import genai
from PIL import Image

from app.api.errors import WorkbenchError
from app.api.google import GoogleImageAPI, available_models, effective_prompt
from app.api.google_batch import GoogleBatchAPI, build_batch_line, parse_batch_line
from app.api.google_response import parse_content, parse_interaction
from app.config import Settings
from app.models.spec import DEFAULT_GOOGLE_MODEL, GenerationSpec, GoogleOptions


@pytest.fixture
def wire(monkeypatch, registry):
    """Use real SDK validators, encoders, retry and response logic, with no network."""
    original = genai.Client
    transport = SimpleNamespace(key=uuid4().hex, requests=[], replies=[], registry=registry)
    monkeypatch.setenv("GOOGLE_GENAI_CLIENT_MODE", "record")
    monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", "https://example.invalid")
    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "true")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)

    def handle(request):
        assert request.url.host == "generativelanguage.googleapis.com"
        if request.url.path != "/upload/resumable":
            assert request.headers["x-goog-api-key"] == transport.key
        transport.requests.append(request)
        reply = transport.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply if isinstance(reply, httpx.Response) else httpx.Response(200, json=reply)

    def client(**kwargs):
        options = kwargs["http_options"]
        assert options.retry_options.attempts == 1
        assert kwargs["debug_config"].client_mode is None
        options.httpx_client = httpx.Client(
            transport=httpx.MockTransport(handle), **(options.client_args or {})
        )
        options.httpx_async_client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
        return original(**kwargs)

    monkeypatch.setattr(genai, "Client", client)
    return transport


def _run(wire, spec, paths=(), *, previous=None, retries=0, cancel=None, attempts=None):
    adapter = GoogleImageAPI(
        wire.key, wire.registry, Settings(max_retries=retries), previous_interaction_id=previous
    )
    try:
        return adapter.run(
            spec,
            list(paths),
            cancel or Event(),
            attempts.append if attempts is not None else lambda _: None,
            lambda _: pytest.fail("Google does not use OpenAI preview streaming."),
        )
    finally:
        adapter.close()


def _b64(data):
    return base64.b64encode(data).decode("ascii")


def _bytes(artifact):
    return (
        artifact.data if isinstance(artifact.data, bytes) else base64.b64decode(artifact.data, validate=True)
    )


def _interaction(*images):
    return {
        "id": "opaque-conversation",
        "status": "completed",
        "model": DEFAULT_GOOGLE_MODEL,
        "steps": [
            {
                "type": "model_output",
                "content": [
                    {"type": "text", "text": f"Layer {index}"},
                    {"type": "image", "mime_type": "image/png", "data": _b64(image)},
                ],
            }
            for index, image in enumerate(images)
        ],
        "usage": {
            "total_input_tokens": 25,
            "total_output_tokens": 77,
            "total_thought_tokens": 3,
            "total_tool_use_tokens": 2,
            "total_tokens": 107,
            "input_tokens_by_modality": [
                {"modality": "text", "tokens": 5},
                {"modality": "image", "tokens": 20},
            ],
            "output_tokens_by_modality": [
                {"modality": "image", "tokens": 75},
                {"modality": "text", "tokens": 2},
            ],
        },
    }


def _content(image):
    return {
        "responseId": "content-request",
        "modelVersion": "provider-version",
        "candidates": [
            {
                "finishReason": "STOP",
                "content": {
                    "role": "model",
                    "parts": [
                        {"thought": True, "text": "private thought"},
                        {"text": "A caption"},
                        {"inlineData": {"mimeType": "image/png", "data": _b64(image)}},
                    ],
                },
            }
        ],
        "usageMetadata": {
            "promptTokenCount": 27,
            "candidatesTokenCount": 70,
            "thoughtsTokenCount": 5,
            "totalTokenCount": 102,
            "promptTokensDetails": [{"modality": "TEXT", "tokenCount": 27}],
            "candidatesTokensDetails": [
                {"modality": "IMAGE", "tokenCount": 69},
                {"modality": "TEXT", "tokenCount": 1},
            ],
        },
    }


def test_interactions_wire_preserves_alpha_order_usage_and_privacy(wire, tmp_path, png_bytes):
    data = io.BytesIO()
    Image.new("RGBA", (11, 8), (56, 12, 148, 45)).save(data, "PNG")
    alpha = data.getvalue()
    first, second = tmp_path / "first.jpg", tmp_path / "second.webp"
    first.write_bytes(png_bytes)
    second.write_bytes(alpha)
    spec = GenerationSpec.for_google(
        "Keep their order.",
        reference_ids=("first", "second"),
        options=GoogleOptions(background="transparent", image_size="8K", thinking_level="high"),
    )
    wire.replies.append(_interaction(alpha, png_bytes))
    result = _run(wire, spec, [first, second])
    assert len(wire.requests) == 1
    request = wire.requests[0]
    assert request.url.path == "/v1beta/interactions"
    payload = json.loads(request.content)
    assert payload["model"] == spec.model and payload["store"] is False
    assert "tools" not in payload and "previous_interaction_id" not in payload
    assert payload["response_format"] == [
        {"type": "text"},
        {
            "type": "image",
            "background": "transparent",
            "image_size": "8K",
            "aspect_ratio": "1:1",
            "mime_type": "image/png",
        },
    ]
    assert payload["generation_config"]["thinking_level"] == "high"
    assert payload["input"][0]["type"] == "user_input"
    assert payload["input"][0]["content"] == [
        {"type": "image", "mime_type": "image/png", "data": _b64(png_bytes)},
        {"type": "image", "mime_type": "image/png", "data": _b64(alpha)},
        {"type": "text", "text": spec.prompt},
    ]
    assert result.error is None
    assert [_bytes(item) for item in result.artifacts] == [alpha, png_bytes]
    assert [item.mime_type for item in result.artifacts] == ["image/png", "image/png"]
    assert result.request_id is None
    assert result.body["commentary"] == "Layer 0\nLayer 1"
    assert [part["type"] for part in result.body["parts"]] == ["text", "image", "text", "image"]
    assert result.body["usage"] == {
        "input_tokens": 25,
        "input_tokens_details": {"text_tokens": 5, "image_tokens": 20},
        "output_tokens": 77,
        "output_tokens_details": {"image_tokens": 75, "text_tokens": 2},
        "reasoning_tokens": 3,
        "tool_tokens": 2,
        "total_tokens": 107,
    }
    encoded = json.dumps(result.body)
    for denied in (wire.key, "opaque-conversation", _b64(alpha), _b64(png_bytes)):
        assert denied not in encoded


@pytest.mark.parametrize(
    "model", ["gemini-nano-banana-2.1", "gemini-3.1-flash-lite-image", "gemini-2.5-flash-image"]
)
def test_generate_content_wire_and_batch_are_equivalent(wire, tmp_path, png_bytes, model):
    source = tmp_path / "source.png"
    source.write_bytes(png_bytes)
    options = GoogleOptions(aspect_ratio="auto", image_size="2K" if model.endswith("2.1") else "1K")
    spec = GenerationSpec.for_google("Edit", model=model, reference_ids=("source",), options=options)
    wire.replies.append(_content(png_bytes))
    result = _run(wire, spec, [source])
    assert wire.requests[0].url.path == f"/v1beta/models/{model}:generateContent"
    payload = json.loads(wire.requests[0].content)
    batch = build_batch_line(spec, [source], "row-a")
    # The SDK can use URL-safe base64 while JSONL uses the standard alphabet.
    ref = payload["contents"][0]["parts"][0]["inlineData"]
    ref["data"] = _b64(base64.urlsafe_b64decode(ref["data"]))
    if "mime_type" in ref:  # SDK Blob uses the equivalent protobuf field alias.
        ref["mimeType"] = ref.pop("mime_type")
    assert batch == {"key": "row-a", "request": payload}
    config = payload["generationConfig"]
    assert config["responseModalities"] == ["TEXT", "IMAGE"]
    assert config.get("imageConfig") == ({"imageSize": "2K"} if model.endswith("2.1") else None)
    assert payload["contents"][0]["parts"][0]["inlineData"] == {
        "mimeType": "image/png",
        "data": _b64(png_bytes),
    }
    assert result.error is None and result.request_id == "content-request"
    assert _bytes(result.artifacts[0]) == png_bytes
    assert result.body["commentary"] == "A caption"
    assert "private thought" not in json.dumps(result.body)
    assert result.body["usage"] == {
        "input_tokens": 27,
        "input_tokens_details": {"text_tokens": 27},
        "output_tokens": 70,
        "output_tokens_details": {"image_tokens": 69, "text_tokens": 1},
        "reasoning_tokens": 5,
        "total_tokens": 102,
    }


@pytest.mark.parametrize("model,size", [("gemini-3-pro-image", "4K"), ("gemini-3.1-flash-image", "512")])
def test_interactions_native_continuation_has_explicit_parent(wire, tmp_path, png_bytes, model, size):
    options = GoogleOptions(conversation="continue", image_size=size, include_text=False, aspect_ratio="auto")
    spec = GenerationSpec.for_google(
        "Refine again", model=model, options=options, reference_ids=("parent", "new")
    )
    src = tmp_path / "new.png"
    src.write_bytes(png_bytes)
    paths = [tmp_path / "not-uploaded.png", src]
    with pytest.raises(ValueError, match="conversation"):
        _run(wire, spec, paths)
    assert not wire.requests
    wire.replies.append(_interaction(png_bytes))
    result = _run(wire, spec, paths, previous="prior-handle")
    body = json.loads(wire.requests[0].content)
    assert body["store"] is True and body["previous_interaction_id"] == "prior-handle"
    assert body["response_format"] == {"type": "image", "image_size": size}
    assert len(body["input"][0]["content"]) == 2
    assert result.body["interaction_id"] == "opaque-conversation"
    assert result.request_id is None


@pytest.mark.parametrize("task", ["layers", "segment", "segmentation_map", "depth", "normals"])
def test_native_task_has_exact_reviewed_prompt_and_png(tmp_path, png_bytes, task):
    from app.api.google import _interaction_request

    source = tmp_path / "input"
    source.write_bytes(png_bytes)
    options = GoogleOptions(task=task, layer_count=5, include_text=False)
    spec = GenerationSpec.for_google("The red flowers", options=options, reference_ids=("parent",))
    request = _interaction_request(spec, [source], None)
    assert request["input"][-1]["text"] == effective_prompt(spec)
    assert effective_prompt(spec).endswith(spec.prompt)
    assert request["response_format"]["mime_type"] == "image/png"
    if task == "segment":
        assert request["response_format"]["background"] == "transparent"
    if task == "layers":
        assert "5" in effective_prompt(spec) and "background" not in request["response_format"]
    with pytest.raises(ValueError, match="Interactions"):
        build_batch_line(spec, [source], "row")


@pytest.mark.parametrize("model", [DEFAULT_GOOGLE_MODEL, "gemini-2.5-flash-image"])
@pytest.mark.parametrize(
    "status,reason,message,expected,uncertain",
    [
        (400, "INVALID_ARGUMENT", "API key expired", "authentication", False),
        (400, "INVALID_ARGUMENT", "The mask is invalid", "parameters", False),
        (403, "PERMISSION_DENIED", "Billing required", "credits", False),
        (404, "NOT_FOUND", "Model not available", "unavailable", False),
        (400, "SAFETY", "Policy restriction", "moderation", False),
        (503, "UNAVAILABLE", "Temporarily unavailable", "server", True),
        (503, "UNAVAILABLE", "Billing service down", "server", True),
        (408, "DEADLINE_EXCEEDED", "API key lookup timeout", "timeout", True),
    ],
)
def test_http_errors_are_classified_and_redacted(wire, model, status, reason, message, expected, uncertain):
    wire.replies.append(
        httpx.Response(
            status,
            json={
                "error": {
                    "code": status,
                    "status": reason,
                    "message": f"{message} {wire.key}",
                }
            },
            headers={"x-request-id": "trace"},
        )
    )
    with pytest.raises(WorkbenchError) as caught:
        _run(wire, GenerationSpec.for_google("Generate", model=model), retries=2)
    error = caught.value
    assert error.category == expected and error.uncertain is uncertain
    assert error.request_id == "trace" and error.provider_message.startswith(message)
    assert wire.key not in json.dumps(error.to_dict())
    assert len(wire.requests) == 1


@pytest.mark.parametrize("model", [DEFAULT_GOOGLE_MODEL, "gemini-2.5-flash-image"])
def test_timeout_never_replays_but_rate_limit_allows_one_cancellable_retry(wire, model, png_bytes):
    spec = GenerationSpec.for_google("Generate", model=model)
    wire.replies.append(httpx.ReadTimeout("read timed out"))
    with pytest.raises(WorkbenchError) as caught:
        _run(wire, spec, retries=2)
    assert caught.value.category == "timeout" and caught.value.uncertain
    assert len(wire.requests) == 1
    wire.replies.extend(
        [
            httpx.Response(429, json={"error": {"code": 429, "status": "RESOURCE_EXHAUSTED"}}),
            _interaction(png_bytes) if model == DEFAULT_GOOGLE_MODEL else _content(png_bytes),
        ]
    )
    attempts, delays = [], []
    event = SimpleNamespace(is_set=lambda: False, wait=delays.append)
    result = _run(wire, spec, retries=1, attempts=attempts, cancel=event)
    assert result.error is None and attempts == [1, 2] and delays == [1]
    assert len(wire.requests) == 3
    cancel = Event()
    cancel.set()
    with pytest.raises(WorkbenchError, match="cancelled"):
        _run(wire, spec, cancel=cancel)
    assert len(wire.requests) == 3


def test_model_availability_is_a_read_only_list(wire):
    wire.replies.append({"models": [{"name": "models/gemini-2.5-flash-image"}, {"name": "models/other"}]})
    assert available_models(wire.key) == {"gemini-2.5-flash-image", "other"}
    assert [(r.method, r.url.path) for r in wire.requests] == [("GET", "/v1beta/models")]


def test_text_only_safety_partial_and_invalid_outputs(png_bytes):
    no_image = parse_interaction(
        {
            "status": "completed",
            "steps": [{"type": "model_output", "content": [{"type": "text", "text": "Please clarify."}]}],
        }
    )
    assert no_image.error.category == "no_image"
    assert no_image.body["commentary"] == "Please clarify." and not no_image.body["usage"]
    refusal = parse_interaction(
        {
            "status": "failed",
            "errors": [{"code": "safety", "message": "Rejected."}],
            "usage": {"total_input_tokens": 22},
        }
    )
    assert refusal.error.category == "moderation"
    assert refusal.error.provider_message == "Rejected."
    assert refusal.body["usage"] == {"input_tokens": 22}
    data = _content(png_bytes)
    data["candidates"][0]["content"]["parts"].append({"inlineData": {"mimeType": "image/png"}})
    partial = parse_content(data)
    assert partial.error.category == "partial_response"
    assert _bytes(partial.artifacts[0]) == png_bytes
    assert parse_content({}).error.category == "malformed_response"


def test_auto_saved_google_results_never_contain_grounded_material(png_bytes):
    data = _interaction(png_bytes)
    data["steps"].append({"type": "google_search_call", "arguments": {"queries": ["one", "two"]}})
    data["steps"].append({"type": "google_search_result", "result": [{"search_suggestions": "<html>"}]})
    result = parse_interaction(data, stored=True)
    assert not result.artifacts and result.error.category == "grounding"
    assert result.body["usage"]["search_queries"] == 2 and result.body["commentary"] == ""
    assert "interaction_id" not in result.body and "suggestions" not in json.dumps(result.body)
    with pytest.raises(ValueError, match="Search"):
        build_batch_line(
            GenerationSpec.for_google("Look it up", options=GoogleOptions(grounding=True)), [], "a"
        )


def _job(state):
    return {
        "name": "batches/unit-123",
        "metadata": {
            "displayName": "workbench-local-id",
            "state": "BATCH_STATE_" + state,
            "model": "models/" + DEFAULT_GOOGLE_MODEL,
            "inputConfig": {"fileName": "files/request-123"},
        },
    }


def test_batch_sdk_roundtrip_across_clients(wire, tmp_path, png_bytes):
    batch = GoogleBatchAPI(wire.key, Settings(), model=DEFAULT_GOOGLE_MODEL)
    source = tmp_path / "job.jsonl"
    spec = GenerationSpec.for_google("Three toy boats", options=GoogleOptions(thinking_level="high"))
    source.write_text(json.dumps(build_batch_line(spec, [], "item-1")) + "\n", encoding="utf-8")
    wire.replies.extend(
        [
            httpx.Response(
                200,
                headers={"x-goog-upload-url": "https://generativelanguage.googleapis.com/upload/resumable"},
            ),
            httpx.Response(
                200, headers={"x-goog-upload-status": "final"}, json={"file": {"name": "files/request-123"}}
            ),
            _job("PENDING"),
        ]
    )
    try:
        uploaded = batch.upload(source, "batch")
        assert uploaded == "files/request-123"
        assert wire.requests[1].content == source.read_bytes()
        job = batch.create(uploaded, f"models/{spec.model}:batchGenerateContent", "local-id", "experiment-id")
        assert job["id"] == "batches/unit-123" and job["model"] == DEFAULT_GOOGLE_MODEL
        assert job["status"] == "pending" and job["input_file_id"] == uploaded
        create = wire.requests[-1]
        assert create.url.path == f"/v1beta/models/{spec.model}:batchGenerateContent"
        assert json.loads(create.content)["batch"] == {
            "displayName": "workbench-local-id",
            "inputConfig": {"fileName": uploaded},
        }
    finally:
        batch.close()
    batch = GoogleBatchAPI(wire.key, Settings(), model=DEFAULT_GOOGLE_MODEL)
    completed = _job("SUCCEEDED")
    completed["metadata"]["output"] = {"responsesFile": "files/responses-1"}
    line = {"key": "item-1", "response": _content(png_bytes)}
    line["response"]["candidates"][0]["content"]["parts"].append(
        {"inlineData": {"mimeType": "image/png", "data": _b64(png_bytes)}}
    )
    wire.replies.extend(
        [
            {"operations": [_job("RUNNING")]},
            completed,
            httpx.Response(200, content=(json.dumps(line) + "\n").encode()),
        ]
    )
    try:
        found = batch.find("local-id")
        assert len(found) == 1 and found[0]["status"] == "in_progress"
        done = batch.retrieve(found[0]["id"])
        assert done["status"] == "completed" and done["output_file_id"] == "files/responses-1"
        destination = tmp_path / "out.jsonl"
        batch.download(done["output_file_id"], destination)
        output = parse_batch_line(json.loads(destination.read_text("utf-8")))
        assert len(output.artifacts) == 2 and all(_bytes(a) == png_bytes for a in output.artifacts)
        assert output.body["usage"]["total_tokens"] == 102
        assert not destination.with_suffix(".part").exists()
        assert not wire.replies
    finally:
        batch.close()


def test_batch_error_cancel_ownership_and_no_paid_replay(wire):
    batch = GoogleBatchAPI(wire.key, Settings(max_retries=3), model=DEFAULT_GOOGLE_MODEL)
    remote = _job("FAILED")
    remote["metadata"].pop("inputConfig")
    remote["error"] = {"code": 9, "message": f"Invalid image {wire.key}", "request": {"private": "secret"}}
    wire.replies.extend([remote, httpx.Response(204), _job("CANCELLED"), httpx.ReadTimeout("unknown create")])
    try:
        record = batch.retrieve("batches/unit-123")
        assert record["status"] == "failed" and "input_file_id" not in record
        assert record["error"] == {"code": 9, "message": "Invalid image [REDACTED]"}
        assert batch.cancel("batches/unit-123")["status"] == "cancelled"
        assert wire.requests[1].url.path == "/v1beta/batches/unit-123:cancel"
        with pytest.raises(ValueError, match="endpoint"):
            batch.create("files/input", "unexpected", "local-id", "exp")
        with pytest.raises(WorkbenchError) as caught:
            batch.create("files/input", f"models/{batch.model}:batchGenerateContent", "local-id", "exp")
        assert caught.value.uncertain and len(wire.requests) == 4
        with pytest.raises(WorkbenchError, match="resource name"):
            batch.retrieve("batches/../unrelated")
        assert len(wire.requests) == 4
    finally:
        batch.close()


def test_batch_distinguishes_item_errors_and_provider_blocks():
    failure = parse_batch_line({"key": "bad", "error": {"code": 3, "message": "Invalid parameter"}})
    assert failure.error.category == "batch" and failure.body["error"]["code"] == 3
    blocked = parse_batch_line(
        {
            "key": "blocked",
            "response": {
                "promptFeedback": {"blockReason": "SAFETY", "blockReasonMessage": "Blocked by Google"},
                "usageMetadata": {"promptTokenCount": 9},
            },
        }
    )
    assert blocked.error.category == "moderation"
    assert blocked.error.provider_message == "Blocked by Google"
    assert blocked.body["usage"] == {"input_tokens": 9}


def test_sdk_workbench_roundtrip_stored_handle_is_local_and_files_remain_exact(config, wire, png_bytes):
    from app.experiments import Run
    from app.service import Workbench

    config.credentials_for("google").set(wire.key, remember=False)
    workbench = Workbench(config)
    try:
        refs = ()
        for operation in ("start", "continue"):
            spec = GenerationSpec.for_google(
                "Refine the teacup", options=GoogleOptions(conversation=operation), reference_ids=refs
            )
            wire.replies.append(_interaction(png_bytes))
            plan = workbench.prepare("Gemini offline smoke", [Run(spec, 1, 1)])
            assert plan.total > 0
            experiment = workbench.submit(plan.id, confirmed=True)
            deadline = time.monotonic() + 20
            while workbench.snapshot()["status"] in ("queued", "running") and time.monotonic() < deadline:
                time.sleep(0.05)
            snapshot = workbench.snapshot()
            assert snapshot["status"] == "completed", snapshot["message"]
            assert "opaque-conversation" not in json.dumps(snapshot)
            (record,) = workbench.repo.requests(experiment)
            assert record["response"]["interaction_id"] == "opaque-conversation"
            assert record["response"]["usage"]["total_tokens"] == 107
            assert record["calculated_cost"] > 0 and record["status"] == "succeeded"
            (saved,) = workbench.repo.images(experiment=experiment)
            assert workbench.repo.image_path(saved["id"]).read_bytes() == png_bytes
            assert workbench.repo.image(saved["id"])["parent_image_id"] == (refs[0] if refs else None)
            refs = (saved["id"],)
        assert len(wire.requests) == 2
        first, second = [json.loads(request.content) for request in wire.requests]
        assert first["store"] is True and "previous_interaction_id" not in first
        assert second["previous_interaction_id"] == "opaque-conversation"
        assert _b64(png_bytes) not in json.dumps(second)
    finally:
        workbench.close()


def test_no_model_substitution_ambient_credentials_or_search_fallback(wire, monkeypatch, tmp_path):
    monkeypatch.setenv("GOOGLE_API_KEY", uuid4().hex)
    monkeypatch.setenv("GEMINI_API_KEY", uuid4().hex)
    with pytest.raises(ValueError, match="grounding"):
        _run(wire, GenerationSpec.for_google("Look up", options=GoogleOptions(grounding=True)))
    original = "gemini-2.5-flash-image"
    with pytest.raises(ValueError, match="image size"):
        _run(wire, GenerationSpec.for_google("Paint", model=original, options=GoogleOptions(image_size="4K")))
    invalid = tmp_path / "corrupt.png"
    invalid.write_bytes(b"not an image")
    with pytest.raises(WorkbenchError, match="Invalid Google image reference"):
        _run(wire, GenerationSpec.for_google("Edit", reference_ids=("id",)), [invalid])
    with pytest.raises(WorkbenchError, match="Configure"):
        available_models("")
    assert not wire.requests
    wire.replies.append({"models": [{"name": f"models/{original}"}]})
    assert available_models(wire.key) == {original}


def test_sdk_automatic_continuation_disabled_for_both_endpoints(wire, png_bytes):
    pending = _interaction(png_bytes)
    pending["status"] = "requires_continuation"
    content = _content(png_bytes)
    content["candidates"][0]["finishReason"] = "CONTINUATION"
    content["continuationToken"] = "opaque-next-step"
    wire.replies.extend([pending, content])
    for model in (DEFAULT_GOOGLE_MODEL, "gemini-2.5-flash-image"):
        result = _run(wire, GenerationSpec.for_google("Test", model=model), retries=2)
        assert result.error.category == "partial_response"
        assert _bytes(result.artifacts[0]) == png_bytes
        assert "opaque-next-step" not in json.dumps(result.body)
    assert len(wire.requests) == 2


def test_rate_limit_wait_honors_retry_info_and_can_be_cancelled(wire):
    wire.replies.append(
        httpx.Response(
            429,
            json={
                "error": {
                    "code": 429,
                    "status": "RESOURCE_EXHAUSTED",
                    "message": "Check your plan and billing details.",
                    "details": [{"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "7.5s"}],
                }
            },
        )
    )
    waits = []
    event = SimpleNamespace(is_set=lambda: bool(waits), wait=waits.append)
    with pytest.raises(WorkbenchError, match="cancelled"):
        _run(wire, GenerationSpec.for_google("Paint"), retries=2, cancel=event)
    assert waits == [7.5] and len(wire.requests) == 1


def test_generate_content_webp_reference_reasoning_and_jpeg_response(wire, tmp_path):
    image = Image.new("RGB", (9, 7), (110, 104, 96))
    reference, result = io.BytesIO(), io.BytesIO()
    image.save(reference, format="WEBP")
    image.save(result, format="JPEG")
    source = tmp_path / "reference"
    source.write_bytes(reference.getvalue())
    content = _content(result.getvalue())
    content["candidates"][0]["content"]["parts"][-1]["inlineData"]["mimeType"] = "image/jpeg"
    wire.replies.append(content)
    spec = GenerationSpec.for_google(
        "Lighten",
        model="gemini-nano-banana-2.1",
        reference_ids=("source",),
        options=GoogleOptions(
            thinking_level="medium", aspect_ratio="3:2", image_size="4K", include_text=False
        ),
    )
    output = _run(wire, spec, [source])
    body = json.loads(wire.requests[0].content)
    # The official SDK serializes the nested protobuf field in snake_case.
    thinking = body["generationConfig"]["thinkingConfig"]
    if "thinking_level" in thinking:
        thinking["thinkingLevel"] = thinking.pop("thinking_level")
    assert body["generationConfig"] == {
        "responseModalities": ["IMAGE"],
        "thinkingConfig": {"thinkingLevel": "MEDIUM"},
        "imageConfig": {"aspectRatio": "3:2", "imageSize": "4K"},
    }
    part = body["contents"][0]["parts"][0]["inlineData"]
    assert part.get("mime_type", part.get("mimeType")) == "image/webp"
    assert base64.urlsafe_b64decode(part["data"]) == reference.getvalue()
    assert output.artifacts[0].mime_type == "image/jpeg"
    assert _bytes(output.artifacts[0]) == result.getvalue()


def test_batch_partial_state_and_ambiguous_create_do_not_fake_ownership(wire):
    batch = GoogleBatchAPI(wire.key, Settings(), model=DEFAULT_GOOGLE_MODEL)
    partial = _job("SUCCEEDED")
    partial["metadata"]["state"] = "JOB_STATE_PARTIALLY_SUCCEEDED"
    partial["metadata"]["output"] = {"responsesFile": "files/successes"}
    wire.replies.extend([partial, {"metadata": {"state": "BATCH_STATE_PENDING"}}])
    try:
        result = batch.retrieve("batches/unit-123")
        assert result["status"] == "completed" and result["output_file_id"] == "files/successes"
        assert result["state"] == "JOB_STATE_PARTIALLY_SUCCEEDED"
        with pytest.raises(WorkbenchError) as caught:
            batch.create("files/input", f"models/{batch.model}:batchGenerateContent", "local-id", "exp")
        assert caught.value.uncertain and len(wire.requests) == 2
    finally:
        batch.close()


@pytest.mark.parametrize("model", [DEFAULT_GOOGLE_MODEL, "gemini-nano-banana-2.1"])
def test_google_search_explicit_real_sdk_wire_and_private_output(wire, model, png_bytes):
    interaction = model == DEFAULT_GOOGLE_MODEL
    spec = GenerationSpec.for_google("Example landscape", model=model, options=GoogleOptions(grounding=True))
    widget = '<div><a href="https://example.org/first">source</a></div>'
    if interaction:
        data = _interaction(png_bytes)
        data["steps"][:0] = [
            {"type": "google_search_call", "id": "search-id", "arguments": {"queries": ["one", "two"]}},
            {
                "type": "google_search_result",
                "call_id": "search-id",
                "result": [{"search_suggestions": widget}],
            },
        ]
    else:
        data = _content(png_bytes)
        data["candidates"][0]["groundingMetadata"] = {
            "searchEntryPoint": {"renderedContent": widget},
            "webSearchQueries": ["one", "two"],
            "groundingChunks": [
                {"web": {"uri": "https://example.org/web", "title": "Article"}},
                {
                    "image": {
                        "sourceUri": "https://example.org/gallery",
                        "imageUri": "https://example.org/photo",
                    }
                },
            ],
        }
    wire.replies.append(data)
    client = GoogleImageAPI(wire.key, wire.registry, Settings())
    try:
        with pytest.raises(ValueError, match="Search"):
            client.run(spec, [], Event(), lambda _: None, lambda _: None)
        result = client.run_search(spec, Event(), lambda _: None)
    finally:
        client.close()
    (request,) = wire.requests
    body = json.loads(request.content)
    if interaction:
        assert body["tools"] == [{"type": "google_search"}] and body["store"] is False
    else:
        assert body["tools"] == [{"googleSearch": {}}]
        assert [source["url"] for source in result.temporary.sources] == [
            "https://example.org/web",
            "https://example.org/gallery",
            "https://example.org/photo",
        ]
    assert result.error is None and not result.artifacts and result.temporary.grounded
    assert result.temporary.suggestions == (widget,) and _bytes(result.temporary.images[0]) == png_bytes
    assert set(result.body) == {"usage", "temporary_search"} and result.body["usage"]["search_queries"] == 2
    assert "example.org" not in json.dumps(result.body)


def test_unsolicited_image_citation_suppresses_autosave(png_bytes):
    data = _interaction(png_bytes)
    data["steps"][0]["content"][1]["annotations"] = [
        {"type": "url_citation", "image_url": "https://example.org/photo", "title": "Source"}
    ]
    result = parse_interaction(data)
    assert result.error.category == "grounding" and not result.artifacts
    assert "example.org" not in json.dumps(result.body) and result.body["parts"] == []


@pytest.mark.parametrize("search", [False, True])
def test_cancel_while_recording_attempt_stops_google_dispatch(wire, search):
    spec = GenerationSpec.for_google("Clouds", options=GoogleOptions(grounding=search))
    cancel = Event()
    client = GoogleImageAPI(wire.key, wire.registry, Settings())
    try:
        with pytest.raises(WorkbenchError) as caught:
            if search:
                client.run_search(spec, cancel, lambda _: cancel.set())
            else:
                client.run(spec, [], cancel, lambda _: cancel.set(), lambda _: None)
        assert caught.value.category == "cancelled" and not wire.requests
    finally:
        client.close()
