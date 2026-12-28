import io
import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from pypdf import PdfWriter

import app_fastapi
from app_fastapi import create_app


class _FakeStore:
    def __init__(self, pdf_bytes: bytes):
        self.pdf_bytes = pdf_bytes
        self.saved_quizzes = []
        self.saved_prs = []

    def ping(self):
        return True

    def get_session(self, token):
        if token == "tok":
            return {"user_id": "u1", "email": "alice@example.com", "display_name": "Alice", "csrf_token": "csrf1"}
        return None

    def get_decrypted_user_api_key(self, uid):
        return "sk_test_key"

    def get_ai_cache(self, uid, key):
        return None

    def set_ai_cache(self, uid, key, endpoint, model, payload, ttl_sec=0):
        return None

    def read_chapter(self, uid, cid):
        return {"id": cid, "title": "Newton's Laws", "content": "For constant mass, **F = m * a**."}

    def save_quiz(self, uid, title, questions, chapter_id=""):
        quiz = {"id": "quiz_1", "title": title, "questions": questions, "chapterId": chapter_id}
        self.saved_quizzes.append(quiz)
        return quiz

    def propose_chapter_edit(self, uid, cid, proposed, summary, rationale, **kw):
        pr = {"id": "pr_1", "chapterId": cid, "proposedContent": proposed, "summary": summary, "rationale": rationale, **kw}
        self.saved_prs.append(pr)
        return pr

    def get_document(self, uid, doc_id):
        return {"id": doc_id, "filename": "book.pdf", "mimeType": "application/pdf"}

    def get_document_content(self, uid, doc_id):
        return {"id": doc_id, "filename": "book.pdf", "mimeType": "application/pdf", "data": self.pdf_bytes}

    def get_proposal(self, uid, pid):
        if pid == "pr_split":
            return {
                "id": pid,
                "source": "pdf-import",
                "sourceDocumentId": "doc_1",
                "proposedContent": "# Chapter 1\n\nShort chapter without page headers.",
            }
        return {
            "id": pid,
            "source": "doc-ai-vision",
            "sourceDocumentId": "doc_1",
            "proposedContent": "## Page 1\n\nHello\n\n## Page 3\n\nWorld",
        }


def _make_blank_pdf(pages: int) -> bytes:
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=200, height=200)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


class TestAiRoutesAndScopedCoverage(unittest.TestCase):
    def setUp(self):
        self.pdf_bytes = _make_blank_pdf(4)
        self.store = _FakeStore(self.pdf_bytes)
        self.env_patch = patch.dict(os.environ, {"SARVAM_API_KEY": "sk_test_key"}, clear=False)
        self.env_patch.start()
        self.client = TestClient(create_app(store=self.store))
        self.client.cookies.set(app_fastapi.SESSION_COOKIE_NAME, "tok")
        self.hdrs = {"X-CSRF-Token": "csrf1"}

    def tearDown(self):
        self.env_patch.stop()

    def test_grade_recall_binds_question_and_answer_properly(self):
        with patch.object(
            app_fastapi,
            "grade_spoken_answer",
            return_value={"score": 92, "verdict": "Great", "strengths": [], "missed_points": [], "improved_answer": "F = m * a"},
        ) as mock_grade:
            r = self.client.post(
                "/api/ai/grade-recall",
                headers=self.hdrs,
                json={"chapter_id": "ch1", "question": "State 2nd law", "answer": "F = m * a", "language": "en-IN"},
            )
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.json()["score"], 92)
            mock_grade.assert_called_once()
            args, kwargs = mock_grade.call_args
            self.assertEqual(args[2], "State 2nd law")
            self.assertEqual(args[3], "F = m * a")
            self.assertEqual(kwargs["language"], "en-IN")

    def test_explain_passes_selected_fast_model(self):
        with patch.object(
            app_fastapi,
            "explain_chapter",
            return_value={"explanation": "Simple explanation", "language_label": "English", "cached": False},
        ) as mock_explain:
            r = self.client.post(
                "/api/ai/explain",
                headers=self.hdrs,
                json={"chapter_id": "ch1", "language": "en-IN", "focus": "F = m * a", "model": "glm5.3-flash"},
            )
            self.assertEqual(r.status_code, 200)
            self.assertEqual(mock_explain.call_args.kwargs["model"], "glm5.3-flash")

    def test_quiz_propose_edit_and_voice_tutor_routes(self):
        with patch.object(
            app_fastapi,
            "generate_quiz",
            return_value={"title": "Quiz", "questions": [{"question": "Q?", "options": ["a", "b", "c", "d"], "answer_index": 0, "explanation": "ok"}]},
        ):
            rq = self.client.post("/api/ai/quiz", headers=self.hdrs, json={"chapter_id": "ch1", "num_questions": 1})
            self.assertEqual(rq.status_code, 200)

        with patch.object(
            app_fastapi,
            "propose_chapter_edit",
            return_value={"summary": "Add example", "rationale": "Helpful", "proposed_content": "Updated", "base_sha256": "abc"},
        ):
            rp = self.client.post("/api/ai/propose-edit", headers=self.hdrs, json={"chapter_id": "ch1", "instruction": "Add example"})
            self.assertEqual(rp.status_code, 200)

        with patch.object(
            app_fastapi,
            "voice_tutor_turn",
            return_value={"reply": "Because they act on different bodies.", "audio_base64": None},
        ):
            rv = self.client.post("/api/ai/voice-tutor", headers=self.hdrs, json={"chapter_id": "ch1", "message": "Why?", "speak": False})
            self.assertEqual(rv.status_code, 200)
            self.assertIn("different bodies", rv.json()["reply"])

    def test_page_coverage_scoped_for_split_pdf_chapter_pr(self):
        split_pr = self.client.get("/api/reviews/pr_split").json()
        self.assertFalse(split_pr["pageCoverage"]["has_gaps"])
        self.assertTrue(split_pr["pageCoverage"]["scoped"])
        self.assertEqual(split_pr["pageCoverage"]["source_total_pages"], 4)

        vision_pr = self.client.get("/api/reviews/pr_vision").json()
        self.assertTrue(vision_pr["pageCoverage"]["has_gaps"])
        self.assertEqual(vision_pr["pageCoverage"]["missing_pages"], [2, 4])

    def test_tts_route_defaults_to_mp3_and_allows_codec_override(self):
        with patch.object(
            app_fastapi,
            "synthesize_speech",
            return_value={"audio_base64": "QQ==", "mime_type": "audio/mpeg", "codec": "mp3"},
        ) as mock_tts:
            r1 = self.client.post("/api/ai/tts", headers=self.hdrs, json={"text": "Hello", "language": "en-IN"})
            self.assertEqual(r1.status_code, 200)
            self.assertEqual(mock_tts.call_args.kwargs["codec"], "mp3")

            r2 = self.client.post("/api/ai/tts", headers=self.hdrs, json={"text": "Hello", "language": "en-IN", "codec": "wav"})
            self.assertEqual(r2.status_code, 200)
            self.assertEqual(mock_tts.call_args.kwargs["codec"], "wav")


if __name__ == "__main__":
    unittest.main()
