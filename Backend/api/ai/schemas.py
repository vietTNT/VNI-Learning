from .exceptions import AIResponseValidationError
from api.services.card_examples import clean_ai_examples, clean_examples


def normalize_flashcards(payload, *, skip_invalid=False):
    if isinstance(payload, dict):
        cards = payload.get("cards")
    elif isinstance(payload, list):
        cards = payload
    else:
        raise AIResponseValidationError("AI response must be an object or list")

    if not isinstance(cards, list):
        raise AIResponseValidationError("AI response must contain a cards list")

    normalized = []
    for index, card in enumerate(cards):
        if not isinstance(card, dict):
            if skip_invalid:
                continue
            raise AIResponseValidationError(f"Card {index} must be an object")

        front = card.get("front")
        back = card.get("back")
        if not isinstance(front, str) or not front.strip():
            if skip_invalid:
                continue
            raise AIResponseValidationError(f"Card {index} has an invalid front")
        if not isinstance(back, str) or not back.strip():
            if skip_invalid:
                continue
            raise AIResponseValidationError(f"Card {index} has an invalid back")

        reading = card.get("reading", "")
        example, example_translation = clean_ai_examples(
            card.get("example", ""), card.get("example_translation", ""),
        )
        examples = clean_examples(card['examples'], ai=True) if 'examples' in card else None
        if examples is not None:
            first = examples[0] if examples else {'sentence': '', 'translation': ''}
            example, example_translation = first['sentence'], first['translation']
        for field_name, value in (
            ("reading", reading),
        ):
            if not isinstance(value, str):
                if skip_invalid:
                    break
                raise AIResponseValidationError(f"Card {index} has an invalid {field_name}")
        else:
            normalized.append({
                "front": front.strip(),
                "reading": reading.strip(),
                "back": back.strip(),
                "example": example.strip(),
                "example_translation": example_translation.strip(),
                **({'examples': examples} if examples is not None else {}),
            })
            continue

    return normalized
