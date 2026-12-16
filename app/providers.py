"""Provider-specific routing and wire contracts for the shared workbench."""

from __future__ import annotations

import json
from pathlib import Path

from app.api.batch import BatchAPI
from app.api.client import ImageAPI
from app.api.contracts import APIResult, ImageProvider, OutputArtifact
from app.api.errors import WorkbenchError, classify_error
from app.api.payload import build_payload
from app.credentials import test_connection
from app.models.spec import GenerationSpec
from app.storage.security import sanitize


class BatchResponseError(Exception):
    def __init__(self, body, status, request_id):
        self.body, self.status_code, self.request_id = body, status, request_id


class OpenAIProvider:
    name = "OpenAI"
    correlation_key = "custom_id"
    batch_id_pattern = r"batch_[A-Za-z0-9_-]+"
    file_id_pattern = r"[A-Za-z0-9_-]+"
    upload_references = True
    cache_batch_downloads = True
    max_batch_bytes = 200_000_000

    def __init__(self, api_factory=None, batch_factory=None):
        self.api_factory = api_factory or ImageAPI
        self.batch_factory = batch_factory or BatchAPI

    def client(self, key, registry, settings, previous_id=None) -> ImageProvider:
        return self.api_factory(key, registry, settings)

    def check_connection(self, key, registry):
        return test_connection(key)

    @staticmethod
    def batch_endpoint(model, operation):
        return {"generate": "/v1/images/generations", "edit": "/v1/images/edits"}[operation]

    def batch_client(self, key, settings, model):
        return self.batch_factory(key, settings)

    @staticmethod
    def check_remote(job, remote):
        if remote.get("endpoint") != job["endpoint"] or remote.get("input_file_id") != job["input_file_id"]:
            raise ValueError("The remote Batch does not match this job's input file and endpoint.")
        if (remote.get("metadata") or {}).get("workbench_batch_id") != job["id"]:
            raise ValueError("The remote Batch has different workbench ownership metadata.")

    @staticmethod
    def batch_size_bound(spec, references):
        # JSON escaping, envelope and uploaded file IDs. No image bytes in OpenAI lines.
        return len(json.dumps(spec.prompt).encode()) + 4096 + 512 * len(references)

    @staticmethod
    def batch_line(spec, paths, uploaded, identity, endpoint, registry):
        body = build_payload(spec, registry)
        if spec.operation == "edit":
            body["images"] = [{"file_id": uploaded[r]} for r in spec.reference_ids]
        return {"custom_id": identity, "method": "POST", "url": endpoint, "body": body}

    @staticmethod
    def parse_batch(value):
        response = value.get("response") or {}
        if not isinstance(response, dict) or not isinstance(response.get("body", {}), dict):
            raise ValueError("Malformed OpenAI Batch response.")
        body = response.get("body") or {}
        request_id = response.get("request_id")
        result = APIResult(body, request_id, 1)
        provider_error = value.get("error") or body.get("error")
        if provider_error or response.get("status_code") != 200:
            result.error = classify_error(
                BatchResponseError(
                    {"error": provider_error} if provider_error else body,
                    response.get("status_code"),
                    request_id,
                )
            )
        return result

    @staticmethod
    def normalize(result: APIResult) -> APIResult:
        if not isinstance(result.body, dict):
            raise WorkbenchError("response", "OpenAI returned a malformed response.", uncertain=True)
        data = result.body.get("data")
        if not result.artifacts and isinstance(data, list):
            result.artifacts = tuple(
                OutputArtifact(entry.get("b64_json", ""), metadata=sanitize(entry))
                if isinstance(entry, dict)
                else OutputArtifact("")
                for entry in data
            )
        if not result.artifacts and not result.error:
            result.error = WorkbenchError(
                "response",
                "OpenAI returned no image data. Response metadata and usage were saved.",
                uncertain=True,
            )
        return result


class GoogleProvider:
    name = "Google Gemini"
    correlation_key = "key"
    batch_id_pattern = r"batches/[A-Za-z0-9_-]+"
    file_id_pattern = r"files/[A-Za-z0-9_-]+"
    upload_references = False
    cache_batch_downloads = False
    max_batch_bytes = 2_000_000_000

    def __init__(self, api_factory=None, batch_factory=None):
        self.api_factory = api_factory
        self.batch_factory = batch_factory

    def client(self, key, registry, settings, previous_id=None) -> ImageProvider:
        from app.api.google import GoogleImageAPI

        options = {"previous_interaction_id": previous_id} if previous_id is not None else {}
        return (self.api_factory or GoogleImageAPI)(key, registry, settings, **options)

    @staticmethod
    def check_connection(key, registry):
        from app.api.google import available_models

        try:
            visible = available_models(key)
        except WorkbenchError as exc:
            raise ValueError(exc.message) from None
        known = registry.models_for("google")
        listed = ", ".join(m for m in known if m in visible) or "none"
        missing = ", ".join(m for m in known if m not in visible) or "none"
        return (
            f"Google models listed for this key: {listed}. Not listed: {missing}. "
            "No image was generated. Listing does not verify billing, generation or Batch access. "
            "Select an available model explicitly."
        )

    @staticmethod
    def batch_endpoint(model, operation):
        return f"models/{model}:batchGenerateContent"

    def batch_client(self, key, settings, model):
        from app.api.google_batch import GoogleBatchAPI

        return (self.batch_factory or GoogleBatchAPI)(key, settings, model=model)

    @staticmethod
    def check_remote(job, remote):
        if remote.get("display_name") != f"workbench-{job['id']}" or remote.get("model") != job["model"]:
            raise ValueError("Google Batch ownership or model does not match the local job.")
        if remote.get("input_file_id") and remote["input_file_id"] != job["input_file_id"]:
            raise ValueError("Google Batch input file does not match the local job.")

    @staticmethod
    def batch_size_bound(spec: GenerationSpec, references):
        from app.api.google import effective_prompt

        # Each inline reference expands to padded base64. Allow for JSON fields,
        # resource names, options and SDK escaping even when preparing offline.
        size = 4096 + len(json.dumps(effective_prompt(spec)).encode())
        return size + sum(256 + 4 * ((r.byte_count + 2) // 3) for r in references)

    @staticmethod
    def batch_line(spec, paths: list[Path], uploaded, identity, endpoint, registry):
        from app.api.google_batch import build_batch_line

        return build_batch_line(spec, paths, identity)

    @staticmethod
    def parse_batch(value):
        from app.api.google_batch import parse_batch_line

        return parse_batch_line(value)

    @staticmethod
    def normalize(result: APIResult) -> APIResult:
        if not isinstance(result.body, dict):
            raise WorkbenchError("response", "Google returned a malformed response.", uncertain=True)
        if not result.artifacts and not result.error:
            result.error = WorkbenchError(
                "no_image", "Google returned no image. Review the response details."
            )
        return result


PROVIDER_TYPES = {"openai": OpenAIProvider, "google": GoogleProvider}


def batch_endpoint(provider: str, model: str, operation: str) -> str:
    if provider not in PROVIDER_TYPES or operation not in ("generate", "edit"):
        raise ValueError("No registered Batch endpoint for this provider and operation.")
    return PROVIDER_TYPES[provider].batch_endpoint(model, operation)
