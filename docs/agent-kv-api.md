# Agent-KV API

Agent-KV is Unstract's agentic key-value extraction product: upload a document plus a
`keys.json`-style extraction schema, get back a job id, poll a verbose agent-centric
status document, and fetch a rich result (record + per-field QA/challenger audit
trail).

This document describes the API **as built in this repo** — the OSS scaffold (routes,
validation, dispatch, job lifecycle, key management). The document, `keys.json` schema,
and OCR/LLM extraction pipeline itself are described only insofar as they shape the
contract; the extraction engine ships as a cloud executor plugin (see
[§6, 501 behavior](#10-when-the-engine-is-unavailable-501-behavior) below).

Design background: `docs/superpowers/specs/2026-08-28-agent-kv-api-design.md` (referred
to as "the spec" throughout this document; section numbers below are spec section
numbers). This document records what shipped, including a handful of places where the
implementation is more specific than — or diverges from — the spec's sketch. Those are
called out explicitly rather than silently reconciled.

## 1. Authentication

There are two independent auth schemes on two different URL prefixes:

| Surface | Prefix | Auth |
|---|---|---|
| Public execution API (submit/status/result/cancel) | `/api/v1/agentic-extract/…` (under the platform API prefix, beside the tenant subfolder rather than inside it) | `Authorization: Bearer <AgentKVKey>` — a dedicated per-organization key, validated by the view itself |
| Key management (create/list/rotate/revoke) | `{PATH_PREFIX}/unstract/…/agent-kv/keys/…` (tenant-scoped, alongside Platform API key management) | Session auth, `IsOrganizationAdmin` only |

The execution prefix (`AGENT_KV_PATH_PREFIX`, default `api/v1/agentic-extract`) sits **outside** the
tenant-subfolder/organization-middleware chain — it is added to `WHITELISTED_PATHS` in
`backend/backend/settings/base.py` — because a caller authenticates with an API key, not
a session/org header. Every view under it therefore owns its own auth via the
`AgentKVKeyValidator.validate_api_key` decorator (`backend/agent_kv/key_validator.py`),
which:

1. Requires `Authorization: Bearer <key>` where `<key>` is a UUID.
2. Looks up an active (`is_active=True`) `AgentKVKey` by that UUID.
3. Injects the resolved key object as `agent_kv_key` into the view kwargs, which every
   subsequent lookup filters by (`organization_id=agent_kv_key.organization_id`) — this
   is what makes a job in another org indistinguishable from an unknown job id (both
   404, see [Status](#4-status--get-apiv1agentic-extractjob_id)).

**Drift from the spec:** spec §6.1 describes this as "every endpoint 401s without a
valid key." The implementation returns **403** (`api_v2.exceptions.Forbidden`, reused
as-is rather than adding a new exception class) for both a missing/malformed
`Authorization` header and an unknown/inactive key. This is exercised directly by
`backend/agent_kv/tests/test_auth.py` and `test_job_views.py::test_all_job_views_401_without_key`
(the test name predates the code's actual status; both assert `403`). Document the code:
**403, not 401**, for any auth failure on the public prefix.

Key management (`backend/agent_kv/views.py`, `AgentKVKeyViewSet`) is a standard DRF
`ModelViewSet` scoped by the global `OrganizationFilterBackend` and gated by
`IsOrganizationAdmin` (`backend/agent_kv/permissions.py`). It is shaped on
`platform_api.views.PlatformApiKeyViewSet`, including **where the plaintext key is
and is not returned**:

| action | serializer | `key` |
|---|---|---|
| `list` | `AgentKVKeyListSerializer` | masked, `****-<last 4>`; adds `created_by_email` |
| `retrieve` / `create` / `rotate` | `AgentKVKeyDetailSerializer` | **full value** |
| `create` (request) | `AgentKVKeyCreateSerializer` | `name`, `description`, both required and sanitised |
| `partial_update` (request) | `AgentKVKeyUpdateSerializer` | `description`, `is_active` |

The split exists because `list` backs a table of every key in the organization:
returning real values there puts the whole set on screen to read one of them. The
three single-key responses each answer a deliberate request for one key.

**Getting the adapter ids**: each adapter row under *Settings → LLMs /
X2Text* has a **Copy ID** button in its action column
(`ResourceTable`'s opt-in `handleCopyId`, wired by
`frontend/src/components/tool-settings/tool-settings/ToolSettings.jsx`). That
copies the instance UUID this API expects — not `adapter_id`, which is the
provider descriptor (`anthropic|90ebd4cd-…`) shared by every instance of that
provider and rejected here as "no such adapter in this organization". The same
ids are listable at
`GET {PATH_PREFIX}/unstract/{org}/adapter/?adapter_type=LLM`.

**Browser UI**: *Settings → SuperExtract API Keys*
(`frontend/src/components/settings/agent-kv-keys/AgentKvKeys.jsx`, routed at
`settings/agent-kv-keys` behind `RequireAdmin`). It is a thin wrapper over the shared
`ApiKeyManager` screen that also backs Platform API keys and Global API deployment
keys — create, copy, rotate, enable/disable and delete. Admin-only, matching
`IsOrganizationAdmin` on the viewset. Each active key also has a **Download Postman
collection** button. The file contains that key in full, so treat it as a secret.

Routes (`backend/agent_kv/urls.py`, mounted at `agent-kv/` under
`backend/backend/urls_v2.py`):

```
GET/POST    .../agent-kv/keys/
GET/PATCH/DELETE .../agent-kv/keys/<uuid:pk>/
POST        .../agent-kv/keys/<uuid:pk>/rotate/     # replaces `key` with a new UUID
GET         .../agent-kv/keys/<uuid:pk>/postman-collection/   # 409 if the key is inactive
```

Key storage follows the same conventions as Platform API key management (D5) —
plaintext-at-rest UUID keys, not hashed-at-rest; that hardening is explicitly deferred,
not a v1 gap unique to this feature.

## 2. The extraction schema (`keys` field)

> **This section describes the `kv` extractor's schema language.** It is what
> you send as `keys` when `extractors[].name` is `"kv"` (see
> [§3](#3-submit--post-apiv1agentic-extract-multipart)). The `table` extractor's `keys` is
> just `{"target_table": "<name>"}` and needs none of this.
>
> This note used to open "which is not routable on this deployment", with the
> language documented ahead of the extractor's release. The extractor is
> released; the language is unchanged, as it was frozen then.

The `keys` submit field — spec-called "keys.json" — is a JSON object describing what to
extract. It compiles through `unstract.agent_kv_schema.compile_schema`
(`unstract/agent-kv-schema/src/unstract/agent_kv_schema/`), the **single schema compiler
in the system**: the OSS API validates with it at submit time, and
the cloud engine imports the same package to execute — the schema language cannot drift
between validation and execution by construction (spec §5.1).

### Node types

A schema node is one of three shapes, decided structurally:

- **Interior node** — every value is itself an object → its keys are child nodes, and
  nesting continues (dotted path, e.g. `vendor.address.city`).
- **Leaf node** — no value is an object → defined by scalar attributes:

  | Attribute | Required | Meaning |
  |---|---|---|
  | `description` | **yes** | Prompted to the extractor; also fed to the breadcrumb-prefixed `effective_description`. |
  | `format` | no (default `string`) | `string` \| `number` \| `currency` \| `date` \| `enum:v1,v2,…` \| `regex:<pattern>` \| any other free-text hint. `number`/`currency` parse via a strip-then-`float()` check; `date` accepts a fixed set of common formats; `enum` matches case-insensitively, and an `enum:true,false` key comes back in `record` and `normalized_record` as a JSON boolean (`true`/`false`; a blank value stays `""`); `regex` is `re.fullmatch`. |
  | `required` | no (default `false`) | Completeness is checked separately from format. |
  | `aliases` | no (default `[]`) | Alternate names/labels to help the extractor recognize the field. |
  | `multivalued` | no (default `false`) | Value is a comma-separated string, also when the model answers with a list (`["Moisture", "Ash"]` comes back as `"Moisture, Ash"`); each element is format-checked independently. |
  | `correct_from_custom_data` | no | Dotted path into `custom_data` holding this key's known value, e.g. `"batch_id"`. See §3b-1. Not allowed on a `multivalued` key or an array column. |

  A node mixing object values and scalar attributes is a **compile-time error**
  ("mixes object children and scalar attributes"), as is a leaf with unknown attribute
  keys or a missing `description`.

- **Array node** — has an `_array` key → a flat (non-nested) row schema:

  ```json
  "line_items": {
    "description": "One row per invoice line",
    "_key": "sku",
    "_array": {
      "sku": {"description": "SKU"},
      "total": {"description": "Line total", "format": "currency"}
    }
  }
  ```

  `_array`'s value is itself a flat object of leaf columns (row-local paths, not
  dotted). `description` is optional context; `_key` (optional) names a column used for
  row identity in downstream scoring, otherwise rows are matched positionally. A
  nested array inside an array's row schema is rejected at compile time ("not supported
  in P8a") — arrays are single-level only in v1.

  `_dedup` (optional, default `true`) controls whether rows identical in **every**
  extracted column are collapsed to one. Leave it on for documents where
  layout-preserving OCR repeats a row once per replicate column — that is what it
  exists for. Set it to `false` when your documents can genuinely contain two
  identical rows:

  ```json
  "line_items": {
    "_dedup": false,
    "_array": {
      "description": {"description": "Line description"},
      "total": {"description": "Line total", "format": "currency"}
    }
  }
  ```

  With `_dedup: true` an invoice listing the same item twice comes back with one
  row, so the row count — and any `_constraints` aggregate over those rows — is
  wrong. The default is `true` only because flipping it would break the OCR corpus
  the extractor was built against; it is not the safer value for every document.
  Must be a JSON boolean: `"false"` as a string is rejected rather than silently
  read as true.

### Constraints (`_constraints`)

An optional top-level `_constraints` key: a list of string expressions checked against
the extracted record post-hoc. Each expression is parsed and statically validated
against an AST allowlist before it is ever accepted — no arbitrary code execution:
boolean/comparison/arithmetic operators, plus exactly one string-literal argument to one
of `sum`, `count`, `min`, `max`, `avg` (an array path). Example:
`"count('line_items') >= 1"`.

### Structural caps (spec §6.1)

Enforced by `compile_schema` regardless of the byte-size cap below (`SchemaCaps` in
`compile.py`):

| Cap | Default |
|---|---|
| Max leaves | 200 |
| Max arrays | 20 |
| Max columns per array | 40 |
| Max nesting depth | 6 |
| Max regex pattern length | 200 |
| Max aliases per field | 10 |
| Max description length | 500 |
| Max constraints | 30 |

These caps are hardcoded in the compiler (not env-configurable); what **is**
env-configurable is the raw byte size of the whole `keys` document
(`AGENT_KV_MAX_SCHEMA_BYTES`) and of `calculations`
(`AGENT_KV_MAX_CALCULATIONS_BYTES`) — see [§13 env reference](#12-environment-reference).

A schema that fails to compile is rejected with a `400` at submit time — **nothing is
billed**.

## 3. Submit — `POST /api/v1/agentic-extract/` (multipart)

Copied verbatim from spec §7.1 and cross-checked field-by-field against
`backend/agent_kv/execution_serializers.py::SubmitSerializer` — every row below matches
the shipped serializer exactly; no drift found in the submit contract itself (see the
notes after the table for two spec-vs-code nuances worth flagging).

The request is **extractor-scoped**: a per-extractor schema and its knobs live inside
`extractors`, and only fields describing the request itself stay top level.

**Job-level fields:**

| Field | Required | Notes |
|---|---|---|
| `file` | yes | One document per job (D12). |
| `extractors` | yes | JSON array (file part or inline JSON string), one entry per extractor. Compiled synchronously; invalid ⇒ 400, nothing billed. |
| `page_start`, `page_end` | no | 1-based inclusive range. **Job-level, not per-extractor**: the range drives the shared OCR pass and the page cap, so it cannot differ between extractors reading the same document. |
| `extraction_priority` | no | `text` (default) or `image`: which source is authoritative for values. `text` reads values from the OCR text and uses the page image for layout; `image` reads them from the page image and uses the OCR text as a cross-reference. **Job-level, not per-extractor**: every extractor in the job runs with it, and inside an extractor's `options` it is a 400. See [§3g](#3g-extraction_priority--ocr-text-or-page-image). |
| `timeout` | no | Omitted or `0` = pure async (immediate 202). `1–300`: the view polls the job row up to the deadline and returns the result inline if the job completes, else 202 with the job id. |
| `tags` | no | Echoed through. |
| `custom_data` | no | A JSON **object**, capped at `AGENT_KV_MAX_CUSTOM_DATA_BYTES` (20 KB). Echoed in the status document and in the terminal result (omitted entirely when you sent none), **and** substituted into instruction text as `{{custom_data.<path>}}` — see §3b. Arrays and scalars are a 400: a dotted path has no key to address on them. |
| `hitl_queue_name` | no | Names a human-review queue; the completed extraction is pushed to it as well as being returned normally, unless `hitl_rules` says otherwise. **May instead come from the key's review configuration** (§3e), so omitting it does not mean no review. `[A-Za-z0-9_-]`, 1–50 chars. 400 when `AGENT_KV_HITL_ENABLED` is off — refused rather than accepted and dropped. See §3c. |
| `hitl_rules` | no | Decides **which** of the jobs that named a queue are actually pushed. Omitted = whatever the key's review configuration says (§3e), and absent that, every completed job — which is what `hitl_queue_name` alone has always meant. Needs a queue from somewhere; rules that reach none are a 400. `conditions` on a `table`-only submit is a 400. Capped at `AGENT_KV_MAX_HITL_RULES_BYTES` (20 KB). See §3d. |
| `webhook_url` | no | Terminal-state POST `{job_id, status}` only — no result payload. **https, public host**; anything the delivery guard would refuse is a 400 at submit (§8). Sent with no authorization; for a receiver that needs one, set up notifications on the API key (§8a). |

**Each `extractors` entry:**

| Field | Required | Notes |
|---|---|---|
| `name` | yes | **Which engine runs: `table` or `kv`.** This is the whole selector — one endpoint, one parameter, two extractors. `table` is agentic table extraction; `kv` is agentic key-value extraction. Anything else ⇒ 400 naming the value. **Name both to run both on one document** — one entry each, a repeated name ⇒ 400; see [§3f](#3f-running-kv-and-table-in-one-job). |
| `keys` | yes | This extractor's own request, in that extractor's own grammar. For `table`, `{"target_table": "<the table to extract>"}` — the engine's one required extraction parameter. For `kv`, the key schema in **§4** — a nested object, not a fixed field set. |
| `adapters` | yes | The platform adapter instances this extraction runs on: `{"llm": "<uuid>", "lite_llm": "<uuid>", "x2text": "<uuid>"}`. All three required, for **both** extractors — `kv` was env-credentialed until the adapter migration and is not any more. See **§3a** below. |
| `options` | no | This extractor's own knobs (below). An unrecognised option ⇒ 400, so a knob aimed at the wrong extractor fails loudly instead of being silently dropped. |

### 3a. `adapters` — you supply the models and the OCR credentials

Both extractors run on **your own platform adapters**, named by id. Create
them once in Document Studio (Settings → Adapters, or the adapter API) and pass their ids
on every submit:

| Role | Adapter type | What it does |
|---|---|---|
| `llm` | `LLM` | The quality-critical model — structure detection and extraction for `table`; extraction and the challenger pass for `kv`. |
| `lite_llm` | `LLM` | The cheap, high-volume checks, so a fast low-cost model belongs here. For `table`, finding the pages that hold the table, about one call per page, and with `image` priority the cell check and highlight matching in §3g. For `kv`, QA's check that a reformatted value (a date, a number, an amount) is really on the page; with `image` priority, the vision check in §3g instead. `kv` has no presence step. |
| `x2text` | `X2TEXT` | OCR. An LLMWhisperer adapter, which also carries the endpoint — there is no separate base-URL field. |

Each id is validated at submit, against **your organization** and against the
expected adapter type. A ⇒ 400, before anything is staged or billed:

- an id that is not your organization's — reported identically to one that does not
  exist, deliberately, so the endpoint cannot be used to discover which adapter ids
  are real elsewhere
- an id of the wrong type, e.g. an `X2TEXT` adapter in the `llm` slot
- a missing role, or an unknown one

Page usage and token usage are metered against the adapters you named, so **model
choice and LLM spend sit on your account**, per job.

> **This is a deliberate reversal of the original design (spec D6).** D6 specified
> that this API would have "no platform adapters by design", with models and OCR
> credentials configured by the operator in environment variables and "no end-user
> model control". That was the right call while the API's consumer was hypothetical;
> it is the wrong one now that the consumers are existing Unstract customers. They
> already own adapters, there was no operator-level LLM credential anywhere in the
> platform to reuse — LLM credentials live in per-organization adapter rows,
> encrypted — and env configuration would have put every customer's model choice and
> every customer's LLM spend on a single shared operator key.
>
> Consequences worth knowing: the API is no longer usable by a caller who has never
> signed in, since adapters must exist first; and the six `AGENT_KV_LLM_*` /
> `AGENT_KV_LLMWHISPERER_*` environment variables are **not read on either path**
> and are no longer provisioned by the chart. The `kv` extractor was still
> env-configured when this note was first written; it is not any more, and the
> rollout consequences of that are in §12 item 5.
>
> One thing this does not honour: adapters carry per-user visibility within an
> organization, and an Agent-KV key resolves to an organization rather than a user.
> So a key may use **any** adapter in its own organization. A key is already an
> organization-level credential, so this is a deliberate decision rather than an
> oversight — but treat key issuance accordingly.

> **`kv` is accepted where the deployment enables it — same endpoint, same
> request, one parameter apart.**
> Switching engines means sending `"name": "kv"` with `keys` in the §4 schema
> grammar and KV's own `options`; everything else is identical, including the
> file part, `adapters`, the page range, staging, the page cap and the
> concurrency limit. There is no separate KV endpoint.
>
> **Acceptance is gated on `AGENT_KV_KV_EXTRACTOR_ENABLED`, which defaults
> false.** Where it is not set, a `kv` submit is refused with
> `400 extractor 'kv' is not enabled on this deployment` — the deployment, not
> the request, is what has to change, so do not debug the payload. Ask the
> operator; see §11 item 11 (deploy checklist) and §12 (environment
> reference). `table` is unaffected.
>
> This paragraph previously explained why `kv` returned 400: the engine ran on
> its own release track and nothing consumed `celery_executor_agentic_kv`, so
> the API refused the submit rather than accepting it with a `202` for a job
> that would never run. Both halves have changed — the engine ships, and every
> executor fleet **the derivation reads** drains that queue: the dev compose,
> the e2e test compose, and `run-worker.sh`'s PG executor role (derived on
> every test run from `EXTRACTOR_ROUTES` by
> `backend/agent_kv/tests/test_queue_wiring_is_derived.py`, rather than
> asserted from a list someone has to remember to update; any declaration that
> is absent is skipped). That is three declarations and not a universal —
> `run-worker.sh`'s Celery-mode executor role and `run-worker-docker.sh`'s both
> carry only `celery_executor_legacy` and are outside the derivation, and it
> says nothing at all about a Kubernetes fleet. It is precisely because nothing here can see a
> chart-deployed fleet that acceptance is gated on the flag above rather than
> on the routing table.
>
> What stays true: adding an extractor to that table without a fleet draining
> its queue is accepted with a `202` and sits in `DISPATCHED` until the sweep
> force-fails it as `FAILED "Job timed out"` — with no error at the producer
> and nothing in any log naming the cause. That is the failure the derivation,
> and the flag above, exist to catch.

**`kv` options:**

| Option | Notes |
|---|---|
| `qa` | Default **on**. |
| `challenge` | Default **on** (~doubles LLM spend; meter records what ran). |
| `extraction_mode` | `whole-doc` (default) \| `per-page`. |
| `structured_output` | Disabled by default; enabled per deployment via `AGENT_KV_STRUCTURED_OUTPUT_ENABLED`. |
| `calculations` | Post-processing instructions; opt-in codegen. Disabled by default; enabled per deployment via `AGENT_KV_CALCULATIONS_ENABLED`. |
| `document_class` | Free-text hint (as CLI). |
| `key_notes` | Free-text notes appended to the prompt (as CLI). Up to 50,000 characters. |
| `enable_highlight` | Default **off**. Adds `highlight` (a coordinate box) and `confidence` to each `keys[]` entry — see [§5a](#5a-highlight-and-confidence-data). Requires an **LLMWhisperer** `x2text` adapter — any other is a 400 at submit naming the adapter. Gated by `AGENT_KV_HIGHLIGHT_ENABLED`. **Free**: this extractor's OCR already requests the line metadata on every job, and this stops it being discarded. **Nothing returned for spreadsheet inputs** — see §5a. |
| `enable_word_confidence` | Default **off**. Adds `word_confidence` to each `keys[]` entry: the OCR's per-word scores for the lines the value was read off. **Requires `enable_highlight`** — on its own it is a 400, not a silent force-off. `kv` only; see the `table` table below. |

**`table` options:**

| Option | Notes |
|---|---|
| `instructions` | Free-text guidance for turning the extracted rows into `json_structure`. Without `json_structure` it has no effect. |
| `json_structure` | Free-text description of the row structure to return. **Changes the row shape** — see [§5](#5-result--get-apiv1agentic-extractjob_idresult). |
| `enable_header_mapping` | Default **off**. Returns which source column each output field came from. **Changes the result shape** — see [§5](#5-result--get-apiv1agentic-extractjob_idresult). |
| `enable_highlight` | Default **off**. Adds `output.highlight_data`, one coordinate structure mirroring `output.tables` — see [§5a](#5a-highlight-and-confidence-data). Same LLMWhisperer requirement and the same `AGENT_KV_HIGHLIGHT_ENABLED` gate as `kv`. **Free here too with `text` priority**, for the same reason: the OCR call already requests the line metadata, and rows cite their own lines. **With `image` priority it costs one `lite_llm` call per page**: rows read from the image cite no lines, so the engine's row-to-line validator runs to match them (§3g). **Nothing returned for spreadsheet inputs** — the engine's workbook path requests no highlights, so `highlight_data` is absent even with the option on. |
| ~~`enable_word_confidence`~~ | **Not supported on `table`** — sending it is a 400 naming the field, not a silent ignore. Use `kv` if you need it. |
| `correct_number_separators` | Default **off**. Re-reads thousands/decimal separators in numeric cells. |
| `number_format` | `US` (default) \| `EU`. Which convention `correct_number_separators` assumes. |

Not exposed for `table` (they are meaningless on a blind API): `output_path`
and the IDE callback hints `prompt_key`/`doc_name`.

> **No backward compatibility with the pre-`extractors` flat shape.** `keys`, `qa`,
> `challenge`, `extraction_mode`, `structured_output`, `calculations`,
> `document_class` and `key_notes` are no longer accepted at top level — a request
> using the old form gets a 400 for the missing `extractors` field. The API had no
> consumers when this changed, so no alias was kept.

Not exposed (D6): model choice, challenger model, `parallel_pages`, thinking budgets.

**Two implementation-level notes not visible in the table:**

- File type is allowlisted (`.pdf .xlsx .xls`) and size-capped
  (`AGENT_KV_MAX_FILE_SIZE_MB`); PDFs are page-counted **locally, pre-OCR**, via
  `pdfplumber` and rejected over `AGENT_KV_MAX_PAGES` before any paid work runs. Excel
  has no pre-OCR page concept — it is capped by file size only at submit time (the
  engine enforces a post-OCR virtual-page cap).
  - **The cap is on the DOCUMENT, and a page range does not reduce it.** It is
    checked against `pages_total`, so pages 1–50 of a 400-page PDF is refused
    under a 100-page cap exactly as the whole document would be.

    This reads as unfriendly until you look at what a range actually costs. The
    engine renders every page and OCRs the whole file — `X2Text.process` is
    given the input path and no range — and `page_start`/`page_end` then choose
    which of the rendered pages the extraction agents read. So pages 1–5 of a
    400-page document costs 400 pages of OCR and is billed for 400. Capping the
    range would let a caller buy 400 pages of OCR under a 100-page limit.

    The worker refuses on the same quantity (cloud `api_binding.py`), which is
    the other half of the reason: a submit cap on anything else accepts
    requests the worker then fails — after the 202, after the concurrency slot
    and after the upload.

    `pages_selected` is computed internally but is **not** returned anywhere:
    the status document and the page-limit error both report `pages_total`. If
    OCR ever honours the range, this is the line to revisit — and the count
    the cap checks is what would change.
  - Images (`.png .jpg .jpeg .tiff`) are **not** accepted, and no longer count as
    1 page. The engine treats only `.pdf/.xlsx/.xls` as a document and
    `ImageLoader.load_pages` has no call site, so an accepted image returned
    `success: true` with every key not-found and a page billed. They are refused at
    submit until the engine side is wired.
- `timeout`'s upper bound is not the literal `300` in the spec prose — it's
  `AGENT_KV_MAX_TIMEOUT_SECONDS` (default `300`, but deployment-configurable).

### 3b. `{{custom_data.<path>}}` — substituted at submit

`custom_data` is not only echoed: any `{{custom_data.<path>}}` in your
instruction text is replaced with the value at that dotted path before the job
is dispatched.

Where substitution applies:

| Field | Extractor |
|---|---|
| a key's `description` (anywhere in `keys`, at any depth) | `kv` |
| `options.key_notes`, `options.document_class` | `kv` |
| `options.instructions` | `table` |

Where it deliberately does **not**: key **names**, and
`options.json_structure`. Both define the shape of your result, so a
placeholder there would let `custom_data` rename your own output fields — and
a typo in one would silently reshape the response instead of failing.

```json
{"name": "kv",
 "keys": {"total": {"description": "the {{custom_data.doc_kind}} total"}},
 "options": {"key_notes": "issued by {{custom_data.vendor.name}}"}}
```

with `custom_data` `{"doc_kind": "invoice", "vendor": {"name": "Acme"}}` runs
as `"the invoice total"` and `"issued by Acme"`.

**A path you did not send is a 400 at submit**, naming the placeholder — not a
mid-run failure on a job you have already paid for. Both halves are in the one
request, so this is knowable before anything is staged. Values are stringified
for prompt text: `null` becomes an empty string rather than the word "None",
and booleans keep the lowercase JSON spelling you sent.

The dialect is identical to `{{custom_data.*}}` in workflows, deliberately —
one placeholder syntax across the platform.

#### 3b-1. `correct_from_custom_data` — fix characters OCR confuses

Set it on a key whose value you already know, and the engine uses your value to
correct lookalike characters after extraction and all checks have run:

```json
{"batch": {"description": "Batch number", "correct_from_custom_data": "batch_id"}}
```

| Document says | `custom_data` says | Result |
|---|---|---|
| `AB 114/251` | `AB 114/25I` | `AB 114/25I`, with `document_value: "AB 114/251"` on the `keys[]` entry |
| `AB 114/251` | `AB 114/252` | `AB 114/251`, with `qa_status: "failed"` |
| not found | `AB 114/25I` | left blank, with `qa_status: "failed"` |
| anything | `null` | no change |

Lookalikes are `I`/`L`/`1`/`|`, `O`/`0`, `S`/`5`, `B`/`8`, `Z`/`2` and `G`/`6`;
case and repeated spaces are ignored too. If `custom_data` itself is wrong by a
lookalike, the wrong value is used, so read `document_value` where that matters.

On a key whose `format` is `number`, `currency` or `date`, values with the same
`normalized_value` count as equal, so a date given only as a month equals the
first of it. A lookalike that does not fit the key's `format` is not used, and
fails the key. A key QA had already failed stays failed after a correction. With
`qa=false`, a difference sets the key's `qa_status` but not `qa_passed`. The review screen shows the corrected
value, not `document_value`.

Do not also tell the model in `key_notes` to output the `custom_data` value: it
is then not the value read from the document, and the checks may reject it.

A path that is missing, or holds anything but a string, a number or `null`, is
a 400 at submit.

### 3c. `hitl_queue_name` — push the result to a review queue

Name a queue and the completed extraction is pushed to it for a human, **in
addition to** being returned to you as usual — unless the `hitl_rules` that
govern the job say otherwise (§3d), whether they came from the request or from
the key's configuration (§3e). This mirrors the `hitl_queue_name`
field on API deployments: same field name, same shape, same behaviour.

What does *not* change: the job still completes normally, `status` still goes
`completed`, and `GET /{job_id}/result` still serves the extraction
immediately. Nothing waits for a reviewer — so none of the job's timeouts,
sweeps or concurrency limits are affected.

How to read the reviewed data back: the existing approved-results endpoint,
keyed on the queue rather than on this job's id —
`GET /mr/api/{org}/approved/result/{class}/?hitl_queue_name=<name>`. **Both
coordinates are echoed to you**: pass the `hitl_queue_class` from your result
payload as `{class}`, and the `hitl_queue_name` as the query parameter.
**`hitl_queue_name` is required here**: every review queue of an
organization's jobs shares one `hitl_queue_class`, so a pull without it would
take, and remove, approved records from all of them, and is refused with a 400.
`hitl_queue_class` appears only once the push has landed, which is also exactly
when there is something to read. Each record you read back names its own
`hitl_queue_name`, and its `execution_id` is this job's id (`file_execution_id`
is empty: a job is not a workflow file execution).

The review record carries the document itself, for the reviewer's preview,
and for the `kv` extractor the extracted values only: `normalized_record`,
with each key's `highlight` attached so a reviewer can click a value to find it
on the page, and its confidence, shown on hover and coloured when below 100%.
The review header shows `hitl_push_decision`, the reason the job was sent.
Highlights and confidence appear only for jobs submitted with
`enable_highlight=true`. The approved results you read back have the same
`normalized_record` shape, carrying the reviewer's edits.

`hitl_queue_class` is an opaque identifier — do not construct, parse or cache it
across organizations. It is stable for a given organization, so caching it per
organization is fine.

Two retention clocks apply to the same extraction, and they differ. This API
purges a result after `AGENT_KV_RESULT_TTL_DAYS` (7 days by default); the review
copy lives for the HITL rules' *Unfinalized Records Lifetime*, 90 days unless
the organization has configured otherwise. So `GET /{job_id}/result` can 404
long before the review expires. The document copy sent for the preview lives
and is deleted with the review record, not with this API's staged input.

### 3d. `hitl_rules` — review only the jobs worth reviewing

`hitl_queue_name` on its own pushes **every** completed job. With
`hitl_rules` as well, a job is pushed only when its rules match. There is no
percentage sampling. A job whose extraction lost output (`extraction_degraded:
true`) is pushed whatever its rules say, with the reason `extraction lost output
(<codes>)`: a lost key reads `found: false`, so rules cannot distinguish lost
keys from genuinely absent ones. Rules go on the request, as below, or stand on the key
(§3e):

```json
{
  "match": "any",
  "conditions": [
    {"key": "invoice_total", "metric": "qa_status", "op": "eq", "value": "failed"},
    {"key": "*", "metric": "found", "op": "eq", "value": false}
  ]
}
```

| Field | Notes |
|---|---|
| `conditions` | A list over the per-key audit entries the `kv` extractor returns. Each is `{key, metric, op, value}`. `key` defaults to `"*"`, meaning **any key in the result** — the common case, and the one piece of vocabulary that is not the rule engine's. **Not supported on `table`** — it returns no per-key entries, so `conditions` on a `table`-only submit is a 400 naming the field, not a silent ignore. `rule_json` stays allowed there. |
| `metric` | `qa_status`, `challenge_status` (strings, `eq`/`ne`), `found` (boolean, `eq`/`ne`), `confidence` (number on a 0–100 scale, `lt`/`lte`/`gt`/`gte`/`eq`/`ne`), `has_confidence` (boolean, `eq`/`ne`: whether the key has a score at all; a `confidence` comparison skips an unscored key, so `has_confidence eq false` is how to route one). |
| `rule_json` | A raw query-builder tree, handed to the platform's own rule engine verbatim — the whole HITL rules grammar: `filterByValue.<key>` and `jsonField.<key>` against the extracted values, `jsonConfidence.<key>` against the per-key scores, nested groups and negation. Use it for anything the simple form cannot say. `jsonField.<key>` and `jsonConfidence.<key>` take a two-part value, `[path, value]` (saved by the review settings screen as `[[path, value]]`, which is also accepted): `jsonField.address` with `["city", "Pune"]` and `equal` compares `address.city`; `jsonConfidence.total` with `["", 80]` and `json_path_confidence_less` selects a key scoring below 80. The path is optional: on a key holding an object it names a sub-key (`jsonConfidence.statement_period` with `["from", 80]`), and empty it compares every sub-key. `confidence.<key>` compares the key's score with the operator you write. Both accept the `conditions` operator names (`lt`, `gte`, …) too. |
| `match` | `any` (default) or `all`, across the `conditions` and `rule_json` you sent. Under `all`, two or more conditions on the same array's `[*]` column are answered **row by row**: they match only when one row satisfies all of them. |

**Keys inside an array.** A `kv` array such as `line_items` returns one entry
for the array and one per cell, and both forms can address a cell:

| You want | In `conditions` (`key`) | In `rule_json` |
|---|---|---|
| One cell, rows counted from 0 | `line_items.0.total` | field `filterByValue.line_items.0.total` or `jsonConfidence.line_items.0.total` |
| That column in **any** row | `line_items[*].total`, or `line_items.*.total` | confidence only: field `jsonConfidence.line_items` with value `["[*].total", 80]` |
| The array itself (`qa_status`, `challenge_status`) | `line_items` | — |

**How this relates to a workflow's review rules.** `rule_json` is the same
grammar a workflow's review rules use, run by the same engine, and the review
settings screen on an API key builds it the same way. `conditions` exist only
here: they route on the per-key audit fields the `kv` extractor returns
(`qa_status`, `challenge_status`, `found`, per-key and per-cell confidence),
which a workflow's results do not carry.

At least one of `conditions` or `rule_json` is required. `percentage` is a 400. A rules
object that says nothing is a 400 rather than a guess, because it could equally
mean "review everything" or "review nothing". **Every key, metric, operator and
value in `conditions` is validated on the submit request**, so a typo there is
a 400 naming it. A `key` is at most 256 characters and carries no control
characters. `rule_json` is checked only for being an object and goes to
the rule engine as-is, so a typo *inside it* — a field or value that names
nothing — is a rule that never matches rather than a 400. A tree the engine
cannot read at all takes the fail-open below.

**`confidence` is compared on a 0–100 scale.** A value of 1.0 or less is read
as a 0–1 score and scaled up before comparison, so `confidence lt 80` means the
same thing whichever scale your adapter reports. The heuristic cannot tell a
genuine 0–100 value below 1.0 from a 0–1 one: on an adapter that reports
0–100, a score of `0.9` is read as `90`. The threshold is never scaled, and
must itself be between 0 and 100, so no choice of threshold compensates — if
your adapter can report sub-1 scores on a 0–100 scale, `confidence` rules
cannot distinguish them from high ones.

**How the score itself is computed is [§5a](#5a-highlight-and-confidence-data)**
— read it there, and read it with `confidence_lines`. It is deliberately not
restated here: a second statement of it is a second thing to keep in step.
With `enable_word_confidence`, rules compare the score the review screen shows:
per line, the lower of `confidence` and `word_confidence_by_line`, averaged over
the value's lines. A value whose line scored 1.0 but whose own word scored
0.866 is compared as 86.6. A key with only word scores counts for
`has_confidence`.

**What you get back.** `hitl_push_decision` is echoed on the status document and
the terminal result for a job that carried rules, in the evaluator's own words
(`matched: invoice_total.qa_status eq 'failed'`). **Read the decision text, not
which fields are present** — it says which way the decision went:

| `hitl_push_decision` | What happened |
|---|---|
| begins `matched: ` | The rules selected this job and it was pushed. `hitl_queue_class` is the read-back coordinate. |
| begins `no match: ` | Your rules declined this job, and the text names the rule. |
| `rules could not be evaluated; pushed anyway` | The gate itself failed and pushed the job rather than dropping it. `hitl_queue_class` may be absent. |
| absent | No rules governed this job — you sent none and none were configured — or the push failed, which is in the server logs. |
| anything else | The evaluator reported something this table does not cover. Treat it as "pushed" if `hitl_queue_class` is present and as unknown otherwise, rather than as a decline — the two prefixes above are the only decline signal. |

**`hitl_pushed`** says it directly: `true` once the job is in its review queue,
`false` when the rules declined it or the push failed, and absent until a push
was tried. `hitl_queue_name` is the queue that governed the job and is present
either way, so do not read it as "waiting for review". A `rule_json` match names
what met each condition, e.g.
`matched: rule_json (headerInfo.batchId confidence 94.95 < 100 AND testResults.4.result confidence 94.3 < 100)`;
a `jsonConfidence` sub-path of `[*].<column>` reads that column in every row.

Do **not** read an absent `hitl_queue_class` as "declined". A review app older
than this feature can push successfully and return no class, and only the
decision text distinguishes the two. Both fields are written **after** the job
reaches its terminal state, so a caller that polls and stops at its first
terminal response may see neither yet — the terminal webhook fires after they
are written.

A failure *inside* the evaluation pushes the job rather than dropping it, and
says so in the decision: a reviewer seeing a document they did not need to see
costs a click, and a document that needed review and never arrived is gone.

### Response

`202` (async, the default):

```json
{
  "job_id": "5b6e9b0a-...",
  "status": "dispatched",
  "status_url": "/api/v1/agentic-extract/5b6e9b0a-...",
  "created_at": "2026-08-28T10:15:00.123456+00:00"
}
```

`200` (when `timeout` was set and the job finished before the deadline): the full
[result payload](#5-result--get-apiv1agentic-extractjob_idresult), same shape as the result
endpoint.

`501`: [engine unavailable](#10-when-the-engine-is-unavailable-501-behavior).
`429`: rate-limited (per-key request rate, or per-org concurrent-job limit — see
[§6](#12-environment-reference)).
`402`: the organization's subscription does not permit the request — its trial has
expired, or the subscription is inactive. Nothing is dispatched and nothing is
billed. This is the same gate, the same policy and the same response bodies an
API deployment execute gets from the cloud subscription middleware; Agent-KV
applies it in the submit view instead, because its URL carries no org segment for
that middleware to resolve an organization from. Cloud-only: an OSS-only
deployment returns `501` before ever reaching it.
`400`: serializer/schema validation failure — nothing billed.

### Example — `table` (agentic table extraction)

```bash
curl -X POST https://api.unstract.example/api/v1/agentic-extract/ \
  -H "Authorization: Bearer 5c9e2c9e-1234-4a5b-9c6d-abcdef012345" \
  -F "file=@invoice.pdf" \
  -F 'extractors=[{
        "name": "table",
        "keys": {"target_table": "Line items"},
        "adapters": {
          "llm":      "7f3c1a90-0000-4000-8000-000000000001",
          "lite_llm": "7f3c1a90-0000-4000-8000-000000000002",
          "x2text":   "7f3c1a90-0000-4000-8000-000000000003"
        },
        "options": {
          "instructions": "Ignore the summary block at the foot of the page",
          "enable_header_mapping": true
        }
      }]' \
  -F "page_start=1" -F "page_end=5" \
  -F "webhook_url=https://example.com/hooks/agent-kv"
```

The three adapter ids are yours, from your own organization — see §3a. Omit any of
them and the submit is a 400.

### Example — `kv` (agentic key-value extraction)

The same endpoint and the same request as the `table` example above. Three
things differ and nothing else: `name`, the `keys` grammar (§4's schema rather
than `{"target_table": ...}`), and the options. `adapters` is required here
exactly as it is there — an earlier version of this example omitted it and said
the `kv` extractor was env-configured on the operator side, which was true
before the adapter migration and is not now.

```bash
curl -X POST https://api.unstract.example/api/v1/agentic-extract/ \
  -H "Authorization: Bearer 5c9e2c9e-1234-4a5b-9c6d-abcdef012345" \
  -F "file=@invoice.pdf" \
  -F 'extractors=[{
        "name": "kv",
        "keys": {
          "quotation_number": {"description": "The quote number", "required": true},
          "customer": {"name": {"description": "Bill-to name"}},
          "line_items": {
            "description": "One row per line",
            "_key": "sku",
            "_array": {
              "sku": {"description": "SKU"},
              "total": {"description": "Line total", "format": "currency"}
            }
          },
          "_constraints": ["count(\"line_items\") >= 1"]
        },
        "options": {"challenge": false},
        "adapters": {
          "llm":      "7f3c1a90-0000-4000-8000-000000000001",
          "lite_llm": "7f3c1a90-0000-4000-8000-000000000002",
          "x2text":   "7f3c1a90-0000-4000-8000-000000000003"
        }
      }]' \
  -F "webhook_url=https://example.com/hooks/agent-kv"
```

To run the same document through the other engine, change `name` to `table` and
replace `keys` with `{"target_table": "<name>"}`. Everything else — the file
part, `adapters`, `page_start`/`page_end`, `webhook_url` — is unchanged.


### 3e. Standing review configuration

`hitl_queue_name` and `hitl_rules` on the request are the narrowest of three
sources. Behind them stand the submitting key's own configuration and the
organisation's default, and **the narrowest source that says anything wins,
per field** — so a key that configures only a queue still inherits the
organisation's rules, which is the arrangement most organisations want: one
rule set, several queues.

| Endpoint | What it is |
|---|---|
| `GET`/`PUT`/`DELETE {PATH_PREFIX}/unstract/{org}/agent-kv/hitl-config/` | The organisation default — every key with no row of its own inherits it |
| `GET`/`PUT`/`DELETE {PATH_PREFIX}/unstract/{org}/agent-kv/keys/{id}/hitl-config/` | One key's own configuration |
| `GET {PATH_PREFIX}/unstract/{org}/agent-kv/keys/{id}/hitl-fields/` | Key names a rule can address, from that key's most recent readable extraction — a suggestion for the screen, not a constraint |

Organisation-admin only, and session-authenticated: these are not Agent-KV
key endpoints, because a key must not be able to rewrite the policy that
governs it.

Fields are `hitl_queue_name`, `hitl_rules`, `sync_with` (`Queue` only — this
API has no destination connector for the review app's `DB` option) and
`ttl_hours` (1–8640, or unset to take the review app's own default).

**The rules document is never merged across sources.** Half of one rule set
and half of another is a configuration nobody wrote and nobody can debug, so
a narrower rule set replaces a wider one whole.

**Rules need a queue to reach, from somewhere.** The configuration endpoints
refuse a row carrying rules when neither it nor the organisation default
names one. A row written before that check existed is ignored rather than
applied: it is logged, and the submit still succeeds, because an
administrator's misconfiguration must not make the API look broken to a
caller who cannot see it.

**Rules are refused where the deployment cannot evaluate them.** A deployment
can have human review without the rules evaluator, and the push then ignores
the rules and sends every completed job. Both these endpoints and the submit
request refuse `hitl_rules` there, rather than accept rules that will not
apply.
A queue name alone is still accepted: it predates the rules and means "push
every completed job" by design.

**Resolved at submit and stamped on the job**, so the decision is
reproducible from the row days later and an administrator changing
configuration tomorrow has not retroactively changed a job running today.

**What this means for response stability.** Once a configuration row exists,
a caller who sends neither field can start seeing **`hitl_queue_name`,
`hitl_queue_class`, `hitl_push_decision` and `hitl_pushed`** on the status document and the
terminal result. Nothing that was present disappears.

Two things do change meaning, and both are about absence rather than presence:
`hitl_queue_name` is now the queue that **governed** the job rather than the
one the request named, and an absent `hitl_push_decision` means "nothing
governed this job" rather than "you sent no rules". "I sent nothing, so I get
nothing" is no longer true.


### 3f. Running `kv` and `table` in one job

Send one `extractors` entry per extractor and you get **one job**: one `job_id`,
one status document, one result, one webhook, one review record.

```json
[
  {"name": "kv",    "keys": {"invoice_total": {"description": "Invoice total"}},
   "adapters": {"llm": "<uuid>", "lite_llm": "<uuid>", "x2text": "<ocr-uuid>"}},
  {"name": "table", "keys": {"target_table": "Line items"},
   "adapters": {"llm": "<uuid>", "lite_llm": "<uuid>", "x2text": "<ocr-uuid>"}}
]
```

- **Both entries must name the same `x2text` adapter**, or the submit is a 400.
  The document is OCR'd once and the OCR result is shared between the two
  extractors. The `llm` and `lite_llm` adapters may differ.
- **The extractors run independently** and are not combined: `kv` does not see the
  tables and `table` does not see the key values. Each extractor's output sits in its
  own block of the result.
- **`table` starts once `kv` has finished OCR.** `kv` runs the OCR pass and `table`
  begins when that pass is done, so it can read the same OCR output. Until then its
  block of the status document reads `pending`.
- **Each extractor counts once against the organization's concurrent job
  limit** (§12), so a job running both takes two of its slots.
- **Outcome.** The job is `completed` only when both extractors complete. If one
  fails, the job is `failed`, but the extractor that succeeded still returns its
  result (§5).
- **Cancel and DELETE** apply to the whole job. If an extractor finishes just
  after the cancel, its result is kept (§6). The `result_available` follow-up
  webhook carries the job's `job_id`, and is sent once for each extractor whose
  result was kept.
- **Review** (§3c–§3e): one record per job, holding both results keyed by
  extractor. Rules are evaluated against the `kv` result, the only one
  `conditions` can match.
- **Usage**: `usage_summary.total` adds up both extractors, and `by_extractor` lists
  each one separately. The document's pages are billed once, by `kv`: `table` reads
  the OCR text `kv` produced and reports `pages: 0`. If `kv` fails before finishing
  OCR, `table` runs its own OCR and reports its own pages. If the job is cancelled
  after `kv` finished OCR and only `table`'s result is kept, `total.pages` is still
  the document's page count. A `failed` job's result carries no `usage_summary`
  (§5). A spreadsheet is the exception: each extractor reads the workbook itself
  and reports its own pages.
- **Logs** (§4a) combine both extractors' lines, each carrying an `extractor` field.
  It is null on a line about the job as a whole, such as an undelivered notification.
- **`extraction_priority`** (§3g) is job-level, so both extractors run with the same one.

### 3g. `extraction_priority` — OCR text or page image

Both extractors read every page twice: as OCR text and as a page image. This
field decides which of the two is the authority for values, for the whole job.

| Value | Values come from | The other source is for | Use it for |
|---|---|---|---|
| `text` (default) | the OCR text, copied exactly | the page image: layout, which value belongs to which field, row and column alignment, checkbox marks | typed and printed documents the OCR reads well |
| `image` | the page image, read by the vision model | the OCR text: a cross-reference, and the line numbers highlights point at | handwriting, rotated text, dense grids and other pages the OCR misreads |

What changes with `image`:

- **`kv`**: extraction, QA and the challenger all treat the image as the
  authority. QA's grounding check, which is what stops a value the document does
  not contain, still runs. A value found in the OCR text passes it as before. A
  value the OCR text does not contain passes only if a vision check confirms the
  page images show it, so the values the OCR misread are kept and invented ones
  are still caught. The vision check uses the `lite_llm` adapter and asks about
  the pending values together, not one call per value. It is billed like any
  other LLM call.
- **`table`**: table detection and row extraction read the image. Detection has
  the OCR text as a cross-reference; row extraction gets none, except that a page
  whose answer is cut off at the model's output limit is read again from its OCR
  text. On tables with nested sub-tables, and on some rent rolls without them, a
  follow-up pass that fills empty cells and adds missed rows also reads the OCR
  text. When rows are grouped, the group names usually come from the OCR text, and
  a page with no rows read from its image can be searched there for missing units.
  A further vision pass (on the `lite_llm` adapter) checks the extracted cells
  against the image. It fixes misreads and fills cells the
  extraction left empty. It does not apply a change that swaps a cell for a
  different value (usually a neighbouring row's), breaks a row's arithmetic (a
  quantity that no longer gives quantity × price = total), or only changes
  spacing. A row it finds is not a row at all is removed. The `rentroll_v2`
  engine has its own fixed mix of text and image checks and ignores this field.
- **The OCR still runs, and is billed the same.** It supplies the
  cross-reference and the line numbers for highlights. In a job running both
  extractors it is still done once (§3f).
- **Spreadsheets have no page image**, so a `.xlsx`/`.xls` job runs with `text`
  priority whatever this field says. `kv`'s job log (§4a) says so.
- **`kv` highlights are best effort.** They point at the OCR lines holding the field.
  Where the OCR misread a value, the highlight is where the field is, not where
  the OCR found the value's characters, and on a page the OCR could not read at
  all a value may have no highlight.
- **`table` highlights cost one `lite_llm` call per page.** Rows read from the
  image cite no OCR lines of their own, so with `enable_highlight` on, an extra
  pass matches each row to its OCR lines. With `text` priority, `table`
  highlights stay free (§3).
- **Expect more LLM cost and time** than with `text`: image-read values, the
  vision check and the `table` cell pass are all extra model work.
- **Use `image` for documents the OCR reads badly.** On a document it reads well,
  `text` gives the same values for more money.

## 4. Status — `GET /api/v1/agentic-extract/{job_id}`

Verbose, agent-centric, stage-level (`backend/agent_kv/execution_views.py::_status_document`).
**Stage names are per-extractor.** They are wire format, and `qa`/`challenge`/`codegen`
mean nothing to the table extractor, so a job's recorded stages are filtered through the
list for the extractor that actually ran
(`backend/agent_kv/constants.py::STAGE_NAMES_BY_EXTRACTOR`).

- `kv` (superset; only stages that actually ran for this job appear, in a fixed
  order): `document_processing, extraction, qa, challenge, normalize, constraints,
  codegen, code_execution`.
- `table`: `table_extraction` — a single stage. The table engine exposes no node-level
  progress hooks, so finer stage names would describe progress the executor cannot
  actually report. It re-reports `table_extraction` as `running` while the engine works,
  carrying a `steps` counter that increases as the engine passes its own progress points.

```json
{
  "job_id": "5b6e9b0a-...",
  "status": "running",
  "extractors": {
    "kv": {
      "stage": "challenge",
      "stages": [
        {"name": "document_processing", "status": "done", "seconds": 6.2},
        {"name": "extraction", "status": "done", "seconds": 11.4},
        {"name": "qa", "status": "done", "seconds": 4.1},
        {"name": "challenge", "status": "running"}
      ]
    }
  },
  "adapters": {
    "llm": "3f2b1c90-...",
    "lite_llm": "a71e4d55-...",
    "x2text": "c90aa812-..."
  },
  "created_at": "2026-08-28T10:15:00.123456+00:00",
  "started_at": "2026-08-28T10:15:01.500000+00:00",
  "completed_at": null,
  "pages_total": 3
}
```

Each stage entry always carries `status` (`running`|`done`) and, if reported,
`seconds`; any additional flat scalar counters the executor reported for that stage
(e.g. `keys_checked`, `flagged`, `fields_repulled`) ride alongside — nested/list
counters, and any counter using the reserved keys `status`/`seconds`, are dropped by the
internal stage-report endpoint rather than persisted (`backend/agent_kv/internal_views.py::_sanitize_counters`).

`adapters` echoes the platform adapter ids this job was dispatched with, by role
— the ones the submit named and the gate validated (§3a). It is reported because
the caller chose them and is paying for them: naming the wrong `llm` id yields a
correct-looking result at a different price, and the only other record of what
was spent is in `usage_v2`, which the caller cannot read. **Ids only, never
adapter metadata** — that is where provider credentials live. `{}` for any
job predating the field. (It was also `{}` for `kv` while that extractor
was env-credentialed; it no longer is -- all three roles are required for both
extractors, so a new job of either kind always carries them.)

`custom_data` is echoed on every status and every terminal result for a job
that sent it, and **omitted entirely for one that did not** — so a caller who
does not use the field sees exactly the document they saw before it existed.
It lives on the job row rather than in the stored result blob, so it survives a
`DELETE` or a TTL purge.

`hitl_queue_name` appears **only** when a queue was named -- its absence is the
statement that this job has nothing to do with review, and when present it is
what the approved-results endpoint is keyed on. It lives on the job row too, so
it survives the same purge.

`hitl_push_decision` appears **only** for a job that carried `hitl_rules`, and
its text says which way the decision went — see the table in §3d.

**A job running two extractors (§3f)** has the same document, with two
differences:

- Each block under `extractors` also carries the extractor's own `status`, its
  `adapters`, and an `error` if that extractor failed. The extractors run
  independently, so one can be `completed` while the other is still `running`.
- There is no top-level `adapters`, because the two extractors may use different
  language models.

The top-level `status` is the job's.

`status` is lowercased (`pending`, `dispatched`, `running`, `completed`, `failed`,
`cancelled`); `error` is included (only) when `status == "failed"`. `adapters`,
`pages_total` and `completed_at` are always present (as `null`/`{}` until known) — an addition beyond the
spec's illustrative example, not a drift, since spec §7.2 was explicitly a partial
sample ("Verbose, agent-centric, stage-level").

```bash
curl https://api.unstract.example/api/v1/agentic-extract/5b6e9b0a-... \
  -H "Authorization: Bearer 5c9e2c9e-1234-4a5b-9c6d-abcdef012345"
```

### 4a. Execution log — `GET /api/v1/agentic-extract/{job_id}/logs`

The status document names the stage a job is in. The log says what happened
inside it: each engine step starting and finishing, each LLM call that is
retried and why, each key QA re-extracted and whether it then passed
(`QA re-extracted headerInfo.batchId 3 time(s): failed`), work the engine had to
drop, and how the job ended. The QA lines are written when the job ends. Poll it
while a job runs, passing the last `seq` you saw as `after` to get only the new
lines.

| Query parameter | Default | Meaning |
|---|---|---|
| `after` | `0` | Return lines with `seq` above this. |
| `level` | all | Minimum level: `INFO`, `WARN` or `ERROR`. |
| `limit` | `200` | At most this many lines, 1–1000. |

```json
{
  "job_id": "5b6e9b0a-...",
  "status": "running",
  "logs": [
    {"seq": 41, "time": "2026-12-04T05:12:03.481Z", "level": "INFO", "stage": "extraction", "message": "key_extractor started"},
    {"seq": 42, "time": "2026-12-04T05:12:31.020Z", "level": "WARN", "stage": "extraction", "message": "LLM call on the advanced adapter failed (status 429); retrying in 2s (attempt 2 of 8)"}
  ],
  "next_after": 42
}
```

- A line carries step names, reason codes, counts, timings and notification names,
  **never document content**.
- `table` logs its main steps with row and page counts, and how the job ended.
  Checking cells appears only with `extraction_priority: "image"`, and shaping the
  output only with `json_structure`. If the job completes, the pages it could not
  process are listed as warnings. The stage is `table_extraction`, and empty on the
  last line. LLM retries are not logged.
- Any job's log can also say that a notification about it could not be delivered (§8a).
- A job keeps at most 5,000 lines from its extractors; past that, their later lines are
  dropped.
- The log lives as long as the result: past `expires_at`, or after a `DELETE`, it is
  deleted with the job's files and this endpoint returns 404. An unknown job id, or
  another organization's, is also a 404.
- `400` for an `after` or `limit` that is not a whole number in range, or an
  unknown `level`.

```bash
curl "https://api.unstract.example/api/v1/agentic-extract/5b6e9b0a-.../logs?after=40&level=WARN" \
  -H "Authorization: Bearer 5c9e2c9e-1234-4a5b-9c6d-abcdef012345"
```

## 5. Result — `GET /api/v1/agentic-extract/{job_id}/result`

Re-readable until `expires_at` (D11), plus explicit `DELETE`.

- **Non-terminal job** (`PENDING`/`DISPATCHED`/`RUNNING`): `409` with
  `{"status": "<lowercased status>"}`.
- **Expired, `COMPLETED` with an already-swept/blank `result_ref`, or purged by
  `DELETE`/TTL cleanup**: `404`. The purge case is keyed off the job's
  `files_purged` marker, not off a blank ref — `DELETE` deliberately keeps a ref
  whose object delete failed so TTL cleanup can retry it, so a surviving ref is
  not evidence that the data is still yours to read ([§7](#7-delete--delete-apiv1agentic-extractjob_id)).
- **`COMPLETED`**: `200` with the engine's full result object, unchanged (record,
  normalized_record, per-field audit trail, `qa_passed`, `challenge_passed`,
  `consistency_violations`, `cost_summary`, `timing`, plus the advisory markers that
  qualify `qa_passed`/`challenge_passed` — spec §4; this repo does not shape or
  re-validate that payload, it stores and replays exactly what the executor's finalize
  call sent, so **this document is the only deprecation path for a change to it**).
- **`FAILED`**: `200` with
  `{"success": false, "status": "failed", "error": "<user-safe message>"}` —
  **plus `extraction_salvaged: true` and an `extractors` block when the run
  failed only after its extraction had finished.** Today that is two cases: a
  `calculations` run that failed, and an LLM response cut off at `max_tokens`
  after the retry at the model's output ceiling. In both the extraction
  succeeded and its OCR and LLM spend was already flushed, so destroying it
  billed the customer for an answer and then threw it away; the executor hands
  the record over on those paths and the backend stores it
  (`FinalizeView._fail`).

  `success` stays `false`, deliberately, and this is where the two salvage
  paths differ. The job *did* fail — the caller asked for calculations and did
  not get them — and a client branching on `success` to decide whether to run
  its error path must keep running it. So the extraction is **additive**:
  `extraction_salvaged` is the discriminator, present only when it applies, and
  an ordinary failure's body is byte-identical to what it has always been. The
  raced cancel below reports `success: true` for the opposite reason: nothing
  the caller asked for failed there.

  A job that failed because something crashed, rather than for a reason an extractor
  reports, says `"The job failed because of an internal error."` The exception is in
  the callback worker's log, under the job id.

  **No `usage_summary` rides with it.** Neither salvaging executor branch has
  computed one by the time it gives up, so the key is absent rather than zeroed
  — absent so it cannot read as "this cost nothing". The work *was* billed; the
  figures are in `usage_v2`, which the caller cannot read.

  The salvaged file is ordinary customer data: the row becomes a TTL candidate
  like any other, and `GET result` still 404s once `files_purged` is set or
  `expires_at` has passed.

  One residual, recorded in `_fail`: if a cancel wins the terminal guard
  against a salvaging failure, the extraction is discarded, because `_salvage`
  stays success-only and will not graft a partial record onto a cancelled row
  through the attach path ([§6](#6-cancel--post-apiv1agentic-extractjob_idcancel) records
  why that path is not widened lightly).
- **`CANCELLED`**: `200` with `{"success": false, "status": "cancelled"}` — unless
  the cancel lost a race to an extraction that had already finished, in which case
  the result is served: `200` with `{"success": true, "status": "cancelled",
  "extractors": {...}, "usage_summary": {...}}`. The status stays `cancelled`
  because the cancel *was* honoured; `success` is `true` because there is a real
  result and it was already billed. Branch on `success` for "is there data",
  on `status` for "was this cancelled" — see
  [§6](#6-cancel--post-apiv1agentic-extractjob_idcancel).

**Calculation result shape** (when `calculations` is supplied and
`AGENT_KV_CALCULATIONS_ENABLED=true`): a `COMPLETED` result adds these fields to the
engine's standard result object:

- `calculations_applied: bool` — **branch on this first.** `true` means codegen ran and
  the fields below are present; `false` means the per-job token ceiling skipped the
  `code_generator` stage, and then `execution` and `codegen_validation_passed` are
  **absent entirely** (see "Budget-skipped calculations" below). The key itself is
  absent on a job that requested no `calculations` at all, so read it with
  `result.get("calculations_applied")` rather than treating a missing key as `false`.
- `execution: {success: bool, rows_written: int, error: string|null}` — sandbox worker
  execution status. `success` is `true` if the generated code ran without error;
  `rows_written` is the count of rows the code emitted; `error` is `null` on success, or
  a user-safe message (e.g., `"Runtime error: division by zero"`) on failure.
  **Present only when `calculations_applied` is `true`.**
- `codegen_validation_passed: bool` — whether the generated code passed a **flake8
  lint** (`flake8 --ignore=E501,W503 --max-line-length=120`). **It is not the AST safety
  gate**, despite the name. This field is a code-*quality* signal with no security
  meaning. The AST gate is a separate, fail-closed, server-side control re-run inside
  the sandbox worker (the engine's client-side copy is never trusted), and a gate
  rejection is **never** visible here: it makes the whole job **fail**, so the result is
  the `FAILED` body above, which never carries `codegen_validation_passed`. It may
  carry a salvaged `execution` block, since the extraction itself succeeded; that is
  the retained record described under the failure body, not a codegen signal.

  **In the shipped worker image this field is `false` on every calculations job that
  ran codegen** (i.e. wherever `calculations_applied` is `true`; on a budget-skipped job
  the key is absent instead). flake8 is not reachable there — it is not a declared
  dependency of the plugin, and the worker's virtualenv `bin` directory is not on the
  process `PATH` — so the lint subprocess raises `FileNotFoundError`, the lint never
  runs, and a lint that did not run is reported as not passed.
  `codegen_validation_skipped: true` is emitted alongside it, and that marker is how you
  tell "did not run" from "ran and found problems". Do **not** read `false` here as "the
  code-safety gate rejected the generated code" — today it means nothing more than
  "not linted".

  So `true` means, and only means, "the lint ran and found nothing". The field is
  strictly a boolean — it was briefly the string `"skipped"`, which is truthy and so
  still read as "lint clean" to every `if passed:` consumer; that value is gone and will
  not come back. Present only when `calculations_applied` is `true`.
- `calculation_rows: [...]` — an array of computed JSONL rows. Present on any
  `COMPLETED` result for a job that supplied `calculations`, including a budget-skipped
  one, where it is `[]`. The key is absent from a `FAILED` body: the rows are not
  part of the salvage a failure retains, so even a failed job that carries a partial
  record carries no `calculation_rows`. A `CANCELLED` body carries it **whenever it carries an `extractors`
  block** — the raced-cancel case in the status bullets above, where the extraction
  finished before the cancel landed and the stored result is served. Those are exactly
  the cancelled jobs that were billed for the work, so a consumer that skips
  `calculation_rows` on `CANCELLED` drops output it paid for.

If the sandbox worker fails to execute, the job completes with `success: false` and a
user-safe `error` (e.g., `"Calculation execution timed out"`); the `execution` field
carries the inner error details.

**Budget-skipped calculations — a `success: true` shape with fields missing.** When the
per-job token ceiling is reached before the `code_generator` stage, the job still
completes successfully (the extraction was already paid for and is returned), but:

- `calculations_applied: false`
- `calculation_rows: []`
- **no `execution` key and no `codegen_validation_passed` key** — omitted rather than
  zeroed, because a `{"success": false, "rows_written": 0}` block would read as "ran and
  produced nothing"
- `budget_exhausted: true`, and `budget_skipped_stages` naming `code_generator`

A consumer that reads `result["execution"]["error"]` to find out why calculations are
missing raises `KeyError` on this shape. **Branch on `calculations_applied`**, then read
`budget_skipped_stages` when it is `false`.

**Removed: `calculation_rows_truncated`.** Earlier revisions of this document described
over-cap calculation output as returning `calculation_rows: []` plus
`calculation_rows_truncated: true` on an otherwise successful, fully billed job. **No
code path emits that flag** (grepped across both repos 2026-10-23: the only occurrences
are explanatory comments, one test asserting its absence, and this document). Returning
success with the computed rows silently discarded was the defect, not the contract, so
over-cap output now **fails the job** — in both places it can be detected:

- the sandbox worker fails closed on its own output cap
  (`"execution failed: output exceeds size cap"`, and a sibling row cap), so a
  successful sandbox reply's rows are always inside that cap; and
- the executor's own read guard fails the job with `"extraction failed: calculation
  output exceeded the executor's read cap; raise SANDBOX_MAX_OUTPUT_BYTES on the
  executor to match the sandbox"` — reachable only when the two pods' cap settings
  disagree.

A malformed JSONL row likewise fails the job (`"calculations produced invalid output"`)
rather than being dropped, and so does an output file that cannot be READ at all
(`"calculations produced no readable output; the extraction could not be returned"`) — the engine
reported that codegen ran, so an unreadable file is a real I/O fault rather than an
empty result, and the previous behaviour reported `calculation_rows: []` for it on a
fully billed job with no log at any level.

So `calculation_rows` on a `success: true` job is complete: there is no truncation flag
to check, because there is no truncated success.

**On a failed calculation the extraction is retained and reaches you**, in the
`FAILED` body described above, under `extraction_salvaged: true`. The error strings
still read `"the extraction could not be returned"`, which now understates what
happens; they are a user-safe summary of why the job failed, not a statement about
the body, and a consumer should read `extraction_salvaged` rather than parse them.

What is retained, and where: the document's `record`, `normalized_record` and `keys`
survive the failure rather than being discarded, because the job was billed for them —
and the markers that qualify them (`extraction_degraded`, `extraction_dropped`,
`qa_passed`, `qa_unchecked`, `qa_partial`, `challenge_passed`, `challenge_unchecked`,
`budget_exhausted`, `budget_skipped_stages`, `document_class`) travel with them, so a
salvaged record can never read as fully validated.

They reach you through two hops this paragraph once described as dropping them: the
callback forwards the salvage as `result` on the failure arm, and the finalize view
writes it alongside the error. **A consumer must therefore read `success`/`status`,
and never infer from the presence of a result that the extraction completed.**

An ordinary failure still carries nothing: the salvage is populated only when the
engine actually produced a record, so an early failure returns an empty payload
rather than a misleading partial one.

**Drift from the spec:** §7.3 sketches the failed-job body as
`{success: false, error, timing}`. The shipped body
(`backend/agent_kv/execution_views_result.py::result_payload`) is
`{"success": false, "status": "failed", "error": ...}` — it adds `status` and does
**not** include a `timing` key (there is nothing to time for a job that never produced
an engine result). Document the code: no `timing` on failure/cancellation bodies.

```bash
curl https://api.unstract.example/api/v1/agentic-extract/5b6e9b0a-.../result \
  -H "Authorization: Bearer 5c9e2c9e-1234-4a5b-9c6d-abcdef012345"
```

The payload is **keyed by extractor**, with usage attributed per extractor
alongside the authoritative total:

```json
{
  "success": true,
  "status": "completed",
  "extractors": {
    "kv": {
      "success": true,
      "record": {"quotation_number": "Q-10234", "customer": {"name": "Acme Corp"}},
      "normalized_record": {"quotation_number": "Q-10234", "customer": {"name": "Acme Corp"}},
      "keys": [
        {"key_path": "quotation_number", "qa_status": "passed", "challenge_status": "passed"}
      ],
      "qa_passed": true,
      "challenge_passed": true,
      "consistency_violations": [],
      "cost_summary": {
        "total_cost": 0.0,
        "input_tokens": 3120,
        "output_tokens": 480,
        "agents": {
          "kv_extractor": {"input_tokens": 2400, "output_tokens": 360, "cost": 0.0},
          "kv_qa": {"input_tokens": 720, "output_tokens": 120, "cost": 0.0}
        }
      },
      "timing": {"document_processing": 6.2, "extraction": 11.4}
    }
  },
  "usage_summary": {
    "total": {"pages": 3, "input_tokens": 3120, "output_tokens": 480, "total_cost": 0.0},
    "by_extractor": {
      "kv": {"pages": 3, "input_tokens": 3120, "output_tokens": 480, "total_cost": 0.0}
    }
  }
}
```

`success` and `status` are at the **top level on every terminal payload** —
completed, failed and cancelled — so a client branches on one key. They describe
the job; each extractor keeps its own `success` inside its own block.
`usage_summary.total` is the billing figure; `by_extractor` exists so a
multi-extractor job can be attributed. With one extractor they are the same numbers.
A spreadsheet (`.xlsx`, `.xls`) counts as **one page** per extractor, whatever its
length.
In `cost_summary.agents`, keys that QA or the challenger re-extract are counted
under `kv_qa_reextract`, `kv_challenger_reextract` and
`kv_array_challenger_reextract`, not under `kv_extractor`.
Note the **failed** and **cancelled** payloads above are NOT extractor-keyed: a
failure belongs to the job, not to one extractor.

**A job running two extractors (§3f)** returns the same shape, with `extractors`
holding one block per extractor. If one of them failed:

```json
{
  "success": false,
  "status": "failed",
  "error": "table: <why>",
  "extractor_errors": {"table": "<why>"},
  "extraction_salvaged": true,
  "extractors": {"kv": {"record": {"...": "..."}}}
}
```

`extractor_errors` names each extractor that did not complete. The extractor that
did complete is still returned, under `extraction_salvaged: true`, as with a
salvaged extraction on a single-extractor failure: it ran and was billed. A
cancelled job returns whatever finished before the cancel, with `success: true`
only if both extractors finished.

### 5a. Highlight and confidence data

Present only when you asked for it. With `enable_highlight` off, every shape
below is **absent** — not empty, not null — so a client written before these
options existed reads an unchanged result.

**Neither option costs an OCR call or an LLM call, on either extractor.** On
the PDF and image path both engines already request LLMWhisperer's line
metadata — `kv` needs the line numbers for grounding, and the table engine's
OCR call passes the flag with no reference to your option — so the fetch is
metered either way and these options only stop that data being discarded. The
table engine *does* have an LLM-based row-to-line validator, but it runs only
on the Prompt Studio path, which constructs it; this API never does.

Spreadsheets return nothing for either option, and still cost nothing. The
table engine requests no highlights at all on its workbook path; `kv` shares
one OCR call across both paths, so it requests the line metadata on every
workbook job exactly as it already did and discards it — the data is fetched
and metered either way, so neither option changes what a workbook is billed.

#### `kv` — per key

Each `keys[]` entry of `kind: "scalar"` — which includes the cells inside an
array entry's `rows` — gains up to four fields:

```json
{
  "key_path": "invoice_total",
  "value": "1,240.00",
  "found": true,
  "line_start": 12,
  "line_end": 12,
  "source_page": 1,
  "highlight": [[0, 38, 12, 792, {"offset": 0, "width": 612, "page_width": 612}]],
  "confidence": 0.93,
  "confidence_lines": 1,
  "word_confidence": [{"text": "1,240.00", "confidence": 0.74}],
  "word_confidence_by_line": {"12": 0.74}
}
```

| Field | Meaning |
|---|---|
| `highlight` | One entry per line the value spans, each `[page, y, height, 792, {offset, width, page_width}]`. Page is **0-indexed**. Coordinates are scaled into a 792x612 box: a viewer places the overlay with `top = (y - height) / 792 * 100`. This is the same convention the Prompt Studio document viewer and the `table` extractor use. |
| `confidence` | Mean OCR line confidence across the value's lines, rounded to 4 places. Lines the OCR reported no confidence for are excluded from the mean rather than counted as zero. **Read it with `confidence_lines`, not alone.** The scale is whatever your OCR reports and is not normalised — do not assume 0–1 without checking your adapter. |
| `confidence_lines` | How many lines of `line_start`..`line_end` actually carried a confidence and so contributed to `confidence`. Present whenever `confidence` is. It is the denominator that makes `confidence` safe to read: because unmeasured lines are excluded rather than averaged in as zero, a value spanning twenty lines of which one scored 0.99 reports `confidence: 0.99` with `confidence_lines: 1`. A caller gating auto-acceptance on `confidence >= 0.95` without this will accept values that were barely measured. |
| `word_confidence` | Only with `enable_word_confidence`. The OCR's entries for the value's own words that it scored low, on those lines, with `confidence` as a number. Other words the OCR flagged on the same lines are left out. A word counts as the value's when it equals one of the value's words or, past two characters, shares most of its characters with the value, so an OCR misread such as `114/251` for `114/25I` still counts. |
| `word_confidence_by_line` | Only with `enable_word_confidence`. The lowest score among those words, per line: `{"<line>": score}`. A line where none of the value's words was flagged scores 1.0. The review screen shows the lower of this and `confidence`, so word confidence never makes a value look more certain than its line. |

Each is omitted individually. A key that was not found has no line citation, so
it gets none of them; a found key always gets `line_start`/`line_end` as before.

**Spreadsheet inputs get none of the four.** The engine retains no OCR
metadata for a workbook, so `highlight`, `confidence`, `confidence_lines` and
`word_confidence` are all absent. The reason is the page index: a retained
entry's page is the OCR's own, while the "pages" the engine reports for a
workbook are fixed line-count chunks it invented by splitting the text — so a
coordinate would name a page you never see. `line_start`, `line_end` and
`source_page` are unaffected, so a spreadsheet value still tells you where it
was read from.

#### `table` — one structure for the table

`output.highlight_data` mirrors the structure of `output.tables`, so a client
can walk both in step: a list with one element per row, nested the same way as the
row, whose leaf value is the coordinate list described above (the rows of a span
share one coordinate list). A row the engine could not place is `null`.

```json
{
  "tables": [
    {
      "values": {"Name": "Acme Corp", "Rent": "1000"},
      "subtables": {},
      "page_number": 1,
      "line_start": 5,
      "line_end": 5,
      "_parent_id": "9556d163a1d9"
    }
  ],
  "highlight_data": [
    {
      "values": {
        "Name": [[0, 38, 12, 792, {"offset": 0, "width": 612, "page_width": 612}]],
        "Rent": [[0, 38, 12, 792, {"offset": 0, "width": 612, "page_width": 612}]]
      },
      "subtables": {},
      "_parent_id": [[0, 38, 12, 792, {"offset": 0, "width": 612, "page_width": 612}]]
    }
  ]
}
```

`page_number`, `line_start` and `line_end` are left out of `highlight_data`. With
`json_structure` the rows are flat (§5), and so are the highlight entries.

With `enable_header_mapping` on, `output.tables` is `{"header_mapping": …,
"rows": [...]}`; `highlight_data` still mirrors the **rows**, so index it
against `tables.rows`.

The whole key is absent when the engine built nothing — an empty table, or
no usable line metadata — rather than present and empty.

### `qa_passed` / `challenge_passed`, and the advisory markers that qualify them

`qa_passed` and `challenge_passed` are positive assertions, and **a positive
assertion is emitted only by the stage that computed it**. When the stage did not
run — it was never in the graph (`qa: false` / `challenge: false` on the job), the
token ceiling skipped it, or it raised — the field is **absent entirely**, and the
matching `*_unchecked` marker is present. Read a missing `qa_passed` as "not
checked", never as either verdict.

They used to be emitted unconditionally, carrying a default: `qa_passed` fell back
to reconciliation's much weaker "every required key was found", and
`challenge_passed` to its dataclass default `true`. A job with both stages off
therefore published `qa_passed: true, challenge_passed: true` with neither marker
set. Advisory markers carry the distinction — the table below is the list; do not
count them from this sentence. They are the whole mitigation, so a consumer that acts on either flag must
read them. They sit in the **same per-extractor block** as `qa_passed` itself
(`extractors.<name>.*`), not at the top level.

**Convention: each marker is present only when it applies, and its absence means the
benign state.** The boolean markers are never emitted as `false` — read a missing key as
`false` (`result.get("qa_unchecked", False)`), not as missing data; for the **two**
list markers — `budget_skipped_stages` and `extraction_dropped` — read a missing key
as `[]` (`result.get("budget_skipped_stages", [])`). An
ordinary clean job's shape is unchanged by any of this, which is why they are omitted
rather than always present.

| Marker | Type | Present when | What it means for the field it qualifies |
| --- | --- | --- | --- |
| `extraction_dropped_detail` | `object[]` | alongside `extraction_dropped` | One entry per drop: `code` (an `extraction_dropped` value), `stage` (which call lost it), and `page` or `array_path` when known. An array whose response could not be read even after one retry comes back with zero rows and `qa_status: failed`, `challenge_status: failed`, so a `qa_status` rule on it routes the job to review. |
| `qa_unchecked` | `true` | the `kv_qa` stage did not run — absent from the graph, skipped by the ceiling, or it raised | `qa_passed` is **absent** — read its absence as "not checked", per the rule stated above this table. No format check, no grounding check and no re-extraction ran. |
| `challenge_unchecked` | `true` | at least one key's **final** value was never challenged | `challenge_passed: true` means "nothing was found wrong about the values that WERE judged", which is not the same as a clean challenge of the record you are reading. |
| `budget_exhausted` | `true` | the per-job token ceiling bit anywhere | Some work the job was asked to do did not happen. |
| `budget_skipped_stages` | `string[]` | the ceiling skipped at least one whole stage | Names the stages that never started, e.g. `["kv_qa", "code_generator"]`. **Never present as `[]`** — see the first edge case below. |
| `qa_partial` | `true` | QA ran and the ceiling bit mid-loop | QA started but abandoned part of its work, so `qa_passed` reflects an incomplete pass. Distinct from `qa_unchecked`, which means the stage never started; the two are mutually exclusive. |
| `extraction_degraded` | `true` | the engine isolated at least one failure | The record may be short through no fault of the document. Paired with `extraction_dropped`; `success: true` with missing keys is otherwise indistinguishable from "the document does not contain them". |
| `extraction_dropped` | `string[]` | alongside `extraction_degraded` | Sorted reason codes for what was isolated. **Closed vocabulary of exactly seventeen values.** Key extraction: `empty_response`, `unparseable_response`, `results_not_a_list`, `results_wrong_shape`, `key_path_unmatched`, `key_value_without_found`, `key_tool_args_not_a_dict`, `whole_doc:error`, `page:error`. Array extraction: `array:error` (the fan-out isolated a whole array), plus `array_empty_response`, `array_unparseable_response`, `array_rows_not_a_list`, `array_rows_wrong_shape`, `array_rows_no_declared_column`, `array_columns_unmatched`, `array_tool_args_not_a_dict`. The two `*_wrong_shape` codes mean the response's top-level shape was right and its per-row shape was not — a positional table instead of an array of objects, or a row missing its `key` field — so **some or all** rows were discarded; `array_rows_no_declared_column` means a row matched none of the declared columns, and `array_columns_unmatched` means a declared column appears as a key in **no** row while the model supplied keys nobody asked for — the per-column signal for a renamed or re-cased column, which the row-level one cannot see when only some columns were renamed. Both are judged on key PRESENCE in the model's raw row, never on whether a cell had a value: a declared column that is correctly named and simply empty is a legitimately blank cell and is reported as nothing at all. `key_path_unmatched` is the key-path twin of `array_columns_unmatched`: a result named a path outside the spec, which a model produces by re-casing, prefixing or abbreviating a key name, and which was previously discarded silently by reconciliation. `key_value_without_found` means a result carried a value while `found` was false or absent; the value is replaced with the empty string at the point of coercion, because leaving it let the value skip format validation and grounding and still finalize as `passed`. Classes only, never document content, and counts go to the log rather than onto the wire. An earlier revision suffixed the exception class name (`page:OSError`), which exported a third-party implementation detail as contract; a guard test asserts EQUALITY between this set and what the code emits, across every emitting module, so a new code arrives as a deliberate change to this table. |
| `codegen_validation_skipped` | `true` | the flake8 lint could not run | `codegen_validation_passed: false` means "not linted", not "lint failed". See the calculation result shape above. |

Edge cases that a reader checking only the happy path gets wrong (count them from
the bullets, not from this sentence — the same rule this section states for the
reason-code table):

- **`budget_exhausted: true` can arrive with NO `budget_skipped_stages` at all.** The
  ceiling is also checked *inside* the QA retry loop, so a job whose QA loop stopped
  early mid-round has exhausted its budget without any whole stage having been skipped.
  That case now carries **`qa_partial: true`** and omits `budget_skipped_stages`
  entirely; there is no `qa_unchecked` either, because QA did run, just not to
  completion. Read `budget_exhausted` as "something was cut short" and
  `budget_skipped_stages` as "these stages never started" — they are not the same claim.

  **This changed.** An earlier revision emitted `budget_skipped_stages: []` in this
  case — "something is missing, and here is the empty list of what" — and a revision
  before that put the synthetic string `"kv_qa (partial)"` in the list, which no
  consumer testing `"kv_qa" in skipped` matched and which contradicted what the list
  asserts about every other member. A consumer reading the field with the documented
  `result.get("budget_skipped_stages", [])` default is unaffected by the change; one
  that branched on the key being present with an empty value must now read
  `qa_partial`.
- **`qa_unchecked` is not implied by `budget_exhausted`,** and vice versa. Check both.
- **`extraction_degraded` has nothing to do with the budget either.** It means a
  per-page, whole-document or array call failed and was isolated so the rest of the run
  could continue. The job is still `success: true` and still billed, so a consumer that
  treats a short record as "this document has few keys" will be wrong on exactly these
  jobs. Check it before drawing conclusions from absent keys.
- **`challenge_unchecked` has nothing to do with the budget**, and its meaning is
  narrower than it looks. It is set whenever **at least one key's final value was never
  challenged**, which happens on a job with budget left and therefore **no
  `budget_exhausted` marker at all**. A consumer that treats `budget_exhausted` as the
  one "something was skipped" flag will read `challenge_passed: true` on that job as a
  clean challenge. These markers are independent signals; none subsumes another.

  **This is a change in meaning.** An earlier revision described it as "the challenger
  came back with no usable verdict at all" — i.e. no round was ever readable. That left
  two paths unmarked, both of which publish a verdict about a value the record no longer
  holds: a key the challenger REPLACED after judging it, and a key whose later round was
  unreadable so the earlier round's verdict stood. Each key is now decided by the last
  readable verdict that judged **the value it still holds**, and the marker answers the
  question a consumer of `challenge_passed` actually has.

**`cost_summary` dollars are always `0.0` and are not a billing figure**: the executor
zeroes the engine's per-token price fields (they were stale hardcoded list prices), so
`total_cost` and every per-agent `cost` come back `0.0` — metering is what bills, from
the SDK's own litellm-priced usage records. Read `cost_summary` for its token/agent
breakdown only. `agents` is omitted entirely when no agent recorded usage (a full
cache hit).

**The per-field audit entries in `keys[]` are keyed `key_path`, not `path`.** A live
entry carries more than the example above shows — this one is verbatim from a real run:
`{"key_path": "invoice_number", "value": "INV-…", "found": true, "qa_status":
"unchecked", "qa_attempts": 0, "line_start": 5, "line_end": 5, "normalized_value":
"INV-…"}` (`qa_status` is `"unchecked"` with `qa_attempts: 0` when the job ran with
`qa=false`).

Both statuses take the values `"unchecked"`, `"passed"` or `"failed"` — not
`"pass"`/`"fail"`, which earlier revisions of the example above showed. Presence depends
on the entry's `kind`:

- **`kind: "scalar"`** (a `key_path` entry, as above) — `qa_status` is always present;
  `challenge_status` is **omitted when it would be `"unchecked"`**.
- **array entries** (the other shape concatenated into `keys[]`) — **both** are omitted
  when they would be `"unchecked"`.

So read either with a default (`entry.get("challenge_status", "unchecked")`) rather than
by subscript; a missing status means that check never produced a verdict for that entry,
not that the data is absent.

(The exact result shape beyond `success` is the cloud engine's contract — spec §4 — not
re-specified or validated by this repo.)

**The `table` extractor's result** is the table engine's extraction output, filed
under `extractors.table`:

```json
{
  "success": true,
  "status": "completed",
  "extractors": {
    "table": {
      "tables": [
        {
          "values": {"Unit": "A1", "Rent": "1200"},
          "subtables": {},
          "page_number": 1,
          "line_start": 12,
          "line_end": 12,
          "_parent_id": "9556d163a1d9"
        }
      ],
      "page_count": 3,
      "table_pages": [1, 2],
      "headers": ["Unit", "Rent"],
      "row_count": 1,
      "detected": true,
      "reason": "",
      "timing": {"document_processing": 6.2, "total": 41.7}
    }
  },
  "usage_summary": {
    "total": {"pages": 3, "input_tokens": 3120, "output_tokens": 480, "total_cost": 0.0},
    "by_extractor": {
      "table": {"pages": 3, "input_tokens": 3120, "output_tokens": 480, "total_cost": 0.0}
    }
  }
}
```

`tables` carries one object per extracted row. Its shape depends on
`json_structure`:

* **Without `json_structure`** (above), the columns are inside `values`, under the
  table's own headers, and every cell is the text as extracted.

  | Key | Meaning |
  |---|---|
  | `values` | `{column: text}` for the row. |
  | `subtables` | `{name: [entries]}` for tables nested under the row, such as a unit's charges. `{}` when there are none. |
  | `page_number` | The 1-based page the row is on. |
  | `line_start`, `line_end` | The lines of the OCR text the row was read from, numbered through the whole document. `0` when the row was read from the page image (§3g) and not matched to a line. Not reliable for a spreadsheet, whose text has no line numbers. |
  | `_parent_id` | An id for the row, new on every run. Rows split out of one parent row share it. |

  A row can carry more keys, such as `line_ranges`, `extra_data` or
  `source_context`. Ignore the ones you do not use.
* **With `json_structure`**, each row is the flat object you described, such as
  `{"unit": "A1", "rent": 1200, "_parent_id": "9556d163a1d9"}`. It carries no
  `values`, `page_number`, `line_start` or `line_end`. `_parent_id` is added when
  the row can be matched to the one it came from.

Lines of a page that say exactly the same are normally returned as separate rows.
Some can still come back as one:

* lines with other text between them, such as a note, a subtotal or a heading. The
  second one may be a payment slip or a summary that prints the row again;
* lines that follow each other in a table with subtables;
* lines on either side of a page break;
* lines that say part of what another line of the page says. Lines with the same row
  ID that differ in one cell can also come back as one;
* lines the scan makes hard to read.

In a rent roll, lines that say exactly the same for one unit are one row.

`headers` is the canonical column list the engine settled on; `table_pages` are the
1-based pages the rows came from; and `row_count` is the number of rows extracted. A
spreadsheet has no pages, so there `page_count`, `table_pages` and `page_number` count
the sections of about 60 lines the engine reads it in, not billed pages. `timing` rides
inside the extractor block. `parse_failures` appears only when there is something to
check:

* Most entries list the pages that failed to parse in one step. A page listed there can
  still have rows, when only part of it was read.
* `number_decimals` lists output fields, such as `["amount"]`, whose numbers may have
  lost the decimals the document prints. A field inside another is written with dots,
  such as `items.amount`. It does not mean a page was unread. Compare those numbers with
  the document.
* `number_decimals_check` is a message. It appears when the decimals of the table, or of
  one sheet of a workbook, could not be checked. `number_decimals` can still list fields
  from other sheets.
* `header_mapping` is a message. It appears when `enable_header_mapping` is on and the
  mapping could not be produced.

**`detected` / `reason` — why an empty result is empty.** A run that finds nothing is
a *successful* run, and it bills: the detection agents have already been paid for by
the time the pipeline gives up. Two quite different outcomes used to arrive looking
identical — `tables: []`, `row_count: 0`, `success: true`:

* `detected: false` — no page contained a table matching `target_table`, so the run
  stopped **before** extraction. `reason` names the input to change, e.g.
  `"no page contained a table matching target_table='Rent roll'"`. Describe the table
  rather than labelling it: the string is fed to the agent that writes the detection
  prompt, so `"Rent roll with unit, tenant, lease start and monthly rent"` detects far
  more reliably than `"Rent roll"`.
* `detected: true` with `row_count: 0` — the table WAS found and extraction returned
  no rows. `target_table` is not the thing to change here.

A third shape sits between them: detection may have been **incomplete**. A page
whose presence-detection response fails to parse does not abort the run, so
`reason` then reads `detection did not complete: presence detection failed on
page(s) 2; …`, and `parse_failures` is carried out alongside it naming those
pages. Treat that as "unknown", not as "absent" — the table may well be on a page
that was never read.

Both keys are always present, including on a successful extraction (`reason` is then
`""`). The distinction was previously only inferable from which keys were *missing*
from `timing`, which is an internal structure rather than a contract. There is **no
`cost_summary`** on this extractor — the table engine has no per-agent cost tracker — so
`usage_summary` is the only billing figure, as it is for `kv`.

> **`enable_header_mapping` changes the type of `tables`.** With it **off** (the
> default), `tables` is a flat list of row objects, exactly as above. With it **on**,
> the engine wraps them and `tables` becomes
> `{"header_mapping": {...}, "rows": [...]}`. That is a breaking shape change between
> two settings of one option: a client that sets the flag must read `tables.rows`
> instead of iterating `tables`.
>
> `header_mapping` is `{output field: source column}`. With `json_structure` it maps
> your fields to the document's columns, such as `{"rent": "Monthly Rent"}`, with
> `null` for a field that has no single source column. Without `json_structure`
> nothing is renamed, so each column maps to itself. A subtable is a nested object of
> the same form. Columns a row carries under `extra_data` are grouped the same way, as
> `{"extra_data": {"Notes": "extra_data.Notes"}}`.

## 6. Cancel — `POST /api/v1/agentic-extract/{job_id}/cancel`

Defined precisely per spec §7.4: no task-revocation machinery exists anywhere in the
platform, so cancel flips the job row to `CANCELLED` via the same guarded
`mark_terminal` write gate every other terminalization path uses
(`backend/agent_kv/models.py::AgentKVJob.mark_terminal`) — later callbacks/stage
reports become no-ops; a job not yet picked up is dropped at pickup.

A job **already running is stopped cooperatively**, not revoked. Cancellation is
detected opportunistically: the executor only learns of it on its next stage report,
which the internal endpoint answers as a no-op once the row is terminal. Both extractors
check at their engine's progress points — `kv` at every graph-node boundary, `table` at
the engine's own progress points (rate-limited, so detection can lag by a few seconds) —
and the job then terminates as `cancelled`. Work already done is still billed and
metered; work not yet started is not.

**A job that finishes before the cancel is noticed keeps its result.** The
engine flushes OCR and LLM usage *before* the executor's final stage report, so
a cancel colliding with that report lands after the work is paid for. The
extraction is complete and the output fully computed; what used to happen to it
was nothing good, in either of two ways:

- **The ordinary case.** The executor learns of the cancel *from* that final
  stage report (answered as a no-op once the row is terminal) and returns
  success with the full output anyway. By the time the callback worker calls
  finalize, the row has read `CANCELLED` for a whole round trip, so
  `FinalizeView.post` short-circuited on "already terminal" and the output was
  dropped without even being written.
- **The narrow case.** The cancel lands between finalize's own read and its
  `mark_terminal`, so the result *was* written and the guard then correctly
  declined to restatus a terminal row — and the file was deleted as an orphan.

Either way `GET result` reported `{"success": false, "status": "cancelled"}` and
the customer had paid for an answer that no longer existed. Both paths now
attach it to the cancelled row instead
(`FinalizeView._salvage` / `AgentKVJob.attach_result_to_cancelled`) and it is
served as described in [§5](#5-result--get-apiv1agentic-extractjob_idresult).

A success callback for an already-terminal job is therefore the one case where
finalize writes a result for a row it read as terminal. It is `CANCELLED`-only,
and the conditions are declared once as `AgentKVJob.ATTACH_GUARD` — status
`CANCELLED`, blank `result_ref`, `files_purged` false — then applied twice: as
the filtered `UPDATE` that decides (`attach_result_to_cancelled`), and as a
read `_salvage` takes *first* (`can_attach_result`). The idempotency the
short-circuit protected is unchanged: a duplicate callback attaches nothing.

**The pre-flight read is why a doomed attempt no longer touches storage.**
Writing first and cleaning up afterwards made every redelivered callback — and
every callback arriving after a `DELETE` — write a result file, have the guard
refuse it, and then depend on `delete_result_file`, which is best-effort by
construction: it logs and returns, and no ref is persisted anywhere to retry
from. A single failed delete therefore left extracted customer output in the
bucket with nothing pointing at it, after a purge or past the retention window.
Those cases now read the guard before writing anything.

The read is advisory, not authoritative — a cancel or a competing callback can
still land between it and the `UPDATE`, which is what decides. For that genuine
race, `delete_job_files` reaps the job's own directory once both named files
are confirmed gone, so an unreferenced leftover is collected when the job is
deleted or expires. What that still cannot reach is an orphan created *after*
the row left the TTL candidate set (candidacy comes from the ref columns);
closing that needs a durable marker that outlives the refs.

A **failure** callback for a cancelled job salvages nothing (there is no
result), and a `COMPLETED` or `FAILED` row is never given a second look.

What does *not* change: `status` stays `cancelled`, `completed_at` is untouched,
and `mark_terminal` remains the only way a job reaches a terminal state. The
salvage adds a pointer to work that was already billed; it cannot restatus
anything, and it only ever applies to a `CANCELLED` row (a `COMPLETED` or
`FAILED` row owns its own outcome).

A caller who supplied `webhook_url` has already been sent `cancelled` by then,
so a **follow-up notification** carrying `result_available: true` is delivered
when this happens — see [§8](#8-webhook-delivery).

> **This was reverted three times before it shipped, and the reason is worth
> knowing before you touch it.** `DELETE /api/v1/agentic-extract/{job_id}` guarantees that a
> purged job cannot be resurrected, and it used to guarantee that *by relying on*
> the late finalize deleting its own orphaned write. Keeping the result removes
> exactly that cleanup, and every attempt to rebuild the guarantee from the job's
> own ref columns failed review:
>
> 1. Gate the attach on `result_ref=""` — a purged job could still serve a late
>    result, because `DELETE` blanks both refs and leaves precisely the row that
>    filter matches.
> 2. Also gate on a non-blank `input_ref` — **unsound.** `delete_job_files`
>    deliberately *keeps* a ref whose object delete failed, so TTL cleanup has a
>    handle to retry from; a non-blank `input_ref` therefore does not prove the
>    job was never purged.
> 3. Also re-read the row inside `DELETE` — narrowed the window but left a
>    storage orphan (cleanup can clear a ref it never deleted, and later sweeps
>    select only jobs that still have one, so extracted data outlives its
>    retention window) and left the cancellation webhook un-followed-up.
>
> The common thread: `result_ref`/`input_ref` carry **three** meanings — never
> set, purged, and purge-attempted-delete-failed-retry-later — so purge state
> cannot be inferred from them. What shipped records it instead, on the
> `files_purged` column: written unconditionally by `DELETE` and by TTL cleanup
> before either attempts a delete, read by the attach (which refuses a purged
> row) and by the result endpoint (which refuses to *serve* one, covering the
> surviving-ref case no ref check can see), and both sides take the row lock so
> cleanup cannot interleave between its read and its blanking write.

- Won the race (job was non-terminal): `200` `{"status": "cancelled"}`.
- Already terminal: `409` `{"status": "<job.status>"}`, lowercased (e.g.
  `"completed"`) — consistent with every other `status` value in this API.

  *An earlier version of this document claimed the opposite: that this one field
  carried the raw uppercase enum, and that it was "not a typo". It was wrong.
  `JobCancelView` returns `job.status.lower()`, and the unit test cited as proof
  (`test_job_views.py::test_cancel_on_completed_is_409_and_result_untouched`)
  asserts `{"status": "completed"}`. The e2e lane carried the same wrong
  assertion and had never been run.*

```bash
curl -X POST https://api.unstract.example/api/v1/agentic-extract/5b6e9b0a-.../cancel \
  -H "Authorization: Bearer 5c9e2c9e-1234-4a5b-9c6d-abcdef012345"
```

## 7. Delete — `DELETE /api/v1/agentic-extract/{job_id}`

Deletes the result and any residual staged input immediately, blanks the refs whose
objects are confirmed gone, marks the job `files_purged` and deletes its execution
log (`204`, no body). The job row itself is retained (audit trail); a later `result`
or `logs` fetch 404s, and status still works.

A few details that matter if you are changing this endpoint:

- **On a non-terminal job it cancels first**, then purges. Cancelling before the
  deletes is what stops a still-running job from carrying on after its files are
  gone, and from writing a fresh result onto a job the caller has asked to destroy.
- **The `files_purged` marker is written unconditionally** — on every `DELETE`,
  whatever the job's status, and *before* the object deletes are attempted, so a
  delete that fails cannot leave it unset. It records the caller's intent, not the
  outcome. It is what makes "this job was purged" answerable at all: a blank ref
  can equally mean "nothing was ever staged", and a *non*-blank ref can mean
  "purged, but the object delete failed and the ref is kept so TTL cleanup can
  retry" (`storage.delete_job_files`). Nothing downstream may infer purge state
  from the ref columns — see the note in [§6](#6-cancel--post-apiv1agentic-extractjob_idcancel).
- **A ref whose object delete failed is kept**, deliberately, as that retry handle.
  The response is still `204`: the job is terminal, the intent is recorded, and a
  `5xx` here would only invite a retry of a `DELETE` that already did everything it
  could. The result endpoint refuses such a job on the marker, so a surviving ref
  never becomes a surviving read.
- **It re-reads the row under a lock** (`AgentKVJob.mark_files_purged`) immediately
  before deleting, so a result attached by a late finalize in the meantime is purged
  along with everything else, and one attempted afterwards is refused outright.

```bash
curl -X DELETE https://api.unstract.example/api/v1/agentic-extract/5b6e9b0a-... \
  -H "Authorization: Bearer 5c9e2c9e-1234-4a5b-9c6d-abcdef012345"
```

## 8. Webhook delivery

This section is about the request's `webhook_url`. Notifications set up on an API key are
in [§8a](#8a-notifications-set-up-on-an-api-key).

`webhook_url` (if given at submit) receives one terminal-state POST:
`{"job_id": "...", "status": "completed"|"failed"|"cancelled"}` — a fixed payload
shape, no result content (spec §6.7, §7.1).

**The backend owns the terminal notification**, on both paths, and queues it from
whichever request won the terminal guard: `agent_kv_finalized` when a finalize won,
`agent_kv_cancelled` when a cancel did. The two are mutually exclusive, so a job
gets exactly one — and because the enqueue is tied to the guard rather than to an
HTTP reply, losing a response cannot lose the notification. Delivery, retries and
the permanently-undeliverable case belong to the `ide_callback` worker.

> This changed. The finalize notification used to be sent inline by the callback
> worker (`_maybe_webhook`) right after finalize answered. If that *response* was
> lost — a timeout, or a 5xx — the worker retried, the replay found an
> already-terminal row and was told `finalized: false`, and the worker declined to
> send. That was the correct call from where it stood: a non-fresh finalize is
> indistinguishable from the ordinary duplicate callback whose webhook already went
> out. The effect was that the caller was never notified and nothing recorded the
> miss.
>
> The finalize response carries `webhook_enqueued` so the worker never has to
> *assume* which side owns delivery: absent or `false` — which is exactly how a
> backend predating this field answers, and also how a backend whose enqueue
> failed answers — means the worker still sends inline. Transitional, and removable
> once no such backend can be running.

**There is exactly one case of a second POST**, and it is additive:

```json
{"job_id": "...", "status": "cancelled", "result_available": true}
```

It is sent when a cancel that had already been notified turns out to have lost the
race to a finished extraction, so the result was kept and is now readable
([§6](#6-cancel--post-apiv1agentic-extractjob_idcancel)). Without it a webhook-driven caller —
who has no reason to poll a job they were told was cancelled — would never learn the
answer arrived. `result_available` is the only thing distinguishing it from the
cancellation POST they already have; a bare duplicate would carry no information at
all. It appears on no other notification, so a receiver that ignores unknown keys
simply sees a repeat of the cancellation.

Nothing orders the two POSTs. The cancellation one is queued by the backend the
moment its cancel wins and delivered by a worker; the follow-up is sent inline by
the finalize callback, which is the one notification that is still sent from there
— it is not a terminal transition, so there is no guard for the backend to hang it
on. A receiver can therefore see the follow-up first and then the
plain `cancelled` — treat `result_available` as sticky, not as the state of the
world at delivery time. The result's readability does not depend on either POST
landing: `GET result` is the authority, and this notification only saves a poll.

**SSRF controls, as actually implemented** (`workers/shared/utils/webhook_notify.py`,
function `send_webhook`) — this corrects an earlier draft of this document, which
claimed connect-time re-checking and bounded retries; the code does neither, and its
own module docstring says so:

- **Resolution-time check only.** The host is resolved once via `socket.getaddrinfo`
  and every returned address is checked against private/loopback/link-local/
  reserved/multicast/unspecified ranges *before* the request is made
  (`_host_is_public`). It is **not** re-checked at connect time — the subsequent
  `requests.post` call performs its own, independent DNS resolution, and nothing
  pins that second resolution to the address(es) just validated.
- **Residual risk, accepted for v1: DNS-rebinding TOCTOU.** An attacker whose DNS
  answer changes between the pre-check's resolution and `requests`' own resolution
  a moment later (serving a public IP to the first, a private/internal IP to the
  second) slips through this gap. The module's own docstring names this as a known,
  accepted risk. **Fast-follow, not shipped:** IP-pinning the validated address into
  the actual connection, so the two resolutions can never disagree.
- **Scheme: https-only**, and now refused at SUBMIT rather than only at delivery.
  `send_webhook` exposes a generic `allow_http` escape hatch (for explicitly
  configured dev environments elsewhere), but the Agent-KV caller
  (`_maybe_webhook`) never passes it, so the sink allows https to public hosts
  only. `check_webhook_url` applies the same rule up front, with `resolve=False` — a URL the sink could never dial is a 400
  instead of a 202 followed by silence. DNS stays off the request thread, so a
  hostname that resolves inward is still caught at the sink rather than here.
- **No redirects** (`allow_redirects=False`).
- **Fixed, minimal payload** (`{job_id, status}`, plus `result_available` on the
  one follow-up described above — never result content) and the **response body is
  never read**: the POST is made with `stream=True` and the response closed in a
  `finally`, so only the status line and headers are consumed. Before that the
  claim was aspirational — `requests` reads the body before returning unless you
  ask it not to — and since this runs inline on the `ide_callback` consumer
  (concurrency 2, shared with Prompt Studio), a receiver returning a huge or
  trickled body could hold one of those slots indefinitely.
- **Timeouts are per-socket-operation, not total** — 5 s connect, 10 s read. That
  is a `requests` property, not a choice: a peer that keeps trickling resets the
  read budget on every chunk. The body is never read (above), which removes the
  unbounded case; a server that trickles *headers* can still extend one delivery.
  The structural fix is to move delivery onto the `notifications_webhook` worker
  the way pipeline notifications do, so a slow receiver cannot occupy an
  `ide_callback` slot at all — not done here, because it is a queue change.
- **Terminal notifications retry; the one follow-up does not.** This changed
  when the backend took ownership of the terminal POST. `agent_kv_finalized`
  and `agent_kv_cancelled` are queued tasks with `autoretry_for=(Exception,)`
  and `max_retries=3` (backoff, jitter): `_deliver_terminal_webhook` RAISES on
  a connection failure or a non-2xx, so the delivery is retried. A URL the
  SSRF guard refuses permanently is the exception — retrying cannot change a
  property of the URL, so it is logged at ERROR and the message acknowledged.

  The `result_available` follow-up, still sent inline by the callback worker,
  is the one delivery with **no retry**: a failure there is logged and
  swallowed. It is also the one that matters least — `GET result` is the
  authority, and the notification only saves a poll.

Test/dev stacks only: `AGENT_KV_WEBHOOK_INSECURE_ALLOW_HTTP_PRIVATE=1` on the
ide-callback worker waives both guards (http scheme and non-public host) so the
e2e lane can deliver to a receiver on the compose host. It does not reach the
notification worker, which still refuses a private host for a key's notifications
(§8a). Never set it in production.

### 8a. Notifications set up on an API key

An organization admin can set up notifications on a SuperExtract API key, from the
SuperExtract API Keys screen. They are API deployment notifications (`notification_v2`)
owned by a key, so they have the same fields, batching and payload. Unlike a request's
`webhook_url`, they can carry an authorization header.

They are independent of `webhook_url`: a job whose request named one sends both, and
the key's authorization is never sent to the request's URL.

**Which jobs.** Every job submitted with the key, once, when it completes, fails or is
cancelled, including a job that was accepted but could not be dispatched. A job running
several extractors sends one, for the job the caller submitted. `notify_on_failures`
limits a notification to failed and cancelled jobs.

**What is sent.** The body an API deployment sends. `execution_id` is the job id,
`pipeline_name` is the key's name, and `status` is `COMPLETED`, `ERROR` or `STOPPED`
(cancelled). There is no result content.

```json
{
  "summary": {"total": 1, "succeeded": 1, "failed": 0},
  "events": [
    {
      "type": "API",
      "pipeline_name": "invoices",
      "status": "COMPLETED",
      "execution_id": "5b6e9b0a-...",
      "timestamp": "...",
      "additional_data": {"total_files": 1, "successful_files": 1, "failed_files": 0},
      "is_failure": false
    }
  ]
}
```

A failed job's event also has `error_message`, the job's error. A body with a single
event has extra top-level fields, kept for existing API deployment receivers; read
`events`.

**When.** Events are grouped and sent once per interval: the organization's notification
interval in Platform settings, otherwise `NOTIFICATION_CLUB_INTERVAL`. Each notification
is sent on its own, even when two share a URL. A delivery that fails is not retried; a
`WARN` line in the job's log (§4a) says so.

**Managing them.** `{PATH_PREFIX}/unstract/<org>/agent-kv/keys/<key_id>/notifications/`
(`GET`, `POST`) and `.../notifications/<id>/` (`GET`, `PUT`, `PATCH`, `DELETE`), for
organization admins only.

| Field | Meaning |
|---|---|
| `name` | Unique within the key |
| `url` | https, public host. Required |
| `notification_type` | `WEBHOOK`. Required |
| `platform` | `API` or `SLACK` |
| `authorization_type` | `BEARER`, `API_KEY`, `CUSTOM_HEADER` or `NONE`. Required |
| `authorization_key` | Required unless the type is `NONE`. Encrypted at rest and write-only: reads return `authorization_key_masked` instead, `****-` and the last four characters (`****` alone when the key is shorter than 12) |
| `authorization_header` | The header name, for `CUSTOM_HEADER` |
| `notify_on_failures` | Only failed and cancelled jobs |
| `is_active` | Off sends nothing |
| `max_retries` | Has no effect: a delivery is tried once |

Changing `url` requires sending `authorization_key` again, so a saved key never reaches
a URL it was not entered for. Leaving it out with `url` unchanged keeps it, unless it
can no longer be read or does not suit a new `authorization_type`. The queue message
does not contain it: the notification worker reads the URL and headers from the backend
just before sending.

**Security.**

- The worker connects to the address it checked, so a name that changes between the
  check and the connection is not followed. TLS is still verified against the host
  name. If the worker uses an HTTP proxy, the proxy looks up the name instead.
- https is required when a notification is saved and again when it is sent. Redirects
  are not followed.
- `POST /internal/v1/webhook/buffer/target/` is the one endpoint that returns the
  credential. It needs the internal service key, so treat that key as able to read
  every key's webhook credential while an event is being sent. Neither side logs the
  response. Do not turn on body or header capture for it, in a proxy or in tracing
  (`OTEL_INSTRUMENTATION_HTTP_CAPTURE_HEADERS_*`).

**Deploying.** Deploy the notification worker before the backend. An older backend does
not know about the credential and sends a key's pending events without it, so set these
notifications up after the rollout, and switch them off before rolling back. An older
backend also cannot delete a key that has one.

## 9. Retention and TTL

- **Input deletion is completion-triggered, not TTL-based** (spec D10: "uploaded
  document deleted on job completion"). `FinalizeView.post`
  (`backend/agent_kv/internal_views.py`) deletes the staged input file and blanks
  `input_ref` the instant a finalize call actually wins the terminal-state guard (the
  job just became `COMPLETED` or `FAILED`), via `storage.delete_input` — which only
  ever touches `input_ref`, never `result_ref`/the result file. A duplicate/late
  finalize call (guard already lost, since the job is already terminal) never deletes
  anything: either the winning call already did, or the job reached terminal some
  other way (see next bullet).
- **Cancelled jobs' inputs intentionally ride TTL instead.** `JobCancelView` marks a
  job `CANCELLED` directly via `AgentKVJob.mark_terminal`, not through `FinalizeView`
  — so cancellation never triggers the completion-time delete above. A late finalize
  against an already-`CANCELLED` job does not trigger it either: it never wins the
  terminal guard, and `_drop_staged_input` stays gated on a won guard, so even the
  success callback that *does* store a result there
  ([§6](#6-cancel--post-apiv1agentic-extractjob_idcancel)) leaves the input alone. A cancelled
  job's staged input is therefore cleaned up the ordinary way: by the TTL sweep once
  `expires_at` passes, or by an explicit `DELETE /api/v1/agentic-extract/{job_id}`.
- **The execution log goes with the files.** `AgentKVJob.mark_files_purged`, which
  both TTL cleanup and `DELETE` call, deletes the job's log lines under the same row
  lock that sets `files_purged`, and the internal log endpoint takes that lock too, so
  no line can land on a purged job.
- **Result retention**: `AGENT_KV_RESULT_TTL_DAYS` (default **7** days, D10's
  engineering default) — results are re-readable until then, then swept by the
  internal `ttl-cleanup` endpoint ([§6](#11-deploy-checklist)), which blanks
  `result_ref` (and `input_ref` too, covering the cancelled-job case above, or
  defensively for any input that somehow outlives completion). The job row itself is
  never deleted (audit trail persists past TTL, only the object-store payloads are
  dropped).
- **TTL cleanup marks every row it processes `files_purged`**, on the same terms as
  `DELETE` ([§7](#7-delete--delete-apiv1agentic-extractjob_id)): before the deletes are
  attempted, and whether or not they succeed. The sweep *is* a purge, so it owes
  that marker — and without it, a result attached to a cancelled row by a late
  finalize could land after the sweep had read the row and before it blanked the
  refs, leaving the object in storage with its ref cleared. Since the sweep's own
  candidate filter is `input_ref > "" OR result_ref > ""`, a row blanked that way
  can never be reconsidered: extracted customer data past its retention window with
  nothing pointing at it. The marker plus the row lock
  (`AgentKVJob.mark_files_purged`) is what closes that.
- **A row whose object delete failed keeps its ref and is retried** from a reserved
  slice of each later batch (`cleanup_failed_at`, see `maintenance.run_ttl_cleanup`).
  Such a row is already `files_purged`, so the API treats it as purged while cleanup
  is still working on the bucket — which is the point: the two facts are separate and
  are recorded separately.
- **`expires_at` is stamped at submit time**, not at completion —
  `SubmitView.post` sets `expires_at = timezone.now() + timedelta(days=AGENT_KV_RESULT_TTL_DAYS)`
  before dispatch even runs. **This is a real divergence from spec D10's framing**
  ("results retained 7 days" implicitly from completion): for a job that runs close to
  its `timeout` ceiling, the effective post-completion retention window is slightly
  under the full 7 days. Documented here as shipped behavior, not silently
  reconciled — flagged for anyone tightening D10 later.

## 10. When the engine is unavailable (501 behavior)

The Django backend cannot see the executor plugin registry (that lives in the workers
process). Dispatching to a queue no worker consumes would hang, not error — so gating
happens **before enqueue, in the backend**, via a capability probe:

```python
if not get_plugin("agent_kv"):
    raise EngineUnavailable()   # 501, "SuperExtract engine not available on this deployment"
```

`get_plugin(...)` (`backend/plugins/__init__.py`) returns an empty dict — falsy — when
no `plugins/agent_kv/` package is installed, which is the OSS-only case by design (the
plugin is a cloud deliverable, spec §5.1/§11: "OSS scaffold merges dark"). Every
`POST /api/v1/agentic-extract/` on an OSS-only deployment therefore returns:

```json
{"detail": "SuperExtract engine not available on this deployment"}
```

with HTTP `501`. Key management and status/result/cancel/delete on
*already-existing* jobs are unaffected by this gate — only `SubmitView` probes it,
since only submit needs the engine.

### 11a. The cancel-at-pickup contract (internal API — frozen; build the cloud engine against this)

Spec §7.4 states that "a job not yet picked up is dropped at pickup," but leaves the
actual mechanism unspecified. This is it, and it is load-bearing enough that it is
recorded here explicitly rather than left to be inferred from the internal-API code:

`POST /internal/v1/agent-kv/jobs/{job_id}/stage/` — the stage-report endpoint
(`StageReportView`, `backend/agent_kv/internal_views.py`) — no-ops with
`{"ok": true, "noop": true}` whenever the target job is already terminal (its
candidate query excludes `AgentKVJob.TERMINAL`, so a terminal job's row is simply
never found). **That response body *is* the drop signal.** The FIRST stage report an
executor makes for a job it has just picked up doubles as a liveness check against a
job that was cancelled (or otherwise reached a terminal state) in the window between
dispatch and pickup — since there is no task-revocation machinery anywhere in the
platform (spec §7.4) to stop a picked-up job any other way.

On `noop: true`, the executor **must**:

1. Stop doing any further work on that job immediately.
2. **Still call `FinalizeView`** (`POST .../jobs/{job_id}/finalize/`) with whatever
   outcome it has — success or failure, it does not matter which: at pickup there is
   no result yet, so the status write no-ops either way.

   *A `noop` on a LATER stage report is a different situation and the executor should
   not conflate them.* By the final report the work is done and paid for, and a
   success body carrying the full output is then stored on the cancelled job rather
   than discarded ([§6](#6-cancel--post-apiv1agentic-extractjob_idcancel)). So "report whatever
   you have" is right at both ends of the run, but for different reasons: at pickup
   because nothing can be lost, and at the end because something can.

Step 2 is not optional. `FinalizeView`'s terminal-state guard (spec §5.4) correctly
no-ops the status write for an already-terminal job — but its concurrency-slot
release (`AgentKVConcurrencyLimiter.release`) lives in a `finally`, unconditional on
whether the guard actually won ([§6](#9-retention-and-ttl) covers the input-deletion
side of this same guard). An executor that treats `noop: true` as "nothing left to do
here" and skips the finalize call entirely leaks that job's concurrency slot for the
rest of the limiter's TTL (6 hours) instead of releasing it immediately. This is the
entire mechanism behind a pre-pickup cancel actually being observed and cleaned up
promptly — there is no other signal.

## 11. Deploy checklist

Everything below is required (or worth checking) to run this feature for real,
beyond `docker compose up`:

1. **Cloud plugin**: install/enable the `agent_kv` backend capability plugin
   (probed via `plugins.get_plugin("agent_kv")`) — without it, submit always 501s
   ([§6](#10-when-the-engine-is-unavailable-501-behavior)). This repo ships gated
   dark by design; nothing to do for an OSS-only deployment except accept the 501.
   The marker the probe keys off is the mere presence of
   `backend/plugins/agent_kv/__init__.py` — a cloud image ships it (via the
   plugin-copy step), an OSS-only build does not.
2. **Executor worker fleet queue — nothing to add for this release.** The dispatcher
   derives the queue name from the EXECUTOR name as `celery_executor_{executor_name}`
   (`unstract/sdk1/src/unstract/sdk1/execution/dispatcher.py`), and this deployment
   routes **both** extractors: `table` to **`agentic_table`** and `kv` to
   **`agentic_kv`** (`EXTRACTOR_ROUTES`, `backend/agent_kv/constants.py`). So this
   API uses two queues — **`celery_executor_agentic_table`** and
   **`celery_executor_agentic_kv`** — and every fleet must drain both:
   `workers/run-worker.sh`'s executor default list, `docker/docker-compose.yaml`,
   `tests/compose/docker-compose.test.yaml`, and
   `workerPgExecutor.env.WORKER_PG_QUEUE_CONSUMER_QUEUE` in the cloud chart.

   > **Both queues are required now. Do not remove either.** An earlier revision of
   > this checklist said the opposite — "do not add `celery_executor_agentic_kv`" —
   > because `kv` was unroutable, nothing produced to that queue and nothing consumed
   > it. It also described `AKV-Q5b` as failing the build if the name appeared
   > anywhere in the chart. Neither is true: that test was inverted when the consumer
   > shipped and now asserts the executor ConfigMap **does** subscribe to
   > `celery_executor_agentic_kv`.
   >
   > The ordering that made this safe is worth keeping in mind for the next
   > extractor: the consumer shipped first and sat idle, and the route was added
   > afterwards. The reverse — a route with no consumer — accepts work with a `202`
   > and drains nothing, with no error anywhere.
   > `backend/agent_kv/tests/test_queue_wiring_is_derived.py` derives the expectation
   > for every fleet from `EXTRACTOR_ROUTES`, so a route added without wiring fails
   > there rather than in production.

   Note the knob name too: since Celery was removed (UN-4078) the deployed fleet is
   the PostgreSQL queue consumer, so the setting that matters is
   **`WORKER_PG_QUEUE_CONSUMER_QUEUE`**, not `CELERY_QUEUES_EXECUTOR`. Both fleets
   also carry `additionalConfigs: [..., agentKv]`
   (`charts/unstract-platform/values.yaml`, cloud repo) so the executor pods get the
   `AGENT_KV_*` LLM/LLMWhisperer env alongside the queue wiring.
3. **Callback queue**: the `ide_callback` worker must consume `agent_kv_callback`
   alongside its own `ide_callback` queue, or jobs dispatch but never finalize. This is
   already the hardcoded default in both `workers/run-worker-docker.sh` and
   `workers/run-worker.sh` (`WORKER_QUEUES["ide_callback"] = "ide_callback,agent_kv_callback"`)
   — nothing to configure for a standard deployment; see the note already in
   `docker/sample.env` under "IDE Callback Worker." The cloud Helm chart matches:
   `workerIdeCallbackV2.args` (`--queues=ide_callback,agent_kv_callback`) and
   `workerPgIdeCallback.env.WORKER_PG_QUEUE_CONSUMER_QUEUE`
   (`"ide_callback,agent_kv_callback"`) both already include it
   (`charts/unstract-platform/values.yaml`, cloud repo).
4. **Internal periodic maintenance — proxy tasks now exist; nothing schedules them
   yet.** Two internal endpoints do the real work
   (`backend/agent_kv/internal_urls.py`, `internal_views.py::SweepView`/
   `TTLCleanupView`), and thin scheduler-side proxy tasks now call them —
   `workers/scheduler/agent_kv_tasks.py::agent_kv_sweep`/`agent_kv_ttl_cleanup`,
   registered under the wire names `agent_kv.sweep`/`agent_kv.ttl_cleanup` — mirroring
   the dashboard-metrics periodics (`workers/scheduler/dashboard_metrics_tasks.py`)
   this feature was designed to follow (spec §5.4), except the call goes through the
   shared `InternalAPIClient` facade (`agent_kv_sweep`/`agent_kv_ttl_cleanup` methods on
   `workers/shared/api/internal_client.py`) rather than a second bespoke HTTP client.
   **Nothing calls these tasks on a schedule yet** — an operator must register both as
   periodic tasks via the same PG-scheduler mechanism the dashboard-metrics periodics
   use: a `PgPeriodicTask` row per task (`name`, `task_name` = the wire name above,
   `queue`, `cron_string`, `enabled=True`, `pg_owned=True` once ready to go live — see
   `backend/dashboard_metrics/migrations/0004_pg_periodic_tasks.py` for the exact row
   shape this mirrors) before relying on TTL cleanup or stuck-job recovery:
   - `agent_kv.sweep` → `POST /internal/v1/agent-kv/sweep/` — terminalizes `PENDING`
     jobs never dispatched within `AGENT_KV_SWEEP_GRACE_SECONDS` (default 1 hour)
     **and** `DISPATCHED`/`RUNNING` jobs stuck past `AGENT_KV_STUCK_JOB_GRACE_SECONDS`
     (default 6 hours) — two independent phases per call, response
     `{"swept": N, "timed_out": M, "released": N, "followers_dispatched": N,
     "rolled_up": N}`. Suggested cadence: every few minutes.
   - `agent_kv.ttl_cleanup` → `POST /internal/v1/agent-kv/ttl-cleanup/` — deletes
     staged input/result files past `expires_at`. Suggested cadence: hourly or daily
     (retention is measured in days).
   Both endpoints are idempotent, batch-capped at 500 rows per phase per call, and
   safe to call more often than needed.

   **Cloud mechanism — Kubernetes CronJobs, not the PG-scheduler.** The sweep and
   TTL-cleanup logic itself lives in `backend/agent_kv/maintenance.py::run_sweep`/
   `run_ttl_cleanup` — `SweepView`/`TTLCleanupView` above are now thin wrappers
   around it. Two Django management commands wrap the same functions —
   `python manage.py agent_kv_sweep` and `python manage.py agent_kv_ttl_cleanup`
   (`backend/agent_kv/management/commands/`) — each printing the JSON counts
   (`{"swept": N, "timed_out": M}` / `{"cleaned": N}`) and exiting 0. In the cloud
   deployment, a Kubernetes CronJob runs each command on the cadences above instead
   of registering a `PgPeriodicTask` row.

   **The CronJob is the only owner.** Migration `0004_pg_periodic_tasks` once also
   seeded two `PgPeriodicTask` rows for the same two tasks. `0007` deletes them and
   `0009` finishes the job; the paragraph below is why it takes two.

   The rows were seeded `pg_owned: False`, and `0007` scoped its delete to that flag
   so a self-hosted operator who had deliberately adopted them was not stranded. The
   premise was that only a human ever sets `pg_owned: True`. **It is not.** The cloud
   chart's `backend.pgScheduleMirror` hook runs `converge_pg_scheduler --periodics` on
   every install, upgrade *and* rollback; that calls `mirror_pg_periodic_tasks --adopt`
   with no names, which is `PgPeriodicTask.objects.all()`; and
   `templates/validate-pg-worker-fleet.yaml` refuses to render with the hook off, so
   it is not optional. Putting a row in `pg_periodic_task` on a chart-managed
   deployment *is* asking the PG scheduler to own it — which is the mechanism
   `dashboard_metrics` relies on, and the reason `0004` should never have used it for
   schedules the chart was already running as CronJobs.

   Deploying snapshot.415 to a dev namespace found both halves live: `agent_kv_sweep`
   at `pg_owned=t` with `last_run 11:00:02 / next_run 11:10` under the PG scheduler,
   alongside the CronJob's `*/15` tick — the `:30` collision the chart's offset comment
   says it avoids, and ttl-cleanup disagreeing with itself 24x (daily on the row,
   hourly on the CronJob). `0007`'s guard spares precisely the rows that are
   double-firing, so `0009` repeats the delete by name alone. It has to be a new
   migration: `0007` is recorded as applied wherever the problem exists, and Django
   never re-runs it.

   Note also that `pg_owned: False` is not a stable state on a chart-managed
   deployment — the next `helm upgrade` adopts the row again — so deleting the row is
   the only end state that holds. Only the CronJob side carries
   `concurrencyPolicy: Forbid` and a deadline.

   > **Self-hosted OSS: you must schedule these two yourself.** There is no CronJob
   > outside the cloud chart and no migration registers them any more. Run
   > `manage.py agent_kv_sweep` and `manage.py agent_kv_ttl_cleanup` from cron, a
   > systemd timer, or your own `PgPeriodicTask` rows with `pg_owned: True` — the
   > scheduler proxy tasks `agent_kv.sweep`/`agent_kv.ttl_cleanup` are still
   > registered and still work. `0009` cannot delete rows you create, because it is
   > already recorded as applied by the time you create them; and on an on-prem helm
   > install (`agentKvCronJobs.enabled: false`) the schedule-mirror hook adopting them
   > is exactly what you want, since nothing else fires them. Create them under your
   > own names if you would rather not share names with a retired migration.
   > Without them a stranded job holds its concurrency
   > slot until the 6 h Redis TTL, and `AGENT_KV_RESULT_TTL_DAYS` is advisory:
   > staged documents and results stay in the bucket indefinitely, which is a
   > retention failure, not just a disk-usage one.
   >
   > Note both extractors need a cloud engine plugin — `agentic_table` for `table`,
   > `agentic_kv` for `kv` — so a pure-OSS install cannot dispatch an Agent-KV job
   > at all, and has no stranded rows to reap until it ships one.

   **Chart keys (cloud repo)**: `backend.agentKvCronJobs` in
   `charts/unstract-platform/values.yaml` — `enabled: false` there (on-prem never runs
   it), flipped to `enabled: true` in `charts/cloud-deployment-values/cloud.values.yaml`.
   Its `jobs` list is the two commands above with concrete schedules:
   `{name: sweep, command: agent_kv_sweep, schedule: "*/15 * * * *"}` and
   `{name: ttl-cleanup, command: agent_kv_ttl_cleanup, schedule: "17 * * * *"}` — offset
   from sweep's :00/:15/:30/:45 ticks so the two CronJobs never contend on the same
   rows. Neither job needs the `agentKv` shared-config group (operator knobs only
   the executor reads — the group holds no credential at all; see item 5): sweep
   only needs `database`/`redis`,
   ttl-cleanup additionally needs `storage` for `AGENT_KV_FILE_STORAGE_CREDENTIALS`
   (see item 6 below) — both already on the `backend` deployment's config list.
5. **Env vars**: every `AGENT_KV_*` setting plus `AGENT_KV_FILE_STORAGE_CREDENTIALS` —
   see [§6](#12-environment-reference) and `docker/sample.env`.

   > **NO EXECUTOR-SIDE CREDENTIAL EXISTS ANY MORE, on either extractor.** Both
   > the `table` and the `kv` path resolve the caller's own platform adapters
   > from the request (see §3a): `llm`, `lite_llm` and `x2text`, each validated
   > against the Bearer key's organization. The six values this section used to
   > require — `AGENT_KV_LLM_PROVIDER`, `AGENT_KV_LITE_MODEL`,
   > `AGENT_KV_ADVANCED_MODEL`, `AGENT_KV_LLM_API_KEY`,
   > `AGENT_KV_LLMWHISPERER_API_KEY`, `AGENT_KV_LLMWHISPERER_BASE_URL` — have no
   > reader, are not declared in the chart, have no External Secrets mapping and
   > need no GCP Secret Manager entry. `AgentKVConfig.from_env()` requires
   > nothing at all. Do not set them; they are not "optional", they are gone.
   >
   > This replaces an arrangement in which every org's extractions ran on one
   > operator LLM key and one operator LLMWhisperer key, billed against an
   > `agent_kv:{provider}/{model}` sentinel rather than the caller's adapter.
   >
   > **Deploy order: cloud worker first, then the backend.** The two repos deploy
   > independently and nothing on the wire marks the capability. A new backend
   > against an *old* worker sends validated `adapters` in `executor_params` to a
   > worker that has no `ParamKeys.ADAPTERS`; it ignores the key and falls back
   > to env credentials. With the group no longer carrying any, that old worker
   > fails loudly with "Missing required Agent-KV env vars" — which is what a
   > half-finished rollout should look like, and is now the only thing it can do,
   > rather than something an operator had to arrange by leaving values unset. The
   > reverse order is safe by construction: the new worker hard-fails "Missing
   > required adapters" rather than falling back to env.
   >
   > Operator knobs are still read, independently of any credential:
   > `AGENT_KV_STORAGE_DIR_PREFIX` (which must match the backend's — the executor
   > derives the job's expected directory from it to enforce the tenant boundary
   > on the staged input) and `AGENT_KV_PARALLEL_PAGES` on both paths, plus
   > `AGENT_KV_MAX_TOKENS`, `AGENT_KV_MAX_JOB_TOKENS`,
   > `AGENT_KV_SANDBOX_CODEGEN_QUEUE` and `AGENT_KV_ENGINE_VERSION` on the `kv`
   > path.

   The executor-side vars
   (read by the cloud `agentic_kv` plugin, not by the backend settings in §13) are a
   separate chart group: `global.sharedConfigs.agentKv`
   (`charts/unstract-platform/values.yaml`, cloud repo). Every key in it is a
   non-secret operator knob, every one is optional with a code default, and
   `AGENT_KV_PARALLEL_PAGES` lives in the `storage` group instead (one value for
   both paths' readers). The group has no `global.externalSecrets.groups.agentKv`
   entry, so it ships inline in every mode — cloud and on-prem alike.

   **Rollout is one step: set `global.sharedConfigs.agentKv.enabled: true` in that
   environment's values file.** Nothing else, in no particular order. Dev
   namespaces get it from `dev.base.values.yaml`; `cloud.values.yaml` holds it
   `false`, so staging and production are the same one-line flip when wanted.

   It used to be three strict steps, and the warning that went with them is worth
   keeping in view because the blast radius has not changed: every executor fleet
   mounts this group with `envFrom: secretRef: <release>-agent-kv` and **no
   `optional: true`**, so no executor pod of any kind — not just Agent-KV ones —
   can start until that Secret exists. Enabling the group ahead of its contents
   left `workerPgExecutor` in `CreateContainerConfigError`: the whole fleet, every
   workflow execution. That is why the credentials were deleted rather than
   defaulted, and why `agentKv` was dropped from the External Secrets groups — an
   ExternalSecret pointing at a GCP secret that was never created never syncs, the
   Secret never appears, and that non-optional `secretRef` does the rest. With the
   group empty of credentials, enabling it renders an empty Secret, which
   satisfies the mount. Chart-side this is pinned by
   `unittests/agent_kv_wiring_test.yaml::AKV-K4`, which renders the group enabled
   with nothing set and asserts both that it does not fail and that none of the
   six retired names is present.
6. **Object storage**: `AGENT_KV_FILE_STORAGE_CREDENTIALS` must point at a real bucket
   in production (defaults to the same shared MinIO instance as workflow execution).
   Paths are prefix- and org-rooted
   (`{AGENT_KV_STORAGE_DIR_PREFIX}/{org_id}/{job_id}/input{ext}`, `.../result.json`) —
   no document bytes ever ride the message broker. Chart key:
   `global.sharedConfigs.storage.AGENT_KV_FILE_STORAGE_CREDENTIALS`
   (`charts/unstract-platform/values.yaml`, cloud repo) — derived from
   `fileStorageCredentials`/`MINIO_CREDS` unless set explicitly, the same fan-out
   pattern as its three siblings (`WORKFLOW_EXECUTION_`, `API_`,
   `HITL_FILES_FILE_STORAGE_CREDENTIALS`).
7. **`AGENT_KV_STORAGE_DIR_PREFIX` — must be set on the backend *and* the executor
   fleet, to the same value** (default `unstract/agent_kv`). The **first segment is the
   bucket** — s3fs/gcsfs read it that way — so it must be a bucket that already exists
   (the MinIO dev bootstrap creates `unstract`); a bucket-less prefix makes every submit
   fail `NoSuchBucket` and return a 500 with nothing billed. The executor reads the
   backend-staged `input_ref` and keys its OCR cache under the same root
   (`{prefix}/{org_id}/cache/…`), so a mismatch silently splits the cache and breaks
   result read-back. Unlike the executor-only group in item 5, this one has to reach
   **both** sides, so in the chart (cloud repo) it must be fanned out to the backend
   *and* to `workerExecutorV2`/`workerPgExecutor` from a single source of truth — never
   set independently per fleet, where the two can drift apart unnoticed.
8. **Feature flags — `calculations` and `structured_output`**: the cloud engine
   cannot execute these yet, so submit rejects them with a 400 until the flags are
   flipped. Both `AGENT_KV_CALCULATIONS_ENABLED` and
   `AGENT_KV_STRUCTURED_OUTPUT_ENABLED` default `false`; set either to `true` only
   once the executor side has shipped support for it.
9. **Executor time limit — the real baseline is 3,600s, not 7,200s.** The executor
   fleet (`workerExecutorV2`/`workerPgExecutor`) is not a `FILE_PROCESSING` worker —
   `WorkerConfig._get_worker_specific_timeout_defaults()`
   (`workers/shared/models/worker_models.py`) falls through to the "conservative
   defaults for other workers" branch for `WorkerType.EXECUTOR`: **1 hour / 3,600s**
   hard limit, 3,300s soft. The chart's bare `TASK_TIME_LIMIT: "3600"` ConfigMap key
   is inert — `get_celery_setting`'s 4-tier resolution (cmdline →
   `{WORKER_TYPE}_{SETTING}` → `CELERY_{SETTING}` → default) means only
   **`EXECUTOR_TASK_TIME_LIMIT`** (worker-specific) or `CELERY_TASK_TIME_LIMIT`
   (global) actually override it; see the comment on `workerExecutorV2`'s
   `terminationGracePeriodSeconds` in `charts/unstract-platform/values.yaml`, which
   already documents this ("Its ceiling is task_time_limit=3600s... note the chart's
   bare TASK_TIME_LIMIT is NOT read; only EXECUTOR_TASK_TIME_LIMIT / CELERY_*").
   At the 100-page cap (`AGENT_KV_MAX_PAGES`) with `extraction_mode="per-page"`,
   `parallel_pages=4`, and both QA and challenge enabled (the worst-case option
   combination), the arithmetic worked out in Task 9's report is: each of
   `key_extractor` → `kv_qa` → `kv_challenger` fans 100 pages across 4 workers (25
   sequential rounds), each round up to ~99s if its slowest call needs a *full* retry
   backoff (`SDKLLMClient`'s `_DEFAULT_MAX_RETRIES=8`) — 25 × 99s = 2,475s per stage,
   3 stages sequential = **7,425s**, a gap of **3,825s (over 2x)** against the real
   3,600s baseline, not the 225s a 7,200s baseline would suggest. That 7,425s figure
   assumes every single call across all 300 (100 pages × 3 stages) hits the full
   8-retry backoff, which is not realistic — a real call is ~10-30s, so a full run at
   the page cap is closer to **~2,000-2,500s** in practice; the 7,425s number is a
   theoretical ceiling for capacity planning, not an expected duration.
   **Recommendation: do not raise the fleet-wide time limit preemptively.**
   `EXECUTOR_TASK_TIME_LIMIT` is fleet-wide — every executor task (every plugin, not
   just Agent-KV) inherits it, and it's coupled to `workerPgExecutor`'s PG-visibility
   lease/`vt` and `terminationGracePeriodSeconds` (raising one without the others
   reintroduces the mid-flight-SIGKILL/silent-redelivery risk `UN-3964`'s comment on
   `workerExecutorV2` already guards against). Measure real per-page timings from the
   Task 13 integration run first, then either raise `EXECUTOR_TASK_TIME_LIMIT` (and
   `terminationGracePeriodSeconds`/the PG lease together, not alone) or lower
   `AGENT_KV_MAX_PAGES` for deployments that see per-page-heavy, near-cap documents in
   practice.

   **What actually happens at each limit.** At the **soft** limit (3,300s) Celery raises
   `SoftTimeLimitExceeded` into the task; the executor catches it, sets a run-level stop
   signal that makes every in-flight LLM retry loop abort at its next backoff instead of
   sleeping through the remaining ladder (up to ~30s per attempt × 8 attempts), flushes
   the usage records accrued so far, and finalizes the job `failed` with the user-safe
   error `"timed out"`. At the **hard** limit (3,600s) the worker is SIGKILLed: usage
   records still held in memory are lost, so that run's LLM spend goes **unmetered**
   (page usage, posted per-OCR-call, is unaffected). That gap is the reason the soft
   limit now stops retries promptly — it is what keeps a slow run from crossing into the
   hard kill.
10. **Testing lanes — Docker-free unit gate, Docker-required integration lane.** The
    cloud rig's `unit-agentic-kv` group (`tests/groups.cloud.yaml`, cloud repo) runs the
    executor plugin's own test suite in an isolated venv with no `requires_services` —
    no Docker needed, and it's what `tox -e unit` (CI's unit-tier matrix leg) runs. The
    integration tier is the one that needs Docker: it authenticates to the container
    registry and boots a mock Auth0 sidecar (`.github/workflows/ci-test.yaml`, cloud
    repo) for the cross-service suites. A local `unit-agentic-kv` run needs neither
    Docker nor the platform stack up.

    **A real-key Agent-KV e2e run cannot go through `tests.rig run`.** Whenever a
    selected group needs the platform, the rig sets `UNSTRACT_LLM_MOCK_RESPONSE`
    to `MOCK_LLM_OK` (`tests/rig/cli.py`) — and an exported *empty* value counts as
    unset, so there is no way to opt out from inside the rig; the lane then exercises
    the mock, not a provider. To run it against real LLMWhisperer/LLM keys, boot the
    stack first (`python -m tests.rig platform up`, or `docker compose` with
    `tests/compose/docker-compose.test.yaml`) and then invoke pytest directly with
    `UNSTRACT_BACKEND_URL`, `AGENT_KV_E2E=1` and the `AGENT_KV_*` keys exported:
    `AGENT_KV_E2E=1 UNSTRACT_BACKEND_URL=http://localhost:8000 pytest tests/e2e/agent_kv`.

    Every scenario whose submit must be ACCEPTED also needs the three adapter
    ids exported — `AGENT_KV_E2E_LLM_ADAPTER`, `AGENT_KV_E2E_LITE_LLM_ADAPTER`,
    `AGENT_KV_E2E_X2TEXT_ADAPTER` — since `table` submits name the caller's own
    platform adapters (§3a) and the API validates each against the Bearer key's
    organization. Create them once in the target org (an LLM adapter, a cheaper
    LLM adapter, and an LLMWhisperer X2TEXT adapter). Without them those
    scenarios skip rather than fail.

    Two scenarios are operator-gated on top of that: the bad-credential
    scenario (`AGENT_KV_E2E_BAD_LLM_ADAPTER`, the id of an LLM adapter
    deliberately carrying an invalid provider credential — see the test module
    docstring; it replaces the removed `AGENT_KV_E2E_BAD_KEY_JOB`, which this
    path no longer reads) and the
    completion-webhook scenario, which needs
    `AGENT_KV_WEBHOOK_INSECURE_ALLOW_HTTP_PRIVATE=1` set BOTH on the
    ide-callback worker (it waives the webhook SSRF guards — https scheme +
    public host — for test/dev stacks only; never set it in production) and in
    the pytest process env; the receiver is reached via
    `host.docker.internal` (the compose host-gateway mapping). The lane also
    covers sync-wait submits (`timeout` → 200 with the inline result) and an
    `.xlsx` document (`fixtures/invoice.xlsx`, the no-pre-OCR-page-count path).
11. **Sandbox worker — calculations codegen fleet. APPLICABLE FROM THIS
    RELEASE.** `calculations` belongs to the `kv` extractor, and `kv` is now in
    `EXTRACTOR_ROUTES` with an options serializer that accepts the field — so a
    job *can* reach the sandbox, and this release ships the fleet
    (`docker/docker-compose.yaml`, `workers/sandbox/`).

    Two gates stand between that and a live calculation job, and both must be
    open: `AGENT_KV_KV_EXTRACTOR_ENABLED` (whether this deployment accepts `kv`
    at all) and `AGENT_KV_CALCULATIONS_ENABLED` (whether a `kv` job may ask for
    codegen). Both default false.

    An earlier revision of this item read "NOT APPLICABLE TO THIS RELEASE; do
    not action this item", on the premise that `EXTRACTOR_ROUTES` accepted only
    `table`. That premise is gone. An operator who followed it and then set
    `AGENT_KV_CALCULATIONS_ENABLED=true` would get exactly the failure the
    strict-order paragraph below warns about.

    The optional `calculations` field
    invokes out-of-process codegen and execution in a dedicated sandbox worker fleet
    consuming the `sandbox_codegen` queue **on the PG transport** — not Celery.
    The shipped service runs `pg-queue-consumer` with
    `WORKER_PG_QUEUE_CONSUMER_WORKER_TYPE=sandbox` and
    `WORKER_PG_QUEUE_CONSUMER_QUEUE=sandbox_codegen`; UN-4046 retired the broker
    as a task transport, so a broker-only consumer provisioned from an earlier
    reading of this line accepts work and drains none, silently.
    **Deployment order is strict:**
    deploy the sandbox worker (Deployment healthy, actively consuming tasks from
    `sandbox_codegen`) **before** flipping `AGENT_KV_CALCULATIONS_ENABLED=true`.
    With the flag on but the sandbox down, calculation jobs fail user-safely at the
    RPC timeout (they do not hang past it); however, **never leave the flag on
    without a healthy sandbox fleet**, as all jobs with `calculations` will eventually
    exceed their timeouts and return failures to callers.

    **Security posture:** The sandbox pod carries no LLM, OCR or storage secret, and
    not the platform `ENCRYPTION_KEY`, and runs with default-deny egress — it only
    executes generated calculation code against the extracted record in-memory. The
    **deny-all-egress** half is the Kubernetes/chart deployment guarantee.
    **The pod is NOT secret-free**: `workerPgSandbox.additionalConfigs` is
    `[database]`, so it necessarily mounts `DB_HOST/DB_USER/DB_PASSWORD/DB_NAME` —
    on the PG transport the queue IS Postgres. An earlier revision called the whole
    posture a guarantee; R12 in `docs/agent-kv-architecture.md` is the authority. The reference `docker-compose.yaml`
    included here is a best-effort dev mirror only, not that guarantee: its
    `worker-sandbox` service shares the same full worker env-file (`workers/.env`) as
    every other worker for operational simplicity, so on that stack the untrusted-code
    boundary is the runner's per-subprocess env scrub (spec §6.3 layer 2), not full
    pod-level secret isolation — don't run untrusted `calculations` against secrets you
    care about on docker-compose. User-supplied `calculations` expressions are
    validated through an AST gate (layer 1 of a 5-layer defense-in-depth model) at
    submit time before ever reaching the sandbox, and further constrained (parsing,
    type-checking, capability allowlist) at execution time. The AST gate is a
    **best-effort** layer-1 control — a fail-closed denylist that closes the cheap,
    demonstrated bypasses and raises the cost of the rest, not a provably airtight
    sandbox by itself. The *enforced* containment is layers 2–5: the runner's
    env-scrub + rlimits (layer 2) and the pod's non-root/read-only-rootfs/
    deny-all-egress posture (layers 3–5), with `runtimeClass: gvisor` as the
    deferred syscall-sandbox mitigation (see the accepted v1 residual below). Do not
    treat an AST-gate pass alone as proof generated code is safe.

    **This list no longer says "no-secrets" or "per-job isolation".** Both were in
    an earlier revision of this item and both are false — see R12 in
    `docs/agent-kv-architecture.md`, which establishes them by execution.

    **Accepted v1 residual (in-pod file reads):** because generated code
    legitimately needs the `open()` builtin for its input and output files, untrusted
    calculation code can read a world-readable file inside its own sandbox pod and
    return the contents to the submitter. The import allowlist is exactly `{json, math,
    statistics, decimal, datetime, re, collections, itertools, functools, sys}` —
    `pathlib`, `os`, `io`, `socket` and `urllib` are all outside it.

    **Read R12 in `docs/agent-kv-architecture.md` before signing this item off.**
    It is the authority for this residual, and it corrects four claims an earlier
    revision of this paragraph made. The first and fourth are false by execution;
    the second and third are false against the chart manifests. They are named
    here so nobody restores them from an older copy:

    - *"a single read of a known path, not an exfiltration path"* — `open()` needs
      no import, so the allowlist does not bound which paths it reads.
    - *"no secrets in the pod"* — `workerPgSandbox.additionalConfigs` is
      `[database]`, because on the PG transport the queue **is** Postgres, so the
      pod necessarily mounts `DB_HOST/DB_USER/DB_PASSWORD/DB_NAME`. **Only the
      unqualified claim is false.** The parenthetical the old text carried —
      "not even the platform `ENCRYPTION_KEY`" — is TRUE and R12 affirms it: no
      *platform* secrets, and specifically not the master `ENCRYPTION_KEY`. Do
      not read this bullet as licence to mount it.
    - *"per-job isolation"* — there is none. The child runs as the **same UID** as
      the worker, and the fleet runs `CONCURRENCY 2` sharing one PID namespace and
      one `/tmp`, so co-resident lanes are two jobs of possibly different tenants
      with no boundary between them. (`CONCURRENCY 2` is
      `workerPgSandbox.env.WORKER_PG_QUEUE_CONSUMER_CONCURRENCY` on the chart
      branch, unstract-cloud#1816 — a forward reference; the compose stacks here
      pin 1.)
    - *"the worst case is disclosure of a non-sensitive container file"* — the true
      worst case is **credential disclosure plus database reach beyond the job's own
      input**.

    What does contain it is narrower than that list claimed: read-only rootfs,
    non-root, a per-job tempdir, default-deny egress *except* Postgres and DNS, and
    results returned only to the submitting key. **Default-deny egress is
    load-bearing and must not be relaxed**; "no secrets" must not be cited as an
    invariant for this pod until the credential is actually removed from it. The
    deferred hardening for this is a
    `runtimeClass: gvisor` sandbox, together with a distinct UID per child, which is
    what would actually close the two residuals above.

12. **The public path moved — and an existing `.env` keeps the old one.
    APPLICABLE FROM THIS RELEASE.** `AGENT_KV_PATH_PREFIX` now defaults to
    `api/v1/agentic-extract`, so every endpoint moves from
    `/api/v1/agent-kv/...` to `/api/v1/agentic-extract/...` — submit, status,
    result, cancel and delete alike. It was `api/v1/agent-kv` in every release
    before the one carrying this change. There is **no alias**: the old path
    stops being served, and every caller has to change its URL.

    > **Deploy order:** nothing. The new prefix is still under `api/v1`, so the
    > LB/ingress rule every deployment already has routes it, and the chart
    > deliberately leaves `AGENT_KV_PATH_PREFIX` unset so it takes this default
    > (`charts/unstract-platform/unittests/agent_kv_ingress_test.yaml`, `AKV-I5`).
    > No ingress entry to add, no restart ordering.

    **What a caller left on the old path sees, and why it misleads.** Not a 404.
    `/api/v1/agent-kv/...` is still routed to Django, but the old prefix is no
    longer in `WHITELISTED_PATHS`, so `CustomAuthMiddleware` runs before URL
    resolution, takes its `Authorization: Bearer` branch, and tries the
    `AgentKVKey` as a *Platform* API key. The caller gets
    **`401 {"message": "Invalid or inactive API key"}`** — their credential
    blamed for a stale URL. On this side it logs
    `Platform key rejected (unknown or inactive key) … path /api/v1/agent-kv/…`,
    which is the line reserved for credential traversal. **If you see that 401
    or that log line after this release, grep the path before touching any
    key.** It is also how you count who was still on the old URL.

    **Who has to do something, and who does not.** The question is whether the
    deployment carries the Agent-KV capability marker
    (`backend/plugins/agent_kv/__init__.py`, item 1 above), because without it
    every submit 501s whichever prefix is configured:

    | Deployment | Action |
    |---|---|
    | **OSS-only compose** (`./run-platform.sh`, no marker) | None. It 501s on either prefix. |
    | **Compose carrying the marker** — `copy_cloud_deps.py` copies it into an OSS checkout, and item 1 presents installing it as a supported step | **Set `AGENT_KV_PATH_PREFIX=api/v1/agentic-extract` in `backend/.env`.** See below. |
    | **Cloud and enterprise on-prem** (Helm) | None, unless a values copy pins the key. The chart leaves it unset, so an untouched copy takes the new default. |

    **Why the marker-bearing compose case needs a manual edit.**
    `backend/sample.env` ships this key as an active assignment, so a
    deployment set up the documented way has a value in `backend/.env` — and
    `./run-platform.sh --update` (and `--only-env`) **preserves it**:
    `docker/scripts/merge_env.py` keeps the existing value for any key outside
    `PREFERRED_BASE_ENV_KEYS`, and re-appends it under `# Additional envs` even
    if the sample drops the line. So the upgrade leaves that deployment serving
    `/api/v1/agent-kv/` while these docs show the new path. Edit
    **`backend/.env`** — not `docker/.env`, which no service reads.

    **Rollback is config-only, and symmetric.** Set
    `AGENT_KV_PATH_PREFIX=api/v1/agent-kv` and restart the backend: the mount,
    the auth whitelist and the `status_url` in every submit response all derive
    from this one setting, so they move together. No code deploy, no migration.
    What it is not is free — every caller who already moved to the new path
    then gets the identical `401 Invalid or inactive API key`, in the other
    direction, until they move back.

    > **On the release note.** There IS one:
    > `docker/scripts/release-notes/release_notes.json`, keyed `v0.205.0`, which
    > `./run-platform.sh --update` prints. That channel matters here because its
    > audience is not only OSS-only stacks — a checkout with
    > `copy_cloud_deps.py` applied carries the capability marker, so it both
    > reads that file and serves this API.
    >
    > The key is the next **community** release (`vX.Y.Z` — a different series
    > from the enterprise `ee-v*` line), computed from *Create Release*'s own
    > `auto` rule rather than guessed. Its ACTION is "delete the
    > `AGENT_KV_PATH_PREFIX` line", which is correct whether or not the reader's
    > build has the rename yet, and it carries a no-auth `curl` that tells them
    > which prefix their build actually serves. **Whoever cuts the release should
    > confirm the rename is in `v0.205.0`** and move the key if it landed later;
    > `docker/scripts/release-notes/README.md` explains why a mis-keyed note
    > fails asymmetrically.

## 12. Environment reference

All `AGENT_KV_*` settings (`backend/backend/settings/base.py`), each `os.environ.get`
with the default shown:

| Variable | Default | Meaning |
|---|---|---|
| `AGENT_KV_PATH_PREFIX` | `api/v1/agentic-extract` | Public URL prefix, under the platform API prefix (whitelisted past tenant middleware). Pinned in an existing `.env`, it wins over this default — see §11. |
| `AGENT_KV_MAX_FILE_SIZE_MB` | `50` | Submit-time file size cap. |
| `AGENT_KV_ABANDONED_SLOT_GRACE_SECONDS` | `3600` | How long after CANCELLATION a cancelled job's executor is presumed dead, so the sweep's phase 3 may release the concurrency slot it still holds. Must stay **below** `rate_limiter.SLOT_TTL_SECONDS` (6 h) or the window is empty and the phase silently releases nothing. |
| `AGENT_KV_MAX_PAGES` | `100` | Pre-OCR cap on the pages of the DOCUMENT for PDFs — checked against `pages_total`, **not** against the `page_start`/`page_end` range (§6.1), because the whole file is OCR'd and billed whatever the range. The cloud worker refuses on the same quantity. Excel has no pre-OCR page concept, so it takes the engine's post-OCR virtual-page cap instead; images are not accepted. |
| `AGENT_KV_MAX_CALCULATIONS_BYTES` | `20000` | Byte cap on the optional `calculations` field. |
| `AGENT_KV_MAX_CUSTOM_DATA_BYTES` | `20000` | Byte cap on the submit `custom_data` object. It is stored on the job row, echoed in every status and result response for a job that sent it, and substituted into billed prompt text, so it is capped for three separate reasons. The cap is re-checked on the RESOLVED text, because substitution can expand a within-cap template by the whole allowance per placeholder. |
| `AGENT_KV_HIGHLIGHT_ENABLED` | `false` | Gates `enable_highlight` on both extractors and `enable_word_confidence` on `kv`, which is the only extractor that accepts it (`table` refuses the field outright — see §3); a submit asking for a gated option while off is a 400. Off ships the previous behaviour exactly: no highlight block in the result. Neither extractor pays an OCR or LLM call for these options in either state — both already request the OCR line metadata — so the gate exists to hold the result shape stable, not to hold spend down. |
| `AGENT_KV_HITL_ENABLED` | `false` | Gates `hitl_queue_name` and `hitl_rules`. Off refuses both at submit rather than accepting them and never pushing. |
| `AGENT_KV_MAX_HITL_RULES_BYTES` | `20000` | Byte cap on the submit `hitl_rules` object. Stored on the job row for the life of the job, and the decision text derived from it is stored and echoed too. |
| `AGENT_KV_MAX_SCHEMA_BYTES` | `262144` | Byte cap on the raw `keys` JSON document (256 KiB). |
| `AGENT_KV_RESULT_TTL_DAYS` | `7` | Result retention window (and a cancelled job's input, which rides the same TTL — a completed/failed job's input is deleted immediately at finalize instead), stamped at submit time (see [§6](#9-retention-and-ttl)). |
| `AGENT_KV_MAX_TIMEOUT_SECONDS` | `300` | Upper bound on the submit `timeout` (synchronous-wait) field. |
| `AGENT_KV_CONCURRENT_LIMIT` | `5` | Per-organization concurrent in-flight job cap (own Redis namespace). Fails **closed** (429) when Redis is unreachable — see `AGENT_KV_LIMITER_FAIL_OPEN`. Counted per extractor run, so a job running both extractors (§3f) takes two. |
| `AGENT_KV_KEY_RATE_LIMIT_PER_MINUTE` | `60` | Per-key request rate limit (submit + validate). Fails **closed** (429) when Redis is unreachable — see `AGENT_KV_LIMITER_FAIL_OPEN`. |
| `AGENT_KV_LIMITER_FAIL_OPEN` | `false` | What both limiters above do when Redis is unreachable. Default `false` = fail **closed**: the request is refused with a 429. Set `true` to restore the old fail-open behaviour, where an unreachable Redis removed the concurrency ceiling **and** the per-key rate ceiling at once while the API went on accepting billable work — a state that cannot be observed from the outside. A 429 is recoverable by the caller; an unbounded fan-out is not. |
| `AGENT_KV_SWEEP_GRACE_SECONDS` | `3600` | Age (from `created_at`) before a never-dispatched `PENDING` job is eligible for the sweep. |
| `AGENT_KV_STUCK_JOB_GRACE_SECONDS` | `21600` | Age (from `dispatched_at`) before a `DISPATCHED`/`RUNNING` job is eligible for the sweep's stuck-job phase — force-failed as `"Job timed out"` (6 hours). |
| `AGENT_KV_CALCULATIONS_ENABLED` | `false` | Gates the submit `calculations` field; the engine cannot execute it yet, so submit 400s while this is off. |
| `AGENT_KV_STRUCTURED_OUTPUT_ENABLED` | `false` | Gates the submit `structured_output` field; the engine cannot execute it yet, so submit 400s while this is off. |
| `AGENT_KV_KV_EXTRACTOR_ENABLED` | `false` | Whether this deployment accepts `kv` submits at all. Set `true` only where the executor fleet drains `celery_executor_agentic_kv`; otherwise a `kv` submit 400s with `extractor 'kv' is not enabled on this deployment`. See §11 item 11. |
| `AGENT_KV_STORAGE_DIR_PREFIX` | `unstract/agent_kv` | Bucket-rooted object-store root for staged inputs/results (`{prefix}/{org_id}/{job_id}/…`), mirroring `WORKFLOW_EXECUTION_DIR_PREFIX`/`API_EXECUTION_DIR_PREFIX`. The **first segment is the bucket** and must already exist. The cloud executor reads the same variable and keys its OCR cache under `{prefix}/{org_id}/cache/…`, so both fleets must agree. Trailing `/` is stripped. |
| `AGENT_KV_FILE_STORAGE_CREDENTIALS` | *(none — must be set)* | JSON credentials for the `AGENT_KV` `FileStorageType` (`unstract/filesystem`), same shape as `WORKFLOW_EXECUTION_FILE_STORAGE_CREDENTIALS`: `{"provider": "minio", "credentials": {"endpoint_url": "...", "key": "...", "secret": "..."}}`. |

`AGENT_KV_FILE_STORAGE_CREDENTIALS` is looked up via
`FILE_STORAGE_CREDENTIALS_TO_ENV_NAME_MAPPING[FileStorageType.AGENT_KV]`
(`unstract/filesystem/src/unstract/filesystem/file_storage_config.py`) and is required
for `stage_input`/`write_result`/`read_result`/`delete_job_files`/`delete_input`
(`backend/agent_kv/storage.py`) to have anywhere to write to.
