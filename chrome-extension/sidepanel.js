const API_ORIGINS = [
  "https://claimaudit-builder.me",
  "https://claimaudit-builder.onrender.com",
];
const SETTINGS_KEY = "claimaudit_ext_settings_v1";
const PENDING_SELECTION_KEY = "claimaudit_pending_selection";
const DEFAULT_MAX_FILE_MB = 30;

let activeOrigin = API_ORIGINS[0];
let maxFileMb = DEFAULT_MAX_FILE_MB;
let sourceMode = "file";
let activeLens = "general";
let selectedFile = null;
let currentAudit = null;
let activeFilter = "ALL";
let feedbackByKey = {};
let savedSettings = { accessCode: "", byokKey: "", byokBase: "", byokModel: "" };

const CLAIM_FB_REASONS = [
  { key: "wrong_verdict", label: "Wrong verdict" },
  { key: "numbers_misread", label: "Numbers misread" },
  { key: "wrong_page", label: "Wrong page" },
  { key: "other", label: "Other" },
];
const OMISSION_FB_REASONS = [
  { key: "not_omitted", label: "Already in summary" },
  { key: "not_important", label: "Not important" },
  { key: "wrong_page", label: "Wrong page" },
  { key: "other", label: "Other" },
];
const VERDICT_CHOICES = [
  { key: "SUPPORTED", label: "Supported" },
  { key: "PARTIAL", label: "Partial" },
  { key: "CONTRADICTED", label: "Contradicted" },
  { key: "UNSUPPORTED", label: "Unsupported" },
  { key: "OPINION", label: "Opinion" },
];

const $ = (id) => document.getElementById(id);

function escapeHtml(text) {
  return String(text ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

const SAFE_VERDICTS = new Set([
  "SUPPORTED",
  "PARTIAL",
  "CONTRADICTED",
  "UNSUPPORTED",
  "NEEDS_REVIEW",
  "OPINION",
]);

function safeVerdictClass(verdict) {
  const upper = String(verdict || "").trim().toUpperCase();
  return SAFE_VERDICTS.has(upper) ? upper : "UNSUPPORTED";
}

function buildHeaders(extra = {}) {
  const headers = { ...extra };
  if (savedSettings.accessCode) {
    headers["X-Access-Code"] = savedSettings.accessCode;
  }
  if (savedSettings.byokKey) {
    headers["X-LLM-API-Key"] = savedSettings.byokKey;
    if (savedSettings.byokBase) headers["X-LLM-Base-Url"] = savedSettings.byokBase;
    if (savedSettings.byokModel) headers["X-LLM-Model"] = savedSettings.byokModel;
  }
  return headers;
}

async function apiFetch(path, options = {}) {
  const ordered = [activeOrigin, ...API_ORIGINS.filter((o) => o !== activeOrigin)];
  let lastNetworkErr = null;
  for (const origin of ordered) {
    try {
      const res = await fetch(`${origin}${path}`, options);
      activeOrigin = origin;
      $("mirror-status").textContent =
        origin === API_ORIGINS[0]
          ? "Stateless · Zero sign-in"
          : "Backup mirror · Zero sign-in";
      return res;
    } catch (err) {
      lastNetworkErr = err;
    }
  }
  throw lastNetworkErr || new Error("Unable to reach ClaimAudit server.");
}

async function parseErrorDetail(res) {
  try {
    const data = await res.json();
    if (typeof data.detail === "string" && data.detail.trim()) return data.detail;
  } catch {
    // ignore
  }
  return `Request failed (HTTP ${res.status}).`;
}

function showError(message, isQuota = false) {
  const box = $("error-box");
  box.classList.remove("hidden");
  if (isQuota) {
    box.innerHTML =
      `${escapeHtml(message)} Need more? Open <strong>Settings</strong> (gear icon) to enter an access code or API key, or email ` +
      `<a href="mailto:charlesdataaws@gmail.com">charlesdataaws@gmail.com</a>.`;
  } else {
    box.textContent = message;
  }
}

function clearError() {
  const box = $("error-box");
  box.classList.add("hidden");
  box.textContent = "";
}

async function loadSettings() {
  try {
    const res = await chrome.storage.local.get(SETTINGS_KEY);
    if (res && res[SETTINGS_KEY]) {
      savedSettings = { ...savedSettings, ...res[SETTINGS_KEY] };
    }
  } catch {
    // ignore
  }
  $("input-access-code").value = savedSettings.accessCode || "";
  $("input-byok-key").value = savedSettings.byokKey || "";
  $("input-byok-base").value = savedSettings.byokBase || "";
  $("input-byok-model").value = savedSettings.byokModel || "";
}

async function saveSettings() {
  savedSettings = {
    accessCode: $("input-access-code").value.trim(),
    byokKey: $("input-byok-key").value.trim(),
    byokBase: $("input-byok-base").value.trim(),
    byokModel: $("input-byok-model").value.trim(),
  };
  await chrome.storage.local.set({ [SETTINGS_KEY]: savedSettings });
  const st = $("settings-status");
  st.textContent = "Saved locally in Chrome.";
  st.classList.remove("hidden");
  setTimeout(() => st.classList.add("hidden"), 2000);
  void refreshHealth();
}

async function clearSettings() {
  savedSettings = { accessCode: "", byokKey: "", byokBase: "", byokModel: "" };
  await chrome.storage.local.remove(SETTINGS_KEY);
  $("input-access-code").value = "";
  $("input-byok-key").value = "";
  $("input-byok-base").value = "";
  $("input-byok-model").value = "";
  void refreshHealth();
}

async function refreshHealth() {
  try {
    const res = await apiFetch("/api/health", { headers: buildHeaders() });
    if (!res.ok) return;
    const h = await res.json();
    if (h.limits && Number(h.limits.max_file_mb) > 0) {
      maxFileMb = Number(h.limits.max_file_mb);
      const hint = $("dropzone-limit-hint");
      if (hint) hint.textContent = `or click to browse · Max ${maxFileMb} MB`;
    }
    const line = $("quota-line");
    if (savedSettings.byokKey) {
      line.textContent = "Custom API key active (sent via header only)";
      line.classList.remove("hidden");
    } else if (h.quota && h.quota.enabled) {
      line.textContent = h.quota.owner_unlocked
        ? "Unlimited access pass active"
        : `${h.quota.remaining_today} / ${h.quota.per_visitor_limit} free live audits left today`;
      line.classList.remove("hidden");
    } else {
      line.classList.add("hidden");
    }
  } catch {
    // Quiet when waking up
  }
}

function applySelectionPayload(payload) {
  if (!payload || !payload.text) return;
  $("summary-input").value = payload.text;
  $("selection-banner").classList.remove("hidden");
  if (
    payload.pageUrl &&
    /^https?:\/\//i.test(payload.pageUrl) &&
    !/chatgpt\.com|claude\.ai|gemini\.google\.com/i.test(payload.pageUrl) &&
    !selectedFile
  ) {
    $("url-input").value = payload.pageUrl;
  }
}

async function consumePendingSelection() {
  try {
    if (chrome.storage.session) {
      const s = await chrome.storage.session.get(PENDING_SELECTION_KEY);
      if (s && s[PENDING_SELECTION_KEY]) {
        applySelectionPayload(s[PENDING_SELECTION_KEY]);
        await chrome.storage.session.remove(PENDING_SELECTION_KEY);
        return;
      }
    }
  } catch {
    // ignore
  }
  try {
    const l = await chrome.storage.local.get(PENDING_SELECTION_KEY);
    if (l && l[PENDING_SELECTION_KEY]) {
      applySelectionPayload(l[PENDING_SELECTION_KEY]);
      await chrome.storage.local.remove(PENDING_SELECTION_KEY);
    }
  } catch {
    // ignore
  }
}

function setSelectedFile(file) {
  clearError();
  if (!file) return;
  const lower = file.name.toLowerCase();
  const ok = [".pdf", ".docx", ".jpg", ".jpeg", ".png", ".webp"].some((ext) =>
    lower.endsWith(ext)
  );
  if (!ok) {
    showError("Only PDF, Word (.docx), and image files (.jpg, .png, .webp) are supported.");
    return;
  }
  if (file.size > maxFileMb * 1024 * 1024) {
    showError(`File exceeds the ${maxFileMb} MB size limit.`);
    return;
  }
  selectedFile = file;
  $("dropzone").classList.add("has-file");
  $("dropzone-empty").classList.add("hidden");
  $("dropzone-selected").classList.remove("hidden");
  $("selected-file-name").textContent = file.name;
  $("selected-file-meta").textContent = `${(file.size / (1024 * 1024)).toFixed(2)} MB · Click to change`;
}

function setSourceMode(next) {
  sourceMode = next;
  clearError();
  document.querySelectorAll(".seg-btn").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.source === next);
  });
  $("pane-file").classList.toggle("hidden", next !== "file");
  $("pane-url").classList.toggle("hidden", next !== "url");
}

function renderResults(audit) {
  currentAudit = audit;
  activeFilter = "ALL";
  feedbackByKey = {};
  $("results-section").classList.remove("hidden");
  $("ask-answers").innerHTML = "";

  const score = Number(audit.trust_score || 0);
  const stroke = score >= 80 ? "#34c759" : score >= 50 ? "#ff9500" : "#ff3b30";
  const track =
    score >= 80
      ? "rgba(52,199,89,0.18)"
      : score >= 50
        ? "rgba(255,149,0,0.18)"
        : "rgba(255,59,48,0.18)";
  const circ = 2 * Math.PI * 23;
  $("ring-track").setAttribute("stroke", track);
  const prog = $("ring-progress");
  prog.setAttribute("stroke", stroke);
  prog.setAttribute("stroke-dasharray", String(circ));
  prog.setAttribute("stroke-dashoffset", String(circ - (score / 100) * circ));
  $("score-value").textContent = String(score);

  $("result-title").textContent = audit.document_title || "Audit Report";
  const omCount = (audit.omissions || []).length;
  const lensTag = audit.lens && audit.lens !== "general" ? ` · ${audit.lens}` : "";
  $("result-subtitle").textContent = `${audit.page_count}p · ${audit.claims.length} claims · ${omCount} omitted${lensTag}`;

  renderFilterBar();
  renderFindings();
}

function renderFilterBar() {
  if (!currentAudit) return;
  const { counts, claims, omissions = [] } = currentAudit;
  const defs = [
    { key: "ALL", label: `All ${claims.length + omissions.length}` },
    ...(counts.contradicted > 0 ? [{ key: "CONTRADICTED", label: `Contradicted ${counts.contradicted}` }] : []),
    ...(omissions.length > 0 ? [{ key: "OMISSIONS", label: `Omitted ${omissions.length}` }] : []),
    ...(counts.partial > 0 ? [{ key: "PARTIAL", label: `Partial ${counts.partial}` }] : []),
    ...(counts.unsupported > 0 ? [{ key: "UNSUPPORTED", label: `Unsupported ${counts.unsupported}` }] : []),
    ...(counts.supported > 0 ? [{ key: "SUPPORTED", label: `Supported ${counts.supported}` }] : []),
  ];

  const bar = $("filter-bar");
  bar.innerHTML = "";
  for (const d of defs) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `filter-pill${activeFilter === d.key ? " active" : ""}`;
    btn.textContent = d.label;
    btn.addEventListener("click", () => {
      activeFilter = d.key;
      renderFilterBar();
      renderFindings();
    });
    bar.appendChild(btn);
  }
}

async function togglePagePreview(container, pathUrl, btn) {
  const existing = container.querySelector("img.preview-img");
  if (existing) {
    if (existing.src && existing.src.startsWith("blob:")) {
      URL.revokeObjectURL(existing.src);
    }
    existing.remove();
    btn.textContent = "Preview highlight";
    return;
  }
  if (typeof pathUrl !== "string" || !pathUrl.startsWith("/api/")) {
    btn.textContent = "Preview unavailable";
    return;
  }
  btn.textContent = "Loading page…";
  btn.disabled = true;
  try {
    const res = await apiFetch(pathUrl, { headers: buildHeaders() });
    if (!res.ok) throw new Error(await parseErrorDetail(res));
    const blob = await res.blob();
    const img = document.createElement("img");
    img.className = "preview-img";
    img.alt = "Highlighted PDF page";
    img.src = URL.createObjectURL(blob);
    container.appendChild(img);
    btn.textContent = "Hide highlight";
  } catch (err) {
    btn.textContent = err.message || "Preview unavailable";
  } finally {
    btn.disabled = false;
  }
}

function buildFeedbackRow(itemType, itemId, currentVerdict) {
  const key = `${itemType}:${itemId}`;
  const reasons = itemType === "claim" ? CLAIM_FB_REASONS : OMISSION_FB_REASONS;
  const wrap = document.createElement("div");
  wrap.className = "fb-wrap";

  const bar = document.createElement("div");
  bar.className = "fb-bar";
  const status = document.createElement("span");
  status.className = "fb-status";

  const actions = document.createElement("div");
  actions.className = "fb-actions";
  const upBtn = document.createElement("button");
  upBtn.type = "button";
  upBtn.className = "fb-btn";
  upBtn.textContent = "👍";
  upBtn.title = "Accurate finding (anonymous label only, no text saved)";
  upBtn.setAttribute("aria-label", "Mark finding accurate");

  const downBtn = document.createElement("button");
  downBtn.type = "button";
  downBtn.className = "fb-btn";
  downBtn.textContent = "👎 Flag";
  downBtn.title = "Flag wrong finding (anonymous label only, no text saved)";
  downBtn.setAttribute("aria-label", "Flag incorrect finding");

  const picker = document.createElement("div");
  picker.className = "fb-picker hidden";

  const caption = document.createElement("div");
  caption.className = "fb-caption";
  caption.textContent = "What was wrong? (No text saved)";
  picker.appendChild(caption);

  const reasonRow = document.createElement("div");
  reasonRow.className = "fb-chips";
  picker.appendChild(reasonRow);

  const expectedRow = document.createElement("div");
  expectedRow.className = "fb-chips fb-expected hidden";
  picker.appendChild(expectedRow);

  async function sendFeedback(vote, reason, expectedVerdict) {
    if (!currentAudit) return;
    upBtn.disabled = true;
    downBtn.disabled = true;
    try {
      const body = {
        item_id: itemId,
        item_type: itemType,
        vote,
        client: "extension",
      };
      if (reason) body.reason = reason;
      if (expectedVerdict) body.expected_verdict = expectedVerdict;
      const res = await apiFetch(
        `/api/audit/${encodeURIComponent(currentAudit.audit_id)}/feedback`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        }
      );
      if (!res.ok) throw new Error(res.status === 404 ? "Session expired" : "Failed");
      feedbackByKey[key] = { vote, reason, expectedVerdict };
      syncState();
    } catch (err) {
      status.textContent = err.message || "Couldn't save";
      status.className = "fb-status err";
    } finally {
      upBtn.disabled = false;
      downBtn.disabled = false;
    }
  }

  function syncState() {
    const saved = feedbackByKey[key];
    upBtn.classList.toggle("active-up", Boolean(saved && saved.vote === "up"));
    downBtn.classList.toggle("active-down", Boolean(saved && saved.vote === "down"));
    if (saved && saved.vote === "up") {
      status.textContent = "Label saved · no text";
      status.className = "fb-status ok";
    } else if (saved && saved.vote === "down") {
      const rLabel = (reasons.find((r) => r.key === saved.reason) || {}).label || "Flagged";
      const vLabel = saved.expectedVerdict
        ? ` → ${(VERDICT_CHOICES.find((v) => v.key === saved.expectedVerdict) || {}).label || saved.expectedVerdict}`
        : "";
      status.textContent = `Flagged (${rLabel}${vLabel})`;
      status.className = "fb-status flagged";
    } else {
      status.textContent = "";
      status.className = "fb-status";
    }
    reasonRow.querySelectorAll("button.fb-chip").forEach((b) => {
      b.classList.toggle("selected", Boolean(saved && saved.vote === "down" && saved.reason === b.dataset.reason));
    });
    const showExpected =
      itemType === "claim" && saved && saved.vote === "down" && saved.reason === "wrong_verdict";
    expectedRow.classList.toggle("hidden", !showExpected);
    expectedRow.querySelectorAll("button.fb-chip").forEach((b) => {
      b.classList.toggle("selected", Boolean(saved && saved.expectedVerdict === b.dataset.verdict));
    });
  }

  for (const r of reasons) {
    const chip = document.createElement("button");
    chip.type = "button";
    chip.className = "fb-chip";
    chip.dataset.reason = r.key;
    chip.textContent = r.label;
    chip.addEventListener("click", () => {
      void sendFeedback("down", r.key, undefined).then(() => {
        if (r.key !== "wrong_verdict") picker.classList.add("hidden");
      });
    });
    reasonRow.appendChild(chip);
  }

  if (itemType === "claim") {
    const lbl = document.createElement("span");
    lbl.className = "fb-caption";
    lbl.textContent = "Should be:";
    expectedRow.appendChild(lbl);
    for (const v of VERDICT_CHOICES) {
      if (v.key === currentVerdict) continue;
      const chip = document.createElement("button");
      chip.type = "button";
      chip.className = "fb-chip";
      chip.dataset.verdict = v.key;
      chip.textContent = v.label;
      chip.addEventListener("click", () => {
        void sendFeedback("down", "wrong_verdict", v.key).then(() => {
          picker.classList.add("hidden");
        });
      });
      expectedRow.appendChild(chip);
    }
  }

  upBtn.addEventListener("click", () => {
    picker.classList.add("hidden");
    void sendFeedback("up", "correct", undefined);
  });
  downBtn.addEventListener("click", () => {
    picker.classList.toggle("hidden");
  });

  actions.appendChild(upBtn);
  actions.appendChild(downBtn);
  bar.appendChild(status);
  bar.appendChild(actions);
  wrap.appendChild(bar);
  wrap.appendChild(picker);
  syncState();
  return wrap;
}

function renderFindings() {
  if (!currentAudit) return;
  const list = $("findings-list");
  list.innerHTML = "";

  const claims =
    activeFilter === "OMISSIONS"
      ? []
      : activeFilter === "ALL"
        ? currentAudit.claims
        : currentAudit.claims.filter((c) => c.verdict === activeFilter);

  const omissions =
    activeFilter === "ALL" || activeFilter === "OMISSIONS"
      ? currentAudit.omissions || []
      : [];

  for (const c of claims) {
    const verdictSafe = safeVerdictClass(c.verdict);
    const el = document.createElement("article");
    el.className = `finding ${verdictSafe}`;
    const hasDiff =
      verdictSafe !== "SUPPORTED" && c.claimed_value && c.source_value;
    const safePage = Number.isInteger(Number(c.page_number)) && Number(c.page_number) > 0
      ? `p.${Number(c.page_number)}`
      : "no page";
    el.innerHTML = `
      <div class="finding-head">
        <span class="badge ${verdictSafe}">${escapeHtml(verdictSafe)}</span>
        <span class="page-tag">${escapeHtml(safePage)}</span>
      </div>
      <p class="finding-text">${escapeHtml(c.claim_text)}</p>
      ${
        hasDiff
          ? `<div class="finding-diff"><span class="diff-old">${escapeHtml(c.claimed_value)}</span><span>→</span><span class="diff-new">${escapeHtml(c.source_value)}</span></div>`
          : ""
      }
      <p class="finding-note">${escapeHtml(c.explanation)}</p>
    `;
    if (c.citation_verified && c.highlight_image_url) {
      const wrap = document.createElement("div");
      wrap.className = "preview-wrap";
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "text-btn";
      btn.textContent = "Preview highlight";
      btn.addEventListener("click", () =>
        void togglePagePreview(wrap, c.highlight_image_url, btn)
      );
      wrap.appendChild(btn);
      el.appendChild(wrap);
    }
    el.appendChild(buildFeedbackRow("claim", c.id, c.verdict));
    list.appendChild(el);
  }

  for (const o of omissions) {
    const el = document.createElement("article");
    el.className = "finding OMISSION";
    el.innerHTML = `
      <div class="finding-head">
        <span class="badge OMISSION">OMITTED · ${escapeHtml(o.severity)}</span>
        <span class="page-tag">p.${escapeHtml(o.page_number)}</span>
      </div>
      <p class="finding-text">${escapeHtml(o.title)}</p>
      <p class="finding-note">${escapeHtml(o.why_it_matters || o.omitted_detail)}</p>
    `;
    if (o.highlight_image_url) {
      const wrap = document.createElement("div");
      wrap.className = "preview-wrap";
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "text-btn";
      btn.textContent = "Preview highlight";
      btn.addEventListener("click", () =>
        void togglePagePreview(wrap, o.highlight_image_url, btn)
      );
      wrap.appendChild(btn);
      el.appendChild(wrap);
    }
    el.appendChild(buildFeedbackRow("omission", o.id, null));
    list.appendChild(el);
  }
}

async function handleRunAudit(e) {
  e.preventDefault();
  clearError();

  const summary = $("summary-input").value.trim();
  const form = new FormData();

  if (sourceMode === "file") {
    if (!selectedFile) {
      showError("Please drop or pick a PDF, .docx, or photo first.");
      return;
    }
    form.append("file", selectedFile);
  } else {
    const urlVal = $("url-input").value.trim();
    if (!/^https?:\/\/\S+$/i.test(urlVal)) {
      showError("Enter a valid public https:// URL (or click Use tab).");
      return;
    }
    form.append("source_url", urlVal);
  }

  form.append("lens", activeLens);
  if (summary) {
    form.append("summary_text", summary);
    form.append("auto_generate_summary", "false");
  } else {
    form.append("auto_generate_summary", "true");
  }

  $("btn-run").disabled = true;
  $("loading-card").classList.remove("hidden");
  $("loading-text").textContent = summary
    ? "Verifying claims & scanning omitted risks…"
    : "Auto-summarizing document & verifying claims…";

  try {
    const res = await apiFetch("/api/audit", {
      method: "POST",
      headers: buildHeaders(),
      body: form,
    });
    if (!res.ok) {
      const detail = await parseErrorDetail(res);
      showError(detail, res.status === 429);
      return;
    }
    const audit = await res.json();
    renderResults(audit);
    void refreshHealth();
  } catch (err) {
    showError(err.message || "Could not connect to ClaimAudit server.");
  } finally {
    $("btn-run").disabled = false;
    $("loading-card").classList.add("hidden");
  }
}

async function handleAskSubmit(e) {
  e.preventDefault();
  if (!currentAudit) return;
  const q = $("ask-input").value.trim();
  if (q.length < 2) return;
  $("btn-ask").disabled = true;
  $("ask-input").value = "";
  try {
    const res = await apiFetch(
      `/api/audit/${encodeURIComponent(currentAudit.audit_id)}/ask`,
      {
        method: "POST",
        headers: buildHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify({ question: q }),
      }
    );
    if (!res.ok) throw new Error(await parseErrorDetail(res));
    const data = await res.json();
    const card = document.createElement("div");
    card.className = "ask-answer";
    card.innerHTML = `<div class="ask-q">${escapeHtml(data.question)}</div><div>${escapeHtml(data.answer)}</div>`;
    if (Array.isArray(data.citations) && data.citations.length > 0) {
      const row = document.createElement("div");
      row.className = "cite-row";
      const previewSlot = document.createElement("div");
      for (const cite of data.citations) {
        const chip = document.createElement("button");
        chip.type = "button";
        chip.className = "cite-chip";
        chip.textContent = `Page ${cite.page_number} ✓`;
        chip.addEventListener("click", () => {
          previewSlot.querySelectorAll("img.preview-img").forEach((img) => {
            if (img.src && img.src.startsWith("blob:")) URL.revokeObjectURL(img.src);
          });
          previewSlot.innerHTML = "";
          const dummy = document.createElement("button");
          void togglePagePreview(previewSlot, cite.highlight_image_url, dummy);
        });
        row.appendChild(chip);
      }
      card.appendChild(row);
      card.appendChild(previewSlot);
    }
    $("ask-answers").prepend(card);
  } catch (err) {
    showError(err.message || "Could not answer that question.");
  } finally {
    $("btn-ask").disabled = false;
  }
}

async function handleExportPdf() {
  if (!currentAudit) return;
  const btn = $("btn-export-pdf");
  btn.disabled = true;
  btn.textContent = "Exporting…";
  try {
    const res = await apiFetch(
      `/api/audit/${encodeURIComponent(currentAudit.audit_id)}/export/pdf`,
      { headers: buildHeaders() }
    );
    if (!res.ok) throw new Error(await parseErrorDetail(res));
    const blob = await res.blob();
    const slug = (currentAudit.document_title || "claimaudit")
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "-")
      .replace(/^-|-$/g, "")
      .slice(0, 52) || "claimaudit";
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${slug}-audited.pdf`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  } catch (err) {
    showError(err.message || "Could not export annotated PDF.");
  } finally {
    btn.disabled = false;
    btn.textContent = "Annotated .pdf";
  }
}

document.addEventListener("DOMContentLoaded", () => {
  void loadSettings().then(() => refreshHealth());
  void consumePendingSelection();

  chrome.runtime.onMessage.addListener((msg) => {
    if (msg && msg.type === "CLAIMAUDIT_SELECTION") {
      applySelectionPayload(msg.payload);
    }
  });

  $("btn-settings").addEventListener("click", () => {
    $("settings-panel").classList.toggle("hidden");
  });
  $("btn-close-settings").addEventListener("click", () => {
    $("settings-panel").classList.add("hidden");
  });
  $("btn-save-settings").addEventListener("click", () => void saveSettings());
  $("btn-clear-settings").addEventListener("click", () => void clearSettings());
  $("btn-dismiss-selection").addEventListener("click", () => {
    $("selection-banner").classList.add("hidden");
  });

  document.querySelectorAll(".seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => setSourceMode(btn.dataset.source));
  });

  document.querySelectorAll(".lens-pill").forEach((btn) => {
    btn.addEventListener("click", () => {
      activeLens = btn.dataset.lens;
      document.querySelectorAll(".lens-pill").forEach((b) =>
        b.classList.toggle("active", b === btn)
      );
    });
  });

  const dz = $("dropzone");
  const fileInput = $("file-input");
  dz.addEventListener("click", () => fileInput.click());
  dz.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      fileInput.click();
    }
  });
  dz.addEventListener("dragover", (e) => {
    e.preventDefault();
    dz.classList.add("dragging");
  });
  dz.addEventListener("dragleave", () => dz.classList.remove("dragging"));
  dz.addEventListener("drop", (e) => {
    e.preventDefault();
    dz.classList.remove("dragging");
    if (e.dataTransfer.files && e.dataTransfer.files[0]) {
      setSelectedFile(e.dataTransfer.files[0]);
    }
  });
  fileInput.addEventListener("change", () => {
    if (fileInput.files && fileInput.files[0]) {
      setSelectedFile(fileInput.files[0]);
    }
    fileInput.value = "";
  });

  $("btn-use-tab").addEventListener("click", async () => {
    clearError();
    try {
      const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
      if (tab && tab.url && /^https?:\/\//i.test(tab.url)) {
        $("url-input").value = tab.url;
      } else {
        showError("Current tab is not a public http/https webpage. Download the PDF and upload it instead.");
      }
    } catch {
      showError("Could not read active tab URL.");
    }
  });

  $("audit-form").addEventListener("submit", (e) => void handleRunAudit(e));
  $("ask-form").addEventListener("submit", (e) => void handleAskSubmit(e));
  $("btn-export-pdf").addEventListener("click", () => void handleExportPdf());
  $("btn-new-audit").addEventListener("click", () => {
    currentAudit = null;
    $("results-section").classList.add("hidden");
    clearError();
    window.scrollTo({ top: 0, behavior: "smooth" });
  });
});
