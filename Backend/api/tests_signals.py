from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.test import SimpleTestCase

from api import signals
from api.models import Card, Deck


class FixtureSignalTests(SimpleTestCase):
    def test_card_pre_save_ignores_raw_fixture_objects(self):
        sender = Mock()
        instance = SimpleNamespace(pk=1)

        signals.remember_previous_card_deck(
            sender=sender,
            instance=instance,
            raw=True,
        )

        sender.objects.filter.assert_not_called()

    def test_card_post_save_ignores_raw_fixture_objects(self):
        instance = SimpleNamespace(pk=1, deck_id=2)

        with (
            patch('api.signals.request_deck_rebuild') as request_rebuild,
            patch('api.signals.is_kanji_reading_eligible') as is_eligible,
            patch(
                'api.signals.cleanup_ineligible_reading_precompute'
            ) as cleanup,
        ):
            signals.rebuild_after_card_save(
                sender=Card,
                instance=instance,
                created=True,
                raw=True,
            )

        request_rebuild.assert_not_called()
        is_eligible.assert_not_called()
        cleanup.assert_not_called()

    def test_deck_pre_save_ignores_raw_fixture_objects(self):
        sender = Mock()
        instance = SimpleNamespace(pk=1)

        signals.remember_previous_deck_distractor_inputs(
            sender=sender,
            instance=instance,
            raw=True,
        )

        sender.objects.filter.assert_not_called()

    def test_deck_post_save_ignores_raw_fixture_objects(self):
        instance = SimpleNamespace(
            pk=1,
            front_lang='Japanese',
            back_lang='Vietnamese',
            level='n5',
            _reading_previous_distractor_inputs=(
                'English',
                'Vietnamese',
                'n5',
            ),
        )

        with patch('api.signals.request_deck_rebuild') as request_rebuild:
            signals.rebuild_after_deck_distractor_input_change(
                sender=Deck,
                instance=instance,
                created=False,
                raw=True,
            )

        request_rebuild.assert_not_called()
