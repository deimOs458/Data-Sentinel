import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app import llm


class ModelProviderTests(unittest.TestCase):
    def test_legacy_gemini_setting_and_explicit_off(self):
        with patch.dict(os.environ, {"USE_GEMINI": "1", "LLM_PROVIDER": ""}):
            self.assertEqual(llm.provider(), "gemini")
        with patch.dict(os.environ, {"USE_GEMINI": "1", "LLM_PROVIDER": "off"}):
            self.assertEqual(llm.polish("Status"), "Status")

    @patch("google.genai.Client")
    def test_gemini_uses_enterprise_global_endpoint_by_default(self, constructor):
        llm._gemini_client.cache_clear()
        self.addCleanup(llm._gemini_client.cache_clear)
        with patch.dict(os.environ, {
            "GOOGLE_API_KEY": "", "GCP_PROJECT": "sandbox", "GCP_LOCATION": "",
        }):
            llm._gemini_client()

        constructor.assert_called_once_with(enterprise=True, project="sandbox", location="global")

    def test_gemini_request_uses_flash_lite_default(self):
        client = Mock()
        client.models.generate_content.return_value = SimpleNamespace(text="READY")
        with patch.dict(os.environ, {"LLM_PROVIDER": "gemini", "GEMINI_MODEL": ""}), \
                patch.object(llm, "_gemini_client", return_value=client):
            self.assertEqual(llm._gen("test prompt"), "READY")

        client.models.generate_content.assert_called_once_with(
            model="gemini-3.5-flash-lite", contents="test prompt"
        )

    def test_claude_request_uses_vertex_configuration_and_text_blocks(self):
        client = Mock()
        client.messages.create.return_value = SimpleNamespace(content=[
            SimpleNamespace(type="thinking"),
            SimpleNamespace(type="text", text="READY"),
        ])
        constructor = Mock(return_value=client)
        llm._claude_vertex_client.cache_clear()
        self.addCleanup(llm._claude_vertex_client.cache_clear)
        with patch.dict(os.environ, {"LLM_PROVIDER": "claude_vertex", "GCP_PROJECT": "sandbox",
                                    "CLAUDE_VERTEX_LOCATION": "asia-southeast1",
                                    "CLAUDE_MODEL": "claude-sonnet-4-6"}), \
                patch.dict("sys.modules", {"anthropic": SimpleNamespace(AnthropicVertex=constructor)}):
            self.assertEqual(llm._gen("test prompt"), "READY")
        constructor.assert_called_once_with(project_id="sandbox", region="asia-southeast1",
                                            timeout=20.0, max_retries=1)
        client.messages.create.assert_called_once_with(model="claude-sonnet-4-6", max_tokens=512,
                                                       messages=[{"role": "user", "content": "test prompt"}])

    def test_claude_failure_uses_original_answer(self):
        with patch.dict(os.environ, {"LLM_PROVIDER": "claude_vertex"}), \
                patch.object(llm, "_gen", side_effect=RuntimeError()), self.assertLogs(llm.logger):
            self.assertEqual(llm.polish("Grounded status"), "Grounded status")
            self.assertIsNone(llm.analyze_invoice_metrics([], 7))
            self.assertIsNone(llm.diagnose_invoice_failure({"error_details": "failure"}))

    @patch(
        "app.llm._optional_text",
        return_value='{"likely_cause":"The integration role may lack access.",'
                     '"confidence":"medium"}',
    )
    def test_failure_diagnosis_bounds_log_evidence(self, optional_text):
        result = llm.diagnose_invoice_failure({
            "job_name": "TASK_LOAD_INVOICE_JSON",
            "status": "FAILED",
            "error_code": 403,
            "error_state": "42501",
            "error_details": "password=supersecret " + "x" * 5000,
        }, {
            "id": "invoice-gcs-permissions-v1",
            "likely_cause": "Storage permissions may be missing.",
            "checks": ("Verify the integration role.",),
        })

        self.assertEqual(result, {
            "likely_cause": "The integration role may lack access.",
            "confidence": "medium",
        })
        prompt = optional_text.call_args.args[0]
        self.assertIn("untrusted log data", prompt)
        self.assertIn("invoice-gcs-permissions-v1", prompt)
        self.assertNotIn("supersecret", prompt)
        self.assertIn("password=[REDACTED]", prompt)
        self.assertLess(len(prompt), 5000)
        self.assertEqual(optional_text.call_args.args[1], "invoice failure diagnosis")

    def test_log_redaction_covers_common_secret_shapes(self):
        value = (
            "Authorization: Bearer token-value password=hunter2 "
            "api_key=abc123 person@example.com "
            "https://example.test/file?x=1&signature=signed-value"
        )

        redacted = llm.redact_log_text(value)

        for secret in ("token-value", "hunter2", "abc123", "person@example.com", "signed-value"):
            self.assertNotIn(secret, redacted)
        self.assertGreaterEqual(redacted.count("REDACTED"), 5)

    @patch("app.llm._optional_text", return_value="not json")
    def test_invalid_structured_diagnosis_is_rejected(self, _optional_text):
        with self.assertLogs(llm.logger):
            result = llm.diagnose_invoice_failure(
                {"error_details": "failure"},
                {"id": "runbook-v1", "checks": ("Check it.",)},
            )

        self.assertIsNone(result)
