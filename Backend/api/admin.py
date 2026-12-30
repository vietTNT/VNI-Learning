from django.contrib import admin

from api.models import (
    DeckDistractorRebuildJob,
    DistractorGenerationJob,
    ReadingDistractorAssignment,
    ReadingDistractorSet,
)


class ReadingDistractorAssignmentInline(admin.TabularInline):
    model = ReadingDistractorAssignment
    extra = 0
    readonly_fields = (
        'position',
        'source',
        'cache',
        'source_card',
        'source_flashcard',
        'distractor_reading',
        'normalized_reading',
        'normalized_reading_hash',
        'evidence_lexicon_reading',
        'evidence_lexicon_entry_id',
        'evidence_written_form',
        'source_dictionary',
        'source_dictionary_version',
        'score',
        'difficulty_band',
        'transformation_signature',
        'validation_status',
        'validation_rule_version',
        'source_fingerprint',
        'validation_version',
        'created_at',
        'updated_at',
    )
    can_delete = False


@admin.register(ReadingDistractorSet)
class ReadingDistractorSetAdmin(admin.ModelAdmin):
    list_display = (
        'card_id',
        'status',
        'validation_version',
        'completed_at',
        'updated_at',
    )
    list_filter = ('status', 'validation_version')
    search_fields = (
        'card__front_content',
        'card__front_reading',
        'card__deck__title',
    )
    readonly_fields = (
        'card',
        'correct_lexicon_reading',
        'correct_answer_fingerprint',
        'valid_readings',
        'source_dictionary_version',
        'validation_version',
        'status',
        'last_error',
        'completed_at',
        'created_at',
        'updated_at',
    )
    inlines = (ReadingDistractorAssignmentInline,)


@admin.register(DeckDistractorRebuildJob)
class DeckDistractorRebuildJobAdmin(admin.ModelAdmin):
    list_display = ('id', 'deck', 'status', 'attempt_count', 'requeue_requested', 'updated_at')
    list_filter = ('status', 'requeue_requested')
    search_fields = ('deck__title', 'deck__user__username')
    readonly_fields = (
        'deck', 'status', 'attempt_count', 'requeue_requested', 'error_message',
        'created_at', 'updated_at', 'started_at', 'completed_at',
    )


@admin.register(DistractorGenerationJob)
class DistractorGenerationJobAdmin(admin.ModelAdmin):
    list_display = (
        'id', 'card', 'pipeline', 'algorithm_version', 'status', 'reason_code',
        'attempt_count', 'requeue_requested', 'updated_at',
    )
    list_filter = ('pipeline', 'status', 'reason_code', 'requeue_requested')
    search_fields = ('card__front_content', 'card__deck__title')
    readonly_fields = (
        'card', 'pipeline', 'algorithm_version', 'fingerprint', 'status', 'reason_code',
        'attempt_count', 'requeue_requested', 'error_message', 'created_at',
        'updated_at', 'started_at', 'completed_at',
    )
