from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('api', '0038_aiconfiguration_aiusageevent'),
    ]

    operations = [
        migrations.AddField(
            model_name='localaijob',
            name='attempt_count',
            field=models.PositiveSmallIntegerField(default=0),
        ),
        migrations.AddField(
            model_name='localaijob',
            name='claim_token',
            field=models.UUIDField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name='localaijob',
            name='heartbeat_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='localaijob',
            name='furigana_back',
            field=models.BooleanField(default=False),
        ),
    ]
