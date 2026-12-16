"""Common adapter boundary. Raw image data stays out of the metadata envelope."""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, NotRequired, Protocol, TypedDict

from app.api.errors import WorkbenchError
from app.models.spec import GenerationSpec


def valid_count(value: Any) -> bool:
    """Only exact, nonnegative counters that can round-trip through browser JSON."""
    return type(value) is int and 0 <= value < 2**53


class UsageRecord(TypedDict, total=False):
    """Reported token counts shared by both adapters. Missing counts stay unknown."""

    input_tokens: int
    input_tokens_details: dict[str, int]
    output_tokens: int
    output_tokens_details: dict[str, int]
    reasoning_tokens: int
    tool_tokens: int
    cached_tokens: int
    total_tokens: int
    search_queries: int


class RemoteBatch(TypedDict):
    """Fields shared by validated Batch envelopes, alongside provider diagnostics."""

    id: str
    status: str
    input_file_id: NotRequired[str]
    output_file_id: NotRequired[str | None]
    error_file_id: NotRequired[str | None]


@dataclass(frozen=True)
class OutputArtifact:
    data: bytes | str = field(repr=False)
    mime_type: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, repr=False)
class TemporaryDisplay:
    """For a single browser response only. No export or storage method."""

    parts: tuple[dict, ...]
    images: tuple[OutputArtifact, ...]
    suggestions: tuple[str, ...]
    sources: tuple[dict, ...]
    grounded: bool


@dataclass
class APIResult:
    body: dict[str, Any]
    request_id: str | None
    attempts: int
    artifacts: tuple[OutputArtifact, ...] = ()
    error: WorkbenchError | None = None
    temporary: TemporaryDisplay | None = field(default=None, repr=False)

    @property
    def usage(self) -> UsageRecord | None:
        value = self.body.get("usage")
        return value if isinstance(value, dict) else None


class ImageProvider(Protocol):
    def run(
        self,
        spec: GenerationSpec,
        reference_paths: list[Path],
        cancel: threading.Event,
        on_attempt: Callable[[int], None],
        on_preview: Callable[[str], None],
    ) -> APIResult: ...

    def close(self) -> None: ...
