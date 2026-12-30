from .base import FlashcardProvider
from .exceptions import AIProviderError


class HybridProvider(FlashcardProvider):
    def __init__(self, *, primary, fallback=None):
        self.primary = primary
        self.fallback = fallback

    def generate_flashcards(
        self,
        input_data,
        front_lang,
        back_lang,
        *,
        is_image=False,
        furigana_front=False,
        furigana_back=False,
    ):
        kwargs = {
            "is_image": is_image,
            "furigana_front": furigana_front,
            "furigana_back": furigana_back,
        }
        try:
            return self.primary.generate_flashcards(
                input_data,
                front_lang,
                back_lang,
                **kwargs,
            )
        except AIProviderError:
            if self.fallback is None:
                raise
            return self.fallback.generate_flashcards(
                input_data,
                front_lang,
                back_lang,
                **kwargs,
            )
