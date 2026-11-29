"""Local Presidio analyzer wrapper that returns entity types only."""

import tldextract
from presidio_analyzer import AnalyzerEngine
from presidio_analyzer.nlp_engine import NlpEngineProvider
from presidio_analyzer.predefined_recognizers.country_specific.spain import (
    EsPassportRecognizer,
)
from presidio_analyzer.predefined_recognizers.generic.email_recognizer import (
    EmailRecognizer,
)
from presidio_analyzer.predefined_recognizers.generic.phone_recognizer import (
    PhoneRecognizer,
)

from sist2_script_presidio.config import Config


class _OfflineEmailRecognizer(EmailRecognizer):
    """Presidio email pattern validation without a public suffix list fetch."""

    def __init__(self, supported_language: str) -> None:
        super().__init__(supported_language=supported_language)
        self._extract = tldextract.TLDExtract(suffix_list_urls=(), cache_dir=None)

    def validate_result(self, pattern_text: str) -> bool:
        return self._extract(pattern_text).fqdn != ""


class PiiAnalyzer:
    """Load one multilingual local engine and expose only canonical type names."""

    def __init__(self, config: Config) -> None:
        provider = NlpEngineProvider(
            nlp_configuration={
                "nlp_engine_name": "spacy",
                "models": [
                    {"lang_code": language, "model_name": config.nlp.models[language]}
                    for language in config.languages
                ],
            }
        )
        nlp_engine = provider.create_engine()
        self._analyzer = AnalyzerEngine(
            nlp_engine=nlp_engine,
            supported_languages=list(config.languages),
            default_score_threshold=0.0,
        )
        registry = self._analyzer.registry
        registry.add_recognizer(EsPassportRecognizer())
        registry.remove_recognizer("PhoneRecognizer")
        registry.remove_recognizer("EmailRecognizer")
        for language in config.languages:
            registry.add_recognizer(
                PhoneRecognizer(
                    supported_language=language,
                    supported_regions=list(config.analysis.phone_regions),
                )
            )
            registry.add_recognizer(_OfflineEmailRecognizer(language))
        self._languages = config.languages
        self._entities = config.analysis.entities
        self._entities_by_language = {
            language: tuple(
                entity
                for entity in self._entities
                if entity in self._analyzer.get_supported_entities(language)
            )
            for language in self._languages
        }
        self._threshold = config.analysis.score_threshold
        self._entity_thresholds = config.analysis.entity_thresholds

        available: set[str] = set()
        for language_entities in self._entities_by_language.values():
            available.update(language_entities)
        unavailable = set(self._entities) - available
        if unavailable:
            raise ValueError(
                "configured entities have no active recognizer "
                "in the selected languages"
            )

    def analyze_types(self, text: str) -> set[str]:
        """Analyze text with every configured language without returning matches."""
        found: set[str] = set()
        for language in self._languages:
            results = self._analyzer.analyze(
                text=text,
                language=language,
                entities=list(self._entities_by_language[language]),
                score_threshold=0.0,
                return_decision_process=False,
            )
            for result in results:
                threshold = self._entity_thresholds.get(
                    result.entity_type, self._threshold
                )
                if result.score >= threshold:
                    found.add(result.entity_type)
        return found
