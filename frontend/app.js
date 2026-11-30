let selectedMode = "record";
let activeFilter = "all";
let currentSessionId = null;
let cachedMeetings = [];
let unlockedApiKey = null;
let failedPinAttempts = 0;
let pinLockedUntil = 0;
const thumbUrlCache = new Map();
const audioUrlCache = new Map();

const ENC_STORAGE_KEY = "meetmaker_enc_key";
const BIO_ENC_KEY = "meetmaker_bio_enc";
const BIO_CRED_KEY = "meetmaker_webauthn_id";
localStorage.removeItem("meetmaker_api_key");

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

function toBase64(bytes) {
  return btoa(String.fromCharCode(...new Uint8Array(bytes)));
}

function fromBase64(b64) {
  const bin = atob(b64);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  return bytes;
}

async function deriveAesKey(pin, salt) {
  const enc = new TextEncoder();
  const keyMaterial = await window.crypto.subtle.importKey(
    "raw",
    enc.encode(pin),
    "PBKDF2",
    false,
    ["deriveKey"]
  );
  return window.crypto.subtle.deriveKey(
    { name: "PBKDF2", salt, iterations: 100000, hash: "SHA-256" },
    keyMaterial,
    { name: "AES-GCM", length: 256 },
    false,
    ["encrypt", "decrypt"]
  );
}

async function encryptAndStoreApiKey(apiKey, pin) {
  if (!window.crypto?.subtle) {
    throw new Error("Web Crypto requires HTTPS or localhost to encrypt keys on-device.");
  }
  const salt = window.crypto.getRandomValues(new Uint8Array(16));
  const iv = window.crypto.getRandomValues(new Uint8Array(12));
  const aesKey = await deriveAesKey(pin, salt);
  const cipher = await window.crypto.subtle.encrypt(
    { name: "AES-GCM", iv },
    aesKey,
    new TextEncoder().encode(apiKey)
  );
  localStorage.setItem(
    ENC_STORAGE_KEY,
    JSON.stringify({ salt: toBase64(salt), iv: toBase64(iv), ct: toBase64(cipher) })
  );
  unlockedApiKey = apiKey;
}

async function decryptStoredApiKey(pin) {
  const raw = localStorage.getItem(ENC_STORAGE_KEY);
  if (!raw) return null;
  const { salt, iv, ct } = JSON.parse(raw);
  const aesKey = await deriveAesKey(pin, fromBase64(salt));
  const plainBuf = await window.crypto.subtle.decrypt(
    { name: "AES-GCM", iv: fromBase64(iv) },
    aesKey,
    fromBase64(ct)
  );
  unlockedApiKey = new TextDecoder().decode(plainBuf);
  return unlockedApiKey;
}

function getApiKey() {
  return unlockedApiKey || "";
}

function openKeyDb() {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open("meetmaker_vault", 1);
    req.onupgradeneeded = () => {
      req.result.createObjectStore("keys");
    };
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

async function idbSet(key, value) {
  const db = await openKeyDb();
  return new Promise((resolve, reject) => {
    const tx = db.transaction("keys", "readwrite");
    tx.objectStore("keys").put(value, key);
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
  });
}

async function idbGet(key) {
  const db = await openKeyDb();
  return new Promise((resolve, reject) => {
    const tx = db.transaction("keys", "readonly");
    const req = tx.objectStore("keys").get(key);
    req.onsuccess = () => resolve(req.result || null);
    req.onerror = () => reject(req.error);
  });
}

async function idbClear() {
  try {
    const db = await openKeyDb();
    await new Promise((resolve) => {
      const tx = db.transaction("keys", "readwrite");
      tx.objectStore("keys").clear();
      tx.oncomplete = () => resolve();
      tx.onerror = () => resolve();
    });
  } catch (_) {}
}

function isBiometricsSupported() {
  return Boolean(window.PublicKeyCredential && window.crypto?.subtle && window.indexedDB);
}

async function enrollBiometrics(apiKey) {
  if (!isBiometricsSupported()) {
    throw new Error("Biometrics (WebAuthn) requires HTTPS and a supported device.");
  }
  const challenge = window.crypto.getRandomValues(new Uint8Array(32));
  const userId = window.crypto.getRandomValues(new Uint8Array(16));
  const cred = await navigator.credentials.create({
    publicKey: {
      challenge,
      rp: { name: "MeetMaker", id: window.location.hostname },
      user: { id: userId, name: "meetmaker-owner", displayName: "MeetMaker Owner" },
      pubKeyCredParams: [
        { type: "public-key", alg: -7 },
        { type: "public-key", alg: -257 },
      ],
      authenticatorSelection: {
        authenticatorAttachment: "platform",
        userVerification: "required",
      },
      timeout: 60000,
    },
  });
  if (!cred) throw new Error("Biometric enrollment cancelled.");

  // Store a non-extractable AES-GCM CryptoKey in IndexedDB
  const wrapKey = await window.crypto.subtle.generateKey(
    { name: "AES-GCM", length: 256 },
    false,
    ["encrypt", "decrypt"]
  );
  const iv = window.crypto.getRandomValues(new Uint8Array(12));
  const ct = await window.crypto.subtle.encrypt(
    { name: "AES-GCM", iv },
    wrapKey,
    new TextEncoder().encode(apiKey)
  );
  await idbSet("bio_wrap_key", wrapKey);
  localStorage.setItem(BIO_CRED_KEY, toBase64(cred.rawId));
  localStorage.setItem(BIO_ENC_KEY, JSON.stringify({ iv: toBase64(iv), ct: toBase64(ct) }));
}

async function unlockWithBiometrics() {
  const credIdB64 = localStorage.getItem(BIO_CRED_KEY);
  const encRaw = localStorage.getItem(BIO_ENC_KEY);
  if (!credIdB64 || !encRaw) throw new Error("Biometrics not enrolled.");
  const wrapKey = await idbGet("bio_wrap_key");
  if (!wrapKey) throw new Error("Device key missing; unlock with PIN.");

  const challenge = window.crypto.getRandomValues(new Uint8Array(32));
  const assertion = await navigator.credentials.get({
    publicKey: {
      challenge,
      allowCredentials: [{ id: fromBase64(credIdB64), type: "public-key" }],
      userVerification: "required",
      timeout: 60000,
    },
  });
  if (!assertion) throw new Error("Biometric verification failed.");

  const { iv, ct } = JSON.parse(encRaw);
  const plainBuf = await window.crypto.subtle.decrypt(
    { name: "AES-GCM", iv: fromBase64(iv) },
    wrapKey,
    fromBase64(ct)
  );
  unlockedApiKey = new TextDecoder().decode(plainBuf);
  return unlockedApiKey;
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

function openModal({
  title,
  message,
  showInput = false,
  showKeyField = true,
  showPinField = false,
  showBioOpt = false,
  showBioUnlock = false,
  confirmText = "Confirm",
  secondaryText = "",
}) {
  return new Promise((resolve) => {
    const dialog = document.getElementById("modalDialog");
    const titleEl = document.getElementById("modalTitle");
    const msgEl = document.getElementById("modalMessage");
    const inputWrap = document.getElementById("modalInputWrap");
    const inputEl = document.getElementById("modalInput");
    const pinEl = document.getElementById("modalPinInput");
    const bioOptWrap = document.getElementById("modalBioOptWrap");
    const bioOptEl = document.getElementById("modalBioOpt");
    const bioBtn = document.getElementById("modalBiometricBtn");
    const secondaryBtn = document.getElementById("modalSecondaryBtn");
    const cancelBtn = document.getElementById("modalCancelBtn");
    const confirmBtn = document.getElementById("modalConfirmBtn");

    titleEl.textContent = title;
    msgEl.textContent = message;
    confirmBtn.textContent = confirmText;

    if (showInput) {
      inputWrap.classList.remove("hidden");
      inputEl.classList.toggle("hidden", !showKeyField);
      pinEl.classList.toggle("hidden", !showPinField);
      bioOptWrap.classList.toggle("hidden", !showBioOpt);
      // Never pre-fill or expose stored/unlocked API keys in the DOM
      inputEl.value = "";
      pinEl.value = "";
      bioOptEl.checked = Boolean(showBioOpt && isBiometricsSupported());
    } else {
      inputWrap.classList.add("hidden");
    }

    bioBtn.classList.toggle("hidden", !showBioUnlock);
    if (secondaryText) {
      secondaryBtn.textContent = secondaryText;
      secondaryBtn.classList.remove("hidden");
    } else {
      secondaryBtn.classList.add("hidden");
    }

    const handleEnter = (e) => {
      if (e.key === "Enter" && !e.isComposing) {
        e.preventDefault(); // Prevent any native GET form submission that could leak secrets in URL
        confirmBtn.click();
      }
    };

    const cleanup = (result) => {
      inputEl.onkeydown = null;
      pinEl.onkeydown = null;
      bioBtn.onclick = null;
      secondaryBtn.onclick = null;
      cancelBtn.onclick = null;
      confirmBtn.onclick = null;
      dialog.oncancel = null;
      if (dialog.open) dialog.close();
      resolve(result);
    };

    inputEl.onkeydown = handleEnter;
    pinEl.onkeydown = handleEnter;
    bioBtn.onclick = () => cleanup({ action: "biometric" });
    secondaryBtn.onclick = () => cleanup({ action: "secondary" });
    cancelBtn.onclick = () => cleanup(null);
    confirmBtn.onclick = () =>
      cleanup(
        showInput
          ? { action: "confirm", key: inputEl.value, pin: pinEl.value, useBio: bioOptEl.checked }
          : true
      );
    dialog.oncancel = () => cleanup(null);
    dialog.showModal();
    if (showInput) {
      (showKeyField ? inputEl : pinEl).focus();
    }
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

function needsUnlock() {
  return !IS_DEMO_MODE && !getApiKey();
}

function renderLockedState() {
  const listEl = document.getElementById("meetingsList");
  const hasEnc = Boolean(localStorage.getItem(ENC_STORAGE_KEY));
  listEl.innerHTML = `
    <div class="card" style="text-align:center;">
      <p class="muted-copy" style="margin-bottom:14px;">
        ${hasEnc ? "Session locked. Enter your Device PIN to unlock." : "API key required to connect to your MeetMaker server."}
      </p>
      <button type="button" class="primary-btn" id="inlineUnlockBtn" style="width:auto;">
        ${hasEnc ? "Unlock with PIN" : "Enter API Key"}
      </button>
    </div>
  `;
  const btn = document.getElementById("inlineUnlockBtn");
  if (btn) btn.onclick = () => document.getElementById("settingsBtn").click();
}

async function loadProfiles() {
  if (needsUnlock()) return;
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
    const fallbackPhoto = SESSION_PHOTOS[idx % SESSION_PHOTOS.length];
    const cachedThumb = thumbUrlCache.get(m.id);
    const imgSrc = cachedThumb || fallbackPhoto;
    card.innerHTML = `
      <div class="trail-banner">
        <img class="trail-photo" src="${imgSrc}" alt="${escapeHtml(m.title)}" loading="lazy" />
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

    if (m.has_thumbnail && !cachedThumb && !IS_DEMO_MODE) {
      loadThumbnailForCard(m.id, card.querySelector(".trail-photo"));
    }
  });
}

async function loadThumbnailForCard(sessionId, imgEl) {
  try {
    const headers = {};
    const key = getApiKey();
    if (key) headers["X-API-Key"] = key;
    const res = await fetch(`/api/recordings/${sessionId}/thumbnail`, { headers });
    if (!res.ok) return;
    const blob = await res.blob();
    const objUrl = URL.createObjectURL(blob);
    thumbUrlCache.set(sessionId, objUrl);
    if (imgEl && imgEl.isConnected) imgEl.src = objUrl;
  } catch (_) {}
}

async function loadMeetings() {
  if (needsUnlock()) {
    renderLockedState();
    return;
  }
  const listEl = document.getElementById("meetingsList");
  try {
    cachedMeetings = await apiFetch("/api/meetings");
    renderMeetingsList();
  } catch (err) {
    if (err.message.includes("401") || err.message.includes("Invalid or missing API key")) {
      unlockedApiKey = null;
      renderLockedState();
      return;
    }
    listEl.innerHTML = `<p class="empty-state">${escapeHtml(err.message)}</p>`;
  }
}

async function loadAudioForDetail(sessionId, audioEl, downloadBtn) {
  try {
    let objUrl = audioUrlCache.get(sessionId);
    if (!objUrl) {
      const headers = {};
      const key = getApiKey();
      if (key) headers["X-API-Key"] = key;
      const res = await fetch(`/api/recordings/${sessionId}/download`, { headers });
      if (!res.ok) return;
      const blob = await res.blob();
      objUrl = URL.createObjectURL(blob);
      audioUrlCache.set(sessionId, objUrl);
    }
    if (audioEl && audioEl.isConnected) {
      audioEl.src = objUrl;
      audioEl.classList.remove("hidden");
    }
    if (downloadBtn && downloadBtn.isConnected) {
      downloadBtn.classList.remove("hidden");
      downloadBtn.onclick = () => {
        const a = document.createElement("a");
        a.href = objUrl;
        a.download = `${sessionId}.m4a`;
        a.click();
      };
    }
  } catch (_) {}
}

function formatBytes(bytes) {
  if (!bytes || bytes <= 0) return "0 KB";
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

async function openMeetingDetail(sessionId) {
  currentSessionId = sessionId;
  switchView("detail");
  const card = document.getElementById("detailCard");
  if (!card.querySelector(".detail-tabs")) {
    card.innerHTML = '<div class="card"><p class="empty-state">Loading session...</p></div>';
  }

  try {
    const [meeting, report] = await Promise.all([
      apiFetch(`/api/meetings/${sessionId}`),
      apiFetch(`/api/transcripts/${sessionId}`),
    ]);

    const isActive = ["CREATED", "JOINING", "WAITING", "RECORDING", "FINALIZING"].includes(meeting.status);
    const mins = meeting.duration_seconds
      ? `${Math.max(1, Math.round(meeting.duration_seconds / 60))} min`
      : meeting.recording_size_bytes
      ? `Audio: ${formatBytes(meeting.recording_size_bytes)}`
      : "In progress";

    const summaryBody = report.summary
      ? `
        <div class="detail-subhead">Overview</div>
        <pre>${escapeHtml(report.summary.summary_text)}</pre>
      `
      : `<p class="muted-copy">Summary not ready yet (${escapeHtml(statusLabel(meeting.status))}).</p>`;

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

    const events = meeting.events || [];
    const activityLines = events
      .map((ev) => {
        const ts = ev.created_at ? new Date(ev.created_at).toLocaleTimeString() : "";
        return `${ts ? `[${ts}] ` : ""}${ev.message}`;
      })
      .join("\n");
    const activityBody = `
      ${meeting.has_thumbnail ? '<div class="detail-subhead">Latest Capture</div><img id="detailThumbImg" class="trail-photo" style="border-radius:12px; margin-bottom:12px; max-height:220px; object-fit:cover;" alt="Meeting capture" />' : ""}
      <div class="detail-subhead">Live Activity${meeting.max_duration_minutes ? ` · Auto-leave ${meeting.max_duration_minutes}m` : ""}</div>
      <pre>${escapeHtml(activityLines || "No events recorded yet.")}</pre>
    `;

    const defaultTab = isActive || meeting.status === "JOIN_FAILED" ? "activity" : "summary";

    card.innerHTML = `
      <div class="card">
        <div class="section-header">
          <h2 class="section-title">${escapeHtml(meeting.title)}</h2>
          <span class="status-text ${statusClass(meeting.status)}">${escapeHtml(statusLabel(meeting.status))}</span>
        </div>
        <div class="stats-strip">
          <div class="stat-cell"><small>Capture</small><strong>${escapeHtml(mins)}</strong></div>
          <div class="stat-cell"><small>Provider</small><strong>${escapeHtml(formatProvider(meeting.provider))}</strong></div>
          <div class="stat-cell"><small>Profile</small><strong>${escapeHtml(meeting.profile)}</strong></div>
        </div>
        <div class="detail-tabs">
          <button type="button" class="detail-tab ${defaultTab === "summary" ? "active" : ""}" data-tab="summary">Summary</button>
          <button type="button" class="detail-tab ${defaultTab === "actions" ? "active" : ""}" data-tab="actions">Actions</button>
          <button type="button" class="detail-tab ${defaultTab === "transcript" ? "active" : ""}" data-tab="transcript">Transcript</button>
          <button type="button" class="detail-tab ${defaultTab === "activity" ? "active" : ""}" data-tab="activity">Activity</button>
        </div>
        <div id="tabSummary" class="detail-content ${defaultTab === "summary" ? "" : "hidden"}">${summaryBody}</div>
        <div id="tabActions" class="detail-content ${defaultTab === "actions" ? "" : "hidden"}">${actionsBody}</div>
        <div id="tabTranscript" class="detail-content ${defaultTab === "transcript" ? "" : "hidden"}">${transcriptBody}</div>
        <div id="tabActivity" class="detail-content ${defaultTab === "activity" ? "" : "hidden"}">${activityBody}</div>
        ${meeting.recording_size_bytes ? '<div class="detail-subhead">Recording</div><audio id="detailAudioPlayer" controls class="hidden" style="width:100%; margin-top:6px;"></audio>' : ""}
        ${meeting.error_message ? `<div class="detail-subhead">Error</div><pre>${escapeHtml(meeting.error_message)}</pre>` : ""}
        <div class="detail-actions">
          ${meeting.recording_size_bytes ? '<button class="secondary-btn hidden" id="downloadAudioBtn" type="button">Download .m4a</button>' : ""}
          ${isActive ? '<button class="danger-btn" id="stopMeetingBtn" type="button">Stop &amp; Finalize</button>' : '<button class="danger-btn" id="deleteMeetingBtn" type="button">Delete Session</button>'}
        </div>
      </div>
    `;

    const detailThumb = document.getElementById("detailThumbImg");
    if (detailThumb) {
      const cached = thumbUrlCache.get(sessionId);
      if (cached) {
        detailThumb.src = cached;
      } else if (!IS_DEMO_MODE) {
        loadThumbnailForCard(sessionId, detailThumb);
      }
    }

    const audioEl = document.getElementById("detailAudioPlayer");
    const dlBtn = document.getElementById("downloadAudioBtn");
    if (audioEl && !IS_DEMO_MODE && !isActive) {
      loadAudioForDetail(sessionId, audioEl, dlBtn);
    }

    card.querySelectorAll(".detail-tab").forEach((tab) => {
      tab.addEventListener("click", () => {
        card.querySelectorAll(".detail-tab").forEach((t) => t.classList.remove("active"));
        tab.classList.add("active");
        const target = tab.dataset.tab;
        document.getElementById("tabSummary").classList.toggle("hidden", target !== "summary");
        document.getElementById("tabActions").classList.toggle("hidden", target !== "actions");
        document.getElementById("tabTranscript").classList.toggle("hidden", target !== "transcript");
        document.getElementById("tabActivity").classList.toggle("hidden", target !== "activity");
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
  const maxMinsRaw = document.getElementById("maxDurationMinutes").value.trim();
  const max_duration_minutes = maxMinsRaw ? parseInt(maxMinsRaw, 10) : null;
  try {
    await apiFetch("/api/meetings", {
      method: "POST",
      body: JSON.stringify({
        meeting_url: meetingUrl,
        title,
        mode: selectedMode,
        profile,
        max_duration_minutes,
      }),
    });
    document.getElementById("meetingUrl").value = "";
    document.getElementById("meetingTitle").value = "";
    document.getElementById("maxDurationMinutes").value = "";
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
  const hasPinEnc = Boolean(localStorage.getItem(ENC_STORAGE_KEY));
  const hasBioEnc = Boolean(localStorage.getItem(BIO_CRED_KEY) && localStorage.getItem(BIO_ENC_KEY));

  if ((hasPinEnc || hasBioEnc) && !unlockedApiKey) {
    const res = await openModal({
      title: "Unlock MeetMaker",
      message: hasBioEnc
        ? "Verify with Biometrics or enter your Device PIN to unlock."
        : "Enter your Device PIN to decrypt your stored API key.",
      showInput: hasPinEnc,
      showKeyField: false,
      showPinField: hasPinEnc,
      showBioUnlock: hasBioEnc && isBiometricsSupported(),
      confirmText: hasPinEnc ? "Unlock with PIN" : "Close",
      secondaryText: "Forget Keys",
    });
    if (!res) return;
    if (res.action === "secondary") {
      localStorage.removeItem(ENC_STORAGE_KEY);
      localStorage.removeItem(BIO_CRED_KEY);
      localStorage.removeItem(BIO_ENC_KEY);
      await idbClear();
      unlockedApiKey = null;
      showToast("Stored keys removed");
      renderLockedState();
      return;
    }
    if (res.action === "biometric") {
      try {
        await unlockWithBiometrics();
        showToast("Unlocked with biometrics");
        loadProfiles();
        loadMeetings();
      } catch (err) {
        await openModal({ title: "Biometric Unlock Failed", message: err.message, confirmText: "OK" });
      }
      return;
    }
    if (hasPinEnc) {
      const now = Date.now();
      if (now < pinLockedUntil) {
        const waitSec = Math.ceil((pinLockedUntil - now) / 1000);
        await openModal({ title: "Too Many Attempts", message: `Wait ${waitSec}s before trying your PIN again.`, confirmText: "OK" });
        return;
      }
      try {
        await decryptStoredApiKey(res.pin);
        failedPinAttempts = 0;
        pinLockedUntil = 0;
        showToast("Unlocked for this session");
        loadProfiles();
        loadMeetings();
      } catch (_) {
        failedPinAttempts += 1;
        if (failedPinAttempts >= 3) {
          const backoffMs = Math.min(60000, 15000 * 2 ** (failedPinAttempts - 3));
          pinLockedUntil = Date.now() + backoffMs;
        }
        await openModal({ title: "Unlock Failed", message: "Incorrect Device PIN.", confirmText: "OK" });
      }
    }
    return;
  }

  const res = await openModal({
    title: unlockedApiKey ? "Authenticated (Key Hidden)" : "API Key & Biometric Setup",
    message: unlockedApiKey
      ? "Your session is authenticated. Enter a new API key to replace it, or lock the session."
      : "Enter your MeetMaker API key and Device PIN (AES-GCM encrypted on-device).",
    showInput: true,
    showKeyField: true,
    showPinField: true,
    showBioOpt: isBiometricsSupported(),
    confirmText: "Encrypt & Save",
    secondaryText: hasPinEnc || hasBioEnc || unlockedApiKey ? "Lock / Clear" : "",
  });
  if (!res) return;
  if (res.action === "secondary") {
    localStorage.removeItem(ENC_STORAGE_KEY);
    localStorage.removeItem(BIO_CRED_KEY);
    localStorage.removeItem(BIO_ENC_KEY);
    await idbClear();
    unlockedApiKey = null;
    showToast("Session locked");
    renderLockedState();
    return;
  }
  const key = (res.key || "").trim();
  const pin = (res.pin || "").trim();
  if (!key) {
    showToast("No key entered");
    return;
  }
  try {
    if (pin) {
      await encryptAndStoreApiKey(key, pin);
    } else {
      unlockedApiKey = key;
    }
    if (res.useBio) {
      await enrollBiometrics(key);
      showToast("Saved with Biometrics");
    } else {
      showToast(pin ? "Encrypted key saved" : "Unlocked in memory only");
    }
    loadProfiles();
    loadMeetings();
  } catch (err) {
    unlockedApiKey = key;
    await openModal({ title: "Setup Notice", message: err.message, confirmText: "OK" });
    loadProfiles();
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
setInterval(() => {
  if (needsUnlock()) return;
  if (!document.getElementById("detailView").classList.contains("hidden") && currentSessionId) {
    openMeetingDetail(currentSessionId);
  } else {
    loadMeetings();
  }
}, 5000);
