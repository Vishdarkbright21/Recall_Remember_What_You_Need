(() => {
  const PREFS_KEY = "recall_prefs_v2";
  const THEMES = ["light", "sepia", "dark"];
  const md = window.RecallMarkdown;
  const db = window.RecallDB;
  const syncLib = window.RecallSync;
  const DEFAULT_LANGUAGES = [
    { code: "en-IN", label: "English" },
    { code: "hi-IN", label: "Hindi (हिन्दी)" },
    { code: "hinglish", label: "Hinglish" },
    { code: "bn-IN", label: "Bengali (বাংলা)" },
    { code: "ta-IN", label: "Tamil (தமிழ்)" },
    { code: "te-IN", label: "Telugu (తెలుగు)" },
    { code: "mr-IN", label: "Marathi (मराठी)" },
    { code: "gu-IN", label: "Gujarati (ગુજરાતી)" },
    { code: "kn-IN", label: "Kannada (ಕನ್ನಡ)" },
    { code: "ml-IN", label: "Malayalam (മലയാളം)" },
    { code: "pa-IN", label: "Punjabi (ਪੰਜਾਬੀ)" },
    { code: "od-IN", label: "Odia (ଓଡ଼ିଆ)" }
  ];
  const TIMER_PRESETS = { focus: 25 * 60, short: 5 * 60, long: 15 * 60 };

  function prefsStorageKey(userId) {
    const safe = String(userId || "").replace(/[^a-zA-Z0-9_-]/g, "");
    return safe ? `${PREFS_KEY}_${safe}` : PREFS_KEY;
  }

  function isMobileViewport() {
    return typeof window !== "undefined" && window.matchMedia("(max-width: 860px)").matches;
  }

  function loadPrefs(userId = null) {
    const defaults = {
      theme: "light",
      language: "en-IN",
      activeChapterId: null,
      activeCollectionId: null,
      collectionPanelHidden: isMobileViewport(),
      collapsedSections: {},
      readerMode: "original",
      translateStyle: "formal",
      translateTargetLanguage: "hi-IN",
      translateSourceLanguage: "auto",
      translateNumerals: "international",
      speaker: "ritu_hi_edtech",
      pace: "1.0",
      model: "sarvam-105b",
      explainFast: false,
      dictId: "",
      leftCollapsed: false,
      rightCollapsed: false
    };
    try {
      const parsed = JSON.parse(localStorage.getItem(prefsStorageKey(userId)) || "{}");
      delete parsed.translations;
      delete parsed.explanations;
      const merged = { ...defaults, ...parsed };
      if (isMobileViewport()) merged.collectionPanelHidden = true;
      return merged;
    } catch {
      return defaults;
    }
  }

  let prefs = loadPrefs();
  let book = {
    defaultCollectionId: "my-library",
    collections: [],
    sections: [],
    archivedChapters: [],
    trashedChapters: [],
    libraryFileCount: 0,
    proposals: [],
    notes: [],
    pomodoro: { settings: { focusMin: 25, shortBreakMin: 5, longBreakMin: 15, soundEnabled: true }, sessions: [] },
    quizzes: []
  };
  let chapterCache = {};
  let aiViewCache = new Map();
  let csrfToken = null;
  let authRequired = false;
  let isAuthenticated = false;
  let multiUserMode = false;
  let currentUser = null;
  let authMode = "login";
  let activeTtsBlobUrl = null;
  let searchTimer = null;
  let searchHitsFlat = [];
  let searchActiveIndex = -1;
  let syncQueue = null;
  let languages = DEFAULT_LANGUAGES;
  let voices = [
    { id: "ritu_hi_edtech", label: "Ritu — Hindi Tutor", lang: "hi-IN" },
    { id: "ishita_hi_edtech", label: "Ishita — Hindi Tutor", lang: "hi-IN" },
    { id: "shruti_hi_edtech", label: "Shruti — Hindi Tutor", lang: "hi-IN" },
    { id: "simran_hi_narration", label: "Simran — Hindi Narration", lang: "hi-IN" },
    { id: "anand_hi_documentary", label: "Anand — Hindi Documentary", lang: "hi-IN" },
    { id: "shubh_enhi_companion", label: "Shubh — Hinglish Companion", lang: "en-IN" },
    { id: "aparna_en_edtech", label: "Aparna — English Tutor", lang: "en-IN" },
    { id: "kalpit_en_edtech", label: "Kalpit — English Tutor", lang: "en-IN" }
  ];
  let ttsChunks = [];
  let ttsChunkIndex = 0;
  let ttsActive = false;
  let ttsLanguage = "en-IN";
  const ttsPrefetchInFlight = new Map();
  let recallRecorder = null;
  let recallChunks = [];
  let searchQuery = "";
  let activeView = "dashboard";
  let activePrId = null;
  let activeQuizId = null;
  let quizAnswers = {};
  let quizSubmitted = false;
  let noteFilter = "chapter";
  let timerMode = "focus";
  let timerRemaining = TIMER_PRESETS.focus;
  let timerInterval = null;
  let toastTimer = null;
  let mediaRecorder = null;
  let recordedChunks = [];

  function savePrefs() {
    try { localStorage.setItem(prefsStorageKey(currentUser?.id), JSON.stringify(prefs)); } catch {}
  }

  function resetSessionState() {
    chapterCache = {};
    aiViewCache.clear();
    ttsChunks = [];
    ttsChunkIndex = 0;
    ttsActive = false;
    ttsPrefetchInFlight.clear();
    if (activeTtsBlobUrl) {
      try { URL.revokeObjectURL(activeTtsBlobUrl); } catch {}
      activeTtsBlobUrl = null;
    }
    const audioEl = el("tts-audio");
    if (audioEl) { audioEl.pause(); audioEl.removeAttribute("src"); }
    if (el("audio-bar")) el("audio-bar").hidden = true;
    searchQuery = "";
    if (el("search-input")) el("search-input").value = "";
    hideSearchResults();
    activeView = "reader";
    activePrId = null;
    activeQuizId = null;
    quizAnswers = {};
    quizSubmitted = false;
    noteFilter = "chapter";
    if (timerInterval) { clearInterval(timerInterval); timerInterval = null; }
    timerMode = "focus";
    timerRemaining = TIMER_PRESETS.focus;
    ["explain-output", "translit-output", "recall-grade-output", "pending-pr-banner"].forEach((id) => {
      const node = el(id);
      if (node) { node.hidden = true; node.innerHTML = ""; }
    });
    if (el("note-input")) el("note-input").value = "";
    if (el("recall-answer-input")) el("recall-answer-input").value = "";
    if (el("recall-question-input")) el("recall-question-input").value = "";
    if (el("explain-focus-input")) el("explain-focus-input").value = "";
    if (el("translit-input")) el("translit-input").value = "";
    if (el("pr-instruction-input")) el("pr-instruction-input").value = "";
    if (window.RecallExtensions?.reset) window.RecallExtensions.reset();
    if (window.RecallLearning?.reset) window.RecallLearning.reset();
    if (window.RecallLibrary?.reset) window.RecallLibrary.reset();
    if (window.RecallTranslate?.closeStudio) window.RecallTranslate.closeStudio();
    book = {
      defaultCollectionId: "my-library",
      collections: [],
      sections: [],
      archivedChapters: [],
      trashedChapters: [],
      libraryFileCount: 0,
      proposals: [],
      notes: [],
      pomodoro: { settings: { focusMin: 25, shortBreakMin: 5, longBreakMin: 15, soundEnabled: true }, sessions: [] },
      quizzes: []
    };
  }

  function saveCache() {
    db.saveBook(book).catch(() => {});
  }

  function el(id) {
    return document.getElementById(id);
  }

  const escapeHtml = md.escapeHtml;
  const renderMarkdownWithToc = md.renderMarkdownWithToc;
  const highlightText = md.highlightText;

  function confirmDialog({ title = "Are you sure?", message = "", confirmText = "Confirm", cancelText = "Cancel", danger = false } = {}) {
    const overlay = el("confirm-overlay");
    if (!overlay) return Promise.resolve(window.confirm(message || title));
    el("confirm-title").textContent = title;
    el("confirm-message").textContent = message;
    const okBtn = el("confirm-ok-btn");
    const cancelBtn = el("confirm-cancel-btn");
    const closeBtn = el("confirm-close-btn");
    okBtn.textContent = confirmText;
    cancelBtn.textContent = cancelText;
    okBtn.className = danger ? "btn btn-danger btn-sm" : "btn btn-primary btn-sm";
    overlay.hidden = false;
    return new Promise((resolve) => {
      let settled = false;
      const done = (result) => {
        if (settled) return;
        settled = true;
        overlay.hidden = true;
        document.removeEventListener("keydown", onKey);
        overlay.onclick = null;
        okBtn.onclick = null;
        cancelBtn.onclick = null;
        closeBtn.onclick = null;
        resolve(result);
      };
      const onKey = (e) => {
        if (e.key === "Escape") {
          e.preventDefault();
          done(false);
        }
      };
      document.addEventListener("keydown", onKey);
      overlay.onclick = (e) => { if (e.target === overlay) done(false); };
      okBtn.onclick = () => done(true);
      cancelBtn.onclick = () => done(false);
      closeBtn.onclick = () => done(false);
      setTimeout(() => (danger ? cancelBtn : okBtn).focus(), 0);
    });
  }

  function showToast(message, kind = "") {
    const node = el("toast");
    node.textContent = message;
    node.className = `toast ${kind}`.trim();
    node.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { node.hidden = true; }, 4500);
  }

  function formatTime(iso) {
    try { return new Date(iso).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" }); }
    catch { return ""; }
  }

  function downloadFile(filename, content) {
    const blob = new Blob([content], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 500);
  }

  function playChime() {
    if (!book.pomodoro?.settings?.soundEnabled) return;
    try {
      const ctx = new (window.AudioContext || window.webkitAudioContext)();
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = "sine";
      osc.frequency.value = 660;
      gain.gain.setValueAtTime(0.08, ctx.currentTime);
      gain.gain.exponentialRampToValueAtTime(0.0001, ctx.currentTime + 0.6);
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start();
      osc.stop(ctx.currentTime + 0.62);
    } catch {}
  }

  function allChapters() {
    if (Array.isArray(book.collections) && book.collections.length) {
      return book.collections.flatMap((col) => col.chapters || []);
    }
    return (book.sections || []).flatMap((sec) => sec.chapters || []);
  }

  function activeChapterMeta() {
    const list = allChapters();
    return list.find((c) => c.id === prefs.activeChapterId) || list[0] || null;
  }

  function activeChapterFull() {
    const meta = activeChapterMeta();
    if (!meta) return null;
    return chapterCache[meta.id] || { ...meta, content: "" };
  }

  function applyTheme() {
    document.documentElement.setAttribute("data-theme", prefs.theme);
    el("theme-toggle").textContent = `Theme: ${prefs.theme.charAt(0).toUpperCase() + prefs.theme.slice(1)}`;
  }

  function syncTtsAvailability() {
    const langMeta = window.RecallTranslate?.findLang
      ? window.RecallTranslate.findLang(prefs.language)
      : languages.find((l) => l.code === prefs.language);
    const ttsOk = !(langMeta && langMeta.tts_supported === false);
    const ttsBtn = el("tts-btn");
    if (ttsBtn) {
      ttsBtn.disabled = !ttsOk;
      ttsBtn.setAttribute("aria-disabled", String(!ttsOk));
      ttsBtn.title = ttsOk
        ? "Read aloud (Sarvam Bulbul TTS)"
        : `${langMeta.label} supports translation & text chat. Read Aloud (Bulbul TTS) is available for 11 languages.`;
    }
    const speakToggle = el("tutor-speak-toggle");
    if (speakToggle) {
      speakToggle.disabled = !ttsOk;
      if (!ttsOk) speakToggle.checked = false;
      speakToggle.title = ttsOk
        ? "Auto-speak reply with Sarvam Bulbul TTS"
        : `${langMeta.label} replies in text only (Bulbul TTS supports 11 languages).`;
    }
  }

  function populateLanguages() {
    const select = el("language-select");
    select.innerHTML = languages.map((l) => `<option value="${escapeHtml(l.code)}">${escapeHtml(l.label)}</option>`).join("");
    select.value = languages.some((l) => l.code === prefs.language) ? prefs.language : (languages[0]?.code || "en-IN");
    if (el("translate-style-select")) el("translate-style-select").value = prefs.translateStyle || "formal";
    el("pace-select").value = prefs.pace || "1.0";
    if (window.RecallTranslate?.syncQuickSelectors) window.RecallTranslate.syncQuickSelectors();
    populateVoices(true);
    syncTtsAvailability();
  }

  function populateVoices(autoSwitch = false) {
    const select = el("voice-select");
    if (!select) return;
    const langMatch = prefs.language === "hinglish" ? "en-IN" : prefs.language;
    const matching = voices.filter((v) => v.lang === langMatch);
    const ordered = [...voices].sort((a, b) => (a.lang === langMatch ? -1 : b.lang === langMatch ? 1 : 0));
    select.innerHTML = ordered.map((v) => `<option value="${escapeHtml(v.id)}">${escapeHtml(v.label)}</option>`).join("");
    const currentMatches = matching.some((v) => v.id === prefs.speaker);
    if ((!autoSwitch || currentMatches) && ordered.some((v) => v.id === prefs.speaker)) {
      select.value = prefs.speaker;
    } else if (matching[0]) {
      prefs.speaker = matching[0].id;
      select.value = matching[0].id;
      savePrefs();
    } else if (ordered[0]) {
      prefs.speaker = ordered[0].id;
      select.value = ordered[0].id;
      savePrefs();
    }
  }

  function effectiveTranslateTarget() {
    return prefs.translateTargetLanguage || (prefs.language && prefs.language !== "en-IN" ? prefs.language : "hi-IN");
  }

  function translationKey(ch, targetLang = null, style = null) {
    if (!ch) return "";
    const tgt = targetLang || effectiveTranslateTarget();
    const st = style || prefs.translateStyle || "formal";
    return `tr::${ch.id}::${ch.base_sha256 || ""}::${tgt}::${st}`;
  }

  function explanationKey(ch) {
    if (!ch) return "";
    return `exp::${ch.id}::${ch.base_sha256 || ""}::${prefs.language}`;
  }

  function getCachedTranslation(ch) {
    const k = translationKey(ch);
    return k ? aiViewCache.get(k) || null : null;
  }

  function getCachedExplanation(ch) {
    const k = explanationKey(ch);
    return k ? aiViewCache.get(k) || null : null;
  }

  async function hydrateAiCacheForChapter(ch) {
    if (!ch) return;
    const trKey = translationKey(ch);
    const expKey = explanationKey(ch);
    const [tr, exp] = await Promise.all([
      db.getAiCache(trKey),
      db.getAiCache(expKey)
    ]);
    if (tr) aiViewCache.set(trKey, tr);
    if (exp) aiViewCache.set(expKey, exp);
  }

  function httpError(message, status, code) {
    const err = new Error(message);
    err.status = status;
    if (code) err.code = code;
    return err;
  }

  function showAuthOverlay(visible) {
    el("auth-overlay").hidden = !visible;
    if (el("auth-mode-tabs")) el("auth-mode-tabs").hidden = !multiUserMode;
    if (multiUserMode) {
      el("auth-user-label").textContent = "Email";
      if (el("auth-user-input").value === "admin") el("auth-user-input").value = "";
      el("auth-user-input").type = "email";
    } else {
      el("auth-user-label").textContent = "Username";
      el("auth-user-input").type = "text";
    }
    if (visible) (el("auth-user-input").value ? el("auth-pass-input") : el("auth-user-input"))?.focus();
  }

  function setAuthMode(mode) {
    authMode = mode === "signup" ? "signup" : "login";
    el("auth-tab-login")?.classList.toggle("active", authMode === "login");
    el("auth-tab-signup")?.classList.toggle("active", authMode === "signup");
    if (el("auth-name-wrap")) el("auth-name-wrap").hidden = authMode !== "signup";
    el("auth-heading").textContent = authMode === "signup" ? "Create your Recall account" : "Sign in to Recall";
    el("auth-submit-btn").textContent = authMode === "signup" ? "Create Account" : "Sign In";
    el("auth-error").hidden = true;
  }

  function authHeaders(extra = {}) {
    const headers = { ...extra };
    if (csrfToken) headers["X-CSRF-Token"] = csrfToken;
    return headers;
  }

  function handleApiCodeError(data, status) {
    if (status === 400 && data?.code === "missing_api_key" && multiUserMode) {
      showToast(data.error || "SARVAM_API_KEY is missing in .env on the server.", "error");
    }
  }

  async function apiGet(path) {
    const res = await fetch(path, { cache: "no-store", credentials: "same-origin" });
    const data = await res.json().catch(() => ({}));
    if (res.status === 401) {
      authRequired = true;
      isAuthenticated = false;
      showAuthOverlay(true);
      throw httpError(data.error || "Authentication required.", 401, data.code);
    }
    if (!res.ok) {
      handleApiCodeError(data, res.status);
      throw httpError(data.error || `Request failed (${res.status}).`, res.status, data.code);
    }
    return data;
  }

  async function apiPost(path, payload, opts = {}) {
    const headers = authHeaders({ "Content-Type": "application/json" });
    if (opts.idempotencyKey) headers["Idempotency-Key"] = opts.idempotencyKey;
    const res = await fetch(path, {
      method: opts.method || "POST",
      credentials: "same-origin",
      headers,
      body: JSON.stringify(payload)
    });
    const data = await res.json().catch(() => ({}));
    if (res.status === 401 && path !== "/api/auth/login" && path !== "/api/auth/signup") {
      authRequired = true;
      isAuthenticated = false;
      showAuthOverlay(true);
      throw httpError(data.error || "Authentication required.", 401, data.code);
    }
    if (!res.ok) {
      handleApiCodeError(data, res.status);
      throw httpError(data.error || `Request failed (${res.status}).`, res.status, data.code);
    }
    return data;
  }

  async function apiDelete(path) {
    const res = await fetch(path, {
      method: "DELETE",
      credentials: "same-origin",
      headers: authHeaders()
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw httpError(data.error || `Request failed (${res.status}).`, res.status, data.code);
    return data;
  }

  async function refreshSettingsModal() {
    if (!multiUserMode) return;
    el("settings-user-label").textContent = currentUser ? `${currentUser.displayName || currentUser.email} · ${currentUser.email}` : "Signed in";
    try {
      const tokRes = await apiGet("/api/settings/tokens");
      const list = el("settings-token-list");
      const tokens = tokRes.tokens || [];
      list.innerHTML = tokens.length
        ? tokens.map((t) => `<div class="saved-item"><div class="saved-item-row"><span class="small"><strong>${escapeHtml(t.label)}</strong> · ${escapeHtml(t.masked)}</span><button class="link-btn danger-text" data-revoke-tok="${escapeHtml(t.id)}" type="button">Revoke</button></div></div>`).join("")
        : `<div class="muted tiny">No active tokens.</div>`;
      list.querySelectorAll("[data-revoke-tok]").forEach((btn) => {
        btn.onclick = async () => {
          await apiPost("/api/settings/tokens/revoke", { id: btn.dataset.revokeTok });
          await refreshSettingsModal();
        };
      });
    } catch {}
  }

  function buildMcpConfigJson(token) {
    const bearer = token || "YOUR_MCP_TOKEN";
    return JSON.stringify(
      {
        mcpServers: {
          recall: {
            url: `${window.location.origin}/api/mcp`,
            headers: {
              Authorization: `Bearer ${bearer}`
            }
          }
        }
      },
      null,
      2
    );
  }

  async function copyTextWithFeedback(text, btn, okLabel = "Copied!") {
    let copied = false;
    if (navigator.clipboard?.writeText) {
      try {
        await navigator.clipboard.writeText(text);
        copied = true;
      } catch {}
    }
    if (!copied) {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.setAttribute("readonly", "");
      ta.style.position = "fixed";
      ta.style.left = "-9999px";
      ta.style.top = "-9999px";
      document.body.appendChild(ta);
      ta.select();
      try {
        copied = document.execCommand("copy");
      } catch {}
      document.body.removeChild(ta);
    }
    if (copied && btn) {
      const prev = btn.dataset.origLabel || btn.textContent;
      btn.dataset.origLabel = prev;
      btn.textContent = okLabel;
      clearTimeout(btn._copyTimer);
      btn._copyTimer = setTimeout(() => {
        btn.textContent = prev;
      }, 1500);
    }
    return copied;
  }

  function openSettingsModal(feedbackMsg = "", isInfo = false) {
    const fb = el("settings-feedback");
    if (feedbackMsg) {
      fb.textContent = feedbackMsg;
      fb.className = isInfo ? "auth-note" : "auth-error";
      fb.hidden = false;
    } else {
      fb.hidden = true;
    }
    const createdBox = el("settings-token-created");
    if (createdBox) {
      createdBox.textContent = "";
      createdBox.hidden = true;
    }
    const mcpSnippet = buildMcpConfigJson("");
    const snippetEl = el("settings-mcp-snippet");
    if (snippetEl) snippetEl.textContent = mcpSnippet;
    const copyBtn = el("settings-copy-mcp-btn");
    if (copyBtn) copyBtn.onclick = () => copyTextWithFeedback(mcpSnippet, copyBtn);
    el("settings-overlay").hidden = false;
    refreshSettingsModal();
  }

  async function checkAuthSession() {
    try {
      const me = await fetch("/api/auth/me", { cache: "no-store", credentials: "same-origin" }).then((r) => r.json());
      authRequired = Boolean(me.auth_required);
      multiUserMode = Boolean(me.multi_user);
      currentUser = me.user || null;
      csrfToken = me.csrf_token || null;
      if (currentUser?.id && db.setUserScope) {
        db.setUserScope(currentUser.id);
        prefs = loadPrefs(currentUser.id);
        populateLanguages();
      }
      el("logout-btn").hidden = !authRequired || !me.authenticated;
      if (el("settings-btn")) el("settings-btn").hidden = !multiUserMode || !me.authenticated;
      if (authRequired && !me.authenticated) {
        isAuthenticated = false;
        setAuthMode("login");
        showAuthOverlay(true);
        return false;
      }
      isAuthenticated = true;
      showAuthOverlay(false);
      return true;
    } catch {
      isAuthenticated = true;
      return true;
    }
  }

  async function checkHealth() {
    const pill = el("connection-status");
    const label = el("connection-label");
    if (!navigator.onLine) {
      pill.className = "status-pill offline";
      label.textContent = "Offline · cached data active";
      return;
    }
    try {
      const data = await apiGet("/api/health");
      if (Array.isArray(data.languages) && data.languages.length > 0) {
        languages = data.languages;
        populateLanguages();
      }
      if (data.translate_capabilities && window.RecallTranslate?.setCapabilities) {
        window.RecallTranslate.setCapabilities(data.translate_capabilities);
      }
      if (Array.isArray(data.voices) && data.voices.length > 0) {
        voices = data.voices;
        populateVoices(true);
      }
      el("model-name").textContent = prefs.model || data.model || "sarvam-105b";
      if (window.RecallExtensions && Array.isArray(data.token_factory_models)) {
        window.RecallExtensions.populateModels(el, prefs, data.token_factory_models);
      }
      if (Array.isArray(data.products)) el("products-count").textContent = `${data.products.length} APIs`;
      if (typeof data.mcp_tools === "number") el("mcp-count").textContent = `${data.mcp_tools} MCP`;
      if (data.api_key_configured) {
        if (el("ai-caps-tag")) el("ai-caps-tag").hidden = false;
        if (el("no-key-tag")) el("no-key-tag").hidden = true;
        pill.className = "status-pill online";
        label.textContent = multiUserMode
          ? (data.api_key_source === "personal" ? "Online · Personal key ready" : "Online · Sarvam AI ready")
          : "Online · Sarvam AI + MCP ready";
      } else {
        if (el("ai-caps-tag")) el("ai-caps-tag").hidden = true;
        if (el("no-key-tag")) {
          el("no-key-tag").hidden = false;
          el("no-key-tag").textContent = "AI inactive · Missing .env key";
        }
        pill.className = "status-pill offline";
        label.textContent = "API key missing in .env";
      }
    } catch {
      pill.className = "status-pill offline";
      label.textContent = "Offline · local cache mode";
    }
  }

  async function loadChapter(chapterId) {
    if (!chapterId) return;
    try {
      const full = await apiGet(`/api/chapters/read?id=${encodeURIComponent(chapterId)}`);
      chapterCache[chapterId] = full;
      await db.saveChapter(full);
      await hydrateAiCacheForChapter(full);
    } catch {
      const cached = await db.getChapter(chapterId);
      if (cached) {
        chapterCache[chapterId] = cached;
        await hydrateAiCacheForChapter(cached);
      }
    }
  }

  let syncInFlight = null;
  async function syncBook(silent = true) {
    if (!isAuthenticated) return;
    if (syncInFlight) return syncInFlight;
    syncInFlight = (async () => {
      try {
        book = await apiGet("/api/book");
        saveCache();
        const meta = activeChapterMeta();
        if (meta) {
          prefs.activeChapterId = meta.id;
          savePrefs();
          await loadChapter(meta.id);
        }
        renderAll();
        if (syncQueue) syncQueue.flush();
        if (!silent) showToast("Synced with disk store & MCP queue.", "success");
      } catch (err) {
        if (err?.status === 401) return;
        if (!silent) showToast("Could not reach server; showing cached data.", "error");
        renderAll();
      }
    })().finally(() => { syncInFlight = null; });
    return syncInFlight;
  }

  let readerScrollTop = 0;

  function applyPanelLayout() {
    const shell = document.querySelector(".app-shell");
    if (!shell) return;
    const leftClosed = Boolean(prefs.leftCollapsed);
    const rightClosed = Boolean(prefs.rightCollapsed);
    shell.classList.toggle("left-collapsed", leftClosed);
    shell.classList.toggle("right-collapsed", rightClosed);
    const leftBtn = el("toggle-left-sidebar-btn");
    const rightBtn = el("toggle-right-panel-btn");
    if (leftBtn) {
      leftBtn.setAttribute("aria-pressed", String(leftClosed));
      leftBtn.title = leftClosed ? "Show left sidebar (Ctrl+B)" : "Collapse left sidebar (Ctrl+B)";
    }
    if (rightBtn) {
      rightBtn.setAttribute("aria-pressed", String(rightClosed));
      rightBtn.title = rightClosed ? "Show AI panel (Ctrl+J)" : "Collapse AI panel (Ctrl+J)";
    }
    syncMobileBackdrop();
  }

  function syncMobileBackdrop() {
    const mobile = isMobileViewport();
    const sidebar = el("sidebar");
    const studyPanel = el("study-panel");
    const colPanel = el("collection-panel");
    const backdrop = el("mobile-backdrop");
    const sidebarOpen = Boolean(mobile && sidebar?.classList.contains("open"));
    const studyOpen = Boolean(mobile && studyPanel?.classList.contains("open"));
    const colOpen = Boolean(mobile && colPanel && !colPanel.hidden);
    const anyOpen = sidebarOpen || studyOpen || colOpen;
    if (backdrop) backdrop.hidden = !anyOpen;
    document.body.classList.toggle("drawer-open", anyOpen);
    const mobileStudyBtn = el("mobile-study-toggle");
    if (mobileStudyBtn) mobileStudyBtn.setAttribute("aria-pressed", String(studyOpen));
    const menuBtn = el("menu-toggle");
    if (menuBtn) menuBtn.setAttribute("aria-pressed", String(sidebarOpen));
  }

  function closeMobileSidebar() {
    el("sidebar")?.classList.remove("open");
    syncMobileBackdrop();
  }

  function closeMobileStudyPanel() {
    el("study-panel")?.classList.remove("open");
    syncMobileBackdrop();
  }

  function closeMobileDrawers() {
    window.RecallLibrary?.closeMenus?.();
    el("sidebar")?.classList.remove("open");
    el("study-panel")?.classList.remove("open");
    if (isMobileViewport() && !prefs.collectionPanelHidden) {
      prefs.collectionPanelHidden = true;
      window.RecallLibrary?.renderCollectionPanel?.();
    }
    syncMobileBackdrop();
  }

  function openMobileSidebar() {
    el("study-panel")?.classList.remove("open");
    if (isMobileViewport() && !prefs.collectionPanelHidden) {
      prefs.collectionPanelHidden = true;
      window.RecallLibrary?.renderCollectionPanel?.();
    }
    el("sidebar")?.classList.add("open");
    syncMobileBackdrop();
  }

  function openMobileStudyPanel() {
    el("sidebar")?.classList.remove("open");
    if (isMobileViewport() && !prefs.collectionPanelHidden) {
      prefs.collectionPanelHidden = true;
      window.RecallLibrary?.renderCollectionPanel?.();
    }
    el("study-panel")?.classList.add("open");
    syncMobileBackdrop();
  }

  function updateTopbar() {
    const prefixEl = el("breadcrumb-prefix");
    const colEl = el("breadcrumb-collection");
    const colSep = el("breadcrumb-collection-sep");
    const titleEl = el("topbar-title");
    const chActions = el("topbar-chapter-actions");
    if (!titleEl) return;
    const ch = activeChapterMeta();
    const colName = ch?.collectionTitle || window.RecallLibrary?.activeCollection?.()?.title || "";
    const viewMeta = {
      dashboard: { prefix: "Recall", col: "", title: "Home", showChapterActions: false },
      library: { prefix: "Library", col: colName, title: ch ? ch.title : "Chapters", showChapterActions: Boolean(ch) },
      reader: { prefix: "Library", col: colName, title: ch ? ch.title : "Empty Workspace", showChapterActions: Boolean(ch) },
      learn: { prefix: "Learn", col: colName, title: ch ? ch.title : "Select a chapter", showChapterActions: Boolean(ch) },
      practice: { prefix: "Quizzes", col: "", title: ch ? ch.title : "Mock Exams & Quizzes", showChapterActions: false },
      flashcards: { prefix: "Flashcards", col: "", title: ch ? ch.title : "All Chapters", showChapterActions: false },
      revise: { prefix: "Revision", col: "", title: ch ? ch.title : "Select a chapter", showChapterActions: false },
      progress: { prefix: "Recall", col: "", title: "Progress", showChapterActions: false },
      archive: { prefix: "Library", col: "", title: "Archive", showChapterActions: false },
      trash: { prefix: "Library", col: "", title: "Trash", showChapterActions: false },
      prs: { prefix: "Library", col: "", title: "Pull Requests", showChapterActions: false },
      editor: { prefix: "Editing", col: colName, title: ch ? ch.title : "Chapter", showChapterActions: Boolean(ch) },
      pr: { prefix: "Pull Request", col: "", title: "Review Diff", showChapterActions: false }
    };
    const meta = viewMeta[activeView] || viewMeta.dashboard;
    if (prefixEl) prefixEl.textContent = meta.prefix;
    if (colEl && colSep) {
      const showCol = Boolean(meta.col);
      colEl.hidden = !showCol;
      colSep.hidden = !showCol;
      colEl.textContent = meta.col;
    }
    titleEl.textContent = meta.title;
    if (chActions) chActions.hidden = !meta.showChapterActions;
  }

  function setView(view) {
    if (activeView === "reader" && view !== "reader") {
      readerScrollTop = el("reader-view")?.scrollTop || 0;
    }
    const normalized = view === "library" ? "reader" : view;
    activeView = normalized;
    ["dashboard", "progress", "archive", "trash", "prs", "learn", "practice", "flashcards", "revise", "reader", "editor", "pr"].forEach((name) => {
      const node = el(`${name}-view`);
      if (node) node.hidden = normalized !== name;
    });
    const modeNav = el("mode-nav");
    if (modeNav) {
      modeNav.hidden = ["progress", "archive", "trash", "prs", "pr"].includes(normalized);
    }
    document.querySelectorAll("[data-workspace-view]").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.workspaceView === normalized);
    });
    el("edit-toggle-btn").textContent = normalized === "editor" ? "Reading" : "Edit";
    updateTopbar();
    if (window.RecallLibrary) {
      window.RecallLibrary.updateSidebarNavActive();
      window.RecallLibrary.renderCollectionPanel();
      if (normalized === "reader" || normalized === "editor") {
        window.RecallLibrary.renderChapterAttachments(activeChapterFull());
      } else if (normalized === "archive") {
        window.RecallLibrary.renderArchiveView();
      } else if (normalized === "trash") {
        window.RecallLibrary.renderTrashView();
      } else if (normalized === "prs") {
        window.RecallLibrary.renderPrsView();
      }
    }
    if (normalized === "reader" && el("reader-view")) {
      requestAnimationFrame(() => { el("reader-view").scrollTop = readerScrollTop; });
    }
  }

  function renderSidebar() {
    const proposals = book.proposals || [];
    const totalPending = proposals.filter((p) => p.status === "pending").length;
    if (el("pr-pending-count")) el("pr-pending-count").textContent = String(totalPending);
    if (window.RecallLibrary) {
      window.RecallLibrary.renderSidebarCollections();
      window.RecallLibrary.updateSidebarNavActive();
    }
  }

  function renderReader() {
    const ch = activeChapterFull();
    if (!ch) {
      updateTopbar();
      el("chapter-meta").textContent = "Shared disk store: chapters/ · reviews/ · notes/ · quizzes/";
      el("detected-lang-badge").hidden = true;
      el("chapter-heading").textContent = "Your Recall book is ready";
      el("bilingual-bar").hidden = true;
      document.querySelector(".chapter-article")?.classList.remove("wide-split");
      el("chapter-toc").hidden = true;
      el("pending-pr-banner").hidden = true;
      el("explain-output").hidden = true;
      el("chapter-body").innerHTML = `
        <div class="empty-state-card">
          <p><strong>No content preloaded</strong> — add your own study material via PDF, image, Markdown, or MCP:</p>
          <div class="empty-actions">
            <button class="btn btn-primary" id="empty-upload-btn" type="button">Upload PDF / Image</button>
            <button class="btn btn-secondary" id="empty-new-btn" type="button">+ New Chapter</button>
          </div>
          <p class="muted small" style="margin-top:8px">Connect any MCP client to <code>${escapeHtml(window.location.origin)}/api/mcp</code> (${escapeHtml((el("mcp-count")?.textContent || "29 MCP").replace(/MCP$/i, "tools"))} for reading, proposal-only edits, PDF import, and Sarvam AI):</p>
          <div style="display:flex;justify-content:flex-end;margin-bottom:6px">
            <button class="btn btn-secondary btn-sm" id="empty-copy-mcp-btn" type="button">Copy MCP Config</button>
          </div>
          <pre><code id="empty-mcp-snippet"></code></pre>
        </div>
      `;
      const emptyMcpJson = buildMcpConfigJson("");
      const emptySnippetEl = el("empty-mcp-snippet");
      if (emptySnippetEl) emptySnippetEl.textContent = emptyMcpJson;
      const emptyCopyBtn = el("empty-copy-mcp-btn");
      if (emptyCopyBtn) emptyCopyBtn.onclick = () => copyTextWithFeedback(emptyMcpJson, emptyCopyBtn);
      el("empty-upload-btn").onclick = () => window.RecallLibrary ? window.RecallLibrary.openImportFirstModal() : el("pdf-input").click();
      el("empty-new-btn").onclick = () => window.RecallLibrary ? window.RecallLibrary.openNewChapterModal() : el("new-chapter-btn").click();
      if (window.RecallLibrary) window.RecallLibrary.renderChapterAttachments(null);
      return;
    }

    updateTopbar();
    el("chapter-meta").textContent = `${ch.collectionTitle || ch.sectionTitle || "My Library"} · ${ch.sourcePages || "Markdown"} · ${ch.wordCount || 0} words · ${ch.readMinutes || 1} min read`;
    el("chapter-heading").textContent = ch.title;

    const langBadge = el("detected-lang-badge");
    if (ch.detectedLanguage) { langBadge.hidden = false; langBadge.textContent = `Detected: ${ch.detectedLanguage}`; }
    else { langBadge.hidden = true; }
    if (el("prism-triage-badge")) el("prism-triage-badge").hidden = true;

    el("bilingual-bar").hidden = false;
    document.querySelectorAll("[data-reader-mode]").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.readerMode === (prefs.readerMode || "original"));
    });
    const article = document.querySelector(".chapter-article");
    const cachedTr = getCachedTranslation(ch);
    const mode = prefs.readerMode || "original";
    article?.classList.toggle("wide-split", mode === "split");

    const { html: origHtml, toc } = renderMarkdownWithToc(ch.content);
    const tgtCode = effectiveTranslateTarget();
    const tgtMeta = window.RecallTranslate?.findLang ? window.RecallTranslate.findLang(tgtCode) : null;
    const langLabel = tgtMeta?.label || languages.find((l) => l.code === tgtCode)?.label || tgtCode;
    const rtlAttr = tgtMeta?.rtl ? ` dir="rtl"` : "";

    if (mode === "original") {
      el("chapter-body").innerHTML = origHtml;
    } else if (mode === "translated") {
      if (cachedTr) {
        el("chapter-body").innerHTML = `<div class="muted tiny" style="margin-bottom:10px">Cached translation: ${escapeHtml(cachedTr.languageLabel)} · ${escapeHtml(cachedTr.styleLabel || "")} (${escapeHtml(cachedTr.model || "")}) · <button class="link-btn" id="open-studio-inline-btn" type="button">Compare / Edit / Save</button></div><div${rtlAttr}>${renderMarkdownWithToc(cachedTr.text).html}</div>`;
        if (el("open-studio-inline-btn")) {
          el("open-studio-inline-btn").onclick = () => window.RecallTranslate?.openTranslateStudio({ scope: "chapter", chapter: ch, useChapterId: true, initialTranslatedText: cachedTr.text, targetLanguage: tgtCode });
        }
      } else {
        el("chapter-body").innerHTML = `<div class="empty-state-card"><p>No cached <strong>${escapeHtml(langLabel)}</strong> translation yet (0 API calls made automatically).</p><div class="empty-actions"><button class="btn btn-primary" id="inline-translate-btn" type="button">Translate Now (${escapeHtml(langLabel)})</button><button class="btn btn-secondary" id="open-studio-inline-btn" type="button">Open Translate Studio</button></div></div>`;
        el("inline-translate-btn").onclick = () => runTranslateForView(ch);
        if (el("open-studio-inline-btn")) el("open-studio-inline-btn").onclick = () => window.RecallTranslate?.openTranslateStudio({ scope: "chapter", chapter: ch, useChapterId: true, targetLanguage: tgtCode });
      }
    } else {
      const rightPane = cachedTr
        ? `<div class="split-pane-label">${escapeHtml(cachedTr.languageLabel)} · ${escapeHtml(cachedTr.styleLabel || "")} <button class="link-btn" id="open-studio-inline-btn" type="button" style="float:right">Edit / Save</button></div><div${rtlAttr}>${renderMarkdownWithToc(cachedTr.text).html}</div>`
        : `<div class="split-pane-label">${escapeHtml(langLabel)}</div><p class="muted small">Not translated yet. Click below only when you want to call Sarvam Translate.</p><button class="btn btn-primary btn-sm" id="inline-translate-btn" type="button">Translate Now</button>`;
      el("chapter-body").innerHTML = `<div class="split-grid"><div class="split-pane"><div class="split-pane-label">Original</div>${origHtml}</div><div class="split-pane">${rightPane}</div></div>`;
      if (el("inline-translate-btn")) el("inline-translate-btn").onclick = () => runTranslateForView(ch);
      if (el("open-studio-inline-btn")) {
        el("open-studio-inline-btn").onclick = () => window.RecallTranslate?.openTranslateStudio({ scope: "chapter", chapter: ch, useChapterId: true, initialTranslatedText: cachedTr?.text || "", targetLanguage: tgtCode });
      }
    }

    el("chapter-body").querySelectorAll("[data-copy-code]").forEach((btn) => {
      btn.onclick = async () => {
        const codeText = btn.closest(".code-block")?.querySelector("code")?.textContent || "";
        try {
          await navigator.clipboard.writeText(codeText);
          btn.textContent = "Copied";
          setTimeout(() => { btn.textContent = "Copy"; }, 1200);
        } catch {}
      };
    });

    const tocEl = el("chapter-toc");
    if (toc.length >= 2) {
      tocEl.hidden = false;
      tocEl.innerHTML = `<div class="chapter-toc-title">On this page</div>` +
        toc.map((t) => `<button type="button" class="toc-link depth-${t.level}" data-target="${t.id}">${escapeHtml(t.text)}</button>`).join("");
      tocEl.querySelectorAll(".toc-link").forEach((btn) => {
        btn.onclick = () => { document.getElementById(btn.dataset.target)?.scrollIntoView({ behavior: "smooth", block: "start" }); };
      });
    } else {
      tocEl.hidden = true;
    }

    const pendingPr = (book.proposals || []).find((p) => p.chapterId === ch.id && p.status === "pending");
    if (pendingPr && activeView !== "pr") {
      el("pending-pr-banner").hidden = false;
      el("pending-pr-banner-text").textContent = pendingPr.summary;
      el("review-pending-btn").onclick = async () => { activePrId = pendingPr.id; setView("pr"); await renderPrView(); };
    } else {
      el("pending-pr-banner").hidden = true;
    }

    const cachedExplain = getCachedExplanation(ch);
    const explainOut = el("explain-output");
    if (cachedExplain) {
      explainOut.hidden = false;
      explainOut.innerHTML = `<div class="muted tiny" style="margin-bottom:6px">Cached explanation (${escapeHtml(cachedExplain.languageLabel)})</div>${renderMarkdownWithToc(cachedExplain.text).html}`;
    } else {
      explainOut.hidden = true;
    }
    if (window.RecallLibrary) window.RecallLibrary.renderChapterAttachments(ch);
  }

  async function renderPrView() {
    let pr = (book.proposals || []).find((p) => p.id === activePrId);
    try {
      pr = await apiGet(`/api/reviews/${encodeURIComponent(activePrId)}`);
    } catch {}
    if (!pr) { setView("reader"); renderReader(); return; }

    const badgeClass = pr.status === "approved" ? "badge-approved" : (pr.status === "rejected" || pr.status === "reverted") ? "badge-rejected" : "badge-amber";
    el("pr-status-badge").className = `badge ${badgeClass}`;
    el("pr-status-badge").textContent = pr.status;
    el("pr-diff-stats").innerHTML = `<span class="plus">+${pr.diff?.additions || 0}</span><span class="minus">-${pr.diff?.deletions || 0}</span>`;
    el("pr-timestamp").textContent = `${pr.kind || "edit"} · ${pr.source || "pr"} · ${formatTime(pr.createdAt)}`;
    el("pr-summary").textContent = pr.summary;
    el("pr-rationale").textContent = pr.rationale;
    el("pr-stale-warning").hidden = !pr.hasConflict;

    const covWarn = el("pr-coverage-warning");
    if (covWarn) {
      if (pr.pageCoverage?.has_gaps && pr.pageCoverage.message) {
        covWarn.textContent = pr.pageCoverage.message;
        covWarn.hidden = false;
      } else {
        covWarn.hidden = true;
      }
    }

    const formulaFlags = Array.isArray(pr.formulaFlags) ? pr.formulaFlags : [];
    const flaggedLines = new Set(formulaFlags.map((f) => Number(f.line)));
    const fWarn = el("pr-formula-warnings");
    if (fWarn) {
      if (formulaFlags.length) {
        const items = formulaFlags.slice(0, 6).map((f) => `<li><strong>${escapeHtml(f.page_ref || "Page 1")} (line ${escapeHtml(String(f.line))}):</strong> ${escapeHtml(f.reason)} <code>${escapeHtml(f.formula)}</code></li>`).join("");
        const more = formulaFlags.length > 6 ? `<li class="muted">+${formulaFlags.length - 6} more flagged line(s).</li>` : "";
        fWarn.innerHTML = `<strong>${formulaFlags.length} formula line${formulaFlags.length === 1 ? "" : "s"} flagged for review:</strong><ul>${items}${more}</ul>`;
        fWarn.hidden = false;
      } else {
        fWarn.hidden = true;
        fWarn.innerHTML = "";
      }
    }

    const prCard = document.querySelector(".pr-card");
    const splitEl = el("pr-review-split");
    const sourcePane = el("pr-source-pane");
    const sourceBody = el("pr-source-body");
    const srcDoc = pr.sourceDocument || null;
    if (sourcePane && sourceBody && srcDoc?.url) {
      const isImg = /^image\//i.test(srcDoc.mimeType || "");
      el("pr-source-filename").textContent = srcDoc.filename || "Source file";
      el("pr-source-open-link").href = srcDoc.url;
      sourceBody.innerHTML = isImg
        ? `<img src="${escapeHtml(srcDoc.url)}" alt="${escapeHtml(srcDoc.filename || "Source image")}" class="pr-source-img" />`
        : `<iframe src="${escapeHtml(srcDoc.url)}" title="${escapeHtml(srcDoc.filename || "Source PDF")}" class="pr-source-iframe"></iframe>`;
      sourcePane.hidden = false;
      splitEl?.classList.add("has-source");
      prCard?.classList.add("has-source");
    } else if (sourcePane && sourceBody) {
      sourcePane.hidden = true;
      sourceBody.innerHTML = "";
      splitEl?.classList.remove("has-source");
      prCard?.classList.remove("has-source");
    }

    el("pr-draft-editor").hidden = true;

    el("diff-table").innerHTML = (pr.diff?.rows || []).map((row) => {
      const baseCls = row.type === "add" ? "add" : row.type === "delete" ? "delete" : "equal";
      const flagCls = row.new_line != null && flaggedLines.has(Number(row.new_line)) ? " formula-flag" : "";
      const sig = row.type === "add" ? "+" : row.type === "delete" ? "-" : " ";
      return `<tr class="${baseCls}${flagCls}"><td class="ln">${row.old_line ?? ""}</td><td class="ln">${row.new_line ?? ""}</td><td class="sig">${sig}</td><td>${escapeHtml(row.text)}</td></tr>`;
    }).join("");

    el("pr-card-actions").hidden = pr.status !== "pending";
    el("pr-revert-actions").hidden = !pr.canRevert;
  }

  function renderQuizzes() {
    const activeContainer = el("active-quiz-container");
    const quizzes = book.quizzes || [];
    const quiz = quizzes.find((q) => q.id === activeQuizId);
    if (quiz) {
      const score = quizSubmitted ? quiz.questions.reduce((acc, q, idx) => acc + (quizAnswers[idx] === q.answer_index ? 1 : 0), 0) : 0;
      const cardsHtml = quiz.questions.map((q, qIdx) => {
        const picked = quizAnswers[qIdx];
        const opts = q.options.map((opt, oIdx) => {
          let cls = "quiz-option";
          if (quizSubmitted) { if (oIdx === q.answer_index) cls += " correct"; else if (picked === oIdx) cls += " wrong"; }
          else if (picked === oIdx) cls += " selected";
          return `<button type="button" class="${cls}" data-q="${qIdx}" data-o="${oIdx}" ${quizSubmitted ? "disabled" : ""}>${escapeHtml(opt)}</button>`;
        }).join("");
        return `<div class="quiz-question-card"><strong>${qIdx + 1}. ${escapeHtml(q.question)}</strong>${opts}${quizSubmitted ? `<div class="quiz-explanation"><strong>Explanation:</strong> ${escapeHtml(q.explanation)}</div>` : ""}</div>`;
      }).join("");

      activeContainer.innerHTML = `<div class="panel-card"><div class="panel-card-head"><h3>${escapeHtml(quiz.title)}</h3><button class="link-btn" id="close-quiz-btn" type="button">Close</button></div>${quizSubmitted ? `<div class="badge badge-approved">Score: ${score} / ${quiz.questions.length}</div>` : ""}${cardsHtml}${quizSubmitted ? `<button class="btn btn-secondary btn-block" id="retake-quiz-btn" type="button">Retake Quiz</button>` : `<button class="btn btn-primary btn-block" id="submit-quiz-btn" type="button">Submit Answers</button>`}</div>`;
      activeContainer.querySelectorAll(".quiz-option").forEach((btn) => { btn.onclick = () => { quizAnswers[Number(btn.dataset.q)] = Number(btn.dataset.o); renderQuizzes(); }; });
      if (el("close-quiz-btn")) el("close-quiz-btn").onclick = () => { activeQuizId = null; renderQuizzes(); };
      if (el("retake-quiz-btn")) el("retake-quiz-btn").onclick = () => { quizAnswers = {}; quizSubmitted = false; renderQuizzes(); };
      if (el("submit-quiz-btn")) {
        el("submit-quiz-btn").onclick = async () => {
          quizSubmitted = true;
          const finalScore = quiz.questions.reduce((acc, q, idx) => acc + (quizAnswers[idx] === q.answer_index ? 1 : 0), 0);
          quiz.lastScore = `${finalScore}/${quiz.questions.length}`;
          saveCache();
          renderQuizzes();
          await queueMutation("Save quiz score", "/api/quizzes/score", { id: quiz.id, score: finalScore, total: quiz.questions.length });
        };
      }
    } else {
      activeContainer.innerHTML = "";
    }

    const savedList = el("saved-quiz-list");
    if (quizzes.length === 0) { savedList.innerHTML = `<div class="muted small">No saved quizzes yet.</div>`; return; }
    savedList.innerHTML = "";
    for (const q of [...quizzes].reverse()) {
      const div = document.createElement("div");
      div.className = "saved-item";
      div.innerHTML = `<div class="saved-item-row"><strong class="chapter-item-title">${escapeHtml(q.title)}</strong>${q.lastScore ? `<span class="badge badge-approved">${escapeHtml(q.lastScore)}</span>` : ""}</div><div class="saved-item-row"><span class="muted tiny">${q.questions.length} Qs · ${escapeHtml(formatTime(q.createdAt))}</span><div style="display:flex;gap:6px"><button class="btn btn-secondary btn-sm" data-open type="button">Practice</button><button class="btn btn-ghost btn-sm danger-text" data-del type="button">×</button></div></div>`;
      div.querySelector("[data-open]").onclick = () => { activeQuizId = q.id; quizAnswers = {}; quizSubmitted = false; renderQuizzes(); };
      div.querySelector("[data-del]").onclick = async () => {
        book.quizzes = (book.quizzes || []).filter((item) => item.id !== q.id);
        if (activeQuizId === q.id) activeQuizId = null;
        saveCache();
        renderQuizzes();
        await queueMutation(`Delete quiz "${q.title}"`, "/api/quizzes/delete", { id: q.id });
      };
      savedList.appendChild(div);
    }
  }

  function renderNotes() {
    const ch = activeChapterMeta();
    const q = searchQuery.trim().toLowerCase();
    let visible = noteFilter === "chapter" && ch ? (book.notes || []).filter((n) => n.chapterId === ch.id) : (book.notes || []);
    if (q) visible = visible.filter((n) => n.text.toLowerCase().includes(q) || (n.tag || "").toLowerCase().includes(q));
    visible = [...visible].sort((a, b) => (Boolean(a.pinned) !== Boolean(b.pinned) ? (a.pinned ? -1 : 1) : new Date(b.createdAt) - new Date(a.createdAt)));

    const list = el("notes-list");
    if (visible.length === 0) { list.innerHTML = `<div class="muted small">No notes yet. Auto-synced to notes/NOTES_LOG.md.</div>`; return; }
    list.innerHTML = "";
    for (const note of visible) {
      const tag = note.tag || "Note";
      const tagCls = tag === "Goal" ? "badge-goal" : tag === "Mistake" ? "badge-mistake" : "badge-offline";
      const card = document.createElement("div");
      card.className = `saved-item ${note.pinned ? "note-pinned" : ""}`;
      card.innerHTML = `<div class="saved-item-row"><span class="badge ${tagCls}">${escapeHtml(tag)}</span><div style="display:flex;gap:8px"><button class="link-btn" data-translate-note type="button">Translate</button><button class="link-btn" data-pin type="button">${note.pinned ? "Unpin" : "Pin"}</button><button class="link-btn danger-text" data-del type="button">Delete</button></div></div><div>${escapeHtml(note.text)}</div><div class="muted tiny">${escapeHtml(note.chapterTitle || "General")} · ${escapeHtml(formatTime(note.createdAt))}</div>`;
      card.querySelector("[data-translate-note]").onclick = () => {
        if (!window.RecallTranslate) return;
        window.RecallTranslate.openTranslateStudio({
          scope: "note",
          title: `[${tag}] ${note.chapterTitle || "Study Note"}`,
          content: note.text,
          chapterId: note.chapterId || "",
          note
        });
      };
      card.querySelector("[data-pin]").onclick = async () => {
        note.pinned = !note.pinned;
        saveCache();
        renderNotes();
        await queueMutation("Toggle note pin", "/api/notes/pin", { id: note.id });
      };
      card.querySelector("[data-del]").onclick = async () => {
        book.notes = (book.notes || []).filter((item) => item.id !== note.id);
        saveCache();
        renderNotes();
        await queueMutation("Delete note", "/api/notes/delete", { id: note.id });
      };
      list.appendChild(card);
    }
  }

  function renderTimer() {
    const mm = String(Math.floor(Math.max(0, timerRemaining) / 60)).padStart(2, "0");
    const ss = String(Math.max(0, timerRemaining) % 60).padStart(2, "0");
    el("timer-display").textContent = `${mm}:${ss}`;
    const sessions = book.pomodoro?.sessions || [];
    el("timer-sessions").textContent = String(sessions.length);
    el("timer-sound-toggle").checked = Boolean(book.pomodoro?.settings?.soundEnabled ?? true);
    el("timer-start-btn").textContent = timerInterval ? "Pause" : "Start";
    document.querySelectorAll(".timer-modes .mode-btn").forEach((btn) => btn.classList.toggle("active", btn.dataset.mode === timerMode));

    const history = el("pomodoro-history");
    if (sessions.length === 0) {
      history.innerHTML = `<div class="muted small">Complete a focus session to log it to notes/POMODORO_LOG.md.</div>`;
    } else {
      history.innerHTML = [...sessions].reverse().slice(0, 8).map((s) => `<div class="saved-item"><div class="saved-item-row"><strong>${escapeHtml(s.chapterTitle || "Study Session")}</strong><span class="badge badge-offline">${s.minutes}m</span></div><div class="muted tiny">${escapeHtml(formatTime(s.completedAt))}</div></div>`).join("");
    }
  }

  function renderAll() {
    applyTheme();
    applyPanelLayout();
    renderSidebar();
    updateTopbar();
    if (window.RecallLibrary) window.RecallLibrary.renderAll();
    if (activeView === "pr") renderPrView();
    else if (activeView === "reader") renderReader();
    renderQuizzes();
    renderNotes();
    renderTimer();
    if (window.RecallLearning?.refreshDashboard && (!authRequired || currentUser)) {
      window.RecallLearning.refreshDashboard();
    }
  }

  function switchTab(tabName, opts = {}) {
    document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t.dataset.tab === tabName));
    document.querySelectorAll(".tab-pane").forEach((p) => p.classList.toggle("active", p.id === `tab-${tabName}`));
    if (isMobileViewport() && opts.openPanel !== false) {
      openMobileStudyPanel();
    }
  }

  async function handlePdfUpload(file) {
    if (!file) return;
    const isImage = /^image\//i.test(file.type) || /\.(?:png|jpe?g|webp)$/i.test(file.name);
    const btn = el("upload-pdf-btn");
    btn.disabled = true; btn.textContent = isImage ? "Reading image..." : "Parsing PDF...";
    try {
      const res = await fetch("/api/pdf/parse", {
        method: "POST",
        credentials: "same-origin",
        headers: authHeaders({
          "Content-Type": file.type || (isImage ? "application/octet-stream" : "application/pdf"),
          "X-Filename": encodeURIComponent(file.name),
          "X-Language": encodeURIComponent(prefs.language || "en-IN"),
          "X-Pages-Per-Chapter": "3"
        }),
        body: await file.arrayBuffer()
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) { handleApiCodeError(data, res.status); throw new Error(data.error || "Upload parsing failed."); }
      if (data.chapters?.length) prefs.activeChapterId = data.chapters[0].id;
      savePrefs();
      await syncBook();
      setView("reader");
      const msg = data.is_image
        ? `Image extracted via ${data.model || "Vision OCR"} and saved as a chapter.`
        : (data.ocr_fallback
            ? `Scanned PDF detected — imported ${data.pages_read || 1} page(s) via ${data.model || "Vision OCR"}.`
            : `Imported ${data.chapter_count} chapter(s) into chapters/pdf-imports/.`);
      showToast(msg, "success");
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      btn.disabled = false; btn.textContent = "Upload PDF / Image"; el("pdf-input").value = "";
    }
  }

  async function transcribeAudioBlob(blob, filename) {
    if (!navigator.onLine) { showToast("Voice transcription (Sarvam STT) requires internet.", "error"); return; }
    const btn = el("record-voice-btn");
    btn.disabled = true; btn.textContent = "Transcribing...";
    try {
      const res = await fetch("/api/ai/stt", {
        method: "POST",
        credentials: "same-origin",
        headers: authHeaders({ "Content-Type": blob.type || "audio/webm", "X-Filename": encodeURIComponent(filename), "X-Language": encodeURIComponent(prefs.language), "X-Mode": "transcribe" }),
        body: await blob.arrayBuffer()
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) { handleApiCodeError(data, res.status); throw new Error(data.error || "Transcription failed."); }
      const existing = el("note-input").value.trim();
      el("note-input").value = existing ? `${existing} ${data.transcript}` : data.transcript;
      showToast(`Transcribed via Sarvam Saaras (${data.language_code || "auto"}).`, "success");
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      btn.disabled = false; btn.textContent = "Voice Note (STT)";
    }
  }

  async function toggleRecording() {
    const btn = el("record-voice-btn");
    if (mediaRecorder && mediaRecorder.state === "recording") { mediaRecorder.stop(); btn.classList.remove("recording"); return; }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      recordedChunks = [];
      mediaRecorder = new MediaRecorder(stream);
      mediaRecorder.ondataavailable = (e) => { if (e.data.size > 0) recordedChunks.push(e.data); };
      mediaRecorder.onstop = () => { stream.getTracks().forEach((t) => t.stop()); transcribeAudioBlob(new Blob(recordedChunks, { type: mediaRecorder.mimeType || "audio/webm" }), "voice_note.webm"); };
      mediaRecorder.start();
      btn.classList.add("recording");
      btn.textContent = "Stop Recording";
    } catch {
      showToast("Microphone unavailable. You can upload an audio file instead.", "error");
    }
  }

  async function queueMutation(label, path, payload) {
    if (!syncQueue) {
      return apiPost(path, payload);
    }
    if (!navigator.onLine) {
      await syncQueue.enqueue({ label, path, payload });
      showToast(`Queued offline: ${label}`, "");
      return null;
    }
    try {
      const res = await apiPost(path, payload);
      await syncBook(true);
      return res;
    } catch (err) {
      if (err?.status === 401 || err?.status === 409 || (err?.status >= 400 && err?.status < 500 && err?.status !== 429)) {
        showToast(err.message, "error");
        throw err;
      }
      await syncQueue.enqueue({ label, path, payload });
      showToast(`Will retry: ${label}`, "");
      return null;
    }
  }

  function renderSyncQueue() {
    if (!syncQueue) return;
    const info = syncQueue.summary();
    const pill = el("sync-queue-pill");
    const label = el("sync-queue-label");
    const panel = el("sync-queue-panel");
    if (info.total === 0) {
      pill.hidden = true;
      panel.hidden = true;
      return;
    }
    pill.hidden = false;
    const hasProblem = info.failed > 0 || info.conflicts > 0;
    pill.classList.toggle("has-error", hasProblem);
    const parts = [];
    if (info.pending) parts.push(`${info.pending} pending`);
    if (info.conflicts) parts.push(`${info.conflicts} conflict`);
    if (info.failed) parts.push(`${info.failed} failed`);
    label.textContent = `Sync queue: ${parts.join(" · ")}`;
    panel.innerHTML = info.items.map((item) => `
      <div class="sync-queue-item">
        <div class="saved-item-row">
          <strong>${escapeHtml(item.label)}</strong>
          <span class="badge ${item.status === "pending" || item.status === "syncing" ? "badge-amber" : "badge-rejected"}">${escapeHtml(item.status)}</span>
        </div>
        ${item.lastError ? `<div class="muted tiny">${escapeHtml(item.lastError)}</div>` : ""}
        <div style="display:flex;gap:8px;margin-top:2px">
          <button class="link-btn" data-retry="${escapeHtml(item.id)}" type="button">Retry</button>
          <button class="link-btn danger-text" data-discard="${escapeHtml(item.id)}" type="button">Discard</button>
        </div>
      </div>
    `).join("");
    panel.querySelectorAll("[data-retry]").forEach((btn) => { btn.onclick = () => syncQueue.retryItem(btn.dataset.retry); });
    panel.querySelectorAll("[data-discard]").forEach((btn) => { btn.onclick = () => syncQueue.discardItem(btn.dataset.discard); });
  }

  function hideSearchResults() {
    el("search-results").hidden = true;
    searchActiveIndex = -1;
    searchHitsFlat = [];
  }

  async function runFullTextSearch(raw) {
    const q = String(raw || "").trim();
    const box = el("search-results");
    if (!q) {
      hideSearchResults();
      return;
    }
    let data;
    try {
      if (navigator.onLine) {
        data = await apiGet(`/api/search?q=${encodeURIComponent(q)}&limit=6`);
      } else {
        data = await db.searchOffline(q, book, 6);
      }
    } catch {
      data = await db.searchOffline(q, book, 6);
    }

    const groups = [
      { key: "collections", label: "Collections", items: data.collections || [] },
      { key: "chapters", label: "Chapters", items: data.chapters || [] },
      { key: "documents", label: "Files", items: data.documents || [] },
      { key: "notes", label: "Notes", items: data.notes || [] },
      { key: "quizzes", label: "Quizzes", items: data.quizzes || [] },
      { key: "proposals", label: "Pull Requests", items: data.proposals || [] }
    ].filter((g) => g.items.length > 0);

    if (!groups.length) {
      box.innerHTML = `<div class="muted small" style="padding:6px">No matches for "${escapeHtml(q)}" (${escapeHtml(data.engine || "search")}).</div>`;
      box.hidden = false;
      searchHitsFlat = [];
      return;
    }

    searchHitsFlat = [];
    let html = `<div class="muted tiny" style="padding:2px 6px">Engine: ${escapeHtml(data.engine || "fts5")}</div>`;
    for (const g of groups) {
      html += `<div class="search-group-label">${escapeHtml(g.label)}</div>`;
      for (const item of g.items) {
        const idx = searchHitsFlat.length;
        searchHitsFlat.push({ type: g.key, item });
        const title = g.key === "notes"
          ? `[${item.tag || "Note"}] ${item.chapterTitle || "General"}`
          : (g.key === "documents" ? item.filename : (item.title || item.summary || "Result"));
        const snippetHtml = item.snippet
          ? highlightText(item.snippet, item.highlights)
          : escapeHtml(
              g.key === "collections"
                ? `${item.chapterCount || 0} chapter(s)`
                : (g.key === "documents" ? (item.sourceKind === "link" ? item.sourceUrl : item.mimeType) : (item.text || item.collectionTitle || item.sectionTitle || item.status || ""))
            );
        html += `<button type="button" class="search-hit" data-hit-idx="${idx}"><span class="search-hit-title">${escapeHtml(title)}</span>${snippetHtml ? `<span class="search-hit-snippet">${snippetHtml}</span>` : ""}</button>`;
      }
    }
    box.innerHTML = html;
    box.hidden = false;
    searchActiveIndex = -1;
    box.querySelectorAll("[data-hit-idx]").forEach((btn) => {
      btn.onclick = () => openSearchHit(searchHitsFlat[Number(btn.dataset.hitIdx)]);
    });
  }

  async function openSearchHit(entry) {
    if (!entry) return;
    hideSearchResults();
    if (entry.type === "collections") {
      prefs.activeCollectionId = entry.item.id;
      prefs.collectionPanelHidden = false;
      savePrefs();
      const col = (book.collections || []).find((c) => c.id === entry.item.id);
      if (col?.chapters?.length) {
        prefs.activeChapterId = col.chapters[0].id;
        savePrefs();
        await loadChapter(col.chapters[0].id);
      }
      setView("reader");
      renderAll();
    } else if (entry.type === "chapters") {
      prefs.activeChapterId = entry.item.id;
      if (entry.item.collectionId) prefs.activeCollectionId = entry.item.collectionId;
      savePrefs();
      await loadChapter(entry.item.id);
      setView("reader");
      renderAll();
    } else if (entry.type === "documents") {
      if (window.RecallLibrary?.openPreviewModal) {
        window.RecallLibrary.openPreviewModal(entry.item);
      } else {
        setView("reader");
        prefs.collectionPanelHidden = false;
        savePrefs();
        renderAll();
      }
    } else if (entry.type === "notes") {
      noteFilter = "all";
      document.querySelectorAll(".filter-btn").forEach((b) => b.classList.toggle("active", b.dataset.filter === "all"));
      switchTab("notes");
      renderNotes();
    } else if (entry.type === "quizzes") {
      activeQuizId = entry.item.id;
      quizAnswers = {};
      quizSubmitted = false;
      switchTab("quiz");
      renderQuizzes();
    } else if (entry.type === "proposals") {
      activePrId = entry.item.id;
      setView("pr");
      await renderPrView();
    }
    closeMobileSidebar();
  }

  function wireEvents() {
    el("menu-toggle").onclick = () => {
      if (el("sidebar").classList.contains("open")) closeMobileSidebar();
      else openMobileSidebar();
    };
    if (el("close-sidebar-btn")) {
      el("close-sidebar-btn").onclick = () => closeMobileSidebar();
    }
    if (el("mobile-study-toggle")) {
      el("mobile-study-toggle").onclick = () => {
        if (el("study-panel")?.classList.contains("open")) closeMobileStudyPanel();
        else openMobileStudyPanel();
      };
    }
    if (el("close-study-panel-btn")) {
      el("close-study-panel-btn").onclick = () => closeMobileStudyPanel();
    }
    if (el("mobile-backdrop")) {
      el("mobile-backdrop").onclick = () => closeMobileDrawers();
    }
    window.addEventListener("resize", () => {
      if (!isMobileViewport()) {
        el("sidebar")?.classList.remove("open");
        el("study-panel")?.classList.remove("open");
      }
      syncMobileBackdrop();
    });
    if (el("toggle-left-sidebar-btn")) {
      el("toggle-left-sidebar-btn").onclick = () => {
        prefs.leftCollapsed = !prefs.leftCollapsed;
        savePrefs();
        applyPanelLayout();
      };
    }
    if (el("toggle-right-panel-btn")) {
      el("toggle-right-panel-btn").onclick = () => {
        prefs.rightCollapsed = !prefs.rightCollapsed;
        savePrefs();
        applyPanelLayout();
      };
    }
    window.addEventListener("keydown", (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "b" && !["INPUT", "TEXTAREA"].includes(document.activeElement?.tagName)) {
        e.preventDefault();
        prefs.leftCollapsed = !prefs.leftCollapsed;
        savePrefs();
        applyPanelLayout();
      } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "j" && !["INPUT", "TEXTAREA"].includes(document.activeElement?.tagName)) {
        e.preventDefault();
        prefs.rightCollapsed = !prefs.rightCollapsed;
        savePrefs();
        applyPanelLayout();
      } else if (e.key === "Escape") {
        const settingsOv = el("settings-overlay");
        if (settingsOv && !settingsOv.hidden) {
          settingsOv.hidden = true;
          return;
        }
        const anyModalOpen = Array.from(document.querySelectorAll(".auth-overlay")).some((ov) => !ov.hidden);
        if (!anyModalOpen && isMobileViewport()) {
          closeMobileDrawers();
        }
      }
    });
    if (el("open-dashboard-btn")) {
      el("open-dashboard-btn").onclick = () => {
        setView("dashboard");
        closeMobileSidebar();
        if (window.RecallLearning?.onViewActivated) window.RecallLearning.onViewActivated("dashboard");
      };
    }
    document.querySelectorAll("[data-workspace-view]").forEach((btn) => {
      btn.onclick = () => {
        const target = btn.dataset.workspaceView;
        setView(target);
        if (target === "reader") renderReader();
        if (window.RecallLearning?.onViewActivated) window.RecallLearning.onViewActivated(target);
      };
    });
    el("sync-store-btn").onclick = () => { if (syncQueue) syncQueue.flush(true); syncBook(false); };
    el("sync-queue-pill").onclick = () => { el("sync-queue-panel").hidden = !el("sync-queue-panel").hidden; };
    if (el("auth-tab-login")) el("auth-tab-login").onclick = () => setAuthMode("login");
    if (el("auth-tab-signup")) el("auth-tab-signup").onclick = () => setAuthMode("signup");
    if (el("settings-btn")) el("settings-btn").onclick = () => openSettingsModal();
    if (el("settings-close-btn")) el("settings-close-btn").onclick = () => { el("settings-overlay").hidden = true; };
    if (el("settings-overlay")) {
      el("settings-overlay").addEventListener("click", (e) => {
        if (e.target === el("settings-overlay")) el("settings-overlay").hidden = true;
      });
    }

    if (el("settings-create-token-btn")) {
      el("settings-create-token-btn").onclick = async () => {
        const label = el("settings-token-label").value.trim() || "MCP Token";
        const created = await apiPost("/api/settings/tokens", { label });
        el("settings-token-label").value = "";
        const box = el("settings-token-created");
        const configJson = buildMcpConfigJson(created.token);
        box.textContent = "";

        const heading = document.createElement("div");
        heading.style.fontWeight = "600";
        heading.style.marginBottom = "6px";
        heading.textContent = "Copy now (shown once):";

        const pre = document.createElement("pre");
        pre.style.margin = "0 0 8px";
        pre.style.overflowX = "auto";
        const code = document.createElement("code");
        code.textContent = configJson;
        pre.appendChild(code);

        const actions = document.createElement("div");
        actions.className = "voice-row";

        const copyTokBtn = document.createElement("button");
        copyTokBtn.type = "button";
        copyTokBtn.className = "btn btn-secondary btn-sm";
        copyTokBtn.textContent = "Copy Token";
        copyTokBtn.onclick = () => copyTextWithFeedback(created.token, copyTokBtn);

        const copyCfgBtn = document.createElement("button");
        copyCfgBtn.type = "button";
        copyCfgBtn.className = "btn btn-primary btn-sm";
        copyCfgBtn.textContent = "Copy MCP Config";
        copyCfgBtn.onclick = () => copyTextWithFeedback(configJson, copyCfgBtn);

        const hideBtn = document.createElement("button");
        hideBtn.type = "button";
        hideBtn.className = "btn btn-ghost btn-sm";
        hideBtn.textContent = "Hide";
        hideBtn.onclick = () => {
          box.textContent = "";
          box.hidden = true;
        };

        actions.append(copyTokBtn, copyCfgBtn, hideBtn);
        box.append(heading, pre, actions);
        box.hidden = false;
        await refreshSettingsModal();
      };
    }
    if (el("settings-export-btn")) {
      el("settings-export-btn").onclick = async () => {
        const data = await apiGet("/api/account/export");
        downloadFile(`recall-backup-${new Date().toISOString().slice(0, 10)}.json`, JSON.stringify(data, null, 2));
      };
    }
    if (el("settings-delete-account-btn")) {
      el("settings-delete-account-btn").onclick = async () => {
        const ok = await confirmDialog({
          title: "Delete your account?",
          message: "This will permanently delete your account along with all saved chapters, notes, quizzes, and tokens. This cannot be undone.",
          confirmText: "Delete Account",
          danger: true,
        });
        if (!ok) return;
        await apiDelete("/api/account");
        if (db.clearCurrentUserData) await db.clearCurrentUserData();
        window.location.reload();
      };
    }

    el("logout-btn").onclick = async () => {
      await fetch("/api/auth/logout", { method: "POST", credentials: "same-origin" }).catch(() => {});
      const prevKey = prefsStorageKey(currentUser?.id);
      if (multiUserMode && db.clearCurrentUserData) await db.clearCurrentUserData();
      if (multiUserMode && currentUser?.id) {
        try { localStorage.removeItem(prevKey); } catch {}
      }
      csrfToken = null;
      currentUser = null;
      isAuthenticated = false;
      if (db.setUserScope) db.setUserScope(null);
      prefs = loadPrefs(null);
      populateLanguages();
      resetSessionState();
      setView("reader");
      renderAll();
      if (el("settings-btn")) el("settings-btn").hidden = true;
      el("settings-overlay").hidden = true;
      if (el("ai-caps-tag")) el("ai-caps-tag").hidden = true;
      if (el("no-key-tag")) { el("no-key-tag").hidden = false; el("no-key-tag").textContent = "Sign in to start"; }
      showAuthOverlay(true);
    };
    el("auth-form").onsubmit = async (e) => {
      e.preventDefault();
      const errBox = el("auth-error");
      errBox.hidden = true;
      const endpoint = multiUserMode && authMode === "signup" ? "/api/auth/signup" : "/api/auth/login";
      const payload = multiUserMode
        ? {
            email: el("auth-user-input").value.trim(),
            password: el("auth-pass-input").value,
            ...(authMode === "signup" ? { display_name: el("auth-name-input").value.trim() } : {})
          }
        : { username: el("auth-user-input").value.trim(), password: el("auth-pass-input").value };
      try {
        const res = await fetch(endpoint, {
          method: "POST",
          credentials: "same-origin",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload)
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) {
          errBox.textContent = data.error || "Sign in failed.";
          errBox.hidden = false;
          return;
        }
        csrfToken = data.csrf_token || null;
        currentUser = data.user || null;
        isAuthenticated = true;
        resetSessionState();
        if (currentUser?.id && db.setUserScope) {
          db.setUserScope(currentUser.id);
          prefs = loadPrefs(currentUser.id);
          populateLanguages();
        }
        el("auth-pass-input").value = "";
        el("logout-btn").hidden = !authRequired;
        if (el("settings-btn")) el("settings-btn").hidden = !multiUserMode;
        showAuthOverlay(false);
        setView("dashboard");
        if (syncQueue) await syncQueue.load();
        await checkHealth();
        await syncBook(true);
        if (window.RecallLearning?.onViewActivated) await window.RecallLearning.onViewActivated("dashboard");
        if (syncQueue) syncQueue.flush(true);
      } catch {
        errBox.textContent = "Could not reach server.";
        errBox.hidden = false;
      }
    };

    el("search-input").oninput = (e) => {
      searchQuery = e.target.value;
      renderSidebar();
      renderNotes();
      clearTimeout(searchTimer);
      searchTimer = setTimeout(() => runFullTextSearch(searchQuery), 180);
    };
    el("search-input").onkeydown = (e) => {
      if (e.key === "Escape") { hideSearchResults(); return; }
      const box = el("search-results");
      if (box.hidden || !searchHitsFlat.length) return;
      if (e.key === "ArrowDown") {
        e.preventDefault();
        searchActiveIndex = (searchActiveIndex + 1) % searchHitsFlat.length;
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        searchActiveIndex = (searchActiveIndex - 1 + searchHitsFlat.length) % searchHitsFlat.length;
      } else if (e.key === "Enter" && searchActiveIndex >= 0) {
        e.preventDefault();
        openSearchHit(searchHitsFlat[searchActiveIndex]);
        return;
      } else {
        return;
      }
      box.querySelectorAll(".search-hit").forEach((node, idx) => node.classList.toggle("active", idx === searchActiveIndex));
    };
    document.addEventListener("click", (e) => {
      if (!e.target.closest(".search-wrap")) hideSearchResults();
    });
    window.addEventListener("keydown", (e) => { if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); el("search-input").focus(); } });
    window.addEventListener("focus", () => { if (isAuthenticated) syncBook(true); });

    el("upload-pdf-btn").onclick = () => el("pdf-input").click();
    el("pdf-input").onchange = (e) => handlePdfUpload(e.target.files[0]);

    el("doc-ai-pdf-btn").onclick = () => el("doc-ai-input").click();
    el("doc-ai-input").onchange = async (e) => {
      const file = e.target.files[0];
      if (!file) return;
      const btn = el("doc-ai-pdf-btn");
      btn.disabled = true; btn.textContent = "Parsing via Doc AI...";
      try {
        const res = await fetch("/api/ai/doc-ai/parse", {
          method: "POST",
          credentials: "same-origin",
          headers: authHeaders({
            "Content-Type": file.type || "application/octet-stream",
            "X-Filename": encodeURIComponent(file.name),
            "X-Language": encodeURIComponent(prefs.language),
            "X-Doc-Type": encodeURIComponent(el("doc-ai-type-select").value),
            "X-Mode": "review"
          }),
          body: await file.arrayBuffer()
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) { handleApiCodeError(data, res.status); throw new Error(data.error || "Sarvam Doc AI failed."); }
        await syncBook();
        if (data.proposals?.length) {
          activePrId = data.proposals[0].id;
          setView("pr");
          await renderPrView();
        }
        showToast(`Doc AI queued ${data.proposal_count || 0} chapter PR(s) for review.`, "success");
      } catch (err) {
        showToast(err.message, "error");
      } finally {
        btn.disabled = false; btn.textContent = "Smart Doc AI"; el("doc-ai-input").value = "";
      }
    };

    const extractOverlay = el("extract-overlay");
    let extractBusy = false;
    function readFileAsBase64(file) {
      return new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => {
          const out = String(reader.result || "");
          const comma = out.indexOf(",");
          resolve(comma >= 0 ? out.slice(comma + 1) : out);
        };
        reader.onerror = () => reject(new Error("Could not read selected file."));
        reader.readAsDataURL(file);
      });
    }
    function closeExtractModal() {
      if (extractBusy || !extractOverlay) return;
      extractOverlay.hidden = true;
    }
    function syncExtractModeUi() {
      const isVision = (el("extract-mode-select")?.value || "vision") === "vision";
      const visionWrap = el("extract-vision-model-wrap");
      const schemaWrap = el("extract-schema-wrap");
      if (visionWrap) visionWrap.hidden = !isVision;
      if (schemaWrap) schemaWrap.hidden = isVision;
    }
    if (el("doc-ai-extract-btn") && extractOverlay) {
      el("extract-mode-select").onchange = syncExtractModeUi;
      el("doc-ai-extract-btn").onclick = () => {
        const langSelect = el("extract-lang-select");
        if (langSelect) {
          langSelect.innerHTML = languages.map((l) => `<option value="${escapeHtml(l.code)}">${escapeHtml(l.label)}</option>`).join("");
          langSelect.value = prefs.language || "en-IN";
        }
        syncExtractModeUi();
        el("extract-error").hidden = true;
        el("extract-error").textContent = "";
        extractOverlay.hidden = false;
      };
      el("extract-close-btn").onclick = closeExtractModal;
      el("extract-cancel-btn").onclick = closeExtractModal;
      extractOverlay.addEventListener("click", (e) => {
        if (e.target === extractOverlay) closeExtractModal();
      });
      window.addEventListener("keydown", (e) => {
        if (e.key === "Escape" && !extractOverlay.hidden) closeExtractModal();
      });
      el("extract-file-input").onchange = (e) => {
        const file = e.target.files?.[0];
        const meta = el("extract-file-meta");
        if (!file) { meta.hidden = true; meta.textContent = ""; return; }
        const sizeMb = (file.size / (1024 * 1024)).toFixed(2);
        meta.textContent = `${file.name} (${sizeMb} MB)`;
        meta.hidden = false;
      };
      el("extract-form").onsubmit = async (e) => {
        e.preventDefault();
        if (extractBusy) return;
        const errBox = el("extract-error");
        errBox.hidden = true;
        errBox.textContent = "";
        const file = el("extract-file-input").files?.[0];
        if (!file) {
          errBox.textContent = "Choose a PNG, JPEG, WebP image, or PDF first.";
          errBox.hidden = false;
          return;
        }
        if (file.size > 15 * 1024 * 1024) {
          errBox.textContent = "File exceeds the 15 MB limit.";
          errBox.hidden = false;
          return;
        }
        const selectedMode = el("extract-mode-select").value || "vision";
        const isVision = selectedMode === "vision";
        const rawSchema = isVision ? "" : el("extract-schema-input").value.trim();
        if (rawSchema) {
          try {
            const parsed = JSON.parse(rawSchema);
            if (!parsed || typeof parsed !== "object" || parsed.type !== "object" || !parsed.properties || typeof parsed.properties !== "object" || !Object.keys(parsed.properties).length) {
              throw new Error('Schema root must be {"type": "object", "properties": {...}}.');
            }
          } catch (schemaErr) {
            errBox.textContent = `Invalid JSON schema: ${schemaErr.message}`;
            errBox.hidden = false;
            return;
          }
        }
        const submitBtn = el("extract-submit-btn");
        extractBusy = true;
        submitBtn.disabled = true;
        submitBtn.textContent = isVision ? "Reading pages..." : "Extracting...";
        try {
          const dataBase64 = await readFileAsBase64(file);
          const payload = {
            filename: file.name,
            language: el("extract-lang-select").value || prefs.language || "en-IN",
            mode: selectedMode,
            auto_orient: Boolean(el("extract-auto-orient").checked),
            data_base64: dataBase64
          };
          if (isVision) {
            payload.vision_model = el("extract-vision-model-select")?.value || "gemma4";
          }
          const rawInstructions = el("extract-instructions-input").value.trim();
          if (rawInstructions) payload.instructions = rawInstructions;
          if (rawSchema) payload.schema = rawSchema;

          const res = await fetch("/api/ai/doc-ai/extract", {
            method: "POST",
            credentials: "same-origin",
            headers: authHeaders({ "Content-Type": "application/json" }),
            body: JSON.stringify(payload)
          });
          const data = await res.json().catch(() => ({}));
          if (!res.ok) {
            handleApiCodeError(data, res.status);
            throw new Error(data.error || "Sarvam Doc AI extraction failed.");
          }
          extractOverlay.hidden = true;
          el("extract-form").reset();
          syncExtractModeUi();
          el("extract-file-meta").hidden = true;
          el("extract-file-meta").textContent = "";
          await syncBook();
          if (data.proposals?.length) {
            activePrId = data.proposals[0].id;
            setView("pr");
            await renderPrView();
          }
          const note = typeof data.avg_confidence === "number"
            ? ` (${(data.avg_confidence * 100).toFixed(1)}% avg confidence)`
            : (data.pages_read ? ` (${data.pages_read} page(s) via ${data.model})` : "");
          showToast(`Extracted to PR for review${note}.`, "success");
        } catch (err) {
          errBox.textContent = err.message || "Extraction failed.";
          errBox.hidden = false;
          showToast(err.message || "Extraction failed.", "error");
        } finally {
          extractBusy = false;
          submitBtn.disabled = false;
          submitBtn.textContent = "Extract to PR";
        }
      };
    }

    el("new-chapter-btn").onclick = async () => {
      if (window.RecallLibrary) {
        window.RecallLibrary.openNewChapterModal();
        return;
      }
      try {
        const created = await apiPost("/api/chapters", { title: "Untitled Chapter", content: "## Notes\n\nWrite your notes here...", section_id: "general", section_title: "General" });
        prefs.activeChapterId = created.id;
        savePrefs();
        chapterCache[created.id] = created;
        await syncBook();
        el("edit-title-input").value = created.title;
        el("edit-content-input").value = created.content;
        setView("editor");
      } catch (err) {
        showToast(err.message, "error");
      }
    };

    el("edit-toggle-btn").onclick = () => {
      const ch = activeChapterFull();
      if (!ch) return;
      if (activeView === "editor") { setView("reader"); renderReader(); }
      else {
        el("edit-title-input").value = ch.title;
        el("edit-content-input").value = ch.content;
        const stats = el("editor-word-stats");
        if (stats) stats.textContent = `Words: ${(ch.content.match(/\S+/g) || []).length} · Characters: ${ch.content.length}`;
        setView("editor");
      }
    };

    el("save-edit-btn").onclick = async () => {
      const ch = activeChapterFull();
      if (!ch) return;
      const payload = {
        id: ch.id,
        title: el("edit-title-input").value.trim() || "Untitled Chapter",
        content: el("edit-content-input").value,
        base_sha256: ch.base_sha256 || undefined
      };
      try {
        const updated = await queueMutation(`Update "${payload.title}"`, "/api/chapters/update", payload);
        if (updated) {
          chapterCache[ch.id] = updated;
          await db.saveChapter(updated);
          await hydrateAiCacheForChapter(updated);
          showToast("Saved chapter to disk.", "success");
        } else {
          const localCopy = { ...ch, title: payload.title, content: payload.content };
          chapterCache[ch.id] = localCopy;
          await db.saveChapter(localCopy);
        }
        setView("reader");
        renderReader();
      } catch (err) { showToast(err.message, "error"); }
    };

    el("cancel-edit-btn").onclick = () => { setView("reader"); renderReader(); };

    el("delete-chapter-btn").onclick = async () => {
      const ch = activeChapterMeta();
      if (!ch) return;
      const ok = await confirmDialog({
        title: "Move chapter to Trash?",
        message: `"${ch.title}" will be moved to Trash where you can restore it anytime. Attached source files remain safely in your Library.`,
        confirmText: "Move to Trash",
        danger: true,
      });
      if (!ok) return;
      try {
        await apiPost("/api/chapters/delete", { id: ch.id, permanent: false });
        delete chapterCache[ch.id];
        activePrId = null;
        prefs.activeChapterId = null;
        savePrefs();
        await syncBook();
        setView("reader");
        showToast(`Moved "${ch.title}" to Trash.`, "success");
      } catch (err) { showToast(err.message, "error"); }
    };

    el("close-pr-view-btn").onclick = () => { setView("reader"); renderReader(); };
    el("edit-draft-btn").onclick = async () => {
      try {
        const pr = await apiGet(`/api/reviews/${encodeURIComponent(activePrId)}`);
        el("pr-draft-textarea").value = pr.proposedContent;
        el("pr-draft-editor").hidden = false;
      } catch (err) { showToast(err.message, "error"); }
    };
    el("cancel-draft-btn").onclick = () => { el("pr-draft-editor").hidden = true; };
    el("save-draft-btn").onclick = async () => {
      try {
        await apiPost("/api/reviews/update", { id: activePrId, proposed_content: el("pr-draft-textarea").value });
        await syncBook();
        await renderPrView();
        showToast("Draft updated and diff refreshed.", "success");
      } catch (err) { showToast(err.message, "error"); }
    };
    el("approve-pr-btn").onclick = async () => {
      try {
        const merged = await apiPost("/api/reviews/merge", { id: activePrId });
        prefs.activeChapterId = merged.chapterId;
        savePrefs();
        await syncBook();
        setView("reader");
        showToast("Pull request merged to chapters/ (backup saved).", "success");
      } catch (err) {
        if (String(err.message).includes("changed")) {
          const ok = await confirmDialog({
            title: "Chapter changed",
            message: `${err.message}\n\nDo you want to force merge this pull request anyway?`,
            confirmText: "Force Merge",
            danger: true,
          });
          if (ok) {
            const merged = await apiPost("/api/reviews/merge", { id: activePrId, force: true });
            prefs.activeChapterId = merged.chapterId;
            savePrefs();
            await syncBook();
            setView("reader");
            showToast("Force merged PR.", "success");
          }
        } else { showToast(err.message, "error"); }
      }
    };
    el("reject-pr-btn").onclick = async () => {
      try { await apiPost("/api/reviews/reject", { id: activePrId }); await syncBook(); setView("reader"); showToast("Proposal rejected."); }
      catch (err) { showToast(err.message, "error"); }
    };
    el("revert-pr-btn").onclick = async () => {
      try { await apiPost("/api/reviews/revert", { id: activePrId }); await syncBook(); setView("reader"); showToast("Reverted from backup.", "success"); }
      catch (err) { showToast(err.message, "error"); }
    };

    el("language-select").onchange = async (e) => {
      prefs.language = e.target.value;
      savePrefs();
      populateVoices(true);
      syncTtsAvailability();
      await hydrateAiCacheForChapter(activeChapterFull());
      renderReader();
    };
    el("translate-style-select").onchange = async (e) => {
      prefs.translateStyle = e.target.value;
      savePrefs();
      if (window.RecallTranslate?.syncQuickSelectors) window.RecallTranslate.syncQuickSelectors();
      await hydrateAiCacheForChapter(activeChapterFull());
      renderReader();
    };
    el("voice-select").onchange = (e) => {
      prefs.speaker = e.target.value;
      savePrefs();
      if (ttsActive && ttsChunks.length) playTtsChunk(ttsChunkIndex);
    };
    el("pace-select").onchange = (e) => {
      prefs.pace = e.target.value;
      savePrefs();
      if (ttsActive && ttsChunks.length) playTtsChunk(ttsChunkIndex);
    };
    document.querySelectorAll("[data-reader-mode]").forEach((btn) => {
      btn.onclick = () => {
        prefs.readerMode = btn.dataset.readerMode;
        savePrefs();
        renderReader();
      };
    });
    el("theme-toggle").onclick = () => { prefs.theme = THEMES[(THEMES.indexOf(prefs.theme) + 1) % THEMES.length]; savePrefs(); applyTheme(); };

    async function runTranslateForView(ch, explicitTargetLang = null) {
      if (!ch) return null;
      const targetLang = explicitTargetLang || effectiveTranslateTarget();
      const sourceLang = prefs.translateSourceLanguage || "auto";
      const eff = window.RecallTranslate?.resolveEffectiveStyle
        ? window.RecallTranslate.resolveEffectiveStyle(sourceLang, targetLang, prefs.translateStyle || "formal")
        : { style: prefs.translateStyle || "formal" };
      const btn = el("translate-view-btn");
      btn.disabled = true; btn.textContent = "Translating...";
      try {
        const data = await apiPost("/api/ai/translate", {
          chapter_id: ch.id,
          source_language: sourceLang,
          target_language: targetLang,
          style: eff.style,
          numerals_format: prefs.translateNumerals || "international",
          preserve_markdown: true,
          create_pr: false
        });
        const key = translationKey(ch, targetLang, data.style || eff.style);
        const entry = {
          key,
          kind: "translation",
          text: data.proposed_content,
          languageLabel: data.language_label,
          styleLabel: data.style_label,
          model: data.model,
          cached: Boolean(data.cached),
          createdAt: new Date().toISOString()
        };
        aiViewCache.set(key, entry);
        await db.saveAiCache(entry);
        if (!explicitTargetLang) {
          if (prefs.readerMode === "original") prefs.readerMode = "split";
          savePrefs();
          renderReader();
        }
        showToast(`${data.cached ? "Loaded cached" : "Translated to"} ${data.language_label} (${data.style_label}).`, "success");
        return data.proposed_content;
      } catch (err) {
        showToast(err.message, "error");
        return null;
      } finally {
        btn.disabled = false; btn.textContent = "Translate";
      }
    }

    el("translate-view-btn").onclick = () => runTranslateForView(activeChapterFull());

    function textDigest(str) {
      let h = 2166136261;
      for (let i = 0; i < str.length; i += 1) {
        h ^= str.charCodeAt(i);
        h = Math.imul(h, 16777619);
      }
      return (h >>> 0).toString(36);
    }

    async function tryPlayAudio(audio, baseLabel) {
      try {
        audio.load();
        await audio.play();
        el("audio-label").textContent = baseLabel;
      } catch (err) {
        el("audio-label").textContent = `${baseLabel} · Ready — click Play`;
        if (err?.name === "NotAllowedError") {
          showToast("Audio is ready — click the Play button in the audio bar.", "");
        } else {
          showToast(`Audio playback failed: ${err?.message || "check browser audio"}`, "error");
        }
      }
    }

    function ttsChunkCacheKey(chunkText, speaker, paceVal) {
      return `tts::${ttsLanguage}::${speaker}::${paceVal}::${prefs.dictId || ""}::mp3::${chunkText.length}::${textDigest(chunkText)}`;
    }

    async function fetchOrCacheTtsChunk(chunkText, speaker, paceVal) {
      const localKey = ttsChunkCacheKey(chunkText, speaker, paceVal);
      const localHit = await db.getAiCache(localKey);
      if (localHit?.blob) {
        return { blob: localHit.blob, speaker: localHit.speaker, pace: localHit.pace, cached: true, fromLocal: true };
      }
      if (ttsPrefetchInFlight.has(localKey)) {
        return ttsPrefetchInFlight.get(localKey);
      }
      const promise = (async () => {
        const data = await apiPost("/api/ai/tts", {
          text: chunkText,
          language: ttsLanguage,
          speaker,
          pace: paceVal,
          dict_id: prefs.dictId || "",
          codec: "mp3"
        });
        const blob = db.base64ToBlob(data.audio_base64, data.mime_type || "audio/mpeg");
        await db.saveAiCache({ key: localKey, kind: "tts", blob, speaker: data.speaker, pace: data.pace, createdAt: new Date().toISOString() });
        return { blob, speaker: data.speaker, pace: data.pace, cached: Boolean(data.cached), fromLocal: false };
      })().finally(() => {
        ttsPrefetchInFlight.delete(localKey);
      });
      ttsPrefetchInFlight.set(localKey, promise);
      return promise;
    }

    function prefetchTtsChunk(index) {
      if (!ttsActive || index < 0 || index >= ttsChunks.length) return;
      const chunkText = ttsChunks[index];
      const speaker = el("voice-select")?.value || prefs.speaker;
      const paceVal = Number(prefs.pace || 1.0);
      fetchOrCacheTtsChunk(chunkText, speaker, paceVal).catch(() => {});
    }

    async function playTtsChunk(index) {
      if (!ttsChunks.length || index < 0 || index >= ttsChunks.length) return;
      ttsChunkIndex = index;
      ttsActive = true;
      el("audio-bar").hidden = false;
      el("tts-chunk-status").textContent = `${ttsChunkIndex + 1} / ${ttsChunks.length}`;
      el("tts-prev-btn").disabled = ttsChunkIndex === 0;
      el("tts-next-btn").disabled = ttsChunkIndex >= ttsChunks.length - 1;
      const chunkText = ttsChunks[ttsChunkIndex];
      const speaker = el("voice-select")?.value || prefs.speaker;
      const paceVal = Number(prefs.pace || 1.0);
      el("audio-label").textContent = `Synthesizing chunk ${ttsChunkIndex + 1}/${ttsChunks.length}...`;
      try {
        const audio = el("tts-audio");
        audio.pause();
        if (activeTtsBlobUrl) {
          URL.revokeObjectURL(activeTtsBlobUrl);
          activeTtsBlobUrl = null;
        }
        const entry = await fetchOrCacheTtsChunk(chunkText, speaker, paceVal);
        if (!ttsActive) return;
        activeTtsBlobUrl = URL.createObjectURL(entry.blob);
        audio.src = activeTtsBlobUrl;
        const badge = entry.fromLocal ? " (offline)" : entry.cached ? " (cached)" : "";
        await tryPlayAudio(audio, `Bulbul TTS${badge} · ${entry.speaker} · ${entry.pace}x`);
        prefetchTtsChunk(ttsChunkIndex + 1);
      } catch (err) {
        ttsActive = false;
        showToast(err.message, "error");
      }
    }

    el("tts-audio").onended = () => {
      if (ttsActive && ttsChunkIndex + 1 < ttsChunks.length) {
        playTtsChunk(ttsChunkIndex + 1);
      } else {
        ttsActive = false;
      }
    };
    el("tts-prev-btn").onclick = () => playTtsChunk(ttsChunkIndex - 1);
    el("tts-next-btn").onclick = () => playTtsChunk(ttsChunkIndex + 1);
    el("audio-close").onclick = () => {
      ttsActive = false;
      el("tts-audio").pause();
      el("audio-bar").hidden = true;
    };

    el("detect-lang-btn").onclick = async () => {
      const ch = activeChapterFull(); if (!ch) return;
      el("detect-lang-btn").disabled = true;
      try {
        const data = await apiPost("/api/ai/identify", { chapter_id: ch.id, text: ch.content });
        await syncBook();
        showToast(`Detected: ${data.language_label}`, "success");
      } catch (err) { showToast(err.message, "error"); }
      finally { el("detect-lang-btn").disabled = false; }
    };

    el("tts-btn").onclick = async () => {
      const ch = activeChapterFull(); if (!ch) return;
      const ttsMeta = window.RecallTranslate?.findLang ? window.RecallTranslate.findLang(prefs.language) : null;
      if (ttsMeta && ttsMeta.tts_supported === false) {
        showToast(`${ttsMeta.label} is not yet supported by Bulbul TTS (supports 11 languages). Switch the top-bar study language to read aloud.`, "error");
        return;
      }
      const btn = el("tts-btn"); btn.disabled = true; btn.textContent = "Preparing...";
      try {
        let textToRead = ch.content;
        const langTrKey = translationKey(ch, prefs.language);
        const cachedTr = aiViewCache.get(langTrKey) || await db.getAiCache(langTrKey);
        const cachedExp = getCachedExplanation(ch);
        if (prefs.language !== "en-IN") {
          if (cachedTr) {
            textToRead = cachedTr.text;
          } else if (cachedExp) {
            textToRead = cachedExp.text;
          } else {
            btn.textContent = "Translating...";
            const translated = await runTranslateForView(ch, prefs.language);
            if (!translated) return;
            textToRead = translated;
          }
        } else if (cachedTr && prefs.readerMode !== "original") {
          textToRead = cachedTr.text;
        }
        const split = await apiPost("/api/ai/tts-chunks", { text: textToRead });
        if (!split.chunks?.length) { showToast("Nothing to read aloud.", "error"); return; }
        ttsChunks = split.chunks;
        ttsLanguage = prefs.language;
        await playTtsChunk(0);
      } catch (err) { showToast(err.message, "error"); }
      finally { btn.disabled = false; btn.textContent = "Read Aloud"; }
    };

    el("generate-quiz-btn").onclick = async () => {
      const ch = activeChapterFull(); if (!ch) return;
      const btn = el("generate-quiz-btn"); btn.disabled = true; btn.textContent = "Generating...";
      try {
        const saved = await apiPost("/api/ai/quiz", { chapter_id: ch.id, num_questions: Number(el("quiz-count").value), language: prefs.language, model: prefs.model });
        activeQuizId = saved.id; quizAnswers = {}; quizSubmitted = false;
        await syncBook(); switchTab("quiz");
        showToast("Quiz saved to quizzes/quizzes.json for offline practice.", "success");
      } catch (err) { showToast(err.message, "error"); }
      finally { btn.disabled = false; btn.textContent = "Create Quiz from Chapter"; }
    };

    el("propose-edit-btn").onclick = async () => {
      const ch = activeChapterFull(); if (!ch) return;
      const btn = el("propose-edit-btn"); btn.disabled = true; btn.textContent = "Drafting PR...";
      try {
        const pr = await apiPost("/api/ai/propose-edit", { chapter_id: ch.id, instruction: el("pr-instruction-input").value.trim(), model: prefs.model });
        activePrId = pr.id;
        await syncBook(); setView("pr"); await renderPrView();
        showToast("PR saved to reviews/proposals/. Chapter untouched until approved.", "success");
      } catch (err) { showToast(err.message, "error"); }
      finally { btn.disabled = false; btn.textContent = "Generate Edit Proposal"; }
    };

    el("translate-pr-btn").onclick = async () => {
      const ch = activeChapterFull(); if (!ch) return;
      const targetLang = effectiveTranslateTarget();
      const sourceLang = prefs.translateSourceLanguage || "auto";
      const eff = window.RecallTranslate?.resolveEffectiveStyle
        ? window.RecallTranslate.resolveEffectiveStyle(sourceLang, targetLang, prefs.translateStyle || "formal")
        : { style: prefs.translateStyle || "formal" };
      const btn = el("translate-pr-btn"); btn.disabled = true; btn.textContent = "Translating...";
      try {
        const pr = await apiPost("/api/ai/translate", {
          chapter_id: ch.id,
          source_language: sourceLang,
          target_language: targetLang,
          style: eff.style,
          numerals_format: prefs.translateNumerals || "international",
          preserve_markdown: true,
          create_pr: true
        });
        activePrId = pr.id;
        await syncBook(); setView("pr"); await renderPrView();
        showToast("Translation PR queued in reviews/proposals/.", "success");
      } catch (err) { showToast(err.message, "error"); }
      finally { btn.disabled = false; btn.textContent = "Translate as PR"; }
    };

    const explainFastToggle = el("explain-fast-toggle");
    const explainModelBadge = el("explain-model-badge");
    const syncExplainFastUi = () => {
      if (explainFastToggle) explainFastToggle.checked = Boolean(prefs.explainFast);
      if (explainModelBadge) explainModelBadge.textContent = prefs.explainFast ? "glm5.3-flash" : (prefs.model || "sarvam-105b");
    };
    syncExplainFastUi();
    if (explainFastToggle) {
      explainFastToggle.onchange = () => {
        prefs.explainFast = Boolean(explainFastToggle.checked);
        savePrefs();
        syncExplainFastUi();
      };
    }

    el("explain-btn").onclick = async () => {
      const ch = activeChapterFull(); if (!ch) return;
      const btn = el("explain-btn"); btn.disabled = true; btn.textContent = "Explaining...";
      const chosenModel = prefs.explainFast ? "glm5.3-flash" : prefs.model;
      try {
        const data = await apiPost("/api/ai/explain", { chapter_id: ch.id, language: prefs.language, focus: el("explain-focus-input").value.trim(), model: chosenModel });
        const key = explanationKey(ch);
        const entry = { key, kind: "explanation", text: data.explanation, languageLabel: data.language_label, cached: Boolean(data.cached), createdAt: new Date().toISOString() };
        aiViewCache.set(key, entry);
        await db.saveAiCache(entry);
        renderReader();
        showToast(`Explanation ${data.cached ? "loaded from cache" : "saved"} in ${data.language_label}.`, "success");
      } catch (err) { showToast(err.message, "error"); }
      finally { btn.disabled = false; btn.textContent = "Explain Chapter"; }
    };

    el("translit-btn").onclick = async () => {
      const text = el("translit-input").value.trim(); if (!text) return;
      el("translit-btn").disabled = true;
      try {
        const data = await apiPost("/api/ai/transliterate", { text, source_language: "auto", target_language: prefs.language });
        const out = el("translit-output"); out.hidden = false; out.textContent = data.transliterated_text;
      } catch (err) { showToast(err.message, "error"); }
      finally { el("translit-btn").disabled = false; }
    };

    document.querySelectorAll(".chip").forEach((chip) => { chip.onclick = () => { el("pr-instruction-input").value = chip.dataset.preset; }; });
    document.querySelectorAll(".tab").forEach((tab) => { tab.onclick = () => switchTab(tab.dataset.tab, { openPanel: false }); });

    el("record-voice-btn").onclick = toggleRecording;
    el("upload-audio-btn").onclick = () => el("audio-input").click();
    el("audio-input").onchange = (e) => { const f = e.target.files[0]; if (f) transcribeAudioBlob(f, f.name); e.target.value = ""; };

    el("recall-record-btn").onclick = async () => {
      const btn = el("recall-record-btn");
      if (recallRecorder && recallRecorder.state === "recording") {
        recallRecorder.stop();
        btn.classList.remove("recording");
        return;
      }
      try {
        const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
        recallChunks = [];
        recallRecorder = new MediaRecorder(stream);
        recallRecorder.ondataavailable = (e) => { if (e.data.size > 0) recallChunks.push(e.data); };
        recallRecorder.onstop = async () => {
          stream.getTracks().forEach((t) => t.stop());
          const blob = new Blob(recallChunks, { type: recallRecorder.mimeType || "audio/webm" });
          btn.disabled = true; btn.textContent = "Transcribing...";
          try {
            const res = await fetch("/api/ai/stt", {
              method: "POST",
              credentials: "same-origin",
              headers: authHeaders({
                "Content-Type": blob.type || "audio/webm",
                "X-Filename": encodeURIComponent("recall_answer.webm"),
                "X-Language": encodeURIComponent(prefs.language),
                "X-Mode": "transcribe"
              }),
              body: await blob.arrayBuffer()
            });
            const data = await res.json().catch(() => ({}));
            if (!res.ok) throw new Error(data.error || "Transcription failed.");
            el("recall-answer-input").value = data.transcript;
            showToast("Spoken answer transcribed via Sarvam Saaras.", "success");
          } catch (err) {
            showToast(err.message, "error");
          } finally {
            btn.disabled = false; btn.textContent = "Record Answer";
          }
        };
        recallRecorder.start();
        btn.classList.add("recording");
        btn.textContent = "Stop Recording";
      } catch {
        showToast("Microphone unavailable. You can type your answer instead.", "error");
      }
    };

    el("recall-grade-btn").onclick = async () => {
      const ch = activeChapterFull(); if (!ch) return;
      const answer = el("recall-answer-input").value.trim();
      if (!answer) { showToast("Speak or type your answer first.", "error"); return; }
      const btn = el("recall-grade-btn"); btn.disabled = true; btn.textContent = "Grading...";
      try {
        const grade = await apiPost("/api/ai/grade-recall", {
          chapter_id: ch.id,
          question: el("recall-question-input").value.trim(),
          answer,
          language: prefs.language,
          model: prefs.model
        });
        const out = el("recall-grade-output");
        out.hidden = false;
        const badgeCls = grade.score >= 70 ? "badge-approved" : "badge-amber";
        const strengthsHtml = (grade.strengths || []).map((s) => `<li>${escapeHtml(s)}</li>`).join("");
        const missedHtml = (grade.missed_points || []).map((m) => `<li>${escapeHtml(m)}</li>`).join("");
        out.innerHTML = `
          <div class="saved-item-row">
            <span class="badge ${badgeCls}">Score: ${grade.score}/100</span>
            <span class="muted tiny">${escapeHtml(grade.language_label)}</span>
          </div>
          <p style="margin:6px 0"><strong>${escapeHtml(grade.verdict)}</strong></p>
          ${strengthsHtml ? `<div class="tiny muted"><strong>Strong:</strong></div><ul style="margin:4px 0 8px;padding-left:18px">${strengthsHtml}</ul>` : ""}
          ${missedHtml ? `<div class="tiny muted"><strong>Missed:</strong></div><ul style="margin:4px 0 8px;padding-left:18px">${missedHtml}</ul>` : ""}
          <p class="small"><strong>Ideal summary:</strong> ${escapeHtml(grade.improved_answer)}</p>
          ${grade.missed_points?.length ? `<button class="btn btn-secondary btn-sm btn-block" id="save-missed-note-btn" type="button">Save Missed Points as Mistake Note</button>` : ""}
        `;
        if (el("save-missed-note-btn")) {
          el("save-missed-note-btn").onclick = async () => {
            await apiPost("/api/notes", {
              tag: "Mistake",
              chapter_id: ch.id,
              chapter_title: ch.title,
              text: `Missed (${grade.score}/100): ${grade.missed_points.join("; ")}`
            });
            await syncBook();
            showToast("Saved missed points to notes/NOTES_LOG.md.", "success");
          };
        }
      } catch (err) {
        showToast(err.message, "error");
      } finally {
        btn.disabled = false; btn.textContent = "Grade Recall";
      }
    };

    el("add-note-btn").onclick = async () => {
      const ch = activeChapterMeta();
      const text = el("note-input").value.trim(); if (!text) return;
      const payload = { text, tag: el("note-tag-select").value, chapter_id: ch?.id || "", chapter_title: ch?.title || "General" };
      el("note-input").value = "";
      book.notes = [...(book.notes || []), { id: `local-${Date.now()}`, chapterId: payload.chapter_id, chapterTitle: payload.chapter_title, tag: payload.tag, pinned: false, text, createdAt: new Date().toISOString() }];
      saveCache();
      renderNotes();
      try { await queueMutation("Add note", "/api/notes", payload); } catch {}
    };

    el("export-notes-btn").onclick = () => {
      const lines = ["# Recall Notes Log", ""];
      for (const n of [...(book.notes || [])].reverse()) {
        lines.push(`- ${n.pinned ? "📌 " : ""}**[${n.tag || "Note"}]** (${n.chapterTitle || "General"}): ${n.text}`);
      }
      downloadFile("NOTES_LOG.md", lines.join("\n") + "\n");
    };

    el("export-pomodoro-btn").onclick = () => {
      const sessions = book.pomodoro?.sessions || [];
      const lines = ["# Recall Pomodoro Focus Log", "", `> Completed sessions: ${sessions.length}`, ""];
      for (const s of [...sessions].reverse()) lines.push(`- **${s.minutes}m** on *${s.chapterTitle || "Study Session"}* (${formatTime(s.completedAt)})`);
      downloadFile("POMODORO_LOG.md", lines.join("\n") + "\n");
    };

    document.querySelectorAll(".filter-btn").forEach((btn) => {
      btn.onclick = () => { noteFilter = btn.dataset.filter; document.querySelectorAll(".filter-btn").forEach((b) => b.classList.toggle("active", b === btn)); renderNotes(); };
    });

    el("timer-sound-toggle").onchange = async (e) => {
      book.pomodoro = book.pomodoro || { settings: {}, sessions: [] };
      book.pomodoro.settings.soundEnabled = e.target.checked;
      saveCache();
      try { await queueMutation("Update timer sound", "/api/pomodoro/settings", { settings: { soundEnabled: e.target.checked } }); } catch {}
    };

    document.querySelectorAll(".timer-modes .mode-btn").forEach((btn) => {
      btn.onclick = () => { clearInterval(timerInterval); timerInterval = null; timerMode = btn.dataset.mode; timerRemaining = TIMER_PRESETS[timerMode]; renderTimer(); };
    });

    el("timer-start-btn").onclick = () => {
      if (timerInterval) { clearInterval(timerInterval); timerInterval = null; renderTimer(); return; }
      timerInterval = setInterval(async () => {
        timerRemaining -= 1;
        if (timerRemaining <= 0) {
          clearInterval(timerInterval); timerInterval = null; playChime();
          if (timerMode === "focus") {
            const ch = activeChapterMeta();
            const payload = { chapter_id: ch?.id || "", chapter_title: ch?.title || "Study Session", minutes: 25 };
            try { await queueMutation("Log Pomodoro session", "/api/pomodoro/log", payload); } catch {}
            showToast("Focus session logged (syncs when online).", "success");
          } else { showToast("Break finished.", "success"); }
          timerRemaining = TIMER_PRESETS[timerMode];
        }
        renderTimer();
      }, 1000);
      renderTimer();
    };

    el("timer-reset-btn").onclick = () => { clearInterval(timerInterval); timerInterval = null; timerRemaining = TIMER_PRESETS[timerMode]; renderTimer(); };

    window.addEventListener("online", () => { if (!isAuthenticated) return; checkHealth(); if (syncQueue) syncQueue.flush(); syncBook(true); });
    window.addEventListener("offline", checkHealth);

    if (window.RecallExtensions) {
      window.RecallExtensions.init({
        el,
        getPrefs: () => prefs,
        prefs,
        savePrefs,
        apiGet,
        apiPost,
        authHeaders,
        activeChapterFull,
        getActivePrId: () => activePrId,
        onApiError: handleApiCodeError,
        showToast,
        escapeHtml
      });
    }

    if (window.RecallTranslate) {
      window.RecallTranslate.init({
        el,
        getPrefs: () => prefs,
        savePrefs,
        apiGet,
        apiPost,
        authHeaders,
        activeChapterMeta,
        activeChapterFull,
        selectChapter: async (chapterId, targetView = "reader") => {
          prefs.activeChapterId = chapterId;
          const hit = allChapters().find((c) => c.id === chapterId);
          if (hit?.collectionId) prefs.activeCollectionId = hit.collectionId;
          savePrefs();
          await loadChapter(chapterId);
          setView(targetView);
          closeMobileSidebar();
          renderAll();
        },
        openProposal: async (prId) => {
          activePrId = prId;
          setView("pr");
          closeMobileSidebar();
          await renderPrView();
        },
        onApiError: handleApiCodeError,
        onTargetChanged: async () => {
          await hydrateAiCacheForChapter(activeChapterFull());
          renderReader();
        },
        onChapterTranslated: async (entry, targetLang, usedStyle) => {
          prefs.translateTargetLanguage = targetLang;
          prefs.translateStyle = usedStyle;
          savePrefs();
          aiViewCache.set(entry.key, entry);
          await db.saveAiCache(entry);
          if (prefs.readerMode === "original") prefs.readerMode = "split";
          renderReader();
        },
        syncBook,
        showToast,
        escapeHtml,
        renderMarkdown: (txt) => renderMarkdownWithToc(txt).html,
        downloadFile
      });
    }

    if (window.RecallLibrary) {
      window.RecallLibrary.init({
        el,
        getBook: () => book,
        getPrefs: () => prefs,
        savePrefs,
        apiGet,
        apiPost,
        apiDelete,
        authHeaders,
        activeChapterMeta,
        activeChapterFull,
        getAllChapters: allChapters,
        loadChapter,
        reloadActiveChapter: async () => {
          const meta = activeChapterMeta();
          if (meta) await loadChapter(meta.id);
        },
        setChapterCached: (fullCh) => {
          if (fullCh?.id) chapterCache[fullCh.id] = fullCh;
        },
        selectChapter: async (chapterId, targetView = "reader") => {
          prefs.activeChapterId = chapterId;
          const hit = allChapters().find((c) => c.id === chapterId);
          if (hit?.collectionId) prefs.activeCollectionId = hit.collectionId;
          savePrefs();
          await loadChapter(chapterId);
          setView(targetView);
          if (targetView === "editor") {
            const full = chapterCache[chapterId];
            if (full) {
              el("edit-title-input").value = full.title;
              el("edit-content-input").value = full.content;
              const stats = el("editor-word-stats");
              if (stats) stats.textContent = `Words: ${(full.content.match(/\S+/g) || []).length} · Characters: ${full.content.length}`;
            }
          }
          closeMobileSidebar();
          renderAll();
          if (window.RecallLearning?.onChapterChanged) window.RecallLearning.onChapterChanged(chapterId);
        },
        openProposal: async (prId) => {
          activePrId = prId;
          setView("pr");
          closeMobileSidebar();
          await renderPrView();
        },
        setView,
        getActiveView: () => activeView,
        switchTab,
        syncBook,
        renderAll,
        showToast,
        confirmDialog,
        escapeHtml,
        isMobileViewport,
        collapseRightPanel: () => {
          if (!prefs.rightCollapsed) {
            prefs.rightCollapsed = true;
            savePrefs();
            applyPanelLayout();
          }
        },
        syncMobileBackdrop,
        closeMobileDrawers
      });
    }

    if (window.RecallLearning) {
      window.RecallLearning.init({
        el,
        getPrefs: () => prefs,
        savePrefs,
        apiGet,
        apiPost,
        apiDelete,
        activeChapterMeta,
        activeChapterFull,
        getAllChapters: allChapters,
        selectChapter: async (chapterId, targetView = "learn") => {
          prefs.activeChapterId = chapterId;
          savePrefs();
          await loadChapter(chapterId);
          setView(targetView);
          closeMobileSidebar();
          renderAll();
          if (window.RecallLearning?.onViewActivated) await window.RecallLearning.onViewActivated(targetView);
        },
        setView,
        getActiveView: () => activeView,
        showToast,
        confirmDialog,
        escapeHtml,
        renderMarkdown: (txt) => renderMarkdownWithToc(txt).html,
        downloadFile,
        speakText: async (txt) => {
          try {
            const split = await apiPost("/api/ai/tts-chunks", { text: String(txt || "") });
            if (!split.chunks?.length) { showToast("Nothing to read aloud.", "error"); return; }
            ttsChunks = split.chunks;
            ttsLanguage = prefs.language;
            await playTtsChunk(0);
          } catch (err) {
            showToast(err.message, "error");
          }
        }
      });
    }
  }

  function registerServiceWorker() {
    if ("serviceWorker" in navigator && window.isSecureContext) {
      navigator.serviceWorker.register("/sw.js").then((reg) => reg.update()).catch((err) => {
        console.warn("SW registration skipped:", err);
      });
    }
  }

  async function boot() {
    populateLanguages();
    wireEvents();
    const authed = await checkAuthSession();
    if (!multiUserMode) {
      await db.migrateFromLocalStorage();
    }
    if (authed) {
      const cachedBook = await db.getBook();
      if (cachedBook && typeof cachedBook === "object") {
        book = cachedBook;
        const meta = activeChapterMeta();
        if (meta) {
          const cachedCh = await db.getChapter(meta.id);
          if (cachedCh) {
            chapterCache[meta.id] = cachedCh;
            await hydrateAiCacheForChapter(cachedCh);
          }
        }
      }
    }
    syncQueue = syncLib.createSyncQueue({
      db,
      sendRequest: (path, payload, opts) => apiPost(path, payload, opts),
      onChange: renderSyncQueue,
      onAuthRequired: () => showAuthOverlay(true),
      onSynced: () => syncBook(true)
    });
    await syncQueue.load();
    setView(activeView);
    renderAll();
    registerServiceWorker();
    if (authed) {
      await checkHealth();
      await syncBook(true);
      if (window.RecallLearning?.onViewActivated && activeView === "dashboard") {
        await window.RecallLearning.onViewActivated("dashboard");
      }
      await syncQueue.flush();
    }
  }

  boot();
})();
