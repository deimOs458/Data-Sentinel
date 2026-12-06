# DataSentinel Voice (Data Mavericks)

Centralized invoice operations workspace for bulk PDF intake, logged-error diagnosis,
voice assistance, and visual execution reports.

## Run locally (sample data, $0)
```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload
# open http://localhost:8000
```
The operations hub links to:

- `/upload` — bulk invoice PDF intake
- `/assistant` — text and voice operations assistant
- `/reports` — visual execution reports

Use Chrome or Edge for microphone input.

## Bulk invoice upload to Google Cloud Storage

The uploader accepts up to 50 PDFs per batch and 20 MB per file by default. It
checks the PDF signature server-side and writes collision-safe object names beneath:

```text
gs://sandbox-datasentinel-raw/invoices/incoming/<batch-id>/
```

Before upload, each file is opened by a bounded PDF preflight parser. Corrupt,
truncated, password-protected, empty, zero-page, oversized, and fake PDF files are
rejected without being written to GCS. The upload UI shows a per-file error code,
plain-language explanation, and recommended repair step; compatible files in the
same bulk batch continue normally. Passing preflight confirms only that the PDF is
readable—the existing assistant remains the place to check downstream pipeline
errors recorded in Snowflake.

The Google Cloud Python client uses Application Default Credentials; never put a
service-account key in the repository or browser. For local development, run:

```bash
gcloud auth application-default login
gcloud auth application-default set-quota-project <your-gcp-project-id>
```

The authenticated identity needs `storage.objects.create` on the bucket. The
predefined `roles/storage.objectCreator` role is sufficient because uploads use
unique names and never overwrite existing objects. Cloud Run uses its attached
service account; `deploy/cloudrun.sh` grants that service account the bucket role.

Optional upload settings:

```dotenv
GCS_UPLOAD_BUCKET=sandbox-datasentinel-raw
GCS_UPLOAD_PREFIX=invoices/incoming
INVOICE_UPLOAD_MAX_FILES=50
INVOICE_UPLOAD_MAX_MB=20
```

## Add Gemini on Google Cloud (optional)

Set `LLM_PROVIDER=gemini`, `GEMINI_MODEL=gemini-3.5-flash-lite`, `GCP_PROJECT`,
and `GCP_LOCATION=global`. Authenticate locally with Application Default
Credentials. A `GOOGLE_API_KEY` from Google AI Studio can be used instead of
Vertex credentials. Claude remains supported as an optional provider; see
[CLAUDE_SETUP.md](CLAUDE_SETUP.md).

## How Snowflake is used

Snowflake is a read-only invoice-log backend, selected when `DATA_BACKEND=snowflake`.
The app queries only `DATASENTINEL.OPS.INVOICE_FLATTEN_RUN_LOG`; it does not
receive microphone audio and it does not create or modify Snowflake data.

For each supported invoice job, the assistant reads only the latest row whose status
is `FAILED` and whose `ERROR_DETAILS` value is nonblank. Its error code, SQLSTATE,
and up to 3,000 characters of logged error detail are sent to the configured model
for a constrained explanation after common credentials and personal identifiers are
redacted. Approved remediation checks come from versioned local runbooks rather than
the model. `NO_DATA`, successful rows, and failures without a logged error message
are excluded from assistant answers and evidence. A newer success for the same job
marks the displayed error as resolved historical evidence. If the model is disabled,
unavailable, or returns invalid structured output, the app uses the approved runbook
diagnosis. Separate daily aggregate queries still power the 7-, 30-, and 90-day
visual reports across all run outcomes.

The setup script contains only least-privilege role and `SELECT` grants for the
existing execution-log table.

The complete Snowflake pipeline is also included under [`snowflake/`](snowflake/README.md).
Its numbered scripts provision the GCS storage integration and stage, invoice tables,
logged load and flatten procedures, scheduled tasks, validation queries, and the
read-only role used by this application. Run those scripts only when provisioning or
upgrading the invoice pipeline; the FastAPI service itself remains read-only.

### Connect a Snowflake sandbox

1. Ask the table owner or a grant administrator to run `snowflake/setup.sql`.
2. Grant `DATASENTINEL_READER` to a dedicated service user.
3. Create a local `.env`, fill in the Snowflake and Gemini values, and keep it out of source control.
4. Start the app with the environment file:

```bash
uvicorn app.main:app --reload --env-file .env
```

The header will say `Snowflake live data`, and `/api/health` will return `"backend":"snowflake"`. The app connects with the configured warehouse, database, schema, and read-only role. Passwords belong in the ignored local `.env` or a managed secret store.

## Deploy to Cloud Run

For a complete beginner-friendly walkthrough, including permissions,
troubleshooting, verification, updates, and removal, see
[`docs/GCP_CLOUD_RUN_DEPLOYMENT_GUIDE.md`](docs/GCP_CLOUD_RUN_DEPLOYMENT_GUIDE.md).

```bash
PROJECT=<project> SNOWFLAKE_ACCOUNT=... SNOWFLAKE_USER=... \
SNOWFLAKE_PASSWORD=... ./deploy/cloudrun.sh
```

## Layout
- `app/invoices.py`: invoice errors, resolution checks, and grounded incident reports
- `app/runbooks.py`: versioned approved causes and remediation checks
- `app/observability.py`: request IDs and structured audit events
- `app/reports.py`: invoice execution aggregates and visual-report data
- `app/uploads.py`: validated bulk PDF uploads to the GCS invoice intake path
- `app/store_snowflake.py`: fixed read-only queries against the execution log
- `app/store_local.py`: marker backend for generated local report samples
- `snowflake/setup.sql`: least-privilege access to the existing invoice log
- `snowflake/01_infrastructure.sql`–`09_validation.sql`: full Snowflake invoice pipeline
- `web/`: centralized hub, uploader, assistant, reports, browser mic, and themes

## Scope from the submitted deck

The application is invoice-only. Enterprise SSO and background polling remain outside
this local PoC.

## Verify

```bash
python -m unittest discover -s tests -v
```

## Invoice Operations

The FastAPI app includes invoice error analysis in the same UI as the voice assistant.
Set `DATA_BACKEND=snowflake`, configure the connection, then click **Check invoice
errors** or ask “Show the latest invoice errors” by voice or text. Local use
requires no application token. Use HTTPS and restrict deployed access with Cloud
Run IAM, IAP, or enterprise SSO.

Run `snowflake/setup.sql` once as the log-table owner or a grant administrator if
the app role does not already have read access.

The app reads the latest error-bearing `FAILED` log row for
`TASK_LOAD_INVOICE_JSON` and `TASK_FLATTEN_INVOICES`. It ignores `NO_DATA`, successful
runs, and rows with blank `ERROR_DETAILS` in assistant answers. The app queries the
execution log with fixed read-only SQL and checks whether a later success resolved
each error. The configured model receives redacted, bounded error evidence and must
return a validated cause and confidence; remediation always comes from the matching
approved local runbook. The assistant answer includes the error, resolution state,
likely cause, and first checks. The incident report includes the complete bounded log
text and runbook source.
A failure before the procedure created a log row may appear only in Snowflake Task History.

Each HTTP response includes an `X-Request-ID`. Structured logs record request timing,
selected evidence IDs, runbook IDs, resolution state, and model/fallback source, but
never the question or raw error details. Snowflake queries receive a matching
`datasentinel_voice:<request-id>` query tag.

The existing PDF extraction, load, and flattening schedules run independently of this app.

### Voice input

Choose the speech language, press **Start listening**, speak the complete question,
and press **Stop listening** when finished. The live transcript remains in the input
so it can be reviewed or corrected before pressing **Ask**; speech fragments are never
submitted automatically. Chrome or Edge provides the required browser speech-recognition
API. The UI also shows live listening, Snowflake request, response-time, and connection
states.

### Visual reports

Open **Visual reports** and click **Generate report**, or ask “Analyze invoice runs
for the last 30 days” in the voice assistant. Select 7, 30, or 90 days and filter
the interactive chart by job. Click a day for its values, switch between run
outcomes and average duration, download CSV for the selected job/window, or use
**Print / PDF** to save the report. Metrics are grouped by India Standard Time.
Counts represent procedure log rows, including manual calls. Task failures that
occur before a procedure writes its log are outside those counts.

The live report uses the same Snowflake table grant as invoice status. Local mode
shows clearly labeled sample metrics. Model-based
report analysis receives aggregate counts and durations only. Charts
and the factual summary are computed from the returned metrics.

For Google Cloud-managed Claude setup, see [CLAUDE_SETUP.md](CLAUDE_SETUP.md).
