"""
LLM client for open-source models served through OpenAI-compatible APIs
(Groq, OpenRouter, Together AI, Hugging Face, Ollama, or any custom endpoint).
"""

import time
from typing import Optional, List, Dict
from abc import ABC, abstractmethod
from src.utils.logger import get_logger

logger = get_logger(__name__)


# Hosts that serve open-weight models behind an OpenAI-compatible endpoint.
PROVIDER_PRESETS = {
    "groq": {
        "base_url": "https://api.groq.com/openai/v1",
        "model": "openai/gpt-oss-120b",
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


def _provider_error_detail(error: Exception) -> str:
    """
    Describe why the provider rejected a request. OpenRouter's own message is just
    "Provider returned error"; the upstream host's reason is in error.metadata.
    """
    body = getattr(error, "body", None)
    if isinstance(body, dict) and isinstance(body.get("error"), dict):
        body = body["error"]
    if not isinstance(body, dict):
        return str(body)[:2000] if body else ""

    metadata = body.get("metadata")
    if not isinstance(metadata, dict):
        metadata = {}
    fields = {
        "code": body.get("code"),
        "message": body.get("message"),
        "upstream provider": metadata.get("provider_name"),
        "upstream error": metadata.get("raw"),
    }
    return ", ".join(f"{name}: {str(value)[:2000]}" for name, value in fields.items() if value)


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
        timeout: float = 600.0,
        extra_body: Optional[dict] = None,
        min_max_tokens: Optional[int] = None,
        empty_reply_retries: int = 3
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
        self.min_max_tokens = min_max_tokens
        self.empty_reply_retries = empty_reply_retries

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

        if self.min_max_tokens:
            max_tokens = max(max_tokens, self.min_max_tokens)

        try:
            for attempt in range(self.empty_reply_retries + 1):
                response = self.client.chat.completions.create(
                    model=self.model,
                    messages=full_messages,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    extra_body=self.extra_body
                )
                # Some providers (e.g. OpenRouter free models) occasionally answer 200 with no choices.
                if response.choices:
                    break
                if attempt == self.empty_reply_retries:
                    raise RuntimeError(f"{self.model} returned an empty reply {attempt + 1} times")
                wait = 5 * (attempt + 1)
                logger.warning(f"Empty reply from {self.model}, retrying in {wait}s")
                time.sleep(wait)

            choice = response.choices[0]
            if choice.finish_reason == "length":
                logger.warning(
                    f"Response from {self.model} was cut off at max_tokens={max_tokens}; "
                    "raise LLM_MAX_TOKENS or lower LLM_REASONING_EFFORT"
                )
            return choice.message.content or ""
        except Exception as e:
            logger.error(f"LLM API error ({self.model}): {e}")
            detail = _provider_error_detail(e)
            if detail:
                logger.error(f"Provider error detail: {detail}")
                logger.error(
                    f"Request settings: max_tokens={max_tokens}, temperature={temperature}, "
                    f"extra_body={self.extra_body}"
                )
            raise


def _reasoning_body(provider: str, model: str, effort: Optional[str]) -> Optional[dict]:
    """
    Reasoning tokens count against max_tokens, so reasoning models are asked to think
    briefly unless LLM_REASONING_EFFORT says otherwise ("off" sends nothing).
    """
    if effort in ("off", "none"):
        return None
    if provider == "openrouter":
        # OpenRouter ignores this for models that don't reason.
        return {"reasoning": {"effort": effort or "low"}}
    if provider == "groq":
        # Groq rejects reasoning params on non-reasoning models, so only default it for gpt-oss.
        if effort:
            return {"reasoning_effort": effort}
        if model.startswith("openai/gpt-oss"):
            return {"reasoning_effort": "low"}
    return None


def create_llm_client(
    provider: str,
    api_key: str,
    model: Optional[str] = None,
    base_url: Optional[str] = None,
    reasoning_effort: Optional[str] = None,
    min_max_tokens: Optional[int] = None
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
            extra_body=_reasoning_body(provider, chosen_model, reasoning_effort),
            min_max_tokens=min_max_tokens
        )
    if provider in ("custom", "openai"):
        if not model:
            raise ValueError(f"LLM_MODEL is required for provider '{provider}'")
        return OpenAICompatibleClient(api_key, model, base_url, min_max_tokens=min_max_tokens)
    raise ValueError(
        f"Unsupported LLM provider: {provider}. "
        f"Choose one of: {', '.join(PROVIDER_PRESETS)}, custom"
    )
