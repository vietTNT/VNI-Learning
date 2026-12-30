import secrets

from django.utils.crypto import salted_hmac


LEARN_CHOICE_ID_SALT = "api.learn-choice.v1"


def _legacy_internal_reference(choice):
    card_id = choice.get("card_id") if isinstance(choice, dict) else None
    if not isinstance(card_id, int):
        return None
    return f"card:{card_id}"


def public_choice_id(question, position, choice):
    """Return a fixed-width authenticated ID without exposing the internal reference."""
    internal_reference = _legacy_internal_reference(choice)
    if internal_reference is None:
        return ""
    payload = f"{question.pk}:{position}:{internal_reference}"
    return salted_hmac(LEARN_CHOICE_ID_SALT, payload, algorithm="sha256").hexdigest()


def public_choices(question):
    """Mask legacy numeric choice references while preserving newer opaque snapshots."""
    serialized = []
    for position, choice in enumerate(question.choices or []):
        if not isinstance(choice, dict):
            continue
        legacy_public_id = public_choice_id(question, position, choice)
        if legacy_public_id:
            serialized.append({
                "choice_id": legacy_public_id,
                "text": choice.get("text", ""),
            })
            continue
        serialized.append({
            key: value
            for key, value in choice.items()
            if not str(key).startswith("_")
        })
    return serialized


def resolve_legacy_public_choice(question, submitted_choice_id):
    if not isinstance(submitted_choice_id, str) or len(submitted_choice_id) != 64:
        return None
    for position, choice in enumerate(question.choices or []):
        expected = public_choice_id(question, position, choice)
        if expected and secrets.compare_digest(expected, submitted_choice_id):
            return choice
    return None


def public_correct_choice_id(question):
    for position, choice in enumerate(question.choices or []):
        if choice.get("card_id") == question.card_id:
            return public_choice_id(question, position, choice)
    return question.correct_choice_id
