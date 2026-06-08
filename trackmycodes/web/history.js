const historyForm = document.querySelector("#history-filter");
const historyStartInput = document.querySelector("#history-start");
const historyEndInput = document.querySelector("#history-end");
const historyRangeSummary = document.querySelector("#history-range-summary");
const historyTotalTime = document.querySelector("#history-total-time");
const historyList = document.querySelector("#history-list");
const refreshHistoryButton = document.querySelector("#refresh-history");
const HISTORY_DEFAULT_DAYS = 30;
const SHARE_MAX_AGE_DAYS = 30; // only let recent days be opened/shared

let historyStartDate = null;
let historyEndDate = null;
let historyInputsDirty = false;

function formatHoursMinutes(seconds) {
  const rounded = Math.max(0, Math.round(seconds || 0));
  const hours = Math.floor(rounded / 3600);
  const minutes = Math.floor((rounded % 3600) / 60);
  return `${hours}h ${String(minutes).padStart(2, "0")}m`;
}

function localDateLabel(date = new Date()) {
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

function shiftLocalDate(dateLabel, days) {
  const date = new Date(`${dateLabel}T00:00:00`);
  date.setDate(date.getDate() + days);
  return localDateLabel(date);
}

function daysBetween(fromLabel, toLabel) {
  const a = new Date(`${fromLabel}T00:00:00`);
  const b = new Date(`${toLabel}T00:00:00`);
  return Math.round((b - a) / 86400000);
}

function formatDateLabel(value) {
  if (!value) return "";
  return new Intl.DateTimeFormat([], {
    weekday: "short",
    month: "short",
    day: "numeric",
  }).format(new Date(`${value}T00:00:00`));
}

function formatLongDate(value) {
  if (!value) return "";
  return new Intl.DateTimeFormat([], {
    weekday: "long",
    month: "long",
    day: "numeric",
  }).format(new Date(`${value}T00:00:00`));
}

function agentColor(name) {
  const n = (name || "").toLowerCase();
  if (n.includes("claude")) return "#d97757";
  if (n.includes("codex") || n.includes("openai")) return "#10b981";
  if (n.includes("cursor")) return "#c4c9d4";
  if (n.includes("copilot")) return "#6cc644";
  if (n.includes("gemini")) return "#5b8dff";
  return "#79808f";
}

function sourceColor(name) {
  const n = (name || "").toLowerCase();
  if (n === "waiting") return "#e0a836";
  if (n === "idle") return "#4b525f";
  return "#2bd47f";
}

function titleCase(value) {
  return String(value || "unknown").replace(/\b\w/g, (letter) => letter.toUpperCase());
}

function escapeText(str) {
  return (str || "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function empty(message) {
  const node = document.createElement("div");
  node.className = "empty";
  node.textContent = message;
  return node;
}

function initializeHistoryRange() {
  const today = localDateLabel();
  historyEndDate = today;
  historyStartDate = shiftLocalDate(today, -(HISTORY_DEFAULT_DAYS - 1));
  historyEndInput.value = historyEndDate;
  historyStartInput.value = historyStartDate;
}

function historyUrl() {
  const params = new URLSearchParams();
  if (historyStartDate) params.set("start", historyStartDate);
  if (historyEndDate) params.set("end", historyEndDate);
  const query = params.toString();
  return query ? `/history?${query}` : "/history";
}

async function fetchHistory() {
  const response = await fetch(historyUrl());
  const payload = await response.json();
  if (!response.ok) {
    throw new Error(payload.error || "Could not load history.");
  }
  return payload;
}

function isShareable(day) {
  if (!day || (day.total_seconds || 0) <= 0) return false;
  const age = daysBetween(day.date, localDateLabel());
  return age >= 0 && age <= SHARE_MAX_AGE_DAYS;
}

function renderHistory(payload) {
  historyList.replaceChildren();

  historyStartDate = payload.start_date;
  historyEndDate = payload.end_date;
  if (!historyInputsDirty) {
    historyStartInput.value = payload.start_date;
    historyEndInput.value = payload.end_date;
  }
  historyRangeSummary.textContent = `${payload.day_count} day${payload.day_count === 1 ? "" : "s"}`;
  historyTotalTime.textContent = formatHoursMinutes(payload.total_seconds);

  const days = payload.days || [];
  if (days.length === 0) {
    historyList.appendChild(empty("No days in this range."));
    return;
  }

  for (const day of days) {
    const shareable = isShareable(day);
    const row = document.createElement(shareable ? "button" : "div");
    row.className = "history-row" + (shareable ? " is-shareable" : "");
    row.setAttribute("role", "row");
    if (shareable) {
      row.type = "button";
      row.title = "View & share this day";
      row.addEventListener("click", () => openDayModal(day.date));
    }

    const dateCell = document.createElement("span");
    dateCell.className = "history-date";
    dateCell.setAttribute("role", "cell");
    dateCell.textContent = formatDateLabel(day.date);

    const dateMeta = document.createElement("small");
    dateMeta.textContent = day.is_today ? `${day.date} Today` : day.date;
    dateCell.appendChild(dateMeta);

    const sessionsCell = document.createElement("span");
    sessionsCell.setAttribute("role", "cell");
    sessionsCell.textContent = String(day.session_count || 0);

    const totalCell = document.createElement("strong");
    totalCell.setAttribute("role", "cell");
    totalCell.textContent = formatHoursMinutes(day.total_seconds);

    row.append(dateCell, sessionsCell, totalCell);
    historyList.appendChild(row);
  }
}

function renderHistoryError(error) {
  historyRangeSummary.textContent = error.message || "Could not load history";
  historyList.replaceChildren(empty("Could not load history for this range."));
}

async function loadHistory() {
  try {
    renderHistory(await fetchHistory());
  } catch (error) {
    console.error(error);
    renderHistoryError(error);
  }
}

// ============================================================
// Day detail popup — view a past day's breakdown, then share it.
// ============================================================

let dayModal = null;
let dayModalBody = null;

function ensureDayModal() {
  if (dayModal) return;
  dayModal = document.createElement("div");
  dayModal.className = "day-modal";
  dayModal.hidden = true;
  dayModal.innerHTML = `
    <div class="day-modal-backdrop" data-day-close></div>
    <div class="day-modal-card" role="dialog" aria-modal="true" aria-label="Day detail">
      <div class="day-modal-body"></div>
    </div>`;
  document.body.appendChild(dayModal);
  dayModalBody = dayModal.querySelector(".day-modal-body");

  dayModal.addEventListener("click", (event) => {
    if (event.target.dataset.dayClose !== undefined) closeDayModal();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && dayModal && !dayModal.hidden) closeDayModal();
  });
}

function closeDayModal() {
  if (!dayModal) return;
  dayModal.hidden = true;
  document.body.style.overflow = "";
}

function breakdownMarkup(title, rows, colorFn) {
  const items = (rows || []).filter((r) => (r.seconds || 0) > 0);
  if (!items.length) return "";
  const total = items.reduce((s, r) => s + (r.seconds || 0), 0) || 1;
  const lines = items
    .map((r) => {
      const c = colorFn(r.name);
      const pct = Math.max(2, Math.round((r.seconds / total) * 100));
      return `
        <div class="day-bar-row">
          <div class="day-bar-top">
            <span class="day-bar-name"><span class="dot" style="color:${c};background:${c}"></span>${escapeText(titleCase(r.name))}</span>
            <span class="day-bar-dur">${formatHoursMinutes(r.seconds)}</span>
          </div>
          <div class="day-bar"><div class="day-bar-fill" style="width:${pct}%;background:${c};color:${c}"></div></div>
        </div>`;
    })
    .join("");
  return `<div class="day-section"><div class="day-prompt">&gt; ${title}</div>${lines}</div>`;
}

async function openDayModal(dateLabel) {
  ensureDayModal();
  dayModal.hidden = false;
  document.body.style.overflow = "hidden";
  dayModalBody.innerHTML = `<div class="day-modal-loading"># loading ${escapeText(dateLabel)}…</div>`;

  let summary;
  try {
    const res = await fetch(`/summary?date=${encodeURIComponent(dateLabel)}`);
    summary = await res.json();
    if (!res.ok) throw new Error(summary.error || "Could not load this day.");
  } catch (error) {
    console.error(error);
    dayModalBody.innerHTML = `<div class="day-modal-loading"># could not load ${escapeText(dateLabel)}</div>`;
    return;
  }

  const agents = breakdownMarkup("agents", summary.by_agent, agentColor);
  const sources = breakdownMarkup("activity", summary.by_source, sourceColor);
  const body = agents + sources || `<div class="day-modal-loading"># no activity recorded</div>`;

  const streak = Math.max(0, Math.round(summary.day_streak || 0));
  const streakBadge = streak > 0
    ? `<span class="day-streak-badge">🔥 ${streak} ${streak === 1 ? "day" : "days"}</span>`
    : "";

  dayModalBody.innerHTML = `
    <div class="day-modal-head">
      <div class="day-modal-title">
        <span class="day-modal-date">${escapeText(formatLongDate(dateLabel))}</span>
        <span class="day-modal-sub">~/ ${escapeText(dateLabel)}</span>
      </div>
      <div class="day-modal-head-right">
        ${streakBadge}
        <button class="icon-button" type="button" data-day-close aria-label="Close">&times;</button>
      </div>
    </div>
    <div class="day-hero">${formatHoursMinutes(summary.total_seconds || 0)}<span class="day-hero-unit">tracked</span></div>
    ${body}
    <div class="day-modal-actions">
      <button class="secondary-button" type="button" data-day-close>Close</button>
      <button class="share-button" type="button" id="day-share">Share on X</button>
    </div>`;

  const shareBtn = dayModalBody.querySelector("#day-share");
  if (shareBtn) {
    shareBtn.addEventListener("click", () => {
      closeDayModal();
      if (typeof window.openShareForDate === "function") {
        window.openShareForDate(dateLabel);
      }
    });
  }
}

// ----- share-card data hooks (used by share.js stays the same) -----

historyForm.addEventListener("submit", (event) => {
  event.preventDefault();
  historyStartDate = historyStartInput.value || null;
  historyEndDate = historyEndInput.value || null;
  historyInputsDirty = false;
  loadHistory();
});

historyStartInput.addEventListener("input", () => {
  historyInputsDirty = true;
});

historyEndInput.addEventListener("input", () => {
  historyInputsDirty = true;
});

refreshHistoryButton.addEventListener("click", () => {
  loadHistory();
});

initializeHistoryRange();
loadHistory();
