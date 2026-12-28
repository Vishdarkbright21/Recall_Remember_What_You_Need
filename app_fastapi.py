import base64
import hmac
import os
import re
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Callable, Dict, Optional
from urllib.parse import quote, unquote, urlparse

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from pydantic import ValidationError as PydanticValidationError
from starlette.concurrency import run_in_threadpool

import ai_cache
import learning_ai
import learning_engine
import library_utils
import sarvam_service
from auth import SESSION_COOKIE_NAME, SlidingWindowRateLimiter
from crypto_vault import VaultConfigError, is_master_key_configured
from diff_utils import compute_line_diff
from document_ai_service import (
    DEFAULT_VISION_MODEL,
    MAX_EXTRACT_BYTES,
    detect_doc_ai_mime,
    extract_with_doc_ai,
    extract_with_vision_v2,
    parse_pdf_with_doc_ai,
)
from env_config import load_env
from mcp_server import TOOLS as MCP_TOOLS
from pdf_service import MAX_PDF_BYTES, extract_chapters_from_pdf, extract_chapters_from_pdf_with_meta
from pg_store import DEFAULT_SESSION_TTL_SEC, DuplicateEmailError, PostgresRecallStore
from recall_store import ConflictError, NotFoundError, StoreError
from remote_mcp import REMOTE_MCP_TOOLS, handle_mcp_request
from sarvam_extensions import (
    create_pronunciation_dict,
    delete_pronunciation_dict,
    dictate_study_note,
    list_pronunciation_dicts,
    prism_classify_note,
    prism_review_proposal,
    prism_triage_chapter,
    voice_tutor_turn,
)
from sarvam_service import (
    CONVERSATIONS_MODEL,
    DICTATE_MODEL,
    MAX_AUDIO_BYTES,
    MAX_TTS_CHARS,
    MODEL_NAME,
    MissingApiKeyError,
    PRISM_MODEL,
    STT_MODEL,
    SUPPORTED_LANGUAGES,
    TOKEN_FACTORY_MODELS,
    TRANSLATE_MODEL,
    TRANSLATE_STYLES,
    TTS_MODEL,
    TTS_VOICES,
    assemble_translated_document,
    chunk_text,
    explain_chapter,
    generate_quiz,
    get_translation_capabilities,
    grade_spoken_answer,
    identify_text_language,
    list_token_factory_models,
    propose_chapter_edit,
    synthesize_speech,
    transcribe_audio,
    translate_chapter,
    transliterate_text,
    verify_api_key,
)
from translation_utils import TranslationRateLimitError, TranslationTimeoutError

STATIC_DIR = Path(__file__).resolve().parent / "static"
AI_RATE_LIMIT_PER_MIN = max(1, int(os.environ.get("RECALL_AI_RATE_LIMIT_PER_MIN", "30")))
GENERAL_RATE_LIMIT_PER_MIN = max(10, int(os.environ.get("RECALL_RATE_LIMIT_PER_MIN", "180")))
LOGIN_RATE_LIMIT_PER_15M = 10
SIGNUP_RATE_LIMIT_PER_HOUR = 15
PRODUCTS = [
    "Sarvam 105B",
    "Token Factory",
    "Sarvam Prism",
    "Sarvam Dictate",
    "Saaras STT",
    "Bulbul TTS",
    "Translate & Mayura",
    "Language ID & Transliterate",
    "Document AI",
    "Voice Tutor",
    "Pronunciation Dictionary",
    "MCP Server",
]
CSP_HEADER = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; "
    "media-src 'self' data: blob:; "
    "connect-src 'self'; "
    "font-src 'self'; "
    "frame-ancestors 'none'; "
    "base-uri 'self'; "
    "form-action 'self'"
)


def _client_ip(request: Request) -> str:
    fwd = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
    if fwd:
        return fwd
    return request.client.host if request.client else "unknown"


def _is_secure_cookie(request: Request) -> bool:
    override = (os.environ.get("RECALL_COOKIE_SECURE") or "").strip().lower()
    if override in ("1", "true", "yes", "on"):
        return True
    if override in ("0", "false", "no", "off"):
        return False
    proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
    if proto == "https":
        return True
    return request.url.scheme == "https"


def _sanitize_label(raw: str, fallback: str, max_len: int = 120) -> str:
    cleaned = re.sub(r"[\r\n\t\x00-\x1f\x7f]+", " ", (raw or "")).strip()
    return cleaned[:max_len] or fallback


def _decode_b64_payload(raw_b64: str, max_bytes: int, label: str) -> bytes:
    clean = (raw_b64 or "").strip()
    if not clean:
        raise ValueError(f"{label} data is required.")
    if "," in clean and clean.startswith("data:"):
        clean = clean.split(",", 1)[1]
    try:
        data = base64.b64decode(clean)
    except Exception as exc:
        raise ValueError(f"Invalid base64 {label.lower()} data.") from exc
    if not data:
        raise ValueError(f"{label} file is empty.")
    if len(data) > max_bytes:
        raise ValueError(f"{label} exceeds maximum size ({max_bytes // (1024 * 1024)} MB).")
    return data


def _error_response(status: int, message: str, *, code: Optional[str] = None) -> JSONResponse:
    body: Dict[str, Any] = {"error": message}
    if code:
        body["code"] = code
    return JSONResponse(status_code=status, content=body)


def _run_with_user_key(user_key: str, fn: Callable[[], Any]) -> Any:
    with ai_cache.disable_global_cache(), sarvam_service.use_api_key(user_key, strict=True):
        return fn()


def _run_with_user_key_and_cache(
    store: Any,
    user_id: str,
    user_key: str,
    fn: Callable[[], Any],
) -> Any:
    """Run Sarvam call with BYOK key and strict per-user cache when store supports it."""
    if hasattr(store, "get_ai_cache") and hasattr(store, "set_ai_cache"):
        getter = lambda key: store.get_ai_cache(user_id, key)
        setter = lambda key, endpoint, model, payload, ttl_sec=30 * 24 * 3600: store.set_ai_cache(
            user_id, key, endpoint, model, payload, ttl_sec=ttl_sec
        )
        with (
            ai_cache.disable_global_cache(),
            ai_cache.use_custom_cache(getter, setter),
            sarvam_service.use_api_key(user_key, strict=True),
        ):
            return fn()
    return _run_with_user_key(user_key, fn)


def _map_exception(exc: Exception) -> JSONResponse:
    if isinstance(exc, MissingApiKeyError):
        return _error_response(400, str(exc), code="missing_api_key")
    if isinstance(exc, VaultConfigError):
        return _error_response(500, "Server encryption key is not configured.", code="vault_unconfigured")
    if isinstance(exc, DuplicateEmailError):
        return _error_response(409, str(exc), code="email_exists")
    if isinstance(exc, ConflictError):
        return _error_response(409, str(exc), code="conflict")
    if isinstance(exc, NotFoundError):
        return _error_response(404, str(exc), code="not_found")
    if isinstance(exc, PydanticValidationError):
        return _error_response(502, "The AI returned an incomplete response. Please try again.", code="ai_parse_error")
    if isinstance(exc, TranslationRateLimitError):
        headers = {"Retry-After": str(int(exc.retry_after))} if exc.retry_after else None
        return JSONResponse(
            status_code=429,
            content={"error": str(exc), "code": "rate_limited", "retryable": True},
            headers=headers,
        )
    if isinstance(exc, TranslationTimeoutError):
        return JSONResponse(
            status_code=504,
            content={"error": str(exc), "code": "upstream_timeout", "retryable": True},
        )
    if isinstance(exc, (StoreError, ValueError)):
        return _error_response(400, str(exc), code="bad_request")
    msg = str(exc)
    low = msg.lower()
    if "401" in low or "unauthorized" in low or "invalid api" in low or "subscription" in low:
        return _error_response(401, "Your Sarvam API key was rejected. Check or update it in Settings.", code="invalid_api_key")
    if "429" in low or "rate limit" in low or "too many requests" in low:
        return JSONResponse(
            status_code=429,
            content={"error": "Sarvam AI rate limit reached. Please wait a moment and retry.", "code": "rate_limited", "retryable": True},
        )
    return _error_response(502, msg or "Upstream Sarvam request failed.", code="upstream_error")


def _session_cookie_set(response: Response, request: Request, token: str, max_age: int = DEFAULT_SESSION_TTL_SEC) -> None:
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=max_age,
        httponly=True,
        samesite="lax",
        secure=_is_secure_cookie(request),
        path="/",
    )


def create_app(store: Optional[Any] = None) -> FastAPI:
    load_env()
    rate_limiter = SlidingWindowRateLimiter()
    owns_store = store is None
    state: Dict[str, Any] = {"store": store}

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if state["store"] is None:
            state["store"] = PostgresRecallStore()
        try:
            yield
        finally:
            if owns_store and state["store"] is not None:
                state["store"].close()

    app = FastAPI(title="Recall Multi-User BYOK API", docs_url=None, redoc_url=None, lifespan=lifespan)

    def get_store() -> Any:
        if state["store"] is None:
            state["store"] = PostgresRecallStore()
        return state["store"]

    @app.middleware("http")
    async def security_headers_middleware(request: Request, call_next: Any):
        response = await call_next(request)
        response.headers.setdefault("Content-Security-Policy", CSP_HEADER)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        return response

    @app.exception_handler(HTTPException)
    async def http_exc_handler(_request: Request, exc: HTTPException):
        detail = exc.detail if isinstance(exc.detail, dict) else {"error": str(exc.detail)}
        return JSONResponse(status_code=exc.status_code, content=detail)

    def _resolve_session_or_token(request: Request) -> Optional[Dict[str, Any]]:
        st = get_store()
        auth_header = (request.headers.get("authorization") or "").strip()
        if auth_header.lower().startswith("bearer "):
            raw = auth_header[7:].strip()
            tok_user = st.resolve_api_token(raw)
            if tok_user:
                return {**tok_user, "auth_type": "bearer", "csrf_token": None}
            return None
        api_key_hdr = (request.headers.get("x-api-key") or "").strip()
        if api_key_hdr:
            tok_user = st.resolve_api_token(api_key_hdr)
            if tok_user:
                return {**tok_user, "auth_type": "bearer", "csrf_token": None}
            return None
        cookie_tok = request.cookies.get(SESSION_COOKIE_NAME) or ""
        if cookie_tok:
            sess = st.get_session(cookie_tok)
            if sess:
                return {**sess, "auth_type": "cookie"}
        return None

    def _check_auth_csrf_origin(request: Request, *, require_json: bool = True) -> Optional[JSONResponse]:
        if require_json:
            ctype = (request.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
            if ctype != "application/json":
                return _error_response(415, "Content-Type must be application/json.", code="unsupported_media_type")
        origin = (request.headers.get("origin") or request.headers.get("referer") or "").strip()
        if origin:
            req_host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or "").split(",")[0].strip().lower()
            origin_host = (urlparse(origin).netloc or "").strip().lower()
            if req_host and origin_host and origin_host != req_host:
                return _error_response(403, "Cross-origin auth request rejected.", code="origin_mismatch")
        return None

    async def require_user(request: Request) -> Dict[str, Any]:
        ctx = await run_in_threadpool(lambda: _resolve_session_or_token(request))
        if not ctx:
            raise HTTPException(status_code=401, detail={"error": "Authentication required.", "code": "unauthorized"})
        uid = ctx["user_id"]
        if not rate_limiter.allow(f"gen:{uid}", GENERAL_RATE_LIMIT_PER_MIN, 60.0):
            raise HTTPException(status_code=429, detail={"error": "Too many requests. Slow down briefly."})
        if request.method in ("POST", "PUT", "PATCH", "DELETE") and ctx["auth_type"] == "cookie":
            csrf_hdr = (request.headers.get("x-csrf-token") or "").strip()
            expected = ctx.get("csrf_token") or ""
            if not csrf_hdr or not expected or not hmac.compare_digest(csrf_hdr, expected):
                raise HTTPException(status_code=403, detail={"error": "Invalid or missing CSRF token.", "code": "csrf_invalid"})
        return ctx

    def _shared_sarvam_key() -> str:
        flag = (os.environ.get("RECALL_ALLOW_SHARED_KEY") or "1").strip().lower()
        if flag in ("0", "false", "no", "off"):
            return ""
        return (os.environ.get("SARVAM_API_KEY") or "").strip()

    def _effective_api_key_meta(user_id: Optional[str]) -> Dict[str, Any]:
        if user_id:
            personal = get_store().get_user_api_key_meta(user_id)
            if personal.get("configured"):
                return {**personal, "source": "personal"}
        if _shared_sarvam_key():
            return {
                "configured": True,
                "source": "shared",
                "key_last4": "",
                "masked": "Shared server key",
                "updatedAt": None,
            }
        return {"configured": False, "source": "none", "key_last4": "", "masked": "", "updatedAt": None}

    def _require_user_sarvam_key(user_id: str) -> str:
        st = get_store()
        key = st.get_decrypted_user_api_key(user_id) or _shared_sarvam_key()
        if not key:
            raise MissingApiKeyError("No Sarvam API key configured. Set SARVAM_API_KEY in .env or add your key in Settings.")
        if not rate_limiter.allow(f"ai:{user_id}", AI_RATE_LIMIT_PER_MIN, 60.0):
            raise HTTPException(status_code=429, detail={"error": "AI rate limit reached. Try again in a minute."})
        return key

    async def _json_body(request: Request) -> Dict[str, Any]:
        try:
            data = await request.json()
        except Exception:
            return {}
        return data if isinstance(data, dict) else {}

    async def _with_idempotency(request: Request, user_id: str, path: str, handler: Callable[[], Any]):
        st = get_store()
        idem_key = (request.headers.get("idempotency-key") or "").strip()
        if idem_key:
            hit = st.get_idempotency(user_id, path, idem_key)
            if hit:
                return JSONResponse(status_code=hit["status"], content=hit["payload"])
        status_code, payload = await run_in_threadpool(handler)
        if idem_key and 200 <= status_code < 300:
            st.save_idempotency(user_id, path, idem_key, status_code, payload)
        return JSONResponse(status_code=status_code, content=payload)

    # ---- Health & Auth ----

    @app.get("/api/health")
    async def health(request: Request):
        st = get_store()
        ctx = await run_in_threadpool(lambda: _resolve_session_or_token(request))
        key_meta = await run_in_threadpool(lambda: _effective_api_key_meta(ctx["user_id"] if ctx else None))
        db_ok = await run_in_threadpool(st.ping)
        return {
            "ok": db_ok,
            "mode": "multi-user-byok",
            "multi_user": True,
            "auth_required": True,
            "authenticated": bool(ctx),
            "db_ok": db_ok,
            "vault_configured": is_master_key_configured(),
            "api_key_configured": bool(key_meta.get("configured")),
            "api_key_source": key_meta.get("source", "none"),
            "model": MODEL_NAME,
            "conversations_model": CONVERSATIONS_MODEL,
            "prism_model": PRISM_MODEL,
            "tts_model": TTS_MODEL,
            "translate_model": TRANSLATE_MODEL,
            "stt_model": STT_MODEL,
            "dictate_model": DICTATE_MODEL,
            "mcp_tools": len(REMOTE_MCP_TOOLS),
            "remote_mcp_tools": len(REMOTE_MCP_TOOLS),
            "local_mcp_tools": len(MCP_TOOLS),
            "products": PRODUCTS,
            "languages": [{"code": k, "label": v["label"]} for k, v in SUPPORTED_LANGUAGES.items()],
            "translate_capabilities": get_translation_capabilities(),
            "voices": TTS_VOICES,
            "translate_styles": [{"id": k, "label": v["label"]} for k, v in TRANSLATE_STYLES.items()],
            "token_factory_models": TOKEN_FACTORY_MODELS,
        }

    @app.get("/api/auth/me")
    async def auth_me(request: Request):
        ctx = await run_in_threadpool(lambda: _resolve_session_or_token(request))
        if not ctx:
            anon_key_meta = await run_in_threadpool(lambda: _effective_api_key_meta(None))
            return {
                "auth_required": True,
                "multi_user": True,
                "authenticated": False,
                "user": None,
                "csrf_token": None,
                "api_key": anon_key_meta,
            }
        key_meta = await run_in_threadpool(lambda: _effective_api_key_meta(ctx["user_id"]))
        return {
            "auth_required": True,
            "multi_user": True,
            "authenticated": True,
            "user": {
                "id": ctx["user_id"],
                "email": ctx["email"],
                "displayName": ctx["displayName"],
            },
            "csrf_token": ctx.get("csrf_token"),
            "api_key": key_meta,
        }

    @app.post("/api/auth/signup")
    async def auth_signup(request: Request):
        csrf_err = _check_auth_csrf_origin(request, require_json=True)
        if csrf_err:
            return csrf_err
        ip = _client_ip(request)
        if not rate_limiter.allow(f"signup:{ip}", SIGNUP_RATE_LIMIT_PER_HOUR, 3600.0):
            return _error_response(429, "Too many signup attempts. Please try again later.")
        body = await _json_body(request)
        email = str(body.get("email") or body.get("username") or "").strip()
        password = str(body.get("password") or "")
        display_name = str(body.get("display_name") or body.get("displayName") or "").strip()
        st = get_store()
        try:
            user = await run_in_threadpool(lambda: st.create_user(email, password, display_name))
            raw_tok, csrf_tok, _ = await run_in_threadpool(lambda: st.create_session(user["id"]))
        except Exception as exc:
            return _map_exception(exc)
        key_meta = await run_in_threadpool(lambda: _effective_api_key_meta(user["id"]))
        resp = JSONResponse(
            status_code=201,
            content={
                "authenticated": True,
                "user": user,
                "csrf_token": csrf_tok,
                "api_key": key_meta,
            },
        )
        _session_cookie_set(resp, request, raw_tok)
        return resp

    @app.post("/api/auth/login")
    async def auth_login(request: Request):
        csrf_err = _check_auth_csrf_origin(request, require_json=True)
        if csrf_err:
            return csrf_err
        ip = _client_ip(request)
        body = await _json_body(request)
        email = str(body.get("email") or body.get("username") or "").strip().lower()
        password = str(body.get("password") or "")
        if not rate_limiter.allow(f"login:{ip}:{email}", LOGIN_RATE_LIMIT_PER_15M, 900.0):
            return _error_response(429, "Too many failed login attempts. Try again in 15 minutes.")
        st = get_store()
        user = await run_in_threadpool(lambda: st.authenticate_user(email, password))
        if not user:
            return _error_response(401, "Invalid email or password.")
        raw_tok, csrf_tok, _ = await run_in_threadpool(lambda: st.create_session(user["id"]))
        key_meta = await run_in_threadpool(lambda: _effective_api_key_meta(user["id"]))
        resp = JSONResponse(
            status_code=200,
            content={
                "authenticated": True,
                "user": user,
                "csrf_token": csrf_tok,
                "api_key": key_meta,
            },
        )
        _session_cookie_set(resp, request, raw_tok)
        return resp

    @app.post("/api/auth/logout")
    async def auth_logout(request: Request):
        csrf_err = _check_auth_csrf_origin(request, require_json=False)
        if csrf_err:
            return csrf_err
        cookie_tok = request.cookies.get(SESSION_COOKIE_NAME) or ""
        if cookie_tok:
            await run_in_threadpool(lambda: get_store().delete_session(cookie_tok))
        resp = JSONResponse(status_code=200, content={"ok": True})
        resp.delete_cookie(SESSION_COOKIE_NAME, path="/")
        return resp

    @app.delete("/api/account")
    async def delete_account(request: Request, user: Dict[str, Any] = Depends(require_user)):
        await run_in_threadpool(lambda: get_store().delete_user_account(user["user_id"]))
        resp = JSONResponse(status_code=200, content={"ok": True})
        resp.delete_cookie(SESSION_COOKIE_NAME, path="/")
        return resp

    @app.get("/api/account/export")
    async def export_account(user: Dict[str, Any] = Depends(require_user)):
        data = await run_in_threadpool(lambda: get_store().export_user_data(user["user_id"]))
        return data

    # ---- BYOK Settings & MCP Tokens ----

    @app.get("/api/settings/api-key")
    async def get_api_key_settings(user: Dict[str, Any] = Depends(require_user)):
        return await run_in_threadpool(lambda: _effective_api_key_meta(user["user_id"]))

    @app.post("/api/settings/api-key")
    async def save_api_key_settings(request: Request, user: Dict[str, Any] = Depends(require_user)):
        body = await _json_body(request)
        api_key = str(body.get("api_key") or "").strip()
        should_verify = bool(body.get("verify", False))
        try:
            if should_verify:
                await run_in_threadpool(lambda: verify_api_key(api_key))
            meta = await run_in_threadpool(lambda: get_store().save_user_api_key(user["user_id"], api_key))
            return meta
        except Exception as exc:
            return _map_exception(exc)

    @app.post("/api/settings/api-key/test")
    async def test_api_key_settings(user: Dict[str, Any] = Depends(require_user)):
        try:
            key = await run_in_threadpool(lambda: _require_user_sarvam_key(user["user_id"]))
            res = await run_in_threadpool(lambda: verify_api_key(key))
            return {"ok": True, "detail": res}
        except HTTPException:
            raise
        except Exception as exc:
            return _map_exception(exc)

    @app.delete("/api/settings/api-key")
    async def delete_api_key_settings(user: Dict[str, Any] = Depends(require_user)):
        await run_in_threadpool(lambda: get_store().delete_user_api_key(user["user_id"]))
        return await run_in_threadpool(lambda: _effective_api_key_meta(user["user_id"]))

    @app.get("/api/settings/tokens")
    async def list_tokens(user: Dict[str, Any] = Depends(require_user)):
        tokens = await run_in_threadpool(lambda: get_store().list_api_tokens(user["user_id"]))
        return {"tokens": tokens}

    @app.post("/api/settings/tokens")
    async def create_token(request: Request, user: Dict[str, Any] = Depends(require_user)):
        body = await _json_body(request)
        label = str(body.get("label") or "MCP Token").strip()
        created = await run_in_threadpool(lambda: get_store().create_api_token(user["user_id"], label))
        return JSONResponse(status_code=201, content=created)

    @app.post("/api/settings/tokens/revoke")
    async def revoke_token(request: Request, user: Dict[str, Any] = Depends(require_user)):
        body = await _json_body(request)
        tid = str(body.get("id") or "").strip()
        await run_in_threadpool(lambda: get_store().revoke_api_token(user["user_id"], tid))
        return {"ok": True}

    # ---- Book, Chapters, Reviews, Notes, Quizzes, Pomodoro, Search ----

    @app.get("/api/book")
    async def api_book(user: Dict[str, Any] = Depends(require_user)):
        return await run_in_threadpool(lambda: get_store().get_book(user["user_id"]))

    @app.get("/api/collections")
    async def api_list_collections(user: Dict[str, Any] = Depends(require_user)):
        try:
            return {"collections": await run_in_threadpool(lambda: get_store().list_collections(user["user_id"]))}
        except Exception as exc:
            return _map_exception(exc)

    @app.post("/api/collections")
    async def api_create_collection(request: Request, user: Dict[str, Any] = Depends(require_user)):
        body = await _json_body(request)
        try:
            created = await run_in_threadpool(
                lambda: get_store().create_collection(
                    user["user_id"],
                    str(body.get("title") or ""),
                    description=str(body.get("description") or ""),
                    color=str(body.get("color") or "#0f766e"),
                    visibility=str(body.get("visibility") or "private"),
                )
            )
            return JSONResponse(status_code=201, content=created)
        except Exception as exc:
            return _map_exception(exc)

    @app.post("/api/collections/update")
    async def api_update_collection(request: Request, user: Dict[str, Any] = Depends(require_user)):
        body = await _json_body(request)
        try:
            updated = await run_in_threadpool(
                lambda: get_store().update_collection(
                    user["user_id"],
                    str(body.get("id") or ""),
                    title=body.get("title"),
                    description=body.get("description"),
                    color=body.get("color"),
                    visibility=body.get("visibility"),
                )
            )
            return updated
        except Exception as exc:
            return _map_exception(exc)

    @app.post("/api/collections/delete")
    async def api_delete_collection(request: Request, user: Dict[str, Any] = Depends(require_user)):
        body = await _json_body(request)
        try:
            return await run_in_threadpool(
                lambda: get_store().delete_collection(
                    user["user_id"],
                    str(body.get("id") or ""),
                    chapter_action=str(body.get("chapter_action") or "move"),
                    target_collection_id=body.get("target_collection_id"),
                )
            )
        except Exception as exc:
            return _map_exception(exc)

    @app.get("/api/chapters/read")
    async def api_read_chapter(id: str = "", user: Dict[str, Any] = Depends(require_user)):
        try:
            return await run_in_threadpool(lambda: get_store().read_chapter(user["user_id"], id))
        except Exception as exc:
            return _map_exception(exc)

    @app.post("/api/chapters")
    async def api_create_chapter(request: Request, user: Dict[str, Any] = Depends(require_user)):
        body = await _json_body(request)

        def op():
            try:
                kwargs: Dict[str, Any] = {
                    "section_id": str(body.get("section_id") or "general"),
                    "section_title": str(body.get("section_title") or "General"),
                    "source_pages": str(body.get("source_pages") or "Markdown"),
                }
                if body.get("collection_id"):
                    kwargs["collection_id"] = str(body.get("collection_id"))
                if body.get("new_collection_title"):
                    kwargs["new_collection_title"] = str(body.get("new_collection_title"))
                if body.get("source_type"):
                    kwargs["source_type"] = str(body.get("source_type"))
                created = get_store().create_chapter(
                    user["user_id"],
                    str(body.get("title") or "Untitled Chapter"),
                    str(body.get("content") or ""),
                    **kwargs,
                )
                return 201, created
            except Exception as exc:
                mapped = _map_exception(exc)
                return mapped.status_code, json_from_resp(mapped)

        return await _with_idempotency(request, user["user_id"], "/api/chapters", op)

    @app.post("/api/chapters/update")
    async def api_update_chapter(request: Request, user: Dict[str, Any] = Depends(require_user)):
        body = await _json_body(request)
        try:
            kwargs: Dict[str, Any] = {
                "title": body.get("title"),
                "content": body.get("content"),
                "base_sha256": body.get("base_sha256"),
            }
            if body.get("collection_id") is not None:
                kwargs["collection_id"] = body.get("collection_id")
            if body.get("source_type") is not None:
                kwargs["source_type"] = body.get("source_type")
            return await run_in_threadpool(
                lambda: get_store().update_chapter(user["user_id"], str(body.get("id") or ""), **kwargs)
            )
        except Exception as exc:
            return _map_exception(exc)

    @app.post("/api/chapters/move")
    async def api_move_chapter(request: Request, user: Dict[str, Any] = Depends(require_user)):
        body = await _json_body(request)
        try:
            return await run_in_threadpool(
                lambda: get_store().move_chapter(
                    user["user_id"],
                    str(body.get("chapter_id") or body.get("id") or ""),
                    str(body.get("collection_id") or ""),
                )
            )
        except Exception as exc:
            return _map_exception(exc)

    @app.post("/api/chapters/status")
    async def api_set_chapter_status(request: Request, user: Dict[str, Any] = Depends(require_user)):
        body = await _json_body(request)
        try:
            return await run_in_threadpool(
                lambda: get_store().set_chapter_status(
                    user["user_id"],
                    str(body.get("chapter_id") or body.get("id") or ""),
                    str(body.get("status") or "active"),
                )
            )
        except Exception as exc:
            return _map_exception(exc)

    @app.post("/api/chapters/empty-trash")
    async def api_empty_trash(user: Dict[str, Any] = Depends(require_user)):
        try:
            deleted = await run_in_threadpool(lambda: get_store().empty_trash(user["user_id"]))
            return {"ok": True, "deletedCount": deleted}
        except Exception as exc:
            return _map_exception(exc)

    @app.post("/api/chapters/delete")
    async def api_delete_chapter(request: Request, user: Dict[str, Any] = Depends(require_user)):
        body = await _json_body(request)
        try:
            cid = str(body.get("id") or "")
            permanent = body.get("permanent", True)
            if permanent is False and hasattr(get_store(), "set_chapter_status"):
                ch = await run_in_threadpool(lambda: get_store().set_chapter_status(user["user_id"], cid, "trashed"))
                return {"ok": True, "trashed": True, "chapter": ch}
            await run_in_threadpool(lambda: get_store().delete_chapter(user["user_id"], cid))
            return {"ok": True, "deleted": True}
        except Exception as exc:
            return _map_exception(exc)

    # ---- Library Documents & Reusable Chapter Attachments ----

    @app.get("/api/documents")
    async def api_list_documents(
        q: str = "",
        collection_id: str = "",
        chapter_id: str = "",
        user: Dict[str, Any] = Depends(require_user),
    ):
        try:
            docs = await run_in_threadpool(
                lambda: get_store().list_documents(
                    user["user_id"],
                    query=q,
                    collection_id=collection_id or None,
                    chapter_id=chapter_id or None,
                )
            )
            return {"documents": docs}
        except Exception as exc:
            return _map_exception(exc)

    @app.post("/api/documents/upload")
    async def api_upload_document(request: Request, user: Dict[str, Any] = Depends(require_user)):
        ctype = (request.headers.get("content-type") or "").lower()
        try:
            if "application/json" in ctype:
                body = await _json_body(request)
                filename = _sanitize_label(str(body.get("filename") or "document.pdf"), "document.pdf", max_len=180)
                chapter_id = str(body.get("chapter_id") or "").strip() or None
                source_kind = str(body.get("source_kind") or "upload").strip()
                declared_mime = str(body.get("mime_type") or "").strip()
                file_bytes = _decode_b64_payload(str(body.get("data_base64") or ""), library_utils.MAX_UPLOAD_BYTES, "File")
            else:
                filename = _sanitize_label(unquote(request.headers.get("x-filename") or "document.pdf"), "document.pdf", max_len=180)
                chapter_id = unquote(request.headers.get("x-chapter-id") or "").strip() or None
                source_kind = unquote(request.headers.get("x-source-kind") or "upload").strip()
                declared_mime = ctype.split(";")[0].strip()
                file_bytes = await request.body()
                if not file_bytes or len(file_bytes) > library_utils.MAX_UPLOAD_BYTES:
                    raise ValueError(f"Invalid or oversized file (max {library_utils.MAX_UPLOAD_BYTES // (1024 * 1024)} MB).")

            res = await run_in_threadpool(
                lambda: get_store().store_document(
                    user["user_id"],
                    file_bytes,
                    filename,
                    mime_type=declared_mime,
                    source_kind=source_kind,
                    chapter_id=chapter_id,
                )
            )
            return JSONResponse(status_code=201 if not res.get("deduplicated") else 200, content=res)
        except Exception as exc:
            return _map_exception(exc)

    @app.post("/api/documents/link")
    async def api_import_document_link(request: Request, user: Dict[str, Any] = Depends(require_user)):
        body = await _json_body(request)
        try:
            url = library_utils.validate_http_url(str(body.get("url") or ""))
            title = str(body.get("title") or "").strip()
            chapter_id = str(body.get("chapter_id") or "").strip() or None
            should_fetch = bool(body.get("fetch", False))
            fetched = None
            if should_fetch:
                fetched = await run_in_threadpool(lambda: library_utils.try_fetch_public_link(url))
            if fetched is not None:
                data, mime, name_hint = fetched
                final_name = library_utils.sanitize_filename(title or name_hint, name_hint)
                res = await run_in_threadpool(
                    lambda: get_store().store_document(
                        user["user_id"],
                        data,
                        final_name,
                        mime_type=mime,
                        source_kind="import",
                        source_url=url,
                        chapter_id=chapter_id,
                    )
                )
                return JSONResponse(status_code=201 if not res.get("deduplicated") else 200, content={**res, "fetched": True})
            res = await run_in_threadpool(
                lambda: get_store().store_link_document(
                    user["user_id"],
                    url,
                    title=title,
                    chapter_id=chapter_id,
                )
            )
            return JSONResponse(status_code=201 if not res.get("deduplicated") else 200, content={**res, "fetched": False})
        except Exception as exc:
            return _map_exception(exc)

    @app.get("/api/documents/{doc_id}")
    async def api_get_document(doc_id: str, user: Dict[str, Any] = Depends(require_user)):
        try:
            return await run_in_threadpool(lambda: get_store().get_document(user["user_id"], doc_id))
        except Exception as exc:
            return _map_exception(exc)

    @app.get("/api/documents/{doc_id}/content")
    async def api_get_document_content(doc_id: str, download: int = 0, user: Dict[str, Any] = Depends(require_user)):
        try:
            item = await run_in_threadpool(lambda: get_store().get_document_content(user["user_id"], doc_id))
            if item.get("sourceKind") == "link" and item.get("data") is None:
                return _error_response(400, "This item is an external link reference without stored file bytes.", code="link_only")
            data = item.get("data")
            if data is None:
                return _error_response(404, "Stored file content is unavailable.", code="not_found")
            mime = item.get("mimeType") or "application/octet-stream"
            safe_name = library_utils.sanitize_filename(item.get("filename") or "download", "download")
            ascii_fallback = safe_name.encode("ascii", "ignore").decode("ascii").strip().replace('"', "_")
            if not ascii_fallback or ascii_fallback.startswith("."):
                ext = safe_name.rsplit(".", 1)[1].encode("ascii", "ignore").decode("ascii") if "." in safe_name else ""
                ascii_fallback = f"download.{ext}" if ext else "download"
            is_inline = (not download) and mime in library_utils.ALLOWED_PREVIEW_MIMES
            disp = "inline" if is_inline else "attachment"
            headers: Dict[str, str] = {
                "Content-Disposition": f"{disp}; filename=\"{ascii_fallback}\"; filename*=UTF-8''{quote(safe_name, safe='')}",
                "X-Content-Type-Options": "nosniff",
            }
            if is_inline:
                headers["X-Frame-Options"] = "SAMEORIGIN"
                headers["Content-Security-Policy"] = CSP_HEADER.replace("frame-ancestors 'none'", "frame-ancestors 'self'")
            return Response(content=data, media_type=mime if is_inline else "application/octet-stream", headers=headers)
        except Exception as exc:
            return _map_exception(exc)

    @app.delete("/api/documents/{doc_id}")
    async def api_delete_document(doc_id: str, user: Dict[str, Any] = Depends(require_user)):
        try:
            await run_in_threadpool(lambda: get_store().delete_document(user["user_id"], doc_id))
            return {"ok": True}
        except Exception as exc:
            return _map_exception(exc)

    @app.post("/api/documents/{doc_id}/extract")
    async def api_extract_document(doc_id: str, request: Request, user: Dict[str, Any] = Depends(require_user)):
        body = await _json_body(request)
        try:
            uid = user["user_id"]
            st = get_store()
            item = await run_in_threadpool(lambda: st.get_document_content(uid, doc_id))
            data = item.get("data")
            if data is None:
                raise ValueError("Cannot extract text from a link-only reference without a stored PDF or image.")
            filename = item.get("filename") or "document"
            mime = item.get("mimeType") or "application/octet-stream"
            lang = str(body.get("language") or "en-IN")
            pages_per = int(body.get("pages_per_chapter") or 3)
            use_vision = str(body.get("engine") or "auto") == "vision"
            vision_model = str(body.get("vision_model") or DEFAULT_VISION_MODEL)
            extracted_chapters = []
            engine_used = "pdf-text"

            if mime.startswith("image/") or use_vision:
                key = await run_in_threadpool(lambda: _require_user_sarvam_key(uid))
                vision = await run_in_threadpool(
                    lambda: _run_with_user_key(
                        key,
                        lambda: extract_with_vision_v2(
                            data, filename=filename, language=lang, vision_model=vision_model,
                        ),
                    )
                )
                engine_used = vision.get("engine", "vision-v2")
                extracted_chapters = [{
                    "title": vision["title"],
                    "content": vision["markdown"],
                    "source_pages": f"Vision OCR ({int(vision.get('pages_read') or 1)}p)" if mime == "application/pdf" else "Vision OCR (Image)",
                }]
            elif mime == "application/pdf":
                try:
                    raw_ch = await run_in_threadpool(lambda: extract_chapters_from_pdf(data, filename=filename, pages_per_chapter=pages_per))
                    extracted_chapters = [{"title": c.title, "content": c.content, "source_pages": c.source_pages} for c in raw_ch]
                except ValueError as pdf_err:
                    if "no selectable text found" not in str(pdf_err).lower():
                        raise
                    key = await run_in_threadpool(lambda: _require_user_sarvam_key(uid))
                    vision = await run_in_threadpool(
                        lambda: _run_with_user_key(
                            key,
                            lambda: extract_with_vision_v2(
                                data, filename=filename, language=lang, vision_model=vision_model,
                            ),
                        )
                    )
                    engine_used = vision.get("engine", "vision-v2")
                    extracted_chapters = [{
                        "title": vision["title"],
                        "content": vision["markdown"],
                        "source_pages": f"Vision OCR ({int(vision.get('pages_read') or 1)}p)",
                    }]
            elif mime in ("text/plain", "text/markdown"):
                text = data.decode("utf-8", errors="replace")
                engine_used = "plain-text"
                extracted_chapters = [{
                    "title": Path(filename).stem or "Extracted Text",
                    "content": text,
                    "source_pages": filename,
                }]
            else:
                raise ValueError(f"Text extraction is not supported for {mime}.")

            combined_md = "\n\n---\n\n".join(c["content"] for c in extracted_chapters).strip()
            await run_in_threadpool(lambda: st.set_document_extracted_text(uid, doc_id, combined_md))
            return {
                "documentId": doc_id,
                "filename": filename,
                "engine": engine_used,
                "markdown": combined_md,
                "chapter_count": len(extracted_chapters),
                "chapters": extracted_chapters,
            }
        except HTTPException:
            raise
        except Exception as exc:
            return _map_exception(exc)

    @app.get("/api/chapters/{chapter_id}/attachments")
    async def api_list_chapter_attachments(chapter_id: str, user: Dict[str, Any] = Depends(require_user)):
        try:
            atts = await run_in_threadpool(lambda: get_store().list_chapter_attachments(user["user_id"], chapter_id))
            return {"attachments": atts}
        except Exception as exc:
            return _map_exception(exc)

    @app.post("/api/chapters/{chapter_id}/attachments")
    async def api_attach_to_chapter(chapter_id: str, request: Request, user: Dict[str, Any] = Depends(require_user)):
        body = await _json_body(request)
        try:
            doc_ids = []
            if isinstance(body.get("document_ids"), list):
                doc_ids.extend(str(x).strip() for x in body["document_ids"] if str(x).strip())
            if body.get("document_id"):
                doc_ids.append(str(body["document_id"]).strip())
            if not doc_ids:
                raise ValueError("document_id or document_ids is required.")
            results = []
            for did in dict.fromkeys(doc_ids):
                results.append(await run_in_threadpool(lambda did=did: get_store().attach_document_to_chapter(user["user_id"], chapter_id, did)))
            atts = await run_in_threadpool(lambda: get_store().list_chapter_attachments(user["user_id"], chapter_id))
            return {
                "results": results,
                "attachedCount": sum(1 for r in results if r.get("attached")),
                "duplicateCount": sum(1 for r in results if r.get("duplicate")),
                "attachments": atts,
            }
        except Exception as exc:
            return _map_exception(exc)

    @app.delete("/api/chapters/{chapter_id}/attachments/{attachment_id}")
    async def api_remove_chapter_attachment(chapter_id: str, attachment_id: str, user: Dict[str, Any] = Depends(require_user)):
        try:
            await run_in_threadpool(lambda: get_store().remove_chapter_attachment(user["user_id"], chapter_id, attachment_id))
            return {"ok": True}
        except Exception as exc:
            return _map_exception(exc)

    def _enrich_proposal_review(uid: str, pr: Dict[str, Any]) -> Dict[str, Any]:
        enriched = dict(pr)
        proposed = str(enriched.get("proposedContent") or "")
        expected_pages: Optional[int] = None
        source_total_pages: Optional[int] = None
        source = str(enriched.get("source") or "").lower()
        has_page_headers = bool(re.search(r"^#{1,3}\s+Page\s+\d+\b", proposed, re.IGNORECASE | re.MULTILINE))
        doc_id = enriched.get("sourceDocumentId")
        if doc_id:
            try:
                st = get_store()
                if hasattr(st, "get_document"):
                    doc = st.get_document(uid, str(doc_id))
                    if doc:
                        mime = str(doc.get("mimeType") or "")
                        enriched["sourceDocument"] = {
                            "id": doc["id"],
                            "filename": doc.get("filename") or doc.get("title") or "source",
                            "mimeType": mime,
                            "url": f"/api/documents/{doc['id']}/content",
                        }
                        if mime == "application/pdf" and hasattr(st, "get_document_content"):
                            import io as _io
                            from pypdf import PdfReader as _PdfReader
                            content_res = st.get_document_content(uid, str(doc_id))
                            if isinstance(content_res, dict):
                                pdf_bytes = content_res.get("data")
                            elif isinstance(content_res, tuple):
                                pdf_bytes = content_res[0]
                            else:
                                pdf_bytes = content_res
                            if pdf_bytes:
                                source_total_pages = len(_PdfReader(_io.BytesIO(pdf_bytes)).pages)
                                if source in ("doc-ai-vision", "doc-ai-extract") or has_page_headers:
                                    expected_pages = source_total_pages
            except Exception:
                pass
        coverage = learning_engine.check_page_coverage(proposed, expected_pages=expected_pages)
        if source_total_pages is not None and expected_pages is None:
            coverage["source_total_pages"] = source_total_pages
            coverage["scoped"] = True
        enriched["pageCoverage"] = coverage
        enriched["formulaFlags"] = learning_engine.check_formula_confidence(proposed)
        enriched["keyPoints"] = learning_engine.extract_key_points_and_formulas(proposed)
        return enriched

    @app.get("/api/reviews/{proposal_id:path}")
    async def api_get_review(proposal_id: str, user: Dict[str, Any] = Depends(require_user)):
        st = get_store()
        if not proposal_id:
            return {"proposals": await run_in_threadpool(lambda: st.get_book(user["user_id"])["proposals"])}
        try:
            pr = await run_in_threadpool(lambda: st.get_proposal(user["user_id"], proposal_id))
            return await run_in_threadpool(lambda: _enrich_proposal_review(user["user_id"], pr))
        except Exception as exc:
            return _map_exception(exc)

    @app.post("/api/reviews/update")
    async def api_update_review(request: Request, user: Dict[str, Any] = Depends(require_user)):
        body = await _json_body(request)
        try:
            return await run_in_threadpool(
                lambda: get_store().update_proposal(
                    user["user_id"],
                    str(body.get("id") or ""),
                    proposed_content=body.get("proposed_content"),
                    summary=body.get("summary"),
                )
            )
        except Exception as exc:
            return _map_exception(exc)

    @app.post("/api/reviews/merge")
    async def api_merge_review(request: Request, user: Dict[str, Any] = Depends(require_user)):
        body = await _json_body(request)
        try:
            return await run_in_threadpool(
                lambda: get_store().merge_proposal(user["user_id"], str(body.get("id") or ""), force=bool(body.get("force")))
            )
        except Exception as exc:
            return _map_exception(exc)

    @app.post("/api/reviews/reject")
    async def api_reject_review(request: Request, user: Dict[str, Any] = Depends(require_user)):
        body = await _json_body(request)
        try:
            return await run_in_threadpool(lambda: get_store().reject_proposal(user["user_id"], str(body.get("id") or "")))
        except Exception as exc:
            return _map_exception(exc)

    @app.post("/api/reviews/revert")
    async def api_revert_review(request: Request, user: Dict[str, Any] = Depends(require_user)):
        body = await _json_body(request)
        try:
            return await run_in_threadpool(lambda: get_store().revert_proposal(user["user_id"], str(body.get("id") or "")))
        except Exception as exc:
            return _map_exception(exc)

    @app.get("/api/notes")
    async def api_list_notes(user: Dict[str, Any] = Depends(require_user)):
        return {"notes": await run_in_threadpool(lambda: get_store().list_notes(user["user_id"]))}

    @app.post("/api/notes")
    async def api_add_note(request: Request, user: Dict[str, Any] = Depends(require_user)):
        body = await _json_body(request)

        def op():
            try:
                note = get_store().add_note(
                    user["user_id"],
                    str(body.get("text") or ""),
                    tag=str(body.get("tag") or "Note"),
                    chapter_id=str(body.get("chapter_id") or ""),
                    chapter_title=str(body.get("chapter_title") or "General"),
                    pinned=bool(body.get("pinned", False)),
                )
                return 201, note
            except Exception as exc:
                mapped = _map_exception(exc)
                return mapped.status_code, json_from_resp(mapped)

        return await _with_idempotency(request, user["user_id"], "/api/notes", op)

    @app.post("/api/notes/pin")
    async def api_pin_note(request: Request, user: Dict[str, Any] = Depends(require_user)):
        body = await _json_body(request)
        try:
            return await run_in_threadpool(lambda: get_store().toggle_note_pin(user["user_id"], str(body.get("id") or "")))
        except Exception as exc:
            return _map_exception(exc)

    @app.post("/api/notes/delete")
    async def api_delete_note(request: Request, user: Dict[str, Any] = Depends(require_user)):
        body = await _json_body(request)
        await run_in_threadpool(lambda: get_store().delete_note(user["user_id"], str(body.get("id") or "")))
        return {"ok": True}

    @app.get("/api/quizzes")
    async def api_list_quizzes(user: Dict[str, Any] = Depends(require_user)):
        return {"quizzes": await run_in_threadpool(lambda: get_store().list_quizzes(user["user_id"]))}

    @app.post("/api/quizzes/score")
    async def api_score_quiz(request: Request, user: Dict[str, Any] = Depends(require_user)):
        body = await _json_body(request)

        def op():
            try:
                saved = get_store().score_quiz(
                    user["user_id"],
                    str(body.get("id") or ""),
                    int(body.get("score") or 0),
                    int(body.get("total") or 0),
                )
                return 200, saved
            except Exception as exc:
                mapped = _map_exception(exc)
                return mapped.status_code, json_from_resp(mapped)

        return await _with_idempotency(request, user["user_id"], "/api/quizzes/score", op)

    @app.post("/api/quizzes/delete")
    async def api_delete_quiz(request: Request, user: Dict[str, Any] = Depends(require_user)):
        body = await _json_body(request)
        await run_in_threadpool(lambda: get_store().delete_quiz(user["user_id"], str(body.get("id") or "")))
        return {"ok": True}

    @app.get("/api/pomodoro")
    async def api_get_pomodoro(user: Dict[str, Any] = Depends(require_user)):
        return await run_in_threadpool(lambda: get_store().get_pomodoro(user["user_id"]))

    @app.post("/api/pomodoro/log")
    async def api_log_pomodoro(request: Request, user: Dict[str, Any] = Depends(require_user)):
        body = await _json_body(request)

        def op():
            entry = get_store().log_pomodoro_session(
                user["user_id"],
                str(body.get("chapter_title") or "Study Session"),
                int(body.get("minutes") or 25),
                chapter_id=str(body.get("chapter_id") or ""),
            )
            return 201, entry

        return await _with_idempotency(request, user["user_id"], "/api/pomodoro/log", op)

    @app.post("/api/pomodoro/settings")
    async def api_pomodoro_settings(request: Request, user: Dict[str, Any] = Depends(require_user)):
        body = await _json_body(request)
        return await run_in_threadpool(
            lambda: get_store().update_pomodoro_settings(user["user_id"], body.get("settings") or {})
        )

    @app.get("/api/search")
    async def api_search(q: str = "", limit: int = 6, user: Dict[str, Any] = Depends(require_user)):
        return await run_in_threadpool(lambda: get_store().search_all(user["user_id"], q, limit))

    @app.get("/api/cache/stats")
    async def api_cache_stats(user: Dict[str, Any] = Depends(require_user)):
        return await run_in_threadpool(lambda: get_store().ai_cache_stats(user["user_id"]))

    @app.post("/api/cache/clear")
    async def api_cache_clear(user: Dict[str, Any] = Depends(require_user)):
        await run_in_threadpool(lambda: get_store().clear_ai_cache(user["user_id"]))
        return {"ok": True}

    @app.post("/api/search/rebuild")
    async def api_search_rebuild(user: Dict[str, Any] = Depends(require_user)):
        return {"ok": True, "engine": "postgres"}

    @app.post("/api/diff")
    async def api_diff(request: Request, _user: Dict[str, Any] = Depends(require_user)):
        body = await _json_body(request)
        return compute_line_diff(str(body.get("old") or ""), str(body.get("new") or ""))

    @app.post("/api/pdf/parse")
    async def api_pdf_parse(request: Request, user: Dict[str, Any] = Depends(require_user)):
        ctype = (request.headers.get("content-type") or "").lower()
        collection_id: Optional[str] = None
        new_collection_title: Optional[str] = None
        attach_source = True
        try:
            if "application/json" in ctype:
                body = await _json_body(request)
                filename = _sanitize_label(str(body.get("filename") or "upload.pdf"), "upload.pdf")
                mode = str(body.get("mode") or "direct")
                persist = body.get("persist", True)
                pages_per = int(body.get("pages_per_chapter") or 3)
                lang = str(body.get("language") or "en-IN")
                collection_id = str(body.get("collection_id") or "").strip() or None
                new_collection_title = str(body.get("new_collection_title") or "").strip() or None
                if "attach_source" in body:
                    attach_source = bool(body.get("attach_source"))
                pdf_bytes = _decode_b64_payload(str(body.get("data_base64") or ""), MAX_PDF_BYTES, "PDF/Image")
            else:
                filename = _sanitize_label(unquote(request.headers.get("x-filename") or "upload.pdf"), "upload.pdf")
                mode = request.headers.get("x-mode") or "direct"
                persist = (request.headers.get("x-persist") or "1") != "0"
                pages_per = int(request.headers.get("x-pages-per-chapter") or 3)
                lang = unquote(request.headers.get("x-language") or "en-IN")
                collection_id = unquote(request.headers.get("x-collection-id") or "").strip() or None
                new_collection_title = unquote(request.headers.get("x-new-collection-title") or "").strip() or None
                if (request.headers.get("x-attach-source") or "").strip() in ("0", "false", "no"):
                    attach_source = False
                pdf_bytes = await request.body()
                if not pdf_bytes or len(pdf_bytes) > MAX_PDF_BYTES:
                    raise ValueError("Invalid or oversized PDF/image file.")

            mime_type = detect_doc_ai_mime(pdf_bytes)
            source_type = "image" if mime_type.startswith("image/") else "pdf"
            ocr_meta: Optional[Dict[str, Any]] = None
            if mime_type.startswith("image/"):
                try:
                    key = await run_in_threadpool(lambda: _require_user_sarvam_key(user["user_id"]))
                except MissingApiKeyError as key_err:
                    raise MissingApiKeyError(
                        "Image OCR requires your Sarvam API key. Add it in Settings to extract text from images."
                    ) from key_err
                vision = await run_in_threadpool(
                    lambda: _run_with_user_key(
                        key,
                        lambda: extract_with_vision_v2(
                            pdf_bytes,
                            filename=filename,
                            language=lang,
                            vision_model=DEFAULT_VISION_MODEL,
                        ),
                    )
                )
                draft_items = [{
                    "title": vision["title"],
                    "content": vision["markdown"],
                    "source_pages": "Vision OCR (Image)",
                    "source_type": "image",
                }]
                ocr_meta = {
                    "ocr_fallback": True,
                    "is_image": True,
                    "mime_type": mime_type,
                    "engine": vision.get("engine", "vision-v2"),
                    "model": vision.get("model", DEFAULT_VISION_MODEL),
                    "pages_read": int(vision.get("pages_read") or 1),
                    "page_modes": vision.get("page_modes") or ["scanned-vision"],
                }
            else:
                try:
                    pdf_res = await run_in_threadpool(lambda: extract_chapters_from_pdf_with_meta(pdf_bytes, filename=filename, pages_per_chapter=pages_per))
                    draft_items = [{"title": c.title, "content": c.content, "source_pages": c.source_pages, "source_type": "pdf"} for c in pdf_res["chapters"]]
                    if pdf_res.get("truncated"):
                        ocr_meta = {
                            "truncated": True,
                            "total_pages": pdf_res["total_pages"],
                            "processed_pages": pdf_res["processed_pages"],
                            "warning": pdf_res["warning"],
                        }
                except ValueError as pdf_err:
                    if "no selectable text found" not in str(pdf_err).lower():
                        raise
                    try:
                        key = await run_in_threadpool(lambda: _require_user_sarvam_key(user["user_id"]))
                    except MissingApiKeyError as key_err:
                        raise MissingApiKeyError(
                            "This PDF is scanned (no text layer). Add your Sarvam API key in Settings for automatic Vision OCR."
                        ) from key_err
                    vision = await run_in_threadpool(
                        lambda: _run_with_user_key(
                            key,
                            lambda: extract_with_vision_v2(
                                pdf_bytes,
                                filename=filename,
                                language=lang,
                                vision_model=DEFAULT_VISION_MODEL,
                            ),
                        )
                    )
                    pages_read = int(vision.get("pages_read") or 1)
                    draft_items = [{
                        "title": vision["title"],
                        "content": vision["markdown"],
                        "source_pages": f"Vision OCR ({pages_read}p)",
                        "source_type": "pdf",
                    }]
                    ocr_meta = {
                        "ocr_fallback": True,
                        "is_image": False,
                        "mime_type": mime_type,
                        "engine": vision.get("engine", "vision-v2"),
                        "model": vision.get("model", DEFAULT_VISION_MODEL),
                        "pages_read": pages_read,
                        "page_modes": vision.get("page_modes") or [],
                    }

            st = get_store()
            if not persist:
                payload = {"chapter_count": len(draft_items), "chapters": [{"title": c["title"], "content": c["content"], "sourcePages": c["source_pages"]} for c in draft_items]}
                return {**payload, **ocr_meta} if ocr_meta else payload

            stored_doc = None
            if attach_source and hasattr(st, "store_document"):
                combined_md = "\n\n---\n\n".join(c["content"] for c in draft_items)
                doc_res = await run_in_threadpool(
                    lambda: st.store_document(
                        user["user_id"],
                        pdf_bytes,
                        filename,
                        mime_type=mime_type,
                        source_kind="import",
                        extracted_text=combined_md,
                    )
                )
                stored_doc = doc_res["document"]

            if mode == "review":
                target_col = collection_id
                if new_collection_title and hasattr(st, "create_collection"):
                    new_col = await run_in_threadpool(lambda: st.create_collection(user["user_id"], new_collection_title))
                    target_col = new_col["id"]
                proposals = []
                for c in draft_items:
                    p_kwargs: Dict[str, Any] = {
                        "section_id": "pdf-imports",
                        "section_title": "PDF Imports",
                        "source": "doc-ai-vision" if ocr_meta else "pdf",
                    }
                    if target_col:
                        p_kwargs["collection_id"] = target_col
                    if stored_doc:
                        p_kwargs["source_document_id"] = stored_doc["id"]
                    proposals.append(st.propose_new_chapter(user["user_id"], c["title"], c["content"], **p_kwargs))
                payload = {"proposal_count": len(proposals), "proposals": proposals}
                if stored_doc:
                    payload["document"] = stored_doc
                return {**payload, **ocr_meta} if ocr_meta else payload

            if hasattr(st, "create_chapters_bulk"):
                b_kwargs: Dict[str, Any] = {"section_id": "pdf-imports", "section_title": "PDF Imports"}
                if collection_id:
                    b_kwargs["collection_id"] = collection_id
                if new_collection_title:
                    b_kwargs["new_collection_title"] = new_collection_title
                if source_type:
                    b_kwargs["source_type"] = source_type
                saved = await run_in_threadpool(
                    lambda: st.create_chapters_bulk(user["user_id"], draft_items, **b_kwargs)
                )
            else:
                saved = [
                    st.create_chapter(user["user_id"], c["title"], c["content"], section_id="pdf-imports", section_title="PDF Imports", source_pages=c["source_pages"])
                    for c in draft_items
                ]

            if stored_doc and hasattr(st, "attach_document_to_chapter"):
                for ch in saved:
                    await run_in_threadpool(lambda cid=ch["id"]: st.attach_document_to_chapter(user["user_id"], cid, stored_doc["id"]))
                    ch["attachmentCount"] = 1

            payload = {"chapter_count": len(saved), "chapters": saved}
            if stored_doc:
                payload["document"] = stored_doc
            return {**payload, **ocr_meta} if ocr_meta else payload
        except HTTPException:
            raise
        except Exception as exc:
            return _map_exception(exc)

    # ---- Sarvam AI Endpoints (Strictly BYOK per user) ----

    def _chapter_or_body(user_id: str, body: Dict[str, Any]):
        cid = str(body.get("chapter_id") or "").strip()
        if cid:
            ch = get_store().read_chapter(user_id, cid)
            return cid, ch["title"], ch["content"]
        return "", str(body.get("title") or "Untitled"), str(body.get("content") or "")

    @app.get("/api/ai/models")
    async def api_ai_models(refresh: int = 0, user: Dict[str, Any] = Depends(require_user)):
        try:
            key = await run_in_threadpool(lambda: _require_user_sarvam_key(user["user_id"]))
            return await run_in_threadpool(lambda: _run_with_user_key(key, lambda: list_token_factory_models(refresh=bool(refresh))))
        except MissingApiKeyError:
            return {"source": "curated", "models": TOKEN_FACTORY_MODELS, "cached": True}
        except HTTPException:
            raise
        except Exception as exc:
            return _map_exception(exc)

    @app.post("/api/ai/doc-ai/parse")
    async def api_doc_ai_parse(request: Request, user: Dict[str, Any] = Depends(require_user)):
        try:
            key = await run_in_threadpool(lambda: _require_user_sarvam_key(user["user_id"]))
            ctype = (request.headers.get("content-type") or "").lower()
            collection_id: Optional[str] = None
            new_collection_title: Optional[str] = None
            attach_source = True
            if "application/json" in ctype:
                body = await _json_body(request)
                filename = _sanitize_label(str(body.get("filename") or "upload.pdf"), "upload.pdf")
                lang = str(body.get("language") or "en-IN")
                doc_type = str(body.get("content_type") or "printed")
                collection_id = str(body.get("collection_id") or "").strip() or None
                new_collection_title = str(body.get("new_collection_title") or "").strip() or None
                if "attach_source" in body:
                    attach_source = bool(body.get("attach_source"))
                pdf_bytes = _decode_b64_payload(str(body.get("data_base64") or ""), MAX_PDF_BYTES, "PDF/Image")
            else:
                filename = _sanitize_label(unquote(request.headers.get("x-filename") or "upload.pdf"), "upload.pdf")
                lang = unquote(request.headers.get("x-language") or "en-IN")
                doc_type = unquote(request.headers.get("x-doc-type") or "printed")
                collection_id = unquote(request.headers.get("x-collection-id") or "").strip() or None
                new_collection_title = unquote(request.headers.get("x-new-collection-title") or "").strip() or None
                if (request.headers.get("x-attach-source") or "").strip() in ("0", "false", "no"):
                    attach_source = False
                pdf_bytes = await request.body()
                if not pdf_bytes or len(pdf_bytes) > MAX_PDF_BYTES:
                    raise ValueError("Invalid or oversized PDF/image file.")
            parsed = await run_in_threadpool(lambda: _run_with_user_key(key, lambda: parse_pdf_with_doc_ai(pdf_bytes, filename=filename, language=lang, content_type=doc_type)))
            st = get_store()
            if new_collection_title and hasattr(st, "create_collection"):
                col = await run_in_threadpool(lambda: st.create_collection(user["user_id"], new_collection_title))
                collection_id = col["id"]
            stored_doc = None
            if attach_source and hasattr(st, "store_document"):
                combined = "\n\n---\n\n".join(c["content"] for c in (parsed.get("chapters") or []))
                doc_res = await run_in_threadpool(
                    lambda: st.store_document(user["user_id"], pdf_bytes, filename, source_kind="import", extracted_text=combined)
                )
                stored_doc = doc_res["document"]
            proposals = []
            for c in (parsed.get("chapters") or []):
                p_kwargs: Dict[str, Any] = {"section_id": "pdf-imports", "section_title": "PDF Imports", "source": "doc-ai"}
                if collection_id:
                    p_kwargs["collection_id"] = collection_id
                if stored_doc:
                    p_kwargs["source_document_id"] = stored_doc["id"]
                proposals.append(st.propose_new_chapter(user["user_id"], c["title"], c["content"], **p_kwargs))
            out: Dict[str, Any] = {"proposal_count": len(proposals), "proposals": proposals}
            if stored_doc:
                out["document"] = stored_doc
            return out
        except HTTPException:
            raise
        except Exception as exc:
            return _map_exception(exc)

    @app.post("/api/ai/doc-ai/extract")
    async def api_doc_ai_extract(request: Request, user: Dict[str, Any] = Depends(require_user)):
        try:
            key = await run_in_threadpool(lambda: _require_user_sarvam_key(user["user_id"]))
            ctype = (request.headers.get("content-type") or "").lower()
            instructions: Optional[str] = None
            schema: Optional[Any] = None
            vision_model = DEFAULT_VISION_MODEL
            auto_orient = True
            collection_id: Optional[str] = None
            new_collection_title: Optional[str] = None
            attach_source = True
            if "application/json" in ctype:
                body = await _json_body(request)
                filename = _sanitize_label(str(body.get("filename") or "upload.png"), "upload.png")
                lang = str(body.get("language") or "en-IN")
                mode = str(body.get("mode") or "basic")
                collection_id = str(body.get("collection_id") or "").strip() or None
                new_collection_title = str(body.get("new_collection_title") or "").strip() or None
                if "attach_source" in body:
                    attach_source = bool(body.get("attach_source"))
                if body.get("vision_model"):
                    vision_model = str(body.get("vision_model")).strip()
                raw_instr = body.get("instructions")
                if isinstance(raw_instr, str) and raw_instr.strip():
                    instructions = raw_instr
                raw_schema = body.get("schema")
                if raw_schema is not None and str(raw_schema).strip() != "":
                    schema = raw_schema
                if "auto_orient" in body:
                    auto_orient = bool(body.get("auto_orient"))
                file_bytes = _decode_b64_payload(str(body.get("data_base64") or ""), MAX_EXTRACT_BYTES, "Image/PDF")
            else:
                filename = _sanitize_label(unquote(request.headers.get("x-filename") or "upload.png"), "upload.png")
                lang = unquote(request.headers.get("x-language") or "en-IN")
                mode = unquote(request.headers.get("x-extract-mode") or "basic")
                collection_id = unquote(request.headers.get("x-collection-id") or "").strip() or None
                new_collection_title = unquote(request.headers.get("x-new-collection-title") or "").strip() or None
                if (request.headers.get("x-attach-source") or "").strip() in ("0", "false", "no"):
                    attach_source = False
                hdr_vmodel = unquote(request.headers.get("x-vision-model") or "").strip()
                if hdr_vmodel:
                    vision_model = hdr_vmodel
                hdr_instr = unquote(request.headers.get("x-instructions") or "").strip()
                if hdr_instr:
                    instructions = hdr_instr
                hdr_schema = unquote(request.headers.get("x-schema") or "").strip()
                if hdr_schema:
                    schema = hdr_schema
                if request.headers.get("x-auto-orient") in ("0", "false", "no"):
                    auto_orient = False
                file_bytes = await request.body()
                if not file_bytes or len(file_bytes) > MAX_EXTRACT_BYTES:
                    raise ValueError("Invalid or oversized file (max 15 MB).")

            if mode == "vision":
                extracted = await run_in_threadpool(
                    lambda: _run_with_user_key(
                        key,
                        lambda: extract_with_vision_v2(
                            file_bytes,
                            filename=filename,
                            language=lang,
                            vision_model=vision_model,
                            instructions=instructions,
                            auto_orient=auto_orient,
                        ),
                    )
                )
            else:
                extracted = await run_in_threadpool(
                    lambda: _run_with_user_key(
                        key,
                        lambda: extract_with_doc_ai(
                            file_bytes,
                            filename=filename,
                            language=lang,
                            mode=mode,
                            instructions=instructions,
                            schema=schema,
                            auto_orient=auto_orient,
                        ),
                    )
                )
            st = get_store()
            if new_collection_title and hasattr(st, "create_collection"):
                col = await run_in_threadpool(lambda: st.create_collection(user["user_id"], new_collection_title))
                collection_id = col["id"]
            stored_doc = None
            if attach_source and hasattr(st, "store_document"):
                doc_res = await run_in_threadpool(
                    lambda: st.store_document(
                        user["user_id"],
                        file_bytes,
                        filename,
                        mime_type=extracted.get("mime_type") or "",
                        source_kind="import",
                        extracted_text=extracted["markdown"],
                    )
                )
                stored_doc = doc_res["document"]
            p_kwargs: Dict[str, Any] = {
                "section_id": "extracted-scans",
                "section_title": "Extracted Scans",
                "source": "doc-ai-vision" if mode == "vision" else "doc-ai-extract",
            }
            if collection_id:
                p_kwargs["collection_id"] = collection_id
            if stored_doc:
                p_kwargs["source_document_id"] = stored_doc["id"]
            proposal = await run_in_threadpool(
                lambda: st.propose_new_chapter(
                    user["user_id"],
                    extracted["title"],
                    extracted["markdown"],
                    **p_kwargs,
                )
            )
            out: Dict[str, Any] = {
                "proposal_count": 1,
                "proposals": [proposal],
                "job_id": extracted["job_id"],
                "engine": extracted.get("engine", "doc-ai-extract"),
                "model": extracted["model"],
                "mode": extracted["mode"],
                "mime_type": extracted["mime_type"],
                "language_code": extracted["language_code"],
                "pages_read": extracted.get("pages_read"),
                "page_modes": extracted.get("page_modes"),
                "page_coverage": extracted.get("page_coverage"),
                "formula_flags": extracted.get("formula_flags"),
                "avg_confidence": extracted["avg_confidence"],
                "field_annotations": extracted["field_annotations"],
                "result": extracted["result"],
                "annotations": extracted["annotations"],
                "source_map": extracted.get("source_map"),
                "usage": extracted.get("usage"),
                "generated_schema": extracted.get("generated_schema"),
            }
            if stored_doc:
                out["document"] = stored_doc
            return out
        except HTTPException:
            raise
        except Exception as exc:
            return _map_exception(exc)

    @app.post("/api/ai/quiz")
    async def api_ai_quiz(request: Request, user: Dict[str, Any] = Depends(require_user)):
        body = await _json_body(request)
        try:
            key = await run_in_threadpool(lambda: _require_user_sarvam_key(user["user_id"]))
            cid, title, content = await run_in_threadpool(lambda: _chapter_or_body(user["user_id"], body))
            quiz = await run_in_threadpool(
                lambda: _run_with_user_key(
                    key,
                    lambda: generate_quiz(
                        title, content,
                        num_questions=int(body.get("num_questions") or 5),
                        language=str(body.get("language") or "en-IN"),
                        model=body.get("model"),
                    ),
                )
            )
            saved = await run_in_threadpool(lambda: get_store().save_quiz(user["user_id"], quiz["title"], quiz["questions"], chapter_id=cid))
            return saved
        except HTTPException:
            raise
        except Exception as exc:
            return _map_exception(exc)

    @app.post("/api/ai/propose-edit")
    async def api_ai_propose_edit(request: Request, user: Dict[str, Any] = Depends(require_user)):
        body = await _json_body(request)
        try:
            key = await run_in_threadpool(lambda: _require_user_sarvam_key(user["user_id"]))
            cid, title, content = await run_in_threadpool(lambda: _chapter_or_body(user["user_id"], body))
            proposal_data = await run_in_threadpool(
                lambda: _run_with_user_key(
                    key,
                    lambda: propose_chapter_edit(title, content, str(body.get("instruction") or ""), model=body.get("model")),
                )
            )
            if cid:
                return await run_in_threadpool(
                    lambda: get_store().propose_chapter_edit(
                        user["user_id"], cid, proposal_data["proposed_content"],
                        proposal_data["summary"], proposal_data.get("rationale", ""),
                        kind="edit", source="sarvam", base_sha256=proposal_data.get("base_sha256"),
                    )
                )
            return proposal_data
        except HTTPException:
            raise
        except Exception as exc:
            return _map_exception(exc)

    @app.get("/api/ai/translate/languages")
    async def api_ai_translate_languages(_user: Dict[str, Any] = Depends(require_user)):
        return get_translation_capabilities()

    @app.post("/api/ai/translate")
    async def api_ai_translate(request: Request, user: Dict[str, Any] = Depends(require_user)):
        body = await _json_body(request)
        try:
            uid = user["user_id"]
            st = get_store()
            cid, title, content = await run_in_threadpool(lambda: _chapter_or_body(uid, body))
            target_language = str(body.get("target_language") or "hi-IN")
            source_language = str(body.get("source_language") or "auto")
            style = str(body.get("style") or "formal")
            model_opt = str(body.get("model") or "").strip() or None
            numerals_format = str(body.get("numerals_format") or "").strip() or None
            output_script = str(body.get("output_script") or "").strip() or None
            preserve_markdown = bool(body.get("preserve_markdown", True))
            force_refresh = bool(body.get("force_refresh", False))
            plan_only = bool(body.get("plan_only", False))
            assemble_only = bool(body.get("assemble_only", False))
            raw_chunk_index = body.get("chunk_index")
            chunk_index = int(raw_chunk_index) if raw_chunk_index is not None else None

            if plan_only:
                return await run_in_threadpool(
                    lambda: translate_chapter(
                        title, content,
                        target_language=target_language,
                        source_language=source_language,
                        style=style,
                        model=model_opt,
                        numerals_format=numerals_format,
                        output_script=output_script,
                        preserve_markdown=preserve_markdown,
                        plan_only=True,
                    )
                )

            if assemble_only:
                seg_dict = body.get("translated_segments")
                if not isinstance(seg_dict, dict):
                    raise ValueError("translated_segments object is required for assemble_only.")
                res = await run_in_threadpool(
                    lambda: assemble_translated_document(
                        title, content, seg_dict,
                        target_language=target_language,
                        source_language_code=str(body.get("source_language_code") or source_language or "en-IN"),
                        style=style,
                        model=model_opt,
                        numerals_format=numerals_format,
                        output_script=output_script,
                        preserve_markdown=preserve_markdown,
                    )
                )
            else:
                key = await run_in_threadpool(lambda: _require_user_sarvam_key(uid))
                res = await run_in_threadpool(
                    lambda: _run_with_user_key_and_cache(
                        st, uid, key,
                        lambda: translate_chapter(
                            title, content,
                            target_language=target_language,
                            source_language=source_language,
                            style=style,
                            model=model_opt,
                            numerals_format=numerals_format,
                            output_script=output_script,
                            preserve_markdown=preserve_markdown,
                            chunk_index=chunk_index,
                            force_refresh=force_refresh,
                        ),
                    )
                )
            if body.get("create_pr") and cid and chunk_index is None:
                return await run_in_threadpool(
                    lambda: st.propose_chapter_edit(
                        uid, cid, res["proposed_content"],
                        res["summary"], res.get("rationale", ""),
                        kind="translation", source="sarvam-translate", base_sha256=res.get("base_sha256"),
                    )
                )
            return res
        except HTTPException:
            raise
        except Exception as exc:
            return _map_exception(exc)

    @app.post("/api/ai/explain")
    async def api_ai_explain(request: Request, user: Dict[str, Any] = Depends(require_user)):
        body = await _json_body(request)
        try:
            key = await run_in_threadpool(lambda: _require_user_sarvam_key(user["user_id"]))
            _cid, title, content = await run_in_threadpool(lambda: _chapter_or_body(user["user_id"], body))
            return await run_in_threadpool(
                lambda: _run_with_user_key(
                    key,
                    lambda: explain_chapter(
                        title, content,
                        language=str(body.get("language") or "hi-IN"),
                        focus=str(body.get("focus") or ""),
                        model=body.get("model"),
                        force_refresh=bool(body.get("force_refresh", False)),
                    ),
                )
            )
        except HTTPException:
            raise
        except Exception as exc:
            return _map_exception(exc)

    @app.post("/api/ai/tts")
    async def api_ai_tts(request: Request, user: Dict[str, Any] = Depends(require_user)):
        body = await _json_body(request)
        try:
            key = await run_in_threadpool(lambda: _require_user_sarvam_key(user["user_id"]))
            return await run_in_threadpool(
                lambda: _run_with_user_key_and_cache(
                    get_store(),
                    user["user_id"],
                    key,
                    lambda: synthesize_speech(
                        str(body.get("text") or ""),
                        language=str(body.get("language") or "en-IN"),
                        speaker=str(body.get("speaker") or ""),
                        pace=float(body.get("pace") or 1.0),
                        dict_id=str(body.get("dict_id") or ""),
                        codec=str(body.get("codec") or "mp3"),
                    ),
                )
            )
        except HTTPException:
            raise
        except Exception as exc:
            return _map_exception(exc)

    @app.post("/api/ai/tts-chunks")
    async def api_ai_tts_chunks(request: Request, _user: Dict[str, Any] = Depends(require_user)):
        body = await _json_body(request)
        chunks = chunk_text(str(body.get("text") or ""), limit=MAX_TTS_CHARS, strip_markdown=True)
        return {"count": len(chunks), "chunks": chunks}

    @app.post("/api/ai/grade-recall")
    async def api_ai_grade_recall(request: Request, user: Dict[str, Any] = Depends(require_user)):
        body = await _json_body(request)
        try:
            key = await run_in_threadpool(lambda: _require_user_sarvam_key(user["user_id"]))
            _cid, title, content = await run_in_threadpool(lambda: _chapter_or_body(user["user_id"], body))
            return await run_in_threadpool(
                lambda: _run_with_user_key(
                    key,
                    lambda: grade_spoken_answer(
                        title, content,
                        str(body.get("question") or ""),
                        str(body.get("answer") or body.get("spoken_answer") or ""),
                        language=str(body.get("language") or "en-IN"),
                        model=body.get("model"),
                    ),
                )
            )
        except HTTPException:
            raise
        except Exception as exc:
            return _map_exception(exc)

    @app.post("/api/ai/prism/classify-note")
    async def api_prism_classify(request: Request, user: Dict[str, Any] = Depends(require_user)):
        body = await _json_body(request)
        try:
            key = await run_in_threadpool(lambda: _require_user_sarvam_key(user["user_id"]))
            return await run_in_threadpool(lambda: _run_with_user_key(key, lambda: prism_classify_note(str(body.get("text") or ""))))
        except HTTPException:
            raise
        except Exception as exc:
            return _map_exception(exc)

    @app.post("/api/ai/prism/triage-chapter")
    async def api_prism_triage(request: Request, user: Dict[str, Any] = Depends(require_user)):
        body = await _json_body(request)
        try:
            key = await run_in_threadpool(lambda: _require_user_sarvam_key(user["user_id"]))
            _cid, title, content = await run_in_threadpool(lambda: _chapter_or_body(user["user_id"], body))
            return await run_in_threadpool(lambda: _run_with_user_key(key, lambda: prism_triage_chapter(title, content)))
        except HTTPException:
            raise
        except Exception as exc:
            return _map_exception(exc)

    @app.post("/api/ai/prism/review-pr")
    async def api_prism_review_pr(request: Request, user: Dict[str, Any] = Depends(require_user)):
        body = await _json_body(request)
        try:
            key = await run_in_threadpool(lambda: _require_user_sarvam_key(user["user_id"]))
            pr_id = str(body.get("id") or body.get("proposal_id") or "").strip()
            if pr_id:
                pr = await run_in_threadpool(lambda: get_store().get_proposal(user["user_id"], pr_id))
                summary, rationale, rows = pr["summary"], pr["rationale"], (pr.get("diff") or {}).get("rows") or []
            else:
                summary = str(body.get("summary") or "")
                rationale = str(body.get("rationale") or "")
                rows = body.get("diff_rows") or []
            return await run_in_threadpool(lambda: _run_with_user_key(key, lambda: prism_review_proposal(summary, rationale, rows)))
        except HTTPException:
            raise
        except Exception as exc:
            return _map_exception(exc)

    @app.post("/api/ai/voice-tutor")
    async def api_voice_tutor(request: Request, user: Dict[str, Any] = Depends(require_user)):
        body = await _json_body(request)
        try:
            key = await run_in_threadpool(lambda: _require_user_sarvam_key(user["user_id"]))
            _cid, title, content = await run_in_threadpool(lambda: _chapter_or_body(user["user_id"], body))
            return await run_in_threadpool(
                lambda: _run_with_user_key_and_cache(
                    get_store(),
                    user["user_id"],
                    key,
                    lambda: voice_tutor_turn(
                        title, content,
                        str(body.get("user_text") or body.get("message") or ""),
                        history=body.get("history") or [],
                        language=str(body.get("language") or "en-IN"),
                        model=body.get("model"),
                        synthesize=bool(body.get("synthesize", body.get("speak", True))),
                        speaker=str(body.get("speaker") or "") or None,
                        pace=float(body.get("pace") or 1.0),
                        dict_id=str(body.get("dict_id") or "") or None,
                    ),
                )
            )
        except HTTPException:
            raise
        except Exception as exc:
            return _map_exception(exc)

    @app.get("/api/ai/studio/pronunciations")
    async def api_list_pronunciations(user: Dict[str, Any] = Depends(require_user)):
        try:
            key = await run_in_threadpool(lambda: _require_user_sarvam_key(user["user_id"]))
            return await run_in_threadpool(lambda: _run_with_user_key(key, list_pronunciation_dicts))
        except HTTPException:
            raise
        except Exception as exc:
            return _map_exception(exc)

    @app.post("/api/ai/studio/pronunciations")
    async def api_create_pronunciation(request: Request, user: Dict[str, Any] = Depends(require_user)):
        body = await _json_body(request)
        try:
            key = await run_in_threadpool(lambda: _require_user_sarvam_key(user["user_id"]))
            return await run_in_threadpool(
                lambda: _run_with_user_key(
                    key,
                    lambda: create_pronunciation_dict(
                        str(body.get("language") or body.get("language_code") or "hi-IN"),
                        body.get("pronunciations") or body.get("entries") or {},
                    ),
                )
            )
        except HTTPException:
            raise
        except Exception as exc:
            return _map_exception(exc)

    @app.post("/api/ai/studio/pronunciations/delete")
    async def api_delete_pronunciation(request: Request, user: Dict[str, Any] = Depends(require_user)):
        body = await _json_body(request)
        try:
            key = await run_in_threadpool(lambda: _require_user_sarvam_key(user["user_id"]))
            return await run_in_threadpool(lambda: _run_with_user_key(key, lambda: delete_pronunciation_dict(str(body.get("dict_id") or ""))))
        except HTTPException:
            raise
        except Exception as exc:
            return _map_exception(exc)

    @app.post("/api/ai/identify")
    async def api_identify(request: Request, user: Dict[str, Any] = Depends(require_user)):
        body = await _json_body(request)
        try:
            key = await run_in_threadpool(lambda: _require_user_sarvam_key(user["user_id"]))
            cid = str(body.get("chapter_id") or "").strip()
            text = str(body.get("text") or "")
            res = await run_in_threadpool(lambda: _run_with_user_key(key, lambda: identify_text_language(text)))
            if cid:
                await run_in_threadpool(lambda: get_store().set_chapter_language(user["user_id"], cid, res.get("language_label", "")))
            return res
        except HTTPException:
            raise
        except Exception as exc:
            return _map_exception(exc)

    @app.post("/api/ai/transliterate")
    async def api_transliterate(request: Request, user: Dict[str, Any] = Depends(require_user)):
        body = await _json_body(request)
        try:
            key = await run_in_threadpool(lambda: _require_user_sarvam_key(user["user_id"]))
            return await run_in_threadpool(
                lambda: _run_with_user_key(
                    key,
                    lambda: transliterate_text(
                        str(body.get("text") or ""),
                        source_language=str(body.get("source_language") or "auto"),
                        target_language=str(body.get("target_language") or "hi-IN"),
                    ),
                )
            )
        except HTTPException:
            raise
        except Exception as exc:
            return _map_exception(exc)

    @app.post("/api/ai/stt")
    async def api_stt(request: Request, user: Dict[str, Any] = Depends(require_user)):
        try:
            key = await run_in_threadpool(lambda: _require_user_sarvam_key(user["user_id"]))
            ctype = (request.headers.get("content-type") or "").lower()
            if "application/json" in ctype:
                body = await _json_body(request)
                filename = _sanitize_label(str(body.get("filename") or "audio.webm"), "audio.webm")
                lang = str(body.get("language") or "auto")
                mode = str(body.get("mode") or "transcribe")
                audio_bytes = _decode_b64_payload(str(body.get("data_base64") or ""), MAX_AUDIO_BYTES, "Audio")
            else:
                filename = _sanitize_label(unquote(request.headers.get("x-filename") or "audio.webm"), "audio.webm")
                lang = unquote(request.headers.get("x-language") or "auto")
                mode = unquote(request.headers.get("x-mode") or "transcribe")
                audio_bytes = await request.body()
                if not audio_bytes or len(audio_bytes) > MAX_AUDIO_BYTES:
                    raise ValueError("Invalid or oversized audio file.")
            return await run_in_threadpool(lambda: _run_with_user_key(key, lambda: transcribe_audio(audio_bytes, filename=filename, language=lang, mode=mode)))
        except HTTPException:
            raise
        except Exception as exc:
            return _map_exception(exc)

    @app.post("/api/ai/dictate")
    async def api_dictate(request: Request, user: Dict[str, Any] = Depends(require_user)):
        try:
            key = await run_in_threadpool(lambda: _require_user_sarvam_key(user["user_id"]))
            ctype = (request.headers.get("content-type") or "").lower()
            if "application/json" in ctype:
                body = await _json_body(request)
                filename = _sanitize_label(str(body.get("filename") or "note.webm"), "note.webm")
                lang = str(body.get("language") or "auto")
                cleanup = str(body.get("style_preset") or body.get("cleanup") or "clean")
                cid = str(body.get("chapter_id") or "").strip()
                audio_bytes = _decode_b64_payload(str(body.get("data_base64") or ""), MAX_AUDIO_BYTES, "Audio")
            else:
                filename = _sanitize_label(unquote(request.headers.get("x-filename") or "note.webm"), "note.webm")
                lang = unquote(request.headers.get("x-language") or "auto")
                cleanup = unquote(request.headers.get("x-preset") or request.headers.get("x-cleanup") or "clean")
                cid = unquote(request.headers.get("x-chapter-id") or "").strip()
                audio_bytes = await request.body()
                if not audio_bytes or len(audio_bytes) > MAX_AUDIO_BYTES:
                    raise ValueError("Invalid or oversized audio file.")
            ch_content = ""
            if cid:
                ch_content = (await run_in_threadpool(lambda: get_store().read_chapter(user["user_id"], cid)))["content"]
            return await run_in_threadpool(
                lambda: _run_with_user_key(
                    key,
                    lambda: dictate_study_note(audio_bytes, filename=filename, language=lang, style_preset=cleanup, chapter_content=ch_content),
                )
            )
        except HTTPException:
            raise
        except Exception as exc:
            return _map_exception(exc)

    # ---- AI Learning Workspace Endpoints (Strictly User-Scoped & BYOK) ----

    @app.get("/api/learning/dashboard")
    async def api_learning_dashboard(user: Dict[str, Any] = Depends(require_user)):
        try:
            return await run_in_threadpool(lambda: get_store().get_learning_dashboard(user["user_id"]))
        except Exception as exc:
            return _map_exception(exc)

    @app.get("/api/learning/chapter/{chapter_id}")
    async def api_learning_chapter_workspace(chapter_id: str, user: Dict[str, Any] = Depends(require_user)):
        try:
            uid = user["user_id"]
            st = get_store()

            def build():
                ch = st.read_chapter(uid, chapter_id)
                topics = st.list_topics(uid, chapter_id=chapter_id)
                materials = st.list_learning_materials(uid, chapter_id)
                flashcards = st.list_flashcards(uid, chapter_id=chapter_id)
                assessments = st.list_assessments(uid, chapter_id=chapter_id)
                doc_val = learning_engine.validate_document_text(ch["content"], ch["title"])
                warnings = learning_engine.validate_extracted_structure(topics, ch["content"]) if topics else doc_val["warnings"]
                all_topics = st.list_topics(uid)
                chapters_map = {c["id"]: c.get("title", "") for c in st.list_chapters(uid)}
                duplicates = [
                    d for d in learning_engine.detect_duplicate_questions(
                        [{**t, "chapterTitle": chapters_map.get(t.get("chapterId"), "")} for t in all_topics if t.get("kind") in ("question", "subquestion")]
                    )
                    if d["first"]["chapterId"] == chapter_id or d["second"]["chapterId"] == chapter_id
                ]
                return {
                    "chapter": {
                        "id": ch["id"],
                        "title": ch["title"],
                        "sourcePages": ch.get("sourcePages", ""),
                        "base_sha256": ch.get("base_sha256", ""),
                    },
                    "topics": topics,
                    "materials": materials,
                    "flashcards": flashcards,
                    "assessments": assessments,
                    "validation": {
                        "warnings": warnings,
                        "datasets": doc_val["datasets"],
                        "tables_count": doc_val["tables_count"],
                        "formulas_count": doc_val["formulas_count"],
                    },
                    "duplicateQuestions": duplicates,
                }

            return await run_in_threadpool(build)
        except Exception as exc:
            return _map_exception(exc)

    @app.post("/api/learning/chapters/{chapter_id}/extract-structure")
    async def api_learning_extract_structure(chapter_id: str, request: Request, user: Dict[str, Any] = Depends(require_user)):
        body = await _json_body(request)
        try:
            uid = user["user_id"]
            st = get_store()
            use_ai = bool(body.get("use_ai", True))
            ch = await run_in_threadpool(lambda: st.read_chapter(uid, chapter_id))
            if use_ai:
                key = await run_in_threadpool(lambda: _require_user_sarvam_key(uid))
                extracted = await run_in_threadpool(
                    lambda: _run_with_user_key(
                        key,
                        lambda: learning_ai.extract_document_structure(ch["title"], ch["content"], model=body.get("model")),
                    )
                )
            else:
                extracted = await run_in_threadpool(lambda: learning_engine.extract_structure_heuristic(ch["title"], ch["content"]))
            saved_topics = await run_in_threadpool(lambda: st.replace_chapter_topics(uid, chapter_id, extracted["topics"]))
            return {
                "topics": saved_topics,
                "warnings": extracted.get("warnings") or [],
                "datasets": extracted.get("datasets") or [],
                "tables_count": extracted.get("tables_count", 0),
                "formulas_count": extracted.get("formulas_count", 0),
                "engine": extracted.get("engine", "heuristic"),
                "model": extracted.get("model"),
                "prompt_version": extracted.get("prompt_version"),
            }
        except HTTPException:
            raise
        except Exception as exc:
            return _map_exception(exc)

    @app.post("/api/learning/chapters/{chapter_id}/topics/approve")
    async def api_learning_approve_topics(chapter_id: str, user: Dict[str, Any] = Depends(require_user)):
        try:
            topics = await run_in_threadpool(lambda: get_store().approve_chapter_topics(user["user_id"], chapter_id))
            return {"topics": topics}
        except Exception as exc:
            return _map_exception(exc)

    @app.post("/api/learning/chapters/{chapter_id}/topics")
    async def api_learning_create_topic(chapter_id: str, request: Request, user: Dict[str, Any] = Depends(require_user)):
        body = await _json_body(request)
        try:
            created = await run_in_threadpool(lambda: get_store().create_topic(user["user_id"], chapter_id, body))
            return JSONResponse(status_code=201, content=created)
        except Exception as exc:
            return _map_exception(exc)

    @app.put("/api/learning/topics/{topic_id}")
    async def api_learning_update_topic(topic_id: str, request: Request, user: Dict[str, Any] = Depends(require_user)):
        body = await _json_body(request)
        try:
            updated = await run_in_threadpool(lambda: get_store().update_topic(user["user_id"], topic_id, body))
            return updated
        except Exception as exc:
            return _map_exception(exc)

    @app.delete("/api/learning/topics/{topic_id}")
    async def api_learning_delete_topic(topic_id: str, user: Dict[str, Any] = Depends(require_user)):
        try:
            await run_in_threadpool(lambda: get_store().delete_topic(user["user_id"], topic_id))
            return {"ok": True}
        except Exception as exc:
            return _map_exception(exc)

    @app.post("/api/learning/validate-math")
    async def api_learning_validate_math(request: Request, _user: Dict[str, Any] = Depends(require_user)):
        body = await _json_body(request)
        try:
            if body.get("classes") and body.get("frequencies"):
                classes = [(float(c[0]), float(c[1])) for c in body["classes"]]
                freqs = [float(f) for f in body["frequencies"]]
                return learning_engine.compute_grouped_statistics(classes, freqs)
            if body.get("expression"):
                val = learning_engine.safe_eval_expression(str(body["expression"]))
                res: Dict[str, Any] = {"expression": str(body["expression"]), "result": val, "verified_by": "python-deterministic"}
                if body.get("claimed") is not None:
                    res["check"] = learning_engine.verify_numerical_claim(val, float(body["claimed"]), float(body.get("tolerance") or 0.05))
                return res
            nums = [float(v) for v in (body.get("numbers") or [])]
            stats = learning_engine.compute_statistics(nums)
            if body.get("claimed") is not None and body.get("operation"):
                op_res = learning_engine.compute_operation(str(body["operation"]), numbers=nums)
                expected = op_res["expected_value"]
                stats["check"] = learning_engine.verify_numerical_claim(float(expected), float(body["claimed"]), float(body.get("tolerance") or 0.05))
                stats["operation"] = op_res.get("operation")
            return stats
        except Exception as exc:
            return _map_exception(exc)

    @app.get("/api/learning/topics/{topic_id}/pack")
    async def api_learning_get_pack(topic_id: str, language: str = "en-IN", user: Dict[str, Any] = Depends(require_user)):
        try:
            pack = await run_in_threadpool(lambda: get_store().get_learning_material(user["user_id"], topic_id, language=language))
            return {"pack": pack}
        except Exception as exc:
            return _map_exception(exc)

    @app.post("/api/learning/topics/{topic_id}/generate-pack")
    async def api_learning_generate_pack(topic_id: str, request: Request, user: Dict[str, Any] = Depends(require_user)):
        body = await _json_body(request)
        try:
            uid = user["user_id"]
            st = get_store()
            language = str(body.get("language") or "en-IN")
            force_refresh = bool(body.get("force_refresh", False))
            topic = await run_in_threadpool(lambda: st.get_topic(uid, topic_id))
            ch = await run_in_threadpool(lambda: st.read_chapter(uid, topic["chapterId"]))
            source_sha = ch.get("base_sha256") or ""

            if not force_refresh:
                cached = await run_in_threadpool(lambda: st.get_learning_material(uid, topic_id, language=language))
                if cached and cached.get("sourceSha256") == source_sha and cached.get("promptVersion") == learning_ai.PROMPT_VERSION:
                    return {**cached, "cached": True}

            key = await run_in_threadpool(lambda: _require_user_sarvam_key(uid))
            gen = await run_in_threadpool(
                lambda: _run_with_user_key(
                    key,
                    lambda: learning_ai.generate_topic_learning_pack(
                        ch["title"], ch["content"], topic, language=language, model=body.get("model"),
                    ),
                )
            )
            saved = await run_in_threadpool(
                lambda: st.save_learning_material(
                    uid, ch["id"], topic_id,
                    language=language,
                    model=gen["model"],
                    prompt_version=gen["prompt_version"],
                    source_sha256=source_sha,
                    material=gen["material"],
                )
            )
            return {**saved, "cached": False}
        except HTTPException:
            raise
        except Exception as exc:
            return _map_exception(exc)

    @app.post("/api/learning/chapters/{chapter_id}/flashcards/generate")
    async def api_learning_generate_flashcards(chapter_id: str, request: Request, user: Dict[str, Any] = Depends(require_user)):
        body = await _json_body(request)
        try:
            uid = user["user_id"]
            st = get_store()
            ch = await run_in_threadpool(lambda: st.read_chapter(uid, chapter_id))
            topic_id = str(body.get("topic_id") or "").strip() or None
            topic = await run_in_threadpool(lambda: st.get_topic(uid, topic_id)) if topic_id else None
            key = await run_in_threadpool(lambda: _require_user_sarvam_key(uid))
            gen = await run_in_threadpool(
                lambda: _run_with_user_key(
                    key,
                    lambda: learning_ai.generate_flashcards(
                        ch["title"], ch["content"], topic=topic,
                        count=int(body.get("count") or 8),
                        language=str(body.get("language") or "en-IN"),
                        model=body.get("model"),
                    ),
                )
            )
            saved = await run_in_threadpool(
                lambda: st.create_flashcards_bulk(uid, chapter_id, gen["cards"], topic_id=topic_id)
            )
            return {"cards": saved, "count": len(saved), "model": gen["model"], "prompt_version": gen["prompt_version"]}
        except HTTPException:
            raise
        except Exception as exc:
            return _map_exception(exc)

    @app.get("/api/learning/flashcards")
    async def api_learning_list_flashcards(
        chapter_id: str = "",
        topic_id: str = "",
        due_only: int = 0,
        status: str = "",
        user: Dict[str, Any] = Depends(require_user),
    ):
        try:
            cards = await run_in_threadpool(
                lambda: get_store().list_flashcards(
                    user["user_id"],
                    chapter_id=chapter_id or None,
                    topic_id=topic_id or None,
                    due_only=bool(due_only),
                    status=status or None,
                )
            )
            return {"cards": cards}
        except Exception as exc:
            return _map_exception(exc)

    @app.post("/api/learning/flashcards")
    async def api_learning_create_flashcard(request: Request, user: Dict[str, Any] = Depends(require_user)):
        body = await _json_body(request)
        try:
            chapter_id = str(body.get("chapter_id") or "").strip()
            if not chapter_id:
                raise ValueError("chapter_id is required.")
            saved = await run_in_threadpool(
                lambda: get_store().create_flashcards_bulk(user["user_id"], chapter_id, [body], topic_id=body.get("topic_id") or None)
            )
            if not saved:
                raise ValueError("Flashcard front and back text are required.")
            return JSONResponse(status_code=201, content=saved[0])
        except Exception as exc:
            return _map_exception(exc)

    @app.post("/api/learning/flashcards/{card_id}/review")
    async def api_learning_review_flashcard(card_id: str, request: Request, user: Dict[str, Any] = Depends(require_user)):
        body = await _json_body(request)
        try:
            rating = str(body.get("rating") or "").strip().lower()
            return await run_in_threadpool(lambda: get_store().review_flashcard(user["user_id"], card_id, rating))
        except Exception as exc:
            return _map_exception(exc)

    @app.delete("/api/learning/flashcards/{card_id}")
    async def api_learning_delete_flashcard(card_id: str, user: Dict[str, Any] = Depends(require_user)):
        try:
            await run_in_threadpool(lambda: get_store().delete_flashcard(user["user_id"], card_id))
            return {"ok": True}
        except Exception as exc:
            return _map_exception(exc)

    @app.post("/api/learning/assessments/generate")
    async def api_learning_generate_assessment(request: Request, user: Dict[str, Any] = Depends(require_user)):
        body = await _json_body(request)
        try:
            uid = user["user_id"]
            st = get_store()
            mode = str(body.get("mode") or "quiz")
            chapter_id = str(body.get("chapter_id") or "").strip()
            if not chapter_id:
                chs = await run_in_threadpool(lambda: st.list_chapters(uid))
                if not chs:
                    raise ValueError("Upload or create a chapter first.")
                chapter_id = chs[0]["id"]
            ch = await run_in_threadpool(lambda: st.read_chapter(uid, chapter_id))
            ch_topics = await run_in_threadpool(lambda: st.list_topics(uid, chapter_id=chapter_id))
            if mode == "weak_topics":
                weak = [t for t in ch_topics if t.get("masteryStatus") == "weak"]
                if not weak:
                    all_weak = [t for t in (await run_in_threadpool(lambda: st.list_topics(uid))) if t.get("masteryStatus") == "weak"]
                    if all_weak:
                        weak = all_weak
                        chapter_id = weak[0]["chapterId"]
                        ch = await run_in_threadpool(lambda: st.read_chapter(uid, chapter_id))
                target_topics = weak or ch_topics
            else:
                target_topics = ch_topics

            key = await run_in_threadpool(lambda: _require_user_sarvam_key(uid))
            gen = await run_in_threadpool(
                lambda: _run_with_user_key(
                    key,
                    lambda: learning_ai.generate_assessment(
                        ch["title"], ch["content"],
                        topics=target_topics,
                        mode=mode,
                        difficulty=str(body.get("difficulty") or "medium"),
                        num_mcq=int(body.get("num_mcq") if body.get("num_mcq") is not None else 4),
                        num_short=int(body.get("num_short") if body.get("num_short") is not None else 2),
                        num_long=int(body.get("num_long") if body.get("num_long") is not None else 0),
                        num_numerical=int(body.get("num_numerical") if body.get("num_numerical") is not None else 0),
                        total_marks=body.get("total_marks"),
                        time_limit_min=int(body.get("time_limit_min") if body.get("time_limit_min") is not None else 25),
                        language=str(body.get("language") or "en-IN"),
                        model=body.get("model"),
                    ),
                )
            )
            saved = await run_in_threadpool(lambda: st.save_assessment(uid, chapter_id, gen))
            return saved
        except HTTPException:
            raise
        except Exception as exc:
            return _map_exception(exc)

    @app.get("/api/learning/assessments")
    async def api_learning_list_assessments(chapter_id: str = "", user: Dict[str, Any] = Depends(require_user)):
        try:
            items = await run_in_threadpool(lambda: get_store().list_assessments(user["user_id"], chapter_id=chapter_id or None))
            return {"assessments": items}
        except Exception as exc:
            return _map_exception(exc)

    @app.get("/api/learning/assessments/{assessment_id}")
    async def api_learning_get_assessment(assessment_id: str, user: Dict[str, Any] = Depends(require_user)):
        try:
            return await run_in_threadpool(lambda: get_store().get_assessment(user["user_id"], assessment_id))
        except Exception as exc:
            return _map_exception(exc)

    @app.delete("/api/learning/assessments/{assessment_id}")
    async def api_learning_delete_assessment(assessment_id: str, user: Dict[str, Any] = Depends(require_user)):
        try:
            await run_in_threadpool(lambda: get_store().delete_assessment(user["user_id"], assessment_id))
            return {"ok": True}
        except Exception as exc:
            return _map_exception(exc)

    @app.post("/api/learning/assessments/{assessment_id}/submit")
    async def api_learning_submit_assessment(assessment_id: str, request: Request, user: Dict[str, Any] = Depends(require_user)):
        body = await _json_body(request)
        try:
            uid = user["user_id"]
            st = get_store()
            asmt = await run_in_threadpool(lambda: st.get_assessment(uid, assessment_id))
            answers = body.get("answers") or {}
            ch = await run_in_threadpool(lambda: st.read_chapter(uid, asmt["chapterId"])) if asmt.get("chapterId") else {"title": asmt["title"], "content": ""}
            questions = asmt.get("questions") or []
            needs_ai = any(
                q.get("kind") in ("short", "long") and str(answers.get(q["id"]) or "").strip()
                for q in questions
            )
            user_key = await run_in_threadpool(lambda: _require_user_sarvam_key(uid)) if needs_ai else None

            def grade_all():
                from datetime import datetime, timezone
                results = []
                pending_events = []
                earned_total = 0.0
                possible_total = 0.0
                weak_labels = []
                for q in questions:
                    qid = q["id"]
                    ans = answers.get(qid)
                    kind = q.get("kind", "mcq")
                    if kind == "mcq":
                        res = learning_engine.grade_mcq_answer(q, ans)
                        ev_type = "mcq"
                    elif kind == "numerical":
                        res = learning_engine.grade_numerical_answer(q, ans)
                        ev_type = "numerical"
                    else:
                        if str(ans or "").strip() and user_key:
                            res = _run_with_user_key(
                                user_key,
                                lambda q=q, ans=ans: learning_ai.evaluate_descriptive_answer(
                                    ch["title"], ch["content"],
                                    q["prompt"], q.get("model_answer", ""), q.get("rubric_points") or [],
                                    str(ans), float(q.get("marks") or 5),
                                    language=asmt.get("language") or "en-IN",
                                    model=body.get("model"),
                                ),
                            )
                        else:
                            res = {
                                "kind": kind,
                                "marks_earned": 0.0,
                                "marks_possible": float(q.get("marks") or 5),
                                "score_pct": 0.0,
                                "verdict": "No answer submitted.",
                                "strengths": [],
                                "missed_points": q.get("rubric_points") or [],
                                "why_wrong_or_missing": "Answer box was left blank.",
                                "improved_answer": q.get("model_answer", ""),
                            }
                        ev_type = "descriptive"
                    earned_total += float(res["marks_earned"])
                    possible_total += float(res["marks_possible"])
                    if res["score_pct"] < 60.0 and q.get("topic_label"):
                        weak_labels.append(q["topic_label"])
                    results.append({
                        "questionId": qid,
                        "kind": kind,
                        "topicId": q.get("topic_id"),
                        "topicLabel": q.get("topic_label", ""),
                        **res,
                    })
                    pending_events.append({
                        "chapter_id": asmt.get("chapterId") or "",
                        "topic_id": q.get("topic_id") or None,
                        "event_type": ev_type,
                        "score_pct": float(res["score_pct"]),
                        "marks_earned": float(res["marks_earned"]),
                        "marks_possible": float(res["marks_possible"]),
                        "meta": {"assessment_id": assessment_id, "question_id": qid},
                    })
                pct = round((earned_total / possible_total) * 100.0, 1) if possible_total > 0 else 0.0
                attempt = {
                    "submittedAt": datetime.now(timezone.utc).isoformat(),
                    "marksEarned": round(earned_total, 2),
                    "marksPossible": round(possible_total, 2),
                    "percent": pct,
                    "results": results,
                    "weakTopicLabels": sorted(set(weak_labels)),
                }
                saved = st.record_assessment_attempt(uid, assessment_id, attempt)
                for ev in pending_events:
                    st.record_learning_event(uid, **ev)
                return {"assessment": saved, "attempt": attempt}

            return await run_in_threadpool(grade_all)
        except HTTPException:
            raise
        except Exception as exc:
            return _map_exception(exc)

    @app.get("/api/learning/chapters/{chapter_id}/export-pack")
    async def api_learning_export_pack(chapter_id: str, user: Dict[str, Any] = Depends(require_user)):
        try:
            uid = user["user_id"]
            st = get_store()

            def build_md():
                ch = st.read_chapter(uid, chapter_id)
                topics = st.list_topics(uid, chapter_id=chapter_id)
                mats = {m["topicId"]: m for m in st.list_learning_materials(uid, chapter_id)}
                cards = st.list_flashcards(uid, chapter_id=chapter_id)
                val = learning_engine.validate_extracted_structure(topics, ch["content"])
                md = learning_engine.export_study_pack_markdown(ch, topics, mats, cards, val)
                return {"filename": f"{ch['id']}-study-pack.md", "markdown": md}

            return await run_in_threadpool(build_md)
        except Exception as exc:
            return _map_exception(exc)

    # ---- Per-User Remote MCP (JSON-RPC 2.0 over HTTP, Bearer token) ----

    @app.post("/api/mcp")
    async def api_remote_mcp(request: Request, user: Dict[str, Any] = Depends(require_user)):
        body = await _json_body(request)
        uid = user["user_id"]
        reply = await run_in_threadpool(
            lambda: handle_mcp_request(
                body,
                store=get_store(),
                user_id=uid,
                get_user_key=lambda: _require_user_sarvam_key(uid),
            )
        )
        if reply is None:
            return Response(status_code=204)
        return JSONResponse(status_code=200, content=reply)

    # ---- Static SPA ----

    @app.get("/{full_path:path}")
    async def serve_static(full_path: str):
        if full_path.startswith("api/"):
            return _error_response(404, "API route not found.")
        rel = (full_path or "index.html").lstrip("/")
        candidate = (STATIC_DIR / rel).resolve()
        if candidate.is_relative_to(STATIC_DIR.resolve()) and candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(STATIC_DIR / "index.html")

    return app


def json_from_resp(resp: JSONResponse) -> Dict[str, Any]:
    import json
    try:
        return json.loads(resp.body.decode("utf-8"))
    except Exception:
        return {"error": "Request failed."}


app = create_app()
