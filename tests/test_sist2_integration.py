"""Opt-in acceptance test against the genuine pinned sist2 CLI and index."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import threading
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import cast

import pytest
import yaml
from sist2 import Sist2Index

from sist2_script_presidio.analyzer import PiiAnalyzer
from sist2_script_presidio.config import Config
from sist2_script_presidio.pipeline import run_pipeline

ROOT = Path(__file__).resolve().parents[1]


def _run(
    command: list[str], cwd: Path | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, check=True, capture_output=True, text=True, cwd=cwd)


def _stats(stderr: str) -> dict[str, int | float]:
    for line in reversed(stderr.splitlines()):
        if line.startswith("{"):
            return json.loads(line)
    raise AssertionError("CLI did not emit its aggregate JSON stats")


class _MarkerAnalyzer:
    def __init__(self, marker: str, entity: str) -> None:
        self.marker = marker
        self.entity = entity

    def analyze_types(self, text: str) -> set[str]:
        return {self.entity} if self.marker in text else set()


def _scan_text(binary: Path, tmp_path: Path, text: str) -> Path:
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    (corpus / "synthetic.txt").write_text(text, encoding="utf-8")
    index_path = tmp_path / "synthetic.sist2"
    _run(
        [
            str(binary),
            "scan",
            "--content-size",
            "65536",
            "--threads",
            "1",
            "-o",
            str(index_path),
            str(corpus),
        ]
    )
    return index_path


def _fake_factory(analyzer: object) -> Callable[[Config], PiiAnalyzer]:
    return cast(Callable[[Config], PiiAnalyzer], lambda _config: analyzer)


def _image_only_pdf(jpeg: bytes, width: int, height: int) -> bytes:
    content = f"q\n{width} 0 0 {height} 0 0 cm\n/Im0 Do\nQ\n".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {width} {height}] "
            "/Resources << /XObject << /Im0 4 0 R >> >> /Contents 5 0 R >>"
        ).encode(),
        (
            b"<< /Type /XObject /Subtype /Image /Width "
            + str(width).encode()
            + b" /Height "
            + str(height).encode()
            + b" /ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode "
            + b"/Length "
            + str(len(jpeg)).encode()
            + b" >>\nstream\n"
            + jpeg
            + b"\nendstream"
        ),
        b"<< /Length "
        + str(len(content)).encode()
        + b" >>\nstream\n"
        + content
        + b"endstream",
    ]
    parts = [b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n"]
    offsets = [0]
    for number, obj in enumerate(objects, 1):
        offsets.append(sum(map(len, parts)))
        parts.append(f"{number} 0 obj\n".encode() + obj + b"\nendobj\n")
    xref_offset = sum(map(len, parts))
    parts.append(b"xref\n0 6\n0000000000 65535 f \n")
    parts.extend(f"{offset:010d} 00000 n \n".encode() for offset in offsets[1:])
    parts.append(
        b"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n"
        + str(xref_offset).encode()
        + b"\n%%EOF\n"
    )
    return b"".join(parts)


def _start_web_for_tag_sync(binary: Path, search_path: Path, index_path: Path) -> None:
    """Exercise sist2 web's tag sync, even when sandbox policy blocks binding."""
    command = [
        str(binary),
        "web",
        "--bind",
        "127.0.0.1:4098",
        "--search-index",
        str(search_path),
        str(index_path),
    ]
    try:
        result = subprocess.run(
            command, capture_output=True, text=True, timeout=3, check=False
        )
        output = result.stdout + result.stderr
    except subprocess.TimeoutExpired as exc:
        output = str(exc.stdout or "") + str(exc.stderr or "")
    assert "Syncing tags" in output


def test_analysis_error_retains_tags_and_retries(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    binary_value = os.environ.get("SIST2_BIN")
    if not binary_value:
        pytest.skip(
            "set SIST2_BIN to run the genuine sist2 integration acceptance test"
        )
    index_path = _scan_text(
        Path(binary_value), tmp_path, "Synthetic retry-marker NIF 12345678Z."
    )
    adapter = Sist2Index(str(index_path))
    try:
        doc = next(adapter.document_iter())
        doc.json_data["tag"] = ["manual.keep.#abcdef", "pii.identity.es_nif.#dc2626"]
        adapter.update_document(doc)
        adapter.sync_tag_table()
        adapter.commit()
    finally:
        adapter.conn.close()

    class FailingAnalyzer:
        def analyze_types(self, _text: str) -> set[str]:
            raise RuntimeError("Synthetic secret test@example.org")

    failed = run_pipeline(
        index_path,
        Config(),
        analyzer_factory=_fake_factory(FailingAnalyzer()),
        progress=lambda _done, _count: None,
    )
    assert failed["failed"] == 1
    assert failed["analysis_errors"] == 1
    assert failed["stale_documents"] == 1
    assert failed["tagged_documents"] == 1
    captured = capsys.readouterr()
    assert "test@example.org" not in captured.out + captured.err
    with sqlite3.connect(index_path) as connection:
        tags = {row[0] for row in connection.execute("SELECT tag FROM tag")}
    assert "pii.identity.es_nif.#dc2626" in tags
    assert "manual.keep.#abcdef" in tags

    retried = run_pipeline(
        index_path,
        Config(),
        analyzer_factory=_fake_factory(
            _MarkerAnalyzer("retry-marker", "EMAIL_ADDRESS")
        ),
        progress=lambda _done, _count: None,
    )
    assert retried["failed"] == 0
    with sqlite3.connect(index_path) as connection:
        tags = {row[0] for row in connection.execute("SELECT tag FROM tag")}
    assert "pii.identity.es_nif.#dc2626" not in tags
    assert "pii.contact.email.#dc2626" in tags
    assert "manual.keep.#abcdef" in tags


def test_same_version_content_change_invalidates_cached_analysis(
    tmp_path: Path,
) -> None:
    binary_value = os.environ.get("SIST2_BIN")
    if not binary_value:
        pytest.skip(
            "set SIST2_BIN to run the genuine sist2 integration acceptance test"
        )
    index_path = _scan_text(
        Path(binary_value), tmp_path, "Synthetic first-marker content."
    )
    initial = run_pipeline(
        index_path,
        Config(),
        analyzer_factory=_fake_factory(_MarkerAnalyzer("first-marker", "ES_NIF")),
        progress=lambda _done, _count: None,
    )
    assert initial["analyzed"] == 1

    adapter = Sist2Index(str(index_path))
    try:
        doc = next(adapter.document_iter())
        document_version = doc.version
        doc.json_data["content"] = "Synthetic second-marker content."
        adapter.update_document(doc)
        adapter.commit()
    finally:
        adapter.conn.close()
    with sqlite3.connect(index_path) as connection:
        version_after_edit = connection.execute(
            "SELECT version FROM document"
        ).fetchone()[0]
    assert version_after_edit == document_version

    changed = run_pipeline(
        index_path,
        Config(),
        analyzer_factory=_fake_factory(
            _MarkerAnalyzer("second-marker", "EMAIL_ADDRESS")
        ),
        progress=lambda _done, _count: None,
    )
    assert changed["analyzed"] == 1
    assert changed["cache_hits"] == 0
    with sqlite3.connect(index_path) as connection:
        tags = {row[0] for row in connection.execute("SELECT tag FROM tag")}
    assert "pii.identity.es_nif.#dc2626" not in tags
    assert "pii.contact.email.#dc2626" in tags


def test_stop_request_commits_current_batch_and_leaves_later_docs_unvisited(
    tmp_path: Path,
) -> None:
    binary_value = os.environ.get("SIST2_BIN")
    if not binary_value:
        pytest.skip(
            "set SIST2_BIN to run the genuine sist2 integration acceptance test"
        )
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    for name in ("one.txt", "two.txt"):
        (corpus / name).write_text("Synthetic signal-marker text.", encoding="utf-8")
    index_path = tmp_path / "synthetic.sist2"
    _run(
        [
            binary_value,
            "scan",
            "--content-size",
            "65536",
            "--threads",
            "1",
            "-o",
            str(index_path),
            str(corpus),
        ]
    )
    stop_event = threading.Event()

    def request_stop(done: int, _count: int) -> None:
        if done == 1:
            stop_event.set()

    stats = run_pipeline(
        index_path,
        Config(),
        analyzer_factory=_fake_factory(_MarkerAnalyzer("signal-marker", "ES_NIF")),
        progress=request_stop,
        stop_event=stop_event,
    )
    assert stats["visited"] == 1
    assert stats["interrupted"] == 1
    with sqlite3.connect(index_path) as connection:
        tagged_count = connection.execute(
            "SELECT COUNT(DISTINCT id) FROM tag WHERE tag = ?",
            ("pii.detected.#dc2626",),
        ).fetchone()[0]
    assert tagged_count == 1

    resumed = run_pipeline(
        index_path,
        Config(),
        analyzer_factory=_fake_factory(_MarkerAnalyzer("signal-marker", "ES_NIF")),
        progress=lambda _done, _count: None,
    )
    assert resumed["interrupted"] == 0
    assert resumed["cache_hits"] == 1
    assert resumed["analyzed"] == 1
    with sqlite3.connect(index_path) as connection:
        tagged_count = connection.execute(
            "SELECT COUNT(DISTINCT id) FROM tag WHERE tag = ?",
            ("pii.detected.#dc2626",),
        ).fetchone()[0]
    assert tagged_count == 2


def test_partial_analysis_keeps_old_positive_tags_and_is_retried(
    tmp_path: Path,
) -> None:
    binary_value = os.environ.get("SIST2_BIN")
    if not binary_value:
        pytest.skip(
            "set SIST2_BIN to run the genuine sist2 integration acceptance test"
        )
    text = "Synthetic header. " + ("ordinary filler " * 100) + "NIF 12345678Z."
    index_path = _scan_text(Path(binary_value), tmp_path, text)
    initial = run_pipeline(
        index_path,
        Config(),
        analyzer_factory=_fake_factory(_MarkerAnalyzer("12345678Z", "ES_NIF")),
        progress=lambda _done, _count: None,
    )
    assert initial["tagged_documents"] == 1

    defaults = Config()
    partial_config = replace(
        defaults,
        analysis=replace(defaults.analysis, max_document_chars=64),
    )
    partial = run_pipeline(
        index_path,
        partial_config,
        analyzer_factory=_fake_factory(_MarkerAnalyzer("12345678Z", "ES_NIF")),
        progress=lambda _done, _count: None,
    )
    assert partial["partial"] == 1
    assert partial["tagged_documents"] == 1
    with sqlite3.connect(index_path) as connection:
        tags = {row[0] for row in connection.execute("SELECT tag FROM tag")}
    assert "pii.identity.es_nif.#dc2626" in tags

    repeated = run_pipeline(
        index_path,
        partial_config,
        analyzer_factory=_fake_factory(_MarkerAnalyzer("12345678Z", "ES_NIF")),
        progress=lambda _done, _count: None,
    )
    assert repeated["analyzed"] == 1
    assert repeated["cache_hits"] == 0


def test_empty_index_completes_without_failures(tmp_path: Path) -> None:
    binary_value = os.environ.get("SIST2_BIN")
    if not binary_value:
        pytest.skip(
            "set SIST2_BIN to run the genuine sist2 integration acceptance test"
        )
    corpus = tmp_path / "empty-corpus"
    corpus.mkdir()
    index_path = tmp_path / "empty.sist2"
    _run(
        [
            binary_value,
            "scan",
            "--content-size",
            "65536",
            "--threads",
            "1",
            "-o",
            str(index_path),
            str(corpus),
        ]
    )
    progress: list[tuple[int, int]] = []
    stats = run_pipeline(
        index_path,
        Config(),
        analyzer_factory=_fake_factory(_MarkerAnalyzer("none", "ES_NIF")),
        progress=lambda done, count: progress.append((done, count)),
    )
    assert stats["visited"] == 0
    assert stats["failed"] == 0
    assert progress[-1] == (0, 0)


def test_genuine_index_tags_filter_cache_and_removal(tmp_path: Path) -> None:
    binary_value = os.environ.get("SIST2_BIN")
    if not binary_value:
        pytest.skip(
            "set SIST2_BIN to run the genuine sist2 integration acceptance test"
        )
    binary = Path(binary_value)
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    source = corpus / "synthetic.txt"
    source.write_text(
        "Contact test@example.org. NIF 12345678Z. Pasaporte AAA123456.\n",
        encoding="utf-8",
    )
    index_path = tmp_path / "synthetic.sist2"
    search_path = tmp_path / "search.sist2"
    _run(
        [
            str(binary),
            "scan",
            "--content-size",
            "65536",
            "--threads",
            "1",
            "-o",
            str(index_path),
            str(corpus),
        ]
    )

    adapter = Sist2Index(str(index_path))
    try:
        doc = next(adapter.document_iter())
        doc.json_data["tag"] = ["manual.keep.#abcdef", "clip.image.#123456"]
        adapter.update_document(doc)
        adapter.sync_tag_table()
        adapter.commit()
        original_metadata = adapter.conn.execute(
            "SELECT mtime, size FROM document WHERE id = ?", (doc.id,)
        ).fetchone()
        embedding_value = b"\x00\x00\x80?"
        adapter.conn.execute(
            "INSERT INTO model (id, name, url, path, size, type) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (1, "synthetic", None, "synthetic.embedding", len(embedding_value), "flat"),
        )
        adapter.conn.execute(
            "INSERT INTO embedding (id, model_id, start, end, embedding) "
            "VALUES (?, ?, ?, ?, ?)",
            (doc.id, 1, 0, None, embedding_value),
        )
        adapter.commit()
    finally:
        adapter.conn.close()

    runner = str(ROOT / "run.sh")
    first = _run([runner, str(index_path), "--stats"])
    assert "test@example.org" not in first.stdout + first.stderr
    assert _stats(first.stderr)["updated_tags"] == 1

    with sqlite3.connect(index_path) as connection:
        assert (
            connection.execute("SELECT mtime, size FROM document").fetchone()
            == original_metadata
        )
        extracted = connection.execute(
            "SELECT json_extract(json_data, '$.content') FROM document"
        ).fetchone()[0]
        tags = {row[0] for row in connection.execute("SELECT tag FROM tag")}
        embedding_after_run = connection.execute(
            "SELECT model_id, start, end, embedding FROM embedding"
        ).fetchone()
    # sist2 4.2.3 strips @ while extracting this plain-text fixture. The
    # analyzer is tested directly with the intact synthetic address separately.
    assert "test@example.org" not in extracted
    assert "pii.detected.#dc2626" in tags
    assert "manual.keep.#abcdef" in tags
    assert "clip.image.#123456" in tags
    assert embedding_after_run == (1, 0, None, b"\x00\x00\x80?")

    second = _run([runner, str(index_path), "--stats"])
    assert _stats(second.stderr)["cache_hits"] == 1
    assert _stats(second.stderr)["tagged_documents"] == 1
    forced = _run([runner, str(index_path), "--force", "--stats"])
    assert _stats(forced.stderr)["analyzed"] == 1
    assert _stats(forced.stderr)["cache_hits"] == 0
    _run(
        [
            str(binary),
            "sqlite-index",
            str(index_path),
            "--search-index",
            str(search_path),
        ]
    )
    _start_web_for_tag_sync(binary, search_path, index_path)
    with sqlite3.connect(search_path) as connection:
        filtered = {
            row[0]
            for row in connection.execute(
                "SELECT tag FROM tag WHERE tag LIKE 'pii.detected.%'"
            )
        }
    assert filtered == {"pii.detected.#dc2626"}

    config_data = yaml.safe_load(
        (ROOT / "config.example.yaml").read_text(encoding="utf-8")
    )
    config_data["analysis"]["entities"].remove("ES_NIF")
    config_path = tmp_path / "config-without-nif.yaml"
    config_path.write_text(yaml.safe_dump(config_data), encoding="utf-8")
    changed_config = _run(
        [runner, str(index_path), "--config", str(config_path), "--stats"]
    )
    assert _stats(changed_config.stderr)["analyzed"] == 1
    with sqlite3.connect(index_path) as connection:
        tags = {row[0] for row in connection.execute("SELECT tag FROM tag")}
    assert "pii.identity.es_nif.#dc2626" not in tags

    # The pinned sqlite-index refresh applies plugin-only metadata changes even
    # though the scanner version did not advance.
    _run(
        [
            str(binary),
            "sqlite-index",
            str(index_path),
            "--search-index",
            str(search_path),
        ]
    )
    _start_web_for_tag_sync(binary, search_path, index_path)
    with sqlite3.connect(search_path) as connection:
        search_tags_after_config = {
            row[0]
            for row in connection.execute(
                "SELECT tag FROM tag WHERE tag LIKE 'pii.identity.es_nif.%'"
            )
        }
    assert not search_tags_after_config

    before_dry_run = hashlib.sha256(index_path.read_bytes()).hexdigest()
    _run([runner, str(index_path), "--dry-run", "--force"])
    assert hashlib.sha256(index_path.read_bytes()).hexdigest() == before_dry_run

    source.write_text(
        "Synthetic replacement text with no selected PII.\n", encoding="utf-8"
    )
    _run(
        [
            str(binary),
            "scan",
            "--incremental",
            "--content-size",
            "65536",
            "--threads",
            "1",
            "-o",
            str(index_path),
            str(corpus),
        ]
    )
    removal = _run([runner, str(index_path), "--stats"])
    assert _stats(removal.stderr)["tagged_documents"] == 0
    _run(
        [
            str(binary),
            "sqlite-index",
            str(index_path),
            "--search-index",
            str(search_path),
        ]
    )
    _start_web_for_tag_sync(binary, search_path, index_path)
    with sqlite3.connect(index_path) as connection:
        remaining = {row[0] for row in connection.execute("SELECT tag FROM tag")}
    with sqlite3.connect(search_path) as connection:
        filtered = {
            row[0]
            for row in connection.execute(
                "SELECT tag FROM tag WHERE tag LIKE 'pii.detected.%'"
            )
        }
    assert not any(tag.startswith("pii.") for tag in remaining)
    assert not filtered
    assert "manual.keep.#abcdef" in remaining
    assert "clip.image.#123456" in remaining


def test_genuine_sist2_ocr_content_is_analyzed(tmp_path: Path) -> None:
    binary_value = os.environ.get("SIST2_BIN")
    tessdata_value = os.environ.get("SIST2_TESSDATA")
    image_tool = shutil.which("magick")
    if not binary_value or not tessdata_value or not image_tool:
        pytest.skip(
            "set SIST2_BIN and SIST2_TESSDATA and install ImageMagick "
            "for OCR acceptance"
        )
    tessdata_source = Path(tessdata_value) / "eng.traineddata"
    assert tessdata_source.is_file(), "SIST2_TESSDATA must contain eng.traineddata"

    scan_root = tmp_path / "scan-runtime"
    tessdata = scan_root / "tessdata"
    corpus = tmp_path / "ocr-corpus"
    scan_root.mkdir()
    tessdata.mkdir()
    corpus.mkdir()
    shutil.copyfile(tessdata_source, tessdata / "eng.traineddata")
    image_path = corpus / "synthetic.png"
    _run(
        [
            image_tool,
            "-size",
            "1400x300",
            "xc:white",
            "-font",
            "DejaVu-Sans",
            "-fill",
            "black",
            "-pointsize",
            "54",
            "-gravity",
            "center",
            "-annotate",
            "+0+0",
            "Synthetic record. NIF 12345678Z. AAA123456.",
            str(image_path),
        ]
    )
    index_path = tmp_path / "ocr.sist2"
    _run(
        [
            binary_value,
            "scan",
            "--ocr-images",
            "--ocr-lang",
            "eng",
            "--content-size",
            "65536",
            "--threads",
            "1",
            "-o",
            str(index_path),
            str(corpus),
        ],
        cwd=scan_root,
    )
    adapter = Sist2Index(str(index_path))
    try:
        doc = next(adapter.document_iter())
        doc.json_data["tag"] = ["manual.ocr.#abcdef", "clip.ocr.#123456"]
        adapter.update_document(doc)
        adapter.sync_tag_table()
        adapter.commit()
    finally:
        adapter.conn.close()

    result = _run([str(ROOT / "run.sh"), str(index_path), "--stats"])
    assert _stats(result.stderr)["tagged_documents"] == 1
    with sqlite3.connect(index_path) as connection:
        content = connection.execute(
            "SELECT json_extract(json_data, '$.content') FROM document"
        ).fetchone()[0]
        tags = {row[0] for row in connection.execute("SELECT tag FROM tag")}
    assert "12345678Z" in content
    assert "pii.identity.es_nif.#dc2626" in tags
    assert "manual.ocr.#abcdef" in tags
    assert "clip.ocr.#123456" in tags

    repeated = _run([str(ROOT / "run.sh"), str(index_path), "--stats"])
    assert _stats(repeated.stderr)["cache_hits"] == 1

    search_path = tmp_path / "ocr-search.sist2"
    _run(
        [
            binary_value,
            "sqlite-index",
            str(index_path),
            "--search-index",
            str(search_path),
        ]
    )
    _start_web_for_tag_sync(Path(binary_value), search_path, index_path)
    with sqlite3.connect(search_path) as connection:
        matches = connection.execute(
            "SELECT document_index.name FROM document_index "
            "JOIN tag ON tag.id = document_index.id "
            "WHERE tag.tag = ?",
            ("pii.identity.es_nif.#dc2626",),
        ).fetchall()
    assert matches == [("synthetic",)]

    _run(
        [
            image_tool,
            "-size",
            "1400x300",
            "xc:white",
            "-font",
            "DejaVu-Sans",
            "-fill",
            "black",
            "-pointsize",
            "54",
            "-gravity",
            "center",
            "-annotate",
            "+0+0",
            "Synthetic record. No selected identifiers.",
            str(image_path),
        ]
    )
    _run(
        [
            binary_value,
            "scan",
            "--incremental",
            "--ocr-images",
            "--ocr-lang",
            "eng",
            "--content-size",
            "65536",
            "--threads",
            "1",
            "-o",
            str(index_path),
            str(corpus),
        ],
        cwd=scan_root,
    )
    removal = _run([str(ROOT / "run.sh"), str(index_path), "--stats"])
    assert _stats(removal.stderr)["tagged_documents"] == 0
    with sqlite3.connect(index_path) as connection:
        tags = {row[0] for row in connection.execute("SELECT tag FROM tag")}
    assert not any(tag.startswith("pii.") for tag in tags)
    assert "manual.ocr.#abcdef" in tags
    assert "clip.ocr.#123456" in tags

    _run(
        [
            binary_value,
            "sqlite-index",
            str(index_path),
            "--search-index",
            str(search_path),
        ]
    )
    _start_web_for_tag_sync(Path(binary_value), search_path, index_path)
    with sqlite3.connect(search_path) as connection:
        matches = connection.execute(
            "SELECT document_index.name FROM document_index "
            "JOIN tag ON tag.id = document_index.id "
            "WHERE tag.tag = ?",
            ("pii.identity.es_nif.#dc2626",),
        ).fetchall()
    assert not matches


def test_genuine_sist2_scanned_pdf_ocr_is_analyzed(tmp_path: Path) -> None:
    binary_value = os.environ.get("SIST2_BIN")
    tessdata_value = os.environ.get("SIST2_TESSDATA")
    image_tool = shutil.which("magick")
    if not binary_value or not tessdata_value or not image_tool:
        pytest.skip(
            "set SIST2_BIN and SIST2_TESSDATA and install ImageMagick "
            "for OCR acceptance"
        )
    tessdata_source = Path(tessdata_value) / "eng.traineddata"
    assert tessdata_source.is_file(), "SIST2_TESSDATA must contain eng.traineddata"

    scan_root = tmp_path / "scan-runtime"
    (scan_root / "tessdata").mkdir(parents=True)
    shutil.copyfile(tessdata_source, scan_root / "tessdata/eng.traineddata")
    corpus = tmp_path / "pdf-corpus"
    corpus.mkdir()
    jpeg_path = tmp_path / "synthetic.jpg"
    _run(
        [
            image_tool,
            "-size",
            "1400x300",
            "xc:white",
            "-font",
            "DejaVu-Sans",
            "-fill",
            "black",
            "-pointsize",
            "54",
            "-gravity",
            "center",
            "-annotate",
            "+0+0",
            "Synthetic PDF record. Phone 612345678.",
            str(jpeg_path),
        ]
    )
    (corpus / "synthetic.pdf").write_bytes(
        _image_only_pdf(jpeg_path.read_bytes(), 1400, 300)
    )
    index_path = tmp_path / "synthetic-pdf.sist2"
    _run(
        [
            binary_value,
            "scan",
            "--ocr-ebooks",
            "--ocr-lang",
            "eng",
            "--content-size",
            "65536",
            "--threads",
            "1",
            "-o",
            str(index_path),
            str(corpus),
        ],
        cwd=scan_root,
    )
    result = _run([str(ROOT / "run.sh"), str(index_path), "--stats"])
    assert _stats(result.stderr)["tagged_documents"] == 1
    with sqlite3.connect(index_path) as connection:
        content = connection.execute(
            "SELECT json_extract(json_data, '$.content') FROM document"
        ).fetchone()[0]
        tags = {row[0] for row in connection.execute("SELECT tag FROM tag")}
    assert "612345678" in content
    assert "pii.contact.phone.#dc2626" in tags
