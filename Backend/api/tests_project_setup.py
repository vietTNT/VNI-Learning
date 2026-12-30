from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase


REPOSITORY_ROOT = Path(settings.BASE_DIR).parent


class ProjectSetupContractTests(SimpleTestCase):
    def test_required_guides_and_checklists_exist(self):
        required_files = (
            "README.md",
            "Backend/README.md",
            "Frontend/README.md",
            "docs/PRODUCTION_CHECKLIST.md",
            "docs/ROLLBACK_CHECKLIST.md",
            ".github/workflows/ci.yml",
            "Backend/.env.example",
            "Backend/.env.production.example",
            "Frontend/.env.example",
        )

        for relative_path in required_files:
            with self.subTest(path=relative_path):
                self.assertTrue((REPOSITORY_ROOT / relative_path).is_file())

    def test_project_readme_documents_required_setup_paths(self):
        readme = (REPOSITORY_ROOT / "README.md").read_text(encoding="utf-8")

        for required_text in (
            "MySQL",
            "migrate",
            "ollama pull qwen3.5:4b",
            "ollama pull qwen3.5:9b",
            "Backend/README.md",
            "Frontend/README.md",
        ):
            with self.subTest(text=required_text):
                self.assertIn(required_text, readme)

    def test_ci_runs_all_quality_gates(self):
        workflow = (REPOSITORY_ROOT / ".github/workflows/ci.yml").read_text(
            encoding="utf-8"
        )

        for command in (
            "manage.py test",
            "manage.py check --deploy",
            "makemigrations --check --dry-run",
            "npm ci",
            "npm test",
            "npm run lint",
            "npm run build",
        ):
            with self.subTest(command=command):
                self.assertIn(command, workflow)

    def test_large_local_model_artifacts_are_ignored(self):
        gitignore = (REPOSITORY_ROOT / ".gitignore").read_text(encoding="utf-8")

        self.assertIn("*.gguf", gitignore)
        self.assertIn("*.safetensors", gitignore)
        self.assertIn(".ollama/", gitignore)
