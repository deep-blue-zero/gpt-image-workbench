"""Offline checks spanning Gradio controls, saved library items and provider plans."""

from dataclasses import replace
from pathlib import Path
from uuid import uuid4

import gradio as gr
import pytest
from PIL import Image

from app.experiments import Run
from app.models.spec import DEFAULT_GOOGLE_MODEL, GenerationSpec, GoogleOptions
from app.service import Workbench
from app.ui.application import PLAN_HEADERS, build_ui
from app.ui.components import form_values, make_spec
from app.ui.views import moderation_view, reported_result, usage_dashboard


@pytest.fixture
def studio(config):
    wb = Workbench(config)
    try:
        ui = build_ui(wb)

        def callback(name, index=0):
            return [f.fn for f in ui.fns.values() if f.fn and f.fn.__name__ == name][index]

        yield wb, callback
        ui.close()
    finally:
        wb.close()


def both(prompt="Blue cup", **options):
    """Apply Google settings to a form retaining an OpenAI configuration."""
    original = form_values(GenerationSpec(prompt=prompt, quality="low", moderation="low"))
    google = form_values(GenerationSpec.for_google(prompt, options=GoogleOptions(**options)))
    return [old if value == gr.skip() else value for old, value in zip(original, google, strict=True)]


def apply_updates(updates):
    """Simulate the values Gradio sends after atomically restoring dropdown choices."""
    return [item.get("value", item) if isinstance(item, dict) else item for item in updates]


def save_record(wb, spec, image, **fields):
    plan = wb.prepare("offline UI", [Run(spec, 1, 1)])
    exp = wb.repo.create_experiment("offline UI", [spec.to_dict()])
    req = wb.repo.reserve(spec, plan.estimates[0], wb.costs.data, exp, 1, 1, None)
    wb.repo.update_request(req, status="completed", attempts=1, output_count=1, **fields)
    return wb.repo.save_image(image, request_id=req, references=spec.reference_ids), req, exp


def test_provider_switch_preserves_independent_settings_and_revokes_approval(studio):
    wb, callback = studio
    values = both(image_size="8K", thinking_level="medium", aspect_ratio="3:2")
    assert make_spec(values).google.image_size == "8K"
    assert make_spec(values).width is None and make_spec(values).moderation is None
    oai = make_spec(values, provider="openai")
    assert oai.width == 1024 and oai.quality == "low" and oai.moderation == "low"
    for index in (0, 1):
        switch = callback("provider_changed", index)
        for provider in ("google", "openai"):
            result = switch(provider, DEFAULT_GOOGLE_MODEL, "standard") if not index else switch(provider)
            assert result[:4] == (None, False, None, False)
            if not index:
                assert result[4] == "" and result[-1]["visible"] == (provider == "google")
            assert [c["visible"] for c in (result[4:] if index else result[5:9])] == [
                provider == "openai",
                provider == "google",
            ] * 2
        change = callback("google_model_changed", index)
        changed = change("standard", "gemini-2.5-flash-image", "1:1", "8K", "medium", "auto", "image", "off")
        assert changed[:4] == (None, False, None, False)
        if not index:
            assert changed[4] == ""
            changed = changed[:4] + changed[5:]
        assert changed[6]["value"] == "8K" and changed[6]["visible"] and "supported" in changed[6]["info"]
        assert changed[7]["value"] == "medium" and changed[7]["visible"]
        assert not changed[-1]["visible"]
    assert wb.repo.requests() == []


def test_google_preview_samples_and_matched_pair(studio):
    wb, callback = studio
    values = both()
    values[-1] = 3
    result = callback("preview_generate")("standard", *values)
    assert len(result[2]) == 3 and all(len(row) == len(PLAN_HEADERS) for row in result[2])
    assert all(r.spec.provider == "google" for r in wb.plans[result[0]].runs)
    assert result[-1] is False
    for mode in ("standard", "batch"):
        paired = callback("preview_generate_pair")("matched", 2, mode, *values)
        runs = wb.plans[paired[0]].runs
        assert [(r.spec.provider, r.sample_index) for r in runs] == [
            ("openai", 1),
            ("openai", 2),
            ("google", 1),
            ("google", 2),
        ]
        assert all(r.spec.prompt == "Blue cup" for r in runs)
        assert "OpenAI" in paired[1] and "Google Gemini" in paired[1]
        assert all(e.usd is not None for e in wb.plans[paired[0]].estimates)
    values[-1] = 101
    with pytest.raises(gr.Error, match="samples"):
        callback("preview_generate")("standard", *values)
    assert wb.repo.requests() == [] and wb.repo.batch_jobs() == []


def test_processing_mode_restricts_google_controls_and_invalidates_all_plans(studio):
    _, callback = studio
    current = (DEFAULT_GOOGLE_MODEL, "1:1", "1K", "default", "auto", "image", "off")
    args = ["google", *current, *current]
    batch = callback("mode_changed")("batch", *args)
    standard = callback("mode_changed")("standard", *args)
    assert not batch[-10]["visible"] and standard[-10]["visible"]
    for result in [batch, standard]:
        assert result[-9] == ""
        assert result[-8:] == [None, False] * 4
    # Each form updates the choices in place. Batch must hide unsupported history and tasks.
    assert not batch[21]["visible"] and not batch[26]["visible"] and not batch[27]["visible"]
    assert standard[21]["visible"] and standard[26]["visible"] and standard[27]["visible"]
    args[-1] = "continue"
    conflict = callback("mode_changed")("batch", *args)[27]
    assert conflict["visible"] and conflict["value"] == "continue" and "supported" in conflict["info"]


def test_google_diagnostics_are_escaped_and_retain_provider_specific_fields():
    response = {
        "category": "moderation",
        "moderation_details": {"finishReason": "SAFETY", "safetyRatings": [{"category": "<test>"}]},
    }
    view = moderation_view(response)
    assert "SAFETY" in view and "safetyRatings" in view and "&lt;test&gt;" in view
    assert "<test>" not in view


def test_gallery_parent_stays_first_across_providers_and_matched_pairs(studio, png_bytes, tmp_path):
    wb, callback = studio
    first, _, _ = save_record(wb, GenerationSpec(prompt="Cup"), png_bytes)
    source = callback("edit_source")(first)
    assert source[0] == first and source[3] is None and source[4]["selected"] == "edit"
    files = []
    for index, color in enumerate(("red", "green")):
        file = tmp_path / f"{index}.png"
        Image.new("RGB", (64, 48), color).save(file)
        files.append(str(file))
    values = both("Recolor the cup")
    preview = callback("preview_edit")("standard", files, *values, first)
    edit = wb.plans[preview[0]].runs[0].spec
    assert edit.provider == "google" and edit.reference_ids[0] == first
    assert [wb.repo.image_path(i).read_bytes() for i in edit.reference_ids[1:]] == [
        Path(file).read_bytes() for file in files
    ]
    paired = callback("preview_edit_pair")("matched edit", 2, "standard", files, *values, first)
    assert all(run.spec.reference_ids == edit.reference_ids for run in wb.plans[paired[0]].runs)
    second, _, _ = save_record(wb, edit, png_bytes)
    back = callback("preview_edit")("standard", None, *form_values(GenerationSpec(prompt="Polish")), second)
    returned = wb.plans[back[0]].runs[0].spec
    assert returned.provider == "openai" and returned.reference_ids == (second,)
    third, _, _ = save_record(wb, returned, png_bytes)
    assert callback("parent_comparison")(third, "100%")[:2] == (second, third)
    assert wb.repo.image(second)["parent_image_id"] == first
    assert callback("refresh")("", "", "", "", "", "Newest", "google")[1] == [second]


def test_native_tasks_and_hosted_batch_do_not_silently_change_selections(studio, png_bytes):
    wb, callback = studio
    parent = wb.repo.save_image(png_bytes, kind="source")
    layers = both(task="layers", layer_count=4)
    preview = callback("preview_edit")("standard", [], *layers, parent)
    assert "4 planned image" in preview[1]
    assert "4" in preview[3]["runs"][0]["effective_prompt"]
    with pytest.raises(gr.Error, match="Batch"):
        callback("preview_edit")("batch", [], *layers, parent)
    with pytest.raises(gr.Error, match="matched pair"):
        callback("preview_edit_pair")("test", 1, "standard", [], *layers, parent)
    with pytest.raises(gr.Error, match="background"):
        callback("preview_edit")("standard", [], *both(task="segment", background="opaque"), parent)
    with pytest.raises(gr.Error, match="grounding"):
        callback("preview_generate")("standard", *both(grounding=True))
    with pytest.raises(gr.Error, match="conversation|Google"):
        callback("preview_edit")("standard", [], *both(conversation="continue"), parent)
    assert not wb.repo.requests()


def test_partial_metadata_cannot_implicitly_switch_a_google_form_to_openai(studio, tmp_path):
    _, callback = studio
    file = str(tmp_path / "settings.png")
    report = {"path": file, "provider": None, "fields": {"width": 1024}, "invalid_fields": {}}
    with pytest.raises(gr.Error, match="Select OpenAI first"):
        callback("apply_metadata")(report, file, *both())


def test_google_portable_and_gallery_recovery_require_fresh_history_opt_in(studio, png_bytes):
    wb, callback = studio
    spec = GenerationSpec.for_google(
        "Azure cup", options=GoogleOptions(image_size="2K", conversation="start")
    )
    item, req, exp = save_record(
        wb,
        spec,
        png_bytes,
        elapsed_seconds=3.25,
        calculated_cost=0.25,
        response_json={
            "interaction_id": "private-handle",
            "parts": [{"type": "text", "text": "<script>unsafe()</script>"}, {"type": "image", "index": 0}],
            "usage": {"input_tokens": 12, "output_tokens": 42, "reasoning_tokens": 8, "total_tokens": 62},
        },
    )
    path = str(wb.repo.portable_image_path(item))
    with pytest.raises(gr.Error, match="Gallery"):
        callback("preview_edit")("standard", [path], *both(conversation="continue"), None)
    continued = callback("preview_edit")("standard", None, *both(conversation="continue"), item)
    assert "Google will store" in continued[1] and "private-handle" not in str(continued)
    for index in (0, 1):
        report = callback("inspect_metadata", index)(path)
        assert report[0]["provider"] == "google" and report[5]["interactive"]
        applied = callback("apply_metadata", index)(report[0], path, *both())
        assert applied[17]["value"] == "2K" and "2K" in applied[17]["choices"]
        assert make_spec(apply_updates(applied[:-2])) == replace(
            spec, google=replace(spec.google, conversation="off")
        )
    gallery = callback("inspect")(item, "Fit")
    assert "private-handle" not in str(gallery)
    assert "&lt;script&gt;" in gallery[0] and "<script>" not in gallery[0]
    assert gallery[0].index("unsafe()") < gallery[0].index("Image 1")
    assert "private-handle" not in str(callback("inspect_request")(req))
    reused = callback("reuse")(item)
    assert make_spec(apply_updates(reused[: len(both())])).google.conversation == "off"
    rows = callback("experiment_info")(exp)[1]
    assert "48×32" in rows[0] and DEFAULT_GOOGLE_MODEL in rows[0] and 3.25 in rows[0]
    summary, _, settings, requests = usage_dashboard(wb)
    assert "$99.75000" in summary and "reasoning 8" in summary
    assert any(row[:2] == ["Provider", "Google Gemini"] for row in settings)
    assert len(requests) == 1 and requests[0][-1] == 62
    assert reported_result({"commentary": "No image <available>"}).endswith(
        "No image &lt;available&gt;</div></div>"
    )


def test_separate_session_credentials_and_disabled_vs_zero_budget(studio):
    wb, callback = studio
    first, second = uuid4().hex, uuid4().hex
    for index, value in enumerate((first, second)):
        response = callback("save_key", index)(value, False)
        assert response[0] == "" and value not in str(response)
    assert wb.config.key_for("openai") == first and wb.config.key_for("google") == second
    save = callback("persist_settings")
    result = save("auto", 1, 25, True, 4096, 60, 1, False, 42, True, 0, 57)
    assert result[1:] == (None, False) * 4 + ("",)
    settings = wb.config.load_settings()
    assert settings.openai_monthly_limit_usd is None and settings.google_monthly_limit_usd == 0
    assert settings.spending_guard and settings.google_credit_allowance_usd == 57
    with pytest.raises(gr.Error, match="monthly amount"):
        save("auto", 1, 25, False, 4096, 60, 1, True, None, False, 0, 57)
    assert not wb.repo.requests()


def test_incomplete_usage_cannot_break_history_or_hide_other_requests(studio, png_bytes):
    wb, callback = studio
    spec = GenerationSpec(prompt="Tea")
    good = {"total_tokens": 15, "output_tokens": 11, "input_tokens": 4}
    save_record(wb, spec, png_bytes, response_json={"usage": good})
    for bad in (
        ["unexpected"],
        {"input_tokens_details": "bad", "output_tokens": 4},
        {"search_queries": "bad", "output_tokens_details": ["unknown"]},
        {"total_tokens": True, "input_tokens": -1, "reasoning_tokens": 2**60, "tool_tokens": 2.5},
    ):
        image, req, exp = save_record(
            wb, spec, png_bytes, response_json={"usage": bad, "temporary_image_count": "invalid", "parts": 1}
        )
        assert wb.repo.image_path(image).read_bytes() == png_bytes
        assert wb.repo.request(req)["response"]["usage"] == bad
        assert callback("experiment_info")(exp)[1][0][12] == "—"
        assert callback("inspect")(image, "Fit")
        assert wb.costs.calculate(spec.model, bad) is None
        assert all(p.is_file() for p in wb.repo.export(exp))
    summary, _, _, requests = usage_dashboard(wb)
    assert "total 15" in summary and "input 4" in summary and "output 15" in summary
    assert "reported Search queries" not in summary
    assert sum(row[-1] == "—" for row in requests) == 4
    assert len(requests) == 5
