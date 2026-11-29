"""Opt-in acceptance test against the genuine pinned sist2 CLI and index."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
from pathlib import Path

import pytest
import yaml
from sist2 import Sist2Index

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
    # sist2 4.2.3 strips @ while extracting this plain-text fixture. The
    # analyzer is tested directly with the intact synthetic address separately.
    assert "test@example.org" not in extracted
    assert "pii.detected.#dc2626" in tags
    assert "manual.keep.#abcdef" in tags
    assert "clip.image.#123456" in tags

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
    result = _run([str(ROOT / "run.sh"), str(index_path), "--stats"])
    assert _stats(result.stderr)["tagged_documents"] == 1
    with sqlite3.connect(index_path) as connection:
        content = connection.execute(
            "SELECT json_extract(json_data, '$.content') FROM document"
        ).fetchone()[0]
        tags = {row[0] for row in connection.execute("SELECT tag FROM tag")}
    assert "12345678Z" in content
    assert "pii.identity.es_nif.#dc2626" in tags
