from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('api', '0021_binary_safe_reading_uniqueness')]

    operations = [
        migrations.AlterField(
            model_name='learnquestion',
            name='question_type',
            field=models.CharField(
                choices=[
                    ('multiple_choice', 'Multiple choice'),
                    ('reading_multiple_choice', 'Kanji reading multiple choice'),
                    ('reading_to_kanji', 'Hiragana to Kanji multiple choice'),
                    ('written', 'Written'),
                    ('reading', 'Kanji reading'),
                ],
                max_length=32,
            ),
        ),
    ]
