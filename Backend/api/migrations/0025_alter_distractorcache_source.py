from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('api', '0024_learnquestion_hint_state_and_ambiguity_modes'),
    ]

    operations = [
        migrations.AlterField(
            model_name='distractorcache',
            name='source',
            field=models.CharField(
                choices=[
                    ('database', 'Database'),
                    ('ollama', 'Ollama'),
                    ('gemini', 'Gemini'),
                    ('xkiro', 'Xkiro'),
                    ('codex_backfill', 'Codex backfill'),
                ],
                max_length=16,
            ),
        ),
    ]
