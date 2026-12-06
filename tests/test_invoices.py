import os
import unittest
from unittest.mock import Mock, patch

os.environ["DATA_BACKEND"] = "local"

from fastapi.testclient import TestClient

from app import invoices, main


FAILED = {
    "job_name": "TASK_LOAD_INVOICE_JSON", "run_id": "failed-1",
    "status": "FAILED", "started_at": "2026-12-06T00:30:00+05:30",
    "ended_at": "2026-12-06T00:30:01+05:30", "error_code": 403,
    "error_state": "42S02", "error_details": "Permission storage.objects.list denied.",
    "resolved_at": None,
}
NO_DATA = dict(FAILED, job_name="TASK_FLATTEN_INVOICES", run_id="no-data-1",
               status="NO_DATA", error_code=None, error_state=None, error_details=None)


class InvoiceTests(unittest.TestCase):
    def setUp(self):
        self.store = Mock(name="snowflake_store")
        self.store.name = "snowflake"
        self.store.invoice_runs.return_value = [FAILED, NO_DATA]
        self.client = TestClient(main.app)
        for patcher in (
            patch.object(main, "store", self.store),
            patch.dict(os.environ, {"LLM_PROVIDER": "off"}),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        invoices._failure_guidance.cache_clear()
        self.addCleanup(invoices._failure_guidance.cache_clear)

    def ask(self):
        return self.client.post("/api/ask", json={"question": "Invoice status"})

    def test_only_failed_rows_with_error_messages_are_described(self):
        response = self.ask().json()

        self.assertIn("storage.objects.list", response["answer"])
        self.assertIn("No newer successful run is recorded", response["answer"])
        self.assertIn("First checks", response["answer"])
        self.assertNotIn("NO_DATA", response["answer"])
        self.assertEqual(len(response["evidence"]), 1)
        self.assertEqual(response["evidence"][0]["source"], "failed-1")
        self.assertEqual(len(response["invoice_incidents"]), 1)
        self.assertIn("storage.objects.list", response["invoice_incidents"][0]["report"])
        self.assertEqual(
            set(response["invoice_incidents"][0]),
            {"run_id", "job", "report"},
        )

    def test_no_error_message_returns_no_error_result(self):
        self.store.invoice_runs.return_value = [NO_DATA]

        response = self.ask().json()

        self.assertEqual(
            response["answer"],
            "No failed invoice runs with a logged error message were found.",
        )
        self.assertEqual(response["evidence"], [])
        self.assertEqual(response["invoice_incidents"], [])

    def test_status_normalization_preserves_failure_detection(self):
        self.store.invoice_runs.return_value = [dict(FAILED, status="failed"), NO_DATA]

        response = self.ask().json()

        self.assertEqual(len(response["invoice_incidents"]), 1)
        self.assertIn("logged error", response["answer"])

    def test_failed_log_uses_claude_guidance_when_available(self):
        with patch.dict(os.environ, {"LLM_PROVIDER": "claude_vertex"}), \
                patch.object(invoices.llm, "diagnose_invoice_failure",
                             return_value={
                                 "likely_cause": "Likely permission issue in the storage integration.",
                                 "confidence": "high",
                             }) as diagnose:
            response = self.ask().json()

        report = response["invoice_incidents"][0]["report"]
        self.assertIn("Claude explanation constrained by approved runbook", report)
        self.assertIn("Likely permission issue", response["answer"])
        self.assertIn("invoice-gcs-permissions-v1", report)
        diagnose.assert_called_once()
        evidence = diagnose.call_args.args[0]
        self.assertEqual(evidence["status"], "FAILED")
        self.assertIn("storage.objects.list", evidence["error_details"])
        self.assertEqual(diagnose.call_args.args[1]["id"], "invoice-gcs-permissions-v1")

    def test_model_failure_keeps_deterministic_diagnosis(self):
        with patch.dict(os.environ, {"LLM_PROVIDER": "claude_vertex"}), \
                patch.object(invoices.llm, "diagnose_invoice_failure", return_value=None):
            response = self.ask().json()

        report = response["invoice_incidents"][0]["report"]
        self.assertIn("Approved local runbook", report)
        self.assertIn("GCS storage integration permissions", report)

    def test_newer_success_marks_error_as_resolved(self):
        self.store.invoice_runs.return_value = [
            dict(FAILED, resolved_at="2026-12-06T00:35:00+05:30")
        ]

        response = self.ask().json()

        self.assertIn("historical error appears resolved", response["answer"])
        self.assertEqual(response["evidence"][0]["state"], "stale")
        self.assertIn("resolved historical", response["evidence"][0]["title"])

    def test_short_follow_up_is_treated_as_invoice_context(self):
        response = self.client.post("/api/ask", json={"question": "History"}).json()

        self.assertEqual(len(response["invoice_incidents"]), 1)
        self.assertIn("storage.objects.list", response["answer"])

    def test_job_specific_question_filters_other_invoice_job(self):
        flatten = dict(
            FAILED,
            job_name="TASK_FLATTEN_INVOICES",
            run_id="flatten-failed-1",
            error_code=2003,
            error_details="Object TMP_INVOICE_BATCH does not exist.",
        )
        self.store.invoice_runs.return_value = [FAILED, flatten]

        response = self.client.post(
            "/api/ask",
            json={"question": "Explain the invoice flattening error"},
        ).json()

        self.assertEqual(len(response["invoice_incidents"]), 1)
        self.assertEqual(response["invoice_incidents"][0]["run_id"], "flatten-failed-1")
