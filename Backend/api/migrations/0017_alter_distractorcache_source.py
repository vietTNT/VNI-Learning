from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('api', '0016_alter_learnquestion_question_type')]

    operations = [
        migrations.AlterField(
            model_name='distractorcache',
            name='source',
            field=models.CharField(
                choices=[('database', 'Database'), ('ollama', 'Ollama'), ('gemini', 'Gemini')],
                max_length=16,
            ),
        ),
    ]
