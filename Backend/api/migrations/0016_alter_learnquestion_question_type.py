# Generated manually to add the Kanji-to-Hiragana multiple-choice mode.

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('api', '0015_local_ai_job')]

    operations = [
        migrations.AlterField(
            model_name='learnsessioncard',
            name='last_question_type',
            field=models.CharField(blank=True, max_length=32),
        ),
        migrations.AlterField(
            model_name='learnquestion',
            name='question_type',
            field=models.CharField(
                choices=[
                    ('multiple_choice', 'Multiple choice'),
                    ('reading_multiple_choice', 'Kanji reading multiple choice'),
                    ('written', 'Written'),
                    ('reading', 'Kanji reading'),
                ],
                max_length=32,
            ),
        ),
    ]
