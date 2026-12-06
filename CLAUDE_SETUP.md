# Run DataSentinel Voice with Claude on Google Cloud

## 1. Enable the Google Cloud-managed model

Select your intended Google Cloud project in Google Cloud Console.
Open **Claude models → Google Cloud managed**, then open the **Claude Sonnet 4.6** model card.
Follow the card's **Enable** or **Get access** flow. An authorized project admin may need
to accept the model terms and enable billing or the required APIs. Your local Google identity
needs Vertex AI invocation permissions in the project (typically **Vertex AI User**).
Your identity also needs permission to use the project for quotas if you set it as the ADC quota project.

- [Claude Sonnet 4.6 model card and supported locations](https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/partner-models/claude/sonnet-4-6)
- [Enable a model from Google Cloud Marketplace](https://docs.cloud.google.com/marketplace/docs/enable-ai-models)

## 2. Install locally

On macOS with Python 3.12 and the Google Cloud CLI installed, unzip the download,
open Terminal in the extracted `datasentinel-voice` folder, and run:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
touch .env
gcloud auth application-default login
gcloud auth application-default set-quota-project <your-gcp-project-id>
```

Application Default Credentials (ADC) are used by the Anthropic Vertex SDK.
Use the Google account with access to the sandbox project. This flow needs no Google API key,
Anthropic API key, or downloaded service-account key.

## 3. Configure and test the model

Open `.env` and update these existing entries. Keep any Snowflake settings you already have.

```dotenv
DATA_BACKEND=snowflake
LLM_PROVIDER=claude_vertex
GCP_PROJECT=your-gcp-project-id
CLAUDE_VERTEX_LOCATION=asia-southeast1
CLAUDE_MODEL=claude-sonnet-4-6
```

The model location is independent of your Snowflake region. Use `global` only if your
project and data-location requirements allow it. Set `LLM_PROVIDER=gemini` to select
the Gemini provider, or `LLM_PROVIDER=off` for deterministic summaries.

```bash
python -m app.llm
python -m uvicorn app.main:app --reload --env-file .env --port 8000
```

The first command calls the configured model and normally prints `Claude responded: READY`.
It uses a short test prompt and exposes the provider error if authentication or model
access fails. Then open [DataSentinel Voice](http://localhost:8000) and ask
**“Analyze invoice runs for the last 7 days.”** Look for **Claude analysis · all jobs**.
Charts still work from sample counts if the model request fails.

## 4. Connect the live execution log

Set `DATA_BACKEND=snowflake` and populate the existing `SNOWFLAKE_*` connection
fields. The connection role requires read access to
`DATASENTINEL.OPS.INVOICE_FLATTEN_RUN_LOG`. Restart Uvicorn and use **Invoice
Operations** directly. No dashboard views or Cortex Search service are required.

For each invoice job, the app selects only its latest `FAILED` row with a nonblank
`ERROR_DETAILS` value. It sends the job name, status, error code, SQLSTATE, and at
most 3,000 characters of redacted `ERROR_DETAILS` to Claude. Claude returns a
validated likely-cause explanation and confidence value constrained by a versioned
local runbook; remediation checks always come from that approved runbook. `NO_DATA`,
successful rows, and failures without a logged error message are excluded. The
runbook diagnosis is used if the model call fails or returns invalid structured data.

For a Cloud Run deployment, use the same Claude environment settings and grant the
Cloud Run runtime service account Vertex AI access. Cloud Run supplies ADC through
that service account. Keep runtime secrets in Secret Manager and restrict ingress access
to the intended users. The local ADC login is for your development machine.

## Troubleshooting

- **Default credentials missing** — Run the ADC login command from the terminal you use to start the app.
- **403** — Check that the chosen project has enabled the model and that the ADC identity can invoke it.
- **404** — Check the publisher model ID and the model's supported location.
- **429** — Check model quota for the chosen location and project.
- **Summary · all jobs** — Gemini or Claude analysis did not return text, or the selected period has no runs.
  Run the model test above and check the app logs.
