"""Read-only invoice diagnostics grounded in versioned local runbooks."""
import logging
import re
from functools import lru_cache

from fastapi import HTTPException

from . import llm, observability, runbooks

JOBS = ("TASK_LOAD_INVOICE_JSON", "TASK_FLATTEN_INVOICES")
LABELS = dict(zip(JOBS, ("GCS JSON load", "Invoice flattening")))
FOLLOW_UP = re.compile(
    r"^\s*(?:(?:show|check)\s+)?(?:the\s+)?(?:latest\s+)?"
    r"(?:error\s+)?(?:history|records?)\s*[?.]?\s*$|"
    r"^\s*(?:explain|fix|resolve)(?:\s+(?:it|that|this|the error))?\s*[?.]?\s*$|"
    r"^\s*what should i check first\s*[?.]?\s*$",
    re.I,
)
logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)


def is_invoice_question(question):
    explicit = re.search(
        r"\binvoices?\b|\bexecution log\b|\bgcs\b|"
        r"task_(?:load_invoice_json|flatten_invoices)",
        question,
        re.I,
    )
    return bool(explicit or FOLLOW_UP.fullmatch(question))


def _jobs_for_question(question):
    text = str(question or "").lower()
    flatten = any(term in text for term in ("flatten", "tmp_invoice"))
    load = any(term in text for term in ("gcs", "json load", "load_invoice"))
    if flatten and not load:
        return (JOBS[1],)
    if load and not flatten:
        return (JOBS[0],)
    return JOBS


@lru_cache(maxsize=128)
def _failure_guidance(provider_name, job_name, run_id, error_code, error_state,
                      redacted_error, runbook_id, runbook_cause, runbook_checks):
    if provider_name == "off":
        return None
    return llm.diagnose_invoice_failure(
        {
            "job_name": job_name,
            "run_id": run_id,
            "status": "FAILED",
            "error_code": error_code,
            "error_state": error_state,
            "error_details": redacted_error,
        },
        {
            "id": runbook_id,
            "likely_cause": runbook_cause,
            "checks": runbook_checks,
        },
    )


def failure_analysis(run):
    approved = runbooks.match(run)
    provider_name = llm.provider()
    model_result = _failure_guidance(
        provider_name,
        str(run.get("job_name") or ""),
        str(run.get("run_id") or ""),
        str(run.get("error_code") or ""),
        str(run.get("error_state") or ""),
        llm.redact_log_text(run.get("error_details")),
        approved["id"],
        approved["likely_cause"],
        tuple(approved["checks"]),
    )
    if model_result:
        provider_label = llm.PROVIDER_LABELS.get(provider_name, "AI")
        cause = model_result["likely_cause"]
        confidence = model_result["confidence"]
        source = f"{provider_label} explanation constrained by approved runbook"
    else:
        cause = approved["likely_cause"]
        confidence = approved["confidence"]
        source = "Approved local runbook"
    return {
        "likely_cause": cause,
        "confidence": confidence,
        "checks": tuple(approved["checks"]),
        "runbook_id": approved["id"],
        "runbook_title": approved["title"],
        "source": source,
    }


def _resolution(run):
    resolved_at = run.get("resolved_at")
    if resolved_at or run.get("resolved_by_newer_run"):
        when = f" at {resolved_at}" if resolved_at else ""
        return True, f"A newer successful run completed{when}, so this historical error appears resolved."
    return False, "No newer successful run is recorded, so verify whether this error is still active."


def incident_report(run, analysis=None):
    analysis = analysis or failure_analysis(run)
    error = str(run.get("error_details") or "No error details were logged.")[:3000]
    _, resolution = _resolution(run)
    return "\n".join([
        f"# Incident report: {LABELS[run['job_name']]}",
        "",
        f"- Run ID: {run['run_id']}",
        f"- Status: {run['status']}",
        f"- Started: {run.get('started_at')}",
        f"- Ended: {run.get('ended_at')}",
        f"- Error code: {run.get('error_code')}",
        f"- SQLSTATE: {run.get('error_state')}",
        f"- Resolution check: {resolution}",
        "",
        "## Logged evidence",
        *(f"> {line}" for line in error.splitlines()),
        "",
        "## Grounded diagnosis",
        f"- Source: {analysis['source']}",
        f"- Approved runbook: {analysis['runbook_title']} ({analysis['runbook_id']})",
        f"- Confidence: {analysis['confidence']}",
        "",
        analysis["likely_cause"],
        "",
        "## Approved verification and remediation checks",
        *(f"{index}. {step}" for index, step in enumerate(analysis["checks"], 1)),
        "",
    ])


def read_runs(store):
    try:
        runs = store.invoice_runs()
        return [{**run, "status": str(run.get("status") or "UNKNOWN").upper()} for run in runs]
    except Exception as exc:
        logger.warning("Invoice log query failed (%s)", type(exc).__name__)
        raise HTTPException(502, "Could not read the Snowflake invoice log.") from exc


def status(store, question=""):
    if store.name != "snowflake":
        return {"answer": "Invoice error analysis is available with the live Snowflake backend.",
                "evidence": [], "invoice_incidents": []}

    requested_jobs = _jobs_for_question(question)
    error_runs = [
        run for run in read_runs(store)
        if run.get("job_name") in requested_jobs
        and run.get("status") == "FAILED"
        and str(run.get("error_details") or "").strip()
    ]
    by_job = {run["job_name"]: run for run in error_runs}
    summary, evidence, incidents = [], [], []
    for job in requested_jobs:
        run = by_job.get(job)
        if not run:
            continue
        duration = run.get("duration_seconds")
        source_files = run.get("source_files")
        error = " ".join(str(run["error_details"]).split())
        error_excerpt = error[:220] + ("…" if len(error) > 220 else "")
        resolved, resolution = _resolution(run)
        analysis = failure_analysis(run)
        first_checks = " ".join(
            f"{index}) {step}" for index, step in enumerate(analysis["checks"][:2], 1)
        )
        summary.append(
            f"{LABELS[job]} run {run['run_id']} logged error "
            f"{run.get('error_code') if run.get('error_code') is not None else 'without a code'}: "
            f"{error_excerpt} {resolution} Likely cause ({analysis['confidence']} confidence): "
            f"{analysis['likely_cause']} First checks: {first_checks}"
        )
        evidence.append({
            "kind": "invoice execution log",
            "state": "stale" if resolved else "failed",
            "title": f"{LABELS[job]} · {'resolved historical' if resolved else 'latest unresolved'} error",
            "source": run["run_id"],
            "detail": (
                f"Ended {run.get('ended_at') or 'pending'} · Error code "
                f"{run.get('error_code') if run.get('error_code') is not None else 'none'}"
                f" · Duration {duration if duration is not None else 'unknown'} s"
                f" · Files {source_files if source_files is not None else 'unknown'}"
                f" · Runbook {analysis['runbook_id']}"
            ),
        })
        incidents.append({
            "run_id": run["run_id"],
            "job": LABELS[job],
            "report": incident_report(run, analysis),
        })
        observability.log_event(
            logger,
            "invoice_error_analyzed",
            job=job,
            run_id=run["run_id"],
            resolved_by_newer_run=resolved,
            guidance_source=analysis["source"],
            runbook_id=analysis["runbook_id"],
        )

    answer = (
        " ".join(summary)
        if summary
        else "No failed invoice runs with a logged error message were found."
    )
    return {"answer": answer, "evidence": evidence, "invoice_incidents": incidents}
