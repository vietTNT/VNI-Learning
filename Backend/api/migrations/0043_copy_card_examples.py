from django.db import migrations


def copy_examples(apps, schema_editor):
    Card = apps.get_model('api', 'Card')
    Example = apps.get_model('api', 'CardExample')
    alias = schema_editor.connection.alias
    pending = []
    for card in Card.objects.using(alias).exclude(example_sentence='').only('pk', 'example_sentence', 'example_translation').iterator(chunk_size=500):
        if card.example_sentence.strip():
            pending.append(Example(card_id=card.pk, sentence=card.example_sentence, translation=card.example_translation, position=0))
        if len(pending) >= 500:
            Example.objects.using(alias).bulk_create(pending, ignore_conflicts=True, batch_size=500)
            pending = []
    if pending:
        Example.objects.using(alias).bulk_create(pending, ignore_conflicts=True, batch_size=500)


class Migration(migrations.Migration):
    dependencies = [('api', '0042_card_examples')]
    # Keep legacy columns intact. Reversing this data step intentionally preserves
    # copied examples; reverting the schema would remove additional examples.
    operations = [migrations.RunPython(copy_examples, migrations.RunPython.noop)]
