from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

PRESETS = [
    "1024x1024",
    "1536x1024",
    "1024x1536",
    "864x1536",
    "1536x864",
    "2048x2048",
    "2048x1152",
    "1152x2048",
    "2560x1440",
    "1440x2560",
    "3840x2160",
    "2160x3840",
]


DEFAULT_GOOGLE_MODEL = "gemini-nano-banana-3"


@dataclass(frozen=True)
class GoogleOptions:
    """Developer API controls. Conversation handles come only from the local parent request."""

    aspect_ratio: str = "1:1"
    image_size: str = "1K"
    thinking_level: str | None = None
    background: str = "auto"
    include_text: bool = True
    grounding: bool = False
    task: str = "image"
    layer_count: int = 3
    conversation: str = "off"


@dataclass(frozen=True)
class GenerationSpec:
    model: str = "gpt-image-2.5-sunburst"
    prompt: str = ""
    width: int | None = 1024
    height: int | None = 1024
    quality: str | None = "high"
    output_format: str | None = "png"
    background: str | None = "auto"
    moderation: str | None = "auto"
    n: int = 1
    output_compression: int | None = None
    stream: bool = False
    partial_images: int = 0
    operation: str = "generate"
    reference_ids: tuple[str, ...] = ()
    complexity: str | None = None
    provider: str = "openai"
    google: GoogleOptions | None = None

    @classmethod
    def for_google(
        cls,
        prompt: str,
        *,
        model: str = DEFAULT_GOOGLE_MODEL,
        options: GoogleOptions | None = None,
        reference_ids: tuple[str, ...] = (),
        operation: str | None = None,
    ) -> GenerationSpec:
        return cls(
            model=model,
            prompt=prompt,
            provider="google",
            google=options or GoogleOptions(),
            width=None,
            height=None,
            quality=None,
            output_format=None,
            background=None,
            moderation=None,
            reference_ids=tuple(reference_ids),
            operation=operation or ("edit" if reference_ids else "generate"),
        )

    @property
    def size(self) -> str:
        if self.google is not None:
            return f"{self.google.aspect_ratio} · {self.google.image_size}"
        return f"{self.width}x{self.height}"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> GenerationSpec:
        data = dict(value)
        data["reference_ids"] = tuple(data.get("reference_ids", ()))
        if isinstance(data.get("google"), dict):
            data["google"] = GoogleOptions(**data["google"])
        return cls(**data)
