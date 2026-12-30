from django.db import transaction
from django.db.models.signals import post_delete, post_save, pre_save
from django.dispatch import receiver

from api.models import Book, Card, Deck, HiraganaKanjiDistractorSet
from api.services.lexicon import is_kanji_reading_eligible
from api.services.reading_distractors import (
    cleanup_ineligible_reading_precompute,
    request_deck_rebuild,
)


@receiver(pre_save, sender=Card)
def remember_previous_card_deck(sender, instance, **kwargs):
    if kwargs.get('raw'):
        return
    if not instance.pk:
        instance._reading_previous_deck_id = None
        return
    instance._reading_previous_deck_id = (
        sender.objects.filter(pk=instance.pk).values_list('deck_id', flat=True).first()
    )


@receiver(post_save, sender=Card)
def rebuild_after_card_save(sender, instance, created, **kwargs):
    if kwargs.get('raw'):
        return
    previous_deck_id = getattr(instance, '_reading_previous_deck_id', None)
    if previous_deck_id and previous_deck_id != instance.deck_id:
        request_deck_rebuild(previous_deck_id)
    request_deck_rebuild(instance.deck_id)
    eligible = is_kanji_reading_eligible(instance)
    if not eligible:
        cleanup_ineligible_reading_precompute([instance.pk])
    elif created:
        HiraganaKanjiDistractorSet.objects.update_or_create(
            card=instance,
            defaults={
                'status': HiraganaKanjiDistractorSet.Status.PENDING,
                'last_error': '',
                'completed_at': None,
            },
        )


@receiver(post_delete, sender=Card)
def rebuild_after_card_delete(sender, instance, **kwargs):
    request_deck_rebuild(instance.deck_id)


@receiver(post_delete, sender=Book)
def delete_private_book_cover(sender, instance, **kwargs):
    if instance.cover_image:
        storage = instance.cover_image.storage
        name = instance.cover_image.name
        transaction.on_commit(lambda: storage.delete(name))


@receiver(pre_save, sender=Deck)
def remember_previous_deck_distractor_inputs(sender, instance, **kwargs):
    if kwargs.get('raw'):
        return
    if not instance.pk:
        instance._reading_previous_distractor_inputs = None
        return
    instance._reading_previous_distractor_inputs = sender.objects.filter(pk=instance.pk).values_list(
        'front_lang',
        'back_lang',
        'level',
    ).first()


@receiver(post_save, sender=Deck)
def rebuild_after_deck_distractor_input_change(sender, instance, created, **kwargs):
    if kwargs.get('raw'):
        return
    if created:
        return
    previous = getattr(instance, '_reading_previous_distractor_inputs', None)
    current = (instance.front_lang, instance.back_lang, instance.level)
    if previous is not None and previous != current:
        request_deck_rebuild(instance.pk)
