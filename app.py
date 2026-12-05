
import os
import uuid
from datetime import datetime, timezone

import streamlit as st
from google.cloud import storage
from google.api_core.exceptions import GoogleAPIError


# --------------------------------------------------
# 1. APPLICATION CONFIGURATION
# --------------------------------------------------

st.set_page_config(
    page_title="Invoice PDF Uploader",
    page_icon="📄",
    layout="wide"
)

st.title("📄 Bulk Invoice PDF Uploader")

st.caption(
    "Upload multiple invoice PDFs directly to Google Cloud Storage."
)

# Upload restrictions
MAX_FILE_SIZE = 10 * 1024 * 1024  # 10 MB
MAX_FILES = 10

# Default GCS configuration
DEFAULT_BUCKET = os.getenv("GCS_BUCKET_NAME", "")
DEFAULT_PREFIX = "invoices/incoming"


# --------------------------------------------------
# 2. GOOGLE CLOUD STORAGE CLIENT
# --------------------------------------------------

@st.cache_resource
def get_client():
    """
    Uses Application Default Credentials.
    On Cloud Run, this uses the attached service account.
    """
    return storage.Client()


# --------------------------------------------------
# 3. SIDEBAR CONFIGURATION
# --------------------------------------------------

with st.sidebar:

    st.header("GCS Configuration")

    bucket_name = st.text_input(
        "Google Cloud Storage bucket",
        value=DEFAULT_BUCKET,
        placeholder="sandbox-datasentinel-raw"
    ).strip()

    prefix = st.text_input(
        "Destination folder",
        value=DEFAULT_PREFIX,
        help="Example: invoices/incoming"
    ).strip("/")

    st.divider()

    st.subheader("Upload restrictions")

    st.write("Maximum files per batch: **10**")
    st.write("Maximum file size: **10 MB per PDF**")

    st.write("Filename: **Automatically generated UUID**")

    st.write("Overwrite: **Disabled**")


# --------------------------------------------------
# 4. APPLICATION INFORMATION
# --------------------------------------------------

st.info(
    """
    **Upload Instructions**

    1. Select multiple invoice PDF files.
    2. Review the selected files.
    3. Click Upload PDFs.
    4. Your invoices will be stored in Google Cloud Storage.

    Every uploaded PDF receives a unique filename.
    """
)


# --------------------------------------------------
# 5. FILE UPLOADER
# --------------------------------------------------

uploads = st.file_uploader(
    "Choose invoice PDF files",
    type=["pdf"],
    accept_multiple_files=True,
    help="Maximum 10 PDF files, 10 MB each."
)


# --------------------------------------------------
# 6. FILE VALIDATION
# --------------------------------------------------

def validate_files(files):

    errors = []

    if len(files) > MAX_FILES:
        errors.append(
            f"Maximum {MAX_FILES} files are allowed per batch."
        )

    for file in files:

        if file.size == 0:
            errors.append(
                f"{file.name}: Empty file."
            )
            continue

        if file.size > MAX_FILE_SIZE:
            errors.append(
                f"{file.name}: File exceeds 10 MB."
            )
            continue

        # Validate actual PDF signature
        file.seek(0)
        signature = file.read(5)
        file.seek(0)

        if signature != b"%PDF-":
            errors.append(
                f"{file.name}: Invalid PDF file."
            )

    return errors


# --------------------------------------------------
# 7. UPLOAD PROCESS
# --------------------------------------------------

if uploads:

    total_bytes = sum(file.size for file in uploads)

    col1, col2, col3 = st.columns(3)

    col1.metric(
        "Selected PDFs",
        len(uploads)
    )

    col2.metric(
        "Total size",
        f"{total_bytes / (1024 * 1024):.2f} MB"
    )

    col3.metric(
        "Destination",
        f"{bucket_name or '—'}/{prefix or '—'}"
    )

    # Review uploaded files
    with st.expander("Review selected files"):

        for file in uploads:

            st.write(
                f"📄 {file.name} — "
                f"{file.size / 1024:.2f} KB"
            )

    # Validate before uploading
    validation_errors = validate_files(uploads)

    if validation_errors:

        st.error("Please correct the following issues:")

        for error in validation_errors:
            st.warning(error)

    else:

        if not bucket_name:

            st.warning(
                "Please configure your Google Cloud Storage bucket."
            )

        else:

            if st.button(
                "🚀 Upload PDFs to Google Cloud Storage",
                type="primary",
                use_container_width=True
            ):

                try:

                    client = get_client()

                    bucket = client.bucket(bucket_name)

                    progress = st.progress(
                        0,
                        text="Preparing uploads..."
                    )

                    status = st.empty()

                    results = []
                    errors = []

                    total_files = len(uploads)

                    # Process each PDF
                    for index, uploaded_file in enumerate(
                        uploads,
                        start=1
                    ):

                        try:

                            # Sanitize original filename
                            original_name = os.path.basename(
                                uploaded_file.name
                            )

                            safe_name = (
                                original_name
                                .replace("\\", "_")
                                .replace("/", "_")
                            )

                            # Generate unique object name
                            unique_id = uuid.uuid4().hex

                            timestamp = datetime.now(
                                timezone.utc
                            ).strftime("%Y%m%d")

                            new_filename = (
                                f"{timestamp}_{unique_id}_{safe_name}"
                            )

                            object_name = (
                                f"{prefix}/{new_filename}"
                                if prefix
                                else new_filename
                            )

                            # Upload to GCS
                            blob = bucket.blob(object_name)

                            uploaded_file.seek(0)

                            blob.upload_from_file(
                                uploaded_file,
                                rewind=True,
                                content_type="application/pdf",
                                checksum="auto"
                            )

                            results.append({
                                "original": original_name,
                                "object": object_name
                            })

                        except (
                            GoogleAPIError,
                            OSError,
                            ValueError
                        ) as exc:

                            errors.append({
                                "filename": uploaded_file.name,
                                "reason": str(exc)
                            })

                        except Exception as exc:

                            errors.append({
                                "filename": uploaded_file.name,
                                "reason": str(exc)
                            })

                        # Update progress
                        progress.progress(
                            index / total_files,
                            text=(
                                f"Processed {index} "
                                f"of {total_files} files"
                            )
                        )

                        status.write(
                            f"Processing: {uploaded_file.name}"
                        )

                    # --------------------------------------------------
                    # 8. UPLOAD SUMMARY
                    # --------------------------------------------------

                    st.divider()

                    st.subheader("Upload Summary")

                    success_count = len(results)
                    error_count = len(errors)

                    c1, c2, c3 = st.columns(3)

                    c1.metric(
                        "Successfully uploaded",
                        success_count
                    )

                    c2.metric(
                        "Failed uploads",
                        error_count
                    )

                    c3.metric(
                        "Total processed",
                        total_files
                    )

                    if success_count:

                        st.success(
                            f"{success_count} PDF(s) uploaded successfully!"
                        )

                        st.subheader("Uploaded Objects")

                        for item in results:

                            st.write(
                                f"📄 {item['original']}"
                            )

                            st.code(
                                f"gs://{bucket_name}/"
                                f"{item['object']}",
                                language=None
                            )

                    if error_count:

                        st.warning(
                            f"{error_count} file(s) could not be uploaded."
                        )

                        st.subheader("Failed Uploads")

                        for item in errors:

                            st.error(
                                f"{item['filename']}: "
                                f"{item['reason']}"
                            )

                    if not error_count:

                        st.balloons()

                except Exception as exc:

                    st.error(
                        "Could not connect to Google Cloud Storage."
                    )

                    st.exception(exc)


# --------------------------------------------------
# 9. GOOGLE CLOUD IAM INFORMATION
# --------------------------------------------------

st.divider()

with st.expander("Google Cloud IAM Requirements"):

    st.markdown(
        """
        The service account used by this application requires:

        **Role: Storage Object Creator**

        IAM role:

        `roles/storage.objectCreator`

        This permission allows the application to:

        - Upload new objects.
        - Create objects in the specified destination.

        It does not allow users to read, delete or overwrite
        existing objects.

        **Authentication:**

        For Google Cloud Run, attach the dedicated service
        account as the runtime identity.

        Do not expose service account JSON credentials
        through the public application.

        Keep your GCS bucket private.
        """
    )

st.caption(
    "Invoice Upload Portal | Google Cloud Storage"
)
