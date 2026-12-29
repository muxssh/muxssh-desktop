(function () {
  const t = (key, vars) => window.MuxI18n.t(key, vars);

  const state = {
    hosts: [],
    keys: [],
    snippets: [],
    preferences: {
      theme_id: "tokyoNight",
      font_size: 14,
      line_height: 1.15,
      keep_alive_seconds: 25,
      app_language: "system",
      image_path_format: "plain",
      scrollback: 10000,
      layout_mode: "1x1",
      copy_on_select: true,
      right_click_paste: true,
      voice_provider: "siliconflow",
      voice_base_url: "https://api.siliconflow.cn/v1",
      voice_model: "FunAudioLLM/SenseVoiceSmall",
      voice_polish_enabled: false,
      voice_polish_model: "Qwen/Qwen2.5-7B-Instruct",
      voice_prompt: "SSH, tmux, git, Python, Swift, Docker, ProxyJump, Codex, Claude Code, Linux, macOS, Windows",
      check_updates: true,
    },
    themes: {},
    savedWorkspaceTabs: [],
    sessions: [],
    activeSessionId: null,
    paneSlots: [null, null, null, null],
    focusedSlotIndex: 0,
    pendingNewTabSlotIndex: null,
    prevLayoutBeforeZoom: null,
    searchCaseSensitive: false,
    searchRegex: false,
    searchResult: { index: -1, count: 0 },
    historyPanelSessionId: null,
    tmuxCopyModeActiveSid: null,
    keyringAvailable: false,
    voiceHasApiKey: false,
    voicePresets: {},
    voiceStatus: "idle", // "idle" | "recording" | "transcribing"
    appVersion: "1.3.2",
    updateStatus: null,
    updateDismissed: false,
    updateUpgrading: false,
    updateNeedsRestart: false,
    shownTofuKey: null,
    uploadingImage: false,
    sftpDirs: {},
    sftpShowHidden: false,
  };

  // Per-session runtime: { term, fitAddon, searchAddon, ws, paneEl, activity, ... }
  const runtimes = new Map();
  let draggedSessionId = null;
  let toastTimer = null;
  let selectionCopyTimer = null;
  let fontZoomSaveTimer = null;
  let lastCopiedSelection = "";
  let lastStageSignature = "";

  const $ = (id) => document.getElementById(id);

  function showToast(msg) {
    const el = $("toast");
    el.textContent = msg;
    el.classList.add("visible");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.remove("visible"), 2600);
  }

  async function api(path, options = {}) {
    const headers = { ...(options.headers || {}) };
    if (options.json !== undefined) {
      headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(options.json);
      delete options.json;
    }
    const resp = await fetch(path, {
      credentials: "same-origin",
      ...options,
      headers,
    });
    const text = await resp.text();
    let data = {};
    try {
      data = text ? JSON.parse(text) : {};
    } catch {
      data = { error: text };
    }
    if (!resp.ok) {
      throw new Error(data.error || `HTTP ${resp.status}`);
    }
    return data;
  }

  function b64ToBytes(b64) {
    const bin = atob(b64);
    const out = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) {
      out[i] = bin.charCodeAt(i);
    }
    return out;
  }

  function escapeHtml(str) {
    return String(str)
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;");
  }

  async function copyTextToClipboard(text) {
    if (!text) return false;
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(text);
        return true;
      }
    } catch {
      // Fall through to execCommand fallback when Clipboard API rejects outside active gesture
    }
    const prevActive = document.activeElement;
    try {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.setAttribute("readonly", "");
      ta.style.position = "fixed";
      ta.style.left = "-9999px";
      ta.style.top = "0";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.focus({ preventScroll: true });
      ta.select();
      const ok = document.execCommand("copy");
      ta.remove();
      return !!ok;
    } catch {
      return false;
    } finally {
      if (prevActive && typeof prevActive.focus === "function") {
        try {
          prevActive.focus({ preventScroll: true });
        } catch {}
      }
    }
  }

  function getActiveSession() {
    return state.sessions.find((s) => s.id === state.activeSessionId) || null;
  }

  function getCurrentXtermTheme() {
    const theme = state.themes[state.preferences.theme_id] || state.themes.tokyoNight;
    return theme ? theme.xterm : undefined;
  }

  function applyLocalizationAndStaticLabels() {
    window.MuxI18n.setLanguage(state.preferences.app_language);
    $("btn-hosts").textContent = t("hosts");
    $("btn-new-tab").textContent = "+ " + t("newTab");
    $("btn-search").textContent = t("search");
    $("btn-search").title = "Ctrl+Shift+F";
    $("btn-search-all").textContent = t("searchAll");
    $("btn-search-all").title = t("searchAllTooltip");
    $("btn-history-live").textContent = t("backToLive");
    $("search-input").placeholder = t("searchPlaceholder");
    $("btn-upload-image").textContent = t("uploadImage");
    $("btn-upload-image").title = t("uploadImageTooltip");
    $("btn-files").textContent = t("files");
    $("btn-files").title = t("filesTooltip");
    updateVoiceButtonUI();
    $("btn-voice").title = t("voiceTooltip");
    $("btn-snippets").textContent = t("snippets");
    $("btn-tmux").textContent = t("tmux");
    $("btn-keys").textContent = t("keys");
    $("btn-settings").textContent = t("settings");
    $("btn-lang-quick").textContent = window.MuxI18n.resolveLang() === "zh-Hans" ? "中/EN" : "EN/中";

    const layoutTitles = {
      "1x1": t("layout1x1"),
      "1x2": t("layout1x2"),
      "2x1": t("layout2x1"),
      "2x2": t("layout2x2"),
    };
    document.querySelectorAll(".layout-btn").forEach((btn) => {
      const m = btn.getAttribute("data-layout");
      btn.title = layoutTitles[m] || m;
      btn.classList.toggle("active", m === (state.preferences.layout_mode || "1x1"));
    });

    $("welcome-title").textContent = t("welcomeTitle");
    $("welcome-subtitle").textContent = t("welcomeSubtitle");
    $("btn-welcome-hosts").textContent = t("openHosts");
    $("welcome-ios-hint").textContent = t("welcomeIosHint");
    $("welcome-ios-link").textContent = t("welcomeIosCta");
    $("btn-welcome-restore").textContent = t("restoreWorkspace", {
      count: state.savedWorkspaceTabs.length,
    });
    $("btn-welcome-restore").classList.toggle("hidden", state.savedWorkspaceTabs.length === 0);

    $("drop-overlay").textContent = t("dropImageHint");
    $("btn-banner-tofu").textContent = t("verifyFingerprint");
    $("btn-banner-password").textContent = t("enterPasswordPrompt");
    $("btn-banner-reconnect").textContent = t("reconnect");
    renderUpdateBanner();
  }

  function renderUpdateBanner() {
    const banner = $("update-banner");
    if (!banner) return;
    const st = state.updateStatus;
    const show = !state.updateDismissed && st && (st.update_available || state.updateNeedsRestart);
    banner.classList.toggle("hidden", !show);
    if (!show) return;

    const latest = st.latest_version || "";
    const current = st.current_version || state.appVersion;
    const txt = $("update-banner-text");
    const btnUpgrade = $("btn-update-upgrade");
    const btnRestart = $("btn-update-restart");
    const btnCopy = $("btn-update-copy");
    const btnNotes = $("btn-update-notes");

    btnCopy.textContent = t("updateCopyCmd");
    btnNotes.textContent = t("updateReleaseNotes");
    btnNotes.href = st.release_url || "https://github.com/muxssh/muxssh-desktop/releases/latest";

    if (state.updateNeedsRestart) {
      txt.textContent = t("updateUpgradedPrompt", { latest });
      btnUpgrade.classList.add("hidden");
      btnRestart.classList.remove("hidden");
      btnRestart.textContent = t("updateRestartNow");
      btnCopy.classList.add("hidden");
    } else {
      txt.textContent = t("updateAvailableText", { latest, current });
      btnRestart.classList.add("hidden");
      btnCopy.classList.remove("hidden");
      if (st.can_self_upgrade) {
        btnUpgrade.classList.remove("hidden");
        btnUpgrade.disabled = state.updateUpgrading;
        btnUpgrade.textContent = state.updateUpgrading ? t("updateUpgrading") : t("updateUpgradeNow");
      } else {
        btnUpgrade.classList.add("hidden");
      }
    }
  }

  async function checkForUpdates(force = false, showFeedback = false) {
    try {
      const st = await api(`/api/update/status${force ? "?force=1" : ""}`);
      state.updateStatus = st;
      if (st.update_available) {
        state.updateDismissed = false;
      }
      renderUpdateBanner();
      if (showFeedback) {
        if (st.error) {
          showToast(t("updateCheckFailed"));
        } else if (st.update_available) {
          showToast(t("updateAvailableText", { latest: st.latest_version, current: st.current_version }));
        } else {
          showToast(t("updateUpToDate", { version: st.current_version }));
        }
      }
    } catch (_) {
      if (showFeedback) showToast(t("updateCheckFailed"));
    }
  }

  function applyPreferencesToTerminals() {
    const xtermTheme = getCurrentXtermTheme();
    for (const rt of runtimes.values()) {
      rt.term.options.fontSize = state.preferences.font_size;
      rt.term.options.lineHeight = state.preferences.line_height;
      rt.term.options.scrollback = state.preferences.scrollback;
      if (xtermTheme) {
        rt.term.options.theme = xtermTheme;
        rt.paneEl.style.background = xtermTheme.background;
      }
    }
    fitVisibleRuntimes();
  }

  function fitVisibleRuntimes() {
    const count = slotCountForLayout(state.preferences.layout_mode);
    for (let i = 0; i < count; i++) {
      const sid = state.paneSlots[i];
      if (!sid) continue;
      const rt = runtimes.get(sid);
      if (rt && rt.paneEl.parentElement && rt.paneEl.parentElement.id !== "pane-parking") {
        fitRuntime(rt);
      }
    }
  }

  function slotCountForLayout(mode) {
    if (mode === "1x2" || mode === "2x1") return 2;
    if (mode === "2x2") return 4;
    return 1;
  }

  function reconcilePaneSlots() {
    const validIds = new Set(state.sessions.map((s) => s.id));
    for (let i = 0; i < 4; i++) {
      if (state.paneSlots[i] && !validIds.has(state.paneSlots[i])) {
        state.paneSlots[i] = null;
      }
    }
    const seen = new Set();
    for (let i = 0; i < 4; i++) {
      const sid = state.paneSlots[i];
      if (sid) {
        if (seen.has(sid)) {
          state.paneSlots[i] = null;
        } else {
          seen.add(sid);
        }
      }
    }

    const mode = state.preferences.layout_mode || "1x1";
    const count = slotCountForLayout(mode);
    if (state.focusedSlotIndex >= count || state.focusedSlotIndex < 0) {
      state.focusedSlotIndex = 0;
    }

    if (count === 1) {
      if (state.activeSessionId && validIds.has(state.activeSessionId)) {
        state.paneSlots[0] = state.activeSessionId;
      } else if (!state.paneSlots[0] && state.sessions.length) {
        state.paneSlots[0] = state.sessions[0].id;
      }
      state.focusedSlotIndex = 0;
      state.activeSessionId = state.paneSlots[0];
      return;
    }

    // Multi-pane mode: auto-fill empty visible slots with unassigned open sessions
    const assignedVisible = new Set();
    for (let i = 0; i < count; i++) {
      if (state.paneSlots[i]) assignedVisible.add(state.paneSlots[i]);
    }
    for (let i = 0; i < count; i++) {
      if (!state.paneSlots[i]) {
        const nextSess = state.sessions.find((s) => !assignedVisible.has(s.id));
        if (nextSess) {
          state.paneSlots[i] = nextSess.id;
          assignedVisible.add(nextSess.id);
        }
      }
    }
    const focusedSid = state.paneSlots[state.focusedSlotIndex];
    if (focusedSid && validIds.has(focusedSid)) {
      state.activeSessionId = focusedSid;
    } else {
      const firstIdx = state.paneSlots.slice(0, count).findIndex(Boolean);
      if (firstIdx >= 0) {
        state.focusedSlotIndex = firstIdx;
        state.activeSessionId = state.paneSlots[firstIdx];
      } else {
        state.activeSessionId = state.sessions.length ? state.sessions[0].id : null;
      }
    }
  }

  function fitRuntime(rt) {
    try {
      rt.resizeGraceUntil = Date.now() + 1200;
      rt.fitAddon.fit();
      if (rt.searchMatches && rt.searchMatches.length) {
        renderSearchOverlay(rt);
      }
      if (rt.ws && rt.ws.readyState === WebSocket.OPEN) {
        rt.ws.send(
          JSON.stringify({
            type: "resize",
            cols: rt.term.cols,
            rows: rt.term.rows,
          })
        );
      }
    } catch {
      // Ignore fit timing races while hidden
    }
  }

  function updateSessionActivityUI(sessionId) {
    const rt = runtimes.get(sessionId);
    const activity = rt ? rt.activity : "idle";
    const isFocused = sessionId === state.activeSessionId;
    const displayAct =
      activity === "streaming" ? "streaming" : !isFocused && activity === "done" ? "done" : "idle";

    document.querySelectorAll(".tab-chip").forEach((chip) => {
      if (chip.dataset.sessionId !== sessionId) return;
      chip.classList.toggle("activity-streaming", displayAct === "streaming");
      chip.classList.toggle("activity-done", displayAct === "done");
      const pill = chip.querySelector(".activity-pill");
      if (pill) {
        pill.className = "activity-pill" + (displayAct !== "idle" ? ` ${displayAct}` : "");
        pill.textContent =
          displayAct === "streaming"
            ? t("activityStreaming")
            : displayAct === "done"
            ? t("activityDone")
            : "";
      }
    });

    document.querySelectorAll(".pane-slot").forEach((slotEl) => {
      if (slotEl.dataset.slotSessionId !== sessionId) return;
      slotEl.classList.toggle("activity-streaming", !isFocused && displayAct === "streaming");
      slotEl.classList.toggle("activity-done", !isFocused && displayAct === "done");
      const pill = slotEl.querySelector(".pane-slot-header .activity-pill");
      if (pill) {
        pill.className = "activity-pill" + (displayAct !== "idle" ? ` ${displayAct}` : "");
        pill.textContent =
          displayAct === "streaming"
            ? t("activityStreaming")
            : displayAct === "done"
            ? t("activityDone")
            : "";
      }
    });
  }

  function computeVisibleBodyFingerprint(term) {
    if (!term || !term.buffer || !term.buffer.active) return "";
    const buf = term.buffer.active;
    const rows = term.rows || 0;
    const baseY = buf.baseY || 0;
    const lastLine = rows > 0 ? buf.getLine(baseY + rows - 1) : null;
    const lastText = lastLine ? lastLine.translateToString(true) : "";
    // Exclude bottom tmux status line (or alternate screen status line) so clock ticks don't false-trigger.
    const skipBottom =
      rows >= 6 && (buf.type === "alternate" || /\b\d{1,2}:\d{2}\b/.test(lastText)) ? 1 : 0;
    const checkRows = Math.max(0, rows - skipBottom);
    let h = 2166136261;
    for (let r = 0; r < checkRows; r++) {
      const line = buf.getLine(baseY + r);
      const txt = line ? line.translateToString(true) : "";
      for (let i = 0; i < txt.length; i++) {
        h ^= txt.charCodeAt(i);
        h = Math.imul(h, 16777619) >>> 0;
      }
      h ^= 10;
      h = Math.imul(h, 16777619) >>> 0;
    }
    return `${buf.type}:${baseY}:${h}`;
  }

  function clearSessionActivity(sessionId, onlyDone = false) {
    const rt = runtimes.get(sessionId);
    if (!rt) return;
    if (onlyDone && rt.activity !== "done") {
      updateSessionActivityUI(sessionId);
      return;
    }
    clearTimeout(rt.idleTimer);
    clearTimeout(rt.activityCheckTimer);
    rt.idleTimer = null;
    rt.activityCheckTimer = null;
    rt.lastBodyFingerprint = computeVisibleBodyFingerprint(rt.term);
    if (rt.activity !== "idle") {
      rt.activity = "idle";
    }
    updateSessionActivityUI(sessionId);
  }

  function scheduleActivityCheck(sessionId) {
    const rt = runtimes.get(sessionId);
    if (!rt || rt.activityCheckTimer) return;
    rt.activityCheckTimer = setTimeout(() => {
      const cur = runtimes.get(sessionId);
      if (!cur) return;
      cur.activityCheckTimer = null;

      const fp = computeVisibleBodyFingerprint(cur.term);
      const isFocused = sessionId === state.activeSessionId;
      const now = Date.now();
      const graceUntil = Math.max(
        cur.replayGraceUntil || 0,
        cur.resizeGraceUntil || 0,
        isFocused ? cur.inputEchoGraceUntil || 0 : 0
      );
      if (now < graceUntil || !cur.lastBodyFingerprint) {
        cur.lastBodyFingerprint = fp;
        return;
      }
      if (fp === cur.lastBodyFingerprint) {
        return;
      }

      cur.lastBodyFingerprint = fp;
      if (cur.activity !== "streaming") {
        cur.activity = "streaming";
        updateSessionActivityUI(sessionId);
      }
      clearTimeout(cur.idleTimer);
      cur.idleTimer = setTimeout(() => {
        const latest = runtimes.get(sessionId);
        if (!latest) return;
        if (sessionId === state.activeSessionId) {
          clearSessionActivity(sessionId);
        } else {
          latest.activity = "done";
          updateSessionActivityUI(sessionId);
        }
      }, 2800);
    }, 120);
  }

  async function pasteFromClipboard(sessionId) {
    const rt = runtimes.get(sessionId);
    const curSess = state.sessions.find((s) => s.id === sessionId);
    if (!rt || !curSess || curSess.state !== "live") {
      showToast(t("notConnected"));
      return;
    }
    try {
      if (navigator.clipboard && navigator.clipboard.read) {
        const clipItems = await navigator.clipboard.read();
        for (const ci of clipItems) {
          const imgType = ci.types.find((tp) => tp.startsWith("image/"));
          if (imgType) {
            const blob = await ci.getType(imgType);
            await uploadImageFiles([blob], sessionId);
            return;
          }
        }
      }
      if (navigator.clipboard && navigator.clipboard.readText) {
        const clipText = await navigator.clipboard.readText();
        if (clipText) {
          if (rt.ws && rt.ws.readyState === WebSocket.OPEN) {
            rt.ws.send(JSON.stringify({ type: "input", data: clipText }));
            showToast(t("pastedClipboard"));
          }
          return;
        }
      }
      showToast(t("clipboardEmpty"));
    } catch {
      showToast(t("clipboardDenied"));
    }
  }

  function adjustFontSize(deltaOrReset) {
    const cur = Number(state.preferences.font_size) || 14;
    const next =
      deltaOrReset === "reset" ? 14 : Math.max(10, Math.min(26, cur + Number(deltaOrReset)));
    if (next === cur) {
      showToast(t("fontSizeToast", { size: next }));
      return;
    }
    state.preferences.font_size = next;
    applyPreferencesToTerminals();
    showToast(t("fontSizeToast", { size: next }));
    clearTimeout(fontZoomSaveTimer);
    fontZoomSaveTimer = setTimeout(async () => {
      try {
        const res = await api("/api/preferences", { method: "PUT", json: state.preferences });
        state.preferences = res.preferences;
      } catch {
        // Ignore transient save failures during rapid zoom
      }
    }, 500);
  }

  function toggleQuickZoom() {
    const mode = state.preferences.layout_mode || "1x1";
    if (mode !== "1x1") {
      state.prevLayoutBeforeZoom = mode;
      setLayoutMode("1x1");
    } else if (state.prevLayoutBeforeZoom && state.prevLayoutBeforeZoom !== "1x1") {
      const restore = state.prevLayoutBeforeZoom;
      state.prevLayoutBeforeZoom = null;
      setLayoutMode(restore);
    }
  }

  function ensureRuntime(session) {
    if (runtimes.has(session.id)) {
      return runtimes.get(session.id);
    }

    const paneEl = document.createElement("div");
    paneEl.className = "terminal-pane";
    const xtermTheme = getCurrentXtermTheme();
    if (xtermTheme) {
      paneEl.style.background = xtermTheme.background;
    }
    $("pane-parking").appendChild(paneEl);

    const term = new window.Terminal({
      fontSize: state.preferences.font_size,
      lineHeight: state.preferences.line_height,
      scrollback: state.preferences.scrollback,
      cursorBlink: true,
      allowProposedApi: true,
      fontFamily:
        '"Cascadia Mono", "Consolas", "SF Mono", Menlo, Monaco, ui-monospace, "Noto Sans Mono CJK SC", "PingFang SC", "Microsoft YaHei", monospace',
      theme: xtermTheme,
    });

    const fitAddon = new window.FitAddon.FitAddon();
    term.loadAddon(fitAddon);
    if (window.WebLinksAddon && window.WebLinksAddon.WebLinksAddon) {
      term.loadAddon(new window.WebLinksAddon.WebLinksAddon());
    }
    const searchAddon =
      window.SearchAddon && window.SearchAddon.SearchAddon
        ? new window.SearchAddon.SearchAddon()
        : null;
    if (searchAddon) {
      term.loadAddon(searchAddon);
    }
    term.open(paneEl);

    const searchOverlayEl = document.createElement("div");
    searchOverlayEl.className = "mux-search-overlay";
    const screenHost = paneEl.querySelector(".xterm-screen") || paneEl;
    screenHost.appendChild(searchOverlayEl);

    const rt = {
      term,
      fitAddon,
      searchAddon,
      searchOverlayEl,
      searchMatches: [],
      searchActiveIdx: -1,
      searchQueryKey: "",
      ws: null,
      paneEl,
      activity: "idle",
      lastBodyFingerprint: "",
      activityCheckTimer: null,
      idleTimer: null,
      replayGraceUntil: 0,
      resizeGraceUntil: 0,
      inputEchoGraceUntil: 0,
    };
    runtimes.set(session.id, rt);

    term.onScroll(() => {
      if (rt.searchMatches && rt.searchMatches.length) {
        renderSearchOverlay(rt);
      }
    });

    if (term.parser && typeof term.parser.registerOscHandler === "function") {
      term.parser.registerOscHandler(52, (data) => {
        try {
          const semi = data.indexOf(";");
          if (semi < 0) return false;
          const b64 = data.slice(semi + 1).trim();
          if (!b64 || b64 === "?") return false;
          const bytes = b64ToBytes(b64);
          const text = new TextDecoder("utf-8", { fatal: false }).decode(bytes);
          if (text) {
            lastCopiedSelection = text;
            copyTextToClipboard(text).then((ok) => {
              if (ok) showToast(t("copiedSelection"));
            });
          }
          return true;
        } catch {
          return false;
        }
      });
    }

    term.attachCustomKeyEventHandler((ev) => {
      const key = ev.key ? ev.key.toLowerCase() : "";
      const code = ev.code || "";
      const ctrlOnly = ev.ctrlKey && !ev.altKey && !ev.metaKey && !ev.shiftKey;
      const ctrlShift = ev.ctrlKey && ev.shiftKey && !ev.altKey && !ev.metaKey;

      // Ctrl+V -> let browser emit native paste event (handles image screenshot upload + text paste)
      if (ctrlOnly && key === "v") {
        return false;
      }
      // Ctrl+Shift+V -> clipboard read (images or text)
      if (ctrlShift && key === "v") {
        if (ev.type === "keydown") {
          ev.preventDefault();
          pasteFromClipboard(session.id);
        }
        return false;
      }
      // Ctrl+C -> copy if text is selected; otherwise forward SIGINT (^C) to terminal
      if (ctrlOnly && key === "c") {
        if (term.hasSelection()) {
          if (ev.type === "keydown") {
            ev.preventDefault();
            const sel = term.getSelection();
            if (sel) {
              lastCopiedSelection = sel;
              copyTextToClipboard(sel).then((ok) => {
                if (ok) showToast(t("copiedSelection"));
              });
            }
            term.clearSelection();
          }
          return false;
        }
        return true;
      }
      // Ctrl+Shift+C -> always copy selection
      if (ctrlShift && key === "c") {
        if (ev.type === "keydown") {
          ev.preventDefault();
          const sel = term.getSelection();
          if (sel) {
            lastCopiedSelection = sel;
            copyTextToClipboard(sel).then((ok) => {
              if (ok) showToast(t("copiedSelection"));
            });
          }
        }
        return false;
      }
      // Let global shortcuts handle Esc (cancel voice recording), Find (Ctrl+Shift+F), Font Zoom (Ctrl +/-/0), Voice (Alt+V), Quick Zoom (Alt+Z), Pane Focus (Alt+1..4)
      if (key === "escape" && state.voiceStatus === "recording") {
        return false;
      }
      if (ctrlShift && key === "f") {
        return false;
      }
      if ((ev.ctrlKey || ev.metaKey) && !ev.altKey && (key === "=" || key === "+" || key === "-" || key === "_" || key === "0" || code === "Equal" || code === "Minus" || code === "Digit0" || code === "NumpadAdd" || code === "NumpadSubtract" || code === "Numpad0")) {
        return false;
      }
      if (ev.altKey && !ev.ctrlKey && !ev.metaKey && (code === "KeyV" || key === "v" || code === "KeyZ" || key === "z" || ["Digit1", "Digit2", "Digit3", "Digit4"].includes(code))) {
        return false;
      }
      return true;
    });

    paneEl.addEventListener(
      "wheel",
      (e) => {
        if (!e.ctrlKey) return;
        e.preventDefault();
        adjustFontSize(e.deltaY < 0 ? 1 : -1);
      },
      { passive: false }
    );

    term.onData((data) => {
      if (data.includes("\r") || data.includes("\n")) {
        rt.inputEchoGraceUntil = 0;
      } else {
        rt.inputEchoGraceUntil = Date.now() + 450;
      }
      clearSessionActivity(session.id, true);
      if (rt.ws && rt.ws.readyState === WebSocket.OPEN) {
        rt.ws.send(JSON.stringify({ type: "input", data }));
      }
    });

    paneEl.addEventListener("mouseup", () => {
      if (!state.preferences.copy_on_select || !term.hasSelection()) return;
      const sel = term.getSelection();
      if (!sel) return;
      lastCopiedSelection = sel;
      clearTimeout(selectionCopyTimer);
      copyTextToClipboard(sel).then((ok) => {
        if (ok) showToast(t("copiedSelection"));
      });
    });

    term.onSelectionChange(() => {
      if (!state.preferences.copy_on_select) return;
      clearTimeout(selectionCopyTimer);
      selectionCopyTimer = setTimeout(() => {
        const sel = term.getSelection();
        if (!sel) {
          lastCopiedSelection = "";
          return;
        }
        if (sel === lastCopiedSelection) return;
        lastCopiedSelection = sel;
        copyTextToClipboard(sel).then((ok) => {
          if (ok) showToast(t("copiedSelection"));
        });
      }, 120);
    });

    paneEl.addEventListener("contextmenu", async (e) => {
      if (!state.preferences.right_click_paste) return;
      e.preventDefault();
      e.stopPropagation();

      const slotIdx = state.paneSlots.indexOf(session.id);
      if (slotIdx >= 0) focusPaneSlot(slotIdx);

      await pasteFromClipboard(session.id);
    });

    connectWebSocket(session.id, rt);
    return rt;
  }

  function connectWebSocket(sessionId, rt) {
    if (rt.ws && (rt.ws.readyState === WebSocket.OPEN || rt.ws.readyState === WebSocket.CONNECTING)) {
      return;
    }
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    const ws = new WebSocket(`${proto}//${location.host}/ws/sessions/${sessionId}`);
    rt.ws = ws;

    ws.onopen = () => {
      rt.replayGraceUntil = Date.now() + 1500;
      fitRuntime(rt);
    };
    ws.onmessage = (ev) => {
      let msg;
      try {
        msg = JSON.parse(ev.data);
      } catch {
        return;
      }
      if (msg.type === "output" && msg.data) {
        rt.term.write(b64ToBytes(msg.data), () => scheduleActivityCheck(sessionId));
      } else if (msg.type === "state" && msg.session) {
        upsertSessionSummary(msg.session);
      }
    };
    ws.onclose = () => {
      if (runtimes.has(sessionId)) {
        setTimeout(() => {
          const cur = runtimes.get(sessionId);
          if (cur && (!cur.ws || cur.ws.readyState === WebSocket.CLOSED)) {
            connectWebSocket(sessionId, cur);
          }
        }, 1200);
      }
    };
  }

  function destroyRuntime(sessionId) {
    const rt = runtimes.get(sessionId);
    if (!rt) return;
    clearTimeout(rt.idleTimer);
    clearTimeout(rt.activityCheckTimer);
    runtimes.delete(sessionId);
    try {
      if (rt.ws) rt.ws.close();
    } catch {}
    try {
      rt.term.dispose();
    } catch {}
    rt.paneEl.remove();
  }

  function upsertSessionSummary(summary) {
    const idx = state.sessions.findIndex((s) => s.id === summary.id);
    if (idx >= 0) {
      state.sessions[idx] = summary;
    } else {
      state.sessions.push(summary);
    }
    if (!state.activeSessionId) {
      state.activeSessionId = summary.id;
    }
    renderTabs();
    renderActiveStage();

    if (summary.id === state.activeSessionId && summary.state === "tofu" && summary.pending_tofu) {
      const tofuKey = `${summary.id}:${summary.pending_tofu.host}:${summary.pending_tofu.fingerprint}`;
      if (state.shownTofuKey !== tofuKey) {
        state.shownTofuKey = tofuKey;
        openTofuModal(summary);
      }
    }
  }

  function focusPaneSlot(slotIndex, focusTerm = true) {
    const count = slotCountForLayout(state.preferences.layout_mode);
    if (slotIndex < 0 || slotIndex >= count) return;
    const prevSid = state.activeSessionId;
    state.focusedSlotIndex = slotIndex;
    const sid = state.paneSlots[slotIndex];
    if (prevSid && prevSid !== sid) {
      const prevRt = runtimes.get(prevSid);
      if (prevRt) prevRt.lastBodyFingerprint = computeVisibleBodyFingerprint(prevRt.term);
    }
    if (sid) {
      state.activeSessionId = sid;
      clearSessionActivity(sid, true);
    }
    document.querySelectorAll(".pane-slot").forEach((el, idx) => {
      el.classList.toggle("focused", idx === slotIndex);
    });
    renderTabs();
    renderSessionBanner();
    if (!$("search-bar").classList.contains("hidden")) {
      if (prevSid && prevSid !== sid) {
        const prevRt = runtimes.get(prevSid);
        if (prevRt) {
          prevRt.searchMatches = [];
          prevRt.searchActiveIdx = -1;
          prevRt.searchQueryKey = "";
          if (prevRt.searchOverlayEl) prevRt.searchOverlayEl.innerHTML = "";
        }
      }
      if (state.historyPanelSessionId && state.historyPanelSessionId !== sid) {
        closeHistorySearchPanel();
      }
      const act = getActiveSession();
      $("search-target").textContent = act ? act.title : "";
      if ($("search-input").value) {
        runTerminalSearch("incremental");
      } else {
        $("search-count").textContent = "";
      }
    }
    if (focusTerm && sid) {
      const rt = runtimes.get(sid);
      if (rt) requestAnimationFrame(() => rt.term.focus());
    }
  }

  function selectTab(sessionId) {
    const prevSid = state.activeSessionId;
    if (prevSid && prevSid !== sessionId) {
      const prevRt = runtimes.get(prevSid);
      if (prevRt) prevRt.lastBodyFingerprint = computeVisibleBodyFingerprint(prevRt.term);
    }
    clearSessionActivity(sessionId, true);
    const mode = state.preferences.layout_mode || "1x1";
    const count = slotCountForLayout(mode);
    const existingIdx = state.paneSlots.slice(0, count).indexOf(sessionId);
    if (existingIdx >= 0) {
      focusPaneSlot(existingIdx, true);
      return;
    }
    state.paneSlots[state.focusedSlotIndex] = sessionId;
    state.activeSessionId = sessionId;
    lastStageSignature = "";
    renderTabs();
    renderActiveStage();
    const rt = runtimes.get(sessionId);
    if (rt) {
      requestAnimationFrame(() => {
        fitRuntime(rt);
        rt.term.focus();
      });
    }
  }

  async function setLayoutMode(mode) {
    if (!["1x1", "1x2", "2x1", "2x2"].includes(mode)) return;
    if (mode !== "1x1") {
      state.prevLayoutBeforeZoom = null;
    }
    state.preferences.layout_mode = mode;
    lastStageSignature = "";
    reconcilePaneSlots();
    applyLocalizationAndStaticLabels();
    renderTabs();
    renderActiveStage();
    try {
      const res = await api("/api/preferences", { method: "PUT", json: state.preferences });
      state.preferences = res.preferences;
    } catch (err) {
      showToast(err.message);
    }
  }

  function renderTabs() {
    const strip = $("tabs-strip");
    strip.innerHTML = "";
    state.sessions.forEach((sess, idx) => {
      const rt = ensureRuntime(sess);
      const isFocused = sess.id === state.activeSessionId;
      const act =
        rt.activity === "streaming" ? "streaming" : !isFocused && rt.activity === "done" ? "done" : "idle";
      const chip = document.createElement("div");
      chip.dataset.sessionId = sess.id;
      chip.className =
        "tab-chip" +
        (isFocused ? " active" : "") +
        (act === "streaming" ? " activity-streaming" : act === "done" ? " activity-done" : "");
      chip.draggable = true;

      const dot = document.createElement("span");
      dot.className = `tab-dot ${sess.state}`;
      chip.appendChild(dot);

      const title = document.createElement("span");
      title.className = "tab-title";
      title.textContent = sess.title;
      chip.appendChild(title);

      const actPill = document.createElement("span");
      actPill.className = "activity-pill" + (act !== "idle" ? ` ${act}` : "");
      actPill.textContent =
        act === "streaming" ? t("activityStreaming") : act === "done" ? t("activityDone") : "";
      chip.appendChild(actPill);

      const meta = document.createElement("span");
      meta.className = "tab-meta";
      if (sess.state === "live" && sess.latency_ms != null) {
        meta.textContent = `${sess.latency_ms}ms`;
      } else if (sess.jump_display_name) {
        meta.textContent = t("viaJump", { name: sess.jump_display_name });
      } else {
        meta.textContent = t("direct");
      }
      chip.appendChild(meta);

      const closeBtn = document.createElement("button");
      closeBtn.className = "tab-close";
      closeBtn.innerHTML = "&times;";
      closeBtn.title = t("closeTab");
      closeBtn.onclick = (e) => {
        e.stopPropagation();
        closeTab(sess.id);
      };
      chip.appendChild(closeBtn);

      chip.onclick = () => selectTab(sess.id);
      chip.oncontextmenu = (e) => {
        e.preventDefault();
        openTabContextMenu(e.clientX, e.clientY, sess, idx);
      };

      chip.ondragstart = () => {
        draggedSessionId = sess.id;
      };
      chip.ondragover = (e) => {
        if (draggedSessionId && draggedSessionId !== sess.id) {
          e.preventDefault();
          chip.classList.add("drag-over");
        }
      };
      chip.ondragleave = () => chip.classList.remove("drag-over");
      chip.ondrop = async (e) => {
        e.preventDefault();
        chip.classList.remove("drag-over");
        if (!draggedSessionId || draggedSessionId === sess.id) return;
        const order = state.sessions.map((s) => s.id);
        const fromIdx = order.indexOf(draggedSessionId);
        const toIdx = order.indexOf(sess.id);
        draggedSessionId = null;
        if (fromIdx < 0 || toIdx < 0) return;
        const [moved] = order.splice(fromIdx, 1);
        order.splice(toIdx, 0, moved);
        await applyTabReorder(order);
      };

      strip.appendChild(chip);
    });
  }

  async function applyTabReorder(order) {
    try {
      const data = await api("/api/sessions/reorder", {
        method: "POST",
        json: { order },
      });
      state.sessions = data.sessions;
      renderTabs();
    } catch (err) {
      showToast(err.message);
    }
  }

  function renderSessionBanner() {
    const active = getActiveSession();
    const banner = $("session-banner");
    if (!active || active.state === "live") {
      banner.classList.add("hidden");
      banner.classList.remove("error", "tofu");
    } else {
      banner.classList.remove("hidden");
      banner.classList.toggle("error", active.state === "error" || active.state === "disconnected");
      banner.classList.toggle("tofu", active.state === "tofu");
      const stateLabel =
        active.state === "connecting"
          ? t("connecting")
          : active.state === "tofu"
          ? t("tofuPending")
          : t("disconnected");
      $("session-banner-text").textContent = active.notice ? `${stateLabel} — ${active.notice}` : stateLabel;
      $("btn-banner-tofu").classList.toggle("hidden", !(active.state === "tofu" && active.pending_tofu));
      $("btn-banner-password").classList.toggle("hidden", !active.needs_password);
    }
  }

  function renderActiveStage() {
    reconcilePaneSlots();
    const hasSessions = state.sessions.length > 0;
    $("welcome-screen").classList.toggle("hidden", hasSessions);

    const host = $("terminal-host");
    if (!hasSessions) {
      parkHistorySearchPanel();
      for (const rt of runtimes.values()) {
        if (rt.paneEl.parentElement !== $("pane-parking")) {
          $("pane-parking").appendChild(rt.paneEl);
        }
      }
      host.innerHTML = "";
      host.className = "terminal-host";
      lastStageSignature = "";
      renderSessionBanner();
      return;
    }

    const mode = state.preferences.layout_mode || "1x1";
    const count = slotCountForLayout(mode);
    const sig = JSON.stringify({
      mode,
      slots: state.paneSlots.slice(0, count),
      sessions: state.sessions.map((s) => `${s.id}:${s.title}:${s.state}`),
    });

    if (sig !== lastStageSignature) {
      lastStageSignature = sig;
      parkHistorySearchPanel();
      const parking = $("pane-parking");
      for (const rt of runtimes.values()) {
        if (rt.paneEl.parentElement !== parking) {
          parking.appendChild(rt.paneEl);
        }
      }
      host.innerHTML = "";
      host.className = `terminal-host grid-${mode}`;

      for (let i = 0; i < count; i++) {
        const sid = state.paneSlots[i];
        const sess = sid ? state.sessions.find((s) => s.id === sid) : null;

        const slotEl = document.createElement("div");
        slotEl.dataset.slotSessionId = sess ? sess.id : "";
        slotEl.className = "pane-slot" + (i === state.focusedSlotIndex ? " focused" : "");
        slotEl.onmousedown = () => focusPaneSlot(i, false);

        // Per-pane image drag-and-drop upload
        let slotDragDepth = 0;
        slotEl.addEventListener("dragenter", (e) => {
          if (e.dataTransfer && Array.from(e.dataTransfer.types).includes("Files")) {
            slotDragDepth++;
            slotEl.classList.add("drop-target");
          }
        });
        slotEl.addEventListener("dragover", (e) => {
          if (e.dataTransfer && Array.from(e.dataTransfer.types).includes("Files")) {
            e.preventDefault();
          }
        });
        slotEl.addEventListener("dragleave", () => {
          slotDragDepth = Math.max(0, slotDragDepth - 1);
          if (slotDragDepth === 0) slotEl.classList.remove("drop-target");
        });
        slotEl.addEventListener("drop", (e) => {
          slotDragDepth = 0;
          slotEl.classList.remove("drop-target");
          if (!e.dataTransfer || !e.dataTransfer.files || !e.dataTransfer.files.length) return;
          const allFiles = Array.from(e.dataTransfer.files);
          const imgs = allFiles.filter(
            (f) => f.type.startsWith("image/") || /\.(png|jpe?g|webp|gif|bmp)$/i.test(f.name)
          );
          const others = allFiles.filter(
            (f) => !(f.type.startsWith("image/") || /\.(png|jpe?g|webp|gif|bmp)$/i.test(f.name))
          );
          if (sess && (imgs.length > 0 || others.length > 0)) {
            e.preventDefault();
            e.stopPropagation();
            focusPaneSlot(i, true);
            if (imgs.length > 0) {
              uploadImageFiles(imgs, sess.id);
            } else if (others.length > 0) {
              openFilesModal(sess, others);
            }
          }
        });

        const headerEl = document.createElement("div");
        headerEl.className = "pane-slot-header";
        headerEl.ondblclick = (e) => {
          if (e.target.closest("select, button")) return;
          focusPaneSlot(i, true);
          toggleQuickZoom();
        };

        const dotEl = document.createElement("span");
        dotEl.className = `tab-dot ${sess ? sess.state : ""}`;
        headerEl.appendChild(dotEl);

        const selEl = document.createElement("select");
        selEl.className = "pane-slot-select";
        const emptyOpt = document.createElement("option");
        emptyOpt.value = "";
        emptyOpt.textContent = t("emptyPaneSelect");
        selEl.appendChild(emptyOpt);
        state.sessions.forEach((s) => {
          const opt = document.createElement("option");
          opt.value = s.id;
          opt.textContent = s.title;
          if (sess && s.id === sess.id) opt.selected = true;
          selEl.appendChild(opt);
        });
        selEl.onchange = () => {
          const chosen = selEl.value;
          if (!chosen) {
            state.paneSlots[i] = null;
          } else {
            const oldIdx = state.paneSlots.slice(0, count).indexOf(chosen);
            if (oldIdx >= 0 && oldIdx !== i) {
              state.paneSlots[oldIdx] = state.paneSlots[i];
            }
            state.paneSlots[i] = chosen;
            state.focusedSlotIndex = i;
            state.activeSessionId = chosen;
            clearSessionActivity(chosen);
          }
          lastStageSignature = "";
          renderTabs();
          renderActiveStage();
        };
        headerEl.appendChild(selEl);

        const actPill = document.createElement("span");
        actPill.className = "activity-pill";
        headerEl.appendChild(actPill);

        const addBtn = document.createElement("button");
        addBtn.className = "pane-slot-btn";
        addBtn.textContent = "+";
        addBtn.title = t("newTab");
        addBtn.onclick = (e) => {
          e.stopPropagation();
          state.pendingNewTabSlotIndex = i;
          openNewTabModal();
        };
        headerEl.appendChild(addBtn);

        if (sess) {
          const maxBtn = document.createElement("button");
          maxBtn.className = "pane-slot-btn";
          maxBtn.textContent = "⤢";
          maxBtn.title = t("zoomPane");
          maxBtn.onclick = (e) => {
            e.stopPropagation();
            state.prevLayoutBeforeZoom = mode;
            state.activeSessionId = sess.id;
            setLayoutMode("1x1");
          };
          headerEl.appendChild(maxBtn);
        }

        const bodyEl = document.createElement("div");
        bodyEl.className = "pane-slot-body";
        if (sess) {
          const rt = ensureRuntime(sess);
          bodyEl.appendChild(rt.paneEl);
          bodyEl.onclick = (e) => {
            if (e.target.closest("#history-search-panel")) return;
            focusPaneSlot(i, true);
          };
        } else {
          const emptyDiv = document.createElement("div");
          emptyDiv.className = "pane-empty";
          const titleDiv = document.createElement("div");
          titleDiv.textContent = t("emptyPaneTitle");
          const newBtn = document.createElement("button");
          newBtn.className = "pill-btn primary";
          newBtn.textContent = "+ " + t("newTab");
          newBtn.onclick = (e) => {
            e.stopPropagation();
            state.pendingNewTabSlotIndex = i;
            openNewTabModal();
          };
          emptyDiv.appendChild(titleDiv);
          emptyDiv.appendChild(newBtn);
          bodyEl.appendChild(emptyDiv);
        }

        slotEl.appendChild(headerEl);
        slotEl.appendChild(bodyEl);
        host.appendChild(slotEl);
        if (sess) {
          updateSessionActivityUI(sess.id);
        }
      }

      if (!$("history-search-panel").classList.contains("hidden") && state.historyPanelSessionId === state.activeSessionId) {
        mountHistorySearchPanelInFocusedPane();
      }

      requestAnimationFrame(() => fitVisibleRuntimes());
    } else {
      document.querySelectorAll(".pane-slot").forEach((el, idx) => {
        el.classList.toggle("focused", idx === state.focusedSlotIndex);
      });
    }

    renderSessionBanner();
  }

  async function closeTab(sessionId) {
    try {
      const data = await api(`/api/sessions/${sessionId}`, { method: "DELETE" });
      destroyRuntime(sessionId);
      state.sessions = data.sessions;
      if (state.activeSessionId === sessionId) {
        state.activeSessionId = state.sessions.length ? state.sessions[0].id : null;
      }
      renderTabs();
      renderActiveStage();
    } catch (err) {
      showToast(err.message);
    }
  }

  async function reconnectSession(sessionId, password = null, rememberPassword = false) {
    const rt = runtimes.get(sessionId);
    const cols = rt ? rt.term.cols : 100;
    const rows = rt ? rt.term.rows : 32;
    state.shownTofuKey = null;
    try {
      const data = await api(`/api/sessions/${sessionId}/reconnect`, {
        method: "POST",
        json: { password, remember_password: rememberPassword, cols, rows },
      });
      upsertSessionSummary(data.session);
    } catch (err) {
      showToast(err.message);
    }
  }

  // --- Image compression & upload ---

  async function compressImageFile(file) {
    const maxBytes = 8 * 1024 * 1024;
    const maxDim = 2048;
    const losslessLimit = 1200 * 1024;

    const url = URL.createObjectURL(file);
    try {
      const img = await new Promise((resolve, reject) => {
        const im = new Image();
        im.onload = () => resolve(im);
        im.onerror = () => reject(new Error("Decode failed"));
        im.src = url;
      });
      const w = img.naturalWidth || img.width;
      const h = img.naturalHeight || img.height;

      if (
        file.type === "image/png" &&
        file.size <= losslessLimit &&
        w <= maxDim &&
        h <= maxDim
      ) {
        return { blob: file, ext: "png" };
      }

      const longest = Math.max(w, h);
      const scale = longest > maxDim ? maxDim / longest : 1;
      const tw = Math.max(1, Math.round(w * scale));
      const th = Math.max(1, Math.round(h * scale));

      const canvas = document.createElement("canvas");
      canvas.width = tw;
      canvas.height = th;
      const ctx = canvas.getContext("2d");
      ctx.drawImage(img, 0, 0, tw, th);

      const pngBlob = await new Promise((r) => canvas.toBlob(r, "image/png"));
      if (pngBlob && pngBlob.size <= losslessLimit) {
        return { blob: pngBlob, ext: "png" };
      }
      for (const q of [0.85, 0.65, 0.45]) {
        const jpgBlob = await new Promise((r) => canvas.toBlob(r, "image/jpeg", q));
        if (jpgBlob && jpgBlob.size <= maxBytes) {
          return { blob: jpgBlob, ext: "jpg" };
        }
      }
      throw new Error("Image exceeds 8 MB limit");
    } finally {
      URL.revokeObjectURL(url);
    }
  }

  async function uploadImageFiles(files, targetSessionId = null) {
    const active = targetSessionId
      ? state.sessions.find((s) => s.id === targetSessionId) || null
      : getActiveSession();
    if (!active || active.state !== "live") {
      showToast(t("notConnected"));
      return;
    }
    const list = Array.from(files).slice(0, 4);
    if (!list.length || state.uploadingImage) return;

    state.uploadingImage = true;
    let uploadedCount = 0;
    let lastError = "";
    try {
      for (let i = 0; i < list.length; i++) {
        showToast(
          list.length > 1
            ? t("uploadingImageProgress", { index: i + 1, total: list.length })
            : t("uploadingImage")
        );
        const prepared = await compressImageFile(list[i]);
        const bytes = await prepared.blob.arrayBuffer();
        const resp = await fetch(`/api/sessions/${active.id}/upload-image?insert=1`, {
          method: "POST",
          credentials: "same-origin",
          headers: { "X-Image-Ext": prepared.ext },
          body: bytes,
        });
        const data = await resp.json();
        if (!resp.ok) {
          lastError = data.error || `HTTP ${resp.status}`;
          continue;
        }
        uploadedCount += 1;
      }
      if (uploadedCount === 1) {
        showToast(t("uploadedSingle"));
      } else if (uploadedCount > 1) {
        showToast(t("uploadedMultiple", { count: uploadedCount }));
      } else {
        showToast(t("uploadFailed", { error: lastError || "Unknown error" }));
      }
    } catch (err) {
      showToast(t("uploadFailed", { error: err.message }));
    } finally {
      state.uploadingImage = false;
      const rt = runtimes.get(active.id);
      if (rt) rt.term.focus();
    }
  }

  // --- Context Menu ---

  function hideContextMenu() {
    $("tab-context-menu").classList.remove("open");
  }

  function openTabContextMenu(x, y, sess, idx) {
    const menu = $("tab-context-menu");
    menu.innerHTML = "";
    const addItem = (label, cls, fn) => {
      const btn = document.createElement("button");
      if (cls) btn.className = cls;
      btn.textContent = label;
      btn.onclick = () => {
        hideContextMenu();
        fn();
      };
      menu.appendChild(btn);
    };

    addItem(t("probeLatency"), "", async () => {
      const res = await api(`/api/sessions/${sess.id}/probe`, { method: "POST" });
      if (res.session) upsertSessionSummary(res.session);
    });
    addItem(t("reconnect"), "", () => reconnectSession(sess.id));
    if (idx > 0) {
      addItem(t("moveToFront"), "", () => {
        const order = state.sessions.map((s) => s.id).filter((id) => id !== sess.id);
        applyTabReorder([sess.id, ...order]);
      });
      addItem(t("moveLeft"), "", () => {
        const order = state.sessions.map((s) => s.id);
        [order[idx - 1], order[idx]] = [order[idx], order[idx - 1]];
        applyTabReorder(order);
      });
    }
    if (idx < state.sessions.length - 1) {
      addItem(t("moveRight"), "", () => {
        const order = state.sessions.map((s) => s.id);
        [order[idx + 1], order[idx]] = [order[idx], order[idx + 1]];
        applyTabReorder(order);
      });
      addItem(t("moveToEnd"), "", () => {
        const order = state.sessions.map((s) => s.id).filter((id) => id !== sess.id);
        applyTabReorder([...order, sess.id]);
      });
    }
    addItem(t("closeTab"), "danger", () => closeTab(sess.id));
    if (state.sessions.length > 1) {
      addItem(t("closeOthers"), "danger", async () => {
        for (const other of [...state.sessions]) {
          if (other.id !== sess.id) await closeTab(other.id);
        }
      });
    }

    menu.style.left = Math.min(x, window.innerWidth - 190) + "px";
    menu.style.top = Math.min(y, window.innerHeight - 240) + "px";
    menu.classList.add("open");
  }

  // --- Modal System ---

  function openModal(title, bodyHtml, footerHtml, opts) {
    const container = $("modal-container");
    container.classList.toggle("modal-wide", !!(opts && opts.wide));
    container.innerHTML = `
      <div class="modal-header">
        <h2>${escapeHtml(title)}</h2>
        <button id="modal-close-x" class="tab-close">&times;</button>
      </div>
      <div class="modal-body" id="modal-body">${bodyHtml}</div>
      <div class="modal-footer" id="modal-footer">${footerHtml || ""}</div>
    `;
    $("modal-close-x").onclick = closeModal;
    $("modal-backdrop").classList.add("open");
  }

  function closeModal() {
    activeSftpUploadHandler = null;
    $("modal-backdrop").classList.remove("open");
    $("modal-container").classList.remove("modal-wide");
    const active = getActiveSession();
    const rt = active ? runtimes.get(active.id) : null;
    if (rt) rt.term.focus();
  }

  // --- Hosts Modal & Editor ---

  function openHostsModal() {
    const cards = state.hosts.length
      ? state.hosts
          .map((h) => {
            const jump = state.hosts.find((j) => j.id === h.jump_host_id);
            const route = jump ? t("viaJump", { name: jump.display_name }) : t("direct");
            const auth = h.auth_method === "sshKey" ? t("sshKey") : t("password");
            return `
              <div class="list-card">
                <div class="list-card-info">
                  <div class="list-card-title">${escapeHtml(h.display_name)} <span class="badge">${escapeHtml(route)}</span> <span class="badge">${escapeHtml(auth)}</span></div>
                  <div class="list-card-sub">${escapeHtml(h.username)}@${escapeHtml(h.host)}:${h.port}</div>
                </div>
                <div class="list-card-actions">
                  <button class="pill-btn primary" data-connect="${escapeHtml(h.id)}">${escapeHtml(t("connect"))}</button>
                  <button class="pill-btn" data-edit="${escapeHtml(h.id)}">${escapeHtml(t("edit"))}</button>
                  <button class="pill-btn danger" data-del="${escapeHtml(h.id)}">${escapeHtml(t("delete"))}</button>
                </div>
              </div>
            `;
          })
          .join("")
      : `<div class="list-card"><div class="list-card-info"><div class="list-card-title">${escapeHtml(t("noHostsTitle"))}</div><div class="list-card-sub">${escapeHtml(t("noHostsDesc"))}</div></div></div>`;

    const restoreBar = state.savedWorkspaceTabs.length
      ? `<div style="display:flex;gap:8px;justify-content:space-between;align-items:center;">
           <button id="btn-modal-restore" class="pill-btn primary">${escapeHtml(t("restoreWorkspace", { count: state.savedWorkspaceTabs.length }))}</button>
           <button id="btn-modal-clear-ws" class="pill-btn danger">${escapeHtml(t("clearWorkspace"))}</button>
         </div>`
      : "";

    openModal(
      t("hosts"),
      `${restoreBar}${cards}`,
      `<button id="btn-modal-add-host" class="pill-btn primary">+ ${escapeHtml(t("addHost"))}</button>
       <button id="btn-modal-close" class="pill-btn">${escapeHtml(t("close"))}</button>`
    );

    $("btn-modal-close").onclick = closeModal;
    $("btn-modal-add-host").onclick = () => openHostEditor(null);

    if ($("btn-modal-restore")) {
      $("btn-modal-restore").onclick = async () => {
        const res = await api("/api/sessions/restore-workspace", { method: "POST" });
        state.sessions = res.sessions;
        if (state.sessions.length) state.activeSessionId = state.sessions[state.sessions.length - 1].id;
        renderTabs();
        renderActiveStage();
        closeModal();
      };
      $("btn-modal-clear-ws").onclick = async () => {
        await api("/api/workspace-blueprint", { method: "DELETE" });
        state.savedWorkspaceTabs = [];
        applyLocalizationAndStaticLabels();
        openHostsModal();
      };
    }

    document.querySelectorAll("[data-connect]").forEach((btn) => {
      btn.onclick = () => connectToHost(btn.getAttribute("data-connect"));
    });
    document.querySelectorAll("[data-edit]").forEach((btn) => {
      btn.onclick = () => {
        const h = state.hosts.find((x) => x.id === btn.getAttribute("data-edit"));
        if (h) openHostEditor(h);
      };
    });
    document.querySelectorAll("[data-del]").forEach((btn) => {
      btn.onclick = async () => {
        try {
          const res = await api(`/api/hosts/${btn.getAttribute("data-del")}`, { method: "DELETE" });
          state.hosts = res.hosts;
          openHostsModal();
        } catch (err) {
          showToast(err.message);
        }
      };
    });
  }

  async function connectToHost(hostId, tmuxOverride = null, openAsShell = false, password = null, remember = false) {
    try {
      const res = await api("/api/sessions", {
        method: "POST",
        json: {
          host_id: hostId,
          tmux: tmuxOverride,
          open_as_shell: openAsShell,
          password,
          remember_password: remember,
          cols: 100,
          rows: 32,
        },
      });
      state.sessions = res.sessions;
      const newSid = res.session.id;
      const count = slotCountForLayout(state.preferences.layout_mode);
      if (state.pendingNewTabSlotIndex !== null && state.pendingNewTabSlotIndex < count) {
        state.paneSlots[state.pendingNewTabSlotIndex] = newSid;
        state.focusedSlotIndex = state.pendingNewTabSlotIndex;
      } else if (count > 1) {
        const emptyIdx = state.paneSlots.slice(0, count).findIndex((x) => !x);
        const targetSlot = emptyIdx >= 0 ? emptyIdx : state.focusedSlotIndex;
        state.paneSlots[targetSlot] = newSid;
        state.focusedSlotIndex = targetSlot;
      } else {
        state.paneSlots[0] = newSid;
        state.focusedSlotIndex = 0;
      }
      state.pendingNewTabSlotIndex = null;
      state.activeSessionId = newSid;
      state.shownTofuKey = null;
      lastStageSignature = "";
      closeModal();
      upsertSessionSummary(res.session);
    } catch (err) {
      showToast(err.message);
    }
  }

  function openHostEditor(existing) {
    const h = existing || {
      id: null,
      name: "",
      host: "",
      port: 22,
      username: "root",
      fingerprint: "",
      auth_method: state.keys.length ? "sshKey" : "password",
      ssh_key_id: state.keys[0]?.id || "",
      jump_host_id: "",
      has_saved_password: false,
      tmux: {
        enabled: true,
        session_name: "codex",
        working_directory: "",
        attach_action: "attachOrCreate",
        detach_others: true,
        read_only: false,
        auto_enable_mouse: true,
        prefix_key: "ctrlB",
      },
    };

    const jumpOptions = [
      `<option value="">${escapeHtml(t("noJumpHost"))}</option>`,
      ...state.hosts
        .filter((cand) => cand.id !== h.id && !cand.jump_host_id)
        .map(
          (cand) =>
            `<option value="${escapeHtml(cand.id)}" ${cand.id === h.jump_host_id ? "selected" : ""}>${escapeHtml(cand.display_name)}</option>`
        ),
    ].join("");

    const keyOptions = [
      `<option value="">—</option>`,
      ...state.keys.map(
        (k) =>
          `<option value="${escapeHtml(k.id)}" ${k.id === h.ssh_key_id ? "selected" : ""}>${escapeHtml(k.name)} (${escapeHtml(k.algorithm)})</option>`
      ),
    ].join("");

    openModal(
      h.id ? t("editHost") : t("addHost"),
      `
        <div class="field-row">
          <div class="field"><label>${escapeHtml(t("hostName"))}</label><input id="f-name" type="text" value="${escapeHtml(h.name)}" /></div>
          <div class="field"><label>${escapeHtml(t("hostAddress"))}</label><input id="f-host" type="text" value="${escapeHtml(h.host)}" /></div>
        </div>
        <div class="field-row">
          <div class="field"><label>${escapeHtml(t("username"))}</label><input id="f-user" type="text" value="${escapeHtml(h.username)}" /></div>
          <div class="field"><label>${escapeHtml(t("port"))}</label><input id="f-port" type="number" value="${h.port}" /></div>
        </div>
        <div class="field"><label>${escapeHtml(t("fingerprint"))}</label><input id="f-fp" class="mono" type="text" value="${escapeHtml(h.fingerprint)}" /></div>
        <div class="field-row">
          <div class="field"><label>${escapeHtml(t("jumpHost"))}</label><select id="f-jump">${jumpOptions}</select></div>
          <div class="field"><label>${escapeHtml(t("authMethod"))}</label>
            <select id="f-auth">
              <option value="sshKey" ${h.auth_method === "sshKey" ? "selected" : ""}>${escapeHtml(t("sshKey"))}</option>
              <option value="password" ${h.auth_method === "password" ? "selected" : ""}>${escapeHtml(t("password"))}</option>
            </select>
          </div>
        </div>
        <div id="box-key" class="field">
          <label>${escapeHtml(t("selectKey"))}</label>
          <select id="f-key">${keyOptions}</select>
        </div>
        <div id="box-pw" class="field">
          <label>${escapeHtml(t("passwordOptional"))}</label>
          <input id="f-pw" type="password" placeholder="${h.has_saved_password ? "••••••••" : ""}" />
          ${h.id && h.has_saved_password ? `<button id="btn-forget-pw" class="pill-btn danger" style="align-self:flex-start;margin-top:4px;">${escapeHtml(t("forgetPassword"))}</button>` : ""}
        </div>
        <hr style="border-color:var(--border);width:100%;" />
        <label class="check-row"><input id="f-tmux-en" type="checkbox" ${h.tmux.enabled ? "checked" : ""} /> ${escapeHtml(t("autoTmux"))}</label>
        <div class="field-row">
          <div class="field"><label>${escapeHtml(t("tmuxSession"))}</label><input id="f-tmux-sess" type="text" value="${escapeHtml(h.tmux.session_name)}" /></div>
          <div class="field"><label>${escapeHtml(t("tmuxWorkdir"))}</label><input id="f-tmux-dir" type="text" value="${escapeHtml(h.tmux.working_directory)}" /></div>
        </div>
        <div class="field-row">
          <div class="field"><label>${escapeHtml(t("tmuxAttachAction"))}</label>
            <select id="f-tmux-act">
              <option value="attachOrCreate" ${h.tmux.attach_action === "attachOrCreate" ? "selected" : ""}>${escapeHtml(t("attachOrCreate"))}</option>
              <option value="attachOnly" ${h.tmux.attach_action === "attachOnly" ? "selected" : ""}>${escapeHtml(t("attachOnly"))}</option>
            </select>
          </div>
          <div class="field"><label>${escapeHtml(t("prefixKey"))}</label>
            <select id="f-tmux-prefix">
              <option value="ctrlB" ${h.tmux.prefix_key === "ctrlB" ? "selected" : ""}>Ctrl+B</option>
              <option value="ctrlA" ${h.tmux.prefix_key === "ctrlA" ? "selected" : ""}>Ctrl+A</option>
            </select>
          </div>
        </div>
        <label class="check-row"><input id="f-tmux-d" type="checkbox" ${h.tmux.detach_others ? "checked" : ""} /> ${escapeHtml(t("detachOthers"))}</label>
        <label class="check-row"><input id="f-tmux-mouse" type="checkbox" ${h.tmux.auto_enable_mouse ? "checked" : ""} /> ${escapeHtml(t("autoMouse"))}</label>
      `,
      `<button id="btn-ed-cancel" class="pill-btn">${escapeHtml(t("cancel"))}</button>
       <button id="btn-ed-save" class="pill-btn">${escapeHtml(t("save"))}</button>
       <button id="btn-ed-connect" class="pill-btn primary">${escapeHtml(t("saveAndConnect"))}</button>`
    );

    const syncAuthVis = () => {
      const isKey = $("f-auth").value === "sshKey";
      $("box-key").style.display = isKey ? "flex" : "none";
      $("box-pw").style.display = isKey ? "none" : "flex";
    };
    syncAuthVis();
    $("f-auth").onchange = syncAuthVis;

    if ($("btn-forget-pw")) {
      $("btn-forget-pw").onclick = async () => {
        const res = await api(`/api/hosts/${h.id}/password`, { method: "DELETE" });
        state.hosts = res.hosts;
        showToast(t("done"));
      };
    }

    const savePayload = async (andConnect) => {
      const payload = {
        name: $("f-name").value.trim(),
        host: $("f-host").value.trim(),
        port: Number($("f-port").value) || 22,
        username: $("f-user").value.trim(),
        fingerprint: $("f-fp").value.trim(),
        jump_host_id: $("f-jump").value,
        auth_method: $("f-auth").value,
        ssh_key_id: $("f-key").value,
        password: $("f-pw").value || undefined,
        tmux: {
          enabled: $("f-tmux-en").checked,
          session_name: $("f-tmux-sess").value,
          working_directory: $("f-tmux-dir").value,
          attach_action: $("f-tmux-act").value,
          detach_others: $("f-tmux-d").checked,
          read_only: false,
          auto_enable_mouse: $("f-tmux-mouse").checked,
          prefix_key: $("f-tmux-prefix").value,
        },
      };
      try {
        const res = h.id
          ? await api(`/api/hosts/${h.id}`, { method: "PUT", json: payload })
          : await api("/api/hosts", { method: "POST", json: payload });
        state.hosts = res.hosts;
        if (andConnect) {
          await connectToHost(res.host.id);
        } else {
          openHostsModal();
        }
      } catch (err) {
        showToast(err.message);
      }
    };

    $("btn-ed-cancel").onclick = openHostsModal;
    $("btn-ed-save").onclick = () => savePayload(false);
    $("btn-ed-connect").onclick = () => savePayload(true);
  }

  // --- New Tab Modal ---

  function openNewTabModal() {
    if (!state.hosts.length) {
      openHostsModal();
      return;
    }
    const hostOptions = state.hosts
      .map((h) => `<option value="${escapeHtml(h.id)}">${escapeHtml(h.display_name)} (${escapeHtml(h.username)}@${escapeHtml(h.host)})</option>`)
      .join("");

    openModal(
      t("openNewTab"),
      `
        <div class="field"><label>${escapeHtml(t("hosts"))}</label><select id="nt-host">${hostOptions}</select></div>
        <label class="check-row"><input id="nt-shell" type="checkbox" /> ${escapeHtml(t("openAsShell"))}</label>
        <div id="nt-tmux-fields" class="field-row">
          <div class="field"><label>${escapeHtml(t("tmuxSession"))}</label><input id="nt-sess" type="text" value="codex" /></div>
          <div class="field"><label>${escapeHtml(t("tmuxWorkdir"))}</label><input id="nt-dir" type="text" value="" /></div>
        </div>
      `,
      `<button id="nt-cancel" class="pill-btn">${escapeHtml(t("cancel"))}</button>
       <button id="nt-go" class="pill-btn primary">${escapeHtml(t("connect"))}</button>`
    );

    const syncSelected = () => {
      const h = state.hosts.find((x) => x.id === $("nt-host").value);
      if (h && h.tmux) {
        $("nt-sess").value = h.tmux.session_name || "";
        $("nt-dir").value = h.tmux.working_directory || "";
      }
    };
    syncSelected();
    $("nt-host").onchange = syncSelected;
    $("nt-shell").onchange = () => {
      $("nt-tmux-fields").style.display = $("nt-shell").checked ? "none" : "grid";
    };
    $("nt-cancel").onclick = closeModal;
    $("nt-go").onclick = () => {
      const h = state.hosts.find((x) => x.id === $("nt-host").value);
      const baseTmux = h ? { ...h.tmux } : {};
      baseTmux.session_name = $("nt-sess").value;
      baseTmux.working_directory = $("nt-dir").value;
      connectToHost($("nt-host").value, baseTmux, $("nt-shell").checked);
    };
  }

  // --- Password Prompt Modal ---

  function openPasswordPromptModal(session) {
    openModal(
      `${t("enterPasswordPrompt")} · ${session.host_display_name}`,
      `
        <div class="field"><label>${escapeHtml(t("password"))}</label><input id="pw-prompt-input" type="password" autofocus /></div>
        <label class="check-row"><input id="pw-prompt-rem" type="checkbox" checked /> ${escapeHtml(t("rememberThisPassword"))}</label>
      `,
      `<button id="pw-cancel" class="pill-btn">${escapeHtml(t("cancel"))}</button>
       <button id="pw-go" class="pill-btn primary">${escapeHtml(t("connect"))}</button>`
    );
    $("pw-cancel").onclick = closeModal;
    const submit = () => {
      const pw = $("pw-prompt-input").value;
      const rem = $("pw-prompt-rem").checked;
      closeModal();
      reconnectSession(session.id, pw, rem);
    };
    $("pw-go").onclick = submit;
    $("pw-prompt-input").onkeydown = (e) => {
      if (e.key === "Enter") submit();
    };
  }

  // --- TOFU Modal ---

  function openTofuModal(session) {
    const info = session.pending_tofu;
    if (!info) return;
    const roleLabel = info.role === "jump" ? t("tofuRoleJump") : t("tofuRoleTarget");
    openModal(
      t("tofuTitle"),
      `
        <div class="list-card">
          <div class="list-card-info">
            <div class="list-card-title">${escapeHtml(roleLabel)} · ${escapeHtml(info.host_display_name)}</div>
            <div class="list-card-sub">${escapeHtml(info.host)}:${info.port} · ${escapeHtml(info.key_type)}</div>
          </div>
        </div>
        <div class="field">
          <label>SHA256 Fingerprint</label>
          <code class="mono" style="padding:10px;border-radius:8px;background:var(--bg);border:1px solid var(--border);word-break:break-all;">${escapeHtml(info.fingerprint)}</code>
        </div>
        <p style="margin:0;color:var(--text-dim);font-size:12px;line-height:1.5;">${escapeHtml(t("tofuWarning"))}</p>
      `,
      `<button id="tofu-cancel" class="pill-btn danger">${escapeHtml(t("cancel"))}</button>
       <button id="tofu-trust" class="pill-btn primary">${escapeHtml(t("trustAndContinue"))}</button>`
    );
    $("tofu-cancel").onclick = async () => {
      state.shownTofuKey = null;
      await api(`/api/sessions/${session.id}/tofu/cancel`, { method: "POST" });
      closeModal();
    };
    $("tofu-trust").onclick = async () => {
      state.shownTofuKey = null;
      const res = await api(`/api/sessions/${session.id}/tofu/approve`, { method: "POST" });
      if (res.hosts) state.hosts = res.hosts;
      if (res.session) upsertSessionSummary(res.session);
      closeModal();
    };
  }

  // --- Key Manager Modal ---

  function openKeyManagerModal() {
    const active = getActiveSession();
    const canDeploy = active && active.state === "live";

    const keyCards = state.keys
      .map((k) => {
        const badge = k.managed ? t("managedKey") : t("systemKey");
        return `
          <div class="list-card">
            <div class="list-card-info">
              <div class="list-card-title">${escapeHtml(k.name)} <span class="badge">${escapeHtml(k.algorithm)}</span> <span class="badge">${escapeHtml(badge)}</span></div>
              <div class="list-card-sub">${escapeHtml(k.fingerprint)}</div>
            </div>
            <div class="list-card-actions">
              ${k.public_key ? `<button class="pill-btn" data-copy-pub="${escapeHtml(k.id)}">${escapeHtml(t("copyPublicKey"))}</button>` : ""}
              ${k.public_key ? `<button class="pill-btn" data-copy-install="${escapeHtml(k.id)}">${escapeHtml(t("copyInstallCmd"))}</button>` : ""}
              ${k.public_key && canDeploy ? `<button class="pill-btn primary" data-deploy-key="${escapeHtml(k.id)}">${escapeHtml(t("deployToTab"))}</button>` : ""}
              ${k.managed ? `<button class="pill-btn danger" data-del-key="${escapeHtml(k.id)}">${escapeHtml(t("delete"))}</button>` : ""}
            </div>
          </div>
        `;
      })
      .join("");

    openModal(
      t("keyManagerTitle"),
      `
        <div class="field-row" style="align-items:end;">
          <div class="field"><label>${escapeHtml(t("keyNamePlaceholder"))}</label><input id="km-name" type="text" placeholder="Work-Ed25519" /></div>
          <button id="km-gen" class="pill-btn primary" style="height:33px;">+ ${escapeHtml(t("generateEd25519"))}</button>
        </div>
        ${keyCards}
        <hr style="border-color:var(--border);width:100%;" />
        <div class="field">
          <label>${escapeHtml(t("importKeyTitle"))}</label>
          <textarea id="km-pem" class="mono" rows="4" placeholder="${escapeHtml(t("importKeyPlaceholder"))}"></textarea>
          <div style="display:flex;gap:8px;justify-content:flex-end;">
            <button id="km-import" class="pill-btn">${escapeHtml(t("importBtn"))}</button>
          </div>
        </div>
      `,
      `<button id="km-close" class="pill-btn">${escapeHtml(t("close"))}</button>`
    );

    $("km-close").onclick = closeModal;
    $("km-gen").onclick = async () => {
      const res = await api("/api/keys/generate", {
        method: "POST",
        json: { name: $("km-name").value.trim() },
      });
      state.keys = res.keys;
      openKeyManagerModal();
    };
    $("km-import").onclick = async () => {
      try {
        const res = await api("/api/keys/import", {
          method: "POST",
          json: { name: $("km-name").value.trim(), pem: $("km-pem").value },
        });
        state.keys = res.keys;
        openKeyManagerModal();
      } catch (err) {
        showToast(err.message);
      }
    };
    document.querySelectorAll("[data-copy-pub]").forEach((btn) => {
      btn.onclick = async () => {
        const rec = state.keys.find((k) => k.id === btn.getAttribute("data-copy-pub"));
        if (rec && rec.public_key) {
          const ok = await copyTextToClipboard(rec.public_key);
          if (ok) showToast(t("copied"));
        }
      };
    });
    document.querySelectorAll("[data-copy-install]").forEach((btn) => {
      btn.onclick = async () => {
        const rec = state.keys.find((k) => k.id === btn.getAttribute("data-copy-install"));
        if (rec && rec.public_key) {
          const escaped = rec.public_key.replaceAll("'", "'\"'\"'");
          const cmd = `umask 077 && mkdir -p ~/.ssh && chmod 700 ~/.ssh && printf '%s\\n' '${escaped}' >> ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys`;
          const ok = await copyTextToClipboard(cmd);
          if (ok) showToast(t("copied"));
        }
      };
    });
    document.querySelectorAll("[data-deploy-key]").forEach((btn) => {
      btn.onclick = async () => {
        try {
          await api(`/api/keys/${btn.getAttribute("data-deploy-key")}/deploy`, {
            method: "POST",
            json: { session_id: active.id },
          });
          showToast(t("deployedOk"));
        } catch (err) {
          showToast(err.message);
        }
      };
    });
    document.querySelectorAll("[data-del-key]").forEach((btn) => {
      btn.onclick = async () => {
        const res = await api(`/api/keys/${btn.getAttribute("data-del-key")}`, { method: "DELETE" });
        state.keys = res.keys;
        if (res.hosts) state.hosts = res.hosts;
        openKeyManagerModal();
      };
    });
  }

  // --- tmux Modal ---

  async function openTmuxModal() {
    const active = getActiveSession();
    if (!active || active.state !== "live") {
      showToast(t("notConnected"));
      return;
    }
    try {
      const res = await api(`/api/sessions/${active.id}/tmux/refresh`, { method: "POST" });
      active.tmux_status = res.tmux_status;
    } catch {}

    const ts = active.tmux_status || { supported: false, version: "", mouse_enabled: false, sessions: [] };
    const sessionsList = ts.sessions || [];
    const mouseText = ts.mouse_enabled ? t("tmuxMouseOn") : t("tmuxMouseOff");
    const statusHeaderHtml = ts.supported
      ? `<div class="list-card">
           <div class="list-card-info">
             <div class="list-card-title" style="color:var(--ok);">${escapeHtml(t("tmuxDetected", { version: ts.version || "tmux" }))}</div>
             <div class="list-card-sub">${escapeHtml(t("tmuxSummary", { count: sessionsList.length, mouse: mouseText }))}</div>
           </div>
         </div>`
      : `<div class="list-card"><div class="list-card-sub">${escapeHtml(t("tmuxNotSupported"))}</div></div>`;

    const sessionsHtml = ts.supported
      ? (sessionsList.length
          ? sessionsList
              .map((s) => {
                const attachedCount = s.attached_clients || (s.attached ? 1 : 0);
                const subPath = s.path ? ` · ${s.path}` : "";
                return `
                  <div class="list-card">
                    <div class="list-card-info">
                      <div class="list-card-title">${escapeHtml(s.name)} ${attachedCount > 0 ? `<span class="badge">${escapeHtml(t("tmuxAttachedCount", { count: attachedCount }))}</span>` : ""}</div>
                      <div class="list-card-sub">${escapeHtml(t("tmuxWindows", { count: s.windows }))}${escapeHtml(subPath)}</div>
                    </div>
                    <div class="list-card-actions">
                      <button class="pill-btn" data-tmux-switch="${escapeHtml(s.name)}">${escapeHtml(t("tmuxSwitch"))}</button>
                      <button class="pill-btn primary" data-tmux-newtab="${escapeHtml(s.name)}">${escapeHtml(t("tmuxOpenNewTab"))}</button>
                      <button class="pill-btn" data-tmux-rename="${escapeHtml(s.name)}">${escapeHtml(t("tmuxRename"))}</button>
                      <button class="pill-btn danger" data-tmux-kill="${escapeHtml(s.name)}" data-tmux-attached="${attachedCount}">${escapeHtml(t("delete"))}</button>
                    </div>
                  </div>
                `;
              })
              .join("")
          : `<div class="list-card"><div class="list-card-sub">${escapeHtml(t("tmuxNoSessions"))}</div></div>`)
      : "";

    const actions = [
      ["copyMode", t("actionCopyMode")],
      ["exitCopyMode", t("actionExitCopy")],
      ["splitH", t("actionSplitH")],
      ["splitV", t("actionSplitV")],
      ["nextPane", t("actionNextPane")],
      ["zoomPane", t("actionZoom")],
      ["newWindow", t("actionNewWin")],
      ["prevWindow", t("actionPrevWin")],
      ["nextWindow", t("actionNextWin")],
      ["windowList", t("actionWinList")],
      ["detach", t("actionDetach")],
    ];

    openModal(
      t("tmuxPanelTitle"),
      `
        ${statusHeaderHtml}
        ${sessionsHtml}
        ${
          ts.supported
            ? `<div class="field-row">
                 <div class="field"><label>${escapeHtml(t("tmuxNewSessionPlaceholder"))}</label><input id="tmux-new-name" type="text" placeholder="work" /></div>
                 <div class="field"><label>${escapeHtml(t("tmuxWorkdirPh"))}</label><input id="tmux-new-dir" type="text" placeholder="~/Project" /></div>
               </div>
               <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
                 <label class="check-row"><input id="tmux-mouse-toggle" type="checkbox" ${ts.mouse_enabled ? "checked" : ""} /> ${escapeHtml(t("tmuxMouseMode"))}</label>
                 <button id="tmux-new-go" class="pill-btn primary">${escapeHtml(t("createAndSwitch"))}</button>
               </div>`
            : ""
        }
        <div class="field">
          <label>${escapeHtml(t("tmuxQuickActions"))}</label>
          <div class="tmux-grid">
            ${actions.map(([act, lbl]) => `<button class="pill-btn" data-tmux-act="${act}">${escapeHtml(lbl)}</button>`).join("")}
          </div>
        </div>
      `,
      `<button id="tmux-refresh" class="pill-btn">${escapeHtml(t("refresh"))}</button>
       <button id="tmux-close" class="pill-btn">${escapeHtml(t("close"))}</button>`
    );

    $("tmux-close").onclick = closeModal;
    $("tmux-refresh").onclick = openTmuxModal;

    document.querySelectorAll("[data-tmux-switch]").forEach((btn) => {
      btn.onclick = async () => {
        try {
          const res = await api(`/api/sessions/${active.id}/tmux/switch`, {
            method: "POST",
            json: { name: btn.getAttribute("data-tmux-switch") },
          });
          if (res.session) upsertSessionSummary(res.session);
          closeModal();
        } catch (err) {
          showToast(err.message);
        }
      };
    });

    document.querySelectorAll("[data-tmux-newtab]").forEach((btn) => {
      btn.onclick = async () => {
        const sname = btn.getAttribute("data-tmux-newtab");
        const baseTmux = { ...(active.tmux_config || {}), enabled: true, session_name: sname };
        await connectToHost(active.host_id, baseTmux, false);
      };
    });

    document.querySelectorAll("[data-tmux-rename]").forEach((btn) => {
      btn.onclick = async () => {
        const oldName = btn.getAttribute("data-tmux-rename");
        const raw = window.prompt(t("tmuxRenamePrompt", { name: oldName }), oldName);
        const newName = (raw || "").trim();
        if (!newName || newName === oldName) return;
        btn.disabled = true;
        try {
          const res = await api(`/api/sessions/${active.id}/tmux/rename`, {
            method: "POST",
            json: { old_name: oldName, new_name: newName },
          });
          if (Array.isArray(res.sessions)) {
            res.sessions.forEach(upsertSessionSummary);
          } else if (res.session) {
            upsertSessionSummary(res.session);
          }
          showToast(t("tmuxRenamed", { old: oldName, name: newName }));
          openTmuxModal();
        } catch (err) {
          btn.disabled = false;
          showToast(err.message);
        }
      };
    });

    document.querySelectorAll("[data-tmux-kill]").forEach((btn) => {
      btn.onclick = async () => {
        const sname = btn.getAttribute("data-tmux-kill");
        const attachedCount = Number(btn.getAttribute("data-tmux-attached") || "0");
        const msg =
          attachedCount > 0
            ? t("tmuxKillConfirmAttached", { name: sname, count: attachedCount })
            : t("tmuxKillConfirm", { name: sname });
        if (!window.confirm(msg)) return;
        btn.disabled = true;
        try {
          const res = await api(`/api/sessions/${active.id}/tmux/kill`, {
            method: "POST",
            json: { name: sname },
          });
          if (res.session) upsertSessionSummary(res.session);
          showToast(t("tmuxKilled", { name: sname }));
          if (active.state === "live") {
            openTmuxModal();
          } else {
            closeModal();
          }
        } catch (err) {
          btn.disabled = false;
          showToast(err.message);
        }
      };
    });

    if ($("tmux-new-go")) {
      $("tmux-new-go").onclick = async () => {
        const name = $("tmux-new-name").value.trim();
        const workdir = $("tmux-new-dir") ? $("tmux-new-dir").value.trim() : "";
        if (!name) return;
        try {
          const res = await api(`/api/sessions/${active.id}/tmux/new`, {
            method: "POST",
            json: { name, working_directory: workdir },
          });
          if (res.session) upsertSessionSummary(res.session);
          closeModal();
        } catch (err) {
          showToast(err.message);
        }
      };
    }

    if ($("tmux-mouse-toggle")) {
      $("tmux-mouse-toggle").onchange = async (e) => {
        await api(`/api/sessions/${active.id}/tmux/mouse`, {
          method: "POST",
          json: { enabled: e.target.checked },
        });
      };
    }

    document.querySelectorAll("[data-tmux-act]").forEach((btn) => {
      btn.onclick = async () => {
        await api(`/api/sessions/${active.id}/tmux/action`, {
          method: "POST",
          json: { action: btn.getAttribute("data-tmux-act") },
        });
        closeModal();
      };
    });
  }

  // --- SFTP File Manager Modal ---

  let activeSftpUploadHandler = null;
  let sftpModalSeq = 0;

  function formatBytes(bytes) {
    const n = Number(bytes) || 0;
    if (n < 1024) return `${n} B`;
    if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
    if (n < 1024 * 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(1)} MB`;
    return `${(n / (1024 * 1024 * 1024)).toFixed(2)} GB`;
  }

  function formatTimestamp(sec) {
    const s = Number(sec) || 0;
    if (!s) return "—";
    const d = new Date(s * 1000);
    const pad = (v) => String(v).padStart(2, "0");
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
  }

  function shellQuoteRemotePath(p) {
    if (!/[\s'"\\$`!*?;&|<>(){}\[\]]/.test(p)) {
      return `${p} `;
    }
    return `'${p.replace(/'/g, "'\\''")}' `;
  }

  function uploadSftpFileWithProgress(sessionId, remoteDir, file, onProgress) {
    return new Promise((resolve, reject) => {
      const url =
        `/api/sessions/${encodeURIComponent(sessionId)}/sftp/upload` +
        `?path=${encodeURIComponent(remoteDir)}&filename=${encodeURIComponent(file.name)}`;
      const xhr = new XMLHttpRequest();
      xhr.open("POST", url, true);
      xhr.setRequestHeader("Content-Type", "application/octet-stream");
      xhr.upload.onprogress = (evt) => {
        if (evt.lengthComputable && typeof onProgress === "function") {
          const pct = Math.min(100, Math.round((evt.loaded / evt.total) * 100));
          onProgress(pct);
        }
      };
      xhr.onload = () => {
        let data = {};
        try {
          data = JSON.parse(xhr.responseText || "{}");
        } catch (_err) {
          data = {};
        }
        if (xhr.status >= 200 && xhr.status < 300) {
          resolve(data);
        } else {
          reject(new Error(data.error || `HTTP ${xhr.status}`));
        }
      };
      xhr.onerror = () => reject(new Error("Network error"));
      xhr.send(file);
    });
  }

  function triggerSftpDownload(sessionId, remotePath, filename) {
    const url =
      `/api/sessions/${encodeURIComponent(sessionId)}/sftp/download` +
      `?path=${encodeURIComponent(remotePath)}`;
    const a = document.createElement("a");
    a.href = url;
    a.download = filename || "download";
    a.style.display = "none";
    document.body.appendChild(a);
    a.click();
    setTimeout(() => a.remove(), 200);
    showToast(t("sftpDownloadStarted", { name: filename || remotePath }));
  }

  function openFilesModal(targetSession = null, initialUploadFiles = null) {
    const session = targetSession || getActiveSession();
    if (!session || session.state !== "live") {
      showToast(t("notConnected"));
      return;
    }
    const pendingFiles = initialUploadFiles ? Array.from(initialUploadFiles) : [];
    const myModalToken = ++sftpModalSeq;
    const isAlive = () =>
      myModalToken === sftpModalSeq && $("modal-backdrop").classList.contains("open");

    let cwd = state.sftpDirs[session.id] || "";
    let parentDir = null;
    let homeDir = "";
    let entries = [];
    let isUploading = false;

    openModal(
      t("filesModalTitle", { title: session.title }),
      `
        <div class="sftp-toolbar">
          <button id="sftp-up" class="pill-btn" title="${escapeHtml(t("sftpUp"))}">↑ ${escapeHtml(t("sftpUp"))}</button>
          <button id="sftp-home" class="pill-btn" title="${escapeHtml(t("sftpHome"))}">~</button>
          <input id="sftp-path" class="sftp-path-input" type="text" placeholder="${escapeHtml(t("sftpPathPlaceholder"))}" value="${escapeHtml(cwd)}" />
          <button id="sftp-go" class="pill-btn">${escapeHtml(t("sftpGo"))}</button>
          <button id="sftp-refresh" class="pill-btn">${escapeHtml(t("sftpRefresh"))}</button>
          <button id="sftp-mkdir" class="pill-btn">${escapeHtml(t("sftpNewFolder"))}</button>
          <button id="sftp-upload" class="pill-btn primary">${escapeHtml(t("sftpUploadBtn"))}</button>
        </div>
        <div class="sftp-subbar">
          <input id="sftp-filter" class="sftp-filter-input" type="text" placeholder="${escapeHtml(t("sftpFilterPlaceholder"))}" />
          <div style="display:flex;align-items:center;gap:12px;">
            <label class="check-row" style="font-size:12px;"><input id="sftp-hidden" type="checkbox" ${state.sftpShowHidden ? "checked" : ""} /> ${escapeHtml(t("sftpShowHidden"))}</label>
            <span id="sftp-count" style="font-size:11px;color:var(--text-dim);"></span>
          </div>
        </div>
        <div id="sftp-progress" class="sftp-progress hidden">
          <div id="sftp-progress-label"></div>
          <div class="sftp-progress-track"><div id="sftp-progress-fill" class="sftp-progress-fill"></div></div>
        </div>
        <div id="sftp-list-wrap" class="sftp-list-wrap">
          <div class="sftp-empty">${escapeHtml(t("sftpLoading"))}</div>
        </div>
        <div style="font-size:11px;color:var(--text-dim);">${escapeHtml(t("sftpDropHint"))}</div>
      `,
      `<button id="sftp-close" class="pill-btn">${escapeHtml(t("close"))}</button>`,
      { wide: true }
    );

    $("sftp-close").onclick = closeModal;

    function setProgress(visible, label, pct) {
      if (!isAlive()) return;
      const box = $("sftp-progress");
      box.classList.toggle("hidden", !visible);
      if (visible) {
        $("sftp-progress-label").textContent = label || "";
        $("sftp-progress-fill").style.width = `${Math.max(0, Math.min(100, pct || 0))}%`;
      }
    }

    function renderEntries() {
      if (!isAlive()) return;
      const wrap = $("sftp-list-wrap");
      const filterText = ($("sftp-filter").value || "").trim().toLowerCase();
      const visible = entries.filter((e) => {
        if (!state.sftpShowHidden && e.name.startsWith(".")) return false;
        if (filterText && !e.name.toLowerCase().includes(filterText)) return false;
        return true;
      });
      $("sftp-count").textContent = t("sftpItemCount", { count: visible.length });
      $("sftp-up").disabled = !parentDir;

      if (visible.length === 0) {
        wrap.innerHTML = `<div class="sftp-empty">${escapeHtml(t("sftpEmptyDir"))}</div>`;
        return;
      }

      const rowsHtml = visible
        .map((e, idx) => {
          const icon = e.is_dir ? "📁" : e.is_link ? "🔗" : "📄";
          const sizeStr = e.is_dir ? "—" : formatBytes(e.size);
          const timeStr = formatTimestamp(e.mtime);
          const primaryBtn = e.is_dir
            ? `<button class="pill-btn" data-sftp-open="${idx}">${escapeHtml(t("sftpOpenBtn"))}</button>`
            : `<button class="pill-btn primary" data-sftp-dl="${idx}">${escapeHtml(t("sftpDownloadBtn"))}</button>`;
          return `
            <tr class="sftp-row">
              <td class="sftp-name-cell">
                <button class="sftp-name-btn ${e.is_dir ? "is-dir" : ""}" data-sftp-item="${idx}" title="${escapeHtml(e.path)}">
                  <span>${icon}</span>
                  <span class="sftp-name-text">${escapeHtml(e.name)}</span>
                </button>
              </td>
              <td class="sftp-size-cell">${escapeHtml(sizeStr)}</td>
              <td class="sftp-mtime-cell">${escapeHtml(timeStr)}</td>
              <td class="sftp-actions-cell">
                ${primaryBtn}
                <button class="pill-btn" data-sftp-path="${idx}" title="${escapeHtml(e.path)}">${escapeHtml(t("sftpInsertPathBtn"))}</button>
              </td>
            </tr>
          `;
        })
        .join("");

      wrap.innerHTML = `
        <table class="sftp-table">
          <thead>
            <tr>
              <th>${escapeHtml(t("sftpColName"))}</th>
              <th>${escapeHtml(t("sftpColSize"))}</th>
              <th>${escapeHtml(t("sftpColModified"))}</th>
              <th style="text-align:right;">${escapeHtml(t("sftpColActions"))}</th>
            </tr>
          </thead>
          <tbody>${rowsHtml}</tbody>
        </table>
      `;

      wrap.querySelectorAll("[data-sftp-item]").forEach((btn) => {
        btn.onclick = () => {
          const entry = visible[Number(btn.getAttribute("data-sftp-item"))];
          if (!entry) return;
          if (entry.is_dir) {
            loadDir(entry.path);
          } else {
            triggerSftpDownload(session.id, entry.path, entry.name);
          }
        };
      });
      wrap.querySelectorAll("[data-sftp-open]").forEach((btn) => {
        btn.onclick = () => {
          const entry = visible[Number(btn.getAttribute("data-sftp-open"))];
          if (entry) loadDir(entry.path);
        };
      });
      wrap.querySelectorAll("[data-sftp-dl]").forEach((btn) => {
        btn.onclick = () => {
          const entry = visible[Number(btn.getAttribute("data-sftp-dl"))];
          if (entry) triggerSftpDownload(session.id, entry.path, entry.name);
        };
      });
      wrap.querySelectorAll("[data-sftp-path]").forEach((btn) => {
        btn.onclick = () => {
          const entry = visible[Number(btn.getAttribute("data-sftp-path"))];
          if (!entry) return;
          const rt = runtimes.get(session.id);
          if (rt && rt.ws && rt.ws.readyState === WebSocket.OPEN) {
            rt.ws.send(JSON.stringify({ type: "input", data: shellQuoteRemotePath(entry.path) }));
            showToast(t("sftpInsertedPath"));
          } else {
            showToast(t("notConnected"));
          }
        };
      });
    }

    async function loadDir(targetPath) {
      if (!isAlive()) return;
      const wrap = $("sftp-list-wrap");
      wrap.innerHTML = `<div class="sftp-empty">${escapeHtml(t("sftpLoading"))}</div>`;
      try {
        const res = await api(
          `/api/sessions/${encodeURIComponent(session.id)}/sftp/list?path=${encodeURIComponent(targetPath || "")}`
        );
        if (!isAlive()) return;
        cwd = res.path || "/";
        parentDir = res.parent || null;
        homeDir = res.home || cwd;
        entries = res.entries || [];
        state.sftpDirs[session.id] = cwd;
        $("sftp-path").value = cwd;
        renderEntries();
      } catch (err) {
        if (!isAlive()) return;
        wrap.innerHTML = `<div class="sftp-empty" style="color:#fca5a5;">${escapeHtml(err.message)}</div>`;
      }
    }

    async function handleUploadFiles(fileList) {
      const files = Array.from(fileList || []);
      if (!files.length || isUploading) return;
      isUploading = true;
      $("sftp-upload").disabled = true;
      let okCount = 0;
      let lastPath = "";
      try {
        for (let i = 0; i < files.length; i++) {
          const file = files[i];
          setProgress(
            true,
            t("sftpUploading", { index: i + 1, total: files.length, name: file.name, pct: 0 }),
            0
          );
          const res = await uploadSftpFileWithProgress(session.id, cwd, file, (pct) => {
            setProgress(
              true,
              t("sftpUploading", { index: i + 1, total: files.length, name: file.name, pct }),
              pct
            );
          });
          okCount += 1;
          lastPath = res.path || `${cwd}/${file.name}`;
        }
        if (okCount === 1) {
          showToast(t("sftpUploadedSingle", { name: files[0].name, path: lastPath }));
        } else if (okCount > 1) {
          showToast(t("sftpUploadedMultiple", { count: okCount, dir: cwd }));
        }
        await loadDir(cwd);
      } catch (err) {
        showToast(t("sftpUploadFailed", { error: err.message }));
      } finally {
        isUploading = false;
        setProgress(false, "", 0);
        if (isAlive()) {
          $("sftp-upload").disabled = false;
        }
      }
    }

    activeSftpUploadHandler = handleUploadFiles;

    $("sftp-up").onclick = () => {
      if (parentDir) loadDir(parentDir);
    };
    $("sftp-home").onclick = () => loadDir(homeDir || "~");
    $("sftp-go").onclick = () => loadDir($("sftp-path").value.trim());
    $("sftp-path").onkeydown = (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        loadDir($("sftp-path").value.trim());
      }
    };
    $("sftp-refresh").onclick = () => loadDir(cwd);
    $("sftp-filter").oninput = renderEntries;
    $("sftp-hidden").onchange = (e) => {
      state.sftpShowHidden = !!e.target.checked;
      renderEntries();
    };
    $("sftp-mkdir").onclick = async () => {
      const name = (window.prompt(t("sftpNewFolderPrompt")) || "").trim();
      if (!name) return;
      try {
        await api(`/api/sessions/${encodeURIComponent(session.id)}/sftp/mkdir`, {
          method: "POST",
          json: { path: cwd, name },
        });
        showToast(t("sftpFolderCreated", { name }));
        await loadDir(cwd);
      } catch (err) {
        showToast(err.message);
      }
    };
    $("sftp-upload").onclick = () => {
      $("sftp-file-input").click();
    };

    const listWrap = $("sftp-list-wrap");
    let dropDepth = 0;
    listWrap.addEventListener("dragenter", (e) => {
      if (e.dataTransfer && Array.from(e.dataTransfer.types).includes("Files")) {
        e.preventDefault();
        dropDepth++;
        listWrap.classList.add("drop-target");
      }
    });
    listWrap.addEventListener("dragover", (e) => {
      if (e.dataTransfer && Array.from(e.dataTransfer.types).includes("Files")) {
        e.preventDefault();
        e.stopPropagation();
      }
    });
    listWrap.addEventListener("dragleave", () => {
      dropDepth = Math.max(0, dropDepth - 1);
      if (dropDepth === 0) listWrap.classList.remove("drop-target");
    });
    listWrap.addEventListener("drop", (e) => {
      dropDepth = 0;
      listWrap.classList.remove("drop-target");
      if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files.length > 0) {
        e.preventDefault();
        e.stopPropagation();
        handleUploadFiles(e.dataTransfer.files);
      }
    });

    loadDir(cwd).then(() => {
      if (pendingFiles.length > 0 && isAlive()) {
        handleUploadFiles(pendingFiles);
      }
    });
  }

  // --- Snippets Modal ---

  function openSnippetsModal() {
    const active = getActiveSession();
    const canSend = active && active.state === "live";

    const listHtml = state.snippets
      .map(
        (s) => `
        <div class="list-card">
          <div class="list-card-info">
            <div class="list-card-title">${escapeHtml(s.title)}</div>
            <div class="list-card-sub"><code class="mono">${escapeHtml(s.command)}</code></div>
          </div>
          <div class="list-card-actions">
            ${canSend ? `<button class="pill-btn primary" data-run-snip="${escapeHtml(s.id)}">${escapeHtml(s.append_newline ? t("runSnippet") : t("insertSnippet"))}</button>` : ""}
            <button class="pill-btn danger" data-del-snip="${escapeHtml(s.id)}">${escapeHtml(t("delete"))}</button>
          </div>
        </div>
      `
      )
      .join("");

    openModal(
      t("snippetsTitle"),
      `
        ${listHtml}
        <hr style="border-color:var(--border);width:100%;" />
        <div class="field-row">
          <div class="field"><label>${escapeHtml(t("snippetTitlePh"))}</label><input id="sn-title" type="text" /></div>
          <div class="field"><label>${escapeHtml(t("snippetCmdPh"))}</label><input id="sn-cmd" type="text" class="mono" /></div>
        </div>
        <div style="display:flex;justify-content:space-between;align-items:center;">
          <label class="check-row"><input id="sn-ret" type="checkbox" checked /> ${escapeHtml(t("autoReturn"))}</label>
          <button id="sn-add" class="pill-btn primary">+ ${escapeHtml(t("addSnippet"))}</button>
        </div>
      `,
      `<button id="sn-close" class="pill-btn">${escapeHtml(t("close"))}</button>`
    );

    $("sn-close").onclick = closeModal;
    $("sn-add").onclick = async () => {
      try {
        const res = await api("/api/snippets", {
          method: "POST",
          json: {
            title: $("sn-title").value.trim(),
            command: $("sn-cmd").value,
            append_newline: $("sn-ret").checked,
          },
        });
        state.snippets = res.snippets;
        openSnippetsModal();
      } catch (err) {
        showToast(err.message);
      }
    };
    document.querySelectorAll("[data-run-snip]").forEach((btn) => {
      btn.onclick = () => {
        const snip = state.snippets.find((s) => s.id === btn.getAttribute("data-run-snip"));
        const rt = active ? runtimes.get(active.id) : null;
        if (snip && rt && rt.ws && rt.ws.readyState === WebSocket.OPEN) {
          const payload = snip.append_newline ? snip.command + "\r" : snip.command;
          rt.ws.send(JSON.stringify({ type: "input", data: payload }));
          closeModal();
        }
      };
    });
    document.querySelectorAll("[data-del-snip]").forEach((btn) => {
      btn.onclick = async () => {
        const res = await api(`/api/snippets/${btn.getAttribute("data-del-snip")}`, { method: "DELETE" });
        state.snippets = res.snippets;
        openSnippetsModal();
      };
    });
  }

  // --- Settings Modal ---

  function openSettingsModal() {
    const p = state.preferences;
    const themeCards = Object.values(state.themes)
      .map(
        (th) => `
        <button class="theme-swatch ${th.id === p.theme_id ? "selected" : ""}" data-theme-id="${escapeHtml(th.id)}"
          style="background:${th.xterm.background};color:${th.xterm.foreground};">
          <div style="font-weight:700;color:${th.xterm.cursor};">&gt;_ Aa</div>
          <div style="font-size:11px;margin-top:2px;">${escapeHtml(t("theme_" + th.id))}</div>
        </button>
      `
      )
      .join("");

    openModal(
      t("settingsTitle"),
      `
        <div class="field-row">
          <div class="field">
            <label>${escapeHtml(t("languageLabel"))}</label>
            <select id="st-lang">
              <option value="system" ${p.app_language === "system" ? "selected" : ""}>${escapeHtml(t("langSystem"))}</option>
              <option value="zh-Hans" ${p.app_language === "zh-Hans" ? "selected" : ""}>${escapeHtml(t("langZh"))}</option>
              <option value="en" ${p.app_language === "en" ? "selected" : ""}>${escapeHtml(t("langEn"))}</option>
            </select>
          </div>
          <div class="field">
            <label>${escapeHtml(t("imageFormatLabel"))}</label>
            <select id="st-imgfmt">
              <option value="plain" ${p.image_path_format === "plain" ? "selected" : ""}>${escapeHtml(t("imagePlain"))}</option>
              <option value="atMention" ${p.image_path_format === "atMention" ? "selected" : ""}>${escapeHtml(t("imageAtMention"))}</option>
            </select>
          </div>
        </div>
        <div class="field-row">
          <div class="field"><label>${escapeHtml(t("fontSizeLabel"))}</label><input id="st-font" type="number" min="10" max="26" value="${p.font_size}" /></div>
          <div class="field"><label>${escapeHtml(t("lineHeightLabel"))}</label><input id="st-lh" type="number" step="0.05" min="1.0" max="1.6" value="${p.line_height}" /></div>
        </div>
        <div class="field">
          <label>${escapeHtml(t("keepaliveLabel"))}</label>
          <select id="st-ka">
            ${[0, 15, 25, 45, 60]
              .map(
                (v) =>
                  `<option value="${v}" ${p.keep_alive_seconds === v ? "selected" : ""}>${v === 0 ? escapeHtml(t("keepaliveOff")) : escapeHtml(t("keepaliveSec", { sec: v }))}</option>`
              )
              .join("")}
          </select>
        </div>
        <label class="check-row"><input id="st-copy-sel" type="checkbox" ${p.copy_on_select ? "checked" : ""} /> ${escapeHtml(t("copyOnSelectLabel"))}</label>
        <label class="check-row"><input id="st-rc-paste" type="checkbox" ${p.right_click_paste ? "checked" : ""} /> ${escapeHtml(t("rightClickPasteLabel"))}</label>
        <div class="field">
          <label>${escapeHtml(t("themeLabel"))}</label>
          <div class="theme-grid">${themeCards}</div>
        </div>
        <div class="settings-section-divider" id="voice-settings-section">
          <span>${escapeHtml(t("voiceSectionTitle"))}</span>
          <span id="st-voice-key-badge" class="voice-key-badge ${state.voiceHasApiKey ? "saved" : ""}">${escapeHtml(state.voiceHasApiKey ? t("voiceApiKeySaved") : t("voiceApiKeyNotSet"))}</span>
        </div>
        <div class="field-row">
          <div class="field">
            <label>${escapeHtml(t("voiceProviderLabel"))}</label>
            <select id="st-voice-provider">
              ${Object.values(state.voicePresets || {})
                .map(
                  (vp) =>
                    `<option value="${escapeHtml(vp.id)}" ${p.voice_provider === vp.id ? "selected" : ""}>${escapeHtml(vp.label)}</option>`
                )
                .join("")}
            </select>
          </div>
          <div class="field">
            <label>${escapeHtml(t("voiceModelLabel"))}</label>
            <input id="st-voice-model" type="text" value="${escapeHtml(p.voice_model || "")}" />
          </div>
        </div>
        <div class="field">
          <label>${escapeHtml(t("voiceBaseUrlLabel"))}</label>
          <input id="st-voice-url" type="text" value="${escapeHtml(p.voice_base_url || "")}" />
        </div>
        <div class="field">
          <label>${escapeHtml(t("voiceApiKeyLabel"))}</label>
          <div style="display:flex;gap:6px;align-items:center;">
            <input id="st-voice-key" type="password" autocomplete="off" placeholder="${escapeHtml(t("voiceApiKeyPlaceholder"))}" style="flex:1;" />
            <button id="st-voice-save-key" type="button" class="pill-btn primary">${escapeHtml(t("voiceSaveKey"))}</button>
            <button id="st-voice-clear-key" type="button" class="pill-btn ${state.voiceHasApiKey ? "" : "hidden"}">${escapeHtml(t("voiceClearKey"))}</button>
          </div>
        </div>
        <label class="check-row"><input id="st-voice-polish" type="checkbox" ${p.voice_polish_enabled ? "checked" : ""} /> ${escapeHtml(t("voicePolishLabel"))}</label>
        <div class="field-row">
          <div class="field">
            <label>${escapeHtml(t("voicePolishModelLabel"))}</label>
            <input id="st-voice-polish-model" type="text" value="${escapeHtml(p.voice_polish_model || "")}" />
          </div>
          <div class="field">
            <label>${escapeHtml(t("voicePromptLabel"))}</label>
            <input id="st-voice-prompt" type="text" value="${escapeHtml(p.voice_prompt || "")}" />
          </div>
        </div>
        <div class="settings-section-divider">
          <span>${escapeHtml(t("updateCurrentVersion", { version: state.appVersion }))}</span>
          <button id="st-check-update" type="button" class="pill-btn">${escapeHtml(t("updateCheckNow"))}</button>
        </div>
        <label class="check-row"><input id="st-check-updates" type="checkbox" ${p.check_updates !== false ? "checked" : ""} /> ${escapeHtml(t("updateCheckLabel"))}</label>
        <div class="companion-card">
          <div class="companion-card-body">
            <div class="companion-card-title">${escapeHtml(t("iosAppTitle"))}</div>
            <div class="companion-card-desc">${escapeHtml(t("iosAppDesc"))}</div>
          </div>
          <a class="pill-btn companion-card-link" href="https://apps.apple.com/app/id6850331235" target="_blank" rel="noopener noreferrer">${escapeHtml(t("iosAppLink"))}</a>
        </div>
      `,
      `<button id="st-shutdown" class="pill-btn danger" style="margin-right:auto;">${escapeHtml(t("shutdownServer"))}</button>
       <button id="st-done" class="pill-btn primary">${escapeHtml(t("done"))}</button>`
    );

    const savePrefs = async (next) => {
      const res = await api("/api/preferences", { method: "PUT", json: next });
      state.preferences = res.preferences;
      applyLocalizationAndStaticLabels();
      applyPreferencesToTerminals();
      renderTabs();
    };

    document.querySelectorAll("[data-theme-id]").forEach((btn) => {
      btn.onclick = async () => {
        await savePrefs({ ...state.preferences, theme_id: btn.getAttribute("data-theme-id") });
        openSettingsModal();
      };
    });

    const onFieldChange = async () => {
      await savePrefs({
        ...state.preferences,
        app_language: $("st-lang").value,
        image_path_format: $("st-imgfmt").value,
        font_size: Number($("st-font").value) || 14,
        line_height: Number($("st-lh").value) || 1.15,
        keep_alive_seconds: Number($("st-ka").value),
        copy_on_select: $("st-copy-sel").checked,
        right_click_paste: $("st-rc-paste").checked,
        voice_provider: $("st-voice-provider").value,
        voice_base_url: $("st-voice-url").value.trim(),
        voice_model: $("st-voice-model").value.trim(),
        voice_polish_enabled: $("st-voice-polish").checked,
        voice_polish_model: $("st-voice-polish-model").value.trim(),
        voice_prompt: $("st-voice-prompt").value.trim(),
        check_updates: $("st-check-updates").checked,
      });
    };

    $("st-lang").onchange = async () => {
      await onFieldChange();
      openSettingsModal();
    };
    $("st-imgfmt").onchange = onFieldChange;
    $("st-font").onchange = onFieldChange;
    $("st-lh").onchange = onFieldChange;
    $("st-ka").onchange = onFieldChange;
    $("st-copy-sel").onchange = onFieldChange;
    $("st-rc-paste").onchange = onFieldChange;
    $("st-voice-provider").onchange = async () => {
      const preset = (state.voicePresets || {})[$("st-voice-provider").value];
      if (preset) {
        $("st-voice-url").value = preset.base_url;
        $("st-voice-model").value = preset.model;
        $("st-voice-polish-model").value = preset.polish_model || "";
      }
      await onFieldChange();
    };
    $("st-voice-url").onchange = onFieldChange;
    $("st-voice-model").onchange = onFieldChange;
    $("st-voice-polish").onchange = onFieldChange;
    $("st-voice-polish-model").onchange = onFieldChange;
    $("st-voice-prompt").onchange = onFieldChange;
    $("st-check-updates").onchange = onFieldChange;
    $("st-check-update").onclick = async () => {
      const btn = $("st-check-update");
      btn.disabled = true;
      btn.textContent = t("updateChecking");
      await checkForUpdates(true, true);
      btn.disabled = false;
      btn.textContent = t("updateCheckNow");
    };
    $("st-voice-save-key").onclick = async () => {
      const key = $("st-voice-key").value.trim();
      if (!key) return;
      try {
        const res = await api("/api/voice/api-key", { method: "PUT", json: { api_key: key } });
        state.voiceHasApiKey = !!res.voice_has_api_key;
        $("st-voice-key").value = "";
        const badge = $("st-voice-key-badge");
        badge.textContent = t("voiceApiKeySaved");
        badge.classList.add("saved");
        $("st-voice-clear-key").classList.remove("hidden");
        showToast(t("settingsSaved"));
      } catch (err) {
        showToast(err.message);
      }
    };
    $("st-voice-clear-key").onclick = async () => {
      try {
        await api("/api/voice/api-key", { method: "DELETE" });
        state.voiceHasApiKey = false;
        const badge = $("st-voice-key-badge");
        badge.textContent = t("voiceApiKeyNotSet");
        badge.classList.remove("saved");
        $("st-voice-clear-key").classList.add("hidden");
        showToast(t("settingsSaved"));
      } catch (err) {
        showToast(err.message);
      }
    };
    $("st-shutdown").onclick = async () => {
      if (!window.confirm(t("shutdownConfirm"))) return;
      try {
        await api("/api/shutdown", { method: "POST" });
        closeModal();
        showToast(t("serverStopped"));
      } catch (err) {
        showToast(err.message);
      }
    };
    $("st-done").onclick = closeModal;
  }

  // --- AI Voice Input (16kHz mono PCM WAV -> /api/voice/transcribe) ---

  let voiceRecCtx = null;
  let voiceRecStream = null;
  let voiceRecProcessor = null;
  let voiceRecSource = null;
  let voiceRecChunks = [];
  let voiceRecSampleRate = 16000;
  let voiceRecStartMs = 0;
  let voiceRecTimer = null;
  let voiceTargetSessionId = null;

  function formatVoiceElapsed(ms) {
    const sec = Math.max(0, Math.floor(ms / 1000));
    const m = Math.floor(sec / 60);
    const s = sec % 60;
    return `${m}:${String(s).padStart(2, "0")}`;
  }

  function updateVoiceButtonUI() {
    const btn = $("btn-voice");
    if (!btn) return;
    btn.classList.remove("voice-recording", "voice-busy");
    if (state.voiceStatus === "recording") {
      btn.classList.add("voice-recording");
      btn.textContent = t("voiceRecording", { sec: formatVoiceElapsed(Date.now() - voiceRecStartMs) });
    } else if (state.voiceStatus === "transcribing") {
      btn.classList.add("voice-busy");
      btn.textContent = t("voiceTranscribing");
    } else {
      btn.textContent = t("voice");
    }
  }

  function cleanupVoiceRecorder() {
    clearInterval(voiceRecTimer);
    voiceRecTimer = null;
    try { if (voiceRecProcessor) voiceRecProcessor.disconnect(); } catch (_) {}
    try { if (voiceRecSource) voiceRecSource.disconnect(); } catch (_) {}
    voiceRecProcessor = null;
    voiceRecSource = null;
    if (voiceRecStream) {
      try { voiceRecStream.getTracks().forEach((tr) => tr.stop()); } catch (_) {}
      voiceRecStream = null;
    }
    if (voiceRecCtx) {
      try { voiceRecCtx.close(); } catch (_) {}
      voiceRecCtx = null;
    }
  }

  function encodeWav16k(chunks, srcSampleRate) {
    let totalLen = 0;
    for (const c of chunks) totalLen += c.length;
    const merged = new Float32Array(totalLen);
    let offset = 0;
    for (const c of chunks) {
      merged.set(c, offset);
      offset += c.length;
    }
    const targetRate = 16000;
    let samples = merged;
    if (srcSampleRate > targetRate) {
      const ratio = srcSampleRate / targetRate;
      const outLen = Math.max(1, Math.floor(merged.length / ratio));
      samples = new Float32Array(outLen);
      for (let i = 0; i < outLen; i++) {
        const start = Math.floor(i * ratio);
        const end = Math.min(merged.length, Math.floor((i + 1) * ratio));
        let sum = 0;
        let count = 0;
        for (let j = start; j < end; j++) {
          sum += merged[j];
          count++;
        }
        samples[i] = count > 0 ? sum / count : merged[start];
      }
    }
    const outRate = srcSampleRate > targetRate ? targetRate : srcSampleRate;
    const buf = new ArrayBuffer(44 + samples.length * 2);
    const view = new DataView(buf);
    const writeStr = (pos, s) => {
      for (let i = 0; i < s.length; i++) view.setUint8(pos + i, s.charCodeAt(i));
    };
    writeStr(0, "RIFF");
    view.setUint32(4, 36 + samples.length * 2, true);
    writeStr(8, "WAVE");
    writeStr(12, "fmt ");
    view.setUint32(16, 16, true);
    view.setUint16(20, 1, true); // PCM
    view.setUint16(22, 1, true); // mono
    view.setUint32(24, outRate, true);
    view.setUint32(28, outRate * 2, true);
    view.setUint16(32, 2, true);
    view.setUint16(34, 16, true);
    writeStr(36, "data");
    view.setUint32(40, samples.length * 2, true);
    let pos = 44;
    for (let i = 0; i < samples.length; i++) {
      const s = Math.max(-1, Math.min(1, samples[i]));
      view.setInt16(pos, s < 0 ? s * 0x8000 : s * 0x7fff, true);
      pos += 2;
    }
    return new Blob([buf], { type: "audio/wav" });
  }

  function cancelVoiceRecording() {
    if (state.voiceStatus !== "recording") return;
    cleanupVoiceRecorder();
    voiceRecChunks = [];
    voiceTargetSessionId = null;
    state.voiceStatus = "idle";
    updateVoiceButtonUI();
    showToast(t("voiceCancelled"));
  }

  async function startVoiceRecording() {
    const active = getActiveSession();
    if (!active || active.state !== "live") {
      showToast(t("notConnected"));
      return;
    }
    if (state.preferences.voice_provider !== "custom" && !state.voiceHasApiKey) {
      showToast(t("voiceNeedKey"));
      openSettingsModal();
      const sec = $("voice-settings-section");
      if (sec) sec.scrollIntoView({ behavior: "smooth", block: "center" });
      return;
    }
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      showToast(t("voiceMicDenied"));
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
      });
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      const ctx = new AudioCtx();
      const source = ctx.createMediaStreamSource(stream);
      const processor = ctx.createScriptProcessor(4096, 1, 1);
      voiceRecChunks = [];
      voiceRecSampleRate = ctx.sampleRate || 16000;
      processor.onaudioprocess = (ev) => {
        const ch = ev.inputBuffer.getChannelData(0);
        voiceRecChunks.push(new Float32Array(ch));
      };
      source.connect(processor);
      processor.connect(ctx.destination);

      voiceRecStream = stream;
      voiceRecCtx = ctx;
      voiceRecSource = source;
      voiceRecProcessor = processor;
      voiceTargetSessionId = active.id;
      voiceRecStartMs = Date.now();
      state.voiceStatus = "recording";
      updateVoiceButtonUI();
      voiceRecTimer = setInterval(updateVoiceButtonUI, 250);
    } catch (_) {
      cleanupVoiceRecorder();
      state.voiceStatus = "idle";
      updateVoiceButtonUI();
      showToast(t("voiceMicDenied"));
    }
  }

  async function stopVoiceRecordingAndTranscribe() {
    if (state.voiceStatus !== "recording") return;
    const chunks = voiceRecChunks;
    const srcRate = voiceRecSampleRate;
    const targetSid = voiceTargetSessionId || state.activeSessionId;
    cleanupVoiceRecorder();
    voiceRecChunks = [];
    voiceTargetSessionId = null;

    if (!chunks.length) {
      state.voiceStatus = "idle";
      updateVoiceButtonUI();
      showToast(t("voiceEmpty"));
      return;
    }

    const wavBlob = encodeWav16k(chunks, srcRate);
    state.voiceStatus = "transcribing";
    updateVoiceButtonUI();
    try {
      const resp = await fetch("/api/voice/transcribe", {
        method: "POST",
        credentials: "same-origin",
        headers: {
          "Content-Type": "audio/wav",
          "X-Audio-Filename": "voice.wav",
        },
        body: wavBlob,
      });
      const payload = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        if (payload && payload.code === "VOICE_KEY_MISSING") {
          showToast(t("voiceNeedKey"));
          openSettingsModal();
          const sec = $("voice-settings-section");
          if (sec) sec.scrollIntoView({ behavior: "smooth", block: "center" });
          return;
        }
        throw new Error(payload.error || `HTTP ${resp.status}`);
      }
      const text = (payload.text || "").trim();
      if (!text) {
        showToast(t("voiceEmpty"));
        return;
      }
      const rt = runtimes.get(targetSid);
      if (rt && rt.ws && rt.ws.readyState === WebSocket.OPEN) {
        rt.ws.send(JSON.stringify({ type: "input", data: text }));
        rt.term.focus();
        showToast(t("voiceInserted"));
      } else {
        showToast(t("notConnected"));
      }
    } catch (err) {
      showToast(t("voiceFailed", { error: err.message || err }));
    } finally {
      state.voiceStatus = "idle";
      updateVoiceButtonUI();
    }
  }

  function toggleVoiceRecording() {
    if (state.voiceStatus === "transcribing") return;
    if (state.voiceStatus === "recording") {
      stopVoiceRecordingAndTranscribe();
    } else {
      startVoiceRecording();
    }
  }

  // --- Terminal Search Bar ---

  function extractLineWithCols(line) {
    if (!line) return { text: "", colStart: [], colEnd: [] };
    if (typeof line.getCell === "function") {
      let raw = "";
      const colStart = [];
      const colEnd = [];
      let lastNonBlankLen = 0;
      const len = line.length || 0;
      for (let c = 0; c < len; c++) {
        const cell = line.getCell(c);
        if (!cell) continue;
        const w = typeof cell.getWidth === "function" ? cell.getWidth() : 1;
        if (w === 0) continue;
        const ch = typeof cell.getChars === "function" ? cell.getChars() : "";
        const txt = ch === "" ? " " : ch;
        for (let k = 0; k < txt.length; k++) {
          colStart.push(c);
          colEnd.push(c + w);
        }
        raw += txt;
        if (ch !== "" && ch !== " ") {
          lastNonBlankLen = raw.length;
        }
      }
      if (lastNonBlankLen === 0) {
        return { text: "", colStart: [], colEnd: [] };
      }
      return {
        text: raw.slice(0, lastNonBlankLen),
        colStart: colStart.slice(0, lastNonBlankLen),
        colEnd: colEnd.slice(0, lastNonBlankLen),
      };
    }

    const text = typeof line.translateToString === "function" ? line.translateToString(true) : "";
    const colStart = [];
    const colEnd = [];
    for (let i = 0; i < text.length; i++) {
      colStart.push(i);
      colEnd.push(i + 1);
    }
    return { text, colStart, colEnd };
  }

  function findBufferMatches(term, query, caseSensitive, useRegex) {
    if (!term || !term.buffer || !term.buffer.active || !query) return [];
    let rx = null;
    if (useRegex) {
      try {
        rx = new RegExp(query, caseSensitive ? "g" : "gi");
      } catch {
        return [];
      }
    }
    const needle = caseSensitive ? query : query.toLowerCase();
    const buf = term.buffer.active;
    const totalRows = (buf.baseY || 0) + (term.rows || 0);
    const matches = [];
    const maxMatches = 1000;

    for (let row = 0; row < totalRows && matches.length < maxMatches; row++) {
      const line = buf.getLine(row);
      const { text, colStart, colEnd } = extractLineWithCols(line);
      if (!text) continue;

      if (rx) {
        rx.lastIndex = 0;
        let m;
        while ((m = rx.exec(text)) !== null && matches.length < maxMatches) {
          if (m[0].length === 0) {
            rx.lastIndex += 1;
            continue;
          }
          const s = m.index;
          const e = s + m[0].length;
          const c0 = colStart[s] ?? 0;
          const c1 = colEnd[e - 1] ?? c0 + 1;
          matches.push({ row, col: c0, span: Math.max(1, c1 - c0) });
        }
      } else {
        const hay = caseSensitive ? text : text.toLowerCase();
        let pos = 0;
        while (pos <= hay.length - needle.length && matches.length < maxMatches) {
          const idx = hay.indexOf(needle, pos);
          if (idx < 0) break;
          const e = idx + needle.length;
          const c0 = colStart[idx] ?? 0;
          const c1 = colEnd[e - 1] ?? c0 + 1;
          matches.push({ row, col: c0, span: Math.max(1, c1 - c0) });
          pos = idx + Math.max(1, needle.length);
        }
      }
    }
    return matches;
  }

  function getCellMetrics(rt) {
    const coreCell = rt.term?._core?._renderService?.dimensions?.css?.cell;
    if (coreCell && coreCell.width > 0 && coreCell.height > 0) {
      return { width: coreCell.width, height: coreCell.height };
    }
    const screenEl = rt.paneEl.querySelector(".xterm-screen") || rt.paneEl;
    const cols = Math.max(1, rt.term.cols || 80);
    const rows = Math.max(1, rt.term.rows || 24);
    return {
      width: (screenEl.clientWidth || cols * 8) / cols,
      height: (screenEl.clientHeight || rows * 16) / rows,
    };
  }

  function renderSearchOverlay(rt) {
    if (!rt || !rt.searchOverlayEl) return;
    const overlay = rt.searchOverlayEl;
    overlay.innerHTML = "";
    if (!rt.searchMatches || !rt.searchMatches.length || !rt.term?.buffer?.active) return;

    const viewportY = rt.term.buffer.active.viewportY || 0;
    const rows = rt.term.rows || 0;
    const { width: cw, height: ch } = getCellMetrics(rt);
    const frag = document.createDocumentFragment();

    for (let i = 0; i < rt.searchMatches.length; i++) {
      const m = rt.searchMatches[i];
      if (m.row < viewportY || m.row >= viewportY + rows) continue;
      const mark = document.createElement("div");
      mark.className = "mux-search-mark" + (i === rt.searchActiveIdx ? " active" : "");
      mark.style.left = `${m.col * cw}px`;
      mark.style.top = `${(m.row - viewportY) * ch}px`;
      mark.style.width = `${Math.max(cw, m.span * cw)}px`;
      mark.style.height = `${ch}px`;
      frag.appendChild(mark);
    }
    overlay.appendChild(frag);
  }

  function clearAllSearchHighlights() {
    for (const rt of runtimes.values()) {
      rt.searchMatches = [];
      rt.searchActiveIdx = -1;
      rt.searchQueryKey = "";
      if (rt.searchOverlayEl) {
        rt.searchOverlayEl.innerHTML = "";
      }
      if (rt.searchAddon && rt.searchAddon.clearDecorations) {
        rt.searchAddon.clearDecorations();
      }
    }
  }

  function openSearchBar() {
    const active = getActiveSession();
    if (!active) return;
    $("search-target").textContent = active.title;
    $("search-count").textContent = "";
    $("search-bar").classList.remove("hidden");
    requestAnimationFrame(() => fitVisibleRuntimes());
    $("search-input").focus();
    $("search-input").select();
    if ($("search-input").value) {
      runTerminalSearch("incremental");
    }
  }

  function parkHistorySearchPanel() {
    const panel = $("history-search-panel");
    const stage = $("main-stage");
    if (panel && stage && panel.parentElement !== stage) {
      stage.appendChild(panel);
    }
  }

  function mountHistorySearchPanelInFocusedPane() {
    const panel = $("history-search-panel");
    if (!panel) return;
    const focusedBody =
      document.querySelector(".pane-slot.focused .pane-slot-body") ||
      document.querySelector(".pane-slot-body");
    if (focusedBody) {
      if (panel.parentElement !== focusedBody) {
        focusedBody.appendChild(panel);
      }
    } else {
      parkHistorySearchPanel();
    }
  }

  function closeHistorySearchPanel() {
    const panel = $("history-search-panel");
    panel.classList.add("hidden");
    $("btn-history-live").classList.add("hidden");
    $("history-search-list").innerHTML = "";
    $("history-search-summary").textContent = "";
    state.historyPanelSessionId = null;
    parkHistorySearchPanel();
  }

  async function exitTmuxHistoryView() {
    const sid = state.tmuxCopyModeActiveSid || state.activeSessionId;
    if (sid) {
      try {
        await api(`/api/sessions/${sid}/tmux/exit-copy-mode`, { method: "POST" });
      } catch {
        // Ignore if session already disconnected
      }
    }
    state.tmuxCopyModeActiveSid = null;
    $("btn-history-live").classList.add("hidden");
    const rt = sid ? runtimes.get(sid) : null;
    if (rt) rt.term.focus();
  }

  function renderHighlightedText(lineText, spans) {
    if (!spans || !spans.length) return escapeHtml(lineText);
    const ordered = [...spans].sort((a, b) => a[0] - b[0]);
    let out = "";
    let cursor = 0;
    for (const [s, e] of ordered) {
      if (s < cursor || e <= s) continue;
      out += escapeHtml(lineText.slice(cursor, s));
      out += `<mark>${escapeHtml(lineText.slice(s, e))}</mark>`;
      cursor = e;
    }
    out += escapeHtml(lineText.slice(cursor));
    return out;
  }

  function searchLocalBufferHistory(term, query, caseSensitive, useRegex, maxMatches = 250, contextLines = 2) {
    const buf = term.buffer.active;
    const totalRows = (buf.baseY || 0) + (term.rows || 0);
    const lines = [];
    for (let r = 0; r < totalRows; r++) {
      const line = buf.getLine(r);
      lines.push(line ? line.translateToString(true) : "");
    }
    while (lines.length && !lines[lines.length - 1].trim()) {
      lines.pop();
    }

    let rx = null;
    if (useRegex) {
      try {
        rx = new RegExp(query, caseSensitive ? "g" : "gi");
      } catch {
        throw new Error("Invalid regular expression");
      }
    }
    const needle = caseSensitive ? query : query.toLowerCase();
    const matched = [];

    for (let idx = 0; idx < lines.length; idx++) {
      const line = lines[idx];
      if (!line) continue;
      const spans = [];
      if (rx) {
        rx.lastIndex = 0;
        let m;
        while ((m = rx.exec(line)) !== null) {
          if (m[0].length === 0) {
            rx.lastIndex += 1;
            continue;
          }
          spans.push([m.index, m.index + m[0].length]);
        }
      } else {
        const hay = caseSensitive ? line : line.toLowerCase();
        let pos = 0;
        while (needle.length > 0 && pos <= hay.length - needle.length) {
          const found = hay.indexOf(needle, pos);
          if (found < 0) break;
          spans.push([found, found + needle.length]);
          pos = found + needle.length;
        }
      }
      if (!spans.length) continue;

      matched.push({
        row_index: idx,
        line_number: idx + 1,
        text: line,
        spans,
        before: lines.slice(Math.max(0, idx - contextLines), idx),
        after: lines.slice(idx + 1, Math.min(lines.length, idx + 1 + contextLines)),
      });
    }

    const totalMatches = matched.length;
    matched.reverse();
    return {
      supported: true,
      source: "buffer",
      total_lines: lines.length,
      total_matches: totalMatches,
      truncated: totalMatches > maxMatches,
      matches: matched.slice(0, maxMatches),
    };
  }

  function renderHistorySearchResults(res, sessionId, query) {
    const sourceLabel = res.source === "tmux" ? t("historySourceTmux") : t("historySourceBuffer");
    const sessObj = state.sessions.find((s) => s.id === sessionId);
    const scopeName = sessObj ? sessObj.title : "";
    const tmuxTag = res.source === "tmux" && res.session_name ? `tmux: ${res.session_name}` : sourceLabel;
    const listEl = $("history-search-list");
    listEl.innerHTML = "";
    state.historyPanelSessionId = sessionId;

    if (!res.matches || !res.matches.length) {
      $("history-search-summary").textContent =
        (scopeName ? `[${scopeName}] ` : "") +
        t("historyNoMatches", {
          lines: res.total_lines || 0,
          source: tmuxTag,
        });
      $("btn-history-live").classList.toggle("hidden", state.tmuxCopyModeActiveSid !== sessionId);
      mountHistorySearchPanelInFocusedPane();
      $("history-search-panel").classList.remove("hidden");
      return;
    }

    $("history-search-summary").textContent =
      (scopeName ? `[${scopeName}] ` : "") +
      (res.truncated
        ? t("historyResultTruncated", {
            lines: res.total_lines || 0,
            source: tmuxTag,
            shown: res.matches.length,
            total: res.total_matches || res.matches.length,
          })
        : t("historyResultSummary", {
            lines: res.total_lines || 0,
            source: tmuxTag,
            count: res.total_matches || res.matches.length,
          }));

    const frag = document.createDocumentFragment();
    for (const m of res.matches) {
      const card = document.createElement("div");
      card.className = "history-match-card";

      const meta = document.createElement("div");
      meta.className = "history-match-meta";
      const lineSpan = document.createElement("span");
      lineSpan.textContent = t("lineNumber", { line: m.line_number });
      meta.appendChild(lineSpan);

      const actions = document.createElement("div");
      actions.className = "history-match-actions";

      const canJumpBuffer = res.source === "buffer" && typeof m.row_index === "number";
      const canJumpTmux = res.source === "tmux" && typeof m.offset_from_bottom === "number";
      if (canJumpBuffer || canJumpTmux) {
        const jumpBtn = document.createElement("button");
        jumpBtn.className = "pane-slot-btn";
        jumpBtn.textContent = t("jumpToLine");
        jumpBtn.onclick = async () => {
          listEl.querySelectorAll(".history-match-card.active").forEach((el) => el.classList.remove("active"));
          card.classList.add("active");
          if (canJumpBuffer) {
            const rt = runtimes.get(sessionId);
            if (rt) {
              rt.term.scrollToLine(Math.max(0, m.row_index - Math.floor(rt.term.rows / 2)));
              runTerminalSearch("incremental");
            }
            return;
          }
          try {
            await api(`/api/sessions/${sessionId}/search-history/jump`, {
              method: "POST",
              json: {
                offset_from_bottom: m.offset_from_bottom,
                query,
                regex: state.searchRegex,
              },
            });
            state.tmuxCopyModeActiveSid = sessionId;
            $("btn-history-live").classList.remove("hidden");
            showToast(t("jumpedToLine", { line: m.line_number }));
            setTimeout(() => {
              if (state.activeSessionId === sessionId && !$("search-bar").classList.contains("hidden")) {
                runTerminalSearch("incremental");
              }
            }, 250);
          } catch (err) {
            showToast(err.message);
          }
        };
        actions.appendChild(jumpBtn);
      }

      const copyBtn = document.createElement("button");
      copyBtn.className = "pane-slot-btn";
      copyBtn.textContent = t("copyLine");
      copyBtn.onclick = () => {
        copyTextToClipboard(m.text).then((ok) => {
          if (ok) showToast(t("copied"));
        });
      };
      actions.appendChild(copyBtn);
      meta.appendChild(actions);
      card.appendChild(meta);

      for (const bLine of m.before || []) {
        if (!bLine) continue;
        const d = document.createElement("div");
        d.className = "history-line ctx";
        d.textContent = bLine;
        card.appendChild(d);
      }

      const mainLine = document.createElement("div");
      mainLine.className = "history-line matched";
      mainLine.innerHTML = renderHighlightedText(m.text, m.spans);
      card.appendChild(mainLine);

      for (const aLine of m.after || []) {
        if (!aLine) continue;
        const d = document.createElement("div");
        d.className = "history-line ctx";
        d.textContent = aLine;
        card.appendChild(d);
      }

      frag.appendChild(card);
    }

    listEl.appendChild(frag);
    $("btn-history-live").classList.toggle("hidden", state.tmuxCopyModeActiveSid !== sessionId);
    mountHistorySearchPanelInFocusedPane();
    $("history-search-panel").classList.remove("hidden");
  }

  async function runFullHistorySearch() {
    const query = $("search-input").value;
    if (!query) {
      showToast(t("enterSearchQuery"));
      $("search-input").focus();
      return;
    }
    const active = getActiveSession();
    const rt = active ? runtimes.get(active.id) : null;
    if (!active || !rt || active.state !== "live") {
      showToast(t("notConnected"));
      return;
    }

    state.historyPanelSessionId = active.id;
    $("history-search-summary").textContent = `[${active.title}] ${t("searchingHistory")}`;
    $("history-search-list").innerHTML = "";
    mountHistorySearchPanelInFocusedPane();
    $("history-search-panel").classList.remove("hidden");

    try {
      let res = null;
      if (rt.term?.buffer?.active?.type === "alternate") {
        res = await api(`/api/sessions/${active.id}/search-history`, {
          method: "POST",
          json: {
            query,
            case_sensitive: state.searchCaseSensitive,
            regex: state.searchRegex,
            max_lines: 10000,
          },
        });
      }
      if (!res || res.supported === false) {
        res = searchLocalBufferHistory(
          rt.term,
          query,
          state.searchCaseSensitive,
          state.searchRegex
        );
      }
      renderHistorySearchResults(res, active.id, query);
    } catch (err) {
      closeHistorySearchPanel();
      showToast(err.message);
    }
  }

  function closeSearchBar() {
    $("search-bar").classList.add("hidden");
    $("search-count").textContent = "";
    closeHistorySearchPanel();
    if (state.tmuxCopyModeActiveSid) {
      exitTmuxHistoryView();
    }
    clearAllSearchHighlights();
    requestAnimationFrame(() => fitVisibleRuntimes());
    const active = getActiveSession();
    const rt = active ? runtimes.get(active.id) : null;
    if (rt) rt.term.focus();
  }

  function runTerminalSearch(direction) {
    const query = $("search-input").value;
    if (!query) {
      $("search-count").textContent = "";
      clearAllSearchHighlights();
      return;
    }
    const active = getActiveSession();
    const rt = active ? runtimes.get(active.id) : null;
    if (!rt) return;

    const queryKey = JSON.stringify([query, state.searchCaseSensitive, state.searchRegex]);
    const matches = findBufferMatches(
      rt.term,
      query,
      state.searchCaseSensitive,
      state.searchRegex
    );
    if (!matches.length) {
      rt.searchMatches = [];
      rt.searchActiveIdx = -1;
      rt.searchQueryKey = queryKey;
      renderSearchOverlay(rt);
      $("search-count").textContent = "0/0";
      if (direction !== "incremental") {
        showToast(t("searchNotFound"));
      }
      return;
    }

    let nextIdx = 0;
    if (rt.searchQueryKey !== queryKey || rt.searchActiveIdx < 0) {
      nextIdx = 0;
    } else if (direction === "incremental") {
      nextIdx = Math.min(rt.searchActiveIdx, matches.length - 1);
    } else if (direction === "prev") {
      nextIdx = (rt.searchActiveIdx - 1 + matches.length) % matches.length;
    } else {
      nextIdx = (rt.searchActiveIdx + 1) % matches.length;
    }

    rt.searchMatches = matches;
    rt.searchActiveIdx = nextIdx;
    rt.searchQueryKey = queryKey;

    const curMatch = matches[nextIdx];
    const buf = rt.term.buffer.active;
    const vpY = buf.viewportY || 0;
    if (curMatch.row < vpY || curMatch.row >= vpY + rt.term.rows) {
      rt.term.scrollToLine(Math.max(0, curMatch.row - Math.floor(rt.term.rows / 2)));
    }
    renderSearchOverlay(rt);
    $("search-count").textContent = `${nextIdx + 1}/${matches.length}`;
  }

  // --- Wire global events ---

  function wireEvents() {
    $("btn-hosts").onclick = openHostsModal;
    $("btn-welcome-hosts").onclick = openHostsModal;
    $("btn-welcome-restore").onclick = async () => {
      const res = await api("/api/sessions/restore-workspace", { method: "POST" });
      state.sessions = res.sessions;
      if (state.sessions.length) state.activeSessionId = state.sessions[0].id;
      renderTabs();
      renderActiveStage();
    };
    $("btn-new-tab").onclick = () => {
      state.pendingNewTabSlotIndex = null;
      openNewTabModal();
    };
    document.querySelectorAll(".layout-btn").forEach((btn) => {
      btn.onclick = () => setLayoutMode(btn.getAttribute("data-layout"));
    });
    $("btn-search").onclick = openSearchBar;
    $("btn-search-close").onclick = closeSearchBar;
    $("btn-history-close").onclick = closeHistorySearchPanel;
    $("btn-history-live").onclick = exitTmuxHistoryView;
    $("history-search-panel").addEventListener("mousedown", (e) => e.stopPropagation());
    $("history-search-panel").addEventListener("click", (e) => e.stopPropagation());
    $("btn-search-all").onclick = runFullHistorySearch;
    $("btn-search-prev").onclick = () => runTerminalSearch("prev");
    $("btn-search-next").onclick = () => runTerminalSearch("next");
    $("btn-search-case").onclick = () => {
      state.searchCaseSensitive = !state.searchCaseSensitive;
      $("btn-search-case").classList.toggle("active", state.searchCaseSensitive);
      runTerminalSearch("next");
    };
    $("btn-search-regex").onclick = () => {
      state.searchRegex = !state.searchRegex;
      $("btn-search-regex").classList.toggle("active", state.searchRegex);
      runTerminalSearch("next");
    };
    $("search-input").oninput = () => runTerminalSearch("incremental");
    $("search-input").onkeydown = (e) => {
      if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
        e.preventDefault();
        runFullHistorySearch();
      } else if (e.key === "Enter") {
        e.preventDefault();
        runTerminalSearch(e.shiftKey ? "prev" : "next");
      } else if (e.key === "Escape") {
        e.preventDefault();
        closeSearchBar();
      }
    };
    $("btn-snippets").onclick = openSnippetsModal;
    $("btn-files").onclick = () => openFilesModal();
    $("btn-voice").onclick = toggleVoiceRecording;
    $("btn-tmux").onclick = openTmuxModal;
    $("btn-keys").onclick = openKeyManagerModal;
    $("btn-settings").onclick = openSettingsModal;

    $("btn-lang-quick").onclick = async () => {
      const next = window.MuxI18n.resolveLang() === "zh-Hans" ? "en" : "zh-Hans";
      const res = await api("/api/preferences", {
        method: "PUT",
        json: { ...state.preferences, app_language: next },
      });
      state.preferences = res.preferences;
      applyLocalizationAndStaticLabels();
      renderTabs();
    };

    $("btn-upload-image").onclick = () => {
      const active = getActiveSession();
      if (!active || active.state !== "live") {
        showToast(t("notConnected"));
        return;
      }
      $("image-file-input").click();
    };
    $("image-file-input").onchange = (e) => {
      const files = e.target.files;
      if (files && files.length) {
        uploadImageFiles(files);
      }
      e.target.value = "";
    };
    $("sftp-file-input").onchange = (e) => {
      const files = e.target.files;
      if (files && files.length && typeof activeSftpUploadHandler === "function") {
        activeSftpUploadHandler(files);
      }
      e.target.value = "";
    };

    $("btn-banner-tofu").onclick = () => {
      const active = getActiveSession();
      if (active && active.pending_tofu) openTofuModal(active);
    };
    $("btn-banner-reconnect").onclick = () => {
      const active = getActiveSession();
      if (active) reconnectSession(active.id);
    };
    $("btn-banner-password").onclick = () => {
      const active = getActiveSession();
      if (active) openPasswordPromptModal(active);
    };

    $("btn-update-dismiss").onclick = () => {
      state.updateDismissed = true;
      renderUpdateBanner();
    };
    $("btn-update-copy").onclick = async () => {
      const cmd = (state.updateStatus && state.updateStatus.install_command) || "pip install -U muxssh-desktop";
      const ok = await copyTextToClipboard(cmd);
      if (ok) showToast(t("updateCopiedCmd"));
    };
    $("btn-update-upgrade").onclick = async () => {
      if (state.updateUpgrading) return;
      state.updateUpgrading = true;
      renderUpdateBanner();
      try {
        const res = await api("/api/update/upgrade", { method: "POST" });
        if (res && res.ok) {
          state.updateNeedsRestart = true;
          showToast(t("updateUpgradedPrompt", { latest: (state.updateStatus && state.updateStatus.latest_version) || "" }));
        } else {
          showToast(t("updateFailed", { error: (res && res.output) || "pip error" }));
        }
      } catch (err) {
        showToast(t("updateFailed", { error: err.message || err }));
      } finally {
        state.updateUpgrading = false;
        renderUpdateBanner();
      }
    };
    $("btn-update-restart").onclick = async () => {
      $("btn-update-restart").disabled = true;
      showToast(t("updateRestarting"));
      try {
        await api("/api/update/restart", { method: "POST" });
        setTimeout(() => window.close(), 900);
      } catch (err) {
        $("btn-update-restart").disabled = false;
        showToast(err.message || err);
      }
    };

    document.addEventListener("click", (e) => {
      if (!$("tab-context-menu").contains(e.target)) {
        hideContextMenu();
      }
    });

    document.addEventListener("keydown", (e) => {
      if ($("modal-backdrop").classList.contains("open")) return;
      const key = e.key ? e.key.toLowerCase() : "";
      const code = e.code || "";
      if (key === "escape" && state.voiceStatus === "recording") {
        e.preventDefault();
        cancelVoiceRecording();
        return;
      }
      if ((e.ctrlKey && e.shiftKey && key === "f") || (e.metaKey && !e.ctrlKey && key === "f")) {
        e.preventDefault();
        openSearchBar();
        return;
      }
      if ((e.ctrlKey || e.metaKey) && !e.altKey) {
        if (key === "=" || key === "+" || code === "Equal" || code === "NumpadAdd") {
          e.preventDefault();
          adjustFontSize(1);
          return;
        }
        if (key === "-" || key === "_" || code === "Minus" || code === "NumpadSubtract") {
          e.preventDefault();
          adjustFontSize(-1);
          return;
        }
        if (key === "0" || code === "Digit0" || code === "Numpad0") {
          e.preventDefault();
          adjustFontSize("reset");
          return;
        }
      }
      if (e.altKey && !e.ctrlKey && !e.metaKey) {
        if (code === "KeyV" || key === "v") {
          e.preventDefault();
          toggleVoiceRecording();
          return;
        }
        if (code === "KeyZ" || key === "z") {
          e.preventDefault();
          toggleQuickZoom();
          return;
        }
        const slotMap = { Digit1: 0, Digit2: 1, Digit3: 2, Digit4: 3 };
        const count = slotCountForLayout(state.preferences.layout_mode);
        if (count > 1 && code in slotMap && slotMap[code] < count) {
          e.preventDefault();
          focusPaneSlot(slotMap[code], true);
          return;
        }
      }
    });

    // Global image paste handler (Ctrl+V / Cmd+V screenshot -> remote /tmp/muxssh-<uid>/ + insert path)
    document.addEventListener(
      "paste",
      (e) => {
        if ($("modal-backdrop").classList.contains("open")) return;
        const active = getActiveSession();
        if (!active || active.state !== "live") return;
        const items = e.clipboardData && e.clipboardData.items ? Array.from(e.clipboardData.items) : [];
        const imgFiles = items
          .filter((it) => it.kind === "file" && it.type.startsWith("image/"))
          .map((it) => it.getAsFile())
          .filter(Boolean);
        if (imgFiles.length > 0) {
          e.preventDefault();
          e.stopPropagation();
          uploadImageFiles(imgFiles);
        }
      },
      true
    );

    // Drag & Drop image files onto terminal
    const stage = $("main-stage");
    let dragDepth = 0;
    stage.addEventListener("dragenter", (e) => {
      if (e.dataTransfer && Array.from(e.dataTransfer.types).includes("Files")) {
        dragDepth++;
        $("drop-overlay").classList.add("visible");
      }
    });
    stage.addEventListener("dragover", (e) => {
      if (e.dataTransfer && Array.from(e.dataTransfer.types).includes("Files")) {
        e.preventDefault();
      }
    });
    stage.addEventListener("dragleave", () => {
      dragDepth = Math.max(0, dragDepth - 1);
      if (dragDepth === 0) {
        $("drop-overlay").classList.remove("visible");
      }
    });
    stage.addEventListener("drop", (e) => {
      dragDepth = 0;
      $("drop-overlay").classList.remove("visible");
      if (!e.dataTransfer || !e.dataTransfer.files || !e.dataTransfer.files.length) return;
      const allFiles = Array.from(e.dataTransfer.files);
      const imgs = allFiles.filter(
        (f) => f.type.startsWith("image/") || /\.(png|jpe?g|webp|gif|bmp)$/i.test(f.name)
      );
      const others = allFiles.filter(
        (f) => !(f.type.startsWith("image/") || /\.(png|jpe?g|webp|gif|bmp)$/i.test(f.name))
      );
      if (imgs.length > 0) {
        e.preventDefault();
        uploadImageFiles(imgs);
      } else if (others.length > 0) {
        e.preventDefault();
        openFilesModal(getActiveSession(), others);
      }
    });

    // Auto-refit visible terminals on window resize
    const ro = new ResizeObserver(() => {
      fitVisibleRuntimes();
    });
    ro.observe($("terminal-host"));
  }

  async function init() {
    wireEvents();
    try {
      const data = await api("/api/bootstrap");
      state.hosts = data.hosts || [];
      state.keys = data.keys || [];
      state.snippets = data.snippets || [];
      state.preferences = data.preferences || state.preferences;
      state.themes = data.themes || {};
      state.savedWorkspaceTabs = data.saved_workspace_tabs || [];
      state.sessions = data.sessions || [];
      state.keyringAvailable = !!data.keyring_available;
      state.voiceHasApiKey = !!data.voice_has_api_key;
      state.voicePresets = data.voice_presets || {};
      state.appVersion = data.version || state.appVersion;
      state.updateStatus = data.update_status || null;
      if (state.sessions.length) {
        state.activeSessionId = state.sessions[0].id;
      }
      applyLocalizationAndStaticLabels();
      renderTabs();
      renderActiveStage();
      if (state.preferences.check_updates !== false) {
        if (state.updateStatus && state.updateStatus.update_available) {
          renderUpdateBanner();
        } else {
          setTimeout(() => checkForUpdates(false, false), 1800);
        }
      }
    } catch (err) {
      showToast(err.message);
    }
  }

  window.addEventListener("DOMContentLoaded", init);
})();
