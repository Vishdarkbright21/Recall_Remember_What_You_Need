(function (global) {
  // Fallback catalog matching sarvamai 0.1.52 POST /translate; refreshed dynamically
  // from /api/health and /api/ai/translate/languages.
  const FALLBACK_LANGUAGES = [
    { code: "en-IN", bcp47: "en-IN", label: "English", native_name: "English", rtl: false, mayura_supported: true, tts_supported: true, models: ["sarvam-translate:v1", "mayura:v1"], modes: ["formal", "modern-colloquial", "classic-colloquial", "code-mixed"] },
    { code: "hi-IN", bcp47: "hi-IN", label: "Hindi (हिन्दी)", native_name: "हिन्दी", rtl: false, mayura_supported: true, tts_supported: true, models: ["sarvam-translate:v1", "mayura:v1"], modes: ["formal", "modern-colloquial", "classic-colloquial", "code-mixed"] },
    { code: "hinglish", bcp47: "hi-IN", label: "Hinglish", native_name: "Hinglish", rtl: false, is_alias: true, mayura_supported: true, tts_supported: true, models: ["mayura:v1"], modes: ["code-mixed"] },
    { code: "bn-IN", bcp47: "bn-IN", label: "Bengali (বাংলা)", native_name: "বাংলা", rtl: false, mayura_supported: true, tts_supported: true, models: ["sarvam-translate:v1", "mayura:v1"], modes: ["formal", "modern-colloquial", "classic-colloquial", "code-mixed"] },
    { code: "ta-IN", bcp47: "ta-IN", label: "Tamil (தமிழ்)", native_name: "தமிழ்", rtl: false, mayura_supported: true, tts_supported: true, models: ["sarvam-translate:v1", "mayura:v1"], modes: ["formal", "modern-colloquial", "classic-colloquial", "code-mixed"] },
    { code: "te-IN", bcp47: "te-IN", label: "Telugu (తెలుగు)", native_name: "తెలుగు", rtl: false, mayura_supported: true, tts_supported: true, models: ["sarvam-translate:v1", "mayura:v1"], modes: ["formal", "modern-colloquial", "classic-colloquial", "code-mixed"] },
    { code: "mr-IN", bcp47: "mr-IN", label: "Marathi (मराठी)", native_name: "मराठी", rtl: false, mayura_supported: true, tts_supported: true, models: ["sarvam-translate:v1", "mayura:v1"], modes: ["formal", "modern-colloquial", "classic-colloquial", "code-mixed"] },
    { code: "gu-IN", bcp47: "gu-IN", label: "Gujarati (ગુજરાતી)", native_name: "ગુજરાતી", rtl: false, mayura_supported: true, tts_supported: true, models: ["sarvam-translate:v1", "mayura:v1"], modes: ["formal", "modern-colloquial", "classic-colloquial", "code-mixed"] },
    { code: "kn-IN", bcp47: "kn-IN", label: "Kannada (ಕನ್ನಡ)", native_name: "ಕನ್ನಡ", rtl: false, mayura_supported: true, tts_supported: true, models: ["sarvam-translate:v1", "mayura:v1"], modes: ["formal", "modern-colloquial", "classic-colloquial", "code-mixed"] },
    { code: "ml-IN", bcp47: "ml-IN", label: "Malayalam (മലയാളം)", native_name: "മലയാളം", rtl: false, mayura_supported: true, tts_supported: true, models: ["sarvam-translate:v1", "mayura:v1"], modes: ["formal", "modern-colloquial", "classic-colloquial", "code-mixed"] },
    { code: "pa-IN", bcp47: "pa-IN", label: "Punjabi (ਪੰਜਾਬੀ)", native_name: "ਪੰਜਾਬੀ", rtl: false, mayura_supported: true, tts_supported: true, models: ["sarvam-translate:v1", "mayura:v1"], modes: ["formal", "modern-colloquial", "classic-colloquial", "code-mixed"] },
    { code: "od-IN", bcp47: "od-IN", label: "Odia (ଓଡ଼ିଆ)", native_name: "ଓଡ଼ିଆ", rtl: false, mayura_supported: true, tts_supported: true, models: ["sarvam-translate:v1", "mayura:v1"], modes: ["formal", "modern-colloquial", "classic-colloquial", "code-mixed"] },
    { code: "as-IN", bcp47: "as-IN", label: "Assamese (অসমীয়া)", native_name: "অসমীয়া", rtl: false, mayura_supported: false, tts_supported: false, models: ["sarvam-translate:v1"], modes: ["formal"] },
    { code: "brx-IN", bcp47: "brx-IN", label: "Bodo (बड़ो)", native_name: "बड़ो", rtl: false, mayura_supported: false, tts_supported: false, models: ["sarvam-translate:v1"], modes: ["formal"] },
    { code: "doi-IN", bcp47: "doi-IN", label: "Dogri (डोगरी)", native_name: "डोगरी", rtl: false, mayura_supported: false, tts_supported: false, models: ["sarvam-translate:v1"], modes: ["formal"] },
    { code: "kok-IN", bcp47: "kok-IN", label: "Konkani (कोंकणी)", native_name: "कोंकणी", rtl: false, mayura_supported: false, tts_supported: false, models: ["sarvam-translate:v1"], modes: ["formal"] },
    { code: "ks-IN", bcp47: "ks-IN", label: "Kashmiri (كٲشُر)", native_name: "كٲشُر", rtl: true, mayura_supported: false, tts_supported: false, models: ["sarvam-translate:v1"], modes: ["formal"] },
    { code: "mai-IN", bcp47: "mai-IN", label: "Maithili (मैथिली)", native_name: "मैथिली", rtl: false, mayura_supported: false, tts_supported: false, models: ["sarvam-translate:v1"], modes: ["formal"] },
    { code: "mni-IN", bcp47: "mni-IN", label: "Manipuri (ꯃꯩꯇꯩꯂꯣꯟ)", native_name: "ꯃꯩꯇꯩꯂꯣꯟ", rtl: false, mayura_supported: false, tts_supported: false, models: ["sarvam-translate:v1"], modes: ["formal"] },
    { code: "ne-IN", bcp47: "ne-IN", label: "Nepali (नेपाली)", native_name: "नेपाली", rtl: false, mayura_supported: false, tts_supported: false, models: ["sarvam-translate:v1"], modes: ["formal"] },
    { code: "sa-IN", bcp47: "sa-IN", label: "Sanskrit (संस्कृतम्)", native_name: "संस्कृतम्", rtl: false, mayura_supported: false, tts_supported: false, models: ["sarvam-translate:v1"], modes: ["formal"] },
    { code: "sat-IN", bcp47: "sat-IN", label: "Santali (ᱥᱟᱱᱛᱟᱲᱤ)", native_name: "ᱥᱟᱱᱛᱟᱲᱤ", rtl: false, mayura_supported: false, tts_supported: false, models: ["sarvam-translate:v1"], modes: ["formal"] },
    { code: "sd-IN", bcp47: "sd-IN", label: "Sindhi (سنڌي)", native_name: "سنڌي", rtl: true, mayura_supported: false, tts_supported: false, models: ["sarvam-translate:v1"], modes: ["formal"] },
    { code: "ur-IN", bcp47: "ur-IN", label: "Urdu (اردو)", native_name: "اردو", rtl: true, mayura_supported: false, tts_supported: false, models: ["sarvam-translate:v1"], modes: ["formal"] }
  ];

  const FALLBACK_STYLES = [
    { id: "formal", label: "Formal (Textbook)", model: "sarvam-translate:v1" },
    { id: "colloquial", label: "Spoken (Natural)", model: "mayura:v1" },
    { id: "code-mixed", label: "Code-Mixed (Hinglish)", model: "mayura:v1" }
  ];

  let ctx = null;
  let capabilities = {
    languages: FALLBACK_LANGUAGES,
    styles: FALLBACK_STYLES,
    language_count: 23,
    default_model: "sarvam-translate:v1",
    default_target: "hi-IN"
  };
  let selectionPopover = null;
  let currentSelectionText = "";
  let currentSelectionTitle = "";
  let currentSelectionChapterId = "";
  let activeAbort = null;
  let studioOverlay = null;
  let studioEscHandler = null;

  function esc(v) {
    return ctx ? ctx.escapeHtml(String(v ?? "")) : String(v ?? "");
  }

  function getLanguages() {
    return Array.isArray(capabilities.languages) && capabilities.languages.length
      ? capabilities.languages
      : FALLBACK_LANGUAGES;
  }

  function getSourceLanguages() {
    return getLanguages().filter((l) => !l.is_alias);
  }

  function findLang(code) {
    return getLanguages().find((l) => l.code === code) || FALLBACK_LANGUAGES[0];
  }

  function buildTargetOptionsHtml(selectedCode) {
    const all = getLanguages();
    const primary = all.filter((l) => l.mayura_supported);
    const extended = all.filter((l) => !l.mayura_supported);
    const renderOpt = (l) => `<option value="${esc(l.code)}"${l.code === selectedCode ? " selected" : ""}>${esc(l.label)}</option>`;
    let html = `<optgroup label="All Modes · Mayura &amp; Sarvam Translate (${primary.filter((l) => !l.is_alias).length} + Hinglish)">${primary.map(renderOpt).join("")}</optgroup>`;
    if (extended.length) {
      html += `<optgroup label="Formal Mode · Sarvam Translate v1 (${extended.length} more languages)">${extended.map(renderOpt).join("")}</optgroup>`;
    }
    return html;
  }

  function buildSourceOptionsHtml(selectedCode) {
    const src = getSourceLanguages();
    return `<option value="auto"${selectedCode === "auto" ? " selected" : ""}>Auto Detect</option>` +
      src.map((l) => `<option value="${esc(l.code)}"${l.code === selectedCode ? " selected" : ""}>${esc(l.label)}</option>`).join("");
  }

  function shortLangName(code) {
    const meta = findLang(code);
    return (meta.label || code).split(" (")[0].trim();
  }

  function slugify(text) {
    return String(text || "translation")
      .toLowerCase()
      .replace(/[^\p{L}\p{N}\s-]/gu, "")
      .trim()
      .replace(/\s+/g, "-")
      .slice(0, 48) || "translation";
  }

  function resolveEffectiveStyle(sourceCode, targetCode, style) {
    const tgtMeta = findLang(targetCode);
    const srcMeta = sourceCode === "auto" ? null : findLang(sourceCode);
    if (targetCode === "hinglish") {
      return { style: "code-mixed", model: "mayura:v1", lockedFormal: false, note: "Hinglish routes to mayura:v1 (code-mixed)." };
    }
    const tgtOnlyFormal = !tgtMeta.mayura_supported;
    const srcOnlyFormal = Boolean(srcMeta && !srcMeta.mayura_supported);
    if (tgtOnlyFormal || srcOnlyFormal) {
      const who = tgtOnlyFormal ? shortLangName(targetCode) : shortLangName(sourceCode);
      return {
        style: "formal",
        model: "sarvam-translate:v1",
        lockedFormal: true,
        note: `${who} uses sarvam-translate:v1 (formal mode only).`
      };
    }
    const chosen = style && ["formal", "colloquial", "code-mixed"].includes(style) ? style : "formal";
    return {
      style: chosen,
      model: chosen === "formal" ? "sarvam-translate:v1" : "mayura:v1",
      lockedFormal: false,
      note: ""
    };
  }

  function syncQuickSelectors() {
    if (!ctx) return;
    const p = ctx.getPrefs();
    const target = p.translateTargetLanguage || (p.language && p.language !== "en-IN" ? p.language : "hi-IN");
    const source = p.translateSourceLanguage || "auto";
    const style = p.translateStyle || "formal";

    ["bilingual-target-select", "ai-translate-target-select"].forEach((id) => {
      const sel = ctx.el(id);
      if (sel) {
        sel.innerHTML = buildTargetOptionsHtml(target);
        sel.value = target;
      }
    });
    const srcSel = ctx.el("ai-translate-source-select");
    if (srcSel) {
      srcSel.innerHTML = buildSourceOptionsHtml(source);
      srcSel.value = source;
    }
    const styleSel = ctx.el("translate-style-select");
    if (styleSel) {
      const eff = resolveEffectiveStyle(source, target, style);
      styleSel.value = eff.style;
      [...styleSel.options].forEach((opt) => {
        if (opt.value !== "formal") opt.disabled = eff.lockedFormal;
      });
    }
    const hintEl = ctx.el("ai-translate-model-hint");
    if (hintEl) {
      const eff = resolveEffectiveStyle(source, target, style);
      hintEl.textContent = eff.note || `Using ${eff.model} (${eff.style === "formal" ? "23 languages" : "11 languages"}).`;
    }
  }

  function setCapabilities(nextCaps) {
    if (!nextCaps || typeof nextCaps !== "object") return;
    if (Array.isArray(nextCaps.languages) && nextCaps.languages.length) {
      capabilities = { ...capabilities, ...nextCaps };
    }
    syncQuickSelectors();
  }

  async function refreshCapabilities() {
    if (!ctx) return;
    try {
      const caps = await ctx.apiGet("/api/ai/translate/languages");
      setCapabilities(caps);
    } catch {}
  }

  function rememberTarget(code) {
    if (!ctx) return;
    const p = ctx.getPrefs();
    p.translateTargetLanguage = code;
    const eff = resolveEffectiveStyle(p.translateSourceLanguage || "auto", code, p.translateStyle || "formal");
    if (eff.lockedFormal) p.translateStyle = "formal";
    ctx.savePrefs();
    syncQuickSelectors();
  }

  function rememberSource(code) {
    if (!ctx) return;
    const p = ctx.getPrefs();
    p.translateSourceLanguage = code;
    ctx.savePrefs();
    syncQuickSelectors();
  }

  // --- Fetch helper with AbortController support ---
  async function postTranslate(payload, signal) {
    const res = await fetch("/api/ai/translate", {
      method: "POST",
      credentials: "same-origin",
      signal,
      headers: ctx.authHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify(payload)
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      if (res.status === 401 && typeof ctx.onApiError === "function") ctx.onApiError(data, res.status);
      const err = new Error(data.error || `Translation failed (${res.status}).`);
      err.status = res.status;
      err.code = data.code;
      err.retryable = Boolean(data.retryable || res.status === 429 || res.status >= 500);
      throw err;
    }
    return data;
  }

  // --- Selection floating button ---
  function hideSelectionPopover() {
    if (selectionPopover) {
      selectionPopover.hidden = true;
    }
  }

  function ensureSelectionPopover() {
    if (selectionPopover) return selectionPopover;
    const btn = document.createElement("button");
    btn.type = "button";
    btn.id = "translate-selection-pill";
    btn.className = "translate-selection-pill";
    btn.hidden = true;
    btn.textContent = "Translate Selection";
    btn.addEventListener("mousedown", (e) => e.preventDefault());
    btn.addEventListener("click", (e) => {
      e.preventDefault();
      e.stopPropagation();
      const text = currentSelectionText;
      const chTitle = currentSelectionTitle;
      const chId = currentSelectionChapterId;
      hideSelectionPopover();
      if (text) {
        openTranslateStudio({
          scope: "selection",
          title: chTitle ? `Selection — ${chTitle}` : "Selected Text",
          content: text,
          chapterId: chId || "",
          autoRun: false
        });
      }
    });
    document.body.appendChild(btn);
    selectionPopover = btn;
    return btn;
  }

  function positionPopover(rect) {
    const pop = ensureSelectionPopover();
    pop.hidden = false;
    const top = Math.max(8, rect.top - 42);
    const left = Math.min(window.innerWidth - 170, Math.max(8, rect.left + (rect.width / 2) - 70));
    pop.style.top = `${top}px`;
    pop.style.left = `${left}px`;
  }

  function inspectSelection() {
    if (studioOverlay && !studioOverlay.hidden) {
      hideSelectionPopover();
      return;
    }
    const activeEl = document.activeElement;
    // Editor textarea selection
    if (activeEl && activeEl.id === "edit-content-input") {
      const start = activeEl.selectionStart ?? 0;
      const end = activeEl.selectionEnd ?? 0;
      const picked = activeEl.value.slice(start, end).trim();
      if (picked.length >= 2) {
        const ch = ctx.activeChapterFull();
        currentSelectionText = picked;
        currentSelectionTitle = ch?.title || "Editor Draft";
        currentSelectionChapterId = ch?.id || "";
        const rect = activeEl.getBoundingClientRect();
        positionPopover({ top: rect.top + 48, left: rect.left + rect.width / 2, width: 0 });
        return;
      }
    }
    // Reader prose selection
    const sel = window.getSelection();
    if (!sel || sel.isCollapsed) {
      hideSelectionPopover();
      return;
    }
    const bodyEl = ctx.el("chapter-body");
    if (!bodyEl || !sel.rangeCount) {
      hideSelectionPopover();
      return;
    }
    const range = sel.getRangeAt(0);
    if (!bodyEl.contains(range.commonAncestorContainer)) {
      hideSelectionPopover();
      return;
    }
    const picked = String(sel.toString() || "").trim();
    if (picked.length < 2) {
      hideSelectionPopover();
      return;
    }
    const rect = range.getBoundingClientRect();
    if (!rect || (rect.width === 0 && rect.height === 0)) {
      hideSelectionPopover();
      return;
    }
    const ch = ctx.activeChapterFull();
    currentSelectionText = picked;
    currentSelectionTitle = ch?.title || "Chapter";
    currentSelectionChapterId = ch?.id || "";
    positionPopover(rect);
  }

  function wireSelectionTrigger() {
    let selTimer = null;
    const schedule = () => {
      clearTimeout(selTimer);
      selTimer = setTimeout(inspectSelection, 120);
    };
    document.addEventListener("mouseup", schedule);
    document.addEventListener("touchend", schedule);
    document.addEventListener("keyup", (e) => {
      if (e.shiftKey || e.key === "ArrowLeft" || e.key === "ArrowRight" || e.key === "ArrowUp" || e.key === "ArrowDown") {
        schedule();
      } else if (e.key === "Escape") {
        hideSelectionPopover();
      }
    });
    document.addEventListener("mousedown", (e) => {
      if (e.target !== selectionPopover) {
        clearTimeout(selTimer);
      }
    });
    window.addEventListener("scroll", hideSelectionPopover, true);
  }

  // --- Reusable Translate Studio Modal ---
  function closeStudio() {
    if (studioEscHandler) {
      document.removeEventListener("keydown", studioEscHandler);
      studioEscHandler = null;
    }
    if (activeAbort) {
      try { activeAbort.abort(); } catch {}
      activeAbort = null;
    }
    if (studioOverlay) {
      studioOverlay.remove();
      studioOverlay = null;
    }
  }

  function openTranslateStudio(opts = {}) {
    if (!ctx) return;
    closeStudio();
    hideSelectionPopover();

    const p = ctx.getPrefs();
    const scope = opts.scope || "chapter"; // chapter | selection | note | document
    const chapterMeta = opts.chapter || (scope === "chapter" ? ctx.activeChapterFull() : null);
    const sourceTitle = opts.title || chapterMeta?.title || (scope === "note" ? "Study Note" : scope === "selection" ? "Selected Text" : "Untitled");
    const originalContent = String(opts.content ?? chapterMeta?.content ?? "");
    const chapterId = opts.chapterId || chapterMeta?.id || "";
    const noteRef = opts.note || null;
    const onApply = typeof opts.onApply === "function" ? opts.onApply : null;
    const useChapterIdForApi = Boolean(opts.useChapterId && chapterId);

    if (!originalContent.trim()) {
      ctx.showToast("Nothing to translate yet. Add some text first.", "error");
      return;
    }

    const scopeLabel = {
      chapter: "Translate Chapter",
      selection: "Translate Selection",
      note: "Translate Note",
      document: "Translate Extracted Document"
    }[scope] || "Translate";

    const runBtnLabel = {
      chapter: "Translate Chapter",
      selection: "Translate Selection",
      note: "Translate Note",
      document: "Translate Document"
    }[scope] || "Translate";

    let selectedSource = opts.sourceLanguage || p.translateSourceLanguage || "auto";
    let selectedTarget = opts.targetLanguage || p.translateTargetLanguage || (p.language && p.language !== "en-IN" ? p.language : "hi-IN");
    let selectedStyle = opts.style || p.translateStyle || "formal";
    let selectedNumerals = p.translateNumerals || "international";
    let preserveMarkdown = scope !== "note" ? true : true;
    let activeViewMode = "compare"; // compare | translated | edit
    let translatedText = opts.initialTranslatedText || "";
    let lastResultMeta = null;
    let isRunning = false;
    let failedChunkIndex = null;
    let chunkState = null; // { total, segments: {}, resolvedSource, plan }

    const overlay = document.createElement("div");
    overlay.className = "auth-overlay tr-overlay";
    overlay.innerHTML = `
      <div class="auth-card tr-modal" role="dialog" aria-modal="true" aria-labelledby="tr-modal-title">
        <div class="tr-modal-head">
          <div style="min-width:0">
            <div class="brand-name" id="tr-modal-title">${esc(scopeLabel)}</div>
            <div class="brand-sub tr-source-subtitle">${esc(sourceTitle)} · ${originalContent.length.toLocaleString()} chars · Original stays untouched</div>
          </div>
          <button class="icon-btn" type="button" data-tr-close aria-label="Close translator">×</button>
        </div>

        <div class="tr-controls">
          <div class="tr-control-group">
            <label class="field-label" for="tr-source-select">Source Language</label>
            <select id="tr-source-select" class="select select-sm">${buildSourceOptionsHtml(selectedSource)}</select>
          </div>
          <div class="tr-control-group">
            <label class="field-label" for="tr-target-select">Target Language</label>
            <select id="tr-target-select" class="select select-sm">${buildTargetOptionsHtml(selectedTarget)}</select>
          </div>
          <div class="tr-control-group">
            <label class="field-label" for="tr-style-select">Style &amp; Model</label>
            <select id="tr-style-select" class="select select-sm">
              <option value="formal">Formal · sarvam-translate:v1 (23 langs)</option>
              <option value="colloquial">Spoken · mayura:v1 (11 langs)</option>
              <option value="code-mixed">Code-Mixed · mayura:v1 (11 langs)</option>
            </select>
          </div>
          <div class="tr-control-group tr-control-narrow">
            <label class="field-label" for="tr-numerals-select">Numerals</label>
            <select id="tr-numerals-select" class="select select-sm">
              <option value="international">0-9 (Intl)</option>
              <option value="native">Native</option>
            </select>
          </div>
          <div class="tr-control-action">
            <button class="btn btn-primary" type="button" data-tr-run>${esc(runBtnLabel)}</button>
            <button class="btn btn-secondary btn-sm" type="button" data-tr-cancel hidden>Cancel</button>
          </div>
        </div>

        <div class="tr-model-strip" data-tr-model-strip></div>

        <div class="tr-progress-wrap" data-tr-progress-wrap hidden>
          <div class="tr-progress-row">
            <span class="small" data-tr-progress-text>Preparing...</span>
            <span class="muted tiny" data-tr-progress-pct>0%</span>
          </div>
          <div class="progress-track"><div class="progress-fill" data-tr-progress-bar style="width:0%"></div></div>
        </div>

        <div class="tr-error-box" data-tr-error hidden>
          <div class="small" data-tr-error-text></div>
          <div class="tr-error-actions">
            <button class="btn btn-secondary btn-sm" type="button" data-tr-retry-chunk hidden>Retry Failed Section</button>
            <button class="btn btn-secondary btn-sm" type="button" data-tr-retry-all>Retry</button>
          </div>
        </div>

        <div class="tr-workspace-bar">
          <div class="bilingual-modes" role="group" aria-label="Result view mode">
            <button class="mode-btn active" type="button" data-tr-view="compare">Compare</button>
            <button class="mode-btn" type="button" data-tr-view="translated">Translated</button>
            <button class="mode-btn" type="button" data-tr-view="edit">Edit Markdown</button>
          </div>
          <div class="tr-badges" data-tr-badges>
            <label class="muted tiny tr-preserve-check">
              <input type="checkbox" data-tr-preserve checked /> Preserve Markdown, tables, code &amp; math
            </label>
            <label class="muted tiny tr-preserve-check">
              <input type="checkbox" data-tr-force /> Bypass cache
            </label>
          </div>
        </div>

        <div class="tr-stage" data-tr-stage></div>

        <div class="tr-footer">
          <div class="tr-footer-left">
            <button class="btn btn-ghost btn-sm" type="button" data-tr-copy disabled>Copy</button>
            <button class="btn btn-ghost btn-sm" type="button" data-tr-export disabled>Export .md</button>
          </div>
          <div class="tr-footer-right">
            ${scope === "chapter" && chapterId ? `<button class="btn btn-secondary btn-sm" type="button" data-tr-pr disabled>Save as Pull Request</button>` : ""}
            ${scope === "chapter" ? `<button class="btn btn-primary btn-sm" type="button" data-tr-save-chapter disabled>Save as New Chapter</button>` : ""}
            ${scope === "note" ? `<button class="btn btn-primary btn-sm" type="button" data-tr-save-note disabled>Save as New Note</button>` : ""}
            ${scope === "selection" ? `<button class="btn btn-primary btn-sm" type="button" data-tr-save-note disabled>Save as Note</button>` : ""}
            ${onApply ? `<button class="btn btn-primary btn-sm" type="button" data-tr-apply disabled>${esc(opts.applyLabel || "Use Translation")}</button>` : ""}
            <button class="btn btn-ghost btn-sm" type="button" data-tr-close>Close</button>
          </div>
        </div>
      </div>
    `;

    document.body.appendChild(overlay);
    studioOverlay = overlay;

    const q = (sel) => overlay.querySelector(sel);
    const srcSel = q("#tr-source-select");
    const tgtSel = q("#tr-target-select");
    const styleSel = q("#tr-style-select");
    const numSel = q("#tr-numerals-select");
    const runBtn = q("[data-tr-run]");
    const cancelBtn = q("[data-tr-cancel]");
    const modelStrip = q("[data-tr-model-strip]");
    const progWrap = q("[data-tr-progress-wrap]");
    const progText = q("[data-tr-progress-text]");
    const progPct = q("[data-tr-progress-pct]");
    const progBar = q("[data-tr-progress-bar]");
    const errBox = q("[data-tr-error]");
    const errText = q("[data-tr-error-text]");
    const retryChunkBtn = q("[data-tr-retry-chunk]");
    const retryAllBtn = q("[data-tr-retry-all]");
    const preserveCheck = q("[data-tr-preserve]");
    const forceCheck = q("[data-tr-force]");
    const stage = q("[data-tr-stage]");
    const copyBtn = q("[data-tr-copy]");
    const exportBtn = q("[data-tr-export]");
    const prBtn = q("[data-tr-pr]");
    const saveChapterBtn = q("[data-tr-save-chapter]");
    const saveNoteBtn = q("[data-tr-save-note]");
    const applyBtn = q("[data-tr-apply]");

    numSel.value = selectedNumerals;

    function updateModelStrip() {
      const eff = resolveEffectiveStyle(selectedSource, selectedTarget, selectedStyle);
      selectedStyle = eff.style;
      styleSel.value = eff.style;
      [...styleSel.options].forEach((opt) => {
        if (opt.value !== "formal") opt.disabled = eff.lockedFormal;
      });
      const tgtMeta = findLang(selectedTarget);
      const tags = [
        `<span class="badge badge-online">${esc(eff.model)}</span>`,
        `<span class="muted tiny">${eff.style === "formal" ? "Formal mode" : esc(eff.style)}</span>`,
        tgtMeta.rtl ? `<span class="badge badge-offline">RTL</span>` : "",
        !tgtMeta.tts_supported ? `<span class="muted tiny">Text translate supported (TTS/Translit: 11 langs)</span>` : ""
      ].filter(Boolean);
      if (eff.note) tags.push(`<span class="muted tiny">${esc(eff.note)}</span>`);
      if (lastResultMeta) {
        if (lastResultMeta.cached) tags.push(`<span class="badge badge-approved">Cached</span>`);
        const ps = lastResultMeta.protected_stats || {};
        const preserved = [];
        if (ps.code_blocks) preserved.push(`${ps.code_blocks} code block${ps.code_blocks === 1 ? "" : "s"}`);
        if (ps.tables) preserved.push(`${ps.tables} table${ps.tables === 1 ? "" : "s"}`);
        if (ps.display_math || ps.inline_math) preserved.push(`${(ps.display_math || 0) + (ps.inline_math || 0)} formula${((ps.display_math || 0) + (ps.inline_math || 0)) === 1 ? "" : "s"}`);
        if (ps.page_refs) preserved.push(`${ps.page_refs} page ref${ps.page_refs === 1 ? "" : "s"}`);
        if (preserved.length) tags.push(`<span class="muted tiny">Preserved: ${esc(preserved.join(", "))}</span>`);
      }
      modelStrip.innerHTML = tags.join(" ");
    }

    function updateActionButtons() {
      const hasResult = Boolean(translatedText.trim()) && !isRunning;
      if (copyBtn) copyBtn.disabled = !hasResult;
      if (exportBtn) exportBtn.disabled = !hasResult;
      if (prBtn) prBtn.disabled = !hasResult;
      if (saveChapterBtn) saveChapterBtn.disabled = !hasResult;
      if (saveNoteBtn) saveNoteBtn.disabled = !hasResult;
      if (applyBtn) applyBtn.disabled = !hasResult;
      runBtn.disabled = isRunning;
      runBtn.textContent = isRunning ? "Translating..." : (translatedText ? "Re-translate" : runBtnLabel);
      cancelBtn.hidden = !isRunning;
    }

    function renderStage() {
      const tgtMeta = findLang(selectedTarget);
      const dirAttr = tgtMeta.rtl ? ` dir="rtl"` : "";
      const renderedOrig = ctx.renderMarkdown(originalContent);
      const renderedTrans = translatedText
        ? ctx.renderMarkdown(translatedText)
        : `<div class="tr-placeholder"><p class="muted small">${isRunning ? "Translating while preserving headings, tables, code blocks, math, and page references..." : `Select a target language and click <strong>${esc(runBtnLabel)}</strong> to preview, compare, edit, and save.`}</p></div>`;

      overlay.querySelectorAll("[data-tr-view]").forEach((btn) => {
        btn.classList.toggle("active", btn.dataset.trView === activeViewMode);
      });

      if (activeViewMode === "compare") {
        stage.innerHTML = `
          <div class="tr-compare-grid">
            <div class="tr-pane">
              <div class="split-pane-label">Original (${esc(sourceTitle)})</div>
              <div class="prose tr-prose">${renderedOrig}</div>
            </div>
            <div class="tr-pane">
              <div class="split-pane-label">Translation · ${esc(tgtMeta.label)}</div>
              <div class="prose tr-prose"${dirAttr}>${renderedTrans}</div>
            </div>
          </div>
        `;
      } else if (activeViewMode === "translated") {
        stage.innerHTML = `
          <div class="tr-pane">
            <div class="split-pane-label">Translation · ${esc(tgtMeta.label)}</div>
            <div class="prose tr-prose"${dirAttr}>${renderedTrans}</div>
          </div>
        `;
      } else {
        stage.innerHTML = `
          <div class="tr-edit-wrap">
            <div class="split-pane-label">Editable Translated Markdown · ${esc(tgtMeta.label)}</div>
            <textarea class="textarea tr-edit-textarea" id="tr-edit-area" rows="14"${dirAttr} placeholder="Translated Markdown will appear here so you can edit before saving...">${esc(translatedText)}</textarea>
            <div class="muted tiny" id="tr-edit-stats">Words: ${(translatedText.match(/\S+/g) || []).length} · Characters: ${translatedText.length}</div>
          </div>
        `;
        const area = q("#tr-edit-area");
        if (area) {
          area.oninput = () => {
            translatedText = area.value;
            const st = q("#tr-edit-stats");
            if (st) st.textContent = `Words: ${(translatedText.match(/\S+/g) || []).length} · Characters: ${translatedText.length}`;
            updateActionButtons();
          };
        }
      }
      stage.querySelectorAll("[data-copy-code]").forEach((btn) => {
        btn.onclick = async () => {
          const codeText = btn.closest(".code-block")?.querySelector("code")?.textContent || "";
          try { await navigator.clipboard.writeText(codeText); btn.textContent = "Copied"; setTimeout(() => { btn.textContent = "Copy"; }, 1200); } catch {}
        };
      });
    }

    function setProgress(text, pct) {
      progWrap.hidden = false;
      progText.textContent = text;
      const clamped = Math.max(0, Math.min(100, Math.round(pct)));
      progPct.textContent = `${clamped}%`;
      progBar.style.width = `${clamped}%`;
    }

    function showError(msg, canRetryChunk = false) {
      errBox.hidden = false;
      errText.textContent = msg;
      retryChunkBtn.hidden = !canRetryChunk;
    }

    function hideError() {
      errBox.hidden = true;
      errText.textContent = "";
      retryChunkBtn.hidden = true;
    }

    async function cacheChapterTranslation(result) {
      if (scope !== "chapter" || !chapterId || !useChapterIdForApi || !window.RecallDB) return;
      const chSha = chapterMeta?.base_sha256 || result.base_sha256 || "";
      const key = `tr::${chapterId}::${chSha}::${selectedTarget}::${result.style || selectedStyle}`;
      const entry = {
        key,
        kind: "translation",
        text: result.proposed_content,
        languageLabel: result.language_label,
        styleLabel: result.style_label,
        model: result.model,
        cached: Boolean(result.cached),
        createdAt: new Date().toISOString()
      };
      if (typeof ctx.onChapterTranslated === "function") {
        await ctx.onChapterTranslated(entry, selectedTarget, result.style || selectedStyle);
      } else {
        await window.RecallDB.saveAiCache(entry);
      }
    }

    async function runTranslation({ resumeFromChunk = null } = {}) {
      if (isRunning) return;
      hideError();
      const eff = resolveEffectiveStyle(selectedSource, selectedTarget, selectedStyle);
      rememberTarget(selectedTarget);
      rememberSource(selectedSource);
      p.translateStyle = eff.style;
      p.translateNumerals = selectedNumerals;
      ctx.savePrefs();

      const forceRefresh = Boolean(forceCheck.checked);
      const basePayload = {
        ...(useChapterIdForApi ? { chapter_id: chapterId } : {}),
        title: sourceTitle,
        content: originalContent,
        source_language: selectedSource,
        target_language: selectedTarget,
        style: eff.style,
        numerals_format: selectedNumerals,
        preserve_markdown: preserveMarkdown,
        force_refresh: forceRefresh,
        create_pr: false
      };

      activeAbort = new AbortController();
      const signal = activeAbort.signal;
      isRunning = true;
      failedChunkIndex = null;
      updateActionButtons();
      renderStage();

      try {
        // Step 1: Plan chunks (no Sarvam API call).
        let state = resumeFromChunk !== null && chunkState ? chunkState : null;
        if (!state) {
          setProgress("Analyzing Markdown structure & chunk plan...", 5);
          const plan = await postTranslate({ ...basePayload, plan_only: true }, signal);
          state = { total: plan.total_chunks || 0, segments: {}, resolvedSource: selectedSource, plan };
          chunkState = state;
        }

        // Fast path for empty-translatable-content or single-chunk inputs (notes, selections, short chapters).
        if (state.total <= 1 && resumeFromChunk === null) {
          setProgress(`Translating to ${shortLangName(selectedTarget)}...`, 40);
          const data = await postTranslate(basePayload, signal);
          translatedText = data.proposed_content || "";
          lastResultMeta = data;
          setProgress(data.cached ? "Loaded from cache." : "Translation complete.", 100);
          await cacheChapterTranslation(data);
          updateModelStrip();
          renderStage();
          ctx.showToast(`${data.cached ? "Loaded cached" : "Translated to"} ${data.language_label}.`, "success");
          return;
        }

        // Multi-chunk progressive translation with live progress, cancel & resume-from-failure.
        const startIdx = resumeFromChunk !== null ? resumeFromChunk : 0;
        let cachedCount = 0;
        for (let i = startIdx; i < state.total; i += 1) {
          if (signal.aborted) throw new DOMException("Cancelled", "AbortError");
          setProgress(`Translating section ${i + 1} of ${state.total}...`, ((i) / state.total) * 90 + 5);
          const chunkPayload = {
            ...basePayload,
            source_language: state.resolvedSource || selectedSource,
            chunk_index: i
          };
          try {
            const res = await postTranslate(chunkPayload, signal);
            if (res.source_language_code) state.resolvedSource = res.source_language_code;
            if (res.cached) cachedCount += 1;
            (res.segment_ids || []).forEach((sid, pos) => {
              state.segments[String(sid)] = (res.segments || [])[pos] ?? "";
            });
          } catch (chunkErr) {
            failedChunkIndex = i;
            throw chunkErr;
          }
          setProgress(`Completed section ${i + 1} of ${state.total}`, ((i + 1) / state.total) * 92 + 3);
        }

        setProgress("Reassembling Markdown structure...", 96);
        const assembled = await postTranslate({
          ...basePayload,
          assemble_only: true,
          source_language_code: state.resolvedSource || "en-IN",
          translated_segments: state.segments
        }, signal);
        assembled.cached = cachedCount === state.total && state.total > 0;
        translatedText = assembled.proposed_content || "";
        lastResultMeta = assembled;
        chunkState = null;
        setProgress(`Done · ${state.total} sections translated (${cachedCount} cached).`, 100);
        await cacheChapterTranslation(assembled);
        updateModelStrip();
        renderStage();
        ctx.showToast(`Translated ${state.total} sections to ${assembled.language_label}.`, "success");
      } catch (err) {
        if (err?.name === "AbortError") {
          setProgress("Translation cancelled.", 0);
          ctx.showToast("Translation cancelled.", "");
        } else {
          const canRetryOne = failedChunkIndex !== null && chunkState;
          const prefix = canRetryOne ? `Section ${failedChunkIndex + 1} of ${chunkState.total} failed: ` : "";
          showError(`${prefix}${err.message || "Translation failed."}`, Boolean(canRetryOne));
          setProgress("Paused due to error.", 0);
        }
      } finally {
        isRunning = false;
        activeAbort = null;
        updateActionButtons();
      }
    }

    // --- Event bindings ---
    overlay.querySelectorAll("[data-tr-close]").forEach((btn) => { btn.onclick = closeStudio; });
    overlay.addEventListener("click", (e) => { if (e.target === overlay && !isRunning) closeStudio(); });
    const onKey = (e) => {
      if (e.key === "Escape" && studioOverlay === overlay && !isRunning) {
        closeStudio();
      }
    };
    studioEscHandler = onKey;
    document.addEventListener("keydown", onKey);

    srcSel.onchange = () => { selectedSource = srcSel.value; chunkState = null; updateModelStrip(); };
    tgtSel.onchange = () => { selectedTarget = tgtSel.value; chunkState = null; rememberTarget(selectedTarget); updateModelStrip(); renderStage(); };
    styleSel.onchange = () => { selectedStyle = styleSel.value; chunkState = null; updateModelStrip(); };
    numSel.onchange = () => { selectedNumerals = numSel.value; chunkState = null; };
    preserveCheck.onchange = () => { preserveMarkdown = preserveCheck.checked; chunkState = null; };

    overlay.querySelectorAll("[data-tr-view]").forEach((btn) => {
      btn.onclick = () => {
        activeViewMode = btn.dataset.trView;
        renderStage();
      };
    });

    runBtn.onclick = () => runTranslation();
    cancelBtn.onclick = () => { if (activeAbort) activeAbort.abort(); };
    retryChunkBtn.onclick = () => runTranslation({ resumeFromChunk: failedChunkIndex });
    retryAllBtn.onclick = () => runTranslation();

    copyBtn.onclick = async () => {
      if (!translatedText) return;
      try {
        await navigator.clipboard.writeText(translatedText);
        ctx.showToast("Copied translated Markdown.", "success");
      } catch {
        ctx.showToast("Clipboard unavailable — switch to Edit Markdown to copy.", "error");
      }
    };

    exportBtn.onclick = () => {
      if (!translatedText) return;
      const langName = shortLangName(selectedTarget);
      const header = `<!-- Recall translation | Source: ${sourceTitle} | Target: ${langName} (${selectedTarget}) -->\n\n`;
      const fname = `${slugify(sourceTitle)}-${selectedTarget.toLowerCase()}.md`;
      ctx.downloadFile(fname, header + translatedText + "\n");
      ctx.showToast(`Exported ${fname}.`, "success");
    };

    if (prBtn) {
      prBtn.onclick = async () => {
        if (!translatedText || !chapterId) return;
        prBtn.disabled = true;
        try {
          const langLabel = findLang(selectedTarget).label;
          const res = await ctx.apiPost("/api/ai/translate", {
            chapter_id: chapterId,
            title: sourceTitle,
            content: originalContent,
            target_language: selectedTarget,
            source_language: selectedSource,
            style: selectedStyle,
            numerals_format: selectedNumerals,
            preserve_markdown: preserveMarkdown,
            create_pr: true
          });
          closeStudio();
          await ctx.syncBook(true);
          if (res.id) ctx.openProposal(res.id);
          ctx.showToast(`Queued ${langLabel} translation as a Pull Request.`, "success");
        } catch (err) {
          showError(err.message);
          prBtn.disabled = false;
        }
      };
    }

    if (saveChapterBtn) {
      saveChapterBtn.onclick = async () => {
        if (!translatedText) return;
        saveChapterBtn.disabled = true;
        try {
          const langShort = shortLangName(selectedTarget);
          const newTitle = `${sourceTitle} (${langShort})`;
          const colId = chapterMeta?.collectionId || window.RecallLibrary?.activeCollection?.()?.id || undefined;
          const srcPages = chapterMeta?.sourcePages ? `${chapterMeta.sourcePages} · ${langShort}` : `Translation (${langShort})`;
          const created = await ctx.apiPost("/api/chapters", {
            title: newTitle,
            content: translatedText,
            collection_id: colId,
            source_type: chapterMeta?.sourceType || "manual",
            source_pages: srcPages
          });
          // Reuse source attachments on the new language version without duplicating blobs.
          const attIds = (chapterMeta?.attachments || []).map((a) => a.documentId).filter(Boolean);
          if (attIds.length && created.id) {
            await ctx.apiPost(`/api/chapters/${encodeURIComponent(created.id)}/attachments`, { document_ids: attIds }).catch(() => {});
          }
          closeStudio();
          await ctx.syncBook(true);
          await ctx.selectChapter(created.id, "reader");
          ctx.showToast(`Saved "${newTitle}" as a separate chapter. Original unchanged.`, "success");
        } catch (err) {
          showError(err.message);
          saveChapterBtn.disabled = false;
        }
      };
    }

    if (saveNoteBtn) {
      saveNoteBtn.onclick = async () => {
        if (!translatedText) return;
        saveNoteBtn.disabled = true;
        try {
          const langShort = shortLangName(selectedTarget);
          await ctx.apiPost("/api/notes", {
            text: `[${langShort}] ${translatedText}`,
            tag: noteRef?.tag || "Note",
            chapter_id: noteRef?.chapterId || chapterId || "",
            chapter_title: noteRef?.chapterTitle || sourceTitle || "General"
          });
          closeStudio();
          await ctx.syncBook(true);
          ctx.showToast(`Saved translated note in ${langShort}. Original note unchanged.`, "success");
        } catch (err) {
          showError(err.message);
          saveNoteBtn.disabled = false;
        }
      };
    }

    if (applyBtn && onApply) {
      applyBtn.onclick = () => {
        if (!translatedText) return;
        const finalMd = translatedText;
        const meta = { sourceLanguage: selectedSource, targetLanguage: selectedTarget, targetLabel: findLang(selectedTarget).label, style: selectedStyle };
        closeStudio();
        onApply(finalMd, meta);
      };
    }

    updateModelStrip();
    updateActionButtons();
    renderStage();

    if (opts.autoRun) {
      runTranslation();
    }
  }

  function init(appCtx) {
    ctx = appCtx;
    wireSelectionTrigger();
    syncQuickSelectors();

    const biTarget = ctx.el("bilingual-target-select");
    if (biTarget) {
      biTarget.onchange = async (e) => {
        rememberTarget(e.target.value);
        if (typeof ctx.onTargetChanged === "function") await ctx.onTargetChanged(e.target.value);
      };
    }
    const aiTarget = ctx.el("ai-translate-target-select");
    if (aiTarget) {
      aiTarget.onchange = async (e) => {
        rememberTarget(e.target.value);
        if (typeof ctx.onTargetChanged === "function") await ctx.onTargetChanged(e.target.value);
      };
    }
    const aiSource = ctx.el("ai-translate-source-select");
    if (aiSource) {
      aiSource.onchange = (e) => rememberSource(e.target.value);
    }
    const studioBtn = ctx.el("translate-studio-btn");
    if (studioBtn) {
      studioBtn.onclick = () => {
        const ch = ctx.activeChapterFull();
        if (!ch) { ctx.showToast("Open a chapter first.", "error"); return; }
        openTranslateStudio({ scope: "chapter", chapter: ch, useChapterId: true });
      };
    }
    const aiStudioBtn = ctx.el("ai-translate-studio-btn");
    if (aiStudioBtn) {
      aiStudioBtn.onclick = () => {
        const ch = ctx.activeChapterFull();
        if (!ch) { ctx.showToast("Open a chapter first.", "error"); return; }
        openTranslateStudio({ scope: "chapter", chapter: ch, useChapterId: true });
      };
    }
    const editorBtn = ctx.el("editor-translate-btn");
    if (editorBtn) {
      editorBtn.onclick = () => {
        const ch = ctx.activeChapterFull();
        const title = ctx.el("edit-title-input")?.value?.trim() || ch?.title || "Draft Chapter";
        const content = ctx.el("edit-content-input")?.value ?? ch?.content ?? "";
        openTranslateStudio({
          scope: "chapter",
          chapter: ch ? { ...ch, title, content } : { title, content },
          title,
          content,
          useChapterId: false // translate live editor draft even if unsaved
        });
      };
    }
    const noteDraftBtn = ctx.el("translate-note-draft-btn");
    if (noteDraftBtn) {
      noteDraftBtn.onclick = () => {
        const text = ctx.el("note-input")?.value?.trim() || "";
        if (!text) { ctx.showToast("Type or dictate a note first.", "error"); return; }
        const ch = ctx.activeChapterMeta();
        openTranslateStudio({
          scope: "note",
          title: ch ? `Note draft — ${ch.title}` : "Note draft",
          content: text,
          chapterId: ch?.id || "",
          note: { tag: ctx.el("note-tag-select")?.value || "Note", chapterId: ch?.id || "", chapterTitle: ch?.title || "General" },
          applyLabel: "Replace Draft",
          onApply: (md) => {
            if (ctx.el("note-input")) ctx.el("note-input").value = md;
            ctx.showToast("Translated draft inserted into note box.", "success");
          }
        });
      };
    }
  }

  const api = {
    init,
    setCapabilities,
    refreshCapabilities,
    syncQuickSelectors,
    openTranslateStudio,
    closeStudio,
    resolveEffectiveStyle,
    getLanguages,
    findLang,
    shortLangName
  };

  if (typeof module !== "undefined" && module.exports) module.exports = api;
  if (global) global.RecallTranslate = api;
})(typeof window !== "undefined" ? window : globalThis);
