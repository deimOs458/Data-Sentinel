"""Invoice analytics based on daily aggregates, with optional model commentary."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi import HTTPException

from . import llm
from .invoices import JOBS, LABELS, logger

WINDOWS = (7, 30, 90)
METRICS = ("runs", "failed", "succeeded", "no_data", "other", "timed_runs", "duration_seconds")


def _sample(today, days):
    for offset in range(min(days, 14) - 1, -1, -1):
        day = (today - timedelta(days=offset)).isoformat()
        for index, job in enumerate(JOBS):
            failed = int((offset + index * 2) % 7 == 3)
            no_data = int(not failed and (offset + index) % 5 == 4)
            yield dict(day=day, job_name=job, runs=1, failed=failed, no_data=no_data,
                       succeeded=1 - failed - no_data, other=0, timed_runs=1,
                       duration_seconds=3 + (offset * 5 + index * 7) % 17)


def generate(store, days):
    if days not in WINDOWS:
        raise HTTPException(422, "Select 7, 30, or 90 days.")

    today = datetime.now(ZoneInfo("Asia/Kolkata")).date()
    start = today - timedelta(days=days - 1)
    sample = store.name != "snowflake"
    try:
        rows = list(_sample(today, days) if sample else store.invoice_daily_metrics(start, today))
    except Exception as exc:
        logger.warning("Invoice report query failed (%s)", type(exc).__name__)
        raise HTTPException(502, "Could not read invoice report metrics from Snowflake.") from exc

    lookup = {(str(row["day"]), row["job_name"]): row for row in rows}
    series = []
    for offset in range(days):
        day = (start + timedelta(days=offset)).isoformat()
        for job in JOBS:
            record = lookup.get((day, job), {})
            metrics = {key: int(record.get(key) or 0) for key in METRICS}
            metrics["duration_seconds"] = float(record.get("duration_seconds") or 0)
            series.append(dict(day=day, job=job, **metrics))

    jobs = []
    for job in JOBS:
        points = [point for point in series if point["job"] == job]
        metrics = {key: sum(point[key] for point in points) for key in METRICS}
        jobs.append(dict(job=job, label=LABELS[job], **metrics))

    total = sum(job["runs"] for job in jobs)
    failed = sum(job["failed"] for job in jobs)
    sample_label = "Sample data. " if sample else ""
    if total:
        summary = f"{sample_label}{total} recorded runs, including {failed} failures."
        summary += " " + " ".join(
            f"{job['label']} recorded {job['failed']} failed runs out of {job['runs']}."
            if job["runs"] else f"{job['label']} has no logged runs."
            for job in jobs
        )
    else:
        summary = "No invoice executions were logged in this period."

    analysis = llm.analyze_invoice_metrics(jobs, days) if total else None
    return {"days": days, "start": start.isoformat(), "end": today.isoformat(),
            "timezone": "Asia/Kolkata", "source": "sample" if sample else "snowflake",
            "summary": summary, "analysis": analysis,
            "analysis_provider": llm.PROVIDER_LABELS.get(llm.provider()) if analysis else None,
            "jobs": jobs, "series": series}
