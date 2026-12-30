import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('api', '0017_alter_distractorcache_source')]

    operations = [
        migrations.AlterField(
            model_name='distractorcache',
            name='source',
            field=models.CharField(
                choices=[
                    ('database', 'Database'),
                    ('ollama', 'Ollama'),
                    ('gemini', 'Gemini'),
                    ('codex_backfill', 'Codex backfill'),
                ],
                max_length=16,
            ),
        ),
        migrations.CreateModel(
            name='ReadingDistractorSet',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('correct_answer_fingerprint', models.CharField(blank=True, default='', max_length=64)),
                ('validation_version', models.CharField(default='1', max_length=16)),
                (
                    'status',
                    models.CharField(
                        choices=[
                            ('queued', 'Queued'),
                            ('running', 'Running'),
                            ('paused', 'Paused'),
                            ('failed', 'Failed'),
                            ('completed', 'Completed'),
                        ],
                        default='queued',
                        max_length=16,
                    ),
                ),
                ('last_error', models.CharField(blank=True, default='', max_length=500)),
                ('completed_at', models.DateTimeField(blank=True, null=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                (
                    'card',
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name='reading_distractor_set',
                        to='api.card',
                    ),
                ),
            ],
            options={
                'indexes': [
                    models.Index(fields=['status', 'updated_at'], name='reading_set_status_idx')
                ],
            },
        ),
        migrations.CreateModel(
            name='ReadingDistractorAssignment',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('position', models.PositiveSmallIntegerField()),
                (
                    'source',
                    models.CharField(
                        choices=[
                            ('existing_cache', 'Existing cache'),
                            ('codex_backfill', 'Codex backfill'),
                            ('same_deck', 'Same deck'),
                        ],
                        max_length=20,
                    ),
                ),
                ('source_fingerprint', models.CharField(blank=True, default='', max_length=64)),
                ('validation_version', models.CharField(default='1', max_length=16)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                (
                    'cache',
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name='reading_assignments',
                        to='api.distractorcache',
                    ),
                ),
                (
                    'distractor_set',
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name='assignments',
                        to='api.readingdistractorset',
                    ),
                ),
                (
                    'source_card',
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name='reading_distractor_uses',
                        to='api.card',
                    ),
                ),
            ],
            options={
                'ordering': ['position', 'id'],
                'indexes': [
                    models.Index(
                        fields=['distractor_set', 'position'],
                        name='reading_assignment_set_idx',
                    )
                ],
                'constraints': [
                    models.UniqueConstraint(
                        fields=('distractor_set', 'position'),
                        name='unique_reading_assignment_position',
                    ),
                    models.UniqueConstraint(
                        fields=('distractor_set', 'cache'),
                        name='unique_reading_assignment_cache',
                    ),
                    models.UniqueConstraint(
                        fields=('distractor_set', 'source_card'),
                        name='unique_reading_assignment_card',
                    ),
                    models.CheckConstraint(
                        condition=models.Q(('position__gte', 0), ('position__lte', 2)),
                        name='reading_assignment_position_range',
                    ),
                    models.CheckConstraint(
                        condition=(
                            models.Q(('cache__isnull', False), ('source_card__isnull', True))
                            | models.Q(('cache__isnull', True), ('source_card__isnull', False))
                        ),
                        name='reading_assignment_exact_source',
                    ),
                ],
            },
        ),
    ]
