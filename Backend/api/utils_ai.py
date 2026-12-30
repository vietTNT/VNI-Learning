"""Backward-compatible entry point for legacy callers."""

from .ai.exceptions import AIProviderError
from .ai.service import generate_flashcards


def extract_flashcards_with_ai(
    input_data,
    front_lang,
    back_lang,
    is_image=False,
    furigana_front=False,
    furigana_back=False,
):
    try:
        return generate_flashcards(
            input_data,
            front_lang,
            back_lang,
            is_image=is_image,
            furigana_front=furigana_front,
            furigana_back=furigana_back,
        )
    except AIProviderError:
        return []
