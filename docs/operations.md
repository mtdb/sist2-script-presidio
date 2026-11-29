# Operations

## Configuration

Start from `config.example.yaml`. YAML is loaded with `safe_load`; unknown keys
and invalid ranges fail before opening the index. Defaults are overridden by
YAML only; the CLI has no per-field overrides. Supported languages are `en`
and `es`, each with a required installed model. Both language recognizers run
on each text chunk so Spanish identifiers can be found in mixed-language text.

The global score threshold is 0.60. The defaults override email to 0.50 and
Spanish passport to 0.05 to match the pinned recognizers' observed scores.
These values are starting points, not calibrated accuracy claims. Phone
regions are explicitly limited to the configured region list.

The chunker uses Unicode character offsets, whitespace-aware boundaries, and
overlap. `max_document_chars: 0` means no plugin cap. A positive cap marks the
run partial and preserves previous plugin tags conservatively; partial results
are retried rather than cached as complete.

## Run order

For each scan index, serialize the normal pipeline:

1. `sist2 scan` (with OCR flags if needed).
2. Any text-enriching user scripts, including Whisper.
3. `./run.sh INDEX.sist2`.
4. `sist2 sqlite-index INDEX.sist2 --search-index SEARCH.sist2`.
5. Restart `sist2 web` so its startup tag synchronization refreshes filters.

CLIP and this script preserve tags in other namespaces, but no lock coordinates
separate scripts. Run `--force` to reanalyze unchanged content and config.
`--dry-run` analyzes the disposable backup and reports aggregate changes; it
does not persist cache state to the original index.

For OCR smoke checks without installing Tesseract system-wide, place the
trained data under a temporary `tessdata/` directory and run the pinned sist2
binary with that directory as its current working directory. See the exact
synthetic OCR fixture and trained-data checksum in `docs/compatibility.md`.

## Progress and failures

The adapter's `print_progress(done, count)` emits `$PROGRESS` records for
sist2-admin. `done` includes visited cache hits and document failures. Aggregate
statistics are on stderr with `--stats`; no match values or filenames are
reported. Isolated analyzer or malformed-document errors are retained for
retry and make the final exit status 1. Database/schema/setup failures fail the
run. Successful batches remain committed after interruption; SQLite rolls
back an open transaction when the connection closes.

Document failures increment `stale_documents`; `tagged_documents` still counts
plugin tags retained on documents whose latest analysis failed or was partial.
Those counters make retained findings visible without exposing match values.

SIGINT and SIGTERM request a stop between document units. The current bounded
batch is committed consistently, the run reports `interrupted=1`, and exits 1;
start the command again to process the remaining documents.

`--stats` includes aggregate `tag_sync_seconds` and `duration_seconds`; neither
contains document text, names, match values or cache fingerprints.

The KV adapter has no delete method. Deleted-document state is not pruned, so
orphan keys can accumulate; they contain only HMAC fingerprints, categories,
status and compact version metadata. Rebuild the scan index if you need to
discard all plugin state.

## sist2-admin

The pinned admin source runs `setup.sh` in the script directory, then calls
`run.sh INDEX [extra args]` from that directory. Both scripts resolve their
repository paths; `run.sh` uses the dedicated `.venv`. When uv is absent, setup
downloads checksum-verified uv 0.11.26 into repository-local `.tools` without
using pip for bootstrapping. The pinned admin image's Python 3.12 line is
supported. The pinned `UserScriptTask` source was executed against a synthetic
index; the Docker image, HTTP service and scheduled job queue were not available
for an end-to-end run.

## Models and licenses

`uv.lock` pins Presidio Analyzer, spaCy, and the model wheel URLs. The English
`en_core_web_sm` 3.8.0 wheel declares MIT. The Spanish `es_core_news_md` 3.8.0
wheel declares GNU GPL 3.0. Review the model licenses and their included source
notices for your distribution and deployment context. Neither model is copied
into this repository.
