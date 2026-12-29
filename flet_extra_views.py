"""Extra Recall Flet views: Assessment Runner, Topics & Packs, Documents/Doc AI, and Attachments."""

from __future__ import annotations

import json
import threading
from typing import TYPE_CHECKING, Any, Dict, List

import flet as ft

from flet_loaders import busy_filled_button, busy_outlined_button, loading_bar, skeleton_cards, status_banner
from recall_client import RecallAPIError
from theme_tokens import (
    FONT_MONO,
    FONT_SERIF,
    RADIUS_MD,
    SUPPORTED_LANGUAGES,
)

if TYPE_CHECKING:
    from flet_app import RecallFletApp


# ------------------------------------------------------------------
# Interactive Assessment Runner (MCQ + Short + Long + Numerical + /submit)
# ------------------------------------------------------------------
def build_assessment_runner_view(app: "RecallFletApp") -> ft.Control:
    asmt = app.active_assessment or {}
    aid = str(asmt.get("id") or "")
    title = str(asmt.get("title") or "Assessment")
    questions = list(asmt.get("questions") or [])

    def close(_: Any = None) -> None:
        app.active_assessment = None
        app.asmt_answers = {}
        app.asmt_attempt = None
        app.asmt_submitting = False
        app.render()

    header = ft.Container(
        bgcolor=app.p.surface,
        border=ft.Border.only(bottom=ft.BorderSide(1, app.p.border)),
        padding=ft.Padding.symmetric(horizontal=8, vertical=8),
        content=ft.Row(
            [
                ft.IconButton(icon=ft.Icons.ARROW_BACK, on_click=close),
                ft.Column(
                    [
                        ft.Text(title, font_family=FONT_SERIF, size=15, weight=ft.FontWeight.BOLD, color=app.p.ink, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                        ft.Text(f"{asmt.get('totalMarks', '?')} marks · {asmt.get('timeLimitMin', '?')} min · {len(questions)} questions", size=11, color=app.p.muted),
                    ],
                    spacing=0,
                    expand=True,
                ),
            ]
        ),
    )

    if app.asmt_attempt:
        att = app.asmt_attempt
        pct = att.get("percent", 0)
        weak = list(att.get("weakTopicLabels") or [])
        items: List[ft.Control] = [
            app._card(
                ft.Column(
                    [
                        ft.Text("Assessment Graded", font_family=FONT_SERIF, size=20, weight=ft.FontWeight.BOLD, color=app.p.ink),
                        ft.Text(f"{att.get('marksEarned', 0)} / {att.get('marksPossible', 0)} ({pct}%)", font_family=FONT_MONO, size=28, weight=ft.FontWeight.BOLD, color=app.p.accent),
                        ft.Text(f"Weak topics: {', '.join(weak)}" if weak else "No weak topics flagged!", size=12, color=app.p.del_ink if weak else app.p.add_ink),
                        ft.FilledButton("Back to Study", bgcolor=app.p.accent, color=app._on_primary(), on_click=close),
                    ],
                    horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                    spacing=8,
                ),
                padding=20,
            )
        ]
        for r in att.get("results") or []:
            ok = float(r.get("score_pct") or 0) >= 60
            items.append(
                app._card(
                    ft.Column(
                        [
                            ft.Row(
                                [
                                    app._pill(f"{r.get('marks_earned', 0)}/{r.get('marks_possible', 0)}", app.p.add_ink if ok else app.p.del_ink, app.p.add_bg if ok else app.p.del_bg),
                                    ft.Text(str(r.get("topicLabel") or r.get("kind") or ""), size=11, color=app.p.muted, expand=True),
                                ],
                                spacing=6,
                            ),
                            ft.Text(str(r.get("feedback") or r.get("explanation") or ""), size=12, color=app.p.ink),
                        ],
                        spacing=4,
                    )
                )
            )
        return ft.Container(
            expand=True,
            bgcolor=app.p.bg,
            content=ft.Column([header, ft.ListView(expand=True, padding=16, spacing=10, controls=items)], spacing=0, expand=True),
        )

    def submit(_: Any) -> None:
        if app.asmt_submitting:
            return
        app.asmt_submitting = True
        app.render()

        def worker() -> None:
            try:
                res = app.client.submit_assessment(aid, dict(app.asmt_answers))
                app.asmt_attempt = res.get("attempt") or {}
                app.load_workspace()
                app.toast("Assessment graded & saved!")
            except RecallAPIError as exc:
                app.toast(exc.message, is_error=True)
            app.asmt_submitting = False
            app.render()

        threading.Thread(target=worker, daemon=True).start()

    q_cards: List[ft.Control] = []
    for idx, q in enumerate(questions):
        qid = str(q.get("id") or f"q_{idx}")
        kind = str(q.get("kind") or "short").lower()
        marks = q.get("marks", 1)
        prompt = str(q.get("prompt") or q.get("question") or "")
        opts = list(q.get("options") or [])
        cur_val = app.asmt_answers.get(qid)

        if kind == "mcq" and opts:
            opt_btns: List[ft.Control] = []
            for oi, opt_text in enumerate(opts):
                selected = cur_val == oi or str(cur_val) == str(oi) or str(cur_val) == str(opt_text)
                opt_btns.append(
                    ft.Container(
                        padding=10,
                        bgcolor=app.p.accent_soft if selected else app.p.surface,
                        border=ft.Border.all(1.5 if selected else 1, app.p.accent if selected else app.p.border),
                        border_radius=RADIUS_MD,
                        ink=True,
                        on_click=lambda _, _qid=qid, _oi=oi: (app.asmt_answers.__setitem__(_qid, _oi), app.render()),
                        content=ft.Text(f"{chr(65 + oi)}.  {opt_text}", size=12, color=app.p.accent if selected else app.p.ink),
                    )
                )
            answer_control: ft.Control = ft.Column(opt_btns, spacing=6)
        else:
            tf = app._tf(
                label="Your answer",
                value=str(cur_val or ""),
                multiline=(kind in ("short", "long")),
                min_lines=3 if kind == "long" else (2 if kind == "short" else 1),
                max_lines=6,
            )

            def _bind(e: ft.ControlEvent, _qid: str = qid) -> None:
                app.asmt_answers[_qid] = e.control.value or ""

            tf.on_change = _bind
            answer_control = tf

        q_cards.append(
            app._card(
                ft.Column(
                    [
                        ft.Row(
                            [
                                app._pill(f"Q{idx + 1} · {kind.upper()}", app.p.accent, app.p.accent_soft),
                                app._pill(f"{marks}m", app.p.muted, app.p.sidebar),
                            ],
                            spacing=6,
                        ),
                        ft.Text(prompt, size=13, weight=ft.FontWeight.W_600, color=app.p.ink),
                        answer_control,
                    ],
                    spacing=8,
                )
            )
        )

    asmt_loading = app.is_busy("open_asmt")
    if asmt_loading and not questions:
        q_cards = [*skeleton_cards(app.p, count=3)]
    else:
        q_cards.append(
            busy_filled_button(
                "Submit & Grade Assessment",
                "Grading…",
                app.asmt_submitting,
                submit,
                app.p,
                app._on_primary(),
                height=44,
            )
        )

    return ft.Container(
        expand=True,
        bgcolor=app.p.bg,
        content=ft.Column(
            [
                header,
                *([loading_bar(app.p)] if (asmt_loading or app.asmt_submitting) else []),
                ft.ListView(expand=True, padding=16, spacing=10, controls=q_cards),
            ],
            spacing=0,
            expand=True,
        ),
    )


# ------------------------------------------------------------------
# Chapter Topics, Validation & Learning Packs View
# ------------------------------------------------------------------
def build_topics_view(app: "RecallFletApp", ch: Dict[str, Any]) -> ft.Control:
    cid = str(ch.get("id") or "")
    title = str(ch.get("title") or "Chapter")
    topics = list((app.chapter_learning or {}).get("topics") or [])
    validation = (app.chapter_learning or {}).get("validation") or {}
    warnings = list((app.chapter_learning or {}).get("warnings") or validation.get("warnings") or [])

    def close(_: Any = None) -> None:
        app.reader_topics_open = False
        app.active_topic_pack_md = ""
        app.active_topic_pack_title = ""
        app.render()

    def refresh_learning() -> None:
        try:
            app.chapter_learning = app.client.get_chapter_learning(cid)
        except RecallAPIError as exc:
            app.toast(exc.message, is_error=True)
        app.render()

    def extract(use_ai: bool) -> None:
        if app.topics_busy:
            return
        app.topics_busy = True
        app.topics_status = "Extracting topics with Sarvam AI…" if use_ai else "Parsing chapter structure locally…"
        app.render()

        def worker() -> None:
            try:
                app.client.extract_structure(cid, use_ai=use_ai, model=app.selected_ai_model)
                app.chapter_learning = app.client.get_chapter_learning(cid)
                app.refresh_library()
                app.toast("Topics extracted!")
            except RecallAPIError as exc:
                app.toast(exc.message, is_error=True)
            app.topics_busy = False
            app.topics_status = ""
            app.render()

        threading.Thread(target=worker, daemon=True).start()

    def approve_all(_: Any) -> None:
        app._run_bg("topics_approve", lambda: (app.client.approve_topics(cid), refresh_learning()), toast_ok="All topics approved!")

    def add_topic_dialog(_: Any) -> None:
        code_f = app._tf(label="Code (optional)", hint_text="e.g. Q1(a)")
        label_f = app._tf(label="Topic / Question label", autofocus=True)
        kind_dd = ft.Dropdown(
            label="Kind",
            value="topic",
            dense=True,
            options=[ft.dropdown.Option(k) for k in ("topic", "question", "subquestion", "concept", "formula")],
        )
        status_t = ft.Text("", size=11, color=app.p.danger)
        add_btn = ft.FilledButton("Add", bgcolor=app.p.accent, color=app._on_primary())

        def save(_: Any) -> None:
            lbl = (label_f.value or "").strip()
            if not lbl:
                return
            add_btn.disabled = True
            status_t.value = "Adding topic…"
            status_t.color = app.p.muted
            app.page.update()

            def _do() -> None:
                try:
                    app.client.create_topic(cid, {"code": code_f.value or "", "label": lbl, "kind": kind_dd.value or "topic"})
                    app.page.pop_dialog()
                    refresh_learning()
                    app.toast("Topic added")
                except RecallAPIError as exc:
                    status_t.value = exc.message
                    status_t.color = app.p.danger
                    add_btn.disabled = False
                    app.page.update()

            threading.Thread(target=_do, daemon=True).start()

        add_btn.on_click = save
        dlg = ft.AlertDialog(
            title=ft.Text("Add Topic"),
            content=ft.Column([code_f, label_f, kind_dd, status_t], tight=True, spacing=8, width=300),
            actions=[ft.TextButton("Cancel", on_click=lambda _: app.page.pop_dialog()), add_btn],
        )
        app.page.show_dialog(dlg)

    def edit_topic_dialog(t: Dict[str, Any]) -> None:
        tid = str(t.get("id") or "")
        label_f = app._tf(label="Label", value=str(t.get("label") or t.get("title") or ""))
        code_f = app._tf(label="Code", value=str(t.get("code") or ""))
        status_t = ft.Text("", size=11, color=app.p.danger)
        save_btn = ft.FilledButton("Save", bgcolor=app.p.accent, color=app._on_primary())

        def save(_: Any) -> None:
            save_btn.disabled = True
            status_t.value = "Saving…"
            status_t.color = app.p.muted
            app.page.update()

            def _do() -> None:
                try:
                    app.client.update_topic(tid, {"label": label_f.value or "", "code": code_f.value or ""})
                    app.page.pop_dialog()
                    refresh_learning()
                    app.toast("Topic updated")
                except RecallAPIError as exc:
                    status_t.value = exc.message
                    status_t.color = app.p.danger
                    save_btn.disabled = False
                    app.page.update()

            threading.Thread(target=_do, daemon=True).start()

        save_btn.on_click = save
        dlg = ft.AlertDialog(
            title=ft.Text("Edit Topic"),
            content=ft.Column([code_f, label_f, status_t], tight=True, spacing=8, width=300),
            actions=[ft.TextButton("Cancel", on_click=lambda _: app.page.pop_dialog()), save_btn],
        )
        app.page.show_dialog(dlg)

    def del_topic(tid: str) -> None:
        app._run_bg(f"topic_del:{tid}", lambda: (app.client.delete_topic(tid), refresh_learning()), toast_ok="Topic deleted")

    def open_pack(t: Dict[str, Any], generate: bool = False) -> None:
        tid = str(t.get("id") or "")
        tlabel = str(t.get("label") or t.get("title") or "Topic")
        app.topics_busy = True
        app.topics_status = f"Generating learning pack for {tlabel[:28]}…" if generate else f"Loading pack for {tlabel[:28]}…"
        app.render()

        def worker() -> None:
            try:
                res = app.client.generate_topic_pack(tid, language=app.studio_lang or "en-IN", model=app.selected_ai_model) if generate else app.client.get_topic_pack(tid, language=app.studio_lang or "en-IN")
                pack = res.get("pack") if "pack" in res else res
                if not pack:
                    app.topics_status = f"Generating learning pack for {tlabel[:28]}…"
                    app.render()
                    res = app.client.generate_topic_pack(tid, language=app.studio_lang or "en-IN", model=app.selected_ai_model)
                    pack = res
                mat = pack.get("material") if isinstance(pack, dict) and pack.get("material") else pack
                app.active_topic_pack_title = f"Learning Pack: {tlabel}"
                app.active_topic_pack_md = json.dumps(mat, indent=2, ensure_ascii=False) if isinstance(mat, dict) else str(mat)
            except RecallAPIError as exc:
                app.toast(exc.message, is_error=True)
            app.topics_busy = False
            app.topics_status = ""
            app.render()

        threading.Thread(target=worker, daemon=True).start()

    def export_pack(_: Any) -> None:
        def _do() -> None:
            res = app.client.export_study_pack(cid)
            app.active_topic_pack_title = str(res.get("filename") or "study-pack.md")
            app.active_topic_pack_md = str(res.get("markdown") or "")

        app._run_bg("topics_export", _do, toast_ok="Study pack exported!")

    header = ft.Container(
        bgcolor=app.p.surface,
        border=ft.Border.only(bottom=ft.BorderSide(1, app.p.border)),
        padding=ft.Padding.symmetric(horizontal=8, vertical=8),
        content=ft.Row(
            [
                ft.IconButton(icon=ft.Icons.ARROW_BACK, on_click=close),
                ft.Column(
                    [
                        ft.Text("Topics & Learning Packs", font_family=FONT_SERIF, size=15, weight=ft.FontWeight.BOLD, color=app.p.ink),
                        ft.Text(title, size=11, color=app.p.muted, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                    ],
                    spacing=0,
                    expand=True,
                ),
                ft.IconButton(icon=ft.Icons.DOWNLOAD_OUTLINED, tooltip="Export Study Pack .md", on_click=export_pack),
            ]
        ),
    )

    topic_actions: List[ft.Control] = [
        ft.FilledButton("Extract (AI)", bgcolor=app.p.accent, color=app._on_primary(), disabled=app.topics_busy, on_click=lambda _: extract(True)),
        ft.OutlinedButton("Local Parse", disabled=app.topics_busy, on_click=lambda _: extract(False)),
    ]
    if topics:
        topic_actions.append(ft.OutlinedButton("Approve All", on_click=approve_all))
    topic_actions.append(ft.OutlinedButton("+ Topic", on_click=add_topic_dialog))
    items: List[ft.Control] = [ft.Row(topic_actions, wrap=True, spacing=6)]

    if app.topics_busy or app.is_busy("topics_export") or app.is_busy("topics_approve"):
        label = app.topics_status or ("Exporting study pack…" if app.is_busy("topics_export") else "Approving topics…")
        items.append(status_banner(label, app.p))
    if app.is_busy("open_topics") and not topics:
        items.extend(skeleton_cards(app.p, count=3))

    if warnings:
        items.append(
            app._card(
                ft.Column(
                    [
                        ft.Text(f"Document Validation ({len(warnings)})", size=12, weight=ft.FontWeight.W_600, color=app.p.del_ink),
                        *[ft.Text(f"• {w.get('message') if isinstance(w, dict) else w}", size=11, color=app.p.ink) for w in warnings[:6]],
                    ],
                    spacing=3,
                )
            )
        )

    if app.active_topic_pack_md:
        items.append(
            app._card(
                ft.Column(
                    [
                        ft.Row(
                            [
                                ft.Text(app.active_topic_pack_title, size=13, weight=ft.FontWeight.W_600, color=app.p.accent, expand=True),
                                ft.IconButton(icon=ft.Icons.CLOSE, icon_size=16, on_click=lambda _: (setattr(app, "active_topic_pack_md", ""), app.render())),
                            ]
                        ),
                        ft.Markdown(app.active_topic_pack_md[:6000], selectable=True, soft_line_break=True, md_style_sheet=app._markdown_style_sheet()),
                    ],
                    spacing=6,
                )
            )
        )

    if not topics:
        items.append(app._card(ft.Text("No topics yet. Tap Extract (AI) or Local Parse to build the chapter outline.", size=12, color=app.p.muted)))
    for t in topics:
        tid = str(t.get("id") or "")
        status = str(t.get("masteryStatus") or t.get("status") or "pending")
        items.append(
            app._card(
                ft.Column(
                    [
                        ft.Row(
                            [
                                app._pill(str(t.get("kind") or "topic"), app.p.accent, app.p.accent_soft),
                                app._pill(status, app.p.muted, app.p.sidebar),
                                ft.Container(expand=True),
                                ft.IconButton(icon=ft.Icons.EDIT_OUTLINED, icon_size=15, tooltip="Edit", on_click=lambda _, _t=t: edit_topic_dialog(_t)),
                                ft.IconButton(icon=ft.Icons.DELETE_OUTLINE, icon_size=15, tooltip="Delete", on_click=lambda _, _id=tid: del_topic(_id)),
                            ],
                            spacing=4,
                        ),
                        ft.Text(str(t.get("label") or t.get("title") or ""), size=13, weight=ft.FontWeight.W_600, color=app.p.ink),
                        ft.Row(
                            [
                                ft.OutlinedButton("Open Pack", on_click=lambda _, _t=t: open_pack(_t, False)),
                                ft.FilledButton("Generate Pack", bgcolor=app.p.accent_soft, color=app.p.accent, on_click=lambda _, _t=t: open_pack(_t, True)),
                            ],
                            spacing=6,
                        ),
                    ],
                    spacing=6,
                )
            )
        )

    return ft.Container(
        expand=True,
        bgcolor=app.p.bg,
        content=ft.Column([header, ft.ListView(expand=True, padding=16, spacing=10, controls=items)], spacing=0, expand=True),
    )


# ------------------------------------------------------------------
# Documents Library, File Upload, Smart Doc AI, Vision Extract & Link Import
# ------------------------------------------------------------------
def build_documents_view(app: "RecallFletApp") -> ft.Control:
    url_f = app._tf(label="Import from URL (PDF / web link)", hint_text="https://...")
    title_f = app._tf(label="Link title (optional)")
    lang_dd = ft.Dropdown(
        label="Language",
        value=app.doc_lang or "en-IN",
        dense=True,
        width=135,
        options=[ft.dropdown.Option(code, code) for code, _ in SUPPORTED_LANGUAGES],
    )
    doc_type_dd = ft.Dropdown(
        label="Doc Type",
        value=app.doc_type or "printed",
        dense=True,
        width=130,
        options=[ft.dropdown.Option("printed"), ft.dropdown.Option("handwritten"), ft.dropdown.Option("mixed")],
    )
    extract_mode_dd = ft.Dropdown(
        label="Extract Mode",
        value=app.doc_extract_mode or "vision",
        dense=True,
        width=130,
        options=[ft.dropdown.Option("vision"), ft.dropdown.Option("basic"), ft.dropdown.Option("advanced")],
    )
    instr_f = app._tf(label="Custom extract instructions (optional)")

    def close(_: Any = None) -> None:
        app.documents_open = False
        app.render()

    def import_link(_: Any) -> None:
        if not (url_f.value or "").strip():
            return
        app.doc_busy = True
        app.doc_status = "Fetching & importing link…"
        app.render()

        def worker() -> None:
            try:
                app.client.import_document_link(url_f.value or "", title=title_f.value or "", fetch=True)
                app.documents = app.client.list_documents()
                app.toast("Link imported!")
            except RecallAPIError as exc:
                app.toast(exc.message, is_error=True)
            app.doc_busy = False
            app.doc_status = ""
            app.render()

        threading.Thread(target=worker, daemon=True).start()

    def extract_existing(doc: Dict[str, Any], engine: str) -> None:
        doc_id = str(doc.get("id") or "")
        filename = str(doc.get("filename") or doc.get("title") or "document.pdf")
        app.doc_busy = True
        app.doc_status = f"Downloading {filename[:28]}…"
        app.render()

        def worker() -> None:
            try:
                raw = app.client.get_document_content(doc_id)
                app.doc_status = "Running Vision OCR → PRs…" if engine == "vision" else "Parsing PDF chapters → PRs…"
                app.render()
                if engine == "vision":
                    res = app.client.doc_ai_extract(
                        filename,
                        raw,
                        language=lang_dd.value or "en-IN",
                        mode="vision",
                        attach_source=False,
                    )
                else:
                    res = app.client.parse_pdf(
                        filename,
                        raw,
                        language=lang_dd.value or "en-IN",
                        mode="review",
                        attach_source=False,
                    )
                app.refresh_reviews()
                count = int(res.get("proposal_count") or len(res.get("proposals") or []) or 1)
                warn = str(res.get("warning") or "").strip()
                msg = f"Created {count} PR(s) — open Study → PRs to review & merge!"
                if warn:
                    msg = f"{msg} ({warn})"
                app.toast(msg)
            except RecallAPIError as exc:
                app.toast(exc.message, is_error=True)
            app.doc_busy = False
            app.doc_status = ""
            app.render()

        threading.Thread(target=worker, daemon=True).start()

    def del_doc(doc_id: str) -> None:
        prev = list(app.documents)
        app.documents = [d for d in app.documents if str(d.get("id") or "") != doc_id]
        app.render()
        app.toast("Document deleted")

        def worker() -> None:
            try:
                app.client.delete_document(doc_id)
            except RecallAPIError as exc:
                app.documents = prev
                app.toast(exc.message, is_error=True)
                app.render()

        threading.Thread(target=worker, daemon=True).start()

    pending_prs = sum(1 for r in app.reviews if str(r.get("status") or "").lower() == "pending")
    header = ft.Container(
        bgcolor=app.p.surface,
        border=ft.Border.only(bottom=ft.BorderSide(1, app.p.border)),
        padding=ft.Padding.symmetric(horizontal=8, vertical=8),
        content=ft.Row(
            [
                ft.IconButton(icon=ft.Icons.ARROW_BACK, on_click=close),
                ft.Text("Documents & Doc AI", font_family=FONT_SERIF, size=16, weight=ft.FontWeight.BOLD, color=app.p.ink, expand=True),
                ft.TextButton(
                    f"PRs ({pending_prs})",
                    on_click=lambda _: (setattr(app, "documents_open", False), app._open_study_seg("prs")),
                ),
            ]
        ),
    )

    items: List[ft.Control] = []
    if app.doc_busy:
        items.append(status_banner(app.doc_status or "Processing file…", app.p))
    elif app.is_busy("open_docs") and not app.documents:
        items.extend(skeleton_cards(app.p, count=3))

    items.append(
        app._card(
            ft.Column(
                [
                    ft.Text("Upload PDF / Image (Smart Doc AI & Vision)", size=13, weight=ft.FontWeight.W_600, color=app.p.ink),
                    ft.Row([lang_dd, doc_type_dd], spacing=6, wrap=True),
                    ft.Row([extract_mode_dd], spacing=6),
                    instr_f,
                    ft.Row(
                        [
                            ft.FilledButton(
                                "Parse PDF → PR",
                                icon=ft.Icons.UPLOAD_FILE,
                                bgcolor=app.p.accent,
                                color=app._on_primary(),
                                disabled=app.doc_busy,
                                on_click=lambda _: app.pick_and_process_document("pdf_parse", lang_dd.value or "en-IN", doc_type_dd.value or "printed", extract_mode_dd.value or "vision", instr_f.value or ""),
                            ),
                            ft.OutlinedButton(
                                "Save Raw File",
                                disabled=app.doc_busy,
                                on_click=lambda _: app.pick_and_process_document("upload", lang_dd.value or "en-IN", doc_type_dd.value or "printed", extract_mode_dd.value or "vision", instr_f.value or ""),
                            ),
                            ft.OutlinedButton(
                                "Smart Doc AI",
                                disabled=app.doc_busy,
                                on_click=lambda _: app.pick_and_process_document("doc_ai", lang_dd.value or "en-IN", doc_type_dd.value or "printed", extract_mode_dd.value or "vision", instr_f.value or ""),
                            ),
                            ft.OutlinedButton(
                                "Vision / Extract PR",
                                disabled=app.doc_busy,
                                on_click=lambda _: app.pick_and_process_document("extract", lang_dd.value or "en-IN", doc_type_dd.value or "printed", extract_mode_dd.value or "vision", instr_f.value or ""),
                            ),
                        ],
                        wrap=True,
                        spacing=6,
                    ),
                ],
                spacing=8,
            )
        )
    )

    items.append(
        app._card(
            ft.Column(
                [
                    ft.Text("Import from Link", size=13, weight=ft.FontWeight.W_600, color=app.p.ink),
                    url_f,
                    title_f,
                    ft.FilledButton("Import Link", bgcolor=app.p.accent_soft, color=app.p.accent, disabled=app.doc_busy, on_click=import_link),
                ],
                spacing=8,
            )
        )
    )

    if not app.documents:
        items.append(app._card(ft.Text("No uploaded documents yet.", size=12, color=app.p.muted)))
    for d in app.documents:
        did = str(d.get("id") or "")
        items.append(
            app._card(
                ft.Column(
                    [
                        ft.Row(
                            [
                                ft.Text(str(d.get("filename") or d.get("title") or did), size=13, weight=ft.FontWeight.W_600, color=app.p.ink, expand=True, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                                ft.IconButton(icon=ft.Icons.DELETE_OUTLINE, icon_size=15, tooltip="Delete document", on_click=lambda _, _id=did: del_doc(_id)),
                            ]
                        ),
                        ft.Text(f"{d.get('mimeType') or d.get('sourceKind') or 'file'} · {d.get('sizeBytes', 0)} bytes", size=10, color=app.p.muted),
                        ft.Row(
                            [
                                ft.OutlinedButton("Create PR (Auto)", disabled=app.doc_busy, on_click=lambda _, _d=d: extract_existing(_d, "auto")),
                                ft.OutlinedButton("Vision OCR → PR", disabled=app.doc_busy, on_click=lambda _, _d=d: extract_existing(_d, "vision")),
                            ],
                            spacing=6,
                            wrap=True,
                        ),
                    ],
                    spacing=4,
                )
            )
        )

    return ft.Container(
        expand=True,
        bgcolor=app.p.bg,
        content=ft.Column([header, ft.ListView(expand=True, padding=16, spacing=10, controls=items)], spacing=0, expand=True),
    )


# ------------------------------------------------------------------
# Chapter Attachments Manager
# ------------------------------------------------------------------
def build_attachments_view(app: "RecallFletApp", ch: Dict[str, Any]) -> ft.Control:
    cid = str(ch.get("id") or "")
    title = str(ch.get("title") or "Chapter")
    atts = list(app.chapter_attachments or [])
    attached_doc_ids = {str(a.get("documentId") or a.get("document_id") or "") for a in atts}
    available_docs = [d for d in app.documents if str(d.get("id") or "") not in attached_doc_ids]

    def close(_: Any = None) -> None:
        app.reader_attachments_open = False
        app.render()

    def attach(doc_id: str) -> None:
        def _do() -> None:
            app.client.attach_documents(cid, [doc_id])
            app.chapter_attachments = app.client.list_chapter_attachments(cid)

        app._run_bg(f"att:{doc_id}", _do, toast_ok="Attached to chapter")

    def detach(att_id: str) -> None:
        prev = list(app.chapter_attachments)
        app.chapter_attachments = [a for a in app.chapter_attachments if str(a.get("id") or "") != att_id]
        app.render()
        app.toast("Attachment removed")

        def worker() -> None:
            try:
                app.client.remove_chapter_attachment(cid, att_id)
            except RecallAPIError as exc:
                app.chapter_attachments = prev
                app.toast(exc.message, is_error=True)
                app.render()

        threading.Thread(target=worker, daemon=True).start()

    header = ft.Container(
        bgcolor=app.p.surface,
        border=ft.Border.only(bottom=ft.BorderSide(1, app.p.border)),
        padding=ft.Padding.symmetric(horizontal=8, vertical=8),
        content=ft.Row(
            [
                ft.IconButton(icon=ft.Icons.ARROW_BACK, on_click=close),
                ft.Column(
                    [
                        ft.Text("Chapter Attachments", font_family=FONT_SERIF, size=15, weight=ft.FontWeight.BOLD, color=app.p.ink),
                        ft.Text(title, size=11, color=app.p.muted, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                    ],
                    spacing=0,
                    expand=True,
                ),
            ]
        ),
    )

    att_loading = app.is_busy("open_att")
    items: List[ft.Control] = [
        ft.Text(f"Attached ({len(atts)})", size=13, weight=ft.FontWeight.W_600, color=app.p.ink),
    ]
    if att_loading and not atts:
        items.extend(skeleton_cards(app.p, count=2))
    elif not atts:
        items.append(app._card(ft.Text("No attachments yet.", size=12, color=app.p.muted)))
    for a in atts:
        aid = str(a.get("id") or a.get("attachmentId") or "")
        items.append(
            app._card(
                ft.Row(
                    [
                        ft.Icon(ft.Icons.ATTACH_FILE, size=16, color=app.p.accent),
                        ft.Text(str(a.get("filename") or a.get("title") or aid), size=12, color=app.p.ink, expand=True),
                        ft.IconButton(icon=ft.Icons.LINK_OFF, icon_size=16, tooltip="Detach", on_click=lambda _, _id=aid: detach(_id)),
                    ]
                )
            )
        )

    items.append(ft.Text("Attach from Library", size=13, weight=ft.FontWeight.W_600, color=app.p.ink))
    for d in available_docs[:15]:
        did = str(d.get("id") or "")
        items.append(
            app._card(
                ft.Row(
                    [
                        ft.Text(str(d.get("filename") or d.get("title") or did), size=12, color=app.p.ink, expand=True, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                        ft.TextButton("Attach", on_click=lambda _, _id=did: attach(_id)),
                    ]
                )
            )
        )

    return ft.Container(
        expand=True,
        bgcolor=app.p.bg,
        content=ft.Column(
            [
                header,
                *([loading_bar(app.p)] if att_loading else []),
                ft.ListView(expand=True, padding=16, spacing=8, controls=items),
            ],
            spacing=0,
            expand=True,
        ),
    )
