# API implementation notes

The shipped capability and pricing files record a **2026-12-13** source review.
The Google image, Search and Batch documentation was also checked on 2026-12-15.
The pinned transports are OpenAI Python 2.54.0 and Google Gen AI Python 3.9.0.
Model listing, SDK serialization and acceptance by a funded account are separate
checks. See [qualification](TESTING.md) and the [endpoint decision](ADR-001-providers.md).

## OpenAI

The official Images SDK uses generation and editing at `api.openai.com/v1`.
Edits submit original bytes as named MIME-typed multipart files. The SDK's
public `extra_body` extension carries documented fields absent from explicit
signatures, including edit moderation. Both operations preserve the selected
`auto` or `low` value. Low reduces filtering strictness while content policy
still applies. The app displays returned moderation fields without deriving
a score. GPT Image 2.6 allows optional complexity. SVG, animated output, markup
overlays, Responses API history and 2.6 Batch are outside this implementation.

The pricing file retains the output grid and documented calculator asset,
including the separate 2.6 low and medium multipliers. Preview uses a UTF-8
byte allowance for text, configurable reference tokens and 100 estimated image
tokens per requested partial preview. See [registry maintenance](../config/README.md).

## Google Gemini Developer API

Use a Gemini API project key from [AI Studio](https://aistudio.google.com/apikey).
The SDK client uses an explicit key, Developer API mode, `v1beta` and
`generativelanguage.googleapis.com`. Ambient endpoint overrides, Enterprise
credentials, SDK debug recording, SDK retries and automatic continuation are
disabled. No Google credential is needed for OpenAI or offline use. The read-only
check intersects the [models list](https://ai.google.dev/gemini-api/docs/models)
with the local registry. Access depends on the project and service restrictions.
See [API key guidance](https://ai.google.dev/gemini-api/docs/api-key).

| Model card | Standard endpoint | Output tier and estimated image tokens |
| --- | --- | --- |
| [Nano Banana 3](https://ai.google.dev/gemini-api/docs/models/gemini-nano-banana-3) | Interactions | 1K 1,120 · 2K 1,680 · 4K 3,780 · 8K 11,340 |
| [Nano Banana 2.1](https://ai.google.dev/gemini-api/docs/models/gemini-nano-banana-2.1) | generateContent | 1K 1,120 · 2K 1,680 · 4K 3,780 |
| [Pro](https://ai.google.dev/gemini-api/docs/models/gemini-3-pro-image) | Interactions | 1K and 2K 1,120 · 4K 2,000 |
| [2 Lite](https://ai.google.dev/gemini-api/docs/models/gemini-3.1-flash-lite-image) | generateContent | 1K 1,120 |
| [2](https://ai.google.dev/gemini-api/docs/models/gemini-3.1-flash-image) | Interactions | 512 747 · 1K 1,120 · 2K 1,680 · 4K 2,520 |
| [Original](https://ai.google.dev/gemini-api/docs/models/gemini-2.5-flash-image) | generateContent | 1K 1,290 |

- Interactions sends ordered `input`, `response_format`, optional thinking
  and explicit `store`. A stored continuation sends `previous_interaction_id`
  instead of resending the selected parent. Additional images follow in order.
  Only a locally recorded Standard turn on the same model qualifies. See
  [Interactions](https://ai.google.dev/gemini-api/docs/interactions).
- generateContent uses ordered inline image parts, then text. Model-specific
  `imageConfig`, thinking and output modalities live in the generation config.
  Auto aspect and fixed size defaults omit the corresponding parameter.
  The app uses the [inline payload limit](https://ai.google.dev/gemini-api/docs/file-input-methods)
  and a conservative envelope estimate. It never resizes references to fit.
- [Native transparency](https://ai.google.dev/gemini-api/docs/image-generation#native-alpha-transparency)
  requests an RGBA PNG on Nano Banana 3. Layers and perception tasks use
  explicit prompt instructions and PNG responses on that model. The app
  preserves each returned image, its actual type, response order, dimensions
  and parent. It does not synthesize missing layers or compute local masks.
- The response parser distinguishes output parts from thoughts. It retains
  text and image order, safe public diagnostics, usage and finish reasons.
  A refusal, text-only response or malformed part is visible even if another
  part succeeded. Image data, SDK thought signatures, credentials and stored
  interaction handles are excluded from exports and portable settings.

## Search, prices and local accounting

The [Google rate registry](../app/defaults/google_pricing.json) stores USD per
million tokens and tier costs from [Developer API pricing](https://ai.google.dev/gemini-api/docs/pricing).
It prices reported image tokens separately from text and thinking. Preview plans
for 256 commentary tokens when enabled, 1,024 thinking tokens on reasoning
models and 560 input tokens per reference for Pro. Other models use the editable
reference allowance. A continuation plans for the full model input limit.
These are disclosed allowances. The number and size of actual images may vary.

Search has its own temporary view. A single browser POST requires a valid local
origin, user navigation, a fresh one-use plan and explicit confirmation.
Suggestions must be displayable without scripts or remote subresources. Search
responses avoid Gradio's result cache, library images, thumbnails and exports.
Only prompt/settings, outcome, returned counts, usage and local estimates are
recorded. Error handling discards provider-controlled text for this workflow.
Unexpected Search output is withheld in autosaving workflows.
See [grounding terms](https://ai.google.dev/gemini-api/terms#grounding-with-google-search).

Search planning allows three queries at $14 per thousand with no free quota
assumed. Returned query or tool counts can be incomplete. The stored token
subtotal is separate from the total estimate because [billable queries may
differ](https://ai.google.dev/gemini-api/docs/google-search#counting-billed-search-queries).
The allowance display never queries an account or applies promotional discounts.

Both providers keep one price snapshot per request and charge usage once per
response. Missing token breakdowns retain estimates. Provider and combined
limits are checked under a SQLite writer lock. A new Standard plan is checked
as a whole and each call reserves individually. A Batch plan reserves all jobs
together. After a timeout or ambiguous acceptance, the app retains the reservation
and does not automatically replay the call.

## Official Batch

OpenAI uses the 2.5 aliases and pinned snapshots. JSONL rows use `custom_id`,
a per-operation Images URL, and uploaded `vision` file IDs for edits. Google
uses [Batch generateContent](https://ai.google.dev/gemini-api/docs/batch-api)
with a Files upload of keyed JSONL containing ordered inline bytes. It checks
the expected model and locally generated job name when recovering a remote
job. The pinned SDK omits some operation metadata from its typed object.
An HTTP response hook reads those fields only for Batch operations.

Provider, model and operation determine remote job groups. Local IDs correlate
out-of-order responses. Re-importing a previously accepted line verifies its
digest and uses deterministic artifact IDs. A conflicting duplicate is flagged.
Missing and ambiguous results retain unresolved costs. The UI never retries
a failed child request by switching to another model. Local cancellation and
remote cancellation are separate actions.

Each provider has an explicit Batch price table. Google's published 50% Batch
rule supplies estimates for Pro and 3.1 Flash Image where the Standard table is
the source. Provider billing, discounts and end-to-end remote completion remain
unqualified. A local queue never receives Batch rates.

## Original and portable files

The original stays byte-identical. The separate PNG contains allowlisted,
workbench-authored metadata. It does not certify provenance or guarantee
third-party extraction. See [portable settings](USAGE.md#portable-images-with-embedded-settings).

## OpenAI sources

- [Image generation guide](https://developers.openai.com/api/docs/guides/image-generation)
- [Image prompting guide](https://developers.openai.com/api/docs/guides/image-prompting)
- [Generation reference](https://developers.openai.com/api/reference/resources/images/methods/generate)
- [Editing reference](https://developers.openai.com/api/reference/resources/images/methods/edit)
- [Pricing](https://developers.openai.com/api/docs/pricing)
- [Batch guide](https://developers.openai.com/api/docs/guides/batch)
- [GPT Image 2.6 Sunburst](https://developers.openai.com/api/docs/models/gpt-image-2.6-sunburst)
- [GPT Image 2.6 Flare](https://developers.openai.com/api/docs/models/gpt-image-2.6-flare)
