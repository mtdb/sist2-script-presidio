# sist2-script-presidio
## Implementation specification and execution plan for Codex

**Status:** proposed implementation contract, not existing software  
**Target:** Linux, single-user/local-first sist2 deployment, SQLite search backend  
**Deliverable:** implementation in this repository's existing Python package, installable through sist2-admin and runnable manually  
**Scope:** v0.1 — document-level discovery of personally identifiable information (PII), including text extracted from images by sist2 OCR

---

## 1. Mission and instructions to the coding agent

Build a small, maintainable sist2 extension named `sist2-script-presidio`. It must analyze the text already extracted into a sist2 scan index using Presidio Analyzer, then add hierarchical, filterable PII category tags to the indexed documents. It must work alongside the existing CLIP, SBERT and Whisper user scripts without modifying sist2 core or requiring a new search engine, UI, API server or database service.

Treat this specification as requirements, not proof that every proposed API or deployment detail exists. Inspect the actual upstream versions before implementation. Prefer small, reviewable changes, tests and a working end-to-end vertical slice over speculative abstractions. Do not stop at scaffolding or mocks. If a requirement is blocked by an upstream limitation, demonstrate it with a minimal reproduction, document the limitation and implement the smallest safe workaround; do not silently weaken the contract.

Work only on an isolated repository and disposable synthetic indexes. Do not scan the user's home directory, use real personal documents, modify a production index, publish code or install system-wide dependencies without explicit approval. Network access for fetching pinned dependencies/models during setup is acceptable when available; inference must operate offline.

### Repository constraints

This specification lives in an existing `uv`-managed project; implementation must extend its current architecture rather than replace it:

- Keep importable code under `src/sist2_script_presidio/` and tests under `tests/`. Do not create a parallel top-level `sist2_presidio/` package.
- `pyproject.toml` is the source of project metadata and dependency declarations; use `uv.lock` for reproducible resolution. Do not add separate `requirements*.txt` files unless a verified sist2-admin installation contract requires them, and if so generate/document them from the canonical project dependencies.
- The current project requires Python `>=3.13`, uses `uv_build`, Ruff, strict mypy, and pytest. Before pinning runtime dependencies, verify that the selected sist2-admin execution environment supports Python 3.13. If it does not, propose a deliberate compatibility change to `requires-python` and the supported matrix rather than silently targeting a different interpreter.
- Follow `AGENTS.md`: typed, focused changes; tests for behavior changes; no suppressed checks or undocumented broad exception handling; update docs for public behavior; run `./scripts/quality.sh --fast` after substantial edits. Before feature completion, use a feature branch, commit without bypassing hooks, and run `./scripts/quality.sh --full --base main` (or the repository default branch).
- The fast gate runs Ruff lint/format, strict mypy, and pytest. The full gate also runs deterministic RepoWise health, security, and documentation-drift checks. Do not use model-backed RepoWise commands as quality gates. The exact commands in `AGENTS.md` and `README.md` take precedence over generic tooling suggestions below.

The repository currently contains only the package scaffold and a minimal test; proposed modules, launchers, dependencies, fixtures, and compatibility documentation are future additions, not existing interfaces.

## 2. Product requirements

### Must have (v0.1)

- Analyze the text of every eligible indexed document, regardless of MIME type. This includes native PDFs, office documents, plain text, source files, OCR images, scanned PDFs and archive members when sist2 has extracted text.
- Detect configured English and Spanish PII types using local Presidio models and recognizers. Support mixed-language documents without relying on a single language guess.
- Add document-level PII tags in sist2's existing tagging system. Users must be able to filter by overall PII presence and individual category in the existing web UI.
- Reuse `json_data["content"]`; do not repeat OCR or open original files in the MVP.
- Support incremental runs, configuration/model invalidation, retry after errors, forced reanalysis and safe interrupted-run recovery.
- Replace only plugin-owned tags, including removal of obsolete findings. Preserve manual tags, CLIP tags, other plugins' metadata, embeddings, original content, file size and modification time.
- Support CLI invocation, sist2-admin lifecycle, aggregate progress, privacy-safe diagnostics, and deterministic output.
- No document text or matched personal values in plugin logs, cache, reports, tags or external services.

### Non-goals

No anonymization/redaction, image bounding boxes, face recognition, visual passport classification, new OCR engine, secrets scanning, independent daemon, frontend, RAG, compliance certification, multi-user ACL system or Elasticsearch support guarantee in v0.1. No claim that a document without tags is free of PII. Optional enhancements are listed in section 15.

## 3. Upstream discovery — mandatory first milestone

Review these sources at their actual pinned revisions (record commit hashes/releases in `docs/compatibility.md`):

- sist2: https://github.com/sist2app/sist2
- Scripting contract: https://github.com/sist2app/sist2/blob/master/docs/scripting.md
- CLI and backend: https://github.com/sist2app/sist2/blob/master/docs/USAGE.md
- Reference scripts: https://github.com/sist2app/sist2-script-clip and https://github.com/sist2app/sist2-script-sbert and https://github.com/sist2app/sist2-script-whisper
- Python adapter: https://github.com/sist2app/sist2-python
- Adapter source: https://sist2-python.readthedocs.io/en/latest/_modules/sist2.html
- Tagging example: https://sist2-python.readthedocs.io/en/latest/examples.html
- Presidio: https://github.com/microsoft/presidio (follow the official repository redirect if applicable)
- Presidio Analyzer: https://microsoft.github.io/presidio/analyzer/
- Recognizer list: https://microsoft.github.io/presidio/supported_entities/
- Installation: https://microsoft.github.io/presidio/installation/

Documentation inspected on 2026-11-29 indicates that modern sist2 user scripts operate on the scan-index file independently of the search backend. The reference Python implementation exposes document iteration, JSON metadata updates, a key/value state store, tag-table synchronization, commits and admin progress reporting. The current CLIP script uses a reserved tag prefix, colored tags and `setup.sh`/`run.sh` entry points. These are useful patterns, not a guarantee of compatibility with every release.

Pin one recent, actually available sist2 release (prefer 4.1+ for coexistence with SBERT), a compatible sist2-python revision, and compatible Presidio/spaCy/model versions in the project's `pyproject.toml`/`uv.lock`. Verify compatibility with the repository's current Python `>=3.13` requirement and the selected admin runtime before settling pins. Determine the minimum supported Python version from the tested runtime matrix, not assumptions; any change to the declared range must be reflected in project metadata and CI/quality documentation.

Inspect the following before writing production code:

1. Admin script import/setup, working directory, positional index argument, environment, argument forwarding, lifecycle order, scheduling, failure semantics and progress format.
2. Scan index schema, `content` and `tag` fields, version counters, document identity across incremental scans/deletions/rebuilds, and whether tags are carried forward after a file changes.
3. Tag color syntax and hierarchy; whether parent tags are implicit in the UI, and how manual tags are merged or persisted.
4. Whether modifying a document without advancing the scanner version is visible to `sqlite-index` on a subsequent incremental refresh. Test tags added AND removed, including force/config changes on an unchanged scan index. If needed, use documented full `sqlite-index --rebuild` or the equivalent admin option; do not fake scanner versions.
5. Whether OCR text is stored in `content` for supported image/PDF types, and how scanner truncation affects it. The documented default `--content-size` is 32768 bytes; verify behavior for each relevant extractor.
6. Which recognizers are actually enabled for `es` and `en` in the pinned Presidio release; supported entities alone do not imply default activation. Verify country-specific recognizer activation and phone regions.
7. Whether the state table is preserved on incremental scans, and how the Python adapter closes/rolls back transactions. Identify its constructor's possible schema writes before designing dry-run behavior.

**Exit gate:** create a genuine small sist2 index with synthetic text; add a test tag through the supported API; sync/commit; build the SQLite search index; demonstrate that the tag is filterable and that removing it is visible. Record exact commands and results. If admin itself cannot be executed in the environment, state that limitation and do not claim admin integration has been verified.

## 4. Architecture and ownership boundaries

```text
User files (read-only to plugin)
        |
        v
sist2 scan + parsers + optional Tesseract OCR
        |
        v
Scan index (.sist2 SQLite file)
        |
        +--> existing CLIP / Whisper / SBERT scripts
        |
        +--> sist2-script-presidio
               |-- CLI / configuration
               |-- sist2 adapter
               |-- incremental state + transaction handling
               |-- bounded text chunker
               |-- local Presidio Analyzer (en/es)
               |-- entity-to-tag mapping
               +-- privacy-safe progress and statistics
        |
        v
sist2 sqlite-index (rebuild if required)
        |
        v
sist2 web / existing tag filters
```

The plugin is a batch enrichment script, not a continuously running service. Sist2-admin or an external systemd timer owns scheduling. Run scan, upstream enrichment scripts, Presidio and search-index refresh serially per scan index. In particular, if Whisper adds text, run it before Presidio. Never run concurrent mutating scripts against the same scan-index file. CLIP may be before or after Presidio, provided the scripts are serialized and each preserves the other's tags.

Use in-process `presidio-analyzer` with spaCy; no HTTP microservice, no LLM, no GPU requirement. Use `sist2-python` as the default adapter. Raw SQL is a last resort only for a proven gap, isolated behind the adapter, parameterized, schema-checked and covered by integration tests. Avoid modifying upstream schema except through documented extension facilities. No direct edits to the separate search index.

## 5. Suggested repository layout

```text
repository root/
  README.md
  LICENSE                         # Proposed MIT; verify dependency/borrowed-code licenses
  pyproject.toml                  # Existing canonical metadata/dependencies
  uv.lock                         # Existing reproducible dependency lock
  setup.sh
  run.sh
  src/sist2_script_presidio/
    __init__.py                   # Existing package; extend it
    cli.py
    config.py
    adapter.py
    analyzer.py
    chunking.py
    tagging.py
    state.py
    pipeline.py
    progress.py
  config.example.yaml
  tests/
    ...                           # Existing tests; add focused modules/fixtures as needed
  docs/
    compatibility.md
    privacy.md
    operations.md
  .github/workflows/ci.yml
  .gitignore
```

Keep the package small; combine modules if separation is not useful. Use type annotations, standard logging with safe messages, pytest and the configured Ruff/mypy checks. Declare dependencies through `pyproject.toml` and update `uv.lock` with `uv`; do not introduce a second dependency-management workflow. Use argparse or Typer (the latter matches the reference scripts); do not create a framework. Keep shell launchers executable and quote all paths/arguments. Resolve script-relative paths so invocation from another working directory works.

## 6. Configuration and command-line contract

Proposed v0.1 YAML defaults (validate and document every field; use safe YAML loading):

```yaml
schema_version: 1
languages: [es, en]
nlp:
  models:
    es: es_core_news_md
    en: en_core_web_sm
  device: cpu
analysis:
  entities:
    - PERSON
    - EMAIL_ADDRESS
    - PHONE_NUMBER
    - IBAN_CODE
    - CREDIT_CARD
    - ES_NIF
    - ES_NIE
    - ES_PASSPORT
  score_threshold: 0.60
  entity_thresholds:
    PERSON: 0.80
    ES_PASSPORT: 0.70
  phone_regions: [ES, US, GB]
  chunk_chars: 12000
  overlap_chars: 512
  max_document_chars: 0          # 0 = no additional plugin-side cap
  include_filename: false
tags:
  color: '#dc2626'
processing:
  commit_batch_size: 32
  busy_timeout_ms: 5000
  max_error_count: 50
```

Thresholds and chunk sizes are initial engineering defaults, not calibrated accuracy guarantees. Validate unknown keys, ranges, nonempty languages/entities, model mapping, `0 <= overlap < chunk_chars`, allowed color and positive batch size. Fail fast for unsupported entities/models or invalid config, before mutating documents. An optional entity may be unavailable in one language but must have an active recognizer in at least one configured language. Spanish identifiers must run under a Spanish recognizer even when the surrounding content is English. Validate actual phone-region behavior. `PERSON` is noisy; users can remove it from the allowlist. `DATE_TIME`, `LOCATION`, `IP_ADDRESS` and URLs are opt-in because they can generate excessive tags. No universal date-of-birth classification in v0.1.

Expose the following proposed CLI (positional index path must match the upstream admin contract):

```bash
./setup.sh
./run.sh /path/to/documents.sist2
./run.sh /path/to/documents.sist2 --config /path/to/config.yaml
./run.sh /path/to/documents.sist2 --force
./run.sh /path/to/documents.sist2 --dry-run
./run.sh /path/to/documents.sist2 --stats
./run.sh /path/to/documents.sist2 --help
```

`--force` bypasses analysis cache, not tag ownership protections. `--dry-run` analyzes and reports aggregate prospective changes without altering the source index, persistent state or tags. If the wrapper opens writable connections or creates its KV table, use a securely permissioned disposable SQLite backup (not a plain file copy of a live WAL database) or a verified read-only adapter; preferably the latter to avoid copying sensitive text. `--stats` means include aggregate counters in the final summary, never matching text or filenames. Keep config precedence explicit: defaults < YAML < any documented CLI overrides. Return 0 for a completed run (including explicit no-text skips), 1 for processing failures/partial results and 2 for invalid invocation/configuration/unsupported runtime. Align signal exit behavior with the shell/admin conventions and document it.

## 7. Presidio analyzer implementation

1. Initialize a single local NLP engine and AnalyzerEngine per run, using installed spaCy models and the configured languages. Use the pinned release's real `NlpEngineProvider` / registry interface, verified by tests. Disable decision tracing and any document-content logging.
2. Explicitly enable required recognizers. The upstream supported-entities list includes `ES_NIF`, `ES_NIE`, `ES_PASSPORT`; the inspected recognizer configuration lists the Spanish passport recognizer disabled by default. Verify the pinned version, enable it explicitly and add regression fixtures. Prefer built-ins over recreating Spanish validation logic.
3. For each nonempty text chunk, analyze it using both configured language pipelines by default. Pass only entities available for that pipeline. Merge results across languages and overlapping chunks by canonical entity type and absolute span when necessary; ultimately the plugin needs only a set of detected types. Do not compare raw scores across languages as calibrated probabilities.
4. Apply the configured per-entity threshold or global fallback. Ensure the analyzer's own prefilter does not discard hits needed by a lower entity threshold. Deduplicate types for tags. Do not persist matches or positions. Do not retain results longer than needed.
5. Validate model/recognizer availability before processing. Do not silently fall back to English or trigger model downloads during analysis. A startup self-check should exercise synthetic cases for the configured required recognizers in tests or an explicit diagnostics mode.

Example detection surface:

```python
# Conceptual interface, not a copy of upstream code.
class PiiAnalyzer:
    def analyze_types(self, text: str) -> set[str]:
        """Return canonical entity type names; never return raw matches."""
        ...
```

For long documents, use overlapping Unicode-character chunks, preferably with paragraph/line/whitespace boundaries. Do not split a Unicode code point or normalize the entire input destructively; preserve line structure useful for OCR and identity document detection. Guarantee forward progress, full coverage when uncapped, and deterministic boundaries. Validate chunk size against NLP model limits. Test entities crossing chunk boundaries, long unbroken strings and accented characters. A configurable cap must mark the document as partially analyzed in internal state and aggregate reporting; a clean result on partial text is not equivalent to a complete analysis. If enabling filename analysis later, analyze it separately rather than concatenating misleading context.

Missing, whitespace-only or non-string `content` must never crash the run. Missing/empty text is `no_text`, not `clean`. Unexpected content types are explicit malformed/unsupported cases, with safe diagnostics. The plugin cannot know if upstream OCR failed or if sist2 truncated the document unless the upstream index exposes trustworthy metadata; document this distinction.

## 8. Tag contract and preservation

Use a reserved namespace `pii` (case-sensitive); upstream CLIP uses its own `clip.` namespace. The semantic tag names for v0.1 are:

| Entity | Tag |
|---|---|
| Any detected configured type | `pii.detected` |
| PERSON | `pii.identity.person` |
| ES_NIF | `pii.identity.es_nif` |
| ES_NIE | `pii.identity.es_nie` |
| ES_PASSPORT | `pii.identity.es_passport` |
| EMAIL_ADDRESS | `pii.contact.email` |
| PHONE_NUMBER | `pii.contact.phone` |
| IBAN_CODE | `pii.financial.iban` |
| CREDIT_CARD | `pii.financial.credit_card` |

For opt-in types, define a documented explicit mapping or a validated stable `pii.other.<entity>` fallback. Use actual sist2 color encoding (reference scripts append `.#RRGGBB`), e.g. `pii.identity.es_nif.#dc2626`. Treat semantic paths and serialized colored strings separately. Test real UI hierarchy and filterability. Do not assume a parent such as `pii.identity` is a filterable tag unless verified; `pii.detected` is an explicit universal leaf.

On each successful analysis, compute the full desired plugin-owned tag set. Remove previous tags owned by this plugin, add the new set in deterministic order and preserve unrelated tags exactly. Reserve `pii.*` for the plugin and document that users must not manually tag within this namespace if they want manual tags preserved. Prefer a stricter ownership predicate matching known generated tag paths (including legacy mappings) where possible, and test it; never delete `piiish.*`, `clip.*`, unrelated tags or arbitrary metadata. Treat a malformed tag field as a document-level error, not an invitation to overwrite it.

For a successful negative analysis or a document whose text disappeared, remove old plugin detection tags. Do not emit `pii.clean`. For failed analysis, do not clear existing findings as if the document were clean; retain old tags, record retryable failure and report that results may be stale. If a document is partial, retain known positive tags and report partial coverage; document the behavior when an old finding lies beyond a new configured cap (conservatively retain previous tags until a complete analysis, or flag stale results explicitly; prefer conservative retention). Do not introduce status tags into the user's search UI by default.

The adapter should update only when serialized tags change. The available `update_document(doc)` writes the JSON record and existing metadata fields; preserve all fields except the plugin-owned tag portion. Avoid stale in-memory copies: enforce serial execution and re-read as needed. Never change embeddings or register a model in sist2 — Presidio produces classifications, not searchable vectors.

## 9. Incremental processing and transaction safety

Favor correctness over copying CLIP's global high-water checkpoint verbatim. Upstream scan versions alone cannot necessarily detect text added by another script, configuration changes or restored tags. Use a full metadata iteration on each run initially, with inference skipped for documents whose state and tags are demonstrably current. This is O(number of indexed documents + bytes fingerprinted), not constant-time; benchmark before optimizing. Keep only a bounded batch in memory.

Use the adapter's documented `get`/`set` KV facility for plugin state, namespaced e.g. `presidio:v1:doc:<id>` and `presidio:v1:meta`. Verify actual preservation on scan/rebuild. Store compact, versioned state per document: index/document identity information, scanner document version, input fingerprint, analysis/config fingerprint, status (`success`, `no_text`, `partial`, `error`) and expected generated tag categories if needed for repair. No raw text, entity values, offsets, snippets or match-level identifiers. A whole-input digest is not anonymization; treat it as sensitive metadata. Prefer HMAC-SHA256 with a per-index random key kept in plugin state to avoid portable content fingerprints; it is a change detector, not protection against an attacker who can read the index. Do not log or export digests. Invalidate on missing/recreated state, index identity mismatch or unsupported schema version. Include exact input content and any other enabled input fields in the fingerprint. Hash configuration canonically, including recognizer/model/package versions, tag mapping version and processing policy. Config edits must invalidate affected results, including old tags from disabled entity types.

Cache hit requires matching input fingerprint, config fingerprint and expected tag state; only successful complete/no-text states are eligible for normal skip (partial may be skipped only with an explicit documented policy; default retry or treat as unchanged partial with visible accounting, never complete). If upstream or UI removes plugin tags, restore from cached categories when valid or reanalyze. No skipping based only on document ID or mtime. Deleted documents must not appear in results after upstream refresh; prune orphaned plugin state where safely supported. The documented KV adapter does not expose a delete method in the inspected implementation; do not fake one. If needed, use a small schema-checked parameterized cleanup adapter for only this namespace, or document a safe bounded maintenance operation and its limitation. Never delete other scripts' keys.

Process and persist bounded batches. Use one writer. Acquire an advisory per-index plugin lock (stable canonical path, private lock directory); understand that it only coordinates plugin instances, not upstream writers. The supported operational contract is serial scheduling. Handle SQLite busy/locked conditions with bounded wait, not unlimited retry. Do not change global SQLite journal mode or disable foreign keys. Keep expensive NLP outside long-lived write transactions where practical. Validate that tags and checkpoint state are committed together; perform tag-table synchronization before committing tag changes for SQLite. `sync_tag_table()` may rebuild the entire tag table, so do it once per changed batch or use a documented safe optimized strategy with equivalent crash consistency; measure the cost. If no changes occurred, do not rebuild the tag table merely because the script ran. Never persist a success checkpoint before its tag update is durable.

On exception, rollback the current failed transaction using verified adapter connection semantics, keep committed batches, and return a nonzero exit if any document-level failures occurred. Continue past isolated document analysis failures with a safe error code and retryable state; fail immediately on database/schema/infrastructure errors. Stop after the configured error limit. Handle SIGINT/SIGTERM by stopping between bounded units and rolling back or completing the current transaction consistently. On next run, recover without duplicate tags or lost work. Explicitly close connections and release locks on every exit path.

Illustrative pipeline (not upstream API signatures):

```text
validate configuration and installed models
open existing scan index; validate compatibility; acquire lock before writes
for each document in stable order:
    read input and existing tags
    compute input + configuration fingerprints
    if valid cached result and tags match: count skipped; continue
    if no text: plan removal of stale owned tags; status = no_text
    else:
        analyze bounded chunks with configured language recognizers
        map types to desired tags; apply complete/partial policy
    merge desired tags without changing unrelated fields
    stage tag update and new state
    commit bounded batches with tag synchronization
    emit progress
on completion: close resources; report aggregate status
refresh search backend using normal sist2 lifecycle outside the plugin
```

Investigate faster iteration only after measurement. The inspected Python adapter uses a cursor and repeated keyset queries; SBERT has a batched iterator for costly predicates. Use simple unfiltered iteration initially. Do not interpolate user-supplied SQL into `where`.

## 10. Upstream API integration and deployment

The following public interface names were found in the inspected documentation. Recheck their signatures and behavior in the pinned version:

```python
from sist2 import Sist2Index, print_progress

# Relevant interfaces (not a complete executable script):
# Sist2Index(path)
# index.document_iter()
# index.document_count()
# doc.id, doc.version, doc.json_data
# index.get(key, default), index.set(key, value)
# index.update_document(doc)
# index.sync_tag_table()
# index.commit()
# print_progress(done, count)
```

Use `print_progress` for sist2-admin updates (the upstream implementation emits a machine-readable `$PROGRESS` line). Count documents visited, including skips and errors, not just detections. Emit monotonic, throttled progress with a final update; handle an empty index. Keep logs separate from progress output. Report visited, analyzed, cache hits, no text, partial, tagged documents, updated tags, failures, duration and optional per-type document counts. Avoid verbose logs from dependency decision tracing.

`setup.sh` must be idempotent and install the project from its canonical `pyproject.toml`/`uv.lock` dependencies and model artifacts into a dedicated local virtual environment where supported. Never run pip as root or use `--break-system-packages` by default. Verify sist2-admin execution environment and ensure `run.sh` uses the same interpreter. Provide actionable diagnostics for missing venv support or model artifacts. Runtime should never install packages/download models. Record model provenance and licenses. Add an offline installation note if feasible. Do not add a second requirements-file workflow unless upstream admin demonstrably requires it.

Manual smoke test on a disposable Linux corpus (adjust flags to the pinned binary, use actual paths, and record tested commands):

```bash
# Install Tesseract language data using the host/container package manager first.
tesseract --list-langs
sist2 scan --ocr-images --ocr-ebooks --ocr-lang spa+eng \
  --content-size 262144 --threads 2 \
  -o ./demo.sist2 ./fixtures
./run.sh ./demo.sist2 --config ./config.example.yaml
sist2 sqlite-index ./demo.sist2 --search-index ./search.sist2
sist2 web --bind 127.0.0.1:4090 --search-index ./search.sist2 ./demo.sist2
```

The 256 KiB extraction cap is an example, not a guarantee that all extractors honor it or that all files are fully analyzed. Increase it deliberately for larger documents; record any scan cost. Enable OCR before the initial scan; changing OCR/content limits may require a full rescan of existing documents. Verify scanner behavior. After changing plugin configuration on an unchanged scan index, verify whether `sqlite-index` sees the new tags; use `--rebuild` if necessary and document admin instructions. The plugin must not start a server or rebuild an external search index on its own. The operator can configure `search.localhost` separately; do not require DNS changes for the plugin.

## 11. Privacy and security requirements

- All inference local, no analytics, no cloud NLP, no raw matching values in output. Setup network access is separate from runtime; test offline inference after model installation.
- Never log filenames/paths by default because they can themselves contain PII. Use counters, sanitized error codes and optional non-content document identifiers if necessary. Avoid exception strings, tracebacks with local variables, Presidio decision-process logs and debug output that includes document text. Do not expose arbitrary unsanitized dependency diagnostics.
- Validate that index path exists and is a regular supported SQLite index; fail rather than creating an empty accidental DB. Use safe YAML parsing. Do not execute file contents, open original files, unpack archives or dereference paths contained in metadata.
- Use least privilege and private permissions for any plugin state, temp data or logs. No raw text in temporary files except a necessary, explicitly documented protected index backup for dry run; remove it safely afterward. Do not claim secure deletion from SSDs/SQLite journals.
- The existing sist2 index already stores extracted text, which may include PII. Tags add a convenient discovery mechanism and increase the value of the index to an attacker. This plugin does not encrypt, redact, restrict access to or sanitize the underlying index. Recommend private index directories, local-only binding, authentication if exposed, exclusion of sensitive directories and full-disk encryption if appropriate.
- Incomplete OCR, unsupported languages, truncation and false positives/negatives are normal limitations. Do not market this as a comprehensive DLP or GDPR compliance scanner. No tag is not proof of absence.

## 12. Test plan and acceptance matrix

Use synthetic fixtures only: generated Spanish/English text, example.org addresses, deliberately constructed test identifiers/checksums, documented test card numbers, a generated PDF and a plain raster image with large legible synthetic text. Do not download real identity documents. Keep tests in the existing `tests/` tree; introduce unit/integration subdirectories only when useful. Use mocked recognizers only for fast deterministic unit tests; also exercise real pinned Presidio models and genuine sist2 indexes. Run the repository fast quality gate for substantial implementation changes, and the full gate on the feature branch before feature completion.

| ID | Scenario | Expected behavior |
|---|---|---|
| U01 | Config invalid or missing required model | Fail before document mutations; no silent fallback |
| U02 | Tag merge with manual, CLIP and arbitrary metadata | Preserve all unrelated fields; no duplicate owned tags |
| U03 | Missing, empty, invalid tag/content fields | Distinguish no-text and malformed input; no destructive overwrite |
| U04 | Long Unicode input and boundary-spanning entity | Full coverage, correct overlap, no infinite loop |
| U05 | Duplicate hits from two languages/chunks | One tag per category |
| U06 | Per-entity score overrides | Correct thresholds; no premature filtering |
| U07 | Config/model/content fingerprint changes | Invalidates cache; deterministic state |
| U08 | Analyzer exception includes synthetic secret | No secret in stdout, stderr, logs, summaries or cache |
| I01 | Real ES and EN analysis | Detect configured representative email, phone, NIF/NIE, passport, IBAN and card fixtures; document actual NER quality |
| I02 | Invalid NIF/NIE/IBAN checksum controls | No corresponding high-confidence tag for chosen negative fixtures |
| I03 | Native text and OCR image/scanned PDF | Expected indexed text and tags; separate OCR failure from detector failure |
| I04 | Search backend and actual tag filtering | UI or verified backend query finds tagged fixture, including universal `pii.detected` |
| I05 | Unchanged second run | No unnecessary inference; no tag changes or duplicate tags |
| I06 | Modify document to remove PII; incremental scan | Obsolete tags disappear from scan index AND search results |
| I07 | Change threshold/entities on unchanged index | Reanalysis removes old tags; refresh/rebuild path documented |
| I08 | Text added by another script without scanner version bump | Input fingerprint invalidates state |
| I09 | Delete, rename, rebuild and recreate index | No ghost results or incorrect reuse of prior state |
| I10 | SIGTERM/crash mid-run and rerun | Committed batches valid; incomplete work retried; no stale success marker |
| I11 | Document analysis failure then successful retry | Existing detections retained on error; correct final tags after retry |
| I12 | CLIP tags and embeddings before/after run | Exact preservation of unrelated metadata/embeddings; serialized coexistence |
| I13 | Dry run and missing index path | No persistent mutation, no accidentally created index |
| I14 | Offline analysis after setup | Works without network access |
| I15 | sist2-admin setup/run/progress | Actual task success/progress; document any environment blocker |
| I16 | Empty index, locked index, large document, partial cap | Safe bounded behavior and honest coverage reporting |

Use real CLI end-to-end checks rather than relying only on hand-built SQLite schemas. If CI cannot run sist2 or OCR, keep separate explicit integration test targets, mark unexecuted checks as such, and provide a reproducible local command. Tests must not silently skip required functionality while reporting a full success. Report precision/recall for a small labeled synthetic corpus as diagnostic evidence, not a production guarantee. Include negative examples with dates, invoice references and random numeric strings.

## 13. Performance and observability

Start single-process/single-worker, CPU-only; load models once. Do not add multiprocessing until profiling shows a benefit (each worker may duplicate model memory). Use bounded chunks, bounded batches, no unbounded lists of documents or results. Benchmark 1k and, if practical, 10k synthetic documents with varied sizes; report cold/warm runs, throughput, peak RSS, tag synchronization time, cache hit ratio, elapsed time and index size overhead. Measure no-op run separately. Record hardware, models, versions and corpus composition. Do not promise fixed throughput without data. Optimize only the measured bottleneck. An optional batch analyzer or version-based candidate selection is acceptable later if tests demonstrate identical results and same-version external text changes remain detectable.

## 14. Implementation milestones and definition of done

1. **Compatibility spike:** complete section 3; pin versions; write the smoke-test reproduction and compatibility notes. Resolve tag refresh behavior before expanding scope.
2. **Minimal vertical slice:** local analyzer, one genuine index, deterministic PII tags, sync/commit and search verification. Implement native Spanish/English recognizers before adding custom ones.
3. **Core pipeline:** config validation, chunking, tag ownership, multilingual analysis, state/fingerprints, batching, progress, failure/retry semantics and CLI. Add unit tests alongside changes.
4. **Packaging and admin:** executable setup/run scripts, isolated dependencies, reproducible model setup, admin install/run instructions, manual and offline operation. Add real OCR and integration fixtures.
5. **Hardening:** crash/restart, config invalidation, obsolete tags, search refresh, coexistence, logging leak tests, performance baseline and security documentation. Remove unnecessary dependencies.
6. **Release candidate:** run lint, unit tests and available real integration suites; review diff for accidental data exposure and destructive writes. Produce final handoff with exact versions, commands, test outcomes and limitations. Do not create a remote repository or publish without explicit approval.

The MVP is done only when a synthetic scanned document is OCR-indexed by sist2, analyzed locally by Presidio, appears under the relevant PII filter, loses that tag after the source content is replaced and the normal refresh pipeline completes, and a repeat run avoids unnecessary inference. Manual and CLIP tags must remain intact. A negative result, skipped document or partial result must never be represented as verified absence of PII. If a required acceptance check cannot be run, the delivery remains a release candidate with that check explicitly outstanding.

Required handoff: working source, reproducible install instructions, sample config, compatibility matrix, test suite, benchmark notes, operations/privacy docs, known limitations, and a concise summary of files changed, commands executed and failures or assumptions. Do not just deliver another plan.

## 15. Follow-up features (not release blockers)

- Passport MRZ recognition/validation via a maintained parser, with synthetic ICAO-format fixtures; never infer successful identity validation from visual classification alone. Add an explicit `passport_mrz` category only when supported by tests.
- OCR normalization for line breaks and common character substitutions, cautiously evaluated to avoid inventing matches. Optional extra OCR for missing text only if demonstrably useful and opt-in.
- Additional country recognizers, better language routing, domain-specific IDs, per-category calibration and an opt-in report of masked findings.
- Gitleaks or another independent secrets detector; credentials are a separate classification domain.
- Privacy dashboard, optional status tags, Elasticsearch compatibility, performance tuning, and an upstream contribution/discussion once the independent extension is demonstrably useful.

---

## Agent kickoff prompt

Implement `sist2-script-presidio` in the current repository following this specification. Start by inspecting the repository and the pinned upstream contracts in section 3. Then implement and execute the compatibility spike and progress through the milestones, keeping changes small and testable. Use genuine sist2 indexes and synthetic data only. Do not invent APIs, claim tests that were not executed, expose raw PII, modify sist2 core or expand the MVP beyond the stated scope. If upstream behavior differs from this plan, prioritize the tested upstream contract, document the decision and retain the acceptance criteria. At completion, provide the working implementation, exact setup/run/test commands, verified compatibility, test results, remaining limitations and a short summary of architectural choices.
