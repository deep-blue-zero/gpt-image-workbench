# Testing and qualification

## Multi-provider branch · 2026-12-15

The v0.2.2 baseline at `28279af` passed **219 offline tests** before the
integration. The expanded Windows Python 3.12 suite passed **364 tests** with
the two paid tests deselected. Ruff, formatting, `pip check` and wheel build
passed. No OpenAI or Google paid call was authorized or made for this branch.

**Offline-tested** means a local fixture, SDK transport, browser or package
test exercised the behavior. **Live-qualified** requires a real provider
response for that particular case. **Unqualified** means no verification of
the stated external behavior. No live qualification transfers between models.

| Capability | Current evidence | Unqualified scope |
| --- | --- | --- |
| OpenAI generation and editing | Offline-tested SDK requests, moderation, output settings, streaming and original-byte persistence. Historical 2.5 calls below | Paid 2.6 calls, broad snapshot coverage and live streaming |
| Google connection and model choices | Offline-tested list requests, wrong-provider safeguards and per-model validation | Access with a specific key, quota and billing eligibility |
| Google generation and editing | Offline-tested Interactions and generateContent payloads, ordered references, native turns, text plus images and refusals | Provider acceptance, model quality, conversation retention and live token counts |
| Alpha, layers, isolation, depth, normals and segmentation maps | Offline-tested task prompts, parameters, multi-output imports and synthetic transparent files up to 8192×8192 | Live layer count, geometry, transparency, depth accuracy and 8K delivery |
| Temporary Google Search | Offline-tested SDK tools, suggestions, source links, same-origin confirmation, one-use display, refusal privacy and usage | Actual Google widgets, returned citations, query counts and charges |
| Shared gallery, comparisons and exports | Offline-tested original bytes, edit lineage, callbacks, independent samples, JSON and CSV | Scientific equivalence of different model controls is not assumed |
| Batch for both providers | Offline-tested JSONL, SDK serialization, create, lookup, cancel, restart, partial success, extra images, duplicate and missing lines | Live upload, processing, cancellation, retention, delivery, discount and billing |
| Prices and budget guards | Offline-tested rate snapshots, incomplete usage, competing reservations, monthly limits, concurrent saves and unknown outcomes | Provider invoices, promotional balance and account-wide enforcement |
| Storage and metadata | Offline-tested migration from v0–v2, rollback, future schema refusal, legacy portable PNGs, untrusted settings and redaction | Third-party recognition and retention of portable metadata |

A headless Edge run exercised the real local UI with both providers simulated
and external browser requests blocked. It confirmed a one-use Search result,
generated with the OpenAI fixture, moved it through Gallery to a Google edit,
then sent that result back for an OpenAI edit. Three originals had the expected
parents. The fourth request had only a temporary view. A separate demo check
covered model switching, preserved controls, portable recovery, comparison
preview, gallery source selection and settings. No real API key was needed.

Both the installed and portable Windows builds passed the offline package
checks with no system Python on the child process PATH. The checks exercised
the packaged Google SDK, both credential targets, a legacy library migration,
Standard and Batch cost previews, WebP references, restart and preservation
of the library through upgrade and uninstall. They used a separate test
installation and disposable credentials. Since the independent package report
review, the script also compares both downloads to the SHA-256 manifest before
launch and records both hashes. The GitHub Actions report includes the workflow
commit. The regression suite rejects an archive changed after the build.

A mixed-provider Batch exercise submitted one simulated job to each provider,
reopened the library and imported them twice. It retained two usage records and
three originals. A local stop during upload prevented job creation, and a
local stop after creation left the remote jobs running. Both providers also
honored cancellation while recording the last state change before dispatch.
Malformed usage on otherwise valid images no longer prevents the dashboard
from displaying other requests.

See the [independent review](INDEPENDENT_REVIEW.md) for risk findings and retest
results. Tests use disposable libraries. The live checks are optional and
billable. Use only the authorized test file and provider-specific switches
documented under [Tests and maintenance](USAGE.md#tests-and-maintenance).
Never supply a real key to CI.

## Reproduce the offline checks

From the repository root after installing the pinned dependencies, run the
following in PowerShell.

```powershell
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m ruff check app tests scripts
.\.venv\Scripts\python.exe -m ruff format --check app tests scripts
.\.venv\Scripts\python.exe -m pytest -q -m "not live"
.\.venv\Scripts\python.exe -m pip wheel --no-deps --wheel-dir dist .
```

The SDK tests intercept HTTP with in-memory transports. The desktop tests open
temporary local servers. A Windows vault test writes randomly generated values
only under disposable target names. See [Windows distribution](WINDOWS_DISTRIBUTION.md)
to build and exercise the frozen packages separately.

## Historical checks

### Windows desktop release checks — 2026-11-15

- 214 offline tests passed, with the paid live test deselected.
- Lint, formatting, and dependency checks passed.
- Both the frozen portable executable and installed executable launched with
  Python absent from the child process PATH, using the bundled interpreter.
- The package probes exercised Tk, Windows Credential Manager with disposable
  fake credentials, the HTTP UI, shipped model registries, and local image storage.
- Reinstall preserved original sample image bytes and saved settings; uninstall
  preserved the library. The test installer uses an isolated application registration.
- Browser testing verified session-only API-key entry, field clearing, and
  disconnect without restarting. No live OpenAI request was submitted.

The release workflow repeats the offline tests and packaged checks on a fresh
Windows runner before uploading the installer and ZIP. The startup probe also
fetches the packaged frontend JavaScript and CSS. These checks do not establish
provider model access or billing behavior. Packages are initially unsigned.

See [Windows distribution](WINDOWS_DISTRIBUTION.md) for building and publishing.

### Initial public release checks — 2026-11-14

Windows with Python 3.12 passed the initial release checks.

- 197 tests passed; the one paid live test was explicitly deselected.
- Ruff lint and formatting checks passed.
- Installed dependencies passed `pip check`.

### Historical live checks and limits

During private development, separately authorized GPT Image 2.5 requests verified
generation and reference editing, original file preservation, metadata, usage
records, a maximum-resolution edit, and persistence of provider refusals. Those
checks apply only to those specific requests.

Private source images, prompts, request identifiers, account usage, screenshots,
and full development receipts are intentionally not distributed in this repository.
The records concern previous requests. No live run was made on this branch.

Official Batch remains implemented and offline-tested without a qualified live
Batch run. Broader model/snapshot coverage, 2.6 paid smoke-test qualification,
multi-reference editing combinations, streaming, and billing reconciliation
remain outside the release's claimed verification.
