"""
Helpers for pulling Python code out of LLM replies and checking it before it is written.
"""

import ast
import re
from typing import Optional

# A rewrite much shorter than the original usually means the model returned a fragment.
MIN_LENGTH_RATIO = 0.6

_FENCE_OPEN = re.compile(r'```[ \t]*(?:python|py)?[ \t]*\n', re.IGNORECASE)


def extract_python(text: str) -> str:
    """Return the first fenced code block, tolerating a missing closing fence (truncated reply)."""
    text = (text or "").strip()
    match = _FENCE_OPEN.search(text)
    if not match:
        return text
    body = text[match.end():]
    end = body.find('```')
    return (body[:end] if end != -1 else body).strip()


def python_problem(code: str, original: Optional[str] = None) -> Optional[str]:
    """Return why `code` must not be written, or None if it looks safe."""
    if not code.strip():
        return "empty code"
    if original and len(code) < len(original) * MIN_LENGTH_RATIO:
        return f"only {len(code)} chars vs {len(original)} originally (looks like a fragment)"
    try:
        ast.parse(code)
    except SyntaxError as e:
        return f"invalid Python: {e.msg} (line {e.lineno})"
    return None
