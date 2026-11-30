# sist2-script-presidio

Local sist2 user script that classifies extracted document text with Presidio
and writes hierarchical PII category tags into the scan index. It does not open
source files, repeat OCR, send text to a service, or change sist2 core.

## Requirements and setup

- Linux, Python 3.12+, and [uv](https://docs.astral.sh/uv/) (setup bootstraps
  checksum-verified uv 0.11.26 locally when absent; that fallback needs `curl`,
  `tar`, and `sha256sum` and supports x86_64/aarch64 Linux).
- A sist2 4.2.3 or compatible scan index. Install the `sist2` executable
  separately; the plugin never installs it.
- Enough disk space for the Python environment and both spaCy models.

From the repository directory:

```sh
./setup.sh
./run.sh --help
```

`setup.sh` uses `uv.lock` to create `.venv` and install Presidio, sist2-python,
and the pinned English and Spanish models. Setup needs network access once.
Inference uses the installed artifacts and does not fetch models or use a
network service. `run.sh` always uses this repository's `.venv`, including when
called from another working directory.

## Scan and analyze

Scan with OCR enabled when OCR text is needed. OCR is performed by sist2, not by
this plugin; the plugin only analyzes text sist2 has already extracted. The
tested static sist2 4.2.3 binary reads Tesseract language data from a
`tessdata/` directory under its working directory. Provide trained-data files
for the languages selected with `--ocr-lang` (the English and Spanish models
are not a substitute for Tesseract language data). The README's `spa+eng`
example therefore requires both `spa.traineddata` and `eng.traineddata` there.

```sh
sist2 scan --ocr-images --ocr-ebooks --ocr-lang spa+eng \
  --content-size 262144 --threads 2 \
  -o ./documents.sist2 ./synthetic-or-user-corpus
./run.sh ./documents.sist2 --config ./config.example.yaml --stats
sist2 sqlite-index ./documents.sist2 --search-index ./search.sist2
sist2 web --search-index ./search.sist2 ./documents.sist2
```

The plugin analyzes `json_data["content"]`; sist2's own extraction limits,
OCR output, truncation, and parser behavior determine what text is available.
After `sqlite-index`, sist2 4.2.3 synchronizes tag filters when `web` starts.
Restart the web process after refreshing the search index so its filter list is
current. The pinned refresh applies plugin-only tag changes even when the
scanner version did not advance. Use `--rebuild` when rebuilding the search
index is otherwise needed, such as with a legacy search index.

Useful invocations:

```sh
./run.sh ./documents.sist2
./run.sh ./documents.sist2 --force
./run.sh ./documents.sist2 --dry-run --stats
./run.sh ./documents.sist2 --config /path/to/config.yaml
```

`--force` bypasses analysis cache. `--dry-run` uses a private, permission-
restricted SQLite backup and removes it on exit; it never writes tags or state
to the input index. `--stats` prints aggregate counters only. The process emits
sist2-admin `$PROGRESS` records on stdout; summaries go to stderr. Exit codes
are 0 for a completed run, 1 for document failures or interruption, and 2 for
invalid input/configuration or startup failures.

## Tests and quality

Fast unit and real Presidio model tests:

```sh
./scripts/quality.sh --fast
```

The genuine sist2 integration test creates a temporary index containing
synthetic text, checks tags and search filtering, exercises a cache hit and
dry-run, then removes the findings after an incremental scan. Set `SIST2_BIN`
to the tested sist2 executable:

```sh
SIST2_BIN=/path/to/sist2 ./.venv/bin/pytest -q tests/test_sist2_integration.py
```

The OCR acceptance tests need the tested sist2 binary, ImageMagick (including
the `magick` command), and an `eng.traineddata` file; they do not require the
Tesseract executable. Set `SIST2_TESSDATA` to the directory containing that
file. The tests copy it into `tessdata/` under sist2's working directory before
scanning:

```sh
SIST2_BIN=/path/to/sist2 SIST2_TESSDATA=/usr/share/tessdata \
  ./.venv/bin/pytest -q tests/test_sist2_integration.py -k ocr
```

Before completing a feature, run the deterministic full gate on a clean,
committed feature branch:

```sh
./scripts/quality.sh --full --base main
```

Compatibility evidence and unverified cases are in
[docs/compatibility.md](docs/compatibility.md). See
[docs/operations.md](docs/operations.md) and
[docs/privacy.md](docs/privacy.md) before using this with a real index. The
synthetic performance baseline is in [docs/benchmark.md](docs/benchmark.md).
