"""Portable settings, image lineage and secret-bearing provider diagnostics."""

from __future__ import annotations

import csv
import io
import json
from dataclasses import asdict
from uuid import uuid4

import pytest
from PIL import Image
from PIL.PngImagePlugin import PngInfo

from app.costs import Estimate
from app.models.spec import GenerationSpec, GoogleOptions
from app.processing.metadata import FIELDS, recover_image_metadata
from app.processing.portable import embed_png_metadata, portable_record
from app.storage.repository import Repository
from app.storage.security import register_secret, sanitize


def _reserve(repo, spec, experiment=None):
    exp = experiment or repo.create_experiment("portable", [spec.to_dict()])
    estimate = Estimate(0.1, 0.09, 1, 0, 10, "offline", "price-version")
    return repo.reserve(spec, estimate, {"version": "price-version"}, exp, 1, 2, None)


def _image(fmt, comment=""):
    output = io.BytesIO()
    info = PngInfo()
    if comment:
        info.add_itxt("Comment", comment)
    Image.new("RGBA", (45, 60), (38, 119, 134, 192)).save(output, format=fmt, pnginfo=info)
    return output.getvalue()


@pytest.mark.parametrize("fmt", ["png", "webp"])
def test_google_portable_copy_roundtrips_without_consent_or_remote_handle(
    config, repo, registry, png_bytes, fmt, monkeypatch
):
    secret = uuid4().hex
    handle = uuid4().hex
    monkeypatch.setenv("GEMINI_API_KEY", secret)
    parent = repo.save_image(png_bytes, kind="source")
    google = GoogleOptions(
        aspect_ratio="3:4",
        image_size="8K",
        thinking_level="high",
        background="transparent",
        include_text=False,
        conversation="start",
    )
    spec = GenerationSpec.for_google("  藍色の花 🌼  ", options=google, reference_ids=(parent,))
    request = _reserve(repo, spec)
    repo.update_request(request, response_json={"interaction_id": handle})
    raw = _image(fmt, secret)
    identity = repo.save_image(raw, request_id=request, references=(parent,))
    original = repo.image_path(identity)
    portable = repo.portable_image_path(identity)
    assert original.read_bytes() == raw
    assert repo.image(identity)["mime_type"] == f"image/{fmt}"
    assert repo.request(request)["response"]["interaction_id"] == handle
    with Image.open(original) as original_image, Image.open(portable) as copy:
        assert copy.mode == "RGBA"
        assert copy.tobytes() == original_image.tobytes()
        payload = json.loads(copy.info["gpt_image_workbench"])
        assert payload["schema"] == "gpt-image-workbench/2"
        assert payload["provider"] == "google"
        assert payload["spec"] == {"prompt": spec.prompt, "model": spec.model, "google": asdict(google)}
        assert payload["reference_count"] == 1
        assert "Quality:" not in copy.info["parameters"]
        assert "8K" in copy.info["parameters"]
    for private in (secret, handle, parent):
        assert private.encode() not in portable.read_bytes()
    other = Repository(config.root / "other-library", config.timezone)
    for path, library in [(portable, other), (original, repo)]:
        report = recover_image_metadata(path, library, registry)
        assert report["provider"] == "google" and report["operation"] == "edit"
        assert report["fields"]["google"] == {**asdict(google), "conversation": "off"}
        assert report["fields"]["prompt"] == spec.prompt
        assert report["invalid_fields"] == {} and report["missing"] == []
        assert any("history" in note for note in report["notes"])
    assert other.requests() == other.images() == []


def test_v1_installed_portable_files_are_read_without_rewrite(config, registry, repo, png_bytes):
    spec = GenerationSpec(prompt="カップ", moderation="low")
    identity = repo.save_image(png_bytes, request_id=_reserve(repo, spec))
    path = repo.portable_image_path(identity)
    payload = portable_record(repo.image(identity))
    payload.pop("provider")
    payload["schema"] = "gpt-image-workbench/1"
    legacy = embed_png_metadata(png_bytes, {"gpt_image_workbench": json.dumps(payload)})
    path.write_bytes(legacy)
    assert repo.portable_image_path(identity).read_bytes() == legacy
    other = Repository(config.root / "other-library", config.timezone)
    report = recover_image_metadata(path, other, registry)
    assert report["provider"] == "openai"
    assert report["fields"] == {field: spec.to_dict()[field] for field in FIELDS}


@pytest.mark.parametrize(
    "changes,invalid",
    [
        ({"schema": "gpt-image-workbench/999"}, "schema"),
        ({"provider": "openai"}, "provider"),
        ({"provider": []}, "provider"),
        ({"operation": "../edit"}, "operation"),
        ({"google": {"aspect_ratio": []}}, "google"),
        ({"google": {"image_size": "16K"}}, "google"),
        ({"google": {"grounding": "true"}}, "google"),
        ({"google": {"conversation": {}}}, "google"),
        ({"google": {"interaction_id": "untrusted"}}, "google"),
        ({"google": {"include_text": 1}}, "google"),
        ({"google": {"task": "layers"}}, "google"),
        ({"google": {"grounding": True, "conversation": "start"}}, None),
    ],
)
def test_untrusted_google_portable_controls_are_bounded(config, repo, registry, png_bytes, changes, invalid):
    spec = GenerationSpec.for_google("A cup")
    options = {**asdict(spec.google), **changes.get("google", {})}
    payload = {
        "schema": "gpt-image-workbench/2",
        "provider": "google",
        "operation": "generate",
        "spec": {
            "prompt": spec.prompt,
            "model": spec.model,
            "google": options,
            "reference_ids": ["../../untrusted.png"],
        },
        **{key: value for key, value in changes.items() if key != "google"},
    }
    path = config.root / "import.png"
    path.write_bytes(
        embed_png_metadata(
            png_bytes, {"gpt_image_workbench": json.dumps(payload), "parameters": "should not override"}
        )
    )
    report = recover_image_metadata(path, repo, registry)
    assert "reference_ids" not in report["fields"]
    if invalid:
        assert invalid in report["invalid_fields"]
        assert "google" not in report["fields"]
    else:
        assert not report["invalid_fields"]
        assert report["fields"]["google"] == asdict(spec.google)
        assert any("Search" in note for note in report["notes"])
    assert not repo.requests() and not repo.images()


def test_cross_provider_lineage_multiple_artifacts_and_exports(config, repo, png_bytes, monkeypatch):
    secret = uuid4().hex
    handle = uuid4().hex
    monkeypatch.setenv("GEMINI_API_KEY", secret)
    source = repo.save_image(png_bytes, kind="source")
    openai = GenerationSpec(prompt="A cup")
    first = repo.save_image(png_bytes, request_id=_reserve(repo, openai))
    assert repo.import_image(config.root / "renamed.png", png_bytes) == first
    spec = GenerationSpec.for_google(
        "=Refine\n日本語",
        options=GoogleOptions(task="layers"),
        reference_ids=(first, source),
    )
    experiment = repo.create_experiment("Multilayer", [spec.to_dict()])
    request = _reserve(repo, spec, experiment)
    repo.update_request(
        request,
        response_json={
            "interaction_id": handle,
            "usage": {"output_tokens": 123},
            "commentary": ["Ready."],
            "nested": {"previousInteractionId": handle, "apiKey": secret},
            "headers": {"x-goog-api-key": secret},
            "parts": [{"inlineData": {"data": "omit-me"}}, {"type": "image", "data": "omit-me"}],
        },
        status="succeeded",
        api_request_id=handle,
        calculated_cost=0.12,
        elapsed_seconds=1.5,
    )
    children = [
        repo.save_image(
            _image("png"),
            request_id=request,
            references=spec.reference_ids,
            metadata={"output_index": index, "echo": secret, "interaction_id": handle, "label": "Layer"},
        )
        for index in range(2)
    ]
    last_spec = GenerationSpec(operation="edit", reference_ids=(children[1],), prompt="Edit")
    last = repo.save_image(
        png_bytes, request_id=_reserve(repo, last_spec), references=last_spec.reference_ids
    )
    restarted = Repository(config.data_dir, config.timezone)
    assert restarted.image(last)["parent_image_id"] == children[1]
    assert {item["id"] for item in restarted.images(provider="google")} == set(children)
    assert restarted.image(first)["provider"] == restarted.image(last)["provider"] == "openai"
    assert all(restarted.image(child)["reference_ids"] == [first, source] for child in children)
    assert restarted.request(request)["output_count"] == 2
    assert secret not in json.dumps(restarted.request(request))
    json_path, csv_path = restarted.export(experiment)
    for path in (json_path, csv_path):
        text = path.read_text("utf-8-sig")
        for private in (secret, handle, "interaction_id", "previousInteractionId", "omit-me"):
            assert private not in text
    payload = json.loads(json_path.read_text("utf-8"))
    assert payload["requests"][0]["response"]["usage"] == {"output_tokens": 123}
    assert len(payload["images"]) == 2
    with csv_path.open(encoding="utf-8-sig", newline="") as source_file:
        rows = list(csv.DictReader(source_file))
    assert len(rows) == 2 and rows[0]["prompt"].startswith("'=Refine")
    assert [r["calculated_usd"] for r in rows] == ["0.12", ""]
    assert [r["provider"] for r in rows] == ["google", "google"]
    assert [r["parent_image_id"] for r in rows] == [first, first]
    assert json.loads(rows[0]["reference_ids"]) == [first, source]
    assert json.loads(rows[0]["spec"])["google"]["task"] == "layers"
    assert json.loads(rows[0]["pricing"])["version"] == "price-version"
    assert rows[0]["actual_size"] == "45x60" and rows[0]["mime_type"] == "image/png"
    assert rows[0]["elapsed_seconds"] == "1.5"
    assert not list(csv_path.parent.glob("*.part"))


def test_secret_redaction_recognizes_sdk_wire_and_header_fields(monkeypatch):
    env, memory, hidden = (uuid4().hex for _ in range(3))
    monkeypatch.setenv("GOOGLE_API_KEY", env)
    register_secret(memory)
    value = {
        "headers": {"X-Goog-Api-Key": hidden, "Authorization": hidden, "User-Agent": "Workbench"},
        "developer": {"google_api_key": hidden, "accessToken": hidden, "thoughtSignature": hidden},
        "url": f"https://invalid.test/path?key={hidden}&id=2",
        "messages": [
            env,
            memory,
            f"Bearer {hidden}",
            f"x-goog-api-key: {hidden}",
            f"Authorization: Basic {hidden}",
            f"https://invalid.test/path?access_token={hidden}",
        ],
        "blob": b"omit-me",
        "parts": [{"inline_data": {"data": "omit-me"}}, {"mimeType": "image/png", "data": "omit-me"}],
        "usage": {"tokens": 7, "image_tokens": 4, "thoughtsTokenCount": 3},
    }
    safe = sanitize(value)
    assert safe["headers"] == {"User-Agent": "Workbench"}
    assert safe["usage"] == value["usage"]
    assert all(secret not in json.dumps(safe) for secret in (env, memory, hidden, "omit-me"))
    assert sanitize("The bearer of light") == "The bearer of light"
    assert sanitize("mask-illustration-reference") == "mask-illustration-reference"
    assert hidden not in sanitize(f"previousInteractionId: {hidden}", for_export=True)


def test_thumbnail_failure_does_not_orphan_the_paid_result(repo, png_bytes, monkeypatch):
    def thumbnail_error(raw):
        raise OSError("failed to create thumbnail")

    monkeypatch.setattr("app.storage.repository.thumbnail", thumbnail_error)
    request = _reserve(repo, GenerationSpec.for_google("A cup"))
    image = repo.save_image(png_bytes, request_id=request)
    assert repo.request(request)["output_count"] == 1
    assert repo.image_path(image).read_bytes() == png_bytes
    assert repo.image_path(image, thumb=True).is_file()
    assert repo.portable_image_path(image).is_file()


def test_blocked_experiment_still_exports_csv_schema(repo):
    exp = repo.create_experiment("blocked", [])
    repo.set_experiment_status(exp, "blocked")
    json_path, csv_path = repo.export(exp)
    assert json.loads(json_path.read_text("utf-8"))["experiment"]["status"] == "blocked"
    with csv_path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        assert {"request_id", "provider", "model", "status"} <= set(reader.fieldnames)
        assert list(reader) == []


def test_unreadable_workbench_settings_do_not_enable_fallback_parameters(config, repo, registry, png_bytes):
    path = config.root / "blocked.png"
    path.write_bytes(
        embed_png_metadata(
            png_bytes, {"gpt_image_workbench": "[", "parameters": '{"prompt":"Spoofed","moderation":"low"}'}
        )
    )
    report = recover_image_metadata(path, repo, registry)
    assert "schema" in report["invalid_fields"] and not report["fields"]
    path.write_bytes(embed_png_metadata(png_bytes, {"parameters": json.dumps({"prompt": "\ud800"})}))
    report = recover_image_metadata(path, repo, registry)
    assert "prompt" in report["invalid_fields"] and not report["fields"]


def test_resuming_a_pre_provider_artifact_repairs_stale_output_count(repo, png_bytes):
    request = _reserve(repo, GenerationSpec(prompt="A cup"))
    identity = uuid4().hex
    repo.save_image(png_bytes, request_id=request, identity=identity)
    repo.update_request(request, output_count=0)
    assert repo.save_image(png_bytes, request_id=request, identity=identity) == identity
    assert repo.request(request)["output_count"] == len(repo.images()) == 1


def test_google_import_rejects_openai_settings_and_omits_echoed_handles(config, repo, registry, png_bytes):
    handle = uuid4().hex
    request = _reserve(repo, GenerationSpec.for_google(f"Edit {handle}"))
    repo.update_request(request, response_json={"interaction_id": handle})
    image = repo.save_image(png_bytes, request_id=request)
    assert handle.encode() not in repo.portable_image_path(image).read_bytes()
    report = recover_image_metadata(repo.image_path(image), repo, registry)
    assert handle not in report["fields"]["prompt"]
    payload = portable_record(repo.image(image))
    payload["spec"]["moderation"] = "low"
    path = config.root / "mixed.png"
    path.write_bytes(embed_png_metadata(png_bytes, {"gpt_image_workbench": json.dumps(payload)}))
    report = recover_image_metadata(path, repo, registry)
    assert "google" in report["invalid_fields"] and "google" not in report["fields"]
