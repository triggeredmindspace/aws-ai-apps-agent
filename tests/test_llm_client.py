import os
import unittest
from unittest import mock

try:
    import openai  # noqa: F401
    HAS_OPENAI = True
except ImportError:
    HAS_OPENAI = False


@unittest.skipUnless(HAS_OPENAI, "openai package not installed")
class TestCreateLLMClient(unittest.TestCase):
    def test_groq_preset_defaults(self):
        from src.llm.client import create_llm_client
        client = create_llm_client("groq", "key")
        self.assertEqual(client.model, "openai/gpt-oss-120b")
        self.assertIn("api.groq.com", str(client.client.base_url))
        self.assertEqual(client.extra_body, {"reasoning_effort": "low"})

    def test_model_override_drops_preset_extra_body(self):
        from src.llm.client import create_llm_client
        client = create_llm_client("groq", "key", "qwen/qwen3.6-27b")
        self.assertIsNone(client.extra_body)

    def test_openrouter_sends_reasoning_effort(self):
        from src.llm.client import create_llm_client
        client = create_llm_client("openrouter", "key", "nvidia/some-model:free")
        self.assertEqual(client.extra_body, {"reasoning": {"effort": "low"}})
        client = create_llm_client("openrouter", "key", "m", reasoning_effort="high")
        self.assertEqual(client.extra_body, {"reasoning": {"effort": "high"}})
        client = create_llm_client("openrouter", "key", "m", reasoning_effort="off")
        self.assertIsNone(client.extra_body)

    def test_model_and_base_url_override(self):
        from src.llm.client import create_llm_client
        client = create_llm_client("together", "key", "my-model", "https://example.com/v1")
        self.assertEqual(client.model, "my-model")
        self.assertIn("example.com", str(client.client.base_url))

    def test_custom_requires_model(self):
        from src.llm.client import create_llm_client
        with self.assertRaises(ValueError):
            create_llm_client("custom", "key", None, "https://example.com/v1")

    def test_unknown_provider(self):
        from src.llm.client import create_llm_client
        with self.assertRaises(ValueError):
            create_llm_client("anthropic", "key")

    def test_generate_sends_system_and_user_messages(self):
        from src.llm.client import create_llm_client
        client = create_llm_client("groq", "key")
        fake = mock.MagicMock()
        fake.choices[0].message.content = "ok"
        with mock.patch.object(client.client.chat.completions, "create", return_value=fake) as create:
            self.assertEqual(client.generate("hi", system_prompt="sys"), "ok")
        messages = create.call_args.kwargs["messages"]
        self.assertEqual(messages, [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "hi"},
        ])

    def test_min_max_tokens_raises_small_requests(self):
        from src.llm.client import create_llm_client
        client = create_llm_client("openrouter", "key", "m", min_max_tokens=16384)
        fake = mock.MagicMock()
        fake.choices[0].message.content = "ok"
        fake.choices[0].finish_reason = "stop"
        with mock.patch.object(client.client.chat.completions, "create", return_value=fake) as create:
            client.generate("hi", max_tokens=2048)
        self.assertEqual(create.call_args.kwargs["max_tokens"], 16384)

    def test_empty_reply_is_retried_then_raises(self):
        from src.llm.client import create_llm_client
        client = create_llm_client("openrouter", "key", "m")
        good = mock.MagicMock()
        good.choices[0].message.content = "ok"
        good.choices[0].finish_reason = "stop"
        empty = mock.MagicMock(choices=None)
        with mock.patch("src.llm.client.time.sleep"):
            with mock.patch.object(client.client.chat.completions, "create", side_effect=[empty, good]):
                self.assertEqual(client.generate("hi"), "ok")
            with mock.patch.object(client.client.chat.completions, "create", return_value=empty):
                with self.assertRaises(RuntimeError):
                    client.generate("hi")

    def test_provider_rejection_logs_upstream_reason(self):
        import httpx2 as httpx
        from openai import BadRequestError, OpenAI
        from src.llm.client import create_llm_client
        body = {"error": {
            "code": 400,
            "message": "Provider returned error",
            "metadata": {"provider_name": "SomeHost", "raw": "max_tokens is too large"},
        }}
        client = create_llm_client("openrouter", "key", "m")
        transport = httpx.MockTransport(lambda request: httpx.Response(400, json=body))
        client.client = OpenAI(
            api_key="key", base_url="https://example.com/v1", http_client=httpx.Client(transport=transport)
        )
        with self.assertLogs("src.llm.client", level="ERROR") as logs:
            with self.assertRaises(BadRequestError):
                client.generate("hi", max_tokens=200)
        output = "\n".join(logs.output)
        self.assertIn("SomeHost", output)
        self.assertIn("max_tokens is too large", output)
        self.assertIn("max_tokens=200", output)

    def test_error_detail_tolerates_missing_or_odd_bodies(self):
        from src.llm.client import _provider_error_detail
        self.assertEqual(_provider_error_detail(ValueError("x")), "")
        for body, expected in [(None, ""), ("bad gateway", "bad gateway"),
                               ({"message": "no", "metadata": None}, "message: no")]:
            error = ValueError("x")
            error.body = body
            self.assertEqual(_provider_error_detail(error), expected)


class TestLLMConfig(unittest.TestCase):
    def test_defaults_to_groq(self):
        from src.config import Config
        with mock.patch.dict(os.environ, {}, clear=True):
            llm = Config()._load_llm_config()
        self.assertEqual(llm.provider, "groq")
        self.assertIsNone(llm.model)
        self.assertIsNone(llm.max_tokens)

    def test_reads_env(self):
        from src.config import Config
        env = {"LLM_PROVIDER": "openrouter", "LLM_API_KEY": "k", "LLM_MODEL": "m", "LLM_BASE_URL": ""}
        with mock.patch.dict(os.environ, env, clear=True):
            llm = Config()._load_llm_config()
        self.assertEqual((llm.provider, llm.api_key, llm.model, llm.base_url), ("openrouter", "k", "m", None))


if __name__ == "__main__":
    unittest.main()
