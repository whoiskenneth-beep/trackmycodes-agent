const totalTime = document.querySelector("#total-time");
const totalTimeLabel = document.querySelector("#total-time-label");
const dayStreak = document.querySelector("#day-streak");
const statusTrackingList = document.querySelector("#status-tracking-list");
const agentList = document.querySelector("#agent-list");
const sourceList = document.querySelector("#source-list");
const eventList = document.querySelector("#event-list");
const refreshButton = document.querySelector("#refresh");
const licenseBanner = document.querySelector("#license-banner");
const deleteDataButton = document.querySelector("#delete-data");
const TRACKED_AGENTS = ["codex", "claude", "cursor", "antigravity"];

let latestSummary = null;
let latestSummaryReceivedAt = Date.now();

function formatDuration(seconds) {
  const rounded = Math.max(0, Math.round(seconds || 0));
  const hours = Math.floor(rounded / 3600);
  const minutes = Math.floor((rounded % 3600) / 60);
  const secs = rounded % 60;
  if (hours > 0) return `${hours}h ${minutes}m`;
  if (minutes > 0) return `${minutes}m`;
  return `${secs}s`;
}

function formatClock(seconds) {
  const rounded = Math.max(0, Math.floor(seconds || 0));
  const hours = Math.floor(rounded / 3600);
  const minutes = Math.floor((rounded % 3600) / 60);
  const secs = rounded % 60;
  return [hours, minutes, secs].map((part) => String(part).padStart(2, "0")).join(":");
}

function formatTime(value) {
  if (!value) return "";
  return new Intl.DateTimeFormat([], {
    hour: "numeric",
    minute: "2-digit",
  }).format(new Date(value));
}

function liveSummarySeconds() {
  if (!latestSummary) {
    return { active: 0 };
  }

  const elapsed = Math.max(0, (Date.now() - latestSummaryReceivedAt) / 1000);
  const isToday = latestSummary.is_today !== false;
  const isTracking = isToday && Boolean(latestSummary.status_is_tracking ?? latestSummary.is_tracking);
  const totalSeconds = latestSummary.status_total_seconds ?? latestSummary.total_seconds;
  const active = totalSeconds + (isTracking ? elapsed : 0);
  return { active };
}

function titleCase(value) {
  return String(value || "unknown").replace(/\b\w/g, (letter) => letter.toUpperCase());
}

function liveInputStatus(input) {
  if (!input) return null;

  const elapsedSinceLoad =
    latestSummary?.is_today === false ? 0 : Math.max(0, (Date.now() - latestSummaryReceivedAt) / 1000);
  const elapsed = Math.max(0, (input.elapsed_seconds || 0) + elapsedSinceLoad);
  const timeout = Math.max(0, input.timeout_seconds || 0);
  const remaining = Math.max(0, timeout - elapsed);
  return {
    ...input,
    elapsed_seconds: elapsed,
    remaining_seconds: remaining,
    is_active: remaining > 0,
  };
}

function inputStatusForAgent(agent) {
  const inputStatuses = latestSummary?.input_statuses || {};
  if (inputStatuses[agent]) return liveInputStatus(inputStatuses[agent]);

  const input = latestSummary?.input_status;
  if (input?.agent === agent) return liveInputStatus(input);
  return null;
}

function liveAgentSeconds(status) {
  const elapsedSinceLoad =
    latestSummary?.is_today === false ? 0 : Math.max(0, (Date.now() - latestSummaryReceivedAt) / 1000);
  return (status.total_seconds || 0) + (status.is_tracking ? elapsedSinceLoad : 0);
}

function formatStreak(days) {
  const count = Number(days) || 0;
  return `🔥 ${count} ${count === 1 ? "day" : "days"}`;
}

function renderLiveTimers() {
  const { active } = liveSummarySeconds();
  totalTime.textContent = formatClock(active);
  totalTimeLabel.textContent = latestSummary?.is_today === false ? "Tracked" : "Tracked today";
  renderAgentStatuses();
}

function renderAgentStatuses() {
  statusTrackingList.replaceChildren();
  const statusRows = new Map((latestSummary?.agent_statuses || []).map((row) => [row.name, row]));

  for (const agent of TRACKED_AGENTS) {
    const status = statusRows.get(agent) || {
      name: agent,
      is_tracking: false,
      active_sources: [],
      total_seconds: 0,
      activities: [],
      input_status: null,
    };
    const input = inputStatusForAgent(agent) || liveInputStatus(status.input_status);
    const activeSources = status.active_sources || [];
    const state = status.is_tracking ? "Tracking" : input?.is_active ? "Input" : "Idle";
    const stateClass = status.is_tracking ? "is-tracking" : input?.is_active ? "is-input" : "is-idle";

    const card = document.createElement("article");
    card.className = "panel agent-status-card";

    const header = document.createElement("div");
    header.className = "agent-status-header";

    const title = document.createElement("strong");
    title.textContent = `${titleCase(agent)} Status Tracking`;

    const badge = document.createElement("span");
    badge.className = `status-badge ${stateClass}`;
    badge.textContent = state;

    header.append(title, badge);

    const detail = document.createElement("div");
    detail.className = "agent-status-detail";
    detail.textContent =
      activeSources.length > 0 ? `Active via ${activeSources.join(", ")}` : "No active heartbeat";

    const inputLine = document.createElement("div");
    inputLine.className = "agent-input-detail";
    if (!input) {
      inputLine.textContent = "No typing observed yet";
    } else if (input.is_active) {
      inputLine.textContent = `Input timeout in ${formatClock(input.remaining_seconds)}`;
    } else {
      inputLine.textContent = `Last input idle for ${formatClock(input.elapsed_seconds)}`;
    }

    const footer = document.createElement("div");
    footer.className = "agent-status-footer";

    const total = document.createElement("span");
    total.textContent = `${latestSummary?.is_today === false ? "Tracked" : "Tracked today"} ${formatClock(liveAgentSeconds(status))}`;

    const activities = document.createElement("span");
    const activityNames = (status.activities || []).map(
      (activity) => `${activity.name} ${formatDuration(activity.seconds)}`,
    );
    activities.textContent =
      activityNames.length > 0 ? `Activities ${activityNames.join(", ")}` : "Activities none";

    footer.append(total, activities);
    card.append(header, detail, inputLine, footer);
    statusTrackingList.appendChild(card);
  }
}

function empty(message) {
  const node = document.createElement("div");
  node.className = "empty";
  node.textContent = message;
  return node;
}

function renderBars(container, rows, emptyMessage) {
  container.replaceChildren();
  if (!rows || rows.length === 0) {
    container.appendChild(empty(emptyMessage));
    return;
  }

  const max = Math.max(...rows.map((row) => row.seconds), 1);
  for (const row of rows) {
    const wrapper = document.createElement("div");
    wrapper.className = "bar-row";

    const line = document.createElement("div");
    line.className = "item-line";

    const name = document.createElement("span");
    name.className = "item-name";
    name.textContent = row.name;
    name.title = row.name;

    const duration = document.createElement("span");
    duration.className = "item-time";
    duration.textContent = formatDuration(row.seconds);

    const track = document.createElement("div");
    track.className = "bar-track";

    const fill = document.createElement("div");
    fill.className = "bar-fill";
    fill.style.setProperty("--width", `${Math.max(4, (row.seconds / max) * 100)}%`);

    line.append(name, duration);
    track.appendChild(fill);
    wrapper.append(line, track);
    container.appendChild(wrapper);
  }
}

function renderEvents(payload) {
  eventList.replaceChildren();
  const events = payload.events || [];
  if (events.length === 0) {
    eventList.appendChild(empty("No recent raw events."));
    return;
  }

  for (const event of events.slice(0, 12)) {
    const row = document.createElement("div");
    row.className = "event-row";

    const title = document.createElement("strong");
    title.textContent = `${event.type} - ${event.agent}`;

    const meta = document.createElement("span");
    meta.className = "item-meta";
    meta.textContent = `${formatTime(event.occurred_at)} - ${event.source} - ${event.bucket_id || "no bucket"}`;

    row.append(title, meta);
    eventList.appendChild(row);
  }
}

function renderLicenseBanner(license) {
  if (!licenseBanner) return;
  if (!license || license.entitled) {
    licenseBanner.hidden = true;
    licenseBanner.textContent = "";
    return;
  }
  licenseBanner.hidden = false;
  licenseBanner.textContent = license.message || "Activate TrackMyCodes to keep recording new activity.";
}

async function loadLicenseBanner() {
  try {
    const response = await fetch("/license");
    renderLicenseBanner(await response.json());
  } catch (error) {
    console.error(error);
    renderLicenseBanner(null);
  }
}

async function load() {
  const [summaryResponse, eventsResponse] = await Promise.all([
    fetch("/summary/today"),
    fetch("/events/recent?limit=30"),
  ]);
  const summary = await summaryResponse.json();
  if (!summaryResponse.ok) {
    throw new Error(summary.error || "Could not load summary.");
  }
  const events = await eventsResponse.json();
  latestSummary = summary;
  latestSummaryReceivedAt = Date.now();

  renderLiveTimers();
  dayStreak.textContent = formatStreak(summary.day_streak);

  renderBars(agentList, summary.by_agent, "No agent breakdown yet.");
  renderBars(sourceList, summary.by_source, "No source breakdown yet.");
  renderEvents(events);
  await loadLicenseBanner();
}

refreshButton.addEventListener("click", () => {
  load().catch(console.error);
});

deleteDataButton?.addEventListener("click", async () => {
  if (!window.confirm("Delete all local TrackMyCodes activity data?")) return;
  try {
    const response = await fetch("/data/delete", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: "{}",
    });
    if (!response.ok) throw new Error("Could not delete activity data.");
    await load();
  } catch (error) {
    console.error(error);
    eventList.replaceChildren(empty("Could not delete local activity data."));
  }
});

load().catch((error) => {
  console.error(error);
  eventList.replaceChildren(empty("Could not load the local TrackMyCodes API."));
});

setInterval(() => {
  load().catch(console.error);
}, 5000);

setInterval(renderLiveTimers, 1000);
