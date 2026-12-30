import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('api', '0022_add_reading_to_kanji_question_type')]

    operations = [
        migrations.CreateModel(
            name='LexiconSense',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('sense_index', models.PositiveSmallIntegerField()),
                ('glosses', models.JSONField(blank=True, default=list)),
                ('part_of_speech', models.JSONField(blank=True, default=list)),
                ('usage_labels', models.JSONField(blank=True, default=list)),
                ('restricted_written_forms', models.JSONField(blank=True, default=list)),
                ('restricted_readings', models.JSONField(blank=True, default=list)),
                (
                    'entry',
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name='senses',
                        to='api.lexiconentry',
                    ),
                ),
            ],
            options={
                'indexes': [
                    models.Index(fields=['entry', 'sense_index'], name='lex_sense_entry_idx'),
                ],
                'constraints': [
                    models.UniqueConstraint(
                        fields=('entry', 'sense_index'),
                        name='unique_lexicon_sense',
                    ),
                ],
            },
        ),
        migrations.AddField(
            model_name='learnquestion',
            name='accepted_choice_ids',
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.AddField(
            model_name='learnquestion',
            name='accepted_orthographies',
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.AddField(
            model_name='learnquestion',
            name='ambiguity_mode',
            field=models.CharField(blank=True, default='', max_length=32),
        ),
        migrations.AddField(
            model_name='learnquestion',
            name='choice_schema_version',
            field=models.PositiveSmallIntegerField(default=1),
        ),
        migrations.AddField(
            model_name='learnquestion',
            name='correct_choice_id',
            field=models.CharField(blank=True, default='', max_length=64),
        ),
        migrations.AddField(
            model_name='learnquestion',
            name='hint_snapshot',
            field=models.TextField(blank=True, default=''),
        ),
        migrations.AddField(
            model_name='learnquestion',
            name='selected_choice_id',
            field=models.CharField(blank=True, default='', max_length=64),
        ),
        migrations.AddField(
            model_name='learnquestion',
            name='target_lexeme_id',
            field=models.PositiveBigIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='learnquestion',
            name='target_sense_id',
            field=models.PositiveBigIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='learnquestion',
            name='validation_version',
            field=models.CharField(blank=True, default='', max_length=16),
        ),
        migrations.CreateModel(
            name='HiraganaKanjiDistractorSet',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('prompt_fingerprint', models.CharField(blank=True, default='', max_length=64)),
                (
                    'ambiguity_mode',
                    models.CharField(
                        choices=[
                            ('unique_reading', 'Unique reading'),
                            ('homophone_with_meaning_hint', 'Homophone with meaning hint'),
                            ('context_disambiguated', 'Context disambiguated'),
                            ('ambiguous_unusable', 'Ambiguous unusable'),
                        ],
                        default='ambiguous_unusable',
                        max_length=32,
                    ),
                ),
                ('accepted_orthographies', models.JSONField(blank=True, default=list)),
                ('hint_snapshot', models.TextField(blank=True, default='')),
                ('context_snapshot', models.TextField(blank=True, default='')),
                ('source_dictionary_version', models.CharField(blank=True, default='', max_length=64)),
                ('validation_version', models.CharField(default='1', max_length=16)),
                (
                    'status',
                    models.CharField(
                        choices=[
                            ('pending', 'Pending'),
                            ('running', 'Running'),
                            ('completed', 'Completed'),
                            ('failed', 'Failed'),
                            ('stale', 'Stale'),
                        ],
                        default='pending',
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
                        related_name='hiragana_kanji_distractor_set',
                        to='api.card',
                    ),
                ),
                (
                    'target_entry',
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name='hiragana_kanji_targets',
                        to='api.lexiconentry',
                    ),
                ),
                (
                    'target_reading',
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name='hiragana_kanji_targets',
                        to='api.lexiconreading',
                    ),
                ),
                (
                    'target_sense',
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name='hiragana_kanji_targets',
                        to='api.lexiconsense',
                    ),
                ),
            ],
            options={
                'indexes': [
                    models.Index(
                        fields=['status', 'validation_version', 'updated_at'],
                        name='hk_set_status_idx',
                    ),
                ],
            },
        ),
        migrations.CreateModel(
            name='HiraganaKanjiDistractorCandidate',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                (
                    'source_type',
                    models.CharField(
                        choices=[
                            ('session', 'Session'),
                            ('same_deck', 'Same deck'),
                            ('jmdict', 'JMdict'),
                            ('codex_backfill', 'Codex backfill'),
                        ],
                        max_length=20,
                    ),
                ),
                ('display_text', models.CharField(max_length=300)),
                ('normalized_text', models.CharField(max_length=300)),
                ('normalized_text_hash', models.CharField(max_length=64)),
                ('candidate_group', models.CharField(max_length=40)),
                ('rank_score', models.FloatField(default=0)),
                ('rank_features', models.JSONField(blank=True, default=dict)),
                (
                    'validation_status',
                    models.CharField(
                        choices=[
                            ('accepted', 'Accepted'),
                            ('rejected', 'Rejected'),
                            ('needs_review', 'Needs review'),
                            ('stale', 'Stale'),
                        ],
                        default='stale',
                        max_length=16,
                    ),
                ),
                ('validation_version', models.CharField(default='1', max_length=16)),
                ('usage_count', models.PositiveIntegerField(default=0)),
                ('shown_count', models.PositiveIntegerField(default=0)),
                ('selected_count', models.PositiveIntegerField(default=0)),
                ('selected_by_correct_attempt', models.PositiveIntegerField(default=0)),
                ('selected_by_incorrect_attempt', models.PositiveIntegerField(default=0)),
                ('ambiguity_report_count', models.PositiveIntegerField(default=0)),
                ('last_used_at', models.DateTimeField(blank=True, null=True)),
                ('last_selected_at', models.DateTimeField(blank=True, null=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                (
                    'distractor_set',
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name='candidates',
                        to='api.hiraganakanjidistractorset',
                    ),
                ),
                (
                    'lexicon_written_form',
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name='hiragana_kanji_distractor_uses',
                        to='api.lexiconwrittenform',
                    ),
                ),
                (
                    'source_card',
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name='hiragana_kanji_distractor_uses',
                        to='api.card',
                    ),
                ),
            ],
            options={
                'indexes': [
                    models.Index(
                        fields=['distractor_set', 'validation_status', '-rank_score'],
                        name='hk_candidate_pool_idx',
                    ),
                ],
                'constraints': [
                    models.UniqueConstraint(
                        fields=('distractor_set', 'normalized_text_hash'),
                        name='unique_hk_candidate_text',
                    ),
                ],
            },
        ),
    ]
