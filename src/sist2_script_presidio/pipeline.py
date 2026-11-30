"""Incremental document enrichment using the sist2 Python adapter."""

from __future__ import annotations

import base64
import fcntl
import hashlib
import hmac
import importlib.metadata
import itertools
import json
import os
import secrets
import shutil
import sqlite3
import tempfile
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sist2_script_presidio.adapter import (
    Document,
    Sist2IndexAdapter,
    print_sist2_progress,
)
from sist2_script_presidio.analyzer import PiiAnalyzer
from sist2_script_presidio.chunking import text_chunks
from sist2_script_presidio.config import Config
from sist2_script_presidio.tagging import desired_tags, is_owned_tag, merge_tags

STATE_PREFIX = "presidio:v1:doc:"
META_KEY = "presidio:v1:meta"
STATE_VERSION = 1
DOCUMENT_CHUNK_SIZE = 1000


@dataclass
class DocumentData:
    doc: Document
    text: str
    filename: str | None
    fingerprint: str
    old_state: dict[str, Any]
    json_tags: list[str]
    existing_tags: list[str]
    table_mismatch: bool


@dataclass(frozen=True)
class _RunContext:
    """Immutable collaborators shared by every document in one run."""

    index: Sist2IndexAdapter
    config: Config
    analyzer: PiiAnalyzer
    key: bytes
    config_hash: str
    identity_valid: bool
    force: bool
    counters: Counter[str]


@dataclass
class _BatchState:
    """Uncommitted document work plus time spent syncing the tag table."""

    pending: int = 0
    changed: bool = False
    tag_sync_seconds: float = 0.0

    def record(self, processed: bool, changed: bool) -> None:
        self.pending += int(processed)
        self.changed = self.changed or changed

    def flush(self, index: Sist2IndexAdapter) -> None:
        if not self.pending and not self.changed:
            return
        self.tag_sync_seconds += _commit_batch(index, self.changed)
        self.pending = 0
        self.changed = False

    def flush_if_due(self, index: Sist2IndexAdapter, batch_size: int) -> None:
        if self.pending >= batch_size:
            self.flush(index)


class IndexError(RuntimeError):
    """The input is not a supported sist2 scan index."""


@contextmanager
def _index_lock(path: Path) -> Iterator[None]:
    """Serialize plugin instances using a private per-user lock file."""
    lock_root = Path(tempfile.gettempdir()) / f"sist2-presidio-{os.getuid()}"
    lock_root.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(lock_root, 0o700)
    lock_name = hashlib.sha256(str(path.resolve()).encode()).hexdigest() + ".lock"
    with (lock_root / lock_name).open("a") as lock_file:
        os.chmod(lock_file.name, 0o600)
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def _config_fingerprint(config: Config) -> str:
    canonical = json.dumps(
        config.__dict__, sort_keys=True, default=lambda value: value.__dict__
    )
    model_packages = {"en": "en-core-web-sm", "es": "es-core-news-md"}
    versions = {
        "presidio-analyzer": importlib.metadata.version("presidio-analyzer"),
        "spacy": importlib.metadata.version("spacy"),
        **{
            model_packages[language]: importlib.metadata.version(
                model_packages[language]
            )
            for language in config.languages
        },
    }
    version_data = json.dumps(versions, sort_keys=True)
    return hashlib.sha256(
        (canonical + version_data + "|mapping-v1").encode()
    ).hexdigest()


def _secure_backup(source: Path) -> Path:
    """Create a private SQLite-consistent copy for dry-run adapter writes."""
    directory = Path(tempfile.mkdtemp(prefix="sist2-presidio-dry-run-"))
    os.chmod(directory, 0o700)
    target = directory / "index.sist2"
    try:
        fd = os.open(target, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
        os.close(fd)
        source_uri = f"{source.resolve().as_uri()}?mode=ro"
        with (
            sqlite3.connect(source_uri, uri=True) as src,
            sqlite3.connect(target) as dst,
        ):
            src.backup(dst)
    except Exception:  # Clean up every backup artifact, then preserve the failure.
        shutil.rmtree(directory, ignore_errors=True)
        raise
    return target


def _index_key(index: Sist2IndexAdapter) -> bytes:
    encoded = index.get("presidio:v1:hmac-key")
    if encoded is None:
        encoded = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii")
        index.set("presidio:v1:hmac-key", encoded)
    try:
        return base64.urlsafe_b64decode(encoded.encode("ascii"))
    except (ValueError, UnicodeError) as exc:
        raise IndexError("plugin state key is malformed") from exc


def _input_fingerprint(key: bytes, content: str, filename: str | None = None) -> str:
    input_data = json.dumps(
        {"content": content, "filename": filename},
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )
    return hmac.new(key, input_data.encode("utf-8"), hashlib.sha256).hexdigest()


def _analyze_field(analyzer: PiiAnalyzer, text: str, config: Config) -> set[str]:
    found: set[str] = set()
    for chunk in text_chunks(
        text, config.analysis.chunk_chars, config.analysis.overlap_chars
    ):
        found.update(analyzer.analyze_types(chunk))
    return found


def _tag_state(tags: object) -> str:
    return json.dumps(tags, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def run_pipeline(
    index_path: Path,
    config: Config,
    analyzer_factory: Callable[[Config], PiiAnalyzer] = PiiAnalyzer,
    *,
    force: bool = False,
    dry_run: bool = False,
    progress: Callable[[int, int], None] = print_sist2_progress,
    stop_event: threading.Event | None = None,
) -> dict[str, int | float]:
    """Analyze and tag an index, returning aggregate counters only."""
    started = time.monotonic()
    _validate_index(index_path)
    analyzer = analyzer_factory(config)
    with _index_lock(index_path):
        return _run_locked(
            index_path, config, analyzer, force, dry_run, progress, started, stop_event
        )


def _validate_index(index_path: Path) -> None:
    """Reject anything that is not a readable, supported sist2 scan index."""
    if not index_path.is_file():
        raise IndexError("index path does not exist or is not a regular file")

    try:
        index_uri = f"{index_path.resolve().as_uri()}?mode=ro"
        with sqlite3.connect(index_uri, uri=True) as check:
            tables = {
                row[0]
                for row in check.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            required_columns = {
                "descriptor": {
                    "id",
                    "version_major",
                    "version_minor",
                    "version_patch",
                    "root",
                    "name",
                    "rewrite_url",
                    "timestamp",
                },
                "document": {
                    "id",
                    "version",
                    "mtime",
                    "size",
                    "json_data",
                    "mime",
                    "parent",
                },
                "version": {"id", "date"},
                "tag": {"id", "tag"},
            }
            if not set(required_columns).issubset(tables):
                raise IndexError("file does not contain a supported sist2 scan index")
            table_names = ",".join(f"'{name}'" for name in required_columns)
            all_columns = check.execute(
                "SELECT m.name, p.name FROM sqlite_master m, "
                f"pragma_table_info(m.name) p WHERE m.name IN ({table_names})"
            ).fetchall()
            columns_by_table: dict[str, set[str]] = {}
            for table, column in all_columns:
                columns_by_table.setdefault(table, set()).add(column)
            for table, required in required_columns.items():
                if not required.issubset(columns_by_table.get(table, set())):
                    raise IndexError(
                        "file does not contain a supported sist2 scan index"
                    )
    except sqlite3.Error as exc:
        raise IndexError("index is not a readable SQLite database") from exc


def _run_locked(
    index_path: Path,
    config: Config,
    analyzer: PiiAnalyzer,
    force: bool,
    dry_run: bool,
    progress: Callable[[int, int], None],
    started: float,
    stop_event: threading.Event | None,
) -> dict[str, int | float]:
    working_path = _secure_backup(index_path) if dry_run else index_path
    index: Sist2IndexAdapter | None = None
    try:
        index = Sist2IndexAdapter(working_path)
        index.conn.execute(f"PRAGMA busy_timeout={config.processing.busy_timeout_ms}")
        total = index.document_count()
        counters = _new_counters()
        key, config_hash, identity_valid = _prepare_state(index, config, counters)
        context = _RunContext(
            index=index,
            config=config,
            analyzer=analyzer,
            key=key,
            config_hash=config_hash,
            identity_valid=identity_valid,
            force=force,
            counters=counters,
        )
        tag_sync_seconds = _process_documents(context, progress, total, stop_event)
        progress(counters["visited"], total)
        summary: dict[str, int | float] = dict(counters)
        summary["duration_seconds"] = round(time.monotonic() - started, 3)
        summary["tag_sync_seconds"] = round(tag_sync_seconds, 3)
        return summary
    finally:
        if index is not None:
            index.conn.close()
        if dry_run:
            shutil.rmtree(working_path.parent, ignore_errors=True)


def _new_counters() -> Counter[str]:
    keys = (
        "visited",
        "analyzed",
        "analyzed_text",
        "cache_hits",
        "no_text",
        "partial",
        "tagged_documents",
        "updated_tags",
        "failed",
        "analysis_errors",
        "malformed_content",
        "malformed_filename",
        "malformed_tags",
        "stale_documents",
        "state_invalidated",
        "interrupted",
    )
    return Counter(dict.fromkeys(keys, 0))


def _prepare_state(
    index: Sist2IndexAdapter, config: Config, counters: Counter[str]
) -> tuple[bytes, str, bool]:
    key = _index_key(index)
    config_hash = _config_fingerprint(config)
    descriptor_id = str(index.descriptor.id)
    try:
        meta_raw = index.get(META_KEY)
        meta: dict[str, Any] = json.loads(meta_raw) if meta_raw else {}
    except json.JSONDecodeError:
        meta = {}
    identity_valid = (
        bool(meta)
        and meta.get("index_id") == descriptor_id
        and meta.get("schema") == STATE_VERSION
    )
    if meta and not identity_valid:
        counters["state_invalidated"] += 1
    index.set(
        META_KEY,
        json.dumps(
            {"schema": STATE_VERSION, "index_id": descriptor_id, "config": config_hash},
            sort_keys=True,
        ),
    )
    return key, config_hash, identity_valid


def _process_chunk(
    context: _RunContext, chunk: list[Document], batch: _BatchState
) -> None:
    tags_by_id = context.index.document_tags_bulk([doc.id for doc in chunk])

    for doc in chunk:
        context.counters["visited"] += 1
        table_tags = tags_by_id.get(doc.id, [])
        state_raw = context.index.get(f"{STATE_PREFIX}{doc.id}")
        processed, changed = _process_document(context, doc, table_tags, state_raw)
        batch.record(processed, changed)
        batch.flush_if_due(context.index, context.config.processing.commit_batch_size)


def _process_documents(
    context: _RunContext,
    progress: Callable[[int, int], None],
    total: int,
    stop_event: threading.Event | None,
) -> float:
    batch = _BatchState()
    doc_iter = context.index.document_iter()
    while chunk := list(itertools.islice(doc_iter, DOCUMENT_CHUNK_SIZE)):
        if _should_halt(context, stop_event):
            break

        _process_chunk(context, chunk, batch)
        progress(context.counters["visited"], total)

        if _should_halt(context, stop_event):
            break

    batch.flush(context.index)
    return batch.tag_sync_seconds


def _should_halt(context: _RunContext, stop_event: threading.Event | None) -> bool:
    """Report whether the run must stop between chunks."""
    if stop_event is not None and stop_event.is_set():
        context.counters["interrupted"] = 1
        return True
    return context.counters["failed"] >= context.config.processing.max_error_count


def _record_failure(counters: Counter[str], category: str) -> None:
    counters["failed"] += 1
    counters[category] += 1
    counters["stale_documents"] += 1


def _commit_batch(index: Sist2IndexAdapter, changed: bool) -> float:
    sync_started = time.monotonic()
    if changed:
        index.sync_tag_table()
    sync_seconds = time.monotonic() - sync_started if changed else 0.0
    index.commit()
    return sync_seconds


def _process_document(
    context: _RunContext,
    doc: Document,
    table_tags: list[str],
    state_raw: str | None,
) -> tuple[bool, bool]:
    data = _document_data(context, doc, table_tags, state_raw)
    if data is None:
        return False, False
    if _is_cached(data, context):
        context.counters["cache_hits"] += 1
        _count_tagged(context.counters, data.existing_tags)
        return False, False

    context.counters["analyzed"] += 1
    result = _analyze_document(data, context.config, context.analyzer, context.counters)
    if result is None:
        _count_tagged(context.counters, data.existing_tags)
        return False, False

    entities, status, partial = result
    new_tags = _desired_document_tags(data, entities, partial, context.config)
    changed = new_tags != data.json_tags or data.table_mismatch
    if new_tags != data.json_tags:
        data.doc.json_data["tag"] = new_tags
        context.index.update_document(data.doc)
        context.counters["updated_tags"] += 1

    _count_tagged(context.counters, new_tags)
    _store_state(context.index, data, context.config_hash, status, new_tags)
    return True, changed


def _count_tagged(counters: Counter[str], tags: list[str]) -> None:
    counters["tagged_documents"] += int(any(map(is_owned_tag, tags)))


def _desired_document_tags(
    data: DocumentData, entities: set[str], partial: bool, config: Config
) -> list[str]:
    """Merge new entity tags with unrelated tags, keeping existing ones on partial."""
    desired = desired_tags(entities, config.tags.color)
    if partial:
        desired = sorted(
            set(desired) | _recolored_owned_tags(data.existing_tags, config)
        )
    return merge_tags(data.existing_tags, desired)


def _extract_document_fields(
    doc: Document, config: Config, counters: Counter[str]
) -> tuple[str, str | None, list[str]] | None:
    content = doc.json_data.get("content")
    if content is not None and not isinstance(content, str):
        _record_failure(counters, "malformed_content")
        return None
    filename = doc.json_data.get("name") if config.analysis.include_filename else None
    if filename is not None and not isinstance(filename, str):
        _record_failure(counters, "malformed_filename")
        return None
    json_tags = _validated_json_tags(doc, counters)
    if json_tags is None:
        return None
    return content or "", filename, json_tags


def _validated_json_tags(doc: Document, counters: Counter[str]) -> list[str] | None:
    """Return mergeable JSON tags, recording one failure for malformed values."""
    tags = doc.json_data.get("tag") or []
    if not isinstance(tags, list):
        _record_failure(counters, "malformed_tags")
        return None
    try:
        merge_tags(tags, [])
    except ValueError:
        _record_failure(counters, "malformed_tags")
        return None
    return tags


def _document_data(
    context: _RunContext,
    doc: Document,
    table_tags: list[str],
    state_raw: str | None,
) -> DocumentData | None:
    fields = _extract_document_fields(doc, context.config, context.counters)
    if fields is None:
        return None
    text, filename, json_tags = fields

    try:
        old_state: dict[str, Any] = json.loads(state_raw) if state_raw else {}
    except json.JSONDecodeError:
        old_state = {}
    return DocumentData(
        doc,
        text,
        filename,
        _input_fingerprint(context.key, text, filename),
        old_state,
        json_tags,
        list(dict.fromkeys(json_tags + table_tags)),
        set(json_tags) != set(table_tags),
    )


def _is_cached(data: DocumentData, context: _RunContext) -> bool:
    old = data.old_state
    return (
        not context.force
        and context.identity_valid
        and old.get("status") in {"success", "no_text"}
        and old.get("input") == data.fingerprint
        and old.get("config") == context.config_hash
        and old.get("doc_version") == data.doc.version
        and old.get("tags") == _tag_state(data.json_tags)
        and not data.table_mismatch
    )


def _analyze_field_safe(
    analyzer: PiiAnalyzer, text: str, config: Config, counters: Counter[str]
) -> set[str] | None:
    """Analyze one field, turning analyzer failures into a retried failure.

    The analyzer is a third-party Presidio/spaCy boundary that raises assorted
    exception types for engine and plugin errors. A single bad field must not
    abort the whole index run, so the failure is counted here and the document
    keeps a stale state, which makes the next run analyze it again.
    """
    try:
        return _analyze_field(analyzer, text, config)
    except Exception:  # Deliberate third-party boundary, see the docstring.
        _record_failure(counters, "analysis_errors")
        return None


def _analyze_document(
    data: DocumentData,
    config: Config,
    analyzer: PiiAnalyzer,
    counters: Counter[str],
) -> tuple[set[str], str, bool] | None:
    """Analyze text and filename, or return None when any field failed."""
    text, partial = _bounded_text(data.text, config)
    has_text = bool(text.strip())
    counters["analyzed_text"] += int(has_text)
    counters["no_text"] += int(not has_text)

    fields = [text] if has_text else []
    if data.filename:
        fields.append(data.filename)
    entities = _analyze_fields(analyzer, fields, config, counters)
    if entities is None:
        return None

    counters["partial"] += int(partial)
    return entities, _analysis_status(has_text, partial), partial


def _bounded_text(text: str, config: Config) -> tuple[str, bool]:
    """Clamp analysis text to the configured limit and flag truncation."""
    max_chars = config.analysis.max_document_chars
    if max_chars and len(text) > max_chars:
        return text[:max_chars], True
    return text, False


def _analyze_fields(
    analyzer: PiiAnalyzer,
    fields: list[str],
    config: Config,
    counters: Counter[str],
) -> set[str] | None:
    entities: set[str] = set()
    for field in fields:
        found = _analyze_field_safe(analyzer, field, config, counters)
        if found is None:
            return None
        entities.update(found)
    return entities


def _analysis_status(has_text: bool, partial: bool) -> str:
    if partial:
        return "partial"
    return "success" if has_text else "no_text"


def _recolored_owned_tags(tags: list[str], config: Config) -> set[str]:
    return {
        f"{tag.split('.#', 1)[0]}.{config.tags.color}"
        for tag in tags
        if is_owned_tag(tag)
    }


def _store_state(
    index: Sist2IndexAdapter,
    data: DocumentData,
    config_hash: str,
    status: str,
    tags: list[str],
) -> None:
    index.set(
        f"{STATE_PREFIX}{data.doc.id}",
        json.dumps(
            {
                "version": STATE_VERSION,
                "doc_version": data.doc.version,
                "input": data.fingerprint,
                "config": config_hash,
                "status": status,
                "tags": _tag_state(tags),
            },
            sort_keys=True,
            separators=(",", ":"),
        ),
    )
