import json
from pathlib import Path
from tempfile import TemporaryDirectory

from django.test import TestCase, override_settings

from api.models import (
    Card,
    Deck,
    DistractorGenerationJob,
    LexiconEntry,
    LexiconReading,
    LexiconWrittenForm,
    ReadingDistractorAssignment,
    ReadingDistractorSet,
    User,
)
from api.services.k2h_corpus_activation import (
    CorpusValidationError,
    apply_manifest,
    audit_activated_manifest,
    build_import_manifest,
    rollback_activation,
    snapshot_activation_state,
)
from api.services.vnext_execution import KANJI_TO_HIRAGANA, resolve_required_version
from api.tests_reading_distractor_precompute import import_fixture


@override_settings(K2H_PERSISTED_ACTIVATION_ENABLED=True)
class K2HCorpusActivationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.snapshot = import_fixture()
        cls.user = User.objects.create_user(username="k2h-activation")
        cls.deck = Deck.objects.create(
            user=cls.user,
            title="K2H activation",
            front_lang="Japanese",
            back_lang="Vietnamese",
            level="n2",
        )
        cls.tsugu = Card.objects.create(
            pk=917,
            deck=cls.deck,
            front_content="注ぐ",
            front_reading="つぐ",
            back_content="rót",
        )
        cls.sosogu = Card.objects.create(
            pk=918,
            deck=cls.deck,
            front_content="注ぐ",
            front_reading="そそぐ",
            back_content="dội",
        )
        cls.candidates = {}
        for offset, (written, reading) in enumerate((
            ("直ぐ", "すぐ"),
            ("脱ぐ", "ぬぐ"),
            ("仏具", "ぶぐ"),
            ("刮ぐ", "こそぐ"),
            ("歩削ぐ", "ほそぐ"),
            ("模削ぐ", "もそぐ"),
        ), start=1):
            entry = LexiconEntry.objects.create(
                snapshot=cls.snapshot,
                entry_id=9000 + offset,
                part_of_speech=["v5g"],
                priority_score=1,
            )
            written_row = LexiconWrittenForm.objects.create(
                entry=entry,
                written_form=written,
                normalized_written_form=written,
            )
            reading_row = LexiconReading.objects.create(
                entry=entry,
                reading=reading,
                normalized_reading=reading,
                mora_count=len(reading),
                is_hiragana=True,
                is_eligible_distractor=True,
                priority_score=1,
            )
            cls.candidates[reading] = (reading_row, written_row)

    def artifact_row(self, card, distractors, quality):
        pool = []
        for reading in distractors:
            reading_row, written_row = self.candidates[reading]
            pool.append({
                "candidate_id": f"codex:{reading_row.pk}",
                "reading": reading,
                "normalized_reading": reading,
                "source_type": "codex_offline_bootstrap",
                "source_card_id": None,
                "source_written_form": written_row.written_form,
                "canonical_id": f"jmdict:{reading_row.entry.entry_id}",
                "jmdict_evidence": {
                    "lexicon_reading_id": reading_row.pk,
                    "entry_id": reading_row.entry.entry_id,
                    "written_form": written_row.written_form,
                    "dictionary": self.snapshot.source_dictionary,
                    "version": self.snapshot.source_version,
                },
                "production_score": 80.0,
                "difficulty_band": "near",
                "transformation_signature": "test:near",
                "validation": {
                    "accepted": True,
                    "evidence_backed": True,
                    "backend_validator": "validate_reading_distractor_diagnostic",
                    "lexical_validator": "_lexical_rule_evidence",
                },
                "quality": {},
                "ai_generated": False,
                "codex_offline_generated": True,
                "baseline_current": False,
                "hard_flags": [],
            })
        valid = ["そそぐ", "つぐ"]
        return {
            "deck_id": card.deck_id,
            "card_id": card.pk,
            "written": card.front_content,
            "current_card_reading": card.front_reading,
            "correct_answer": card.front_reading,
            "target_verified": True,
            "same_written_cards_in_current_deck": [
                {"card_id": self.tsugu.pk, "reading": "つぐ", "normalized_reading": "つぐ"},
                {"card_id": self.sosogu.pk, "reading": "そそぐ", "normalized_reading": "そそぐ"},
            ],
            "all_valid_readings": valid,
            "alternate_valid_blacklist": [value for value in valid if value != card.front_reading],
            "safe_candidate_pool": pool,
            "selected_distractors": list(distractors),
            "proposed_mode": "MCQ",
            "triplet_quality_class": quality,
            "hard_validation": {
                "flags": [],
                "valid_reading_intersection": [card.front_reading],
            },
            "versions": {
                "algorithm": "9",
                "validator": "9",
                "dictionary": self.snapshot.source_version,
                "codex_bootstrap_provenance": "codex_offline_bootstrap",
            },
        }

    def write_artifact(self, directory, rows=None):
        rows = rows or [
            self.artifact_row(self.tsugu, ("すぐ", "ぬぐ", "ぶぐ"), "ACCEPTABLE"),
            self.artifact_row(self.sosogu, ("こそぐ", "ほそぐ", "もそぐ"), "GOOD"),
        ]
        path = Path(directory) / "corpus.jsonl"
        path.write_text(
            "".join(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n" for row in rows),
            encoding="utf-8",
        )
        return path

    def test_manifest_revalidates_card_deck_blacklist_and_lexical_evidence(self):
        with TemporaryDirectory() as directory:
            manifest = build_import_manifest(self.write_artifact(directory))

        self.assertEqual(manifest["rejected"], [])
        self.assertEqual([row["card_id"] for row in manifest["rows"]], [917, 918])
        self.assertEqual(manifest["summary"]["accepted"], 2)
        self.assertEqual(manifest["summary"]["rejected"], 0)
        self.assertEqual(manifest["rows"][0]["selected_distractors"], ["すぐ", "ぬぐ", "ぶぐ"])
        self.assertEqual(manifest["rows"][1]["selected_distractors"], ["こそぐ", "ほそぐ", "もそぐ"])
        self.assertEqual(len(manifest["sha256"]), 64)

    def test_apply_routes_only_manifest_cards_to_v9_and_is_idempotent(self):
        with TemporaryDirectory() as directory:
            manifest = build_import_manifest(self.write_artifact(directory))
        baseline = snapshot_activation_state([917, 918])

        first = apply_manifest(manifest)
        second = apply_manifest(manifest)

        self.assertEqual(first["created_or_updated"], 2)
        self.assertEqual(second["unchanged"], 2)
        self.assertEqual(resolve_required_version(self.tsugu, KANJI_TO_HIRAGANA), "9")
        self.assertEqual(resolve_required_version(self.sosogu, KANJI_TO_HIRAGANA), "9")
        self.assertEqual(ReadingDistractorSet.objects.count(), 2)
        self.assertEqual(ReadingDistractorAssignment.objects.count(), 6)
        self.assertEqual(
            ReadingDistractorAssignment.objects.filter(
                source=ReadingDistractorAssignment.Source.CODEX_OFFLINE_BOOTSTRAP,
            ).count(),
            6,
        )
        self.assertEqual(
            DistractorGenerationJob.objects.filter(
                reason_code=DistractorGenerationJob.ReasonCode.AUDITED_CORPUS_ACTIVATED,
            ).count(),
            2,
        )
        self.assertEqual(audit_activated_manifest(manifest)["hard_violations"], 0)

        rollback_activation(baseline)
        self.assertEqual(resolve_required_version(self.tsugu, KANJI_TO_HIRAGANA), "8")
        self.assertEqual(ReadingDistractorSet.objects.count(), 0)
        self.assertEqual(ReadingDistractorAssignment.objects.count(), 0)

    def test_manifest_rejects_changed_card_source_instead_of_replacing_target(self):
        row = self.artifact_row(self.tsugu, ("すぐ", "ぬぐ", "ぶぐ"), "GOOD")
        row["current_card_reading"] = "そそぐ"
        row["correct_answer"] = "そそぐ"
        with TemporaryDirectory() as directory:
            path = self.write_artifact(directory, [row])
            with self.assertRaises(CorpusValidationError):
                build_import_manifest(path, fail_on_rejection=True)

    def test_unmarked_v9_job_does_not_activate_route(self):
        DistractorGenerationJob.objects.create(
            card=self.tsugu,
            pipeline=KANJI_TO_HIRAGANA,
            algorithm_version="9",
            fingerprint="a" * 64,
            status=DistractorGenerationJob.Status.SUCCEEDED,
        )

        self.assertEqual(resolve_required_version(self.tsugu, KANJI_TO_HIRAGANA), "8")
