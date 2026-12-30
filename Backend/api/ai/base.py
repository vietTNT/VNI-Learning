from abc import ABC, abstractmethod


class FlashcardProvider(ABC):
    @abstractmethod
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
        """Return normalized dictionaries containing non-empty front/back strings."""
