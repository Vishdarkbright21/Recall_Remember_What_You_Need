"""Markdown-safe chunking, inline protection, language capability metadata,
and retry helpers for Sarvam AI text translation.

Verified against docs.sarvam.ai and sarvamai 0.1.52:
- sarvam-translate:v1: 23 languages (22 scheduled Indian + English), 2,000 char cap,
  formal mode only, NO source_language_code="auto", NO output_script,
  supports numerals_format ("international" | "native").
- mayura:v1: 11 languages, 1,000 char cap, supports formal / modern-colloquial /
  classic-colloquial / code-mixed, source_language_code="auto", output_script,
  and numerals_format.
"""

from __future__ import annotations

import html
import random
import re
import time
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, TypeVar

T = TypeVar("T")

TRANSLATE_MODEL = "sarvam-translate:v1"
MAYURA_MODEL = "mayura:v1"

SARVAM_TRANSLATE_MAX_CHARS = 2000
MAYURA_MAX_CHARS = 1000

# Safety headroom below hard API limits for chunk packing.
SARVAM_TRANSLATE_CHUNK_CHARS = 1750
MAYURA_CHUNK_CHARS = 880

MAYURA_LANGUAGE_CODES = frozenset({
    "en-IN",
    "bn-IN",
    "gu-IN",
    "hi-IN",
    "kn-IN",
    "ml-IN",
    "mr-IN",
    "od-IN",
    "pa-IN",
    "ta-IN",
    "te-IN",
})

# Complete list of 23 languages supported by POST /translate (sarvam-translate:v1).
# Note: Document Translation API uses "or-IN" for Odia, whereas POST /translate,
# TTS, STT, and Transliterate use "od-IN".
ALL_TRANSLATE_LANGUAGE_CODES = (
    "en-IN",
    "hi-IN",
    "bn-IN",
    "ta-IN",
    "te-IN",
    "mr-IN",
    "gu-IN",
    "kn-IN",
    "ml-IN",
    "pa-IN",
    "od-IN",
    "as-IN",
    "brx-IN",
    "doi-IN",
    "kok-IN",
    "ks-IN",
    "mai-IN",
    "mni-IN",
    "ne-IN",
    "sa-IN",
    "sat-IN",
    "sd-IN",
    "ur-IN",
)

RTL_LANGUAGE_CODES = frozenset({"ur-IN", "ks-IN", "sd-IN"})

MODEL_CAPABILITIES: Dict[str, Dict[str, Any]] = {
    TRANSLATE_MODEL: {
        "id": TRANSLATE_MODEL,
        "label": "Sarvam Translate v1",
        "max_chars": SARVAM_TRANSLATE_MAX_CHARS,
        "chunk_chars": SARVAM_TRANSLATE_CHUNK_CHARS,
        "language_count": len(ALL_TRANSLATE_LANGUAGE_CODES),
        "languages": list(ALL_TRANSLATE_LANGUAGE_CODES),
        "modes": ["formal"],
        "auto_detect": False,
        "output_script": False,
        "numerals_format": True,
    },
    MAYURA_MODEL: {
        "id": MAYURA_MODEL,
        "label": "Mayura v1",
        "max_chars": MAYURA_MAX_CHARS,
        "chunk_chars": MAYURA_CHUNK_CHARS,
        "language_count": len(MAYURA_LANGUAGE_CODES),
        "languages": sorted(MAYURA_LANGUAGE_CODES),
        "modes": ["formal", "modern-colloquial", "classic-colloquial", "code-mixed"],
        "auto_detect": True,
        "output_script": True,
        "numerals_format": True,
    },
}

VALID_NUMERALS_FORMATS = frozenset({"international", "native"})
VALID_OUTPUT_SCRIPTS = frozenset({"roman", "fully-native", "spoken-form-in-native"})


class TranslationRateLimitError(RuntimeError):
    """Raised when Sarvam Translate rate-limits requests even after retries."""

    def __init__(self, message: str, retry_after: Optional[float] = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class TranslationTimeoutError(RuntimeError):
    """Raised when Sarvam Translate times out even after retries."""


# --- Retry helpers ---

def _extract_status_code(exc: Exception) -> Optional[int]:
    for attr in ("status_code", "status"):
        val = getattr(exc, attr, None)
        if isinstance(val, int):
            return val
    resp = getattr(exc, "response", None)
    if resp is not None:
        val = getattr(resp, "status_code", None)
        if isinstance(val, int):
            return val
    return None


def _extract_retry_after(exc: Exception) -> Optional[float]:
    headers = getattr(exc, "headers", None)
    if headers is None:
        resp = getattr(exc, "response", None)
        headers = getattr(resp, "headers", None)
    if not headers:
        return None
    raw = None
    if hasattr(headers, "get"):
        raw = headers.get("retry-after") or headers.get("Retry-After")
    if not raw:
        return None
    try:
        secs = float(str(raw).strip())
        return max(0.0, min(secs, 10.0))
    except ValueError:
        return None


def is_rate_limit_error(exc: Exception) -> bool:
    code = _extract_status_code(exc)
    if code == 429:
        return True
    msg = str(exc).lower()
    return "429" in msg or "rate limit" in msg or "too many requests" in msg


def is_timeout_error(exc: Exception) -> bool:
    if isinstance(exc, TimeoutError):
        return True
    name = type(exc).__name__.lower()
    msg = str(exc).lower()
    return "timeout" in name or "timed out" in msg or _extract_status_code(exc) == 504


def is_transient_error(exc: Exception) -> bool:
    code = _extract_status_code(exc)
    if code in (429, 502, 503, 504):
        return True
    if is_rate_limit_error(exc) or is_timeout_error(exc):
        return True
    msg = str(exc).lower()
    return any(tok in msg for tok in ("temporarily unavailable", "bad gateway", "service unavailable", "connection reset"))


def call_with_retry(
    fn: Callable[[], T],
    *,
    max_attempts: int = 3,
    base_delay: float = 0.7,
    max_delay: float = 8.0,
    sleep_fn: Callable[[float], None] = time.sleep,
    jitter: bool = True,
) -> T:
    attempts = max(1, int(max_attempts))
    last_exc: Optional[Exception] = None
    for attempt in range(attempts):
        try:
            return fn()
        except Exception as exc:
            last_exc = exc
            if not is_transient_error(exc) or attempt >= attempts - 1:
                if is_rate_limit_error(exc):
                    raise TranslationRateLimitError(
                        "Sarvam Translate rate limit reached. Please wait a moment and retry.",
                        retry_after=_extract_retry_after(exc),
                    ) from exc
                if is_timeout_error(exc):
                    raise TranslationTimeoutError(
                        "Sarvam Translate request timed out. Please retry."
                    ) from exc
                raise
            retry_after = _extract_retry_after(exc)
            if retry_after is not None:
                delay = min(max_delay, retry_after)
            else:
                delay = min(max_delay, base_delay * (2 ** attempt))
                if jitter:
                    delay += random.uniform(0.0, 0.25 * delay)
            sleep_fn(delay)
    if last_exc is not None:
        raise last_exc
    raise RuntimeError("Translation retry loop exited unexpectedly.")


# --- Language identification sample cleaner ---

_FENCE_STRIP_RE = re.compile(r"(```|~~~)[\s\S]*?\1", re.MULTILINE)
_DISPLAY_MATH_STRIP_RE = re.compile(r"\$\$[\s\S]*?\$\$|\\\[[\s\S]*?\\\]")
_INLINE_CODE_STRIP_RE = re.compile(r"`[^`\n]+`")
_INLINE_MATH_STRIP_RE = re.compile(r"\\\([^\n]+?\\\)|(?<!\\)\$(?!\s)([^$\n]+?)(?<!\s)\$")
_URL_STRIP_RE = re.compile(r"https?://\S+")
_MD_LINK_STRIP_RE = re.compile(r"!?\[([^\]]*)\]\([^)]+\)")


def extract_lid_sample(text: str, limit: int = 600) -> str:
    """Strip code fences, math, URLs, and Markdown punctuation before calling text-lid."""
    raw = str(text or "").replace("\r\n", "\n")
    cleaned = _FENCE_STRIP_RE.sub(" ", raw)
    cleaned = _DISPLAY_MATH_STRIP_RE.sub(" ", cleaned)
    cleaned = _MD_LINK_STRIP_RE.sub(r" \1 ", cleaned)
    cleaned = _INLINE_CODE_STRIP_RE.sub(" ", cleaned)
    cleaned = _INLINE_MATH_STRIP_RE.sub(" ", cleaned)
    cleaned = _URL_STRIP_RE.sub(" ", cleaned)
    # Remove page markers and Markdown table delimiter rows.
    lines = []
    for line in cleaned.splitlines():
        st = line.strip()
        if not st or _PAGE_MARKER_RE.match(st) or _TABLE_SEP_RE.match(st) or _HR_RE.match(st):
            continue
        st = re.sub(r"^[#>*+\-\d.)\[\]xX\s]+", "", st)
        st = st.replace("|", " ").strip()
        if st:
            lines.append(st)
    sample = re.sub(r"\s+", " ", " ".join(lines)).strip()
    if not sample:
        sample = re.sub(r"\s+", " ", raw).strip()
    return sample[: max(1, int(limit))]


# --- Markdown structure preservation ---

_FENCE_OPEN_RE = re.compile(r"^([ \t]*)(`{3,}|~{3,})(.*)$")
_HR_RE = re.compile(r"^(?:---+|\*\*\*+|___+)$")
_TABLE_SEP_RE = re.compile(r"^\|?[\s:]*-{2,}[\s:]*(?:\|[\s:]*-{2,}[\s:]*)+\|?$")
_PAGE_MARKER_RE = re.compile(
    r"^(?:#{1,6}\s+)?(?:\[\s*)?(?:page\s+\d+(?:\s*(?:of|/)\s*\d+)?|pp?\.\s*\d+(?:\s*[–\-]\s*\d+)?)(?:\s*\])?\s*$",
    re.IGNORECASE,
)
_HEADING_RE = re.compile(r"^([ \t]*#{1,6}[ \t]+)(.+)$")
_BLOCKQUOTE_RE = re.compile(r"^([ \t]*(?:>[ \t]*)+)(.*)$")
_LIST_ITEM_RE = re.compile(r"^([ \t]*(?:[-*+•]|\d+[.)])[ \t]+(?:\[[ xX]\][ \t]+)?)(.*)$")
_SKIP_CELL_RE = re.compile(r"^[\s\d.,:%+\-–—/\\()$€₹£×÷=<>≈≠≤≥·•*?&#@!~_^\[\]{}|;:'\"]+$")
_EXAM_CODE_RE = re.compile(r"^(?:Q\d+[a-z0-9()]*|\(\s*[a-zivx]+\s*\)|[a-z]\)|§\d+(?:\.\d+)*)$", re.IGNORECASE)

# Inline token placeholder format: [[RC0]], tolerant of injected spaces or native digits.
_TOKEN_RE = re.compile(r"\[\s*\[\s*R\s*C\s*([^\s\]]+)\s*\]\s*\]", re.IGNORECASE)

# Ordered inline patterns protected before sending text to Sarvam Translate.
_INLINE_CODE_RE = re.compile(r"(`+)(?!`)(.+?)(?<!`)\1")
_PAREN_MATH_RE = re.compile(r"\\\((.+?)\\\)")
_DOLLAR_MATH_RE = re.compile(r"(?<![\\$])\$(?!\s)((?:\\.|[^$\\\n])+?)(?<!\s)\$(?![\d$])")
_IMAGE_RE = re.compile(r"!\[((?:\[\[RC\d+\]\]|[^\]])*)\]\(([^)\s]+(?:\s+\"[^\"]*\")?)\)")
_LINK_URL_RE = re.compile(r"(\[(?:\[\[RC\d+\]\]|[^\]])+\]\()([^)\s]+(?:\s+\"[^\"]*\")?)(\))")
_BARE_URL_RE = re.compile(r"https?://[^\s<>)\]]+")
_WHOLE_PLACEHOLDER_RE = re.compile(r"^(?:\s|\[\[RC\d+\]\])+$")


@dataclass
class ProtectedSegment:
    """One atomic translatable text unit with its inline mask table."""

    seg_id: int
    raw_text: str
    masked_text: str
    tokens: Dict[str, str] = field(default_factory=dict)
    is_table_cell: bool = False


@dataclass
class MarkdownTemplate:
    """Ordered reconstruction plan for a Markdown document.

    Each entry in `parts` is either:
    - ("literal", str): emitted verbatim (code fences, display math, HR, page markers, prefixes, table pipes)
    - ("seg", int): replaced with translated segment `seg_id` after restoration
    """

    parts: List[Tuple[str, Any]] = field(default_factory=list)
    segments: List[ProtectedSegment] = field(default_factory=list)
    stats: Dict[str, int] = field(default_factory=dict)


def _bump_stat(stats: Dict[str, int], key: str, delta: int = 1) -> None:
    stats[key] = stats.get(key, 0) + delta


def protect_inline(text: str, stats: Optional[Dict[str, int]] = None) -> Tuple[str, Dict[str, str]]:
    """Mask inline code, inline math, URLs, and image targets while leaving prose translatable."""
    tokens: Dict[str, str] = {}
    counter = 0

    def stash(value: str, stat_key: Optional[str] = None) -> str:
        nonlocal counter
        key = str(counter)
        tokens[key] = value
        counter += 1
        if stats is not None and stat_key:
            _bump_stat(stats, stat_key)
        return f"[[RC{key}]]"

    s = str(text or "")
    s = _INLINE_CODE_RE.sub(lambda m: stash(m.group(0), "inline_code"), s)
    s = _PAREN_MATH_RE.sub(lambda m: stash(m.group(0), "inline_math"), s)
    s = _DOLLAR_MATH_RE.sub(lambda m: stash(m.group(0), "inline_math"), s)
    # Preserve full image syntax verbatim if alt is empty; otherwise keep URL target verbatim.
    def _mask_image(m: re.Match[str]) -> str:
        alt, target = m.group(1), m.group(2)
        if not alt.strip():
            return stash(m.group(0), "urls")
        return f"![{alt}]({stash(target, 'urls')})"

    s = _IMAGE_RE.sub(_mask_image, s)
    s = _LINK_URL_RE.sub(lambda m: f"{m.group(1)}{stash(m.group(2), 'urls')}{m.group(3)}", s)
    s = _BARE_URL_RE.sub(lambda m: stash(m.group(0), "urls"), s)
    return s, tokens


def _decode_token_index(raw_index: str) -> Optional[str]:
    digits: List[str] = []
    for ch in raw_index:
        if "0" <= ch <= "9":
            digits.append(ch)
        else:
            try:
                digits.append(str(unicodedata.digit(ch)))
            except (TypeError, ValueError):
                return None
    if not digits:
        return None
    # Canonicalize leading zeros safely ("0" -> "0", "01" -> "1").
    return str(int("".join(digits)))


def restore_inline(translated: str, tokens: Dict[str, str]) -> Tuple[str, int]:
    """Restore masked inline tokens; returns (restored_text, missing_token_count)."""
    if not tokens:
        return translated, 0
    restored_keys = set()

    def _replace(m: re.Match[str]) -> str:
        idx = _decode_token_index(m.group(1))
        if idx is not None and idx in tokens:
            restored_keys.add(idx)
            return tokens[idx]
        return m.group(0)

    out = _TOKEN_RE.sub(_replace, translated)
    missing = [k for k in tokens if k not in restored_keys]
    if missing:
        # Preserve lost code/math/URLs by appending them instead of silently dropping content.
        preserved = " ".join(tokens[k] for k in sorted(missing, key=lambda x: int(x)))
        out = f"{out.rstrip()} {preserved}".strip()
    return out, len(missing)


def _should_skip_translation(text: str, masked: str) -> bool:
    stripped = text.strip()
    if not stripped:
        return True
    if _WHOLE_PLACEHOLDER_RE.match(masked):
        return True
    if _SKIP_CELL_RE.match(stripped):
        return True
    if _EXAM_CODE_RE.match(stripped):
        return True
    # No letter character in any script means nothing linguistic to translate.
    if not any(ch.isalpha() for ch in masked.replace("[[RC", "").replace("]]", "")):
        return True
    return False


def _split_table_row(line: str) -> Tuple[str, List[str], str]:
    """Split a Markdown table row into (leading_prefix, cell_texts, trailing_suffix)
    respecting escaped pipes and inline code spans."""
    leading_ws_len = len(line) - len(line.lstrip(" \t"))
    leading = line[:leading_ws_len]
    core = line[leading_ws_len:].rstrip(" \t")
    has_lead_pipe = core.startswith("|")
    has_trail_pipe = core.endswith("|") and not core.endswith("\\|")
    inner = core[1:] if has_lead_pipe else core
    if has_trail_pipe and inner:
        inner = inner[:-1]

    cells: List[str] = []
    buf: List[str] = []
    in_code = False
    i = 0
    while i < len(inner):
        ch = inner[i]
        if ch == "\\" and i + 1 < len(inner):
            buf.append(ch)
            buf.append(inner[i + 1])
            i += 2
            continue
        if ch == "`":
            in_code = not in_code
            buf.append(ch)
            i += 1
            continue
        if ch == "|" and not in_code:
            cells.append("".join(buf))
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    cells.append("".join(buf))
    return (
        leading + ("|" if has_lead_pipe else ""),
        cells,
        ("|" if has_trail_pipe else ""),
    )


def parse_markdown_template(text: str) -> MarkdownTemplate:
    """Parse Markdown into verbatim structural parts and ordered translatable segments."""
    src = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    lines = src.split("\n")
    tpl = MarkdownTemplate(
        stats={
            "code_blocks": 0,
            "display_math": 0,
            "inline_math": 0,
            "inline_code": 0,
            "tables": 0,
            "urls": 0,
            "page_refs": 0,
            "segments": 0,
        }
    )

    def add_literal(value: str) -> None:
        if not value:
            return
        if tpl.parts and tpl.parts[-1][0] == "literal":
            tpl.parts[-1] = ("literal", tpl.parts[-1][1] + value)
        else:
            tpl.parts.append(("literal", value))

    def add_translatable(raw: str, *, is_table_cell: bool = False) -> None:
        lead_ws = raw[: len(raw) - len(raw.lstrip(" \t"))]
        trail_ws = raw[len(raw.rstrip(" \t")) :]
        core = raw.strip(" \t")
        if not core:
            add_literal(raw)
            return
        masked, tokens = protect_inline(core, tpl.stats)
        if _should_skip_translation(core, masked):
            add_literal(raw)
            return
        seg_id = len(tpl.segments)
        tpl.segments.append(
            ProtectedSegment(
                seg_id=seg_id,
                raw_text=core,
                masked_text=masked,
                tokens=tokens,
                is_table_cell=is_table_cell,
            )
        )
        _bump_stat(tpl.stats, "segments")
        add_literal(lead_ws)
        tpl.parts.append(("seg", seg_id))
        add_literal(trail_ws)

    def add_table_row(row_line: str) -> None:
        prefix, cells, suffix = _split_table_row(row_line)
        add_literal(prefix)
        for idx, cell in enumerate(cells):
            if idx > 0:
                add_literal("|")
            add_translatable(cell, is_table_cell=True)
        add_literal(suffix)

    i = 0
    total = len(lines)
    while i < total:
        line = lines[i]
        nl = "\n" if i < total - 1 else ""
        stripped = line.strip()

        # 1. Fenced code block (``` or ~~~)
        fence_match = _FENCE_OPEN_RE.match(line)
        if fence_match:
            fence_char = fence_match.group(2)[0]
            fence_len = len(fence_match.group(2))
            close_re = re.compile(rf"^[ \t]*{re.escape(fence_char)}{{{fence_len},}}[ \t]*$")
            block_lines = [line]
            i += 1
            while i < total:
                block_lines.append(lines[i])
                if close_re.match(lines[i]):
                    i += 1
                    break
                i += 1
            _bump_stat(tpl.stats, "code_blocks")
            add_literal("\n".join(block_lines) + ("\n" if i < total else ""))
            continue

        # 2. Display math blocks ($$...$$ or \[...\])
        if stripped.startswith("$$"):
            if stripped.endswith("$$") and len(stripped) > 4:
                _bump_stat(tpl.stats, "display_math")
                add_literal(line + nl)
                i += 1
                continue
            block_lines = [line]
            i += 1
            while i < total:
                block_lines.append(lines[i])
                if lines[i].strip().endswith("$$"):
                    i += 1
                    break
                i += 1
            _bump_stat(tpl.stats, "display_math")
            add_literal("\n".join(block_lines) + ("\n" if i < total else ""))
            continue

        if stripped.startswith("\\["):
            if stripped.endswith("\\]") and len(stripped) > 4:
                _bump_stat(tpl.stats, "display_math")
                add_literal(line + nl)
                i += 1
                continue
            block_lines = [line]
            i += 1
            while i < total:
                block_lines.append(lines[i])
                if lines[i].strip().endswith("\\]"):
                    i += 1
                    break
                i += 1
            _bump_stat(tpl.stats, "display_math")
            add_literal("\n".join(block_lines) + ("\n" if i < total else ""))
            continue

        # 3. Blank line or horizontal rule
        if not stripped or _HR_RE.match(stripped):
            add_literal(line + nl)
            i += 1
            continue

        # 4. Page reference markers (e.g. "## Page 2", "[Page 3]", "pp. 4–6")
        if _PAGE_MARKER_RE.match(stripped):
            _bump_stat(tpl.stats, "page_refs")
            add_literal(line + nl)
            i += 1
            continue

        # 5. Markdown table (header + delimiter row + body rows)
        if "|" in stripped and i + 1 < total and _TABLE_SEP_RE.match(lines[i + 1].strip()):
            _bump_stat(tpl.stats, "tables")
            add_table_row(line)
            add_literal("\n")
            add_literal(lines[i + 1])
            i += 2
            while i < total and "|" in lines[i].strip() and lines[i].strip():
                add_literal("\n")
                add_table_row(lines[i])
                i += 1
            if i < total:
                add_literal("\n")
            continue

        # 6. Heading
        h_match = _HEADING_RE.match(line)
        if h_match:
            add_literal(h_match.group(1))
            add_translatable(h_match.group(2))
            add_literal(nl)
            i += 1
            continue

        # 7. Blockquote
        bq_match = _BLOCKQUOTE_RE.match(line)
        if bq_match:
            add_literal(bq_match.group(1))
            rest = bq_match.group(2)
            # Check if inside blockquote there is a page marker or HR
            if not rest.strip() or _HR_RE.match(rest.strip()) or _PAGE_MARKER_RE.match(rest.strip()):
                if _PAGE_MARKER_RE.match(rest.strip()):
                    _bump_stat(tpl.stats, "page_refs")
                add_literal(rest)
            else:
                # Preserve heading/list prefix inside blockquote if present
                inner_h = _HEADING_RE.match(rest)
                inner_li = _LIST_ITEM_RE.match(rest)
                if inner_h:
                    add_literal(inner_h.group(1))
                    add_translatable(inner_h.group(2))
                elif inner_li:
                    add_literal(inner_li.group(1))
                    add_translatable(inner_li.group(2))
                else:
                    add_translatable(rest)
            add_literal(nl)
            i += 1
            continue

        # 8. List item (unordered, ordered, nested, task list)
        li_match = _LIST_ITEM_RE.match(line)
        if li_match:
            add_literal(li_match.group(1))
            add_translatable(li_match.group(2))
            add_literal(nl)
            i += 1
            continue

        # 9. Plain paragraph line
        add_translatable(line)
        add_literal(nl)
        i += 1

    return tpl


# --- Splitting oversized single segments safely ---

def split_long_masked_text(text: str, max_chars: int) -> List[str]:
    """Split a single segment longer than max_chars without cutting inside [[RCn]] tokens."""
    src = str(text or "")
    if len(src) <= max_chars:
        return [src]
    parts: List[str] = []
    pos = 0
    total = len(src)
    while pos < total:
        end = min(total, pos + max_chars)
        if end < total:
            window = src[pos:end]
            # Prefer sentence or clause boundary past the halfway mark.
            cut = max(
                window.rfind(". "),
                window.rfind("। "),
                window.rfind("! "),
                window.rfind("? "),
                window.rfind("; "),
                window.rfind(", "),
            )
            if cut >= max_chars // 3:
                end = pos + cut + 1
            else:
                ws = window.rfind(" ")
                if ws >= max_chars // 3:
                    end = pos + ws + 1
            # Ensure we do not split inside a [[RCn]] placeholder.
            open_tok = src.rfind("[[RC", pos, end)
            if open_tok != -1:
                close_tok = src.find("]]", open_tok)
                if close_tok != -1 and close_tok + 2 > end:
                    if open_tok > pos:
                        end = open_tok
                    else:
                        end = close_tok + 2
        piece = src[pos:end].strip()
        if piece:
            parts.append(piece)
        pos = max(pos + 1, end)
    return parts or [src]


@dataclass
class TranslationChunk:
    chunk_index: int
    segment_ids: List[int]
    char_count: int


def plan_translation_chunks(
    segments: Sequence[ProtectedSegment],
    max_chars: int,
) -> List[TranslationChunk]:
    """Pack ordered segments into chunks whose newline-joined length stays within max_chars."""
    limit = max(200, int(max_chars))
    chunks: List[TranslationChunk] = []
    current_ids: List[int] = []
    current_len = 0

    for seg in segments:
        seg_len = len(seg.masked_text)
        added_len = seg_len if not current_ids else seg_len + 1  # account for '\n'
        if current_ids and current_len + added_len > limit:
            chunks.append(
                TranslationChunk(
                    chunk_index=len(chunks),
                    segment_ids=current_ids,
                    char_count=current_len,
                )
            )
            current_ids = [seg.seg_id]
            current_len = seg_len
        else:
            current_ids.append(seg.seg_id)
            current_len += added_len
        if current_len >= limit and len(current_ids) == 1:
            chunks.append(
                TranslationChunk(
                    chunk_index=len(chunks),
                    segment_ids=current_ids,
                    char_count=current_len,
                )
            )
            current_ids = []
            current_len = 0

    if current_ids:
        chunks.append(
            TranslationChunk(
                chunk_index=len(chunks),
                segment_ids=current_ids,
                char_count=current_len,
            )
        )
    return chunks


def _unescape_and_clean(raw: str) -> str:
    return html.unescape(raw or "").replace("\r\n", "\n").replace("\r", "\n")


def translate_masked_batch(
    masked_items: Sequence[str],
    translate_fn: Callable[[str], str],
    max_chars: int,
) -> List[str]:
    """Translate a list of masked segment strings with exact 1-to-1 alignment.

    Packs items with newline separators for minimum API calls; if the upstream model
    merges or splits lines, recursively halves the batch to guarantee alignment.
    """
    if not masked_items:
        return []
    if len(masked_items) == 1:
        item = masked_items[0]
        if len(item) <= max_chars:
            return [_unescape_and_clean(translate_fn(item)).strip()]
        pieces = split_long_masked_text(item, max_chars)
        translated_pieces = [_unescape_and_clean(translate_fn(p)).strip() for p in pieces]
        return [" ".join(p for p in translated_pieces if p).strip()]

    joined = "\n".join(masked_items)
    if len(joined) <= max_chars:
        out_raw = _unescape_and_clean(translate_fn(joined))
        out_lines = [ln.strip() for ln in out_raw.split("\n")]
        # Drop trailing/leading empty lines only if they were added by the API.
        while len(out_lines) > len(masked_items) and out_lines and not out_lines[-1]:
            out_lines.pop()
        while len(out_lines) > len(masked_items) and out_lines and not out_lines[0]:
            out_lines.pop(0)
        # Drop blank separator lines if API doubled newlines between every item.
        if len(out_lines) > len(masked_items):
            non_empty = [ln for ln in out_lines if ln]
            if len(non_empty) == len(masked_items):
                out_lines = non_empty
        if len(out_lines) == len(masked_items):
            return out_lines

    mid = len(masked_items) // 2
    left = translate_masked_batch(masked_items[:mid], translate_fn, max_chars)
    right = translate_masked_batch(masked_items[mid:], translate_fn, max_chars)
    return left + right


def assemble_markdown_template(
    tpl: MarkdownTemplate,
    translated_by_id: Dict[int, str],
) -> Tuple[str, int]:
    """Reassemble Markdown from template and translated masked strings.

    Returns (final_markdown, missing_placeholder_count).
    """
    out: List[str] = []
    missing_total = 0
    for kind, payload in tpl.parts:
        if kind == "literal":
            out.append(payload)
        else:
            seg = tpl.segments[payload]
            raw_translated = translated_by_id.get(seg.seg_id)
            if raw_translated is None:
                out.append(seg.raw_text)
                continue
            # Avoid duplicating a structural prefix (e.g. "6. ", "- ", "# ") if an API echoes it back.
            if out and not seg.is_table_cell:
                last_line_prefix = out[-1].rsplit("\n", 1)[-1].lstrip(" \t")
                if (
                    last_line_prefix
                    and (
                        re.fullmatch(r"(?:\d+[.)]|[-*+•]|#{1,6})\s+", last_line_prefix)
                    )
                    and raw_translated.startswith(last_line_prefix)
                ):
                    raw_translated = raw_translated[len(last_line_prefix) :]
            if seg.is_table_cell:
                # Escape any stray unescaped pipe emitted by translation so columns never shift.
                raw_translated = re.sub(r"(?<!\\)\|", r"\\|", raw_translated)
            restored, missing = restore_inline(raw_translated, seg.tokens)
            missing_total += missing
            out.append(restored)
    return "".join(out), missing_total
