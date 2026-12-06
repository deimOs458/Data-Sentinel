let reportData = null;
let reportRequest = 0;
let reportRows = [];
const outcomes = [
  ["succeeded", "Succeeded"], ["failed", "Failed"],
  ["no_data", "No data"], ["other", "Other"]
];

function showView(report) {
  $("assistant-view").hidden = report;
  $("report-view").hidden = !report;
  $("show-assistant").setAttribute("aria-pressed", String(!report));
  $("show-report").setAttribute("aria-pressed", String(report));
}

function invoiceReportRequest(question) {
  return /\binvoices?\b/i.test(question) &&
    /\b(analy[sz]e|analysis|reports?|visuali[sz]\w*|charts?|trends?)\b/i.test(question);
}

async function generateReport() {
  showView(true);
  const request = ++reportRequest;
  const days = $("report-days").value;
  const selectedJob = $("report-job").value;
  $("report-status").textContent = "Reading execution metrics…";
  $("report-body").hidden = true;
  $("report-export").disabled = true;
  $("report-print").disabled = true;
  try {
    const response = await fetch("/api/invoices/report?days=" + days);
    const data = await response.json();
    if (request !== reportRequest) return;
    if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Report unavailable.");
    reportData = data;
    $("report-job").replaceChildren(new Option("All jobs", ""),
      ...data.jobs.map(job => new Option(job.label, job.job)));
    $("report-job").value = selectedJob;
    $("report-period").textContent = `${data.start} to ${data.end} · IST · ${data.source === "sample" ? "Sample data" : "Snowflake execution log"}`;
    $("report-status").textContent = "";
    $("report-body").hidden = false;
    $("report-export").disabled = false;
    $("report-print").disabled = false;
    renderReport();
  } catch (error) {
    if (request === reportRequest) $("report-status").textContent = error.message;
  }
}

function renderReport() {
  const data = reportData;
  if (!data || $("report-body").hidden) return;
  const job = $("report-job").value;
  const duration = $("report-metric").value === "duration";
  const keys = ["runs", "succeeded", "failed", "no_data", "other", "timed_runs", "duration_seconds"];
  const empty = () => Object.fromEntries(keys.map(key => [key, 0]));
  const daily = new Map();
  const totals = empty();
  for (const point of data.series) {
    if (job && point.job !== job) continue;
    const day = daily.get(point.day) || {day: point.day, ...empty()};
    for (const key of keys) {
      day[key] += point[key];
      totals[key] += point[key];
    }
    daily.set(point.day, day);
  }
  reportRows = [...daily.values()];
  const average = row => row.timed_runs ? (row.duration_seconds / row.timed_runs).toFixed(2) : null;
  const stats = [
    ["Logged runs", totals.runs], ["Failed runs", totals.failed],
    ["No-data runs", totals.no_data], ["Average runtime", average(totals) === null ? "—" : average(totals) + " s"]
  ];
  $("report-kpis").replaceChildren(...stats.map(([label, value]) => {
    const card = document.createElement("div");
    const caption = document.createElement("span");
    const number = document.createElement("strong");
    caption.textContent = label;
    number.textContent = value;
    card.append(caption, number);
    return card;
  }));

  $("report-chart-title").textContent = duration ? "Daily average runtime (seconds)" : "Daily run outcomes";
  const legend = duration ? [["duration", "Average runtime"]] : outcomes;
  $("report-legend").replaceChildren(...legend.map(([key, label]) => {
    const item = document.createElement("span");
    item.className = "legend-item " + key;
    item.textContent = label;
    return item;
  }));

  const max = Math.max(1, ...reportRows.map(row => duration ? Number(average(row)) : row.runs));
  $("report-detail").textContent = totals.runs
    ? "Select a day to inspect its values." : "No runs logged in the selected window.";
  $("report-chart").replaceChildren(...reportRows.map((row, i) => {
    const bar = document.createElement("button");
    bar.className = "chart-day";
    const values = duration ? [["duration", Number(average(row))]]
      : outcomes.map(([key]) => [key, row[key]]);
    const description = duration
      ? `${row.day} · ${average(row) === null ? "No timing data" : average(row) + " seconds average"}`
      : `${row.day} · ${row.runs} runs · ${row.succeeded} succeeded · ${row.failed} failed · ${row.no_data} no data · ${row.other} other`;
    bar.setAttribute("aria-label", description);
    bar.setAttribute("aria-pressed", "false");
    bar.title = description;
    const track = document.createElement("span");
    track.className = "chart-track";
    for (const [key, value] of values) {
      if (!value) continue;
      const segment = document.createElement("span");
      segment.className = "segment " + key;
      segment.style.height = (value / max * 100) + "%";
      track.append(segment);
    }
    const label = document.createElement("span");
    label.className = "chart-date";
    label.textContent = i % Math.ceil(reportRows.length / 7) === 0 ? row.day.slice(5) : "";
    bar.append(track, label);
    bar.onclick = () => {
      $("report-chart").querySelector('[aria-pressed="true"]')?.setAttribute("aria-pressed", "false");
      bar.setAttribute("aria-pressed", "true");
      $("report-detail").textContent = description;
    };
    return bar;
  }));

  $("report-analysis-title").textContent = data.analysis ? `${data.analysis_provider || "AI"} analysis · all jobs` : "Summary · all jobs";
  $("report-analysis").textContent = data.analysis ? data.summary + " " + data.analysis : data.summary;
  $("report-table-body").replaceChildren(...reportRows.map(row => {
    const tr = document.createElement("tr");
    for (const value of [row.day, row.runs, row.succeeded, row.failed, row.no_data, row.other, average(row) ?? "—"]) {
      const td = document.createElement("td");
      td.textContent = value;
      tr.append(td);
    }
    return tr;
  }));
}

$("show-assistant").onclick = () => showView(false);
$("show-report").onclick = () => showView(true);
$("report-prompt").onclick = generateReport;
$("report-refresh").onclick = generateReport;
$("report-days").onchange = generateReport;
$("report-job").onchange = renderReport;
$("report-metric").onchange = renderReport;
$("report-print").onclick = () => window.print();
$("report-export").onclick = () => {
  const report = reportData;
  const job = $("report-job").value || "ALL_JOBS";
  const rows = ["source,job,day_ist,runs,succeeded,failed,no_data,other,timed_runs,total_duration_seconds"];
  for (const row of reportRows) {
    rows.push([report.source, job, row.day, row.runs, row.succeeded, row.failed,
      row.no_data, row.other, row.timed_runs, row.duration_seconds].join(","));
  }
  const url = URL.createObjectURL(new Blob([rows.join("\r\n")], {type: "text/csv"}));
  const link = document.createElement("a");
  link.href = url;
  link.download = `invoice-operations-${report.source}-${report.end}.csv`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
};
