from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('api', '0023_hiragana_kanji_distractor_pool'),
    ]

    operations = [
        migrations.AddField(
            model_name='learnquestion',
            name='hint_available',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='learnquestion',
            name='hint_required',
            field=models.BooleanField(default=False),
        ),
        migrations.AlterField(
            model_name='hiraganakanjidistractorset',
            name='ambiguity_mode',
            field=models.CharField(
                choices=[
                    ('reading_unique', 'Reading unique among choices'),
                    ('meaning_required', 'Meaning required for homophones'),
                    ('unique_reading', 'Unique reading'),
                    ('homophone_with_meaning_hint', 'Homophone with meaning hint'),
                    ('context_disambiguated', 'Context disambiguated'),
                    ('ambiguous_unusable', 'Ambiguous unusable'),
                ],
                default='ambiguous_unusable',
                max_length=32,
            ),
        ),
    ]
