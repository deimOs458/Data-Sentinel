# DataSentinel Snowflake SQL

These scripts provision the Snowflake side of DataSentinel Voice. The core invoice
pipeline reads Document AI JSON from Google Cloud Storage, loads a raw VARIANT
table, flattens it into header and line-item tables, and records each run in
`DATASENTINEL.OPS.INVOICE_FLATTEN_RUN_LOG`.

## Run in order

| Script | Purpose |
| --- | --- |
| `01_infrastructure.sql` | Warehouse, database, schema, roles, and GCS storage integration |
| `02_stage.sql` | External JSON stage and GCS access check |
| `03_tables.sql` | Raw, header, line-item, and shared log tables |
| `04_grants.sql` | Pipeline-role grants and read-only app access to the log |
| `05_load_json_procedure.sql` | Logged JSON load from the stage |
| `06_flatten_procedure.sql` | Logged flattening of pending raw invoices |
| `07_tasks.sql` | Defines both cron tasks and leaves them suspended |
| `08_resume_tasks.sql` | Enables the daily schedules |
| `09_validation.sql` | Smoke-test commands, sample counts, run log, and Task History |

1. Run scripts 01–04 as `ACCOUNTADMIN`. Assign the pipeline role to the user who
   will deploy the procedures and tasks, and the reader role to the app service
   user. The grant templates are in script 01.
2. After 01, grant the displayed `STORAGE_GCP_SERVICE_ACCOUNT` bucket metadata
   read, object list, and object read permissions on the GCS bucket. Script 02
   should then be able to list the JSON. If using a different bucket, set the same
   URL in 01 and 02. For an existing integration, inspect its allowed locations
   before changing it.
3. For an existing deployment, suspend the two tasks and wait for any active run
   to finish before applying new procedure definitions. Deploy scripts 05–07
   using the pipeline role. Existing procedures and tasks must be owned by that
   role for it to replace or alter them.
4. Use the two commented `CALL` statements in 09 to test in order. Inspect
   the validation results, then apply 08 to start the scheduled jobs.
   Use the default session setting `AUTOCOMMIT=TRUE` and call each procedure
   outside an enclosing manual transaction.

The optional `snowflake/optional/dashboard_runbook_demo.sql` provides the
dashboard views, sample dashboard runs, runbook records, and Cortex Search service
for the original dashboard assistant. Apply it only if you need that demo and
your account supports Cortex Search. Rerunning it refreshes the keyed sample
records. The core invoice status and visual reports query the execution log
directly.

## Schedules and inputs

- GCS JSON load: **12:30 AM IST** (`Asia/Kolkata`).
- Invoice flattening: **1:00 AM IST** (`Asia/Kolkata`).
- The tasks are independent. JSON loaded after the flattening task starts is
  picked up on the next run. Document AI extraction runs separately on GCP and
  must write one JSON document per file under `invoices/parsed/online-*/`.
- The procedures log `RUNNING`, `SUCCEEDED`, `NO_DATA`, or `FAILED`.
  Check Task History for task failures before a procedure starts.
- Flattening skips source file paths already present in the header table.
  Re-extraction into a new GCS run folder produces new paths. Compare counts
  and values with the validation CSVs before treating the extracted values as
  authoritative. Parser fields absent from an invoice stay NULL. Verify that
  `net_amount` and `purchase_order` match your intended subtotal and order fields.

## Repository layout

This directory is the canonical Snowflake source for the project. The numbered
scripts provision and validate the invoice pipeline. `setup.sql` is a smaller,
app-only option that grants an existing service role read access to the execution
log without provisioning the upstream ingestion pipeline. The SQL contains no
credentials or invoice payloads.
