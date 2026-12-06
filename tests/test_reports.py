import os
import unittest
from unittest.mock import Mock, patch

os.environ["DATA_BACKEND"] = "local"

from fastapi.testclient import TestClient

from app import main, reports


class ReportTests(unittest.TestCase):
    def test_local_report_is_labeled_and_has_consistent_totals(self):
        with TestClient(main.app) as client, patch.dict(os.environ, {"USE_GEMINI": "0"}):
            response = client.get("/api/invoices/report?days=7")
            self.assertEqual(response.status_code, 200)
            data = response.json()
            self.assertEqual(data["source"], "sample")
            self.assertEqual(len(data["series"]), 14)
            for job in data["jobs"]:
                self.assertEqual(job["runs"], sum(job[key] for key in
                                 ("succeeded", "failed", "no_data", "other")))

    def test_live_report_reads_database_without_app_token(self):
        store = Mock()
        store.name = "snowflake"
        store.invoice_daily_metrics.return_value = []
        with TestClient(main.app) as client, patch.object(main, "store", store), \
                patch.object(reports.llm, "analyze_invoice_metrics", return_value=None):
            self.assertEqual(client.get("/api/invoices/report").status_code, 200)
            store.invoice_daily_metrics.assert_called_once()

    def test_live_report_uses_database_counts_and_optional_analysis(self):
        store = Mock()
        store.name = "snowflake"
        job = reports.JOBS[0]
        store.invoice_daily_metrics.side_effect = lambda start, end: [
            {"day": end, "job_name": job, "runs": 3, "failed": 1,
             "succeeded": 2, "duration_seconds": 12.75, "timed_runs": 3}
        ]
        with patch.object(reports.llm, "analyze_invoice_metrics", return_value="Demo analysis") as ai:
            data = reports.generate(store, 30)
            self.assertEqual(data["source"], "snowflake")
            self.assertEqual(data["jobs"][0]["duration_seconds"], 12.75)
            self.assertEqual(data["jobs"][0]["failed"], 1)
            self.assertEqual(data["jobs"][1]["runs"], 0)
            self.assertEqual(data["analysis"], "Demo analysis")
            ai.assert_called_once_with(data["jobs"], 30)

    def test_invalid_window_returns_422(self):
        with TestClient(main.app) as client:
            self.assertEqual(client.get("/api/invoices/report?days=12").status_code, 422)
