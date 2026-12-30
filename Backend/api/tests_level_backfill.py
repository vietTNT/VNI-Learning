from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase


class MissingLevelBackfillMigrationTests(TransactionTestCase):
    migrate_from = [('api', '0030_book_public_state')]
    migrate_to = [('api', '0031_backfill_missing_levels')]

    @classmethod
    def setUpClass(cls):
        super().setUpClass()

        executor = MigrationExecutor(connection)
        executor.migrate(cls.migrate_from)
        old_apps = executor.loader.project_state(cls.migrate_from).apps
        User = old_apps.get_model('api', 'User')
        Deck = old_apps.get_model('api', 'Deck')
        Book = old_apps.get_model('api', 'Book')

        owner = User.objects.create(username='level-backfill-owner')
        cls.unclassified_deck_id = Deck.objects.create(
            user=owner,
            title='Legacy deck',
            level='unclassified',
        ).pk
        cls.n2_deck_id = Deck.objects.create(
            user=owner,
            title='Existing N2 deck',
            level='n2',
        ).pk
        cls.n5_deck_id = Deck.objects.create(
            user=owner,
            title='Existing N5 deck',
            level='n5',
        ).pk
        cls.blank_book_id = Book.objects.create(
            owner=owner,
            name='Legacy book',
            level='',
            cover_type='system',
        ).pk
        cls.n2_book_id = Book.objects.create(
            owner=owner,
            name='Existing N2 book',
            level='n2',
            cover_type='system',
        ).pk

        executor = MigrationExecutor(connection)
        executor.migrate(cls.migrate_to)
        cls.apps = executor.loader.project_state(cls.migrate_to).apps

    @classmethod
    def tearDownClass(cls):
        MigrationExecutor(connection).migrate(cls.migrate_to)
        super().tearDownClass()

    def test_backfills_only_missing_levels_to_n2(self):
        Deck = self.apps.get_model('api', 'Deck')
        Book = self.apps.get_model('api', 'Book')

        self.assertEqual(Deck.objects.get(pk=self.unclassified_deck_id).level, 'n2')
        self.assertEqual(Deck.objects.get(pk=self.n2_deck_id).level, 'n2')
        self.assertEqual(Deck.objects.get(pk=self.n5_deck_id).level, 'n5')
        self.assertEqual(Book.objects.get(pk=self.blank_book_id).level, 'n2')
        self.assertEqual(Book.objects.get(pk=self.n2_book_id).level, 'n2')
