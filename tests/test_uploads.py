import io
import unittest
from unittest.mock import patch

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


class UploadTests(unittest.TestCase):
    def test_safe_filename_removes_paths_and_unsafe_characters(self):
        self.assertEqual(uploads.safe_filename("../Vendor Invoice #1.PDF"), "Vendor-Invoice-1.pdf")
        self.assertEqual(uploads.safe_filename("invoice"), "invoice.pdf")

    def test_valid_pdf_is_uploaded_to_unique_incoming_batch(self):
        client = FakeStorageClient()
        result = uploads.upload_pdfs(
            [uploaded_file("invoice one.pdf", b"%PDF-1.7\nexample")],
            client=client,
        )

        self.assertEqual(client.bucket_name, "sandbox-datasentinel-raw")
        self.assertEqual(result["uploaded"], 1)
        self.assertEqual(result["failed"], 0)
        object_name = next(iter(client.fake_bucket.blobs))
        self.assertTrue(object_name.startswith("invoices/incoming/"))
        self.assertTrue(object_name.endswith("001-invoice-one.pdf"))
        blob = client.fake_bucket.blobs[object_name]
        self.assertEqual(blob.contents, b"%PDF-1.7\nexample")
        self.assertEqual(blob.options["content_type"], "application/pdf")
        self.assertEqual(blob.options["if_generation_match"], 0)
        self.assertEqual(blob.metadata["original_filename"], "invoice one.pdf")

    def test_non_pdf_content_is_rejected_without_gcs_write(self):
        client = FakeStorageClient()
        result = uploads.upload_pdfs(
            [uploaded_file("not-really.pdf", b"plain text")],
            client=client,
        )

        self.assertEqual(result["uploaded"], 0)
        self.assertEqual(result["failed"], 1)
        self.assertEqual(result["files"][0]["status"], "rejected")
        self.assertFalse(client.fake_bucket.blobs)

    def test_empty_and_oversized_batches_are_rejected(self):
        with self.assertRaises(uploads.UploadRequestError):
            uploads.upload_pdfs([], client=FakeStorageClient())
        with patch.object(uploads, "MAX_FILES", 1):
            with self.assertRaises(uploads.UploadRequestError):
                uploads.upload_pdfs(
                    [uploaded_file("one.pdf", b"%PDF-a"), uploaded_file("two.pdf", b"%PDF-b")],
                    client=FakeStorageClient(),
                )


if __name__ == "__main__":
    unittest.main()
