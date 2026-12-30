from io import BytesIO
from unittest.mock import Mock, patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase, override_settings
from PIL import Image
from rest_framework.test import APIClient

from api.ai.exceptions import AIResponseValidationError
from api.models import Card, Deck, User
from api.services.upload_pipeline import (
    UploadValidationError,
    canonical_content_type,
    process_uploads,
    validate_generated_cards,
)


def upload(name, content=b"content", content_type="text/plain"):
    return SimpleUploadedFile(name, content, content_type=content_type)


@override_settings(
    MAX_UPLOAD_FILES=10,
    MAX_UPLOAD_FILE_BYTES=1024,
    MAX_UPLOAD_TOTAL_BYTES=2048,
    MAX_PDF_PAGES=2,
    MAX_IMAGE_PIXELS=100,
    MAX_EXTRACTED_TEXT_CHARS=100,
    AI_TEXT_CHUNK_CHARS=40,
    MAX_AI_CARD_CHARS=20,
)
class UploadValidationTests(SimpleTestCase):
    def assert_upload_error(self, files, code):
        with self.assertRaises(UploadValidationError) as context:
            process_uploads(files)
        self.assertEqual(context.exception.code, code)

    def test_canonical_content_types_are_application_defined(self):
        expected = {
            "notes.txt": "text/plain",
            "document.pdf": "application/pdf",
            "document.docx": (
                "application/vnd.openxmlformats-officedocument."
                "wordprocessingml.document"
            ),
            "photo.jpg": "image/jpeg",
            "photo.jpeg": "image/jpeg",
            "image.png": "image/png",
        }

        for filename, content_type in expected.items():
            with self.subTest(filename=filename):
                self.assertEqual(canonical_content_type(filename), content_type)

        self.assertEqual(
            canonical_content_type("payload.unknown"),
            "application/octet-stream",
        )

    def test_requires_at_least_one_file(self):
        self.assert_upload_error([], "files_required")

    def test_limits_file_count_to_ten(self):
        self.assert_upload_error([upload(f"{index}.txt") for index in range(11)], "too_many_files")

    @override_settings(MAX_UPLOAD_FILE_BYTES=3)
    def test_limits_each_file_size(self):
        self.assert_upload_error([upload("large.txt", b"1234")], "file_too_large")

    @override_settings(MAX_UPLOAD_TOTAL_BYTES=5)
    def test_limits_total_upload_size(self):
        self.assert_upload_error(
            [upload("one.txt", b"123"), upload("two.txt", b"456")],
            "upload_too_large",
        )

    def test_rejects_unknown_extension(self):
        self.assert_upload_error([upload("payload.exe")], "unsupported_file_type")

    def test_rejects_mime_mismatch(self):
        self.assert_upload_error(
            [upload("notes.txt", b"notes", "image/png")],
            "invalid_mime_type",
        )

    @patch("api.services.upload_pipeline.pdfplumber.open")
    def test_rejects_corrupted_pdf(self, pdf_open):
        pdf_open.side_effect = ValueError("corrupt")

        self.assert_upload_error(
            [upload("broken.pdf", b"not-pdf", "application/pdf")],
            "invalid_pdf",
        )

    @patch("api.services.upload_pipeline.pdfplumber.open")
    def test_rejects_pdf_over_page_limit(self, pdf_open):
        document = Mock()
        document.pages = [Mock(), Mock(), Mock()]
        pdf_open.return_value.__enter__.return_value = document

        self.assert_upload_error(
            [upload("long.pdf", b"pdf", "application/pdf")],
            "pdf_page_limit",
        )

    @patch("api.services.upload_pipeline.docx.Document")
    def test_rejects_corrupted_docx(self, document):
        document.side_effect = ValueError("corrupt")

        self.assert_upload_error(
            [
                upload(
                    "broken.docx",
                    b"not-docx",
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                )
            ],
            "invalid_docx",
        )

    def test_rejects_invalid_text_encoding(self):
        self.assert_upload_error([upload("broken.txt", b"\xff\xfe")], "invalid_text_encoding")

    def test_rejects_corrupted_image(self):
        self.assert_upload_error(
            [upload("broken.png", b"not-image", "image/png")],
            "invalid_image",
        )

    @patch("api.services.upload_pipeline.Image.open")
    def test_rejects_pillow_decompression_bomb(self, image_open):
        image_open.side_effect = Image.DecompressionBombError("too many pixels")

        self.assert_upload_error(
            [upload("bomb.png", b"image", "image/png")],
            "image_pixel_limit",
        )

    @override_settings(MAX_IMAGE_PIXELS=3)
    def test_rejects_image_over_resolution_limit(self):
        buffer = BytesIO()
        Image.new("RGB", (2, 2)).save(buffer, format="PNG")

        self.assert_upload_error(
            [upload("large.png", buffer.getvalue(), "image/png")],
            "image_pixel_limit",
        )

    def test_rejects_empty_extracted_content(self):
        self.assert_upload_error([upload("empty.txt", b"  \n")], "empty_content")

    @override_settings(MAX_EXTRACTED_TEXT_CHARS=12, AI_TEXT_CHUNK_CHARS=5)
    def test_truncates_and_chunks_oversized_text(self):
        batch = process_uploads([upload("notes.txt", b"abcdefghijklmnopqrst")])

        self.assertTrue(batch.truncated)
        self.assertGreater(len(batch.text_chunks), 1)
        self.assertLessEqual(sum(len(chunk) for chunk in batch.text_chunks), 12)


@override_settings(MAX_AI_CARD_CHARS=5)
class GeneratedCardValidationTests(SimpleTestCase):
    def test_rejects_missing_front_or_back(self):
        with self.assertRaises(AIResponseValidationError):
            validate_generated_cards([{"front": "hello"}])

    def test_rejects_empty_card(self):
        with self.assertRaises(AIResponseValidationError):
            validate_generated_cards([{"front": " ", "back": "world"}])

    def test_rejects_overlong_card(self):
        with self.assertRaises(AIResponseValidationError):
            validate_generated_cards([{"front": "123456", "back": "world"}])

    def test_removes_duplicate_cards(self):
        cards = validate_generated_cards(
            [
                {"front": "Hello", "back": "World"},
                {"front": " hello ", "back": " world "},
            ]
        )

        self.assertEqual(cards, [{"front": "Hello", "reading": "", "back": "World", "example": "", "example_translation": ""}])


@override_settings(
    MAX_UPLOAD_FILES=10,
    MAX_UPLOAD_FILE_BYTES=1024,
    MAX_UPLOAD_TOTAL_BYTES=2048,
    MAX_EXTRACTED_TEXT_CHARS=100,
    AI_TEXT_CHUNK_CHARS=40,
    MAX_AI_CARD_CHARS=100,
)
class CreateDeckPipelineTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="pipeline-user", password="safe-test-password")
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    @patch("api.views.generate_flashcards")
    def test_upload_error_has_stable_code_and_message(self, generate):
        response = self.client.post(
            "/api/decks/create-ai/",
            {"title": "Invalid", "files": [upload("payload.exe")]},
            format="multipart",
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data["code"], "unsupported_file_type")
        self.assertIsInstance(response.data["error"], str)
        generate.assert_not_called()

    @override_settings(MAX_EXTRACTED_TEXT_CHARS=5, AI_TEXT_CHUNK_CHARS=3)
    @patch("api.views.generate_flashcards")
    def test_truncation_is_reported_and_each_chunk_is_processed(self, generate):
        generate.return_value = [{"front": "A", "back": "B"}]

        response = self.client.post(
            "/api/decks/create-ai/",
            {
                "title": "Chunked",
                "front_lang": "English",
                "back_lang": "Vietnamese",
                "files": [upload("notes.txt", b"abcdefghij")],
            },
            format="multipart",
        )

        self.assertEqual(response.status_code, 201)
        self.assertTrue(response.data["content_truncated"])
        self.assertEqual(generate.call_count, 2)

    @patch("api.views.generate_flashcards")
    def test_invalid_provider_schema_creates_no_data(self, generate):
        generate.return_value = [{"front": "missing back"}]

        response = self.client.post(
            "/api/decks/create-ai/",
            {
                "title": "Invalid AI",
                "front_lang": "English",
                "back_lang": "Vietnamese",
                "files": [upload("notes.txt")],
            },
            format="multipart",
        )

        self.assertEqual(response.status_code, 502)
        self.assertFalse(Deck.objects.exists())

    @override_settings(AI_TEXT_CHUNK_CHARS=5)
    @patch("api.views.generate_flashcards")
    def test_partial_provider_failure_keeps_cards_from_other_sources(self, generate):
        generate.side_effect = [
            AIResponseValidationError("invalid first source"),
            [{"front": "Hello", "back": "World"}],
        ]

        response = self.client.post(
            "/api/decks/create-ai/",
            {
                "title": "Partial AI",
                "front_lang": "English",
                "back_lang": "Vietnamese",
                "files": [upload("notes.txt", b"abcdefghij")],
            },
            format="multipart",
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["skipped_ai_sources"], 1)
        self.assertEqual(Card.objects.count(), 1)

    @patch("api.views.generate_flashcards")
    @patch("api.views.Card.objects.bulk_create")
    def test_card_failure_rolls_back_deck(self, bulk_create, generate):
        generate.return_value = [{"front": "A", "back": "B"}]
        bulk_create.side_effect = RuntimeError("database failure")

        with self.assertRaises(RuntimeError):
            self.client.post(
                "/api/decks/create-ai/",
                {
                    "title": "Rollback",
                    "front_lang": "English",
                    "back_lang": "Vietnamese",
                    "files": [upload("notes.txt")],
                },
                format="multipart",
            )

        self.assertFalse(Deck.objects.exists())
        self.assertFalse(Card.objects.exists())

    @patch("api.views.Card.objects.bulk_create")
    def test_manual_card_failure_rolls_back_deck(self, bulk_create):
        bulk_create.side_effect = RuntimeError("database failure")

        with self.assertRaises(RuntimeError):
            self.client.post(
                "/api/decks/create-manual/",
                {
                    "title": "Manual rollback",
                    "front_lang": "English",
                    "back_lang": "Vietnamese",
                    "cards": [{"front": "A", "back": "B"}],
                },
                format="json",
            )

        self.assertFalse(Deck.objects.exists())
