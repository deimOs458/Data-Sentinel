import os
import unittest
from unittest.mock import patch

os.environ["DATA_BACKEND"] = "local"

from fastapi.testclient import TestClient

from app.main import app


class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client_context = TestClient(app, raise_server_exceptions=False)
        cls.client = cls.client_context.__enter__()

    @classmethod
    def tearDownClass(cls):
        cls.client_context.__exit__(None, None, None)

    def test_health_discloses_sample_backend(self):
        response = self.client.get("/api/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"ok": True, "backend": "local", "data_mode": "sample"})
        self.assertTrue(response.headers["X-Request-ID"])

    def test_request_id_is_preserved_when_safe(self):
        response = self.client.get("/api/health", headers={"X-Request-ID": "demo-request-42"})

        self.assertEqual(response.headers["X-Request-ID"], "demo-request-42")

    def test_favicon_is_not_a_server_error(self):
        self.assertEqual(self.client.get("/favicon.ico").status_code, 204)

    def test_static_app_loads(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("DataSentinel Voice", response.text)
        self.assertIn("Invoice operations, from intake to resolution", response.text)
        self.assertIn("Bulk invoice PDF upload", response.text)
        self.assertIn("Start listening", response.text)
        self.assertIn('id="speech-language"', response.text)
        self.assertIn('id="assistant-status"', response.text)
        self.assertIn('id="theme-toggle"', response.text)
        self.assertIn("datasentinel-theme", response.text)

    def test_all_workspace_routes_load_the_shared_application(self):
        for path in ("/upload", "/assistant", "/reports"):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200)
                self.assertIn("DataSentinel control plane", response.text)

    def test_upload_configuration_uses_the_invoice_intake_bucket(self):
        response = self.client.get("/api/uploads/config")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json()["destination"],
            "gs://sandbox-datasentinel-raw/invoices/incoming/",
        )

    @patch("app.main.uploads.upload_pdfs")
    def test_bulk_upload_endpoint_accepts_multiple_pdfs(self, upload_pdfs):
        upload_pdfs.return_value = {
            "batch_id": "batch-1",
            "destination": "gs://sandbox-datasentinel-raw/invoices/incoming/",
            "uploaded": 2,
            "failed": 0,
            "files": [],
        }
        response = self.client.post(
            "/api/invoices/upload",
            files=[
                ("files", ("one.pdf", b"%PDF-one", "application/pdf")),
                ("files", ("two.pdf", b"%PDF-two", "application/pdf")),
            ],
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["uploaded"], 2)
        self.assertEqual(len(upload_pdfs.call_args.args[0]), 2)

    def test_non_invoice_question_returns_invoice_scope_message(self):
        response = self.client.post(
            "/api/ask",
            json={"question": "Why did finance fail?"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("invoice operations", response.json()["answer"])
        self.assertEqual(response.json()["evidence"], [])

    def test_question_validation_rejects_blank_and_oversized_input(self):
        for question in ("   ", "x" * 501):
            with self.subTest(length=len(question)):
                response = self.client.post("/api/ask", json={"question": question})
                self.assertEqual(response.status_code, 422)

if __name__ == "__main__":
    unittest.main()
