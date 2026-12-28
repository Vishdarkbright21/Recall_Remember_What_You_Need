import io
import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from pypdf import PdfWriter

import app_fastapi
import pdf_service


class _FakeSecStore:
    def ping(self):
        return True

    def get_session(self, token):
        if token == "tok":
            return {"user_id": "u1", "email": "alice@example.com", "display_name": "Alice", "csrf_token": "csrf1"}
        return None

    def get_user_api_key_meta(self, uid):
        return {"configured": False, "source": "none", "key_last4": "", "masked": "", "updatedAt": None}

    def create_user(self, email, password, display_name=""):
        return {"id": "u_new", "email": email, "displayName": display_name}

    def create_session(self, uid):
        return "raw_tok", "csrf_new", None

    def authenticate_user(self, email, password):
        return {"id": "u1", "email": email, "displayName": "Alice"}

    def get_document_content(self, uid, doc_id):
        return {
            "id": doc_id,
            "filename": "भौतिकी.pdf",
            "mimeType": "application/pdf",
            "sourceKind": "import",
            "data": b"%PDF-1.4 dummy",
        }


class TestSecurityReliabilityFixes(unittest.TestCase):
    def setUp(self):
        self.store = _FakeSecStore()
        self.client = TestClient(app_fastapi.create_app(store=self.store))

    def test_non_ascii_filename_download_succeeds_with_rfc5987(self):
        self.client.cookies.set(app_fastapi.SESSION_COOKIE_NAME, "tok")
        r = self.client.get("/api/documents/doc_hi/content")
        self.assertEqual(r.status_code, 200)
        disp = r.headers.get("content-disposition", "")
        self.assertIn("filename*=UTF-8''", disp)
        self.assertIn("download.pdf", disp)

    def test_auth_routes_block_text_plain_and_cross_origin(self):
        r_plain = self.client.post(
            "/api/auth/login",
            headers={"Content-Type": "text/plain"},
            content='{"email":"a@b.com","password":"secret"}',
        )
        self.assertEqual(r_plain.status_code, 415)

        r_signup_plain = self.client.post(
            "/api/auth/signup",
            headers={"Content-Type": "text/plain"},
            content='{"email":"a@b.com","password":"secret"}',
        )
        self.assertEqual(r_signup_plain.status_code, 415)

        r_origin = self.client.post(
            "/api/auth/login",
            headers={"Origin": "https://evil.example"},
            json={"email": "a@b.com", "password": "secret"},
        )
        self.assertEqual(r_origin.status_code, 403)

    def test_shared_sarvam_key_enabled_by_default_and_can_be_disabled(self):
        with patch.dict(os.environ, {"SARVAM_API_KEY": "sk_server_only"}, clear=False):
            os.environ.pop("RECALL_ALLOW_SHARED_KEY", None)
            r = self.client.post(
                "/api/auth/signup",
                json={"email": "new@example.com", "password": "StrongPassword!123"},
            )
            self.assertEqual(r.status_code, 201)
            self.assertEqual(r.json()["api_key"]["source"], "shared")
            self.assertTrue(r.json()["api_key"]["configured"])

        with patch.dict(os.environ, {"SARVAM_API_KEY": "sk_server_only", "RECALL_ALLOW_SHARED_KEY": "0"}, clear=False):
            r_off = self.client.post(
                "/api/auth/signup",
                json={"email": "new2@example.com", "password": "StrongPassword!123"},
            )
            self.assertEqual(r_off.status_code, 201)
            self.assertEqual(r_off.json()["api_key"]["source"], "none")
            self.assertFalse(r_off.json()["api_key"]["configured"])

    def test_pdf_truncation_warning_returned_above_max_pages(self):
        writer = PdfWriter()
        for _ in range(pdf_service.MAX_PAGES + 5):
            writer.add_blank_page(width=100, height=100)
        buf = io.BytesIO()
        writer.write(buf)
        with patch.object(pdf_service, "_clean_text", return_value="Sample text"):
            res = pdf_service.extract_chapters_from_pdf_with_meta(buf.getvalue(), filename="big.pdf")
        self.assertTrue(res["truncated"])
        self.assertEqual(res["total_pages"], pdf_service.MAX_PAGES + 5)
        self.assertEqual(res["processed_pages"], pdf_service.MAX_PAGES)
        self.assertIn("5 page(s) skipped", res["warning"])


if __name__ == "__main__":
    unittest.main()
