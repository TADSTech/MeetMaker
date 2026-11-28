let selectedMode = "record";
let activeFilter = "all";
let currentSessionId = null;
let cachedMeetings = [];

const IS_DEMO_MODE =
  new URLSearchParams(window.location.search).get("demo") === "1" ||
  window.location.protocol === "file:";

const DEMO_PROFILES = [
  { profile: "general-meeting", description: "Default passive recording" },
  { profile: "online-class", description: "Lectures with test/CA alerts" },
  { profile: "seminar", description: "Seminars and key takeaways" },
];

const DEMO_MEETINGS = [
  {
    id: "demo-1",
    title: "Entrepreneurship Seminar",
    provider: "google_meet",
    mode: "record",
    profile: "seminar",
    status: "COMPLETED",
    duration_seconds: 3360,
    error_message: null,
  },
  {
    id: "demo-2",
    title: "Mathematics Lecture",
    provider: "zoom",
    mode: "record",
    profile: "online-class",
    status: "QUEUED",
    duration_seconds: 2700,
    error_message: null,
  },
];

const DEMO_REPORTS = {
  "demo-1": {
    summary: {
      summary_text:
        "- Discussed customer discovery interviews and MVP validation.\n- Guest speaker emphasized shipping a record-first workflow before adding real-time complexity.",
      action_items: [
        "Submit 3 customer interview notes before next session",
        "Review lean canvas draft with team",
      ],
      deadlines: ["Pitch deck draft due Friday at 5:00 PM"],
    },
    transcript: {
      language: "en",
      cleaned_text:
        "[00:12] Welcome everyone to the Entrepreneurship Seminar.\n[01:45] Important announcement: pitch deck drafts are due Friday at 5:00 PM.",
    },
  },
  "demo-2": { summary: null, transcript: null },
};

function getApiKey() {
  return localStorage.getItem("meetmaker_api_key") || "";
}

async function apiFetch(path, options = {}) {
  if (IS_DEMO_MODE) {
    return handleDemoFetch(path, options);
  }
  const headers = new Headers(options.headers || {});
  const key = getApiKey();
  if (key) {
    headers.set("X-API-Key", key);
  }
  if (options.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const res = await fetch(path, { ...options, headers });
  if (!res.ok) {
    let detail = `Request failed (${res.status})`;
    try {
      const data = await res.json();
      if (data.detail) detail = data.detail;
    } catch (_) {}
    throw new Error(detail);
  }
  if (res.status === 204) return null;
  return res.json();
}

function handleDemoFetch(path, options = {}) {
  const method = (options.method || "GET").toUpperCase();
  if (path === "/health") return { status: "ok", active_meetings: 0 };
  if (path === "/api/rules/profiles") return DEMO_PROFILES;
  if (path.startsWith("/api/rules/profiles/")) {
    const name = path.split("/").pop();
    return {
      profile: { profile: name },
      yaml_content: `profile: ${name}\nmode: record\ntriggers:\n  - phrase: "test"\n    severity: critical\n    notification: true\n`,
    };
  }
  if (path === "/api/meetings" && method === "GET") return DEMO_MEETINGS;
  if (path === "/api/meetings" && method === "POST") {
    const body = JSON.parse(options.body || "{}");
    const created = {
      id: `demo-${Date.now()}`,
      title: body.title || "Untitled Meeting",
      provider: body.meeting_url?.includes("zoom") ? "zoom" : "google_meet",
      mode: body.mode || "record",
      profile: body.profile || "general-meeting",
      status: "RECORDING",
      duration_seconds: null,
      error_message: null,
    };
    DEMO_MEETINGS.unshift(created);
    return created;
  }
  if (path.startsWith("/api/meetings/") && method === "GET") {
    const id = path.split("/").pop();
    return DEMO_MEETINGS.find((m) => m.id === id) || DEMO_MEETINGS[0];
  }
  if (path.startsWith("/api/meetings/") && method === "DELETE") {
    const id = path.split("/").pop();
    const idx = DEMO_MEETINGS.findIndex((m) => m.id === id);
    if (idx !== -1) DEMO_MEETINGS.splice(idx, 1);
    return null;
  }
  if (path.startsWith("/api/transcripts/")) {
    const id = path.split("/").pop();
    return DEMO_REPORTS[id] || { summary: null, transcript: null };
  }
  return {};
}

function showToast(message) {
  const toast = document.getElementById("toast");
  toast.textContent = message;
  toast.classList.remove("hidden");
  setTimeout(() => toast.classList.add("hidden"), 3000);
}

function openModal({ title, message, showInput = false, initialValue = "", confirmText = "Confirm" }) {
  return new Promise((resolve) => {
    const dialog = document.getElementById("modalDialog");
    const titleEl = document.getElementById("modalTitle");
    const msgEl = document.getElementById("modalMessage");
    const inputWrap = document.getElementById("modalInputWrap");
    const inputEl = document.getElementById("modalInput");
    const cancelBtn = document.getElementById("modalCancelBtn");
    const confirmBtn = document.getElementById("modalConfirmBtn");

    titleEl.textContent = title;
    msgEl.textContent = message;
    confirmBtn.textContent = confirmText;

    if (showInput) {
      inputWrap.classList.remove("hidden");
      inputEl.value = initialValue;
    } else {
      inputWrap.classList.add("hidden");
    }

    const cleanup = (result) => {
      cancelBtn.onclick = null;
      confirmBtn.onclick = null;
      dialog.oncancel = null;
      if (dialog.open) dialog.close();
      resolve(result);
    };

    cancelBtn.onclick = () => cleanup(null);
    confirmBtn.onclick = () => cleanup(showInput ? inputEl.value : true);
    dialog.oncancel = () => cleanup(null);
    dialog.showModal();
  });
}

function statusClass(status) {
  if (status === "COMPLETED") return "status-completed";
  if (["JOINING", "WAITING", "RECORDING", "FINALIZING"].includes(status)) return "status-active";
  if (["QUEUED", "PROCESSING"].includes(status)) return "status-queued";
  return "status-failed";
}

function statusLabel(status) {
  if (status === "COMPLETED") return "Completed";
  if (status === "QUEUED") return "Queued";
  if (status === "PROCESSING") return "Processing";
  if (status === "RECORDING") return "Recording";
  return status.charAt(0) + status.slice(1).toLowerCase().replace("_", " ");
}

const SESSION_PHOTOS = [
  "/assets/seminar.jpg",
  "/assets/lecture.jpg",
];

function formatProvider(provider) {
  return provider === "zoom" ? "Zoom" : "Google Meet";
}

function switchView(viewName) {
  document.getElementById("dashboardView").classList.toggle("hidden", viewName !== "dashboard");
  document.getElementById("captureView").classList.toggle("hidden", viewName !== "capture");
  document.getElementById("detailView").classList.toggle("hidden", viewName !== "detail");
  document.getElementById("rulesView").classList.toggle("hidden", viewName !== "rules");

  document.querySelectorAll(".nav-item[data-nav]").forEach((btn) => {
    const navTarget = btn.dataset.nav;
    const isActive = navTarget === viewName || (viewName === "detail" && navTarget === "dashboard");
    btn.classList.toggle("active", isActive);
  });
}

async function checkHealth() {
  try {
    await apiFetch("/health");
  } catch (_) {}
}

async function loadProfiles() {
  try {
    const profiles = await apiFetch("/api/rules/profiles");
    const select = document.getElementById("meetingProfile");
    const rulesSelect = document.getElementById("rulesProfileSelect");
    select.innerHTML = "";
    rulesSelect.innerHTML = "";
    profiles.forEach((p) => {
      const opt1 = document.createElement("option");
      opt1.value = p.profile;
      opt1.textContent = p.profile;
      select.appendChild(opt1);

      const opt2 = document.createElement("option");
      opt2.value = p.profile;
      opt2.textContent = p.profile;
      rulesSelect.appendChild(opt2);
    });
  } catch (_) {}
}

function renderMeetingsList() {
  const listEl = document.getElementById("meetingsList");
  const filtered = cachedMeetings.filter((m) => {
    if (activeFilter === "all") return true;
    if (activeFilter === "ACTIVE") {
      return ["CREATED", "JOINING", "WAITING", "RECORDING", "FINALIZING"].includes(m.status);
    }
    if (activeFilter === "QUEUED") {
      return ["QUEUED", "PROCESSING"].includes(m.status);
    }
    return m.status === activeFilter;
  });

  if (!filtered.length) {
    listEl.innerHTML = '<p class="empty-state">No sessions match this filter.</p>';
    return;
  }

  listEl.innerHTML = "";
  filtered.forEach((m, idx) => {
    const card = document.createElement("article");
    card.className = "trail-card";
    const mins = m.duration_seconds ? `${Math.max(1, Math.round(m.duration_seconds / 60))} min` : "Live";
    const photoUrl = SESSION_PHOTOS[idx % SESSION_PHOTOS.length];
    card.innerHTML = `
      <div class="trail-banner">
        <img class="trail-photo" src="${photoUrl}" alt="${escapeHtml(m.title)}" loading="lazy" />
      </div>
      <div class="trail-body">
        <div class="trail-title-row">
          <h3 class="trail-title">${escapeHtml(m.title)}</h3>
          <span class="status-text ${statusClass(m.status)}">${escapeHtml(statusLabel(m.status))}</span>
        </div>
        <div class="trail-meta">
          <span>${escapeHtml(formatProvider(m.provider))}</span>
          <span>&middot;</span>
          <span>${escapeHtml(mins)}</span>
          <span>&middot;</span>
          <span>${escapeHtml(m.profile)}</span>
        </div>
      </div>
    `;
    card.onclick = () => openMeetingDetail(m.id);
    listEl.appendChild(card);
  });
}

async function loadMeetings() {
  const listEl = document.getElementById("meetingsList");
  try {
    cachedMeetings = await apiFetch("/api/meetings");
    renderMeetingsList();
  } catch (err) {
    listEl.innerHTML = `<p class="empty-state">${escapeHtml(err.message)}</p>`;
  }
}

async function openMeetingDetail(sessionId) {
  currentSessionId = sessionId;
  switchView("detail");
  const card = document.getElementById("detailCard");
  card.innerHTML = '<div class="card"><p class="empty-state">Loading session...</p></div>';

  try {
    const [meeting, report] = await Promise.all([
      apiFetch(`/api/meetings/${sessionId}`),
      apiFetch(`/api/transcripts/${sessionId}`),
    ]);

    const isActive = ["CREATED", "JOINING", "WAITING", "RECORDING", "FINALIZING"].includes(meeting.status);
    const mins = meeting.duration_seconds ? `${Math.max(1, Math.round(meeting.duration_seconds / 60))} min` : "In progress";

    const summaryBody = report.summary
      ? `
        <div class="detail-subhead">Overview</div>
        <pre>${escapeHtml(report.summary.summary_text)}</pre>
      `
      : `<p class="muted-copy">Summary not ready yet (${escapeHtml(meeting.status)}).</p>`;

    const actionsBody = report.summary
      ? `
        <div class="detail-subhead">Action Items</div>
        <pre>${escapeHtml((report.summary.action_items || []).join("\n") || "None recorded")}</pre>
        <div class="detail-subhead">Deadlines</div>
        <pre>${escapeHtml((report.summary.deadlines || []).join("\n") || "None recorded")}</pre>
      `
      : `<p class="muted-copy">Action items will appear after processing.</p>`;

    const transcriptBody = report.transcript
      ? `
        <div class="detail-subhead">Transcript (${escapeHtml(report.transcript.language)})</div>
        <pre>${escapeHtml(report.transcript.cleaned_text || report.transcript.raw_text)}</pre>
      `
      : `<p class="muted-copy">Transcript not generated yet.</p>`;

    card.innerHTML = `
      <div class="card">
        <div class="section-header">
          <h2 class="section-title">${escapeHtml(meeting.title)}</h2>
          <span class="status-text ${statusClass(meeting.status)}">${escapeHtml(statusLabel(meeting.status))}</span>
        </div>
        <div class="stats-strip">
          <div class="stat-cell"><small>Duration</small><strong>${escapeHtml(mins)}</strong></div>
          <div class="stat-cell"><small>Provider</small><strong>${escapeHtml(formatProvider(meeting.provider))}</strong></div>
          <div class="stat-cell"><small>Profile</small><strong>${escapeHtml(meeting.profile)}</strong></div>
        </div>
        <div class="detail-tabs">
          <button type="button" class="detail-tab active" data-tab="summary">Summary</button>
          <button type="button" class="detail-tab" data-tab="actions">Actions</button>
          <button type="button" class="detail-tab" data-tab="transcript">Transcript</button>
        </div>
        <div id="tabSummary" class="detail-content">${summaryBody}</div>
        <div id="tabActions" class="detail-content hidden">${actionsBody}</div>
        <div id="tabTranscript" class="detail-content hidden">${transcriptBody}</div>
        ${meeting.error_message ? `<div class="detail-subhead">Error</div><pre>${escapeHtml(meeting.error_message)}</pre>` : ""}
        <div class="detail-actions">
          ${isActive ? '<button class="danger-btn" id="stopMeetingBtn" type="button">Stop &amp; Finalize</button>' : '<button class="danger-btn" id="deleteMeetingBtn" type="button">Delete Session</button>'}
        </div>
      </div>
    `;

    card.querySelectorAll(".detail-tab").forEach((tab) => {
      tab.addEventListener("click", () => {
        card.querySelectorAll(".detail-tab").forEach((t) => t.classList.remove("active"));
        tab.classList.add("active");
        const target = tab.dataset.tab;
        document.getElementById("tabSummary").classList.toggle("hidden", target !== "summary");
        document.getElementById("tabActions").classList.toggle("hidden", target !== "actions");
        document.getElementById("tabTranscript").classList.toggle("hidden", target !== "transcript");
      });
    });

    const stopBtn = document.getElementById("stopMeetingBtn");
    if (stopBtn) {
      stopBtn.onclick = async () => {
        const ok = await openModal({ title: "Stop Meeting", message: "Leave and finalize this recording now?" });
        if (!ok) return;
        await apiFetch(`/api/meetings/${sessionId}/stop`, { method: "POST" });
        showToast("Stopping meeting...");
        openMeetingDetail(sessionId);
      };
    }

    const delBtn = document.getElementById("deleteMeetingBtn");
    if (delBtn) {
      delBtn.onclick = async () => {
        const ok = await openModal({ title: "Delete Session", message: "Delete this meeting and its recording?" });
        if (!ok) return;
        await apiFetch(`/api/meetings/${sessionId}`, { method: "DELETE" });
        showToast("Session deleted");
        switchView("dashboard");
        loadMeetings();
      };
    }
  } catch (err) {
    card.innerHTML = `<div class="card"><p class="empty-state">${escapeHtml(err.message)}</p></div>`;
  }
}

function escapeHtml(str) {
  return String(str || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

document.querySelectorAll(".mode-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".mode-btn").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    selectedMode = btn.dataset.mode;
  });
});

document.querySelectorAll(".chip[data-filter]").forEach((chip) => {
  chip.addEventListener("click", () => {
    document.querySelectorAll(".chip[data-filter]").forEach((c) => c.classList.remove("active"));
    chip.classList.add("active");
    activeFilter = chip.dataset.filter;
    renderMeetingsList();
  });
});

document.getElementById("openCaptureBarBtn").addEventListener("click", () => {
  switchView("capture");
  document.getElementById("meetingUrl").focus();
});

document.querySelectorAll(".nav-item[data-nav]").forEach((btn) => {
  btn.addEventListener("click", async () => {
    const target = btn.dataset.nav;
    switchView(target);
    if (target === "rules") {
      const select = document.getElementById("rulesProfileSelect");
      if (select.value) {
        const data = await apiFetch(`/api/rules/profiles/${select.value}`);
        document.getElementById("rulesYamlEditor").value = data.yaml_content;
      }
    }
  });
});

document.getElementById("newMeetingForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const meetingUrl = document.getElementById("meetingUrl").value.trim();
  const title = document.getElementById("meetingTitle").value.trim() || "Untitled Meeting";
  const profile = document.getElementById("meetingProfile").value;
  try {
    await apiFetch("/api/meetings", {
      method: "POST",
      body: JSON.stringify({
        meeting_url: meetingUrl,
        title,
        mode: selectedMode,
        profile,
      }),
    });
    document.getElementById("meetingUrl").value = "";
    document.getElementById("meetingTitle").value = "";
    showToast("Meeting session started");
    switchView("dashboard");
    loadMeetings();
  } catch (err) {
    await openModal({ title: "Could Not Start Meeting", message: err.message, confirmText: "OK" });
  }
});

document.getElementById("backToDashBtn").addEventListener("click", () => {
  switchView("dashboard");
  loadMeetings();
});

document.getElementById("settingsBtn").addEventListener("click", async () => {
  const val = await openModal({
    title: "API Settings",
    message: "Set MeetMaker API key if authentication is enabled on the server.",
    showInput: true,
    initialValue: getApiKey(),
    confirmText: "Save",
  });
  if (val !== null) {
    localStorage.setItem("meetmaker_api_key", val.trim());
    showToast("Settings saved");
    loadMeetings();
  }
});

document.getElementById("rulesProfileSelect").addEventListener("change", async (e) => {
  const data = await apiFetch(`/api/rules/profiles/${e.target.value}`);
  document.getElementById("rulesYamlEditor").value = data.yaml_content;
});

document.getElementById("saveRulesBtn").addEventListener("click", async () => {
  const profile = document.getElementById("rulesProfileSelect").value;
  const yaml_content = document.getElementById("rulesYamlEditor").value;
  try {
    await apiFetch(`/api/rules/profiles/${profile}`, {
      method: "PUT",
      body: JSON.stringify({ yaml_content }),
    });
    showToast("Profile updated");
  } catch (err) {
    await openModal({ title: "Invalid YAML", message: err.message, confirmText: "OK" });
  }
});

if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("/sw.js").catch(() => {});
}

checkHealth();
loadProfiles();
loadMeetings();
setInterval(loadMeetings, 10000);
