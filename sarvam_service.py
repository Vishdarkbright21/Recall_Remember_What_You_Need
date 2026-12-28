import hashlib
import html
import json
import re
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Dict, Iterator, List, Optional, Sequence
from pydantic import BaseModel, Field, field_validator
from sarvamai import SarvamAI

import ai_cache
from diff_utils import compute_line_diff
from env_config import get_api_key
from translation_utils import (
    ALL_TRANSLATE_LANGUAGE_CODES,
    MAYURA_CHUNK_CHARS,
    MAYURA_LANGUAGE_CODES,
    MAYURA_MODEL,
    MODEL_CAPABILITIES,
    RTL_LANGUAGE_CODES,
    SARVAM_TRANSLATE_CHUNK_CHARS,
    TRANSLATE_MODEL,
    VALID_NUMERALS_FORMATS,
    VALID_OUTPUT_SCRIPTS,
    TranslationRateLimitError,
    TranslationTimeoutError,
    assemble_markdown_template,
    call_with_retry,
    extract_lid_sample,
    parse_markdown_template,
    plan_translation_chunks,
    translate_masked_batch,
)

MODEL_NAME = "sarvam-105b"
CONVERSATIONS_MODEL = "sarvam-105b-conversations"
PRISM_MODEL = "sarvam-prism"
TTS_MODEL = "bulbul:v4-flash"
STT_MODEL = "saaras:v3"
DICTATE_MODEL = "dictate-v1"
MAX_CHAPTER_CHARS = 16000
MAX_TTS_CHARS = 950
MAX_TRANSLATE_CHUNKS = 60
MAX_AUDIO_BYTES = 10 * 1024 * 1024

TOKEN_FACTORY_MODELS: List[Dict[str, str]] = [
    {"id": "sarvam-105b", "label": "Sarvam 105B (Default)", "provider": "Sarvam", "tier": "core"},
    {"id": "sarvam-105b-conversations", "label": "Sarvam 105B Conversations", "provider": "Sarvam", "tier": "core"},
    {"id": "gemma4", "label": "Gemma 4 (Token Factory)", "provider": "Token Factory", "tier": "fast"},
    {"id": "glm5.3-flash", "label": "GLM 5.3 Flash (Token Factory)", "provider": "Token Factory", "tier": "fast"},
    {"id": "glm5.3", "label": "GLM 5.3 (Token Factory)", "provider": "Token Factory", "tier": "flagship"},
    {"id": "deepseekv4.1-flash-1017", "label": "DeepSeek V4.1 Flash (Token Factory)", "provider": "Token Factory", "tier": "fast"},
    {"id": "deepseekv4-pro", "label": "DeepSeek V4 Pro (Token Factory)", "provider": "Token Factory", "tier": "reasoning"},
    {"id": "qwen38-27b", "label": "Qwen 3.8 27B (Token Factory)", "provider": "Token Factory", "tier": "balanced"},
    {"id": "kimi-k3.1-pro", "label": "Kimi K3.1 Pro (Token Factory)", "provider": "Token Factory", "tier": "flagship"},
]
VALID_CHAT_MODELS = {m["id"] for m in TOKEN_FACTORY_MODELS}
NON_CHAT_MODELS = {"sarvam-prism", "embeddinggemma-2", "clef"}


def resolve_chat_model(model: str | None) -> str:
    candidate = (model or "").strip()
    if candidate in VALID_CHAT_MODELS:
        return candidate
    if candidate and candidate not in NON_CHAT_MODELS and re.fullmatch(r"[A-Za-z0-9._:-]{2,64}", candidate):
        return candidate
    return MODEL_NAME


def list_token_factory_models(*, refresh: bool = False) -> Dict[str, Any]:
    cache_key = ai_cache.make_cache_key("models", "token-factory-v2", "catalog")
    if not refresh:
        cached = ai_cache.get_json(cache_key)
        if cached:
            return {**cached, "cached": True}
    curated_by_id = {m["id"]: dict(m) for m in TOKEN_FACTORY_MODELS}
    discovered: List[str] = []
    source = "curated"
    try:
        client = _make_client()
        resp = client.chat_completion.list_models_v2()
        for item in getattr(resp, "data", []) or []:
            mid = str(getattr(item, "id", "") or "").strip()
            if mid:
                discovered.append(mid)
                if mid not in curated_by_id and mid not in NON_CHAT_MODELS:
                    curated_by_id[mid] = {"id": mid, "label": f"{mid} (Token Factory)", "provider": "Token Factory", "tier": "live"}
        if discovered:
            source = "live"
    except Exception:
        pass
    models = list(curated_by_id.values())
    result = {
        "models": models,
        "all_model_ids": discovered or [m["id"] for m in models],
        "prism_available": PRISM_MODEL in discovered if discovered else True,
        "source": source,
    }
    if source == "live":
        ai_cache.set_json(cache_key, "models", "token-factory-v2", result, ttl_sec=3600)
    return {**result, "cached": False}

TTS_VOICES: List[Dict[str, str]] = [
    {"id": "ritu_hi_edtech", "label": "Ritu — Hindi Tutor", "lang": "hi-IN"},
    {"id": "ishita_hi_edtech", "label": "Ishita — Hindi Tutor", "lang": "hi-IN"},
    {"id": "shruti_hi_edtech", "label": "Shruti — Hindi Tutor", "lang": "hi-IN"},
    {"id": "simran_hi_narration", "label": "Simran — Hindi Narration", "lang": "hi-IN"},
    {"id": "anand_hi_documentary", "label": "Anand — Hindi Documentary", "lang": "hi-IN"},
    {"id": "shubh_enhi_companion", "label": "Shubh — Hinglish Companion", "lang": "en-IN"},
    {"id": "simran_enhi_companion", "label": "Simran — Hinglish Companion", "lang": "en-IN"},
    {"id": "aparna_en_edtech", "label": "Aparna — English Tutor", "lang": "en-IN"},
    {"id": "kalpit_en_edtech", "label": "Kalpit — English Tutor", "lang": "en-IN"},
    {"id": "shubh_en_narration", "label": "Shubh — English Narration", "lang": "en-IN"},
    {"id": "roopa_bn_conversational", "label": "Roopa — Bengali", "lang": "bn-IN"},
    {"id": "gokul_ta_narration", "label": "Gokul — Tamil", "lang": "ta-IN"},
    {"id": "kavitha_te_narration", "label": "Kavitha — Telugu", "lang": "te-IN"},
    {"id": "ritu_mr_narration", "label": "Ritu — Marathi", "lang": "mr-IN"},
    {"id": "pooja_gu_conversational", "label": "Pooja — Gujarati", "lang": "gu-IN"},
    {"id": "chaitra_kn_narration", "label": "Chaitra — Kannada", "lang": "kn-IN"},
    {"id": "harpreet_pa_narration", "label": "Harpreet — Punjabi", "lang": "pa-IN"},
]
VALID_SPEAKERS = {v["id"] for v in TTS_VOICES}

TRANSLATE_STYLES: Dict[str, Dict[str, Any]] = {
    "formal": {
        "label": "Formal (Textbook)",
        "model": TRANSLATE_MODEL,
        "mode": "formal",
        "chunk_chars": SARVAM_TRANSLATE_CHUNK_CHARS,
        "language_count": len(ALL_TRANSLATE_LANGUAGE_CODES),
    },
    "colloquial": {
        "label": "Spoken (Natural)",
        "model": MAYURA_MODEL,
        "mode": "modern-colloquial",
        "chunk_chars": MAYURA_CHUNK_CHARS,
        "language_count": len(MAYURA_LANGUAGE_CODES),
    },
    "code-mixed": {
        "label": "Code-Mixed (Hinglish)",
        "model": MAYURA_MODEL,
        "mode": "code-mixed",
        "chunk_chars": MAYURA_CHUNK_CHARS,
        "language_count": len(MAYURA_LANGUAGE_CODES),
    },
}


def _lang_entry(
    code: str,
    label: str,
    native_name: str,
    prompt_name: str,
    script: str,
    *,
    tts_code: Optional[str] = None,
) -> Dict[str, Any]:
    is_mayura = code in MAYURA_LANGUAGE_CODES
    return {
        "label": label,
        "native_name": native_name,
        "prompt_name": prompt_name,
        "script": script,
        "translate_code": code,
        "tts_code": tts_code or code,
        "mayura_supported": is_mayura,
        "tts_supported": is_mayura,
        "transliterate_supported": is_mayura,
        "stt_supported": True,
        "rtl": code in RTL_LANGUAGE_CODES,
        "models": [TRANSLATE_MODEL, MAYURA_MODEL] if is_mayura else [TRANSLATE_MODEL],
        "modes": ["formal", "modern-colloquial", "classic-colloquial", "code-mixed"] if is_mayura else ["formal"],
    }


# All 23 languages supported by Sarvam POST /translate (sarvam-translate:v1)
# plus the "hinglish" convenience alias routed to mayura:v1 (hi-IN, code-mixed).
SUPPORTED_LANGUAGES: Dict[str, Dict[str, Any]] = {
    "en-IN": _lang_entry("en-IN", "English", "English", "English (clear and student-friendly)", "Latn"),
    "hi-IN": _lang_entry("hi-IN", "Hindi (हिन्दी)", "हिन्दी", "Hindi (Devanagari script, clear and natural)", "Deva"),
    "hinglish": {
        "label": "Hinglish",
        "native_name": "Hinglish",
        "prompt_name": "Hinglish (casual Hindi mixed with English in Roman script)",
        "script": "Latn",
        "translate_code": "hi-IN",
        "tts_code": "en-IN",
        "mayura_supported": True,
        "tts_supported": True,
        "transliterate_supported": True,
        "stt_supported": True,
        "rtl": False,
        "is_alias": True,
        "models": [MAYURA_MODEL],
        "modes": ["code-mixed"],
    },
    "bn-IN": _lang_entry("bn-IN", "Bengali (বাংলা)", "বাংলা", "Bengali", "Beng"),
    "ta-IN": _lang_entry("ta-IN", "Tamil (தமிழ்)", "தமிழ்", "Tamil", "Taml"),
    "te-IN": _lang_entry("te-IN", "Telugu (తెలుగు)", "తెలుగు", "Telugu", "Telu"),
    "mr-IN": _lang_entry("mr-IN", "Marathi (मराठी)", "मराठी", "Marathi", "Deva"),
    "gu-IN": _lang_entry("gu-IN", "Gujarati (ગુજરાતી)", "ગુજરાતી", "Gujarati", "Gujr"),
    "kn-IN": _lang_entry("kn-IN", "Kannada (ಕನ್ನಡ)", "ಕನ್ನಡ", "Kannada", "Knda"),
    "ml-IN": _lang_entry("ml-IN", "Malayalam (മലയാളം)", "മലയാളം", "Malayalam", "Mlym"),
    "pa-IN": _lang_entry("pa-IN", "Punjabi (ਪੰਜਾਬੀ)", "ਪੰਜਾਬੀ", "Punjabi", "Guru"),
    "od-IN": _lang_entry("od-IN", "Odia (ଓଡ଼ିଆ)", "ଓଡ଼ିଆ", "Odia", "Orya"),
    # Additional 12 scheduled Indian languages supported by sarvam-translate:v1 (formal mode only)
    "as-IN": _lang_entry("as-IN", "Assamese (অসমীয়া)", "অসমীয়া", "Assamese", "Beng"),
    "brx-IN": _lang_entry("brx-IN", "Bodo (बड़ो)", "बड़ो", "Bodo", "Deva"),
    "doi-IN": _lang_entry("doi-IN", "Dogri (डोगरी)", "डोगरी", "Dogri", "Deva"),
    "kok-IN": _lang_entry("kok-IN", "Konkani (कोंकणी)", "कोंकणी", "Konkani", "Deva"),
    "ks-IN": _lang_entry("ks-IN", "Kashmiri (كٲشُر)", "كٲشُر", "Kashmiri", "Arab"),
    "mai-IN": _lang_entry("mai-IN", "Maithili (मैथिली)", "मैथिली", "Maithili", "Deva"),
    "mni-IN": _lang_entry("mni-IN", "Manipuri (ꯃꯩꯇꯩꯂꯣꯟ)", "ꯃꯩꯇꯩꯂꯣꯟ", "Manipuri (Meiteilon)", "Mtei"),
    "ne-IN": _lang_entry("ne-IN", "Nepali (नेपाली)", "नेपाली", "Nepali", "Deva"),
    "sa-IN": _lang_entry("sa-IN", "Sanskrit (संस्कृतम्)", "संस्कृतम्", "Sanskrit", "Deva"),
    "sat-IN": _lang_entry("sat-IN", "Santali (ᱥᱟᱱᱛᱟᱲᱤ)", "ᱥᱟᱱᱛᱟᱲᱤ", "Santali (Ol Chiki)", "Olck"),
    "sd-IN": _lang_entry("sd-IN", "Sindhi (سنڌي)", "سنڌي", "Sindhi", "Arab"),
    "ur-IN": _lang_entry("ur-IN", "Urdu (اردو)", "اردو", "Urdu", "Arab"),
}


def get_translation_capabilities() -> Dict[str, Any]:
    """Return authoritative translation language and model metadata for the frontend."""
    langs: List[Dict[str, Any]] = []
    for code, meta in SUPPORTED_LANGUAGES.items():
        langs.append({
            "code": code,
            "bcp47": meta["translate_code"],
            "label": meta["label"],
            "native_name": meta.get("native_name", meta["label"]),
            "script": meta.get("script", ""),
            "rtl": bool(meta.get("rtl", False)),
            "is_alias": bool(meta.get("is_alias", False)),
            "models": list(meta.get("models", [TRANSLATE_MODEL])),
            "modes": list(meta.get("modes", ["formal"])),
            "mayura_supported": bool(meta.get("mayura_supported", False)),
            "tts_supported": bool(meta.get("tts_supported", False)),
            "transliterate_supported": bool(meta.get("transliterate_supported", False)),
            "stt_supported": bool(meta.get("stt_supported", True)),
        })
    return {
        "default_model": TRANSLATE_MODEL,
        "default_target": "hi-IN",
        "language_count": len(ALL_TRANSLATE_LANGUAGE_CODES),
        "languages": langs,
        "models": list(MODEL_CAPABILITIES.values()),
        "styles": [
            {
                "id": k,
                "label": v["label"],
                "model": v["model"],
                "mode": v["mode"],
                "chunk_chars": v["chunk_chars"],
                "language_count": v["language_count"],
            }
            for k, v in TRANSLATE_STYLES.items()
        ],
        "numerals_formats": [
            {"id": "international", "label": "International (0-9)"},
            {"id": "native", "label": "Native Script Numerals"},
        ],
        "output_scripts": [
            {"id": "", "label": "Default"},
            {"id": "roman", "label": "Romanized (Mayura only)"},
            {"id": "fully-native", "label": "Fully Native (Mayura only)"},
            {"id": "spoken-form-in-native", "label": "Spoken Native (Mayura only)"},
        ],
        "document_translation_note": (
            "Odia uses 'od-IN' for POST /translate, TTS, STT, and Transliterate; "
            "Sarvam Document Translation jobs use 'or-IN'."
        ),
    }


class QuizQuestion(BaseModel):
    question: str = Field(min_length=4)
    options: List[str] = Field(min_length=4, max_length=4)
    answer_index: int = Field(ge=0, le=3)
    explanation: str = Field(min_length=2)

    @field_validator("options")
    @classmethod
    def check_options_nonempty(cls, value: List[str]) -> List[str]:
        cleaned = [opt.strip() for opt in value]
        if any(not opt for opt in cleaned):
            raise ValueError("Quiz options must not be empty.")
        return cleaned


class QuizPayload(BaseModel):
    title: str
    questions: List[QuizQuestion] = Field(min_length=1, max_length=12)


class EditProposalPayload(BaseModel):
    summary: str = Field(min_length=4)
    rationale: str = Field(min_length=4)
    proposed_content: str = Field(min_length=4)


class SpokenGradePayload(BaseModel):
    score: int = Field(ge=0, le=100)
    verdict: str = Field(min_length=2)
    strengths: List[str] = Field(default_factory=list)
    missed_points: List[str] = Field(default_factory=list)
    improved_answer: str = Field(min_length=2)


def extract_json_object(raw_text: str) -> Dict[str, Any]:
    text = (raw_text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text).strip()
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        start = text.find("{")
        end = text.rfind("}")
        if start == -1 or end <= start:
            raise ValueError("Model response did not contain valid JSON.")
        parsed = json.loads(text[start : end + 1])
    if not isinstance(parsed, dict):
        raise ValueError("Expected a JSON object from the model.")
    return parsed


def _truncate_for_prompt(text: str, limit: int = MAX_CHAPTER_CHARS) -> str:
    content = text.strip()
    if len(content) <= limit:
        return content
    return content[:limit] + "\n\n[Truncated for context window]"


def chunk_text(text: str, limit: int = MAX_TTS_CHARS, *, strip_markdown: bool = False) -> List[str]:
    source = str(text or "")
    if strip_markdown:
        source = re.sub(r"[#*_`>]+", " ", source)
        source = re.sub(r"\|", " ", source)
        source = re.sub(r"-{3,}", " ", source)
        source = re.sub(r"\s+", " ", source).strip()
    else:
        source = source.strip()
    if not source:
        return []
    if len(source) <= limit:
        return [source]

    units = source.split("\n\n") if not strip_markdown else re.split(r"(?<=[.!?।])\s+", source)
    chunks: List[str] = []
    current = ""
    sep = "\n\n" if not strip_markdown else " "

    for unit in units:
        part = unit.strip()
        if not part:
            continue
        if len(part) > limit:
            if current:
                chunks.append(current)
                current = ""
            pos = 0
            while pos < len(part):
                window = part[pos: pos + limit]
                if pos + limit < len(part):
                    cut = max(window.rfind(". "), window.rfind("। "), window.rfind("\n"), window.rfind(" "))
                    if cut > limit // 2:
                        window = window[: cut + 1]
                chunks.append(window.strip())
                pos += max(1, len(window))
            continue
        candidate = f"{current}{sep}{part}" if current else part
        if len(candidate) <= limit:
            current = candidate
        else:
            if current:
                chunks.append(current)
            current = part
    if current:
        chunks.append(current)
    return chunks


def truncate_for_tts(text: str, limit: int = MAX_TTS_CHARS) -> str:
    chunks = chunk_text(text, limit=limit, strip_markdown=True)
    return chunks[0] if chunks else ""


_BYOK_API_KEY: ContextVar[Optional[str]] = ContextVar("recall_byok_api_key", default=None)
_BYOK_STRICT: ContextVar[bool] = ContextVar("recall_byok_strict", default=False)


class MissingApiKeyError(ValueError):
    pass


@contextmanager
def use_api_key(api_key: Optional[str], *, strict: bool = True) -> Iterator[None]:
    tok_key = _BYOK_API_KEY.set((api_key or "").strip() or None)
    tok_strict = _BYOK_STRICT.set(strict)
    try:
        yield
    finally:
        _BYOK_API_KEY.reset(tok_key)
        _BYOK_STRICT.reset(tok_strict)


def _make_client() -> SarvamAI:
    override = _BYOK_API_KEY.get()
    if _BYOK_STRICT.get():
        if not override:
            raise MissingApiKeyError("No Sarvam API key saved for your account. Add your key in Settings.")
        return SarvamAI(api_subscription_key=override)
    return SarvamAI(api_subscription_key=override or get_api_key())


def verify_api_key(api_key: str) -> Dict[str, Any]:
    clean = (api_key or "").strip()
    if not clean:
        raise MissingApiKeyError("API key cannot be empty.")
    client = SarvamAI(api_subscription_key=clean)
    resp = client.text.identify_language(input="hello world")
    return {"ok": True, "language_code": getattr(resp, "language_code", "en-IN")}


def _chat(
    system_prompt: str,
    user_prompt: str,
    *,
    model: str | None = None,
    json_mode: bool = False,
    temperature: float = 0.4,
    max_tokens: int = 2048,
    reasoning_effort: str = "low",
) -> str:
    chosen_model = resolve_chat_model(model)
    client = _make_client()
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]
    use_v2 = chosen_model not in (MODEL_NAME, CONVERSATIONS_MODEL)
    kwargs: Dict[str, Any] = {
        "model": chosen_model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if not use_v2 and chosen_model == MODEL_NAME:
        kwargs["reasoning_effort"] = reasoning_effort
    if json_mode:
        kwargs["response_format"] = {"type": "json_object"}
    response = client.chat.completions_v2(**kwargs) if use_v2 else client.chat.completions(**kwargs)
    choice = response.choices[0]
    if not choice.message.content and choice.finish_reason == "length" and not use_v2:
        fallback_kwargs = {
            "model": CONVERSATIONS_MODEL,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": min(max_tokens, 4096),
        }
        if json_mode:
            fallback_kwargs["response_format"] = {"type": "json_object"}
        choice = client.chat.completions(**fallback_kwargs).choices[0]
    if not choice.message.content:
        if choice.finish_reason == "length":
            raise RuntimeError("Sarvam AI used all output tokens before replying. Try a shorter chapter.")
        raise RuntimeError("Sarvam AI returned an empty response.")
    return choice.message.content


def generate_quiz(
    title: str,
    content: str,
    num_questions: int = 5,
    language: str = "en-IN",
    *,
    model: str | None = None,
    use_cache: bool = True,
    force_refresh: bool = False,
) -> Dict[str, Any]:
    count = max(1, min(int(num_questions), 10))
    chosen_model = resolve_chat_model(model)
    lang = SUPPORTED_LANGUAGES.get(language, SUPPORTED_LANGUAGES["en-IN"])
    cache_key = ai_cache.make_cache_key(
        "quiz",
        chosen_model,
        ai_cache.sha256_text(content),
        {"title": title, "num_questions": count, "language": language},
    )
    if use_cache and not force_refresh:
        cached = ai_cache.get_json(cache_key)
        if cached:
            return {**cached, "model": chosen_model, "cached": True, "cache_key": cache_key[:12]}
    system_prompt = (
        "You are Recall, an accurate study quiz generator. "
        "Create multiple-choice questions strictly grounded in the provided chapter text. "
        "Do not invent facts not supported by the text. "
        "Return ONLY valid JSON matching this schema:\n"
        '{"title": "string", "questions": [{"question": "string", "options": ["A", "B", "C", "D"], "answer_index": 0, "explanation": "string"}]}'
    )
    user_prompt = (
        f"Language: {lang['prompt_name']}\n"
        f"Number of questions: {count}\n"
        f"Chapter title: {title}\n\n"
        f"Chapter content:\n{_truncate_for_prompt(content)}"
    )
    for attempt in range(2):
        raw = _chat(system_prompt, user_prompt, model=chosen_model, json_mode=True, temperature=0.3 if attempt == 0 else 0.1, max_tokens=5000, reasoning_effort="low")
        try:
            payload = QuizPayload.model_validate(extract_json_object(raw))
            result = {**payload.model_dump(), "model": chosen_model}
            if use_cache:
                ai_cache.set_json(cache_key, "quiz", chosen_model, result, ttl_sec=7 * 24 * 3600)
            return {**result, "cached": False, "cache_key": cache_key[:12]}
        except Exception:
            if attempt == 1:
                raise


def propose_chapter_edit(title: str, content: str, instruction: str, *, model: str | None = None) -> Dict[str, Any]:
    chosen_model = resolve_chat_model(model)
    clean_instruction = instruction.strip() or "Improve clarity, fix structure with clean Markdown headings, and add one concise memory takeaway at the end without removing core facts."
    system_prompt = (
        "You are Recall, a careful study-notes editor working in pull-request mode. "
        "Your suggested edit will NEVER be applied automatically; the student will review the diff first. "
        "Preserve all accurate facts from the original chapter and avoid inventing citations. "
        "Return ONLY valid JSON matching this schema:\n"
        '{"summary": "short PR title under 80 chars", "rationale": "why these changes help the learner", "proposed_content": "full updated Markdown chapter"}'
    )
    user_prompt = (
        f"Instruction: {clean_instruction}\n"
        f"Chapter title: {title}\n\n"
        f"Original chapter:\n{_truncate_for_prompt(content)}"
    )
    raw = _chat(system_prompt, user_prompt, model=chosen_model, json_mode=True, temperature=0.35, max_tokens=6500, reasoning_effort="low")
    payload = EditProposalPayload.model_validate(extract_json_object(raw))
    proposed = payload.proposed_content.strip()
    diff = compute_line_diff(content, proposed)
    return {
        "summary": payload.summary.strip(),
        "rationale": payload.rationale.strip(),
        "original_content": content,
        "proposed_content": proposed,
        "base_sha256": hashlib.sha256(content.encode("utf-8")).hexdigest(),
        "diff": diff,
        "model": chosen_model,
    }


def explain_chapter(title: str, content: str, language: str = "en-IN", focus: str = "", *, model: str | None = None, force_refresh: bool = False) -> Dict[str, Any]:
    chosen_model = resolve_chat_model(model)
    lang = SUPPORTED_LANGUAGES.get(language, SUPPORTED_LANGUAGES["en-IN"])
    clean_focus = focus.strip()
    cache_key = ai_cache.make_cache_key(
        "explain",
        chosen_model,
        ai_cache.sha256_text(content),
        {"title": title, "language": language, "focus": clean_focus},
    )
    if not force_refresh:
        cached = ai_cache.get_json(cache_key)
        if cached:
            return {**cached, "cached": True, "cache_key": cache_key[:12]}
    focus_clause = f"\nLearner focus question: {clean_focus}" if clean_focus else ""
    system_prompt = (
        "You are Recall, a patient tutor explaining study notes clearly in the learner's chosen language. "
        "Structure your response with: 1) Simple overview, 2) Key ideas as concise bullets, "
        "3) One relatable analogy or example, 4) One quick recall prompt for self-testing. "
        "Stay faithful to the provided chapter."
    )
    user_prompt = (
        f"Target language: {lang['prompt_name']}\n"
        f"Chapter title: {title}{focus_clause}\n\n"
        f"Chapter content:\n{_truncate_for_prompt(content)}"
    )
    explanation = _chat(system_prompt, user_prompt, model=chosen_model, json_mode=False, temperature=0.5, max_tokens=4500, reasoning_effort="low")
    result = {
        "language": language,
        "language_label": lang["label"],
        "explanation": explanation.strip(),
        "model": chosen_model,
    }
    ai_cache.set_json(cache_key, "explain", chosen_model, result, ttl_sec=14 * 24 * 3600)
    return {**result, "cached": False, "cache_key": cache_key[:12]}


TTS_CODEC_MIME: Dict[str, str] = {
    "mp3": "audio/mpeg",
    "opus": "audio/ogg",
    "aac": "audio/aac",
    "wav": "audio/wav",
    "flac": "audio/flac",
}


def synthesize_speech(
    text: str,
    language: str = "en-IN",
    speaker: str | None = None,
    pace: float = 1.0,
    *,
    dict_id: str | None = None,
    codec: str = "mp3",
    force_refresh: bool = False,
) -> Dict[str, Any]:
    lang = SUPPORTED_LANGUAGES.get(language, SUPPORTED_LANGUAGES["en-IN"])
    if not lang.get("tts_supported", True):
        raise ValueError(
            f"{lang['label']} is not yet supported by Sarvam Bulbul TTS (supports 11 languages). "
            "Switch study language to English, Hindi, or another TTS-supported language to read aloud."
        )
    spoken_text = truncate_for_tts(text)
    if not spoken_text:
        raise ValueError("No text available to read aloud.")
    safe_pace = max(0.5, min(float(pace or 1.0), 2.0))
    safe_speaker = speaker if speaker in VALID_SPEAKERS else "default"
    clean_dict_id = (dict_id or "").strip() or None
    safe_codec = str(codec or "mp3").strip().lower()
    if safe_codec not in TTS_CODEC_MIME:
        safe_codec = "mp3"
    cache_key = ai_cache.make_cache_key(
        "tts",
        TTS_MODEL,
        ai_cache.sha256_text(spoken_text),
        {"language_code": lang["tts_code"], "speaker": safe_speaker, "pace": round(safe_pace, 2), "dict_id": clean_dict_id or "", "codec": safe_codec},
    )
    if not force_refresh:
        cached = ai_cache.get_tts(cache_key)
        if cached:
            return {**cached, "cached": True, "cache_key": cache_key[:12]}
    kwargs: Dict[str, Any] = {
        "text": spoken_text,
        "language_code": lang["tts_code"],
        "model": TTS_MODEL,
        "output_audio_codec": safe_codec,
        "pace": safe_pace,
        "enable_preprocessing": True,
    }
    if speaker and speaker in VALID_SPEAKERS:
        kwargs["speaker"] = speaker
    if clean_dict_id:
        kwargs["dict_id"] = clean_dict_id
    client = _make_client()
    response = client.text_to_speech.convert(**kwargs)
    if not response.audios:
        raise RuntimeError("Sarvam TTS returned no audio.")
    result = {
        "audio_base64": response.audios[0],
        "mime_type": TTS_CODEC_MIME[safe_codec],
        "codec": safe_codec,
        "language_code": lang["tts_code"],
        "speaker": safe_speaker,
        "pace": safe_pace,
        "dict_id": clean_dict_id,
        "truncated": len(re.sub(r"\s+", " ", text.strip())) > len(spoken_text),
    }
    ai_cache.set_tts(cache_key, TTS_MODEL, result, ttl_sec=30 * 24 * 3600)
    return {**result, "cached": False, "cache_key": cache_key[:12]}


def _resolve_indian_code(language: str, *, strict: bool = False) -> str:
    clean = (language or "").strip()
    if clean in SUPPORTED_LANGUAGES:
        return SUPPORTED_LANGUAGES[clean]["translate_code"]
    if clean in ALL_TRANSLATE_LANGUAGE_CODES:
        return clean
    if strict:
        raise ValueError(f"Unsupported language code: {clean!r}.")
    return "en-IN"


def _resolve_translate_config(
    source_code: str,
    target_language: str,
    style: str,
    requested_model: Optional[str] = None,
    output_script: Optional[str] = None,
    numerals_format: Optional[str] = None,
) -> Dict[str, Any]:
    notes: List[str] = []
    if target_language == "hinglish":
        target_code = "hi-IN"
        style_key = "code-mixed"
    else:
        target_code = _resolve_indian_code(target_language, strict=True)
        style_key = style if style in TRANSLATE_STYLES else "formal"

    cfg = TRANSLATE_STYLES[style_key]
    model_used = cfg["model"]
    mode_used = cfg["mode"]

    req_model = (requested_model or "").strip()
    if req_model in (TRANSLATE_MODEL, MAYURA_MODEL):
        model_used = req_model
        if model_used == TRANSLATE_MODEL and mode_used != "formal":
            mode_used = "formal"
            notes.append("sarvam-translate:v1 supports formal mode only; switched mode to formal.")

    # Auto-route to sarvam-translate:v1 if either endpoint is outside mayura:v1's 11 languages.
    src_outside_mayura = source_code != "auto" and source_code not in MAYURA_LANGUAGE_CODES
    tgt_outside_mayura = target_code not in MAYURA_LANGUAGE_CODES
    if model_used == MAYURA_MODEL and (src_outside_mayura or tgt_outside_mayura):
        bad_code = target_code if tgt_outside_mayura else source_code
        bad_label = SUPPORTED_LANGUAGES.get(bad_code, {}).get("label", bad_code)
        model_used = TRANSLATE_MODEL
        mode_used = "formal"
        style_key = "formal"
        notes.append(
            f"Switched to {TRANSLATE_MODEL} (formal) because {bad_label} is outside {MAYURA_MODEL}'s 11 languages."
        )

    clean_numerals = (numerals_format or "international").strip().lower()
    if clean_numerals not in VALID_NUMERALS_FORMATS:
        clean_numerals = "international"

    clean_script: Optional[str] = (output_script or "").strip().lower() or None
    if clean_script and clean_script not in VALID_OUTPUT_SCRIPTS:
        clean_script = None
    if clean_script and model_used != MAYURA_MODEL:
        notes.append(f"output_script '{clean_script}' is ignored by {TRANSLATE_MODEL} (supported only on {MAYURA_MODEL}).")
        clean_script = None

    chunk_chars = SARVAM_TRANSLATE_CHUNK_CHARS if model_used == TRANSLATE_MODEL else MAYURA_CHUNK_CHARS
    return {
        "target_code": target_code,
        "style_key": style_key,
        "style_label": TRANSLATE_STYLES[style_key]["label"],
        "model": model_used,
        "mode": mode_used,
        "chunk_chars": chunk_chars,
        "numerals_format": clean_numerals,
        "output_script": clean_script,
        "model_note": " ".join(notes),
    }


def _detect_source_code_for_translate(content: str, *, force_refresh: bool = False) -> str:
    sample = extract_lid_sample(content, limit=600)
    if not sample:
        return "en-IN"
    detected = identify_text_language(sample, force_refresh=force_refresh)
    detected_code = str(detected.get("language_code") or "en-IN").strip()
    if detected_code in ALL_TRANSLATE_LANGUAGE_CODES:
        return detected_code
    return "en-IN"


def _call_translate_api(
    client: Any,
    text: str,
    *,
    source_code: str,
    target_code: str,
    model_used: str,
    mode_used: str,
    numerals_format: str,
    output_script: Optional[str],
) -> tuple[str, str]:
    kwargs: Dict[str, Any] = {
        "input": text,
        "source_language_code": source_code,
        "target_language_code": target_code,
        "model": model_used,
        "mode": mode_used,
        "numerals_format": numerals_format,
    }
    # Never send output_script to sarvam-translate:v1 (unsupported / silently ignored).
    if output_script and model_used == MAYURA_MODEL:
        kwargs["output_script"] = output_script

    response = call_with_retry(lambda: client.text.translate(**kwargs))
    translated = getattr(response, "translated_text", "") or ""
    actual_source = getattr(response, "source_language_code", None) or source_code
    return translated, actual_source


def _translate_single_chunk(
    tpl_segments: Sequence[Any],
    chunk_seg_ids: Sequence[int],
    *,
    client: Any,
    source_code: str,
    cfg: Dict[str, Any],
    preserve_markdown: bool,
    force_refresh: bool,
) -> tuple[Dict[int, str], bool, str]:
    """Translate one planned chunk with per-chunk caching; returns (seg_map, cached, actual_source)."""
    items = [tpl_segments[sid].masked_text for sid in chunk_seg_ids]
    chunk_hash = ai_cache.sha256_text("\n\x1f".join(items))
    cache_key = ai_cache.make_cache_key(
        "translate-chunk-v2",
        cfg["model"],
        chunk_hash,
        {
            "src": source_code,
            "tgt": cfg["target_code"],
            "mode": cfg["mode"],
            "numerals": cfg["numerals_format"],
            "script": cfg["output_script"] or "",
            "md": bool(preserve_markdown),
        },
    )
    if not force_refresh:
        cached = ai_cache.get_json(cache_key)
        if cached and isinstance(cached.get("segments"), list) and len(cached["segments"]) == len(chunk_seg_ids):
            seg_map = {sid: str(txt) for sid, txt in zip(chunk_seg_ids, cached["segments"])}
            return seg_map, True, str(cached.get("source_language_code") or source_code)

    actual_source = source_code

    def _call(batch_text: str) -> str:
        nonlocal actual_source
        out, src_ret = _call_translate_api(
            client,
            batch_text,
            source_code=source_code,
            target_code=cfg["target_code"],
            model_used=cfg["model"],
            mode_used=cfg["mode"],
            numerals_format=cfg["numerals_format"],
            output_script=cfg["output_script"],
        )
        if src_ret:
            actual_source = src_ret
        return out

    translated_items = translate_masked_batch(items, _call, cfg["chunk_chars"])
    ai_cache.set_json(
        cache_key,
        "translate-chunk-v2",
        cfg["model"],
        {"segments": translated_items, "source_language_code": actual_source},
        ttl_sec=30 * 24 * 3600,
    )
    seg_map = {sid: txt for sid, txt in zip(chunk_seg_ids, translated_items)}
    return seg_map, False, actual_source


def translate_chapter(
    title: str,
    content: str,
    target_language: str = "hi-IN",
    source_language: str = "auto",
    style: str = "formal",
    *,
    model: Optional[str] = None,
    numerals_format: Optional[str] = None,
    output_script: Optional[str] = None,
    preserve_markdown: bool = True,
    plan_only: bool = False,
    chunk_index: Optional[int] = None,
    force_refresh: bool = False,
) -> Dict[str, Any]:
    raw_content = str(content or "")
    raw = raw_content.strip()
    if not raw:
        raise ValueError("Content is required for translation.")

    clean_src = (source_language or "auto").strip()
    if clean_src == "hinglish":
        explicit_src = "auto"
    elif clean_src in ("", "auto"):
        explicit_src = "auto"
    else:
        explicit_src = _resolve_indian_code(clean_src, strict=True)

    # Pre-resolve config using explicit_src (may upgrade again if auto-detect finds non-Mayura language).
    cfg = _resolve_translate_config(
        explicit_src,
        target_language,
        style,
        requested_model=model,
        output_script=output_script,
        numerals_format=numerals_format,
    )
    target_code = cfg["target_code"]
    target_meta = SUPPORTED_LANGUAGES.get(target_language, SUPPORTED_LANGUAGES.get(target_code, SUPPORTED_LANGUAGES["hi-IN"]))
    target_label = target_meta["label"]
    base_sha256 = hashlib.sha256(raw_content.encode("utf-8")).hexdigest()

    # Build Markdown template & chunk plan (always deterministic without calling Sarvam).
    # For plan_only when source is "auto" and target is in Mayura with non-formal style,
    # MAYURA_CHUNK_CHARS (880) is strictly <= SARVAM_TRANSLATE_CHUNK_CHARS (1750), so
    # chunking stays safe even if auto-detect resolves to a sarvam-translate-only language.
    if preserve_markdown:
        tpl = parse_markdown_template(raw_content)
        chunks = plan_translation_chunks(tpl.segments, cfg["chunk_chars"])
    else:
        from translation_utils import ProtectedSegment, MarkdownTemplate
        plain_parts = chunk_text(raw, limit=cfg["chunk_chars"], strip_markdown=False)
        segs = [ProtectedSegment(seg_id=i, raw_text=p, masked_text=p) for i, p in enumerate(plain_parts)]
        tpl_parts: List[tuple[str, Any]] = []
        for i in range(len(segs)):
            if i > 0:
                tpl_parts.append(("literal", "\n\n"))
            tpl_parts.append(("seg", i))
        tpl = MarkdownTemplate(parts=tpl_parts, segments=segs, stats={"segments": len(segs)})
        chunks = plan_translation_chunks(tpl.segments, cfg["chunk_chars"])

    if plan_only:
        return {
            "plan_only": True,
            "total_chunks": len(chunks),
            "chunk_chars": cfg["chunk_chars"],
            "model": cfg["model"],
            "mode": cfg["mode"],
            "model_note": cfg["model_note"],
            "style": cfg["style_key"],
            "style_label": cfg["style_label"],
            "target_language": target_language,
            "target_language_code": target_code,
            "language_label": target_label,
            "rtl": bool(target_meta.get("rtl", False)),
            "numerals_format": cfg["numerals_format"],
            "output_script": cfg["output_script"],
            "protected_stats": tpl.stats,
            "base_sha256": base_sha256,
        }

    # Check document-level cache for full-document requests only.
    full_cache_key = ""
    if chunk_index is None:
        full_cache_key = ai_cache.make_cache_key(
            "translate-v2",
            cfg["model"],
            base_sha256,
            {
                "target_language": target_language,
                "source_language": explicit_src,
                "style": cfg["style_key"],
                "mode": cfg["mode"],
                "numerals": cfg["numerals_format"],
                "script": cfg["output_script"] or "",
                "md": bool(preserve_markdown),
            },
        )
        if not force_refresh:
            cached_full = ai_cache.get_json(full_cache_key)
            if cached_full:
                return {**cached_full, "cached": True, "cache_key": full_cache_key[:12]}

    # Resolve source language (clean LID sample for auto-detect so code/math don't confuse LID).
    if explicit_src == "auto":
        source_code = _detect_source_code_for_translate(raw_content, force_refresh=force_refresh)
    else:
        source_code = explicit_src

    # Allow Hinglish (hi-IN code-mixed Roman) translation from Hindi Devanagari if style is code-mixed.
    if source_code == target_code and not (target_language == "hinglish" and cfg["output_script"] == "roman"):
        raise ValueError("Source and target language are the same. Pick a different target language.")

    # Re-resolve config now that source_code is known (e.g. auto-detected Urdu/Assamese!).
    # Note: keep existing chunk boundaries if chunk_index is set so client index stays stable.
    effective_cfg = _resolve_translate_config(
        source_code,
        target_language,
        style,
        requested_model=model,
        output_script=output_script,
        numerals_format=numerals_format,
    )
    if chunk_index is not None:
        effective_cfg["chunk_chars"] = min(effective_cfg["chunk_chars"], cfg["chunk_chars"])

    # Edge case: document contained only code fences, math, numbers, or page markers.
    if not chunks:
        if chunk_index is not None:
            return {
                "chunk_index": 0,
                "total_chunks": 0,
                "segments": [],
                "segment_ids": [],
                "cached": True,
                "source_language_code": source_code,
                "target_language_code": effective_cfg["target_code"],
                "language_label": target_label,
                "model": effective_cfg["model"],
                "model_note": effective_cfg["model_note"],
                "style": effective_cfg["style_key"],
                "style_label": effective_cfg["style_label"],
                "rtl": bool(target_meta.get("rtl", False)),
            }
        diff = compute_line_diff(raw_content, raw_content)
        return {
            "summary": f"Translate '{title[:36]}' → {target_label} ({effective_cfg['style_label']})",
            "rationale": "Content contains only code, formulas, numbers, or structural markers preserved verbatim.",
            "source_language_code": source_code,
            "target_language_code": effective_cfg["target_code"],
            "language_label": target_label,
            "style": effective_cfg["style_key"],
            "style_label": effective_cfg["style_label"],
            "model": effective_cfg["model"],
            "model_note": effective_cfg["model_note"],
            "rtl": bool(target_meta.get("rtl", False)),
            "numerals_format": effective_cfg["numerals_format"],
            "output_script": effective_cfg["output_script"],
            "original_content": raw_content,
            "proposed_content": raw_content,
            "base_sha256": base_sha256,
            "truncated": False,
            "chunks_translated": 0,
            "total_chunks": 0,
            "protected_stats": tpl.stats,
            "missing_placeholders": 0,
            "cached": False,
            "diff": diff,
        }

    client = _make_client()

    # Incremental single-chunk translation mode (for live progress, cancel & retry in UI).
    if chunk_index is not None:
        idx = int(chunk_index)
        if idx < 0 or idx >= len(chunks):
            raise ValueError(f"chunk_index {idx} is out of range (0..{len(chunks) - 1}).")
        chunk = chunks[idx]
        seg_map, hit, actual_source = _translate_single_chunk(
            tpl.segments,
            chunk.segment_ids,
            client=client,
            source_code=source_code,
            cfg=effective_cfg,
            preserve_markdown=preserve_markdown,
            force_refresh=force_refresh,
        )
        return {
            "chunk_index": idx,
            "total_chunks": len(chunks),
            "segment_ids": list(chunk.segment_ids),
            "segments": [seg_map[sid] for sid in chunk.segment_ids],
            "cached": hit,
            "source_language_code": actual_source,
            "target_language_code": effective_cfg["target_code"],
            "language_label": target_label,
            "model": effective_cfg["model"],
            "model_note": effective_cfg["model_note"],
            "style": effective_cfg["style_key"],
            "style_label": effective_cfg["style_label"],
            "rtl": bool(target_meta.get("rtl", False)),
            "protected_stats": tpl.stats,
        }

    # Full-document translation with safe chunk cap & chunk-level caching.
    total_chunks = len(chunks)
    truncated = total_chunks > MAX_TRANSLATE_CHUNKS
    active_chunks = chunks[:MAX_TRANSLATE_CHUNKS]

    translated_by_id: Dict[int, str] = {}
    actual_source = source_code
    cache_hits = 0
    for ch_plan in active_chunks:
        seg_map, hit, src_ret = _translate_single_chunk(
            tpl.segments,
            ch_plan.segment_ids,
            client=client,
            source_code=source_code,
            cfg=effective_cfg,
            preserve_markdown=preserve_markdown,
            force_refresh=force_refresh,
        )
        if hit:
            cache_hits += 1
        if src_ret:
            actual_source = src_ret
        translated_by_id.update(seg_map)

    if preserve_markdown:
        translated, missing_tokens = assemble_markdown_template(tpl, translated_by_id)
    else:
        translated = "\n\n".join(translated_by_id.get(i, tpl.segments[i].raw_text) for i in range(len(tpl.segments)))
        missing_tokens = 0
    translated = translated.strip()
    if not translated:
        raise RuntimeError("Sarvam Translate returned an empty translation.")
    if truncated:
        translated += f"\n\n[Translated first {MAX_TRANSLATE_CHUNKS} of {total_chunks} sections — use chunked Translate Studio for the full document.]"

    diff = compute_line_diff(raw_content, translated)
    all_chunks_cached = cache_hits == len(active_chunks) and len(active_chunks) > 0
    rationale = f"Translated via {effective_cfg['model']} ({effective_cfg['mode']}) into {target_label}."
    if effective_cfg["model_note"]:
        rationale += f" {effective_cfg['model_note']}"
    result = {
        "summary": f"Translate '{title[:36]}' → {target_label} ({effective_cfg['style_label']})",
        "rationale": rationale,
        "source_language_code": actual_source,
        "target_language_code": effective_cfg["target_code"],
        "language_label": target_label,
        "style": effective_cfg["style_key"],
        "style_label": effective_cfg["style_label"],
        "model": effective_cfg["model"],
        "mode": effective_cfg["mode"],
        "model_note": effective_cfg["model_note"],
        "rtl": bool(target_meta.get("rtl", False)),
        "numerals_format": effective_cfg["numerals_format"],
        "output_script": effective_cfg["output_script"],
        "original_content": raw_content,
        "proposed_content": translated,
        "base_sha256": base_sha256,
        "truncated": truncated,
        "chunks_translated": len(active_chunks),
        "total_chunks": total_chunks,
        "protected_stats": tpl.stats,
        "missing_placeholders": missing_tokens,
        "chunk_cache_hits": cache_hits,
        "diff": diff,
    }
    if full_cache_key:
        ai_cache.set_json(full_cache_key, "translate-v2", effective_cfg["model"], result, ttl_sec=30 * 24 * 3600)
    return {**result, "cached": all_chunks_cached, "cache_key": full_cache_key[:12] if full_cache_key else ""}


def assemble_translated_document(
    title: str,
    content: str,
    translated_segments: Dict[str, str],
    *,
    target_language: str = "hi-IN",
    source_language_code: str = "en-IN",
    style: str = "formal",
    model: Optional[str] = None,
    numerals_format: Optional[str] = None,
    output_script: Optional[str] = None,
    preserve_markdown: bool = True,
) -> Dict[str, Any]:
    """Assemble final translated Markdown from client-collected chunk segments (0 API calls)."""
    raw_content = str(content or "")
    cfg = _resolve_translate_config(
        source_language_code if source_language_code in ALL_TRANSLATE_LANGUAGE_CODES else "en-IN",
        target_language,
        style,
        requested_model=model,
        output_script=output_script,
        numerals_format=numerals_format,
    )
    target_meta = SUPPORTED_LANGUAGES.get(
        target_language, SUPPORTED_LANGUAGES.get(cfg["target_code"], SUPPORTED_LANGUAGES["hi-IN"])
    )
    target_label = target_meta["label"]
    seg_map: Dict[int, str] = {}
    for k, v in (translated_segments or {}).items():
        try:
            seg_map[int(k)] = str(v)
        except (TypeError, ValueError):
            continue
    if preserve_markdown:
        tpl = parse_markdown_template(raw_content)
        translated, missing_tokens = assemble_markdown_template(tpl, seg_map)
        stats = tpl.stats
    else:
        plain_parts = chunk_text(raw_content.strip(), limit=cfg["chunk_chars"], strip_markdown=False)
        translated = "\n\n".join(seg_map.get(i, p) for i, p in enumerate(plain_parts))
        missing_tokens = 0
        stats = {"segments": len(plain_parts)}
    translated = translated.strip()
    diff = compute_line_diff(raw_content, translated)
    return {
        "summary": f"Translate '{title[:36]}' → {target_label} ({cfg['style_label']})",
        "rationale": f"Translated via {cfg['model']} ({cfg['mode']}) into {target_label}.",
        "source_language_code": source_language_code,
        "target_language_code": cfg["target_code"],
        "language_label": target_label,
        "style": cfg["style_key"],
        "style_label": cfg["style_label"],
        "model": cfg["model"],
        "mode": cfg["mode"],
        "model_note": cfg["model_note"],
        "rtl": bool(target_meta.get("rtl", False)),
        "numerals_format": cfg["numerals_format"],
        "output_script": cfg["output_script"],
        "original_content": raw_content,
        "proposed_content": translated,
        "base_sha256": hashlib.sha256(raw_content.encode("utf-8")).hexdigest(),
        "truncated": False,
        "protected_stats": stats,
        "missing_placeholders": missing_tokens,
        "diff": diff,
    }


def grade_spoken_answer(
    chapter_title: str,
    chapter_content: str,
    question: str,
    spoken_answer: str,
    language: str = "en-IN",
    *,
    model: str | None = None,
) -> Dict[str, Any]:
    clean_answer = (spoken_answer or "").strip()
    if not clean_answer:
        raise ValueError("Spoken or typed answer is required.")
    chosen_model = resolve_chat_model(model)
    clean_question = (question or "").strip() or f"Explain the key concepts of '{chapter_title}' in your own words."
    lang = SUPPORTED_LANGUAGES.get(language, SUPPORTED_LANGUAGES["en-IN"])
    system_prompt = (
        "You are Recall, a fair and encouraging tutor grading a student's active-recall answer strictly against the chapter text. "
        "Accept answers written or spoken in Hindi, Hinglish, English, or any Indian language. "
        "Evaluate accurately — give high scores (80-100) for accurate answers even if phrasing differs, and list concrete missed details only if genuinely missing. "
        "Return ONLY a JSON object with keys: "
        "score (integer 0 to 100), "
        "verdict (one short sentence summarizing performance), "
        "strengths (array of strings listing what the student got right), "
        "missed_points (array of strings listing key details missing or wrong), "
        "improved_answer (concise ideal answer in the requested feedback language)."
    )
    user_prompt = (
        f"Feedback language: {lang['prompt_name']}\n"
        f"Chapter: {chapter_title}\n"
        f"Question: {clean_question}\n"
        f"Student answer: {clean_answer}\n\n"
        f"Chapter reference:\n{_truncate_for_prompt(chapter_content)}"
    )
    raw = _chat(system_prompt, user_prompt, model=chosen_model, json_mode=True, temperature=0.2, max_tokens=4000, reasoning_effort="low")
    payload = SpokenGradePayload.model_validate(extract_json_object(raw))
    return {
        **payload.model_dump(),
        "question": clean_question,
        "student_answer": clean_answer,
        "language_label": lang["label"],
        "model": chosen_model,
    }


def identify_text_language(text: str, *, force_refresh: bool = False) -> Dict[str, Any]:
    sample = text.strip()[:600]
    if not sample:
        raise ValueError("Text is required for language detection.")
    cache_key = ai_cache.make_cache_key("identify", "sarvam-lid", ai_cache.sha256_text(sample))
    if not force_refresh:
        cached = ai_cache.get_json(cache_key)
        if cached:
            return {**cached, "cached": True, "cache_key": cache_key[:12]}
    client = _make_client()
    response = client.text.identify_language(input=sample)
    code = response.language_code or "en-IN"
    label = SUPPORTED_LANGUAGES.get(code, {}).get("label", code)
    result = {
        "language_code": code,
        "language_label": label,
        "script_code": response.script_code or "",
    }
    ai_cache.set_json(cache_key, "identify", "sarvam-lid", result, ttl_sec=30 * 24 * 3600)
    return {**result, "cached": False, "cache_key": cache_key[:12]}


def transliterate_text(
    text: str,
    source_language: str = "hi-IN",
    target_language: str = "en-IN",
    *,
    force_refresh: bool = False,
) -> Dict[str, Any]:
    sample = text.strip()[:1000]
    if not sample:
        raise ValueError("Text is required for transliteration.")
    src_code = "auto" if source_language == "auto" else _resolve_indian_code(source_language)
    tgt_meta = SUPPORTED_LANGUAGES.get(target_language, SUPPORTED_LANGUAGES["en-IN"])
    if not tgt_meta.get("transliterate_supported", True):
        raise ValueError(
            f"{tgt_meta['label']} is not yet supported by Sarvam Transliterate (supports 11 languages)."
        )
    if src_code != "auto" and src_code not in MAYURA_LANGUAGE_CODES:
        raise ValueError(f"Source language {src_code} is not yet supported by Sarvam Transliterate.")
    tgt_code = _resolve_indian_code(target_language)
    cache_key = ai_cache.make_cache_key(
        "transliterate",
        "sarvam-transliterate",
        ai_cache.sha256_text(sample),
        {"source_language": src_code, "target_language": tgt_code},
    )
    if not force_refresh:
        cached = ai_cache.get_json(cache_key)
        if cached:
            return {**cached, "cached": True, "cache_key": cache_key[:12]}
    client = _make_client()
    response = client.text.transliterate(
        input=sample,
        source_language_code=src_code,
        target_language_code=tgt_code,
    )
    result = {
        "transliterated_text": response.transliterated_text,
        "source_language_code": response.source_language_code,
        "target_language_code": tgt_code,
    }
    ai_cache.set_json(cache_key, "transliterate", "sarvam-transliterate", result, ttl_sec=30 * 24 * 3600)
    return {**result, "cached": False, "cache_key": cache_key[:12]}


def transcribe_audio(
    audio_bytes: bytes,
    filename: str = "note.webm",
    language: str = "unknown",
    mode: str = "transcribe",
    *,
    force_refresh: bool = False,
) -> Dict[str, Any]:
    if not audio_bytes:
        raise ValueError("Audio file is empty.")
    if len(audio_bytes) > MAX_AUDIO_BYTES:
        raise ValueError("Audio exceeds the 10 MB limit.")
    lang_code = "unknown" if language in ("", "unknown", "auto", "hinglish") else _resolve_indian_code(language)
    safe_mode = mode if mode in ("transcribe", "translate", "codemix", "translit") else "transcribe"
    cache_key = ai_cache.make_cache_key(
        "stt",
        STT_MODEL,
        ai_cache.sha256_bytes(audio_bytes),
        {"language": lang_code, "mode": safe_mode},
    )
    if not force_refresh:
        cached = ai_cache.get_json(cache_key)
        if cached:
            return {**cached, "cached": True, "cache_key": cache_key[:12]}
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else "webm"
    mime_map = {
        "wav": "audio/wav",
        "mp3": "audio/mpeg",
        "ogg": "audio/ogg",
        "opus": "audio/opus",
        "m4a": "audio/mp4",
        "mp4": "audio/mp4",
        "webm": "audio/webm",
        "flac": "audio/flac",
    }
    mime = mime_map.get(ext, "audio/webm")
    client = _make_client()
    response = client.speech_to_text.transcribe(
        file=(filename or "note.webm", audio_bytes, mime),
        model=STT_MODEL,
        mode=safe_mode,
        language_code=lang_code,
    )
    transcript = (response.transcript or "").strip()
    if not transcript:
        raise RuntimeError("No speech detected in the recording.")
    result = {
        "transcript": transcript,
        "language_code": response.language_code,
        "language_probability": response.language_probability,
        "model": STT_MODEL,
    }
    ai_cache.set_json(cache_key, "stt", STT_MODEL, result, ttl_sec=7 * 24 * 3600)
    return {**result, "cached": False, "cache_key": cache_key[:12]}
