# Updating supported models and prices

The shipped registries live in `app/defaults`. To override a registry, copy
`capabilities.json` or `pricing.json` (OpenAI), or `google_capabilities.json` or
`google_pricing.json` (Gemini Developer API) here under its existing name and
restart the application. Never put credentials here. Model and family IDs must
be unique across providers. Existing OpenAI overrides continue to work.

Google estimates use the model-specific image token table and separate Standard
and Batch prices. Keep both tables and the source date current when changing a
rate. Check each model card for API and tier support. The app never infers
support by matching part of a model name.

Only add documented model identifiers. Keep endpoint-specific moderation,
streaming, quality and size constraints accurate. Each request stores its pricing
snapshot, so updating a rate will not rewrite historical costs. The supported models
have no documented seed control. The reserved
`seed_parameter` registry entry is null and no seed is sent.

OpenAI's output calculator formula uses the configured long-edge grid,
rounds the short-edge grid with ties to even, multiplies the two, and scales by
`(2,000,000 + width × height) / 4,000,000`, rounding up. This is an output-token
estimate. Actual prices can vary. Input token allowances are disclosed in every
prepared request and can be adjusted for references in Settings.

For GPT Image 2.6, apply `output_token_multipliers` after rounding the base token
count up. Use ×4.2 for low, ×3.3 for medium and ×1 for other explicit qualities. Round that result
to the nearest integer, with positive half-ties up (JavaScript `Math.round`).
The pricing registry links the official calculator asset for those factors.
The 2.6 family has Standard rates but no verified Batch rates or capabilities.
`complexities` allows explicit planning effort only on documented models.
An absent or empty list permits only omission of the request field.

Official Batch support is explicit and independent of synchronous endpoint
support. A capability entry's `batch_endpoints` lists `generate` and/or `edit`.
An absent or empty list disables Batch for that model. The OpenAI registry
enables both operations for GPT Image 2.5 aliases and snapshots. Google enables
ordinary generation and editing on its six listed models through
`batchGenerateContent`. Its Batch controls exclude Search, conversational
state, special perception tasks and explicit transparency. Never enable a
model by assuming that all Images models support Batch.

`rates_per_million` contains Standard token prices. `batch_rates_per_million`
contains official Batch prices, currently 2.50/4.00/15.00 USD per million
text-input/image-input/image-output tokens for the 2.5 family. The estimator
reads the rate for the selected mode. A fixed discount is never assumed.
Old custom registries without Batch capabilities or rates will produce a clear
local validation error instead of silently changing the mode. Saved requests
retain their original price snapshot, including when Batch results are imported
after prices change. Unsubmitted saved jobs require a new preview if their
estimate or pricing version changes.
