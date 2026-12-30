from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('api', '0009_testquestion_testresponse_testsession_and_more'),
    ]

    operations = [
        migrations.AddField(
            model_name='testquestion',
            name='accepted_answers_snapshot',
            field=models.JSONField(default=dict),
        ),
    ]
