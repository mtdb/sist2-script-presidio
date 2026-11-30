"""Fast tests for config, tag ownership and bounded chunking."""

import signal
import threading
from dataclasses import dataclass, replace
from pathlib import Path
from typing import cast

import pytest

from sist2_script_presidio import cli
from sist2_script_presidio.adapter import Document
from sist2_script_presidio.chunking import text_chunks
from sist2_script_presidio.config import Config, ConfigurationError, load_config
from sist2_script_presidio.pipeline import (
    DocumentData,
    _analyze_document,
    _extract_document_fields,
    _new_counters,
    run_pipeline,
)
from sist2_script_presidio.pipeline import IndexError as ScanIndexError
from sist2_script_presidio.tagging import desired_tags, is_owned_tag, merge_tags


def test_example_configuration_is_valid() -> None:
    config = load_config(Path("config.example.yaml"))
    assert config.languages == ("es", "en")
    assert config.analysis.entity_thresholds["ES_PASSPORT"] == 0.05


def test_configuration_rejects_unknown_keys(tmp_path: Path) -> None:
    path = tmp_path / "invalid.yaml"
    path.write_text("schema_version: 1\nunknown: true\n", encoding="utf-8")
    with pytest.raises(ConfigurationError, match="unknown configuration keys"):
        load_config(path)


def test_configuration_rejects_chunks_above_spacy_limit(tmp_path: Path) -> None:
    path = tmp_path / "oversized-chunk.yaml"
    path.write_text("analysis:\n  chunk_chars: 1000001\n", encoding="utf-8")
    with pytest.raises(ConfigurationError, match="spaCy limit"):
        load_config(path)


def test_chunking_covers_long_unicode_and_boundary_text() -> None:
    text = "á" * 105 + " test@example.org " + "界" * 180
    chunks = list(text_chunks(text, chunk_chars=128, overlap_chars=24))
    assert len(chunks) > 2
    assert all(len(chunk) <= 128 for chunk in chunks)
    assert any("test@example.org" in chunk for chunk in chunks)
    covered_until = 0
    for chunk in chunks:
        start = text.find(chunk, max(0, covered_until - 24))
        assert 0 <= start <= covered_until
        covered_until = start + len(chunk)
    assert covered_until == len(text)


def test_plugin_tags_replace_only_owned_categories() -> None:
    existing = [
        "manual.keep.#abcdef",
        "clip.image.#123456",
        "piiish.keep",
        "pii.identity.es_nif.#aaaaaa",
    ]
    result = merge_tags(existing, desired_tags({"EMAIL_ADDRESS"}, "#dc2626"))
    assert result == existing[:3] + [
        "pii.contact.email.#dc2626",
        "pii.detected.#dc2626",
    ]
    assert is_owned_tag("pii.detected.#dc2626")
    assert not is_owned_tag("piiish.detected")
    assert not is_owned_tag("pii.identity.manual")


def test_malformed_tags_are_not_overwritten() -> None:
    with pytest.raises(ValueError, match="must be a list"):
        merge_tags("manual.keep", [])
    with pytest.raises(ValueError, match="entries must be strings"):
        merge_tags(["manual.keep", 3], [])


def test_sigterm_requests_a_clean_pipeline_stop(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def stop_during_run(*_args: object, **kwargs: object) -> dict[str, int]:
        stop_event = kwargs["stop_event"]
        assert isinstance(stop_event, threading.Event)
        signal.raise_signal(signal.SIGTERM)
        return {"failed": 0, "interrupted": int(stop_event.is_set())}

    monkeypatch.setattr(cli, "run_pipeline", stop_during_run)
    assert cli.main(["synthetic.sist2"]) == 1
    assert "interrupted=1" in capsys.readouterr().err


def test_missing_index_fails_without_creating_a_file(tmp_path: Path) -> None:
    index_path = tmp_path / "missing.sist2"
    with pytest.raises(ScanIndexError, match="does not exist"):
        run_pipeline(index_path, Config())
    assert not index_path.exists()


@dataclass
class _StubDocument:
    id: int
    version: int
    json_data: dict[str, object]


class _StubAnalyzer:
    def __init__(self, entities: set[str] | None = None) -> None:
        self.entities = entities or set()
        self.seen: list[str] = []

    def analyze_types(self, text: str) -> set[str]:
        self.seen.append(text)
        if self.entities == {"raise"}:
            raise RuntimeError("synthetic analyzer failure")
        return self.entities


def _document(
    text: str = "", filename: str | None = None, tags: list[str] | None = None
) -> DocumentData:
    json_data: dict[str, object] = {"content": text}
    if filename is not None:
        json_data["name"] = filename
    if tags is not None:
        json_data["tag"] = tags
    doc = _StubDocument(1, 7, json_data)
    return DocumentData(
        doc=cast(Document, doc),
        text=text,
        filename=filename,
        fingerprint="fingerprint",
        old_state={},
        json_tags=tags or [],
        existing_tags=tags or [],
        table_mismatch=False,
    )


def test_malformed_document_fields_are_counted_once() -> None:
    config = Config()
    cases: list[tuple[dict[str, object], str]] = [
        ({"content": b"bytes"}, "malformed_content"),
        ({"name": 3}, "malformed_filename"),
        ({"tag": "pii.detected"}, "malformed_tags"),
        ({"tag": ["pii.detected", 3]}, "malformed_tags"),
    ]
    for json_data, category in cases:
        counters = _new_counters()
        doc = _StubDocument(1, 7, json_data)
        with_filename = replace(
            config,
            analysis=replace(config.analysis, include_filename=True),
        )
        assert _extract_document_fields(doc, with_filename, counters) is None
        assert counters["failed"] == 1
        assert counters[category] == 1
        assert counters["stale_documents"] == 1


def test_valid_document_fields_are_extracted() -> None:
    config = replace(
        Config(), analysis=replace(Config().analysis, include_filename=True)
    )
    doc = _StubDocument(1, 7, {"content": "text", "name": "a.txt", "tag": ["keep"]})
    counters = _new_counters()
    assert _extract_document_fields(doc, config, counters) == (
        "text",
        "a.txt",
        ["keep"],
    )
    assert counters["failed"] == 0


def test_analysis_status_covers_empty_partial_and_success() -> None:
    config = Config()
    counters = _new_counters()
    assert _analyze_document(_document(), config, _StubAnalyzer(), counters) == (
        set(),
        "no_text",
        False,
    )
    assert counters["no_text"] == 1

    short_limit = replace(
        config, analysis=replace(config.analysis, max_document_chars=4)
    )
    counters = _new_counters()
    analyzer = _StubAnalyzer({"EMAIL_ADDRESS"})
    assert _analyze_document(
        _document("long text"), short_limit, analyzer, counters
    ) == ({"EMAIL_ADDRESS"}, "partial", True)
    assert analyzer.seen == ["long"]
    assert counters["partial"] == 1

    counters = _new_counters()
    assert _analyze_document(
        _document("text"), config, _StubAnalyzer({"ES_NIF"}), counters
    ) == ({"ES_NIF"}, "success", False)
    assert counters["analyzed_text"] == 1


def test_analyzer_failure_is_recorded_and_retried() -> None:
    counters = _new_counters()
    result = _analyze_document(
        _document("text"), Config(), _StubAnalyzer({"raise"}), counters
    )
    assert result is None
    assert counters["failed"] == 1
    assert counters["analysis_errors"] == 1
    assert counters["stale_documents"] == 1
