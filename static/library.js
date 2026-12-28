window.RecallLibrary = (() => {
  let ctx = null;
  let activeCollectionTab = "chapters";
  let chapterFilter = "";
  let attachmentsCollapsed = false;
  let collectionDocs = [];
  let libraryDocs = [];
  let pendingUploads = []; // optimistic attachment cards for active chapter
  let prFilter = "all";
  let openDropdownEl = null;
  let openMenuEl = null;
  let openMenuAnchor = null;
  let justClosedMenu = false;
  let cameraStream = null;

  const COLORS = ["#0f766e", "#2563eb", "#7c3aed", "#b45309", "#dc2626", "#059669"];

  const ICONS = {
    pdf: `<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M5 2.5h6.5L15.5 6.5v11a1 1 0 0 1-1 1h-9.5a1 1 0 0 1-1-1v-14a1 1 0 0 1 1-1Z"/><path d="M11.5 2.5v4h4"/><path d="M7 11.5h6M7 14.5h4"/></svg>`,
    image: `<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3.5" width="14" height="13" rx="2"/><circle cx="7.5" cy="8" r="1.3"/><path d="m17 13.5-3.6-3.6a1 1 0 0 0-1.4 0L6.5 15.5"/></svg>`,
    manual: `<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M5 2.5h6.5L15.5 6.5v11a1 1 0 0 1-1 1h-9.5a1 1 0 0 1-1-1v-14a1 1 0 0 1 1-1Z"/><path d="M11.5 2.5v4h4"/><path d="M7 10.5h6M7 13.5h6M7 16h3"/></svg>`,
    link: `<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M8.5 11.5a3.5 3.5 0 0 0 5 0l2.2-2.2a3.5 3.5 0 0 0-5-5L9.5 5.5"/><path d="M11.5 8.5a3.5 3.5 0 0 0-5 0l-2.2 2.2a3.5 3.5 0 0 0 5 5l1.2-1.2"/></svg>`,
    layers: `<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="m10 3 7.5 4L10 11 2.5 7 10 3Z"/><path d="m2.5 10.5 7.5 4 7.5-4"/><path d="m2.5 14 7.5 4 7.5-4"/></svg>`,
    folder: `<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M2.5 5.5a1.5 1.5 0 0 1 1.5-1.5h4l1.8 2H16a1.5 1.5 0 0 1 1.5 1.5v7.5a1.5 1.5 0 0 1-1.5 1.5H4a1.5 1.5 0 0 1-1.5-1.5V5.5Z"/></svg>`,
    clip: `<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="m15.5 9.5-5.6 5.6a3.5 3.5 0 0 1-5-5l6.2-6.2a2.3 2.3 0 0 1 3.3 3.3l-6.1 6.1a1.1 1.1 0 0 1-1.6-1.6l5.4-5.4"/></svg>`,
    download: `<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M10 3.5v9"/><path d="m6.5 9 3.5 3.5L13.5 9"/><path d="M4 15.5h12"/></svg>`,
    eye: `<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M2 10s3.2-5.5 8-5.5S18 10 18 10s-3.2 5.5-8 5.5S2 10 2 10Z"/><circle cx="10" cy="10" r="2.2"/></svg>`,
    spark: `<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M10 2.5 11.7 7l4.8 1.5-4.8 1.6L10 15l-1.7-4.9L3.5 8.5 8.3 7 10 2.5Z"/></svg>`,
    camera: `<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M3 7a1.5 1.5 0 0 1 1.5-1.5h2l1.2-1.8h4.6l1.2 1.8h2A1.5 1.5 0 0 1 17 7v8a1.5 1.5 0 0 1-1.5 1.5h-11A1.5 1.5 0 0 1 3 15V7Z"/><circle cx="10" cy="10.8" r="2.6"/></svg>`
  };

  function esc(v) { return ctx.escapeHtml(String(v ?? "")); }

  function formatBytes(bytes) {
    const n = Number(bytes || 0);
    if (!n) return "";
    if (n < 1024) return `${n} B`;
    if (n < 1024 * 1024) return `${Math.round(n / 1024)} KB`;
    return `${(n / (1024 * 1024)).toFixed(1)} MB`;
  }

  function relativeTime(iso) {
    if (!iso) return "";
    const ms = Date.now() - new Date(iso).getTime();
    if (!Number.isFinite(ms) || ms < 0) return "just now";
    const mins = Math.floor(ms / 60000);
    if (mins < 1) return "just now";
    if (mins < 60) return `${mins}m ago`;
    const hrs = Math.floor(mins / 60);
    if (hrs < 24) return `${hrs}h ago`;
    const days = Math.floor(hrs / 24);
    if (days < 7) return `${days}d ago`;
    try { return new Date(iso).toLocaleDateString([], { month: "short", day: "numeric" }); }
    catch { return ""; }
  }

  function sourceIconKind(sourceType) {
    if (sourceType === "pdf") return "pdf";
    if (sourceType === "image") return "image";
    if (sourceType === "link") return "link";
    return "manual";
  }

  function docIconKind(mimeType, sourceKind) {
    if (sourceKind === "link" && (!mimeType || mimeType === "text/uri-list")) return "link";
    if (mimeType === "application/pdf") return "pdf";
    if ((mimeType || "").startsWith("image/")) return "image";
    return "manual";
  }

  function docTypeLabel(doc) {
    if (doc.sourceKind === "link" && (!doc.mimeType || doc.mimeType === "text/uri-list")) return "Link";
    if (doc.mimeType === "application/pdf") return doc.pageCount ? `PDF · ${doc.pageCount} page${doc.pageCount === 1 ? "" : "s"}` : "PDF";
    if ((doc.mimeType || "").startsWith("image/")) {
      const ext = doc.mimeType.split("/")[1]?.toUpperCase() || "IMG";
      return doc.sizeBytes ? `${ext} · ${formatBytes(doc.sizeBytes)}` : ext;
    }
    return doc.sizeBytes ? `File · ${formatBytes(doc.sizeBytes)}` : "File";
  }

  function closeMenus() {
    if (openDropdownEl) {
      openDropdownEl.hidden = true;
      const trig = openDropdownEl.closest(".dropdown-wrap")?.querySelector(".dropdown-trigger");
      if (trig) trig.setAttribute("aria-expanded", "false");
      openDropdownEl = null;
    }
    if (openMenuEl) {
      openMenuEl.remove();
      openMenuEl = null;
      openMenuAnchor = null;
    }
  }

  function toggleDropdown(menu, trigger) {
    const wasOpen = !menu.hidden;
    closeMenus();
    if (!wasOpen) {
      menu.hidden = false;
      trigger?.setAttribute("aria-expanded", "true");
      openDropdownEl = menu;
    }
  }

  function showContextMenu(anchorEl, items) {
    if (openMenuEl && openMenuAnchor === anchorEl) {
      closeMenus();
      return;
    }
    closeMenus();
    const menu = document.createElement("div");
    menu.className = "ctx-menu";
    menu.setAttribute("role", "menu");
    for (const item of items) {
      if (item.sep) {
        const sep = document.createElement("div");
        sep.className = "dropdown-sep";
        menu.appendChild(sep);
        continue;
      }
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `ctx-menu-item${item.danger ? " danger-text" : ""}`;
      btn.setAttribute("role", "menuitem");
      btn.textContent = item.label;
      btn.onclick = (e) => {
        e.stopPropagation();
        closeMenus();
        item.onClick();
      };
      menu.appendChild(btn);
    }
    document.body.appendChild(menu);
    const rect = anchorEl.getBoundingClientRect();
    const top = Math.min(window.innerHeight - menu.offsetHeight - 10, rect.bottom + 4);
    const left = Math.min(window.innerWidth - menu.offsetWidth - 10, Math.max(10, rect.right - menu.offsetWidth));
    menu.style.top = `${Math.max(10, top)}px`;
    menu.style.left = `${left}px`;
    openMenuEl = menu;
    openMenuAnchor = anchorEl;
  }

  function collections() {
    return ctx.getBook().collections || [];
  }

  function activeCollection() {
    const cols = collections();
    if (!cols.length) return null;
    const wanted = ctx.getPrefs().activeCollectionId;
    return cols.find((c) => c.id === wanted) || cols.find((c) => c.isDefault) || cols[0];
  }

  function findCollectionById(id) {
    return collections().find((c) => c.id === id) || null;
  }

  function ensureModalRoot() {
    let root = ctx.el("library-modals-root");
    if (!root) {
      root = document.createElement("div");
      root.id = "library-modals-root";
      document.body.appendChild(root);
    }
    return root;
  }

  function stopCamera() {
    if (cameraStream) {
      cameraStream.getTracks().forEach((t) => t.stop());
      cameraStream = null;
    }
  }

  function closeModal(overlay) {
    stopCamera();
    if (overlay && overlay.parentNode) overlay.parentNode.removeChild(overlay);
  }

  function openModal({ title, subtitle = "", bodyHtml, footerHtml = "", wide = false, onClose = null }) {
    const root = ensureModalRoot();
    const overlay = document.createElement("div");
    overlay.className = "auth-overlay lib-modal-overlay";
    overlay.innerHTML = `
      <div class="auth-card lib-modal-card${wide ? " lib-modal-wide" : ""}" role="dialog" aria-modal="true">
        <div class="saved-item-row lib-modal-head" style="align-items:flex-start">
          <div style="min-width:0">
            <div class="brand-name">${esc(title)}</div>
            ${subtitle ? `<div class="brand-sub">${esc(subtitle)}</div>` : ""}
          </div>
          <button class="icon-btn" data-modal-close type="button" aria-label="Close dialog">×</button>
        </div>
        <div class="lib-modal-body">${bodyHtml}</div>
        ${footerHtml ? `<div class="confirm-actions lib-modal-footer">${footerHtml}</div>` : ""}
      </div>
    `;
    const dismiss = () => {
      document.removeEventListener("keydown", onKey);
      closeModal(overlay);
      if (onClose) onClose();
    };
    const onKey = (e) => { if (e.key === "Escape") dismiss(); };
    overlay.addEventListener("click", (e) => { if (e.target === overlay) dismiss(); });
    overlay.querySelector("[data-modal-close]").onclick = dismiss;
    document.addEventListener("keydown", onKey);
    root.appendChild(overlay);
    return { overlay, dismiss };
  }

  function cameraSupported() {
    return Boolean(navigator.mediaDevices && typeof navigator.mediaDevices.getUserMedia === "function");
  }

  // ---------------------------------------------------------------------------
  // Sidebar: My Collections & Counts
  // ---------------------------------------------------------------------------

  function renderSidebarCollections() {
    const { el } = ctx;
    const book = ctx.getBook();
    const cols = collections();
    const activeCol = activeCollection();
    const totalActive = cols.reduce((acc, c) => acc + (c.chapterCount || (c.chapters || []).length), 0);
    const archivedCnt = (book.archivedChapters || []).length;
    const trashedCnt = (book.trashedChapters || []).length;

    if (el("sidebar-chapter-count")) el("sidebar-chapter-count").textContent = String(totalActive);
    if (el("sidebar-archive-count")) {
      el("sidebar-archive-count").textContent = String(archivedCnt);
      el("sidebar-archive-count").hidden = archivedCnt === 0;
    }
    if (el("sidebar-trash-count")) {
      el("sidebar-trash-count").textContent = String(trashedCnt);
      el("sidebar-trash-count").hidden = trashedCnt === 0;
    }

    const list = el("collections-list");
    if (!list) return;
    list.innerHTML = "";
    if (!cols.length) {
      list.innerHTML = `<div class="muted tiny" style="padding:4px 8px">No collections yet.</div>`;
      return;
    }
    for (const col of cols) {
      const row = document.createElement("div");
      const isSelected = activeCol && activeCol.id === col.id && ["reader", "editor", "library"].includes(ctx.getActiveView());
      row.className = `collection-nav-item${isSelected ? " active" : ""}`;
      const chCount = col.chapterCount ?? (col.chapters || []).length;
      const fCount = col.fileCount || 0;
      const meta = fCount > 0 ? `${chCount} chapter${chCount === 1 ? "" : "s"} · ${fCount} file${fCount === 1 ? "" : "s"}` : `${chCount} chapter${chCount === 1 ? "" : "s"}`;
      row.innerHTML = `
        <button type="button" class="collection-nav-main">
          <span class="collection-dot" style="background:${esc(col.color || "#0f766e")}"></span>
          <span class="collection-nav-text">
            <span class="collection-nav-title">${esc(col.title)}</span>
            <span class="collection-nav-meta">${esc(meta)}</span>
          </span>
        </button>
        <button type="button" class="icon-btn-sm collection-more-btn" aria-label="Collection actions" title="More actions">⋯</button>
      `;
      row.querySelector(".collection-nav-main").onclick = async () => {
        const p = ctx.getPrefs();
        p.activeCollectionId = col.id;
        p.collectionPanelHidden = false;
        ctx.savePrefs();
        const colChapters = col.chapters || [];
        if (colChapters.length && !colChapters.some((c) => c.id === p.activeChapterId)) {
          p.activeChapterId = colChapters[0].id;
          ctx.savePrefs();
          await ctx.loadChapter(colChapters[0].id);
        }
        ctx.setView("reader");
        ctx.el("sidebar")?.classList.remove("open");
        ctx.renderAll();
      };
      row.querySelector(".collection-more-btn").onclick = (e) => {
        e.stopPropagation();
        const items = [
          { label: "New Blank Chapter", onClick: () => openNewChapterModal(col.id) },
          { label: "Import PDF / Image", onClick: () => openImportFirstModal(col.id) },
          { sep: true },
          { label: "Rename / Edit Collection", onClick: () => openCollectionModal(col) },
        ];
        if (!col.isDefault) {
          items.push({ label: "Delete Collection", danger: true, onClick: () => openDeleteCollectionModal(col) });
        }
        showContextMenu(e.currentTarget, items);
      };
      list.appendChild(row);
    }
  }

  // ---------------------------------------------------------------------------
  // Collection Browser Sub-Panel (Chapters | Files | Notes | Overview)
  // ---------------------------------------------------------------------------

  async function refreshCollectionDocs(colId) {
    if (!colId) return;
    try {
      const data = await ctx.apiGet(`/api/documents?collection_id=${encodeURIComponent(colId)}`);
      collectionDocs = data.documents || [];
    } catch {
      collectionDocs = [];
    }
    if (activeCollectionTab === "files" && isCollectionPanelVisible()) {
      renderCollectionPanel();
    }
  }

  function isCollectionPanelVisible() {
    const view = ctx.getActiveView();
    return ["reader", "editor", "library"].includes(view) && !ctx.getPrefs().collectionPanelHidden;
  }

  function renderCollectionPanel() {
    const panel = ctx.el("collection-panel");
    const toggleBtn = ctx.el("toggle-collection-panel-btn");
    const view = ctx.getActiveView();
    const inLibraryViews = ["reader", "editor", "library"].includes(view);
    if (toggleBtn) {
      toggleBtn.hidden = !inLibraryViews;
      toggleBtn.setAttribute("aria-pressed", String(!ctx.getPrefs().collectionPanelHidden));
    }
    if (!panel) return;
    const visible = inLibraryViews && !ctx.getPrefs().collectionPanelHidden;
    panel.hidden = !visible;
    ctx.el("workspace-body")?.classList.toggle("with-collection-panel", visible);
    ctx.syncMobileBackdrop?.();
    if (!visible) return;

    const col = activeCollection();
    if (!col) {
      panel.innerHTML = `
        <div class="col-panel-head">
          <div class="col-head-meta"><div class="col-head-title">Collections</div></div>
          <button class="icon-btn-sm col-panel-close-btn" id="col-panel-close-btn" type="button" title="Close collection panel" aria-label="Close collection panel">×</button>
        </div>
        <div class="muted small" style="padding:14px">Create a collection to organize your chapters.</div>
      `;
      panel.querySelector("#col-panel-close-btn").onclick = () => {
        ctx.getPrefs().collectionPanelHidden = true;
        ctx.savePrefs();
        renderCollectionPanel();
      };
      return;
    }
    const chapters = col.chapters || [];
    const colChIds = new Set(chapters.map((c) => c.id));
    const notesInCol = (ctx.getBook().notes || []).filter((n) => colChIds.has(n.chapterId));
    const fCount = col.fileCount || 0;
    const visLabel = col.visibility === "shared" ? "Shared" : "Private";

    panel.innerHTML = `
      <div class="col-panel-head">
        <div class="col-badge" style="background:${esc(col.color || "#0f766e")}">${esc((col.title || "L").slice(0, 2).toUpperCase())}</div>
        <div class="col-head-meta">
          <div class="col-head-title" title="${esc(col.title)}">${esc(col.title)}</div>
          <div class="muted tiny">${esc(visLabel)} · ${chapters.length} ch · ${fCount} file${fCount === 1 ? "" : "s"}${col.updatedAt ? ` · ${esc(relativeTime(col.updatedAt))}` : ""}</div>
        </div>
        <button class="icon-btn-sm" id="col-panel-more-btn" type="button" aria-label="Collection options">⋯</button>
        <button class="icon-btn-sm col-panel-close-btn" id="col-panel-close-btn" type="button" title="Close collection panel" aria-label="Close collection panel">×</button>
      </div>
      <div class="col-tabs" role="tablist">
        <button class="col-tab${activeCollectionTab === "chapters" ? " active" : ""}" data-col-tab="chapters" type="button">Chapters</button>
        <button class="col-tab${activeCollectionTab === "files" ? " active" : ""}" data-col-tab="files" type="button">Files</button>
        <button class="col-tab${activeCollectionTab === "notes" ? " active" : ""}" data-col-tab="notes" type="button">Notes</button>
        <button class="col-tab${activeCollectionTab === "overview" ? " active" : ""}" data-col-tab="overview" type="button">Overview</button>
      </div>
      <div class="col-panel-body" id="col-panel-body"></div>
    `;

    panel.querySelector("#col-panel-close-btn").onclick = () => {
      ctx.getPrefs().collectionPanelHidden = true;
      ctx.savePrefs();
      renderCollectionPanel();
    };

    panel.querySelector("#col-panel-more-btn").onclick = (e) => {
      e.stopPropagation();
      const items = [
        { label: "New Blank Chapter", onClick: () => openNewChapterModal(col.id) },
        { label: "Upload PDF / Image", onClick: () => openImportFirstModal(col.id) },
        { sep: true },
        { label: "Rename / Edit Collection", onClick: () => openCollectionModal(col) },
      ];
      if (!col.isDefault) {
        items.push({ label: "Delete Collection", danger: true, onClick: () => openDeleteCollectionModal(col) });
      }
      showContextMenu(e.currentTarget, items);
    };

    panel.querySelectorAll("[data-col-tab]").forEach((btn) => {
      btn.onclick = () => {
        activeCollectionTab = btn.dataset.colTab;
        if (activeCollectionTab === "files") refreshCollectionDocs(col.id);
        renderCollectionPanel();
      };
    });

    const body = panel.querySelector("#col-panel-body");
    if (activeCollectionTab === "chapters") renderColChaptersTab(body, col, chapters);
    else if (activeCollectionTab === "files") renderColFilesTab(body, col, chapters);
    else if (activeCollectionTab === "notes") renderColNotesTab(body, col, notesInCol);
    else renderColOverviewTab(body, col, chapters, notesInCol);
  }

  function renderColChaptersTab(body, col, chapters) {
    const q = chapterFilter.trim().toLowerCase();
    const filtered = q
      ? chapters.filter((c) => (c.title || "").toLowerCase().includes(q) || (c.sourcePages || "").toLowerCase().includes(q) || (c.sourceType || "").toLowerCase().includes(q))
      : chapters;
    const activeId = ctx.getPrefs().activeChapterId;

    const statusLabel = {
      mastered: { text: "Mastered", cls: "badge-approved" },
      learning: { text: "Learning", cls: "badge-online" },
      weak: { text: "Needs review", cls: "badge-rejected" },
    };

    const itemsHtml = filtered.length
      ? filtered.map((ch) => {
          const skind = sourceIconKind(ch.sourceType);
          const isImported = skind === "pdf" || skind === "image";
          const attCount = Number(ch.attachmentCount || 0);
          const ls = ch.topicCount > 0 ? statusLabel[ch.learningStatus] : null;
          const fileMeta = attCount > 0 ? `${attCount} file${attCount === 1 ? "" : "s"}` : "No files";
          const srcMeta = ch.sourcePages && ch.sourcePages !== "Markdown" ? ch.sourcePages : (skind === "manual" ? "Manual" : skind.toUpperCase());
          return `
            <div class="uni-ch-card${ch.id === activeId ? " active" : ""}" data-uni-ch="${esc(ch.id)}">
              <button type="button" class="uni-ch-main">
                <span class="src-ico src-${skind}" title="${isImported ? "Imported document" : "Manually created chapter"}">${ICONS[skind]}</span>
                <span class="uni-ch-text">
                  <span class="uni-ch-title">${esc(ch.title)}</span>
                  <span class="uni-ch-meta">${esc(srcMeta)} · ${esc(fileMeta)} · ${ch.readMinutes || 1}m</span>
                  <span class="uni-ch-badges">
                    ${isImported ? `<span class="mini-pill pill-imported">Imported</span>` : ""}
                    ${attCount === 0 ? `<span class="mini-pill pill-muted">No files</span>` : `<span class="mini-pill pill-files" title="${attCount} attached file(s)">${ICONS.layers} ${attCount}</span>`}
                    ${ls ? `<span class="mini-pill pill-${ch.learningStatus}">${esc(ls.text)}</span>` : ""}
                    ${ch.pendingPrCount > 0 ? `<span class="mini-pill pill-amber">${ch.pendingPrCount} PR</span>` : ""}
                  </span>
                </span>
              </button>
              <button type="button" class="icon-btn-sm uni-ch-more" aria-label="Chapter options" data-ch-more="${esc(ch.id)}">⋯</button>
            </div>
          `;
        }).join("")
      : `<div class="muted small col-empty-msg">${q ? `No chapters matching "${esc(chapterFilter)}".` : "No chapters in this collection yet. Create a blank chapter or import a PDF/image."}</div>`;

    body.innerHTML = `
      <div class="col-chapters-toolbar">
        <strong class="small">Chapters (${chapters.length})</strong>
        <div class="dropdown-wrap">
          <button class="btn btn-primary btn-sm dropdown-trigger" id="col-new-ch-btn" type="button" aria-haspopup="menu" aria-expanded="false">+ New Chapter ▾</button>
          <div class="dropdown-menu dropdown-menu-right" id="col-new-ch-menu" role="menu" hidden>
            <button class="dropdown-item" type="button" role="menuitem" data-col-create="blank">
              <span class="dd-title">Blank Chapter</span>
              <span class="dd-sub">Write Markdown, attach files later</span>
            </button>
            <button class="dropdown-item" type="button" role="menuitem" data-col-create="import">
              <span class="dd-title">Upload PDF / Images</span>
              <span class="dd-sub">Extract into this collection</span>
            </button>
            <button class="dropdown-item" type="button" role="menuitem" data-col-create="smart-doc-ai">
              <span class="dd-title">Smart Doc AI</span>
              <span class="dd-sub">Handwritten / tables to PR</span>
            </button>
            <button class="dropdown-item" type="button" role="menuitem" data-col-create="link">
              <span class="dd-title">Import from Link</span>
              <span class="dd-sub">Reference or fetch PDF/image</span>
            </button>
          </div>
        </div>
      </div>
      ${chapters.length > 3 ? `<input class="input search-input col-filter-input" id="col-ch-filter" type="search" placeholder="Filter chapters..." value="${esc(chapterFilter)}" />` : ""}
      <div class="uni-ch-list">${itemsHtml}</div>
      <div class="col-legend">
        <div class="tiny" style="font-weight:700;margin-bottom:4px">Chapter Sources</div>
        <div class="legend-row"><span class="src-ico src-pdf">${ICONS.pdf}</span><span>Imported file (PDF / Image)</span></div>
        <div class="legend-row"><span class="src-ico src-manual">${ICONS.manual}</span><span>Manually created chapter</span></div>
        <div class="legend-row"><span class="src-ico src-layers">${ICONS.layers}</span><span>Has attached files</span></div>
      </div>
    `;

    const newBtn = body.querySelector("#col-new-ch-btn");
    const newMenu = body.querySelector("#col-new-ch-menu");
    newBtn.onclick = (e) => { e.stopPropagation(); toggleDropdown(newMenu, newBtn); };
    newMenu.querySelectorAll("[data-col-create]").forEach((btn) => {
      btn.onclick = () => {
        closeMenus();
        const act = btn.dataset.colCreate;
        if (act === "blank") openNewChapterModal(col.id);
        else if (act === "import") openImportFirstModal(col.id);
        else if (act === "smart-doc-ai") ctx.el("doc-ai-input")?.click();
        else if (act === "link") openLinkImportModal(null, col.id);
      };
    });

    const filterInput = body.querySelector("#col-ch-filter");
    if (filterInput) {
      filterInput.oninput = (e) => {
        chapterFilter = e.target.value;
        const pos = e.target.selectionStart;
        renderColChaptersTab(body, col, chapters);
        const restored = body.querySelector("#col-ch-filter");
        if (restored) { restored.focus(); try { restored.setSelectionRange(pos, pos); } catch {} }
      };
    }

    body.querySelectorAll("[data-uni-ch]").forEach((card) => {
      const cid = card.dataset.uniCh;
      const ch = chapters.find((item) => item.id === cid);
      if (!ch) return;
      card.querySelector(".uni-ch-main").onclick = async () => {
        if (ctx.isMobileViewport?.()) {
          ctx.getPrefs().collectionPanelHidden = true;
        }
        await ctx.selectChapter(cid, "reader");
      };
      card.querySelector("[data-ch-more]").onclick = (e) => {
        e.stopPropagation();
        showContextMenu(e.currentTarget, [
          { label: "Open Chapter", onClick: () => ctx.selectChapter(cid, "reader") },
          { label: "Edit Markdown", onClick: () => ctx.selectChapter(cid, "editor") },
          { label: "Translate Chapter...", onClick: async () => {
            await ctx.selectChapter(cid, "reader");
            const full = ctx.activeChapterFull();
            if (full && window.RecallTranslate) {
              window.RecallTranslate.openTranslateStudio({ scope: "chapter", chapter: full, useChapterId: true });
            }
          }},
          { label: "Attach Files...", onClick: async () => { await ctx.selectChapter(cid, "reader"); openLibraryPickerModal(cid); } },
          { label: "Move to Collection...", onClick: () => openMoveChapterModal(ch) },
          { sep: true },
          { label: "Archive", onClick: () => setChapterStatus(cid, "archived") },
          { label: "Move to Trash", danger: true, onClick: () => setChapterStatus(cid, "trashed") },
        ]);
      };
    });
  }

  function renderColFilesTab(body, col, chapters) {
    const chMap = new Map(chapters.map((c) => [c.id, c.title]));
    const cardsHtml = collectionDocs.length
      ? collectionDocs.map((doc) => {
          const ikind = docIconKind(doc.mimeType, doc.sourceKind);
          const linkedNames = (doc.chapterIds || []).filter((id) => chMap.has(id)).map((id) => chMap.get(id));
          return `
            <div class="col-file-card" data-doc-id="${esc(doc.id)}">
              <div class="att-card-top">
                <span class="src-ico src-${ikind}">${ICONS[ikind]}</span>
                <div class="att-card-info">
                  <div class="att-card-name" title="${esc(doc.filename)}">${esc(doc.filename)}</div>
                  <div class="muted tiny">${esc(docTypeLabel(doc))} · ${doc.attachmentCount} chapter${doc.attachmentCount === 1 ? "" : "s"}</div>
                </div>
              </div>
              ${linkedNames.length ? `<div class="muted tiny" style="margin-top:2px">In: ${esc(linkedNames.slice(0, 2).join(", "))}${linkedNames.length > 2 ? ` +${linkedNames.length - 2}` : ""}</div>` : ""}
              <div class="col-file-actions">
                <button class="btn btn-ghost btn-sm" data-file-preview="${esc(doc.id)}" type="button">Preview</button>
                ${doc.sourceKind !== "link" || doc.sha256 ? `<button class="btn btn-ghost btn-sm" data-file-extract="${esc(doc.id)}" type="button">Extract</button>` : ""}
                <button class="btn btn-ghost btn-sm" data-file-reuse="${esc(doc.id)}" type="button">Attach to...</button>
              </div>
            </div>
          `;
        }).join("")
      : `<div class="muted small col-empty-msg">No files attached in ${esc(col.title)} yet. Upload a PDF/image or attach files to any chapter.</div>`;

    body.innerHTML = `
      <div class="col-chapters-toolbar">
        <strong class="small">Files (${collectionDocs.length})</strong>
        <button class="btn btn-secondary btn-sm" id="col-files-upload-btn" type="button">+ Import</button>
      </div>
      <div class="col-files-list">${cardsHtml}</div>
    `;
    body.querySelector("#col-files-upload-btn").onclick = () => openImportFirstModal(col.id);
    body.querySelectorAll("[data-file-preview]").forEach((btn) => {
      const doc = collectionDocs.find((d) => d.id === btn.dataset.filePreview);
      if (doc) btn.onclick = () => openPreviewModal(doc);
    });
    body.querySelectorAll("[data-file-extract]").forEach((btn) => {
      const doc = collectionDocs.find((d) => d.id === btn.dataset.fileExtract);
      if (doc) btn.onclick = () => openExtractPlaceModal(doc, ctx.activeChapterMeta()?.id || null);
    });
    body.querySelectorAll("[data-file-reuse]").forEach((btn) => {
      const doc = collectionDocs.find((d) => d.id === btn.dataset.fileReuse);
      if (doc) btn.onclick = () => openAttachDocToChapterModal(doc, chapters);
    });
  }

  function renderColNotesTab(body, col, notesInCol) {
    const html = notesInCol.length
      ? [...notesInCol].reverse().map((n) => `
          <div class="saved-item">
            <div class="saved-item-row">
              <span class="badge ${n.tag === "Goal" ? "badge-goal" : n.tag === "Mistake" ? "badge-mistake" : "badge-offline"}">${esc(n.tag || "Note")}</span>
              <span class="muted tiny">${esc(n.chapterTitle || "")}</span>
            </div>
            <div class="small">${esc(n.text)}</div>
          </div>
        `).join("")
      : `<div class="muted small col-empty-msg">No notes in ${esc(col.title)} yet. Add notes from the right study panel.</div>`;
    body.innerHTML = `
      <div class="col-chapters-toolbar">
        <strong class="small">Notes (${notesInCol.length})</strong>
        <button class="btn btn-secondary btn-sm" id="col-open-notes-tab-btn" type="button">+ Add Note</button>
      </div>
      <div class="saved-list">${html}</div>
    `;
    body.querySelector("#col-open-notes-tab-btn").onclick = () => ctx.switchTab("notes");
  }

  function renderColOverviewTab(body, col, chapters, notesInCol) {
    const totalWords = chapters.reduce((acc, c) => acc + (c.wordCount || 0), 0);
    const totalPrs = chapters.reduce((acc, c) => acc + (c.pendingPrCount || 0), 0);
    const importedCount = chapters.filter((c) => c.sourceType === "pdf" || c.sourceType === "image").length;
    const manualCount = chapters.length - importedCount;

    body.innerHTML = `
      <div class="col-overview">
        <div class="ws-kpi-grid" style="grid-template-columns:repeat(2,1fr)">
          <div class="ws-kpi"><div class="ws-kpi-val">${chapters.length}</div><div class="ws-kpi-lbl">Chapters</div></div>
          <div class="ws-kpi"><div class="ws-kpi-val">${col.fileCount || 0}</div><div class="ws-kpi-lbl">Files</div></div>
          <div class="ws-kpi"><div class="ws-kpi-val">${totalWords}</div><div class="ws-kpi-lbl">Words</div></div>
          <div class="ws-kpi"><div class="ws-kpi-val">${notesInCol.length}</div><div class="ws-kpi-lbl">Notes</div></div>
        </div>
        <div class="muted tiny">${importedCount} imported · ${manualCount} manual · ${totalPrs} pending PR${totalPrs === 1 ? "" : "s"}</div>
        <div>
          <label class="field-label" for="col-overview-desc">Description</label>
          <textarea class="textarea" id="col-overview-desc" rows="3" placeholder="Add a short description for this collection...">${esc(col.description || "")}</textarea>
          <button class="btn btn-secondary btn-sm" id="col-overview-save-desc" type="button" style="margin-top:6px">Save Description</button>
        </div>
        <div style="display:flex;gap:6px;flex-wrap:wrap;padding-top:6px;border-top:1px solid var(--border)">
          <button class="btn btn-secondary btn-sm" id="col-overview-rename" type="button">Rename</button>
          ${!col.isDefault ? `<button class="btn btn-reject btn-sm" id="col-overview-delete" type="button">Delete</button>` : ""}
        </div>
      </div>
    `;
    body.querySelector("#col-overview-save-desc").onclick = async () => {
      try {
        await ctx.apiPost("/api/collections/update", { id: col.id, description: body.querySelector("#col-overview-desc").value.trim() });
        await ctx.syncBook(true);
        ctx.showToast("Collection description saved.", "success");
      } catch (err) { ctx.showToast(err.message, "error"); }
    };
    body.querySelector("#col-overview-rename").onclick = () => openCollectionModal(col);
    const delBtn = body.querySelector("#col-overview-delete");
    if (delBtn) delBtn.onclick = () => openDeleteCollectionModal(col);
  }

  // ---------------------------------------------------------------------------
  // Chapter Attached Files Section (Rendered Beneath Reader & Editor)
  // ---------------------------------------------------------------------------

  function renderChapterAttachments(ch) {
    const readerSlot = ctx.el("reader-attachments-slot");
    const editorSlot = ctx.el("editor-attachments-slot");
    const readerBadge = ctx.el("reader-files-badge");
    const editorBadge = ctx.el("editor-files-badge");
    const readerIcon = ctx.el("reader-source-icon");
    const readerSrcBadge = ctx.el("reader-source-badge");
    const editorIcon = ctx.el("editor-source-icon");
    const editorColLabel = ctx.el("editor-collection-label");

    if (!ch) {
      if (readerSlot) readerSlot.innerHTML = "";
      if (editorSlot) editorSlot.innerHTML = "";
      if (readerBadge) readerBadge.hidden = true;
      if (readerIcon) readerIcon.hidden = true;
      if (readerSrcBadge) readerSrcBadge.hidden = true;
      return;
    }

    const skind = sourceIconKind(ch.sourceType);
    const isImported = skind === "pdf" || skind === "image";
    const serverAtts = Array.isArray(ch.attachments) ? ch.attachments : [];
    const activePending = pendingUploads.filter((u) => u.chapterId === ch.id);
    const totalCount = serverAtts.length + activePending.length;
    const filesLabel = totalCount === 0 ? "No files" : `${totalCount} File${totalCount === 1 ? "" : "s"} Attached`;

    if (readerIcon) {
      readerIcon.hidden = false;
      readerIcon.className = `chapter-title-icon src-${skind}`;
      readerIcon.innerHTML = ICONS[skind];
    }
    if (readerSrcBadge) {
      readerSrcBadge.hidden = false;
      readerSrcBadge.className = `badge ${isImported ? "badge-amber" : "badge-online"}`;
      readerSrcBadge.textContent = isImported ? (skind === "image" ? "Imported Image" : "Imported PDF") : "Chapter";
    }
    if (readerBadge) {
      readerBadge.hidden = false;
      readerBadge.className = `badge ${totalCount > 0 ? "badge-offline" : "badge-offline muted"}`;
      readerBadge.textContent = filesLabel;
    }
    if (editorIcon) {
      editorIcon.className = `chapter-title-icon src-${skind}`;
      editorIcon.innerHTML = ICONS[skind];
    }
    if (editorBadge) editorBadge.textContent = filesLabel;
    if (editorColLabel) editorColLabel.textContent = ch.collectionTitle || "My Library";

    const buildHtml = (slotKey) => {
      const cards = [
        ...serverAtts.map((a) => {
          const ik = docIconKind(a.mimeType, a.sourceKind);
          const meta = docTypeLabel(a);
          const canExtract = a.mimeType === "application/pdf" || (a.mimeType || "").startsWith("image/") || a.mimeType === "text/plain" || a.mimeType === "text/markdown";
          return `
            <div class="att-card" data-att-id="${esc(a.id)}" data-doc-id="${esc(a.documentId)}">
              <div class="att-card-top">
                <span class="src-ico src-${ik}">${ICONS[ik]}</span>
                <div class="att-card-info">
                  <div class="att-card-name" title="${esc(a.filename)}">${esc(a.filename)}</div>
                  <div class="muted tiny">${esc(meta)} · <span class="att-status-ready">${esc(a.uploadStatus || "ready")}</span></div>
                </div>
                <button type="button" class="att-remove-btn" data-att-remove="${esc(a.id)}" title="Remove attachment from this chapter" aria-label="Remove attachment">×</button>
              </div>
              <div class="att-card-actions">
                <button type="button" class="att-act-btn" data-att-preview="${esc(a.documentId)}" title="Preview">${ICONS.eye}<span>Preview</span></button>
                ${canExtract ? `<button type="button" class="att-act-btn" data-att-extract="${esc(a.documentId)}" title="Extract text (never overwrites automatically)">${ICONS.spark}<span>Extract</span></button>` : ""}
                ${a.sourceKind === "link" && a.sourceUrl && !a.sha256
                  ? `<a class="att-act-btn" href="${esc(a.sourceUrl)}" target="_blank" rel="noopener noreferrer" title="Open link">${ICONS.link}<span>Open</span></a>`
                  : `<a class="att-act-btn" href="/api/documents/${encodeURIComponent(a.documentId)}/content?download=1" title="Download">${ICONS.download}<span>Download</span></a>`}
              </div>
            </div>
          `;
        }),
        ...activePending.map((p) => `
          <div class="att-card att-card-${p.status === "error" ? "error" : "uploading"}">
            <div class="att-card-top">
              <span class="src-ico src-manual">${ICONS.clip}</span>
              <div class="att-card-info">
                <div class="att-card-name">${esc(p.filename)}</div>
                <div class="muted tiny">${esc(formatBytes(p.sizeBytes))} · ${p.status === "error" ? `Failed: ${esc(p.error || "Upload error")}` : "Uploading..."}</div>
              </div>
              ${p.status === "error" ? `<button type="button" class="att-remove-btn" data-pending-dismiss="${esc(p.tempId)}">×</button>` : ""}
            </div>
          </div>
        `),
      ].join("");

      return `
        <div class="attached-files-box" data-drop-zone="${slotKey}">
          <div class="attached-files-head">
            <button type="button" class="att-collapse-btn" data-att-toggle>
              <span aria-hidden="true">${attachmentsCollapsed ? "▸" : "▾"}</span>
              <strong>Attached Files (${totalCount})</strong>
              ${totalCount === 0 ? `<span class="badge badge-offline">No files</span>` : ""}
            </button>
            <div class="dropdown-wrap">
              <button type="button" class="btn btn-primary btn-sm dropdown-trigger" data-add-files-trigger aria-haspopup="menu" aria-expanded="false">+ Add Files ▾</button>
              <div class="dropdown-menu dropdown-menu-right" data-add-files-menu role="menu" hidden>
                <button class="dropdown-item" type="button" role="menuitem" data-add-action="upload">
                  <span class="dd-title">Upload PDF / Images</span>
                  <span class="dd-sub">Attach one or more files (max 15 MB)</span>
                </button>
                <button class="dropdown-item" type="button" role="menuitem" data-add-action="library">
                  <span class="dd-title">Import from Library</span>
                  <span class="dd-sub">Reuse existing files without duplicating</span>
                </button>
                <button class="dropdown-item" type="button" role="menuitem" data-add-action="link">
                  <span class="dd-title">Import from Link</span>
                  <span class="dd-sub">Attach web link or fetch PDF/image</span>
                </button>
                <button class="dropdown-item" type="button" role="menuitem" data-add-action="camera">
                  <span class="dd-title">Scan with Camera</span>
                  <span class="dd-sub">${cameraSupported() ? "Capture photo directly" : "Use device camera picker"}</span>
                </button>
              </div>
            </div>
          </div>
          ${attachmentsCollapsed ? "" : `
            <div class="attached-files-body">
              ${cards ? `<div class="att-grid">${cards}</div>` : `<div class="att-empty">No files attached yet. Drag &amp; drop PDFs/images here or click <strong>+ Add Files</strong>. Existing Markdown content is never overwritten.</div>`}
            </div>
          `}
        </div>
      `;
    };

    const wireSlot = (slot, slotKey) => {
      if (!slot) return;
      slot.innerHTML = buildHtml(slotKey);
      const box = slot.querySelector(".attached-files-box");
      if (!box) return;

      box.querySelector("[data-att-toggle]").onclick = () => {
        attachmentsCollapsed = !attachmentsCollapsed;
        renderChapterAttachments(ch);
      };

      const trigger = box.querySelector("[data-add-files-trigger]");
      const menu = box.querySelector("[data-add-files-menu]");
      trigger.onclick = (e) => { e.stopPropagation(); toggleDropdown(menu, trigger); };
      menu.querySelectorAll("[data-add-action]").forEach((btn) => {
        btn.onclick = () => {
          closeMenus();
          const act = btn.dataset.addAction;
          if (act === "upload") triggerChapterFileUpload(ch.id);
          else if (act === "library") openLibraryPickerModal(ch.id);
          else if (act === "link") openLinkImportModal(ch.id);
          else if (act === "camera") openCameraScanModal(ch.id);
        };
      });

      // Drag and drop upload
      box.addEventListener("dragover", (e) => { e.preventDefault(); box.classList.add("drag-over"); });
      box.addEventListener("dragleave", () => box.classList.remove("drag-over"));
      box.addEventListener("drop", (e) => {
        e.preventDefault();
        box.classList.remove("drag-over");
        if (e.dataTransfer?.files?.length) uploadFilesToChapter(ch.id, Array.from(e.dataTransfer.files));
      });

      box.querySelectorAll("[data-att-remove]").forEach((btn) => {
        btn.onclick = async () => {
          const aid = btn.dataset.attRemove;
          try {
            await ctx.apiDelete(`/api/chapters/${encodeURIComponent(ch.id)}/attachments/${encodeURIComponent(aid)}`);
            await ctx.reloadActiveChapter();
            await ctx.syncBook(true);
            ctx.showToast("Attachment removed (source file kept in Library).", "success");
          } catch (err) { ctx.showToast(err.message, "error"); }
        };
      });

      box.querySelectorAll("[data-pending-dismiss]").forEach((btn) => {
        btn.onclick = () => {
          pendingUploads = pendingUploads.filter((u) => u.tempId !== btn.dataset.pendingDismiss);
          renderChapterAttachments(ch);
        };
      });

      box.querySelectorAll("[data-att-preview]").forEach((btn) => {
        const doc = serverAtts.find((a) => a.documentId === btn.dataset.attPreview);
        if (doc) btn.onclick = () => openPreviewModal({ ...doc, id: doc.documentId });
      });

      box.querySelectorAll("[data-att-extract]").forEach((btn) => {
        const doc = serverAtts.find((a) => a.documentId === btn.dataset.attExtract);
        if (doc) btn.onclick = () => openExtractPlaceModal({ ...doc, id: doc.documentId }, ch.id);
      });
    };

    wireSlot(readerSlot, "reader");
    wireSlot(editorSlot, "editor");
  }

  function triggerChapterFileUpload(chapterId) {
    const input = document.createElement("input");
    input.type = "file";
    input.multiple = true;
    input.accept = "application/pdf,image/png,image/jpeg,image/webp,image/gif,text/plain,text/markdown,.pdf,.png,.jpg,.jpeg,.webp,.gif,.txt,.md";
    input.onchange = () => {
      if (input.files?.length) uploadFilesToChapter(chapterId, Array.from(input.files));
    };
    input.click();
  }

  async function uploadFilesToChapter(chapterId, files, sourceKind = "upload") {
    let lastExtractable = null;
    for (const file of files) {
      const tempId = `up_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`;
      pendingUploads.push({ tempId, chapterId, filename: file.name, sizeBytes: file.size, status: "uploading" });
      renderChapterAttachments(ctx.activeChapterFull());
      try {
        const res = await fetch("/api/documents/upload", {
          method: "POST",
          credentials: "same-origin",
          headers: ctx.authHeaders({
            "Content-Type": file.type || "application/octet-stream",
            "X-Filename": encodeURIComponent(file.name),
            "X-Chapter-Id": encodeURIComponent(chapterId),
            "X-Source-Kind": encodeURIComponent(sourceKind),
          }),
          body: await file.arrayBuffer(),
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(data.error || "Upload failed.");
        pendingUploads = pendingUploads.filter((u) => u.tempId !== tempId);
        if (data.duplicateAttachment) {
          ctx.showToast(`"${file.name}" is already attached to this chapter.`, "");
        } else if (data.deduplicated) {
          ctx.showToast(`Attached existing Library copy of "${data.document?.filename || file.name}" (no duplicate stored).`, "success");
        } else {
          ctx.showToast(`Attached "${file.name}" without modifying chapter content.`, "success");
        }
        const mime = data.document?.mimeType || "";
        if (data.document && (mime === "application/pdf" || mime.startsWith("image/"))) {
          lastExtractable = data.document;
        }
      } catch (err) {
        const item = pendingUploads.find((u) => u.tempId === tempId);
        if (item) { item.status = "error"; item.error = err.message; }
        ctx.showToast(err.message, "error");
      }
    }
    await ctx.reloadActiveChapter();
    await ctx.syncBook(true);
    if (lastExtractable && files.length === 1) {
      const wantExtract = await ctx.confirmDialog({
        title: "File attached!",
        message: `"${lastExtractable.filename}" is attached to this chapter. Your Markdown notes were NOT changed.\n\nWould you like to extract text from it now and choose where to place it (append, insert, or save separately)?`,
        confirmText: "Extract Text...",
        cancelText: "Keep Attached Only",
      });
      if (wantExtract) openExtractPlaceModal(lastExtractable, chapterId);
    }
  }

  // ---------------------------------------------------------------------------
  // Modals: Collection CRUD, Blank Chapter, Move, Import First, Library Picker, Link, Camera, Preview, Extract
  // ---------------------------------------------------------------------------

  function openCollectionModal(existing = null) {
    const isEdit = Boolean(existing);
    const chosenColor = existing?.color || "#0f766e";
    const { overlay, dismiss } = openModal({
      title: isEdit ? "Edit Collection" : "New Collection",
      subtitle: isEdit ? "Update collection name, description, or color." : "Group related chapters and attached files together.",
      bodyHtml: `
        <form id="col-modal-form" class="lib-form">
          <div>
            <label class="field-label" for="col-title-inp">Collection Name</label>
            <input class="input" id="col-title-inp" type="text" required maxlength="120" placeholder="e.g. Research Methodology" value="${esc(existing?.title || "")}" />
          </div>
          <div>
            <label class="field-label" for="col-desc-inp">Description <span class="muted">(optional)</span></label>
            <textarea class="textarea" id="col-desc-inp" rows="2" maxlength="500" placeholder="Topics, syllabus, or exam goals...">${esc(existing?.description || "")}</textarea>
          </div>
          <div>
            <label class="field-label">Color</label>
            <div class="color-swatches">
              ${COLORS.map((c) => `<button type="button" class="color-swatch${c === chosenColor ? " active" : ""}" data-color="${c}" style="background:${c}" aria-label="${c}"></button>`).join("")}
            </div>
          </div>
          <div id="col-modal-err" class="auth-error" hidden></div>
        </form>
      `,
      footerHtml: `
        <button class="btn btn-secondary btn-sm" id="col-modal-cancel" type="button">Cancel</button>
        <button class="btn btn-primary btn-sm" id="col-modal-save" type="button">${isEdit ? "Save Changes" : "Create Collection"}</button>
      `,
    });
    let selectedColor = chosenColor;
    overlay.querySelectorAll("[data-color]").forEach((btn) => {
      btn.onclick = () => {
        selectedColor = btn.dataset.color;
        overlay.querySelectorAll("[data-color]").forEach((b) => b.classList.toggle("active", b === btn));
      };
    });
    overlay.querySelector("#col-modal-cancel").onclick = dismiss;
    const submit = async () => {
      const title = overlay.querySelector("#col-title-inp").value.trim();
      const description = overlay.querySelector("#col-desc-inp").value.trim();
      const err = overlay.querySelector("#col-modal-err");
      if (!title) { err.textContent = "Collection name is required."; err.hidden = false; return; }
      try {
        if (isEdit) {
          await ctx.apiPost("/api/collections/update", { id: existing.id, title, description, color: selectedColor });
          ctx.showToast(`Renamed collection to "${title}".`, "success");
        } else {
          const created = await ctx.apiPost("/api/collections", { title, description, color: selectedColor });
          ctx.getPrefs().activeCollectionId = created.id;
          ctx.savePrefs();
          ctx.showToast(`Created collection "${created.title}".`, "success");
        }
        dismiss();
        await ctx.syncBook(true);
      } catch (e) { err.textContent = e.message; err.hidden = false; }
    };
    overlay.querySelector("#col-modal-save").onclick = submit;
    overlay.querySelector("#col-modal-form").onsubmit = (e) => { e.preventDefault(); submit(); };
    setTimeout(() => overlay.querySelector("#col-title-inp")?.focus(), 0);
  }

  function openDeleteCollectionModal(col) {
    const others = collections().filter((c) => c.id !== col.id);
    const chCount = col.chapterCount ?? (col.chapters || []).length;
    const { overlay, dismiss } = openModal({
      title: `Delete "${col.title}"?`,
      subtitle: chCount > 0 ? `This collection contains ${chCount} active chapter(s).` : "This collection is empty.",
      bodyHtml: chCount > 0 ? `
        <div class="lib-form">
          <label class="radio-row"><input type="radio" name="col-del-mode" value="move" checked /> Move chapters safely to:</label>
          <select class="select" id="col-del-target" style="width:100%">
            ${others.map((o) => `<option value="${esc(o.id)}">${esc(o.title)}</option>`).join("")}
          </select>
          <label class="radio-row"><input type="radio" name="col-del-mode" value="trash" /> Move chapters to Trash (recoverable)</label>
        </div>
      ` : `<p class="muted small">No chapters will be deleted.</p>`,
      footerHtml: `
        <button class="btn btn-secondary btn-sm" id="col-del-cancel" type="button">Cancel</button>
        <button class="btn btn-danger btn-sm" id="col-del-confirm" type="button">Delete Collection</button>
      `,
    });
    overlay.querySelector("#col-del-cancel").onclick = dismiss;
    overlay.querySelector("#col-del-confirm").onclick = async () => {
      const mode = overlay.querySelector('input[name="col-del-mode"]:checked')?.value || "move";
      const targetId = overlay.querySelector("#col-del-target")?.value || ctx.getBook().defaultCollectionId;
      try {
        await ctx.apiPost("/api/collections/delete", { id: col.id, chapter_action: mode, target_collection_id: targetId });
        if (ctx.getPrefs().activeCollectionId === col.id) {
          ctx.getPrefs().activeCollectionId = targetId || ctx.getBook().defaultCollectionId;
          ctx.savePrefs();
        }
        dismiss();
        await ctx.syncBook(true);
        ctx.showToast(`Deleted collection "${col.title}".`, "success");
      } catch (err) { ctx.showToast(err.message, "error"); }
    };
  }

  function openNewChapterModal(defaultColId = null) {
    const cols = collections();
    const target = defaultColId || activeCollection()?.id || ctx.getBook().defaultCollectionId;
    const { overlay, dismiss } = openModal({
      title: "New Blank Chapter",
      subtitle: "Create First workflow — write Markdown now, attach PDFs/images/links anytime.",
      bodyHtml: `
        <form id="new-ch-form" class="lib-form">
          <div>
            <label class="field-label" for="nc-title">Chapter Title</label>
            <input class="input" id="nc-title" type="text" required maxlength="200" placeholder="e.g. Types of Research" />
          </div>
          <div>
            <label class="field-label" for="nc-col">Collection</label>
            <select class="select" id="nc-col" style="width:100%">
              ${cols.map((c) => `<option value="${esc(c.id)}"${c.id === target ? " selected" : ""}>${esc(c.title)}</option>`).join("")}
              <option value="__new__">+ Create new collection...</option>
            </select>
          </div>
          <div id="nc-new-col-wrap" hidden>
            <label class="field-label" for="nc-new-col">New Collection Name</label>
            <input class="input" id="nc-new-col" type="text" maxlength="120" placeholder="e.g. Operating Systems" />
          </div>
          <div id="nc-err" class="auth-error" hidden></div>
        </form>
      `,
      footerHtml: `
        <button class="btn btn-secondary btn-sm" id="nc-cancel" type="button">Cancel</button>
        <button class="btn btn-primary btn-sm" id="nc-create" type="button">Create &amp; Edit</button>
      `,
    });
    const colSel = overlay.querySelector("#nc-col");
    colSel.onchange = () => { overlay.querySelector("#nc-new-col-wrap").hidden = colSel.value !== "__new__"; };
    overlay.querySelector("#nc-cancel").onclick = dismiss;
    const submit = async () => {
      const title = overlay.querySelector("#nc-title").value.trim() || "Untitled Chapter";
      const err = overlay.querySelector("#nc-err");
      const payload = { title, content: `## ${title}\n\n`, source_type: "manual", source_pages: "Manual" };
      if (colSel.value === "__new__") {
        const newName = overlay.querySelector("#nc-new-col").value.trim();
        if (!newName) { err.textContent = "Enter a name for the new collection."; err.hidden = false; return; }
        payload.new_collection_title = newName;
      } else {
        payload.collection_id = colSel.value;
      }
      try {
        const created = await ctx.apiPost("/api/chapters", payload);
        ctx.getPrefs().activeChapterId = created.id;
        ctx.getPrefs().activeCollectionId = created.collectionId;
        ctx.savePrefs();
        dismiss();
        await ctx.syncBook(true);
        await ctx.selectChapter(created.id, "editor");
        ctx.showToast(`Created "${created.title}". Attach files anytime below the editor.`, "success");
      } catch (e) { err.textContent = e.message; err.hidden = false; }
    };
    overlay.querySelector("#nc-create").onclick = submit;
    overlay.querySelector("#new-ch-form").onsubmit = (e) => { e.preventDefault(); submit(); };
    setTimeout(() => overlay.querySelector("#nc-title")?.focus(), 0);
  }

  function openMoveChapterModal(ch) {
    const cols = collections();
    const { overlay, dismiss } = openModal({
      title: "Move Chapter",
      subtitle: `Move "${ch.title}" to another collection.`,
      bodyHtml: `
        <div>
          <label class="field-label" for="move-col-sel">Destination Collection</label>
          <select class="select" id="move-col-sel" style="width:100%">
            ${cols.map((c) => `<option value="${esc(c.id)}"${c.id === ch.collectionId ? " selected" : ""}>${esc(c.title)}</option>`).join("")}
          </select>
        </div>
      `,
      footerHtml: `
        <button class="btn btn-secondary btn-sm" id="move-cancel" type="button">Cancel</button>
        <button class="btn btn-primary btn-sm" id="move-ok" type="button">Move Chapter</button>
      `,
    });
    overlay.querySelector("#move-cancel").onclick = dismiss;
    overlay.querySelector("#move-ok").onclick = async () => {
      const targetId = overlay.querySelector("#move-col-sel").value;
      try {
        await ctx.apiPost("/api/chapters/move", { chapter_id: ch.id, collection_id: targetId });
        ctx.getPrefs().activeCollectionId = targetId;
        ctx.savePrefs();
        dismiss();
        await ctx.reloadActiveChapter();
        await ctx.syncBook(true);
        ctx.showToast(`Moved "${ch.title}".`, "success");
      } catch (err) { ctx.showToast(err.message, "error"); }
    };
  }

  function openImportFirstModal(defaultColId = null) {
    const cols = collections();
    const target = defaultColId || activeCollection()?.id || ctx.getBook().defaultCollectionId;
    const { overlay, dismiss } = openModal({
      title: "Import PDF / Images",
      subtitle: "Import First workflow — extract into chapters and organize inside a collection.",
      wide: true,
      bodyHtml: `
        <form id="imp-form" class="lib-form">
          <div>
            <label class="field-label" for="imp-file">Select PDF or Image (max 15 MB)</label>
            <input class="input" id="imp-file" type="file" accept="application/pdf,image/png,image/jpeg,image/webp,.pdf,.png,.jpg,.jpeg,.webp" required />
            <div class="muted tiny" id="imp-file-meta" hidden style="margin-top:4px"></div>
          </div>
          <div class="extract-grid">
            <div>
              <label class="field-label" for="imp-col">Target Collection</label>
              <select class="select" id="imp-col" style="width:100%">
                ${cols.map((c) => `<option value="${esc(c.id)}"${c.id === target ? " selected" : ""}>${esc(c.title)}</option>`).join("")}
                <option value="__new__">+ Create new collection...</option>
              </select>
            </div>
            <div>
              <label class="field-label" for="imp-engine">Extraction Engine</label>
              <select class="select" id="imp-engine" style="width:100%">
                <option value="standard" selected>Standard PDF / Auto Vision OCR</option>
                <option value="doc-ai">Smart Doc AI (Handwritten / Tables → PR)</option>
                <option value="vision">Vision Markdown (gemma4 → PR)</option>
              </select>
            </div>
          </div>
          <div id="imp-new-col-wrap" hidden>
            <label class="field-label" for="imp-new-col">New Collection Name</label>
            <input class="input" id="imp-new-col" type="text" maxlength="120" placeholder="e.g. Angular" />
          </div>
          <div class="extract-grid">
            <label class="muted small" style="display:flex;align-items:center;gap:6px">
              <input id="imp-attach-source" type="checkbox" checked />
              Attach original file to generated chapter(s)
            </label>
            <div id="imp-mode-wrap">
              <select class="select select-sm" id="imp-mode" style="width:100%">
                <option value="direct" selected>Create chapter(s) directly</option>
                <option value="review">Queue as Pull Request for review</option>
              </select>
            </div>
          </div>
          <div id="imp-err" class="auth-error" hidden></div>
        </form>
      `,
      footerHtml: `
        <button class="btn btn-secondary btn-sm" id="imp-cancel" type="button">Cancel</button>
        <button class="btn btn-primary btn-sm" id="imp-submit" type="button">Import &amp; Organize</button>
      `,
    });
    const colSel = overlay.querySelector("#imp-col");
    const engSel = overlay.querySelector("#imp-engine");
    colSel.onchange = () => { overlay.querySelector("#imp-new-col-wrap").hidden = colSel.value !== "__new__"; };
    engSel.onchange = () => { overlay.querySelector("#imp-mode-wrap").hidden = engSel.value !== "standard"; };
    overlay.querySelector("#imp-file").onchange = (e) => {
      const f = e.target.files?.[0];
      const meta = overlay.querySelector("#imp-file-meta");
      if (!f) { meta.hidden = true; return; }
      meta.textContent = `${f.name} · ${formatBytes(f.size)}`;
      meta.hidden = false;
    };
    overlay.querySelector("#imp-cancel").onclick = dismiss;
    const submitBtn = overlay.querySelector("#imp-submit");
    const run = async () => {
      const err = overlay.querySelector("#imp-err");
      err.hidden = true;
      const file = overlay.querySelector("#imp-file").files?.[0];
      if (!file) { err.textContent = "Please choose a PDF or image file."; err.hidden = false; return; }
      const colChoice = colSel.value;
      let newColTitle = "";
      if (colChoice === "__new__") {
        newColTitle = overlay.querySelector("#imp-new-col").value.trim();
        if (!newColTitle) { err.textContent = "Enter a name for the new collection."; err.hidden = false; return; }
      }
      const engine = engSel.value;
      const attachSource = overlay.querySelector("#imp-attach-source").checked;
      submitBtn.disabled = true;
      submitBtn.textContent = "Importing...";
      try {
        const headers = ctx.authHeaders({
          "Content-Type": file.type || "application/octet-stream",
          "X-Filename": encodeURIComponent(file.name),
          "X-Language": encodeURIComponent(ctx.getPrefs().language || "en-IN"),
          "X-Attach-Source": attachSource ? "1" : "0",
        });
        if (newColTitle) headers["X-New-Collection-Title"] = encodeURIComponent(newColTitle);
        else if (colChoice) headers["X-Collection-Id"] = encodeURIComponent(colChoice);

        let url = "/api/pdf/parse";
        if (engine === "standard") {
          headers["X-Mode"] = overlay.querySelector("#imp-mode").value;
          headers["X-Pages-Per-Chapter"] = "3";
        } else if (engine === "doc-ai") {
          url = "/api/ai/doc-ai/parse";
          headers["X-Doc-Type"] = "mixed";
        } else {
          url = "/api/ai/doc-ai/extract";
          headers["X-Extract-Mode"] = "vision";
        }
        const res = await fetch(url, { method: "POST", credentials: "same-origin", headers, body: await file.arrayBuffer() });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(data.error || "Import failed.");

        dismiss();
        await ctx.syncBook(true);
        if (data.chapters?.length) {
          ctx.getPrefs().activeCollectionId = data.chapters[0].collectionId || colChoice;
          ctx.savePrefs();
          await ctx.selectChapter(data.chapters[0].id, "reader");
          ctx.showToast(`Imported ${data.chapter_count} chapter(s) into your Library.`, "success");
        } else if (data.proposals?.length) {
          ctx.openProposal(data.proposals[0].id);
          ctx.showToast(`Queued ${data.proposal_count} chapter PR(s) for review.`, "success");
        }
      } catch (e) {
        err.textContent = e.message;
        err.hidden = false;
      } finally {
        submitBtn.disabled = false;
        submitBtn.textContent = "Import & Organize";
      }
    };
    submitBtn.onclick = run;
    overlay.querySelector("#imp-form").onsubmit = (e) => { e.preventDefault(); run(); };
  }

  async function openLibraryPickerModal(chapterId) {
    const { overlay, dismiss } = openModal({
      title: "Import from Library",
      subtitle: "Reuse existing files across chapters without duplicating physical storage.",
      wide: true,
      bodyHtml: `
        <div class="lib-form">
          <input class="input search-input" id="lp-search" type="search" placeholder="Search library files..." />
          <div id="lp-list" class="lp-list"><div class="muted small">Loading Library files...</div></div>
        </div>
      `,
      footerHtml: `
        <span class="muted tiny" id="lp-sel-count" style="margin-right:auto">0 selected</span>
        <button class="btn btn-secondary btn-sm" id="lp-cancel" type="button">Cancel</button>
        <button class="btn btn-primary btn-sm" id="lp-attach" type="button" disabled>Attach Selected</button>
      `,
    });
    const selected = new Set();
    let filterText = "";
    const listEl = overlay.querySelector("#lp-list");
    const countEl = overlay.querySelector("#lp-sel-count");
    const attachBtn = overlay.querySelector("#lp-attach");

    const renderList = () => {
      const q = filterText.trim().toLowerCase();
      const visible = q ? libraryDocs.filter((d) => (d.filename || "").toLowerCase().includes(q) || (d.sourceUrl || "").toLowerCase().includes(q)) : libraryDocs;
      if (!visible.length) {
        listEl.innerHTML = `<div class="muted small" style="padding:12px">No files in your Library yet. Upload a PDF or image first.</div>`;
        return;
      }
      listEl.innerHTML = visible.map((d) => {
        const already = (d.chapterIds || []).includes(chapterId);
        const ik = docIconKind(d.mimeType, d.sourceKind);
        return `
          <label class="lp-row${already ? " disabled" : ""}">
            <input type="checkbox" value="${esc(d.id)}" ${already ? "disabled checked" : (selected.has(d.id) ? "checked" : "")} />
            <span class="src-ico src-${ik}">${ICONS[ik]}</span>
            <span class="att-card-info">
              <span class="att-card-name">${esc(d.filename)}</span>
              <span class="muted tiny">${esc(docTypeLabel(d))} · Used in ${d.attachmentCount} chapter${d.attachmentCount === 1 ? "" : "s"}</span>
            </span>
            ${already ? `<span class="badge badge-offline">Already attached</span>` : ""}
          </label>
        `;
      }).join("");
      listEl.querySelectorAll('input[type="checkbox"]:not(:disabled)').forEach((cb) => {
        cb.onchange = () => {
          if (cb.checked) selected.add(cb.value); else selected.delete(cb.value);
          countEl.textContent = `${selected.size} selected`;
          attachBtn.disabled = selected.size === 0;
        };
      });
    };

    overlay.querySelector("#lp-cancel").onclick = dismiss;
    overlay.querySelector("#lp-search").oninput = (e) => { filterText = e.target.value; renderList(); };
    attachBtn.onclick = async () => {
      if (!selected.size) return;
      attachBtn.disabled = true;
      try {
        const res = await ctx.apiPost(`/api/chapters/${encodeURIComponent(chapterId)}/attachments`, { document_ids: Array.from(selected) });
        dismiss();
        await ctx.reloadActiveChapter();
        await ctx.syncBook(true);
        ctx.showToast(`Attached ${res.attachedCount} file(s)${res.duplicateCount ? ` (${res.duplicateCount} skipped as duplicate)` : ""}.`, "success");
      } catch (err) { ctx.showToast(err.message, "error"); attachBtn.disabled = false; }
    };

    try {
      const data = await ctx.apiGet("/api/documents");
      libraryDocs = data.documents || [];
    } catch { libraryDocs = []; }
    renderList();
  }

  function openAttachDocToChapterModal(doc, colChapters) {
    const all = ctx.getAllChapters();
    const list = all.length ? all : colChapters;
    const { overlay, dismiss } = openModal({
      title: "Attach File to Chapter",
      subtitle: `Reuse "${doc.filename}" without duplicating storage.`,
      bodyHtml: `
        <div>
          <label class="field-label" for="atc-sel">Choose Chapter</label>
          <select class="select" id="atc-sel" style="width:100%">
            ${list.map((c) => `<option value="${esc(c.id)}">${esc(c.collectionTitle || "My Library")} / ${esc(c.title)}</option>`).join("")}
          </select>
        </div>
      `,
      footerHtml: `
        <button class="btn btn-secondary btn-sm" id="atc-cancel" type="button">Cancel</button>
        <button class="btn btn-primary btn-sm" id="atc-ok" type="button">Attach</button>
      `,
    });
    overlay.querySelector("#atc-cancel").onclick = dismiss;
    overlay.querySelector("#atc-ok").onclick = async () => {
      const cid = overlay.querySelector("#atc-sel").value;
      try {
        const res = await ctx.apiPost(`/api/chapters/${encodeURIComponent(cid)}/attachments`, { document_id: doc.id });
        dismiss();
        await ctx.reloadActiveChapter();
        await ctx.syncBook(true);
        ctx.showToast(res.duplicateCount ? "Already attached to that chapter." : "File attached.", res.duplicateCount ? "" : "success");
      } catch (err) { ctx.showToast(err.message, "error"); }
    };
  }

  function openLinkImportModal(chapterId = null, colId = null) {
    const { overlay, dismiss } = openModal({
      title: "Import from Link",
      subtitle: chapterId ? "Attach a web link or public PDF/image to this chapter." : "Save a link into your Library.",
      bodyHtml: `
        <form id="lnk-form" class="lib-form">
          <div>
            <label class="field-label" for="lnk-url">URL (https:// or http://)</label>
            <input class="input" id="lnk-url" type="url" required placeholder="https://example.com/notes.pdf" />
          </div>
          <div>
            <label class="field-label" for="lnk-title">Display Title <span class="muted">(optional)</span></label>
            <input class="input" id="lnk-title" type="text" maxlength="180" placeholder="Auto-detected from URL" />
          </div>
          <label class="muted small" style="display:flex;align-items:center;gap:6px">
            <input id="lnk-fetch" type="checkbox" checked />
            If URL points to a public PDF/image, fetch &amp; store a copy offline
          </label>
          <div id="lnk-err" class="auth-error" hidden></div>
        </form>
      `,
      footerHtml: `
        <button class="btn btn-secondary btn-sm" id="lnk-cancel" type="button">Cancel</button>
        <button class="btn btn-primary btn-sm" id="lnk-ok" type="button">${chapterId ? "Attach Link" : "Save Link"}</button>
      `,
    });
    overlay.querySelector("#lnk-cancel").onclick = dismiss;
    const okBtn = overlay.querySelector("#lnk-ok");
    const submit = async () => {
      const url = overlay.querySelector("#lnk-url").value.trim();
      const title = overlay.querySelector("#lnk-title").value.trim();
      const shouldFetch = overlay.querySelector("#lnk-fetch").checked;
      const err = overlay.querySelector("#lnk-err");
      err.hidden = true;
      if (!url) { err.textContent = "URL is required."; err.hidden = false; return; }
      okBtn.disabled = true;
      try {
        const res = await ctx.apiPost("/api/documents/link", { url, title, fetch: shouldFetch, chapter_id: chapterId || undefined });
        dismiss();
        await ctx.reloadActiveChapter();
        await ctx.syncBook(true);
        ctx.showToast(res.fetched ? "Fetched and attached file from link." : (res.duplicateAttachment ? "Link already attached." : "Saved link to Library."), "success");
      } catch (e) { err.textContent = e.message; err.hidden = false; okBtn.disabled = false; }
    };
    okBtn.onclick = submit;
    overlay.querySelector("#lnk-form").onsubmit = (e) => { e.preventDefault(); submit(); };
    setTimeout(() => overlay.querySelector("#lnk-url")?.focus(), 0);
  }

  async function openCameraScanModal(chapterId) {
    if (!cameraSupported()) {
      const input = document.createElement("input");
      input.type = "file";
      input.accept = "image/*";
      input.capture = "environment";
      input.onchange = () => { if (input.files?.length) uploadFilesToChapter(chapterId, [input.files[0]], "camera"); };
      input.click();
      return;
    }
    const { overlay, dismiss } = openModal({
      title: "Scan with Camera",
      subtitle: "Capture notes, diagrams, or question papers directly as an attachment.",
      wide: true,
      bodyHtml: `
        <div class="camera-stage">
          <video id="cam-video" autoplay playsinline muted class="camera-video"></video>
          <div id="cam-err" class="auth-error" hidden></div>
        </div>
      `,
      footerHtml: `
        <button class="btn btn-secondary btn-sm" id="cam-fallback" type="button">Choose Photo</button>
        <button class="btn btn-secondary btn-sm" id="cam-cancel" type="button">Cancel</button>
        <button class="btn btn-primary btn-sm" id="cam-snap" type="button" disabled>Capture &amp; Attach</button>
      `,
    });
    const video = overlay.querySelector("#cam-video");
    const snapBtn = overlay.querySelector("#cam-snap");
    const errBox = overlay.querySelector("#cam-err");
    overlay.querySelector("#cam-cancel").onclick = dismiss;
    overlay.querySelector("#cam-fallback").onclick = () => {
      dismiss();
      const input = document.createElement("input");
      input.type = "file";
      input.accept = "image/*";
      input.capture = "environment";
      input.onchange = () => { if (input.files?.length) uploadFilesToChapter(chapterId, [input.files[0]], "camera"); };
      input.click();
    };
    try {
      cameraStream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment" } });
      video.srcObject = cameraStream;
      snapBtn.disabled = false;
    } catch {
      errBox.textContent = "Camera access unavailable or denied. Use 'Choose Photo' instead.";
      errBox.hidden = false;
    }
    snapBtn.onclick = async () => {
      const canvas = document.createElement("canvas");
      canvas.width = video.videoWidth || 1280;
      canvas.height = video.videoHeight || 720;
      canvas.getContext("2d").drawImage(video, 0, 0, canvas.width, canvas.height);
      const blob = await new Promise((res) => canvas.toBlob(res, "image/png"));
      if (!blob) return;
      const file = new File([blob], `scan-${Date.now()}.png`, { type: "image/png" });
      dismiss();
      await uploadFilesToChapter(chapterId, [file], "camera");
    };
  }

  function openPreviewModal(doc) {
    const isLinkOnly = doc.sourceKind === "link" && (!doc.mimeType || doc.mimeType === "text/uri-list");
    const src = `/api/documents/${encodeURIComponent(doc.id)}/content`;
    let bodyHtml = "";
    if (isLinkOnly) {
      bodyHtml = `
        <div class="empty-state-card">
          <div class="small"><strong>External Link:</strong></div>
          <a href="${esc(doc.sourceUrl)}" target="_blank" rel="noopener noreferrer" style="word-break:break-all;color:var(--accent)">${esc(doc.sourceUrl)}</a>
        </div>
      `;
    } else if (doc.mimeType === "application/pdf") {
      bodyHtml = `<iframe class="preview-iframe" src="${src}" title="${esc(doc.filename)}"></iframe>`;
    } else if ((doc.mimeType || "").startsWith("image/")) {
      bodyHtml = `<div class="preview-img-wrap"><img class="preview-img" src="${src}" alt="${esc(doc.filename)}" /></div>`;
    } else {
      bodyHtml = `<pre class="preview-text" id="preview-text-body">Loading preview...</pre>`;
    }

    const { overlay, dismiss } = openModal({
      title: doc.filename,
      subtitle: docTypeLabel(doc),
      wide: true,
      bodyHtml,
      footerHtml: `
        ${!isLinkOnly ? `<a class="btn btn-secondary btn-sm" href="${src}?download=1">Download</a>` : `<a class="btn btn-secondary btn-sm" href="${esc(doc.sourceUrl)}" target="_blank" rel="noopener noreferrer">Open Link</a>`}
        ${!isLinkOnly ? `<button class="btn btn-primary btn-sm" id="prev-extract-btn" type="button">Extract Text...</button>` : ""}
        <button class="btn btn-ghost btn-sm" id="prev-close-btn" type="button">Close</button>
      `,
    });
    overlay.querySelector("#prev-close-btn").onclick = dismiss;
    const extBtn = overlay.querySelector("#prev-extract-btn");
    if (extBtn) extBtn.onclick = () => { dismiss(); openExtractPlaceModal(doc, ctx.activeChapterMeta()?.id || null); };
    const preEl = overlay.querySelector("#preview-text-body");
    if (preEl) {
      fetch(src, { credentials: "same-origin" }).then((r) => r.text()).then((t) => { preEl.textContent = t; }).catch(() => { preEl.textContent = "Could not load text preview."; });
    }
  }

  async function openExtractPlaceModal(doc, targetChapterId = null) {
    const ch = ctx.activeChapterFull();
    const inEditor = ctx.getActiveView() === "editor" && ch && ch.id === targetChapterId;
    const { overlay, dismiss } = openModal({
      title: `Extract & Place: ${doc.filename}`,
      subtitle: "Review extracted content before choosing where to save it. Nothing is overwritten automatically.",
      wide: true,
      bodyHtml: `
        <div class="lib-form" id="ep-body">
          <div class="muted small">Extracting text from ${esc(doc.filename)}...</div>
        </div>
      `,
      footerHtml: `<button class="btn btn-ghost btn-sm" id="ep-close" type="button">Keep Attached Only</button>`,
    });
    overlay.querySelector("#ep-close").onclick = dismiss;
    const bodyEl = overlay.querySelector("#ep-body");
    const footerEl = overlay.querySelector(".lib-modal-footer");
    try {
      const data = await ctx.apiPost(`/api/documents/${encodeURIComponent(doc.id)}/extract`, { language: ctx.getPrefs().language || "en-IN" });
      const mdText = data.markdown || "";
      bodyEl.innerHTML = `
        <div class="muted tiny">Engine: ${esc(data.engine || "pdf")} · ${data.chapter_count || 1} section(s) extracted.</div>
        <textarea class="textarea editor-textarea" id="ep-md-out" rows="10">${esc(mdText)}</textarea>
        <div id="ep-err" class="auth-error" hidden></div>
      `;
      const targetCh = ch && targetChapterId === ch.id ? ch : null;
      footerEl.innerHTML = `
        <button class="btn btn-ghost btn-sm" id="ep-keep" type="button">Keep Attached Only</button>
        <button class="btn btn-secondary btn-sm" id="ep-translate" type="button">Translate...</button>
        <button class="btn btn-secondary btn-sm" id="ep-sep" type="button">Save as Separate Chapter</button>
        ${inEditor ? `<button class="btn btn-secondary btn-sm" id="ep-insert" type="button">Insert at Cursor</button>` : ""}
        ${targetCh ? `<button class="btn btn-primary btn-sm" id="ep-append" type="button">Append to Chapter</button>` : ""}
      `;
      footerEl.querySelector("#ep-keep").onclick = dismiss;
      const trBtn = footerEl.querySelector("#ep-translate");
      if (trBtn) {
        trBtn.onclick = () => {
          const currentMd = bodyEl.querySelector("#ep-md-out")?.value || "";
          if (!currentMd.trim()) return;
          if (window.RecallTranslate) {
            window.RecallTranslate.openTranslateStudio({
              scope: "document",
              title: doc.filename || "Extracted Document",
              content: currentMd,
              applyLabel: "Use in Extracted Text",
              onApply: (translatedMd, meta) => {
                const out = bodyEl.querySelector("#ep-md-out");
                if (out) out.value = translatedMd;
                ctx.showToast(`Applied ${meta.targetLabel} translation. Choose where to save it.`, "success");
              }
            });
          }
        };
      }
      const errBox = bodyEl.querySelector("#ep-err");

      const appendBtn = footerEl.querySelector("#ep-append");
      if (appendBtn && targetCh) {
        appendBtn.onclick = async () => {
          const picked = bodyEl.querySelector("#ep-md-out").value.trim();
          if (!picked) return;
          const nextContent = `${(targetCh.content || "").trimEnd()}\n\n---\n\n### Extracted from ${doc.filename}\n\n${picked}\n`;
          try {
            const updated = await ctx.apiPost("/api/chapters/update", { id: targetCh.id, title: targetCh.title, content: nextContent, base_sha256: targetCh.base_sha256 });
            ctx.setChapterCached(updated);
            dismiss();
            await ctx.syncBook(true);
            if (ctx.el("edit-content-input") && ctx.getActiveView() === "editor") ctx.el("edit-content-input").value = updated.content;
            ctx.showToast("Appended extracted text to chapter.", "success");
          } catch (e) { errBox.textContent = e.message; errBox.hidden = false; }
        };
      }

      const insertBtn = footerEl.querySelector("#ep-insert");
      if (insertBtn) {
        insertBtn.onclick = () => {
          const picked = bodyEl.querySelector("#ep-md-out").value;
          const area = ctx.el("edit-content-input");
          if (area) {
            const start = area.selectionStart ?? area.value.length;
            const end = area.selectionEnd ?? area.value.length;
            area.value = area.value.slice(0, start) + picked + area.value.slice(end);
            area.focus();
          }
          dismiss();
          ctx.showToast("Inserted at cursor. Click Save Chapter when ready.", "success");
        };
      }

      footerEl.querySelector("#ep-sep").onclick = async () => {
        const picked = bodyEl.querySelector("#ep-md-out").value.trim();
        if (!picked) return;
        const colId = targetCh?.collectionId || activeCollection()?.id || ctx.getBook().defaultCollectionId;
        const cleanTitle = (doc.filename || "Extracted Chapter").replace(/\.[^.]+$/, "");
        try {
          const created = await ctx.apiPost("/api/chapters", {
            title: cleanTitle,
            content: picked,
            collection_id: colId,
            source_type: (doc.mimeType || "").startsWith("image/") ? "image" : "pdf",
            source_pages: doc.pageCount ? `PDF · ${doc.pageCount}p` : doc.filename,
          });
          await ctx.apiPost(`/api/chapters/${encodeURIComponent(created.id)}/attachments`, { document_id: doc.id });
          dismiss();
          await ctx.syncBook(true);
          await ctx.selectChapter(created.id, "reader");
          ctx.showToast(`Saved separate chapter "${created.title}" with source file linked.`, "success");
        } catch (e) { errBox.textContent = e.message; errBox.hidden = false; }
      };
    } catch (e) {
      bodyEl.innerHTML = `<div class="ws-alert error">${esc(e.message)}</div>`;
    }
  }

  // ---------------------------------------------------------------------------
  // Lifecycle Views: Archive, Trash, Progress, Pull Requests
  // ---------------------------------------------------------------------------

  async function setChapterStatus(chapterId, status) {
    try {
      await ctx.apiPost("/api/chapters/status", { chapter_id: chapterId, status });
      await ctx.syncBook(true);
      const label = status === "archived" ? "Moved to Archive." : status === "trashed" ? "Moved to Trash." : "Restored to Library.";
      ctx.showToast(label, "success");
    } catch (err) { ctx.showToast(err.message, "error"); }
  }

  function renderArchiveView() {
    const box = ctx.el("archive-content");
    if (!box) return;
    const items = ctx.getBook().archivedChapters || [];
    box.innerHTML = `
      <div class="ws-section-head">
        <div>
          <div class="ws-eyebrow">Library</div>
          <h1 class="ws-title">Archive</h1>
        </div>
        <span class="badge badge-offline">${items.length} archived</span>
      </div>
      ${items.length ? `<div class="dash-grid">${items.map((ch) => `
        <div class="ws-card">
          <div class="saved-item-row">
            <span class="src-ico src-${sourceIconKind(ch.sourceType)}">${ICONS[sourceIconKind(ch.sourceType)]}</span>
            <span class="muted tiny" style="margin-right:auto;margin-left:6px">${esc(ch.collectionTitle || "My Library")}</span>
            <span class="badge badge-offline">Archived</span>
          </div>
          <h3 class="dash-ch-title">${esc(ch.title)}</h3>
          <div class="muted tiny">${ch.attachmentCount || 0} file(s) · ${ch.wordCount || 0} words · ${esc(relativeTime(ch.archivedAt || ch.updatedAt))}</div>
          <div class="empty-actions" style="margin-top:4px">
            <button class="btn btn-primary btn-sm" data-arch-restore="${esc(ch.id)}" type="button">Restore</button>
            <button class="btn btn-ghost btn-sm danger-text" data-arch-trash="${esc(ch.id)}" type="button">Trash</button>
          </div>
        </div>
      `).join("")}</div>` : `<div class="empty-state-card"><p class="muted">No archived chapters. Archive finished chapters from any chapter menu to keep your active collections focused.</p></div>`}
    `;
    box.querySelectorAll("[data-arch-restore]").forEach((b) => { b.onclick = () => setChapterStatus(b.dataset.archRestore, "active"); });
    box.querySelectorAll("[data-arch-trash]").forEach((b) => { b.onclick = () => setChapterStatus(b.dataset.archTrash, "trashed"); });
  }

  function renderTrashView() {
    const box = ctx.el("trash-content");
    if (!box) return;
    const items = ctx.getBook().trashedChapters || [];
    box.innerHTML = `
      <div class="ws-section-head">
        <div>
          <div class="ws-eyebrow">Library</div>
          <h1 class="ws-title">Trash</h1>
        </div>
        ${items.length ? `<button class="btn btn-danger btn-sm" id="empty-trash-btn" type="button">Empty Trash (${items.length})</button>` : `<span class="badge badge-offline">Empty</span>`}
      </div>
      ${items.length ? `<div class="dash-grid">${items.map((ch) => `
        <div class="ws-card">
          <div class="saved-item-row">
            <span class="src-ico src-${sourceIconKind(ch.sourceType)}">${ICONS[sourceIconKind(ch.sourceType)]}</span>
            <span class="muted tiny" style="margin-right:auto;margin-left:6px">${esc(ch.collectionTitle || "My Library")}</span>
            <span class="badge badge-rejected">Trashed</span>
          </div>
          <h3 class="dash-ch-title">${esc(ch.title)}</h3>
          <div class="muted tiny">${ch.attachmentCount || 0} file(s) · ${esc(relativeTime(ch.trashedAt || ch.updatedAt))}</div>
          <div class="empty-actions" style="margin-top:4px">
            <button class="btn btn-primary btn-sm" data-tr-restore="${esc(ch.id)}" type="button">Restore</button>
            <button class="btn btn-danger btn-sm" data-tr-del="${esc(ch.id)}" type="button">Delete Permanently</button>
          </div>
        </div>
      `).join("")}</div>` : `<div class="empty-state-card"><p class="muted">Trash is empty.</p></div>`}
    `;
    const emptyBtn = box.querySelector("#empty-trash-btn");
    if (emptyBtn) {
      emptyBtn.onclick = async () => {
        const ok = await ctx.confirmDialog({
          title: "Empty Trash?",
          message: `Permanently delete ${items.length} chapter(s)? Source files stored in your Library are preserved unless deleted separately.`,
          confirmText: "Empty Trash",
          danger: true,
        });
        if (!ok) return;
        try {
          await ctx.apiPost("/api/chapters/empty-trash", {});
          await ctx.syncBook(true);
          ctx.showToast("Trash emptied.", "success");
        } catch (err) { ctx.showToast(err.message, "error"); }
      };
    }
    box.querySelectorAll("[data-tr-restore]").forEach((b) => { b.onclick = () => setChapterStatus(b.dataset.trRestore, "active"); });
    box.querySelectorAll("[data-tr-del]").forEach((b) => {
      b.onclick = async () => {
        const ok = await ctx.confirmDialog({
          title: "Delete chapter permanently?",
          message: "This chapter and its topics/flashcards will be permanently removed.",
          confirmText: "Delete Permanently",
          danger: true,
        });
        if (!ok) return;
        try {
          await ctx.apiPost("/api/chapters/delete", { id: b.dataset.trDel, permanent: true });
          await ctx.syncBook(true);
          ctx.showToast("Chapter permanently deleted.", "success");
        } catch (err) { ctx.showToast(err.message, "error"); }
      };
    });
  }

  async function renderProgressView() {
    const box = ctx.el("progress-content");
    if (!box) return;
    let d = null;
    try { d = await ctx.apiGet("/api/learning/dashboard"); } catch {}
    const pct = Math.round(d?.overallProgressPct || 0);
    const acc = d?.quizAccuracyPct != null ? `${Math.round(d.quizAccuracyPct)}%` : "—";
    const cols = collections();
    box.innerHTML = `
      <div class="ws-hero">
        <div>
          <div class="ws-eyebrow">Progress &amp; Insights</div>
          <h1 class="ws-title">Your mastery across all collections</h1>
          <div class="progress-track progress-lg" style="margin:12px 0"><div class="progress-fill" style="width:${pct}%"></div></div>
          <div class="muted small">${d?.masteredTopicCount || 0} of ${d?.topicCount || 0} topics mastered · ${d?.weakTopicCount || 0} need review</div>
        </div>
        <div class="ws-kpi-grid">
          <div class="ws-kpi"><div class="ws-kpi-val">${pct}%</div><div class="ws-kpi-lbl">Overall Mastery</div></div>
          <div class="ws-kpi"><div class="ws-kpi-val">${acc}</div><div class="ws-kpi-lbl">Quiz Accuracy</div></div>
          <div class="ws-kpi"><div class="ws-kpi-val">${d?.dueCardsCount || 0}</div><div class="ws-kpi-lbl">Cards Due</div></div>
          <div class="ws-kpi"><div class="ws-kpi-val">${cols.length}</div><div class="ws-kpi-lbl">Collections</div></div>
        </div>
      </div>
      <div class="ws-section-head"><h2>Collection Summary</h2></div>
      <div class="dash-grid">
        ${cols.map((c) => `
          <div class="ws-card">
            <div class="saved-item-row">
              <strong style="display:flex;align-items:center;gap:8px"><span class="collection-dot" style="background:${esc(c.color || "#0f766e")}"></span>${esc(c.title)}</strong>
              <span class="badge badge-offline">${c.chapterCount || 0} ch · ${c.fileCount || 0} files</span>
            </div>
            <div class="muted tiny">${c.wordCount || 0} words · ${c.archivedCount || 0} archived</div>
          </div>
        `).join("")}
      </div>
      ${(d?.chapters || []).length ? `
        <div class="ws-section-head"><h2>Chapter Progress</h2></div>
        <div class="dash-grid">
          ${d.chapters.map((ch) => `
            <div class="ws-card">
              <div class="saved-item-row">
                <div>
                  <div class="muted tiny">${esc(ch.collectionTitle || ch.sectionTitle || "My Library")}</div>
                  <strong class="small">${esc(ch.title)}</strong>
                </div>
                <strong class="dash-pct">${Math.round(ch.progressPct || 0)}%</strong>
              </div>
              <div class="progress-track"><div class="progress-fill" style="width:${Math.min(100, Math.round(ch.progressPct || 0))}%"></div></div>
              <div class="muted tiny">${ch.topicCount} topics · ${ch.weakTopics} weak · ${ch.dueCards} due</div>
            </div>
          `).join("")}
        </div>
      ` : ""}
    `;
  }

  function renderPrsView() {
    const box = ctx.el("prs-content");
    if (!box) return;
    const all = ctx.getBook().proposals || [];
    const pendingCnt = all.filter((p) => p.status === "pending").length;
    const shown = prFilter === "all" ? all : all.filter((p) => p.status === prFilter);
    box.innerHTML = `
      <div class="ws-section-head">
        <div>
          <div class="ws-eyebrow">Review Queue</div>
          <h1 class="ws-title">Pull Requests</h1>
        </div>
        <span class="badge badge-amber">${pendingCnt} pending</span>
      </div>
      <div class="filter-row">
        ${["all", "pending", "approved", "rejected"].map((f) => `<button class="filter-btn${prFilter === f ? " active" : ""}" data-pr-f="${f}" type="button">${f.charAt(0).toUpperCase() + f.slice(1)}</button>`).join("")}
      </div>
      ${shown.length ? `<div class="saved-list">${shown.map((pr) => {
        const bcls = pr.status === "approved" ? "badge-approved" : (pr.status === "rejected" || pr.status === "reverted") ? "badge-rejected" : "badge-amber";
        return `
          <button type="button" class="saved-item pr-list-card" data-open-pr="${esc(pr.id)}">
            <div class="saved-item-row">
              <strong>${esc(pr.summary)}</strong>
              <span class="badge ${bcls}">${esc(pr.status)}</span>
            </div>
            <div class="muted tiny">+${pr.diff?.additions || 0} / -${pr.diff?.deletions || 0} · ${esc(pr.kind || "edit")} · ${esc(pr.source || "pr")} · ${esc(relativeTime(pr.createdAt))}</div>
          </button>
        `;
      }).join("")}</div>` : `<div class="empty-state-card"><p class="muted">No pull requests match this filter.</p></div>`}
    `;
    box.querySelectorAll("[data-pr-f]").forEach((b) => { b.onclick = () => { prFilter = b.dataset.prF; renderPrsView(); }; });
    box.querySelectorAll("[data-open-pr]").forEach((b) => { b.onclick = () => ctx.openProposal(b.dataset.openPr); });
  }

  function renderAll() {
    renderSidebarCollections();
    renderCollectionPanel();
    const view = ctx.getActiveView();
    if (view === "archive") renderArchiveView();
    else if (view === "trash") renderTrashView();
    else if (view === "prs") renderPrsView();
    else if (view === "reader" || view === "editor") renderChapterAttachments(ctx.activeChapterFull());
  }

  function init(appCtx) {
    ctx = appCtx;

    // Close dropdowns/context menus on outside pointerdown/click, and close floating collection panel on outside click (<=1180px)
    document.addEventListener("pointerdown", (e) => {
      const target = e.target;
      const inCtx = Boolean(target?.closest?.(".ctx-menu"));
      const inDrop = Boolean(target?.closest?.(".dropdown-wrap"));
      const onAnchor = Boolean(openMenuAnchor && openMenuAnchor.contains(target));
      if ((openMenuEl || openDropdownEl) && !inCtx && !inDrop && !onAnchor) {
        closeMenus();
        justClosedMenu = true;
      }
    });
    document.addEventListener("pointerup", () => {
      if (justClosedMenu) setTimeout(() => { justClosedMenu = false; }, 0);
    });
    document.addEventListener("pointercancel", () => {
      justClosedMenu = false;
    });
    document.addEventListener("click", (e) => {
      const target = e.target;
      if (!target?.closest?.(".dropdown-wrap") && !target?.closest?.(".ctx-menu") && !(openMenuAnchor && openMenuAnchor.contains(target))) {
        closeMenus();
      }
      if (justClosedMenu) {
        justClosedMenu = false;
        return;
      }
      if (
        !ctx.getPrefs().collectionPanelHidden &&
        window.matchMedia("(max-width: 1180px)").matches &&
        !target?.closest?.("#collection-panel") &&
        !target?.closest?.("#toggle-collection-panel-btn") &&
        !target?.closest?.("#sidebar") &&
        !target?.closest?.("#study-panel") &&
        !target?.closest?.("#menu-toggle") &&
        !target?.closest?.("#mobile-study-toggle") &&
        !target?.closest?.(".ctx-menu") &&
        !target?.closest?.(".dropdown-wrap") &&
        !target?.closest?.(".auth-overlay")
      ) {
        ctx.getPrefs().collectionPanelHidden = true;
        ctx.savePrefs();
        renderCollectionPanel();
      }
    });
    document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeMenus(); });

    // Sidebar + Create / Import dropdown
    const createBtn = ctx.el("create-import-btn");
    const createMenu = ctx.el("create-import-menu");
    if (createBtn && createMenu) {
      createBtn.onclick = (e) => { e.stopPropagation(); toggleDropdown(createMenu, createBtn); };
      createMenu.querySelectorAll("[data-create-action]").forEach((btn) => {
        btn.onclick = () => {
          closeMenus();
          const act = btn.dataset.createAction;
          if (act === "blank-chapter") openNewChapterModal();
          else if (act === "new-collection") openCollectionModal();
          else if (act === "import-file") openImportFirstModal();
          else if (act === "smart-doc-ai") ctx.el("doc-ai-input")?.click();
          else if (act === "extract-modal") ctx.el("doc-ai-extract-btn")?.click();
          else if (act === "import-link") openLinkImportModal();
        };
      });
    }

    if (ctx.el("add-collection-btn")) {
      ctx.el("add-collection-btn").onclick = () => openCollectionModal();
    }

    if (ctx.el("toggle-collection-panel-btn")) {
      ctx.el("toggle-collection-panel-btn").onclick = () => {
        const nextHidden = !ctx.getPrefs().collectionPanelHidden;
        if (!nextHidden && ctx.isMobileViewport?.()) {
          ctx.closeMobileDrawers?.();
        } else if (!nextHidden && window.matchMedia("(max-width: 1180px)").matches) {
          ctx.collapseRightPanel?.();
        }
        ctx.getPrefs().collectionPanelHidden = nextHidden;
        ctx.savePrefs();
        renderCollectionPanel();
      };
    }

    // Sidebar navigation buttons
    document.querySelectorAll("[data-sidebar-nav]").forEach((btn) => {
      btn.onclick = async () => {
        const target = btn.dataset.sidebarNav;
        ctx.el("sidebar")?.classList.remove("open");
        ctx.el("study-panel")?.classList.remove("open");
        if (target === "library") {
          if (window.matchMedia("(max-width: 1180px)").matches && !ctx.isMobileViewport?.()) {
            ctx.collapseRightPanel?.();
          }
          ctx.getPrefs().collectionPanelHidden = false;
          ctx.savePrefs();
          ctx.setView("reader");
          ctx.renderAll();
        } else if (target === "progress") {
          ctx.setView("progress");
          await renderProgressView();
        } else if (target === "archive") {
          ctx.setView("archive");
          renderArchiveView();
        } else if (target === "trash") {
          ctx.setView("trash");
          renderTrashView();
        } else if (target === "prs") {
          ctx.setView("prs");
          renderPrsView();
        } else {
          ctx.setView(target);
          if (window.RecallLearning?.onViewActivated) await window.RecallLearning.onViewActivated(target);
        }
        updateSidebarNavActive();
      };
    });

    if (ctx.el("move-chapter-btn")) {
      ctx.el("move-chapter-btn").onclick = () => {
        const ch = ctx.activeChapterFull();
        if (ch) openMoveChapterModal(ch);
      };
    }
    if (ctx.el("archive-chapter-btn")) {
      ctx.el("archive-chapter-btn").onclick = () => {
        const ch = ctx.activeChapterMeta();
        if (ch) setChapterStatus(ch.id, "archived");
      };
    }

    const editArea = ctx.el("edit-content-input");
    if (editArea) {
      editArea.addEventListener("input", () => {
        const words = (editArea.value.match(/\S+/g) || []).length;
        const stats = ctx.el("editor-word-stats");
        if (stats) stats.textContent = `Words: ${words} · Characters: ${editArea.value.length}`;
      });
    }
  }

  function updateSidebarNavActive() {
    const view = ctx.getActiveView();
    document.querySelectorAll("[data-sidebar-nav]").forEach((btn) => {
      const target = btn.dataset.sidebarNav;
      const active =
        target === view ||
        (target === "library" && (view === "reader" || view === "editor" || view === "library")) ||
        (target === "prs" && view === "pr");
      btn.classList.toggle("active", active);
    });
  }

  function reset() {
    collectionDocs = [];
    libraryDocs = [];
    pendingUploads = [];
    activeCollectionTab = "chapters";
    chapterFilter = "";
    closeMenus();
    stopCamera();
  }

  return {
    init,
    reset,
    closeMenus,
    renderAll,
    renderSidebarCollections,
    renderCollectionPanel,
    renderChapterAttachments,
    renderArchiveView,
    renderTrashView,
    renderProgressView,
    renderPrsView,
    updateSidebarNavActive,
    openCollectionModal,
    openNewChapterModal,
    openImportFirstModal,
    openMoveChapterModal,
    openLibraryPickerModal,
    openLinkImportModal,
    openPreviewModal,
    setChapterStatus,
    activeCollection,
    findCollectionById,
    sourceIconKind,
    refreshCollectionDocs,
  };
})();
