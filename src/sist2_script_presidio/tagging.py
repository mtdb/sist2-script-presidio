"""PII tag ownership and deterministic tag mapping."""

from collections.abc import Iterable

ENTITY_TAGS = {
    "PERSON": "pii.identity.person",
    "ES_NIF": "pii.identity.es_nif",
    "ES_NIE": "pii.identity.es_nie",
    "ES_PASSPORT": "pii.identity.es_passport",
    "EMAIL_ADDRESS": "pii.contact.email",
    "PHONE_NUMBER": "pii.contact.phone",
    "IBAN_CODE": "pii.financial.iban",
    "CREDIT_CARD": "pii.financial.credit_card",
}


def tag_for_entity(entity: str) -> str:
    """Map a canonical Presidio type to its stable semantic tag path."""
    if entity in ENTITY_TAGS:
        return ENTITY_TAGS[entity]
    normalized = "_".join(entity.lower().split())
    if not normalized.replace("_", "").isalnum():
        raise ValueError("entity names must be alphanumeric with underscores")
    return f"pii.other.{normalized}"


def is_owned_tag(tag: object) -> bool:
    """Recognize this plugin's namespace, including a trailing sist2 color."""
    if not isinstance(tag, str):
        return False
    path = tag.split(".#", 1)[0]
    known_paths = set(ENTITY_TAGS.values()) | {"pii.detected"}
    if path in known_paths:
        return True
    fallback_entity = path.removeprefix("pii.other.")
    return (
        path.startswith("pii.other.")
        and bool(fallback_entity)
        and all(
            character.isascii() and (character.isalnum() or character == "_")
            for character in fallback_entity
        )
    )


def desired_tags(entities: Iterable[str], color: str) -> list[str]:
    """Return unique serialized tags in stable order."""
    paths = {tag_for_entity(entity) for entity in entities}
    if paths:
        paths.add("pii.detected")
    return [f"{path}.{color}" for path in sorted(paths)]


def merge_tags(existing: object, desired: list[str]) -> list[str]:
    """Replace owned tags while preserving unrelated strings exactly."""
    if existing is None:
        values: list[object] = []
    elif isinstance(existing, list):
        values = existing
    else:
        raise ValueError("document tag field must be a list")
    if any(not isinstance(tag, str) for tag in values):
        raise ValueError("document tag entries must be strings")
    kept = [tag for tag in values if isinstance(tag, str) and not is_owned_tag(tag)]
    return kept + [tag for tag in desired if tag not in kept]
