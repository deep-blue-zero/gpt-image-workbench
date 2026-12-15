"""Provider contracts and price arithmetic, independent of the SDK transport tests."""

from dataclasses import replace

import pytest

from app.costs import CostEngine
from app.models.spec import DEFAULT_GOOGLE_MODEL, GenerationSpec, GoogleOptions


@pytest.fixture
def costs(config, registry):
    return CostEngine(config.registry_path("pricing"), registry, config.registry_path("google_pricing"))


@pytest.mark.parametrize(
    ("model", "endpoint", "tiers", "thinking", "rates", "limit"),
    [
        (
            DEFAULT_GOOGLE_MODEL,
            "interactions",
            {"1K": 1120, "2K": 1680, "4K": 3780, "8K": 11340},
            ["minimal", "medium", "high"],
            (1.5, 7.5, 30),
            14,
        ),
        (
            "gemini-nano-banana-2.1",
            "generateContent",
            {"1K": 1120, "2K": 1680, "4K": 3780},
            ["minimal", "medium", "high"],
            (1.5, 7.5, 30),
            14,
        ),
        ("gemini-3-pro-image", "interactions", {"1K": 1120, "2K": 1120, "4K": 2000}, [], (2, 12, 120), 14),
        (
            "gemini-3.1-flash-lite-image",
            "generateContent",
            {"1K": 1120},
            ["minimal", "high"],
            (0.25, 1.5, 30),
            14,
        ),
        (
            "gemini-3.1-flash-image",
            "interactions",
            {"512": 747, "1K": 1120, "2K": 1680, "4K": 2520},
            ["minimal", "high"],
            (0.5, 3, 60),
            14,
        ),
        ("gemini-2.5-flash-image", "generateContent", {"1K": 1290}, [], (0.3, 2.5, 30), 3),
    ],
)
def test_google_models_contract_and_price(
    config, registry, costs, model, endpoint, tiers, thinking, rates, limit
):
    cap = registry.get(model)
    assert cap["provider"] == "google" and cap["standard_api"] == endpoint
    assert cap["batch_api"] == "batchGenerateContent"
    assert cap["image_sizes"] == list(tiers) and cap["thinking_levels"] == thinking
    assert cap["max_references"] == limit
    spec = GenerationSpec.for_google("安", model=model, reference_ids=tuple(str(i) for i in range(limit)))
    for size, tokens in tiers.items():
        selected = replace(spec, google=GoogleOptions(image_size=size))
        registry.validate(selected)
        registry.validate_batch(selected)
        standard = costs.estimate(selected, config.settings)
        batch = costs.estimate(selected, config.settings, "batch")
        assert standard.output_tokens == tokens
        assert standard.output_usd == pytest.approx(tokens * rates[2] / 1e6)
        assert batch.usd == pytest.approx(standard.usd / 2)
        if model == "gemini-3-pro-image":
            assert standard.image_input_tokens == 560 * limit
        for mode, discount in (("standard", 1), ("batch", 0.5)):
            usage = {
                "input_tokens": 27,
                "input_tokens_details": {"image_tokens": 21, "text_tokens": 6},
                "output_tokens": tokens + 3,
                "output_tokens_details": {"image_tokens": tokens, "text_tokens": 3},
                "reasoning_tokens": 26,
                "total_tokens": 27 + tokens + 3 + 26,
            }
            assert costs.calculate(model, usage, mode) == pytest.approx(
                (27 * rates[0] + 29 * rates[1] + tokens * rates[2]) * discount / 1e6
            )
    for level in thinking:
        registry.validate(replace(spec, google=GoogleOptions(thinking_level=level)))
    for invalid in (
        replace(spec, google=GoogleOptions(image_size="6K")),
        replace(spec, google=GoogleOptions(thinking_level="low")),
        replace(spec, google=GoogleOptions(aspect_ratio="100:1")),
        replace(spec, reference_ids=(*spec.reference_ids, "extra")),
        replace(spec, moderation="auto"),
        replace(spec, quality="high"),
        replace(spec, width=1024),
        replace(spec, n=2),
        replace(spec, stream=True),
        replace(spec, provider="openai"),
    ):
        with pytest.raises(ValueError):
            registry.validate(invalid)


def test_google_layers_continuation_and_batch_exclusions(costs, config, registry):
    def edit(**kwargs):
        return GenerationSpec.for_google("a", options=GoogleOptions(**kwargs), reference_ids=("source",))

    layers = edit(task="layers", layer_count=5, image_size="8K")
    assert costs.estimate(layers, config.settings).output_tokens == 5 * 11340
    for allowed in (
        layers,
        edit(task="segment"),
        edit(task="depth"),
        edit(background="transparent"),
        edit(conversation="start"),
    ):
        registry.validate(allowed)
        with pytest.raises(ValueError, match="Batch"):
            registry.validate_batch(allowed)
    with pytest.raises(ValueError, match="token limit"):
        registry.validate(edit(task="layers", layer_count=6, image_size="8K"))
    history = costs.estimate(edit(conversation="continue"), config.settings)
    assert (
        history.text_tokens + history.image_input_tokens
        == registry.get(DEFAULT_GOOGLE_MODEL)["input_token_limit"]
    )
    with pytest.raises(ValueError, match="conversation"):
        registry.validate(replace(edit(conversation="start"), model="gemini-nano-banana-2.1"))
    with pytest.raises(ValueError, match="background"):
        registry.validate(replace(edit(background="transparent"), model="gemini-3-pro-image"))


def test_google_calculated_usage_does_not_invent_modality_or_ignore_invalid_counts(costs):
    valid = {"input_tokens": 3, "output_tokens": 2, "output_tokens_details": {"image_tokens": 2}}
    for patch in (
        {"input_tokens": -1},
        {"input_tokens": True},
        {"output_tokens": 3},
        {"output_tokens_details": {}},
        {"output_tokens_details": {"text_tokens": 1, "image_tokens": 2}},
        {"reasoning_tokens": 1.3},
        {"total_tokens": 1},
        {"search_queries": -1},
        {"tool_tokens": -2},
    ):
        assert costs.calculate(DEFAULT_GOOGLE_MODEL, {**valid, **patch}) is None
    valid["search_queries"] = 3
    assert costs.calculate(DEFAULT_GOOGLE_MODEL, valid) == pytest.approx((3 * 1.5 + 2 * 30) / 1e6 + 3 * 0.014)
