from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('api', '0031_backfill_missing_levels'),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name='readingdistractorassignment',
            name='accepted_reading_has_evidence',
        ),
        migrations.AddField(
            model_name='readingdistractorassignment',
            name='usage_count',
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.AlterField(
            model_name='hiraganakanjidistractorcandidate',
            name='source_type',
            field=models.CharField(
                choices=[
                    ('session', 'Session'),
                    ('same_deck', 'Same deck'),
                    ('jmdict', 'JMdict'),
                    ('codex_backfill', 'Codex backfill'),
                    ('ollama', 'Ollama'),
                    ('gemini', 'Gemini'),
                    ('openai', 'OpenAI compatible'),
                    ('xkiro', 'Xkiro'),
                    ('nvidia', 'NVIDIA'),
                    ('huggingface', 'Hugging Face'),
                    ('failover', 'AI failover'),
                ],
                max_length=20,
            ),
        ),
        migrations.AlterField(
            model_name='readingdistractorassignment',
            name='source',
            field=models.CharField(
                choices=[
                    ('existing_cache', 'Existing cache'),
                    ('codex_backfill', 'Codex backfill'),
                    ('same_deck', 'Same deck'),
                    ('jmdict', 'JMdict'),
                    ('ollama', 'Ollama'),
                    ('gemini', 'Gemini'),
                    ('openai', 'OpenAI compatible'),
                    ('xkiro', 'Xkiro'),
                    ('nvidia', 'NVIDIA'),
                    ('huggingface', 'Hugging Face'),
                    ('failover', 'AI failover'),
                ],
                max_length=20,
            ),
        ),
        migrations.AddConstraint(
            model_name='readingdistractorassignment',
            constraint=models.CheckConstraint(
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
        ),
    ]
