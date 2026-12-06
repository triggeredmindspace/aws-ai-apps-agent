"""
Incremental enhancement of existing applications using an LLM.
"""

import ast
import re
from pathlib import Path
from typing import List, Optional
from src.llm.client import LLMClient
from src.llm.prompts import EnhancementPrompts
from src.utils.logger import get_logger

logger = get_logger(__name__)

# A rewrite much shorter than the original usually means the model truncated or dropped code.
MIN_LENGTH_RATIO = 0.6


class Enhancer:
    """Apply one focused enhancement to an app's app.py"""

    def __init__(self, llm_client: LLMClient, max_tokens: int = 4096):
        self.llm = llm_client
        self.max_tokens = max_tokens
        self.prompts = EnhancementPrompts()

    def enhance_app(self, app_path: Path, app_name: str, recent: Optional[List[str]] = None) -> Optional[str]:
        """Return a one-line summary of the enhancement applied, or None if nothing was changed."""
        app_file = app_path / 'app.py'
        if not app_file.exists():
            logger.warning(f"No app.py in {app_path}, skipping enhancement")
            return None

        original = app_file.read_text(encoding='utf-8')
        response = self.llm.generate(
            prompt=self.prompts.enhance_code_prompt(original, app_name, recent or []),
            system_prompt=self.prompts.enhancement_system_prompt(),
            temperature=0.4,
            max_tokens=self.max_tokens
        )

        summary, code = self._parse_response(response)
        if not self._is_acceptable(original, code, app_file):
            return None

        app_file.write_text(code.rstrip() + '\n', encoding='utf-8')
        logger.info(f"Enhanced {app_file}: {summary}")
        return summary

    @staticmethod
    def _parse_response(response: str):
        summary_match = re.search(r'ENHANCEMENT:\s*(.+)', response)
        summary = summary_match.group(1).strip() if summary_match else "General improvements"

        code_match = re.search(r'```(?:python)?\s*\n(.*?)```', response, re.DOTALL)
        code = code_match.group(1) if code_match else ""
        return summary, code

    @staticmethod
    def _is_acceptable(original: str, code: str, app_file: Path) -> bool:
        if not code.strip():
            logger.warning(f"No code returned for {app_file}, skipping")
            return False
        if code.strip() == original.strip():
            logger.info(f"No changes proposed for {app_file}")
            return False
        if len(code) < len(original) * MIN_LENGTH_RATIO:
            logger.warning(f"Rejected enhancement for {app_file}: output looks truncated")
            return False
        try:
            ast.parse(code)
        except SyntaxError as e:
            logger.warning(f"Rejected enhancement for {app_file}: invalid Python ({e})")
            return False
        return True
