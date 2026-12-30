EXAMPLE_EXTRACTION_RULES = (
    'Examples are optional. Only copy a complete example sentence found in the supplied content or image; '
    'never invent or compose an example sentence. For each term, check that the sentence actually uses '
    'that term in the same sense as the short meaning in back. Accept inflected or conjugated forms '
    '(for example 食べる -> 食べます), but reject unrelated homographs and different senses. '
    'Do not associate a sentence merely because it is nearby. Extract all clear matching sentences, '
    'up to 20 unique sentences, in source order, in the examples array. '
    'Skip missing, cut off, unreadable, unrelated, or uncertain sentences. Return examples: [] '
    'when none qualify and still return the valid vocabulary card. '
    'For a verified sentence, prefer its matching source translation; if absent, translate that sentence '
    'into the back language. Each examples item has sentence and translation, never put sentences in back. '
    'Each sentence and translation is limited to 2000 characters. '
)
