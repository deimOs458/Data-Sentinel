"""Versioned, approved checks for known invoice-pipeline failure patterns."""

RUNBOOKS = (
    {
        "id": "invoice-gcs-permissions-v1",
        "title": "GCS storage integration permissions",
        "patterns": ("storage.objects.", "gcs", "403"),
        "likely_cause": "The Snowflake storage integration may not be allowed to list or read the required GCS objects.",
        "confidence": "medium",
        "checks": (
            "Confirm the storage integration service account used by the external stage.",
            "Verify bucket metadata, object list, and object read permissions on the intended bucket.",
            "Run LIST on the external stage under the pipeline role, then retry the failed task.",
        ),
    },
    {
        "id": "invoice-temporary-tables-v1",
        "title": "Invoice procedure temporary tables",
        "patterns": ("tmp_invoice_batch", "tmp_invoice_fields"),
        "likely_cause": "A required temporary table may not have been created in the scheduled procedure session.",
        "confidence": "high",
        "checks": (
            "Inspect SP_FLATTEN_INVOICES with GET_DDL for unresolved placeholders.",
            "Verify that both temporary tables are created inside the procedure before their first use.",
            "Call the procedure under the task owner role and inspect the resulting execution-log entry.",
        ),
    },
    {
        "id": "invoice-object-access-v1",
        "title": "Snowflake object reference and privileges",
        "patterns": ("does not exist", "not authorized", "insufficient privileges"),
        "likely_cause": "An object reference or privilege may be incorrect for the task owner role.",
        "confidence": "medium",
        "checks": (
            "Check the exact database, schema, and object named in the logged error.",
            "Verify the object exists in the procedure session and is referenced with the intended qualification.",
            "Validate only the required privilege under DATASENTINEL_PIPELINE_ROLE, then retry and inspect the new log entry.",
        ),
    },
)

GENERIC = {
    "id": "invoice-general-failure-v1",
    "title": "General invoice failure investigation",
    "likely_cause": "The logged evidence is not specific enough to confirm a single root cause.",
    "confidence": "low",
    "checks": (
        "Inspect the corresponding Snowflake Task History query and compare it with this run.",
        "Check the task input and recent procedure or configuration changes before retrying.",
        "Verify the next run and compare its logged counts with the expected batch.",
    ),
}


def match(run):
    """Return one immutable-in-practice approved runbook for a failed log row."""
    error = str(run.get("error_details") or "").lower()
    for runbook in RUNBOOKS:
        if any(pattern in error for pattern in runbook["patterns"]):
            return {key: value for key, value in runbook.items() if key != "patterns"}
    return dict(GENERIC)
