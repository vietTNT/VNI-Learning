from dataclasses import dataclass
from pathlib import Path

import docx
import pdfplumber
from django.conf import settings
from PIL import Image, UnidentifiedImageError

from api.ai.exceptions import AIResponseValidationError
from api.ai.schemas import normalize_flashcards
from api.services.card_examples import clean_examples, examples_from_payload


ALLOWED_MIME_TYPES = {
    ".txt": {"text/plain"},
    ".pdf": {"application/pdf"},
    ".docx": {
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    },
    ".jpg": {"image/jpeg"},
    ".jpeg": {"image/jpeg"},
    ".png": {"image/png"},
}


def canonical_content_type(filename: str) -> str:
    """Return the deterministic MIME type used for a validated upload name."""
    allowed_types = ALLOWED_MIME_TYPES.get(Path(filename).suffix.lower(), set())
    return sorted(allowed_types)[0] if allowed_types else "application/octet-stream"


class UploadValidationError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class UploadBatch:
    text_chunks: list[str]
    images: list[Image.Image]
    truncated: bool


def process_uploads(uploaded_files):
    files = list(uploaded_files)
    _validate_upload_list(files)

    texts = []
    images = []
    for uploaded_file in files:
        extension = Path(uploaded_file.name).suffix.lower()
        if extension == ".txt":
            texts.append(_extract_text(uploaded_file))
        elif extension == ".pdf":
            texts.append(_extract_pdf(uploaded_file))
        elif extension == ".docx":
            texts.append(_extract_docx(uploaded_file))
        else:
            images.append(_extract_image(uploaded_file))

    combined_text = "\n\n".join(text for text in texts if text.strip()).strip()
    if not combined_text and not images:
        raise UploadValidationError("empty_content", "Uploaded files contain no usable content")

    truncated = len(combined_text) > settings.MAX_EXTRACTED_TEXT_CHARS
    if truncated:
        combined_text = combined_text[: settings.MAX_EXTRACTED_TEXT_CHARS]

    chunks = _chunk_text(combined_text, settings.AI_TEXT_CHUNK_CHARS) if combined_text else []
    return UploadBatch(text_chunks=chunks, images=images, truncated=truncated)


def validate_uploads(uploaded_files):
    """Validate queued uploads without extracting their content in the web request."""
    _validate_upload_list(list(uploaded_files))


def validate_generated_cards(cards):
    normalized = normalize_flashcards({"cards": cards})
    unique_cards = []
    seen = {}
    for card in normalized:
        if len(card["front"]) > settings.MAX_AI_CARD_CHARS:
            raise AIResponseValidationError("AI card front is too long")
        if len(card["back"]) > settings.MAX_AI_CARD_CHARS:
            raise AIResponseValidationError("AI card back is too long")

        key = (card["front"].casefold(), card["back"].casefold())
        if key in seen:
            previous = seen[key]
            merged = clean_examples(
                examples_from_payload(previous, sentence_key='example') + examples_from_payload(card, sentence_key='example'),
                ai=True,
            )
            if merged:
                previous['examples'] = merged
                previous['example'] = merged[0]['sentence']
                previous['example_translation'] = merged[0]['translation']
            continue
        seen[key] = card
        unique_cards.append(card)
    return unique_cards


def _validate_upload_list(files):
    if not files:
        raise UploadValidationError("files_required", "At least one file is required")
    if len(files) > settings.MAX_UPLOAD_FILES:
        raise UploadValidationError("too_many_files", "Too many files were uploaded")

    total_size = 0
    for uploaded_file in files:
        extension = Path(uploaded_file.name).suffix.lower()
        if extension not in ALLOWED_MIME_TYPES:
            raise UploadValidationError("unsupported_file_type", "Unsupported file type")
        if uploaded_file.content_type not in ALLOWED_MIME_TYPES[extension]:
            raise UploadValidationError("invalid_mime_type", "File MIME type does not match its extension")
        if uploaded_file.size > settings.MAX_UPLOAD_FILE_BYTES:
            raise UploadValidationError("file_too_large", "A file exceeds the size limit")
        total_size += uploaded_file.size

    if total_size > settings.MAX_UPLOAD_TOTAL_BYTES:
        raise UploadValidationError("upload_too_large", "Total upload size exceeds the limit")


def _extract_text(uploaded_file):
    uploaded_file.seek(0)
    try:
        return uploaded_file.read().decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise UploadValidationError("invalid_text_encoding", "Text file must use UTF-8 encoding") from exc


def _extract_pdf(uploaded_file):
    uploaded_file.seek(0)
    try:
        with pdfplumber.open(uploaded_file) as document:
            if len(document.pages) > settings.MAX_PDF_PAGES:
                raise UploadValidationError("pdf_page_limit", "PDF exceeds the page limit")
            content = []
            for page in document.pages:
                tables = page.extract_tables()
                if tables:
                    for table in tables:
                        for row in table:
                            cells = [str(cell).replace("\n", " ").strip() if cell else "" for cell in row]
                            content.append(" | ".join(cells))
                else:
                    text = page.extract_text()
                    if text:
                        content.append(text)
            return "\n".join(content)
    except UploadValidationError:
        raise
    except Exception as exc:
        raise UploadValidationError("invalid_pdf", "PDF file is invalid") from exc


def _extract_docx(uploaded_file):
    uploaded_file.seek(0)
    try:
        document = docx.Document(uploaded_file)
        return "\n".join(paragraph.text for paragraph in document.paragraphs)
    except Exception as exc:
        raise UploadValidationError("invalid_docx", "DOCX file is invalid") from exc


def _extract_image(uploaded_file):
    uploaded_file.seek(0)
    try:
        with Image.open(uploaded_file) as image:
            image.load()
            if image.width * image.height > settings.MAX_IMAGE_PIXELS:
                raise UploadValidationError("image_pixel_limit", "Image resolution exceeds the limit")
            return image.copy()
    except UploadValidationError:
        raise
    except Image.DecompressionBombError as exc:
        raise UploadValidationError("image_pixel_limit", "Image resolution exceeds the limit") from exc
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise UploadValidationError("invalid_image", "Image file is invalid") from exc


def _chunk_text(text, max_chars):
    chunks = []
    remaining = text
    while remaining:
        if len(remaining) <= max_chars:
            chunks.append(remaining)
            break

        split_at = max(
            remaining.rfind("\n", 0, max_chars + 1),
            remaining.rfind(" ", 0, max_chars + 1),
        )
        if split_at < max_chars // 2:
            split_at = max_chars
        chunk = remaining[:split_at].strip()
        if chunk:
            chunks.append(chunk)
        remaining = remaining[split_at:].lstrip()
    return chunks
