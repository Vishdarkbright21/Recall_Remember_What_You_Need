"""Helpers for Unified Library collections, document metadata, deduplication, and safe link imports."""

from __future__ import annotations

import hashlib
import ipaddress
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
from io import BytesIO
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from pypdf import PdfReader

DEFAULT_COLLECTION_ID = "my-library"
DEFAULT_COLLECTION_TITLE = "My Library"
DEFAULT_COLLECTION_DESCRIPTION = "Unified collection for notes, PDF imports, and scanned documents."
LEGACY_DEFAULT_SECTION_IDS = frozenset({"general", "pdf-imports", "extracted-scans"})

MAX_UPLOAD_BYTES = 15 * 1024 * 1024
MAX_LINK_FETCH_BYTES = 15 * 1024 * 1024

ALLOWED_PREVIEW_MIMES = frozenset({
    "application/pdf",
    "image/png",
    "image/jpeg",
    "image/webp",
    "image/gif",
    "text/plain",
    "text/markdown",
})

EXT_TO_MIME: Dict[str, str] = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".txt": "text/plain",
    ".md": "text/markdown",
}

ALLOWED_CHAPTER_STATUSES = frozenset({"active", "archived", "trashed"})
ALLOWED_SOURCE_TYPES = frozenset({"manual", "pdf", "image", "link"})


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sanitize_filename(raw: str, fallback: str = "file") -> str:
    name = (raw or "").replace("\\", "/").split("/")[-1]
    name = re.sub(r"[\r\n\t\x00-\x1f\x7f\"';]+", " ", name).strip()
    name = re.sub(r"\s+", " ", name)
    return name[:180] or fallback


def detect_document_mime(file_bytes: bytes, filename: str = "", declared_mime: str = "") -> str:
    head = file_bytes[:16]
    if head.startswith(b"%PDF-") or b"%PDF-" in file_bytes[:1024]:
        return "application/pdf"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"

    ext = Path(filename or "").suffix.lower()
    if ext in EXT_TO_MIME:
        return EXT_TO_MIME[ext]

    clean_declared = (declared_mime or "").split(";")[0].strip().lower()
    if clean_declared in ALLOWED_PREVIEW_MIMES:
        return clean_declared

    raise ValueError("Unsupported file type. Upload a PDF, PNG, JPEG, WebP, GIF, Markdown, or text file.")


def infer_source_type(
    *,
    explicit: Optional[str] = None,
    source_pages: str = "",
    section_id: str = "",
    mime_type: str = "",
) -> str:
    if explicit and explicit.strip().lower() in ALLOWED_SOURCE_TYPES:
        return explicit.strip().lower()
    if mime_type == "application/pdf":
        return "pdf"
    if mime_type.startswith("image/"):
        return "image"
    sp = (source_pages or "").lower()
    sec = (section_id or "").lower()
    if "link" in sp or "url" in sp:
        return "link"
    if "image" in sp or sec == "extracted-scans":
        return "image"
    if (
        sec == "pdf-imports"
        or "pdf" in sp
        or "vision ocr" in sp
        or "doc-ai" in sp
        or re.search(r"\bpp?\.\s*\d", sp)
    ):
        return "pdf"
    return "manual"


def count_pdf_pages(file_bytes: bytes) -> Optional[int]:
    try:
        reader = PdfReader(BytesIO(file_bytes))
        return len(reader.pages)
    except Exception:
        return None


def is_legacy_default_section(section_id: str) -> bool:
    return (section_id or "").strip().lower() in LEGACY_DEFAULT_SECTION_IDS


def validate_http_url(raw_url: str) -> str:
    url = (raw_url or "").strip()
    if not url or len(url) > 2048:
        raise ValueError("Please enter a valid http:// or https:// URL.")
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        raise ValueError("Only http:// and https:// links are supported.")
    if parsed.username or parsed.password:
        raise ValueError("Links with embedded credentials are not allowed.")
    host = (parsed.hostname or "").strip().lower()
    if not host or host == "localhost" or host.endswith(".local"):
        raise ValueError("Local or internal URLs are not allowed.")
    return url


def _is_public_ip(ip_str: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    return not (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    )


def _assert_public_host(url: str) -> None:
    parsed = urllib.parse.urlparse(url)
    host = (parsed.hostname or "").strip()
    if not host:
        raise ValueError("URL host is missing.")
    try:
        ipaddress.ip_address(host)
        if not _is_public_ip(host):
            raise ValueError("Private or loopback IP URLs are not allowed.")
        return
    except ValueError as exc:
        if "not allowed" in str(exc):
            raise
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        raise ValueError(f"Could not resolve host '{host}'.") from exc
    if not infos:
        raise ValueError(f"Could not resolve host '{host}'.")
    for info in infos:
        ip_str = info[4][0]
        if not _is_public_ip(ip_str):
            raise ValueError("Resolved URL points to a private or restricted network address.")


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        validated = validate_http_url(newurl)
        _assert_public_host(validated)
        return super().redirect_request(req, fp, code, msg, headers, validated)


def try_fetch_public_link(url: str, *, max_bytes: int = MAX_LINK_FETCH_BYTES, timeout_sec: float = 10.0) -> Optional[Tuple[bytes, str, str]]:
    """Safely fetch a public PDF/image URL. Returns (bytes, mime, filename) or None if non-binary/unreachable."""
    clean_url = validate_http_url(url)
    _assert_public_host(clean_url)
    opener = urllib.request.build_opener(_SafeRedirectHandler)
    req = urllib.request.Request(
        clean_url,
        headers={"User-Agent": "RecallStudyApp/1.0 (+link-import)"},
    )
    try:
        with opener.open(req, timeout=timeout_sec) as resp:
            ctype = (resp.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            clen_raw = resp.headers.get("Content-Length")
            if clen_raw and clen_raw.isdigit() and int(clen_raw) > max_bytes:
                raise ValueError(f"Linked file exceeds the {max_bytes // (1024 * 1024)} MB limit.")
            if ctype and not (ctype == "application/pdf" or ctype.startswith("image/") or ctype == "application/octet-stream"):
                return None
            chunks = []
            total = 0
            while True:
                chunk = resp.read(64 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise ValueError(f"Linked file exceeds the {max_bytes // (1024 * 1024)} MB limit.")
                chunks.append(chunk)
            data = b"".join(chunks)
            if not data:
                return None
            parsed = urllib.parse.urlparse(clean_url)
            name_hint = sanitize_filename(Path(urllib.parse.unquote(parsed.path)).name or "linked-file", "linked-file")
            mime = detect_document_mime(data, filename=name_hint, declared_mime=ctype)
            if mime not in ("application/pdf", "image/png", "image/jpeg", "image/webp", "image/gif"):
                return None
            return data, mime, name_hint
    except ValueError:
        raise
    except (urllib.error.URLError, TimeoutError, OSError):
        return None


def derive_link_label(url: str, title: str = "") -> str:
    clean_title = sanitize_filename(title, "")
    if clean_title:
        return clean_title
    parsed = urllib.parse.urlparse(url)
    path_name = sanitize_filename(Path(urllib.parse.unquote(parsed.path or "")).name, "")
    if path_name and "." in path_name:
        return path_name
    host = (parsed.hostname or "web-link").replace("www.", "")
    return f"{host}{parsed.path[:60]}" if parsed.path and parsed.path != "/" else host
