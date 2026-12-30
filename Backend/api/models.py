from django.db import models
from django.contrib.auth.models import AbstractUser
from django.utils import timezone
import uuid

from .storage import private_book_cover_storage


def book_cover_upload_to(instance, filename):
    extension = str(filename).rsplit('.', 1)[-1].lower()
    return f'book_covers/{instance.owner_id}/{uuid.uuid4().hex}.{extension}'

# 1. Bảng User: Kế thừa từ User chuẩn của Django để sau này dễ thêm avatar, login Google
class User(AbstractUser):
    # Các trường username, password, email đã có sẵn trong AbstractUser
    avatar = models.ImageField(upload_to='avatars/', null=True, blank=True)
    display_name = models.CharField(max_length=100, blank=True, default='')
    bio = models.CharField(max_length=300, blank=True, default='')
    email_verified = models.BooleanField(default=False)
    google_linked = models.BooleanField(default=False)
    verification_sent_at = models.DateTimeField(null=True, blank=True)
    password_changed_at = models.DateTimeField(null=True, blank=True)
    auth_version = models.PositiveIntegerField(default=0)
    last_active_at = models.DateTimeField(null=True, blank=True, db_index=True)

    def get_display_name(self):
        name = (self.display_name or '').strip()
        if name:
            return name
        full_name = f"{self.first_name} {self.last_name}".strip()
        if full_name:
            return full_name
        if self.username and '@' in self.username:
            return self.username.split('@')[0]
        return self.username or 'Người dùng'

    def __str__(self):
        return self.get_display_name()


class UserVisit(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='visits')
    started_at = models.DateTimeField(default=timezone.now)
    last_active_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['-started_at', '-pk']
        indexes = [models.Index(fields=['user', '-started_at'], name='user_visit_started_idx')]


class OneTimeCode(models.Model):
    class Purpose(models.TextChoices):
        PASSWORD_CHANGE = 'password_change', 'Password change'
        PASSWORD_RESET = 'password_reset', 'Password reset'
        ADMIN_SENSITIVE_ACTION = 'admin_sensitive_action', 'Admin sensitive action'

    user = models.ForeignKey(User, null=True, blank=True, related_name='one_time_codes', on_delete=models.CASCADE)
    email_normalized = models.EmailField()
    purpose = models.CharField(max_length=24, choices=Purpose.choices)
    code_hash = models.CharField(max_length=64)
    expires_at = models.DateTimeField()
    attempt_count = models.PositiveSmallIntegerField(default=0)
    max_attempts = models.PositiveSmallIntegerField(default=5)
    requested_at = models.DateTimeField(default=timezone.now)
    used_at = models.DateTimeField(null=True, blank=True)
    invalidated_at = models.DateTimeField(null=True, blank=True)
    request_ip_hash = models.CharField(max_length=64, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=['email_normalized', 'purpose', '-requested_at'], name='otp_email_purpose_idx')]


class PasswordActionToken(models.Model):
    user = models.ForeignKey(User, related_name='password_action_tokens', on_delete=models.CASCADE)
    purpose = models.CharField(max_length=24, choices=OneTimeCode.Purpose.choices)
    token_hash = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    admin_action = models.CharField(max_length=48, blank=True, default='')
    target_user = models.ForeignKey(
        User, null=True, blank=True, related_name='targeted_password_actions', on_delete=models.CASCADE,
    )


class AdminActionChallenge(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    actor = models.ForeignKey(User, related_name='admin_action_challenges', on_delete=models.CASCADE)
    action = models.CharField(max_length=48)
    target_user = models.ForeignKey(User, related_name='admin_action_challenges_targeting', on_delete=models.CASCADE)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


class UserAIProviderCredential(models.Model):
    class Provider(models.TextChoices):
        GEMINI = 'gemini', 'Gemini'

    class Status(models.TextChoices):
        UNVERIFIED = 'unverified', 'Unverified'
        VALID = 'valid', 'Valid'
        INVALID = 'invalid', 'Invalid'
        ERROR = 'error', 'Error'

    user = models.ForeignKey(User, related_name='ai_credentials', on_delete=models.CASCADE)
    provider = models.CharField(max_length=24, choices=Provider.choices)
    encrypted_api_key = models.TextField()
    encryption_key_id = models.CharField(max_length=32)
    api_key_last4 = models.CharField(max_length=4)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.UNVERIFIED)
    is_active = models.BooleanField(default=False)
    last_validated_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['user', 'provider'], name='unique_user_ai_provider')]

    def __str__(self):
        return f'{self.user_id}:{self.provider}'


class UserModeration(models.Model):
    class Status(models.TextChoices):
        ACTIVE = 'active', 'Active'
        SUSPENDED = 'suspended', 'Suspended'
        DEACTIVATED = 'deactivated', 'Deactivated'

    user = models.OneToOneField(User, related_name='moderation', on_delete=models.CASCADE)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.ACTIVE)
    reason_code = models.CharField(max_length=64, blank=True, default='')
    internal_note = models.CharField(max_length=500, blank=True, default='')
    suspended_until = models.DateTimeField(null=True, blank=True)
    moderated_by = models.ForeignKey(
        User, null=True, blank=True, related_name='moderated_users', on_delete=models.SET_NULL,
    )
    moderated_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)


class AdminAuditLog(models.Model):
    actor = models.ForeignKey(User, null=True, related_name='admin_audit_actions', on_delete=models.SET_NULL)
    action = models.CharField(max_length=64)
    target_user = models.ForeignKey(
        User, null=True, blank=True, related_name='admin_audit_events', on_delete=models.SET_NULL,
    )
    reason_code = models.CharField(max_length=64, blank=True, default='')
    note = models.CharField(max_length=500, blank=True, default='')
    metadata = models.JSONField(default=dict, blank=True)
    request_id = models.CharField(max_length=64, blank=True, default='')
    ip_hash = models.CharField(max_length=64, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['target_user', '-created_at'], name='admin_audit_target_idx')]


class AIConfiguration(models.Model):
    """Persisted, non-secret AI model overrides managed by superusers."""

    singleton = models.BooleanField(default=True, unique=True, editable=False)
    model_overrides = models.JSONField(default=dict, blank=True)
    updated_by = models.ForeignKey(
        User, null=True, blank=True, related_name='updated_ai_configurations',
        on_delete=models.SET_NULL,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)


class AIUsageEvent(models.Model):
    """Safe AI request telemetry containing counts only, never prompts or keys."""

    provider = models.CharField(max_length=64)
    model = models.CharField(max_length=200)
    task = models.CharField(max_length=32)
    status = models.CharField(max_length=16, default='succeeded')
    prompt_tokens = models.PositiveIntegerField(default=0)
    completion_tokens = models.PositiveIntegerField(default=0)
    total_tokens = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(fields=['-created_at'], name='ai_usage_created_idx'),
            models.Index(fields=['provider', 'model', '-created_at'], name='ai_usage_model_idx'),
        ]

# 2. Bảng Deck (Bộ thẻ flashcard)
class Deck(models.Model):
    class Level(models.TextChoices):
        UNCLASSIFIED = 'unclassified', 'Unclassified'
        ALPHABET = 'alphabet', 'Alphabet'
        N5 = 'n5', 'N5'
        N4 = 'n4', 'N4'
        N3 = 'n3', 'N3'
        N2 = 'n2', 'N2'
        N1 = 'n1', 'N1'

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='decks')
    title = models.CharField(max_length=200, verbose_name="Tên bộ thẻ")
    description = models.TextField(blank=True, null=True)
    level = models.CharField(max_length=16, choices=Level.choices, default=Level.UNCLASSIFIED)

    # Lưu ngôn ngữ để AI biết mà xử lý (VD: 'English', 'Vietnamese')
    front_lang = models.CharField(max_length=50, default='English')
    back_lang = models.CharField(max_length=50, default='Vietnamese')

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    is_public = models.BooleanField(default=False)

    class Meta:
        indexes = [
            models.Index(fields=['user', '-created_at', '-id'], name='deck_user_created_idx'),
            models.Index(fields=['is_public', '-created_at', '-id'], name='deck_public_created_idx'),
        ]

    def __str__(self):
        return self.title


class Book(models.Model):
    class Level(models.TextChoices):
        ALPHABET = 'alphabet', 'Bảng chữ cái'
        N5 = 'n5', 'N5'
        N4 = 'n4', 'N4'
        N3 = 'n3', 'N3'
        N2 = 'n2', 'N2'
        N1 = 'n1', 'N1'

    class CoverType(models.TextChoices):
        SYSTEM = 'system', 'System'
        CUSTOM = 'custom', 'Custom'

    owner = models.ForeignKey(User, on_delete=models.CASCADE, related_name='books')
    name = models.CharField(max_length=150)
    description = models.CharField(max_length=200, blank=True, default='')
    level = models.CharField(max_length=16, choices=Level.choices)
    cover_type = models.CharField(max_length=16, choices=CoverType.choices)
    cover_key = models.CharField(max_length=64, blank=True, default='')
    cover_image = models.ImageField(
        storage=private_book_cover_storage,
        upload_to=book_cover_upload_to,
        null=True,
        blank=True,
    )
    decks = models.ManyToManyField(Deck, through='BookDeck', related_name='books')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    is_public = models.BooleanField(default=False)

    class Meta:
        ordering = ['-created_at', '-id']
        indexes = [
            models.Index(fields=['owner', '-created_at'], name='book_owner_created_idx'),
            models.Index(fields=['is_public', '-created_at', '-id'], name='book_public_created_idx'),
        ]

    def __str__(self):
        return self.name


class BookDeck(models.Model):
    book = models.ForeignKey(Book, on_delete=models.CASCADE, related_name='book_decks')
    deck = models.ForeignKey(Deck, on_delete=models.CASCADE, related_name='book_decks')
    position = models.PositiveIntegerField()

    class Meta:
        ordering = ['position', 'id']
        constraints = [
            models.UniqueConstraint(fields=['book', 'deck'], name='unique_book_deck'),
            models.UniqueConstraint(fields=['book', 'position'], name='unique_book_deck_position'),
        ]


class LocalAIJob(models.Model):
    """Persistent FIFO jobs for the single remote AI worker."""

    class Status(models.TextChoices):
        QUEUED = 'queued', 'Queued'
        RUNNING = 'running', 'Running'
        SUCCEEDED = 'succeeded', 'Succeeded'
        FAILED = 'failed', 'Failed'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='local_ai_jobs')
    title = models.CharField(max_length=200)
    front_lang = models.CharField(max_length=50)
    back_lang = models.CharField(max_length=50)
    level = models.CharField(
        max_length=16,
        choices=Deck.Level.choices,
        default=Deck.Level.UNCLASSIFIED,
    )
    furigana_front = models.BooleanField(default=False)
    furigana_back = models.BooleanField(default=False)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.QUEUED)
    deck = models.ForeignKey('Deck', null=True, blank=True, on_delete=models.SET_NULL, related_name='local_ai_jobs')
    error_code = models.CharField(max_length=64, blank=True, default='')
    error_message = models.CharField(max_length=500, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    heartbeat_at = models.DateTimeField(null=True, blank=True)
    attempt_count = models.PositiveSmallIntegerField(default=0)
    claim_token = models.UUIDField(null=True, blank=True, editable=False)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=['status', 'created_at'], name='local_ai_job_fifo_idx')]


class LocalAIJobUpload(models.Model):
    job = models.ForeignKey(LocalAIJob, on_delete=models.CASCADE, related_name='uploads')
    file = models.FileField(upload_to='local_ai_jobs/%Y/%m/%d')
    original_name = models.CharField(max_length=255)


class DistractorGenerationJob(models.Model):
    """One durable distractor-precompute task per card pipeline/version."""

    class Status(models.TextChoices):
        QUEUED = 'queued', 'Queued'
        RUNNING = 'running', 'Running'
        PAUSED = 'paused', 'Paused'
        SUCCEEDED = 'succeeded', 'Succeeded'
        FAILED = 'failed', 'Failed'

    class Pipeline(models.TextChoices):
        KANJI_TO_HIRAGANA = 'kanji_to_hiragana', 'Kanji to Hiragana'
        HIRAGANA_TO_KANJI = 'hiragana_to_kanji', 'Hiragana to Kanji'
        REMOTE_PRECOMPUTE = 'remote_precompute', 'Remote precompute'

    class ReasonCode(models.TextChoices):
        AUDITED_CORPUS_ACTIVATED = 'AUDITED_CORPUS_ACTIVATED', 'Audited corpus activated'
        NO_JMDICT_ENTRY = 'NO_JMDICT_ENTRY', 'No JMdict entry'
        AMBIGUOUS_READING = 'AMBIGUOUS_READING', 'Ambiguous reading'
        INSUFFICIENT_CANDIDATES = 'INSUFFICIENT_CANDIDATES', 'Insufficient candidates'
        INVALID_HIRAGANA = 'INVALID_HIRAGANA', 'Invalid Hiragana'
        NO_VALID_KANJI_CANDIDATES = 'NO_VALID_KANJI_CANDIDATES', 'No valid Kanji candidates'
        HOMOPHONE_AMBIGUITY = 'HOMOPHONE_AMBIGUITY', 'Homophone ambiguity'
        DICTIONARY_VERSION_MISMATCH = 'DICTIONARY_VERSION_MISMATCH', 'Dictionary version mismatch'
        VALIDATION_ERROR = 'VALIDATION_ERROR', 'Validation error'
        UNEXPECTED_ERROR = 'UNEXPECTED_ERROR', 'Unexpected error'
        RETRY_BACKOFF = 'RETRY_BACKOFF', 'Retry backoff'
        RETRY_LIMIT_EXCEEDED = 'RETRY_LIMIT_EXCEEDED', 'Retry limit exceeded'
        DEPENDENCY_UNAVAILABLE = 'DEPENDENCY_UNAVAILABLE', 'Dependency unavailable'
        ADMIN_PAUSED = 'ADMIN_PAUSED', 'Admin paused'
        INSUFFICIENT_EVIDENCE = 'INSUFFICIENT_EVIDENCE', 'Insufficient evidence'

    card = models.ForeignKey('Card', on_delete=models.CASCADE, related_name='distractor_generation_jobs')
    pipeline = models.CharField(
        max_length=32,
        choices=Pipeline.choices,
        default=Pipeline.KANJI_TO_HIRAGANA,
    )
    algorithm_version = models.CharField(max_length=32, default='1')
    fingerprint = models.CharField(max_length=64)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.QUEUED)
    attempt_count = models.PositiveSmallIntegerField(default=0)
    reason_code = models.CharField(max_length=64, blank=True, default='')
    error_message = models.CharField(max_length=500, blank=True, default='')
    requeue_requested = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['card', 'pipeline', 'algorithm_version'],
                name='unique_distractor_job_pipeline_version',
            ),
        ]
        indexes = [
            models.Index(fields=['status', 'pipeline', 'updated_at'], name='distractor_pipeline_fifo_idx'),
        ]


class DeckDistractorRebuildJob(models.Model):
    """Coalesces deck changes before card-level distractor work is queued."""

    class Status(models.TextChoices):
        QUEUED = 'queued', 'Queued'
        RUNNING = 'running', 'Running'
        SUCCEEDED = 'succeeded', 'Succeeded'
        FAILED = 'failed', 'Failed'

    deck = models.OneToOneField(
        Deck,
        on_delete=models.CASCADE,
        related_name='distractor_rebuild_job',
    )
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.QUEUED)
    attempt_count = models.PositiveSmallIntegerField(default=0)
    requeue_requested = models.BooleanField(default=False)
    error_message = models.CharField(max_length=500, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [
            models.Index(fields=['status', 'updated_at'], name='deck_distractor_fifo_idx'),
        ]

# 3. Bảng Card (Thẻ học)
class Card(models.Model):
    deck = models.ForeignKey(Deck, related_name='cards', on_delete=models.CASCADE)
    front_content = models.TextField()
    back_content = models.TextField()
    front_reading = models.TextField(blank=True, default='')
    example_sentence = models.TextField(blank=True, default='')
    example_translation = models.TextField(blank=True, default='')

    # Trạng thái học (0: Chưa thuộc, 1: Đã thuộc - dùng cho thuật toán lặp lại)
    status = models.IntegerField(default=0)

    def __str__(self):
        return f"{self.front_content[:30]}..."

class CardExample(models.Model):
    card = models.ForeignKey(Card, related_name='examples', on_delete=models.CASCADE)
    sentence = models.TextField()
    reading = models.TextField(blank=True, default='')
    highlight = models.JSONField(blank=True, null=True, default=None)
    translation = models.TextField(blank=True, default='')
    position = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ['position', 'id']
        constraints = [models.UniqueConstraint(fields=['card', 'position'], name='card_example_position_unique')]


# --- MỚI: Bảng lưu ảnh nguồn ---
class DeckImage(models.Model):
    """Lưu trữ các ảnh được upload để tạo Deck"""
    deck = models.ForeignKey(Deck, related_name='source_images', on_delete=models.CASCADE)
    image = models.ImageField(upload_to='deck_sources/')
    uploaded_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Image for {self.deck.title}"


class CardProgress(models.Model):
    class Status(models.TextChoices):
        KNOWN = 'known', 'Known'
        UNKNOWN = 'unknown', 'Unknown'
        # Legacy values remain readable for existing progress records. New
        # progress endpoints only write KNOWN or UNKNOWN.
        NEW = 'new', 'New'
        LEARNING = 'learning', 'Learning'
        REVIEW = 'review', 'Review'
        MASTERED = 'mastered', 'Mastered'

    user = models.ForeignKey(User, related_name='card_progress', on_delete=models.CASCADE)
    card = models.ForeignKey(Card, related_name='progress_records', on_delete=models.CASCADE)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.UNKNOWN)
    known_count = models.PositiveIntegerField(default=0)
    unknown_count = models.PositiveIntegerField(default=0)
    ease_factor = models.FloatField(default=2.5)
    interval_days = models.PositiveIntegerField(default=0)
    review_count = models.PositiveIntegerField(default=0)
    next_review_at = models.DateTimeField(default=timezone.now)
    last_reviewed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['user', 'card'], name='unique_user_card_progress'),
        ]
        indexes = [
            models.Index(fields=['user', 'next_review_at'], name='progress_user_due_idx'),
        ]


class ReviewLog(models.Model):
    class Rating(models.TextChoices):
        FORGOT = 'forgot', 'Forgot'
        HARD = 'hard', 'Hard'
        GOOD = 'good', 'Good'
        EASY = 'easy', 'Easy'

    progress = models.ForeignKey(CardProgress, related_name='review_logs', on_delete=models.CASCADE)
    rating = models.CharField(max_length=12, choices=Rating.choices)
    reviewed_at = models.DateTimeField(default=timezone.now)
    previous_interval_days = models.PositiveIntegerField(default=0)
    next_interval_days = models.PositiveIntegerField(default=0)
    next_review_at = models.DateTimeField()

    class Meta:
        ordering = ['-reviewed_at', '-id']


class LearnSession(models.Model):
    class Status(models.TextChoices):
        ACTIVE = 'active', 'Active'
        COMPLETED = 'completed', 'Completed'
        ABANDONED = 'abandoned', 'Abandoned'

    class Scope(models.TextChoices):
        ALL = 'all', 'All'
        NOT_KNOWN = 'not_known', 'Not known'
        KNOWN = 'known', 'Known'

    class Direction(models.TextChoices):
        FRONT_TO_BACK = 'front_to_back', 'Front to back'
        BACK_TO_FRONT = 'back_to_front', 'Back to front'
        MIXED = 'mixed', 'Mixed'

    user = models.ForeignKey(User, related_name='learn_sessions', on_delete=models.CASCADE)
    deck = models.ForeignKey(Deck, related_name='learn_sessions', on_delete=models.CASCADE)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.ACTIVE)
    scope = models.CharField(max_length=16, choices=Scope.choices)
    direction = models.CharField(max_length=20, choices=Direction.choices)
    enabled_question_types = models.JSONField(default=list)
    source_deck_ids = models.JSONField(default=list, blank=True)
    total_cards = models.PositiveIntegerField(default=0)
    mastered_cards = models.PositiveIntegerField(default=0)
    started_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    cards = models.ManyToManyField(Card, through='LearnSessionCard', related_name='learn_sessions')

    class Meta:
        indexes = [
            models.Index(fields=['user', 'status', '-updated_at'], name='learn_user_status_idx'),
        ]


class LearnSessionCard(models.Model):
    class State(models.TextChoices):
        NEW = 'new', 'New'
        LEARNING = 'learning', 'Learning'
        MASTERED = 'mastered', 'Mastered'

    session = models.ForeignKey(LearnSession, related_name='session_cards', on_delete=models.CASCADE)
    card = models.ForeignKey(Card, related_name='learn_session_cards', on_delete=models.CASCADE)
    state = models.CharField(max_length=16, choices=State.choices, default=State.NEW)
    attempts = models.PositiveIntegerField(default=0)
    correct_count = models.PositiveIntegerField(default=0)
    incorrect_count = models.PositiveIntegerField(default=0)
    consecutive_correct = models.PositiveIntegerField(default=0)
    has_written_correct = models.BooleanField(default=False)
    last_question_type = models.CharField(max_length=32, blank=True)
    cloze_snapshot = models.JSONField(default=dict, blank=True)
    queue_position = models.PositiveIntegerField()
    last_answered_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['queue_position', 'id']
        constraints = [
            models.UniqueConstraint(fields=['session', 'card'], name='unique_learn_session_card'),
            models.UniqueConstraint(fields=['session', 'queue_position'], name='unique_learn_queue_position'),
        ]


class LearnQuestion(models.Model):
    class QuestionType(models.TextChoices):
        MULTIPLE_CHOICE = 'multiple_choice', 'Multiple choice'
        READING_MULTIPLE_CHOICE = 'reading_multiple_choice', 'Kanji reading multiple choice'
        READING_TO_KANJI = 'reading_to_kanji', 'Hiragana to Kanji multiple choice'
        CLOZE = 'cloze', 'Cloze multiple choice'
        WRITTEN = 'written', 'Written'
        READING = 'reading', 'Kanji reading'

    class Status(models.TextChoices):
        PENDING = 'pending', 'Pending'
        ANSWERED = 'answered', 'Answered'

    session = models.ForeignKey(LearnSession, related_name='questions', on_delete=models.CASCADE)
    card = models.ForeignKey(Card, related_name='learn_questions', on_delete=models.CASCADE)
    question_type = models.CharField(max_length=32, choices=QuestionType.choices)
    direction = models.CharField(max_length=20, choices=LearnSession.Direction.choices)
    prompt_snapshot = models.TextField()
    correct_answer_snapshot = models.TextField()
    example_snapshot = models.TextField(blank=True, default='')
    hint_snapshot = models.TextField(blank=True, default='')
    hint_required = models.BooleanField(default=False)
    hint_available = models.BooleanField(default=False)
    choices = models.JSONField(default=list)
    correct_choice_id = models.CharField(max_length=64, blank=True, default='')
    accepted_choice_ids = models.JSONField(default=list, blank=True)
    accepted_orthographies = models.JSONField(default=list, blank=True)
    ambiguity_mode = models.CharField(max_length=64, blank=True, default='')
    target_lexeme_id = models.PositiveBigIntegerField(null=True, blank=True)
    target_sense_id = models.PositiveBigIntegerField(null=True, blank=True)
    validation_version = models.CharField(max_length=16, blank=True, default='')
    choice_schema_version = models.PositiveSmallIntegerField(default=1)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING)
    submitted_answer = models.TextField(blank=True)
    selected_choice_id = models.CharField(max_length=64, blank=True, default='')
    is_correct = models.BooleanField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    answered_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [
            models.Index(fields=['session', 'status', '-created_at'], name='learn_question_status_idx'),
        ]


class SavedExam(models.Model):
    owner = models.ForeignKey(User, related_name='saved_exams', on_delete=models.CASCADE)
    title = models.CharField(max_length=150)
    level = models.CharField(max_length=16, choices=Book.Level.choices)
    source_decks = models.ManyToManyField(Deck, related_name='saved_exams')
    question_count = models.PositiveIntegerField()
    question_types = models.JSONField(default=list)
    question_bank = models.JSONField(default=list)
    is_public = models.BooleanField(default=False, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)


class TestSession(models.Model):
    class Status(models.TextChoices):
        DRAFT = 'draft', 'Draft'
        SUBMITTED = 'submitted', 'Submitted'
        ABANDONED = 'abandoned', 'Abandoned'

    class Scope(models.TextChoices):
        ALL = 'all', 'All'
        NOT_KNOWN = 'not_known', 'Not known'
        KNOWN = 'known', 'Known'
        INCORRECT = 'incorrect', 'Incorrect from previous test'

    class Difficulty(models.TextChoices):
        STANDARD = 'standard', 'Standard'
        HARD = 'hard', 'Hard'
        VERY_HARD = 'very_hard', 'Very hard'

    user = models.ForeignKey(User, related_name='test_sessions', on_delete=models.CASCADE)
    deck = models.ForeignKey(Deck, related_name='test_sessions', null=True, blank=True, on_delete=models.CASCADE)
    exam = models.ForeignKey(SavedExam, related_name='attempts', null=True, blank=True, on_delete=models.CASCADE)
    source_session = models.ForeignKey(
        'self', related_name='retry_sessions', null=True, blank=True, on_delete=models.SET_NULL
    )
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT)
    scope = models.CharField(max_length=16, choices=Scope.choices, default=Scope.ALL)
    direction = models.CharField(max_length=20, choices=LearnSession.Direction.choices)
    enabled_question_types = models.JSONField(default=list)
    requested_question_count = models.PositiveIntegerField(default=0)
    actual_question_count = models.PositiveIntegerField(default=0)
    option_count = models.PositiveSmallIntegerField(default=6)
    distractor_difficulty = models.CharField(
        max_length=16, choices=Difficulty.choices, default=Difficulty.HARD
    )
    shuffle_questions = models.BooleanField(default=True)
    shuffle_choices = models.BooleanField(default=True)
    score = models.FloatField(null=True, blank=True)
    correct_count = models.PositiveIntegerField(default=0)
    incorrect_count = models.PositiveIntegerField(default=0)
    unanswered_count = models.PositiveIntegerField(default=0)
    started_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    submitted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [
            models.Index(fields=['user', 'deck', 'status', '-updated_at'], name='test_user_deck_status_idx'),
        ]


class TestQuestion(models.Model):
    class QuestionType(models.TextChoices):
        MULTIPLE_CHOICE = 'multiple_choice', 'Multiple choice'
        TRUE_FALSE = 'true_false', 'True or false'
        WRITTEN = 'written', 'Written'

    session = models.ForeignKey(TestSession, related_name='questions', on_delete=models.CASCADE)
    card = models.ForeignKey(Card, related_name='test_questions', null=True, on_delete=models.SET_NULL)
    position = models.PositiveIntegerField()
    question_type = models.CharField(max_length=20, choices=QuestionType.choices)
    exam_question_type = models.CharField(max_length=24, blank=True, default='')
    prompt_reading_snapshot = models.TextField(blank=True, default='')
    explanation_snapshot = models.JSONField(default=dict, blank=True)
    direction = models.CharField(max_length=20, choices=LearnSession.Direction.choices)
    prompt_snapshot = models.TextField()
    presented_answer_snapshot = models.TextField(blank=True, default='')
    correct_answer_snapshot = models.TextField()
    accepted_answers_snapshot = models.JSONField(default=dict)
    choices = models.JSONField(default=list)
    correct_choice_id = models.CharField(max_length=40, blank=True, default='')
    expected_boolean = models.BooleanField(null=True, blank=True)
    points = models.PositiveSmallIntegerField(default=1)

    class Meta:
        ordering = ['position', 'id']
        constraints = [
            models.UniqueConstraint(fields=['session', 'position'], name='unique_test_question_position'),
        ]


class TestResponse(models.Model):
    question = models.OneToOneField(TestQuestion, related_name='response', on_delete=models.CASCADE)
    submitted_text = models.TextField(blank=True, default='')
    selected_choice_id = models.CharField(max_length=40, blank=True, default='')
    selected_boolean = models.BooleanField(null=True, blank=True)
    is_correct = models.BooleanField(null=True, blank=True)
    awarded_points = models.PositiveSmallIntegerField(default=0)
    answered_at = models.DateTimeField(auto_now=True)


class DistractorCache(models.Model):
    class Source(models.TextChoices):
        DATABASE = 'database', 'Database'
        OLLAMA = 'ollama', 'Ollama'
        GEMINI = 'gemini', 'Gemini'
        XKIRO = 'xkiro', 'Xkiro'
        NVIDIA = 'nvidia', 'NVIDIA'
        HUGGINGFACE = 'huggingface', 'Hugging Face'
        FAILOVER = 'failover', 'AI failover'
        CODEX_BACKFILL = 'codex_backfill', 'Codex backfill'

    class ValidationStatus(models.TextChoices):
        VALID = 'valid', 'Valid'
        REJECTED = 'rejected', 'Rejected'

    card = models.ForeignKey(Card, related_name='distractor_cache', on_delete=models.CASCADE)
    direction = models.CharField(max_length=20, choices=LearnSession.Direction.choices)
    correct_answer_fingerprint = models.CharField(max_length=64)
    distractor_text = models.TextField()
    normalized_text = models.CharField(max_length=300)
    source = models.CharField(max_length=16, choices=Source.choices)
    level_system = models.CharField(max_length=20, blank=True, default='')
    level_value = models.CharField(max_length=20, blank=True, default='')
    difficulty = models.CharField(max_length=16, choices=TestSession.Difficulty.choices)
    model_name = models.CharField(max_length=100, blank=True, default='')
    validation_status = models.CharField(
        max_length=16, choices=ValidationStatus.choices, default=ValidationStatus.VALID
    )
    usage_count = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['card', 'direction', 'correct_answer_fingerprint', 'normalized_text', 'difficulty'],
                name='unique_test_distractor_cache',
            ),
        ]
        indexes = [
            models.Index(
                fields=[
                    'card', 'direction', 'correct_answer_fingerprint', 'difficulty',
                    'validation_status', '-usage_count', 'id',
                ],
                name='distractor_cache_lookup_idx',
            ),
        ]


class LexiconSnapshot(models.Model):
    """An immutable, checksummed dictionary import."""

    class Source(models.TextChoices):
        JMDICT = 'jmdict', 'JMdict'

    class Status(models.TextChoices):
        IMPORTING = 'importing', 'Importing'
        READY = 'ready', 'Ready'
        FAILED = 'failed', 'Failed'

    source_dictionary = models.CharField(max_length=32, choices=Source.choices)
    source_version = models.CharField(max_length=64)
    generated_on = models.DateField(null=True, blank=True)
    source_url = models.URLField(max_length=500)
    checksum_sha256 = models.CharField(max_length=64, unique=True)
    file_size_bytes = models.PositiveBigIntegerField(default=0)
    license_name = models.CharField(max_length=100)
    license_url = models.URLField(max_length=500)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.IMPORTING)
    is_active = models.BooleanField(default=False)
    import_metadata = models.JSONField(default=dict, blank=True)
    downloaded_at = models.DateTimeField()
    imported_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(
                fields=['source_dictionary', 'is_active', 'status'],
                name='lex_snapshot_active_idx',
            ),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['source_dictionary', 'source_version'],
                name='unique_lexicon_source_version',
            ),
        ]


class LexiconEntry(models.Model):
    """JMdict entry-level metadata retained for evidence and ranking."""

    snapshot = models.ForeignKey(
        LexiconSnapshot,
        related_name='entries',
        on_delete=models.CASCADE,
    )
    entry_id = models.PositiveBigIntegerField()
    part_of_speech = models.JSONField(default=list, blank=True)
    commonness_priority = models.JSONField(default=list, blank=True)
    usage_labels = models.JSONField(default=list, blank=True)
    is_name_only = models.BooleanField(default=False)
    is_archaic = models.BooleanField(default=False)
    is_obsolete = models.BooleanField(default=False)
    is_rare = models.BooleanField(default=False)
    is_dialect = models.BooleanField(default=False)
    priority_score = models.PositiveSmallIntegerField(default=999)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['snapshot', 'entry_id'],
                name='unique_lexicon_entry',
            ),
        ]
        indexes = [
            models.Index(
                fields=['snapshot', 'priority_score'],
                name='lex_entry_priority_idx',
            ),
        ]


class LexiconWrittenForm(models.Model):
    entry = models.ForeignKey(
        LexiconEntry,
        related_name='written_forms',
        on_delete=models.CASCADE,
    )
    written_form = models.CharField(max_length=300)
    normalized_written_form = models.CharField(max_length=300)
    commonness_priority = models.JSONField(default=list, blank=True)
    usage_labels = models.JSONField(default=list, blank=True)

    class Meta:
        indexes = [
            models.Index(
                fields=['normalized_written_form'],
                name='lex_written_normal_idx',
            ),
        ]


class LexiconReading(models.Model):
    entry = models.ForeignKey(
        LexiconEntry,
        related_name='readings',
        on_delete=models.CASCADE,
    )
    reading = models.CharField(max_length=300)
    normalized_reading = models.CharField(max_length=300)
    reading_restrictions = models.JSONField(default=list, blank=True)
    no_kanji_reading = models.BooleanField(default=False)
    commonness_priority = models.JSONField(default=list, blank=True)
    usage_labels = models.JSONField(default=list, blank=True)
    mora_count = models.PositiveSmallIntegerField(default=0)
    is_hiragana = models.BooleanField(default=False)
    is_eligible_distractor = models.BooleanField(default=False)
    priority_score = models.PositiveSmallIntegerField(default=999)

    class Meta:
        indexes = [
            models.Index(
                fields=['normalized_reading'],
                name='lex_reading_normal_idx',
            ),
            models.Index(
                fields=['is_eligible_distractor', 'mora_count', 'priority_score'],
                name='lex_reading_rank_idx',
            ),
        ]


class LexiconSense(models.Model):
    """Sense-level JMdict evidence, including orthography/reading restrictions."""

    entry = models.ForeignKey(
        LexiconEntry,
        related_name='senses',
        on_delete=models.CASCADE,
    )
    sense_index = models.PositiveSmallIntegerField()
    glosses = models.JSONField(default=list, blank=True)
    part_of_speech = models.JSONField(default=list, blank=True)
    usage_labels = models.JSONField(default=list, blank=True)
    restricted_written_forms = models.JSONField(default=list, blank=True)
    restricted_readings = models.JSONField(default=list, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['entry', 'sense_index'],
                name='unique_lexicon_sense',
            ),
        ]
        indexes = [
            models.Index(fields=['entry', 'sense_index'], name='lex_sense_entry_idx'),
        ]


class HiraganaKanjiDistractorSet(models.Model):
    """Precomputed Hiragana -> Kanji ambiguity decision and candidate pool."""

    class Status(models.TextChoices):
        PENDING = 'pending', 'Pending'
        RUNNING = 'running', 'Running'
        COMPLETED = 'completed', 'Completed'
        FAILED = 'failed', 'Failed'
        STALE = 'stale', 'Stale'

    class AmbiguityMode(models.TextChoices):
        READING_UNIQUE = 'reading_unique', 'Reading unique among choices'
        MEANING_REQUIRED = 'meaning_required', 'Meaning required for homophones'
        # Legacy values remain readable for pending questions and old pools.
        UNIQUE_READING = 'unique_reading', 'Unique reading'
        MEANING_HINT = 'homophone_with_meaning_hint', 'Homophone with meaning hint'
        CONTEXT = 'context_disambiguated', 'Context disambiguated'
        UNUSABLE = 'ambiguous_unusable', 'Ambiguous unusable'

    card = models.OneToOneField(
        Card,
        related_name='hiragana_kanji_distractor_set',
        on_delete=models.CASCADE,
    )
    target_entry = models.ForeignKey(
        LexiconEntry,
        related_name='hiragana_kanji_targets',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
    )
    target_reading = models.ForeignKey(
        LexiconReading,
        related_name='hiragana_kanji_targets',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
    )
    target_sense = models.ForeignKey(
        LexiconSense,
        related_name='hiragana_kanji_targets',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
    )
    prompt_fingerprint = models.CharField(max_length=64, blank=True, default='')
    ambiguity_mode = models.CharField(
        max_length=32,
        choices=AmbiguityMode.choices,
        default=AmbiguityMode.UNUSABLE,
    )
    accepted_orthographies = models.JSONField(default=list, blank=True)
    hint_snapshot = models.TextField(blank=True, default='')
    context_snapshot = models.TextField(blank=True, default='')
    source_dictionary_version = models.CharField(max_length=64, blank=True, default='')
    validation_version = models.CharField(max_length=16, default='1')
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING)
    last_error = models.CharField(max_length=500, blank=True, default='')
    completed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(
                fields=['status', 'validation_version', 'updated_at'],
                name='hk_set_status_idx',
            ),
        ]


class HiraganaKanjiDistractorCandidate(models.Model):
    """One validated candidate in a reusable per-card Hiragana -> Kanji pool."""

    class SourceType(models.TextChoices):
        SESSION = 'session', 'Session'
        SAME_DECK = 'same_deck', 'Same deck'
        JMDICT = 'jmdict', 'JMdict'
        CODEX_BACKFILL = 'codex_backfill', 'Codex backfill'
        OLLAMA = 'ollama', 'Ollama'
        GEMINI = 'gemini', 'Gemini'
        OPENAI = 'openai', 'OpenAI compatible'
        XKIRO = 'xkiro', 'Xkiro'
        NVIDIA = 'nvidia', 'NVIDIA'
        HUGGINGFACE = 'huggingface', 'Hugging Face'
        FAILOVER = 'failover', 'AI failover'

    class ValidationStatus(models.TextChoices):
        ACCEPTED = 'accepted', 'Accepted'
        REJECTED = 'rejected', 'Rejected'
        NEEDS_REVIEW = 'needs_review', 'Needs review'
        STALE = 'stale', 'Stale'

    distractor_set = models.ForeignKey(
        HiraganaKanjiDistractorSet,
        related_name='candidates',
        on_delete=models.CASCADE,
    )
    source_type = models.CharField(max_length=20, choices=SourceType.choices)
    source_card = models.ForeignKey(
        Card,
        related_name='hiragana_kanji_distractor_uses',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
    )
    lexicon_written_form = models.ForeignKey(
        LexiconWrittenForm,
        related_name='hiragana_kanji_distractor_uses',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
    )
    display_text = models.CharField(max_length=300)
    normalized_text = models.CharField(max_length=300)
    normalized_text_hash = models.CharField(max_length=64)
    candidate_group = models.CharField(max_length=40)
    rank_score = models.FloatField(default=0)
    rank_features = models.JSONField(default=dict, blank=True)
    validation_status = models.CharField(
        max_length=16,
        choices=ValidationStatus.choices,
        default=ValidationStatus.STALE,
    )
    validation_version = models.CharField(max_length=16, default='1')
    usage_count = models.PositiveIntegerField(default=0)
    shown_count = models.PositiveIntegerField(default=0)
    selected_count = models.PositiveIntegerField(default=0)
    selected_by_correct_attempt = models.PositiveIntegerField(default=0)
    selected_by_incorrect_attempt = models.PositiveIntegerField(default=0)
    ambiguity_report_count = models.PositiveIntegerField(default=0)
    last_used_at = models.DateTimeField(null=True, blank=True)
    last_selected_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['distractor_set', 'normalized_text_hash'],
                name='unique_hk_candidate_text',
            ),
        ]
        indexes = [
            models.Index(
                fields=['distractor_set', 'validation_status', '-rank_score'],
                name='hk_candidate_pool_idx',
            ),
        ]


class KanjiDistractorReview(models.Model):
    """Editorial workspace; only approved_candidates may enter a lesson pool."""

    card = models.ForeignKey(Card, on_delete=models.CASCADE, related_name='distractor_reviews')
    pipeline = models.CharField(max_length=24, choices=DistractorGenerationJob.Pipeline.choices)
    revision = models.PositiveIntegerField(default=0)
    candidates = models.JSONField(default=list)
    content_version = models.CharField(max_length=64, blank=True)
    validation = models.JSONField(default=dict)
    status = models.CharField(max_length=20, default='draft')
    source = models.CharField(max_length=16, default='manual')
    created_by = models.ForeignKey(User, null=True, on_delete=models.SET_NULL, related_name='+')
    reviewed_by = models.ForeignKey(User, null=True, on_delete=models.SET_NULL, related_name='+')
    approved_candidates = models.JSONField(default=list)
    approved_version = models.CharField(max_length=64, blank=True)
    approved_at = models.DateTimeField(null=True)
    ai_request_id = models.UUIDField(null=True, unique=True)
    ai_status = models.CharField(max_length=16, blank=True)
    ai_candidates = models.JSONField(default=list)
    ai_provider = models.CharField(max_length=100, blank=True)
    ai_model = models.CharField(max_length=300, blank=True)
    ai_error = models.CharField(max_length=300, blank=True)
    ai_started_at = models.DateTimeField(null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['card', 'pipeline'], name='unique_kanji_review')]
        indexes = [models.Index(fields=['ai_status', 'updated_at'], name='kanji_review_ai_queue')]


class KanjiDistractorReviewEvent(models.Model):
    review = models.ForeignKey(KanjiDistractorReview, on_delete=models.CASCADE, related_name='events')
    actor = models.ForeignKey(User, null=True, on_delete=models.SET_NULL)
    action = models.CharField(max_length=32)
    revision = models.PositiveIntegerField()
    snapshot = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)


class ReadingDistractorSet(models.Model):
    """Preparation state for one Kanji -> Hiragana multiple-choice card."""

    class Status(models.TextChoices):
        QUEUED = 'queued', 'Queued'
        RUNNING = 'running', 'Running'
        PAUSED = 'paused', 'Paused'
        FAILED = 'failed', 'Failed'
        COMPLETED = 'completed', 'Completed'

    card = models.OneToOneField(
        Card,
        related_name='reading_distractor_set',
        on_delete=models.CASCADE,
    )
    correct_lexicon_reading = models.ForeignKey(
        LexiconReading,
        related_name='confirmed_source_cards',
        null=True,
        blank=True,
        on_delete=models.PROTECT,
    )
    correct_answer_fingerprint = models.CharField(max_length=64, blank=True, default='')
    valid_readings = models.JSONField(default=list, blank=True)
    source_dictionary_version = models.CharField(max_length=64, blank=True, default='')
    validation_version = models.CharField(max_length=16, default='1')
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.QUEUED)
    last_error = models.CharField(max_length=500, blank=True, default='')
    completed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=['status', 'updated_at'], name='reading_set_status_idx'),
        ]


class ReadingDistractorAssignment(models.Model):
    """One of the exact three validated distractors selected for a card."""

    class Source(models.TextChoices):
        EXISTING_CACHE = 'existing_cache', 'Existing cache'
        CODEX_BACKFILL = 'codex_backfill', 'Codex backfill'
        SAME_DECK = 'same_deck', 'Same deck'
        JMDICT = 'jmdict', 'JMdict'
        OLLAMA = 'ollama', 'Ollama'
        GEMINI = 'gemini', 'Gemini'
        OPENAI = 'openai', 'OpenAI compatible'
        XKIRO = 'xkiro', 'Xkiro'
        NVIDIA = 'nvidia', 'NVIDIA'
        HUGGINGFACE = 'huggingface', 'Hugging Face'
        FAILOVER = 'failover', 'AI failover'
        CODEX_OFFLINE_BOOTSTRAP = 'codex_offline_bootstrap', 'Codex offline bootstrap'

    class DifficultyBand(models.TextChoices):
        NEAR = 'near', 'Near'
        MEDIUM = 'medium', 'Medium'
        EASY = 'easy', 'Easy'

    class ValidationStatus(models.TextChoices):
        ACCEPTED = 'accepted', 'Accepted'
        REJECTED = 'rejected', 'Rejected'
        STALE = 'stale', 'Stale'
        NEEDS_REVIEW = 'needs_review', 'Needs review'

    distractor_set = models.ForeignKey(
        ReadingDistractorSet,
        related_name='assignments',
        on_delete=models.CASCADE,
    )
    source_flashcard = models.ForeignKey(
        Card,
        related_name='verified_reading_distractors',
        null=True,
        blank=True,
        on_delete=models.CASCADE,
    )
    position = models.PositiveSmallIntegerField()
    source = models.CharField(max_length=32, choices=Source.choices)
    cache = models.ForeignKey(
        DistractorCache,
        related_name='reading_assignments',
        null=True,
        blank=True,
        on_delete=models.CASCADE,
    )
    source_card = models.ForeignKey(
        Card,
        related_name='reading_distractor_uses',
        null=True,
        blank=True,
        on_delete=models.CASCADE,
    )
    evidence_lexicon_reading = models.ForeignKey(
        LexiconReading,
        related_name='distractor_assignments',
        null=True,
        blank=True,
        on_delete=models.PROTECT,
    )
    distractor_reading = models.CharField(max_length=300, blank=True, default='')
    normalized_reading = models.CharField(max_length=300, blank=True, default='')
    normalized_reading_hash = models.CharField(max_length=64, blank=True, default='')
    evidence_lexicon_entry_id = models.PositiveBigIntegerField(null=True, blank=True)
    evidence_written_form = models.CharField(max_length=300, blank=True, default='')
    source_dictionary = models.CharField(max_length=32, blank=True, default='')
    source_dictionary_version = models.CharField(max_length=64, blank=True, default='')
    score = models.FloatField(default=0)
    difficulty_band = models.CharField(
        max_length=16,
        choices=DifficultyBand.choices,
        blank=True,
        default='',
    )
    transformation_signature = models.CharField(max_length=100, blank=True, default='')
    validation_status = models.CharField(
        max_length=16,
        choices=ValidationStatus.choices,
        default=ValidationStatus.STALE,
    )
    validation_rule_version = models.CharField(max_length=16, default='1')
    source_fingerprint = models.CharField(max_length=64, blank=True, default='')
    validation_version = models.CharField(max_length=16, default='1')
    usage_count = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['position', 'id']
        constraints = [
            models.UniqueConstraint(
                fields=['distractor_set', 'position'],
                name='unique_reading_assignment_position',
            ),
            models.UniqueConstraint(
                fields=['distractor_set', 'cache'],
                name='unique_reading_assignment_cache',
            ),
            models.UniqueConstraint(
                fields=['distractor_set', 'source_card'],
                name='unique_reading_assignment_card',
            ),
            models.UniqueConstraint(
                fields=['distractor_set', 'normalized_reading_hash'],
                name='unique_reading_assignment_hash',
            ),
            models.CheckConstraint(
                condition=models.Q(position__gte=0, position__lte=2),
                name='reading_assignment_position_range',
            ),
            models.CheckConstraint(
                condition=(
                    ~models.Q(validation_status='accepted')
                    | (
                        ~models.Q(distractor_reading='')
                        & ~models.Q(normalized_reading='')
                        & ~models.Q(normalized_reading_hash='')
                        & (
                            ~models.Q(source='jmdict')
                            | (
                                models.Q(evidence_lexicon_reading__isnull=False)
                                & ~models.Q(evidence_written_form='')
                                & ~models.Q(source_dictionary='')
                                & ~models.Q(source_dictionary_version='')
                            )
                        )
                    )
                ),
                name='accepted_reading_has_evidence',
            ),
        ]
        indexes = [
            models.Index(
                fields=['distractor_set', 'position'],
                name='reading_assignment_set_idx',
            ),
        ]
