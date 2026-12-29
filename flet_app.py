"""Recall Android (Flet) — Full-parity Material 3 mobile app backed by `app_fastapi.py`.

Run against your local server (`uvicorn app_fastapi:app --host 127.0.0.1 --port 8000`):
    python flet_app.py
"""

from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor
import json
import os
import re
import secrets
import tempfile
import threading
import time
import uuid
from typing import Any, Callable, Dict, List, Optional

import flet as ft
import flet_audio as fta
import flet_audio_recorder as ftar
import httpx

from flet_ai_studio import (
    _model_options,
    build_ai_studio_view,
    build_flashcards_section,
    build_math_verifier_card,
    build_pr_detail_view,
    build_quiz_player_view,
)
from flet_extra_views import (
    build_assessment_runner_view,
    build_attachments_view,
    build_documents_view,
    build_topics_view,
)
from flet_loaders import (
    busy_filled_button,
    busy_outlined_button,
    busy_ring,
    loading_bar,
    skeleton_cards,
    skeleton_reader,
    status_banner,
)
from flet_mobile import (
    MAX_MOBILE_UPLOAD_BYTES,
    build_fallback_recorder_config,
    build_speaker_audio_context,
    cancel_recording_safely,
    clamp_playback_rate,
    cleanup_temp_file,
    default_server_url,
    get_cached_tts_path,
    is_mobile,
    is_web,
    load_cached_tts,
    prepare_tts_source,
    read_picked_file_bytes,
    resolve_best_recorder_config,
    save_cached_tts,
    stop_and_release_audio,
    tts_cache_key,
)
from recall_client import RecallAPIError, RecallClient
from theme_tokens import (
    FONT_MONO,
    FONT_SERIF,
    RADIUS_LG,
    RADIUS_MD,
    RADIUS_PILL,
    RADIUS_SM,
    SUPPORTED_LANGUAGES,
    TRANSLATE_STYLES,
    TTS_SPEEDS,
    RecallPalette,
    apply_theme,
    get_palette,
    is_tts_supported,
)

DEFAULT_SERVER = "http://127.0.0.1:8000"
THEME_ORDER = ("light", "sepia", "dark")
UPLOAD_DIR = os.path.join(tempfile.gettempdir(), "recall_flet_uploads")
os.makedirs(UPLOAD_DIR, exist_ok=True)


def _flatten_chapters(book: Dict[str, Any]) -> List[Dict[str, Any]]:
    seen = set()
    items: List[Dict[str, Any]] = []
    for col in book.get("collections") or []:
        for ch in col.get("chapters") or []:
            cid = ch.get("id")
            if cid and cid not in seen:
                seen.add(cid)
                items.append(ch)
    if not items:
        for sec in book.get("sections") or []:
            for ch in sec.get("chapters") or []:
                cid = ch.get("id")
                if cid and cid not in seen:
                    seen.add(cid)
                    items.append(ch)
    items.sort(key=lambda ch: str(ch.get("updatedAt") or ch.get("createdAt") or ""), reverse=True)
    return items


def _clean_title(raw: Any, fallback: str = "Untitled") -> str:
    txt = " ".join(str(raw or "").split())
    return txt or fallback


def _clean_doc_title(filename: str) -> str:
    txt = _clean_title(filename, "Uploaded Document")
    txt = re.sub(r"\.(pdf|png|jpe?g|webp|md|txt)$", "", txt, flags=re.IGNORECASE)
    txt = txt.replace("_", " ")
    return " ".join(txt.split()) or "Uploaded Document"


def _short_chapter_label(raw: Any, fallback: str = "Untitled", max_len: int = 48) -> str:
    txt = _clean_title(raw, fallback)
    if len(txt) <= max_len:
        return txt
    m = re.search(r"(\s*[—\-]\s*Part\s+\d+|\s*\([^)]{1,18}\))\s*$", txt, flags=re.IGNORECASE)
    if m:
        suffix = m.group(1).strip()
        keep = max_len - len(suffix) - 2
        if keep >= 12:
            return f"{txt[:keep].rstrip()}… {suffix}"
    return f"{txt[:max_len - 1].rstrip()}…"


def _strip_markdown_for_tts(text: str) -> str:
    txt = text or ""
    txt = re.sub(r"```[\s\S]*?```", " ", txt)
    txt = re.sub(r"`([^`]+)`", r"\1", txt)
    txt = re.sub(r"^#{1,6}\s*", "", txt, flags=re.MULTILINE)
    txt = re.sub(r"\*\*([^*]+)\*\*", r"\1", txt)
    txt = re.sub(r"\*([^*]+)\*", r"\1", txt)
    txt = re.sub(r"^\s*[-*•]\s+", "", txt, flags=re.MULTILINE)
    txt = re.sub(r"\|", " ", txt)
    txt = re.sub(r"\s+", " ", txt)
    return txt.strip()


def _format_recall_grade(res: Dict[str, Any], transcript: str = "") -> str:
    parts: List[str] = []
    if transcript:
        parts.append(f"### Transcribed Answer\n{transcript}")
    score = res.get("score")
    if score is not None:
        parts.append(f"### Score: `{score} / 100`")
    verdict = str(res.get("verdict") or "").strip()
    if verdict:
        parts.append(f"**Verdict:** {verdict}")
    strengths = res.get("strengths") or []
    if isinstance(strengths, list) and strengths:
        parts.append("### Strengths\n" + "\n".join(f"- {s}" for s in strengths))
    missed = res.get("missed_points") or []
    if isinstance(missed, list) and missed:
        parts.append("### Missed Points\n" + "\n".join(f"- {m}" for m in missed))
    improved = str(res.get("improved_answer") or "").strip()
    if improved:
        parts.append(f"### Model Answer\n{improved}")
    if not parts:
        return str(res)
    return "\n\n".join(parts)


class RecallFletApp:
    def __init__(self, page: ft.Page) -> None:
        self.page = page
        self._ui_lock = threading.RLock()
        self.theme_name = "light"
        self.p: RecallPalette = get_palette(self.theme_name)
        self.client = RecallClient(default_server_url(page))
        self.prefs = ft.SharedPreferences() if hasattr(ft, "SharedPreferences") else None

        # Auth mode
        self.auth_mode: str = "login"

        # Navigation state
        self.active_tab = 0
        self.study_segment = "quizzes"
        self.library_filter = "active"
        self.search_query = ""
        self.server_search_results: Optional[List[Dict[str, Any]]] = None
        self.selected_collection_id = ""

        # Reader / Editor / AI Studio / Topics / Attachments state
        self.reader_chapter: Optional[Dict[str, Any]] = None
        self.reader_translated_text: str = ""
        self.reader_translating: bool = False
        self.reader_editing: bool = False
        self.reader_saving: bool = False
        self.reader_draft_title: Optional[str] = None
        self.reader_draft_content: Optional[str] = None
        self.reader_studio: bool = False
        self.reader_topics_open: bool = False
        self.reader_attachments_open: bool = False
        self.chapter_learning: Dict[str, Any] = {}
        self.chapter_attachments: List[Dict[str, Any]] = []
        self.topics_busy: bool = False
        self.active_topic_pack_title: str = ""
        self.active_topic_pack_md: str = ""
        self.reader_lang: str = "hi-IN"
        self.reader_style: str = "formal"

        # Documents / Doc AI state
        self.documents_open: bool = False
        self.documents: List[Dict[str, Any]] = []
        self.doc_busy: bool = False
        self.doc_lang: str = "en-IN"
        self.doc_type: str = "printed"
        self.doc_extract_mode: str = "vision"

        # AI Studio shared state
        self.ai_models: List[Dict[str, Any]] = []
        self.selected_ai_model: str = "sarvam-105b"
        self.studio_lang: str = "en-IN"
        self.studio_quiz_count: int = 5
        self.studio_fc_count: int = 8
        self.studio_busy: bool = False
        self.studio_busy_label: str = ""
        self.studio_result_title: str = ""
        self.studio_result_md: str = ""

        # Interactive Quiz Player & Assessment Runner state
        self.active_quiz: Optional[Dict[str, Any]] = None
        self.quiz_index: int = 0
        self.quiz_answers: Dict[int, int] = {}
        self.quiz_submitted: bool = False
        self.active_assessment: Optional[Dict[str, Any]] = None
        self.asmt_answers: Dict[str, Any] = {}
        self.asmt_attempt: Optional[Dict[str, Any]] = None
        self.asmt_submitting: bool = False

        # Flashcards SM-2 state
        self.flashcards: List[Dict[str, Any]] = []
        self.due_flashcards: List[Dict[str, Any]] = []
        self.fc_due_only: bool = True
        self.fc_index: int = 0
        self.fc_flipped: bool = False

        # PR Detail & grouping state
        self.active_pr: Optional[Dict[str, Any]] = None
        self.pr_prism_busy: bool = False
        self.pr_prism_result: str = ""
        self.pr_editing: bool = False
        self.expanded_pr_groups: set[str] = set()
        self.pr_source_preview_bytes: Dict[str, bytes] = {}
        self.explain_fast: bool = False

        # Workspace data
        self.book: Dict[str, Any] = {}
        self.chapters: List[Dict[str, Any]] = []
        self.dashboard: Dict[str, Any] = {}
        self.notes: List[Dict[str, Any]] = []
        self.quizzes: List[Dict[str, Any]] = []
        self.assessments: List[Dict[str, Any]] = []
        self.reviews: List[Dict[str, Any]] = []
        self.tokens: List[Dict[str, Any]] = []
        self.pronunciations: List[Dict[str, Any]] = []
        self.cache_info: Dict[str, Any] = {}
        self.health_info: Dict[str, Any] = {}
        self.api_key_meta: Dict[str, Any] = {}

        # Voice Tutor, Speak-to-Recall & Audio Hardware state
        self.voice_mode: str = "tutor"
        self.tutor_messages: List[Dict[str, str]] = []
        self.tutor_chapter_id: str = ""
        self.tutor_history_chapter_id: str = ""
        self.tutor_lang: str = "hinglish"
        self.tutor_busy: bool = False
        self.tutor_status: str = ""
        self.tutor_auto_speak: bool = True
        self.recall_question: str = ""
        self.recall_answer: str = ""
        self.recall_status: str = ""
        self.recall_result_md: str = ""
        self.recall_busy: bool = False
        self.recording_target: str = ""
        self._recording_path: Optional[str] = None
        self._recording_filename: str = "mic.wav"
        self._tts_temp_path: Optional[str] = None
        self.tts_active_label: str = ""
        self.tts_playing: bool = False
        self.tts_paused: bool = False
        self.tts_pace: float = 1.0
        self.last_tts_bytes: Optional[bytes] = None
        self.last_tts_text: str = ""
        self.last_tts_lang: str = "en-IN"
        self.tts_chunks: List[str] = []
        self.tts_chunk_index: int = 0
        self._tts_auto_advance: bool = False
        self._tts_prefetch_inflight: set[str] = set()
        self._tts_gen: int = 0

        # More tools state
        self.math_input: str = ""
        self.math_result: str = ""
        self.new_token_plaintext: str = ""
        self.export_json_preview: str = ""
        self.pomo_sessions_count: int = 0
        self.pomo_focus_min: int = 25
        self.pomo_break_min: int = 5
        self.pomo_long_min: int = 15

        # Loader & background action state
        self._busy_keys: set[str] = set()
        self.workspace_loading: bool = False
        self.tts_loading: bool = False
        self.tts_loading_label: str = ""
        self.pr_merge_done: int = 0
        self.pr_merge_total: int = 0
        self.pr_merge_label: str = ""
        self.topics_status: str = ""
        self.doc_status: str = ""
        self._nav_bar: Optional[ft.NavigationBar] = None

        # Pomodoro state
        self.timer_seconds = 25 * 60
        self.timer_mode_min = 25
        self.timer_running = False
        self._timer_thread: Optional[threading.Thread] = None
        self._timer_clock_text: Optional[ft.Text] = None

        # Flet 1.2.1 Services (FilePicker, Audio, AudioRecorder)
        self._pending_web_uploads: Dict[str, tuple[str, str, Callable[[bytes, str], None]]] = {}
        self.file_picker = ft.FilePicker(on_upload=self._on_file_upload)
        self.audio_player: Optional[fta.Audio] = None
        self.audio_recorder = ftar.AudioRecorder()
        self.clipboard = ft.Clipboard()
        if hasattr(self.page, "services"):
            self.page.services.append(self.file_picker)
            self.page.services.append(self.audio_recorder)
            self.page.services.append(self.clipboard)
            if self.prefs is not None:
                self.page.services.append(self.prefs)

        self._configure_page()
        self._load_saved_prefs()
        self.render()

    def _configure_page(self) -> None:
        self.page.title = "Recall"
        self.page.padding = 0
        self.page.spacing = 0
        if not is_mobile(self.page) and hasattr(self.page, "window") and self.page.window is not None:
            self.page.window.width = 412
            self.page.window.height = 900
            self.page.window.min_width = 360
            self.page.window.min_height = 640
        self._wire_back_handler()
        apply_theme(self.page, self.theme_name)

    def _wire_back_handler(self) -> None:
        views = getattr(self.page, "views", None)
        if not views:
            return
        root_view = views[0]
        if hasattr(root_view, "can_pop") and hasattr(root_view, "on_confirm_pop"):
            root_view.can_pop = False
            root_view.on_confirm_pop = self._handle_back_press

    async def _handle_back_press(self, e: Any) -> None:
        views = getattr(self.page, "views", None)
        root_view = views[0] if views else None
        handled = False
        if self.active_quiz is not None:
            self.active_quiz = None
            self.quiz_answers = {}
            self.quiz_index = 0
            self.quiz_submitted = False
            handled = True
        elif self.active_assessment is not None:
            self.active_assessment = None
            self.asmt_answers = {}
            self.asmt_attempt = None
            self.asmt_submitting = False
            handled = True
        elif self.active_pr is not None:
            if self.pr_editing:
                self.pr_editing = False
            else:
                self.active_pr = None
                self.pr_prism_result = ""
                self.pr_prism_busy = False
            handled = True
        elif self.documents_open:
            self.documents_open = False
            handled = True
        elif self.reader_chapter is not None and self.reader_topics_open:
            self.reader_topics_open = False
            self.active_topic_pack_md = ""
            handled = True
        elif self.reader_chapter is not None and self.reader_attachments_open:
            self.reader_attachments_open = False
            handled = True
        elif self.reader_chapter is not None and self.reader_studio:
            self.reader_studio = False
            handled = True
        elif self.reader_chapter is not None and self.reader_editing:
            self.reader_editing = False
            self.reader_draft_title = None
            self.reader_draft_content = None
            handled = True
        elif self.reader_chapter is not None:
            self._close_reader()
            handled = True
            if root_view is not None and hasattr(root_view, "confirm_pop"):
                await root_view.confirm_pop(False)
            return
        elif self.client.user and self.active_tab != 0:
            self.active_tab = 0
            handled = True
        if handled:
            self.render()
        if root_view is not None and hasattr(root_view, "confirm_pop"):
            await root_view.confirm_pop(not handled)

    def _load_saved_prefs(self) -> None:
        if self.prefs is None or not hasattr(self.page, "run_task"):
            return

        async def _load() -> None:
            try:
                default_url = default_server_url(self.page)
                if not default_url.startswith("https://"):
                    saved_url = await self.prefs.get("recall_server_url")
                    if saved_url and str(saved_url).strip() and not self.client.user:
                        url = str(saved_url).strip()
                        if url != self.client.base_url:
                            self.client.close()
                            self.client = RecallClient(url)
                saved_theme = await self.prefs.get("recall_theme")
                if saved_theme in THEME_ORDER and saved_theme != self.theme_name:
                    self.theme_name = str(saved_theme)
                    self.p = apply_theme(self.page, self.theme_name)
                self.render()
            except Exception:
                pass

        self.page.run_task(_load)

    def _save_pref(self, key: str, value: str) -> None:
        if self.prefs is None or not hasattr(self.page, "run_task"):
            return

        async def _set() -> None:
            try:
                await self.prefs.set(key, value)
            except Exception:
                pass

        self.page.run_task(_set)

    def _release_media_async(self) -> None:
        old_player = self.audio_player
        old_tts_path = self._tts_temp_path
        old_rec_path = self._recording_path
        self.audio_player = None
        self._tts_temp_path = None
        self._recording_path = None
        self.recording_target = ""
        self.tts_playing = False
        self.tts_paused = False
        self.tts_active_label = ""
        self._tts_auto_advance = False
        self._tts_gen += 1
        if hasattr(self.page, "run_task"):
            async def _cleanup() -> None:
                await stop_and_release_audio(self.page, old_player, old_tts_path)
                await cancel_recording_safely(self.audio_recorder, old_rec_path)

            try:
                self.page.run_task(_cleanup)
                return
            except Exception:
                pass
        cleanup_temp_file(old_tts_path)
        cleanup_temp_file(old_rec_path)

    def _reset_session_state(self) -> None:
        self.timer_running = False
        self._timer_clock_text = None
        self.active_tab = 0
        self.study_segment = "quizzes"
        self.library_filter = "active"
        self.search_query = ""
        self.server_search_results = None
        self.selected_collection_id = ""
        self.reader_chapter = None
        self.reader_translated_text = ""
        self.reader_translating = False
        self.reader_editing = False
        self.reader_saving = False
        self.reader_draft_title = None
        self.reader_draft_content = None
        self.reader_studio = False
        self.reader_topics_open = False
        self.reader_attachments_open = False
        self.chapter_learning = {}
        self.chapter_attachments = []
        self.topics_busy = False
        self.active_topic_pack_title = ""
        self.active_topic_pack_md = ""
        self.documents_open = False
        self.documents = []
        self.doc_busy = False
        self.studio_busy = False
        self.studio_busy_label = ""
        self.studio_result_title = ""
        self.studio_result_md = ""
        self.active_quiz = None
        self.quiz_index = 0
        self.quiz_answers = {}
        self.quiz_submitted = False
        self.active_assessment = None
        self.asmt_answers = {}
        self.asmt_attempt = None
        self.asmt_submitting = False
        self.flashcards = []
        self.due_flashcards = []
        self.fc_index = 0
        self.fc_flipped = False
        self._busy_keys.clear()
        self.workspace_loading = False
        self.tts_loading = False
        self.tts_loading_label = ""
        self.pr_merge_done = 0
        self.pr_merge_total = 0
        self.pr_merge_label = ""
        self.topics_status = ""
        self.doc_status = ""
        self.active_pr = None
        self.pr_prism_busy = False
        self.pr_prism_result = ""
        self.pr_editing = False
        self.expanded_pr_groups.clear()
        self.pr_source_preview_bytes.clear()
        self.explain_fast = False
        self.tts_chunks = []
        self.tts_chunk_index = 0
        self._tts_auto_advance = False
        self._tts_prefetch_inflight.clear()
        self._tts_gen += 1
        self._release_media_async()
        self.tutor_messages = []
        self.tutor_chapter_id = ""
        self.tutor_history_chapter_id = ""
        self.tutor_busy = False
        self.tutor_status = ""
        self.recall_question = ""
        self.recall_answer = ""
        self.recall_status = ""
        self.recall_result_md = ""
        self.recall_busy = False
        self.recording_target = ""
        self.tts_active_label = ""
        self.tts_playing = False
        self.tts_paused = False
        self.last_tts_bytes = None
        self.math_input = ""
        self.math_result = ""
        self.new_token_plaintext = ""
        self.export_json_preview = ""
        self.book = {}
        self.chapters = []
        self.dashboard = {}
        self.notes = []
        self.quizzes = []
        self.assessments = []
        self.reviews = []
        self.tokens = []
        self.pronunciations = []
        self.cache_info = {}
        self.ai_models = []
        self.health_info = {}
        self.api_key_meta = {}

    def _on_primary(self) -> str:
        return "#111111" if self.p.name == "dark" else "#FFFFFF"

    def _field_border(self) -> ft.OutlineInputBorder:
        return ft.OutlineInputBorder(
            side=ft.BorderSide(1, self.p.border),
            border_radius=RADIUS_SM,
        )

    def set_theme(self, theme_name: str) -> None:
        self.theme_name = theme_name
        self.p = apply_theme(self.page, theme_name)
        self._save_pref("recall_theme", theme_name)
        self.render()

    def cycle_theme(self) -> None:
        idx = THEME_ORDER.index(self.theme_name) if self.theme_name in THEME_ORDER else 0
        self.set_theme(THEME_ORDER[(idx + 1) % len(THEME_ORDER)])

    def _build_mcp_config_json(self, token: str = "") -> str:
        url = f"{self.client.base_url.rstrip('/')}/api/mcp"
        return json.dumps(
            {
                "mcpServers": {
                    "recall": {
                        "url": url,
                        "headers": {
                            "Authorization": f"Bearer {token or 'YOUR_MCP_TOKEN'}",
                        },
                    }
                }
            },
            indent=2,
        )

    def _copy_text(self, value: str, label: str = "Copied") -> None:
        if hasattr(self.page, "run_task"):
            async def _do_copy() -> None:
                try:
                    await self.clipboard.set(value)
                    self.toast(f"{label} copied to clipboard")
                except Exception as exc:
                    self.toast(f"Copy failed: {exc}", is_error=True)

            try:
                self.page.run_task(_do_copy)
                return
            except Exception:
                pass
        self.toast("Clipboard unavailable", is_error=True)

    def toast(self, message: str, is_error: bool = False) -> None:
        with self._ui_lock:
            sb = ft.SnackBar(
                content=ft.Text(message, color="#FFFFFF"),
                bgcolor=self.p.danger if is_error else self.p.accent,
            )
            self.page.show_dialog(sb)

    def _card(
        self,
        content: ft.Control,
        padding: int = 14,
        on_click: Optional[Callable[..., Any]] = None,
    ) -> ft.Container:
        return ft.Container(
            content=content,
            padding=padding,
            bgcolor=self.p.surface,
            border=ft.Border.all(1, self.p.border),
            border_radius=RADIUS_MD,
            on_click=on_click,
        )

    def _pill(self, text: str, fg: str, bg: str) -> ft.Container:
        return ft.Container(
            content=ft.Text(text, size=11, weight=ft.FontWeight.W_600, color=fg),
            padding=ft.Padding.symmetric(horizontal=9, vertical=3),
            bgcolor=bg,
            border_radius=RADIUS_PILL,
        )

    def _brand_mark(self, size: int = 38) -> ft.Container:
        return ft.Container(
            width=size,
            height=size,
            border_radius=10,
            bgcolor=self.p.accent,
            alignment=ft.Alignment(0, 0),
            content=ft.Text(
                "R",
                font_family=FONT_SERIF,
                size=int(size * 0.54),
                weight=ft.FontWeight.BOLD,
                color=self._on_primary(),
            ),
        )

    def _tf(
        self,
        *,
        label: Optional[str] = None,
        hint_text: Optional[str] = None,
        value: str = "",
        password: bool = False,
        can_reveal_password: bool = False,
        multiline: bool = False,
        min_lines: Optional[int] = None,
        max_lines: Optional[int] = None,
        autofocus: bool = False,
        expand: bool = False,
        prefix_icon: Any = None,
        on_submit: Optional[Callable[..., Any]] = None,
        bgcolor: Optional[str] = None,
    ) -> ft.TextField:
        return ft.TextField(
            label=label,
            hint_text=hint_text,
            value=value,
            password=password,
            can_reveal_password=can_reveal_password,
            multiline=multiline,
            min_lines=min_lines,
            max_lines=max_lines,
            autofocus=autofocus,
            expand=expand,
            dense=True,
            prefix_icon=prefix_icon,
            bgcolor=bgcolor or self.p.surface,
            border=self._field_border(),
            on_submit=on_submit,
        )

    def is_busy(self, key: str) -> bool:
        return key in self._busy_keys

    def _run_bg(
        self,
        key: str,
        fn: Callable[[], Any],
        toast_ok: Optional[str] = None,
    ) -> None:
        if key in self._busy_keys:
            return
        self._busy_keys.add(key)
        self.render()

        def worker() -> None:
            try:
                fn()
                if toast_ok:
                    self.toast(toast_ok)
            except RecallAPIError as exc:
                self.toast(exc.message, is_error=True)
            finally:
                self._busy_keys.discard(key)
            self.render()

        threading.Thread(target=worker, daemon=True).start()

    def _sync_tutor_chapter(self) -> None:
        valid_ids = {str(c.get("id")) for c in self.chapters if c.get("id")}
        if self.tutor_chapter_id not in valid_ids:
            self.tutor_chapter_id = str(self.chapters[0].get("id") or "") if self.chapters else ""

    def refresh_library(self) -> None:
        try:
            self.book = self.client.get_book()
            self.chapters = _flatten_chapters(self.book)
            self._sync_tutor_chapter()
        except RecallAPIError:
            pass
        try:
            self.dashboard = self.client.get_dashboard()
        except RecallAPIError:
            pass

    def refresh_notes(self) -> None:
        try:
            self.notes = self.client.get_notes()
        except RecallAPIError:
            pass

    def refresh_reviews(self) -> None:
        try:
            self.reviews = self.client.get_reviews()
        except RecallAPIError:
            pass
        try:
            self.dashboard = self.client.get_dashboard()
        except RecallAPIError:
            pass

    def refresh_quizzes(self) -> None:
        for attr, fn in (
            ("quizzes", self.client.get_quizzes),
            ("assessments", self.client.list_assessments),
            ("dashboard", self.client.get_dashboard),
        ):
            try:
                setattr(self, attr, fn())
            except RecallAPIError:
                pass

    def refresh_flashcards(self) -> None:
        for attr, fn in (
            ("flashcards", self.client.list_flashcards),
            ("due_flashcards", lambda: self.client.list_flashcards(due_only=True)),
            ("dashboard", self.client.get_dashboard),
        ):
            try:
                setattr(self, attr, fn())
            except RecallAPIError:
                pass

    def refresh_documents(self) -> None:
        try:
            self.documents = self.client.list_documents()
        except RecallAPIError:
            pass

    def refresh_settings(self) -> None:
        for attr, fn in (
            ("api_key_meta", self.client.get_api_key_meta),
            ("tokens", self.client.get_tokens),
            ("cache_info", self.client.cache_stats),
        ):
            try:
                setattr(self, attr, fn())
            except RecallAPIError:
                pass
        try:
            pron = self.client.list_pronunciations()
            self.pronunciations = list(pron.get("dictionaries") or pron.get("items") or []) if isinstance(pron, dict) else []
        except RecallAPIError:
            self.pronunciations = []

    def load_workspace(self) -> None:
        self.workspace_loading = True
        try:
            tasks: List[tuple[str, Callable[[], Any]]] = [
                ("health_info", self.client.health),
                ("book", self.client.get_book),
                ("notes", self.client.get_notes),
                ("quizzes", self.client.get_quizzes),
                ("reviews", self.client.get_reviews),
                ("api_key_meta", self.client.get_api_key_meta),
                ("dashboard", self.client.get_dashboard),
                ("flashcards", self.client.list_flashcards),
                ("due_flashcards", lambda: self.client.list_flashcards(due_only=True)),
                ("assessments", self.client.list_assessments),
                ("documents", self.client.list_documents),
                ("tokens", self.client.get_tokens),
                ("cache_info", self.client.cache_stats),
                ("_pomodoro", self.client.get_pomodoro),
                ("_pron", self.client.list_pronunciations),
            ]
            if not self.ai_models:
                tasks.append(("_models", self.client.list_ai_models))

            first_error: Optional[RecallAPIError] = None
            with ThreadPoolExecutor(max_workers=6) as pool:
                future_map = {pool.submit(fn): name for name, fn in tasks}
                for fut in future_map:
                    name = future_map[fut]
                    try:
                        res = fut.result()
                    except RecallAPIError as exc:
                        if name == "book" and first_error is None:
                            first_error = exc
                        if name == "_pron":
                            self.pronunciations = []
                        continue
                    if name == "_pomodoro" and isinstance(res, dict):
                        self.pomo_sessions_count = len(res.get("sessions") or [])
                        s = res.get("settings") or {}
                        self.pomo_focus_min = int(s.get("focusMin") or s.get("focus_min") or 25)
                        self.pomo_break_min = int(s.get("shortBreakMin") or s.get("break_min") or 5)
                        self.pomo_long_min = int(s.get("longBreakMin") or s.get("long_min") or 15)
                    elif name == "_models" and isinstance(res, dict):
                        self.ai_models = list(res.get("models") or [])
                    elif name == "_pron":
                        self.pronunciations = list(res.get("dictionaries") or res.get("items") or []) if isinstance(res, dict) else []
                    else:
                        setattr(self, name, res)

            self.chapters = _flatten_chapters(self.book)
            self._sync_tutor_chapter()
            if first_error is not None:
                self.toast(first_error.message, is_error=True)
        finally:
            self.workspace_loading = False

    # ------------------------------------------------------------------
    # Audio & File Picker Hardware Helpers (Mobile-Safe TTS, STT, Dictate, Doc AI)
    # ------------------------------------------------------------------
    def _attach_audio_service(self, player: fta.Audio) -> None:
        if getattr(player, "parent", None) is not None:
            return
        registry = getattr(self.page, "_services", None)
        if registry is not None and hasattr(registry, "register_service"):
            if player in (getattr(registry, "_services", None) or ()):
                return
            try:
                registry.register_service(player)
                return
            except Exception:
                pass
        services = getattr(self.page, "services", None)
        if services is not None and player not in services:
            services.append(player)

    def _play_audio_bytes(
        self,
        wav_bytes: bytes,
        label: str,
        pace: float = 1.0,
        cached_path: Optional[str] = None,
    ) -> None:
        safe_pace = clamp_playback_rate(pace)
        self._tts_gen += 1
        gen = self._tts_gen
        self.last_tts_bytes = wav_bytes
        self.tts_active_label = label
        self.tts_playing = True
        self.tts_paused = False
        self.tts_pace = safe_pace
        old_player = self.audio_player
        old_temp = self._tts_temp_path
        self.audio_player = None
        self._tts_temp_path = None

        try:
            if cached_path and not is_web(self.page) and os.path.isfile(cached_path):
                src, new_temp = cached_path, None
            else:
                src, new_temp = prepare_tts_source(wav_bytes, web_mode=is_web(self.page))
        except Exception as exc:
            self.tts_playing = False
            self.tts_paused = False
            self.tts_active_label = ""
            self.toast(f"Audio error: {exc}", is_error=True)
            return

        def _create_player() -> fta.Audio:
            created: List[fta.Audio] = []

            def _on_audio_state(ev: fta.AudioStateChangeEvent) -> None:
                if not created or self.audio_player is not created[0]:
                    return
                if ev.state == fta.AudioState.PAUSED:
                    if self.tts_playing or not self.tts_paused:
                        self.tts_playing = False
                        self.tts_paused = True
                        self.render()
                    return
                if ev.state == fta.AudioState.PLAYING:
                    if not self.tts_playing or self.tts_paused:
                        self.tts_playing = True
                        self.tts_paused = False
                        self.render()
                    return
                if ev.state in (fta.AudioState.COMPLETED, fta.AudioState.STOPPED, fta.AudioState.DISPOSED):
                    was_active = self.tts_playing or self.tts_paused
                    self.tts_playing = False
                    self.tts_paused = False
                    if (
                        ev.state == fta.AudioState.COMPLETED
                        and was_active
                        and self._tts_auto_advance
                        and self.tts_chunk_index + 1 < len(self.tts_chunks)
                    ):
                        self._play_tts_chunk(self.tts_chunk_index + 1)
                        return
                    if was_active:
                        self.render()

            player = fta.Audio(
                src=src,
                autoplay=True,
                playback_rate=safe_pace,
                release_mode=fta.ReleaseMode.STOP,
                context=build_speaker_audio_context(),
                on_state_change=_on_audio_state,
            )
            created.append(player)
            return player

        if hasattr(self.page, "services"):
            if hasattr(self.page, "run_task"):
                async def _swap() -> None:
                    if self.recording_target:
                        await cancel_recording_safely(self.audio_recorder, self._recording_path)
                        self._recording_path = None
                        self.recording_target = ""
                    await stop_and_release_audio(self.page, old_player, old_temp)
                    if gen != self._tts_gen:
                        cleanup_temp_file(new_temp)
                        return
                    new_player = _create_player()
                    self._attach_audio_service(new_player)
                    self._tts_temp_path = new_temp
                    self.audio_player = new_player
                    self.render()

                self.page.run_task(_swap)
                return
            new_player = _create_player()
            self._attach_audio_service(new_player)
            self._tts_temp_path = new_temp
            self.audio_player = new_player
        else:
            new_player = _create_player()
            self._tts_temp_path = new_temp
            self.audio_player = new_player
        cleanup_temp_file(old_temp)
        self.render()

    def _split_tts_chunks(self, text: str, limit: int = 880) -> List[str]:
        clean = " ".join((text or "").split())
        if not clean:
            return []
        if len(clean) <= limit:
            return [clean]
        chunks: List[str] = []
        buf = ""
        for sent in re.split(r"(?<=[.!?।])\s+", clean):
            part = sent.strip()
            if not part:
                continue
            if len(buf) + len(part) + (1 if buf else 0) <= limit:
                buf = f"{buf} {part}".strip()
            else:
                if buf:
                    chunks.append(buf)
                while len(part) > limit:
                    chunks.append(part[:limit])
                    part = part[limit:].strip()
                buf = part
        if buf:
            chunks.append(buf)
        return chunks

    def _prefetch_tts_chunk(self, index: int) -> None:
        if index < 0 or index >= len(self.tts_chunks):
            return
        chunk = self.tts_chunks[index]
        lang = self.last_tts_lang or "en-IN"
        if not is_tts_supported(lang):
            return
        use_pace = clamp_playback_rate(self.tts_pace)
        cache_key = tts_cache_key(chunk, language=lang, pace=use_pace, codec="mp3")
        if get_cached_tts_path(cache_key) or cache_key in self._tts_prefetch_inflight:
            return
        self._tts_prefetch_inflight.add(cache_key)

        def worker() -> None:
            try:
                res = self.client.synthesize_tts(chunk, language=lang, pace=use_pace, codec="mp3")
                b64 = str(res.get("audio_base64") or "")
                if b64:
                    save_cached_tts(cache_key, base64.b64decode(b64), mime_type=str(res.get("mime_type") or "audio/mpeg"))
            except Exception:
                pass
            finally:
                self._tts_prefetch_inflight.discard(cache_key)

        threading.Thread(target=worker, daemon=True).start()

    def _play_tts_chunk(self, index: int) -> None:
        if not self.tts_chunks or index < 0 or index >= len(self.tts_chunks):
            return
        self.tts_chunk_index = index
        self._tts_auto_advance = True
        chunk = self.tts_chunks[index]
        lang = self.last_tts_lang or "en-IN"
        use_pace = clamp_playback_rate(self.tts_pace)
        suffix = f" ({index + 1}/{len(self.tts_chunks)})" if len(self.tts_chunks) > 1 else ""
        self.last_tts_text = chunk
        cache_key = tts_cache_key(chunk, language=lang, pace=use_pace, codec="mp3")

        saved_path = get_cached_tts_path(cache_key)
        if saved_path:
            cached_bytes = load_cached_tts(cache_key)
            if cached_bytes:
                self._play_audio_bytes(
                    cached_bytes,
                    f"Bulbul TTS · {lang}{suffix} (Saved)",
                    pace=use_pace,
                    cached_path=saved_path,
                )
                self._prefetch_tts_chunk(index + 1)
                return

        self.tts_loading = True
        self.tts_loading_label = f"Generating Bulbul audio · {lang}{suffix}…"
        self.render()

        def worker() -> None:
            try:
                res = self.client.synthesize_tts(chunk, language=lang, pace=use_pace, codec="mp3")
                b64 = str(res.get("audio_base64") or "")
                if not b64:
                    raise RecallAPIError(500, "No audio returned by Bulbul TTS.")
                audio_bytes = base64.b64decode(b64)
                stored_path = save_cached_tts(cache_key, audio_bytes, mime_type=str(res.get("mime_type") or "audio/mpeg"))
                badge = " (Cached)" if res.get("cached") else " (Saved)"
                self.tts_loading = False
                self.tts_loading_label = ""
                self._play_audio_bytes(
                    audio_bytes,
                    f"Bulbul TTS · {lang}{suffix}{badge}",
                    pace=use_pace,
                    cached_path=stored_path,
                )
                self._prefetch_tts_chunk(index + 1)
            except RecallAPIError as exc:
                self.tts_loading = False
                self.tts_loading_label = ""
                self._tts_auto_advance = False
                self.render()
                self.toast(exc.message, is_error=True)

        threading.Thread(target=worker, daemon=True).start()

    def play_tts_chunks(self, text: str, language: str = "en-IN", pace: Optional[float] = None) -> None:
        if not is_tts_supported(language):
            self.toast(f"{language} is not yet supported by Bulbul TTS (supports 11 languages).", is_error=True)
            return
        chunks = self._split_tts_chunks(_strip_markdown_for_tts(text))
        if not chunks:
            return
        self.tts_pace = clamp_playback_rate(pace if pace is not None else self.tts_pace)
        self.last_tts_lang = language
        self.tts_chunks = chunks
        self.tts_chunk_index = 0
        self._play_tts_chunk(0)

    def play_tts_text(self, text: str, language: str = "en-IN", pace: Optional[float] = None) -> None:
        clean = (text or "").strip()
        if not clean:
            return
        if not is_tts_supported(language):
            self.toast(f"{language} is not yet supported by Bulbul TTS (supports 11 languages).", is_error=True)
            return
        use_pace = clamp_playback_rate(pace if pace is not None else self.tts_pace)
        snippet = clean[:1500]
        self.last_tts_text = snippet
        self.last_tts_lang = language
        self.tts_chunks = [snippet]
        self.tts_chunk_index = 0
        self._tts_auto_advance = False
        cache_key = tts_cache_key(snippet, language=language, pace=use_pace, codec="mp3")

        saved_path = get_cached_tts_path(cache_key)
        if saved_path:
            cached_bytes = load_cached_tts(cache_key)
            if cached_bytes:
                self.toast("Playing saved Bulbul audio")
                self._play_audio_bytes(
                    cached_bytes,
                    f"Bulbul TTS · {language} (Saved)",
                    pace=use_pace,
                    cached_path=saved_path,
                )
                return

        self.tts_loading = True
        self.tts_loading_label = f"Generating Bulbul audio · {language}…"
        self.render()

        def worker() -> None:
            try:
                res = self.client.synthesize_tts(snippet, language=language, pace=use_pace, codec="mp3")
                b64 = str(res.get("audio_base64") or "")
                if not b64:
                    raise RecallAPIError(500, "No audio returned by Bulbul TTS.")
                audio_bytes = base64.b64decode(b64)
                stored_path = save_cached_tts(cache_key, audio_bytes, mime_type=str(res.get("mime_type") or "audio/mpeg"))
                badge = " (Cached)" if res.get("cached") else " (Saved)"
                self.tts_loading = False
                self.tts_loading_label = ""
                self._play_audio_bytes(
                    audio_bytes,
                    f"Bulbul TTS · {language}{badge}",
                    pace=use_pace,
                    cached_path=stored_path,
                )
            except RecallAPIError as exc:
                self.tts_loading = False
                self.tts_loading_label = ""
                self.render()
                self.toast(exc.message, is_error=True)

        threading.Thread(target=worker, daemon=True).start()

    def toggle_tts_pause(self) -> None:
        player = self.audio_player
        if player is None:
            if not self.tts_playing and self.last_tts_bytes:
                self._replay_tts()
            return
        if not self.tts_playing and not self.tts_paused:
            if self.last_tts_bytes:
                self._replay_tts()
            return
        want_pause = self.tts_playing
        self.tts_playing = not want_pause
        self.tts_paused = want_pause
        self.render()
        if hasattr(self.page, "run_task"):
            async def _toggle() -> None:
                try:
                    if self.audio_player is not player:
                        return
                    if isinstance(player, ft.BaseControl) and getattr(player, "parent", None) is None:
                        self._attach_audio_service(player)
                    if isinstance(player, ft.BaseControl) and getattr(player, "parent", None) is None:
                        self.tts_playing = want_pause
                        self.tts_paused = not want_pause
                        self.render()
                        return
                    if want_pause:
                        await player.pause()
                    else:
                        await player.resume()
                except Exception as exc:
                    if self.audio_player is player:
                        self.tts_playing = want_pause
                        self.tts_paused = not want_pause
                        self.render()
                        if "must be added to the page first" not in str(exc).lower():
                            self.toast(f"Playback error: {exc}", is_error=True)

            try:
                self.page.run_task(_toggle)
                return
            except Exception:
                pass

    def stop_tts(self) -> None:
        old_player = self.audio_player
        old_temp = self._tts_temp_path
        self.audio_player = None
        self._tts_temp_path = None
        self.tts_playing = False
        self.tts_paused = False
        self.tts_active_label = ""
        self._tts_auto_advance = False
        self._tts_gen += 1
        if hasattr(self.page, "run_task"):
            async def _stop() -> None:
                await stop_and_release_audio(self.page, old_player, old_temp)
                self.render()

            try:
                self.page.run_task(_stop)
                return
            except Exception:
                pass
        cleanup_temp_file(old_temp)
        self.render()

    def _build_tts_mini_bar(self) -> Optional[ft.Control]:
        if self.tts_loading:
            return ft.Container(
                bgcolor=self.p.sidebar,
                border=ft.Border.only(top=ft.BorderSide(1, self.p.border)),
                padding=ft.Padding.symmetric(horizontal=12, vertical=8),
                content=ft.Column(
                    [
                        ft.Row(
                            [
                                busy_ring(self.p.accent, size=14),
                                ft.Text(self.tts_loading_label or "Generating audio…", size=12, color=self.p.ink, expand=True),
                            ],
                            spacing=8,
                        ),
                        loading_bar(self.p, height=2),
                    ],
                    spacing=4,
                ),
            )
        if not self.tts_active_label:
            return None
        play_pause_btn = ft.IconButton(
            icon=ft.Icons.PAUSE_CIRCLE_FILLED if self.tts_playing else ft.Icons.PLAY_CIRCLE_FILLED,
            icon_size=24,
            icon_color=self.p.accent,
            tooltip="Pause" if self.tts_playing else ("Resume" if self.tts_paused else "Play"),
            on_click=lambda _: self.toggle_tts_pause(),
        )
        speed_btn = ft.TextButton(f"{self.tts_pace}x", on_click=lambda _: self._cycle_tts_speed())
        stop_btn = ft.IconButton(icon=ft.Icons.STOP_CIRCLE_OUTLINED, icon_size=20, icon_color=self.p.danger, tooltip="Stop", on_click=lambda _: self.stop_tts())
        if len(self.tts_chunks) > 1:
            content: ft.Control = ft.Column(
                [
                    ft.Row(
                        [
                            ft.Icon(ft.Icons.GRAPHIC_EQ, size=18, color=self.p.accent),
                            ft.Text(self.tts_active_label, size=12, color=self.p.ink, expand=True, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                            ft.Text(f"{self.tts_chunk_index + 1}/{len(self.tts_chunks)}", font_family=FONT_MONO, size=11, color=self.p.muted),
                            stop_btn,
                        ],
                        spacing=4,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    ft.Row(
                        [
                            ft.IconButton(
                                icon=ft.Icons.SKIP_PREVIOUS,
                                icon_size=20,
                                tooltip="Previous chunk",
                                disabled=self.tts_chunk_index <= 0,
                                on_click=lambda _: self._play_tts_chunk(self.tts_chunk_index - 1),
                            ),
                            play_pause_btn,
                            ft.IconButton(
                                icon=ft.Icons.SKIP_NEXT,
                                icon_size=20,
                                tooltip="Next chunk",
                                disabled=self.tts_chunk_index >= len(self.tts_chunks) - 1,
                                on_click=lambda _: self._play_tts_chunk(self.tts_chunk_index + 1),
                            ),
                            speed_btn,
                            ft.IconButton(icon=ft.Icons.REPLAY, icon_size=18, tooltip="Replay", on_click=lambda _: self._replay_tts()),
                        ],
                        spacing=2,
                        alignment=ft.MainAxisAlignment.CENTER,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                ],
                spacing=0,
                tight=True,
            )
        else:
            single_controls: List[ft.Control] = [
                ft.Icon(ft.Icons.GRAPHIC_EQ, size=18, color=self.p.accent),
                ft.Text(self.tts_active_label, size=12, color=self.p.ink, expand=True, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                play_pause_btn,
                speed_btn,
                stop_btn,
            ]
            content = ft.Row(single_controls, spacing=0, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        return ft.Container(
            bgcolor=self.p.sidebar,
            border=ft.Border.only(top=ft.BorderSide(1, self.p.border)),
            padding=ft.Padding.symmetric(horizontal=10, vertical=4),
            content=content,
        )

    def _cycle_tts_speed(self) -> None:
        idx = TTS_SPEEDS.index(self.tts_pace) if self.tts_pace in TTS_SPEEDS else 1
        self.tts_pace = TTS_SPEEDS[(idx + 1) % len(TTS_SPEEDS)]
        if self.last_tts_text:
            self.play_tts_text(self.last_tts_text, self.last_tts_lang, pace=self.tts_pace)
        else:
            self.render()

    def _replay_tts(self) -> None:
        if self.last_tts_bytes:
            self._play_audio_bytes(self.last_tts_bytes, self.tts_active_label, pace=self.tts_pace)

    def _on_file_upload(self, e: ft.FilePickerUploadEvent) -> None:
        key = str(getattr(e, "file_name", "") or "")
        entry = self._pending_web_uploads.get(key)
        matched_key = key
        if not entry:
            for k, v in self._pending_web_uploads.items():
                if v[0] == key:
                    entry = v
                    matched_key = k
                    break
        if not entry:
            return
        stored_name, orig_name, callback = entry
        err = getattr(e, "error", None)
        if err:
            self._pending_web_uploads.pop(matched_key, None)
            cleanup_temp_file(os.path.join(UPLOAD_DIR, stored_name))
            self.doc_busy = False
            self.recall_busy = False
            self.recall_status = ""
            self.render()
            self.toast(f"Upload failed: {err}", is_error=True)
            return
        prog = getattr(e, "progress", None)
        if prog is not None and float(prog) < 1.0:
            return
        self._pending_web_uploads.pop(matched_key, None)
        full_path = os.path.join(UPLOAD_DIR, stored_name)
        try:
            if not os.path.exists(full_path):
                raise ValueError("Uploaded file not found on local temp server.")
            size = os.path.getsize(full_path)
            if size > MAX_MOBILE_UPLOAD_BYTES:
                raise ValueError(f"File too large ({size // (1024 * 1024)} MB). Max is {MAX_MOBILE_UPLOAD_BYTES // (1024 * 1024)} MB.")
            with open(full_path, "rb") as fh:
                data = fh.read()
        except Exception as exc:
            self.doc_busy = False
            self.render()
            self.toast(f"Upload read error: {exc}", is_error=True)
            return
        finally:
            cleanup_temp_file(full_path)
        callback(data, orig_name)

    async def _resolve_picked_file(
        self,
        picked_file: Any,
        on_ready: Callable[[bytes, str], None],
    ) -> None:
        if getattr(picked_file, "path", None) or getattr(picked_file, "bytes", None):
            try:
                data, filename = read_picked_file_bytes(picked_file)
            except ValueError as exc:
                self.toast(str(exc), is_error=True)
                return
            on_ready(data, filename)
            return

        if not is_web(self.page):
            self.toast("Could not read file bytes from picker.", is_error=True)
            return

        size_hint = getattr(picked_file, "size", None)
        if isinstance(size_hint, int) and size_hint > MAX_MOBILE_UPLOAD_BYTES:
            self.toast(f"File too large ({size_hint // (1024 * 1024)} MB). Max is {MAX_MOBILE_UPLOAD_BYTES // (1024 * 1024)} MB.", is_error=True)
            return

        orig_name = str(getattr(picked_file, "name", "") or "upload.pdf")
        safe_base = re.sub(r"[^A-Za-z0-9._-]+", "_", orig_name).strip("._") or "upload.pdf"
        stored_name = f"{uuid.uuid4().hex[:10]}_{safe_base}"
        try:
            upload_url = self.page.get_upload_url(stored_name, 300)
        except Exception as exc:
            self.toast(f"Upload URL error: {exc}", is_error=True)
            return
        self._pending_web_uploads[orig_name] = (stored_name, orig_name, on_ready)
        self.doc_busy = True
        self.render()
        self.toast(f"Uploading {orig_name}...")
        try:
            await self.file_picker.upload(
                [ft.FilePickerUploadFile(id=getattr(picked_file, "id", None), name=orig_name, upload_url=upload_url)]
            )
        except Exception as exc:
            self._pending_web_uploads.pop(orig_name, None)
            self.doc_busy = False
            self.render()
            self.toast(f"Upload failed: {exc}", is_error=True)

    def pick_and_process_document(self, mode: str, language: str, doc_type: str, extract_mode: str, instructions: str) -> None:
        async def _pick() -> None:
            try:
                files = await self.file_picker.pick_files(
                    dialog_title="Select PDF or Image",
                    allowed_extensions=["pdf", "png", "jpg", "jpeg", "webp"],
                    with_data=False,
                )
            except Exception as exc:
                self.toast(f"File picker error: {exc}", is_error=True)
                return
            if not files:
                return

            def process_bytes(data: bytes, filename: str) -> None:
                self.doc_busy = True
                self.render()

                def worker() -> None:
                    try:
                        if mode == "upload":
                            self.client.upload_document(filename, data)
                            self.load_workspace()
                            self.toast(f"Saved {filename} to Library — tap 'Create PR (Auto)' to make a PR.")
                        elif mode == "pdf_parse":
                            res = self.client.parse_pdf(
                                filename,
                                data,
                                collection_id=self.selected_collection_id,
                                mode="review",
                                language=language,
                            )
                            count = int(res.get("proposal_count") or len(res.get("proposals") or []) or 1)
                            self.doc_busy = False
                            self.load_workspace()
                            self.documents_open = False
                            self._open_study_seg("prs")
                            warn = str(res.get("warning") or "").strip()
                            msg = f"Parsed {filename} — {count} PR(s) ready for review!"
                            if warn:
                                msg = f"{msg} ({warn})"
                            self.toast(msg)
                            return
                        elif mode == "doc_ai":
                            res = self.client.doc_ai_parse(filename, data, language=language, content_type=doc_type, collection_id=self.selected_collection_id)
                            count = int(res.get("proposal_count") or len(res.get("proposals") or []) or 1)
                            self.doc_busy = False
                            self.load_workspace()
                            self.documents_open = False
                            self._open_study_seg("prs")
                            self.toast(f"Smart Doc AI queued {count} PR(s)!")
                            return
                        else:
                            res = self.client.doc_ai_extract(filename, data, language=language, mode=extract_mode, instructions=instructions, collection_id=self.selected_collection_id)
                            count = int(res.get("proposal_count") or len(res.get("proposals") or []) or 1)
                            self.doc_busy = False
                            self.load_workspace()
                            self.documents_open = False
                            self._open_study_seg("prs")
                            self.toast(f"Extract queued {count} PR(s)!")
                            return
                    except RecallAPIError as exc:
                        self.toast(exc.message, is_error=True)
                    self.doc_busy = False
                    self.render()

                threading.Thread(target=worker, daemon=True).start()

            await self._resolve_picked_file(files[0], process_bytes)

        self.page.run_task(_pick)

    def _read_recorded_audio(self, path_or_url: str) -> bytes:
        if path_or_url.startswith(("http://", "https://")):
            return httpx.get(path_or_url, timeout=30.0).content
        with open(path_or_url, "rb") as fh:
            return fh.read()

    def _handle_audio_bytes(self, target: str, audio_bytes: bytes, filename: str) -> None:
        if len(audio_bytes) < 500:
            if target == "recall":
                self.recall_busy = False
                self.recall_status = ""
                self.recall_result_md = "**Error:** Recording was empty or too short. Hold/record for at least 1–2 seconds and speak clearly."
            elif target == "tutor":
                self.tutor_busy = False
                self.tutor_status = ""
            self.render()
            self.toast("Recording was empty or too short. Try again.", is_error=True)
            return
        if len(audio_bytes) > 10 * 1024 * 1024:
            self.recall_busy = False
            self.recall_status = ""
            if target == "tutor":
                self.tutor_busy = False
                self.tutor_status = ""
            self.render()
            self.toast("Audio exceeds Sarvam's 10 MB limit. Use a shorter clip.", is_error=True)
            return
        stt_mode = "codemix" if self.tutor_lang == "hinglish" else "transcribe"
        if target == "dictate":
            try:
                res = self.client.dictate_note(audio_bytes, filename=filename, language=self.tutor_lang or "auto", chapter_id=self.tutor_chapter_id)
                txt = str(res.get("cleaned_text") or res.get("transcript") or res.get("text") or "").strip()
                if txt:
                    self.client.add_note(txt, tag="Note", chapter_id=self.tutor_chapter_id)
                    self.load_workspace()
                    self.toast("Dictated note saved!")
                else:
                    self.toast("No speech detected.", is_error=True)
            except RecallAPIError as exc:
                self.toast(exc.message, is_error=True)
        elif target == "tutor":
            self.tutor_busy = True
            self.tutor_status = "Transcribing audio with Saaras STT..."
            self.render()
            try:
                res = self.client.stt_transcribe(audio_bytes, filename=filename, language=self.tutor_lang or "auto", mode=stt_mode)
                transcript = str(res.get("transcript") or res.get("text") or "").strip()
                if transcript:
                    self.tutor_busy = False
                    self.tutor_status = ""
                    self._send_tutor_message(transcript)
                    return
                self.toast("No speech detected in audio. Try speaking louder.", is_error=True)
            except RecallAPIError as exc:
                self.toast(exc.message, is_error=True)
            finally:
                if self.tutor_status == "Transcribing audio with Saaras STT...":
                    self.tutor_busy = False
                    self.tutor_status = ""
        elif target == "recall":
            self.recall_busy = True
            self.recall_status = "Transcribing audio with Saaras STT..."
            self.render()
            try:
                res = self.client.stt_transcribe(audio_bytes, filename=filename, language=self.tutor_lang or "auto", mode=stt_mode)
                transcript = str(res.get("transcript") or res.get("text") or "").strip()
                if not transcript:
                    self.recall_busy = False
                    self.recall_status = ""
                    self.recall_result_md = "**Error:** No speech was detected in that audio clip. Please try speaking louder or uploading a clearer recording."
                    self.render()
                    self.toast("No speech detected in audio.", is_error=True)
                    return
                self.recall_answer = transcript
                if not self.tutor_chapter_id:
                    self.recall_busy = False
                    self.recall_status = ""
                    self.render()
                    self.toast("Transcribed! Select a chapter and tap Grade Answer.", is_error=False)
                    return
                self.recall_status = "Grading answer with Sarvam AI..."
                self.render()
                g = self.client.grade_recall(
                    self.tutor_chapter_id,
                    transcript,
                    question=self.recall_question,
                    language=self.tutor_lang,
                    model=self.selected_ai_model,
                )
                self.recall_result_md = _format_recall_grade(g, transcript=transcript)
                self.toast("Spoken answer graded!")
            except RecallAPIError as exc:
                self.recall_result_md = f"**Error:** {exc.message}"
                self.toast(exc.message, is_error=True)
            finally:
                self.recall_busy = False
                self.recall_status = ""
                self.doc_busy = False
        self.render()

    def toggle_mic_recording(self, target: str) -> None:
        async def _toggle() -> None:
            if self.recording_target == target:
                saved_path = self._recording_path
                rec_filename = self._recording_filename
                try:
                    out = await self.audio_recorder.stop_recording()
                except Exception as exc:
                    self.recording_target = ""
                    self._recording_path = None
                    cleanup_temp_file(saved_path)
                    self.render()
                    self.toast(f"Mic stop failed: {exc}", is_error=True)
                    return
                self.recording_target = ""
                self._recording_path = None
                self.render()
                final_ref = out or saved_path
                if not final_ref:
                    cleanup_temp_file(saved_path)
                    self.toast("Recording empty.", is_error=True)
                    return
                if str(final_ref).startswith("blob:"):
                    self.toast("Browser mic blob can't be read directly by Python — use 'Upload Audio' button next to mic (native Android reads file directly).", is_error=True)
                    return
                try:
                    raw = self._read_recorded_audio(final_ref)
                except Exception as exc:
                    self.toast(f"Could not read recording: {exc} — use Upload Audio.", is_error=True)
                    return
                finally:
                    cleanup_temp_file(saved_path)
                    if final_ref != saved_path and not str(final_ref).startswith(("http://", "https://")):
                        cleanup_temp_file(str(final_ref))
                if target == "tutor":
                    self.tutor_busy = True
                    self.tutor_status = "Transcribing audio with Saaras STT..."
                    self.render()
                elif target == "recall":
                    self.recall_busy = True
                    self.recall_status = "Transcribing audio with Saaras STT..."
                    self.render()
                threading.Thread(target=self._handle_audio_bytes, args=(target, raw, rec_filename), daemon=True).start()
            else:
                if self.tts_playing or self.tts_paused:
                    await stop_and_release_audio(self.page, self.audio_player, self._tts_temp_path)
                    self.audio_player = None
                    self._tts_temp_path = None
                    self.tts_playing = False
                    self.tts_paused = False
                    self.tts_active_label = ""
                if self.recording_target:
                    await cancel_recording_safely(self.audio_recorder, self._recording_path)
                    self._recording_path = None
                    self.recording_target = ""
                output_path: Optional[str] = None
                try:
                    has_perm = await self.audio_recorder.has_permission()
                    if not has_perm:
                        self.toast("Microphone permission denied. In Android Settings → Apps → Recall → Permissions, set Microphone to 'While using the app'.", is_error=True)
                        return
                    output_path, filename, cfg = await resolve_best_recorder_config(self.audio_recorder, web_mode=is_web(self.page))
                    self._recording_path = output_path
                    self._recording_filename = filename
                    ok = False
                    try:
                        ok = bool(await self.audio_recorder.start_recording(output_path=output_path, configuration=cfg))
                    except Exception:
                        ok = False
                    if not ok:
                        cleanup_temp_file(output_path)
                        output_path, filename, cfg = build_fallback_recorder_config(web_mode=is_web(self.page))
                        self._recording_path = output_path
                        self._recording_filename = filename
                        ok = bool(await self.audio_recorder.start_recording(output_path=output_path, configuration=cfg))
                    if ok:
                        self.recording_target = target
                        self.render()
                        self.toast("Recording... tap mic again to stop")
                    else:
                        cleanup_temp_file(output_path)
                        self._recording_path = None
                        self.toast("Could not start microphone — try Upload Audio instead.", is_error=True)
                except Exception as exc:
                    cleanup_temp_file(output_path or self._recording_path)
                    self._recording_path = None
                    self.toast(f"Mic unavailable: {exc} — use Upload Audio instead.", is_error=True)

        self.page.run_task(_toggle)

    def pick_and_transcribe_audio(self, target: str) -> None:
        async def _pick() -> None:
            try:
                files = await self.file_picker.pick_files(
                    dialog_title="Select Audio File",
                    allowed_extensions=["wav", "mp3", "m4a", "webm", "ogg", "opus", "aac", "flac"],
                    with_data=False,
                )
            except Exception as exc:
                self.toast(f"Audio picker error: {exc}", is_error=True)
                return
            if not files:
                return
            if target == "recall":
                self.recall_busy = True
                self.recall_status = f"Uploading {files[0].name or 'audio'}..."
                self.render()
            elif target == "tutor":
                self.tutor_busy = True
                self.tutor_status = f"Uploading {files[0].name or 'audio'}..."
                self.render()

            def process_audio(data: bytes, filename: str) -> None:
                self.toast(f"Processing {filename}...")
                threading.Thread(target=self._handle_audio_bytes, args=(target, data, filename), daemon=True).start()

            await self._resolve_picked_file(files[0], process_audio)

        self.page.run_task(_pick)

    # ------------------------------------------------------------------
    # Navigation Helpers
    # ------------------------------------------------------------------
    def _clear_overlays(self) -> None:
        self.active_quiz = None
        self.quiz_answers = {}
        self.quiz_index = 0
        self.quiz_submitted = False
        self.active_assessment = None
        self.asmt_answers = {}
        self.asmt_attempt = None
        self.asmt_submitting = False
        self.active_pr = None
        self.pr_prism_result = ""
        self.pr_prism_busy = False
        self.pr_editing = False
        self.documents_open = False
        self.reader_chapter = None
        self.reader_studio = False
        self.reader_topics_open = False
        self.reader_attachments_open = False
        self.reader_editing = False
        self.reader_saving = False
        self.reader_translated_text = ""
        self.reader_translating = False
        self.reader_draft_title = None
        self.reader_draft_content = None

    def start_quiz_player(self, quiz: Dict[str, Any]) -> None:
        self._clear_overlays()
        self.active_quiz = quiz
        self.quiz_index = 0
        self.quiz_answers = {}
        self.quiz_submitted = False
        self.render()

    def start_assessment_runner(self, assessment_id: str) -> None:
        self.active_assessment = {"id": assessment_id, "title": "Loading assessment…", "questions": []}
        self.asmt_answers = {}
        self.asmt_attempt = None
        self.asmt_submitting = False

        def _do() -> None:
            try:
                self.active_assessment = self.client.get_assessment(assessment_id)
            except RecallAPIError as exc:
                self.active_assessment = None
                raise exc

        self._run_bg("open_asmt", _do)

    def open_pr_detail(self, proposal_id: str) -> None:
        stub = next((r for r in self.reviews if str(r.get("id")) == proposal_id), {"id": proposal_id, "title": "Loading PR…"})
        self.active_pr = dict(stub)
        self.pr_prism_result = ""
        self.pr_prism_busy = False
        self.pr_editing = False

        def _do() -> None:
            detail = self.client.get_review_detail(proposal_id)
            self.active_pr = detail
            src_doc = detail.get("sourceDocument") or {}
            doc_id = str(src_doc.get("id") or "")
            if doc_id and str(src_doc.get("mimeType") or "").startswith("image/") and doc_id not in self.pr_source_preview_bytes:
                try:
                    raw = self.client.get_document_content(doc_id)
                    if raw and len(raw) <= 4 * 1024 * 1024:
                        self.pr_source_preview_bytes[doc_id] = raw
                except Exception:
                    pass

        self._run_bg("open_pr", _do)

    def open_chapter_topics(self) -> None:
        if not self.reader_chapter:
            return
        cid = str(self.reader_chapter.get("id") or "")
        self.reader_studio = False
        self.reader_attachments_open = False
        self.reader_topics_open = True
        self.active_topic_pack_md = ""
        self.active_topic_pack_title = ""

        def _do() -> None:
            try:
                self.chapter_learning = self.client.get_chapter_learning(cid)
            except RecallAPIError:
                self.chapter_learning = {}

        self._run_bg("open_topics", _do)

    def open_chapter_attachments(self) -> None:
        if not self.reader_chapter:
            return
        cid = str(self.reader_chapter.get("id") or "")
        self.reader_studio = False
        self.reader_topics_open = False
        self.reader_attachments_open = True

        def _do() -> None:
            try:
                self.chapter_attachments = self.client.list_chapter_attachments(cid)
                self.documents = self.client.list_documents()
            except RecallAPIError:
                self.chapter_attachments = []

        self._run_bg("open_att", _do)

    def open_documents_hub(self) -> None:
        self.documents_open = True

        def _do() -> None:
            try:
                self.documents = self.client.list_documents()
            except RecallAPIError:
                pass

        self._run_bg("open_docs", _do)

    def render(self) -> None:
        with self._ui_lock:
            self._timer_clock_text = None
            self.page.controls.clear()
            show_nav = False
            if not self.client.user:
                body: ft.Control = self._build_auth_view()
            elif self.active_quiz is not None:
                body = build_quiz_player_view(self)
            elif self.active_assessment is not None:
                body = build_assessment_runner_view(self)
            elif self.active_pr is not None:
                body = build_pr_detail_view(self)
            elif self.documents_open:
                body = build_documents_view(self)
            elif self.reader_chapter is not None and self.reader_topics_open:
                body = build_topics_view(self, self.reader_chapter)
            elif self.reader_chapter is not None and self.reader_attachments_open:
                body = build_attachments_view(self, self.reader_chapter)
            elif self.reader_chapter is not None and self.reader_studio:
                body = build_ai_studio_view(self, self.reader_chapter)
            elif self.reader_chapter is not None:
                body = self._build_reader_view()
            else:
                body = self._build_shell()
                show_nav = True

            if show_nav:
                nav = self._build_nav_bar()
                if getattr(self.page, "navigation_bar", None) is not nav:
                    self.page.navigation_bar = nav
            elif getattr(self.page, "navigation_bar", None) is not None:
                self.page.navigation_bar = None

            mini = self._build_tts_mini_bar() if self.client.user else None
            wrapped = ft.Column([ft.Container(expand=True, content=body), mini], spacing=0, expand=True) if mini is not None else body
            self.page.controls.append(ft.SafeArea(content=wrapped, expand=True))
            self.page.update()

    # ------------------------------------------------------------------
    # Auth view (Sign In + Create Account / Sign Up)
    # ------------------------------------------------------------------
    def _build_auth_view(self) -> ft.Control:
        is_signup = self.auth_mode == "signup"
        default_url = default_server_url(self.page)
        show_server_picker = not default_url.startswith("https://")
        server_field = self._tf(label="Server URL", value=self.client.base_url)
        name_field = self._tf(label="Display name")
        email_field = self._tf(label="Email", value="" if is_signup else "aarav@recall.demo")
        password_field = self._tf(
            label="Password",
            value="" if is_signup else "RecallDemo@123",
            password=True,
            can_reveal_password=True,
        )
        status_text = ft.Text("", size=12, color=self.p.danger)
        submit_btn = ft.FilledButton(
            "Create Account" if is_signup else "Sign In",
            bgcolor=self.p.accent,
            color=self._on_primary(),
            height=44,
            style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=RADIUS_MD)),
        )

        def do_submit(_: Any = None) -> None:
            if self.is_busy("auth"):
                return
            url = (server_field.value or default_url).strip() if show_server_picker else default_url
            email_val = email_field.value or ""
            pw_val = password_field.value or ""
            name_val = name_field.value or ""
            if url != self.client.base_url:
                self.client.close()
                self.client = RecallClient(url)
            self._busy_keys.add("auth")
            status_text.value = "Creating account…" if is_signup else "Signing in…"
            status_text.color = self.p.muted
            submit_btn.disabled = True
            submit_btn.content = busy_ring(self._on_primary(), size=18)
            self.page.update()

            def worker() -> None:
                try:
                    if is_signup:
                        self.client.signup(email_val, pw_val, name_val)
                    else:
                        self.client.login(email_val, pw_val)
                    if show_server_picker:
                        self._save_pref("recall_server_url", url)
                    status_text.value = "Loading workspace…"
                    self.page.update()
                    self._reset_session_state()
                    self.load_workspace()
                    self.render()
                except RecallAPIError as exc:
                    self._busy_keys.discard("auth")
                    status_text.value = exc.message
                    status_text.color = self.p.danger
                    submit_btn.disabled = False
                    submit_btn.content = ft.Text("Create Account" if is_signup else "Sign In")
                    self.page.update()

            threading.Thread(target=worker, daemon=True).start()

        submit_btn.on_click = do_submit
        password_field.on_submit = do_submit

        def quick_demo(email: str) -> Callable[[Any], None]:
            def _run(_: Any) -> None:
                self.auth_mode = "login"
                email_field.value = email
                password_field.value = "RecallDemo@123"
                do_submit()

            return _run

        mode_toggle = ft.Row(
            [
                ft.OutlinedButton("Sign In", on_click=lambda _: (setattr(self, "auth_mode", "login"), self.render()), style=ft.ButtonStyle(color=self.p.accent if not is_signup else self.p.muted)),
                ft.OutlinedButton("Create Account", on_click=lambda _: (setattr(self, "auth_mode", "signup"), self.render()), style=ft.ButtonStyle(color=self.p.accent if is_signup else self.p.muted)),
            ],
            spacing=8,
            alignment=ft.MainAxisAlignment.CENTER,
        )

        form_fields: List[ft.Control] = [mode_toggle]
        if show_server_picker:
            form_fields.extend([
                server_field,
                ft.Row(
                    [
                        ft.TextButton("Localhost", on_click=lambda _: (setattr(server_field, "value", "http://127.0.0.1:8000"), self.page.update())),
                        ft.TextButton("Android Emulator", on_click=lambda _: (setattr(server_field, "value", "http://10.0.2.2:8000"), self.page.update())),
                    ],
                    spacing=4,
                    wrap=True,
                ),
            ])
        if is_signup:
            form_fields.append(name_field)
        form_fields.extend([email_field, password_field, status_text, submit_btn])
        if not is_signup:
            form_fields.extend([
                ft.Text("One-tap demo sign in:", size=11, color=self.p.muted),
                ft.Row(
                    [
                        ft.OutlinedButton("Aarav", on_click=quick_demo("aarav@recall.demo")),
                        ft.OutlinedButton("Priya", on_click=quick_demo("priya@recall.demo")),
                        ft.OutlinedButton("Rohan", on_click=quick_demo("rohan@recall.demo")),
                    ],
                    spacing=6,
                    wrap=True,
                ),
            ])

        theme_row = ft.Row(
            [
                ft.TextButton(t.capitalize(), on_click=lambda _, name=t: self.set_theme(name), style=ft.ButtonStyle(color=self.p.accent if self.theme_name == t else self.p.muted))
                for t in THEME_ORDER
            ],
            alignment=ft.MainAxisAlignment.CENTER,
        )

        return ft.Container(
            expand=True,
            bgcolor=self.p.bg,
            padding=24,
            content=ft.Column(
                [
                    ft.Container(height=20),
                    ft.Row(
                        [
                            self._brand_mark(46),
                            ft.Column(
                                [
                                    ft.Text("Recall", font_family=FONT_SERIF, size=28, weight=ft.FontWeight.BOLD, color=self.p.ink),
                                    ft.Text("Remember What You Need", size=12, color=self.p.muted),
                                ],
                                spacing=0,
                            ),
                        ],
                        spacing=12,
                    ),
                    ft.Container(height=14),
                    self._card(ft.Column(form_fields, spacing=10, horizontal_alignment=ft.CrossAxisAlignment.STRETCH), padding=18),
                    ft.Container(height=8),
                    theme_row,
                ],
                scroll=ft.ScrollMode.AUTO,
                spacing=8,
            ),
        )

    # ------------------------------------------------------------------
    # Main 5-tab shell
    # ------------------------------------------------------------------
    def _build_nav_bar(self) -> ft.NavigationBar:
        def on_change(e: ft.ControlEvent) -> None:
            raw = getattr(e, "data", None)
            if raw is None or raw == "":
                raw = e.control.selected_index
            try:
                idx = max(0, min(4, int(raw or 0)))
            except (TypeError, ValueError):
                idx = 0
            if idx == self.active_tab:
                return
            self.active_tab = idx
            self.render()

        if self._nav_bar is None:
            self._nav_bar = ft.NavigationBar(
                selected_index=self.active_tab,
                on_change=on_change,
                bgcolor=self.p.sidebar,
                indicator_color=self.p.accent_soft,
                destinations=[
                    ft.NavigationBarDestination(icon=ft.Icons.HOME_OUTLINED, selected_icon=ft.Icons.HOME, label="Home"),
                    ft.NavigationBarDestination(icon=ft.Icons.MENU_BOOK_OUTLINED, selected_icon=ft.Icons.MENU_BOOK, label="Library"),
                    ft.NavigationBarDestination(icon=ft.Icons.SCHOOL_OUTLINED, selected_icon=ft.Icons.SCHOOL, label="Study"),
                    ft.NavigationBarDestination(icon=ft.Icons.MIC_OUTLINED, selected_icon=ft.Icons.MIC, label="Voice"),
                    ft.NavigationBarDestination(icon=ft.Icons.MORE_HORIZ, selected_icon=ft.Icons.MORE_HORIZ, label="More"),
                ],
            )
        else:
            self._nav_bar.selected_index = self.active_tab
            self._nav_bar.bgcolor = self.p.sidebar
            self._nav_bar.indicator_color = self.p.accent_soft
        return self._nav_bar

    def _build_shell(self) -> ft.Control:
        user_name = (self.client.user or {}).get("displayName") or (self.client.user or {}).get("email") or "User"
        online = bool(self.health_info.get("ok"))
        theme_icon = (
            ft.Icons.DARK_MODE_OUTLINED
            if self.theme_name == "light"
            else (ft.Icons.WB_SUNNY_OUTLINED if self.theme_name == "dark" else ft.Icons.AUTO_STORIES_OUTLINED)
        )
        is_refreshing = self.workspace_loading or self.is_busy("refresh")
        header = ft.Container(
            bgcolor=self.p.surface,
            border=ft.Border.only(bottom=ft.BorderSide(1, self.p.border)),
            padding=ft.Padding.symmetric(horizontal=14, vertical=8),
            content=ft.Row(
                [
                    ft.Row(
                        [
                            self._brand_mark(32),
                            ft.Column(
                                [
                                    ft.Text("Recall", font_family=FONT_SERIF, size=18, weight=ft.FontWeight.BOLD, color=self.p.ink),
                                    ft.Text(user_name, size=11, color=self.p.muted),
                                ],
                                spacing=0,
                            ),
                        ],
                        spacing=10,
                    ),
                    ft.Row(
                        [
                            self._pill("Online" if online else "Offline", self.p.add_ink if online else self.p.amber, self.p.add_bg if online else self.p.amber_soft),
                            ft.IconButton(icon=theme_icon, icon_size=18, icon_color=self.p.muted, tooltip=f"Theme: {self.theme_name}", on_click=lambda _: self.cycle_theme()),
                            (
                                ft.Container(width=36, height=36, alignment=ft.Alignment(0, 0), content=busy_ring(self.p.accent, size=16))
                                if is_refreshing
                                else ft.IconButton(icon=ft.Icons.REFRESH, icon_size=18, icon_color=self.p.muted, tooltip="Refresh", on_click=lambda _: self._run_bg("refresh", self.load_workspace))
                            ),
                        ],
                        spacing=0,
                    ),
                ],
                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
            ),
        )

        views = {
            0: self._build_home_tab,
            1: self._build_library_tab,
            2: self._build_study_tab,
            3: self._build_voice_tab,
            4: self._build_more_tab,
        }
        body = views.get(self.active_tab, self._build_home_tab)()

        shell_items: List[ft.Control] = [header]
        if is_refreshing:
            shell_items.append(loading_bar(self.p))
        shell_items.append(ft.Container(expand=True, content=body))

        return ft.Container(
            expand=True,
            bgcolor=self.p.bg,
            content=ft.Column(shell_items, spacing=0, expand=True),
        )

    # ------------------------------------------------------------------
    # Tab 0: Home
    # ------------------------------------------------------------------
    def _build_home_tab(self) -> ft.Control:
        pending_prs = sum(1 for r in self.reviews if str(r.get("status") or "").lower() == "pending")
        progress_pct = self.dashboard.get("overallProgressPct", 0.0)
        due_cards = self.dashboard.get("dueCardsCount", len(self.due_flashcards))
        quiz_acc = self.dashboard.get("quizAccuracyPct")
        weak_topics = list(self.dashboard.get("weakTopics") or [])

        def kpi(label: str, value: str, fg: str, on_click: Callable[..., Any]) -> ft.Container:
            return ft.Container(
                expand=True,
                padding=14,
                bgcolor=self.p.surface,
                border=ft.Border.all(1, self.p.border),
                border_radius=RADIUS_MD,
                ink=True,
                on_click=on_click,
                content=ft.Column([ft.Text(value, font_family=FONT_MONO, size=22, weight=ft.FontWeight.BOLD, color=fg), ft.Text(label, size=11, color=self.p.muted)], spacing=2),
            )

        items: List[ft.Control] = [
            ft.Text("Mastery Dashboard", font_family=FONT_SERIF, size=22, weight=ft.FontWeight.BOLD, color=self.p.ink),
            ft.Row([kpi("Progress", f"{round(float(progress_pct or 0))}%", self.p.accent, lambda _: self._goto_tab(1)), kpi("Due Cards", str(due_cards), self.p.amber, lambda _: self._open_study_seg("flashcards"))], spacing=10),
            ft.Row([kpi("Quiz Accuracy", f"{round(float(quiz_acc))}%" if quiz_acc is not None else "—", self.p.add_ink, lambda _: self._open_study_seg("quizzes")), kpi("Pending PRs", str(pending_prs), self.p.amber if pending_prs else self.p.ink, lambda _: self._open_study_seg("prs"))], spacing=10),
            ft.Row(
                [
                    ft.FilledButton("Generate Quiz", icon=ft.Icons.QUIZ_OUTLINED, bgcolor=self.p.accent, color=self._on_primary(), expand=True, on_click=lambda _: self._open_generate_quiz_dialog()),
                    ft.OutlinedButton("Docs / PDF AI", icon=ft.Icons.UPLOAD_FILE, expand=True, on_click=lambda _: self.open_documents_hub()),
                ],
                spacing=8,
            ),
        ]

        if weak_topics:
            items.append(
                self._card(
                    ft.Column(
                        [
                            ft.Text("Weak Topics to Revise", size=13, weight=ft.FontWeight.W_600, color=self.p.del_ink),
                            *[ft.Text(f"• {t.get('label') or t.get('title') or t}", size=12, color=self.p.ink) for t in weak_topics[:5]],
                        ],
                        spacing=4,
                    )
                )
            )

        items.append(ft.Row([ft.Text(f"Recent Chapters ({len(self.chapters)})", size=14, weight=ft.FontWeight.W_600, color=self.p.ink), ft.TextButton("See all", on_click=lambda _: self._goto_tab(1))], alignment=ft.MainAxisAlignment.SPACE_BETWEEN))
        items.extend([self._chapter_card(ch) for ch in self.chapters[:6]] or [self._card(ft.Text("No chapters yet.", size=13, color=self.p.muted))])
        return ft.ListView(expand=True, padding=16, spacing=12, controls=items)

    def _goto_tab(self, idx: int) -> None:
        self._clear_overlays()
        self.active_tab = idx
        self.render()

    def _open_study_seg(self, seg: str) -> None:
        self._clear_overlays()
        self.active_tab = 2
        self.study_segment = seg
        self.render()

    def _chapter_card(self, ch: Dict[str, Any], archived: bool = False, trashed: bool = False) -> ft.Control:
        cid = str(ch.get("id") or "")
        title = _clean_title(ch.get("title"), "Untitled")
        col = str(ch.get("collectionTitle") or ch.get("sectionTitle") or "General")
        words = int(ch.get("wordCount") or 0)
        mins = int(ch.get("readMinutes") or 1)
        pr_count = int(ch.get("pendingPrCount") or 0)
        src = str(ch.get("sourceType") or "manual").upper()
        badges = [self._pill(col, self.p.accent, self.p.accent_soft), self._pill(src, self.p.muted, self.p.sidebar)]
        if pr_count > 0:
            badges.append(self._pill(f"{pr_count} PR", self.p.amber, self.p.amber_soft))
        if ch.get("detectedLanguage"):
            badges.append(self._pill(str(ch["detectedLanguage"]), self.p.ink, self.p.sidebar))

        actions: List[ft.Control] = []
        if trashed:
            actions = [
                ft.TextButton("Restore", on_click=lambda _, _id=cid: self._set_chapter_status(_id, "active")),
                ft.TextButton("Delete", on_click=lambda _, _id=cid: self._delete_chapter_perm(_id)),
            ]
        elif archived:
            actions = [
                ft.TextButton("Restore", on_click=lambda _, _id=cid: self._set_chapter_status(_id, "active")),
                ft.TextButton("Trash", on_click=lambda _, _id=cid: self._set_chapter_status(_id, "trashed")),
            ]

        return self._card(
            ft.Column(
                [
                    ft.Text(title, size=14, weight=ft.FontWeight.W_600, color=self.p.ink, max_lines=2, overflow=ft.TextOverflow.ELLIPSIS),
                    ft.Row(badges, spacing=6, wrap=True),
                    ft.Row([ft.Text(f"{words} words · {mins} min read", size=11, color=self.p.muted, expand=True), *actions]),
                ],
                spacing=6,
            ),
            on_click=None if trashed else (lambda _, _id=cid: self.open_chapter(_id)),
        )

    def _set_chapter_status(self, chapter_id: str, status: str) -> None:
        if self.reader_chapter and str(self.reader_chapter.get("id")) == chapter_id:
            self._close_reader()
        self.chapters = [c for c in self.chapters if str(c.get("id")) != chapter_id]
        self.toast(f"Chapter marked {status}")
        self._run_bg(f"ch_stat:{chapter_id}", lambda: (self.client.set_chapter_status(chapter_id, status), self.refresh_library()))

    def _delete_chapter_perm(self, chapter_id: str) -> None:
        self.toast("Deleting chapter…")
        self._run_bg(f"ch_del:{chapter_id}", lambda: (self.client.delete_chapter(chapter_id, permanent=True), self.refresh_library()), toast_ok="Chapter deleted")

    def _empty_trash(self) -> None:
        def _do() -> None:
            res = self.client.empty_trash()
            self.refresh_library()
            self.toast(f"Emptied trash ({res.get('deletedCount', 0)} removed)")

        self._run_bg("empty_trash", _do)

    # ------------------------------------------------------------------
    # Tab 1: Library (Full-text Search, Collections Edit/Delete, Docs, Trash)
    # ------------------------------------------------------------------
    def _build_library_tab(self) -> ft.Control:
        q = self.search_query.strip().lower()
        collections = self.book.get("collections") or []
        archived_list = list(self.book.get("archivedChapters") or [])
        trashed_list = list(self.book.get("trashedChapters") or [])

        source_chapters = archived_list if self.library_filter == "archived" else (trashed_list if self.library_filter == "trashed" else self.chapters)

        def on_search(e: ft.ControlEvent) -> None:
            query = (e.control.value or "").strip()
            self.search_query = query
            if not query:
                self.server_search_results = None
                self.render()
                return

            def _do() -> None:
                try:
                    res = self.client.search(query, limit=20)
                    if self.search_query == query:
                        self.server_search_results = list(res.get("chapters") or res.get("results") or [])
                except RecallAPIError:
                    if self.search_query == query:
                        self.server_search_results = None

            self._run_bg("search", _do)

        filter_row = ft.Row(
            [
                ft.OutlinedButton(f"Active ({len(self.chapters)})", on_click=lambda _: (setattr(self, "library_filter", "active"), self.render()), style=ft.ButtonStyle(color=self.p.accent if self.library_filter == "active" else self.p.muted)),
                ft.OutlinedButton(f"Archive ({len(archived_list)})", on_click=lambda _: (setattr(self, "library_filter", "archived"), self.render()), style=ft.ButtonStyle(color=self.p.accent if self.library_filter == "archived" else self.p.muted)),
                ft.OutlinedButton(f"Trash ({len(trashed_list)})", on_click=lambda _: (setattr(self, "library_filter", "trashed"), self.render()), style=ft.ButtonStyle(color=self.p.accent if self.library_filter == "trashed" else self.p.muted)),
            ],
            spacing=6,
            scroll=ft.ScrollMode.AUTO,
        )

        chips = [
            ft.Container(
                padding=ft.Padding.symmetric(horizontal=12, vertical=6),
                border_radius=RADIUS_PILL,
                bgcolor=self.p.accent if not self.selected_collection_id else self.p.sidebar,
                ink=True,
                content=ft.Text(f"All ({len(source_chapters)})", size=12, weight=ft.FontWeight.W_600, color=self._on_primary() if not self.selected_collection_id else self.p.ink),
                on_click=lambda _: self._select_collection(""),
            )
        ]
        selected_col_obj: Optional[Dict[str, Any]] = None
        if self.library_filter == "active":
            for col in collections:
                cid = str(col.get("id") or "")
                active = cid == self.selected_collection_id
                if active:
                    selected_col_obj = col
                chips.append(
                    ft.Container(
                        padding=ft.Padding.symmetric(horizontal=12, vertical=6),
                        border_radius=RADIUS_PILL,
                        bgcolor=self.p.accent if active else self.p.sidebar,
                        ink=True,
                        content=ft.Text(f"{col.get('title') or cid} ({len(col.get('chapters') or [])})", size=12, weight=ft.FontWeight.W_600, color=self._on_primary() if active else self.p.ink),
                        on_click=lambda _, _cid=cid: self._select_collection(_cid),
                    )
                )

        if self.library_filter == "active" and self.server_search_results is not None and q:
            hit_ids = {str(h.get("id") or h.get("chapterId") or "") for h in self.server_search_results}
            filtered = [ch for ch in source_chapters if str(ch.get("id") or "") in hit_ids or q in str(ch.get("title") or "").lower()]
        else:
            filtered = [
                ch for ch in source_chapters
                if (self.library_filter != "active" or not self.selected_collection_id or ch.get("collectionId") == self.selected_collection_id)
                and (not q or q in str(ch.get("title") or "").lower() or q in str(ch.get("collectionTitle") or "").lower())
            ]

        search_row_controls: List[ft.Control] = [
            self._tf(hint_text="Full-text server search (Enter)...", value=self.search_query, prefix_icon=ft.Icons.SEARCH, expand=True, on_submit=on_search)
        ]
        if self.search_query:
            search_row_controls.append(
                ft.IconButton(icon=ft.Icons.CLOSE, tooltip="Clear search", on_click=lambda _: (setattr(self, "search_query", ""), setattr(self, "server_search_results", None), self.render()))
            )

        extra_bar: List[ft.Control] = []
        if selected_col_obj and not selected_col_obj.get("isDefault"):
            extra_bar.append(
                ft.Row(
                    [
                        ft.TextButton("Edit Collection", icon=ft.Icons.EDIT_OUTLINED, on_click=lambda _, c=selected_col_obj: self._show_edit_collection_dialog(c)),
                        ft.TextButton("Delete Collection", icon=ft.Icons.DELETE_OUTLINE, on_click=lambda _, c=selected_col_obj: self._delete_collection(str(c.get("id")))),
                    ],
                    spacing=6,
                )
            )
        if self.library_filter == "trashed" and trashed_list:
            extra_bar.append(ft.OutlinedButton("Empty Trash", icon=ft.Icons.DELETE_FOREVER, on_click=lambda _: self._empty_trash()))

        return ft.ListView(
            expand=True,
            padding=16,
            spacing=10,
            controls=[
                ft.Row(
                    [
                        ft.Text(f"Library ({len(filtered)})", font_family=FONT_SERIF, size=22, weight=ft.FontWeight.BOLD, color=self.p.ink, expand=True, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                        ft.Row(
                            [
                                ft.IconButton(icon=ft.Icons.FOLDER_OPEN_OUTLINED, tooltip="Documents & Doc AI", icon_color=self.p.accent, on_click=lambda _: self.open_documents_hub()),
                                ft.IconButton(icon=ft.Icons.CREATE_NEW_FOLDER_OUTLINED, tooltip="New collection", icon_color=self.p.accent, on_click=lambda _: self._show_new_collection_dialog()),
                                ft.FilledButton("+ New", bgcolor=self.p.accent, color=self._on_primary(), on_click=lambda _: self._show_new_chapter_dialog()),
                            ],
                            spacing=0,
                            tight=True,
                        ),
                    ],
                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                ),
                filter_row,
                ft.Row(search_row_controls, spacing=4),
                *([loading_bar(self.p)] if self.is_busy("search") else []),
                ft.Row(chips, scroll=ft.ScrollMode.AUTO, spacing=6),
                *extra_bar,
                *([self._card(ft.Text("No chapters match.", size=13, color=self.p.muted))] if not filtered else []),
                *[self._chapter_card(ch, archived=(self.library_filter == "archived"), trashed=(self.library_filter == "trashed")) for ch in filtered],
                ft.Text("", size=11, color=self.p.muted),
            ],
        )

    def _select_collection(self, cid: str) -> None:
        self.selected_collection_id = cid
        self.render()

    def _show_new_collection_dialog(self) -> None:
        name_f = self._tf(label="Collection name", autofocus=True)
        desc_f = self._tf(label="Description (optional)")
        status_t = ft.Text("", size=11, color=self.p.muted)
        go_btn = ft.FilledButton("Create", bgcolor=self.p.accent, color=self._on_primary())

        def create(_: Any) -> None:
            title_val = (name_f.value or "").strip()
            desc_val = desc_f.value or ""
            if not title_val:
                return
            go_btn.disabled = True
            go_btn.content = busy_ring(self._on_primary(), size=16)
            status_t.value = "Creating collection…"
            self.page.update()

            def _do() -> None:
                try:
                    self.client.create_collection(title_val, desc_val)
                    self.page.pop_dialog()
                    self.refresh_library()
                    self.render()
                    self.toast("Collection created")
                except RecallAPIError as exc:
                    status_t.value = exc.message
                    status_t.color = self.p.danger
                    go_btn.disabled = False
                    go_btn.content = ft.Text("Create")
                    self.page.update()

            threading.Thread(target=_do, daemon=True).start()

        go_btn.on_click = create
        self.page.show_dialog(ft.AlertDialog(
            title=ft.Text("New Collection"),
            content=ft.Column([name_f, desc_f, status_t], tight=True, spacing=10, width=320),
            actions=[ft.TextButton("Cancel", on_click=lambda _: self.page.pop_dialog()), go_btn],
        ))

    def _show_edit_collection_dialog(self, col: Dict[str, Any]) -> None:
        cid = str(col.get("id") or "")
        name_f = self._tf(label="Collection name", value=str(col.get("title") or ""))
        desc_f = self._tf(label="Description", value=str(col.get("description") or ""))
        status_t = ft.Text("", size=11, color=self.p.muted)
        go_btn = ft.FilledButton("Save", bgcolor=self.p.accent, color=self._on_primary())

        def save(_: Any) -> None:
            title_val = name_f.value or ""
            desc_val = desc_f.value or ""
            go_btn.disabled = True
            go_btn.content = busy_ring(self._on_primary(), size=16)
            status_t.value = "Saving collection…"
            self.page.update()

            def _do() -> None:
                try:
                    self.client.update_collection(cid, title=title_val, description=desc_val)
                    self.page.pop_dialog()
                    self.refresh_library()
                    self.render()
                    self.toast("Collection updated")
                except RecallAPIError as exc:
                    status_t.value = exc.message
                    status_t.color = self.p.danger
                    go_btn.disabled = False
                    go_btn.content = ft.Text("Save")
                    self.page.update()

            threading.Thread(target=_do, daemon=True).start()

        go_btn.on_click = save
        self.page.show_dialog(ft.AlertDialog(
            title=ft.Text("Edit Collection"),
            content=ft.Column([name_f, desc_f, status_t], tight=True, spacing=10, width=320),
            actions=[ft.TextButton("Cancel", on_click=lambda _: self.page.pop_dialog()), go_btn],
        ))

    def _delete_collection(self, cid: str) -> None:
        self.selected_collection_id = ""
        self._run_bg(f"col_del:{cid}", lambda: (self.client.delete_collection(cid, chapter_action="move"), self.refresh_library()), toast_ok="Collection deleted (chapters moved)")

    def _show_move_chapter_dialog(self, ch: Dict[str, Any]) -> None:
        cid = str(ch.get("id") or "")
        cols = self.book.get("collections") or []
        col_dd = ft.Dropdown(
            label="Move to collection",
            value=str(ch.get("collectionId") or "") or None,
            dense=True,
            options=[ft.dropdown.Option(str(c.get("id")), str(c.get("title") or c.get("id"))) for c in cols],
        )
        status_t = ft.Text("", size=11, color=self.p.muted)
        go_btn = ft.FilledButton("Move", bgcolor=self.p.accent, color=self._on_primary())

        def move(_: Any) -> None:
            target_col = col_dd.value
            if not target_col:
                return
            go_btn.disabled = True
            go_btn.content = busy_ring(self._on_primary(), size=16)
            status_t.value = "Moving chapter…"
            self.page.update()

            def _do() -> None:
                try:
                    updated = self.client.move_chapter(cid, target_col)
                    if isinstance(updated, dict) and updated.get("id"):
                        self.reader_chapter = updated
                    self.page.pop_dialog()
                    self.refresh_library()
                    self.render()
                    self.toast("Chapter moved")
                except RecallAPIError as exc:
                    status_t.value = exc.message
                    status_t.color = self.p.danger
                    go_btn.disabled = False
                    go_btn.content = ft.Text("Move")
                    self.page.update()

            threading.Thread(target=_do, daemon=True).start()

        go_btn.on_click = move
        self.page.show_dialog(ft.AlertDialog(
            title=ft.Text("Move Chapter"),
            content=ft.Column([col_dd, status_t], tight=True, width=300),
            actions=[ft.TextButton("Cancel", on_click=lambda _: self.page.pop_dialog()), go_btn],
        ))

    def _show_new_chapter_dialog(self) -> None:
        title_f = self._tf(label="Chapter title", autofocus=True)
        body_f = self._tf(label="Markdown content", hint_text="Write your notes here...", multiline=True, min_lines=5, max_lines=10)
        status_t = ft.Text("", size=11, color=self.p.muted)
        go_btn = ft.FilledButton("Create", bgcolor=self.p.accent, color=self._on_primary())

        def create(_: Any) -> None:
            title_val = (title_f.value or "").strip()
            body_val = body_f.value or ""
            if not title_val:
                self.toast("Enter a chapter title", is_error=True)
                return
            go_btn.disabled = True
            go_btn.content = busy_ring(self._on_primary(), size=16)
            status_t.value = "Creating chapter…"
            self.page.update()

            def _do() -> None:
                try:
                    created = self.client.create_chapter(title_val, body_val, self.selected_collection_id)
                    self.page.pop_dialog()
                    self.refresh_library()
                    if created and created.get("id"):
                        self.reader_chapter = created
                        self.reader_translated_text = ""
                        self.reader_studio = False
                        self.reader_topics_open = False
                        self.reader_attachments_open = False
                        self.reader_editing = not bool(body_val.strip())
                        self.reader_draft_title = None
                        self.reader_draft_content = None
                    self.render()
                    self.toast("Chapter created")
                except RecallAPIError as exc:
                    status_t.value = exc.message
                    status_t.color = self.p.danger
                    go_btn.disabled = False
                    go_btn.content = ft.Text("Create")
                    self.page.update()

            threading.Thread(target=_do, daemon=True).start()

        go_btn.on_click = create
        self.page.show_dialog(ft.AlertDialog(
            title=ft.Text("New Chapter"),
            content=ft.Column([title_f, body_f, status_t], tight=True, spacing=10, width=320),
            actions=[ft.TextButton("Cancel", on_click=lambda _: self.page.pop_dialog()), go_btn],
        ))

    # ------------------------------------------------------------------
    # Quick AI Generation Dialogs
    # ------------------------------------------------------------------
    def _open_generate_quiz_dialog(self) -> None:
        if not self.chapters:
            self.toast("Create a chapter first", is_error=True)
            return
        ch_dd = ft.Dropdown(label="Chapter", value=self.tutor_chapter_id or str(self.chapters[0].get("id")), dense=True, menu_height=340, options=[ft.dropdown.Option(str(c.get("id")), _short_chapter_label(c.get("title"), str(c.get("id")))) for c in self.chapters])
        count_dd = ft.Dropdown(label="Questions", value="5", dense=True, options=[ft.dropdown.Option("3"), ft.dropdown.Option("5"), ft.dropdown.Option("8")])
        lang_dd = ft.Dropdown(label="Language", value="en-IN", dense=True, options=[ft.dropdown.Option(code, label) for code, label in SUPPORTED_LANGUAGES])
        model_dd = ft.Dropdown(label="Model", value=self.selected_ai_model or "sarvam-105b", dense=True, options=_model_options(self))
        status_t = ft.Text("", size=11, color=self.p.muted)
        go_btn = ft.FilledButton("Generate", bgcolor=self.p.accent, color=self._on_primary())

        def run(_: Any) -> None:
            cid = ch_dd.value or ""
            cnt = int(count_dd.value or "5")
            lang = lang_dd.value or "en-IN"
            model = model_dd.value or "sarvam-105b"
            self.selected_ai_model = model
            go_btn.disabled = True
            go_btn.content = busy_ring(self._on_primary(), size=16)
            status_t.value = "Generating quiz with Sarvam AI…"
            self.page.update()

            def worker() -> None:
                try:
                    saved = self.client.generate_quiz(cid, count=cnt, language=lang, model=model)
                    self.page.pop_dialog()
                    self.refresh_quizzes()
                    self.start_quiz_player(saved)
                    self.toast("AI quiz generated!")
                except RecallAPIError as exc:
                    status_t.value = exc.message
                    status_t.color = self.p.danger
                    go_btn.disabled = False
                    go_btn.content = ft.Text("Generate")
                    self.page.update()

            threading.Thread(target=worker, daemon=True).start()

        go_btn.on_click = run
        self.page.show_dialog(ft.AlertDialog(
            title=ft.Text("Generate AI Quiz"),
            content=ft.Column([ch_dd, count_dd, lang_dd, model_dd, status_t], tight=True, spacing=8, width=320),
            actions=[ft.TextButton("Cancel", on_click=lambda _: self.page.pop_dialog()), go_btn],
        ))

    def _open_generate_flashcards_dialog(self) -> None:
        if not self.chapters:
            self.toast("Create a chapter first", is_error=True)
            return
        ch_dd = ft.Dropdown(label="Chapter", value=self.tutor_chapter_id or str(self.chapters[0].get("id")), dense=True, menu_height=340, options=[ft.dropdown.Option(str(c.get("id")), _short_chapter_label(c.get("title"), str(c.get("id")))) for c in self.chapters])
        count_dd = ft.Dropdown(label="Cards", value="8", dense=True, options=[ft.dropdown.Option("5"), ft.dropdown.Option("8"), ft.dropdown.Option("12")])
        lang_dd = ft.Dropdown(label="Language", value="en-IN", dense=True, options=[ft.dropdown.Option(code, label) for code, label in SUPPORTED_LANGUAGES])
        status_t = ft.Text("", size=11, color=self.p.muted)
        go_btn = ft.FilledButton("Generate", bgcolor=self.p.accent, color=self._on_primary())

        def run(_: Any) -> None:
            cid = ch_dd.value or ""
            cnt = int(count_dd.value or "8")
            lang = lang_dd.value or "en-IN"
            go_btn.disabled = True
            go_btn.content = busy_ring(self._on_primary(), size=16)
            status_t.value = "Generating SM-2 flashcards…"
            self.page.update()

            def worker() -> None:
                try:
                    res = self.client.generate_flashcards(cid, count=cnt, language=lang, model=self.selected_ai_model)
                    self.page.pop_dialog()
                    self.refresh_flashcards()
                    self.study_segment = "flashcards"
                    self.active_tab = 2
                    self.render()
                    self.toast(f"Generated {res.get('count', cnt)} flashcards!")
                except RecallAPIError as exc:
                    status_t.value = exc.message
                    status_t.color = self.p.danger
                    go_btn.disabled = False
                    go_btn.content = ft.Text("Generate")
                    self.page.update()

            threading.Thread(target=worker, daemon=True).start()

        go_btn.on_click = run
        self.page.show_dialog(ft.AlertDialog(
            title=ft.Text("Generate Flashcards"),
            content=ft.Column([ch_dd, count_dd, lang_dd, status_t], tight=True, spacing=8, width=320),
            actions=[ft.TextButton("Cancel", on_click=lambda _: self.page.pop_dialog()), go_btn],
        ))

    # ------------------------------------------------------------------
    # Chapter Reader, Editor, TTS, Topics, Attachments & AI Studio
    # ------------------------------------------------------------------
    def _markdown_style_sheet(self) -> ft.MarkdownStyleSheet:
        return ft.MarkdownStyleSheet(
            block_spacing=12,
            p_text_style=ft.TextStyle(color=self.p.ink, size=14, height=1.55),
            p_padding=ft.Padding.only(bottom=6),
            h1_text_style=ft.TextStyle(font_family=FONT_SERIF, color=self.p.ink, size=24, weight=ft.FontWeight.BOLD, height=1.3),
            h1_padding=ft.Padding.only(top=14, bottom=6),
            h2_text_style=ft.TextStyle(font_family=FONT_SERIF, color=self.p.ink, size=20, weight=ft.FontWeight.BOLD, height=1.3),
            h2_padding=ft.Padding.only(top=16, bottom=6),
            h3_text_style=ft.TextStyle(font_family=FONT_SERIF, color=self.p.ink, size=17, weight=ft.FontWeight.W_600, height=1.35),
            h3_padding=ft.Padding.only(top=12, bottom=4),
            strong_text_style=ft.TextStyle(color=self.p.ink, weight=ft.FontWeight.BOLD),
            em_text_style=ft.TextStyle(color=self.p.ink, italic=True),
            a_text_style=ft.TextStyle(color=self.p.accent, decoration=ft.TextDecoration.UNDERLINE),
            code_text_style=ft.TextStyle(font_family=FONT_MONO, color=self.p.ink, size=12, bgcolor=self.p.sidebar),
            codeblock_padding=12,
            codeblock_decoration=ft.BoxDecoration(bgcolor=self.p.sidebar, border=ft.Border.all(1, self.p.border), border_radius=ft.BorderRadius.all(RADIUS_SM)),
            blockquote_text_style=ft.TextStyle(color=self.p.muted, size=13, italic=True),
            blockquote_padding=ft.Padding.only(left=12, top=6, bottom=6, right=10),
            blockquote_decoration=ft.BoxDecoration(bgcolor=self.p.sidebar, border=ft.Border.only(left=ft.BorderSide(3, self.p.accent))),
            horizontal_rule_decoration=ft.BoxDecoration(border=ft.Border.only(bottom=ft.BorderSide(1, self.p.border))),
            table_head_text_style=ft.TextStyle(color=self.p.ink, size=12, weight=ft.FontWeight.BOLD),
            table_body_text_style=ft.TextStyle(color=self.p.ink, size=12),
            table_cells_padding=ft.Padding.symmetric(horizontal=8, vertical=6),
            list_bullet_text_style=ft.TextStyle(color=self.p.ink, size=14),
            list_indent=20,
        )

    def _has_notes_placeholder(self, text: str) -> bool:
        return "write your notes here..." in (text or "").lower()

    def _strip_notes_placeholder(self, text: str) -> str:
        cleaned = (text or "").replace("## Notes\n\nWrite your notes here...\n\n---\n\n", "")
        cleaned = cleaned.replace("## Notes\n\nWrite your notes here...", "")
        cleaned = cleaned.replace("Write your notes here...", "")
        return cleaned.strip()

    def open_chapter(self, chapter_id: str) -> None:
        stub = next((c for c in self.chapters if str(c.get("id")) == chapter_id), {"id": chapter_id, "title": "Loading chapter…"})
        self.reader_chapter = {**stub, "content": ""}
        if chapter_id and chapter_id != self.tutor_chapter_id:
            self.tutor_chapter_id = chapter_id
            if self.tutor_history_chapter_id and self.tutor_history_chapter_id != chapter_id:
                self.tutor_messages = []
                self.tutor_history_chapter_id = chapter_id
        self.reader_translated_text = ""
        self.reader_translating = False
        self.reader_editing = False
        self.reader_saving = False
        self.reader_studio = False
        self.reader_topics_open = False
        self.reader_attachments_open = False
        self.studio_result_md = ""
        self.studio_result_title = ""
        self.reader_draft_title = None
        self.reader_draft_content = None

        def _do() -> None:
            try:
                self.reader_chapter = self.client.read_chapter(chapter_id)
            except RecallAPIError as exc:
                self.reader_chapter = None
                raise exc

        self._run_bg("open_chapter", _do)

    def _toggle_reader_edit(self) -> None:
        if self.reader_translating or self.reader_saving:
            return
        self.reader_editing = not self.reader_editing
        self.reader_draft_title = None
        self.reader_draft_content = None
        self.render()

    def _build_reader_editor_view(self, ch: Dict[str, Any]) -> ft.Control:
        cid = str(ch.get("id") or "")
        orig_title = self.reader_draft_title if self.reader_draft_title is not None else str(ch.get("title") or "Untitled Chapter")
        orig_content = self.reader_draft_content if self.reader_draft_content is not None else str(ch.get("content") or ch.get("markdown") or "")
        has_placeholder = self._has_notes_placeholder(orig_content)

        title_f = self._tf(label="Chapter title", value=orig_title)
        body_f = self._tf(label="Markdown content", hint_text="Write your notes here...", value=orig_content, multiline=True, min_lines=14, max_lines=30, autofocus=True)
        stats_text = ft.Text(f"{len(orig_content.split())} words · {len(orig_content)} chars", size=11, color=self.p.muted)

        def on_body_change(e: ft.ControlEvent) -> None:
            val = e.control.value or ""
            stats_text.value = f"{len(val.split())} words · {len(val)} chars"
            stats_text.update()

        body_f.on_change = on_body_change

        def clear_placeholder(_: Any) -> None:
            body_f.value = self._strip_notes_placeholder(body_f.value or "")
            stats_text.value = f"{len((body_f.value or '').split())} words · {len(body_f.value or '')} chars"
            self.page.update()

        def save_edit(_: Any) -> None:
            if self.reader_saving:
                return
            new_title = (title_f.value or "").strip() or "Untitled Chapter"
            new_content = body_f.value or ""
            self.reader_draft_title = new_title
            self.reader_draft_content = new_content
            self.reader_saving = True
            self.render()

            def worker() -> None:
                try:
                    updated = self.client.update_chapter(cid, title=new_title, content=new_content, base_sha256=str(ch.get("base_sha256") or "") or None)
                    self.reader_chapter = updated if isinstance(updated, dict) and updated.get("id") else {**ch, "title": new_title, "content": new_content}
                    self.reader_translated_text = ""
                    self.reader_editing = False
                    self.reader_saving = False
                    self.reader_draft_title = None
                    self.reader_draft_content = None
                    self.load_workspace()
                    self.render()
                    self.toast("Chapter saved")
                except RecallAPIError as exc:
                    self.reader_saving = False
                    self.render()
                    self.toast(exc.message, is_error=True)

            threading.Thread(target=worker, daemon=True).start()

        header = ft.Container(
            bgcolor=self.p.surface,
            border=ft.Border.only(bottom=ft.BorderSide(1, self.p.border)),
            padding=ft.Padding.symmetric(horizontal=8, vertical=8),
            content=ft.Row([
                ft.IconButton(icon=ft.Icons.CLOSE, tooltip="Cancel", disabled=self.reader_saving, on_click=lambda _: self._toggle_reader_edit()),
                ft.Text("Edit Chapter", font_family=FONT_SERIF, size=16, weight=ft.FontWeight.BOLD, color=self.p.ink, expand=True),
                ft.FilledButton("Saving..." if self.reader_saving else "Save", bgcolor=self.p.accent, color=self._on_primary(), disabled=self.reader_saving, on_click=save_edit),
            ], spacing=6),
        )
        return ft.Container(
            expand=True,
            bgcolor=self.p.bg,
            content=ft.Column([header, ft.ListView(expand=True, padding=16, spacing=10, controls=[title_f, ft.Row([stats_text, *([ft.TextButton("Remove placeholder", on_click=clear_placeholder)] if has_placeholder else [])], alignment=ft.MainAxisAlignment.SPACE_BETWEEN), body_f])], spacing=0, expand=True),
        )

    def _build_reader_view(self) -> ft.Control:
        ch = self.reader_chapter or {}
        if self.reader_editing:
            return self._build_reader_editor_view(ch)

        cid = str(ch.get("id") or "")
        title = str(ch.get("title") or "Chapter")
        content_md = str(ch.get("content") or ch.get("markdown") or "")
        display_md = content_md if content_md.strip() else "_No notes yet. Tap **Edit** above to start writing._"
        shown_md = self.reader_translated_text or display_md
        has_placeholder = (not self.reader_translated_text) and self._has_notes_placeholder(content_md)

        lang_dd = ft.Dropdown(value=self.reader_lang, dense=True, expand=True, options=[ft.dropdown.Option(code, label) for code, label in SUPPORTED_LANGUAGES])
        style_dd = ft.Dropdown(value=self.reader_style, dense=True, width=112, options=[ft.dropdown.Option(code, label) for code, label in TRANSLATE_STYLES])

        def do_translate(_: Any) -> None:
            if self.reader_translating:
                return
            self.reader_lang = lang_dd.value or "hi-IN"
            self.reader_style = style_dd.value or "formal"
            self.reader_translating = True
            self.render()

            def worker() -> None:
                try:
                    res = self.client.translate_text(display_md[:3000], target_language=self.reader_lang, style=self.reader_style, chapter_id=cid, title=title)
                    translated = str(res.get("proposed_content") or res.get("translated_content") or res.get("translatedText") or res.get("text") or "")
                    if not translated:
                        raise RecallAPIError(500, "Empty translation returned.")
                    if self.reader_chapter and str(self.reader_chapter.get("id")) == cid:
                        self.reader_translated_text = translated
                        self.reader_translating = False
                        self.render()
                        self.toast(f"Translated to {self.reader_lang}")
                except RecallAPIError as exc:
                    self.reader_translating = False
                    self.render()
                    self.toast(exc.message, is_error=True)

            threading.Thread(target=worker, daemon=True).start()

        header = ft.Container(
            bgcolor=self.p.surface,
            border=ft.Border.only(bottom=ft.BorderSide(1, self.p.border)),
            padding=ft.Padding.symmetric(horizontal=4, vertical=8),
            content=ft.Row(
                [
                    ft.IconButton(icon=ft.Icons.ARROW_BACK, on_click=lambda _: self._close_reader()),
                    ft.Text(title, font_family=FONT_SERIF, size=15, weight=ft.FontWeight.BOLD, color=self.p.ink, expand=True, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                    ft.IconButton(
                        icon=ft.Icons.VOLUME_UP_OUTLINED,
                        icon_size=19,
                        tooltip="Read Aloud (Bulbul TTS)" if is_tts_supported(self.reader_lang if self.reader_translated_text else "en-IN") else "Bulbul TTS supports 11 languages; translation & text still work.",
                        icon_color=self.p.accent if is_tts_supported(self.reader_lang if self.reader_translated_text else "en-IN") else self.p.muted,
                        disabled=not is_tts_supported(self.reader_lang if self.reader_translated_text else "en-IN"),
                        on_click=lambda _: self.play_tts_chunks(shown_md, self.reader_lang if self.reader_translated_text else "en-IN"),
                    ),
                    ft.IconButton(icon=ft.Icons.AUTO_AWESOME, icon_size=19, tooltip="AI Studio", icon_color=self.p.accent, on_click=lambda _: (setattr(self, "reader_studio", True), self.render())),
                    ft.IconButton(icon=ft.Icons.EDIT_OUTLINED, icon_size=19, tooltip="Edit notes", icon_color=self.p.ink, disabled=self.reader_translating, on_click=lambda _: self._toggle_reader_edit()),
                ],
                spacing=0,
            ),
        )

        quick_bar = ft.Container(
            padding=ft.Padding.symmetric(horizontal=10, vertical=4),
            bgcolor=self.p.surface,
            border=ft.Border.only(bottom=ft.BorderSide(1, self.p.border)),
            content=ft.Row(
                [
                    ft.TextButton("Topics & Packs", icon=ft.Icons.LIST_ALT, on_click=lambda _: self.open_chapter_topics()),
                    ft.TextButton("Attach", icon=ft.Icons.ATTACH_FILE, on_click=lambda _: self.open_chapter_attachments()),
                    ft.TextButton("Move", icon=ft.Icons.DRIVE_FILE_MOVE_OUTLINE, on_click=lambda _: self._show_move_chapter_dialog(ch)),
                    ft.TextButton("Archive", icon=ft.Icons.ARCHIVE_OUTLINED, on_click=lambda _: self._set_chapter_status(cid, "archived")),
                ],
                scroll=ft.ScrollMode.AUTO,
                spacing=2,
            ),
        )

        translate_action: ft.Control = (
            ft.Container(width=36, height=36, alignment=ft.Alignment(0, 0), content=ft.ProgressRing(width=18, height=18, stroke_width=2))
            if self.reader_translating
            else ft.IconButton(icon=ft.Icons.TRANSLATE, tooltip="Translate chapter", icon_color=self.p.accent, on_click=do_translate)
        )

        toolbar = ft.Container(
            padding=ft.Padding.symmetric(horizontal=12, vertical=8),
            bgcolor=self.p.sidebar,
            border=ft.Border.only(bottom=ft.BorderSide(1, self.p.border)),
            content=ft.Row([lang_dd, style_dd, translate_action, ft.IconButton(icon=ft.Icons.CLOSE, tooltip="Show Original", visible=bool(self.reader_translated_text), on_click=lambda _: self._clear_translation())], spacing=6),
        )

        body_items: List[ft.Control] = []
        if self.is_busy("open_chapter"):
            body_items.extend(skeleton_reader(self.p))
        else:
            if has_placeholder:
                body_items.append(
                    ft.Container(
                        padding=ft.Padding.symmetric(horizontal=12, vertical=10),
                        bgcolor=self.p.accent_soft,
                        border=ft.Border.all(1, self.p.accent),
                        border_radius=RADIUS_MD,
                        on_click=lambda _: self._toggle_reader_edit(),
                        content=ft.Row([ft.Icon(ft.Icons.EDIT_NOTE, size=18, color=self.p.accent), ft.Text("Starter notes placeholder detected — tap to write your own notes.", size=12, color=self.p.ink, expand=True), ft.Text("Edit", size=12, weight=ft.FontWeight.W_600, color=self.p.accent)], spacing=8),
                    )
                )
            body_items.append(ft.Markdown(shown_md, selectable=True, soft_line_break=True, extension_set=ft.MarkdownExtensionSet.GITHUB_WEB, md_style_sheet=self._markdown_style_sheet()))

        reader_rows: List[ft.Control] = [header]
        if self.is_busy("open_chapter") or self.reader_translating:
            reader_rows.append(loading_bar(self.p))
        reader_rows.extend([quick_bar, toolbar, ft.ListView(expand=True, padding=16, spacing=12, controls=body_items)])
        return ft.Container(expand=True, bgcolor=self.p.bg, content=ft.Column(reader_rows, spacing=0, expand=True))

    def _close_reader(self) -> None:
        self.reader_chapter = None
        self.reader_translated_text = ""
        self.reader_translating = False
        self.reader_editing = False
        self.reader_saving = False
        self.reader_studio = False
        self.reader_topics_open = False
        self.reader_attachments_open = False
        self.reader_draft_title = None
        self.reader_draft_content = None
        self.render()

    def _clear_translation(self) -> None:
        self.reader_translated_text = ""
        self.render()

    # ------------------------------------------------------------------
    # Tab 2: Study (Quizzes + Assessments | Cards | PRs | Timer)
    # ------------------------------------------------------------------
    def _build_study_tab(self) -> ft.Control:
        def seg_btn(key: str, label: str) -> ft.Control:
            active = self.study_segment == key
            return ft.Container(
                expand=True,
                padding=ft.Padding.symmetric(vertical=8),
                border_radius=RADIUS_PILL,
                bgcolor=self.p.accent if active else self.p.sidebar,
                alignment=ft.Alignment(0, 0),
                ink=True,
                content=ft.Text(label, size=11, weight=ft.FontWeight.W_600, color=self._on_primary() if active else self.p.ink),
                on_click=lambda _, k=key: self._set_study_seg(k),
            )

        if self.study_segment == "quizzes":
            body_controls = self._build_quizzes_section()
        elif self.study_segment == "flashcards":
            body_controls = build_flashcards_section(self)
        elif self.study_segment == "prs":
            body_controls = self._build_prs_section()
        else:
            body_controls = self._build_timer_section()

        return ft.ListView(
            expand=True,
            padding=16,
            spacing=12,
            controls=[
                ft.Text("Study Hub", font_family=FONT_SERIF, size=22, weight=ft.FontWeight.BOLD, color=self.p.ink),
                ft.Row([seg_btn("quizzes", "Quizzes"), seg_btn("flashcards", "Cards"), seg_btn("prs", "PRs"), seg_btn("timer", "Timer")], spacing=5),
                *body_controls,
            ],
        )

    def _set_study_seg(self, key: str) -> None:
        self.study_segment = key
        self.render()

    def _build_quizzes_section(self) -> List[ft.Control]:
        controls: List[ft.Control] = [
            ft.FilledButton("Generate AI Quiz (Sarvam 105B)", icon=ft.Icons.AUTO_AWESOME, bgcolor=self.p.accent, color=self._on_primary(), on_click=lambda _: self._open_generate_quiz_dialog())
        ]
        if not self.quizzes:
            controls.append(self._card(ft.Text("No saved quizzes yet.", size=13, color=self.p.muted)))
        for q in self.quizzes:
            qid = str(q.get("id") or "")
            qs = q.get("questions") or []
            score = q.get("lastScore")
            meta = f"{len(qs)} questions" + (f" · Last score: {score}" if score is not None else "")
            controls.append(
                self._card(
                    ft.Column(
                        [
                            ft.Row([ft.Text(str(q.get("title") or "Quiz"), size=14, weight=ft.FontWeight.W_600, color=self.p.ink, expand=True), ft.IconButton(icon=ft.Icons.DELETE_OUTLINE, icon_size=16, icon_color=self.p.muted, tooltip="Delete quiz", on_click=lambda _, _id=qid: self._delete_quiz(_id))]),
                            ft.Text(meta, size=11, color=self.p.muted),
                            ft.FilledButton("Play Quiz", bgcolor=self.p.accent_soft, color=self.p.accent, on_click=lambda _, _q=q: self.start_quiz_player(_q)),
                        ],
                        spacing=6,
                    )
                )
            )
        if self.assessments:
            controls.append(ft.Text(f"Saved Assessments ({len(self.assessments)})", size=13, weight=ft.FontWeight.W_600, color=self.p.ink))
            for a in self.assessments:
                aid = str(a.get("id") or "")
                controls.append(
                    self._card(
                        ft.Column(
                            [
                                ft.Row([ft.Text(str(a.get("title") or "Assessment"), size=13, weight=ft.FontWeight.W_600, color=self.p.ink, expand=True), ft.IconButton(icon=ft.Icons.DELETE_OUTLINE, icon_size=16, icon_color=self.p.muted, tooltip="Delete assessment", on_click=lambda _, _id=aid: self._delete_assessment(_id))]),
                                ft.Text(f"{a.get('mode', 'quiz')} · {a.get('difficulty', 'medium')} · {a.get('totalMarks', '?')} marks · {a.get('timeLimitMin', '?')} min", size=11, color=self.p.muted),
                                ft.FilledButton("Start Assessment", bgcolor=self.p.accent_soft, color=self.p.accent, on_click=lambda _, _id=aid: self.start_assessment_runner(_id)),
                            ],
                            spacing=4,
                        )
                    )
                )
        return controls

    def _delete_quiz(self, quiz_id: str) -> None:
        prev = list(self.quizzes)
        self.quizzes = [q for q in self.quizzes if str(q.get("id")) != quiz_id]
        self.render()
        self.toast("Quiz deleted")

        def worker() -> None:
            try:
                self.client.delete_quiz(quiz_id)
                self.refresh_quizzes()
            except RecallAPIError as exc:
                self.quizzes = prev
                self.toast(exc.message, is_error=True)
            self.render()

        threading.Thread(target=worker, daemon=True).start()

    def _delete_assessment(self, assessment_id: str) -> None:
        prev = list(self.assessments)
        self.assessments = [a for a in self.assessments if str(a.get("id")) != assessment_id]
        self.render()
        self.toast("Assessment deleted")

        def worker() -> None:
            try:
                self.client.delete_assessment(assessment_id)
                self.refresh_quizzes()
            except RecallAPIError as exc:
                self.assessments = prev
                self.toast(exc.message, is_error=True)
            self.render()

        threading.Thread(target=worker, daemon=True).start()

    def _build_pr_row_card(self, pr: Dict[str, Any], compact: bool = False) -> ft.Control:
        pid = str(pr.get("id") or "")
        status = str(pr.get("status") or "pending").lower()
        is_approved = status in ("approved", "merged")
        fg = self.p.amber if status == "pending" else (self.p.add_ink if is_approved else self.p.del_ink)
        bg = self.p.amber_soft if status == "pending" else (self.p.add_bg if is_approved else self.p.del_bg)
        pr_busy = self.is_busy(f"pr:{pid}")
        actions: List[ft.Control] = [ft.TextButton("Diff / Edit", disabled=pr_busy, on_click=lambda _, _id=pid: self.open_pr_detail(_id))]
        if status == "pending":
            actions.append(ft.FilledButton("Approve", bgcolor=self.p.accent, color=self._on_primary(), disabled=pr_busy, on_click=lambda _, _id=pid: self._pr_action("merge", _id)))
            actions.append(ft.OutlinedButton("Reject", disabled=pr_busy, on_click=lambda _, _id=pid: self._pr_action("reject", _id)))
        elif is_approved:
            actions.append(ft.OutlinedButton("Revert", disabled=pr_busy, on_click=lambda _, _id=pid: self._pr_action("revert", _id)))
        if pr_busy:
            actions.append(busy_ring(self.p.accent, size=16))
        inner = ft.Column(
            [
                ft.Row([ft.Text(_clean_title(pr.get("title"), pid), size=12 if compact else 13, weight=ft.FontWeight.W_600, color=self.p.ink, expand=True, max_lines=2, overflow=ft.TextOverflow.ELLIPSIS), self._pill(status.upper(), fg, bg)]),
                ft.Text(_clean_title(pr.get("summary") or pr.get("chapterTitle") or "", ""), size=10 if compact else 11, color=self.p.muted, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                ft.Row(actions, spacing=6, wrap=True),
            ],
            spacing=4 if compact else 6,
        )
        if compact:
            return ft.Container(
                padding=10,
                bgcolor=self.p.bg,
                border=ft.Border.all(1, self.p.border),
                border_radius=RADIUS_SM,
                on_click=lambda _, _id=pid: self.open_pr_detail(_id),
                content=inner,
            )
        return self._card(inner, on_click=lambda _, _id=pid: self.open_pr_detail(_id))

    def _toggle_pr_group(self, group_key: str) -> None:
        if group_key in self.expanded_pr_groups:
            self.expanded_pr_groups.remove(group_key)
        else:
            self.expanded_pr_groups.add(group_key)
        self.render()

    def _build_prs_section(self) -> List[ft.Control]:
        if not self.reviews:
            return [self._card(ft.Text("No Pull Requests yet.", size=13, color=self.p.muted))]

        doc_names = {str(d.get("id")): _clean_doc_title(str(d.get("filename") or d.get("title") or "")) for d in self.documents if d.get("id")}
        grouped: Dict[str, List[Dict[str, Any]]] = {}
        order: List[str] = []
        singles: List[Dict[str, Any]] = []

        for pr in self.reviews:
            doc_id = str(pr.get("sourceDocumentId") or "").strip()
            if doc_id:
                if doc_id not in grouped:
                    grouped[doc_id] = []
                    order.append(doc_id)
                grouped[doc_id].append(pr)
            else:
                singles.append(pr)

        cards: List[ft.Control] = []
        if self.pr_merge_total > 0:
            cards.append(
                status_banner(
                    f"Merging {self.pr_merge_done} / {self.pr_merge_total} chapter PR(s)…",
                    self.p,
                    value=self.pr_merge_done / max(1, self.pr_merge_total),
                    detail=self.pr_merge_label[:48],
                )
            )
        for doc_id in order:
            items = grouped[doc_id]
            if len(items) == 1:
                singles.append(items[0])
                continue
            pending_items = [r for r in items if str(r.get("status") or "").lower() == "pending"]
            approved_count = sum(1 for r in items if str(r.get("status") or "").lower() in ("approved", "merged"))
            rejected_count = sum(1 for r in items if str(r.get("status") or "").lower() == "rejected")
            group_title = doc_names.get(doc_id) or _clean_doc_title(str(items[0].get("title") or doc_id))
            expanded = doc_id in self.expanded_pr_groups

            badges: List[ft.Control] = [self._pill(f"{len(items)} chapters", self.p.ink, self.p.sidebar)]
            if pending_items:
                badges.append(self._pill(f"{len(pending_items)} pending", self.p.amber, self.p.amber_soft))
            if approved_count:
                badges.append(self._pill(f"{approved_count} merged", self.p.add_ink, self.p.add_bg))
            if rejected_count:
                badges.append(self._pill(f"{rejected_count} rejected", self.p.del_ink, self.p.del_bg))

            header_controls: List[ft.Control] = [
                ft.Row(
                    [
                        ft.Icon(ft.Icons.MENU_BOOK_OUTLINED, size=20, color=self.p.accent),
                        ft.Text(group_title, size=14, weight=ft.FontWeight.W_600, color=self.p.ink, expand=True, max_lines=2, overflow=ft.TextOverflow.ELLIPSIS),
                        ft.Icon(ft.Icons.EXPAND_LESS if expanded else ft.Icons.EXPAND_MORE, size=22, color=self.p.muted),
                    ],
                    spacing=8,
                ),
                ft.Row(badges, spacing=6, wrap=True),
            ]
            pending_ids = [str(r.get("id")) for r in pending_items if r.get("id")]
            action_row: List[ft.Control] = [
                ft.TextButton(
                    "Hide chapters" if expanded else f"Show all {len(items)} chapters",
                    on_click=lambda _, _k=doc_id: self._toggle_pr_group(_k),
                )
            ]
            if pending_ids:
                action_row.insert(
                    0,
                    ft.FilledButton(
                        f"Approve All ({len(pending_ids)})",
                        icon=ft.Icons.DONE_ALL,
                        bgcolor=self.p.accent,
                        color=self._on_primary(),
                        on_click=lambda _, _ids=pending_ids, _name=group_title: self._merge_pr_ids(_ids, _name),
                    ),
                )
            header_controls.append(ft.Row(action_row, spacing=6, wrap=True))

            group_body: List[ft.Control] = [
                ft.Container(
                    on_click=lambda _, _k=doc_id: self._toggle_pr_group(_k),
                    content=ft.Column(header_controls, spacing=8),
                )
            ]
            if expanded:
                group_body.append(ft.Container(height=4))
                group_body.extend([self._build_pr_row_card(pr, compact=True) for pr in items])

            cards.append(self._card(ft.Column(group_body, spacing=6)))

        for pr in singles:
            cards.append(self._build_pr_row_card(pr, compact=False))

        return cards

    def _merge_pr_ids(self, proposal_ids: List[str], label: str = "PRs") -> None:
        if not proposal_ids or self.pr_merge_total > 0:
            return
        self.pr_merge_done = 0
        self.pr_merge_total = len(proposal_ids)
        self.pr_merge_label = label
        self.render()

        def worker() -> None:
            ok_count = 0
            fail_count = 0
            for idx, pid in enumerate(proposal_ids, start=1):
                try:
                    self.client.merge_review(pid)
                    ok_count += 1
                except RecallAPIError:
                    fail_count += 1
                self.pr_merge_done = idx
                self.render()
            self.pr_merge_done = 0
            self.pr_merge_total = 0
            self.pr_merge_label = ""
            self.refresh_reviews()
            self.refresh_library()
            self.render()
            msg = f"Merged {ok_count} chapter(s) into Library!" + (f" ({fail_count} failed)" if fail_count else "")
            self.toast(msg, is_error=(ok_count == 0 and fail_count > 0))

        threading.Thread(target=worker, daemon=True).start()

    def _pr_action(self, action: str, proposal_id: str) -> None:
        def _do() -> None:
            if action == "merge":
                self.client.merge_review(proposal_id)
            elif action == "reject":
                self.client.reject_review(proposal_id)
            else:
                self.client.revert_review(proposal_id)
            self.refresh_reviews()
            if action in ("merge", "revert"):
                self.refresh_library()

        self._run_bg(f"pr:{proposal_id}", _do, toast_ok=f"PR {action}d")

    def _format_clock(self) -> str:
        mins, secs = divmod(max(0, self.timer_seconds), 60)
        return f"{mins:02d}:{secs:02d}"

    def _build_timer_section(self) -> List[ft.Control]:
        clock_text = ft.Text(self._format_clock(), font_family=FONT_MONO, size=48, weight=ft.FontWeight.BOLD, color=self.p.accent)
        self._timer_clock_text = clock_text

        focus_f = self._tf(label="Focus (m)", value=str(self.pomo_focus_min))
        break_f = self._tf(label="Break (m)", value=str(self.pomo_break_min))
        long_f = self._tf(label="Long (m)", value=str(self.pomo_long_min))

        def set_preset(m: int) -> None:
            self.timer_running = False
            self.timer_mode_min = m
            self.timer_seconds = m * 60
            self.render()

        def save_settings(_: Any) -> None:
            try:
                f, b, l = max(1, int(focus_f.value or "25")), max(1, int(break_f.value or "5")), max(1, int(long_f.value or "15"))
            except ValueError as exc:
                self.toast(str(exc), is_error=True)
                return

            def _do() -> None:
                self.client.update_pomodoro_settings({"focusMin": f, "shortBreakMin": b, "longBreakMin": l})
                self.pomo_focus_min, self.pomo_break_min, self.pomo_long_min = f, b, l

            self._run_bg("pomo_save", _do, toast_ok="Pomodoro settings saved")

        def toggle_timer(_: Any) -> None:
            if self.timer_running:
                self.timer_running = False
                self.render()
                return
            self.timer_running = True
            self.render()

            def tick() -> None:
                while self.timer_running and self.timer_seconds > 0:
                    time.sleep(1)
                    if not self.timer_running:
                        break
                    self.timer_seconds -= 1
                    ref = self._timer_clock_text
                    if ref is not None:
                        try:
                            ref.value = self._format_clock()
                            ref.update()
                        except Exception:
                            pass
                if self.timer_seconds == 0 and self.timer_running:
                    self.timer_running = False
                    try:
                        self.client.log_pomodoro(self.timer_mode_min, f"{self.timer_mode_min}m focus")
                        self.pomo_sessions_count += 1
                        self.toast("Pomodoro complete & logged!")
                    except RecallAPIError:
                        pass
                    try:
                        self.render()
                    except Exception:
                        pass

            self._timer_thread = threading.Thread(target=tick, daemon=True)
            self._timer_thread.start()

        return [
            self._card(
                ft.Column(
                    [
                        ft.Text(f"Pomodoro Timer · {self.pomo_sessions_count} logged sessions", size=13, weight=ft.FontWeight.W_600, color=self.p.ink),
                        clock_text,
                        ft.Row([ft.OutlinedButton(f"Focus {self.pomo_focus_min}m", on_click=lambda _: set_preset(self.pomo_focus_min)), ft.OutlinedButton(f"Break {self.pomo_break_min}m", on_click=lambda _: set_preset(self.pomo_break_min)), ft.OutlinedButton(f"Long {self.pomo_long_min}m", on_click=lambda _: set_preset(self.pomo_long_min))], alignment=ft.MainAxisAlignment.CENTER, spacing=6, wrap=True),
                        ft.Row([ft.FilledButton("Pause" if self.timer_running else "Start", bgcolor=self.p.accent, color=self._on_primary(), on_click=toggle_timer), ft.OutlinedButton("Reset", on_click=lambda _: set_preset(self.timer_mode_min))], alignment=ft.MainAxisAlignment.CENTER, spacing=10),
                    ],
                    horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                    spacing=12,
                ),
                padding=22,
            ),
            self._card(
                ft.Column(
                    [
                        ft.Text("Timer Settings", size=13, weight=ft.FontWeight.W_600, color=self.p.ink),
                        ft.Row([ft.Container(content=focus_f, expand=True), ft.Container(content=break_f, expand=True), ft.Container(content=long_f, expand=True)], spacing=6),
                        ft.OutlinedButton("Save Settings", on_click=save_settings),
                    ],
                    spacing=8,
                )
            ),
        ]

    # ------------------------------------------------------------------
    # Tab 3: Voice Tutor + Mic STT (saaras:v3) + Speak-to-Recall + Auto-Speak TTS
    # ------------------------------------------------------------------
    def _active_tutor_chapter_title(self) -> str:
        for ch in self.chapters:
            if str(ch.get("id")) == str(self.tutor_chapter_id):
                return _clean_title(ch.get("title"), str(self.tutor_chapter_id))
        return ""

    def _set_tutor_chapter(self, chapter_id: str) -> None:
        cid = str(chapter_id or "").strip()
        if not cid or cid == self.tutor_chapter_id:
            return
        self.tutor_chapter_id = cid
        if self.tutor_history_chapter_id and self.tutor_history_chapter_id != cid:
            self.tutor_messages = []
            self.tutor_history_chapter_id = cid

    def _send_tutor_message(self, text: str) -> None:
        clean = text.strip()
        if not clean or self.tutor_busy:
            return
        if not self.tutor_chapter_id:
            self.toast("Select a chapter first.", is_error=True)
            return
        if self.tutor_history_chapter_id and self.tutor_history_chapter_id != self.tutor_chapter_id:
            self.tutor_messages = []
        self.tutor_history_chapter_id = self.tutor_chapter_id
        history_before = list(self.tutor_messages[-8:])
        self.tutor_messages.append({"role": "user", "content": clean})
        self.tutor_busy = True
        self.tutor_status = "Thinking & generating voice..." if self.tutor_auto_speak else "Thinking..."
        self.render()
        cid = self.tutor_chapter_id
        lang = self.tutor_lang
        model = self.selected_ai_model
        speak = self.tutor_auto_speak and is_tts_supported(lang)

        def worker() -> None:
            try:
                res = self.client.voice_tutor(cid, clean, history=history_before, target_language=lang, speak=self.tutor_auto_speak, model=model)
                reply = str(res.get("reply") or res.get("answer") or res.get("text") or "Done.").strip()
                self.tutor_messages.append({"role": "assistant", "content": reply})
                self.tutor_busy = False
                self.tutor_status = ""
                if res.get("tts_notice"):
                    self.toast(str(res["tts_notice"]), is_error=False)
                b64 = str(res.get("audio_base64") or "")
                if speak and b64:
                    try:
                        audio_bytes = base64.b64decode(b64)
                        spoken_key_text = _strip_markdown_for_tts(reply)[:1500]
                        self.last_tts_text = spoken_key_text
                        self.last_tts_lang = lang
                        stored_path = save_cached_tts(
                            tts_cache_key(spoken_key_text, language=lang, pace=self.tts_pace, codec="mp3"),
                            audio_bytes,
                            mime_type=str(res.get("mime_type") or "audio/mpeg"),
                        )
                        self._play_audio_bytes(
                            audio_bytes,
                            f"Tutor · {lang} (Saved)",
                            pace=self.tts_pace,
                            cached_path=stored_path,
                        )
                        return
                    except Exception as dec_exc:
                        self.toast(f"Audio playback error: {dec_exc}", is_error=True)
            except RecallAPIError as first_exc:
                try:
                    res = self.client.explain_chapter(cid, clean, target_language=lang, model=model)
                    reply = str(res.get("explanation") or res.get("answer") or res.get("text") or "Done.").strip()
                    self.toast("Voice Tutor used chapter explain fallback.", is_error=False)
                    self.tutor_messages.append({"role": "assistant", "content": reply})
                    self.tutor_busy = False
                    self.tutor_status = ""
                    self.render()
                    if speak and reply:
                        self.play_tts_text(_strip_markdown_for_tts(reply)[:1200], lang, pace=self.tts_pace)
                    return
                except RecallAPIError as exc2:
                    reply = f"Error: {exc2.message or first_exc.message}"
                    self.toast(exc2.message or first_exc.message, is_error=True)
                self.tutor_messages.append({"role": "assistant", "content": reply})
                self.tutor_busy = False
                self.tutor_status = ""
            self.render()

        threading.Thread(target=worker, daemon=True).start()

    def _build_voice_tab(self) -> ft.Control:
        valid_ids = {str(c.get("id")) for c in self.chapters if c.get("id")}
        if self.tutor_chapter_id not in valid_ids:
            self.tutor_chapter_id = str(self.chapters[0].get("id") or "") if self.chapters else ""
        ch_dd = ft.Dropdown(
            label="Chapter",
            value=self.tutor_chapter_id or None,
            dense=True,
            expand=True,
            menu_height=340,
            options=[ft.dropdown.Option(str(c.get("id")), _short_chapter_label(c.get("title"), str(c.get("id")))) for c in self.chapters],
        )
        lang_dd = ft.Dropdown(
            label="Language",
            value=self.tutor_lang,
            dense=True,
            width=140,
            options=[ft.dropdown.Option(code, label) for code, label in SUPPORTED_LANGUAGES],
        )
        model_dd = ft.Dropdown(
            label="Model",
            value=self.selected_ai_model or "sarvam-105b",
            dense=True,
            expand=True,
            options=_model_options(self),
        )

        def sync_voice_inputs() -> None:
            if ch_dd.value:
                self._set_tutor_chapter(str(ch_dd.value))
            if lang_dd.value:
                self.tutor_lang = str(lang_dd.value)
            if model_dd.value:
                self.selected_ai_model = str(model_dd.value)

        def on_ch_select(ev: ft.ControlEvent) -> None:
            val = str(ev.control.value or "")
            if val and val != self.tutor_chapter_id:
                self._set_tutor_chapter(val)
                self.render()

        def on_lang_select(ev: ft.ControlEvent) -> None:
            if ev.control.value:
                self.tutor_lang = str(ev.control.value)
                self.render()

        def on_model_select(ev: ft.ControlEvent) -> None:
            if ev.control.value:
                self.selected_ai_model = str(ev.control.value)

        ch_dd.on_select = on_ch_select
        lang_dd.on_select = on_lang_select
        model_dd.on_select = on_model_select

        active_title = self._active_tutor_chapter_title()
        grounded_chip = ft.Text(
            f"Grounded on: {active_title}" if active_title else "No chapter selected — create or pick a chapter first.",
            size=11,
            color=self.p.accent if active_title else self.p.danger,
            max_lines=2,
            overflow=ft.TextOverflow.ELLIPSIS,
        )

        tutor_tts_ok = is_tts_supported(self.tutor_lang)
        mode_row = ft.Row(
            [
                ft.OutlinedButton("Tutor Chat", on_click=lambda _: (sync_voice_inputs(), setattr(self, "voice_mode", "tutor"), self.render()), style=ft.ButtonStyle(color=self.p.accent if self.voice_mode == "tutor" else self.p.muted)),
                ft.OutlinedButton("Speak-to-Recall", on_click=lambda _: (sync_voice_inputs(), setattr(self, "voice_mode", "recall"), self.render()), style=ft.ButtonStyle(color=self.p.accent if self.voice_mode == "recall" else self.p.muted)),
                ft.Switch(
                    label="TTS (Text-to-Speech)" if tutor_tts_ok else "TTS (N/A · text only)",
                    value=self.tutor_auto_speak and tutor_tts_ok,
                    disabled=not tutor_tts_ok,
                    tooltip="Auto-speak replies via Bulbul TTS" if tutor_tts_ok else "Bulbul TTS supports 11 languages; replies appear as text.",
                    on_change=lambda e: (sync_voice_inputs(), setattr(self, "tutor_auto_speak", bool(e.control.value))),
                ),
            ],
            spacing=6,
            wrap=True,
        )

        if self.voice_mode == "recall":
            q_f = self._tf(label="Question / prompt (optional)", hint_text="e.g. State Newton's Second Law", value=self.recall_question)
            ans_f = self._tf(label="Your recalled answer", hint_text="Type or tap mic/upload audio...", value=self.recall_answer, multiline=True, min_lines=4, max_lines=8)

            def sync_recall_inputs() -> None:
                sync_voice_inputs()
                self.recall_question = q_f.value or ""
                self.recall_answer = ans_f.value or ""

            def on_q_change(ev: ft.ControlEvent) -> None:
                self.recall_question = ev.control.value or ""

            def on_ans_change(ev: ft.ControlEvent) -> None:
                self.recall_answer = ev.control.value or ""

            q_f.on_change = on_q_change
            ans_f.on_change = on_ans_change

            def grade(_: Any) -> None:
                sync_recall_inputs()
                txt_ans = self.recall_answer.strip()
                cid = self.tutor_chapter_id
                if not txt_ans:
                    self.toast("Type or upload your answer first.", is_error=True)
                    return
                if not cid:
                    self.toast("Select a chapter first.", is_error=True)
                    return
                if self.recall_busy:
                    return
                self.recall_busy = True
                self.recall_status = "Grading answer with Sarvam AI..."
                self.render()

                def worker() -> None:
                    try:
                        res = self.client.grade_recall(cid, txt_ans, question=self.recall_question, language=self.tutor_lang, model=self.selected_ai_model)
                        self.recall_result_md = _format_recall_grade(res)
                    except RecallAPIError as exc:
                        self.recall_result_md = f"**Error:** {exc.message}"
                        self.toast(exc.message, is_error=True)
                    finally:
                        self.recall_busy = False
                        self.recall_status = ""
                    self.render()

                threading.Thread(target=worker, daemon=True).start()

            def trigger_mic(_: Any) -> None:
                sync_recall_inputs()
                self.toggle_mic_recording("recall")

            def trigger_upload(_: Any) -> None:
                sync_recall_inputs()
                self.pick_and_transcribe_audio("recall")

            recall_controls: List[ft.Control] = [
                ft.Text("Voice & Recall", font_family=FONT_SERIF, size=22, weight=ft.FontWeight.BOLD, color=self.p.ink),
                mode_row,
                ft.Row([ch_dd, lang_dd], spacing=8),
                model_dd,
                grounded_chip,
                self._card(ft.Column([
                    q_f,
                    ans_f,
                    ft.Row([
                        ft.FilledButton(
                            "Working..." if self.recall_busy else "Grade Answer",
                            bgcolor=self.p.accent,
                            color=self._on_primary(),
                            disabled=self.recall_busy,
                            on_click=grade,
                        ),
                        ft.IconButton(icon=ft.Icons.STOP_CIRCLE if self.recording_target == "recall" else ft.Icons.MIC, icon_color=self.p.danger if self.recording_target == "recall" else self.p.accent, tooltip="Record answer (saaras:v3)", disabled=self.recall_busy, on_click=trigger_mic),
                        ft.IconButton(icon=ft.Icons.UPLOAD_FILE, tooltip="Upload audio & auto-grade (saaras:v3)", disabled=self.recall_busy, on_click=trigger_upload),
                    ], spacing=4, wrap=True),
                ], spacing=8)),
            ]
            if self.recall_busy:
                recall_controls.append(self._card(ft.Row([ft.ProgressRing(width=16, height=16, stroke_width=2), ft.Text(self.recall_status or "Working...", size=12, color=self.p.muted)], spacing=8)))
            if self.recall_result_md:
                recall_controls.append(self._card(ft.Column([
                    ft.Row([
                        ft.Text("Recall Feedback", size=13, weight=ft.FontWeight.W_600, color=self.p.accent, expand=True),
                        ft.IconButton(icon=ft.Icons.VOLUME_UP_OUTLINED, icon_size=16, tooltip="Read feedback aloud", on_click=lambda _: self.play_tts_text(_strip_markdown_for_tts(self.recall_result_md)[:1200], self.tutor_lang)),
                        ft.IconButton(icon=ft.Icons.CLOSE, icon_size=16, tooltip="Clear feedback", on_click=lambda _: (setattr(self, "recall_result_md", ""), self.render())),
                    ]),
                    ft.Markdown(self.recall_result_md, selectable=True, soft_line_break=True, md_style_sheet=self._markdown_style_sheet()),
                ], spacing=6)))

            return ft.ListView(expand=True, padding=16, spacing=10, controls=recall_controls)

        msg_field = self._tf(hint_text="Ask your tutor or tap mic...", expand=True)

        def send(_: Any = None) -> None:
            sync_voice_inputs()
            self._send_tutor_message(msg_field.value or "")

        def send_starter(prompt: str) -> None:
            sync_voice_inputs()
            self._send_tutor_message(prompt)

        def trigger_tutor_mic(_: Any) -> None:
            sync_voice_inputs()
            self.toggle_mic_recording("tutor")

        def trigger_tutor_upload(_: Any) -> None:
            sync_voice_inputs()
            self.pick_and_transcribe_audio("tutor")

        msg_field.on_submit = send

        starters = ft.Row(
            [ft.OutlinedButton(prompt, disabled=self.tutor_busy, on_click=lambda _, p=prompt: send_starter(p)) for prompt in ("Summarize this", "Explain simply", "Key exam tips")],
            spacing=6,
            scroll=ft.ScrollMode.AUTO,
        )

        bubbles: List[ft.Control] = []
        if not self.tutor_messages:
            bubbles.append(self._card(ft.Column([ft.Text("Ask by typing, mic (saaras:v3), or audio upload. Replies speak via Bulbul TTS.", size=12, color=self.p.muted), starters], spacing=8)))
        for m in self.tutor_messages:
            is_user = m["role"] == "user"
            bubbles.append(
                ft.Container(
                    padding=12,
                    border_radius=RADIUS_LG,
                    bgcolor=self.p.accent_soft if is_user else self.p.surface,
                    border=ft.Border.all(1, self.p.accent if is_user else self.p.border),
                    content=ft.Column([
                        ft.Row([
                            ft.Text("You" if is_user else "Recall Tutor", size=10, weight=ft.FontWeight.W_600, color=self.p.muted, expand=True),
                            *([ft.IconButton(icon=ft.Icons.VOLUME_UP_OUTLINED, icon_size=15, tooltip="Speak reply", on_click=lambda _, _t=m["content"]: self.play_tts_text(_strip_markdown_for_tts(_t), self.tutor_lang))] if not is_user else []),
                        ]),
                        ft.Text(m["content"], size=13, color=self.p.ink, selectable=True) if is_user else ft.Markdown(m["content"], selectable=True, soft_line_break=True, md_style_sheet=self._markdown_style_sheet()),
                    ], spacing=2),
                )
            )
        if self.tutor_busy:
            bubbles.append(ft.Container(padding=12, border_radius=RADIUS_LG, bgcolor=self.p.surface, border=ft.Border.all(1, self.p.border), content=ft.Row([ft.ProgressRing(width=14, height=14, stroke_width=2), ft.Text(self.tutor_status or "Thinking...", size=12, color=self.p.muted)], spacing=8)))

        return ft.Column(
            [
                ft.Container(padding=ft.Padding.only(left=16, right=16, top=12, bottom=6), content=ft.Column([
                    ft.Row([ft.Text("Voice & Recall", font_family=FONT_SERIF, size=22, weight=ft.FontWeight.BOLD, color=self.p.ink), *([ft.TextButton("Clear", on_click=lambda _: (setattr(self, "tutor_messages", []), self.render()))] if self.tutor_messages else [])], alignment=ft.MainAxisAlignment.SPACE_BETWEEN),
                    mode_row,
                    ft.Row([ch_dd, lang_dd], spacing=8),
                    model_dd,
                    grounded_chip,
                ], spacing=6)),
                ft.ListView(expand=True, padding=16, spacing=8, controls=bubbles),
                ft.Container(
                    padding=10,
                    bgcolor=self.p.surface,
                    border=ft.Border.only(top=ft.BorderSide(1, self.p.border)),
                    content=ft.Row([
                        ft.IconButton(icon=ft.Icons.STOP_CIRCLE if self.recording_target == "tutor" else ft.Icons.MIC, icon_color=self.p.danger if self.recording_target == "tutor" else self.p.accent, tooltip="Mic (saaras:v3)", disabled=self.tutor_busy, on_click=trigger_tutor_mic),
                        ft.IconButton(icon=ft.Icons.UPLOAD_FILE, icon_size=18, tooltip="Upload audio (saaras:v3)", disabled=self.tutor_busy, on_click=trigger_tutor_upload),
                        msg_field,
                        ft.IconButton(icon=ft.Icons.SEND, icon_color=self.p.accent, disabled=self.tutor_busy, on_click=send),
                    ], spacing=2),
                ),
            ],
            expand=True,
            spacing=0,
        )

    # ------------------------------------------------------------------
    # Tab 4: More (Theme, Notes + Dictate/Prism, Math, Glossary, Cache, BYOK, MCP, Export/Delete)
    # ------------------------------------------------------------------
    def _build_more_tab(self) -> ft.Control:
        note_field = self._tf(hint_text="Add a study note...", max_lines=1, expand=True, bgcolor=self.p.bg)
        tag_dd = ft.Dropdown(value="Note", width=98, dense=True, options=[ft.dropdown.Option("Note"), ft.dropdown.Option("Goal"), ft.dropdown.Option("Mistake")])

        def save_note(_: Any = None, auto_tag: bool = False) -> None:
            txt = (note_field.value or "").strip()
            if not txt or self.is_busy("save_note"):
                return
            chosen_tag = tag_dd.value or "Note"

            def _do() -> None:
                tag = chosen_tag
                if auto_tag:
                    try:
                        prism = self.client.prism_classify_note(txt)
                        if prism.get("tag"):
                            tag = str(prism["tag"])
                    except RecallAPIError:
                        pass
                self.client.add_note(txt, tag=tag)
                self.refresh_notes()
                self.toast(f"Note saved ({tag})")

            self._run_bg("save_note", _do)

        note_field.on_submit = lambda _: save_note()

        key_field = self._tf(
            label="Personal Sarvam API Key",
            hint_text="sk_...",
            password=True,
            can_reveal_password=True,
            max_lines=1,
            expand=True,
        )

        def save_key(_: Any) -> None:
            val = (key_field.value or "").strip()
            if not val:
                return
            self._run_bg("save_key", lambda: (self.client.save_api_key(val), self.refresh_settings()), toast_ok="Personal API key saved")

        token_label_f = self._tf(label="New MCP token label", hint_text="e.g. Android Flet", max_lines=1, expand=True)

        def create_mcp_token(_: Any) -> None:
            lbl = token_label_f.value or "Flet Android Token"

            def _do() -> None:
                created = self.client.create_token(lbl)
                self.new_token_plaintext = str(created.get("token") or "")
                self.refresh_settings()

            self._run_bg("add_token", _do, toast_ok="MCP token created!")

        gloss_term_f = self._tf(label="Term = Spoken", hint_text="e.g. SQL=Sequel or API=A P I", max_lines=1, expand=True)
        gloss_lang_dd = ft.Dropdown(
            label="Language",
            value="hi-IN",
            dense=True,
            expand=True,
            options=[ft.dropdown.Option(code, f"{code}") for code, _ in SUPPORTED_LANGUAGES[:12]],
        )

        def add_glossary(_: Any = None) -> None:
            raw = (gloss_term_f.value or "").strip()
            if "=" not in raw:
                self.toast("Use format: SQL=Sequel (or API=A P I)", is_error=True)
                return
            term_raw, spoken_raw = raw.split("=", 1)
            term, spoken = term_raw.strip(), spoken_raw.strip()
            if not term or not spoken:
                self.toast("Enter both sides: SQL=Sequel (or API=A P I)", is_error=True)
                return
            if len(term) > 80 or len(spoken) > 160:
                self.toast("Term max 80 chars, spoken max 160 chars.", is_error=True)
                return
            lang = gloss_lang_dd.value or "hi-IN"
            self._run_bg("add_gloss", lambda: (self.client.create_pronunciation(lang, {term: spoken}), self.refresh_settings()), toast_ok="Glossary added")

        gloss_term_f.on_submit = add_glossary

        def _gloss_id(entry: Dict[str, Any]) -> str:
            return str(entry.get("dictionary_id") or entry.get("dict_id") or entry.get("id") or "").strip()

        def del_glossary(dict_id: str) -> None:
            if not dict_id:
                self.toast("Missing dictionary ID.", is_error=True)
                return
            prev = list(self.pronunciations)
            self.pronunciations = [d for d in self.pronunciations if _gloss_id(d) != dict_id]
            self.render()
            self.toast("Glossary deleted")

            def worker() -> None:
                try:
                    self.client.delete_pronunciation(dict_id)
                except RecallAPIError as exc:
                    self.pronunciations = prev
                    self.toast(exc.message, is_error=True)
                    self.render()

            threading.Thread(target=worker, daemon=True).start()

        def export_account(_: Any) -> None:
            def _do() -> None:
                data = self.client.export_account()
                self.export_json_preview = json.dumps(data, indent=2, ensure_ascii=False)[:1500]

            self._run_bg("export_acct", _do, toast_ok="Account JSON exported below")

        def confirm_delete_account(_: Any) -> None:
            del_btn = ft.FilledButton("Delete", bgcolor=self.p.danger, color="#FFFFFF")

            def do_del(_: Any) -> None:
                del_btn.disabled = True
                del_btn.content = busy_ring("#FFFFFF", size=16)
                self.page.update()

                def _do() -> None:
                    try:
                        self.client.delete_account()
                        self.page.pop_dialog()
                        self._reset_session_state()
                        self.render()
                        self.toast("Account deleted")
                    except RecallAPIError as exc:
                        del_btn.disabled = False
                        del_btn.content = ft.Text("Delete")
                        self.page.update()
                        self.toast(exc.message, is_error=True)

                threading.Thread(target=_do, daemon=True).start()

            del_btn.on_click = do_del
            self.page.show_dialog(ft.AlertDialog(
                title=ft.Text("Delete Account?"),
                content=ft.Text("This permanently deletes all your chapters, notes, quizzes, flashcards, and tokens."),
                actions=[ft.TextButton("Cancel", on_click=lambda _: self.page.pop_dialog()), del_btn],
            ))

        def pin_note_opt(nid: str) -> None:
            for n in self.notes:
                if str(n.get("id") or "") == nid:
                    n["pinned"] = not bool(n.get("pinned"))
            self.render()

            def worker() -> None:
                try:
                    self.client.pin_note(nid)
                except RecallAPIError as exc:
                    self.refresh_notes()
                    self.toast(exc.message, is_error=True)
                    self.render()

            threading.Thread(target=worker, daemon=True).start()

        def del_note_opt(nid: str) -> None:
            prev = list(self.notes)
            self.notes = [n for n in self.notes if str(n.get("id") or "") != nid]
            self.render()
            self.toast("Note deleted")

            def worker() -> None:
                try:
                    self.client.delete_note(nid)
                except RecallAPIError as exc:
                    self.notes = prev
                    self.toast(exc.message, is_error=True)
                    self.render()

            threading.Thread(target=worker, daemon=True).start()

        def revoke_token_opt(tid: str) -> None:
            prev = list(self.tokens)
            self.tokens = [t for t in self.tokens if str(t.get("id") or "") != tid]
            self.render()
            self.toast("Token revoked")

            def worker() -> None:
                try:
                    self.client.revoke_token(tid)
                except RecallAPIError as exc:
                    self.tokens = prev
                    self.toast(exc.message, is_error=True)
                    self.render()

            threading.Thread(target=worker, daemon=True).start()

        key_label = self.api_key_meta.get("masked") or ("Configured" if self.api_key_meta.get("configured") else "Not set")
        key_src = str(self.api_key_meta.get("source") or "none")

        note_rows: List[ft.Control] = []
        for n in self.notes[:10]:
            nid = str(n.get("id") or "")
            pinned = bool(n.get("pinned"))
            note_rows.append(ft.Column([
                ft.Row([
                    self._pill(str(n.get("tag") or "Note"), self.p.accent, self.p.accent_soft),
                    ft.Text(str(n.get("chapterTitle") or ""), size=10, color=self.p.muted, expand=True, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                    ft.IconButton(icon=ft.Icons.PUSH_PIN if pinned else ft.Icons.PUSH_PIN_OUTLINED, icon_size=15, icon_color=self.p.amber if pinned else self.p.muted, on_click=lambda _, _id=nid: pin_note_opt(_id)),
                    ft.IconButton(icon=ft.Icons.DELETE_OUTLINE, icon_size=15, icon_color=self.p.muted, on_click=lambda _, _id=nid: del_note_opt(_id)),
                ], spacing=2),
                ft.Text(str(n.get("text") or ""), size=12, color=self.p.ink),
            ], spacing=0))

        gloss_rows = []
        for d in self.pronunciations[:6]:
            did = _gloss_id(d)
            gloss_rows.append(
                ft.Row(
                    [
                        ft.Text(did or "Unnamed dictionary", font_family=FONT_MONO, size=10, color=self.p.muted, expand=True, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                        ft.IconButton(icon=ft.Icons.DELETE_OUTLINE, icon_size=16, tooltip="Delete glossary", disabled=not did, on_click=lambda _, _id=did: del_glossary(_id)),
                    ],
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                )
            )

        token_rows = [
            ft.Row(
                [
                    ft.Text(f"{t.get('label') or 'Token'} ({t.get('prefix') or 'rcl_...'})", size=11, color=self.p.ink, expand=True, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                    ft.IconButton(icon=ft.Icons.DELETE_OUTLINE, icon_size=16, tooltip="Revoke", on_click=lambda _, _id=str(t.get("id")): revoke_token_opt(_id)),
                ],
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            )
            for t in self.tokens[:6]
        ]

        key_actions: List[ft.Control] = [
            busy_filled_button("Save Key", "Saving…", self.is_busy("save_key"), save_key, self.p, self._on_primary()),
            busy_outlined_button("Test Key", "Verifying…", self.is_busy("test_key"), lambda _: self._run_bg("test_key", self.client.test_api_key, toast_ok="Sarvam API key verified OK!"), self.p),
        ]
        if key_src == "personal":
            key_actions.append(
                ft.TextButton("Delete", disabled=self.is_busy("del_key"), on_click=lambda _: self._run_bg("del_key", lambda: (self.client.delete_api_key(), self.refresh_settings()), toast_ok="Personal key removed"))
            )

        mcp_url = f"{self.client.base_url.rstrip('/')}/api/mcp"
        mcp_card_controls: List[ft.Control] = [
            ft.Text(f"MCP Tokens ({len(self.tokens)} active · {self.health_info.get('remote_mcp_tools', 16)} tools)", size=14, weight=ft.FontWeight.W_600, color=self.p.ink),
            ft.Text(mcp_url, font_family=FONT_MONO, size=10, color=self.p.muted, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
            ft.Row([token_label_f, busy_ring(self.p.accent, size=18) if self.is_busy("add_token") else ft.IconButton(icon=ft.Icons.ADD_CIRCLE, icon_color=self.p.accent, on_click=create_mcp_token)], spacing=4),
        ]
        if self.new_token_plaintext:
            tok = self.new_token_plaintext
            cfg_with_tok = self._build_mcp_config_json(tok)
            mcp_card_controls.append(
                ft.Container(
                    padding=10,
                    bgcolor=self.p.bg,
                    border=ft.Border.all(1, self.p.accent),
                    border_radius=RADIUS_SM,
                    content=ft.Column(
                        [
                            ft.Row(
                                [
                                    ft.Text("Copy now (shown once):", size=11, weight=ft.FontWeight.W_600, color=self.p.accent, expand=True),
                                    ft.TextButton("Hide", on_click=lambda _: (setattr(self, "new_token_plaintext", ""), self.render())),
                                ],
                                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                            ),
                            ft.Text(tok, font_family=FONT_MONO, size=10, color=self.p.ink, selectable=True, max_lines=2, overflow=ft.TextOverflow.ELLIPSIS),
                            ft.Row(
                                [
                                    ft.OutlinedButton("Copy Token", expand=True, on_click=lambda _, _t=tok: self._copy_text(_t, "Token")),
                                    ft.FilledButton("Copy Config", bgcolor=self.p.accent, color=self._on_primary(), expand=True, on_click=lambda _, _c=cfg_with_tok: self._copy_text(_c, "MCP config")),
                                ],
                                spacing=6,
                            ),
                        ],
                        spacing=6,
                        tight=True,
                    ),
                )
            )
        else:
            template_cfg = self._build_mcp_config_json("")
            mcp_card_controls.append(
                ft.Row(
                    [
                        ft.OutlinedButton(
                            "Copy MCP Config",
                            icon=ft.Icons.CONTENT_COPY,
                            on_click=lambda _, _c=template_cfg: self._copy_text(_c, "MCP config"),
                        )
                    ],
                    tight=True,
                )
            )
        mcp_card_controls.extend(token_rows)

        acct_card_controls: List[ft.Control] = [
            ft.Text("Account Data", size=14, weight=ft.FontWeight.W_600, color=self.p.ink),
            ft.Row([
                busy_outlined_button("Export JSON", "Exporting…", self.is_busy("export_acct"), export_account, self.p, icon=ft.Icons.DOWNLOAD_OUTLINED),
                ft.TextButton("Delete Account", icon=ft.Icons.DELETE_FOREVER, style=ft.ButtonStyle(color=self.p.danger), on_click=confirm_delete_account),
            ], spacing=6, tight=True),
        ]
        if self.export_json_preview:
            acct_card_controls.append(ft.Text(self.export_json_preview, font_family=FONT_MONO, size=10, color=self.p.muted, selectable=True))

        return ft.ListView(
            expand=True,
            padding=16,
            spacing=12,
            controls=[
                ft.Text("More & Settings", font_family=FONT_SERIF, size=22, weight=ft.FontWeight.BOLD, color=self.p.ink),
                self._card(ft.Column([ft.Text("Appearance", size=14, weight=ft.FontWeight.W_600, color=self.p.ink), ft.Row([ft.FilledButton(t.capitalize(), bgcolor=self.p.accent if self.theme_name == t else self.p.sidebar, color=self._on_primary() if self.theme_name == t else self.p.ink, expand=True, on_click=lambda _, name=t: self.set_theme(name)) for t in THEME_ORDER], spacing=8)], spacing=8, tight=True)),
                self._card(ft.Column([
                    ft.Row([
                        ft.Text(f"Notes Log ({len(self.notes)})", size=14, weight=ft.FontWeight.W_600, color=self.p.ink, expand=True),
                        ft.IconButton(icon=ft.Icons.STOP_CIRCLE if self.recording_target == "dictate" else ft.Icons.MIC, icon_color=self.p.danger if self.recording_target == "dictate" else self.p.accent, tooltip="Dictate note (dictate-v1)", on_click=lambda _: self.toggle_mic_recording("dictate")),
                        ft.IconButton(icon=ft.Icons.UPLOAD_FILE, icon_size=18, tooltip="Dictate from audio file", on_click=lambda _: self.pick_and_transcribe_audio("dictate")),
                    ]),
                    ft.Row([note_field]),
                    ft.Row([
                        tag_dd,
                        ft.Row([
                            busy_ring(self.p.accent, size=18) if self.is_busy("save_note") else ft.IconButton(icon=ft.Icons.AUTO_AWESOME, tooltip="Save with Prism auto-tag", icon_color=self.p.amber, on_click=lambda _: save_note(auto_tag=True)),
                            busy_filled_button("Save", "Saving…", self.is_busy("save_note"), lambda _: save_note(auto_tag=False), self.p, self._on_primary()),
                        ], spacing=4, tight=True, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                    ], alignment=ft.MainAxisAlignment.SPACE_BETWEEN, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                    *note_rows,
                ], spacing=8, tight=True)),
                build_math_verifier_card(self),
                self._card(ft.Column([
                    ft.Text(f"Pronunciation Glossary ({len(self.pronunciations)})", size=14, weight=ft.FontWeight.W_600, color=self.p.ink),
                    ft.Row([gloss_term_f]),
                    ft.Row([
                        gloss_lang_dd,
                        busy_filled_button("Add", "Adding…", self.is_busy("add_gloss"), add_glossary, self.p, self._on_primary(), icon=ft.Icons.ADD),
                    ], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                    *gloss_rows,
                ], spacing=8, tight=True)),
                self._card(ft.Column([
                    ft.Text("Cache & Search Index", size=14, weight=ft.FontWeight.W_600, color=self.p.ink),
                    ft.Text(f"Cache: {json.dumps(self.cache_info) if self.cache_info else '—'}", font_family=FONT_MONO, size=10, color=self.p.muted, max_lines=4, overflow=ft.TextOverflow.ELLIPSIS),
                    ft.Row([
                        busy_outlined_button("Clear AI Cache", "Clearing…", self.is_busy("clear_cache"), lambda _: self._run_bg("clear_cache", lambda: (self.client.clear_cache(), self.refresh_settings()), toast_ok="AI cache cleared"), self.p),
                        busy_outlined_button("Rebuild Search", "Rebuilding…", self.is_busy("rebuild_search"), lambda _: self._run_bg("rebuild_search", self.client.rebuild_search, toast_ok="Search index refreshed"), self.p),
                    ], spacing=6, tight=True),
                ], spacing=6, tight=True)),
                self._card(ft.Column([
                    ft.Text("Sarvam BYOK Key", size=14, weight=ft.FontWeight.W_600, color=self.p.ink),
                    ft.Text(f"Active key: {key_label} ({key_src})", size=12, color=self.p.muted),
                    ft.Row([key_field]),
                    ft.Row(key_actions, spacing=8, tight=True),
                ], spacing=8, tight=True)),
                self._card(ft.Column(mcp_card_controls, spacing=6, tight=True)),
                self._card(ft.Column(acct_card_controls, spacing=6, tight=True)),
                busy_outlined_button("Sign Out", "Signing out…", self.is_busy("sign_out"), lambda _: self._run_bg("sign_out", lambda: (self.client.logout(), self._reset_session_state())), self.p, icon=ft.Icons.LOGOUT),
            ],
        )


def main(page: ft.Page) -> None:
    RecallFletApp(page)


if __name__ == "__main__":
    import sys

    if "--web" in sys.argv:
        os.environ.setdefault("FLET_SECRET_KEY", secrets.token_hex(32))
        ft.run(main, view=ft.AppView.WEB_BROWSER, host="127.0.0.1", port=8550, upload_dir=UPLOAD_DIR)
    else:
        ft.run(main)
