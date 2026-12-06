# Deploy DataSentinel Voice to Google Cloud Run

This guide explains, in simple language, how DataSentinel Voice was placed on Google Cloud so it keeps working when the development laptop is turned off.

The deployed application uses:

- **Cloud Run** to run the website and Python application.
- **Cloud Build** to turn the source code into a container.
- **Artifact Registry** to store the built container.
- **Secret Manager** to store the Snowflake password.
- **A dedicated service account** to give the application limited access to Gemini, Secret Manager, and the invoice-upload bucket.
- **Google Cloud Storage** for uploaded invoice PDFs.
- **Snowflake** as the read-only invoice-log database.

The current live service is:

<https://datasentinel-voice-mimgqrm3ba-as.a.run.app>

## 1. Understand what happens during deployment

Cloud Run copies the required source files from the laptop, builds the Docker container in Google Cloud, and starts that container on a Google-managed server.

After deployment, the laptop is no longer involved. Closing Terminal, disconnecting Wi-Fi, or shutting down the laptop will not stop the hosted application.

This deployment scales down to zero running instances while nobody is using it. The first request after an idle period can therefore take a few seconds longer. Cloud Run starts the application again automatically.

## 2. Things needed before starting

You need:

1. A Google Cloud account.
2. A Google Cloud project with billing enabled.
3. Permission to create Cloud Run services, service accounts, IAM permissions, builds, repositories, and secrets.
4. The Google Cloud CLI named `gcloud` installed on the computer.
5. The DataSentinel source-code folder.
6. A Snowflake account name, username, and password for the read-only role.
7. An existing GCS bucket for invoice uploads.

This deployment used:

```text
Google Cloud project: datasentinel-sandbox
Cloud Run region:     asia-southeast1
Upload bucket:        sandbox-datasentinel-raw
Upload folder:        invoices/incoming
Cloud Run service:    datasentinel-voice
```

Do not put a Snowflake password, API key, or Google service-account JSON file in GitHub.

### Install the Google Cloud CLI if it is missing

Check whether it is already installed:

```bash
gcloud --version
```

If Terminal says `command not found` and Homebrew is installed, run:

```bash
brew install --cask google-cloud-sdk
```

Close and reopen Terminal, then run `gcloud --version` again. Google also provides
[installation instructions for every operating system](https://cloud.google.com/sdk/docs/install).

## 3. Open Terminal in the project folder

On macOS, open Terminal and move into the project folder:

```bash
cd "/Users/jitsaha/Desktop/datasentinel-voice 2"
```

Confirm that the important files are present:

```bash
ls Dockerfile requirements.txt app/main.py
```

If all three names are displayed, the folder is correct.

## 4. Sign in to Google Cloud

Run:

```bash
gcloud auth login
```

A browser window will open. Sign in using the Google account that owns or manages the GCP project.

Set the correct project and basic deployment values:

```bash
export PROJECT=datasentinel-sandbox
export REGION=asia-southeast1
export SERVICE=datasentinel-voice
export RUNTIME_SA_NAME=datasentinel-cloud-run
export RUNTIME_SA="${RUNTIME_SA_NAME}@${PROJECT}.iam.gserviceaccount.com"

gcloud config set project "$PROJECT"
```

Check the active account and project:

```bash
gcloud auth list --filter=status:ACTIVE
gcloud config get-value project
```

The project command should print `datasentinel-sandbox`.

## 5. Confirm that billing is enabled

Run:

```bash
gcloud billing projects describe "$PROJECT"
```

Look for:

```text
billingEnabled: true
```

Cloud Run can have a free usage allowance, but Cloud Run, Cloud Build, Artifact Registry, networking, storage, Snowflake, and Gemini can still create charges. Set a Google Cloud budget alert if cost control is important.

## 6. Enable the required Google Cloud services

Google Cloud services are disabled by default in some projects. Enable the services needed by this application:

```bash
gcloud services enable \
  run.googleapis.com \
  cloudbuild.googleapis.com \
  artifactregistry.googleapis.com \
  secretmanager.googleapis.com \
  aiplatform.googleapis.com \
  storage.googleapis.com \
  --project="$PROJECT"
```

This may take one or two minutes.

## 7. Check the invoice-upload bucket

Confirm that the bucket exists:

```bash
gcloud storage buckets describe gs://sandbox-datasentinel-raw
```

This deployment uses the bucket in `ASIA-SOUTHEAST1`, the same region used for Cloud Run.

## 8. Store the Snowflake password safely

The password must not be written directly into the deployment command or committed to GitHub. Secret Manager stores it securely.

First, check whether the secret already exists:

```bash
gcloud secrets describe snowflake-password --project="$PROJECT"
```

If Google Cloud says the secret was not found, enter the password without displaying it on screen:

```bash
read -s SNOWFLAKE_PASSWORD
```

Press Enter after typing the password. Then create the secret:

```bash
printf '%s' "$SNOWFLAKE_PASSWORD" | gcloud secrets create snowflake-password \
  --project="$PROJECT" \
  --replication-policy=automatic \
  --data-file=-
```

If the secret already exists and the password needs to be replaced, add a new secret version instead:

```bash
read -s SNOWFLAKE_PASSWORD

printf '%s' "$SNOWFLAKE_PASSWORD" | gcloud secrets versions add snowflake-password \
  --project="$PROJECT" \
  --data-file=-
```

Remove the password from the Terminal variable when finished:

```bash
unset SNOWFLAKE_PASSWORD
```

## 9. Create a dedicated identity for the application

A service account is the identity used by the application inside Google Cloud. A dedicated account is safer than giving the application the owner's permissions.

Check whether it already exists:

```bash
gcloud iam service-accounts describe "$RUNTIME_SA" --project="$PROJECT"
```

If it does not exist, create it:

```bash
gcloud iam service-accounts create "$RUNTIME_SA_NAME" \
  --project="$PROJECT" \
  --display-name="DataSentinel Cloud Run" \
  --description="Runtime identity for the DataSentinel web application"
```

No service-account JSON key is needed. Cloud Run receives this identity directly from Google Cloud.

## 10. Give the application only the permissions it needs

Allow it to call Gemini through Vertex AI:

```bash
gcloud projects add-iam-policy-binding "$PROJECT" \
  --member="serviceAccount:$RUNTIME_SA" \
  --role="roles/aiplatform.user" \
  --condition=None
```

Allow it to read only the Snowflake password secret:

```bash
gcloud secrets add-iam-policy-binding snowflake-password \
  --project="$PROJECT" \
  --member="serviceAccount:$RUNTIME_SA" \
  --role="roles/secretmanager.secretAccessor"
```

Allow it to create new objects in the invoice bucket:

```bash
gcloud storage buckets add-iam-policy-binding gs://sandbox-datasentinel-raw \
  --member="serviceAccount:$RUNTIME_SA" \
  --role="roles/storage.objectCreator"
```

`Storage Object Creator` lets the application upload new files. It does not give the application permission to list, read, overwrite, or delete existing bucket objects.

## 11. Make sure local secrets will not be uploaded

The project includes `.gcloudignore` and `.dockerignore`. They use an allowlist, meaning only the files needed by the web application can enter the cloud build.

Display the exact files that `gcloud` intends to upload:

```bash
gcloud meta list-files-for-upload | sort
```

The list should contain only:

- `.gcloudignore`
- `Dockerfile`
- `requirements.txt`
- Python files under `app/`
- Website files under `web/`

Stop if the list contains `.env`, a JSON credential file, `.venv`, `tmp`, uploaded PDFs, or another file containing a password or key.

## 12. Deploy the public Cloud Run service

Replace `<SNOWFLAKE_ACCOUNT>` and `<SNOWFLAKE_USER>` with the real non-password connection values.

Run this as one command:

```bash
gcloud run deploy "$SERVICE" \
  --project="$PROJECT" \
  --region="$REGION" \
  --source=. \
  --service-account="$RUNTIME_SA" \
  --allow-unauthenticated \
  --execution-environment=gen2 \
  --port=8080 \
  --cpu=1 \
  --memory=512Mi \
  --min=0 \
  --max=2 \
  --concurrency=40 \
  --timeout=300 \
  --set-secrets=SNOWFLAKE_PASSWORD=snowflake-password:latest \
  --set-env-vars=DATA_BACKEND=snowflake,LLM_PROVIDER=gemini,GEMINI_MODEL=gemini-3.5-flash-lite,GCP_PROJECT=datasentinel-sandbox,GCP_LOCATION=global,GCS_UPLOAD_BUCKET=sandbox-datasentinel-raw,GCS_UPLOAD_PREFIX=invoices/incoming,SNOWFLAKE_ACCOUNT=<SNOWFLAKE_ACCOUNT>,SNOWFLAKE_USER=<SNOWFLAKE_USER>,SNOWFLAKE_WAREHOUSE=DATASENTINEL_WH,SNOWFLAKE_DATABASE=DATASENTINEL,SNOWFLAKE_SCHEMA=OPS,SNOWFLAKE_ROLE=DATASENTINEL_READER \
  --quiet
```

What the important options mean:

- `--source=.` sends the sanitized application source to Cloud Build.
- `--allow-unauthenticated` makes the website public.
- `--service-account` attaches the restricted runtime identity.
- `--min=0` stops idle instances to reduce cost.
- `--max=2` prevents unlimited instance growth.
- `--set-secrets` reads the Snowflake password from Secret Manager.
- `--set-env-vars` supplies non-password configuration.

The first build normally takes a few minutes. A successful result ends with a service URL.

## 13. Fix first-build permission errors if they appear

In this GCP project, the first source deployment created the build bucket and Artifact Registry repository but the project's build identity could not read or push to them. If the deployment succeeds, skip this section.

If the error mentions `storage.objects.get`, calculate the build identity and grant read-only access to the generated source bucket:

```bash
export PROJECT_NUMBER="$(gcloud projects describe "$PROJECT" --format='value(projectNumber)')"
export BUILD_SA="${PROJECT_NUMBER}-compute@developer.gserviceaccount.com"

gcloud storage buckets add-iam-policy-binding \
  "gs://run-sources-${PROJECT}-${REGION}" \
  --member="serviceAccount:$BUILD_SA" \
  --role="roles/storage.objectViewer"
```

If the Docker build succeeds but pushing the image fails, grant writer access only to the generated repository:

```bash
gcloud artifacts repositories add-iam-policy-binding cloud-run-source-deploy \
  --project="$PROJECT" \
  --location="$REGION" \
  --member="serviceAccount:$BUILD_SA" \
  --role="roles/artifactregistry.writer"
```

Allow the build identity to write diagnostic logs:

```bash
gcloud projects add-iam-policy-binding "$PROJECT" \
  --member="serviceAccount:$BUILD_SA" \
  --role="roles/logging.logWriter" \
  --condition=None
```

Run the deployment command from Step 12 again.

## 14. Find the permanent website link

Run:

```bash
export SERVICE_URL="$(gcloud run services describe "$SERVICE" \
  --project="$PROJECT" \
  --region="$REGION" \
  --format='value(status.url)')"

echo "$SERVICE_URL"
```

For the current deployment, the result is:

```text
https://datasentinel-voice-mimgqrm3ba-as.a.run.app
```

This link continues to work when the laptop is off.

## 15. Verify that the application is healthy

Check the health endpoint:

```bash
curl "$SERVICE_URL/api/health"
```

Expected result:

```json
{"ok":true,"backend":"snowflake","data_mode":"live"}
```

Check the configured upload destination:

```bash
curl "$SERVICE_URL/api/uploads/config"
```

The destination should be:

```text
gs://sandbox-datasentinel-raw/invoices/incoming/
```

Open these pages in a browser:

- Main workspace: `$SERVICE_URL/`
- Invoice upload: `$SERVICE_URL/upload`
- Voice assistant: `$SERVICE_URL/assistant`
- Visual reports: `$SERVICE_URL/reports`

Do not use real invoice records merely as a test unless you are authorized to expose and process those records.

## 16. Check logs when something goes wrong

Show recent errors:

```bash
gcloud logging read \
  'resource.type="cloud_run_revision" AND resource.labels.service_name="datasentinel-voice" AND severity>=ERROR' \
  --project="$PROJECT" \
  --freshness=30m \
  --limit=20
```

Show recent Cloud Run revisions:

```bash
gcloud run revisions list \
  --service="$SERVICE" \
  --project="$PROJECT" \
  --region="$REGION"
```

## 17. Deploy a future code update

After changing and testing the code:

1. Return to the project folder in Terminal.
2. Run `gcloud meta list-files-for-upload | sort` again.
3. Confirm that no secret files are listed.
4. Run the same `gcloud run deploy` command from Step 12.

Cloud Run creates a new revision and moves traffic to it only after the revision starts successfully.

## 18. Make the public deployment safer

This deployment is public because `--allow-unauthenticated` was used. Anyone who obtains the URL can open the interface and attempt to use its features.

For production use, add one of these controls:

- Application login with secure sessions.
- Identity-Aware Proxy.
- Cloud Run IAM authentication for named users.
- Enterprise SSO.
- Upload rate limits and file-scanning controls.

The runtime service account is already restricted, but application-level authentication is still important for a public production system.

## 19. Stop or remove the hosted application

To remove the Cloud Run service and stop it from serving traffic:

```bash
gcloud run services delete "$SERVICE" \
  --project="$PROJECT" \
  --region="$REGION"
```

Google Cloud asks for confirmation before deletion. Deleting Cloud Run does not automatically delete the upload bucket, uploaded invoices, Snowflake data, secrets, or container images.

## Quick deployment checklist

- [ ] Correct Google account is signed in.
- [ ] `datasentinel-sandbox` is the active project.
- [ ] Billing is enabled.
- [ ] Required APIs are enabled.
- [ ] Upload bucket exists.
- [ ] Snowflake password is in Secret Manager.
- [ ] Dedicated runtime service account exists.
- [ ] Runtime permissions are limited to the required resources.
- [ ] Upload manifest does not contain `.env` or credential files.
- [ ] Cloud Run deploy command completes successfully.
- [ ] `/api/health` reports Snowflake live mode.
- [ ] Upload destination points to the correct GCS folder.
- [ ] Public-access risk and cloud costs are understood.

## Official Google documentation

- [Deploy containers to Cloud Run](https://cloud.google.com/run/docs/deploying)
- [Configure Cloud Run service identities](https://cloud.google.com/run/docs/securing/service-identity)
- [Use Secret Manager with Cloud Run](https://cloud.google.com/run/docs/configuring/services/secrets)
- [Cloud Run pricing](https://cloud.google.com/run/pricing)
