"""
Central configuration management for the AWS AI Apps automation system.
Loads from environment variables and config files.
"""

from dataclasses import dataclass, field
from typing import Optional
import os
from pathlib import Path
import yaml


@dataclass
class LLMConfig:
    """LLM provider configuration"""
    provider: str  # groq, openrouter, together, huggingface, ollama, custom
    api_key: str
    model: Optional[str] = None
    base_url: Optional[str] = None
    reasoning_effort: Optional[str] = None  # low | medium | high | off
    max_tokens: Optional[int] = None  # minimum reply length for every request; unset keeps per-call defaults
    temperature: float = 0.7


@dataclass
class GitHubConfig:
    """GitHub API configuration"""
    token: str
    target_repo: str  # Format: owner/repo or just repo name
    target_repo_path: Optional[Path] = None


WEEKDAYS = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun']


def parse_days(value: str) -> frozenset:
    """
    Parse a schedule like "daily", "never", "mon", "mon,wed,fri", "weekdays",
    "weekends" or "0,3" (0=Monday) into a set of weekday numbers.
    """
    value = (value or '').strip().lower()
    if value in ('daily', 'everyday', 'all', '*'):
        return frozenset(range(7))
    if value in ('', 'never', 'none', 'off'):
        return frozenset()
    if value == 'weekdays':
        return frozenset(range(5))
    if value == 'weekends':
        return frozenset({5, 6})

    days = set()
    for part in value.split(','):
        part = part.strip()[:3]
        if part.isdigit() and 0 <= int(part) <= 6:
            days.add(int(part))
        elif part in WEEKDAYS:
            days.add(WEEKDAYS.index(part))
        else:
            raise ValueError(f"Invalid day '{part}' in schedule '{value}'")
    return frozenset(days)


@dataclass
class TaskSchedule:
    """How many items a task handles per run, and on which weekdays it runs"""
    count: int
    days: frozenset

    def runs_on(self, weekday: int) -> bool:
        return self.count > 0 and weekday in self.days


@dataclass
class GenerationConfig:
    """Generation behavior configuration"""
    new_apps: TaskSchedule = field(default_factory=lambda: TaskSchedule(1, parse_days('mon')))
    bug_fixes: TaskSchedule = field(default_factory=lambda: TaskSchedule(1, parse_days('daily')))
    improvements: TaskSchedule = field(default_factory=lambda: TaskSchedule(1, parse_days('daily')))
    preferred_frameworks: list = field(default_factory=list)
    preferred_aws_services: list = field(default_factory=list)


class Config:
    """Main configuration class"""

    def __init__(self):
        self.llm = self._load_llm_config()
        self.github = self._load_github_config()
        self.generation = self._load_generation_config()
        self.project_root = Path(__file__).parent.parent
        self.categories = self._load_categories()
        self.aws_services = self._load_aws_services()

    def _load_llm_config(self) -> LLMConfig:
        return LLMConfig(
            provider=os.getenv('LLM_PROVIDER') or 'groq',
            api_key=os.getenv('LLM_API_KEY', ''),
            model=os.getenv('LLM_MODEL') or None,
            base_url=os.getenv('LLM_BASE_URL') or None,
            reasoning_effort=(os.getenv('LLM_REASONING_EFFORT') or '').strip().lower() or None,
            max_tokens=int(os.getenv('LLM_MAX_TOKENS')) if (os.getenv('LLM_MAX_TOKENS') or '').strip() else None,
            temperature=float(os.getenv('LLM_TEMPERATURE', '0.7'))
        )

    def _load_github_config(self) -> GitHubConfig:
        target_repo_path = os.getenv('TARGET_REPO_PATH')
        return GitHubConfig(
            token=os.getenv('GITHUB_TOKEN', ''),
            target_repo=os.getenv('TARGET_REPO', 'awesome-aws-ai-apps'),
            target_repo_path=Path(target_repo_path) if target_repo_path else None
        )

    def _load_generation_config(self) -> GenerationConfig:
        def schedule(prefix: str, count: str, days: str) -> TaskSchedule:
            return TaskSchedule(
                count=int(os.getenv(f'{prefix}_PER_RUN') or count),
                days=parse_days(os.getenv(f'{prefix}_DAYS') or days)
            )

        return GenerationConfig(
            new_apps=schedule('NEW_APPS', '1', 'mon'),
            bug_fixes=schedule('BUG_FIXES', '1', 'daily'),
            improvements=schedule('IMPROVEMENTS', '1', 'daily')
        )

    def _load_categories(self) -> dict:
        config_file = self.project_root / 'config' / 'categories.yaml'
        if config_file.exists():
            with open(config_file) as f:
                return yaml.safe_load(f)
        return self._default_categories()

    def _load_aws_services(self) -> dict:
        config_file = self.project_root / 'config' / 'aws_services.yaml'
        if config_file.exists():
            with open(config_file) as f:
                return yaml.safe_load(f)
        return self._default_aws_services()

    @staticmethod
    def _default_categories() -> dict:
        return {
            'categories': [
                {
                    'name': 'bedrock_ai_agents',
                    'description': 'AI agents using AWS Bedrock foundation models',
                    'priority': 1
                },
                {
                    'name': 'serverless_ai_apps',
                    'description': 'Serverless AI applications using Lambda and API Gateway',
                    'priority': 2
                },
                {
                    'name': 'rag_on_aws',
                    'description': 'RAG applications with AWS services (Bedrock, OpenSearch, S3)',
                    'priority': 1
                },
                {
                    'name': 'sagemaker_ml_apps',
                    'description': 'ML applications using Amazon SageMaker',
                    'priority': 2
                },
                {
                    'name': 'realtime_ai_streaming',
                    'description': 'Real-time AI with Kinesis and Lambda',
                    'priority': 3
                },
                {
                    'name': 'multimodal_ai',
                    'description': 'Multimodal AI with Bedrock (text, image, video)',
                    'priority': 2
                }
            ]
        }

    @staticmethod
    def _default_aws_services() -> dict:
        return {
            'services': {
                'bedrock': {
                    'name': 'Amazon Bedrock',
                    'use_cases': ['LLM inference', 'RAG', 'Agents'],
                    'priority': 1
                },
                'lambda': {
                    'name': 'AWS Lambda',
                    'use_cases': ['Serverless compute', 'API backends'],
                    'priority': 1
                },
                'sagemaker': {
                    'name': 'Amazon SageMaker',
                    'use_cases': ['Model training', 'Model deployment', 'Endpoints'],
                    'priority': 2
                },
                's3': {
                    'name': 'Amazon S3',
                    'use_cases': ['Document storage', 'Model artifacts', 'Data lake'],
                    'priority': 1
                },
                'dynamodb': {
                    'name': 'Amazon DynamoDB',
                    'use_cases': ['Session storage', 'Vector DB', 'Metadata'],
                    'priority': 2
                },
                'opensearch': {
                    'name': 'Amazon OpenSearch',
                    'use_cases': ['Vector search', 'RAG', 'Semantic search'],
                    'priority': 2
                },
                'api_gateway': {
                    'name': 'Amazon API Gateway',
                    'use_cases': ['REST APIs', 'WebSocket APIs'],
                    'priority': 2
                },
                'eventbridge': {
                    'name': 'Amazon EventBridge',
                    'use_cases': ['Event-driven architecture', 'Scheduling'],
                    'priority': 3
                },
                'kinesis': {
                    'name': 'Amazon Kinesis',
                    'use_cases': ['Real-time streaming', 'Data pipelines'],
                    'priority': 3
                }
            }
        }
