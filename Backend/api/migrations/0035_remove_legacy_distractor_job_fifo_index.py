from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('api', '0034_directional_distractor_generation_jobs'),
    ]

    operations = [
        migrations.RemoveIndex(
            model_name='distractorgenerationjob',
            name='distractor_job_fifo_idx',
        ),
    ]
