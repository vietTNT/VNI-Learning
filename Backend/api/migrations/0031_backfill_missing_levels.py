from django.db import migrations
from django.db.models import Q


def backfill_missing_levels(apps, schema_editor):
    Deck = apps.get_model('api', 'Deck')
    Book = apps.get_model('api', 'Book')

    Deck.objects.filter(
        Q(level__isnull=True) | Q(level='') | Q(level='unclassified')
    ).update(level='n2')
    Book.objects.filter(Q(level__isnull=True) | Q(level='')).update(level='n2')


class Migration(migrations.Migration):

    dependencies = [
        ('api', '0030_book_public_state'),
    ]

    operations = [
        migrations.RunPython(backfill_missing_levels, migrations.RunPython.noop),
    ]
