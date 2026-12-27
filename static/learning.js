window.RecallLearning = (() => {
  let ctx = null;
  let dashboard = null;
  let chapterWs = null;
  let activeChapterWsId = null;
  let selectedTopicId = null;
  let activeLearnTab = "simple";
  let fcFilter = "due";
  let fcScope = "chapter";
  let fcTopicFilter = "";
  let fcIndex = 0;
  let fcFlipped = false;
  let fcShowHint = false;
  let allFlashcards = [];
  let activeAssessment = null;
  let activeAttempt = null;
  let asmtAnswers = {};
  let examTimerHandle = null;
  let examRemainingSec = 0;
  let editingTopicId = null;

  const STATUS_META = {
    mastered: { label: "Mastered", cls: "badge-approved" },
    learning: { label: "Learning", cls: "badge-online" },
    weak: { label: "Weak", cls: "badge-rejected" },
    not_started: { label: "Not started", cls: "badge-offline" },
  };

  function statusBadge(status) {
    const m = STATUS_META[status] || STATUS_META.not_started;
    return `<span class="badge ${m.cls}">${ctx.escapeHtml(m.label)}</span>`;
  }

  function reset() {
    dashboard = null;
    chapterWs = null;
    activeChapterWsId = null;
    selectedTopicId = null;
    allFlashcards = [];
    activeAssessment = null;
    activeAttempt = null;
    asmtAnswers = {};
    fcIndex = 0;
    fcFlipped = false;
    fcShowHint = false;
    stopExamTimer();
    updateSidebarSnapshot();
  }

  function stopExamTimer() {
    if (examTimerHandle) {
      clearInterval(examTimerHandle);
      examTimerHandle = null;
    }
  }

  function formatDuration(sec) {
    const s = Math.max(0, Math.floor(sec));
    const mm = String(Math.floor(s / 60)).padStart(2, "0");
    const ss = String(s % 60).padStart(2, "0");
    return `${mm}:${ss}`;
  }

  function updateSidebarSnapshot() {
    if (!ctx) return;
    const { el } = ctx;
    const pct = dashboard ? Math.round(dashboard.overallProgressPct || 0) : 0;
    const due = dashboard ? (dashboard.dueCardsCount || 0) : 0;
    const acc = dashboard && dashboard.quizAccuracyPct != null ? `${Math.round(dashboard.quizAccuracyPct)}%` : "—";
    const weak = dashboard ? (dashboard.weakTopicCount || 0) : 0;

    if (el("sidebar-progress-badge")) el("sidebar-progress-badge").textContent = `${pct}%`;
    if (el("snap-progress-label")) el("snap-progress-label").textContent = `${pct}%`;
    if (el("snap-progress-bar")) el("snap-progress-bar").style.width = `${Math.min(100, Math.max(0, pct))}%`;
    if (el("snap-due-cards")) el("snap-due-cards").textContent = String(due);
    if (el("snap-quiz-acc")) el("snap-quiz-acc").textContent = acc;
    if (el("snap-weak-topics")) el("snap-weak-topics").textContent = String(weak);

    const navBadge = el("nav-due-badge");
    if (navBadge) {
      navBadge.hidden = due <= 0;
      navBadge.textContent = String(due);
    }
    const sbDue = el("sidebar-due-badge");
    if (sbDue) {
      sbDue.hidden = due <= 0;
      sbDue.textContent = String(due);
    }
  }

  async function refreshDashboard() {
    if (!ctx) return;
    try {
      dashboard = await ctx.apiGet("/api/learning/dashboard");
      updateSidebarSnapshot();
    } catch {
      // Keep prior cached dashboard silently when offline
    }
    if (ctx.getActiveView() === "dashboard") renderDashboard();
  }

  async function refreshChapterWorkspace(chapterId = null, { force = false } = {}) {
    if (!ctx) return;
    const meta = chapterId ? { id: chapterId } : ctx.activeChapterMeta();
    if (!meta?.id) {
      chapterWs = null;
      activeChapterWsId = null;
      selectedTopicId = null;
      renderActiveLearningView();
      return;
    }
    if (!force && chapterWs && activeChapterWsId === meta.id) {
      renderActiveLearningView();
      return;
    }
    try {
      chapterWs = await ctx.apiGet(`/api/learning/chapter/${encodeURIComponent(meta.id)}`);
      activeChapterWsId = meta.id;
      const topics = chapterWs.topics || [];
      if (!topics.some((t) => t.id === selectedTopicId)) {
        selectedTopicId = topics[0]?.id || null;
      }
    } catch {
      if (activeChapterWsId !== meta.id) chapterWs = null;
    }
    renderActiveLearningView();
  }

  async function refreshFlashcards() {
    if (!ctx) return;
    try {
      const params = new URLSearchParams();
      if (fcScope === "chapter") {
        const meta = ctx.activeChapterMeta();
        if (meta?.id) params.set("chapter_id", meta.id);
      }
      if (fcTopicFilter) params.set("topic_id", fcTopicFilter);
      const data = await ctx.apiGet(`/api/learning/flashcards?${params.toString()}`);
      allFlashcards = data.cards || [];
    } catch {}
    if (ctx.getActiveView() === "flashcards") renderFlashcards();
  }

  function renderActiveLearningView() {
    const view = ctx?.getActiveView();
    if (view === "dashboard") renderDashboard();
    else if (view === "learn") renderLearn();
    else if (view === "practice") renderPractice();
    else if (view === "flashcards") renderFlashcards();
    else if (view === "revise") renderRevise();
  }

  async function onViewActivated(view) {
    if (view === "dashboard") {
      await refreshDashboard();
      renderDashboard();
    } else if (view === "learn") {
      await refreshChapterWorkspace(null, { force: true });
    } else if (view === "practice") {
      await refreshChapterWorkspace(null, { force: true });
      renderPractice();
    } else if (view === "flashcards") {
      await refreshChapterWorkspace(null, { force: false });
      await refreshFlashcards();
      renderFlashcards();
    } else if (view === "revise") {
      await refreshChapterWorkspace(null, { force: true });
      renderRevise();
    }
  }

  function onChapterChanged(chapterId) {
    if (activeChapterWsId !== chapterId) {
      chapterWs = null;
      activeChapterWsId = null;
      selectedTopicId = null;
      fcTopicFilter = "";
      fcIndex = 0;
      fcFlipped = false;
      fcShowHint = false;
    }
    const view = ctx?.getActiveView();
    if (["learn", "practice", "flashcards", "revise"].includes(view)) {
      onViewActivated(view);
    }
  }

  // -------------------------------------------------------------------------
  // 1) DASHBOARD VIEW ("My Learning")
  // -------------------------------------------------------------------------

  function renderDashboard() {
    const box = ctx.el("dashboard-content");
    if (!box) return;
    const esc = ctx.escapeHtml;
    const chapters = ctx.getAllChapters();

    if (!chapters.length) {
      box.innerHTML = `
        <div class="ws-hero">
          <div>
            <div class="ws-eyebrow">Recall · AI Learning Workspace</div>
            <h1 class="ws-title">Turn your notes into mastery</h1>
            <p class="muted">Upload a PDF, question paper, or scanned image. Recall extracts topics &amp; marks, verifies math in Python, builds exam-ready guides, schedules SM-2 flashcards, and runs mock exams.</p>
            <div class="empty-actions" style="margin-top:14px">
              <button class="btn btn-primary" id="dash-upload-btn" type="button">Upload PDF / Image</button>
              <button class="btn btn-secondary" id="dash-new-btn" type="button">+ New Chapter</button>
            </div>
          </div>
        </div>
      `;
      ctx.el("dash-upload-btn").onclick = () => ctx.el("pdf-input").click();
      ctx.el("dash-new-btn").onclick = () => ctx.el("new-chapter-btn").click();
      return;
    }

    const d = dashboard || {
      overallProgressPct: 0, topicCount: 0, masteredTopicCount: 0, weakTopicCount: 0,
      dueCardsCount: 0, totalCards: 0, quizAccuracyPct: null, chapters: [], weakTopics: [],
      revisionSchedule: [], duplicateQuestions: [], recentAssessments: [],
    };
    const pct = Math.round(d.overallProgressPct || 0);
    const accLabel = d.quizAccuracyPct != null ? `${Math.round(d.quizAccuracyPct)}%` : "—";

    const chCards = (d.chapters && d.chapters.length ? d.chapters : chapters.map((c) => ({
      chapterId: c.id, title: c.title, sectionTitle: c.sectionTitle, sourcePages: c.sourcePages,
      topicCount: 0, masteredTopics: 0, weakTopics: 0, dueCards: 0, progressPct: 0, topics: [],
    }))).map((ch) => {
      const topicRows = (ch.topics || []).slice(0, 5).map((t) => `
        <div class="dash-topic-row">
          <span class="dash-topic-title">${t.code ? `<strong>${esc(t.code)}</strong> · ` : ""}${esc(t.topicLabel || t.title)}</span>
          ${statusBadge(t.masteryStatus)}
        </div>
      `).join("");
      return `
        <div class="ws-card dash-chapter-card">
          <div class="saved-item-row">
            <div>
              <div class="muted tiny">${esc(ch.sectionTitle || "General")} · ${esc(ch.sourcePages || "Markdown")}</div>
              <h3 class="dash-ch-title">${esc(ch.title)}</h3>
            </div>
            <strong class="dash-pct">${Math.round(ch.progressPct || 0)}%</strong>
          </div>
          <div class="progress-track"><div class="progress-fill" style="width:${Math.min(100, Math.round(ch.progressPct || 0))}%"></div></div>
          <div class="muted tiny">
            ${ch.topicCount} topics · ${ch.masteredTopics} mastered · ${ch.weakTopics} weak · ${ch.dueCards} cards due
          </div>
          ${topicRows ? `<div class="dash-topic-list">${topicRows}</div>` : `<div class="muted tiny" style="font-style:italic">Open Learn mode to extract topics &amp; exam questions.</div>`}
          <div class="empty-actions" style="margin-top:6px">
            <button class="btn btn-primary btn-sm" data-dash-open-learn="${esc(ch.chapterId)}" type="button">Learn</button>
            <button class="btn btn-secondary btn-sm" data-dash-open-read="${esc(ch.chapterId)}" type="button">Read</button>
            <button class="btn btn-ghost btn-sm" data-dash-open-cards="${esc(ch.chapterId)}" type="button">Flashcards</button>
          </div>
        </div>
      `;
    }).join("");

    const weakHtml = (d.weakTopics || []).length
      ? (d.weakTopics || []).slice(0, 6).map((wt) => `
          <div class="dash-topic-row">
            <div style="min-width:0">
              <div class="small"><strong>${esc(wt.code ? wt.code + " · " : "")}${esc(wt.topicLabel || wt.title)}</strong></div>
              <div class="muted tiny">${esc(wt.chapterTitle)} · Mastery ${Math.round(wt.masteryScore)}%</div>
            </div>
            <button class="btn btn-secondary btn-sm" data-dash-jump-topic="${esc(wt.chapterId)}::${esc(wt.id)}" type="button">Review</button>
          </div>
        `).join("")
      : `<div class="muted small">No weak topics flagged yet. Take a quiz or review flashcards to measure mastery.</div>`;

    const schedHtml = (d.revisionSchedule || []).length
      ? d.revisionSchedule.map((s) => `
          <div class="saved-item-row">
            <span class="small">${esc(s.label)}</span>
            <span class="badge ${s.label === "Today" ? "badge-amber" : "badge-offline"}">${s.count} card${s.count === 1 ? "" : "s"}</span>
          </div>
        `).join("")
      : `<div class="muted small">No flashcards scheduled yet. Generate cards from any topic.</div>`;

    const dupHtml = (d.duplicateQuestions || []).length
      ? `<div class="ws-alert warning">
          <strong>Duplicate questions detected across papers (${d.duplicateQuestions.length}):</strong>
          <ul class="ws-list">
            ${d.duplicateQuestions.slice(0, 4).map((dup) => `
              <li>${Math.round(dup.similarity * 100)}% match: <em>${esc(dup.first.code || "")} ${esc(dup.first.title.slice(0, 70))}</em> (${esc(dup.first.chapterTitle)}) ↔ <em>${esc(dup.second.code || "")} ${esc(dup.second.title.slice(0, 70))}</em> (${esc(dup.second.chapterTitle)})</li>
            `).join("")}
          </ul>
        </div>`
      : "";

    const recentHtml = (d.recentAssessments || []).length
      ? d.recentAssessments.map((a) => `
          <div class="saved-item-row">
            <div>
              <div class="small"><strong>${esc(a.title)}</strong></div>
              <div class="muted tiny">${esc(a.mode)} · ${esc(a.difficulty)} · ${a.totalMarks} marks</div>
            </div>
            <div style="display:flex;align-items:center;gap:6px">
              ${a.lastScore ? `<span class="badge badge-approved">${esc(a.lastScore)}</span>` : `<span class="badge badge-offline">New</span>`}
              <button class="btn btn-secondary btn-sm" data-dash-open-asmt="${esc(a.id)}::${esc(a.chapterId)}" type="button">Open</button>
            </div>
          </div>
        `).join("")
      : `<div class="muted small">No mock exams or quizzes yet.</div>`;

    box.innerHTML = `
      <div class="ws-hero">
        <div class="ws-hero-main">
          <div class="ws-eyebrow">My Learning · Active Workspace</div>
          <h1 class="ws-title">Measure mastery, not just reading</h1>
          <p class="muted small">Mastery updates automatically from quiz answers, Python-verified numericals, rubric-graded responses, and SM-2 flashcard retention.</p>
          <div class="progress-track progress-lg" style="margin-top:10px"><div class="progress-fill" style="width:${Math.min(100, pct)}%"></div></div>
          <div class="empty-actions" style="margin-top:12px">
            <button class="btn btn-primary btn-sm" id="dash-practice-weak-btn" type="button">Practice Weak Topics</button>
            <button class="btn btn-secondary btn-sm" id="dash-review-due-btn" type="button">Review Due Cards (${d.dueCardsCount || 0})</button>
            <button class="btn btn-ghost btn-sm" id="dash-upload-btn" type="button">Upload PDF / Image</button>
          </div>
        </div>
        <div class="ws-kpi-grid">
          <div class="ws-kpi"><div class="ws-kpi-val">${pct}%</div><div class="ws-kpi-lbl">Overall Mastery</div></div>
          <div class="ws-kpi"><div class="ws-kpi-val">${d.dueCardsCount || 0}</div><div class="ws-kpi-lbl">Cards to Review</div></div>
          <div class="ws-kpi"><div class="ws-kpi-val">${accLabel}</div><div class="ws-kpi-lbl">Quiz Accuracy</div></div>
          <div class="ws-kpi"><div class="ws-kpi-val">${d.weakTopicCount || 0}</div><div class="ws-kpi-lbl">Weak Topics</div></div>
        </div>
      </div>

      ${dupHtml}

      <div class="ws-section-head">
        <h2>Your Chapters &amp; Topics</h2>
        <span class="muted small">${d.masteredTopicCount || 0} / ${d.topicCount || 0} topics mastered</span>
      </div>
      <div class="dash-grid">${chCards}</div>

      <div class="dash-lower-grid">
        <div class="ws-card">
          <div class="panel-card-head"><h3>Weak Topics</h3><span class="badge badge-rejected">${d.weakTopicCount || 0}</span></div>
          <div class="saved-list">${weakHtml}</div>
        </div>
        <div class="ws-card">
          <div class="panel-card-head"><h3>Revision Schedule (SM-2)</h3><span class="badge badge-online">${d.totalCards || 0} total</span></div>
          <div class="saved-list">${schedHtml}</div>
        </div>
        <div class="ws-card">
          <div class="panel-card-head"><h3>Recent Mock Exams &amp; Quizzes</h3></div>
          <div class="saved-list">${recentHtml}</div>
        </div>
      </div>
    `;

    ctx.el("dash-upload-btn").onclick = () => ctx.el("pdf-input").click();
    ctx.el("dash-review-due-btn").onclick = () => {
      fcScope = "all";
      fcFilter = "due";
      fcTopicFilter = "";
      ctx.setView("flashcards");
      onViewActivated("flashcards");
    };
    ctx.el("dash-practice-weak-btn").onclick = () => {
      ctx.setView("practice");
      onViewActivated("practice");
      const modeSel = ctx.el("asmt-mode-select");
      if (modeSel) modeSel.value = "weak_topics";
    };
    box.querySelectorAll("[data-dash-open-learn]").forEach((btn) => {
      btn.onclick = async () => {
        await ctx.selectChapter(btn.dataset.dashOpenLearn, "learn");
      };
    });
    box.querySelectorAll("[data-dash-open-read]").forEach((btn) => {
      btn.onclick = async () => {
        await ctx.selectChapter(btn.dataset.dashOpenRead, "reader");
      };
    });
    box.querySelectorAll("[data-dash-open-cards]").forEach((btn) => {
      btn.onclick = async () => {
        fcScope = "chapter";
        fcFilter = "due";
        fcTopicFilter = "";
        await ctx.selectChapter(btn.dataset.dashOpenCards, "flashcards");
      };
    });
    box.querySelectorAll("[data-dash-jump-topic]").forEach((btn) => {
      btn.onclick = async () => {
        const [cid, tid] = btn.dataset.dashJumpTopic.split("::");
        selectedTopicId = tid;
        await ctx.selectChapter(cid, "learn");
      };
    });
    box.querySelectorAll("[data-dash-open-asmt]").forEach((btn) => {
      btn.onclick = async () => {
        const [aid, cid] = btn.dataset.dashOpenAsmt.split("::");
        try {
          activeAssessment = await ctx.apiGet(`/api/learning/assessments/${encodeURIComponent(aid)}`);
          activeAttempt = activeAssessment.attempts?.slice(-1)[0] || null;
          asmtAnswers = {};
          if (cid) await ctx.selectChapter(cid, "practice");
          else { ctx.setView("practice"); renderPractice(); }
        } catch (err) { ctx.showToast(err.message, "error"); }
      };
    });
  }

  // -------------------------------------------------------------------------
  // 2) LEARN VIEW (Structured Topics, Validation Warnings, Learning Packs)
  // -------------------------------------------------------------------------

  function renderLearn() {
    const box = ctx.el("learn-content");
    if (!box) return;
    const esc = ctx.escapeHtml;
    const ch = ctx.activeChapterMeta();
    if (!ch) {
      box.innerHTML = `<div class="empty-state-card"><p>Select or upload a chapter first to extract topics, exam questions, and learning guides.</p></div>`;
      return;
    }

    const ws = chapterWs || { topics: [], materials: [], validation: { warnings: [], datasets: [], tables_count: 0, formulas_count: 0 }, duplicateQuestions: [] };
    const topics = ws.topics || [];
    const warnings = ws.validation?.warnings || [];
    const materialsByTopic = new Map();
    for (const m of ws.materials || []) materialsByTopic.set(m.topicId, m);
    const hasPending = topics.some((t) => t.status === "pending_review");

    const warnBanner = warnings.length
      ? `<div class="ws-alert error">
          <strong>Document Validation Alert (${warnings.length})</strong>
          <ul class="ws-list">
            ${warnings.map((w) => `<li><strong>[${esc((w.severity || "warning").toUpperCase())}]</strong> ${esc(w.message)}</li>`).join("")}
          </ul>
          ${(ws.validation?.datasets || []).length ? `<button class="btn btn-secondary btn-sm" id="learn-verify-dataset-btn" type="button" style="margin-top:6px">Inspect Dataset in Python Verifier</button>` : ""}
        </div>`
      : "";

    const dupBanner = (ws.duplicateQuestions || []).length
      ? `<div class="ws-alert warning">
          <strong>Cross-paper duplicate detected:</strong> ${ws.duplicateQuestions.map((d) => `${esc(d.first.code || "")} ↔ ${esc(d.second.code || "")} (${Math.round(d.similarity * 100)}%)`).join(" · ")}
        </div>`
      : "";

    const selected = topics.find((t) => t.id === selectedTopicId) || topics[0] || null;
    if (selected) selectedTopicId = selected.id;

    const topicListHtml = topics.length
      ? topics.map((t) => `
          <div class="topic-card ${t.id === selectedTopicId ? "active" : ""}" data-select-topic="${esc(t.id)}">
            <div class="saved-item-row">
              <div class="topic-code-row">
                ${t.code ? `<span class="badge badge-online">${esc(t.code)}</span>` : ""}
                ${t.marks ? `<span class="badge badge-amber">${t.marks} marks</span>` : ""}
                ${t.status === "pending_review" ? `<span class="badge badge-offline">review</span>` : ""}
              </div>
              ${statusBadge(t.masteryStatus)}
            </div>
            <div class="topic-card-title">${esc(t.title)}</div>
            <div class="saved-item-row muted tiny">
              <span>${esc(t.topicLabel || t.kind)}${t.pageRef ? ` · ${esc(t.pageRef)}` : ""}</span>
              <span style="display:flex;gap:8px">
                ${materialsByTopic.has(t.id) ? `<span style="color:var(--add-ink);font-weight:600">Pack ready</span>` : ""}
                <button class="link-btn" data-edit-topic="${esc(t.id)}" type="button">Edit</button>
                <button class="link-btn danger-text" data-del-topic="${esc(t.id)}" type="button">Del</button>
              </span>
            </div>
          </div>
        `).join("")
      : `<div class="empty-state-card">
          <p class="small"><strong>No topics extracted yet.</strong></p>
          <p class="muted tiny">Click <em>Extract Structure (AI)</em> to detect questions, subquestions, marks &amp; inconsistencies via Sarvam 105B, or <em>Quick Parse (Local)</em> to extract headings &amp; exam items instantly with zero API calls.</p>
        </div>`;

    let detailHtml = "";
    if (selected) {
      const packEntry = materialsByTopic.get(selected.id);
      const mat = packEntry?.material || null;
      const bodySection = renderLearningPackBody(selected, packEntry, mat);
      detailHtml = `
        <div class="ws-card learn-detail-card">
          <div class="saved-item-row" style="align-items:flex-start">
            <div style="min-width:0">
              <div class="topic-code-row" style="margin-bottom:6px">
                ${selected.code ? `<span class="badge badge-online">${esc(selected.code)}</span>` : ""}
                <span class="badge badge-offline">${esc(selected.kind)}</span>
                ${selected.marks ? `<span class="badge badge-amber">${selected.marks} marks</span>` : ""}
                ${statusBadge(selected.masteryStatus)}
                <span class="muted tiny">${Math.round(selected.masteryScore || 0)}% mastery</span>
              </div>
              <h2 class="learn-topic-heading">${esc(selected.title)}</h2>
              ${selected.topicLabel ? `<div class="muted small">Topic: <strong>${esc(selected.topicLabel)}</strong></div>` : ""}
            </div>
          </div>

          <div class="empty-actions">
            <button class="btn btn-primary btn-sm" id="learn-gen-pack-btn" type="button">${mat ? "Regenerate Guide" : "Generate Learning Guide"}</button>
            <button class="btn btn-secondary btn-sm" id="learn-gen-cards-btn" type="button">+ Flashcards for Topic</button>
            <button class="btn btn-secondary btn-sm" id="learn-jump-source-btn" type="button">Jump to Source (${esc(selected.pageRef || "Read")})</button>
            ${mat ? `<button class="btn btn-ghost btn-sm" id="learn-speak-btn" type="button">Listen Summary</button>` : ""}
          </div>

          ${(selected.warnings || []).length ? `<div class="ws-alert error" style="margin:4px 0">${selected.warnings.map((w) => `<div class="small">${esc(w.message)}</div>`).join("")}</div>` : ""}

          ${bodySection}
        </div>
      `;
    } else {
      detailHtml = `<div class="ws-card"><p class="muted small">Extract or add a topic on the left to generate structured explanations, exam-ready answers, worked examples, and source citations.</p></div>`;
    }

    box.innerHTML = `
      <div class="ws-toolbar">
        <div>
          <div class="ws-eyebrow">Learn Mode · ${esc(ch.title)}</div>
          <div class="muted tiny">
            ${topics.length} items · ${ws.validation?.tables_count || 0} tables · ${ws.validation?.formulas_count || 0} formulas · ${(ws.validation?.datasets || []).length} numeric datasets
          </div>
        </div>
        <div class="empty-actions">
          <button class="btn btn-primary btn-sm" id="learn-extract-ai-btn" type="button">Extract Structure (AI)</button>
          <button class="btn btn-secondary btn-sm" id="learn-extract-local-btn" type="button">Quick Parse (Local)</button>
          ${hasPending ? `<button class="btn btn-approve btn-sm" id="learn-approve-btn" type="button">Approve All</button>` : ""}
          <button class="btn btn-secondary btn-sm" id="learn-add-topic-btn" type="button">+ Topic</button>
          <button class="btn btn-ghost btn-sm" id="learn-math-btn" type="button">Verify Math</button>
          <button class="btn btn-ghost btn-sm" id="learn-export-btn" type="button">Export .md</button>
        </div>
      </div>

      ${warnBanner}
      ${dupBanner}

      <div class="learn-split">
        <div class="learn-topic-col">${topicListHtml}</div>
        <div class="learn-detail-col">${detailHtml}</div>
      </div>
    `;

    // Wire toolbar
    ctx.el("learn-extract-ai-btn").onclick = () => runExtractStructure(ch.id, true);
    ctx.el("learn-extract-local-btn").onclick = () => runExtractStructure(ch.id, false);
    if (ctx.el("learn-approve-btn")) {
      ctx.el("learn-approve-btn").onclick = async () => {
        try {
          await ctx.apiPost(`/api/learning/chapters/${encodeURIComponent(ch.id)}/topics/approve`, {});
          await refreshChapterWorkspace(ch.id, { force: true });
          ctx.showToast("All extracted topics approved.", "success");
        } catch (err) { ctx.showToast(err.message, "error"); }
      };
    }
    ctx.el("learn-add-topic-btn").onclick = () => openTopicEditor(null);
    ctx.el("learn-math-btn").onclick = () => openMathVerifier(ws.validation?.datasets?.[0]?.values || []);
    if (ctx.el("learn-verify-dataset-btn")) {
      ctx.el("learn-verify-dataset-btn").onclick = () => openMathVerifier(ws.validation?.datasets?.[0]?.values || []);
    }
    ctx.el("learn-export-btn").onclick = async () => {
      try {
        const exp = await ctx.apiGet(`/api/learning/chapters/${encodeURIComponent(ch.id)}/export-pack`);
        ctx.downloadFile(exp.filename || "study-pack.md", exp.markdown || "");
        ctx.showToast("Exported Markdown study pack.", "success");
      } catch (err) { ctx.showToast(err.message, "error"); }
    };

    box.querySelectorAll("[data-select-topic]").forEach((card) => {
      card.onclick = (e) => {
        if (e.target.closest("button")) return;
        selectedTopicId = card.dataset.selectTopic;
        renderLearn();
      };
    });
    box.querySelectorAll("[data-edit-topic]").forEach((btn) => {
      btn.onclick = () => {
        const t = topics.find((x) => x.id === btn.dataset.editTopic);
        if (t) openTopicEditor(t);
      };
    });
    box.querySelectorAll("[data-del-topic]").forEach((btn) => {
      btn.onclick = async () => {
        const t = topics.find((x) => x.id === btn.dataset.delTopic);
        const ok = await ctx.confirmDialog({
          title: "Delete topic?",
          message: `Remove "${t?.title || "this topic"}" and any generated study pack for it?`,
          confirmText: "Delete",
          danger: true,
        });
        if (!ok) return;
        try {
          await ctx.apiDelete(`/api/learning/topics/${encodeURIComponent(btn.dataset.delTopic)}`);
          await refreshChapterWorkspace(ch.id, { force: true });
          await refreshDashboard();
        } catch (err) { ctx.showToast(err.message, "error"); }
      };
    });

    if (selected) {
      ctx.el("learn-gen-pack-btn").onclick = () => runGeneratePack(selected, Boolean(materialsByTopic.has(selected.id)));
      ctx.el("learn-gen-cards-btn").onclick = () => runGenerateFlashcards(ch.id, selected.id, 6);
      ctx.el("learn-jump-source-btn").onclick = () => ctx.setView("reader");
      if (ctx.el("learn-speak-btn")) {
        ctx.el("learn-speak-btn").onclick = () => {
          const mat = materialsByTopic.get(selected.id)?.material;
          if (mat) ctx.speakText(mat.one_minute_summary || mat.simple_explanation || selected.title);
        };
      }
      box.querySelectorAll("[data-learn-subtab]").forEach((tab) => {
        tab.onclick = () => { activeLearnTab = tab.dataset.learnSubtab; renderLearn(); };
      });
    }
  }

  function renderLearningPackBody(topic, packEntry, mat) {
    const esc = ctx.escapeHtml;
    if (!mat) {
      return `
        <div class="source-box">
          <div class="saved-item-row"><span class="badge badge-approved">Source Referenced</span><span class="muted tiny">${esc(topic.pageRef || "Page 1")}</span></div>
          <p class="small" style="margin:6px 0 0">${esc(topic.sourceExcerpt || "Click Generate Learning Guide to build a beginner explanation, marks-calibrated exam answer, worked examples, keywords, and revision summary grounded in your uploaded document.")}</p>
        </div>
      `;
    }

    const tabs = [
      { id: "simple", label: "Simple Explanation" },
      { id: "exam", label: "Exam-Ready Answer" },
      { id: "detailed", label: "Detailed & Examples" },
      { id: "summary", label: "1-Min Summary" },
    ];
    let body = "";
    if (activeLearnTab === "simple") {
      body = `
        <div class="prose">${ctx.renderMarkdown(mat.simple_explanation || "")}</div>
        ${(mat.prerequisites || []).length ? `<div class="tiny muted"><strong>Prerequisites:</strong> ${mat.prerequisites.map((p) => esc(p)).join(" · ")}</div>` : ""}
      `;
    } else if (activeLearnTab === "exam") {
      body = `
        <div class="prose">${ctx.renderMarkdown(mat.exam_ready_answer || "")}</div>
        ${(mat.important_keywords || []).length ? `<div class="chip-row" style="margin-top:10px">${mat.important_keywords.map((k) => `<span class="badge badge-online">${esc(k)}</span>`).join("")}</div>` : ""}
      `;
    } else if (activeLearnTab === "detailed") {
      const examplesHtml = (mat.real_world_examples || []).length
        ? `<h4>Real-World Examples</h4><ul>${mat.real_world_examples.map((e) => `<li>${esc(e)}</li>`).join("")}</ul>` : "";
      const workedHtml = (mat.worked_examples || []).length
        ? `<h4>Worked Examples</h4>${mat.worked_examples.map((ex) => `
            <div class="worked-ex-card">
              <div class="saved-item-row">
                <strong>${esc(ex.problem || "Worked Example")}</strong>
                ${ex.python_verified ? `<span class="badge badge-approved">Verified by Python</span>` : ""}
              </div>
              ${(ex.steps || []).length ? `<ol class="small">${ex.steps.map((s) => `<li>${esc(s)}</li>`).join("")}</ol>` : ""}
              ${ex.final_answer ? `<div class="small"><strong>Final Answer:</strong> ${esc(ex.final_answer)}</div>` : ""}
            </div>
          `).join("")}` : "";
      const mvHtml = mat.math_verification
        ? `<div class="worked-ex-card">
            <div class="saved-item-row"><strong>Source Dataset Verification</strong><span class="badge badge-approved">Verified by Python</span></div>
            <ol class="small">${(mat.math_verification.steps || []).map((s) => `<li>${esc(s)}</li>`).join("")}</ol>
          </div>` : "";
      body = `<div class="prose">${ctx.renderMarkdown(mat.detailed_explanation || "")}${examplesHtml}${workedHtml}${mvHtml}</div>`;
    } else {
      body = `
        <div class="prose">${ctx.renderMarkdown(mat.one_minute_summary || "")}</div>
        ${(mat.common_mistakes || []).length ? `<h4>Common Mistakes &amp; Misconceptions</h4><ul class="small">${mat.common_mistakes.map((m) => `<li>${esc(m)}</li>`).join("")}</ul>` : ""}
        ${(mat.practice_prompts || []).length ? `<h4>Quick Self-Test</h4><ul class="small">${mat.practice_prompts.map((q) => `<li>${esc(q)}</li>`).join("")}</ul>` : ""}
      `;
    }

    const cite = (mat.source_citations || [])[0] || { page_ref: topic.pageRef, excerpt: topic.sourceExcerpt };
    return `
      <div class="learn-subtabs" role="tablist">
        ${tabs.map((t) => `<button type="button" class="mode-btn ${activeLearnTab === t.id ? "active" : ""}" data-learn-subtab="${t.id}">${esc(t.label)}</button>`).join("")}
      </div>
      <div class="learn-pack-body">${body}</div>
      <div class="source-box">
        <div class="saved-item-row">
          <span class="badge badge-approved">Source Verified · ${esc(cite.page_ref || topic.pageRef || "Page 1")}</span>
          <span class="muted tiny">${esc(packEntry?.model || "sarvam-105b")} · ${esc(packEntry?.promptVersion || "learn-v1")}</span>
        </div>
        ${cite.excerpt ? `<p class="muted tiny" style="margin:6px 0 0">"${esc(cite.excerpt)}"</p>` : ""}
      </div>
    `;
  }

  async function runExtractStructure(chapterId, useAi) {
    const btn = ctx.el(useAi ? "learn-extract-ai-btn" : "learn-extract-local-btn");
    const orig = btn.textContent;
    btn.disabled = true;
    btn.textContent = useAi ? "Extracting..." : "Parsing...";
    try {
      const res = await ctx.apiPost(`/api/learning/chapters/${encodeURIComponent(chapterId)}/extract-structure`, {
        use_ai: useAi,
        model: ctx.getPrefs().model || "sarvam-105b",
      });
      await refreshChapterWorkspace(chapterId, { force: true });
      await refreshDashboard();
      const warnCount = (res.warnings || []).length;
      ctx.showToast(
        `Extracted ${res.topics?.length || 0} topic(s)` + (warnCount ? ` · ${warnCount} validation warning(s) flagged!` : "."),
        warnCount ? "" : "success",
      );
    } catch (err) {
      ctx.showToast(err.message, "error");
    } finally {
      btn.disabled = false;
      btn.textContent = orig;
    }
  }

  async function runGeneratePack(topic, forceRefresh = false) {
    const btn = ctx.el("learn-gen-pack-btn");
    const orig = btn.textContent;
    btn.disabled = true;
    btn.textContent = "Generating...";
    try {
      const res = await ctx.apiPost(`/api/learning/topics/${encodeURIComponent(topic.id)}/generate-pack`, {
        language: ctx.getPrefs().language || "en-IN",
        model: ctx.getPrefs().model || "sarvam-105b",
        force_refresh: forceRefresh,
      });
      await refreshChapterWorkspace(topic.chapterId, { force: true });
      ctx.showToast(res.cached ? "Loaded cached Learning Guide." : "Learning Guide generated & cached.", "success");
    } catch (err) {
      ctx.showToast(err.message, "error");
    } finally {
      if (ctx.el("learn-gen-pack-btn")) {
        ctx.el("learn-gen-pack-btn").disabled = false;
        ctx.el("learn-gen-pack-btn").textContent = orig;
      }
    }
  }

  // -------------------------------------------------------------------------
  // 3) PRACTICE VIEW (Quiz & Mock Exam Simulator + Rubric & Python Grading)
  // -------------------------------------------------------------------------

  function renderPractice() {
    const box = ctx.el("practice-content");
    if (!box) return;
    const esc = ctx.escapeHtml;
    const ch = ctx.activeChapterMeta();
    const savedList = chapterWs?.assessments || [];

    const configHtml = `
      <div class="ws-card">
        <div class="panel-card-head">
          <div>
            <div class="ws-eyebrow">Practice &amp; Exam Simulator</div>
            <h2 style="margin:2px 0 0">${esc(ch ? ch.title : "Workspace Practice")}</h2>
          </div>
          <button class="btn btn-secondary btn-sm" id="asmt-weak-shortcut-btn" type="button">Practice Only My Weak Topics</button>
        </div>
        <div class="practice-config-grid">
          <div>
            <label class="field-label" for="asmt-mode-select">Mode</label>
            <select id="asmt-mode-select" class="select select-sm" style="width:100%">
              <option value="quiz">Chapter Quiz</option>
              <option value="mock_exam">Mock Examination</option>
              <option value="weak_topics">Weak Topics Only</option>
            </select>
          </div>
          <div>
            <label class="field-label" for="asmt-diff-select">Difficulty</label>
            <select id="asmt-diff-select" class="select select-sm" style="width:100%">
              <option value="easy">Easy</option>
              <option value="medium" selected>Medium</option>
              <option value="hard">Hard</option>
            </select>
          </div>
          <div>
            <label class="field-label" for="asmt-mcq-input">MCQs</label>
            <input id="asmt-mcq-input" class="input" type="number" min="0" max="12" value="4" />
          </div>
          <div>
            <label class="field-label" for="asmt-short-input">Short Ans</label>
            <input id="asmt-short-input" class="input" type="number" min="0" max="6" value="1" />
          </div>
          <div>
            <label class="field-label" for="asmt-long-input">Long Ans</label>
            <input id="asmt-long-input" class="input" type="number" min="0" max="4" value="0" />
          </div>
          <div>
            <label class="field-label" for="asmt-num-input">Numerical</label>
            <input id="asmt-num-input" class="input" type="number" min="0" max="5" value="1" />
          </div>
          <div>
            <label class="field-label" for="asmt-time-input">Time (min)</label>
            <input id="asmt-time-input" class="input" type="number" min="0" max="240" value="20" />
          </div>
          <div style="display:flex;align-items:flex-end">
            <button class="btn btn-primary btn-block btn-sm" id="asmt-generate-btn" type="button">Generate Assessment</button>
          </div>
        </div>
      </div>
    `;

    let runnerHtml = "";
    if (activeAssessment) {
      const a = activeAssessment;
      const resultByQ = new Map((activeAttempt?.results || []).map((r) => [r.questionId, r]));
      const qCards = (a.questions || []).map((q, idx) => {
        const res = resultByQ.get(q.id);
        let inputHtml = "";
        if (q.kind === "mcq") {
          const picked = asmtAnswers[q.id];
          inputHtml = (q.options || []).map((opt, oIdx) => {
            let cls = "quiz-option";
            if (res) {
              if (oIdx === q.answer_index) cls += " correct";
              else if (picked === oIdx) cls += " wrong";
            } else if (picked === oIdx) {
              cls += " selected";
            }
            return `<button type="button" class="${cls}" data-asmt-mcq="${esc(q.id)}::${oIdx}" ${res ? "disabled" : ""}>${esc(opt)}</button>`;
          }).join("");
        } else if (q.kind === "numerical") {
          const val = asmtAnswers[q.id] ?? "";
          inputHtml = `
            <div class="inline-controls">
              <input class="input" type="text" data-asmt-input="${esc(q.id)}" value="${esc(val)}" placeholder="Enter numeric answer${q.unit ? ` (${esc(q.unit)})` : ""}" ${res ? "disabled" : ""} />
              <span class="badge badge-approved">Python Verified</span>
            </div>
          `;
        } else {
          const val = asmtAnswers[q.id] ?? "";
          inputHtml = `<textarea class="textarea" rows="${q.kind === "long" ? 5 : 3}" data-asmt-input="${esc(q.id)}" placeholder="Write your answer (${q.marks} marks)..." ${res ? "disabled" : ""}>${esc(val)}</textarea>`;
        }

        let feedbackHtml = "";
        if (res) {
          const cls = res.score_pct >= 70 ? "badge-approved" : (res.score_pct >= 45 ? "badge-amber" : "badge-rejected");
          feedbackHtml = `
            <div class="asmt-feedback">
              <div class="saved-item-row">
                <span class="badge ${cls}">${res.marks_earned} / ${res.marks_possible} marks (${Math.round(res.score_pct)}%)</span>
                ${res.verified_by ? `<span class="badge badge-approved">Verified by Python</span>` : ""}
              </div>
              ${res.verdict ? `<div class="small"><strong>${esc(res.verdict)}</strong></div>` : ""}
              ${res.explanation ? `<div class="small muted">${esc(res.explanation)}</div>` : ""}
              ${res.why_wrong_or_missing ? `<div class="small"><strong>Gap:</strong> ${esc(res.why_wrong_or_missing)}</div>` : ""}
              ${(res.strengths || []).length ? `<div class="tiny"><strong>Strong:</strong> ${res.strengths.map((s) => esc(s)).join("; ")}</div>` : ""}
              ${(res.missed_points || []).length ? `<div class="tiny"><strong>Missed:</strong> ${res.missed_points.map((s) => esc(s)).join("; ")}</div>` : ""}
              ${res.improved_answer ? `<div class="tiny muted"><strong>Model Answer:</strong> ${esc(res.improved_answer)}</div>` : ""}
              ${(q.steps || []).length ? `<details class="tiny"><summary>View Python Derivation</summary><ol>${q.steps.map((s) => `<li>${esc(s)}</li>`).join("")}</ol></details>` : ""}
            </div>
          `;
        }

        return `
          <div class="ws-card">
            <div class="saved-item-row">
              <div class="topic-code-row">
                <span class="badge badge-online">${esc(q.kind.toUpperCase())}</span>
                <span class="badge badge-amber">${q.marks} marks</span>
                ${q.topic_label ? `<span class="badge badge-offline">${esc(q.topic_label)}</span>` : ""}
              </div>
              <span class="muted tiny">${esc(q.page_ref || "")}</span>
            </div>
            <p class="asmt-prompt"><strong>Q${idx + 1}.</strong> ${esc(q.prompt)}</p>
            ${inputHtml}
            ${feedbackHtml}
          </div>
        `;
      }).join("");

      const summaryBar = activeAttempt
        ? `<div class="ws-alert ${activeAttempt.percent >= 70 ? "success" : "warning"}">
            <strong>Score: ${activeAttempt.marksEarned} / ${activeAttempt.marksPossible} (${Math.round(activeAttempt.percent)}%)</strong>
            ${(activeAttempt.weakTopicLabels || []).length ? `<div class="small" style="margin-top:4px">Weak areas detected: ${activeAttempt.weakTopicLabels.map((l) => esc(l)).join(", ")}</div>` : ""}
          </div>`
        : "";

      runnerHtml = `
        <div class="ws-card asmt-header-card">
          <div class="saved-item-row">
            <div>
              <h3 style="margin:0">${esc(a.title)}</h3>
              <div class="muted tiny">${esc(a.mode)} · ${esc(a.difficulty)} · ${a.totalMarks} total marks · ${a.questions.length} questions</div>
            </div>
            <div style="display:flex;align-items:center;gap:8px">
              ${!activeAttempt && examRemainingSec > 0 ? `<span class="badge badge-amber" id="exam-timer-badge">${formatDuration(examRemainingSec)}</span>` : ""}
              <button class="btn btn-ghost btn-sm" id="asmt-close-btn" type="button">Close</button>
            </div>
          </div>
        </div>
        ${summaryBar}
        <div class="asmt-q-list">${qCards}</div>
        <div class="empty-actions">
          ${activeAttempt
            ? `<button class="btn btn-secondary btn-sm" id="asmt-retake-btn" type="button">Retake</button>
               <button class="btn btn-primary btn-sm" id="asmt-practice-weak-after-btn" type="button">Practice Weak Topics</button>`
            : `<button class="btn btn-primary" id="asmt-submit-btn" type="button">Submit &amp; Grade</button>`}
        </div>
      `;
    }

    const historyHtml = savedList.length
      ? savedList.map((a) => `
          <div class="saved-item">
            <div class="saved-item-row">
              <strong>${esc(a.title)}</strong>
              ${a.lastScore ? `<span class="badge badge-approved">${esc(a.lastScore)} (${Math.round(a.lastPercent || 0)}%)</span>` : `<span class="badge badge-offline">Not taken</span>`}
            </div>
            <div class="saved-item-row muted tiny">
              <span>${esc(a.mode)} · ${esc(a.difficulty)} · ${a.totalMarks} marks · ${a.questions.length} Qs</span>
              <span style="display:flex;gap:8px">
                <button class="btn btn-secondary btn-sm" data-open-asmt="${esc(a.id)}" type="button">Open</button>
                <button class="link-btn danger-text" data-del-asmt="${esc(a.id)}" type="button">Del</button>
              </span>
            </div>
          </div>
        `).join("")
      : `<div class="muted small">No saved assessments for this chapter yet.</div>`;

    box.innerHTML = `
      ${configHtml}
      ${runnerHtml}
      <div class="ws-card">
        <div class="panel-card-head"><h3>Saved Quizzes &amp; Mock Exams</h3><span class="badge badge-offline">${savedList.length}</span></div>
        <div class="saved-list">${historyHtml}</div>
      </div>
    `;

    ctx.el("asmt-weak-shortcut-btn").onclick = () => {
      ctx.el("asmt-mode-select").value = "weak_topics";
      ctx.el("asmt-generate-btn").click();
    };
    ctx.el("asmt-generate-btn").onclick = async () => {
      const btn = ctx.el("asmt-generate-btn");
      btn.disabled = true;
      btn.textContent = "Generating...";
      try {
        const created = await ctx.apiPost("/api/learning/assessments/generate", {
          chapter_id: ch?.id || "",
          mode: ctx.el("asmt-mode-select").value,
          difficulty: ctx.el("asmt-diff-select").value,
          num_mcq: Number(ctx.el("asmt-mcq-input").value || 0),
          num_short: Number(ctx.el("asmt-short-input").value || 0),
          num_long: Number(ctx.el("asmt-long-input").value || 0),
          num_numerical: Number(ctx.el("asmt-num-input").value || 0),
          time_limit_min: Number(ctx.el("asmt-time-input").value || 20),
          language: ctx.getPrefs().language || "en-IN",
          model: ctx.getPrefs().model || "sarvam-105b",
        });
        activeAssessment = created;
        activeAttempt = null;
        asmtAnswers = {};
        startExamTimer(created.timeLimitMin || 0);
        await refreshChapterWorkspace(ch?.id || null, { force: true });
        renderPractice();
        ctx.showToast("Assessment generated! Numerical answers are Python-verified.", "success");
      } catch (err) {
        ctx.showToast(err.message, "error");
      } finally {
        if (ctx.el("asmt-generate-btn")) {
          ctx.el("asmt-generate-btn").disabled = false;
          ctx.el("asmt-generate-btn").textContent = "Generate Assessment";
        }
      }
    };

    box.querySelectorAll("[data-asmt-mcq]").forEach((btn) => {
      btn.onclick = () => {
        const [qid, oIdx] = btn.dataset.asmtMcq.split("::");
        asmtAnswers[qid] = Number(oIdx);
        renderPractice();
      };
    });
    box.querySelectorAll("[data-asmt-input]").forEach((inp) => {
      inp.oninput = () => { asmtAnswers[inp.dataset.asmtInput] = inp.value; };
    });
    if (ctx.el("asmt-close-btn")) {
      ctx.el("asmt-close-btn").onclick = () => { stopExamTimer(); activeAssessment = null; activeAttempt = null; renderPractice(); };
    }
    if (ctx.el("asmt-retake-btn")) {
      ctx.el("asmt-retake-btn").onclick = () => { activeAttempt = null; asmtAnswers = {}; startExamTimer(activeAssessment.timeLimitMin || 0); renderPractice(); };
    }
    if (ctx.el("asmt-practice-weak-after-btn")) {
      ctx.el("asmt-practice-weak-after-btn").onclick = () => {
        ctx.el("asmt-mode-select").value = "weak_topics";
        ctx.el("asmt-generate-btn").click();
      };
    }
    if (ctx.el("asmt-submit-btn")) {
      ctx.el("asmt-submit-btn").onclick = async () => {
        const btn = ctx.el("asmt-submit-btn");
        btn.disabled = true;
        btn.textContent = "Grading...";
        stopExamTimer();
        try {
          const res = await ctx.apiPost(`/api/learning/assessments/${encodeURIComponent(activeAssessment.id)}/submit`, {
            answers: asmtAnswers,
            model: ctx.getPrefs().model || "sarvam-105b",
          });
          activeAssessment = res.assessment;
          activeAttempt = res.attempt;
          await refreshChapterWorkspace(ch?.id || null, { force: true });
          await refreshDashboard();
          renderPractice();
          ctx.showToast(`Graded: ${res.attempt.marksEarned}/${res.attempt.marksPossible} (${Math.round(res.attempt.percent)}%)`, "success");
        } catch (err) {
          ctx.showToast(err.message, "error");
        } finally {
          if (ctx.el("asmt-submit-btn")) {
            ctx.el("asmt-submit-btn").disabled = false;
            ctx.el("asmt-submit-btn").textContent = "Submit & Grade";
          }
        }
      };
    }
    box.querySelectorAll("[data-open-asmt]").forEach((btn) => {
      btn.onclick = () => {
        const found = savedList.find((x) => x.id === btn.dataset.openAsmt);
        if (found) { activeAssessment = found; activeAttempt = null; asmtAnswers = {}; startExamTimer(found.timeLimitMin || 0); renderPractice(); }
      };
    });
    box.querySelectorAll("[data-del-asmt]").forEach((btn) => {
      btn.onclick = async () => {
        await ctx.apiDelete(`/api/learning/assessments/${encodeURIComponent(btn.dataset.delAsmt)}`);
        if (activeAssessment?.id === btn.dataset.delAsmt) { activeAssessment = null; activeAttempt = null; }
        await refreshChapterWorkspace(ch?.id || null, { force: true });
        await refreshDashboard();
      };
    });
  }

  function startExamTimer(minutes) {
    stopExamTimer();
    examRemainingSec = Math.max(0, Number(minutes || 0) * 60);
    if (examRemainingSec <= 0) return;
    examTimerHandle = setInterval(() => {
      examRemainingSec -= 1;
      const badge = ctx.el("exam-timer-badge");
      if (badge) badge.textContent = formatDuration(examRemainingSec);
      if (examRemainingSec <= 0) {
        stopExamTimer();
        ctx.showToast("Exam time is up! Submit your answers when ready.", "");
      }
    }, 1000);
  }

  // -------------------------------------------------------------------------
  // 4) FLASHCARDS VIEW (SM-2 Spaced Repetition Studio)
  // -------------------------------------------------------------------------

  function renderFlashcards() {
    const box = ctx.el("flashcards-content");
    if (!box) return;
    const esc = ctx.escapeHtml;
    const ch = ctx.activeChapterMeta();
    const now = Date.now();
    const isDue = (c) => !c.dueAt || new Date(c.dueAt).getTime() <= now;

    const dueCards = allFlashcards.filter(isDue);
    const masteredCnt = allFlashcards.filter((c) => c.status === "mastered").length;
    const forgottenCnt = allFlashcards.filter((c) => c.status === "forgotten").length;
    const learningCnt = allFlashcards.filter((c) => c.status === "learning" || c.status === "new").length;

    const deck = fcFilter === "due"
      ? dueCards
      : (fcFilter === "mastered" ? allFlashcards.filter((c) => c.status === "mastered")
        : (fcFilter === "forgotten" ? allFlashcards.filter((c) => c.status === "forgotten") : allFlashcards));

    if (fcIndex >= deck.length) fcIndex = 0;
    const card = deck[fcIndex] || null;
    const topics = chapterWs?.topics || [];

    const deckHtml = card
      ? (() => {
          const prev = card.intervalPreviews || { again: "10m", hard: "1d", medium: "1d", easy: "4d" };
          return `
            <div class="flashcard-stage">
              <div class="saved-item-row muted tiny">
                <span>Card ${fcIndex + 1} of ${deck.length}</span>
                <span>Press <kbd>Space</kbd> to flip · <kbd>1–4</kbd> to rate</span>
              </div>
              <div class="flashcard ${fcFlipped ? "flipped" : ""}" id="fc-active-card" role="button" tabindex="0">
                <div class="saved-item-row">
                  <span class="badge badge-online">${esc((card.cardType || "qa").toUpperCase())}</span>
                  <span class="badge ${card.status === "mastered" ? "badge-approved" : (card.status === "forgotten" ? "badge-rejected" : "badge-offline")}">${esc(card.status || "new")}</span>
                </div>
                <div class="fc-face-label">${fcFlipped ? "Answer" : "Prompt"}</div>
                <div class="fc-text">${esc(fcFlipped ? card.back : card.front)}</div>
                ${!fcFlipped && card.hint ? (fcShowHint ? `<div class="muted small">Hint: ${esc(card.hint)}</div>` : `<button class="link-btn" id="fc-hint-btn" type="button">Show Hint</button>`) : ""}
                <div class="saved-item-row muted tiny" style="margin-top:auto">
                  <span>${esc(card.pageRef || "")}</span>
                  <span>EF ${Number(card.easeFactor || 2.5).toFixed(2)} · Reps ${card.repetitions || 0}</span>
                </div>
              </div>
              <div class="fc-controls">
                ${fcFlipped
                  ? `<div class="fc-rate-grid">
                      <button class="btn btn-reject btn-sm" data-fc-rate="again" type="button">Again <span>${esc(prev.again)}</span></button>
                      <button class="btn btn-secondary btn-sm" data-fc-rate="hard" type="button">Hard <span>${esc(prev.hard)}</span></button>
                      <button class="btn btn-secondary btn-sm" data-fc-rate="medium" type="button">Medium <span>${esc(prev.medium)}</span></button>
                      <button class="btn btn-approve btn-sm" data-fc-rate="easy" type="button">Easy <span>${esc(prev.easy)}</span></button>
                    </div>`
                  : `<button class="btn btn-primary btn-block" id="fc-flip-btn" type="button">Show Answer</button>`}
                <div class="empty-actions" style="justify-content:center;margin-top:8px">
                  <button class="btn btn-ghost btn-sm" id="fc-speak-btn" type="button">Read Card Aloud</button>
                  <button class="btn btn-ghost btn-sm" id="fc-skip-btn" type="button">Next →</button>
                </div>
              </div>
            </div>
          `;
        })()
      : `<div class="empty-state-card">
          <p><strong>${fcFilter === "due" ? "All caught up! No cards due right now." : "No flashcards match this filter."}</strong></p>
          <p class="muted tiny">Generate cards from your chapter or topic using Sarvam 105B, or add a card manually.</p>
        </div>`;

    box.innerHTML = `
      <div class="ws-kpi-grid fc-kpis">
        <div class="ws-kpi"><div class="ws-kpi-val">${dueCards.length}</div><div class="ws-kpi-lbl">Due Now</div></div>
        <div class="ws-kpi"><div class="ws-kpi-val">${learningCnt}</div><div class="ws-kpi-lbl">Learning</div></div>
        <div class="ws-kpi"><div class="ws-kpi-val">${masteredCnt}</div><div class="ws-kpi-lbl">Mastered</div></div>
        <div class="ws-kpi"><div class="ws-kpi-val">${forgottenCnt}</div><div class="ws-kpi-lbl">Forgotten</div></div>
      </div>

      <div class="ws-card">
        <div class="ws-toolbar" style="margin-bottom:0">
          <div class="empty-actions">
            <select id="fc-scope-select" class="select select-sm">
              <option value="chapter" ${fcScope === "chapter" ? "selected" : ""}>This Chapter</option>
              <option value="all" ${fcScope === "all" ? "selected" : ""}>All Chapters</option>
            </select>
            ${topics.length && fcScope === "chapter" ? `
              <select id="fc-topic-select" class="select select-sm">
                <option value="">All Topics</option>
                ${topics.map((t) => `<option value="${esc(t.id)}" ${fcTopicFilter === t.id ? "selected" : ""}>${esc(t.code ? t.code + " · " : "")}${esc((t.topicLabel || t.title).slice(0, 32))}</option>`).join("")}
              </select>` : ""}
            <div class="filter-row">
              ${["due", "all", "mastered", "forgotten"].map((f) => `<button type="button" class="filter-btn ${fcFilter === f ? "active" : ""}" data-fc-filter="${f}">${f.charAt(0).toUpperCase() + f.slice(1)}</button>`).join("")}
            </div>
          </div>
          <div class="empty-actions">
            ${ch ? `<button class="btn btn-primary btn-sm" id="fc-gen-btn" type="button">Generate 8 Cards</button>` : ""}
            <button class="btn btn-secondary btn-sm" id="fc-add-toggle-btn" type="button">+ New Card</button>
          </div>
        </div>
        <div id="fc-add-form-wrap" class="fc-add-box" hidden>
          <div class="extract-grid">
            <input id="fc-new-front" class="input" type="text" placeholder="Front (question / term / formula)..." />
            <select id="fc-new-type" class="select select-sm">
              <option value="qa">Q&amp;A</option>
              <option value="definition">Definition</option>
              <option value="formula">Formula</option>
              <option value="example">Example</option>
            </select>
          </div>
          <textarea id="fc-new-back" class="textarea" rows="2" placeholder="Back (concise answer)..."></textarea>
          <div class="empty-actions">
            <button class="btn btn-primary btn-sm" id="fc-new-save-btn" type="button">Save Card</button>
          </div>
        </div>
      </div>

      ${deckHtml}

      <div class="ws-card">
        <div class="panel-card-head"><h3>Deck Cards (${allFlashcards.length})</h3></div>
        <div class="saved-list">
          ${allFlashcards.length ? allFlashcards.slice(0, 40).map((c) => `
            <div class="saved-item">
              <div class="saved-item-row">
                <div class="topic-code-row">
                  <span class="badge badge-online">${esc(c.cardType)}</span>
                  <span class="badge ${c.status === "mastered" ? "badge-approved" : (c.status === "forgotten" ? "badge-rejected" : "badge-offline")}">${esc(c.status)}</span>
                </div>
                <button class="link-btn danger-text" data-del-fc="${esc(c.id)}" type="button">Delete</button>
              </div>
              <div class="small"><strong>${esc(c.front)}</strong></div>
              <div class="muted tiny">${esc(c.back)}</div>
            </div>
          `).join("") : `<div class="muted small">No flashcards created yet.</div>`}
        </div>
      </div>
    `;

    ctx.el("fc-scope-select").onchange = async (e) => { fcScope = e.target.value; fcTopicFilter = ""; fcIndex = 0; await refreshFlashcards(); };
    if (ctx.el("fc-topic-select")) {
      ctx.el("fc-topic-select").onchange = async (e) => { fcTopicFilter = e.target.value; fcIndex = 0; await refreshFlashcards(); };
    }
    box.querySelectorAll("[data-fc-filter]").forEach((btn) => {
      btn.onclick = () => { fcFilter = btn.dataset.fcFilter; fcIndex = 0; fcFlipped = false; fcShowHint = false; renderFlashcards(); };
    });
    if (ctx.el("fc-gen-btn")) {
      ctx.el("fc-gen-btn").onclick = () => runGenerateFlashcards(ch.id, fcTopicFilter || null, 8);
    }
    ctx.el("fc-add-toggle-btn").onclick = () => { ctx.el("fc-add-form-wrap").hidden = !ctx.el("fc-add-form-wrap").hidden; };
    ctx.el("fc-new-save-btn").onclick = async () => {
      if (!ch) { ctx.showToast("Select a chapter first.", "error"); return; }
      const front = ctx.el("fc-new-front").value.trim();
      const back = ctx.el("fc-new-back").value.trim();
      if (!front || !back) { ctx.showToast("Enter both front and back text.", "error"); return; }
      try {
        await ctx.apiPost("/api/learning/flashcards", {
          chapter_id: ch.id, topic_id: fcTopicFilter || null,
          card_type: ctx.el("fc-new-type").value, front, back,
        });
        await refreshFlashcards();
        await refreshDashboard();
        ctx.showToast("Flashcard added.", "success");
      } catch (err) { ctx.showToast(err.message, "error"); }
    };

    if (card) {
      const flip = () => { fcFlipped = !fcFlipped; renderFlashcards(); };
      if (ctx.el("fc-flip-btn")) ctx.el("fc-flip-btn").onclick = flip;
      if (ctx.el("fc-active-card")) ctx.el("fc-active-card").onclick = (e) => { if (!e.target.closest("button")) flip(); };
      if (ctx.el("fc-hint-btn")) ctx.el("fc-hint-btn").onclick = () => { fcShowHint = true; renderFlashcards(); };
      if (ctx.el("fc-speak-btn")) ctx.el("fc-speak-btn").onclick = () => ctx.speakText(fcFlipped ? card.back : card.front);
      if (ctx.el("fc-skip-btn")) ctx.el("fc-skip-btn").onclick = () => { fcIndex = (fcIndex + 1) % deck.length; fcFlipped = false; fcShowHint = false; renderFlashcards(); };
      box.querySelectorAll("[data-fc-rate]").forEach((btn) => {
        btn.onclick = () => submitFlashcardReview(card.id, btn.dataset.fcRate);
      });
    }

    box.querySelectorAll("[data-del-fc]").forEach((btn) => {
      btn.onclick = async () => {
        await ctx.apiDelete(`/api/learning/flashcards/${encodeURIComponent(btn.dataset.delFc)}`);
        await refreshFlashcards();
        await refreshDashboard();
      };
    });
  }

  async function runGenerateFlashcards(chapterId, topicId, count) {
    const btn = ctx.el("fc-gen-btn") || ctx.el("learn-gen-cards-btn");
    const orig = btn?.textContent;
    if (btn) { btn.disabled = true; btn.textContent = "Generating..."; }
    try {
      const res = await ctx.apiPost(`/api/learning/chapters/${encodeURIComponent(chapterId)}/flashcards/generate`, {
        topic_id: topicId || "",
        count: count || 8,
        language: ctx.getPrefs().language || "en-IN",
        model: ctx.getPrefs().model || "sarvam-105b",
      });
      await refreshFlashcards();
      await refreshDashboard();
      ctx.showToast(`Created ${res.count} SM-2 flashcards.`, "success");
    } catch (err) {
      ctx.showToast(err.message, "error");
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = orig; }
    }
  }

  async function submitFlashcardReview(cardId, rating) {
    try {
      const res = await ctx.apiPost(`/api/learning/flashcards/${encodeURIComponent(cardId)}/review`, { rating });
      fcFlipped = false;
      fcShowHint = false;
      await refreshFlashcards();
      await refreshDashboard();
      ctx.showToast(`Scheduled next review in ${res.sm2.interval_label} (SM-2).`, "success");
    } catch (err) {
      ctx.showToast(err.message, "error");
    }
  }

  // -------------------------------------------------------------------------
  // 5) REVISE VIEW (One-Minute Summaries, Mistakes, Due Queue, Audio Pack)
  // -------------------------------------------------------------------------

  function renderRevise() {
    const box = ctx.el("revise-content");
    if (!box) return;
    const esc = ctx.escapeHtml;
    const ch = ctx.activeChapterMeta();
    if (!ch) {
      box.innerHTML = `<div class="empty-state-card"><p>Select a chapter to open your rapid revision hub.</p></div>`;
      return;
    }

    const ws = chapterWs || { topics: [], materials: [], flashcards: [], validation: { warnings: [] } };
    const matsByTopic = new Map((ws.materials || []).map((m) => [m.topicId, m]));
    const topics = ws.topics || [];
    const dueCards = (ws.flashcards || []).filter((c) => !c.dueAt || new Date(c.dueAt).getTime() <= Date.now());
    const weak = topics.filter((t) => t.masteryStatus === "weak");

    const allKeywords = [];
    const allMistakes = [];
    const summaryTextParts = [];
    const summariesHtml = topics.map((t) => {
      const mat = matsByTopic.get(t.id)?.material;
      if (!mat) return "";
      (mat.important_keywords || []).forEach((k) => { if (!allKeywords.includes(k)) allKeywords.push(k); });
      (mat.common_mistakes || []).forEach((m) => allMistakes.push({ topic: t.code || t.title, text: m }));
      summaryTextParts.push(`${t.title}. ${mat.one_minute_summary || ""}`);
      return `
        <div class="ws-card">
          <div class="saved-item-row">
            <div class="topic-code-row">
              ${t.code ? `<span class="badge badge-online">${esc(t.code)}</span>` : ""}
              <strong>${esc(t.topicLabel || t.title)}</strong>
            </div>
            ${statusBadge(t.masteryStatus)}
          </div>
          <div class="prose small">${ctx.renderMarkdown(mat.one_minute_summary || mat.simple_explanation || "")}</div>
        </div>
      `;
    }).filter(Boolean).join("");

    box.innerHTML = `
      <div class="ws-toolbar">
        <div>
          <div class="ws-eyebrow">Revise Mode · One-Minute Revision Hub</div>
          <h2 style="margin:2px 0 0">${esc(ch.title)}</h2>
        </div>
        <div class="empty-actions">
          ${summaryTextParts.length ? `<button class="btn btn-primary btn-sm" id="revise-listen-btn" type="button">Listen to Revision</button>` : ""}
          <button class="btn btn-secondary btn-sm" id="revise-cards-btn" type="button">Review ${dueCards.length} Due Cards</button>
          <button class="btn btn-ghost btn-sm" id="revise-export-btn" type="button">Export Study Pack (.md)</button>
        </div>
      </div>

      ${weak.length ? `<div class="ws-alert warning"><strong>Weak Topics to Revisit:</strong> ${weak.map((w) => `${esc(w.code ? w.code + " · " : "")}${esc(w.topicLabel || w.title)} (${Math.round(w.masteryScore)}%)`).join(" · ")}</div>` : ""}

      <div class="ws-section-head"><h3>One-Minute Topic Summaries</h3></div>
      ${summariesHtml ? `<div class="revise-grid">${summariesHtml}</div>` : `<div class="empty-state-card"><p class="small">Generate Learning Guides in <strong>Learn</strong> mode to unlock one-minute summaries, spoken revision sessions, and common mistake checklists.</p></div>`}

      <div class="dash-lower-grid" style="margin-top:14px">
        <div class="ws-card">
          <div class="panel-card-head"><h3>Key Terms &amp; Keywords</h3></div>
          <div class="chip-row">${allKeywords.length ? allKeywords.map((k) => `<span class="badge badge-online">${esc(k)}</span>`).join("") : `<span class="muted small">Keywords appear after generating Learning Guides.</span>`}</div>
        </div>
        <div class="ws-card">
          <div class="panel-card-head"><h3>Common Mistakes to Avoid</h3></div>
          ${allMistakes.length ? `<ul class="ws-list small">${allMistakes.map((m) => `<li><strong>${esc(m.topic)}:</strong> ${esc(m.text)}</li>`).join("")}</ul>` : `<div class="muted small">No mistakes logged yet.</div>`}
        </div>
      </div>
    `;

    if (ctx.el("revise-listen-btn")) {
      ctx.el("revise-listen-btn").onclick = () => ctx.speakText(summaryTextParts.join(" "));
    }
    ctx.el("revise-cards-btn").onclick = () => {
      fcScope = "chapter"; fcFilter = "due"; fcTopicFilter = "";
      ctx.setView("flashcards"); onViewActivated("flashcards");
    };
    ctx.el("revise-export-btn").onclick = async () => {
      try {
        const exp = await ctx.apiGet(`/api/learning/chapters/${encodeURIComponent(ch.id)}/export-pack`);
        ctx.downloadFile(exp.filename || "study-pack.md", exp.markdown || "");
      } catch (err) { ctx.showToast(err.message, "error"); }
    };
  }

  // -------------------------------------------------------------------------
  // Modals: Topic Editor & Python Math Verifier
  // -------------------------------------------------------------------------

  function openTopicEditor(topic) {
    const ov = ctx.el("topic-edit-overlay");
    if (!ov) return;
    editingTopicId = topic ? topic.id : null;
    ctx.el("topic-edit-title").textContent = topic ? "Edit Topic / Question" : "Add Topic / Question";
    ctx.el("topic-code-input").value = topic?.code || "";
    ctx.el("topic-kind-select").value = topic?.kind || "question";
    ctx.el("topic-title-input").value = topic?.title || "";
    ctx.el("topic-label-input").value = topic?.topicLabel || "";
    ctx.el("topic-marks-input").value = topic?.marks ?? "";
    ctx.el("topic-page-input").value = topic?.pageRef || "Page 1";
    ctx.el("topic-excerpt-input").value = topic?.sourceExcerpt || "";
    ctx.el("topic-edit-error").hidden = true;
    ov.hidden = false;
  }

  function openMathVerifier(prefillNums = []) {
    const ov = ctx.el("math-verify-overlay");
    if (!ov) return;
    if (prefillNums && prefillNums.length && !ctx.el("math-numbers-input").value.trim()) {
      ctx.el("math-numbers-input").value = prefillNums.join(", ");
    }
    ctx.el("math-verify-output").hidden = true;
    ov.hidden = false;
  }

  function wireModals() {
    const teOv = ctx.el("topic-edit-overlay");
    if (teOv) {
      const closeTe = () => { teOv.hidden = true; };
      ctx.el("topic-edit-close-btn").onclick = closeTe;
      ctx.el("topic-edit-cancel-btn").onclick = closeTe;
      teOv.addEventListener("click", (e) => { if (e.target === teOv) closeTe(); });
      ctx.el("topic-edit-form").onsubmit = async (e) => {
        e.preventDefault();
        const ch = ctx.activeChapterMeta();
        if (!ch) return;
        const payload = {
          code: ctx.el("topic-code-input").value.trim(),
          kind: ctx.el("topic-kind-select").value,
          title: ctx.el("topic-title-input").value.trim(),
          topic_label: ctx.el("topic-label-input").value.trim(),
          marks: ctx.el("topic-marks-input").value ? Number(ctx.el("topic-marks-input").value) : null,
          page_ref: ctx.el("topic-page-input").value.trim(),
          source_excerpt: ctx.el("topic-excerpt-input").value.trim(),
        };
        try {
          if (editingTopicId) {
            await ctx.apiPost(`/api/learning/topics/${encodeURIComponent(editingTopicId)}`, payload, { method: "PUT" });
          } else {
            await ctx.apiPost(`/api/learning/chapters/${encodeURIComponent(ch.id)}/topics`, payload);
          }
          closeTe();
          await refreshChapterWorkspace(ch.id, { force: true });
          await refreshDashboard();
          ctx.showToast("Topic saved.", "success");
        } catch (err) {
          ctx.el("topic-edit-error").textContent = err.message;
          ctx.el("topic-edit-error").hidden = false;
        }
      };
    }

    const mvOv = ctx.el("math-verify-overlay");
    if (mvOv) {
      ctx.el("math-verify-close-btn").onclick = () => { mvOv.hidden = true; };
      mvOv.addEventListener("click", (e) => { if (e.target === mvOv) mvOv.hidden = true; });
      ctx.el("math-verify-run-btn").onclick = async () => {
        const out = ctx.el("math-verify-output");
        const expr = ctx.el("math-expr-input").value.trim();
        const rawNums = ctx.el("math-numbers-input").value.trim();
        const op = ctx.el("math-op-select").value;
        const claimedRaw = ctx.el("math-claimed-input").value.trim();
        const payload = {};
        if (expr && !rawNums) {
          payload.expression = expr;
        } else {
          payload.numbers = rawNums.split(/[,;\s]+/).filter(Boolean).map(Number).filter((n) => Number.isFinite(n));
        }
        if (op) payload.operation = op;
        if (claimedRaw !== "") payload.claimed = Number(claimedRaw);
        try {
          const res = await ctx.apiPost("/api/learning/validate-math", payload);
          out.hidden = false;
          const checkBanner = res.check
            ? `<div class="ws-alert ${res.check.verified ? "success" : "error"}" style="margin-bottom:8px">
                <strong>${res.check.verified ? "Verified Match!" : "Mismatch Detected!"}</strong>
                Expected ${res.check.expected}, claimed ${res.check.claimed} (diff ${res.check.difference}).
              </div>`
            : "";
          if (res.result !== undefined) {
            out.innerHTML = `${checkBanner}<div class="small"><span class="badge badge-approved">Verified by Python</span> <strong>${ctx.escapeHtml(res.expression)} = ${res.result}</strong></div>`;
          } else {
            out.innerHTML = `${checkBanner}<div class="saved-item-row"><strong>Descriptive Statistics</strong><span class="badge badge-approved">Verified by Python</span></div><ol class="small">${(res.steps || []).map((s) => `<li>${ctx.escapeHtml(s)}</li>`).join("")}</ol>`;
          }
        } catch (err) {
          out.hidden = false;
          out.innerHTML = `<div class="auth-error">${ctx.escapeHtml(err.message)}</div>`;
        }
      };
    }

    // Flashcard keyboard shortcuts (Space to flip, 1-4 to rate)
    window.addEventListener("keydown", (e) => {
      if (ctx.getActiveView() !== "flashcards") return;
      if (["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName)) return;
      const now = Date.now();
      const deck = fcFilter === "due" ? allFlashcards.filter((c) => !c.dueAt || new Date(c.dueAt).getTime() <= now) : allFlashcards;
      const card = deck[fcIndex];
      if (!card) return;
      if (e.code === "Space") {
        e.preventDefault();
        fcFlipped = !fcFlipped;
        renderFlashcards();
      } else if (fcFlipped && ["1", "2", "3", "4"].includes(e.key)) {
        const rating = { "1": "again", "2": "hard", "3": "medium", "4": "easy" }[e.key];
        submitFlashcardReview(card.id, rating);
      }
    });
  }

  function init(context) {
    ctx = context;
    wireModals();
  }

  return {
    init,
    reset,
    refreshDashboard,
    onViewActivated,
    onChapterChanged,
  };
})();
