# Bulk Invoice PDF Uploader (Streamlit + Google Cloud Storage)

## Features
- Select and upload multiple invoice PDFs in one batch.
- Save files under a configurable GCS object prefix (folder-like path).
- Option to keep original names or add a content-derived prefix.
- Duplicate protection by default; optional overwrite.
- Upload progress and per-file success/error reporting.

## 1. Prerequisites
- Python 3.9+
- A Google Cloud project and an existing Cloud Storage bucket.
- An identity with permission to create objects in the bucket. `roles/storage.objectCreator`
  is sufficient for write-only uploads. The duplicate check/overwrite options may require
  object read permissions such as `roles/storage.objectViewer` and object update permissions.

## 2. Configure authentication

### Local development (recommended: Application Default Credentials)
Install and initialize the Google Cloud CLI, then run:

```bash
gcloud auth application-default login
```

Alternatively, set `GOOGLE_APPLICATION_CREDENTIALS` to the path of a service-account
JSON key. Do not commit that key to Git or include it in the app package.

Set the bucket name:

```bash
# macOS/Linux
export GCS_BUCKET_NAME="your-bucket-name"

# PowerShell
$env:GCS_BUCKET_NAME="your-bucket-name"
```

## 3. Install and run

```bash
python -m venv .venv
# Windows: .venv\\Scripts\\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
streamlit run app.py
```

Open the local URL printed by Streamlit. Enter the bucket name in the sidebar and
choose a destination prefix such as `invoices/2026/December`.

## 4. GCS object layout

GCS does not create real folders; it stores object names with prefixes. For example:

`gs://your-bucket-name/invoices/2026/December/invoice-001.pdf`

## Production considerations
- Deploy Streamlit on a trusted server (Cloud Run is a common option).
- Prefer a workload identity / attached service account over long-lived JSON keys.
- Set upload-size limits and authentication for the Streamlit app.
- For very large batches/files, consider a resumable/background upload workflow and
  avoid keeping the entire batch in Streamlit memory.
- Validate invoice PDFs and consider malware scanning before downstream processing.
