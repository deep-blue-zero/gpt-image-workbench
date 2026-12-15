"""Offline round trips across the same queue, gallery and billing ledger."""

from __future__ import annotations

import io
import json
import time
from dataclasses import replace
from uuid import uuid4

import pytest
from PIL import Image

from app.api.contracts import APIResult, OutputArtifact
from app.api.errors import WorkbenchError
from app.experiments import Run
from app.models.spec import GenerationSpec, GoogleOptions
from app.service import Workbench


def wait(wb):
    deadline = time.monotonic() + 10
    while wb.job.finished is None:
        assert time.monotonic() < deadline, wb.snapshot()
        time.sleep(0.01)
    return wb.snapshot()


def run(wb, *specs, mode="standard"):
    plan = wb.prepare("Round trip", [Run(s, i, 1) for i, s in enumerate(specs, 1)], mode)
    identity = wb.submit(plan.id, True)
    return identity, wait(wb)


def rgba():
    out = io.BytesIO()
    Image.new("RGBA", (36, 24), (200, 50, 0, 65)).save(out, "PNG")
    return out.getvalue()


def usage(images=1):
    return {
        "input_tokens": 20,
        "input_tokens_details": {"text_tokens": 12, "image_tokens": 8},
        "output_tokens": images * 1120 + 5,
        "output_tokens_details": {"image_tokens": images * 1120, "text_tokens": 5},
        "reasoning_tokens": 12,
        "total_tokens": 20 + images * 1120 + 5 + 12,
    }


@pytest.fixture
def bench(config):
    calls = []
    replies = []
    credentials = {name: uuid4().hex for name in ("openai", "google")}

    def factory(owner):
        class Stub:
            def __init__(self, key, registry, settings, *, previous_interaction_id=None):
                assert key == credentials[owner]
                self.previous = previous_interaction_id

            def run(self, spec, paths, cancel, on_attempt, on_preview):
                assert spec.provider == owner
                on_attempt(1)
                calls.append((spec, [p.read_bytes() for p in paths], self.previous))
                reply = replies.pop(0)
                if isinstance(reply, Exception):
                    raise reply
                return reply

            def close(self):
                pass

        return Stub

    wb = Workbench(config, factory("openai"), google_api_factory=factory("google"))
    for name, key in credentials.items():
        wb.change_credentials(key, provider=name)
    try:
        yield wb, calls, replies
    finally:
        wb.close()


def test_gallery_openai_google_openai_preserves_originals_and_orders(bench, api_body, png_bytes, tmp_path):
    wb, calls, replies = bench
    alpha = rgba()
    replies.extend(
        [
            APIResult(api_body, "first", 1),
            APIResult(
                {"usage": usage(), "commentary": "The updated image."},
                None,
                1,
                (OutputArtifact(alpha, "image/png"),),
            ),
            APIResult(api_body, "third", 1),
        ]
    )
    prompt = "Change the background"
    first = run(wb, GenerationSpec(prompt=prompt))[1]["images"][0]
    extra = tmp_path / "extra.png"
    extra.write_bytes(alpha)
    model = GenerationSpec.for_google(prompt).model
    refs = wb.import_references([str(extra)], model, source_id=first)
    assert refs[0] == first and len(refs) == 2
    second_spec = GenerationSpec.for_google(
        prompt, reference_ids=refs, options=GoogleOptions(background="transparent")
    )
    exp, snapshot = run(wb, second_spec)
    second = snapshot["images"][0]
    last = GenerationSpec(
        operation="edit",
        prompt=prompt,
        reference_ids=wb.import_references(None, GenerationSpec().model, source_id=second),
    )
    third = run(wb, last)[1]["images"][0]
    assert [x[1] for x in calls] == [[], [png_bytes, alpha], [alpha]]
    assert [x[2] for x in calls] == [None, None, None]
    assert wb.repo.image(third)["parent_image_id"] == second
    record = wb.repo.image(second)
    assert record["parent_image_id"] == first and record["reference_ids"] == list(refs)
    assert record["provider"] == "google" and record["request"]["elapsed_seconds"] >= 0
    assert wb.repo.image_path(first).read_bytes() == png_bytes
    assert wb.repo.image_path(second).read_bytes() == alpha
    assert record["metadata"]["mime_type"] == "image/png" and record["metadata"]["actual_size"] == "36x24"
    with Image.open(wb.repo.image_path(second)) as original:
        assert original.getpixel((0, 0))[3] == 65
    assert snapshot["response"]["commentary"] == "The updated image."
    request = wb.repo.requests(exp)[0]
    assert request["calculated_cost"] == pytest.approx((1.5 * 20 + 7.5 * 17 + 1120 * 30) / 1e6)
    assert request["pricing"]["google"]["verified_on"]


def test_native_continuation_needs_same_model_parent_and_handle_never_exported(bench, png_bytes):
    wb, calls, replies = bench
    handle = "retain-in-library-only"
    start = GenerationSpec.for_google("begin", options=GoogleOptions(conversation="start"))
    replies.extend(
        [
            APIResult({"interaction_id": handle}, None, 1, (OutputArtifact(png_bytes),)),
            APIResult({"interaction_id": "follow-up"}, None, 1, (OutputArtifact(rgba()),)),
        ]
    )
    exp, snap = run(wb, start)
    source = snap["images"][0]
    assert handle not in json.dumps(snap)
    assert handle not in str(wb.repo.portable_image_path(source).read_bytes())
    for export in wb.repo.export(exp):
        assert handle not in export.read_text("utf-8-sig")
    follow = GenerationSpec.for_google(
        "refine", reference_ids=(source,), options=GoogleOptions(conversation="continue")
    )
    with pytest.raises(ValueError, match="same model"):
        wb.prepare("wrong parent", [Run(replace(follow, model="gemini-3-pro-image"), 1, 1)])
    assert run(wb, follow)[1]["status"] == "completed"
    assert calls[-1][2] == handle
    demo = wb.demo_image()
    with pytest.raises(ValueError, match="same model"):
        wb.prepare("missing parent", [Run(replace(follow, reference_ids=(demo,)), 1, 1)])
    assert len(calls) == 2


def test_mixed_comparison_usage_once_extra_images_and_sanitized_exports(bench, api_body, png_bytes):
    wb, calls, replies = bench
    refs = (wb.demo_image(),)
    prompt = "Make the lines purple."
    specs = [
        GenerationSpec(prompt=prompt, operation="edit", reference_ids=refs),
        GenerationSpec.for_google(prompt, reference_ids=refs),
    ]
    replies.extend(
        [
            APIResult(api_body, "openai", 1),
            APIResult(
                {"usage": usage(2), "commentary": f"note {wb.config.key_for('google')}"},
                None,
                1,
                (OutputArtifact(rgba()), OutputArtifact(png_bytes)),
            ),
        ]
    )
    exp, snap = run(wb, *specs)
    assert snap["status"] == "completed" and len(snap["images"]) == 3
    assert calls[0][1] == calls[1][1] and calls[0][0].prompt == calls[1][0].prompt
    requests = wb.repo.requests(exp)
    assert len(requests) == 2
    google = next(x for x in requests if x["provider"] == "google")
    assert google["output_count"] == 2 and google["calculated_cost"] == pytest.approx(
        (1.5 * 20 + 7.5 * 17 + 2240 * 30) / 1e6
    )
    assert wb.config.key_for("google") not in str(snap)
    for path in wb.repo.export(exp):
        content = path.read_text("utf-8-sig")
        assert all(
            name in content and wb.config.key_for(name) not in content for name in ("openai", "google")
        )
    assert all(wb.repo.image(i)["parent_image_id"] == refs[0] for i in snap["images"])


def test_images_on_either_side_of_invalid_output_are_saved(bench, png_bytes):
    wb, calls, replies = bench
    spec = GenerationSpec.for_google("several outputs")
    replies.append(APIResult({}, None, 1, tuple(OutputArtifact(x) for x in (png_bytes, "bad", rgba()))))
    exp, snap = run(wb, spec, spec)
    request = wb.repo.requests(exp)[0]
    assert snap["status"] == "failed" and request["status"] == "partial" and len(calls) == 1
    assert [wb.repo.image_path(i).read_bytes() for i in snap["images"]] == [png_bytes, rgba()]
    assert request["estimated_cost"] == pytest.approx(request["estimate"]["usd"] + 2 * 0.0336)
    assert request["calculated_cost"] is None


@pytest.mark.parametrize(
    ("kind", "status"), [("moderation", "refused"), ("no_image", "failed"), ("timeout", "unknown")]
)
def test_no_silent_retry_or_provider_fallback(bench, kind, status):
    wb, calls, replies = bench
    failure = WorkbenchError(
        kind,
        "Provider feedback",
        uncertain=kind == "timeout",
        moderation_details={"code": "SAFE"} if kind == "moderation" else None,
    )
    replies.append(
        failure
        if kind == "timeout"
        else APIResult({"commentary": "no result", "usage": usage(0)}, None, 1, error=failure)
    )
    exp, snap = run(wb, GenerationSpec.for_google("flower"), GenerationSpec(prompt="flower"))
    row = wb.repo.requests(exp)[0]
    assert snap["status"] == "failed" and len(calls) == 1 and len(wb.repo.requests(exp)) == 1
    assert row["status"] == status and row["error"]["category"] == kind
    if kind == "timeout":
        assert row["calculated_cost"] is None and row["estimated_cost"] > 0
    else:
        assert row["calculated_cost"] > 0 and snap["response"]["commentary"] == "no result"


def test_changed_reference_blocked_before_submission(bench, png_bytes):
    wb, calls, replies = bench
    source = wb.repo.save_image(png_bytes, kind="source")
    spec = GenerationSpec.for_google("color", reference_ids=(source,))
    plan = wb.prepare("edit", [Run(spec, 1, 1)])
    wb.repo.image_path(source).write_bytes(png_bytes[:-1] + b"\x01")
    with pytest.raises(ValueError, match="changed"):
        wb.submit(plan.id, True)
    assert not calls and not wb.repo.requests()


def test_missing_provider_credential_and_explicit_confirmation_prevent_partial_spend(bench, monkeypatch):
    wb, calls, replies = bench
    monkeypatch.setattr(wb.config.google_credentials, "override", "")
    plan = wb.prepare(
        "compare", [Run(GenerationSpec(prompt="a"), 1, 1), Run(GenerationSpec.for_google("a"), 2, 1)]
    )
    with pytest.raises(ValueError, match="explicitly confirm"):
        wb.submit(plan.id, "true")
    with pytest.raises(ValueError, match="Google"):
        wb.submit(plan.id, True)
    assert not calls and not wb.repo.requests()


def test_google_limit_blocks_mixed_plan_before_openai_spend(bench):
    wb, calls, replies = bench
    wb.config.save_settings(replace(wb.config.settings, google_monthly_limit_usd=0))
    _, snapshot = run(wb, GenerationSpec(prompt="flower"), GenerationSpec.for_google("flower"))
    assert snapshot["status"] == "blocked" and "Google" in snapshot["message"]
    assert not calls and not wb.repo.requests()


@pytest.mark.parametrize("exception", [ValueError("malformed wire response"), OSError("lost response")])
def test_unknown_client_failure_after_dispatch_keeps_reservation(bench, exception):
    wb, calls, replies = bench
    replies.append(exception)
    exp, snap = run(wb, GenerationSpec.for_google("flower"), GenerationSpec(prompt="flower"))
    (record,) = wb.repo.requests(exp)
    assert len(calls) == 1 and snap["status"] == "failed"
    assert record["status"] == "unknown" and record["error"]["uncertain"]
    assert record["calculated_cost"] is None and record["estimated_cost"] > 0


def test_continuation_failure_does_not_export_handle_from_another_experiment(bench, png_bytes):
    wb, calls, replies = bench
    handle = uuid4().hex
    replies.extend(
        [
            APIResult({"interaction_id": handle}, None, 1, (OutputArtifact(png_bytes),)),
            WorkbenchError(
                "unavailable", "Interaction expired.", provider_message=f"Unknown Google handle {handle}."
            ),
        ]
    )
    _, first = run(wb, GenerationSpec.for_google("begin", options=GoogleOptions(conversation="start")))
    child = GenerationSpec.for_google(
        "continue", reference_ids=(first["images"][0],), options=GoogleOptions(conversation="continue")
    )
    exp, snap = run(wb, child)
    assert calls[-1][2] == handle and snap["status"] == "failed"
    assert handle not in json.dumps(snap)
    for path in wb.repo.export(exp):
        assert handle not in path.read_text("utf-8-sig")
