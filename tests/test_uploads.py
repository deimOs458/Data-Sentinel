import io
import unittest
from unittest.mock import patch

from pypdf import PdfWriter
from starlette.datastructures import UploadFile

from app import uploads


class FakeBlob:
    def __init__(self, name):
        self.name = name
        self.metadata = None
        self.contents = b""
        self.options = {}

    def upload_from_file(self, file_obj, **kwargs):
        self.contents = file_obj.read()
        self.options = kwargs


class FakeBucket:
    def __init__(self):
        self.blobs = {}

    def blob(self, name):
        blob = FakeBlob(name)
        self.blobs[name] = blob
        return blob


class FakeStorageClient:
    def __init__(self):
        self.bucket_name = None
        self.fake_bucket = FakeBucket()

    def bucket(self, name):
        self.bucket_name = name
        return self.fake_bucket


def uploaded_file(name, content):
    return UploadFile(filename=name, file=io.BytesIO(content))


def pdf_bytes(*, pages=1, password=None):
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=612, height=792)
    if password:
        writer.encrypt(password)
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


class UploadTests(unittest.TestCase):
    def test_safe_filename_removes_paths_and_unsafe_characters(self):
        self.assertEqual(uploads.safe_filename("../Vendor Invoice #1.PDF"), "Vendor-Invoice-1.pdf")
        self.assertEqual(uploads.safe_filename("invoice"), "invoice.pdf")

    def test_valid_pdf_is_uploaded_to_unique_incoming_batch(self):
        client = FakeStorageClient()
        content = pdf_bytes(pages=2)
        result = uploads.upload_pdfs(
            [uploaded_file("invoice one.pdf", content)],
            client=client,
        )

        self.assertEqual(client.bucket_name, "sandbox-datasentinel-raw")
        self.assertEqual(result["uploaded"], 1)
        self.assertEqual(result["failed"], 0)
        object_name = next(iter(client.fake_bucket.blobs))
        self.assertTrue(object_name.startswith("invoices/incoming/"))
        self.assertTrue(object_name.endswith("001-invoice-one.pdf"))
        self.assertIn(result["batch_id"], object_name)
        blob = client.fake_bucket.blobs[object_name]
        self.assertEqual(blob.contents, content)
        self.assertEqual(blob.options["content_type"], "application/pdf")
        self.assertEqual(blob.options["if_generation_match"], 0)
        self.assertEqual(blob.metadata["original_filename"], "invoice one.pdf")
        self.assertEqual(result["files"][0]["parser"], {"status": "passed", "pages": 2})

    def test_non_pdf_content_is_rejected_without_gcs_write(self):
        client = FakeStorageClient()
        result = uploads.upload_pdfs(
            [uploaded_file("not-really.pdf", b"plain text")],
            client=client,
        )

        self.assertEqual(result["uploaded"], 0)
        self.assertEqual(result["failed"], 1)
        self.assertEqual(result["files"][0]["status"], "rejected")
        self.assertEqual(result["files"][0]["code"], "INVALID_PDF_SIGNATURE")
        self.assertTrue(result["files"][0]["fix"])
        self.assertFalse(client.fake_bucket.blobs)

    def test_pdf_header_near_file_start_is_accepted(self):
        client = FakeStorageClient()

        result = uploads.upload_pdfs(
            [uploaded_file("exported.pdf", b"\n\n" + pdf_bytes())],
            client=client,
        )

        self.assertEqual(result["uploaded"], 1)
        self.assertEqual(result["files"][0]["parser"]["status"], "passed")

    def test_corrupt_pdf_is_rejected_with_parser_fix(self):
        client = FakeStorageClient()

        result = uploads.upload_pdfs(
            [uploaded_file("damaged.pdf", b"%PDF-1.7\nthis file is incomplete")],
            client=client,
        )

        item = result["files"][0]
        self.assertEqual(item["status"], "rejected")
        self.assertEqual(item["stage"], "pdf_preflight")
        self.assertIn(item["code"], {"TRUNCATED_PDF", "UNREADABLE_PDF"})
        self.assertIn("PDF", item["fix"])
        self.assertFalse(client.fake_bucket.blobs)

    @patch("app.uploads._storage_client")
    def test_rejected_pdf_does_not_initialize_gcs(self, storage_client):
        result = uploads.upload_pdfs([uploaded_file("invalid.pdf", b"not a PDF")])

        self.assertEqual(result["files"][0]["status"], "rejected")
        storage_client.assert_not_called()

    def test_password_protected_pdf_is_rejected_with_unlock_fix(self):
        client = FakeStorageClient()

        result = uploads.upload_pdfs(
            [uploaded_file("protected.pdf", pdf_bytes(password="invoice-secret"))],
            client=client,
        )

        item = result["files"][0]
        self.assertEqual(item["code"], "PASSWORD_PROTECTED_PDF")
        self.assertIn("password", item["error"].lower())
        self.assertIn("unlocked", item["fix"].lower())
        self.assertFalse(client.fake_bucket.blobs)

    def test_zero_page_pdf_is_rejected_with_export_fix(self):
        result = uploads.upload_pdfs(
            [uploaded_file("no-pages.pdf", pdf_bytes(pages=0))],
            client=FakeStorageClient(),
        )

        item = result["files"][0]
        self.assertEqual(item["code"], "PDF_HAS_NO_PAGES")
        self.assertIn("Export", item["fix"])

    def test_mixed_batch_uploads_valid_files_and_explains_rejections(self):
        client = FakeStorageClient()

        result = uploads.upload_pdfs(
            [
                uploaded_file("valid.pdf", pdf_bytes()),
                uploaded_file("wrong.pdf", b"not a PDF"),
            ],
            client=client,
        )

        self.assertEqual(result["uploaded"], 1)
        self.assertEqual(result["failed"], 1)
        self.assertEqual(result["rejected"], 1)
        self.assertEqual(result["upload_failures"], 0)
        self.assertEqual(len(client.fake_bucket.blobs), 1)

    def test_empty_and_oversized_batches_are_rejected(self):
        with self.assertRaises(uploads.UploadRequestError):
            uploads.upload_pdfs([], client=FakeStorageClient())
        with patch.object(uploads, "MAX_FILES", 1):
            with self.assertRaises(uploads.UploadRequestError):
                uploads.upload_pdfs(
                    [uploaded_file("one.pdf", pdf_bytes()), uploaded_file("two.pdf", pdf_bytes())],
                    client=FakeStorageClient(),
                )


if __name__ == "__main__":
    unittest.main()
