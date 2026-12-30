from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('api', '0035_remove_legacy_distractor_job_fifo_index'),
    ]

    operations = [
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
                    ('codex_offline_bootstrap', 'Codex offline bootstrap'),
                ],
                max_length=32,
            ),
        ),
    ]
