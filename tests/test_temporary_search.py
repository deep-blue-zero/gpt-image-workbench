"""Exercise the one-time Google Search route locally. No network or live keys."""

import base64
import json
from dataclasses import replace
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.errors import WorkbenchError
from app.api.google_response import parse_interaction
from app.experiments import Run
from app.grounding import register_search_route, render_display
from app.models.spec import GenerationSpec, GoogleOptions
from app.service import Workbench
from app.ui.search import confirmation
from app.ui.views import usage_dashboard

ORIGIN = "http://127.0.0.1:7891"
HEADERS = {
    "Origin": ORIGIN,
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-User": "?1",
    "Sec-Fetch-Site": "same-origin",
}
ROUTE = "/workbench/search"
WIDGET = '<div><a href="https://example.org/one-time" target="_blank">suggestion</a></div>'
PROMPT = 'An image of a "tree" <small>'


def result(png_bytes):
    return parse_interaction(
        {
            "status": "completed",
            "steps": [
                {"type": "google_search_call", "arguments": {"queries": ["grounded-query"]}},
                {"type": "google_search_result", "result": [{"search_suggestions": WIDGET}]},
                {
                    "type": "model_output",
                    "content": [
                        {
                            "type": "text",
                            "text": "ephemeral-answer <script>alert(1)</script>",
                            "annotations": [
                                {
                                    "type": "url_citation",
                                    "url": "https://example.org/source",
                                    "title": "a & b",
                                }
                            ],
                        },
                        {
                            "type": "image",
                            "data": base64.b64encode(png_bytes).decode(),
                            "mime_type": "image/png",
                        },
                    ],
                },
            ],
            "usage": {
                "total_input_tokens": 15,
                "total_output_tokens": 1122,
                "total_thought_tokens": 5,
                "output_tokens_by_modality": [
                    {"modality": "image", "tokens": 1120},
                    {"modality": "text", "tokens": 2},
                ],
            },
        },
        temporary=True,
    )


@pytest.fixture
def temporary(config, png_bytes, monkeypatch):
    key = uuid4().hex
    monkeypatch.setenv("GEMINI_API_KEY", key)
    calls = []

    class Fake:
        def __init__(self, supplied, *_):
            assert supplied == key

        def run_search(self, spec, cancel, on_attempt):
            on_attempt(1)
            calls.append(spec)
            return result(png_bytes)

        def close(self):
            pass

    wb = Workbench(config, google_api_factory=Fake)
    app = FastAPI()
    register_search_route(app, wb, {ORIGIN})
    try:
        with TestClient(app, base_url=ORIGIN) as client:
            yield wb, calls, client
    finally:
        wb.close()


def run(**kwargs):
    return Run(GenerationSpec.for_google(PROMPT, options=GoogleOptions(grounding=True, **kwargs)), 1, 1)


def preview(wb):
    return wb.prepare("Search", [run()], temporary_search=True)


def test_display_once_without_gallery_cache_or_export(temporary, png_bytes):
    wb, calls, client = temporary
    plan = preview(wb)
    html = confirmation(plan)
    assert "required" in html and plan.id in html and "&lt;small&gt;" in html and "<small>" not in html
    with pytest.raises(ValueError, match="matching confirmation"):
        wb.submit(plan.id, True)
    with pytest.raises(ValueError, match="explicitly confirm"):
        wb.submit_search(plan.id, False)
    data = {"plan": plan.id, "confirm": "yes"}
    response = client.post(ROUTE, data=data, headers=HEADERS)
    assert response.status_code == 200, response.text
    assert WIDGET in response.text and "ephemeral-answer &lt;script&gt;" in response.text
    assert "<script>" not in response.text and "a &amp; b" in response.text
    assert base64.b64encode(png_bytes) in response.content
    assert "no-store" in response.headers["cache-control"]
    assert response.headers["x-frame-options"] == "DENY"
    assert "default-src 'none'" in response.headers["content-security-policy"]
    assert client.post(ROUTE, data=data, headers=HEADERS).status_code == 409
    assert len(calls) == 1 and calls[0].google.grounding
    assert not wb.repo.images()
    (record,) = wb.repo.requests()
    assert record["status"] == "succeeded" and record["output_count"] == 0
    assert record["response"]["temporary_image_count"] == 1
    summary, *_ = usage_dashboard(wb)
    assert "0 saved outputs" in summary and "temporary images returned 1" in summary
    assert record["calculated_cost"] is None and record["estimated_cost"] >= plan.total
    body = record["response"]
    assert body["temporary_search"] and body["usage"]["search_queries"] == 1
    assert body["token_cost_usd"] == pytest.approx((15 * 1.5 + 1120 * 30 + 7 * 7.5) / 1e6)
    assert wb.snapshot()["status"] == "completed"
    exported = b"".join(path.read_bytes() for path in wb.repo.export(wb.job.id))
    saved = b"".join(p.read_bytes() for p in wb.config.data_dir.rglob("*") if p.is_file())
    visible = json.dumps(wb.snapshot()).encode() + saved + exported
    for private in (
        b"grounded-query",
        b"ephemeral-answer",
        b"example.org",
        png_bytes,
        base64.b64encode(png_bytes),
    ):
        assert private not in visible


def test_requires_explicit_same_origin_navigation_and_valid_fresh_plan(temporary):
    wb, calls, client = temporary
    plan = preview(wb)
    data = {"plan": plan.id, "confirm": "yes"}
    for patch in (
        {"Origin": "https://example.org"},
        {"Host": "example.org"},
        {"Sec-Fetch-Mode": "cors"},
        {"Sec-Fetch-Dest": "iframe"},
        {"Sec-Fetch-User": "?0"},
        {"Sec-Fetch-Site": "cross-site"},
    ):
        assert client.post(ROUTE, data=data, headers={**HEADERS, **patch}).status_code == 403
    assert client.post(ROUTE, data={"plan": plan.id}, headers=HEADERS).status_code == 403
    assert client.post(ROUTE, json=data, headers=HEADERS).status_code == 403
    assert client.post(ROUTE, data={**data, "untrusted": "x" * 256}, headers=HEADERS).status_code == 403
    wb.plans[plan.id] = replace(plan, prepared_at=plan.prepared_at - 601)
    expired = client.post(ROUTE, data=data, headers=HEADERS)
    assert expired.status_code == 409 and "expired" in expired.text
    assert not calls and not wb.repo.requests()


def test_only_explicit_single_generation_and_same_spending_guard(temporary):
    wb, calls, client = temporary
    with pytest.raises(ValueError, match="autosaved"):
        wb.prepare("standard", [run()])
    for runs, mode in (
        ([run(), run()], "standard"),
        ([run()], "batch"),
        ([run(conversation="start")], "standard"),
        ([Run(GenerationSpec(prompt="plant"), 1, 1)], "standard"),
    ):
        with pytest.raises(ValueError):
            wb.prepare("Search", runs, mode, temporary_search=True)
    wb.config.save_settings(replace(wb.config.settings, google_monthly_limit_usd=0))
    blocked = client.post(ROUTE, data={"plan": preview(wb).id, "confirm": "yes"}, headers=HEADERS)
    assert blocked.status_code == 409 and "Google" in blocked.text
    assert not calls and not wb.repo.requests()


@pytest.mark.parametrize(
    "widget",
    [
        "",
        "<script>alert(1)</script>",
        '<svg onload="alert(1)"></svg>',
        '<a href="javascript:alert(1)">bad</a>',
        '<img src="https://example.org/tracker">',
        '<a href="https://example.org/" ping="https://example.org/tracker">bad</a>',
    ],
)
def test_unsafe_or_missing_search_suggestions_fail_closed(png_bytes, widget):
    view = result(png_bytes).temporary
    with pytest.raises(WorkbenchError, match="safely"):
        render_display(replace(view, suggestions=(widget,) if widget else ()))


@pytest.mark.parametrize(
    ("category", "raised", "state"),
    [
        ("moderation", False, "refused"),
        ("partial_response", False, "partial"),
        ("parameters", True, "failed"),
        ("timeout", True, "unknown"),
    ],
)
def test_failed_search_never_persists_or_echoes_provider_material(
    temporary, png_bytes, category, raised, state
):
    wb, calls, client = temporary
    marker = "provider-content-" + uuid4().hex

    class Failed:
        def __init__(self, *args):
            pass

        def close(self):
            pass

        def run_search(self, spec, cancel, on_attempt):
            on_attempt(1)
            calls.append(spec)
            error = WorkbenchError(
                category,
                marker,
                code=marker,
                request_id=marker,
                status_code=408 if state == "unknown" else 400,
                provider_type=marker,
                provider_message=marker,
                moderation_details={"message": marker},
                uncertain=state == "unknown",
            )
            if raised:
                raise error
            response = result(png_bytes)
            response.error = error
            response.request_id = marker
            return response

    wb.providers["google"].api_factory = Failed
    response = client.post(ROUTE, data={"plan": preview(wb).id, "confirm": "yes"}, headers=HEADERS)
    assert response.status_code == 409 and len(calls) == 1
    (record,) = wb.repo.requests()
    assert record["status"] == state and record["error"]["category"] == category
    assert record["error"]["status_code"] in (400, 408)
    assert not wb.repo.images() and record["output_count"] == 0
    assert marker not in response.text + json.dumps(wb.snapshot()) + json.dumps(record)
    wb.repo.export(wb.job.id)
    for path in wb.config.data_dir.rglob("*"):
        if path.is_file():
            assert marker.encode() not in path.read_bytes()


def test_settings_save_revokes_temporary_preview(temporary):
    wb, calls, client = temporary
    plan = preview(wb)
    wb.change_settings(replace(wb.config.settings, google_monthly_limit_usd=1))
    assert client.post(ROUTE, data={"plan": plan.id, "confirm": "yes"}, headers=HEADERS).status_code == 409
    assert not calls
