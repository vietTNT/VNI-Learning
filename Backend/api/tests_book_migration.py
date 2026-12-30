from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase


class BookMigrationTests(TransactionTestCase):
    migrate_from = [('api', '0026_distractorgenerationjob')]
    migrate_to = [('api', '0027_books')]

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        executor = MigrationExecutor(connection)
        executor.migrate(cls.migrate_from)
        old_apps = executor.loader.project_state(cls.migrate_from).apps
        User = old_apps.get_model('api', 'User')
        Deck = old_apps.get_model('api', 'Deck')
        owner = User.objects.create(username='migration-owner')
        cls.legacy_deck_id = Deck.objects.create(user=owner, title='Legacy deck').pk

        executor = MigrationExecutor(connection)
        executor.migrate(cls.migrate_to)
        cls.apps = executor.loader.project_state(cls.migrate_to).apps

    @classmethod
    def tearDownClass(cls):
        MigrationExecutor(connection).migrate(cls.migrate_to)
        super().tearDownClass()

    def test_migration_backfills_legacy_decks_and_rolls_back(self):
        Deck = self.apps.get_model('api', 'Deck')
        Book = self.apps.get_model('api', 'Book')

        self.assertEqual(Deck.objects.get(pk=self.legacy_deck_id).level, 'unclassified')
        self.assertIsNotNone(Book)

        executor = MigrationExecutor(connection)
        executor.migrate(self.migrate_from)
        table_names = connection.introspection.table_names()
        self.assertNotIn('api_book', table_names)
        self.assertNotIn('api_bookdeck', table_names)

        executor = MigrationExecutor(connection)
        executor.migrate(self.migrate_to)
        self.apps = executor.loader.project_state(self.migrate_to).apps
