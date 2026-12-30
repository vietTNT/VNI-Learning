from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('api', '0045_card_example_highlight')]
    operations = [
        migrations.AddField(
            model_name='learnsession',
            name='source_deck_ids',
            field=models.JSONField(default=list, blank=True),
        ),
    ]
