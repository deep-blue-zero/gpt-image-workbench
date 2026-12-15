"""Portable PNG copies with app-authored settings; provider originals stay intact."""

from __future__ import annotations

import io
import json
import struct
import zlib

from PIL import Image

from app.processing.images import inspect_bytes
from app.processing.metadata import FIELDS, GOOGLE_OPTIONS, LEGACY_PORTABLE_SCHEMA, PORTABLE_SCHEMA
from app.storage.security import sanitize

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def portable_record(record: dict) -> dict:
    request = sanitize(record.get("request") or {}, for_export=True)
    spec = request.get("spec")
    if not spec or not spec.get("prompt"):
        raise ValueError("This image has no saved generation request to embed.")
    provider = request.get("provider", spec.get("provider", "openai"))
    if provider == "google":
        options = spec.get("google")
        if not isinstance(options, dict) or not set(GOOGLE_OPTIONS) <= options.keys():
            raise ValueError("This image has incomplete Google settings.")
        settings = {
            "prompt": spec["prompt"],
            "model": spec["model"],
            "google": {key: options[key] for key in GOOGLE_OPTIONS},
        }
    elif provider == "openai":
        settings = {field: spec[field] for field in FIELDS if field in spec}
    else:
        raise ValueError("Unknown image provider.")
    return sanitize(
        {
            "schema": PORTABLE_SCHEMA,
            "software": "GPT Image Workbench",
            "provider": provider,
            "spec": settings,
            "operation": spec.get("operation", "generate"),
            "reference_count": len(spec.get("reference_ids", [])),
            "references_included": False,
            "created_at": record["created_at"],
            "original": {
                "sha256": record["sha256"],
                "format": record["format"],
                "width": record["width"],
                "height": record["height"],
            },
            "notice": "Settings added by GPT Image Workbench. Use the unchanged original for provider provenance verification.",
        },
        for_export=True,
    )


def matches_portable_record(saved, payload: dict) -> bool:
    """Preserve compatible installed v1 copies when opening an existing library."""
    if isinstance(saved, dict) and saved.get("schema") == LEGACY_PORTABLE_SCHEMA:
        saved = {**saved, "schema": PORTABLE_SCHEMA, "provider": "openai"}
    return saved == payload


def parameters_text(payload: dict) -> str:
    """Common infotext layout, with only real API controls (no invented SD fields)."""
    spec = payload["spec"]
    if options := spec.get("google"):
        values = {
            "Model": spec["model"],
            "Aspect ratio": options["aspect_ratio"],
            "Image size": options["image_size"],
            "Task": options["task"],
            "Background": options["background"],
            "Software": "GPT Image Workbench",
        }
        if options["thinking_level"] is not None:
            values["Thinking level"] = options["thinking_level"]
        return spec["prompt"] + "\n" + ", ".join(f"{key}: {value}" for key, value in values.items())
    values = {
        "Size": f"{spec['width']}x{spec['height']}",
        "Model": spec["model"],
        "Quality": spec["quality"],
        "Moderation": spec["moderation"],
        "Output format": spec["output_format"],
        "Background": spec["background"],
        "N": spec["n"],
        "Software": "GPT Image Workbench",
    }
    if spec.get("complexity") is not None:
        values["Complexity"] = spec["complexity"]
    return spec["prompt"] + "\n" + ", ".join(f"{key}: {value}" for key, value in values.items())


def text_chunk(key: str, value: str) -> bytes:
    # Uncompressed UTF-8 iTXt: keyword, compression flag/method, language, translated keyword, text.
    data = key.encode("latin-1") + b"\x00\x00\x00\x00\x00" + value.encode("utf-8")
    kind = b"iTXt"
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def embed_png_metadata(raw: bytes, fields: dict[str, str]) -> bytes:
    """Replace untrusted text and EXIF while retaining PNG pixels and provenance chunks."""
    if not raw.startswith(PNG_SIGNATURE):
        raise ValueError("Expected a PNG image.")
    result = [PNG_SIGNATURE]
    offset, inserted, ended = 8, False, False
    while offset + 12 <= len(raw):
        length = struct.unpack_from(">I", raw, offset)[0]
        end = offset + length + 12
        if end > len(raw):
            raise ValueError("Truncated PNG chunk.")
        kind = raw[offset + 4 : offset + 8]
        if kind == b"IDAT" and not inserted:
            result.extend(text_chunk(key, value) for key, value in fields.items())
            inserted = True
        if kind not in (b"tEXt", b"zTXt", b"iTXt", b"eXIf"):
            result.append(raw[offset:end])
        offset = end
        if kind == b"IEND":
            ended = True
            break
    if not inserted or not ended or offset != len(raw):
        raise ValueError("PNG must contain image data and end at IEND.")
    return b"".join(result)


def portable_png(raw: bytes, record: dict) -> bytes:
    info = inspect_bytes(raw)
    if info.sha256 != record["sha256"]:
        raise ValueError("The saved original has changed; portable export stopped.")
    payload = portable_record(record)
    if info.format != "png":
        # PNG avoids another lossy JPEG/WebP encode; the request's output_format stays in spec.
        with Image.open(io.BytesIO(raw)) as image:
            if image.mode not in ("RGB", "RGBA", "L", "LA", "P", "I;16"):
                image = image.convert("RGB")
            image.info.pop("exif", None)
            output = io.BytesIO()
            image.save(output, format="PNG")
            raw = output.getvalue()
    return embed_png_metadata(
        raw,
        {
            "gpt_image_workbench": json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
            "parameters": parameters_text(payload),
        },
    )
