"""
LLM client for open-source models served through OpenAI-compatible APIs
(Groq, OpenRouter, Together AI, Hugging Face, Ollama, or any custom endpoint).
"""

from typing import Optional, List, Dict
from abc import ABC, abstractmethod
from src.utils.logger import get_logger

logger = get_logger(__name__)


# Hosts that serve open-weight models behind an OpenAI-compatible endpoint.
PROVIDER_PRESETS = {
    "groq": {
        "base_url": "https://api.groq.com/openai/v1",
        "model": "openai/gpt-oss-120b",
        # gpt-oss reasoning tokens count against max_tokens; keep them small
        "extra_body": {"reasoning_effort": "low"},
    },
    "openrouter": {
        "base_url": "https://openrouter.ai/api/v1",
        "model": "meta-llama/llama-3.3-70b-instruct",
    },
    "together": {
        "base_url": "https://api.together.xyz/v1",
        "model": "meta-llama/Llama-3.3-70B-Instruct-Turbo",
    },
    "huggingface": {
        "base_url": "https://router.huggingface.co/v1",
        "model": "meta-llama/Llama-3.3-70B-Instruct",
    },
    "ollama": {
        "base_url": "http://localhost:11434/v1",
        "model": "llama3.1",
    },
}


class LLMClient(ABC):
    """Abstract base class for LLM clients"""

    @abstractmethod
    def generate(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
        temperature: float = 0.7,
        max_tokens: int = 2048
    ) -> str:
        """Generate text from a prompt"""
        pass

    @abstractmethod
    def generate_with_messages(
        self,
        messages: List[Dict[str, str]],
        system_prompt: Optional[str] = None,
        temperature: float = 0.7,
        max_tokens: int = 2048
    ) -> str:
        """Generate text from a conversation history"""
        pass

    def generate_batch(
        self,
        requests: Dict[str, dict],
        poll_interval: int = 10,
        max_wait: int = 600
    ) -> Dict[str, str]:
        """Run multiple prompts sequentially; a failed request yields an empty string."""
        results = {}
        for req_id, params in requests.items():
            try:
                results[req_id] = self.generate(**params)
            except Exception as e:
                logger.error(f"Request {req_id} failed: {e}")
                results[req_id] = ""
        return results


class OpenAICompatibleClient(LLMClient):
    """Client for any OpenAI-compatible chat completions endpoint."""

    def __init__(
        self,
        api_key: str,
        model: str,
        base_url: Optional[str] = None,
        max_retries: int = 5,
        timeout: float = 120.0,
        extra_body: Optional[dict] = None
    ):
        try:
            from openai import OpenAI
        except ImportError:
            raise ImportError("openai package not installed. Run: pip install openai")

        # The SDK retries 429/5xx with exponential backoff, which covers free-tier rate limits.
        self.client = OpenAI(
            api_key=api_key or "not-needed",
            base_url=base_url,
            max_retries=max_retries,
            timeout=timeout
        )
        self.model = model
        self.extra_body = extra_body

    def generate(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
        temperature: float = 0.7,
        max_tokens: int = 2048
    ) -> str:
        return self.generate_with_messages(
            [{"role": "user", "content": prompt}],
            system_prompt=system_prompt,
            temperature=temperature,
            max_tokens=max_tokens
        )

    def generate_with_messages(
        self,
        messages: List[Dict[str, str]],
        system_prompt: Optional[str] = None,
        temperature: float = 0.7,
        max_tokens: int = 2048
    ) -> str:
        full_messages = []
        if system_prompt:
            full_messages.append({"role": "system", "content": system_prompt})
        full_messages.extend(messages)

        try:
            response = self.client.chat.completions.create(
                model=self.model,
                messages=full_messages,
                temperature=temperature,
                max_tokens=max_tokens,
                extra_body=self.extra_body
            )
            return response.choices[0].message.content or ""
        except Exception as e:
            logger.error(f"LLM API error ({self.model}): {e}")
            raise


def create_llm_client(
    provider: str,
    api_key: str,
    model: Optional[str] = None,
    base_url: Optional[str] = None
) -> LLMClient:
    """
    Create an LLM client. `provider` is a preset name (groq, openrouter, together,
    huggingface, ollama), or "custom"/"openai" with an explicit base_url.
    """
    preset = PROVIDER_PRESETS.get(provider)
    if preset:
        chosen_model = model or preset["model"]
        return OpenAICompatibleClient(
            api_key,
            chosen_model,
            base_url or preset["base_url"],
            # preset extras are model-specific, so drop them when the model is overridden
            extra_body=preset.get("extra_body") if chosen_model == preset["model"] else None
        )
    if provider in ("custom", "openai"):
        if not model:
            raise ValueError(f"LLM_MODEL is required for provider '{provider}'")
        return OpenAICompatibleClient(api_key, model, base_url)
    raise ValueError(
        f"Unsupported LLM provider: {provider}. "
        f"Choose one of: {', '.join(PROVIDER_PRESETS)}, custom"
    )
