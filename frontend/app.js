let selectedMode = "record";
let currentSessionId = null;

function getApiKey() {
  return localStorage.getItem("meetmaker_api_key") || "";
}

async function apiFetch(path, options = {}) {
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

function showToast(message) {
  const toast = document.getElementById("toast");
  toast.textContent = message;
  toast.classList.remove("hidden");
  setTimeout(() => toast.classList.add("hidden"), 3000);
}

function openModal({ title, message, showInput = false, initialValue = "", confirmText = "Confirm" }) {
  return new Promise((resolve) => {
    const backdrop = document.getElementById("modalBackdrop");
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

    backdrop.classList.remove("hidden");

    const cleanup = (result) => {
      backdrop.classList.add("hidden");
      cancelBtn.onclick = null;
      confirmBtn.onclick = null;
      resolve(result);
    };

    cancelBtn.onclick = () => cleanup(null);
    confirmBtn.onclick = () => cleanup(showInput ? inputEl.value : true);
  });
}

function badgeClass(status) {
  if (status === "COMPLETED") return "badge-completed";
  if (["JOINING", "WAITING", "RECORDING", "FINALIZING"].includes(status)) return "badge-active";
  if (["QUEUED", "PROCESSING"].includes(status)) return "badge-queued";
  return "badge-failed";
}

function switchView(viewName) {
  document.getElementById("dashboardView").classList.toggle("hidden", viewName !== "dashboard");
  document.getElementById("detailView").classList.toggle("hidden", viewName !== "detail");
  document.getElementById("rulesView").classList.toggle("hidden", viewName !== "rules");
}

async function checkHealth() {
  try {
    const data = await apiFetch("/health");
    const dot = document.getElementById("healthDot");
    dot.classList.toggle("ok", data.status === "ok");
  } catch (_) {
    document.getElementById("healthDot").classList.remove("ok");
  }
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

async function loadMeetings() {
  const listEl = document.getElementById("meetingsList");
  try {
    const meetings = await apiFetch("/api/meetings");
    if (!meetings.length) {
      listEl.innerHTML = '<p class="empty-state">No meetings yet.</p>';
      return;
    }
    listEl.innerHTML = "";
    meetings.forEach((m) => {
      const item = document.createElement("div");
      item.className = "meeting-item";
      const mins = m.duration_seconds ? `${Math.max(1, Math.round(m.duration_seconds / 60))} min` : m.mode;
      item.innerHTML = `
        <div>
          <strong>${escapeHtml(m.title)}</strong>
          <div class="meeting-meta">${escapeHtml(m.provider)} · ${escapeHtml(mins)}</div>
        </div>
        <span class="badge ${badgeClass(m.status)}">${escapeHtml(m.status)}</span>
      `;
      item.onclick = () => openMeetingDetail(m.id);
      listEl.appendChild(item);
    });
  } catch (err) {
    listEl.innerHTML = `<p class="empty-state">${escapeHtml(err.message)}</p>`;
  }
}

async function openMeetingDetail(sessionId) {
  currentSessionId = sessionId;
  switchView("detail");
  const card = document.getElementById("detailCard");
  card.innerHTML = "<p class='empty-state'>Loading...</p>";

  try {
    const [meeting, report] = await Promise.all([
      apiFetch(`/api/meetings/${sessionId}`),
      apiFetch(`/api/transcripts/${sessionId}`),
    ]);

    const isActive = ["CREATED", "JOINING", "WAITING", "RECORDING", "FINALIZING"].includes(meeting.status);
    let actionsHtml = "";
    if (isActive) {
      actionsHtml += `<button class="danger-btn" id="stopMeetingBtn" type="button">Stop Meeting</button>`;
    } else {
      actionsHtml += `<button class="danger-btn" id="deleteMeetingBtn" type="button">Delete</button>`;
    }

    const summaryHtml = report.summary
      ? `
        <div class="detail-block">
          <strong>Summary</strong>
          <pre>${escapeHtml(report.summary.summary_text)}</pre>
        </div>
        <div class="detail-block">
          <strong>Action Items</strong>
          <pre>${escapeHtml((report.summary.action_items || []).join("\n") || "None")}</pre>
        </div>
        <div class="detail-block">
          <strong>Deadlines</strong>
          <pre>${escapeHtml((report.summary.deadlines || []).join("\n") || "None")}</pre>
        </div>
      `
      : `<div class="detail-block"><em>Summary not ready yet (${escapeHtml(meeting.status)}).</em></div>`;

    const transcriptHtml = report.transcript
      ? `
        <div class="detail-block">
          <strong>Transcript (${escapeHtml(report.transcript.language)})</strong>
          <pre>${escapeHtml(report.transcript.cleaned_text || report.transcript.raw_text)}</pre>
        </div>
      `
      : "";

    card.innerHTML = `
      <div class="section-header">
        <div>
          <h2 style="margin:0">${escapeHtml(meeting.title)}</h2>
          <div class="meeting-meta">${escapeHtml(meeting.provider)} · ${escapeHtml(meeting.profile)}</div>
        </div>
        <span class="badge ${badgeClass(meeting.status)}">${escapeHtml(meeting.status)}</span>
      </div>
      <div style="margin-top:12px; display:flex; gap:8px;">${actionsHtml}</div>
      ${meeting.error_message ? `<div class="detail-block"><strong>Error:</strong> ${escapeHtml(meeting.error_message)}</div>` : ""}
      ${summaryHtml}
      ${transcriptHtml}
    `;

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
    card.innerHTML = `<p class="empty-state">${escapeHtml(err.message)}</p>`;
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
    loadMeetings();
  } catch (err) {
    await openModal({ title: "Could Not Start Meeting", message: err.message, confirmText: "OK" });
  }
});

document.getElementById("refreshBtn").addEventListener("click", loadMeetings);
document.getElementById("backToDashBtn").addEventListener("click", () => {
  switchView("dashboard");
  loadMeetings();
});
document.getElementById("backFromRulesBtn").addEventListener("click", () => switchView("dashboard"));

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

document.getElementById("rulesBtn").addEventListener("click", async () => {
  switchView("rules");
  const select = document.getElementById("rulesProfileSelect");
  if (select.value) {
    const data = await apiFetch(`/api/rules/profiles/${select.value}`);
    document.getElementById("rulesYamlEditor").value = data.yaml_content;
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
