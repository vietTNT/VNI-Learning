import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('api', '0033_local_ai_job_level'),
    ]

    operations = [
        migrations.AlterField(
            model_name='distractorgenerationjob',
            name='card',
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name='distractor_generation_jobs',
                to='api.card',
            ),
        ),
        migrations.AddField(
            model_name='distractorgenerationjob',
            name='algorithm_version',
            field=models.CharField(default='1', max_length=32),
        ),
        migrations.AddField(
            model_name='distractorgenerationjob',
            name='pipeline',
            field=models.CharField(
                choices=[
                    ('kanji_to_hiragana', 'Kanji to Hiragana'),
                    ('hiragana_to_kanji', 'Hiragana to Kanji'),
                    ('remote_precompute', 'Remote precompute'),
                ],
                default='kanji_to_hiragana',
                max_length=32,
            ),
        ),
        migrations.AddField(
            model_name='distractorgenerationjob',
            name='reason_code',
            field=models.CharField(blank=True, default='', max_length=64),
        ),
        migrations.AlterField(
            model_name='distractorgenerationjob',
            name='status',
            field=models.CharField(
                choices=[
                    ('queued', 'Queued'),
                    ('running', 'Running'),
                    ('paused', 'Paused'),
                    ('succeeded', 'Succeeded'),
                    ('failed', 'Failed'),
                ],
                default='queued',
                max_length=16,
            ),
        ),
        migrations.AddConstraint(
            model_name='distractorgenerationjob',
            constraint=models.UniqueConstraint(
                fields=('card', 'pipeline', 'algorithm_version'),
                name='unique_distractor_job_pipeline_version',
            ),
        ),
        migrations.AddIndex(
            model_name='distractorgenerationjob',
            index=models.Index(
                fields=['status', 'pipeline', 'updated_at'],
                name='distractor_pipeline_fifo_idx',
            ),
        ),
    ]
