import logging
import os
import re
import unicodedata
import uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi import UploadFile


logger = logging.getLogger("datasentinel.uploads")

BUCKET = os.environ.get("GCS_UPLOAD_BUCKET", "sandbox-datasentinel-raw").strip()
PREFIX = os.environ.get("GCS_UPLOAD_PREFIX", "invoices/incoming").strip(" /")
MAX_FILES = int(os.environ.get("INVOICE_UPLOAD_MAX_FILES", "50"))
MAX_FILE_BYTES = int(os.environ.get("INVOICE_UPLOAD_MAX_MB", "20")) * 1024 * 1024
PDF_SIGNATURE = b"%PDF-"


class UploadRequestError(ValueError):
    pass


class UploadServiceError(RuntimeError):
    pass


def configuration():
    return {
        "bucket": BUCKET,
        "prefix": PREFIX,
        "destination": f"gs://{BUCKET}/{PREFIX}/",
        "max_files": MAX_FILES,
        "max_file_mb": MAX_FILE_BYTES // (1024 * 1024),
        "accepted_types": ["application/pdf"],
    }


def safe_filename(filename: str | None) -> str:
    original = (filename or "invoice.pdf").replace("\\", "/")
    name = Path(original).name
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    ascii_name = re.sub(r"[^A-Za-z0-9._-]+", "-", ascii_name).strip(".-_")
    if not ascii_name:
        ascii_name = "invoice.pdf"
    if not ascii_name.lower().endswith(".pdf"):
        ascii_name += ".pdf"
    stem = ascii_name[:-4][:120].rstrip(".-_") or "invoice"
    return f"{stem}.pdf"


def _inspect_pdf(upload: UploadFile) -> tuple[int, str]:
    filename = safe_filename(upload.filename)
    if not (upload.filename or "").lower().endswith(".pdf"):
        raise UploadRequestError("Only PDF files are accepted.")

    file_obj = upload.file
    file_obj.seek(0, 2)
    size = file_obj.tell()
    file_obj.seek(0)
    signature = file_obj.read(len(PDF_SIGNATURE))
    file_obj.seek(0)

    if size == 0:
        raise UploadRequestError("The PDF is empty.")
    if size > MAX_FILE_BYTES:
        limit_mb = MAX_FILE_BYTES // (1024 * 1024)
        raise UploadRequestError(f"The PDF exceeds the {limit_mb} MB limit.")
    if signature != PDF_SIGNATURE:
        raise UploadRequestError("The file does not contain a valid PDF signature.")
    return size, filename


def _storage_client():
    try:
        from google.cloud import storage

        project = os.environ.get("GCP_PROJECT") or os.environ.get("GOOGLE_CLOUD_PROJECT")
        return storage.Client(project=project) if project else storage.Client()
    except Exception as exc:
        logger.exception("Unable to initialize the Google Cloud Storage client")
        raise UploadServiceError(
            "Google Cloud Storage is unavailable. Configure Application Default "
            "Credentials for an identity with bucket upload permission."
        ) from exc


def upload_pdfs(files: list[UploadFile], client=None):
    if not files:
        raise UploadRequestError("Select at least one PDF to upload.")
    if len(files) > MAX_FILES:
        raise UploadRequestError(f"A batch can contain at most {MAX_FILES} PDFs.")
    if not BUCKET or not PREFIX:
        raise UploadServiceError("The upload bucket or destination prefix is not configured.")

    storage_client = client or _storage_client()
    bucket = storage_client.bucket(BUCKET)
    batch_id = (
        datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        + "-"
        + uuid.uuid4().hex[:8]
    )
    results = []

    for index, upload in enumerate(files, start=1):
        original_name = Path((upload.filename or "invoice.pdf").replace("\\", "/")).name
        try:
            size, filename = _inspect_pdf(upload)
            object_name = f"{PREFIX}/{index:03d}-{filename}"
            blob = bucket.blob(object_name)
            blob.metadata = {
                "datasentinel_batch_id": batch_id,
                "original_filename": original_name[:200],
                "upload_source": "datasentinel_voice",
            }
            blob.upload_from_file(
                upload.file,
                rewind=True,
                size=size,
                content_type="application/pdf",
                if_generation_match=0,
                checksum="auto",
                timeout=120,
            )
            results.append(
                {
                    "filename": original_name,
                    "status": "uploaded",
                    "size_bytes": size,
                    "object": f"gs://{BUCKET}/{object_name}",
                }
            )
        except UploadRequestError as exc:
            results.append(
                {
                    "filename": original_name,
                    "status": "rejected",
                    "error": str(exc),
                }
            )
        except Exception:
            logger.exception("GCS upload failed", extra={"batch_id": batch_id})
            results.append(
                {
                    "filename": original_name,
                    "status": "failed",
                    "error": "Upload failed. Check bucket access and retry this file.",
                }
            )

    uploaded = sum(item["status"] == "uploaded" for item in results)
    return {
        "batch_id": batch_id,
        "destination": f"gs://{BUCKET}/{PREFIX}/",
        "uploaded": uploaded,
        "failed": len(results) - uploaded,
        "files": results,
    }
