"""Complete HTTP client for all Recall FastAPI endpoints (`app_fastapi.py`)."""

from __future__ import annotations

import base64
from typing import Any, Dict, List, Optional

import httpx


class RecallAPIError(RuntimeError):
    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message


class RecallClient:
    def __init__(self, base_url: str = "http://127.0.0.1:8000", timeout: float = 90.0) -> None:
        self.base_url = base_url.rstrip("/")
        httpx_timeout = httpx.Timeout(connect=10.0, read=timeout, write=30.0, pool=10.0)
        self._client = httpx.Client(base_url=self.base_url, timeout=httpx_timeout)
        self.csrf_token: str = ""
        self.user: Optional[Dict[str, Any]] = None
        self.api_key_meta: Dict[str, Any] = {}

    def close(self) -> None:
        self._client.close()

    def _headers(self, mutate: bool = False) -> Dict[str, str]:
        if mutate and self.csrf_token:
            return {"X-CSRF-Token": self.csrf_token}
        return {}

    def _extract_error(self, resp: httpx.Response) -> str:
        try:
            body = resp.json()
        except Exception:
            return resp.text.strip() or f"HTTP {resp.status_code}"
        if isinstance(body, dict):
            detail = body.get("detail")
            if isinstance(detail, dict) and detail.get("error"):
                return str(detail["error"])
            if detail:
                return str(detail)
            if body.get("error"):
                return str(body["error"])
        return f"HTTP {resp.status_code}"

    def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        mutate = method.upper() in ("POST", "PUT", "PATCH", "DELETE")
        headers = {**self._headers(mutate=mutate), **kwargs.pop("headers", {})}
        try:
            resp = self._client.request(method, path, headers=headers, **kwargs)
        except httpx.HTTPError as exc:
            raise RecallAPIError(0, f"Cannot reach server at {self.base_url}: {exc}") from exc
        if resp.status_code >= 400:
            raise RecallAPIError(resp.status_code, self._extract_error(resp))
        if resp.headers.get("content-type", "").startswith("application/json"):
            return resp.json()
        return resp.text

    def _request_bytes(self, method: str, path: str, **kwargs: Any) -> bytes:
        headers = {**self._headers(mutate=False), **kwargs.pop("headers", {})}
        try:
            resp = self._client.request(method, path, headers=headers, **kwargs)
        except httpx.HTTPError as exc:
            raise RecallAPIError(0, f"Cannot reach server at {self.base_url}: {exc}") from exc
        if resp.status_code >= 400:
            raise RecallAPIError(resp.status_code, self._extract_error(resp))
        return resp.content

    @staticmethod
    def _b64(data: bytes) -> str:
        return base64.b64encode(data).decode("ascii")

    # ------------------------------------------------------------------
    # Health, Auth & Account Settings
    # ------------------------------------------------------------------
    def health(self) -> Dict[str, Any]:
        return self._request("GET", "/api/health")

    def auth_me(self) -> Dict[str, Any]:
        return self._request("GET", "/api/auth/me")

    def login(self, email: str, password: str) -> Dict[str, Any]:
        data = self._request("POST", "/api/auth/login", json={"email": email.strip(), "password": password})
        self.csrf_token = str(data.get("csrf_token") or "")
        self.user = data.get("user")
        self.api_key_meta = data.get("api_key") or {}
        return data

    def signup(self, email: str, password: str, display_name: str = "") -> Dict[str, Any]:
        payload: Dict[str, Any] = {"email": email.strip(), "password": password}
        if display_name.strip():
            payload["display_name"] = display_name.strip()
        data = self._request("POST", "/api/auth/signup", json=payload)
        self.csrf_token = str(data.get("csrf_token") or "")
        self.user = data.get("user")
        self.api_key_meta = data.get("api_key") or {}
        return data

    def logout(self) -> None:
        try:
            self._request("POST", "/api/auth/logout")
        except RecallAPIError:
            pass
        self.csrf_token = ""
        self.user = None
        self.api_key_meta = {}
        self._client.cookies.clear()

    def export_account(self) -> Dict[str, Any]:
        return self._request("GET", "/api/account/export")

    def delete_account(self) -> Dict[str, Any]:
        res = self._request("DELETE", "/api/account")
        self.csrf_token = ""
        self.user = None
        self.api_key_meta = {}
        self._client.cookies.clear()
        return res

    def get_api_key_meta(self) -> Dict[str, Any]:
        return self._request("GET", "/api/settings/api-key")

    def save_api_key(self, api_key: str, verify: bool = False) -> Dict[str, Any]:
        return self._request("POST", "/api/settings/api-key", json={"api_key": api_key.strip(), "verify": verify})

    def test_api_key(self) -> Dict[str, Any]:
        return self._request("POST", "/api/settings/api-key/test")

    def delete_api_key(self) -> Dict[str, Any]:
        return self._request("DELETE", "/api/settings/api-key")

    def get_tokens(self) -> List[Dict[str, Any]]:
        data = self._request("GET", "/api/settings/tokens")
        return list(data.get("tokens") or [])

    def create_token(self, label: str = "Flet Android Token") -> Dict[str, Any]:
        return self._request("POST", "/api/settings/tokens", json={"label": label.strip() or "MCP Token"})

    def revoke_token(self, token_id: str) -> Dict[str, Any]:
        return self._request("POST", "/api/settings/tokens/revoke", json={"id": token_id})

    # ------------------------------------------------------------------
    # Library, Collections, Chapters & Documents
    # ------------------------------------------------------------------
    def get_book(self) -> Dict[str, Any]:
        return self._request("GET", "/api/book")

    def list_collections(self) -> List[Dict[str, Any]]:
        data = self._request("GET", "/api/collections")
        return list(data.get("collections") or [])

    def create_collection(self, title: str, description: str = "", color: str = "#0f766e") -> Dict[str, Any]:
        return self._request(
            "POST",
            "/api/collections",
            json={"title": title.strip(), "description": description.strip(), "color": color},
        )

    def update_collection(
        self,
        collection_id: str,
        *,
        title: Optional[str] = None,
        description: Optional[str] = None,
        color: Optional[str] = None,
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {"id": collection_id}
        if title is not None:
            payload["title"] = title
        if description is not None:
            payload["description"] = description
        if color is not None:
            payload["color"] = color
        return self._request("POST", "/api/collections/update", json=payload)

    def delete_collection(
        self,
        collection_id: str,
        chapter_action: str = "move",
        target_collection_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {"id": collection_id, "chapter_action": chapter_action}
        if target_collection_id:
            payload["target_collection_id"] = target_collection_id
        return self._request("POST", "/api/collections/delete", json=payload)

    def read_chapter(self, chapter_id: str) -> Dict[str, Any]:
        return self._request("GET", "/api/chapters/read", params={"id": chapter_id})

    def create_chapter(self, title: str, content: str = "", collection_id: str = "") -> Dict[str, Any]:
        payload: Dict[str, Any] = {"title": title.strip(), "content": content}
        if collection_id:
            payload["collection_id"] = collection_id
        return self._request("POST", "/api/chapters", json=payload)

    def update_chapter(
        self,
        chapter_id: str,
        *,
        title: Optional[str] = None,
        content: Optional[str] = None,
        base_sha256: Optional[str] = None,
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {"id": chapter_id}
        if title is not None:
            payload["title"] = title
        if content is not None:
            payload["content"] = content
        if base_sha256:
            payload["base_sha256"] = base_sha256
        return self._request("POST", "/api/chapters/update", json=payload)

    def move_chapter(self, chapter_id: str, collection_id: str) -> Dict[str, Any]:
        return self._request("POST", "/api/chapters/move", json={"chapter_id": chapter_id, "collection_id": collection_id})

    def set_chapter_status(self, chapter_id: str, status: str) -> Dict[str, Any]:
        return self._request("POST", "/api/chapters/status", json={"chapter_id": chapter_id, "status": status})

    def delete_chapter(self, chapter_id: str, permanent: bool = False) -> Dict[str, Any]:
        return self._request("POST", "/api/chapters/delete", json={"id": chapter_id, "permanent": permanent})

    def empty_trash(self) -> Dict[str, Any]:
        return self._request("POST", "/api/chapters/empty-trash")

    def list_documents(self, q: str = "", collection_id: str = "", chapter_id: str = "") -> List[Dict[str, Any]]:
        params: Dict[str, Any] = {}
        if q:
            params["q"] = q
        if collection_id:
            params["collection_id"] = collection_id
        if chapter_id:
            params["chapter_id"] = chapter_id
        data = self._request("GET", "/api/documents", params=params)
        return list(data.get("documents") or [])

    def upload_document(
        self,
        filename: str,
        file_bytes: bytes,
        *,
        mime_type: str = "",
        chapter_id: str = "",
        source_kind: str = "upload",
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "filename": filename,
            "data_base64": self._b64(file_bytes),
            "source_kind": source_kind,
        }
        if mime_type:
            payload["mime_type"] = mime_type
        if chapter_id:
            payload["chapter_id"] = chapter_id
        return self._request("POST", "/api/documents/upload", json=payload)

    def import_document_link(
        self,
        url: str,
        title: str = "",
        chapter_id: str = "",
        fetch: bool = False,
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {"url": url.strip(), "title": title.strip(), "fetch": fetch}
        if chapter_id:
            payload["chapter_id"] = chapter_id
        return self._request("POST", "/api/documents/link", json=payload)

    def get_document(self, doc_id: str) -> Dict[str, Any]:
        return self._request("GET", f"/api/documents/{doc_id}")

    def get_document_content(self, doc_id: str) -> bytes:
        return self._request_bytes("GET", f"/api/documents/{doc_id}/content")

    def delete_document(self, doc_id: str) -> Dict[str, Any]:
        return self._request("DELETE", f"/api/documents/{doc_id}")

    def extract_document(
        self,
        doc_id: str,
        *,
        language: str = "en-IN",
        engine: str = "auto",
        pages_per_chapter: int = 3,
        vision_model: str = "",
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "language": language,
            "engine": engine,
            "pages_per_chapter": pages_per_chapter,
        }
        if vision_model:
            payload["vision_model"] = vision_model
        return self._request("POST", f"/api/documents/{doc_id}/extract", json=payload)

    def list_chapter_attachments(self, chapter_id: str) -> List[Dict[str, Any]]:
        data = self._request("GET", f"/api/chapters/{chapter_id}/attachments")
        return list(data.get("attachments") or [])

    def attach_documents(self, chapter_id: str, document_ids: List[str]) -> Dict[str, Any]:
        return self._request("POST", f"/api/chapters/{chapter_id}/attachments", json={"document_ids": document_ids})

    def remove_chapter_attachment(self, chapter_id: str, attachment_id: str) -> Dict[str, Any]:
        return self._request("DELETE", f"/api/chapters/{chapter_id}/attachments/{attachment_id}")

    def parse_pdf(
        self,
        filename: str,
        file_bytes: bytes,
        *,
        collection_id: str = "",
        pages_per_chapter: int = 3,
        mode: str = "review",
        language: str = "en-IN",
        attach_source: bool = True,
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "filename": filename,
            "data_base64": self._b64(file_bytes),
            "pages_per_chapter": pages_per_chapter,
            "mode": mode,
            "language": language,
            "attach_source": attach_source,
        }
        if collection_id:
            payload["collection_id"] = collection_id
        return self._request("POST", "/api/pdf/parse", json=payload)

    def search(self, query: str, limit: int = 12) -> Dict[str, Any]:
        return self._request("GET", "/api/search", params={"q": query.strip(), "limit": limit})

    def cache_stats(self) -> Dict[str, Any]:
        return self._request("GET", "/api/cache/stats")

    def clear_cache(self) -> Dict[str, Any]:
        return self._request("POST", "/api/cache/clear")

    def rebuild_search(self) -> Dict[str, Any]:
        return self._request("POST", "/api/search/rebuild")

    def compute_diff(self, old_text: str, new_text: str) -> Dict[str, Any]:
        return self._request("POST", "/api/diff", json={"old": old_text, "new": new_text})

    # ------------------------------------------------------------------
    # Reviews / Pull Requests
    # ------------------------------------------------------------------
    def get_reviews(self) -> List[Dict[str, Any]]:
        data = self._request("GET", "/api/reviews/")
        return list(data.get("proposals") or [])

    def get_review_detail(self, proposal_id: str) -> Dict[str, Any]:
        return self._request("GET", f"/api/reviews/{proposal_id}")

    def update_review(
        self,
        proposal_id: str,
        *,
        proposed_content: Optional[str] = None,
        summary: Optional[str] = None,
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {"id": proposal_id}
        if proposed_content is not None:
            payload["proposed_content"] = proposed_content
        if summary is not None:
            payload["summary"] = summary
        return self._request("POST", "/api/reviews/update", json=payload)

    def merge_review(self, proposal_id: str, force: bool = False) -> Dict[str, Any]:
        return self._request("POST", "/api/reviews/merge", json={"id": proposal_id, "force": force})

    def reject_review(self, proposal_id: str) -> Dict[str, Any]:
        return self._request("POST", "/api/reviews/reject", json={"id": proposal_id})

    def revert_review(self, proposal_id: str) -> Dict[str, Any]:
        return self._request("POST", "/api/reviews/revert", json={"id": proposal_id})

    # ------------------------------------------------------------------
    # Notes, Quizzes & Pomodoro
    # ------------------------------------------------------------------
    def get_notes(self) -> List[Dict[str, Any]]:
        data = self._request("GET", "/api/notes")
        return list(data.get("notes") or [])

    def add_note(self, text: str, tag: str = "Note", chapter_id: str = "", chapter_title: str = "General") -> Dict[str, Any]:
        payload: Dict[str, Any] = {"text": text.strip(), "tag": tag, "chapter_title": chapter_title}
        if chapter_id:
            payload["chapter_id"] = chapter_id
        return self._request("POST", "/api/notes", json=payload)

    def pin_note(self, note_id: str) -> Dict[str, Any]:
        return self._request("POST", "/api/notes/pin", json={"id": note_id})

    def delete_note(self, note_id: str) -> Dict[str, Any]:
        return self._request("POST", "/api/notes/delete", json={"id": note_id})

    def get_quizzes(self) -> List[Dict[str, Any]]:
        data = self._request("GET", "/api/quizzes")
        return list(data.get("quizzes") or [])

    def score_quiz(self, quiz_id: str, score: int, total: int) -> Dict[str, Any]:
        return self._request("POST", "/api/quizzes/score", json={"id": quiz_id, "score": score, "total": total})

    def delete_quiz(self, quiz_id: str) -> Dict[str, Any]:
        return self._request("POST", "/api/quizzes/delete", json={"id": quiz_id})

    def get_pomodoro(self) -> Dict[str, Any]:
        return self._request("GET", "/api/pomodoro")

    def log_pomodoro(self, minutes: int = 25, label: str = "Focus session") -> Dict[str, Any]:
        return self._request("POST", "/api/pomodoro/log", json={"minutes": minutes, "label": label})

    def update_pomodoro_settings(self, settings: Dict[str, Any]) -> Dict[str, Any]:
        return self._request("POST", "/api/pomodoro/settings", json={"settings": settings})

    # ------------------------------------------------------------------
    # Sarvam AI Integrations (12 Products)
    # ------------------------------------------------------------------
    def list_ai_models(self, refresh: bool = False) -> Dict[str, Any]:
        return self._request("GET", "/api/ai/models", params={"refresh": 1 if refresh else 0})

    def doc_ai_parse(
        self,
        filename: str,
        file_bytes: bytes,
        *,
        language: str = "en-IN",
        content_type: str = "printed",
        collection_id: str = "",
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "filename": filename,
            "data_base64": self._b64(file_bytes),
            "language": language,
            "content_type": content_type,
        }
        if collection_id:
            payload["collection_id"] = collection_id
        return self._request("POST", "/api/ai/doc-ai/parse", json=payload)

    def doc_ai_extract(
        self,
        filename: str,
        file_bytes: bytes,
        *,
        language: str = "en-IN",
        mode: str = "vision",
        vision_model: str = "",
        instructions: str = "",
        schema: Optional[Any] = None,
        collection_id: str = "",
        attach_source: bool = True,
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "filename": filename,
            "data_base64": self._b64(file_bytes),
            "language": language,
            "mode": mode,
            "attach_source": attach_source,
        }
        if vision_model:
            payload["vision_model"] = vision_model
        if instructions.strip():
            payload["instructions"] = instructions.strip()
        if schema is not None:
            payload["schema"] = schema
        if collection_id:
            payload["collection_id"] = collection_id
        return self._request("POST", "/api/ai/doc-ai/extract", json=payload)

    def generate_quiz(
        self,
        chapter_id: str,
        count: int = 5,
        language: str = "en-IN",
        model: Optional[str] = None,
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {"chapter_id": chapter_id, "num_questions": count, "language": language}
        if model:
            payload["model"] = model
        return self._request("POST", "/api/ai/quiz", json=payload)

    def propose_edit(
        self,
        chapter_id: str,
        instruction: str,
        model: Optional[str] = None,
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {"chapter_id": chapter_id, "instruction": instruction}
        if model:
            payload["model"] = model
        return self._request("POST", "/api/ai/propose-edit", json=payload)

    def get_translate_languages(self) -> Dict[str, Any]:
        return self._request("GET", "/api/ai/translate/languages")

    def translate_text(
        self,
        text: str,
        target_language: str = "hi-IN",
        style: str = "formal",
        chapter_id: str = "",
        title: str = "Chapter",
        create_pr: bool = False,
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "title": title,
            "content": text,
            "target_language": target_language,
            "style": style,
            "create_pr": create_pr,
        }
        if chapter_id:
            payload["chapter_id"] = chapter_id
        return self._request("POST", "/api/ai/translate", json=payload)

    def explain_chapter(
        self,
        chapter_id: str,
        question: str,
        target_language: str = "hi-IN",
        model: Optional[str] = None,
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {"chapter_id": chapter_id, "focus": question, "language": target_language}
        if model:
            payload["model"] = model
        return self._request("POST", "/api/ai/explain", json=payload)

    def synthesize_tts(
        self,
        text: str,
        language: str = "en-IN",
        speaker: str = "",
        pace: float = 1.0,
        dict_id: str = "",
        codec: str = "mp3",
    ) -> Dict[str, Any]:
        return self._request(
            "POST",
            "/api/ai/tts",
            json={
                "text": text,
                "language": language,
                "speaker": speaker,
                "pace": pace,
                "dict_id": dict_id,
                "codec": codec,
            },
        )

    def get_tts_chunks(self, text: str) -> Dict[str, Any]:
        return self._request("POST", "/api/ai/tts-chunks", json={"text": text})

    def grade_recall(
        self,
        chapter_id: str,
        answer: str,
        question: str = "",
        language: str = "en-IN",
        model: Optional[str] = None,
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "chapter_id": chapter_id,
            "answer": answer,
            "question": question,
            "language": language,
        }
        if model:
            payload["model"] = model
        return self._request("POST", "/api/ai/grade-recall", json=payload)

    def prism_classify_note(self, text: str) -> Dict[str, Any]:
        return self._request("POST", "/api/ai/prism/classify-note", json={"text": text})

    def prism_triage_chapter(self, chapter_id: str) -> Dict[str, Any]:
        return self._request("POST", "/api/ai/prism/triage-chapter", json={"chapter_id": chapter_id})

    def prism_review_pr(self, proposal_id: str) -> Dict[str, Any]:
        return self._request("POST", "/api/ai/prism/review-pr", json={"id": proposal_id})

    def voice_tutor(
        self,
        chapter_id: str,
        message: str,
        history: Optional[List[Dict[str, str]]] = None,
        target_language: str = "hinglish",
        speak: bool = False,
        speaker: str = "",
        pace: float = 1.0,
        dict_id: str = "",
        model: Optional[str] = None,
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "chapter_id": chapter_id,
            "user_text": message,
            "history": history or [],
            "language": target_language,
            "synthesize": speak,
            "pace": pace,
        }
        if speaker:
            payload["speaker"] = speaker
        if dict_id:
            payload["dict_id"] = dict_id
        if model:
            payload["model"] = model
        return self._request("POST", "/api/ai/voice-tutor", json=payload)

    def list_pronunciations(self) -> Dict[str, Any]:
        return self._request("GET", "/api/ai/studio/pronunciations")

    def create_pronunciation(self, language: str, pronunciations: Dict[str, str]) -> Dict[str, Any]:
        return self._request(
            "POST",
            "/api/ai/studio/pronunciations",
            json={"language": language, "pronunciations": pronunciations},
        )

    def delete_pronunciation(self, dict_id: str) -> Dict[str, Any]:
        return self._request("POST", "/api/ai/studio/pronunciations/delete", json={"dict_id": dict_id})

    def identify_language(self, text: str, chapter_id: str = "") -> Dict[str, Any]:
        payload: Dict[str, Any] = {"text": text}
        if chapter_id:
            payload["chapter_id"] = chapter_id
        return self._request("POST", "/api/ai/identify", json=payload)

    def transliterate(self, text: str, target_language: str = "hi-IN", source_language: str = "auto") -> Dict[str, Any]:
        return self._request(
            "POST",
            "/api/ai/transliterate",
            json={"text": text, "source_language": source_language, "target_language": target_language},
        )

    def stt_transcribe(
        self,
        audio_bytes: bytes,
        *,
        filename: str = "audio.webm",
        language: str = "auto",
        mode: str = "transcribe",
    ) -> Dict[str, Any]:
        return self._request(
            "POST",
            "/api/ai/stt",
            json={
                "filename": filename,
                "language": language,
                "mode": mode,
                "data_base64": self._b64(audio_bytes),
            },
        )

    def dictate_note(
        self,
        audio_bytes: bytes,
        *,
        filename: str = "note.webm",
        language: str = "auto",
        style_preset: str = "clean",
        chapter_id: str = "",
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "filename": filename,
            "language": language,
            "style_preset": style_preset,
            "data_base64": self._b64(audio_bytes),
        }
        if chapter_id:
            payload["chapter_id"] = chapter_id
        return self._request("POST", "/api/ai/dictate", json=payload)

    # ------------------------------------------------------------------
    # Learning Workspace (Dashboard, Topics, Packs, Math, Flashcards, Assessments)
    # ------------------------------------------------------------------
    def get_dashboard(self) -> Dict[str, Any]:
        return self._request("GET", "/api/learning/dashboard")

    def get_chapter_learning(self, chapter_id: str) -> Dict[str, Any]:
        return self._request("GET", f"/api/learning/chapter/{chapter_id}")

    def extract_structure(self, chapter_id: str, use_ai: bool = True, model: Optional[str] = None) -> Dict[str, Any]:
        payload: Dict[str, Any] = {"use_ai": use_ai}
        if model:
            payload["model"] = model
        return self._request("POST", f"/api/learning/chapters/{chapter_id}/extract-structure", json=payload)

    def approve_topics(self, chapter_id: str) -> Dict[str, Any]:
        return self._request("POST", f"/api/learning/chapters/{chapter_id}/topics/approve")

    def create_topic(self, chapter_id: str, topic: Dict[str, Any]) -> Dict[str, Any]:
        return self._request("POST", f"/api/learning/chapters/{chapter_id}/topics", json=topic)

    def update_topic(self, topic_id: str, topic: Dict[str, Any]) -> Dict[str, Any]:
        return self._request("PUT", f"/api/learning/topics/{topic_id}", json=topic)

    def delete_topic(self, topic_id: str) -> Dict[str, Any]:
        return self._request("DELETE", f"/api/learning/topics/{topic_id}")

    def get_topic_pack(self, topic_id: str, language: str = "en-IN") -> Dict[str, Any]:
        return self._request("GET", f"/api/learning/topics/{topic_id}/pack", params={"language": language})

    def generate_topic_pack(
        self,
        topic_id: str,
        *,
        language: str = "en-IN",
        model: Optional[str] = None,
        force_refresh: bool = False,
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {"language": language, "force_refresh": force_refresh}
        if model:
            payload["model"] = model
        return self._request("POST", f"/api/learning/topics/{topic_id}/generate-pack", json=payload)

    def validate_math(
        self,
        *,
        expression: Optional[str] = None,
        numbers: Optional[List[float]] = None,
        claimed: Optional[float] = None,
        operation: Optional[str] = None,
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {}
        if expression:
            payload["expression"] = expression
        if numbers is not None:
            payload["numbers"] = numbers
        if claimed is not None:
            payload["claimed"] = claimed
        if operation:
            payload["operation"] = operation
        return self._request("POST", "/api/learning/validate-math", json=payload)

    def list_flashcards(self, chapter_id: str = "", due_only: bool = False) -> List[Dict[str, Any]]:
        params: Dict[str, Any] = {}
        if chapter_id:
            params["chapter_id"] = chapter_id
        if due_only:
            params["due_only"] = 1
        data = self._request("GET", "/api/learning/flashcards", params=params)
        return list(data.get("cards") or [])

    def create_flashcard(self, chapter_id: str, front: str, back: str, card_type: str = "concept") -> Dict[str, Any]:
        return self._request(
            "POST",
            "/api/learning/flashcards",
            json={"chapter_id": chapter_id, "front": front.strip(), "back": back.strip(), "card_type": card_type},
        )

    def generate_flashcards(
        self,
        chapter_id: str,
        count: int = 8,
        language: str = "en-IN",
        model: Optional[str] = None,
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {"count": count, "language": language}
        if model:
            payload["model"] = model
        return self._request("POST", f"/api/learning/chapters/{chapter_id}/flashcards/generate", json=payload)

    def review_flashcard(self, card_id: str, rating: str) -> Dict[str, Any]:
        return self._request("POST", f"/api/learning/flashcards/{card_id}/review", json={"rating": rating})

    def delete_flashcard(self, card_id: str) -> Dict[str, Any]:
        return self._request("DELETE", f"/api/learning/flashcards/{card_id}")

    def list_assessments(self, chapter_id: str = "") -> List[Dict[str, Any]]:
        params: Dict[str, Any] = {"chapter_id": chapter_id} if chapter_id else {}
        data = self._request("GET", "/api/learning/assessments", params=params)
        return list(data.get("assessments") or [])

    def get_assessment(self, assessment_id: str) -> Dict[str, Any]:
        return self._request("GET", f"/api/learning/assessments/{assessment_id}")

    def generate_assessment(
        self,
        chapter_id: str,
        *,
        mode: str = "quiz",
        difficulty: str = "medium",
        num_mcq: int = 4,
        num_short: int = 2,
        num_long: int = 0,
        num_numerical: int = 0,
        language: str = "en-IN",
        model: Optional[str] = None,
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "chapter_id": chapter_id,
            "mode": mode,
            "difficulty": difficulty,
            "num_mcq": num_mcq,
            "num_short": num_short,
            "num_long": num_long,
            "num_numerical": num_numerical,
            "language": language,
        }
        if model:
            payload["model"] = model
        return self._request("POST", "/api/learning/assessments/generate", json=payload)

    def submit_assessment(self, assessment_id: str, answers: Dict[str, Any]) -> Dict[str, Any]:
        return self._request("POST", f"/api/learning/assessments/{assessment_id}/submit", json={"answers": answers})

    def delete_assessment(self, assessment_id: str) -> Dict[str, Any]:
        return self._request("DELETE", f"/api/learning/assessments/{assessment_id}")

    def export_study_pack(self, chapter_id: str) -> Dict[str, Any]:
        return self._request("GET", f"/api/learning/chapters/{chapter_id}/export-pack")
