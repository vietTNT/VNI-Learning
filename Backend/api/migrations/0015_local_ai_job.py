# Generated manually for the persistent Local AI FIFO queue.
import uuid

from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [('api', '0014_passwordactiontoken_admin_action_and_more')]

    operations = [
        migrations.CreateModel(
            name='LocalAIJob',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('title', models.CharField(max_length=200)),
                ('front_lang', models.CharField(max_length=50)),
                ('back_lang', models.CharField(max_length=50)),
                ('furigana_front', models.BooleanField(default=False)),
                ('status', models.CharField(choices=[('queued', 'Queued'), ('running', 'Running'), ('succeeded', 'Succeeded'), ('failed', 'Failed')], default='queued', max_length=16)),
                ('error_code', models.CharField(blank=True, default='', max_length=64)),
                ('error_message', models.CharField(blank=True, default='', max_length=500)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('started_at', models.DateTimeField(blank=True, null=True)),
                ('completed_at', models.DateTimeField(blank=True, null=True)),
                ('deck', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='local_ai_jobs', to='api.deck')),
                ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='local_ai_jobs', to=settings.AUTH_USER_MODEL)),
            ],
            options={'indexes': [models.Index(fields=['status', 'created_at'], name='local_ai_job_fifo_idx')]},
        ),
        migrations.CreateModel(
            name='LocalAIJobUpload',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('file', models.FileField(upload_to='local_ai_jobs/%Y/%m/%d')),
                ('original_name', models.CharField(max_length=255)),
                ('job', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='uploads', to='api.localaijob')),
            ],
        ),
    ]
