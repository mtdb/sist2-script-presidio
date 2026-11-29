"""Fast tests for config, tag ownership and bounded chunking."""

from pathlib import Path

import pytest

from sist2_script_presidio.chunking import text_chunks
from sist2_script_presidio.config import ConfigurationError, load_config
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
