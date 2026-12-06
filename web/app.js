const $ = id => document.getElementById(id);

let activeAsk = null;
let askSequence = 0;
let busy = false;
let recognition = null;
let listening = false;
let speechSupported = false;
let transcriptBeforeListening = "";
let finalTranscript = "";
let interimTranscript = "";
let discardRecognition = false;
let speechError = "";

const workspacePaths = {
  home: "/",
  upload: "/upload",
  assistant: "/assistant",
  reports: "/reports"
};

function workspaceFromPath() {
  const path = window.location.pathname.replace(/\/$/, "") || "/";
  return Object.entries(workspacePaths).find(([, value]) => value === path)?.[0] || "home";
}

function showWorkspace(view, updateUrl = false) {
  const selected = Object.hasOwn(workspacePaths, view) ? view : "home";
  const views = {
    home: $("hub-view"),
    upload: $("upload-view"),
    assistant: $("assistant-view"),
    reports: $("report-view")
  };
  for (const [name, element] of Object.entries(views)) element.hidden = name !== selected;
  for (const name of Object.keys(views)) {
    const link = $("show-" + (name === "reports" ? "report" : name));
    link?.setAttribute("aria-pressed", String(name === selected));
    if (name === selected) link?.setAttribute("aria-current", "page");
    else link?.removeAttribute("aria-current");
  }
  if (updateUrl && window.location.pathname !== workspacePaths[selected]) {
    history.pushState({view: selected}, "", workspacePaths[selected]);
  }
  const titles = {
    home: "DataSentinel Operations Hub",
    upload: "Invoice Upload · DataSentinel",
    assistant: "Operations Assistant · DataSentinel",
    reports: "Visual Reports · DataSentinel"
  };
  document.title = titles[selected];
  window.scrollTo({top: 0, behavior: "smooth"});
}

function applyTheme(theme, persist = false) {
  const selected = theme === "light" ? "light" : "dark";
  const dark = selected === "dark";
  document.documentElement.dataset.theme = selected;
  $("theme-icon").textContent = dark ? "☀" : "☾";
  $("theme-label").textContent = dark ? "Light mode" : "Dark mode";
  $("theme-toggle").setAttribute("aria-label", dark ? "Switch to light mode" : "Switch to dark mode");
  $("theme-toggle").setAttribute("aria-pressed", String(dark));
  $("theme-color").setAttribute("content", dark ? "#081321" : "#f4f7fb");
  if (persist) {
    try { localStorage.setItem("datasentinel-theme", selected); } catch { /* Storage is optional. */ }
  }
}

function setAssistantState(text, state = "ready") {
  $("assistant-status").className = "assistant-status " + state;
  $("assistant-status-text").textContent = text;
}

function setBusy(value) {
  busy = value;
  $("ask-button").disabled = value;
  $("q").disabled = value;
  $("invoice-status").disabled = value;
  $("invoice-prompt").disabled = value;
  $("mic").disabled = value || !speechSupported;
  $("speech-language").disabled = value || listening;
}

async function refreshHealth() {
  const source = $("source");
  try {
    const healthResponse = await fetch("/api/health", {cache: "no-store"});
    if (!healthResponse.ok) throw new Error("Health check failed");
    const health = await healthResponse.json();
    source.textContent = health.backend === "snowflake" ? "Snowflake live data" : "Local sample data";
    source.className = "source" + (health.backend === "snowflake" ? " live" : "");
    source.title = "Connected · checked " + new Date().toLocaleTimeString();
  } catch {
    source.textContent = navigator.onLine ? "Service unavailable" : "Browser offline";
    source.className = "source offline";
    source.title = "The application health check failed";
  }
}

async function init() {
  await refreshHealth();
  window.setInterval(refreshHealth, 30000);
}

function add(cls, text) {
  const p = document.createElement("p");
  p.className = cls;
  p.textContent = text;
  $("log").querySelector(".hint")?.remove();
  $("log").append(p);
  p.scrollIntoView({block: "end", behavior: "smooth"});
  return p;
}

function showEvidence(items) {
  const box = $("evidence");
  if (!items.length) {
    box.innerHTML = '<p class="hint">No evidence was used for this answer.</p>';
    return;
  }
  box.replaceChildren(...items.map(e => {
    const c = document.createElement("div");
    c.className = `card ${e.state}`;
    c.innerHTML = "<b></b><span></span><small></small>";
    c.querySelector("b").textContent = e.title;
    c.querySelector("span").textContent = e.detail;
    c.querySelector("small").textContent = e.source ? `Source ${e.source}` : e.kind;
    return c;
  }));
}

function normalizeSpeech(text) {
  return text
    .replace(/\bsnow\s+flake\b/gi, "Snowflake")
    .replace(/\bdata\s+sentinel\b/gi, "DataSentinel")
    .replace(/\bin\s+voice\b/gi, "invoice")
    .replace(/\bno\s+data\b/gi, "NO_DATA")
    .replace(/\bsequel\s+state\b/gi, "SQLSTATE")
    .replace(/\bg\s*c\s*s\b/gi, "GCS")
    .replace(/\s+/g, " ")
    .trim();
}

function readAnswer(text) {
  if (!$("speak").checked || !("speechSynthesis" in window)) return;
  speechSynthesis.cancel();
  const utterance = new SpeechSynthesisUtterance(text);
  utterance.lang = $("speech-language").value;
  const language = utterance.lang.toLowerCase();
  const voice = speechSynthesis.getVoices().find(item => item.lang.toLowerCase() === language);
  if (voice) utterance.voice = voice;
  speechSynthesis.speak(utterance);
}

async function ask(rawText) {
  const text = normalizeSpeech(rawText);
  if (!text || busy) return;
  if (invoiceReportRequest(text)) {
    setAssistantState("Opening the live report…", "working");
    const period = text.match(/\b(7|30|90)\s+days?\b/i);
    if (period) $("report-days").value = period[1];
    await generateReport();
    setAssistantState("Report ready", "ready");
    return;
  }

  showWorkspace("assistant", true);
  add("you", text);
  const pending = add("bot thinking", "Checking the live invoice log");
  $("evidence").innerHTML = '<p class="hint">Refreshing evidence…</p>';
  showInvoiceIncidents([]);
  setBusy(true);
  setAssistantState("Reading Snowflake and analyzing the error…", "working");
  const started = performance.now();
  const request = ++askSequence;
  const controller = new AbortController();
  activeAsk?.abort();
  activeAsk = controller;

  try {
    const response = await fetch("/api/ask", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({question: text}),
      signal: controller.signal
    });
    const data = await response.json();
    if (request !== askSequence) return;
    pending.classList.remove("thinking");
    if (!response.ok) {
      pending.textContent = typeof data.detail === "string" ? data.detail : "The request failed.";
      showEvidence([]);
      setAssistantState("The request could not be completed", "error");
      return;
    }
    pending.textContent = data.answer;
    showEvidence(data.evidence || []);
    showInvoiceIncidents(data.invoice_incidents || []);
    const seconds = ((performance.now() - started) / 1000).toFixed(1);
    setAssistantState(`Live result updated in ${seconds} seconds`, "ready");
    readAnswer(data.answer);
  } catch (error) {
    if (error.name === "AbortError") return;
    pending.classList.remove("thinking");
    pending.textContent = "The service didn’t respond. Check that the server is running, then ask again.";
    showEvidence([]);
    showInvoiceIncidents([]);
    setAssistantState("Connection error", "error");
    refreshHealth();
  } finally {
    if (request === askSequence) {
      activeAsk = null;
      setBusy(false);
      $("q").focus();
    }
  }
}

function showInvoiceIncidents(incidents) {
  $("invoice-incidents").replaceChildren(...incidents.map(incident => {
    const panel = document.createElement("details");
    panel.className = "invoice-report";
    const title = document.createElement("summary");
    title.textContent = incident.job + " incident report";
    const text = document.createElement("pre");
    text.textContent = incident.report;
    const download = document.createElement("button");
    download.type = "button";
    download.textContent = "Download report";
    download.onclick = () => {
      const url = URL.createObjectURL(new Blob([incident.report], {type: "text/markdown"}));
      const link = document.createElement("a");
      link.href = url;
      link.download = "invoice-incident.md";
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    };
    panel.append(title, text, download);
    return panel;
  }));
}

function resetRecognitionUi() {
  listening = false;
  $("mic").setAttribute("aria-pressed", "false");
  $("mic").textContent = "Start listening";
  $("q").classList.remove("transcribing");
  $("speech-language").disabled = busy;
}

function cancelRecognition() {
  if (!listening || !recognition) return;
  discardRecognition = true;
  recognition.abort();
  resetRecognitionUi();
}

function startRecognition() {
  if (!recognition || busy) return;
  if ("speechSynthesis" in window) speechSynthesis.cancel();
  transcriptBeforeListening = $("q").value.trim();
  finalTranscript = "";
  interimTranscript = "";
  discardRecognition = false;
  speechError = "";
  recognition.lang = $("speech-language").value;
  try {
    recognition.start();
  } catch {
    $("speech-status").textContent = "The microphone is already active. Press Stop listening before restarting.";
  }
}

const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
if (!SpeechRecognition) {
  $("mic").disabled = true;
  $("mic").title = "Speech input isn’t supported in this browser. Use Chrome or Edge, or type.";
  $("speech-status").textContent = "Speech recognition is unavailable in this browser. Use Chrome or Edge, or type your question.";
} else {
  speechSupported = true;
  recognition = new SpeechRecognition();
  recognition.continuous = true;
  recognition.interimResults = true;
  recognition.maxAlternatives = 3;
  setBusy(false);

  recognition.onstart = () => {
    listening = true;
    $("mic").setAttribute("aria-pressed", "true");
    $("mic").textContent = "Stop listening";
    $("q").classList.add("transcribing");
    $("speech-language").disabled = true;
    $("speech-status").textContent = "Listening live… speak the full question, then press Stop listening.";
    setAssistantState("Listening…", "listening");
  };

  recognition.onresult = event => {
    interimTranscript = "";
    for (let i = event.resultIndex; i < event.results.length; i += 1) {
      const transcript = event.results[i][0].transcript;
      if (event.results[i].isFinal) finalTranscript += " " + transcript;
      else interimTranscript += " " + transcript;
    }
    $("q").value = normalizeSpeech(
      [transcriptBeforeListening, finalTranscript, interimTranscript].filter(Boolean).join(" ")
    );
    $("speech-status").textContent = "Live transcript updating… press Stop listening when finished.";
  };

  recognition.onerror = event => {
    const messages = {
      "not-allowed": "Microphone access was blocked. Allow microphone access in the browser, then retry.",
      "service-not-allowed": "Browser speech recognition is blocked for this page.",
      "audio-capture": "No working microphone was found.",
      "no-speech": "No speech was detected. Move closer to the microphone and try again.",
      "network": "The browser speech service could not connect. Check your network and retry."
    };
    if (event.error === "aborted" && discardRecognition) return;
    speechError = messages[event.error] || `Speech recognition stopped (${event.error}).`;
    $("speech-status").textContent = speechError;
    setAssistantState("Microphone needs attention", "error");
  };

  recognition.onend = () => {
    if (!discardRecognition) {
      $("q").value = normalizeSpeech(
        [transcriptBeforeListening, finalTranscript, interimTranscript].filter(Boolean).join(" ")
      );
    }
    resetRecognitionUi();
    if (!speechError && !discardRecognition) {
      if ($("q").value.trim()) {
        $("speech-status").textContent = "Transcript ready. Review or edit it, then press Ask.";
        setAssistantState("Voice transcript ready for review", "ready");
        $("q").focus();
      } else {
        $("speech-status").textContent = "Nothing was captured. Press Start listening and try again.";
        setAssistantState("Ready for voice or text", "ready");
      }
    }
  };

  $("mic").onclick = () => {
    if (listening) recognition.stop();
    else startRecognition();
  };
}

$("invoice-status").onclick = () => ask("Show the latest invoice errors.");
$("invoice-prompt").onclick = () => ask("Show the latest invoice errors.");
$("theme-toggle").onclick = () => {
  const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  applyTheme(next, true);
};
$("form").onsubmit = event => {
  event.preventDefault();
  const text = $("q").value;
  cancelRecognition();
  $("q").value = "";
  ask(text);
};
$("clear-chat").onclick = () => {
  cancelRecognition();
  activeAsk?.abort();
  activeAsk = null;
  askSequence += 1;
  setBusy(false);
  if ("speechSynthesis" in window) speechSynthesis.cancel();
  $("q").value = "";
  $("log").innerHTML = '<p class="hint">Try “Show the latest invoice errors.”</p>';
  $("evidence").innerHTML = '<p class="hint">Failed execution-log records with error messages appear here.</p>';
  showInvoiceIncidents([]);
  $("speech-status").textContent = "Press Start listening, speak naturally, then review the transcript before asking.";
  setAssistantState("Ready for voice or text", "ready");
  $("q").focus();
};

window.addEventListener("online", refreshHealth);
window.addEventListener("offline", refreshHealth);
window.addEventListener("popstate", () => showWorkspace(workspaceFromPath()));
document.querySelectorAll("[data-view]").forEach(link => {
  link.addEventListener("click", event => {
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    showWorkspace(link.dataset.view, true);
  });
});
applyTheme(document.documentElement.dataset.theme);
showWorkspace(workspaceFromPath());
init().catch(() => refreshHealth());
