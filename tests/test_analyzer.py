"""Real pinned Presidio recognizer smoke coverage over synthetic examples."""

from sist2_script_presidio.analyzer import PiiAnalyzer
from sist2_script_presidio.config import Config


def test_default_english_and_spanish_recognizers() -> None:
    analyzer = PiiAnalyzer(Config())
    entities = analyzer.analyze_types(
        "Contact test@example.org. NIF 12345678Z. NIE X1234567L. "
        "Pasaporte AAA123456. IBAN ES9121000418450200051332. "
        "Card 4111111111111111. Phone 612345678."
    )
    assert {
        "EMAIL_ADDRESS",
        "ES_NIF",
        "ES_NIE",
        "ES_PASSPORT",
        "IBAN_CODE",
        "CREDIT_CARD",
        "PHONE_NUMBER",
    } <= entities


def test_nif_checksum_rejects_synthetic_negative_control() -> None:
    analyzer = PiiAnalyzer(Config())
    assert "ES_NIF" not in analyzer.analyze_types("NIF 12345678A")
    assert "IBAN_CODE" not in analyzer.analyze_types("IBAN ES9121000418450200051333")
