import logging
import os
import re
import unicodedata
import uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi import UploadFile
from pypdf import PdfReader
from pypdf.errors import PdfReadError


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


PDF_REJECTIONS = {
    "NOT_PDF_FILE": {
        "message": "The selected file is not named as a PDF.",
        "fix": "Open the original invoice and use Export or Save as PDF, then select the new .pdf file.",
    },
    "EMPTY_PDF": {
        "message": "The PDF is empty and contains no data to read.",
        "fix": "Download the invoice again or export it from the source system before retrying.",
    },
    "PDF_TOO_LARGE": {
        "message": "The PDF is larger than the upload limit.",
        "fix": "Compress the PDF or split it into smaller invoice PDFs, then upload the smaller files.",
    },
    "INVALID_PDF_SIGNATURE": {
        "message": "The file has a .pdf name but its contents are not a PDF.",
        "fix": "Do not rename another file type to .pdf. Open the source file and export a fresh PDF.",
    },
    "PASSWORD_PROTECTED_PDF": {
        "message": "The PDF is encrypted or password protected, so the document parser cannot read it.",
        "fix": "Open the PDF with its password, choose Print or Export to PDF, and upload the unlocked copy.",
    },
    "PDF_HAS_NO_PAGES": {
        "message": "The PDF opened successfully but contains no pages.",
        "fix": "Export the invoice again and confirm that its pages are visible before uploading it.",
    },
    "TRUNCATED_PDF": {
        "message": "The PDF appears incomplete or damaged, so the document parser reached the end unexpectedly.",
        "fix": "Download the original invoice again. If it still fails, open it and use Print to PDF to create a repaired copy.",
    },
    "UNREADABLE_PDF": {
        "message": "The PDF structure is malformed or uses content that the document parser cannot read.",
        "fix": "Open the invoice in a PDF viewer and use Print to PDF or Export as PDF/A, then upload the new copy.",
    },
}


class PdfValidationError(UploadRequestError):
    def __init__(self, code: str, message: str | None = None, fix: str | None = None):
        guidance = PDF_REJECTIONS[code]
        self.code = code
        self.fix = fix or guidance["fix"]
        super().__init__(message or guidance["message"])

    def result(self, filename: str) -> dict:
        return {
            "filename": filename,
            "status": "rejected",
            "stage": "pdf_preflight",
            "code": self.code,
            "error": str(self),
            "fix": self.fix,
        }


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


def _parser_error(exc: Exception) -> PdfValidationError:
    detail = str(exc).lower()
    truncated_markers = (
        "eof marker not found",
        "stream has ended unexpectedly",
        "unexpected end of stream",
        "file has not been decrypted",
    )
    code = "TRUNCATED_PDF" if any(marker in detail for marker in truncated_markers) else "UNREADABLE_PDF"
    return PdfValidationError(code)


def _validate_pdf_structure(file_obj) -> int:
    try:
        reader = PdfReader(file_obj, strict=False)
        if reader.is_encrypted:
            raise PdfValidationError("PASSWORD_PROTECTED_PDF")
        page_count = len(reader.pages)
        if page_count == 0:
            raise PdfValidationError("PDF_HAS_NO_PAGES")
        return page_count
    except PdfValidationError:
        raise
    except (PdfReadError, OSError, ValueError, TypeError) as exc:
        raise _parser_error(exc) from exc
    except Exception as exc:
        logger.info("PDF preflight parser rejected a file (%s)", type(exc).__name__)
        raise PdfValidationError("UNREADABLE_PDF") from exc
    finally:
        file_obj.seek(0)


def _inspect_pdf(upload: UploadFile) -> tuple[int, str, int]:
    filename = safe_filename(upload.filename)
    if not (upload.filename or "").lower().endswith(".pdf"):
        raise PdfValidationError("NOT_PDF_FILE")

    file_obj = upload.file
    file_obj.seek(0, 2)
    size = file_obj.tell()
    file_obj.seek(0)
    # ISO 32000 readers allow the PDF header near the start of the file rather
    # than requiring it to be the very first bytes. Scan a small bounded header
    # so compatible exported PDFs are not rejected unnecessarily.
    header = file_obj.read(1024)
    file_obj.seek(0)

    if size == 0:
        raise PdfValidationError("EMPTY_PDF")
    if size > MAX_FILE_BYTES:
        limit_mb = MAX_FILE_BYTES // (1024 * 1024)
        raise PdfValidationError(
            "PDF_TOO_LARGE",
            f"The PDF exceeds the {limit_mb} MB upload limit.",
        )
    if PDF_SIGNATURE not in header:
        raise PdfValidationError("INVALID_PDF_SIGNATURE")
    page_count = _validate_pdf_structure(file_obj)
    return size, filename, page_count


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

    bucket = None
    batch_id = (
        datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        + "-"
        + uuid.uuid4().hex[:8]
    )
    results = []

    for index, upload in enumerate(files, start=1):
        original_name = Path((upload.filename or "invoice.pdf").replace("\\", "/")).name
        try:
            size, filename, page_count = _inspect_pdf(upload)
            if bucket is None:
                storage_client = client or _storage_client()
                bucket = storage_client.bucket(BUCKET)
            object_name = f"{PREFIX}/{batch_id}/{index:03d}-{filename}"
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
                    "parser": {
                        "status": "passed",
                        "pages": page_count,
                    },
                }
            )
        except PdfValidationError as exc:
            results.append(exc.result(original_name))
        except UploadRequestError as exc:
            results.append({
                "filename": original_name,
                "status": "rejected",
                "stage": "upload_validation",
                "code": "UPLOAD_REJECTED",
                "error": str(exc),
                "fix": "Correct the file and retry it in a new upload batch.",
            })
        except Exception:
            logger.exception("GCS upload failed", extra={"batch_id": batch_id})
            results.append(
                {
                    "filename": original_name,
                    "status": "failed",
                    "stage": "gcs_upload",
                    "code": "GCS_UPLOAD_FAILED",
                    "error": "Upload failed. Check bucket access and retry this file.",
                    "fix": "Check the network and GCS permissions, then retry. If the file may already exist, verify the bucket before uploading again.",
                }
            )

    uploaded = sum(item["status"] == "uploaded" for item in results)
    rejected = sum(item["status"] == "rejected" for item in results)
    return {
        "batch_id": batch_id,
        "destination": f"gs://{BUCKET}/{PREFIX}/",
        "uploaded": uploaded,
        "failed": len(results) - uploaded,
        "rejected": rejected,
        "upload_failures": len(results) - uploaded - rejected,
        "files": results,
    }
