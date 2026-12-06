"""
Main entry point for daily automated iterations.
Orchestrates the generation, improvement, and documentation of apps.
"""

import sys
from pathlib import Path
import os
import random
from typing import List, Dict
from datetime import datetime

# Add src to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from src.config import Config
from src.llm.client import create_llm_client
from src.github.client import GitHubClient
from src.generators.idea_generator import IdeaGenerator
from src.generators.code_generator import CodeGenerator
from src.quality.code_reviewer import CodeReviewer
from src.quality.bug_fixer import BugFixer
from src.quality.enhancer import Enhancer
from src.state.state_manager import StateManager
from src.state.app_registry import AppRegistry
from src.utils.logger import get_logger, setup_logging
from src.utils.file_operations import write_files_to_disk

logger = get_logger(__name__)

# 'auto' (scheduled runs) follows each task's day schedule; the others run their tasks now.
MODES = {
    'auto': set(),
    'bug_fixes': {'bug_fixes'},
    'improvements': {'improvements'},
    'new_app': {'new_apps'},
    'all': {'new_apps', 'bug_fixes', 'improvements'},
}


class DailyIterator:
    """Orchestrates daily iteration of the repository"""

    def __init__(self):
        setup_logging()
        self.config = Config()
        self.llm = create_llm_client(
            self.config.llm.provider,
            self.config.llm.api_key,
            self.config.llm.model,
            self.config.llm.base_url,
            self.config.llm.reasoning_effort
        )
        self.state = StateManager(self.config.project_root / 'data' / 'state.json')
        self.registry = AppRegistry(self.config.project_root / 'data' / 'app_registry.json')

        # Initialize generators
        self.idea_gen = IdeaGenerator(self.llm, self.registry)
        self.code_gen = CodeGenerator(self.llm)

        # Initialize quality tools
        self.code_reviewer = CodeReviewer(self.llm)
        self.bug_fixer = BugFixer(self.llm, self.config.llm.max_tokens)
        self.enhancer = Enhancer(self.llm, self.config.llm.max_tokens)

    def run(self):
        """Run a daily iteration"""
        logger.info("Starting daily iteration")

        iteration_summary = {
            'new_apps': [],
            'bugs_fixed': [],
            'improvements': [],
            'docs_updated': []
        }

        mode = os.getenv('ITERATION_MODE', 'auto') or 'auto'
        if mode not in MODES:
            raise ValueError(f"Unknown ITERATION_MODE '{mode}'. Choose one of: {', '.join(MODES)}")
        forced = MODES[mode]
        weekday = datetime.now().weekday()
        gen = self.config.generation

        def should_run(task: str) -> bool:
            schedule = getattr(gen, task)
            if mode != 'auto':
                return task in forced and schedule.count > 0
            return schedule.runs_on(weekday)

        logger.info(f"Mode: {mode}, weekday: {weekday} (0=Mon)")
        self._check_llm()

        try:
            # Snapshot existing apps first so today's new apps aren't fixed/enhanced in the same run
            existing_apps = self._discover_apps()
            logger.info(f"Found {len(existing_apps)} existing apps in target repo")

            # 1. Generate new applications
            if should_run('new_apps'):
                logger.info("Generating new applications...")
                iteration_summary['new_apps'] = self._generate_new_apps()
            else:
                logger.info("Skipping new app generation today")

            # 2. Fix bugs in existing apps
            if existing_apps and should_run('bug_fixes'):
                logger.info("Reviewing and fixing bugs...")
                iteration_summary['bugs_fixed'] = self._fix_bugs(existing_apps)
            else:
                logger.info("Skipping bug fixes today")

            # 3. Enhance existing apps
            if existing_apps and should_run('improvements'):
                logger.info("Enhancing existing apps...")
                iteration_summary['improvements'] = self._enhance_apps(existing_apps)
            else:
                logger.info("Skipping enhancements today")

            # 4. Record iteration
            self.state.record_iteration(iteration_summary)

            # 5. Generate commit message
            commit_msg = self._generate_commit_message(iteration_summary)
            self._save_commit_message(commit_msg)

            logger.info("Daily iteration completed successfully")
            self._generate_summary_report(iteration_summary)

        except Exception as e:
            logger.error(f"Daily iteration failed: {e}", exc_info=True)
            raise

    def _check_llm(self):
        """Fail fast on a bad key/model/provider so nothing half-generated gets committed."""
        llm = self.config.llm
        logger.info(f"LLM provider: {llm.provider}, model: {getattr(self.llm, 'model', llm.model)}")
        try:
            self.llm.generate("Reply with OK.", max_tokens=200)
        except Exception as e:
            raise RuntimeError(
                f"LLM check failed ({llm.provider}): {e}. "
                "Check the LLM_API_KEY secret and the LLM_PROVIDER / LLM_MODEL repository variables."
            ) from e

    def _generate_new_apps(self) -> List[str]:
        """Generate new applications"""
        new_apps = []
        target_path = self.config.github.target_repo_path

        if not target_path:
            logger.error("TARGET_REPO_PATH not set in environment")
            return new_apps

        for _ in range(self.config.generation.new_apps.count):
            try:
                # Select category
                category = self._select_category()

                # Select AWS services
                aws_services = self._select_aws_services()

                # Generate idea
                logger.info(f"Generating idea for category: {category}")
                idea = self.idea_gen.generate_idea(category, aws_services)

                # Generate code
                logger.info(f"Generating code for: {idea['name']}")
                files = self.code_gen.generate_app(idea, category, target_path)

                # Write files to disk
                app_path = target_path / category / self._slugify(idea['name'])
                write_files_to_disk(app_path, files)

                # Register app
                self.registry.register_app({
                    'name': idea['name'],
                    'category': category,
                    'path': str(app_path.relative_to(target_path)),
                    'aws_services': idea['aws_services'],
                    'created_at': datetime.now().isoformat()
                })

                # Update stats
                self.state.update_stats('total_apps_generated')

                new_apps.append(idea['name'])
                logger.info(f"✅ Generated app: {idea['name']}")

            except Exception as e:
                logger.error(f"Failed to generate app: {e}")

        return new_apps

    def _discover_apps(self) -> List[Dict[str, str]]:
        """Find apps in the target repo (<category>/<app>/app.py), which is the source of truth."""
        target_path = self.config.github.target_repo_path
        if not target_path or not target_path.exists():
            return []

        names = {a['path']: a['name'] for a in self.registry.get_all_apps()}
        apps = []
        for app_file in sorted(target_path.glob('*/*/app.py')):
            rel = app_file.parent.relative_to(target_path)
            if any(part.startswith('.') for part in rel.parts):
                continue
            path = rel.as_posix()
            apps.append({
                'name': names.get(path) or rel.name.replace('-', ' ').title(),
                'path': path
            })
        return apps

    def _fix_bugs(self, apps: List[Dict[str, str]]) -> List[str]:
        """Fix bugs in existing applications"""
        bugs_fixed = []
        target_path = self.config.github.target_repo_path
        apps_to_review = random.sample(apps, min(self.config.generation.bug_fixes.count, len(apps)))

        for app in apps_to_review:
            try:
                app_path = target_path / app['path']

                # Review code
                issues = self.code_reviewer.review_app(app_path)

                if issues:
                    # Fix issues
                    fixes = self.bug_fixer.fix_issues(app_path, issues)

                    if fixes:
                        bugs_fixed.append(f"{app['name']}: {len(fixes)} bugs fixed")
                        self.state.update_stats('total_bugs_fixed', len(fixes))
                        logger.info(f"✅ Fixed {len(fixes)} bugs in {app['name']}")
            except Exception as e:
                logger.error(f"Failed to review/fix {app.get('name', 'unknown')}: {e}")

        return bugs_fixed

    def _enhance_apps(self, apps: List[Dict[str, str]]) -> List[str]:
        """Apply one enhancement to each of a few randomly chosen apps"""
        improvements = []
        target_path = self.config.github.target_repo_path
        chosen = random.sample(apps, min(self.config.generation.improvements.count, len(apps)))

        for app in chosen:
            app_path = target_path / app['path']
            changelog = app_path / 'CHANGELOG.md'
            try:
                recent = self._recent_changelog_entries(changelog)
                summary = self.enhancer.enhance_app(app_path, app['name'], recent)
                if summary:
                    self._append_changelog(changelog, summary)
                    improvements.append(f"{app['name']}: {summary}")
                    self.state.update_stats('total_improvements')
                    logger.info(f"✅ Enhanced {app['name']}: {summary}")
            except Exception as e:
                logger.error(f"Failed to enhance {app['name']}: {e}")

        return improvements

    @staticmethod
    def _recent_changelog_entries(changelog: Path, limit: int = 10) -> List[str]:
        if not changelog.exists():
            return []
        entries = [l[2:].split(': ', 1)[-1] for l in changelog.read_text(encoding='utf-8').splitlines() if l.startswith('- ')]
        return entries[-limit:]

    @staticmethod
    def _append_changelog(changelog: Path, summary: str):
        if not changelog.exists():
            changelog.write_text("# Changelog\n\n", encoding='utf-8')
        with open(changelog, 'a', encoding='utf-8') as f:
            f.write(f"- {datetime.now().date().isoformat()}: {summary}\n")

    def _select_category(self) -> str:
        """Select a category based on priority and balance"""
        categories = self.config.categories['categories']

        # Weight by priority and inverse of current app count
        weights = []
        for cat in categories:
            cat_state = self.state.get_category_state(cat['name'])
            app_count = cat_state.get('apps_count', 0)
            priority = cat['priority']

            # Higher priority and fewer apps = higher weight
            weight = priority * (1.0 / (app_count + 1))
            weights.append(weight)

        # Random selection based on weights
        selected = random.choices(categories, weights=weights)[0]

        # Update category state
        self.state.update_category_state(
            selected['name'],
            {'apps_count': self.state.get_category_state(selected['name']).get('apps_count', 0) + 1}
        )

        return selected['name']

    def _select_aws_services(self) -> List[str]:
        """Select AWS services to use in the app"""
        services = self.config.aws_services['services']

        # Select 2-4 services weighted by priority
        service_list = list(services.keys())
        weights = [services[s]['priority'] for s in service_list]

        num_services = random.randint(2, 4)
        selected = random.choices(service_list, weights=weights, k=num_services)

        return selected

    def _generate_commit_message(self, summary: dict) -> str:
        """Generate a descriptive commit message"""
        parts = []

        if summary['new_apps']:
            parts.append(f"add {len(summary['new_apps'])} new app(s)")
        if summary['bugs_fixed']:
            parts.append(f"fix {len(summary['bugs_fixed'])} bug(s)")
        if summary['improvements']:
            parts.append(f"improve {len(summary['improvements'])} app(s)")
        if summary['docs_updated']:
            parts.append(f"update {len(summary['docs_updated'])} doc(s)")

        if not parts:
            return "chore: daily repository maintenance"

        message = "feat: " + ", ".join(parts)

        # Add detailed body
        body_parts = []
        for key, title in (('new_apps', 'New applications'),
                           ('bugs_fixed', 'Bug fixes'),
                           ('improvements', 'Enhancements')):
            if summary[key]:
                body_parts.append(f"\n{title}:")
                body_parts.extend(f"- {item}" for item in summary[key])

        if body_parts:
            message += "\n" + "\n".join(body_parts)

        message += "\n\nCo-Authored-By: AWS AI Apps Bot <bot@awesome-aws-ai-apps.dev>"

        return message

    def _save_commit_message(self, message: str):
        """Save commit message for GitHub Actions"""
        msg_file = self.config.project_root / 'data' / 'last_commit_message.txt'
        msg_file.parent.mkdir(parents=True, exist_ok=True)
        msg_file.write_text(message)

    def _generate_summary_report(self, summary: dict):
        """Generate summary report for GitHub Actions"""
        report = f"""# Daily Iteration Summary

## New Applications ({len(summary['new_apps'])})
{self._format_list(summary['new_apps'])}

## Bugs Fixed ({len(summary['bugs_fixed'])})
{self._format_list(summary['bugs_fixed'])}

## Improvements ({len(summary['improvements'])})
{self._format_list(summary['improvements'])}

## Documentation Updates ({len(summary['docs_updated'])})
{self._format_list(summary['docs_updated'])}

---
*Generated at {datetime.now().isoformat()}*
"""

        print(report)

        # Save to file for GitHub Actions summary
        summary_file = self.config.project_root / 'data' / 'iteration_summary.md'
        summary_file.parent.mkdir(parents=True, exist_ok=True)
        summary_file.write_text(report)

    def _format_list(self, items: List[str]) -> str:
        """Format list for markdown"""
        if not items:
            return "*None*"
        return '\n'.join(f"- {item}" for item in items)

    def _slugify(self, text: str) -> str:
        """Convert text to slug"""
        return text.lower().replace(' ', '-').replace('_', '-')


if __name__ == '__main__':
    iterator = DailyIterator()
    iterator.run()
