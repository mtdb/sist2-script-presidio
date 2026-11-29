"""Incremental document enrichment using the sist2 Python adapter."""

from __future__ import annotations

import base64
import fcntl
import hashlib
import hmac
import importlib.metadata
import json
import os
import secrets
import shutil
import tempfile
import time
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from sist2_script_presidio.adapter import Sist2IndexAdapter, print_sist2_progress
from sist2_script_presidio.analyzer import PiiAnalyzer
from sist2_script_presidio.chunking import text_chunks
from sist2_script_presidio.config import Config
from sist2_script_presidio.tagging import desired_tags, is_owned_tag, merge_tags

STATE_PREFIX = "presidio:v1:doc:"
META_KEY = "presidio:v1:meta"
STATE_VERSION = 1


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
        import sqlite3

        fd = os.open(target, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
        os.close(fd)
        source_uri = f"{source.resolve().as_uri()}?mode=ro"
        with (
            sqlite3.connect(source_uri, uri=True) as src,
            sqlite3.connect(target) as dst,
        ):
            src.backup(dst)
    except Exception:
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
) -> dict[str, int | float]:
    """Analyze and tag an index, returning aggregate counters only."""
    started = time.monotonic()
    analyzer = analyzer_factory(config)
    if not index_path.is_file():
        raise IndexError("index path does not exist or is not a regular file")
    import sqlite3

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
            for table, required in required_columns.items():
                columns = {
                    row[1]
                    for row in check.execute(f"PRAGMA table_info({table})").fetchall()
                }
                if not required.issubset(columns):
                    raise IndexError(
                        "file does not contain a supported sist2 scan index"
                    )
    except sqlite3.Error as exc:
        raise IndexError("index is not a readable SQLite database") from exc

    with _index_lock(index_path):
        return _run_locked(
            index_path, config, analyzer, force, dry_run, progress, started
        )


def _run_locked(
    index_path: Path,
    config: Config,
    analyzer: PiiAnalyzer,
    force: bool,
    dry_run: bool,
    progress: Callable[[int, int], None],
    started: float,
) -> dict[str, int | float]:
    working_path = _secure_backup(index_path) if dry_run else index_path
    counters: Counter[str] = Counter(
        {
            key: 0
            for key in (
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
                "state_invalidated",
            )
        }
    )
    batch_size = config.processing.commit_batch_size
    index: Sist2IndexAdapter | None = None
    try:
        index = Sist2IndexAdapter(working_path)
        index.conn.execute(f"PRAGMA busy_timeout={config.processing.busy_timeout_ms}")
        total = index.document_count()
        key = _index_key(index)
        config_hash = _config_fingerprint(config)
        descriptor_id = str(index.descriptor.id)
        meta_raw = index.get(META_KEY)
        try:
            meta: dict[str, Any] = json.loads(meta_raw) if meta_raw else {}
        except json.JSONDecodeError:
            meta = {}
        if meta and (
            meta.get("index_id") != descriptor_id or meta.get("schema") != STATE_VERSION
        ):
            # The adapter has no delete API; ignore the old per-document states.
            counters["state_invalidated"] += 1
        identity_valid = bool(meta) and (
            meta.get("index_id") == descriptor_id
            and meta.get("schema") == STATE_VERSION
        )
        current_meta = {
            "schema": STATE_VERSION,
            "index_id": descriptor_id,
            "config": config_hash,
        }
        index.set(META_KEY, json.dumps(current_meta, sort_keys=True))

        pending = 0
        batch_changed = False
        for doc in index.document_iter():
            counters["visited"] += 1
            content = doc.json_data.get("content")
            if content is not None and not isinstance(content, str):
                counters["failed"] += 1
                counters["malformed_content"] += 1
                progress(counters["visited"], total)
                if counters["failed"] >= config.processing.max_error_count:
                    break
                continue
            text = content or ""
            filename: str | None = None
            if config.analysis.include_filename:
                name = doc.json_data.get("name")
                if name is not None and not isinstance(name, str):
                    counters["failed"] += 1
                    counters["malformed_filename"] += 1
                    progress(counters["visited"], total)
                    if counters["failed"] >= config.processing.max_error_count:
                        break
                    continue
                filename = name
            fingerprint = _input_fingerprint(
                key, text, filename if config.analysis.include_filename else None
            )
            old_state_raw = index.get(f"{STATE_PREFIX}{doc.id}")
            try:
                old_state: dict[str, Any] = (
                    json.loads(old_state_raw) if old_state_raw else {}
                )
            except json.JSONDecodeError:
                old_state = {}
            json_tags = doc.json_data.get("tag")
            if json_tags is not None and not isinstance(json_tags, list):
                counters["failed"] += 1
                counters["malformed_tags"] += 1
                progress(counters["visited"], total)
                if counters["failed"] >= config.processing.max_error_count:
                    break
                continue
            try:
                merge_tags(json_tags or [], [])
            except ValueError:
                counters["failed"] += 1
                counters["malformed_tags"] += 1
                progress(counters["visited"], total)
                if counters["failed"] >= config.processing.max_error_count:
                    break
                continue
            table_tags = index.document_tags(doc.id)
            existing_tags = list(dict.fromkeys((json_tags or []) + table_tags))
            tag_table_mismatch = set(json_tags or []) != set(table_tags)
            state_matches = (
                not force
                and identity_valid
                and old_state.get("status") in {"success", "no_text"}
                and old_state.get("input") == fingerprint
                and old_state.get("config") == config_hash
                and old_state.get("doc_version") == doc.version
                and old_state.get("tags") == _tag_state(json_tags or [])
                and set(json_tags or []) == set(table_tags)
            )
            if state_matches:
                counters["cache_hits"] += 1
                counters["tagged_documents"] += int(
                    any(is_owned_tag(tag) for tag in (json_tags or []))
                )
                progress(counters["visited"], total)
                continue

            counters["analyzed"] += 1
            analysis_fields: list[str] = []
            if not text.strip():
                entity_types: set[str] = set()
                status = "no_text"
                counters["no_text"] += 1
                partial = False
            else:
                analyzed_text = text
                partial = bool(
                    config.analysis.max_document_chars
                    and len(text) > config.analysis.max_document_chars
                )
                if partial:
                    analyzed_text = text[: config.analysis.max_document_chars]
                analysis_fields.append(analyzed_text)
                status = "partial" if partial else "success"
                counters["partial"] += int(partial)
                counters["analyzed_text"] += 1
            if filename:
                analysis_fields.append(filename)
            entity_types = set()
            try:
                for field_text in analysis_fields:
                    entity_types.update(_analyze_field(analyzer, field_text, config))
            except Exception:
                counters["failed"] += 1
                counters["analysis_errors"] += 1
                progress(counters["visited"], total)
                if counters["failed"] >= config.processing.max_error_count:
                    break
                continue
            desired = desired_tags(entity_types, config.tags.color)
            if partial:
                prior_owned = [
                    f"{tag.split('.#', 1)[0]}.{config.tags.color}"
                    for tag in (existing_tags or [])
                    if is_owned_tag(tag)
                ]
                desired = sorted(set(desired) | set(prior_owned))
            new_tags = merge_tags(existing_tags, desired)
            if new_tags != (json_tags or []):
                doc.json_data["tag"] = new_tags
                index.update_document(doc)
                counters["updated_tags"] += 1
                batch_changed = True
            elif tag_table_mismatch:
                batch_changed = True
            counters["tagged_documents"] += int(bool(entity_types))
            index.set(
                f"{STATE_PREFIX}{doc.id}",
                json.dumps(
                    {
                        "version": STATE_VERSION,
                        "doc_version": doc.version,
                        "input": fingerprint,
                        "config": config_hash,
                        "status": status,
                        "tags": _tag_state(new_tags),
                    },
                    sort_keys=True,
                    separators=(",", ":"),
                ),
            )
            pending += 1
            if pending >= batch_size:
                if batch_changed:
                    index.sync_tag_table()
                index.commit()
                pending = 0
                batch_changed = False
            progress(counters["visited"], total)

        if pending:
            if batch_changed:
                index.sync_tag_table()
            index.commit()
        progress(counters["visited"], total)
        summary: dict[str, int | float] = dict(counters)
        summary["duration_seconds"] = round(time.monotonic() - started, 3)
        return summary
    finally:
        if index is not None:
            index.conn.close()
        if dry_run:
            shutil.rmtree(working_path.parent, ignore_errors=True)
