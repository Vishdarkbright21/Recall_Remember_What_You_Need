import base64
import hashlib
import os
import re
import sys
import unittest
import uuid
from io import BytesIO
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from unittest.mock import patch

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import app_fastapi
import library_utils
from recall_store import NotFoundError, StoreError
from tests.test_multiuser_byok import InMemoryMultiUserStore

PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
    b"\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _make_pdf_bytes(text: str = "Chapter 1 Research Methodology\nFundamental research expands knowledge.") -> bytes:
    safe = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    lines = safe.splitlines()
    ops = "BT /F1 12 Tf 72 720 Td " + " ".join(
        f"({line}) Tj 0 -18 Td" for line in lines
    ) + " ET"
    stream = ops.encode("latin-1", errors="replace")
    objs = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >> endobj\n",
        f"4 0 obj << /Length {len(stream)} >> stream\n".encode("ascii") + stream + b"\nendstream endobj\n",
        b"5 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
    ]
    buf = BytesIO()
    buf.write(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objs:
        offsets.append(buf.tell())
        buf.write(obj)
    xref_pos = buf.tell()
    buf.write(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets[1:]:
        buf.write(f"{off:010d} 00000 n \n".encode("ascii"))
    buf.write(f"trailer << /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii"))
    return buf.getvalue()


class LibraryMemoryStore(InMemoryMultiUserStore):
    def __init__(self) -> None:
        super().__init__()
        self.collections: Dict[Tuple[str, str], Dict[str, Any]] = {}
        self.blobs: Dict[Tuple[str, str], bytes] = {}
        self.documents: Dict[Tuple[str, str], Dict[str, Any]] = {}
        self.attachments: Dict[Tuple[str, str], Dict[str, Any]] = {}

    def _ensure_default_col(self, user_id: str) -> str:
        key = (user_id, library_utils.DEFAULT_COLLECTION_ID)
        if key not in self.collections:
            self.collections[key] = {
                "id": library_utils.DEFAULT_COLLECTION_ID,
                "title": library_utils.DEFAULT_COLLECTION_TITLE,
                "description": library_utils.DEFAULT_COLLECTION_DESCRIPTION,
                "visibility": "private",
                "color": "#0f766e",
                "isDefault": True,
                "sortOrder": 0,
            }
        return library_utils.DEFAULT_COLLECTION_ID

    def list_collections(self, user_id: str) -> List[Dict[str, Any]]:
        self._ensure_default_col(user_id)
        out = []
        for (u, cid), col in self.collections.items():
            if u != user_id:
                continue
            active_chs = [
                ch for (cu, _), ch in self.chapters.items()
                if cu == user_id and ch.get("collectionId") == cid and ch.get("status", "active") == "active"
            ]
            active_ids = {c["id"] for c in active_chs}
            doc_ids = {
                a["documentId"] for (au, _), a in self.attachments.items()
                if au == user_id and a["chapterId"] in active_ids
            }
            out.append({**col, "chapterCount": len(active_chs), "fileCount": len(doc_ids), "archivedCount": 0, "wordCount": 0})
        return out

    def create_collection(self, user_id: str, title: str, **kwargs: Any) -> Dict[str, Any]:
        self._ensure_default_col(user_id)
        clean = (title or "").strip()
        if not clean:
            raise StoreError("Collection title is required.")
        cid = re.sub(r"[^a-z0-9]+", "-", clean.lower()).strip("-") or f"col-{uuid.uuid4().hex[:6]}"
        if (user_id, cid) in self.collections:
            cid = f"{cid}-{uuid.uuid4().hex[:4]}"
        col = {
            "id": cid,
            "title": clean,
            "description": kwargs.get("description", ""),
            "visibility": kwargs.get("visibility", "private"),
            "color": kwargs.get("color", "#0f766e"),
            "isDefault": False,
            "sortOrder": len(self.collections),
        }
        self.collections[(user_id, cid)] = col
        return {**col, "chapterCount": 0, "fileCount": 0, "archivedCount": 0, "wordCount": 0}

    def update_collection(self, user_id: str, collection_id: str, **kwargs: Any) -> Dict[str, Any]:
        self._ensure_default_col(user_id)
        col = self.collections.get((user_id, collection_id))
        if not col:
            raise NotFoundError(f"Collection not found: {collection_id}")
        if kwargs.get("title") is not None:
            t = kwargs["title"].strip()
            if not t:
                raise StoreError("Collection title cannot be empty.")
            col["title"] = t
        if kwargs.get("description") is not None:
            col["description"] = kwargs["description"]
        if kwargs.get("color") is not None:
            col["color"] = kwargs["color"]
        return dict(col)

    def delete_collection(self, user_id: str, collection_id: str, *, chapter_action: str = "move", target_collection_id: Optional[str] = None) -> Dict[str, Any]:
        self._ensure_default_col(user_id)
        col = self.collections.get((user_id, collection_id))
        if not col:
            raise NotFoundError(f"Collection not found: {collection_id}")
        if col.get("isDefault"):
            raise StoreError("The default My Library collection cannot be deleted.")
        dest = target_collection_id if (target_collection_id and (user_id, target_collection_id) in self.collections) else library_utils.DEFAULT_COLLECTION_ID
        affected = 0
        for (cu, _), ch in self.chapters.items():
            if cu == user_id and ch.get("collectionId") == collection_id:
                ch["collectionId"] = dest
                ch["collectionTitle"] = self.collections[(user_id, dest)]["title"]
                if chapter_action == "trash":
                    ch["status"] = "trashed"
                affected += 1
        del self.collections[(user_id, collection_id)]
        return {"ok": True, "deletedId": collection_id, "affectedChapters": affected, "movedTo": dest}

    def create_chapter(self, user_id: str, title: str, content: str, **kwargs: Any) -> Dict[str, Any]:
        self._ensure_default_col(user_id)
        if kwargs.get("new_collection_title"):
            col = self.create_collection(user_id, kwargs["new_collection_title"])
            col_id = col["id"]
        elif kwargs.get("collection_id"):
            col_id = kwargs["collection_id"]
            if (user_id, col_id) not in self.collections:
                raise NotFoundError(f"Collection not found: {col_id}")
        else:
            col_id = library_utils.DEFAULT_COLLECTION_ID
        cid = f"ch_{uuid.uuid4().hex[:8]}"
        src_type = library_utils.infer_source_type(
            explicit=kwargs.get("source_type"),
            source_pages=kwargs.get("source_pages", "Markdown"),
            section_id=kwargs.get("section_id", "general"),
        )
        ch = {
            "id": cid,
            "sectionId": kwargs.get("section_id", "general"),
            "sectionTitle": kwargs.get("section_title", "General"),
            "collectionId": col_id,
            "collectionTitle": self.collections[(user_id, col_id)]["title"],
            "title": title,
            "content": content,
            "sourcePages": kwargs.get("source_pages", "Markdown"),
            "sourceType": src_type,
            "status": "active",
            "base_sha256": hashlib.sha256(content.encode("utf-8")).hexdigest(),
            "attachmentCount": 0,
            "attachments": [],
        }
        self.chapters[(user_id, cid)] = ch
        return dict(ch)

    def create_chapters_bulk(self, user_id: str, items: List[Dict[str, Any]], **kwargs: Any) -> List[Dict[str, Any]]:
        col_id = kwargs.get("collection_id")
        if kwargs.get("new_collection_title"):
            col = self.create_collection(user_id, kwargs["new_collection_title"])
            col_id = col["id"]
        return [
            self.create_chapter(
                user_id,
                i["title"],
                i["content"],
                collection_id=col_id,
                source_pages=i.get("source_pages", "PDF"),
                source_type=i.get("source_type") or kwargs.get("source_type"),
                section_id=kwargs.get("section_id", "pdf-imports"),
                section_title=kwargs.get("section_title", "PDF Imports"),
            )
            for i in items
        ]

    def read_chapter(self, user_id: str, chapter_id: str) -> Dict[str, Any]:
        ch = self.chapters.get((user_id, chapter_id))
        if not ch:
            raise NotFoundError(f"Chapter not found: {chapter_id}")
        atts = self.list_chapter_attachments(user_id, chapter_id)
        return {**ch, "attachments": atts, "attachmentCount": len(atts)}

    def move_chapter(self, user_id: str, chapter_id: str, collection_id: str) -> Dict[str, Any]:
        ch = self.chapters.get((user_id, chapter_id))
        if not ch:
            raise NotFoundError("Chapter not found.")
        col = self.collections.get((user_id, collection_id))
        if not col:
            raise NotFoundError("Collection not found.")
        ch["collectionId"] = col["id"]
        ch["collectionTitle"] = col["title"]
        return self.read_chapter(user_id, chapter_id)

    def set_chapter_status(self, user_id: str, chapter_id: str, status: str) -> Dict[str, Any]:
        if status not in library_utils.ALLOWED_CHAPTER_STATUSES:
            raise StoreError("Invalid status.")
        ch = self.chapters.get((user_id, chapter_id))
        if not ch:
            raise NotFoundError("Chapter not found.")
        ch["status"] = status
        return self.read_chapter(user_id, chapter_id)

    def empty_trash(self, user_id: str) -> int:
        to_del = [k for k, v in self.chapters.items() if k[0] == user_id and v.get("status") == "trashed"]
        for k in to_del:
            del self.chapters[k]
            self.attachments = {ak: av for ak, av in self.attachments.items() if not (ak[0] == user_id and av["chapterId"] == k[1])}
        return len(to_del)

    def delete_chapter(self, user_id: str, chapter_id: str) -> None:
        super().delete_chapter(user_id, chapter_id)
        self.attachments = {ak: av for ak, av in self.attachments.items() if not (ak[0] == user_id and av["chapterId"] == chapter_id)}

    def store_document(self, user_id: str, file_bytes: bytes, filename: str, **kwargs: Any) -> Dict[str, Any]:
        if not file_bytes:
            raise StoreError("File is empty.")
        clean_name = library_utils.sanitize_filename(filename, "doc")
        mime = library_utils.detect_document_mime(file_bytes, filename=clean_name, declared_mime=kwargs.get("mime_type", ""))
        sha = library_utils.sha256_bytes(file_bytes)
        self.blobs.setdefault((user_id, sha), file_bytes)
        dedup = False
        existing = next((d for (u, _), d in self.documents.items() if u == user_id and d.get("sha256") == sha), None)
        if existing:
            doc = existing
            dedup = True
        else:
            did = f"doc_{uuid.uuid4().hex[:8]}"
            doc = {
                "id": did,
                "sha256": sha,
                "filename": clean_name,
                "mimeType": mime,
                "sizeBytes": len(file_bytes),
                "pageCount": library_utils.count_pdf_pages(file_bytes) if mime == "application/pdf" else None,
                "sourceKind": kwargs.get("source_kind", "upload"),
                "sourceUrl": kwargs.get("source_url"),
                "uploadStatus": "ready",
                "extractedText": kwargs.get("extracted_text") or "",
            }
            self.documents[(user_id, did)] = doc
        att_res = {"attached": False, "duplicate": False, "attachment": None}
        if kwargs.get("chapter_id"):
            att_res = self.attach_document_to_chapter(user_id, kwargs["chapter_id"], doc["id"])
        return {
            "document": self.get_document(user_id, doc["id"]),
            "deduplicated": dedup,
            "attached": att_res["attached"],
            "duplicateAttachment": att_res["duplicate"],
            "attachment": att_res["attachment"],
        }

    def store_link_document(self, user_id: str, url: str, *, title: str = "", chapter_id: Optional[str] = None) -> Dict[str, Any]:
        clean = library_utils.validate_http_url(url)
        existing = next((d for (u, _), d in self.documents.items() if u == user_id and d.get("sourceKind") == "link" and d.get("sourceUrl") == clean), None)
        dedup = bool(existing)
        if existing:
            doc = existing
        else:
            did = f"doc_{uuid.uuid4().hex[:8]}"
            doc = {
                "id": did,
                "sha256": None,
                "filename": library_utils.derive_link_label(clean, title),
                "mimeType": "text/uri-list",
                "sizeBytes": 0,
                "pageCount": None,
                "sourceKind": "link",
                "sourceUrl": clean,
                "uploadStatus": "ready",
                "extractedText": "",
            }
            self.documents[(user_id, did)] = doc
        att_res = {"attached": False, "duplicate": False, "attachment": None}
        if chapter_id:
            att_res = self.attach_document_to_chapter(user_id, chapter_id, doc["id"])
        return {
            "document": self.get_document(user_id, doc["id"]),
            "deduplicated": dedup,
            "attached": att_res["attached"],
            "duplicateAttachment": att_res["duplicate"],
            "attachment": att_res["attachment"],
        }

    def attach_document_to_chapter(self, user_id: str, chapter_id: str, document_id: str) -> Dict[str, Any]:
        if (user_id, chapter_id) not in self.chapters:
            raise NotFoundError("Chapter not found.")
        doc = self.documents.get((user_id, document_id))
        if not doc:
            raise NotFoundError("Document not found.")
        existing = next((a for (u, _), a in self.attachments.items() if u == user_id and a["chapterId"] == chapter_id and a["documentId"] == document_id), None)
        if existing:
            return {"attached": False, "duplicate": True, "attachment": {**existing, "filename": doc["filename"], "mimeType": doc["mimeType"], "sizeBytes": doc["sizeBytes"]}}
        aid = f"att_{uuid.uuid4().hex[:8]}"
        rec = {"id": aid, "chapterId": chapter_id, "documentId": document_id}
        self.attachments[(user_id, aid)] = rec
        return {"attached": True, "duplicate": False, "attachment": {**rec, "filename": doc["filename"], "mimeType": doc["mimeType"], "sizeBytes": doc["sizeBytes"], "sourceKind": doc["sourceKind"], "uploadStatus": "ready"}}

    def list_chapter_attachments(self, user_id: str, chapter_id: str) -> List[Dict[str, Any]]:
        if (user_id, chapter_id) not in self.chapters:
            raise NotFoundError("Chapter not found.")
        out = []
        for (u, _), a in self.attachments.items():
            if u == user_id and a["chapterId"] == chapter_id:
                doc = self.documents[(user_id, a["documentId"])]
                out.append({**a, "filename": doc["filename"], "mimeType": doc["mimeType"], "sizeBytes": doc["sizeBytes"], "pageCount": doc["pageCount"], "sourceKind": doc["sourceKind"], "sourceUrl": doc["sourceUrl"], "uploadStatus": "ready", "sha256": doc["sha256"]})
        return out

    def remove_chapter_attachment(self, user_id: str, chapter_id: str, attachment_id: str) -> None:
        hit = next((k for k, a in self.attachments.items() if k[0] == user_id and a["chapterId"] == chapter_id and (a["id"] == attachment_id or a["documentId"] == attachment_id)), None)
        if not hit:
            raise NotFoundError("Attachment not found.")
        del self.attachments[hit]

    def get_document(self, user_id: str, document_id: str) -> Dict[str, Any]:
        doc = self.documents.get((user_id, document_id))
        if not doc:
            raise NotFoundError("Document not found.")
        ch_ids = [a["chapterId"] for (u, _), a in self.attachments.items() if u == user_id and a["documentId"] == document_id]
        return {**doc, "hasExtractedText": bool(doc.get("extractedText")), "attachmentCount": len(ch_ids), "chapterIds": ch_ids}

    def list_documents(self, user_id: str, *, query: str = "", collection_id: Optional[str] = None, chapter_id: Optional[str] = None) -> List[Dict[str, Any]]:
        out = []
        q = query.strip().lower()
        for (u, did), doc in self.documents.items():
            if u != user_id:
                continue
            if q and q not in doc["filename"].lower() and q not in (doc.get("sourceUrl") or "").lower():
                continue
            info = self.get_document(user_id, did)
            if chapter_id and chapter_id not in info["chapterIds"]:
                continue
            if collection_id and not any(self.chapters.get((user_id, cid), {}).get("collectionId") == collection_id for cid in info["chapterIds"]):
                continue
            out.append(info)
        return out

    def get_document_content(self, user_id: str, document_id: str) -> Dict[str, Any]:
        doc = self.documents.get((user_id, document_id))
        if not doc:
            raise NotFoundError("Document not found.")
        data = self.blobs.get((user_id, doc["sha256"])) if doc.get("sha256") else None
        return {**doc, "data": data}

    def set_document_extracted_text(self, user_id: str, document_id: str, text: str) -> None:
        if (user_id, document_id) in self.documents:
            self.documents[(user_id, document_id)]["extractedText"] = text

    def delete_document(self, user_id: str, document_id: str) -> None:
        doc = self.documents.get((user_id, document_id))
        if not doc:
            raise NotFoundError("Document not found.")
        sha = doc.get("sha256")
        del self.documents[(user_id, document_id)]
        self.attachments = {k: v for k, v in self.attachments.items() if not (k[0] == user_id and v["documentId"] == document_id)}
        if sha and not any(d.get("sha256") == sha for (u, _), d in self.documents.items() if u == user_id):
            self.blobs.pop((user_id, sha), None)

    def get_book(self, user_id: str) -> Dict[str, Any]:
        cols = self.list_collections(user_id)
        for c in cols:
            c["chapters"] = [
                self.read_chapter(user_id, ch["id"])
                for (cu, _), ch in self.chapters.items()
                if cu == user_id and ch.get("collectionId") == c["id"] and ch.get("status", "active") == "active"
            ]
        archived = [ch for (cu, _), ch in self.chapters.items() if cu == user_id and ch.get("status") == "archived"]
        trashed = [ch for (cu, _), ch in self.chapters.items() if cu == user_id and ch.get("status") == "trashed"]
        base = super().get_book(user_id)
        return {
            **base,
            "defaultCollectionId": library_utils.DEFAULT_COLLECTION_ID,
            "collections": cols,
            "archivedChapters": archived,
            "trashedChapters": trashed,
            "libraryFileCount": len([1 for (u, _) in self.documents if u == user_id]),
        }

    def search_all(self, user_id: str, query: str, limit: int = 6) -> Dict[str, Any]:
        q = query.strip().lower()
        return {
            "engine": "memory",
            "collections": [c for c in self.list_collections(user_id) if q in c["title"].lower()][:limit],
            "chapters": [c for (u, _), c in self.chapters.items() if u == user_id and c.get("status", "active") != "trashed" and (q in c["title"].lower() or q in c["content"].lower())][:limit],
            "documents": self.list_documents(user_id, query=query)[:limit],
            "notes": [],
            "quizzes": [],
            "proposals": [],
        }


class TestLibraryUtils(unittest.TestCase):
    def test_mime_detection_and_source_inference(self):
        self.assertEqual(library_utils.detect_document_mime(PNG_BYTES, "note.bin"), "image/png")
        self.assertEqual(library_utils.detect_document_mime(_make_pdf_bytes(), "paper.pdf"), "application/pdf")
        with self.assertRaises(ValueError):
            library_utils.detect_document_mime(b"MZ\x90\x00binary", "malware.exe")
        self.assertEqual(library_utils.infer_source_type(source_pages="pp. 1-3"), "pdf")
        self.assertEqual(library_utils.infer_source_type(section_id="pdf-imports"), "pdf")
        self.assertEqual(library_utils.infer_source_type(source_pages="Vision OCR (Image)"), "image")
        self.assertEqual(library_utils.infer_source_type(source_pages="Markdown"), "manual")

    def test_url_validation_and_sanitization(self):
        self.assertEqual(library_utils.sanitize_filename("../../evil\r\n.pdf"), "evil .pdf")
        self.assertEqual(library_utils.validate_http_url("https://example.com/notes.pdf"), "https://example.com/notes.pdf")
        for bad in ("javascript:alert(1)", "file:///etc/passwd", "http://localhost/secret.pdf", "https://user:pass@example.com/a.pdf"):
            with self.assertRaises(ValueError):
                library_utils.validate_http_url(bad)


class TestUnifiedLibraryAPI(unittest.TestCase):
    def setUp(self) -> None:
        self._env = patch.dict(
            os.environ,
            {
                "RECALL_MASTER_KEY": "cd" * 32,
                "RECALL_ALLOW_SHARED_KEY": "0",
                "RECALL_COOKIE_SECURE": "0",
            },
        )
        self._env.start()
        self.store = LibraryMemoryStore()
        self.app = app_fastapi.create_app(store=self.store)

    def tearDown(self) -> None:
        self._env.stop()

    def _signup(self, client: TestClient, email: str) -> Dict[str, str]:
        resp = client.post("/api/auth/signup", json={"email": email, "password": "StrongPassword123!"})
        self.assertEqual(resp.status_code, 201)
        return {"X-CSRF-Token": resp.json()["csrf_token"]}

    def test_collections_crud_and_migration_safety(self):
        alice = TestClient(self.app)
        hdr = self._signup(alice, "alice@recall.test")

        # Create collection, rename, create chapter, move, delete with reassignment
        col = alice.post("/api/collections", json={"title": "Research Methodology", "color": "#0f766e"}, headers=hdr)
        self.assertEqual(col.status_code, 201)
        col_id = col.json()["id"]

        renamed = alice.post("/api/collections/update", json={"id": col_id, "title": "Research Methods"}, headers=hdr)
        self.assertEqual(renamed.status_code, 200)
        self.assertEqual(renamed.json()["title"], "Research Methods")

        ch = alice.post("/api/chapters", json={"title": "Types of Research", "content": "# Research", "collection_id": col_id}, headers=hdr)
        self.assertEqual(ch.status_code, 201)
        ch_id = ch.json()["id"]

        cols = alice.get("/api/collections").json()["collections"]
        rm = next(c for c in cols if c["id"] == col_id)
        self.assertEqual(rm["chapterCount"], 1)

        # Cannot delete default collection
        bad_del = alice.post("/api/collections/delete", json={"id": "my-library"}, headers=hdr)
        self.assertEqual(bad_del.status_code, 400)

        # Deleting custom collection safely moves chapters to default My Library
        deleted = alice.post("/api/collections/delete", json={"id": col_id, "chapter_action": "move"}, headers=hdr)
        self.assertEqual(deleted.status_code, 200)
        self.assertEqual(deleted.json()["affectedChapters"], 1)
        self.assertEqual(alice.get(f"/api/chapters/read?id={ch_id}").json()["collectionId"], "my-library")

        # Migration SQL files must be non-destructive
        mig_sql = (ROOT / "migrations" / "002_unified_library.sql").read_text(encoding="utf-8").upper()
        self.assertNotIn("DROP TABLE", mig_sql)
        self.assertNotIn("TRUNCATE ", mig_sql)
        self.assertNotIn("DELETE FROM CHAPTERS", mig_sql)

    def test_workflow_a_import_first_and_workflow_b_create_first_unified(self):
        alice = TestClient(self.app)
        hdr = self._signup(alice, "flows@recall.test")

        # Workflow A: Import PDF first into a brand-new collection, attaching original file
        pdf_bytes = _make_pdf_bytes("Chapter 1 Research Design\nQualitative and quantitative methods.")
        imp = alice.post(
            "/api/pdf/parse",
            content=pdf_bytes,
            headers={
                **hdr,
                "Content-Type": "application/pdf",
                "X-Filename": "research_paper.pdf",
                "X-New-Collection-Title": "Operating Systems",
                "X-Attach-Source": "1",
            },
        )
        self.assertEqual(imp.status_code, 200)
        imp_data = imp.json()
        self.assertEqual(imp_data["chapter_count"], 1)
        pdf_ch = imp_data["chapters"][0]
        col_id = pdf_ch["collectionId"]
        self.assertEqual(pdf_ch["sourceType"], "pdf")
        self.assertEqual(pdf_ch["attachmentCount"], 1)

        # Workflow B: Create blank manual chapter in the SAME collection (no file initially)
        manual = alice.post(
            "/api/chapters",
            json={"title": "My Personal Notes", "content": "# My Notes\nOriginal text stays intact.", "collection_id": col_id},
            headers=hdr,
        )
        self.assertEqual(manual.status_code, 201)
        m_ch = manual.json()
        self.assertEqual(m_ch["sourceType"], "manual")
        self.assertEqual(m_ch["attachmentCount"], 0)

        # Unified collection contains BOTH pdf and manual chapters
        book = alice.get("/api/book").json()
        os_col = next(c for c in book["collections"] if c["id"] == col_id)
        sources = {c["sourceType"] for c in os_col["chapters"]}
        self.assertEqual(sources, {"pdf", "manual"})

        # Attach multiple files to the existing manual chapter later without overwriting content
        up1 = alice.post(
            "/api/documents/upload",
            content=PNG_BYTES,
            headers={**hdr, "Content-Type": "image/png", "X-Filename": "diagram.png", "X-Chapter-Id": m_ch["id"]},
        )
        self.assertEqual(up1.status_code, 201)
        doc_img = up1.json()["document"]

        # Re-uploading identical bytes deduplicates physical blob & document AND prevents duplicate attachment
        up1_dup = alice.post(
            "/api/documents/upload",
            content=PNG_BYTES,
            headers={**hdr, "Content-Type": "image/png", "X-Filename": "diagram_copy.png", "X-Chapter-Id": m_ch["id"]},
        )
        self.assertEqual(up1_dup.status_code, 200)
        self.assertTrue(up1_dup.json()["deduplicated"])
        self.assertTrue(up1_dup.json()["duplicateAttachment"])
        self.assertEqual(len(self.store.blobs), 2)  # only PDF + PNG blobs

        # Reuse the existing PDF doc in manual chapter without duplicating bytes
        pdf_doc_id = imp_data["document"]["id"]
        reuse = alice.post(f"/api/chapters/{m_ch['id']}/attachments", json={"document_id": pdf_doc_id}, headers=hdr)
        self.assertEqual(reuse.status_code, 200)
        self.assertEqual(reuse.json()["attachedCount"], 1)
        self.assertEqual(len(self.store.blobs), 2)

        # Manual chapter now has 2 attachments AND untouched Markdown content
        reloaded = alice.get(f"/api/chapters/read?id={m_ch['id']}").json()
        self.assertEqual(reloaded["attachmentCount"], 2)
        self.assertEqual(reloaded["content"], "# My Notes\nOriginal text stays intact.")

        # Extract text from attached PDF does NOT overwrite manual chapter Markdown
        ext = alice.post(f"/api/documents/{pdf_doc_id}/extract", json={}, headers=hdr)
        self.assertEqual(ext.status_code, 200)
        self.assertIn("Research Design", ext.json()["markdown"])
        self.assertEqual(
            alice.get(f"/api/chapters/read?id={m_ch['id']}").json()["content"],
            "# My Notes\nOriginal text stays intact.",
        )

        # Detaching PDF from manual chapter keeps file in Library and still attached to PDF chapter
        att_id = next(a["id"] for a in reloaded["attachments"] if a["documentId"] == pdf_doc_id)
        rm_att = alice.delete(f"/api/chapters/{m_ch['id']}/attachments/{att_id}", headers=hdr)
        self.assertEqual(rm_att.status_code, 200)
        self.assertEqual(alice.get(f"/api/chapters/read?id={pdf_ch['id']}").json()["attachmentCount"], 1)
        self.assertEqual(alice.get(f"/api/documents/{pdf_doc_id}").status_code, 200)

        # Preview vs download headers
        prev = alice.get(f"/api/documents/{doc_img['id']}/content")
        self.assertEqual(prev.status_code, 200)
        self.assertEqual(prev.headers["x-content-type-options"], "nosniff")
        self.assertIn("inline", prev.headers["content-disposition"])
        dl = alice.get(f"/api/documents/{doc_img['id']}/content?download=1")
        self.assertIn("attachment", dl.headers["content-disposition"])

    def test_link_import_search_archive_trash_and_user_isolation(self):
        alice = TestClient(self.app)
        bob = TestClient(self.app)
        a_hdr = self._signup(alice, "a@recall.test")
        b_hdr = self._signup(bob, "b@recall.test")

        # Link import & SSRF validation
        bad = alice.post("/api/documents/link", json={"url": "http://127.0.0.1/admin", "fetch": True}, headers=a_hdr)
        self.assertEqual(bad.status_code, 400)
        with patch.object(library_utils, "try_fetch_public_link", return_value=None):
            ok = alice.post("/api/documents/link", json={"url": "https://example.com/syllabus", "title": "Course Syllabus", "fetch": True}, headers=a_hdr)
        self.assertEqual(ok.status_code, 201)
        link_doc_id = ok.json()["document"]["id"]

        # Create chapter & archive/trash/restore lifecycle
        col = alice.post("/api/collections", json={"title": "Angular"}, headers=a_hdr).json()
        ch = alice.post("/api/chapters", json={"title": "Signals Guide", "content": "Reactive state", "collection_id": col["id"]}, headers=a_hdr).json()
        alice.post(f"/api/chapters/{ch['id']}/attachments", json={"document_id": link_doc_id}, headers=a_hdr)

        # User B cannot view, attach, download, or delete User A's file or collection
        self.assertEqual(bob.get(f"/api/documents/{link_doc_id}").status_code, 404)
        self.assertEqual(bob.get(f"/api/documents/{link_doc_id}/content").status_code, 404)
        self.assertEqual(bob.delete(f"/api/documents/{link_doc_id}", headers=b_hdr).status_code, 404)
        self.assertEqual(bob.post("/api/collections/update", json={"id": col["id"], "title": "Hacked"}, headers=b_hdr).status_code, 404)

        # Search spans collections, chapters, documents
        hit_col = alice.get("/api/search?q=Angular").json()
        self.assertEqual(hit_col["collections"][0]["title"], "Angular")
        hit_doc = alice.get("/api/search?q=Syllabus").json()
        self.assertEqual(hit_doc["documents"][0]["filename"], "Course Syllabus")

        # Archive -> Restore -> Soft Trash -> Empty Trash preserves Library document
        alice.post("/api/chapters/status", json={"chapter_id": ch["id"], "status": "archived"}, headers=a_hdr)
        self.assertEqual(len(alice.get("/api/book").json()["archivedChapters"]), 1)
        alice.post("/api/chapters/delete", json={"id": ch["id"], "permanent": False}, headers=a_hdr)
        self.assertEqual(len(alice.get("/api/book").json()["trashedChapters"]), 1)
        self.assertEqual(alice.post("/api/chapters/empty-trash", json={}, headers=a_hdr).json()["deletedCount"], 1)
        self.assertEqual(alice.get(f"/api/documents/{link_doc_id}").status_code, 200)

        # Deleting document from Library cleans up cleanly
        self.assertEqual(alice.delete(f"/api/documents/{link_doc_id}", headers=a_hdr).status_code, 200)
        self.assertEqual(alice.get(f"/api/documents/{link_doc_id}").status_code, 404)


if __name__ == "__main__":
    unittest.main()
