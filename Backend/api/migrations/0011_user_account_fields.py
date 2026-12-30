from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('api', '0010_testquestion_accepted_answers_snapshot')]

    operations = [
        migrations.AddField(model_name='user', name='bio', field=models.CharField(blank=True, default='', max_length=300)),
        migrations.AddField(model_name='user', name='display_name', field=models.CharField(blank=True, default='', max_length=100)),
        migrations.AddField(model_name='user', name='email_verified', field=models.BooleanField(default=False)),
        migrations.AddField(model_name='user', name='google_linked', field=models.BooleanField(default=False)),
        migrations.AddField(model_name='user', name='verification_sent_at', field=models.DateTimeField(blank=True, null=True)),
    ]
