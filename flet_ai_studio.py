"""Modular Sarvam AI Studio, Quiz Player, SM-2 Flashcards, PR Diff, and Math Verifier views for `flet_app.py`."""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING, Any, Dict, List

import flet as ft

from flet_loaders import busy_filled_button, loading_bar, skeleton_cards, status_banner
from recall_client import RecallAPIError
from theme_tokens import (
    FONT_MONO,
    FONT_SERIF,
    RADIUS_MD,
    RADIUS_PILL,
    SUPPORTED_LANGUAGES,
    TRANSLATE_STYLES,
    is_tts_supported,
)

if TYPE_CHECKING:
    from flet_app import RecallFletApp


def _model_options(app: "RecallFletApp") -> List[ft.dropdown.Option]:
    models = app.ai_models or [
        {"id": "sarvam-105b", "label": "Sarvam 105B (Default)"},
        {"id": "sarvam-105b-conversations", "label": "Sarvam 105B Conversations"},
        {"id": "gemma4", "label": "Gemma 4 (Token Factory)"},
        {"id": "glm5.3-flash", "label": "GLM 5.3 Flash (Token Factory)"},
        {"id": "deepseekv4.1-flash-1017", "label": "DeepSeek V4.1 Flash"},
        {"id": "deepseekv4-pro", "label": "DeepSeek V4 Pro"},
    ]
    return [
        ft.dropdown.Option(str(m.get("id")), str(m.get("label") or m.get("id")))
        for m in models
        if m.get("id")
    ]


# ------------------------------------------------------------------
# Chapter AI Studio (all Sarvam tools for the active chapter)
# ------------------------------------------------------------------
def build_ai_studio_view(app: "RecallFletApp", ch: Dict[str, Any]) -> ft.Control:
    cid = str(ch.get("id") or "")
    title = str(ch.get("title") or "Chapter")
    content_md = str(ch.get("content") or ch.get("markdown") or "")

    model_dd = ft.Dropdown(
        label="Token Factory Model",
        value=app.selected_ai_model or "sarvam-105b",
        dense=True,
        expand=True,
        options=_model_options(app),
    )
    lang_dd = ft.Dropdown(
        label="Language",
        value=app.studio_lang or "en-IN",
        dense=True,
        width=155,
        options=[ft.dropdown.Option(code, label) for code, label in SUPPORTED_LANGUAGES],
        on_select=lambda e: (setattr(app, "studio_lang", str(e.control.value or "en-IN")), app.render()),
    )
    quiz_count_dd = ft.Dropdown(
        label="Questions",
        value=str(app.studio_quiz_count),
        dense=True,
        width=100,
        options=[ft.dropdown.Option("3"), ft.dropdown.Option("5"), ft.dropdown.Option("8")],
    )
    fc_count_dd = ft.Dropdown(
        label="Cards",
        value=str(app.studio_fc_count),
        dense=True,
        width=90,
        options=[ft.dropdown.Option("5"), ft.dropdown.Option("8"), ft.dropdown.Option("12")],
    )
    pr_inst_f = app._tf(
        label="Custom PR edit instruction",
        hint_text="e.g. Add bullet summary and key formulas",
    )
    explain_f = app._tf(
        label="Explain focus (optional)",
        hint_text="e.g. Explain this like I'm preparing for viva",
    )
    translit_f = app._tf(
        label="Transliterate text",
        hint_text="e.g. namaste doston / नमस्ते",
        value=title[:60],
    )
    tr_style_dd = ft.Dropdown(
        label="Style",
        value=app.reader_style or "formal",
        dense=True,
        width=150,
        options=[ft.dropdown.Option(code, label) for code, label in TRANSLATE_STYLES],
    )

    def run_studio(label: str, fn: Any, on_success: Any) -> None:
        if app.studio_busy:
            return
        app.selected_ai_model = model_dd.value or "sarvam-105b"
        app.studio_lang = lang_dd.value or "en-IN"
        app.studio_busy = True
        app.studio_busy_label = label
        app.render()

        def worker() -> None:
            try:
                res = fn()
                app.studio_busy = False
                app.studio_busy_label = ""
                on_success(res)
            except RecallAPIError as exc:
                app.studio_busy = False
                app.studio_busy_label = ""
                app.studio_result_title = f"{label} failed"
                app.studio_result_md = f"**Error:** {exc.message}"
                app.render()
                app.toast(exc.message, is_error=True)

        threading.Thread(target=worker, daemon=True).start()

    def gen_quiz(_: Any) -> None:
        cnt = int(quiz_count_dd.value or "5")
        app.studio_quiz_count = cnt
        run_studio(
            "Generating Quiz",
            lambda: app.client.generate_quiz(cid, count=cnt, language=lang_dd.value or "en-IN", model=model_dd.value),
            lambda saved: (
                app.load_workspace(),
                app.start_quiz_player(saved) if isinstance(saved, dict) and saved.get("questions") else app.render(),
                app.toast("AI quiz generated & saved!"),
            ),
        )

    def gen_flashcards(_: Any) -> None:
        cnt = int(fc_count_dd.value or "8")
        app.studio_fc_count = cnt
        run_studio(
            "Generating Flashcards",
            lambda: app.client.generate_flashcards(cid, count=cnt, language=lang_dd.value or "en-IN", model=model_dd.value),
            lambda res: (
                app.load_workspace(),
                setattr(app, "reader_studio", False),
                setattr(app, "reader_chapter", None),
                setattr(app, "active_tab", 2),
                setattr(app, "study_segment", "flashcards"),
                app.render(),
                app.toast(f"Generated {res.get('count', cnt)} SM-2 flashcards!"),
            ),
        )

    def gen_assessment(_: Any) -> None:
        run_studio(
            "Generating Exam Paper",
            lambda: app.client.generate_assessment(cid, mode="quiz", language=lang_dd.value or "en-IN", model=model_dd.value),
            lambda saved: (
                app.load_workspace(),
                setattr(app, "studio_result_title", f"Exam Generated: {saved.get('title', 'Assessment')}"),
                setattr(app, "studio_result_md", f"Saved with **{saved.get('totalMarks', '?')} marks** ({saved.get('timeLimitMin', '?')} min). View it under **Study → Quizzes**."),
                app.render(),
                app.toast("Assessment generated!"),
            ),
        )

    def propose_pr(instruction: str) -> None:
        clean = instruction.strip()
        if not clean:
            app.toast("Enter an edit instruction first", is_error=True)
            return
        run_studio(
            "Proposing AI Edit PR",
            lambda: app.client.propose_edit(cid, clean, model=model_dd.value),
            lambda pr: (
                app.load_workspace(),
                setattr(app, "studio_result_title", "Pull Request Created"),
                setattr(app, "studio_result_md", f"**{pr.get('summary') or 'AI Edit Proposal'}**\n\nStatus: `{pr.get('status', 'pending')}` · Open **Study → PRs** to inspect the diff, run Prism Merge Check, and approve."),
                app.render(),
                app.toast("PR created for review!"),
            ),
        )

    def translate_pr(_: Any) -> None:
        target = lang_dd.value or "hi-IN"
        style = tr_style_dd.value or "formal"
        run_studio(
            "Creating Translation PR",
            lambda: app.client.translate_text(
                content_md[:3500],
                target_language=target,
                style=style,
                chapter_id=cid,
                title=title,
                create_pr=True,
            ),
            lambda pr: (
                app.load_workspace(),
                setattr(app, "studio_result_title", f"Translation PR ({target})"),
                setattr(app, "studio_result_md", f"**{pr.get('summary') or 'Translation proposal'}**\n\nOpen **Study → PRs** to review diff & merge."),
                app.render(),
                app.toast("Translation PR created!"),
            ),
        )

    def explain(_: Any) -> None:
        chosen_model = "glm5.3-flash" if app.explain_fast else (model_dd.value or "sarvam-105b")
        run_studio(
            "Explaining Chapter",
            lambda: app.client.explain_chapter(cid, explain_f.value or "Key concepts clearly", target_language=lang_dd.value or "hi-IN", model=chosen_model),
            lambda res: (
                setattr(app, "studio_result_title", f"Explanation ({res.get('language_label') or res.get('language', '')})"),
                setattr(app, "studio_result_md", str(res.get("explanation") or "")),
                app.render(),
            ),
        )

    def prism_triage(_: Any) -> None:
        def _fmt(res: Dict[str, Any]) -> str:
            lines = [f"- **{k.replace('_', ' ').title()}:** `{v}`" for k, v in res.items() if k not in ("raw",)]
            return "\n".join(lines) or str(res)

        run_studio(
            "Running Prism Triage",
            lambda: app.client.prism_triage_chapter(cid),
            lambda res: (
                setattr(app, "studio_result_title", "Sarvam Prism Chapter Triage"),
                setattr(app, "studio_result_md", _fmt(res)),
                app.render(),
            ),
        )

    def extract_structure(use_ai: bool) -> None:
        def _fmt(res: Dict[str, Any]) -> str:
            topics = res.get("topics") or []
            warnings = res.get("warnings") or []
            out = [
                f"**Engine:** `{res.get('engine', 'heuristic')}` · **{len(topics)} topics** · **{res.get('tables_count', 0)} tables** · **{res.get('formulas_count', 0)} formulas** · **{len(res.get('datasets') or [])} datasets**"
            ]
            if warnings:
                out.append("\n### Validation Warnings")
                for w in warnings:
                    msg = w.get("message") if isinstance(w, dict) else str(w)
                    out.append(f"- ⚠️ {msg}")
            if topics:
                out.append("\n### Extracted Topics")
                for t in topics[:12]:
                    out.append(f"- **{t.get('code') or t.get('kind', 'topic')}**: {t.get('label') or t.get('title', '')}")
            return "\n".join(out)

        run_studio(
            "Extracting Structure (AI)" if use_ai else "Parsing Structure (Local)",
            lambda: app.client.extract_structure(cid, use_ai=use_ai, model=model_dd.value),
            lambda res: (
                app.load_workspace(),
                setattr(app, "studio_result_title", "Document Structure & Validation"),
                setattr(app, "studio_result_md", _fmt(res)),
                app.render(),
            ),
        )

    def identify_lang(_: Any) -> None:
        run_studio(
            "Detecting Language",
            lambda: app.client.identify_language(content_md[:1000] or title, chapter_id=cid),
            lambda res: (
                app.load_workspace(),
                setattr(app, "studio_result_title", "Language ID"),
                setattr(app, "studio_result_md", f"**Detected:** `{res.get('language_label') or res.get('language_code')}` (`{res.get('language_code', '')}`)"),
                app.render(),
            ),
        )

    def do_transliterate(_: Any) -> None:
        txt = (translit_f.value or "").strip()
        if not txt:
            app.toast("Enter text to transliterate", is_error=True)
            return
        run_studio(
            "Transliterating",
            lambda: app.client.transliterate(txt, target_language=lang_dd.value or "hi-IN"),
            lambda res: (
                setattr(app, "studio_result_title", "Transliterated Script"),
                setattr(app, "studio_result_md", str(res.get("transliterated_text") or res.get("output") or res.get("text") or res)),
                app.render(),
            ),
        )

    header = ft.Container(
        bgcolor=app.p.surface,
        border=ft.Border.only(bottom=ft.BorderSide(1, app.p.border)),
        padding=ft.Padding.symmetric(horizontal=8, vertical=8),
        content=ft.Row(
            [
                ft.IconButton(
                    icon=ft.Icons.ARROW_BACK,
                    on_click=lambda _: (setattr(app, "reader_studio", False), app.render()),
                ),
                ft.Column(
                    [
                        ft.Text("AI Studio", font_family=FONT_SERIF, size=16, weight=ft.FontWeight.BOLD, color=app.p.ink),
                        ft.Text(title, size=11, color=app.p.muted, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                    ],
                    spacing=0,
                    expand=True,
                ),
                app._pill("Sarvam AI", app.p.accent, app.p.accent_soft),
            ],
            spacing=4,
        ),
    )

    items: List[ft.Control] = []
    if app.studio_result_md:
        items.append(
            app._card(
                ft.Column(
                    [
                        ft.Row(
                            [
                                ft.Text(app.studio_result_title or "Result", size=14, weight=ft.FontWeight.W_600, color=app.p.accent, expand=True),
                                ft.IconButton(
                                    icon=ft.Icons.CLOSE,
                                    icon_size=16,
                                    on_click=lambda _: (setattr(app, "studio_result_md", ""), app.render()),
                                ),
                            ]
                        ),
                        ft.Markdown(
                            app.studio_result_md,
                            selectable=True,
                            soft_line_break=True,
                            extension_set=ft.MarkdownExtensionSet.GITHUB_WEB,
                            md_style_sheet=app._markdown_style_sheet(),
                        ),
                    ],
                    spacing=6,
                )
            )
        )

    explain_badge_text = "glm5.3-flash" if app.explain_fast else (model_dd.value or "sarvam-105b")
    explain_lang_tts_ok = is_tts_supported(app.studio_lang or "en-IN")
    items.extend(
        [
            app._card(
                ft.Column(
                    [
                        ft.Row([model_dd, lang_dd], spacing=8),
                        ft.Text("Create Study Assets (Sarvam 105B / Token Factory)", size=13, weight=ft.FontWeight.W_600, color=app.p.ink),
                        ft.Row(
                            [
                                quiz_count_dd,
                                ft.FilledButton("Generate Quiz", bgcolor=app.p.accent, color=app._on_primary(), disabled=app.studio_busy, on_click=gen_quiz, expand=True),
                            ],
                            spacing=8,
                        ),
                        ft.Row(
                            [
                                fc_count_dd,
                                ft.FilledButton("Generate Flashcards", bgcolor=app.p.accent, color=app._on_primary(), disabled=app.studio_busy, on_click=gen_flashcards, expand=True),
                            ],
                            spacing=8,
                        ),
                        ft.OutlinedButton("Generate Full Exam Assessment", icon=ft.Icons.ASSIGNMENT_OUTLINED, disabled=app.studio_busy, on_click=gen_assessment),
                    ],
                    spacing=8,
                )
            ),
            app._card(
                ft.Column(
                    [
                        ft.Text("Propose AI Edit PR (Safe Diff + Revert)", size=13, weight=ft.FontWeight.W_600, color=app.p.ink),
                        ft.Row(
                            [
                                ft.OutlinedButton("Simplify", disabled=app.studio_busy, on_click=lambda _: propose_pr("Simplify wording for easy revision while keeping every fact and formula.")),
                                ft.OutlinedButton("Structure", disabled=app.studio_busy, on_click=lambda _: propose_pr("Reorganize with clean headings, bullet points, and bold key terms.")),
                                ft.OutlinedButton("Add Examples", disabled=app.studio_busy, on_click=lambda _: propose_pr("Add one concrete worked example for each key concept.")),
                            ],
                            wrap=True,
                            spacing=6,
                        ),
                        pr_inst_f,
                        ft.FilledButton("Propose Custom PR", bgcolor=app.p.accent, color=app._on_primary(), disabled=app.studio_busy, on_click=lambda _: propose_pr(pr_inst_f.value or "")),
                    ],
                    spacing=8,
                )
            ),
            app._card(
                ft.Column(
                    [
                        ft.Row(
                            [
                                ft.Text("Explain, Translate PR & Prism Tools", size=13, weight=ft.FontWeight.W_600, color=app.p.ink, expand=True),
                                app._pill(explain_badge_text, app.p.accent, app.p.accent_soft),
                            ],
                            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        ),
                        explain_f,
                        ft.Checkbox(
                            label="Fast mode (glm5.3-flash)",
                            value=app.explain_fast,
                            on_change=lambda e: (setattr(app, "explain_fast", bool(e.control.value)), app.render()),
                        ),
                        ft.Row(
                            [
                                ft.FilledButton("Explain", bgcolor=app.p.accent, color=app._on_primary(), disabled=app.studio_busy, on_click=explain, expand=True),
                                ft.OutlinedButton("Prism Triage", disabled=app.studio_busy, on_click=prism_triage, expand=True),
                            ],
                            spacing=8,
                        ),
                        ft.Row(
                            [
                                ft.OutlinedButton("Extract Structure (AI)", disabled=app.studio_busy, on_click=lambda _: extract_structure(True), expand=True),
                                ft.OutlinedButton("Local Parse", disabled=app.studio_busy, on_click=lambda _: extract_structure(False)),
                            ],
                            spacing=8,
                        ),
                        ft.Row([tr_style_dd, ft.OutlinedButton("Translate as PR", disabled=app.studio_busy, on_click=translate_pr, expand=True)], spacing=8),
                        ft.Row(
                            [
                                ft.OutlinedButton("Detect Language", disabled=app.studio_busy, on_click=identify_lang, expand=True),
                                ft.OutlinedButton(
                                    "Read Aloud (TTS)" if explain_lang_tts_ok else "TTS N/A (11 langs)",
                                    icon=ft.Icons.VOLUME_UP_OUTLINED,
                                    disabled=app.studio_busy or not explain_lang_tts_ok,
                                    tooltip="Read aloud with Bulbul TTS" if explain_lang_tts_ok else "Bulbul TTS supports 11 languages; translation & chat still work.",
                                    on_click=lambda _: app.play_tts_text(content_md[:1200], lang_dd.value or "en-IN"),
                                    expand=True,
                                ),
                            ],
                            spacing=8,
                        ),
                        ft.OutlinedButton("Open Topics & Learning Packs", icon=ft.Icons.LIST_ALT, on_click=lambda _: app.open_chapter_topics()),
                        ft.Row([ft.Container(content=translit_f, expand=True), ft.IconButton(icon=ft.Icons.TEXT_FIELDS, tooltip="Transliterate", icon_color=app.p.accent, disabled=app.studio_busy, on_click=do_transliterate)], spacing=4),
                    ],
                    spacing=8,
                )
            ),
        ]
    )

    top_controls: List[ft.Control] = [header]
    if app.studio_busy:
        top_controls.append(loading_bar(app.p))
        top_controls.append(
            ft.Container(
                padding=ft.Padding.only(left=16, right=16, top=8),
                content=status_banner(f"{app.studio_busy_label}…", app.p),
            )
        )
    top_controls.append(ft.ListView(expand=True, padding=16, spacing=12, controls=items))
    return ft.Container(
        expand=True,
        bgcolor=app.p.bg,
        content=ft.Column(top_controls, spacing=0, expand=True),
    )


# ------------------------------------------------------------------
# Interactive MCQ Quiz Player
# ------------------------------------------------------------------
def build_quiz_player_view(app: "RecallFletApp") -> ft.Control:
    quiz = app.active_quiz or {}
    questions = list(quiz.get("questions") or [])
    total = len(questions)
    idx = max(0, min(app.quiz_index, max(0, total - 1)))
    answers = app.quiz_answers

    def close_player(_: Any = None) -> None:
        app.active_quiz = None
        app.quiz_answers = {}
        app.quiz_index = 0
        app.quiz_submitted = False
        app.render()

    header = ft.Container(
        bgcolor=app.p.surface,
        border=ft.Border.only(bottom=ft.BorderSide(1, app.p.border)),
        padding=ft.Padding.symmetric(horizontal=8, vertical=8),
        content=ft.Row(
            [
                ft.IconButton(icon=ft.Icons.ARROW_BACK, on_click=close_player),
                ft.Text(str(quiz.get("title") or "Quiz"), font_family=FONT_SERIF, size=16, weight=ft.FontWeight.BOLD, color=app.p.ink, expand=True, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                app._pill(f"{idx + 1}/{total}" if total else "0/0", app.p.accent, app.p.accent_soft),
            ]
        ),
    )

    if not questions:
        return ft.Container(
            expand=True,
            bgcolor=app.p.bg,
            content=ft.Column([header, ft.Container(padding=16, content=ft.Text("Quiz has no questions.", color=app.p.muted))]),
        )

    score = sum(1 for i, q in enumerate(questions) if answers.get(i) == q.get("answer_index"))

    if app.quiz_submitted:
        pct = round((score / total) * 100) if total else 0
        summary_cards = [
            app._card(
                ft.Column(
                    [
                        ft.Text("Quiz Complete", font_family=FONT_SERIF, size=20, weight=ft.FontWeight.BOLD, color=app.p.ink),
                        ft.Text(f"{score} / {total} ({pct}%)", font_family=FONT_MONO, size=34, weight=ft.FontWeight.BOLD, color=app.p.accent),
                        ft.FilledButton("Back to Quizzes", bgcolor=app.p.accent, color=app._on_primary(), on_click=close_player),
                    ],
                    horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                    spacing=10,
                ),
                padding=22,
            )
        ]
        for i, q in enumerate(questions):
            picked = answers.get(i)
            correct_idx = q.get("answer_index")
            ok = picked == correct_idx
            opts = q.get("options") or []
            correct_txt = opts[correct_idx] if isinstance(correct_idx, int) and 0 <= correct_idx < len(opts) else "?"
            summary_cards.append(
                app._card(
                    ft.Column(
                        [
                            ft.Row([app._pill("Correct" if ok else "Review", app.p.add_ink if ok else app.p.del_ink, app.p.add_bg if ok else app.p.del_bg)]),
                            ft.Text(f"Q{i + 1}. {q.get('question', '')}", size=13, weight=ft.FontWeight.W_600, color=app.p.ink),
                            ft.Text(f"Answer: {correct_txt}", size=12, color=app.p.accent),
                            ft.Text(str(q.get("explanation") or ""), size=11, color=app.p.muted),
                        ],
                        spacing=4,
                    )
                )
            )
        return ft.Container(
            expand=True,
            bgcolor=app.p.bg,
            content=ft.Column([header, ft.ListView(expand=True, padding=16, spacing=10, controls=summary_cards)], spacing=0, expand=True),
        )

    q = questions[idx]
    opts = list(q.get("options") or [])
    picked = answers.get(idx)
    correct_idx = q.get("answer_index")

    def pick(opt_i: int) -> None:
        app.quiz_answers[idx] = opt_i
        app.render()

    opt_controls: List[ft.Control] = []
    for oi, opt_text in enumerate(opts):
        is_picked = picked == oi
        if picked is not None:
            if oi == correct_idx:
                bg, border_c, fg = app.p.add_bg, app.p.add_ink, app.p.add_ink
            elif is_picked:
                bg, border_c, fg = app.p.del_bg, app.p.del_ink, app.p.del_ink
            else:
                bg, border_c, fg = app.p.surface, app.p.border, app.p.muted
        else:
            bg, border_c, fg = app.p.surface, app.p.border, app.p.ink
        opt_controls.append(
            ft.Container(
                padding=12,
                bgcolor=bg,
                border=ft.Border.all(1.5 if (is_picked or (picked is not None and oi == correct_idx)) else 1, border_c),
                border_radius=RADIUS_MD,
                ink=(picked is None),
                on_click=None if picked is not None else (lambda _, _i=oi: pick(_i)),
                content=ft.Text(f"{chr(65 + oi)}.  {opt_text}", size=13, color=fg),
            )
        )

    explanation_box: Optional[ft.Control] = None
    if picked is not None and q.get("explanation"):
        ok = picked == correct_idx
        explanation_box = app._card(
            ft.Column(
                [
                    ft.Text("Correct!" if ok else "Not quite", size=12, weight=ft.FontWeight.W_600, color=app.p.add_ink if ok else app.p.del_ink),
                    ft.Text(str(q.get("explanation")), size=12, color=app.p.ink),
                ],
                spacing=4,
            )
        )

    def submit_quiz(_: Any) -> None:
        if app.is_busy("quiz_submit"):
            return
        final_score = sum(1 for i, qq in enumerate(questions) if app.quiz_answers.get(i) == qq.get("answer_index"))
        app.quiz_submitted = True
        qid = str(quiz.get("id") or "")
        if not qid:
            app.render()
            return

        def _do() -> None:
            app.client.score_quiz(qid, final_score, total)
            app.refresh_quizzes()

        app._run_bg("quiz_submit", _do, toast_ok=f"Score saved: {final_score} / {total}")

    nav_btns: List[ft.Control] = [
        ft.OutlinedButton("Prev", disabled=idx == 0, on_click=lambda _: (setattr(app, "quiz_index", max(0, idx - 1)), app.render())),
    ]
    if idx < total - 1:
        nav_btns.append(
            ft.FilledButton("Next", bgcolor=app.p.accent, color=app._on_primary(), on_click=lambda _: (setattr(app, "quiz_index", idx + 1), app.render()))
        )
    else:
        nav_btns.append(
            busy_filled_button("Finish & Save Score", "Saving score…", app.is_busy("quiz_submit"), submit_quiz, app.p, app._on_primary())
        )

    return ft.Container(
        expand=True,
        bgcolor=app.p.bg,
        content=ft.Column(
            [
                header,
                ft.ListView(
                    expand=True,
                    padding=16,
                    spacing=10,
                    controls=[
                        ft.Text(f"Question {idx + 1}", size=11, weight=ft.FontWeight.W_600, color=app.p.muted),
                        ft.Text(str(q.get("question") or ""), font_family=FONT_SERIF, size=18, weight=ft.FontWeight.W_600, color=app.p.ink),
                        *opt_controls,
                        *([explanation_box] if explanation_box is not None else []),
                        ft.Row(nav_btns, alignment=ft.MainAxisAlignment.SPACE_BETWEEN),
                    ],
                ),
            ],
            spacing=0,
            expand=True,
        ),
    )


# ------------------------------------------------------------------
# SM-2 Flashcards Section
# ------------------------------------------------------------------
def build_flashcards_section(app: "RecallFletApp") -> List[ft.Control]:
    cards_src = app.due_flashcards if app.fc_due_only else app.flashcards
    controls: List[ft.Control] = [
        ft.Row(
            [
                ft.OutlinedButton(
                    f"Due ({len(app.due_flashcards)})",
                    on_click=lambda _: (setattr(app, "fc_due_only", True), setattr(app, "fc_index", 0), setattr(app, "fc_flipped", False), app.render()),
                    style=ft.ButtonStyle(color=app.p.accent if app.fc_due_only else app.p.muted),
                ),
                ft.OutlinedButton(
                    f"All ({len(app.flashcards)})",
                    on_click=lambda _: (setattr(app, "fc_due_only", False), setattr(app, "fc_index", 0), setattr(app, "fc_flipped", False), app.render()),
                    style=ft.ButtonStyle(color=app.p.accent if not app.fc_due_only else app.p.muted),
                ),
                ft.FilledButton(
                    "+ Generate",
                    bgcolor=app.p.accent,
                    color=app._on_primary(),
                    on_click=lambda _: app._open_generate_flashcards_dialog(),
                ),
            ],
            spacing=6,
            wrap=True,
        )
    ]

    if not cards_src:
        controls.append(app._card(ft.Text("No cards here right now! Tap + Generate to create SM-2 cards from any chapter.", size=13, color=app.p.muted)))
        return controls

    idx = max(0, min(app.fc_index, len(cards_src) - 1))
    card = cards_src[idx]
    cid = str(card.get("id") or "")
    front = str(card.get("front") or "")
    back = str(card.get("back") or "")
    ctype = str(card.get("cardType") or "concept")

    def rate(rating: str) -> None:
        app.fc_flipped = False
        target_list = app.due_flashcards if app.fc_due_only else app.flashcards
        removed = [c for c in target_list if str(c.get("id") or "") == cid]
        if app.fc_due_only:
            app.due_flashcards = [c for c in app.due_flashcards if str(c.get("id") or "") != cid]
        if app.fc_index >= max(1, len(app.due_flashcards if app.fc_due_only else app.flashcards)):
            app.fc_index = 0
        app.render()
        app.toast(f"Rated {rating.capitalize()}")

        def worker() -> None:
            try:
                app.client.review_flashcard(cid, rating)
                app.refresh_flashcards()
            except RecallAPIError as exc:
                if app.fc_due_only and removed:
                    app.due_flashcards.insert(0, removed[0])
                app.toast(exc.message, is_error=True)
            app.render()

        threading.Thread(target=worker, daemon=True).start()

    def delete_card(_: Any) -> None:
        prev_all = list(app.flashcards)
        prev_due = list(app.due_flashcards)
        app.flashcards = [c for c in app.flashcards if str(c.get("id") or "") != cid]
        app.due_flashcards = [c for c in app.due_flashcards if str(c.get("id") or "") != cid]
        app.fc_flipped = False
        app.fc_index = 0
        app.render()
        app.toast("Flashcard deleted")

        def worker() -> None:
            try:
                app.client.delete_flashcard(cid)
                app.refresh_flashcards()
            except RecallAPIError as exc:
                app.flashcards = prev_all
                app.due_flashcards = prev_due
                app.toast(exc.message, is_error=True)
            app.render()

        threading.Thread(target=worker, daemon=True).start()

    controls.append(
        app._card(
            ft.Column(
                [
                    ft.Row(
                        [
                            app._pill(ctype, app.p.accent, app.p.accent_soft),
                            ft.Text(f"{idx + 1} / {len(cards_src)}", size=11, color=app.p.muted, expand=True),
                            ft.IconButton(icon=ft.Icons.DELETE_OUTLINE, icon_size=16, icon_color=app.p.muted, tooltip="Delete card", on_click=delete_card),
                        ]
                    ),
                    ft.Text("ANSWER" if app.fc_flipped else "QUESTION (tap to flip)", size=10, weight=ft.FontWeight.W_600, color=app.p.muted),
                    ft.Text(back if app.fc_flipped else front, font_family=FONT_SERIF, size=18, color=app.p.ink),
                ],
                spacing=10,
            ),
            padding=20,
            on_click=lambda _: (setattr(app, "fc_flipped", not app.fc_flipped), app.render()),
        )
    )

    if app.fc_flipped:
        rate_style = ft.ButtonStyle(padding=ft.Padding.symmetric(horizontal=4, vertical=10))
        controls.append(
            ft.Row(
                [
                    ft.FilledButton("Again", bgcolor=app.p.del_bg, color=app.p.del_ink, expand=True, style=rate_style, on_click=lambda _: rate("again")),
                    ft.FilledButton("Hard", bgcolor=app.p.amber_soft, color=app.p.amber, expand=True, style=rate_style, on_click=lambda _: rate("hard")),
                    ft.FilledButton("Good", bgcolor=app.p.accent_soft, color=app.p.accent, expand=True, style=rate_style, on_click=lambda _: rate("good")),
                    ft.FilledButton("Easy", bgcolor=app.p.add_bg, color=app.p.add_ink, expand=True, style=rate_style, on_click=lambda _: rate("easy")),
                ],
                spacing=6,
            )
        )
    else:
        controls.append(
            ft.Row(
                [
                    ft.OutlinedButton("Prev", disabled=idx == 0, on_click=lambda _: (setattr(app, "fc_index", max(0, idx - 1)), app.render())),
                    ft.FilledButton("Flip Card", bgcolor=app.p.accent, color=app._on_primary(), on_click=lambda _: (setattr(app, "fc_flipped", True), app.render())),
                    ft.OutlinedButton("Next", disabled=idx >= len(cards_src) - 1, on_click=lambda _: (setattr(app, "fc_index", idx + 1), app.render())),
                ],
                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
            )
        )

    return controls


# ------------------------------------------------------------------
# PR Diff Viewer + Sarvam Prism Merge Risk Check
# ------------------------------------------------------------------
def build_pr_detail_view(app: "RecallFletApp") -> ft.Control:
    pr = app.active_pr or {}
    pid = str(pr.get("id") or "")
    status = str(pr.get("status") or "pending").lower()
    diff = pr.get("diff") or {}
    rows = list(diff.get("rows") or [])
    adds = int(diff.get("additions") or 0)
    dels = int(diff.get("deletions") or 0)

    def run_prism_check(_: Any) -> None:
        if app.pr_prism_busy:
            return
        app.pr_prism_busy = True
        app.render()

        def worker() -> None:
            try:
                res = app.client.prism_review_pr(pid)
                app.pr_prism_result = "\n".join(f"- **{k.replace('_', ' ').title()}:** `{v}`" for k, v in res.items())
            except RecallAPIError as exc:
                app.pr_prism_result = f"**Error:** {exc.message}"
            app.pr_prism_busy = False
            app.render()

        threading.Thread(target=worker, daemon=True).start()

    def close(_: Any = None) -> None:
        app.active_pr = None
        app.pr_prism_result = ""
        app.pr_prism_busy = False
        app.pr_editing = False
        app.render()

    header = ft.Container(
        bgcolor=app.p.surface,
        border=ft.Border.only(bottom=ft.BorderSide(1, app.p.border)),
        padding=ft.Padding.symmetric(horizontal=8, vertical=8),
        content=ft.Row(
            [
                ft.IconButton(icon=ft.Icons.ARROW_BACK, on_click=close),
                ft.Text(str(pr.get("title") or pid), font_family=FONT_SERIF, size=15, weight=ft.FontWeight.BOLD, color=app.p.ink, expand=True, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                app._pill(status.upper(), app.p.amber if status == "pending" else (app.p.add_ink if status in ("approved", "merged") else app.p.del_ink), app.p.amber_soft if status == "pending" else (app.p.add_bg if status in ("approved", "merged") else app.p.del_bg)),
            ]
        ),
    )

    if app.pr_editing:
        sum_f = app._tf(label="PR summary", value=str(pr.get("summary") or ""))
        draft_f = app._tf(label="Proposed Markdown draft", value=str(pr.get("proposedContent") or ""), multiline=True, min_lines=14, max_lines=30)

        def save_draft(_: Any) -> None:
            if app.is_busy("pr_draft"):
                return
            summary_val = sum_f.value or ""
            draft_val = draft_f.value or ""

            def _do() -> None:
                updated = app.client.update_review(pid, proposed_content=draft_val, summary=summary_val)
                app.active_pr = updated if isinstance(updated, dict) and updated.get("id") else {**pr, "proposedContent": draft_val, "summary": summary_val}
                app.pr_editing = False
                app.refresh_reviews()

            app._run_bg("pr_draft", _do, toast_ok="PR draft updated")

        return ft.Container(
            expand=True,
            bgcolor=app.p.bg,
            content=ft.Column(
                [
                    header,
                    *([loading_bar(app.p)] if app.is_busy("pr_draft") else []),
                    ft.ListView(
                        expand=True,
                        padding=16,
                        spacing=10,
                        controls=[
                            sum_f,
                            draft_f,
                            ft.Row(
                                [
                                    ft.OutlinedButton("Cancel", disabled=app.is_busy("pr_draft"), on_click=lambda _: (setattr(app, "pr_editing", False), app.render())),
                                    busy_filled_button("Save Draft", "Saving…", app.is_busy("pr_draft"), save_draft, app.p, app._on_primary()),
                                ],
                                spacing=8,
                            ),
                        ],
                    ),
                ],
                spacing=0,
                expand=True,
            ),
        )

    actions: List[ft.Control] = [
        ft.OutlinedButton("Prism Risk Check", icon=ft.Icons.VERIFIED_OUTLINED, disabled=app.pr_prism_busy, on_click=run_prism_check)
    ]
    if status == "pending":
        actions.insert(0, ft.FilledButton("Approve & Merge", bgcolor=app.p.accent, color=app._on_primary(), on_click=lambda _: (app._pr_action("merge", pid), close())))
        actions.insert(1, ft.OutlinedButton("Edit Draft", icon=ft.Icons.EDIT_OUTLINED, on_click=lambda _: (setattr(app, "pr_editing", True), app.render())))
        actions.append(ft.OutlinedButton("Reject", on_click=lambda _: (app._pr_action("reject", pid), close())))
    elif status in ("approved", "merged"):
        actions.insert(0, ft.OutlinedButton("Revert Merge", on_click=lambda _: (app._pr_action("revert", pid), close())))

    formula_flags = list(pr.get("formulaFlags") or [])
    flagged_lines: Dict[int, str] = {}
    for ff in formula_flags:
        try:
            ln = int(ff.get("line") or 0)
            sev = str(ff.get("severity") or "warning")
            if ln > 0 and (ln not in flagged_lines or sev == "error"):
                flagged_lines[ln] = sev
        except (TypeError, ValueError):
            continue

    diff_lines: List[ft.Control] = []
    add_cursor = 0
    for row in rows[:120]:
        rtype = str(row.get("type") or "context")
        txt = str(row.get("text") or "")
        if rtype in ("add", "context"):
            add_cursor += 1
        row_sev = flagged_lines.get(add_cursor) if rtype in ("add", "context") else None
        prefix = "+" if rtype == "add" else ("-" if rtype == "remove" else " ")
        if row_sev == "error":
            bg, fg = app.p.del_bg, app.p.del_ink
        elif row_sev == "warning":
            bg, fg = app.p.amber_soft, app.p.amber
        else:
            bg = app.p.add_bg if rtype == "add" else (app.p.del_bg if rtype == "remove" else app.p.surface)
            fg = app.p.add_ink if rtype == "add" else (app.p.del_ink if rtype == "remove" else app.p.ink)
        diff_lines.append(
            ft.Container(
                bgcolor=bg,
                padding=ft.Padding.symmetric(horizontal=8, vertical=2),
                content=ft.Text(f"{prefix} {txt}", font_family=FONT_MONO, size=11, color=fg, selectable=True),
            )
        )

    body_items: List[ft.Control] = [
        app._card(
            ft.Column(
                [
                    ft.Text(str(pr.get("summary") or ""), size=13, weight=ft.FontWeight.W_600, color=app.p.ink),
                    ft.Text(str(pr.get("rationale") or ""), size=12, color=app.p.muted),
                    ft.Row([
                        app._pill(f"+{adds}", app.p.add_ink, app.p.add_bg),
                        app._pill(f"-{dels}", app.p.del_ink, app.p.del_bg),
                        app._pill(f"sha:{str(pr.get('base_sha256') or 'new')[:8]}", app.p.muted, app.p.sidebar),
                    ], spacing=6, wrap=True),
                    ft.Row(actions, wrap=True, spacing=6),
                ],
                spacing=8,
            )
        )
    ]
    page_cov = pr.get("pageCoverage") or {}
    if page_cov.get("has_gaps") and page_cov.get("message"):
        body_items.append(
            app._card(
                ft.Row(
                    [
                        ft.Icon(ft.Icons.WARNING_AMBER_ROUNDED, size=18, color=app.p.amber),
                        ft.Text(str(page_cov["message"]), size=12, color=app.p.amber, expand=True),
                    ],
                    spacing=8,
                )
            )
        )
    src_doc = pr.get("sourceDocument") or {}
    if src_doc.get("id"):
        src_url = f"{app.client.base_url.rstrip('/')}{src_doc.get('url') or ''}"
        src_controls: List[ft.Control] = [
            ft.Row(
                [
                    ft.Icon(ft.Icons.DESCRIPTION_OUTLINED, size=16, color=app.p.accent),
                    ft.Text(f"Source: {src_doc.get('filename') or 'document'}", size=12, weight=ft.FontWeight.W_600, color=app.p.ink, expand=True, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                    ft.TextButton("Open original", url=src_url),
                ],
                spacing=6,
            )
        ]
        preview_bytes = app.pr_source_preview_bytes.get(str(src_doc["id"]))
        if preview_bytes and str(src_doc.get("mimeType") or "").startswith("image/"):
            src_controls.append(
                ft.Image(src=preview_bytes, fit=ft.BoxFit.CONTAIN, height=240, border_radius=RADIUS_MD)
            )
        body_items.append(app._card(ft.Column(src_controls, spacing=6)))

    key_pts = pr.get("keyPoints") or {}
    kp_formulas = list(key_pts.get("formulas") or [])
    kp_defs = list(key_pts.get("definitions") or [])
    kp_warns = list(key_pts.get("warnings") or [])
    if kp_formulas or kp_defs or kp_warns:
        kp_md_parts: List[str] = []
        if kp_formulas:
            kp_md_parts.append("**Formulas**\n" + "\n".join(f"- {f}" for f in kp_formulas))
        if kp_defs:
            kp_md_parts.append("**Definitions & Takeaways**\n" + "\n".join(f"- {d}" for d in kp_defs))
        if kp_warns:
            kp_md_parts.append("**Review Warnings**\n" + "\n".join(f"- {w}" for w in kp_warns))
        body_items.append(
            app._card(
                ft.Column(
                    [
                        ft.Text("Key Points & Formulas", size=13, weight=ft.FontWeight.W_600, color=app.p.accent),
                        ft.Markdown("\n\n".join(kp_md_parts), soft_line_break=True, selectable=True, md_style_sheet=app._markdown_style_sheet()),
                    ],
                    spacing=4,
                )
            )
        )
    if formula_flags:
        flag_lines = [
            f"- **Line {ff.get('line')} ({ff.get('page_ref', 'Page 1')}):** `{ff.get('formula', '')}` — {ff.get('reason', '')}"
            for ff in formula_flags[:12]
        ]
        body_items.append(
            app._card(
                ft.Column(
                    [
                        ft.Text(f"Formula Checks ({len(formula_flags)})", size=13, weight=ft.FontWeight.W_600, color=app.p.amber),
                        ft.Markdown("\n".join(flag_lines), soft_line_break=True, md_style_sheet=app._markdown_style_sheet()),
                    ],
                    spacing=4,
                )
            )
        )
    if app.pr_prism_busy:
        body_items.append(app._card(ft.Row([ft.ProgressRing(width=16, height=16, stroke_width=2), ft.Text("Running Sarvam Prism check...", size=12, color=app.p.muted)], spacing=8)))
    if app.pr_prism_result:
        body_items.append(app._card(ft.Column([
            ft.Text("Sarvam Prism Merge Check", size=13, weight=ft.FontWeight.W_600, color=app.p.accent),
            ft.Markdown(app.pr_prism_result, soft_line_break=True, md_style_sheet=app._markdown_style_sheet()),
        ], spacing=4)))
    body_items.append(app._card(ft.Column(diff_lines or [ft.Text("No diff lines.", size=12, color=app.p.muted)], spacing=0), padding=6))

    pr_loading = app.is_busy("open_pr")
    if pr_loading:
        body_items = [*skeleton_cards(app.p, count=3)]
    return ft.Container(
        expand=True,
        bgcolor=app.p.bg,
        content=ft.Column(
            [
                header,
                *([loading_bar(app.p)] if pr_loading else []),
                ft.ListView(expand=True, padding=16, spacing=10, controls=body_items),
            ],
            spacing=0,
            expand=True,
        ),
    )


# ------------------------------------------------------------------
# Python Math & Stats Verifier Card (in More tab)
# ------------------------------------------------------------------
def build_math_verifier_card(app: "RecallFletApp") -> ft.Control:
    expr_f = app._tf(
        label="Numbers (comma-sep) or expression",
        value=app.math_input,
        hint_text="e.g. 12, 15, 18, 22 OR (15+20)/2",
        max_lines=1,
        expand=True,
    )

    def verify(_: Any = None) -> None:
        raw = (expr_f.value or "").strip()
        if not raw or app.is_busy("math"):
            return
        app.math_input = raw
        nums = None
        if "," in raw:
            try:
                nums = [float(x.strip()) for x in raw.split(",") if x.strip()]
            except ValueError:
                app.toast("Enter valid numbers or expression", is_error=True)
                return

        def _do() -> None:
            res = app.client.validate_math(numbers=nums) if nums is not None else app.client.validate_math(expression=raw)
            app.math_result = " · ".join(f"{k}: {v}" for k, v in res.items() if k not in ("sorted", "frequencies"))

        app._run_bg("math", _do)

    expr_f.on_submit = verify

    actions: List[ft.Control] = [
        busy_filled_button("Verify", "Verifying…", app.is_busy("math"), verify, app.p, app._on_primary(), icon=ft.Icons.CALCULATE_OUTLINED),
    ]
    if app.math_result or app.math_input:
        actions.append(
            ft.TextButton("Clear", disabled=app.is_busy("math"), on_click=lambda _: (setattr(app, "math_input", ""), setattr(app, "math_result", ""), app.render()))
        )

    controls: List[ft.Control] = [
        ft.Text("Python Math & Stats Verifier", size=14, weight=ft.FontWeight.W_600, color=app.p.ink),
        ft.Row([expr_f]),
        ft.Row(actions, spacing=8, tight=True),
    ]
    if app.math_result:
        controls.append(ft.Text(app.math_result, font_family=FONT_MONO, size=11, color=app.p.accent, selectable=True))
    return app._card(ft.Column(controls, spacing=8, tight=True))
