const uploadInput = $("pdf-files");
const dropZone = $("drop-zone");
let selectedFiles = [];
let uploadBusy = false;
let uploadConfig = {max_files: 50, max_file_mb: 20};

function formatBytes(bytes) {
  if (!bytes) return "0 B";
  const units = ["B", "KB", "MB", "GB"];
  const index = Math.min(Math.floor(Math.log(bytes) / Math.log(1024)), units.length - 1);
  return `${(bytes / (1024 ** index)).toFixed(index ? 1 : 0)} ${units[index]}`;
}

function fileKey(file) {
  return `${file.name}:${file.size}:${file.lastModified}`;
}

function clientFileIssue(file) {
  if (!file.name.toLowerCase().endsWith(".pdf")) {
    return {
      code: "NOT_PDF_FILE",
      error: "The selected file is not named as a PDF.",
      fix: "Open the original invoice and use Export or Save as PDF, then select the new .pdf file."
    };
  }
  if (file.size === 0) {
    return {
      code: "EMPTY_PDF",
      error: "The PDF is empty and contains no data to read.",
      fix: "Download the invoice again or export it from the source system before retrying."
    };
  }
  if (file.size > uploadConfig.max_file_mb * 1024 * 1024) {
    return {
      code: "PDF_TOO_LARGE",
      error: `The PDF exceeds the ${uploadConfig.max_file_mb} MB upload limit.`,
      fix: "Compress the PDF or split it into smaller invoice PDFs, then upload the smaller files."
    };
  }
  return null;
}

function addFiles(fileList) {
  const known = new Set(selectedFiles.map(fileKey));
  for (const file of fileList) {
    if (selectedFiles.length >= uploadConfig.max_files) break;
    if (!known.has(fileKey(file))) {
      selectedFiles.push(file);
      known.add(fileKey(file));
    }
  }
  renderUploadQueue();
}

function renderUploadQueue() {
  const queue = $("upload-queue");
  $("selected-count").textContent = `${selectedFiles.length} file${selectedFiles.length === 1 ? "" : "s"}`;
  $("selected-size").textContent = formatBytes(selectedFiles.reduce((sum, file) => sum + file.size, 0));
  $("upload-files").disabled = !selectedFiles.length || uploadBusy;
  $("clear-files").disabled = !selectedFiles.length || uploadBusy;

  if (!selectedFiles.length) {
    queue.innerHTML = '<p class="hint">No PDFs selected yet.</p>';
    return;
  }

  queue.replaceChildren(...selectedFiles.map((file, index) => {
    const row = document.createElement("div");
    row.className = "upload-file";
    const icon = document.createElement("span");
    icon.className = "file-icon";
    icon.textContent = "PDF";
    const details = document.createElement("div");
    const name = document.createElement("strong");
    const meta = document.createElement("small");
    const issue = clientFileIssue(file);
    name.textContent = file.name;
    meta.textContent = issue ? `${issue.code} · ${issue.error}` : `${formatBytes(file.size)} · Ready`;
    if (issue) row.classList.add("invalid");
    details.append(name, meta);
    if (issue) {
      const fix = document.createElement("small");
      fix.className = "file-fix";
      fix.textContent = `Fix: ${issue.fix}`;
      details.append(fix);
    }
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "quiet file-remove";
    remove.textContent = "Remove";
    remove.disabled = uploadBusy;
    remove.onclick = () => {
      selectedFiles.splice(index, 1);
      renderUploadQueue();
    };
    row.append(icon, details, remove);
    return row;
  }));
}

function setUploadBusy(value) {
  uploadBusy = value;
  uploadInput.disabled = value;
  dropZone.classList.toggle("busy", value);
  renderUploadQueue();
}

function renderUploadResult(data) {
  const result = $("upload-result");
  const heading = document.createElement("div");
  const partial = data.uploaded > 0 && data.failed > 0;
  heading.className = `upload-result-heading ${data.failed ? (partial ? "no_data" : "failed") : "success"}`;
  const title = document.createElement("h3");
  const summary = document.createElement("p");
  title.textContent = partial
    ? "Batch received with file issues"
    : (data.uploaded ? "Invoice batch received" : "No files were uploaded");
  const rejected = data.rejected ?? data.files.filter(item => item.status === "rejected").length;
  const uploadFailures = data.upload_failures ?? Math.max(0, data.failed - rejected);
  summary.textContent = `${data.uploaded} uploaded · ${rejected} parser rejected · ${uploadFailures} upload failed · Batch ${data.batch_id}`;
  heading.append(title, summary);

  const files = document.createElement("div");
  files.className = "upload-result-files";
  for (const item of data.files) {
    const row = document.createElement("div");
    row.className = `upload-result-file ${item.status}`;
    const top = document.createElement("div");
    top.className = "upload-result-file-top";
    const name = document.createElement("strong");
    const badge = document.createElement("span");
    badge.className = `upload-status-badge ${item.status}`;
    badge.textContent = item.status === "uploaded"
      ? "Parser check passed"
      : (item.status === "rejected" ? "Parser rejected" : "Upload failed");
    const detail = document.createElement("small");
    name.textContent = item.filename;
    top.append(name, badge);

    if (item.status === "uploaded") {
      const pages = item.parser?.pages;
      detail.textContent = `${pages ? `${pages} page${pages === 1 ? "" : "s"} · ` : ""}${item.object || "Queued for document processing"}`;
      row.append(top, detail);
    } else {
      detail.textContent = `${item.code ? `${item.code} · ` : ""}${item.error || "The file could not be processed."}`;
      const guidance = document.createElement("details");
      guidance.className = "parser-guidance";
      guidance.open = true;
      const guidanceTitle = document.createElement("summary");
      guidanceTitle.textContent = "Why it failed and how to fix it";
      const errorBlock = document.createElement("p");
      const errorLabel = document.createElement("strong");
      errorLabel.textContent = "What happened: ";
      errorBlock.append(errorLabel, document.createTextNode(item.error || "The file was rejected."));
      const fixBlock = document.createElement("p");
      const fixLabel = document.createElement("strong");
      fixLabel.textContent = "Recommended fix: ";
      fixBlock.append(fixLabel, document.createTextNode(item.fix || "Create a fresh PDF and retry it."));
      guidance.append(guidanceTitle, errorBlock, fixBlock);
      row.append(top, detail, guidance);
    }
    files.append(row);
  }

  const actions = document.createElement("div");
  actions.className = "upload-result-actions";
  if (data.failed) {
    const retry = document.createElement("button");
    retry.type = "button";
    retry.textContent = "Select corrected PDFs";
    retry.onclick = () => uploadInput.click();
    actions.append(retry);
  }
  if (data.uploaded) {
    const monitor = document.createElement("button");
    monitor.type = "button";
    monitor.className = "primary";
    monitor.textContent = "Check downstream processing errors";
    monitor.onclick = () => ask("Show the latest invoice errors.");
    actions.append(monitor);
  }

  const processingNote = document.createElement("p");
  processingNote.className = "upload-processing-note";
  processingNote.textContent = data.uploaded
    ? "Uploaded files passed the local PDF preflight and are queued for downstream document processing. Use the error assistant if a later pipeline stage rejects a document."
    : "No file was sent to GCS. Apply the recommended fix and upload the corrected PDF again.";
  result.replaceChildren(heading, files, processingNote, actions);
  result.scrollIntoView({behavior: "smooth", block: "nearest"});
}

function uploadSelectedFiles() {
  if (!selectedFiles.length || uploadBusy) return;
  const localRejections = selectedFiles.flatMap(file => {
    const issue = clientFileIssue(file);
    return issue ? [{
      filename: file.name,
      status: "rejected",
      stage: "browser_preflight",
      ...issue
    }] : [];
  });
  if (localRejections.length) {
    renderUploadResult({
      batch_id: "not created",
      destination: uploadConfig.destination,
      uploaded: 0,
      failed: localRejections.length,
      rejected: localRejections.length,
      upload_failures: 0,
      files: localRejections
    });
    return;
  }

  const formData = new FormData();
  for (const file of selectedFiles) formData.append("files", file, file.name);
  const xhr = new XMLHttpRequest();
  const progress = $("upload-progress");
  progress.hidden = false;
  $("upload-result").replaceChildren();
  $("upload-progress-bar").value = 0;
  $("upload-progress-percent").textContent = "0%";
  $("upload-progress-text").textContent = "Checking PDF structure and uploading compatible files…";
  setUploadBusy(true);

  xhr.open("POST", "/api/invoices/upload");
  xhr.timeout = 10 * 60 * 1000;
  xhr.upload.onprogress = event => {
    if (!event.lengthComputable) return;
    const percentage = Math.min(99, Math.round(event.loaded / event.total * 100));
    $("upload-progress-bar").value = percentage;
    $("upload-progress-percent").textContent = `${percentage}%`;
  };
  xhr.onload = () => {
    let data;
    try { data = JSON.parse(xhr.responseText); } catch { data = null; }
    if (xhr.status >= 200 && xhr.status < 300 && data) {
      $("upload-progress-bar").value = 100;
      $("upload-progress-percent").textContent = "100%";
      $("upload-progress-text").textContent = data.failed
        ? "Preflight completed with file issues"
        : "PDF preflight and GCS intake completed";
      renderUploadResult(data);
      selectedFiles = [];
      uploadInput.value = "";
    } else {
      const message = data?.detail || "The upload service rejected the batch. Check server access and retry.";
      $("upload-result").innerHTML = "";
      const error = document.createElement("p");
      error.className = "upload-error";
      error.textContent = message;
      $("upload-result").append(error);
      $("upload-progress-text").textContent = "Upload failed";
    }
    setUploadBusy(false);
  };
  xhr.onerror = () => {
    $("upload-result").innerHTML = '<p class="upload-error">The server connection failed. Check your network and retry.</p>';
    $("upload-progress-text").textContent = "Connection failed";
    setUploadBusy(false);
  };
  xhr.ontimeout = () => {
    $("upload-result").innerHTML = '<p class="upload-error">The batch timed out. Check GCS before retrying to avoid duplicates.</p>';
    $("upload-progress-text").textContent = "Upload timed out";
    setUploadBusy(false);
  };
  xhr.send(formData);
}

async function loadUploadConfiguration() {
  try {
    const response = await fetch("/api/uploads/config", {cache: "no-store"});
    if (!response.ok) throw new Error("Upload configuration unavailable");
    uploadConfig = await response.json();
    $("upload-destination").textContent = uploadConfig.destination;
    $("hub-upload-destination").textContent = uploadConfig.destination;
    $("upload-limits").textContent = `PDF only · up to ${uploadConfig.max_files} files · ${uploadConfig.max_file_mb} MB per file`;
  } catch {
    $("upload-limits").textContent = "PDF upload configuration unavailable";
  }
  renderUploadQueue();
}

uploadInput.onchange = () => addFiles(uploadInput.files);
$("upload-form").onsubmit = event => {
  event.preventDefault();
  uploadSelectedFiles();
};
$("clear-files").onclick = () => {
  selectedFiles = [];
  uploadInput.value = "";
  $("upload-result").replaceChildren();
  $("upload-progress").hidden = true;
  renderUploadQueue();
};

for (const eventName of ["dragenter", "dragover"]) {
  dropZone.addEventListener(eventName, event => {
    event.preventDefault();
    if (!uploadBusy) dropZone.classList.add("dragging");
  });
}
for (const eventName of ["dragleave", "drop"]) {
  dropZone.addEventListener(eventName, event => {
    event.preventDefault();
    dropZone.classList.remove("dragging");
  });
}
dropZone.addEventListener("drop", event => {
  if (!uploadBusy) addFiles(event.dataTransfer.files);
});
dropZone.addEventListener("keydown", event => {
  if ((event.key === "Enter" || event.key === " ") && !uploadBusy) {
    event.preventDefault();
    uploadInput.click();
  }
});

loadUploadConfiguration();
