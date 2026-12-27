import base64
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import ai_cache
import app_fastapi
import document_ai_service
from tests.test_multiuser_byok import InMemoryMultiUserStore

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
JPEG_BYTES = b"\xff\xd8\xff\xe0" + b"\x00" * 32
WEBP_BYTES = b"RIFF\x24\x00\x00\x00WEBP" + b"\x00" * 24
PDF_BYTES = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n"


class TestDocAiExtractService(unittest.TestCase):
    def test_detect_mime_types_and_reject_invalid(self):
        self.assertEqual(document_ai_service.detect_doc_ai_mime(PNG_BYTES), "image/png")
        self.assertEqual(document_ai_service.detect_doc_ai_mime(JPEG_BYTES), "image/jpeg")
        self.assertEqual(document_ai_service.detect_doc_ai_mime(WEBP_BYTES), "image/webp")
        self.assertEqual(document_ai_service.detect_doc_ai_mime(PDF_BYTES), "application/pdf")
        with self.assertRaises(ValueError):
            document_ai_service.detect_doc_ai_mime(b"<html>not an image</html>")
        with self.assertRaises(ValueError):
            document_ai_service.detect_doc_ai_mime(b"")

    def test_default_study_extraction_uses_sarvam_vision_and_formats_markdown(self):
        fake_client = MagicMock()
        fake_client.doc_ai.extract.return_value = SimpleNamespace(job_id="job_123", status="pending")
        fake_client.doc_ai.get_status.side_effect = [
            SimpleNamespace(status="processing"),
            SimpleNamespace(status="completed"),
        ]
        fake_client.doc_ai.get_results.return_value = SimpleNamespace(
            type="extract",
            job_id="job_123",
            status="completed",
            usage=SimpleNamespace(pages_total=1, pages_processed=1, pages_succeeded=1),
            result={
                "title": "Newton's Laws",
                "paragraphs": ["First law: inertia.", "Second law:\nF = m * a"],
                "key_terms": ["Inertia", "Momentum"],
                "footer": "Page 12",
                "language": "en-IN",
            },
            annotations={
                "title": {"confidence": 0.98, "sources": [{"page": 1, "bbox": [10, 10, 100, 30]}]},
                "paragraphs": [
                    {"confidence": 0.92, "sources": [{"page": 1, "bbox": [10, 40, 200, 80]}]},
                    {"confidence": 0.90, "sources": [{"page": 1, "bbox": [10, 90, 200, 130]}]},
                ],
                "footer": {"confidence": 0.80, "sources": [{"page": 1, "bbox": [10, 300, 80, 320]}]},
            },
            source_map={"pages": [1]},
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch.object(ai_cache, "CACHE_DIR", Path(tmpdir)), \
                 patch.object(ai_cache, "CACHE_DB", Path(tmpdir) / "cache.db"), \
                 patch.object(document_ai_service, "_make_client", return_value=fake_client):
                res = document_ai_service.extract_with_doc_ai(
                    PNG_BYTES,
                    filename="notes_page.png",
                    language="en-IN",
                    mode="basic",
                    poll_interval=0.0,
                )

                self.assertEqual(res["model"], "sarvam-vision-v1")
                self.assertEqual(res["title"], "Newton's Laws")
                self.assertEqual(res["avg_confidence"], 0.9)
                self.assertFalse(res["cached"])
                self.assertIn("# Newton's Laws", res["markdown"])
                self.assertIn("Second law:\nF = m * a", res["markdown"])
                self.assertIn("## Key Terms", res["markdown"])
                self.assertIn("- Inertia", res["markdown"])
                self.assertIn("> Footer: Page 12", res["markdown"])
                self.assertIn("| `title` | 98.0% | 1 |", res["markdown"])

                call_kwargs = fake_client.doc_ai.extract.call_args.kwargs
                self.assertEqual(call_kwargs["model"], "sarvam-vision-v1")
                self.assertEqual(call_kwargs["output_format"], "json")
                self.assertEqual(call_kwargs["language"], "en-IN")
                self.assertEqual(call_kwargs["file"], [("notes_page.png", PNG_BYTES, "image/png")])
                self.assertIn("schema", call_kwargs)
                self.assertIn("instructions", call_kwargs)
                self.assertTrue(call_kwargs["auto_orient"])

                # Second identical call hits cache
                res2 = document_ai_service.extract_with_doc_ai(
                    PNG_BYTES,
                    filename="notes_page.png",
                    language="en-IN",
                    mode="basic",
                    poll_interval=0.0,
                )
                self.assertTrue(res2["cached"])
                self.assertEqual(fake_client.doc_ai.extract.call_count, 1)

    def test_custom_instructions_only_omits_schema_and_validates_limits(self):
        fake_client = MagicMock()
        fake_client.doc_ai.extract.return_value = SimpleNamespace(job_id="job_456", status="pending")
        fake_client.doc_ai.get_status.return_value = SimpleNamespace(status="completed")
        fake_client.doc_ai.get_results.return_value = SimpleNamespace(
            result={"heading": "Letraset Sheet", "footer_left": "Made in UK"},
            annotations={"heading": {"confidence": 0.95, "sources": [{"page_number": 1}]}},
            usage={},
            generated_schema={"type": "object", "properties": {"heading": {"type": "string"}}},
        )

        with ai_cache.disable_global_cache(), \
             patch.object(document_ai_service, "_make_client", return_value=fake_client):
            res = document_ai_service.extract_with_doc_ai(
                JPEG_BYTES,
                filename="sheet.jpg",
                language="hi-IN",
                mode="advanced",
                instructions="Extract heading and footer_left verbatim.",
                poll_interval=0.0,
            )

        call_kwargs = fake_client.doc_ai.extract.call_args.kwargs
        self.assertNotIn("schema", call_kwargs)
        self.assertEqual(call_kwargs["instructions"], "Extract heading and footer_left verbatim.")
        self.assertEqual(call_kwargs["language"], "hi-IN")
        self.assertEqual(call_kwargs["mode"], "advanced")
        self.assertEqual(res["title"], "sheet")
        self.assertIn("## Heading", res["markdown"])
        self.assertIn("Letraset Sheet", res["markdown"])
        self.assertEqual(res["generated_schema"]["type"], "object")

        with self.assertRaises(ValueError):
            document_ai_service.extract_with_doc_ai(
                PNG_BYTES,
                instructions="x" * (document_ai_service.MAX_INSTRUCTIONS_CHARS + 1),
            )
        with self.assertRaises(ValueError):
            document_ai_service.extract_with_doc_ai(PNG_BYTES, schema='{"type":"array","items":{}}')
        with self.assertRaises(ValueError):
            document_ai_service.extract_with_doc_ai(PNG_BYTES, schema="{not json")

    def test_default_schema_uses_supported_scalar_types(self):
        allowed = {"string", "number", "integer", "boolean", "object", "array"}
        props = document_ai_service.DEFAULT_STUDY_EXTRACT_SCHEMA["properties"]
        for name, spec in props.items():
            self.assertIsInstance(spec["type"], str, f"Field {name} type must be a single string")
            self.assertIn(spec["type"], allowed, f"Field {name} uses unsupported type {spec['type']}")

    def test_vision_v2_extracts_scanned_pdf_pages_and_returns_markdown(self):
        page1 = Image.new("RGB", (600, 800), color=(255, 255, 255))
        page2 = Image.new("RGB", (600, 800), color=(250, 250, 250))
        pdf_buf = io.BytesIO()
        page1.save(pdf_buf, format="PDF", save_all=True, append_images=[page2])
        scanned_pdf = pdf_buf.getvalue()

        fake_client = MagicMock()
        fake_client.chat.completions_v2.side_effect = [
            SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content="# Paper N58141\n\nQ1. Research types."))]
            ),
            SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content="```markdown\n| Height | Girls |\n| --- | --- |\n| <140 | 4 |\n```"))]
            ),
        ]

        with ai_cache.disable_global_cache(), \
             patch.object(document_ai_service, "_make_client", return_value=fake_client):
            res = document_ai_service.extract_with_vision_v2(
                scanned_pdf,
                filename="exam_paper.pdf",
                language="en-IN",
                vision_model="gemma4",
                instructions="Keep all numbers verbatim.",
            )

        self.assertEqual(res["engine"], "vision-v2")
        self.assertEqual(res["model"], "gemma4")
        self.assertEqual(res["pages_read"], 2)
        self.assertEqual(res["page_modes"], ["scanned-vision", "scanned-vision"])
        self.assertEqual(res["title"], "Paper N58141")
        self.assertIn("## Page 1", res["markdown"])
        self.assertIn("## Page 2", res["markdown"])
        self.assertIn("| Height | Girls |", res["markdown"])
        self.assertNotIn("```markdown", res["markdown"])
        self.assertEqual(fake_client.chat.completions_v2.call_count, 2)
        first_call = fake_client.chat.completions_v2.call_args_list[0].kwargs
        self.assertEqual(first_call["model"], "gemma4")
        user_parts = first_call["messages"][1]["content"]
        self.assertTrue(any(p.get("type") == "image_url" and p["image_url"]["url"].startswith("data:image/") for p in user_parts))

    def test_doc_ai_parse_accepts_images_and_strips_extension(self):
        chapters = document_ai_service.split_markdown_into_chapters("Body text only", filename="notes_page.png")
        self.assertEqual(chapters[0]["title"], "notes_page")

        zip_buf = io.BytesIO()
        import zipfile
        with zipfile.ZipFile(zip_buf, "w") as zf:
            zf.writestr("page_1.md", "# Image Heading\n\nSome notes.")
        fake_client = MagicMock()
        fake_client.doc_ai.parse.return_value = SimpleNamespace(job_id="job_parse_img")
        fake_client.doc_ai.get_status.return_value = SimpleNamespace(status="completed")
        fake_client.doc_ai.get_download_url.return_value = SimpleNamespace(url="https://example.com/out.zip", headers={})

        with ai_cache.disable_global_cache(), \
             patch.object(document_ai_service, "_make_client", return_value=fake_client), \
             patch.object(document_ai_service, "_download_bounded", return_value=zip_buf.getvalue()):
            parsed = document_ai_service.parse_pdf_with_doc_ai(PNG_BYTES, filename="whiteboard.png", language="en-IN", poll_interval=0.0)

        self.assertEqual(parsed["mime_type"], "image/png")
        self.assertEqual(parsed["chapters"][0]["title"], "Image Heading")
        self.assertEqual(fake_client.doc_ai.parse.call_args.kwargs["file"], [("whiteboard.png", PNG_BYTES, "image/png")])


class _StoreWithNewChapter(InMemoryMultiUserStore):
    def propose_new_chapter(
        self,
        user_id: str,
        title: str,
        content: str,
        *,
        section_id: str = "general",
        section_title: str = "General",
        summary: str = "",
        rationale: str = "",
        source: str = "pdf",
    ):
        pid = f"pr_new_{len(self.proposals) + 1}"
        pr = {
            "id": pid,
            "chapterId": "",
            "sectionId": section_id,
            "sectionTitle": section_title,
            "title": title,
            "kind": "new_chapter",
            "source": source,
            "summary": summary or f"Add chapter '{title}'",
            "rationale": rationale,
            "status": "pending",
            "originalContent": "",
            "proposedContent": content,
        }
        self.proposals[(user_id, pid)] = pr
        return pr


class TestDocAiExtractEndpoint(unittest.TestCase):
    def setUp(self) -> None:
        self._env = patch.dict(
            os.environ,
            {
                "RECALL_MASTER_KEY": "ab" * 32,
                "RECALL_ALLOW_SHARED_KEY": "0",
                "RECALL_COOKIE_SECURE": "0",
            },
        )
        self._env.start()
        self.store = _StoreWithNewChapter()
        self.app = app_fastapi.create_app(store=self.store)
        self.client = TestClient(self.app)
        resp = self.client.post(
            "/api/auth/signup",
            json={"email": "learner@example.com", "password": "StrongPassword123!", "display_name": "Learner"},
        )
        self.assertEqual(resp.status_code, 201)
        self.csrf = resp.json()["csrf_token"]
        self.store.save_user_api_key(resp.json()["user"]["id"], "sk_test_sarvam_key_1234")

    def tearDown(self) -> None:
        self._env.stop()

    def test_extract_endpoint_queues_pr_and_returns_annotations(self):
        fake_extract = {
            "job_id": "job_api_1",
            "status": "completed",
            "model": "sarvam-vision-v1",
            "mode": "basic",
            "mime_type": "image/png",
            "language_code": "en-IN",
            "title": "Thermodynamics",
            "markdown": "# Thermodynamics\n\nEntropy increases.",
            "result": {"title": "Thermodynamics", "paragraphs": ["Entropy increases."]},
            "annotations": {"title": {"confidence": 0.96, "sources": [{"page": 1}]}},
            "field_annotations": [{"field": "title", "confidence": 0.96, "sources": [{"page": 1}]}],
            "avg_confidence": 0.96,
            "source_map": {"pages": [1]},
            "usage": {"pages_total": 1, "pages_processed": 1},
            "generated_schema": None,
        }
        with patch.object(app_fastapi, "extract_with_doc_ai", return_value=fake_extract) as mock_extract:
            resp = self.client.post(
                "/api/ai/doc-ai/extract",
                headers={"X-CSRF-Token": self.csrf},
                json={
                    "filename": "thermo.png",
                    "language": "en-IN",
                    "mode": "basic",
                    "instructions": "Extract title and paragraphs.",
                    "data_base64": base64.b64encode(PNG_BYTES).decode("ascii"),
                },
            )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["proposal_count"], 1)
        self.assertEqual(data["avg_confidence"], 0.96)
        self.assertEqual(data["proposals"][0]["title"], "Thermodynamics")
        self.assertEqual(data["proposals"][0]["sectionId"], "extracted-scans")
        self.assertEqual(mock_extract.call_args.args[0], PNG_BYTES)
        self.assertEqual(mock_extract.call_args.kwargs["instructions"], "Extract title and paragraphs.")

    def test_extract_endpoint_rejects_bad_schema_and_file_type(self):
        resp = self.client.post(
            "/api/ai/doc-ai/extract",
            headers={"X-CSRF-Token": self.csrf},
            json={
                "filename": "bad.txt",
                "data_base64": base64.b64encode(b"plain text").decode("ascii"),
            },
        )
        self.assertEqual(resp.status_code, 400)

        resp2 = self.client.post(
            "/api/ai/doc-ai/extract",
            headers={"X-CSRF-Token": self.csrf},
            json={
                "filename": "page.png",
                "schema": json.dumps({"type": "object", "properties": {}}),
                "data_base64": base64.b64encode(PNG_BYTES).decode("ascii"),
            },
        )
        self.assertEqual(resp2.status_code, 400)

    def test_extract_endpoint_vision_mode_queues_vision_pr(self):
        fake_vision = {
            "job_id": "vision_abc123",
            "status": "completed",
            "engine": "vision-v2",
            "model": "gemma4",
            "mode": "vision",
            "mime_type": "application/pdf",
            "language_code": "en-IN",
            "pages_read": 2,
            "page_modes": ["scanned-vision", "scanned-vision"],
            "title": "N58141 / Research Methodology",
            "markdown": "## Page 1\n\nAll questions are compulsory.",
            "result": {"title": "N58141 / Research Methodology", "pages_read": 2},
            "annotations": {},
            "field_annotations": [],
            "avg_confidence": None,
            "source_map": None,
            "usage": {"pages_total": 2, "pages_processed": 2},
            "generated_schema": None,
        }
        with patch.object(app_fastapi, "extract_with_vision_v2", return_value=fake_vision) as mock_vision:
            resp = self.client.post(
                "/api/ai/doc-ai/extract",
                headers={"X-CSRF-Token": self.csrf},
                json={
                    "filename": "research_methodology.pdf",
                    "language": "en-IN",
                    "mode": "vision",
                    "vision_model": "gemma4",
                    "data_base64": base64.b64encode(PDF_BYTES).decode("ascii"),
                },
            )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["engine"], "vision-v2")
        self.assertEqual(data["pages_read"], 2)
        self.assertEqual(data["proposals"][0]["source"], "doc-ai-vision")
        self.assertEqual(mock_vision.call_args.kwargs["vision_model"], "gemma4")

    def test_pdf_parse_falls_back_to_vision_ocr_for_scanned_pdf(self):
        page1 = Image.new("RGB", (500, 700), color=(255, 255, 255))
        pdf_buf = io.BytesIO()
        page1.save(pdf_buf, format="PDF")
        scanned_pdf = pdf_buf.getvalue()

        fake_vision = {
            "job_id": "vision_fb_1",
            "status": "completed",
            "engine": "vision-v2",
            "model": "gemma4",
            "mode": "vision",
            "mime_type": "application/pdf",
            "language_code": "en-IN",
            "pages_read": 1,
            "page_modes": ["scanned-vision"],
            "title": "Scanned Exam",
            "markdown": "# Scanned Exam\n\nQ1. Hello.",
        }
        with patch.object(app_fastapi, "extract_with_vision_v2", return_value=fake_vision) as mock_vision:
            resp = self.client.post(
                "/api/pdf/parse",
                headers={"X-CSRF-Token": self.csrf},
                json={
                    "filename": "scan.pdf",
                    "language": "en-IN",
                    "data_base64": base64.b64encode(scanned_pdf).decode("ascii"),
                },
            )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data["ocr_fallback"])
        self.assertEqual(data["model"], "gemma4")
        self.assertEqual(data["pages_read"], 1)
        self.assertEqual(data["chapter_count"], 1)
        self.assertEqual(data["chapters"][0]["title"], "Scanned Exam")
        self.assertEqual(mock_vision.call_args.args[0], scanned_pdf)

    def test_pdf_parse_scanned_without_key_returns_missing_api_key(self):
        page1 = Image.new("RGB", (500, 700), color=(255, 255, 255))
        pdf_buf = io.BytesIO()
        page1.save(pdf_buf, format="PDF")
        scanned_pdf = pdf_buf.getvalue()

        # Clear saved Sarvam key for this test user.
        self.store.api_keys.clear()
        resp = self.client.post(
            "/api/pdf/parse",
            headers={"X-CSRF-Token": self.csrf},
            json={
                "filename": "scan.pdf",
                "data_base64": base64.b64encode(scanned_pdf).decode("ascii"),
            },
        )
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["code"], "missing_api_key")

    def test_pdf_parse_accepts_image_and_requires_key(self):
        fake_vision = {
            "job_id": "vision_img_1",
            "status": "completed",
            "engine": "vision-v2",
            "model": "gemma4",
            "mode": "vision",
            "mime_type": "image/png",
            "language_code": "en-IN",
            "pages_read": 1,
            "page_modes": ["scanned-vision"],
            "title": "Whiteboard Notes",
            "markdown": "# Whiteboard Notes\n\nKey equations.",
        }
        with patch.object(app_fastapi, "extract_with_vision_v2", return_value=fake_vision) as mock_vision:
            resp = self.client.post(
                "/api/pdf/parse",
                headers={"X-CSRF-Token": self.csrf},
                json={
                    "filename": "whiteboard.png",
                    "language": "en-IN",
                    "data_base64": base64.b64encode(PNG_BYTES).decode("ascii"),
                },
            )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data["is_image"])
        self.assertTrue(data["ocr_fallback"])
        self.assertEqual(data["mime_type"], "image/png")
        self.assertEqual(data["chapters"][0]["title"], "Whiteboard Notes")
        self.assertEqual(mock_vision.call_args.args[0], PNG_BYTES)

        self.store.api_keys.clear()
        resp2 = self.client.post(
            "/api/pdf/parse",
            headers={"X-CSRF-Token": self.csrf},
            json={
                "filename": "whiteboard.png",
                "data_base64": base64.b64encode(PNG_BYTES).decode("ascii"),
            },
        )
        self.assertEqual(resp2.status_code, 400)
        self.assertEqual(resp2.json()["code"], "missing_api_key")


if __name__ == "__main__":
    unittest.main()
