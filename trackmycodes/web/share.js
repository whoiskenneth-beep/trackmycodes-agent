(() => {
  const shareButton = document.querySelector("#share-x");
  const shareModal = document.querySelector("#share-modal");
  const shareCanvas = document.querySelector("#share-canvas");
  const shareDownloadButton = document.querySelector("#share-download");
  const shareTweetButton = document.querySelector("#share-tweet");
  const shareCloseButton = document.querySelector("#share-close");
  const shareHint = document.querySelector("#share-hint");
  const shareUsernameInput = document.querySelector("#share-x-username");
  const shareUsernameSaveButton = document.querySelector("#share-save-x");

  let shareSummary = null;
  let shareSettings = null;
  let shareDate = null; // null = today; otherwise "YYYY-MM-DD" for a past day
  let modalCloseStartedOnBackdrop = false;

  function shareTitleCase(value) {
    return String(value || "unknown").replace(/\b\w/g, (letter) => letter.toUpperCase());
  }

  function shareLocalDateLabel(date = new Date()) {
    const year = date.getFullYear();
    const month = String(date.getMonth() + 1).padStart(2, "0");
    const day = String(date.getDate()).padStart(2, "0");
    return `${year}-${month}-${day}`;
  }

  function normalizeXUsername(value) {
    let username = String(value || "").trim();
    username = username.replace(/^https?:\/\/(www\.)?(x|twitter)\.com\//i, "");
    username = username.split(/[/?#]/)[0] || username;
    username = username.replace(/^@+/, "").replace(/[^A-Za-z0-9_]/g, "").slice(0, 15);
    return username ? `@${username}` : "";
  }

  function formatHoursMinutesLabel(seconds) {
    const rounded = Math.max(0, Math.round(seconds || 0));
    const hours = Math.floor(rounded / 3600);
    const minutes = Math.floor((rounded % 3600) / 60);
    return `${hours}h ${String(minutes).padStart(2, "0")}m`;
  }

  function shareCardRows(rows) {
    return (rows || [])
      .filter((row) => (row.seconds || 0) > 0)
      .sort((a, b) => (b.seconds || 0) - (a.seconds || 0))
      .map((row) => ({
        label: shareTitleCase(row.name),
        time: formatHoursMinutesLabel(row.seconds || 0),
      }));
  }

  function shareActivityLabel(name) {
    const labels = {
      input: "User input",
      process: "Agent processing",
      waiting: "Awaiting approvals",
    };
    return labels[String(name || "").toLowerCase()] || shareTitleCase(name);
  }

  function shareActivityRows(rows) {
    return (rows || [])
      .filter((row) => (row.seconds || 0) > 0)
      .sort((a, b) => (b.seconds || 0) - (a.seconds || 0))
      .map((row) => ({
        label: shareActivityLabel(row.name),
        time: formatHoursMinutesLabel(row.seconds || 0),
        seconds: row.seconds || 0,
      }));
  }

  function shareCardData() {
    const summary = shareSummary || {};
    return {
      hero: formatHoursMinutesLabel(summary.total_seconds || 0),
      username: normalizeXUsername(shareSettings?.share?.x_username),
      agents: shareCardRows(summary.by_agent),
      activities: shareActivityRows(summary.by_source),
      date: summary.date || shareLocalDateLabel(),
      // Streak ending on the shown day (0 only when that day had no activity),
      // so a truthy check is enough to gate display.
      streak: Math.max(0, Math.round(summary.day_streak || 0)),
      isToday: summary.is_today !== false,
    };
  }

  function roundRect(ctx, x, y, width, height, radius) {
    ctx.beginPath();
    ctx.moveTo(x + radius, y);
    ctx.arcTo(x + width, y, x + width, y + height, radius);
    ctx.arcTo(x + width, y + height, x, y + height, radius);
    ctx.arcTo(x, y + height, x, y, radius);
    ctx.arcTo(x, y, x + width, y, radius);
    ctx.closePath();
  }

  // Brand type stacks. Terminal keeps its original Inter/system look; the new
  // themes use the dashboard fonts (loaded site-wide via the page's font link).
  const SANS = "Inter, system-ui, -apple-system, 'Segoe UI', sans-serif";
  const MONO = "ui-monospace, 'SF Mono', Menlo, Consolas, monospace";
  const JBM = "'JetBrains Mono', ui-monospace, 'SF Mono', Menlo, Consolas, monospace";
  const BRIC = "'Bricolage Grotesque', system-ui, -apple-system, 'Segoe UI', sans-serif";

  // Canvas text isn't a font "use" that triggers webfont loading, so a card
  // drawn before Bricolage/JetBrains land would silently fall back. Gate the
  // first paint on the specific weights each theme needs. Resolves once.
  let fontsReadyPromise = null;
  function ensureShareFonts() {
    if (fontsReadyPromise) return fontsReadyPromise;
    fontsReadyPromise = (async () => {
      try {
        if (document.fonts && document.fonts.load) {
          const specs = [
            "600 16px 'Bricolage Grotesque'", "700 16px 'Bricolage Grotesque'", "800 16px 'Bricolage Grotesque'",
            "400 16px 'JetBrains Mono'", "500 16px 'JetBrains Mono'", "600 16px 'JetBrains Mono'",
            "700 16px 'JetBrains Mono'", "800 16px 'JetBrains Mono'",
          ];
          await Promise.all(specs.map((s) => document.fonts.load(s)));
          await document.fonts.ready;
        }
      } catch (error) {
        /* fall back to system fonts rather than blocking the share flow */
      }
    })();
    return fontsReadyPromise;
  }

  // Shrink `text` until it fits `maxWidth`; returns the chosen size and leaves
  // ctx.font set. Keeps long durations (e.g. "12h 03m") from overflowing.
  function fitFont(ctx, text, weight, startPx, family, maxWidth) {
    let size = startPx;
    ctx.font = `${weight} ${size}px ${family}`;
    while (size > 12 && ctx.measureText(text).width > maxWidth) {
      size -= 2;
      ctx.font = `${weight} ${size}px ${family}`;
    }
    return size;
  }

  // Small deterministic PRNG so the heatmap texture is stable for a given day
  // (no reshuffle on redraw / theme toggle).
  function seededRand(seed) {
    let h = 2166136261;
    const str = String(seed);
    for (let i = 0; i < str.length; i++) {
      h ^= str.charCodeAt(i);
      h = Math.imul(h, 16777619);
    }
    return () => {
      h += 0x6d2b79f5;
      let t = h;
      t = Math.imul(t ^ (t >>> 15), t | 1);
      t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }

  function setupCanvas(canvas, W, H, S = 2) {
    canvas.width = W * S;
    canvas.height = H * S;
    const ctx = canvas.getContext("2d");
    ctx.setTransform(S, 0, 0, S, 0, 0);
    ctx.clearRect(0, 0, W, H);
    return ctx;
  }

  /* -------- Theme: terminal (original) -------- */
  function drawTerminalCard(canvas, data) {
    const W = 480, PAD = 36;
    const ROW_H = 30, SECTION_GAP = 24, HEADER_H = 24, HERO_BLOCK = 216;

    // Agents show label + duration; activity shows proportional bars (no
    // numbers) so the card isn't an overwhelming wall of durations.
    const sections = [];
    if (data.agents.length) sections.push({ title: "agents", rows: data.agents, mode: "stat" });
    if (data.activities.length) sections.push({ title: "activity", rows: data.activities, mode: "bar" });

    let bodyEnd = HERO_BLOCK;
    for (const section of sections) bodyEnd += HEADER_H + section.rows.length * ROW_H + SECTION_GAP;
    const H = Math.max(320, bodyEnd + 28);
    const ctx = setupCanvas(canvas, W, H);

    ctx.fillStyle = "#0d1117"; roundRect(ctx, 0, 0, W, H, 24); ctx.fill();
    ctx.fillStyle = "#161b22"; roundRect(ctx, 0, 0, W, 56, 24); ctx.fill();
    ctx.fillRect(0, 30, W, 26);

    ["#ff5f56", "#ffbd2e", "#27c93f"].forEach((color, i) => {
      ctx.fillStyle = color; ctx.beginPath(); ctx.arc(PAD + i * 22, 28, 6, 0, Math.PI * 2); ctx.fill();
    });
    ctx.fillStyle = "#6e7681"; ctx.font = `500 13px ${MONO}`; ctx.textAlign = "center";
    ctx.fillText(data.isToday ? "~/today" : `~/${data.date}`, W / 2, 33);
    ctx.textAlign = "left";

    ctx.fillStyle = "#8b949e"; ctx.font = `500 14px ${MONO}`;
    ctx.fillText(`> ${data.username ? `${data.username} locked in` : "locked in"}`, PAD, 104);
    ctx.fillStyle = "#58e08f"; ctx.font = `800 64px ${SANS}`;
    ctx.fillText(data.hero, PAD - 2, 164);
    ctx.fillStyle = "#8b949e"; ctx.font = `500 14px ${MONO}`;
    ctx.fillText("> of AI coding", PAD, 192);

    // Streak badge: a right-aligned pill centered on the hero number's row.
    if (data.streak > 0) {
      const streakText = `🔥 ${data.streak} ${data.streak === 1 ? "day" : "days"}`;
      ctx.font = `600 16px ${MONO}`;
      const padX = 14, badgeH = 34, badgeW = ctx.measureText(streakText).width + padX * 2;
      const badgeX = W - PAD - badgeW, badgeCenterY = 140;
      ctx.fillStyle = "#1c232b"; roundRect(ctx, badgeX, badgeCenterY - badgeH / 2, badgeW, badgeH, badgeH / 2); ctx.fill();
      ctx.fillStyle = "#ffbd2e"; ctx.textBaseline = "middle";
      ctx.fillText(streakText, badgeX + padX, badgeCenterY + 1); ctx.textBaseline = "alphabetic";
    }

    function statRow(label, value, yPos) {
      ctx.fillStyle = "#8b949e"; ctx.font = `500 15px ${MONO}`; ctx.fillText(label, PAD + 14, yPos);
      ctx.fillStyle = "#e6edf3"; ctx.font = `600 15px ${MONO}`; ctx.textAlign = "right";
      ctx.fillText(value, W - PAD, yPos); ctx.textAlign = "left";
    }
    const BAR_W = 150, BAR_H = 8, BAR_X = W - PAD - BAR_W;
    function barRow(label, fraction, yPos) {
      ctx.fillStyle = "#8b949e"; ctx.font = `500 15px ${MONO}`; ctx.fillText(label, PAD + 14, yPos);
      const barY = yPos - 11;
      ctx.fillStyle = "#1c232b"; roundRect(ctx, BAR_X, barY, BAR_W, BAR_H, BAR_H / 2); ctx.fill();
      ctx.fillStyle = "#58e08f"; roundRect(ctx, BAR_X, barY, Math.max(BAR_H, Math.round(BAR_W * fraction)), BAR_H, BAR_H / 2); ctx.fill();
    }

    let y = HERO_BLOCK + 16;
    for (const section of sections) {
      ctx.fillStyle = "#56d364"; ctx.font = `600 13px ${MONO}`; ctx.fillText(`# ${section.title}`, PAD, y);
      y += HEADER_H;
      const maxSeconds = Math.max(...section.rows.map((r) => r.seconds || 0), 1);
      for (const row of section.rows) {
        if (section.mode === "bar") barRow(row.label, (row.seconds || 0) / maxSeconds, y);
        else statRow(row.label, row.time, y);
        y += ROW_H;
      }
      y += SECTION_GAP;
    }

    ctx.fillStyle = "#3d444d"; ctx.font = `500 12px ${MONO}`;
    ctx.fillText(`# ${data.date} - `, PAD, H - 22);
    const prefixW = ctx.measureText(`# ${data.date} - `).width;
    ctx.fillStyle = "#56d364"; ctx.fillText("trackmy.codes", PAD + prefixW, H - 22);
  }

  /* -------- Theme: heatmap (GitHub contribution grid) -------- */
  function drawHeatmapCard(canvas, data) {
    const W = 520, H = 440, PAD = 32;
    const ctx = setupCanvas(canvas, W, H);

    ctx.fillStyle = "#0a0c10"; roundRect(ctx, 0, 0, W, H, 22); ctx.fill();
    ctx.strokeStyle = "#1b212b"; ctx.lineWidth = 1; roundRect(ctx, 0.5, 0.5, W - 1, H - 1, 22); ctx.stroke();

    ctx.fillStyle = "#e9edf3"; ctx.font = `700 16px ${JBM}`;
    ctx.fillText(data.username || "AI coding", PAD, PAD + 18);
    ctx.textAlign = "right"; ctx.fillStyle = "#4b525f"; ctx.font = `500 13px ${JBM}`;
    ctx.fillText(data.date, W - PAD, PAD + 16); ctx.textAlign = "left";

    // Stylised contribution grid: the right-most `streak` columns burn bright
    // (real signal); the rest is a stable per-day texture.
    const levels = ["#11161d", "#0e4429", "#15803d", "#26c95f", "#46e58f"];
    const cols = 20, rows = 7, gap = 4;
    const cell = (W - PAD * 2 - (cols - 1) * gap) / cols;
    const gx = PAD, gy = 74;
    const rand = seededRand(data.date + "|" + data.streak);
    const lit = Math.min(data.streak, cols);
    for (let c = 0; c < cols; c++) {
      for (let r = 0; r < rows; r++) {
        let lvl;
        const fromEnd = cols - 1 - c;
        if (data.streak > 0 && fromEnd < lit) {
          lvl = 3 + ((r + c) % 2);
        } else {
          const n = rand();
          lvl = n > 0.82 ? 4 : n > 0.6 ? 3 : n > 0.4 ? 2 : n > 0.22 ? 1 : 0;
        }
        ctx.fillStyle = levels[lvl];
        roundRect(ctx, gx + c * (cell + gap), gy + r * (cell + gap), cell, cell, 3); ctx.fill();
      }
    }
    const gridBottom = gy + rows * (cell + gap) + 6;

    ctx.fillStyle = "#4b525f"; ctx.font = `500 11px ${JBM}`;
    ctx.fillText("Less", PAD, gridBottom + 16);
    let lx = PAD + 34;
    for (let i = 0; i < levels.length; i++) { ctx.fillStyle = levels[i]; roundRect(ctx, lx, gridBottom + 6, 11, 11, 3); ctx.fill(); lx += 15; }
    ctx.fillStyle = "#4b525f"; ctx.fillText("More", lx + 4, gridBottom + 16);

    const hy = gridBottom + 70;
    let pillLeft = W - PAD;
    if (data.streak > 0) {
      const st = `🔥 ${data.streak} day streak`;
      ctx.font = `600 15px ${JBM}`;
      const sp = 14, sh = 34, sw = ctx.measureText(st).width + sp * 2;
      pillLeft = W - PAD - sw;
      ctx.fillStyle = "rgba(224,168,54,.12)"; roundRect(ctx, pillLeft, hy - 40, sw, sh, sh / 2); ctx.fill();
      ctx.strokeStyle = "rgba(224,168,54,.4)"; roundRect(ctx, pillLeft, hy - 40, sw, sh, sh / 2); ctx.stroke();
      ctx.fillStyle = "#e0a836"; ctx.textBaseline = "middle";
      ctx.fillText(st, pillLeft + sp, hy - 40 + sh / 2 + 1); ctx.textBaseline = "alphabetic";
    }

    ctx.fillStyle = "#46e58f";
    fitFont(ctx, data.hero, 800, 60, BRIC, pillLeft - PAD - 16);
    ctx.fillText(data.hero, PAD - 2, hy);
    ctx.fillStyle = "#79808f"; ctx.font = `500 14px ${JBM}`;
    ctx.fillText(data.isToday ? "of AI coding today" : "of AI coding", PAD, hy + 26);

    ctx.textAlign = "right"; ctx.fillStyle = "#2bd47f"; ctx.font = `600 13px ${JBM}`;
    ctx.fillText("trackmy.codes", W - PAD, H - 24); ctx.textAlign = "left";
  }

  /* -------- Theme: brutalist (acid block, offset shadow) -------- */
  function drawBrutalistCard(canvas, data) {
    const W = 480, H = 560, M = 22, PAD = 34;
    const ctx = setupCanvas(canvas, W, H);
    const cardX = M, cardY = M, cardW = W - M * 2, cardH = H - M * 2;
    const ix = cardX + PAD, iw = cardW - PAD * 2, INK = "#04130b";

    ctx.fillStyle = "#0a0c10"; roundRect(ctx, 0, 0, W, H, 22); ctx.fill();
    ctx.save(); roundRect(ctx, 0, 0, W, H, 22); ctx.clip();

    ctx.fillStyle = INK; ctx.fillRect(cardX + 12, cardY + 14, cardW, cardH);
    ctx.fillStyle = "#2bd47f"; ctx.fillRect(cardX, cardY, cardW, cardH);
    ctx.strokeStyle = INK; ctx.lineWidth = 3.5; ctx.strokeRect(cardX + 1.75, cardY + 1.75, cardW - 3.5, cardH - 3.5);

    ctx.fillStyle = INK; ctx.fillRect(cardX, cardY + 56, cardW, 3);
    ctx.font = `700 13px ${JBM}`;
    ctx.fillText((data.username || "trackmy.codes").toUpperCase(), ix, cardY + 38);
    ctx.textAlign = "right"; ctx.fillText("AI CODING LOG", cardX + cardW - PAD, cardY + 38); ctx.textAlign = "left";

    ctx.font = `800 70px ${BRIC}`;
    ctx.fillText("LOCKED", ix - 2, cardY + 150);
    ctx.fillText("IN.", ix - 2, cardY + 218);

    const ny = cardY + 250, nh = 132;
    ctx.fillStyle = INK; ctx.fillRect(ix, ny, iw, nh);
    ctx.fillStyle = "#2bd47f"; ctx.textAlign = "center"; ctx.textBaseline = "middle";
    fitFont(ctx, data.hero, 800, 92, BRIC, iw - 28);
    ctx.fillText(data.hero, cardX + cardW / 2, ny + nh / 2 + 4);
    ctx.textBaseline = "alphabetic"; ctx.textAlign = "left";
    ctx.fillStyle = "#2bd47f"; ctx.font = `700 12px ${JBM}`;
    ctx.fillText(data.isToday ? "OF AI CODING — TODAY" : "OF AI CODING — " + data.date, ix + 12, ny + nh - 14);

    const ry = ny + nh + 40;
    if (data.streak > 0) {
      ctx.fillStyle = INK; ctx.fillRect(ix, ry - 26, 64, 64);
      ctx.fillStyle = "#2bd47f"; ctx.font = `800 30px ${BRIC}`; ctx.textAlign = "center";
      ctx.fillText(String(data.streak), ix + 32, ry + 8); ctx.textAlign = "left";
      ctx.fillStyle = INK; ctx.font = `700 12px ${JBM}`;
      ctx.fillText("DAY", ix + 78, ry - 4); ctx.fillText("STREAK", ix + 78, ry + 12);
      if (data.agents.length) { ctx.font = `400 12px ${JBM}`; ctx.fillText(`top: ${data.agents[0].label} (${data.agents[0].time})`, ix + 78, ry + 30); }
    } else if (data.agents.length) {
      ctx.fillStyle = INK; ctx.font = `700 13px ${JBM}`; ctx.fillText("TOP AGENT", ix, ry - 4);
      ctx.font = `400 13px ${JBM}`; ctx.fillText(`${data.agents[0].label} — ${data.agents[0].time}`, ix, ry + 16);
    }

    ctx.fillStyle = INK; ctx.fillRect(cardX, cardY + cardH - 46, cardW, 3);
    ctx.font = `700 14px ${JBM}`; ctx.fillText("TRACKMY.CODES", ix, cardY + cardH - 22);
    ctx.textAlign = "right"; ctx.font = `400 12px ${JBM}`;
    ctx.fillText(data.date, cardX + cardW - PAD, cardY + cardH - 22); ctx.textAlign = "left";

    ctx.strokeStyle = "#3a4a40"; ctx.lineWidth = 1.5;
    const cm = 10;
    [[M, M, 1, 1], [W - M, M, -1, 1], [M, H - M, 1, -1], [W - M, H - M, -1, -1]].forEach(([x, y, sx, sy]) => {
      ctx.beginPath(); ctx.moveTo(x - sx * cm, y); ctx.lineTo(x + sx * 2, y);
      ctx.moveTo(x, y - sy * cm); ctx.lineTo(x, y + sy * 2); ctx.stroke();
    });
    ctx.restore();
  }

  const THEMES = {
    terminal: { label: "Terminal", draw: drawTerminalCard },
    heatmap: { label: "Heatmap", draw: drawHeatmapCard },
    brutalist: { label: "Brutalist", draw: drawBrutalistCard },
  };
  const THEME_KEY = "tmc.shareTheme";
  function loadTheme() {
    try {
      const stored = localStorage.getItem(THEME_KEY);
      if (stored && THEMES[stored]) return stored;
    } catch (error) { /* ignore */ }
    return "terminal";
  }
  let currentTheme = loadTheme();

  function syncThemeButtons() {
    document.querySelectorAll(".share-theme").forEach((btn) => {
      const on = btn.dataset.theme === currentTheme;
      btn.classList.toggle("is-active", on);
      btn.setAttribute("aria-selected", on ? "true" : "false");
    });
  }

  function syncShareUsernameInput() {
    if (shareUsernameInput) {
      shareUsernameInput.value = shareSettings?.share?.x_username || "";
    }
  }

  async function saveShareUsername({ silent = false } = {}) {
    if (!shareUsernameInput) return;
    const xUsername = normalizeXUsername(shareUsernameInput.value);
    shareUsernameInput.value = xUsername;
    const saved = normalizeXUsername(shareSettings?.share?.x_username);
    if (xUsername === saved) return;
    const response = await fetch("/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ share: { x_username: xUsername } }),
    });
    if (!response.ok) throw new Error("Could not save X handle.");
    shareSettings = await response.json();
    if (shareCanvas && shareCanvas.width > 0) drawShareCard(shareCanvas);
    if (!silent) setShareHint("X handle saved.");
  }

  function setShareTheme(theme) {
    if (!THEMES[theme]) return;
    currentTheme = theme;
    try { localStorage.setItem(THEME_KEY, theme); } catch (error) { /* ignore */ }
    syncThemeButtons();
    if (shareCanvas) drawShareCard(shareCanvas);
  }

  function drawShareCard(canvas) {
    (THEMES[currentTheme] || THEMES.terminal).draw(canvas, shareCardData());
  }

  async function loadShareData() {
    const summaryUrl = shareDate ? `/summary?date=${encodeURIComponent(shareDate)}` : "/summary/today";
    const [summaryResponse, settingsResponse] = await Promise.all([
      fetch(summaryUrl),
      fetch("/settings"),
    ]);
    const summary = await summaryResponse.json();
    if (!summaryResponse.ok) {
      throw new Error(summary.error || "Could not load share data.");
    }
    shareSummary = summary;
    shareSettings = settingsResponse.ok ? await settingsResponse.json() : {};
  }

  function setShareHint(message) {
    if (shareHint) shareHint.textContent = message;
  }

  async function openShareModal(dateLabel) {
    // Force a fresh fetch when the requested day differs from what's cached.
    const requested = typeof dateLabel === "string" ? dateLabel : null;
    if (requested !== shareDate) {
      shareDate = requested;
      shareSummary = null;
    }
    try {
      setShareHint("Preparing your share card...");
      await Promise.all([loadShareData(), ensureShareFonts()]);
      if (!shareModal || !shareCanvas) {
        await shareOnX();
        return;
      }
      syncThemeButtons();
      syncShareUsernameInput();
      drawShareCard(shareCanvas);
      setShareHint("Share on X copies the card so you can paste it into your post.");
      shareModal.hidden = false;
      document.body.style.overflow = "hidden";
    } catch (error) {
      console.error(error);
      setShareHint("Could not prepare the share card.");
    }
  }

  function closeShareModal() {
    if (!shareModal) return;
    shareModal.hidden = true;
    document.body.style.overflow = "";
    modalCloseStartedOnBackdrop = false;
  }

  function isModalBackdropTarget(target) {
    return target === shareModal || target?.dataset?.shareClose !== undefined;
  }

  function shareCardBlob() {
    if (!shareCanvas) return Promise.resolve(null);
    return new Promise((resolve) => {
      shareCanvas.toBlob((blob) => resolve(blob), "image/png");
    });
  }

  function shareCardFilename() {
    return `trackmycodes-${shareCardData().date}.png`;
  }

  function shareCardText() {
    const data = shareCardData();
    const isToday = shareSummary?.is_today !== false;
    const when = isToday ? "today" : `on ${data.date}`;
    return `Locked in ${data.hero} of AI coding ${when} - trackmy.codes`;
  }

  function saveBlob(blob, filename) {
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  async function downloadShareCard() {
    if (!shareSummary) await loadShareData();
    await ensureShareFonts();
    await saveShareUsername({ silent: true });
    if (shareCanvas && shareCanvas.width === 0) drawShareCard(shareCanvas);
    const blob = await shareCardBlob();
    if (blob) saveBlob(blob, shareCardFilename());
  }

  function openTweetIntent(text) {
    const url = new URL("https://twitter.com/intent/tweet");
    url.searchParams.set("text", text);
    window.open(url.toString(), "_blank", "noopener,noreferrer");
  }

  function nativeShareBridge() {
    return window.webkit?.messageHandlers?.trackmycodesShare;
  }

  function isMobile() {
    return (
      typeof navigator !== "undefined" &&
      /Android|iPhone|iPad|iPod/i.test(navigator.userAgent || "")
    );
  }

  async function copyBlobToClipboard(blob) {
    if (
      typeof navigator === "undefined" ||
      !navigator.clipboard ||
      !navigator.clipboard.write ||
      typeof ClipboardItem === "undefined"
    ) {
      return false;
    }
    try {
      await navigator.clipboard.write([new ClipboardItem({ "image/png": blob })]);
      return true;
    } catch (error) {
      return false;
    }
  }

  async function shareOnX() {
    if (!shareSummary) await loadShareData();
    await ensureShareFonts();
    await saveShareUsername({ silent: true });
    if (shareCanvas && shareCanvas.width === 0) drawShareCard(shareCanvas);
    const text = shareCardText();
    const nativeBridge = nativeShareBridge();
    if (nativeBridge && shareCanvas) {
      setShareHint("Card copied. Paste it into the X post.");
      nativeBridge.postMessage({
        text,
        imageDataUrl: shareCanvas.toDataURL("image/png"),
      });
      return;
    }
    const blob = await shareCardBlob();
    if (!blob) {
      openTweetIntent(text);
      return;
    }

    if (isMobile() && navigator.canShare) {
      const file = new File([blob], shareCardFilename(), { type: "image/png" });
      if (navigator.canShare({ files: [file] })) {
        try {
          await navigator.share({ files: [file], text });
          return;
        } catch (error) {
          if (error && error.name === "AbortError") return;
        }
      }
    }

    const copied = await copyBlobToClipboard(blob);
    if (copied) {
      setShareHint("Card copied. Paste it into the X post.");
      openTweetIntent(`Press Ctrl+V (Cmd+V on Mac) to paste your card image\n\n${text}`);
    } else {
      saveBlob(blob, shareCardFilename());
      setShareHint("Image downloaded. Drop it into the X post that just opened.");
      openTweetIntent(text);
    }
  }

  if (shareButton) shareButton.addEventListener("click", () => openShareModal());
  // Let other scripts (e.g. history.js) open the card for a specific day.
  window.openShareForDate = (dateLabel) => openShareModal(dateLabel);
  if (shareModal) {
    shareDownloadButton?.addEventListener("click", downloadShareCard);
    shareTweetButton?.addEventListener("click", shareOnX);
    shareCloseButton?.addEventListener("click", closeShareModal);
    shareUsernameSaveButton?.addEventListener("click", () => {
      saveShareUsername().catch((error) => {
        console.error(error);
        setShareHint("Could not save X handle.");
      });
    });
    shareUsernameInput?.addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        event.preventDefault();
        saveShareUsername().catch((error) => {
          console.error(error);
          setShareHint("Could not save X handle.");
        });
      }
    });
    shareModal.addEventListener("pointerdown", (event) => {
      modalCloseStartedOnBackdrop = isModalBackdropTarget(event.target);
    });
    shareModal.addEventListener("click", (event) => {
      if (modalCloseStartedOnBackdrop && isModalBackdropTarget(event.target)) {
        closeShareModal();
      }
      modalCloseStartedOnBackdrop = false;
    });
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && !shareModal.hidden) closeShareModal();
    });
  }
  document.querySelectorAll(".share-theme").forEach((btn) => {
    btn.addEventListener("click", () => setShareTheme(btn.dataset.theme));
  });
  syncThemeButtons();

  if (new URLSearchParams(window.location.search).get("share") === "1") {
    openShareModal();
    window.history.replaceState({}, "", window.location.pathname);
  }
})();
