"""Configuration loading and validation."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


class ConfigurationError(ValueError):
    """Raised when a user configuration is invalid."""


MAX_SPACY_CHUNK_CHARS = 1_000_000


@dataclass(frozen=True)
class NLPConfig:
    models: dict[str, str] = field(
        default_factory=lambda: {"es": "es_core_news_md", "en": "en_core_web_sm"}
    )
    device: str = "cpu"


@dataclass(frozen=True)
class AnalysisConfig:
    entities: tuple[str, ...] = (
        "PERSON",
        "EMAIL_ADDRESS",
        "PHONE_NUMBER",
        "IBAN_CODE",
        "CREDIT_CARD",
        "ES_NIF",
        "ES_NIE",
        "ES_PASSPORT",
    )
    score_threshold: float = 0.60
    entity_thresholds: dict[str, float] = field(
        default_factory=lambda: {"EMAIL_ADDRESS": 0.5, "ES_PASSPORT": 0.05}
    )
    phone_regions: tuple[str, ...] = ("ES", "US", "GB")
    chunk_chars: int = 12000
    overlap_chars: int = 512
    max_document_chars: int = 0
    include_filename: bool = False


@dataclass(frozen=True)
class TagConfig:
    color: str = "#dc2626"


@dataclass(frozen=True)
class ProcessingConfig:
    commit_batch_size: int = 32
    busy_timeout_ms: int = 5000
    max_error_count: int = 50


@dataclass(frozen=True)
class Config:
    schema_version: int = 1
    languages: tuple[str, ...] = ("es", "en")
    nlp: NLPConfig = field(default_factory=NLPConfig)
    analysis: AnalysisConfig = field(default_factory=AnalysisConfig)
    tags: TagConfig = field(default_factory=TagConfig)
    processing: ProcessingConfig = field(default_factory=ProcessingConfig)


def _mapping(value: Any, name: str, allowed: set[str]) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ConfigurationError(f"{name} must be a mapping")
    unknown = set(value) - allowed
    if unknown:
        raise ConfigurationError(
            f"unknown {name} keys: {', '.join(sorted(map(str, unknown)))}"
        )
    return value


def _threshold(value: Any, name: str) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not 0 <= value <= 1
    ):
        raise ConfigurationError(f"{name} must be between 0 and 1")
    return float(value)


def _load_languages(root: dict[str, Any], defaults: Config) -> tuple[str, ...]:
    languages = root.get("languages", defaults.languages)
    if not isinstance(languages, list | tuple) or not languages:
        raise ConfigurationError("languages must be a nonempty list")
    values = tuple(languages)
    if any(not isinstance(language, str) for language in values):
        raise ConfigurationError("languages must contain only language codes")
    if len(set(values)) != len(values) or set(values) - {"en", "es"}:
        raise ConfigurationError(
            "languages must contain unique supported values: en, es"
        )
    return values


def _load_nlp(
    root: dict[str, Any], languages: tuple[str, ...], defaults: Config
) -> NLPConfig:
    raw = _mapping(root.get("nlp", {}), "nlp", {"models", "device"})
    model_defaults = {language: defaults.nlp.models[language] for language in languages}
    models = raw.get("models", model_defaults)
    if not isinstance(models, dict) or set(models) != set(languages):
        raise ConfigurationError(
            "nlp.models must map every configured language exactly once"
        )
    if any(not isinstance(model, str) or not model for model in models.values()):
        raise ConfigurationError("nlp.models values must be nonempty model names")
    device = raw.get("device", "cpu")
    if device != "cpu":
        raise ConfigurationError("only CPU inference is supported")
    return NLPConfig(dict(models), device)


def _load_analysis(root: dict[str, Any], defaults: Config) -> AnalysisConfig:
    raw = _mapping(
        root.get("analysis", {}),
        "analysis",
        {
            "entities",
            "score_threshold",
            "entity_thresholds",
            "phone_regions",
            "chunk_chars",
            "overlap_chars",
            "max_document_chars",
            "include_filename",
        },
    )
    entities = _entities(raw, defaults)
    thresholds = _entity_thresholds(raw, entities, defaults)
    regions = _phone_regions(raw, defaults)
    chunk_chars, overlap, max_chars = _chunk_settings(raw, defaults)
    score_threshold = _threshold(
        raw.get("score_threshold", defaults.analysis.score_threshold), "score_threshold"
    )
    include_filename = raw.get("include_filename", defaults.analysis.include_filename)
    if not isinstance(include_filename, bool):
        raise ConfigurationError("include_filename must be boolean")
    return AnalysisConfig(
        entities,
        score_threshold,
        thresholds,
        regions,
        chunk_chars,
        overlap,
        max_chars,
        include_filename,
    )


def _entities(raw: dict[str, Any], defaults: Config) -> tuple[str, ...]:
    entities = raw.get("entities", defaults.analysis.entities)
    if (
        not isinstance(entities, list | tuple)
        or not entities
        or any(not isinstance(item, str) for item in entities)
        or len(set(entities)) != len(entities)
    ):
        raise ConfigurationError("analysis.entities must be a nonempty list of names")
    return tuple(entities)


def _entity_thresholds(
    raw: dict[str, Any], entities: tuple[str, ...], defaults: Config
) -> dict[str, float]:
    default_thresholds = {
        entity: threshold
        for entity, threshold in {"EMAIL_ADDRESS": 0.5, "ES_PASSPORT": 0.05}.items()
        if entity in entities
    }
    entity_thresholds = raw.get("entity_thresholds", default_thresholds)
    if not isinstance(entity_thresholds, dict) or set(entity_thresholds) - set(
        entities
    ):
        raise ConfigurationError(
            "entity_thresholds may only override configured entities"
        )
    entity_thresholds = {
        key: _threshold(value, key) for key, value in entity_thresholds.items()
    }
    return entity_thresholds


def _phone_regions(raw: dict[str, Any], defaults: Config) -> tuple[str, ...]:
    phone_regions = raw.get("phone_regions", defaults.analysis.phone_regions)
    if (
        not isinstance(phone_regions, list | tuple)
        or not phone_regions
        or any(
            not isinstance(x, str) or not re.fullmatch(r"[A-Z]{2}", x)
            for x in phone_regions
        )
    ):
        raise ConfigurationError(
            "phone_regions must be two-letter uppercase region codes"
        )
    return tuple(phone_regions)


def _chunk_settings(raw: dict[str, Any], defaults: Config) -> tuple[int, int, int]:
    chunk_chars = raw.get("chunk_chars", defaults.analysis.chunk_chars)
    overlap_chars = raw.get("overlap_chars", defaults.analysis.overlap_chars)
    max_document_chars = raw.get(
        "max_document_chars", defaults.analysis.max_document_chars
    )
    if (
        isinstance(chunk_chars, bool)
        or not isinstance(chunk_chars, int)
        or not 128 <= chunk_chars <= MAX_SPACY_CHUNK_CHARS
    ):
        raise ConfigurationError(
            "chunk_chars must be between 128 and the spaCy limit of 1000000"
        )
    if (
        isinstance(overlap_chars, bool)
        or not isinstance(overlap_chars, int)
        or not 0 <= overlap_chars < chunk_chars
    ):
        raise ConfigurationError(
            "overlap_chars must satisfy 0 <= overlap_chars < chunk_chars"
        )
    if (
        isinstance(max_document_chars, bool)
        or not isinstance(max_document_chars, int)
        or max_document_chars < 0
    ):
        raise ConfigurationError("max_document_chars must be a nonnegative integer")
    return chunk_chars, overlap_chars, max_document_chars


def _load_tags(root: dict[str, Any], defaults: Config) -> TagConfig:
    tags_raw = _mapping(root.get("tags", {}), "tags", {"color"})
    color = tags_raw.get("color", defaults.tags.color)
    if not isinstance(color, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
        raise ConfigurationError("tags.color must use #RRGGBB format")
    return TagConfig(color)


def _load_processing(root: dict[str, Any], defaults: Config) -> ProcessingConfig:
    processing_raw = _mapping(
        root.get("processing", {}),
        "processing",
        {"commit_batch_size", "busy_timeout_ms", "max_error_count"},
    )
    processing_values = []
    for name, default in (
        ("commit_batch_size", defaults.processing.commit_batch_size),
        ("busy_timeout_ms", defaults.processing.busy_timeout_ms),
        ("max_error_count", defaults.processing.max_error_count),
    ):
        value = processing_raw.get(name, default)
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise ConfigurationError(f"processing.{name} must be a positive integer")
        processing_values.append(value)

    return ProcessingConfig(*processing_values)


def load_config(path: Path | None) -> Config:
    """Load defaults or a strict YAML configuration."""
    if path is None:
        return Config()
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigurationError("configuration cannot be read as valid YAML") from exc
    root = _mapping(
        raw or {},
        "configuration",
        {"schema_version", "languages", "nlp", "analysis", "tags", "processing"},
    )
    defaults = Config()
    schema_version = root.get("schema_version", defaults.schema_version)
    if isinstance(schema_version, bool) or schema_version != defaults.schema_version:
        raise ConfigurationError("schema_version must be 1")
    languages = _load_languages(root, defaults)
    return Config(
        schema_version=defaults.schema_version,
        languages=languages,
        nlp=_load_nlp(root, languages, defaults),
        analysis=_load_analysis(root, defaults),
        tags=_load_tags(root, defaults),
        processing=_load_processing(root, defaults),
    )
