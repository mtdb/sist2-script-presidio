# Verified upstream compatibility

## Pins inspected on 2026-11-29

| Component | Pin inspected | Evidence |
|---|---|---|
| sist2 | 4.2.3, release commit `bf33255` | [release](https://github.com/sist2app/sist2/releases/tag/v4.2.3), [scripting contract](https://github.com/sist2app/sist2/blob/v4.2.3/docs/scripting.md), [usage and SQLite backend](https://github.com/sist2app/sist2/blob/v4.2.3/docs/USAGE.md) |
| sist2-admin runtime | v4.2.3 Dockerfile, Ubuntu 24.04, `python3`/`python3-pip` | [pinned Dockerfile](https://github.com/sist2app/sist2/blob/v4.2.3/Dockerfile), [script runner](https://github.com/sist2app/sist2/blob/v4.2.3/sist2-admin/server/scripts.js), [task runner](https://github.com/sist2app/sist2/blob/v4.2.3/sist2-admin/server/tasks.js) |
| sist2-python | 2.1, commit `515a67bd999b2d779f861f4483785a19a3da73dd` | [tagged source](https://github.com/sist2app/sist2-python/tree/2.1), [adapter API docs](https://sist2-python.readthedocs.io/en/latest/_modules/sist2.html) |
| CLIP script | commit `1f7af1bb6515cb1874d46ff5cd74175cbc405437` | [reference](https://github.com/sist2app/sist2-script-clip) |
| SBERT script | commit `9acdad3f15a2b8b1ac6432b0489a2b3bf509fdfc` | [reference](https://github.com/sist2app/sist2-script-sbert) |
| Whisper script | commit `f4ab1c62fa8afec35fea11b8cd4afe67c2824579` | [reference](https://github.com/sist2app/sist2-script-whisper) |
| Presidio Analyzer | 2.2.366 | [package release](https://pypi.org/project/presidio-analyzer/2.2.366/), [Analyzer docs](https://data-privacy-stack.github.io/presidio/analyzer/) |
| spaCy | 3.8 series, locked exact version in `uv.lock` | [spaCy docs](https://spacy.io/usage) |
| English model | `en_core_web_sm` 3.8.0 | [upstream model metadata](https://github.com/explosion/spacy-models/blob/master/meta/en_core_web_sm-3.8.0.json) |
| Spanish model | `es_core_news_md` 3.8.0 | [upstream model metadata](https://github.com/explosion/spacy-models/blob/master/meta/es_core_news_md-3.8.0.json) |
| Setup fallback | uv 0.11.26, official Linux archive SHA-256 checked by `setup.sh` | [official release assets and checksums](https://github.com/astral-sh/uv/releases/tag/0.11.26) |

Current CLIP and SBERT scripts use sist2-python 2.1. Whisper still pins 2.0.
The plugin follows 2.1, which was inspected and tested directly. The adapter
provides document iteration, metadata updates, KV get/set, `sync_tag_table`,
commit, and `print_progress`. It has no public close, rollback, or KV delete;
the implementation closes the verified `conn`, lets SQLite roll back an open
transaction on close, and does not pretend to prune orphan keys.

The adapter constructor creates `kv`. Dry-run therefore operates on a private
SQLite online-backup copy. The wrapper's document IDs are integers in the
tested core even though older adapter docs describe them as strings. The
adapter boundary reflects the tested integer ID and isolates this versioned
upstream type from the rest of the package.

The admin task runner's source returns success from the user-script task even
when the child exits nonzero; it logs the child code but continues the job
chain to indexing. Setup failures are treated as skipped/failed dependencies.
The plugin still returns 1 for per-document failures so the task log exposes
the partial result. Admin does not use that exit code to block the later index
task in this pinned source.

## Executed compatibility spike

The binary was downloaded from the official v4.2.3 release and matched its
published SHA-256:

```text
fb3db26df69965e2ce4c00db925b2708e245df04c56d930d6b93d3871076bcea  sist2-x64-linux-static
```

The synthetic corpus contained a plain-text document only. These commands were
executed successfully:

```sh
/tmp/sist2-4.2.3 --version
# 4.2.3

/tmp/sist2-4.2.3 scan --content-size 65536 --threads 1 \
  -o /tmp/sist2-presidio-test.sist2 /tmp/sist2-presidio-fixture
./run.sh /tmp/sist2-presidio-test.sist2 --stats
/tmp/sist2-4.2.3 sqlite-index /tmp/sist2-presidio-test.sist2 \
  --search-index /tmp/sist2-presidio-search.sist2
```

The first run wrote `pii.detected`, Spanish NIF, Spanish passport and a
synthetic PERSON category. A repeat run reported one cache hit. Replacing the
source with synthetic text and running `scan --incremental`, then the plugin,
removed PII tags and did not change file size or mtime through the plugin path.
The automated genuine-index acceptance test also covers color-serialized
tags, preservation of manual/CLIP tags, dry-run source digest preservation,
filter rows, config invalidation, incremental tag removal, and search refresh.
Run it with `SIST2_BIN=/path/to/sist2 ./.venv/bin/pytest -q
tests/test_sist2_integration.py`.

### Tag and search-index lifecycle

On the pinned binary, `sist2-python.sync_tag_table()` populates the scan
index's `tag` table from document JSON. `sqlite-index` copies document JSON,
including tag values, into `document_index`. The separate SQLite search `tag`
filter table is synchronized when `sist2 web` starts (the process logs
`Syncing tags`). The integration test inspects that table after the startup
sync. This environment blocks local listening sockets, so a web server could
not stay up for an HTTP/UI test; UI rendering and an actual interactive query
remain unverified.

The pinned `sqlite-index` refresh sees plugin-only JSON/tag changes even when
the scanner version is unchanged. The test changes the enabled entity set,
runs the plugin and a normal `sqlite-index` refresh, then verifies the removed
category is absent from the filter table after web tag sync. `--rebuild` is not
required for this tested v4.2.3 path, though it remains appropriate for legacy
search indexes as documented upstream.

### Synthetic OCR check

The pinned static sist2 binary has OCR built in and reads `./tessdata/` relative
to its current working directory. No system packages were installed. The
English trained-data file was fetched into `/tmp` from the Tesseract fast-data
repository and had SHA-256
`7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2`. A
synthetic raster made with ImageMagick contained `NIF 12345678Z` and
`AAA123456`. The scan stored `Synthetic record. NIF 12345678Z. AAA123456.` in
`content`; the plugin added `pii.identity.es_nif.#dc2626` and
`pii.identity.es_passport.#dc2626`. The end-to-end OCR acceptance test also
adds synthetic manual and CLIP tags, verifies a repeat-run cache hit, runs
`sqlite-index`, starts the pinned web command through tag synchronization, and
joins the search `tag` relation to `document_index` to confirm the OCR document
is present under its NIF filter. It then replaces the raster with synthetic
text without selected identifiers, performs an incremental OCR scan, reruns
the plugin and normal search refresh, and verifies the PII filter association
is gone while both unrelated tags remain. Reproduce it with `SIST2_BIN` and
`SIST2_TESSDATA` set:

```sh
SIST2_BIN=/path/to/sist2 SIST2_TESSDATA=/path/to/tessdata \
  ./.venv/bin/pytest -q tests/test_sist2_integration.py -k ocr
```

This verifies backend filter membership and removal for synthetic OCR content.
The interactive web search UI query itself remains unverified because this
environment blocks local socket binding.

A separate synthetic image-only PDF was scanned with `--ocr-ebooks` and
`--ocr-lang eng`. The pinned scanner stored OCR text containing the synthetic
phone number, and Presidio added its phone category tag. Reproduce it with:

```sh
SIST2_BIN=/path/to/sist2 SIST2_TESSDATA=/path/to/tessdata \
  ./.venv/bin/pytest -q tests/test_sist2_integration.py -k scanned_pdf
```

### Differences from the proposal

- **Plain-text email extraction:** the genuine v4.2.3 scan changed synthetic
  `test@example.org` to `test example.org` in `json_data.content`. The plugin
  analyzes only stored content, so it cannot detect that address from this
  scanner output. Presidio detects it when given the intact synthetic string
  directly. No workaround reconstructs the missing `@`; that would invent
  input text and violate the reuse-content boundary.
- **Spanish passport:** Presidio 2.2.366 contains `EsPassportRecognizer`, but
  the default registry does not load it. The plugin explicitly registers that
  upstream recognizer. Its native score is `0.05`, not a high confidence
  score; the default per-entity threshold uses that value. This increases
  recall and can increase false positives, so users should review this
  category and adjust its threshold for their corpus.
- **Offline email validation:** Presidio's default email validator constructs
  `tldextract` with online Public Suffix List URLs. The plugin uses the same
  recognizer/pattern with the bundled suffix snapshot and no cache/network
  fetch. This keeps analysis local and deterministic.
- **Tag preservation after scan:** an incremental scan can remove JSON `tag`
  while leaving tag-table rows. The adapter now reads those rows with a
  schema-checked, parameterized query before merging, then synchronizes the
  table after a changed batch. This tested gap is isolated in `adapter.py`.

## Admin lifecycle and runtime matrix

The pinned admin source runs a git script's `setup.sh` in the script directory,
then invokes `run.sh` with the scan-index path as the first argument followed
by configured extra arguments. It sets the working directory to the script
directory, inherits the admin process environment, consumes `$PROGRESS` lines
from either output stream, and sequences selected user-script tasks between
scan and search indexing. The admin Dockerfile uses Ubuntu 24.04 and installs
Python and pip for user scripts; that distribution's Python line is 3.12.
Current CLIP/SBERT script sources use sist2-python 2.1, which is the plugin pin.

This evidence prompted the deliberate metadata change from Python `>=3.13` to
`>=3.12`. CPython 3.12.13 was tested. The admin image does not install uv, so
`setup.sh` downloads the official uv 0.11.26 Linux archive into a private,
repository-local `.tools` directory, checks its published SHA-256 and creates
`.venv`. It does not invoke pip for this bootstrap. The fallback was executed
under CPython 3.12.13 with pip unavailable on `PATH`. The actual
`sist2-admin/server/tasks.js` `UserScriptTask` was also executed directly under
Node 24.16.0 with an isolated `DATA_FOLDER`, a synthetic index and a local clone
of this repository. It ran the cloned `setup.sh` and `run.sh`, returned 0,
reported admin progress `done=1/count=1`, and forwarded aggregate
`updated_tags=1`. A final run hid uv from the task's `PATH` and used a Python
without pip; the task completed with the checksum-verified bootstrap as well.
The Docker daemon was inaccessible, so the admin Docker image, HTTP service and
scheduled job queue were not run end-to-end.

## Remaining runtime limits

| Runtime | Status |
|---|---|
| CPython 3.12.13 | Tested; `uv.lock` resolved and setup fallback executed |
| CPython 3.13.14 | Lock was initially resolved with this interpreter; not final test runtime |
| CPython 3.14 | Not tested |
| sist2-admin `UserScriptTask` | Pinned task class executed with synthetic index; Docker service/scheduling not tested |
| sist2 4.2.3 CLI and SQLite search backend | Tested with synthetic native text |
| Synthetic OCR image with English trained data | Tested |
| Synthetic image-only PDF with English OCR | Tested with `--ocr-ebooks` |
| Spanish OCR | Not tested |
| Interactive web UI | Not tested; sandbox rejected local socket binding |
| Elasticsearch backend | Not a v0.1 guarantee |

The required synthetic OCR-to-filter-membership, repeat-run cache and
incremental-removal paths are verified. The pinned admin user-script task code
also completed setup, run, exit handling and progress parsing against a
synthetic index. The admin Docker service and interactive UI remain deployment
checks outside this environment; search filter membership was verified with a
query against the real SQLite search index.
