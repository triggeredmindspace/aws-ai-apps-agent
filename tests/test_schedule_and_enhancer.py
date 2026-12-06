import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src.config import Config, parse_days


class TestParseDays(unittest.TestCase):
    def test_keywords(self):
        self.assertEqual(parse_days("daily"), frozenset(range(7)))
        self.assertEqual(parse_days("weekdays"), frozenset(range(5)))
        self.assertEqual(parse_days("weekends"), frozenset({5, 6}))
        self.assertEqual(parse_days("never"), frozenset())
        self.assertEqual(parse_days(""), frozenset())

    def test_lists(self):
        self.assertEqual(parse_days("mon,wed,fri"), frozenset({0, 2, 4}))
        self.assertEqual(parse_days("Monday, Thursday"), frozenset({0, 3}))
        self.assertEqual(parse_days("0,6"), frozenset({0, 6}))

    def test_invalid(self):
        with self.assertRaises(ValueError):
            parse_days("funday")


class TestGenerationConfig(unittest.TestCase):
    def test_defaults(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            gen = Config()._load_generation_config()
        self.assertTrue(gen.new_apps.runs_on(0))
        self.assertFalse(gen.new_apps.runs_on(1))
        self.assertTrue(all(gen.bug_fixes.runs_on(d) for d in range(7)))
        self.assertTrue(all(gen.improvements.runs_on(d) for d in range(7)))

    def test_env_overrides_and_empty_values(self):
        env = {"IMPROVEMENTS_PER_RUN": "2", "IMPROVEMENTS_DAYS": "weekdays",
               "BUG_FIXES_PER_RUN": "0", "NEW_APPS_DAYS": ""}
        with mock.patch.dict(os.environ, env, clear=True):
            gen = Config()._load_generation_config()
        self.assertEqual(gen.improvements.count, 2)
        self.assertFalse(gen.improvements.runs_on(6))
        self.assertFalse(gen.bug_fixes.runs_on(0))
        self.assertTrue(gen.new_apps.runs_on(0))  # empty var falls back to default


ORIGINAL = "import boto3\n\n\ndef handler(event, context):\n    return {'ok': True}\n" * 3


class TestEnhancer(unittest.TestCase):
    def _run(self, response):
        from src.quality.enhancer import Enhancer
        llm = mock.MagicMock()
        llm.generate.return_value = response
        with tempfile.TemporaryDirectory() as d:
            app = Path(d)
            (app / "app.py").write_text(ORIGINAL)
            summary = Enhancer(llm).enhance_app(app, "Demo")
            return summary, (app / "app.py").read_text()

    def test_applies_valid_enhancement(self):
        new_code = ORIGINAL + "\n\ndef health():\n    return 'ok'\n"
        summary, code = self._run(f"ENHANCEMENT: add health check\n```python\n{new_code}```")
        self.assertEqual(summary, "add health check")
        self.assertIn("def health", code)

    def test_rejects_invalid_python(self):
        summary, code = self._run(f"ENHANCEMENT: x\n```python\n{ORIGINAL}\ndef broken(:\n```")
        self.assertIsNone(summary)
        self.assertEqual(code, ORIGINAL)

    def test_rejects_truncated_output(self):
        summary, code = self._run("ENHANCEMENT: x\n```python\nimport boto3\n```")
        self.assertIsNone(summary)
        self.assertEqual(code, ORIGINAL)


class TestDiscoverApps(unittest.TestCase):
    def test_finds_apps_and_skips_hidden_dirs(self):
        from scripts.daily_iteration import DailyIterator
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for rel in ("rag_on_aws/legal-rag", "multimodal_ai/content-moderator", ".github/workflows"):
                (root / rel).mkdir(parents=True)
                (root / rel / "app.py").write_text("x = 1\n")
            it = DailyIterator.__new__(DailyIterator)
            it.config = mock.MagicMock()
            it.config.github.target_repo_path = root
            it.registry = mock.MagicMock()
            it.registry.get_all_apps.return_value = [{"path": "rag_on_aws/legal-rag", "name": "Legal RAG"}]
            apps = it._discover_apps()
        self.assertEqual(apps, [
            {"name": "Content Moderator", "path": "multimodal_ai/content-moderator"},
            {"name": "Legal RAG", "path": "rag_on_aws/legal-rag"},
        ])


if __name__ == "__main__":
    unittest.main()


class TestNoPlaceholderApps(unittest.TestCase):
    def test_idea_generator_raises_instead_of_fallback(self):
        from src.generators.idea_generator import IdeaGenerator
        llm = mock.MagicMock()
        llm.generate.side_effect = RuntimeError("401 Invalid API Key")
        registry = mock.MagicMock()
        registry.get_apps_by_category.return_value = []
        registry.get_total_apps.return_value = 0
        with self.assertRaises(RuntimeError):
            IdeaGenerator(llm, registry).generate_idea("rag_on_aws", ["s3"])

    def test_code_generator_raises_without_app_code(self):
        from src.generators.code_generator import CodeGenerator
        llm = mock.MagicMock()
        llm.generate_batch.return_value = {"app_code": "", "readme": "", "cloudformation": ""}
        idea = {"name": "Demo", "description": "d", "features": [], "aws_services": ["s3"]}
        with self.assertRaises(RuntimeError):
            CodeGenerator(llm).generate_app(idea, "rag_on_aws", Path("."))

    def test_run_fails_fast_when_llm_check_fails(self):
        from scripts.daily_iteration import DailyIterator
        it = DailyIterator.__new__(DailyIterator)
        it.config = mock.MagicMock()
        it.llm = mock.MagicMock()
        it.llm.generate.side_effect = RuntimeError("401 Invalid API Key")
        it._generate_new_apps = mock.MagicMock()
        with mock.patch.dict(os.environ, {"ITERATION_MODE": "all"}):
            with self.assertRaises(RuntimeError):
                it.run()
        it._generate_new_apps.assert_not_called()
