"""Ordered, verified library references. Remote conversation state never comes from a file."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

from app.models.spec import GenerationSpec
from app.storage.security import register_private_handle


@dataclass(frozen=True)
class ReferenceImage:
    identity: str
    path: Path
    mime_type: str
    byte_count: int
    sha256: str


def resolve_references(repo, spec: GenerationSpec, cap, *, cache=None) -> list[ReferenceImage]:
    """Recheck original bytes after preview and before a new submission."""
    found = {} if cache is None else cache
    result = []
    for index, identity in enumerate(spec.reference_ids):
        previous = index == 0 and spec.google and spec.google.conversation == "continue"
        if identity not in found:
            record = repo.image(identity)
            path = repo.image_path(identity)
            try:
                size = path.stat().st_size
                if size != record["byte_count"]:
                    raise ValueError("A stored reference has changed. Reimport it before submitting.")
                with path.open("rb") as source:
                    digest = hashlib.file_digest(source, "sha256").hexdigest()
            except OSError:
                raise ValueError("A reference cannot be read. Check its file and permissions.") from None
            if digest != record["sha256"] or path.suffix.lower() != "." + record["format"]:
                raise ValueError("A stored reference has changed. Reimport it before submitting.")
            found[identity] = ReferenceImage(identity, path, record["mime_type"], size, digest)
        item = found[identity]
        if not previous and item.byte_count >= cap["max_reference_bytes"]:
            raise ValueError(
                f"{spec.model} requires each reference to be smaller than {cap['max_reference_bytes']:,} bytes."
            )
        result.append(item)
    return result


def previous_interaction(repo, spec: GenerationSpec) -> str | None:
    if spec.google is None or spec.google.conversation != "continue":
        return None
    record = repo.image(spec.reference_ids[0])
    request = record.get("request") or {}
    parent = request.get("spec") or {}
    handle = (request.get("response") or {}).get("interaction_id")
    if (
        record["kind"] != "generated"
        or request.get("provider") != "google"
        or request.get("processing_mode") != "standard"
        or parent.get("model") != spec.model
        or (parent.get("google") or {}).get("conversation") not in ("start", "continue")
        or not isinstance(handle, str)
        or not handle.strip()
    ):
        raise ValueError(
            "Continue needs a gallery image from a stored Google interaction with this same model. "
            "Choose 'Use just this request' to send the selected image as a new edit."
        )
    register_private_handle(handle)
    return handle
