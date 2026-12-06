import os
import logging
import time
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, Response, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from . import invoices, observability, reports, uploads

if os.environ.get("DATA_BACKEND", "local") == "snowflake":
    from .store_snowflake import SnowflakeStore as Store
else:
    from .store_local import LocalStore as Store

store = Store()
WEB_DIR = Path(__file__).parent.parent / "web"
INVOICE_ONLY = (
    "DataSentinel is configured for invoice operations. "
    "Ask about logged invoice errors or open Visual reports."
)
# Native telemetry logging in FastAPI 0.165 is incompatible with the
# OpenTelemetry 1.46 logging API. The app does not configure telemetry, so keep
# that optional signal disabled instead of letting it break every request.
app = FastAPI(title="DataSentinel Voice", telemetry={"logs": False})
audit_logger = logging.getLogger("datasentinel.audit")
audit_logger.setLevel(logging.INFO)


@app.middleware("http")
async def audit_request(request, call_next):
    request_id = observability.request_id(request.headers.get("X-Request-ID"))
    token = observability.REQUEST_ID.set(request_id)
    started = time.perf_counter()
    status_code = 500
    try:
        response = await call_next(request)
        status_code = response.status_code
        response.headers["X-Request-ID"] = request_id
        return response
    finally:
        observability.log_event(
            audit_logger,
            "http_request_completed",
            method=request.method,
            path=request.url.path,
            status_code=status_code,
            duration_ms=round((time.perf_counter() - started) * 1000, 1),
        )
        observability.REQUEST_ID.reset(token)


class Ask(BaseModel):
    question: str = Field(min_length=1, max_length=500)

    @field_validator("question")
    @classmethod
    def question_must_contain_text(cls, value):
        value = value.strip()
        if not value:
            raise ValueError("Question must contain text.")
        return value


@app.get("/api/health")
def health():
    return {
        "ok": True,
        "backend": store.name,
        "data_mode": "live" if store.name == "snowflake" else "sample",
    }


@app.get("/api/uploads/config")
def upload_config():
    return uploads.configuration()


@app.post("/api/invoices/upload")
def upload_invoice_pdfs(files: list[UploadFile] = File(...)):
    try:
        result = uploads.upload_pdfs(files)
    except uploads.UploadRequestError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except uploads.UploadServiceError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    observability.log_event(
        audit_logger,
        "invoice_upload_completed",
        batch_id=result["batch_id"],
        uploaded=result["uploaded"],
        failed=result["failed"],
    )
    return result

@app.get("/favicon.ico", include_in_schema=False, status_code=204)
def favicon():
    return Response(status_code=204)

@app.post("/api/ask")
def ask(body: Ask):
    question = body.question
    if invoices.is_invoice_question(question):
        return invoices.status(store, question)
    return {"answer": INVOICE_ONLY, "evidence": [], "invoice_incidents": []}

@app.get("/api/invoices/report")
def invoice_report(days: int = 7):
    return reports.generate(store, days)


@app.get("/", include_in_schema=False)
@app.get("/upload", include_in_schema=False)
@app.get("/assistant", include_in_schema=False)
@app.get("/reports", include_in_schema=False)
def workspace():
    return FileResponse(WEB_DIR / "index.html")


app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")
