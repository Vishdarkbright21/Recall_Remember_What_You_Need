import base64
import io
import json
import re
import time
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from pypdf import PdfReader
from sarvamai import SarvamAI

import ai_cache
from pdf_service import MAX_PDF_BYTES
from sarvam_service import SUPPORTED_LANGUAGES, _make_client

TERMINAL_STATUSES = {"completed", "partially_completed", "failed", "rejected"}
VALID_CONTENT_TYPES = {"printed", "handwritten", "mixed"}
VALID_EXTRACT_MODES = {"basic", "advanced"}
EXTRACT_MODEL = "sarvam-vision-v1"
VISION_MODELS = ("gemma4", "qwen38-27b", "glm5.3-flash", "deepseekv4.1-flash-1017")
DEFAULT_VISION_MODEL = "gemma4"
MAX_VISION_PAGES = 15
MAX_VISION_IMAGE_SIDE = 1600
MAX_VISION_DATA_BYTES = 1_500_000
MAX_EXTRACT_BYTES = MAX_PDF_BYTES
MAX_INSTRUCTIONS_CHARS = 8000
MAX_SCHEMA_BYTES = 1024 * 1024
SPLIT_HEADING_RE = re.compile(r"^#{1,2}\s+(.+)$", re.MULTILINE)
MAX_ZIP_DOWNLOAD_BYTES = 25 * 1024 * 1024
MAX_ZIP_EXTRACT_BYTES = 20 * 1024 * 1024

DEFAULT_STUDY_EXTRACT_INSTRUCTIONS = (
    "You are reading a scanned study page image or document. Extract everything printed or written on it accurately, verbatim.\n\n"
    "Rules:\n"
    "- Do not translate, summarise, spell-correct or expand abbreviations. Keep typos and formulas as they appear.\n"
    "- Preserve reading order top to bottom; keep line breaks inside a block of text.\n"
    "- If a field is not present or not legible, return null for that field rather than guessing.\n\n"
    "Return these fields:\n"
    "- title: the main heading at the top, verbatim\n"
    "- paragraphs: array of strings, one per block of body text, each keeping its original line breaks\n"
    "- key_terms: array of important terms, definitions, formulas, or labeled items shown on the page\n"
    "- footer: small print or footer/source text at the bottom of the page, if any\n"
    "- language: the primary language the text is written in"
)

DEFAULT_STUDY_EXTRACT_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "title": {
            "type": "string",
            "description": "Main heading at the top of the page, verbatim. Return null if absent or illegible.",
        },
        "paragraphs": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Ordered body text blocks, preserving original line breaks inside each block.",
        },
        "key_terms": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Important terms, definitions, formulas, or labeled items printed on the page.",
        },
        "footer": {
            "type": "string",
            "description": "Small print, page number, or source attribution in the footer. Return null if absent.",
        },
        "language": {
            "type": "string",
            "description": "Primary language of the extracted text.",
        },
    },
}

DEFAULT_VISION_SYSTEM_PROMPT = (
    "You are reading a scanned study page, exam paper, or document image. "
    "Transcribe EVERYTHING printed or handwritten on the page into clean Markdown, verbatim.\n\n"
    "Strict rules:\n"
    "- Do NOT summarize, translate, solve questions, spell-correct, or expand abbreviations. Keep typos and exact casing.\n"
    "- Preserve headings, subject/paper codes, duration, total marks, instructions (e.g. N.B.), question numbers and sub-parts (1 a. b. c. d.), reading order top to bottom.\n"
    "- Preserve EVERY number, data list, formula, and unit exactly — double-check comma-separated numeric lists carefully.\n"
    "- Render any table using valid Markdown table syntax (| col | col |).\n"
    "- Include small print at the bottom/edges (page numbers, paper codes, faint repeating codes, scanner watermarks) in a brief trailing section.\n"
    "- If any character, digit, or math symbol is genuinely illegible, write [illegible] or [?] rather than guessing.\n"
    "- Return ONLY the Markdown transcription with no preamble or commentary."
)


def detect_doc_ai_mime(file_bytes: bytes) -> str:
    if not file_bytes:
        raise ValueError("Uploaded file is empty.")
    if file_bytes[:1024].lstrip().startswith(b"%PDF-"):
        return "application/pdf"
    if file_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if file_bytes.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if len(file_bytes) >= 12 and file_bytes[:4] == b"RIFF" and file_bytes[8:12] == b"WEBP":
        return "image/webp"
    raise ValueError("Unsupported file type. Upload a PNG, JPEG, WebP image, or PDF document.")


def _validate_extract_schema(schema: Any) -> str:
    if isinstance(schema, dict):
        parsed = schema
        raw = json.dumps(schema, ensure_ascii=False)
    else:
        raw = str(schema or "").strip()
        if not raw:
            raise ValueError("JSON schema cannot be empty.")
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid JSON schema: {exc.msg}") from exc
    if len(raw.encode("utf-8")) > MAX_SCHEMA_BYTES:
        raise ValueError("JSON schema exceeds the 1 MiB limit.")
    if not isinstance(parsed, dict) or parsed.get("type") != "object":
        raise ValueError('JSON schema root must be an object with "type": "object".')
    props = parsed.get("properties")
    if not isinstance(props, dict) or not props:
        raise ValueError('JSON schema must define a non-empty "properties" object.')
    return json.dumps(parsed, ensure_ascii=False)


def _obj_to_dict(value: Any) -> Dict[str, Any]:
    if value is None:
        return {}
    if hasattr(value, "model_dump"):
        dumped = value.model_dump()
        return dumped if isinstance(dumped, dict) else {}
    if isinstance(value, dict):
        return value
    return {}


def _compact_sources(raw_sources: Any) -> List[Dict[str, Any]]:
    if not isinstance(raw_sources, list):
        return []
    out: List[Dict[str, Any]] = []
    for src in raw_sources:
        if not isinstance(src, dict):
            continue
        item: Dict[str, Any] = {}
        page = src.get("page")
        if page is None:
            page = src.get("page_number")
        if page is None:
            page = src.get("page_index")
        if page is not None:
            item["page"] = page
        bbox = src.get("bbox") if src.get("bbox") is not None else src.get("box")
        if bbox is not None:
            item["bbox"] = bbox
        if item:
            out.append(item)
    return out


def summarize_annotations(annotations: Dict[str, Any], max_entries: int = 100) -> Tuple[List[Dict[str, Any]], Optional[float]]:
    entries: List[Dict[str, Any]] = []
    confidences: List[float] = []

    def walk(node: Any, path: str) -> None:
        if len(entries) >= max_entries:
            return
        if isinstance(node, dict):
            has_meta = "confidence" in node or "sources" in node
            if has_meta and not any(isinstance(v, (dict, list)) for k, v in node.items() if k not in ("confidence", "sources", "bbox", "box")):
                raw_conf = node.get("confidence")
                conf_val: Optional[float] = None
                if isinstance(raw_conf, (int, float)) and not isinstance(raw_conf, bool):
                    conf_val = round(float(raw_conf), 3)
                    confidences.append(conf_val)
                sources = _compact_sources(node.get("sources"))
                entries.append({
                    "field": path or "root",
                    "confidence": conf_val,
                    "sources": sources,
                })
                return
            for key, val in node.items():
                if key in ("confidence", "sources", "bbox", "box"):
                    continue
                next_path = f"{path}.{key}" if path else str(key)
                walk(val, next_path)
        elif isinstance(node, list):
            for idx, val in enumerate(node):
                walk(val, f"{path}[{idx}]")

    if isinstance(annotations, dict):
        walk(annotations, "")

    avg_conf = round(sum(confidences) / len(confidences), 3) if confidences else None
    return entries, avg_conf


def _format_value_lines(value: Any) -> List[str]:
    if value is None:
        return ["_Not legible / not found_"]
    if isinstance(value, bool):
        return ["Yes" if value else "No"]
    if isinstance(value, (int, float, str)):
        text = str(value).strip()
        return [text] if text else ["_Empty_"]
    if isinstance(value, list):
        if not value:
            return ["_None_"]
        lines: List[str] = []
        for item in value:
            if isinstance(item, (dict, list)):
                lines.append(f"- `{json.dumps(item, ensure_ascii=False)}`")
            else:
                text = str(item).strip()
                if text:
                    lines.append(f"- {text.replace(chr(10), '  ' + chr(10) + '  ')}")
        return lines or ["_None_"]
    return ["```json", json.dumps(value, indent=2, ensure_ascii=False), "```"]


def format_extracted_as_markdown(
    result: Dict[str, Any],
    annotations: Dict[str, Any],
    *,
    filename: str = "document",
    language_code: str = "en-IN",
    job_id: str = "",
    mode: str = "basic",
) -> Tuple[str, str, List[Dict[str, Any]], Optional[float]]:
    stem = Path(filename or "document").stem.strip() or "Extracted Document"
    raw_title = result.get("title")
    title = raw_title.strip() if isinstance(raw_title, str) and raw_title.strip() else stem

    lines: List[str] = [f"# {title}", ""]
    handled_keys = {"title"}
    default_study_keys = {"paragraphs", "key_terms", "footer", "language"}
    is_default_layout = bool(default_study_keys.intersection(result.keys()))

    if is_default_layout:
        paragraphs = result.get("paragraphs")
        if isinstance(paragraphs, list):
            handled_keys.add("paragraphs")
            for para in paragraphs:
                text = str(para or "").strip()
                if text:
                    lines.append(text)
                    lines.append("")
        key_terms = result.get("key_terms")
        if isinstance(key_terms, list) and any(str(item or "").strip() for item in key_terms):
            handled_keys.add("key_terms")
            lines.append("## Key Terms")
            lines.append("")
            for item in key_terms:
                text = str(item or "").strip()
                if text:
                    lines.append(f"- {text}")
            lines.append("")
        if "footer" in result:
            handled_keys.add("footer")
            footer = result.get("footer")
            if isinstance(footer, str) and footer.strip():
                lines.append(f"> Footer: {footer.strip()}")
                lines.append("")
        if "language" in result:
            handled_keys.add("language")

    for key, value in result.items():
        if key in handled_keys:
            continue
        heading = str(key).replace("_", " ").strip().title() or str(key)
        lines.append(f"## {heading}")
        lines.append("")
        lines.extend(_format_value_lines(value))
        lines.append("")

    entries, avg_conf = summarize_annotations(annotations)
    lines.append("## Extraction Details")
    lines.append("")
    meta_parts = [f"Source: `{Path(filename or 'document').name}`", f"Model: `{EXTRACT_MODEL}`", f"Mode: `{mode}`"]
    detected_lang = result.get("language") if isinstance(result.get("language"), str) else language_code
    if detected_lang:
        meta_parts.append(f"Language: `{detected_lang.strip()}`")
    if avg_conf is not None:
        meta_parts.append(f"Avg confidence: **{avg_conf * 100:.1f}%**")
    if job_id:
        meta_parts.append(f"Job: `{job_id}`")
    lines.append("- " + " · ".join(meta_parts))

    if entries:
        lines.append("")
        lines.append("| Field | Confidence | Page |")
        lines.append("| :--- | ---: | :--- |")
        for entry in entries[:40]:
            field_label = str(entry["field"]).replace("|", "\\|")
            conf_label = f"{entry['confidence'] * 100:.1f}%" if entry["confidence"] is not None else "—"
            pages = sorted({str(s["page"]) for s in entry.get("sources") or [] if "page" in s})
            page_label = ", ".join(pages) if pages else "—"
            lines.append(f"| `{field_label}` | {conf_label} | {page_label} |")

    markdown = "\n".join(lines).strip()
    return title, markdown, entries, avg_conf


def split_markdown_into_chapters(markdown: str, filename: str = "document.pdf", max_chapters: int = 12) -> List[Dict[str, str]]:
    text = (markdown or "").replace("\r\n", "\n").strip()
    if not text:
        return []
    base = re.sub(r"\.(?:pdf|png|jpe?g|webp)$", "", filename.strip(), flags=re.IGNORECASE) or "Document"

    matches = list(SPLIT_HEADING_RE.finditer(text))
    if len(matches) <= 1:
        title = matches[0].group(1).strip() if matches else base
        return [{"title": title, "content": text, "source_pages": "Sarvam Doc AI"}]

    chapters: List[Dict[str, str]] = []
    if matches[0].start() > 40:
        preamble = text[: matches[0].start()].strip()
        if preamble:
            chapters.append({"title": f"{base} — Overview", "content": preamble, "source_pages": "Sarvam Doc AI"})

    for idx, match in enumerate(matches):
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
        body = text[match.start(): end].strip()
        title = match.group(1).strip() or f"{base} — Section {idx + 1}"
        if body:
            chapters.append({"title": title, "content": body, "source_pages": "Sarvam Doc AI"})
        if len(chapters) >= max_chapters:
            break

    return chapters or [{"title": base, "content": text, "source_pages": "Sarvam Doc AI"}]


def _download_bounded(url: str, headers: Dict[str, str], max_bytes: int = MAX_ZIP_DOWNLOAD_BYTES) -> bytes:
    parsed = urllib.parse.urlparse(url or "")
    if parsed.scheme != "https" or not parsed.netloc:
        raise RuntimeError("Refusing to download Document AI output from a non-HTTPS URL.")
    req = urllib.request.Request(url, headers=headers or {})
    chunks: List[bytes] = []
    total = 0
    with urllib.request.urlopen(req, timeout=60) as resp:
        while True:
            block = resp.read(65536)
            if not block:
                break
            total += len(block)
            if total > max_bytes:
                raise RuntimeError("Sarvam Doc AI download exceeded maximum allowed size.")
            chunks.append(block)
    return b"".join(chunks)


def parse_pdf_with_doc_ai(
    pdf_bytes: bytes,
    filename: str = "document.pdf",
    language: str = "en-IN",
    content_type: str = "printed",
    poll_interval: float = 2.0,
    timeout_sec: float = 120.0,
    force_refresh: bool = False,
) -> Dict[str, Any]:
    if not pdf_bytes:
        raise ValueError("Uploaded file is empty.")
    if len(pdf_bytes) > MAX_PDF_BYTES:
        raise ValueError("File exceeds the 15 MB limit.")
    mime_type = detect_doc_ai_mime(pdf_bytes)

    lang_info = SUPPORTED_LANGUAGES.get(language, SUPPORTED_LANGUAGES["en-IN"])
    lang_code = lang_info["tts_code"]
    safe_content_type = content_type if content_type in VALID_CONTENT_TYPES else "printed"
    cache_key = ai_cache.make_cache_key(
        "doc-ai/parse",
        "sarvam-doc-ai",
        ai_cache.sha256_bytes(pdf_bytes),
        {"language": lang_code, "content_type": safe_content_type},
    )
    if not force_refresh:
        cached = ai_cache.get_json(cache_key)
        if cached:
            return {**cached, "cached": True, "cache_key": cache_key[:12]}

    safe_name = Path(filename or "document.pdf").name or "document.pdf"
    client = _make_client()
    job = client.doc_ai.parse(
        file=[(safe_name, pdf_bytes, mime_type)],
        language=lang_code,
        output_format="md",
        content_type=safe_content_type,
    )

    deadline = time.monotonic() + timeout_sec
    status_resp = None
    while time.monotonic() < deadline:
        status_resp = client.doc_ai.get_status(job_id=job.job_id)
        if status_resp.status in TERMINAL_STATUSES:
            break
        time.sleep(poll_interval)

    if status_resp is None or status_resp.status not in ("completed", "partially_completed"):
        state = status_resp.status if status_resp else "timeout"
        detail = str(getattr(status_resp, "error", None) or "")
        raise RuntimeError(f"Sarvam Doc AI job {state}" + (f": {detail}" if detail else "."))

    dl = client.doc_ai.get_download_url(job_id=job.job_id)
    zip_data = _download_bounded(dl.url, dl.headers or {})

    md_parts: List[str] = []
    total_extracted = 0
    with zipfile.ZipFile(io.BytesIO(zip_data)) as archive:
        md_names = sorted(name for name in archive.namelist() if name.lower().endswith(".md"))
        for name in md_names:
            info = archive.getinfo(name)
            total_extracted += info.file_size
            if total_extracted > MAX_ZIP_EXTRACT_BYTES:
                raise RuntimeError("Sarvam Doc AI archive exceeded maximum allowed text size.")
            part = archive.read(name).decode("utf-8", errors="replace").strip()
            if part:
                md_parts.append(part)

    full_markdown = "\n\n---\n\n".join(md_parts).strip()
    if not full_markdown:
        raise RuntimeError("Sarvam Doc AI returned no Markdown content.")

    chapters = split_markdown_into_chapters(full_markdown, filename=filename)
    result = {
        "job_id": job.job_id,
        "status": status_resp.status,
        "mime_type": mime_type,
        "language_code": lang_code,
        "content_type": safe_content_type,
        "markdown": full_markdown,
        "chapters": chapters,
        "chapter_count": len(chapters),
    }
    ai_cache.set_json(cache_key, "doc-ai/parse", "sarvam-doc-ai", result, ttl_sec=30 * 24 * 3600)
    return {**result, "cached": False, "cache_key": cache_key[:12]}


def extract_with_doc_ai(
    file_bytes: bytes,
    filename: str = "document.png",
    language: str = "en-IN",
    mode: str = "basic",
    instructions: Optional[str] = None,
    schema: Optional[Any] = None,
    auto_orient: bool = True,
    poll_interval: float = 2.0,
    timeout_sec: float = 120.0,
    force_refresh: bool = False,
) -> Dict[str, Any]:
    if not file_bytes:
        raise ValueError("Uploaded file is empty.")
    if len(file_bytes) > MAX_EXTRACT_BYTES:
        raise ValueError("File exceeds the 15 MB limit.")
    mime_type = detect_doc_ai_mime(file_bytes)

    safe_mode = mode if mode in VALID_EXTRACT_MODES else "basic"
    lang_info = SUPPORTED_LANGUAGES.get(language, SUPPORTED_LANGUAGES["en-IN"])
    lang_code = lang_info["tts_code"]

    clean_instructions = (instructions or "").strip()
    if len(clean_instructions) > MAX_INSTRUCTIONS_CHARS:
        raise ValueError(f"Instructions exceed the {MAX_INSTRUCTIONS_CHARS} character limit.")

    schema_str: Optional[str] = None
    if schema is not None and str(schema).strip() != "":
        schema_str = _validate_extract_schema(schema)

    if not clean_instructions and not schema_str:
        clean_instructions = DEFAULT_STUDY_EXTRACT_INSTRUCTIONS
        schema_str = json.dumps(DEFAULT_STUDY_EXTRACT_SCHEMA, ensure_ascii=False)

    cache_key = ai_cache.make_cache_key(
        "doc-ai/extract",
        EXTRACT_MODEL,
        ai_cache.sha256_bytes(file_bytes),
        {
            "language": lang_code,
            "mode": safe_mode,
            "instructions": clean_instructions,
            "schema": schema_str or "",
            "auto_orient": bool(auto_orient),
        },
    )
    if not force_refresh:
        cached = ai_cache.get_json(cache_key)
        if cached:
            return {**cached, "cached": True, "cache_key": cache_key[:12]}

    safe_name = Path(filename or "document").name or "document"
    client = _make_client()
    extract_kwargs: Dict[str, Any] = {
        "file": [(safe_name, file_bytes, mime_type)],
        "language": lang_code,
        "output_format": "json",
        "model": EXTRACT_MODEL,
        "mode": safe_mode,
        "auto_orient": bool(auto_orient),
    }
    if clean_instructions:
        extract_kwargs["instructions"] = clean_instructions
    if schema_str:
        extract_kwargs["schema"] = schema_str

    job = client.doc_ai.extract(**extract_kwargs)

    deadline = time.monotonic() + timeout_sec
    status_resp = None
    while time.monotonic() < deadline:
        status_resp = client.doc_ai.get_status(job_id=job.job_id)
        if status_resp.status in TERMINAL_STATUSES:
            break
        time.sleep(poll_interval)

    if status_resp is None or status_resp.status not in ("completed", "partially_completed"):
        state = status_resp.status if status_resp else "timeout"
        detail = str(getattr(status_resp, "error", None) or "")
        raise RuntimeError(f"Sarvam Doc AI extract job {state}" + (f": {detail}" if detail else "."))

    results_resp = client.doc_ai.get_results(job_id=job.job_id, format="json")
    raw_dump = _obj_to_dict(results_resp)
    extracted_result = raw_dump.get("result") if raw_dump else getattr(results_resp, "result", None)
    annotations = raw_dump.get("annotations") if raw_dump else getattr(results_resp, "annotations", None)
    source_map = raw_dump.get("source_map") if raw_dump else getattr(results_resp, "source_map", None)
    usage = _obj_to_dict(raw_dump.get("usage") if raw_dump else getattr(results_resp, "usage", None))
    generated_schema = raw_dump.get("generated_schema") if raw_dump else getattr(results_resp, "generated_schema", None)

    if not isinstance(extracted_result, dict):
        raise RuntimeError("Sarvam Doc AI extract returned no structured result object.")
    if not isinstance(annotations, dict):
        annotations = {}

    title, markdown, field_annotations, avg_confidence = format_extracted_as_markdown(
        extracted_result,
        annotations,
        filename=safe_name,
        language_code=lang_code,
        job_id=job.job_id,
        mode=safe_mode,
    )

    payload: Dict[str, Any] = {
        "job_id": job.job_id,
        "status": status_resp.status,
        "model": EXTRACT_MODEL,
        "mode": safe_mode,
        "mime_type": mime_type,
        "language_code": lang_code,
        "title": title,
        "markdown": markdown,
        "result": extracted_result,
        "annotations": annotations,
        "field_annotations": field_annotations,
        "avg_confidence": avg_confidence,
        "source_map": source_map if isinstance(source_map, dict) else None,
        "usage": usage,
        "generated_schema": generated_schema if isinstance(generated_schema, dict) else None,
    }
    ai_cache.set_json(cache_key, "doc-ai/extract", EXTRACT_MODEL, payload, ttl_sec=30 * 24 * 3600)
    return {**payload, "cached": False, "cache_key": cache_key[:12]}


def _normalize_image_for_vision(raw_bytes: bytes, mime_hint: str = "image/png", auto_orient: bool = True) -> Tuple[bytes, str]:
    try:
        from PIL import Image, ImageOps
    except ImportError:
        return raw_bytes, mime_hint

    try:
        with Image.open(io.BytesIO(raw_bytes)) as img:
            if auto_orient:
                img = ImageOps.exif_transpose(img)
            if img.mode not in ("RGB", "L"):
                img = img.convert("RGB")
            w, h = img.size
            max_side = max(w, h)
            if max_side > MAX_VISION_IMAGE_SIDE:
                scale = MAX_VISION_IMAGE_SIDE / float(max_side)
                new_size = (max(1, int(round(w * scale))), max(1, int(round(h * scale))))
                img = img.resize(new_size, Image.Resampling.LANCZOS)

            buf = io.BytesIO()
            img.save(buf, format="PNG", optimize=True)
            data = buf.getvalue()
            if len(data) <= MAX_VISION_DATA_BYTES:
                return data, "image/png"

            if img.mode != "RGB":
                img = img.convert("RGB")
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=88, optimize=True)
            return buf.getvalue(), "image/jpeg"
    except Exception:
        return raw_bytes, mime_hint


def _image_dimensions(raw_bytes: bytes) -> Tuple[int, int]:
    try:
        from PIL import Image

        with Image.open(io.BytesIO(raw_bytes)) as img:
            return img.size
    except Exception:
        return (0, 0)


def extract_pdf_pages_for_vision(
    pdf_bytes: bytes,
    *,
    max_pages: int = MAX_VISION_PAGES,
    auto_orient: bool = True,
) -> List[Dict[str, Any]]:
    try:
        reader = PdfReader(io.BytesIO(pdf_bytes))
    except Exception as exc:
        raise ValueError(f"Could not read PDF: {exc}") from exc
    if reader.is_encrypted:
        raise ValueError("Encrypted PDFs are not supported. Remove password protection and retry.")

    total = min(len(reader.pages), max(1, int(max_pages)))
    pages: List[Dict[str, Any]] = []
    for idx in range(total):
        page = reader.pages[idx]
        text = (page.extract_text() or "").strip()
        candidates: List[Tuple[int, bytes, str]] = []
        try:
            raw_images = list(page.images)
        except Exception:
            raw_images = []
        for img_file in raw_images:
            data = getattr(img_file, "data", None)
            if not data:
                continue
            w, h = _image_dimensions(data)
            area = w * h
            # Ignore tiny scanner logos/watermarks (e.g. "Scanned with OKEN Scanner" icon).
            if w > 0 and h > 0 and max(w, h) < 250:
                continue
            try:
                mime = detect_doc_ai_mime(data)
            except ValueError:
                mime = "image/png"
            candidates.append((area, data, mime))

        selected_images: List[Tuple[bytes, str]] = []
        if candidates:
            max_area = max(a for a, _, _ in candidates)
            for area, data, mime in sorted(candidates, key=lambda x: x[0], reverse=True):
                if max_area > 0 and area < 0.45 * max_area:
                    continue
                norm_bytes, norm_mime = _normalize_image_for_vision(data, mime_hint=mime, auto_orient=auto_orient)
                selected_images.append((norm_bytes, norm_mime))
                if len(selected_images) >= 2:
                    break

        if selected_images:
            pages.append({"page": idx + 1, "mode": "scanned-vision", "images": selected_images, "text": text})
        elif text:
            pages.append({"page": idx + 1, "mode": "digital-text", "images": [], "text": text})
        else:
            pages.append({"page": idx + 1, "mode": "empty", "images": [], "text": ""})
    return pages


def _derive_markdown_title(markdown: str, filename: str) -> str:
    for line in (markdown or "").splitlines()[:8]:
        clean = re.sub(r"^#{1,6}\s*", "", line).strip().strip("*").strip()
        if clean and not re.fullmatch(r"page\s+\d+(?:\s+of\s+\d+)?", clean, flags=re.IGNORECASE):
            return clean[:120]
    return Path(filename or "document").stem.strip() or "Extracted Document"


def _strip_code_fence(text: str) -> str:
    cleaned = (text or "").strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:markdown|md)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned).strip()
    return cleaned


def extract_with_vision_v2(
    file_bytes: bytes,
    filename: str = "document.pdf",
    language: str = "en-IN",
    vision_model: str = DEFAULT_VISION_MODEL,
    instructions: Optional[str] = None,
    auto_orient: bool = True,
    force_refresh: bool = False,
) -> Dict[str, Any]:
    if not file_bytes:
        raise ValueError("Uploaded file is empty.")
    if len(file_bytes) > MAX_EXTRACT_BYTES:
        raise ValueError("File exceeds the 15 MB limit.")
    mime_type = detect_doc_ai_mime(file_bytes)

    chosen_model = (vision_model or DEFAULT_VISION_MODEL).strip()
    if chosen_model not in VISION_MODELS:
        chosen_model = DEFAULT_VISION_MODEL
    lang_info = SUPPORTED_LANGUAGES.get(language, SUPPORTED_LANGUAGES["en-IN"])
    lang_code = lang_info["tts_code"]

    clean_instructions = (instructions or "").strip()
    if len(clean_instructions) > MAX_INSTRUCTIONS_CHARS:
        raise ValueError(f"Instructions exceed the {MAX_INSTRUCTIONS_CHARS} character limit.")

    cache_key = ai_cache.make_cache_key(
        "doc-ai/vision-v2",
        chosen_model,
        ai_cache.sha256_bytes(file_bytes),
        {
            "language": lang_code,
            "instructions": clean_instructions,
            "auto_orient": bool(auto_orient),
        },
    )
    if not force_refresh:
        cached = ai_cache.get_json(cache_key)
        if cached:
            return {**cached, "cached": True, "cache_key": cache_key[:12]}

    total_pdf_pages: Optional[int] = None
    if mime_type == "application/pdf":
        try:
            total_pdf_pages = len(PdfReader(io.BytesIO(file_bytes)).pages)
        except Exception:
            total_pdf_pages = None
        pages = extract_pdf_pages_for_vision(file_bytes, max_pages=MAX_VISION_PAGES, auto_orient=auto_orient)
        if not any(p["mode"] != "empty" for p in pages):
            raise RuntimeError(
                "No selectable text or embedded scan images found in this PDF. "
                "Try Document AI mode or upload PNG/JPEG page screenshots."
            )
    else:
        norm_bytes, norm_mime = _normalize_image_for_vision(file_bytes, mime_hint=mime_type, auto_orient=auto_orient)
        pages = [{"page": 1, "mode": "scanned-vision", "images": [(norm_bytes, norm_mime)], "text": ""}]

    system_prompt = DEFAULT_VISION_SYSTEM_PROMPT
    if clean_instructions:
        system_prompt += f"\n\nAdditional user instructions:\n{clean_instructions}"

    client = _make_client()
    page_sections: List[str] = []
    page_modes: List[str] = []
    first_page_md = ""
    total_pages = len(pages)

    for page_info in pages:
        pnum = page_info["page"]
        pmode = page_info["mode"]
        page_modes.append(pmode)
        if pmode == "digital-text":
            md = page_info["text"].strip()
        elif pmode == "scanned-vision":
            user_parts: List[Dict[str, Any]] = [
                {
                    "type": "text",
                    "text": (
                        f"Page {pnum} of {total_pages} (language hint: {lang_info['prompt_name']}). "
                        "Transcribe every printed or handwritten item on this page verbatim in Markdown."
                    ),
                }
            ]
            for img_bytes, img_mime in page_info["images"]:
                b64 = base64.b64encode(img_bytes).decode("ascii")
                user_parts.append({
                    "type": "image_url",
                    "image_url": {"url": f"data:{img_mime};base64,{b64}"},
                })
            kwargs: Dict[str, Any] = {
                "model": chosen_model,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_parts},
                ],
                "temperature": 0.1,
                "max_tokens": 4096,
            }
            resp = client.chat.completions_v2(**kwargs)
            choice = resp.choices[0]
            content = getattr(getattr(choice, "message", None), "content", None) or ""
            md = _strip_code_fence(content)
            if not md:
                raise RuntimeError(f"Vision model ({chosen_model}) returned empty output for page {pnum}.")
        else:
            continue

        if not first_page_md:
            first_page_md = md
        if total_pages > 1:
            page_sections.append(f"## Page {pnum}\n\n{md}")
        else:
            page_sections.append(md)

    safe_name = Path(filename or "document").name or "document"
    body_md = "\n\n---\n\n".join(page_sections).strip()
    if not body_md:
        raise RuntimeError("No content could be extracted from the uploaded file.")

    import learning_engine

    body_md = learning_engine.append_key_points_section(body_md)
    page_coverage = learning_engine.check_page_coverage(
        body_md,
        expected_pages=total_pdf_pages if total_pdf_pages is not None else total_pages,
    )
    formula_flags = learning_engine.check_formula_confidence(body_md)
    title = _derive_markdown_title(first_page_md, safe_name)
    footer_meta = (
        f"---\n\n"
        f"_Extracted via Vision Markdown · Source: `{safe_name}` · Model: `{chosen_model}` · "
        f"Pages: `{len(page_sections)}` · Language: `{lang_code}`_"
    )
    full_markdown = f"{body_md}\n\n{footer_meta}"

    payload: Dict[str, Any] = {
        "job_id": f"vision_{ai_cache.sha256_bytes(file_bytes)[:12]}",
        "status": "completed",
        "engine": "vision-v2",
        "model": chosen_model,
        "mode": "vision",
        "mime_type": mime_type,
        "language_code": lang_code,
        "title": title,
        "markdown": full_markdown,
        "pages_read": len(page_sections),
        "page_modes": page_modes,
        "page_coverage": page_coverage,
        "formula_flags": formula_flags,
        "result": {"title": title, "markdown": body_md, "pages_read": len(page_sections)},
        "annotations": {},
        "field_annotations": [],
        "avg_confidence": None,
        "source_map": None,
        "usage": {"pages_total": total_pdf_pages or total_pages, "pages_processed": len(page_sections)},
        "generated_schema": None,
    }
    ai_cache.set_json(cache_key, "doc-ai/vision-v2", chosen_model, payload, ttl_sec=30 * 24 * 3600)
    return {**payload, "cached": False, "cache_key": cache_key[:12]}
