import hashlib
import json
import os
import re
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from auth import hash_password, verify_password
from crypto_vault import decrypt_secret, encrypt_secret, mask_last4
from diff_utils import compute_line_diff
from env_config import load_env
import learning_engine
import library_utils
from recall_store import ConflictError, DEFAULT_POMODORO_SETTINGS, NotFoundError, StoreError

SCHEMA_PATH = Path(__file__).resolve().parent / "db_schema.sql"
DEFAULT_SESSION_TTL_SEC = 7 * 24 * 3600
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class DuplicateEmailError(ConflictError):
    pass


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _sha256_text(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def _slugify(raw: str, fallback: str = "item") -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "-", (raw or "").strip().lower()).strip("-")
    return cleaned[:64] or fallback


def _uid(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def _word_stats(content: str) -> Tuple[int, int]:
    words = len(re.findall(r"\S+", content or ""))
    return words, max(1, (words + 199) // 200)


def _snippet_and_highlights(text: str, query: str, window: int = 160) -> Tuple[str, List[List[int]]]:
    src = re.sub(r"\s+", " ", (text or "").strip())
    if not src:
        return "", []
    terms = [t for t in re.split(r"\s+", (query or "").strip()) if len(t) >= 2]
    low = src.lower()
    first_idx = -1
    for term in terms:
        pos = low.find(term.lower())
        if pos != -1 and (first_idx == -1 or pos < first_idx):
            first_idx = pos
    if first_idx == -1:
        return src[:window], []
    start = max(0, first_idx - 40)
    end = min(len(src), start + window)
    snippet = src[start:end]
    if start > 0:
        snippet = "..." + snippet
    if end < len(src):
        snippet = snippet + "..."
    s_low = snippet.lower()
    raw_ranges: List[Tuple[int, int]] = []
    for term in terms:
        t_low = term.lower()
        cursor = 0
        while True:
            hit = s_low.find(t_low, cursor)
            if hit == -1:
                break
            raw_ranges.append((hit, hit + len(t_low)))
            cursor = hit + len(t_low)
    raw_ranges.sort()
    merged: List[List[int]] = []
    for rs, re_ in raw_ranges:
        if merged and rs <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], re_)
        else:
            merged.append([rs, re_])
    return snippet, merged


def _iso(val: Any) -> str:
    if isinstance(val, datetime):
        return val.isoformat()
    return str(val or "")


class PostgresRecallStore:
    def __init__(self, database_url: Optional[str] = None, *, init_schema: bool = True) -> None:
        load_env()
        dsn = (database_url or os.environ.get("DATABASE_URL") or "").strip()
        if not dsn:
            raise RuntimeError("DATABASE_URL is required for multi-user PostgreSQL mode.")
        self.pool = ConnectionPool(
            conninfo=dsn,
            min_size=1,
            max_size=int(os.environ.get("RECALL_DB_POOL_MAX", "10")),
            max_idle=120.0,
            max_lifetime=600.0,
            check=ConnectionPool.check_connection,
            kwargs={
                "row_factory": dict_row,
                "keepalives": 1,
                "keepalives_idle": 30,
                "keepalives_interval": 10,
                "keepalives_count": 3,
            },
            open=True,
        )
        if init_schema:
            self.init_schema()

    def close(self) -> None:
        self.pool.close()

    def init_schema(self) -> None:
        sql = SCHEMA_PATH.read_text(encoding="utf-8")
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT pg_advisory_xact_lock(724319551)")
                cur.execute(sql)
                self._backfill_unified_library(cur)
            conn.commit()

    def _backfill_unified_library(self, cur: Any, user_id: Optional[str] = None) -> None:
        if user_id:
            cur.execute(
                """
                INSERT INTO collections (user_id, id, title, description, is_default, sort_order)
                VALUES (%s, %s, %s, %s, TRUE, 0)
                ON CONFLICT (user_id, id) DO NOTHING
                """,
                (
                    user_id,
                    library_utils.DEFAULT_COLLECTION_ID,
                    library_utils.DEFAULT_COLLECTION_TITLE,
                    library_utils.DEFAULT_COLLECTION_DESCRIPTION,
                ),
            )
            cur.execute(
                """
                INSERT INTO collections (user_id, id, title, is_default, sort_order)
                SELECT s.user_id, s.id, s.title, FALSE, s.sort_order + 1
                FROM sections s
                WHERE s.user_id = %s
                  AND lower(s.id) NOT IN ('general', 'pdf-imports', 'extracted-scans', 'my-library')
                ON CONFLICT (user_id, id) DO NOTHING
                """,
                (user_id,),
            )
            cur.execute(
                """
                UPDATE chapters c
                SET collection_id = CASE
                  WHEN lower(c.section_id) IN ('general', 'pdf-imports', 'extracted-scans') THEN %s
                  WHEN EXISTS (SELECT 1 FROM collections col WHERE col.user_id = c.user_id AND col.id = c.section_id) THEN c.section_id
                  ELSE %s
                END
                WHERE c.user_id = %s AND (c.collection_id IS NULL OR c.collection_id = '')
                """,
                (library_utils.DEFAULT_COLLECTION_ID, library_utils.DEFAULT_COLLECTION_ID, user_id),
            )
            cur.execute(
                """
                UPDATE chapters
                SET source_type = CASE
                  WHEN lower(coalesce(source_pages, '')) LIKE '%%image%%' OR lower(section_id) = 'extracted-scans' THEN 'image'
                  WHEN lower(section_id) = 'pdf-imports'
                    OR lower(coalesce(source_pages, '')) LIKE '%%pdf%%'
                    OR lower(coalesce(source_pages, '')) LIKE '%%vision ocr%%'
                    OR lower(coalesce(source_pages, '')) LIKE '%%doc-ai%%'
                    OR source_pages ~* '\\mpp?\\.\\s*\\d'
                    THEN 'pdf'
                  ELSE 'manual'
                END
                WHERE user_id = %s AND source_type = 'manual'
                  AND (
                    lower(section_id) IN ('pdf-imports', 'extracted-scans')
                    OR lower(coalesce(source_pages, '')) LIKE '%%pdf%%'
                    OR lower(coalesce(source_pages, '')) LIKE '%%image%%'
                    OR lower(coalesce(source_pages, '')) LIKE '%%vision ocr%%'
                    OR lower(coalesce(source_pages, '')) LIKE '%%doc-ai%%'
                    OR source_pages ~* '\\mpp?\\.\\s*\\d'
                  )
                """,
                (user_id,),
            )
            return

        cur.execute(
            """
            INSERT INTO collections (user_id, id, title, description, is_default, sort_order)
            SELECT u.id, %s, %s, %s, TRUE, 0
            FROM users u
            ON CONFLICT (user_id, id) DO NOTHING
            """,
            (
                library_utils.DEFAULT_COLLECTION_ID,
                library_utils.DEFAULT_COLLECTION_TITLE,
                library_utils.DEFAULT_COLLECTION_DESCRIPTION,
            ),
        )
        cur.execute(
            """
            INSERT INTO collections (user_id, id, title, is_default, sort_order)
            SELECT s.user_id, s.id, s.title, FALSE, s.sort_order + 1
            FROM sections s
            WHERE lower(s.id) NOT IN ('general', 'pdf-imports', 'extracted-scans', 'my-library')
            ON CONFLICT (user_id, id) DO NOTHING
            """
        )
        cur.execute(
            """
            UPDATE chapters c
            SET collection_id = CASE
              WHEN lower(c.section_id) IN ('general', 'pdf-imports', 'extracted-scans') THEN %s
              WHEN EXISTS (SELECT 1 FROM collections col WHERE col.user_id = c.user_id AND col.id = c.section_id) THEN c.section_id
              ELSE %s
            END
            WHERE c.collection_id IS NULL OR c.collection_id = ''
            """,
            (library_utils.DEFAULT_COLLECTION_ID, library_utils.DEFAULT_COLLECTION_ID),
        )
        cur.execute(
            """
            UPDATE chapters
            SET source_type = CASE
              WHEN lower(coalesce(source_pages, '')) LIKE '%image%' OR lower(section_id) = 'extracted-scans' THEN 'image'
              WHEN lower(section_id) = 'pdf-imports'
                OR lower(coalesce(source_pages, '')) LIKE '%pdf%'
                OR lower(coalesce(source_pages, '')) LIKE '%vision ocr%'
                OR lower(coalesce(source_pages, '')) LIKE '%doc-ai%'
                OR source_pages ~* '\\mpp?\\.\\s*\\d'
                THEN 'pdf'
              ELSE 'manual'
            END
            WHERE source_type = 'manual'
              AND (
                lower(section_id) IN ('pdf-imports', 'extracted-scans')
                OR lower(coalesce(source_pages, '')) LIKE '%pdf%'
                OR lower(coalesce(source_pages, '')) LIKE '%image%'
                OR lower(coalesce(source_pages, '')) LIKE '%vision ocr%'
                OR lower(coalesce(source_pages, '')) LIKE '%doc-ai%'
                OR source_pages ~* '\\mpp?\\.\\s*\\d'
              )
            """
        )

    def ping(self) -> bool:
        try:
            with self.pool.connection() as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT 1")
                    cur.fetchone()
            return True
        except Exception:
            return False

    # ---- Users & Auth ----

    def create_user(self, email: str, password: str, display_name: str = "") -> Dict[str, Any]:
        norm_email = (email or "").strip().lower()
        if not EMAIL_RE.match(norm_email) or len(norm_email) > 254:
            raise StoreError("Please enter a valid email address.")
        if len(password or "") < 8:
            raise StoreError("Password must be at least 8 characters.")
        if len(password or "") > 256:
            raise StoreError("Password is too long.")
        user_id = _uid("usr")
        pw_hash = hash_password(password)
        name = (display_name or norm_email.split("@")[0]).strip()[:80]
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT id FROM users WHERE email = %s", (norm_email,))
                if cur.fetchone():
                    raise DuplicateEmailError("An account with this email already exists.")
                cur.execute(
                    """
                    INSERT INTO users (id, email, display_name, password_hash)
                    VALUES (%s, %s, %s, %s)
                    RETURNING id, email, display_name, created_at
                    """,
                    (user_id, norm_email, name, pw_hash),
                )
                row = cur.fetchone()
            conn.commit()
        return {
            "id": row["id"],
            "email": row["email"],
            "displayName": row["display_name"],
            "createdAt": _iso(row["created_at"]),
        }

    def authenticate_user(self, email: str, password: str) -> Optional[Dict[str, Any]]:
        norm_email = (email or "").strip().lower()
        if not norm_email or not password:
            return None
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT id, email, display_name, password_hash, created_at FROM users WHERE email = %s",
                    (norm_email,),
                )
                row = cur.fetchone()
        if not row or not verify_password(password, row["password_hash"]):
            return None
        return {
            "id": row["id"],
            "email": row["email"],
            "displayName": row["display_name"],
            "createdAt": _iso(row["created_at"]),
        }

    def get_user_by_id(self, user_id: str) -> Optional[Dict[str, Any]]:
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT id, email, display_name, created_at FROM users WHERE id = %s",
                    (user_id,),
                )
                row = cur.fetchone()
        if not row:
            return None
        return {
            "id": row["id"],
            "email": row["email"],
            "displayName": row["display_name"],
            "createdAt": _iso(row["created_at"]),
        }

    def delete_user_account(self, user_id: str) -> None:
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM users WHERE id = %s", (user_id,))
            conn.commit()

    def create_session(self, user_id: str, ttl_sec: int = DEFAULT_SESSION_TTL_SEC) -> Tuple[str, str, datetime]:
        raw_token = secrets.token_urlsafe(32)
        token_hash = _sha256_text(raw_token)
        csrf_token = secrets.token_hex(24)
        expires_at = _now() + timedelta(seconds=max(300, int(ttl_sec)))
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "DELETE FROM sessions WHERE user_id = %s AND expires_at <= NOW()",
                    (user_id,),
                )
                cur.execute(
                    """
                    INSERT INTO sessions (id_hash, user_id, csrf_token, expires_at)
                    VALUES (%s, %s, %s, %s)
                    """,
                    (token_hash, user_id, csrf_token, expires_at),
                )
            conn.commit()
        return raw_token, csrf_token, expires_at

    def get_session(self, raw_token: str) -> Optional[Dict[str, Any]]:
        if not raw_token:
            return None
        token_hash = _sha256_text(raw_token)
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT s.user_id, s.csrf_token, s.expires_at, u.email, u.display_name
                    FROM sessions s
                    JOIN users u ON u.id = s.user_id
                    WHERE s.id_hash = %s
                    """,
                    (token_hash,),
                )
                row = cur.fetchone()
                if not row:
                    return None
                if row["expires_at"] <= _now():
                    cur.execute("DELETE FROM sessions WHERE id_hash = %s", (token_hash,))
                    conn.commit()
                    return None
        return {
            "user_id": row["user_id"],
            "email": row["email"],
            "displayName": row["display_name"],
            "csrf_token": row["csrf_token"],
            "expires_at": _iso(row["expires_at"]),
        }

    def delete_session(self, raw_token: str) -> None:
        if not raw_token:
            return
        token_hash = _sha256_text(raw_token)
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM sessions WHERE id_hash = %s", (token_hash,))
            conn.commit()

    # ---- Encrypted BYOK Keys ----

    def save_user_api_key(self, user_id: str, api_key: str) -> Dict[str, Any]:
        clean = (api_key or "").strip()
        if len(clean) < 10 or len(clean) > 256:
            raise StoreError("Please enter a valid Sarvam API key.")
        ciphertext, nonce, last4 = encrypt_secret(clean, user_id)
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO user_api_keys (user_id, provider, encrypted_key, nonce, key_last4, updated_at)
                    VALUES (%s, 'sarvam', %s, %s, %s, NOW())
                    ON CONFLICT (user_id) DO UPDATE SET
                      encrypted_key = EXCLUDED.encrypted_key,
                      nonce = EXCLUDED.nonce,
                      key_last4 = EXCLUDED.key_last4,
                      updated_at = NOW()
                    RETURNING key_last4, updated_at
                    """,
                    (user_id, ciphertext, nonce, last4),
                )
                row = cur.fetchone()
            conn.commit()
        return {
            "configured": True,
            "key_last4": row["key_last4"],
            "masked": mask_last4(row["key_last4"]),
            "updatedAt": _iso(row["updated_at"]),
        }

    def get_user_api_key_meta(self, user_id: str) -> Dict[str, Any]:
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT key_last4, updated_at FROM user_api_keys WHERE user_id = %s",
                    (user_id,),
                )
                row = cur.fetchone()
        if not row:
            return {"configured": False, "key_last4": "", "masked": "", "updatedAt": None}
        return {
            "configured": True,
            "key_last4": row["key_last4"],
            "masked": mask_last4(row["key_last4"]),
            "updatedAt": _iso(row["updated_at"]),
        }

    def get_decrypted_user_api_key(self, user_id: str) -> Optional[str]:
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT encrypted_key, nonce FROM user_api_keys WHERE user_id = %s",
                    (user_id,),
                )
                row = cur.fetchone()
        if not row:
            return None
        return decrypt_secret(row["encrypted_key"], row["nonce"], user_id)

    def delete_user_api_key(self, user_id: str) -> None:
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM user_api_keys WHERE user_id = %s", (user_id,))
            conn.commit()

    # ---- Per-user API / MCP Tokens ----

    def create_api_token(self, user_id: str, label: str = "MCP Token") -> Dict[str, Any]:
        raw = f"rcl_{secrets.token_urlsafe(24)}"
        tid = _uid("tok")
        tok_hash = _sha256_text(raw)
        last4 = raw[-4:]
        clean_label = (label or "MCP Token").strip()[:60]
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO api_tokens (id, user_id, label, token_hash, token_last4)
                    VALUES (%s, %s, %s, %s, %s)
                    RETURNING id, label, token_last4, created_at
                    """,
                    (tid, user_id, clean_label, tok_hash, last4),
                )
                row = cur.fetchone()
            conn.commit()
        return {
            "id": row["id"],
            "label": row["label"],
            "token": raw,
            "masked": mask_last4(row["token_last4"]),
            "createdAt": _iso(row["created_at"]),
        }

    def list_api_tokens(self, user_id: str) -> List[Dict[str, Any]]:
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT id, label, token_last4, created_at
                    FROM api_tokens
                    WHERE user_id = %s AND revoked_at IS NULL
                    ORDER BY created_at DESC
                    """,
                    (user_id,),
                )
                rows = cur.fetchall()
        return [
            {
                "id": r["id"],
                "label": r["label"],
                "masked": mask_last4(r["token_last4"]),
                "createdAt": _iso(r["created_at"]),
            }
            for r in rows
        ]

    def revoke_api_token(self, user_id: str, token_id: str) -> None:
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE api_tokens SET revoked_at = NOW() WHERE user_id = %s AND id = %s",
                    (user_id, token_id),
                )
            conn.commit()

    def resolve_api_token(self, raw_token: str) -> Optional[Dict[str, Any]]:
        if not raw_token:
            return None
        tok_hash = _sha256_text(raw_token)
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT t.user_id, u.email, u.display_name
                    FROM api_tokens t
                    JOIN users u ON u.id = t.user_id
                    WHERE t.token_hash = %s AND t.revoked_at IS NULL
                    """,
                    (tok_hash,),
                )
                row = cur.fetchone()
        if not row:
            return None
        return {
            "user_id": row["user_id"],
            "email": row["email"],
            "displayName": row["display_name"],
        }

    # ---- Collections, Workspace / Chapters & Attachments ----

    def _ensure_section(self, cur: Any, user_id: str, section_id: str, section_title: str) -> str:
        sid = _slugify(section_id or section_title or "general", "general")
        stitle = (section_title or sid.replace("-", " ").title()).strip()[:100]
        cur.execute(
            """
            INSERT INTO sections (user_id, id, title, sort_order)
            VALUES (%s, %s, %s, (SELECT COALESCE(MAX(sort_order), -1) + 1 FROM sections WHERE user_id = %s))
            ON CONFLICT (user_id, id) DO NOTHING
            """,
            (user_id, sid, stitle, user_id),
        )
        return sid

    def _ensure_default_collection(self, cur: Any, user_id: str) -> str:
        self._backfill_unified_library(cur, user_id)
        return library_utils.DEFAULT_COLLECTION_ID

    def _resolve_collection_id(
        self,
        cur: Any,
        user_id: str,
        collection_id: Optional[str] = None,
        *,
        new_collection_title: Optional[str] = None,
        section_id: str = "general",
        section_title: str = "General",
    ) -> Tuple[str, str]:
        self._ensure_default_collection(cur, user_id)
        if new_collection_title and new_collection_title.strip():
            created = self._insert_collection_row(cur, user_id, new_collection_title.strip())
            return created["id"], created["title"]
        if collection_id and collection_id.strip():
            clean_cid = collection_id.strip()
            cur.execute(
                "SELECT id, title FROM collections WHERE user_id = %s AND id = %s",
                (user_id, clean_cid),
            )
            found = cur.fetchone()
            if found:
                return found["id"], found["title"]
            # Allow slug match for friendly IDs
            slug = _slugify(clean_cid, library_utils.DEFAULT_COLLECTION_ID)
            cur.execute(
                "SELECT id, title FROM collections WHERE user_id = %s AND id = %s",
                (user_id, slug),
            )
            found = cur.fetchone()
            if found:
                return found["id"], found["title"]
            raise NotFoundError(f"Collection not found: {collection_id}")
        if not library_utils.is_legacy_default_section(section_id):
            slug = _slugify(section_id or section_title, library_utils.DEFAULT_COLLECTION_ID)
            stitle = (section_title or slug.replace("-", " ").title()).strip()[:120]
            cur.execute(
                """
                INSERT INTO collections (user_id, id, title, is_default, sort_order)
                VALUES (%s, %s, %s, FALSE, (SELECT COALESCE(MAX(sort_order), -1) + 1 FROM collections WHERE user_id = %s))
                ON CONFLICT (user_id, id) DO NOTHING
                """,
                (user_id, slug, stitle, user_id),
            )
            cur.execute("SELECT id, title FROM collections WHERE user_id = %s AND id = %s", (user_id, slug))
            found = cur.fetchone()
            if found:
                return found["id"], found["title"]
        cur.execute(
            "SELECT id, title FROM collections WHERE user_id = %s AND id = %s",
            (user_id, library_utils.DEFAULT_COLLECTION_ID),
        )
        default_row = cur.fetchone()
        if default_row:
            return default_row["id"], default_row["title"]
        return library_utils.DEFAULT_COLLECTION_ID, library_utils.DEFAULT_COLLECTION_TITLE

    def _insert_collection_row(
        self,
        cur: Any,
        user_id: str,
        title: str,
        *,
        description: str = "",
        color: str = "#0f766e",
        visibility: str = "private",
    ) -> Dict[str, Any]:
        clean_title = (title or "").strip()[:120]
        if not clean_title:
            raise StoreError("Collection title is required.")
        base = _slugify(clean_title, "collection")
        cid = base
        cur.execute("SELECT id FROM collections WHERE user_id = %s AND id = %s", (user_id, cid))
        if cur.fetchone():
            cid = f"{base}-{uuid.uuid4().hex[:5]}"
        clean_color = color if re.match(r"^#[0-9a-fA-F]{6}$", (color or "").strip()) else "#0f766e"
        clean_vis = visibility if visibility in ("private", "shared") else "private"
        cur.execute(
            """
            INSERT INTO collections (user_id, id, title, description, visibility, color, is_default, sort_order)
            VALUES (
              %s, %s, %s, %s, %s, %s, FALSE,
              (SELECT COALESCE(MAX(sort_order), -1) + 1 FROM collections WHERE user_id = %s)
            )
            RETURNING *
            """,
            (user_id, cid, clean_title, (description or "").strip()[:500], clean_vis, clean_color, user_id),
        )
        return cur.fetchone()

    def _format_collection(self, r: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "id": r["id"],
            "title": r["title"],
            "description": r.get("description") or "",
            "visibility": r.get("visibility") or "private",
            "color": r.get("color") or "#0f766e",
            "isDefault": bool(r.get("is_default")),
            "sortOrder": int(r.get("sort_order") or 0),
            "createdAt": _iso(r.get("created_at")),
            "updatedAt": _iso(r.get("updated_at")),
        }

    def list_collections(self, user_id: str) -> List[Dict[str, Any]]:
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                self._ensure_default_collection(cur, user_id)
                cur.execute(
                    """
                    SELECT col.*,
                           COUNT(DISTINCT c.id) FILTER (WHERE c.status = 'active') AS chapter_count,
                           COUNT(DISTINCT c.id) FILTER (WHERE c.status = 'archived') AS archived_count,
                           COUNT(DISTINCT ca.document_id) FILTER (WHERE c.status = 'active') AS file_count,
                           COALESCE(SUM(c.word_count) FILTER (WHERE c.status = 'active'), 0) AS word_count
                    FROM collections col
                    LEFT JOIN chapters c ON c.user_id = col.user_id AND c.collection_id = col.id
                    LEFT JOIN chapter_attachments ca ON ca.user_id = c.user_id AND ca.chapter_id = c.id
                    WHERE col.user_id = %s
                    GROUP BY col.user_id, col.id
                    ORDER BY col.is_default DESC, col.sort_order ASC, col.title ASC
                    """,
                    (user_id,),
                )
                rows = cur.fetchall()
            conn.commit()
        return [
            {
                **self._format_collection(r),
                "chapterCount": int(r.get("chapter_count") or 0),
                "archivedCount": int(r.get("archived_count") or 0),
                "fileCount": int(r.get("file_count") or 0),
                "wordCount": int(r.get("word_count") or 0),
            }
            for r in rows
        ]

    def create_collection(
        self,
        user_id: str,
        title: str,
        *,
        description: str = "",
        color: str = "#0f766e",
        visibility: str = "private",
    ) -> Dict[str, Any]:
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                self._ensure_default_collection(cur, user_id)
                row = self._insert_collection_row(cur, user_id, title, description=description, color=color, visibility=visibility)
            conn.commit()
        return {**self._format_collection(row), "chapterCount": 0, "archivedCount": 0, "fileCount": 0, "wordCount": 0}

    def update_collection(
        self,
        user_id: str,
        collection_id: str,
        *,
        title: Optional[str] = None,
        description: Optional[str] = None,
        color: Optional[str] = None,
        visibility: Optional[str] = None,
    ) -> Dict[str, Any]:
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                self._ensure_default_collection(cur, user_id)
                cur.execute(
                    "SELECT * FROM collections WHERE user_id = %s AND id = %s FOR UPDATE",
                    (user_id, collection_id),
                )
                row = cur.fetchone()
                if not row:
                    raise NotFoundError(f"Collection not found: {collection_id}")
                new_title = (title if title is not None else row["title"]).strip()[:120]
                if not new_title:
                    raise StoreError("Collection title cannot be empty.")
                new_desc = (description if description is not None else (row.get("description") or "")).strip()[:500]
                new_color = row.get("color") or "#0f766e"
                if color is not None and re.match(r"^#[0-9a-fA-F]{6}$", color.strip()):
                    new_color = color.strip()
                new_vis = row.get("visibility") or "private"
                if visibility in ("private", "shared"):
                    new_vis = visibility
                cur.execute(
                    """
                    UPDATE collections
                    SET title = %s, description = %s, color = %s, visibility = %s, updated_at = NOW()
                    WHERE user_id = %s AND id = %s
                    RETURNING *
                    """,
                    (new_title, new_desc, new_color, new_vis, user_id, collection_id),
                )
                updated = cur.fetchone()
            conn.commit()
        return self._format_collection(updated)

    def delete_collection(
        self,
        user_id: str,
        collection_id: str,
        *,
        chapter_action: str = "move",
        target_collection_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                self._ensure_default_collection(cur, user_id)
                cur.execute(
                    "SELECT * FROM collections WHERE user_id = %s AND id = %s FOR UPDATE",
                    (user_id, collection_id),
                )
                row = cur.fetchone()
                if not row:
                    raise NotFoundError(f"Collection not found: {collection_id}")
                if row.get("is_default"):
                    raise StoreError("The default My Library collection cannot be deleted. You can rename it instead.")

                if chapter_action == "trash":
                    cur.execute(
                        """
                        UPDATE chapters
                        SET status = 'trashed', trashed_at = NOW(), collection_id = %s, updated_at = NOW()
                        WHERE user_id = %s AND collection_id = %s
                        """,
                        (library_utils.DEFAULT_COLLECTION_ID, user_id, collection_id),
                    )
                    affected = cur.rowcount
                    moved_to = library_utils.DEFAULT_COLLECTION_ID
                else:
                    dest_id = target_collection_id if (target_collection_id and target_collection_id != collection_id) else library_utils.DEFAULT_COLLECTION_ID
                    cur.execute(
                        "SELECT id FROM collections WHERE user_id = %s AND id = %s",
                        (user_id, dest_id),
                    )
                    if not cur.fetchone():
                        dest_id = library_utils.DEFAULT_COLLECTION_ID
                    cur.execute(
                        """
                        UPDATE chapters
                        SET collection_id = %s, updated_at = NOW()
                        WHERE user_id = %s AND collection_id = %s
                        """,
                        (dest_id, user_id, collection_id),
                    )
                    affected = cur.rowcount
                    moved_to = dest_id

                cur.execute("DELETE FROM collections WHERE user_id = %s AND id = %s", (user_id, collection_id))
            conn.commit()
        return {"ok": True, "deletedId": collection_id, "affectedChapters": affected, "movedTo": moved_to}

    def _format_document(self, r: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "id": r["id"],
            "sha256": r.get("sha256"),
            "filename": r["filename"],
            "mimeType": r.get("mime_type") or "application/octet-stream",
            "sizeBytes": int(r.get("size_bytes") or 0),
            "pageCount": r.get("page_count"),
            "sourceKind": r.get("source_kind") or "upload",
            "sourceUrl": r.get("source_url"),
            "uploadStatus": r.get("upload_status") or "ready",
            "hasExtractedText": bool(r.get("extracted_text") or r.get("has_extracted_text")),
            "attachmentCount": int(r.get("attachment_count") or 0),
            "chapterIds": list(r.get("chapter_ids") or []),
            "createdAt": _iso(r.get("created_at")),
            "updatedAt": _iso(r.get("updated_at")),
        }

    def _format_attachment(self, r: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "id": r["attachment_id"],
            "chapterId": r["chapter_id"],
            "documentId": r["document_id"],
            "filename": r["filename"],
            "mimeType": r.get("mime_type") or "application/octet-stream",
            "sizeBytes": int(r.get("size_bytes") or 0),
            "pageCount": r.get("page_count"),
            "sourceKind": r.get("source_kind") or "upload",
            "sourceUrl": r.get("source_url"),
            "uploadStatus": r.get("upload_status") or "ready",
            "hasExtractedText": bool(r.get("has_extracted_text")),
            "sha256": r.get("sha256"),
            "attachedAt": _iso(r.get("attached_at")),
        }

    def _format_proposal(self, row: Dict[str, Any], *, include_content: bool = True) -> Dict[str, Any]:
        diff = row.get("diff_json") or {}
        if isinstance(diff, str):
            try:
                diff = json.loads(diff)
            except Exception:
                diff = {}
        can_revert = row["status"] == "approved" and row.get("backup_content") is not None
        out: Dict[str, Any] = {
            "id": row["id"],
            "chapterId": row["chapter_id"],
            "sectionId": row["section_id"],
            "sectionTitle": row["section_title"],
            "collectionId": row.get("collection_id"),
            "sourceDocumentId": row.get("source_document_id"),
            "title": row["title"],
            "kind": row["kind"],
            "source": row["source"],
            "summary": row["summary"],
            "rationale": row["rationale"],
            "status": row["status"],
            "base_sha256": row["base_sha256"],
            "merged_sha256": row["merged_sha256"],
            "diff": diff,
            "canRevert": can_revert,
            "hasConflict": False,
            "createdAt": _iso(row["created_at"]),
            "updatedAt": _iso(row["updated_at"]),
        }
        if include_content:
            out["originalContent"] = row["original_content"]
            out["proposedContent"] = row["proposed_content"]
        return out

    def get_book(self, user_id: str) -> Dict[str, Any]:
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                self._ensure_default_collection(cur, user_id)
                cur.execute(
                    "SELECT id, title FROM sections WHERE user_id = %s ORDER BY sort_order, title",
                    (user_id,),
                )
                sec_rows = cur.fetchall()
                cur.execute(
                    """
                    SELECT * FROM collections
                    WHERE user_id = %s
                    ORDER BY is_default DESC, sort_order ASC, title ASC
                    """,
                    (user_id,),
                )
                col_rows = cur.fetchall()
                cur.execute(
                    """
                    SELECT c.id, c.section_id, c.collection_id, c.title, c.source_pages,
                           c.source_type, c.status, c.archived_at, c.trashed_at,
                           c.detected_language, c.base_sha256, c.word_count, c.read_minutes,
                           c.created_at, c.updated_at,
                           COUNT(DISTINCT ca.id) AS attachment_count,
                           COUNT(DISTINCT t.id) AS topic_count,
                           COUNT(DISTINCT t.id) FILTER (WHERE t.mastery_status = 'mastered') AS mastered_topics,
                           COUNT(DISTINCT t.id) FILTER (WHERE t.mastery_status = 'weak') AS weak_topics,
                           COALESCE(AVG(t.mastery_score), 0) AS avg_mastery
                    FROM chapters c
                    LEFT JOIN chapter_attachments ca ON ca.user_id = c.user_id AND ca.chapter_id = c.id
                    LEFT JOIN topics t ON t.user_id = c.user_id AND t.chapter_id = c.id
                    WHERE c.user_id = %s
                    GROUP BY c.user_id, c.id
                    ORDER BY c.sort_order, c.created_at
                    """,
                    (user_id,),
                )
                ch_rows = cur.fetchall()
                cur.execute(
                    """
                    SELECT COUNT(*) AS cnt FROM documents WHERE user_id = %s
                    """,
                    (user_id,),
                )
                lib_file_count = int((cur.fetchone() or {}).get("cnt", 0))
                cur.execute(
                    """
                    SELECT user_id, chapter_id, document_id
                    FROM chapter_attachments
                    WHERE user_id = %s
                    """,
                    (user_id,),
                )
                att_pairs = cur.fetchall()
                cur.execute(
                    """
                    SELECT id, chapter_id, section_id, section_title, collection_id, source_document_id,
                           title, kind, source, summary, rationale, status, base_sha256, merged_sha256,
                           backup_content, diff_json, created_at, updated_at
                    FROM proposals
                    WHERE user_id = %s
                    ORDER BY created_at DESC
                    """,
                    (user_id,),
                )
                pr_rows = cur.fetchall()
                cur.execute(
                    """
                    SELECT id, chapter_id, chapter_title, tag, pinned, text, created_at
                    FROM notes
                    WHERE user_id = %s
                    ORDER BY created_at ASC
                    """,
                    (user_id,),
                )
                note_rows = cur.fetchall()
                cur.execute(
                    """
                    SELECT id, chapter_id, title, questions_json, last_score, created_at
                    FROM quizzes
                    WHERE user_id = %s
                    ORDER BY created_at ASC
                    """,
                    (user_id,),
                )
                quiz_rows = cur.fetchall()
                cur.execute(
                    "SELECT settings_json FROM pomodoro_settings WHERE user_id = %s",
                    (user_id,),
                )
                p_set = cur.fetchone()
                cur.execute(
                    """
                    SELECT id, chapter_id, chapter_title, minutes, completed_at
                    FROM pomodoro_sessions
                    WHERE user_id = %s
                    ORDER BY completed_at ASC
                    """,
                    (user_id,),
                )
                p_rows = cur.fetchall()
            conn.commit()

        pending_by_ch: Dict[str, int] = {}
        for pr in pr_rows:
            if pr["status"] == "pending" and pr["chapter_id"]:
                pending_by_ch[pr["chapter_id"]] = pending_by_ch.get(pr["chapter_id"], 0) + 1

        col_map: Dict[str, Dict[str, Any]] = {
            r["id"]: {
                **self._format_collection(r),
                "chapters": [],
                "chapterCount": 0,
                "archivedCount": 0,
                "fileCount": 0,
                "wordCount": 0,
                "_docIds": set(),
            }
            for r in col_rows
        }
        sec_map: Dict[str, Dict[str, Any]] = {
            s["id"]: {"id": s["id"], "title": s["title"], "chapters": []} for s in sec_rows
        }
        active_ch_col: Dict[str, str] = {}
        archived_chapters: List[Dict[str, Any]] = []
        trashed_chapters: List[Dict[str, Any]] = []

        for c in ch_rows:
            sid = c["section_id"]
            if sid not in sec_map:
                sec_map[sid] = {"id": sid, "title": sid.replace("-", " ").title(), "chapters": []}
            col_id = c.get("collection_id") or library_utils.DEFAULT_COLLECTION_ID
            if col_id not in col_map:
                col_id = library_utils.DEFAULT_COLLECTION_ID
            col_title = col_map[col_id]["title"] if col_id in col_map else library_utils.DEFAULT_COLLECTION_TITLE
            topic_cnt = int(c.get("topic_count") or 0)
            mastered_cnt = int(c.get("mastered_topics") or 0)
            weak_cnt = int(c.get("weak_topics") or 0)
            avg_m = round(float(c.get("avg_mastery") or 0.0), 1)
            if topic_cnt == 0:
                learning_status = "not_started"
            elif weak_cnt > 0 and avg_m < 60:
                learning_status = "weak"
            elif mastered_cnt == topic_cnt:
                learning_status = "mastered"
            else:
                learning_status = "learning"

            item = {
                "id": c["id"],
                "sectionId": sid,
                "sectionTitle": sec_map[sid]["title"],
                "collectionId": col_id,
                "collectionTitle": col_title,
                "title": c["title"],
                "sourcePages": c["source_pages"],
                "sourceType": c.get("source_type") or library_utils.infer_source_type(source_pages=c["source_pages"], section_id=sid),
                "status": c.get("status") or "active",
                "archivedAt": _iso(c["archived_at"]) if c.get("archived_at") else None,
                "trashedAt": _iso(c["trashed_at"]) if c.get("trashed_at") else None,
                "attachmentCount": int(c.get("attachment_count") or 0),
                "topicCount": topic_cnt,
                "learningStatus": learning_status,
                "masteryScore": avg_m,
                "detectedLanguage": c["detected_language"],
                "base_sha256": c["base_sha256"],
                "wordCount": c["word_count"],
                "readMinutes": c["read_minutes"],
                "pendingPrCount": pending_by_ch.get(c["id"], 0),
                "createdAt": _iso(c["created_at"]),
                "updatedAt": _iso(c["updated_at"]),
            }
            status_val = item["status"]
            if status_val == "archived":
                archived_chapters.append(item)
                if col_id in col_map:
                    col_map[col_id]["archivedCount"] += 1
            elif status_val == "trashed":
                trashed_chapters.append(item)
            else:
                sec_map[sid]["chapters"].append(item)
                active_ch_col[item["id"]] = col_id
                if col_id in col_map:
                    col_map[col_id]["chapters"].append(item)
                    col_map[col_id]["chapterCount"] += 1
                    col_map[col_id]["wordCount"] += int(c["word_count"] or 0)

        for ap in att_pairs:
            col_id = active_ch_col.get(ap["chapter_id"])
            if col_id and col_id in col_map:
                col_map[col_id]["_docIds"].add(ap["document_id"])

        collections_out: List[Dict[str, Any]] = []
        for col in col_map.values():
            col["fileCount"] = len(col.pop("_docIds"))
            collections_out.append(col)

        sections = [s for s in sec_map.values() if s["chapters"]]
        proposals = [self._format_proposal(p, include_content=False) for p in pr_rows]
        notes = [
            {
                "id": n["id"],
                "chapterId": n["chapter_id"],
                "chapterTitle": n["chapter_title"],
                "tag": n["tag"],
                "pinned": bool(n["pinned"]),
                "text": n["text"],
                "createdAt": _iso(n["created_at"]),
            }
            for n in note_rows
        ]
        quizzes = [
            {
                "id": q["id"],
                "chapterId": q["chapter_id"],
                "title": q["title"],
                "questions": q["questions_json"] or [],
                "lastScore": q["last_score"],
                "createdAt": _iso(q["created_at"]),
            }
            for q in quiz_rows
        ]
        pomodoro = {
            "settings": {**DEFAULT_POMODORO_SETTINGS, **((p_set or {}).get("settings_json") or {})},
            "sessions": [
                {
                    "id": s["id"],
                    "chapterId": s["chapter_id"],
                    "chapterTitle": s["chapter_title"],
                    "minutes": s["minutes"],
                    "completedAt": _iso(s["completed_at"]),
                }
                for s in p_rows
            ],
        }
        return {
            "defaultCollectionId": library_utils.DEFAULT_COLLECTION_ID,
            "collections": collections_out,
            "sections": sections,
            "archivedChapters": archived_chapters,
            "trashedChapters": trashed_chapters,
            "libraryFileCount": lib_file_count,
            "proposals": proposals,
            "notes": notes,
            "quizzes": quizzes,
            "pomodoro": pomodoro,
        }

    def list_chapters(self, user_id: str) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for col in self.get_book(user_id)["collections"]:
            out.extend(col["chapters"])
        return out

    def read_chapter(self, user_id: str, chapter_id: str) -> Dict[str, Any]:
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                self._ensure_default_collection(cur, user_id)
                cur.execute(
                    """
                    SELECT c.id, c.section_id, COALESCE(s.title, c.section_id) AS section_title,
                           COALESCE(c.collection_id, %s) AS collection_id,
                           COALESCE(col.title, %s) AS collection_title,
                           c.title, c.content, c.source_pages, c.source_type, c.status,
                           c.archived_at, c.trashed_at, c.detected_language,
                           c.base_sha256, c.word_count, c.read_minutes, c.created_at, c.updated_at
                    FROM chapters c
                    LEFT JOIN sections s ON s.user_id = c.user_id AND s.id = c.section_id
                    LEFT JOIN collections col ON col.user_id = c.user_id AND col.id = c.collection_id
                    WHERE c.user_id = %s AND c.id = %s
                    """,
                    (
                        library_utils.DEFAULT_COLLECTION_ID,
                        library_utils.DEFAULT_COLLECTION_TITLE,
                        user_id,
                        chapter_id,
                    ),
                )
                row = cur.fetchone()
                if not row:
                    raise NotFoundError(f"Chapter not found: {chapter_id}")
                attachments = self._fetch_chapter_attachments(cur, user_id, chapter_id)
            conn.commit()
        return {
            "id": row["id"],
            "sectionId": row["section_id"],
            "sectionTitle": row["section_title"],
            "collectionId": row["collection_id"],
            "collectionTitle": row["collection_title"],
            "title": row["title"],
            "content": row["content"],
            "sourcePages": row["source_pages"],
            "sourceType": row.get("source_type") or library_utils.infer_source_type(source_pages=row["source_pages"], section_id=row["section_id"]),
            "status": row.get("status") or "active",
            "archivedAt": _iso(row["archived_at"]) if row.get("archived_at") else None,
            "trashedAt": _iso(row["trashed_at"]) if row.get("trashed_at") else None,
            "attachmentCount": len(attachments),
            "attachments": attachments,
            "detectedLanguage": row["detected_language"],
            "base_sha256": row["base_sha256"],
            "wordCount": row["word_count"],
            "readMinutes": row["read_minutes"],
            "createdAt": _iso(row["created_at"]),
            "updatedAt": _iso(row["updated_at"]),
        }

    def create_chapter(
        self,
        user_id: str,
        title: str,
        content: str,
        *,
        section_id: str = "general",
        section_title: str = "General",
        collection_id: Optional[str] = None,
        new_collection_title: Optional[str] = None,
        source_pages: str = "Markdown",
        source_type: Optional[str] = None,
    ) -> Dict[str, Any]:
        clean_title = (title or "Untitled Chapter").strip()[:200]
        clean_content = content or ""
        sha = _sha256_text(clean_content)
        words, mins = _word_stats(clean_content)
        cid = f"{_slugify(clean_title, 'chapter')}-{uuid.uuid4().hex[:6]}"
        st = library_utils.infer_source_type(explicit=source_type, source_pages=source_pages, section_id=section_id)
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                sid = self._ensure_section(cur, user_id, section_id, section_title)
                col_id, _ = self._resolve_collection_id(
                    cur, user_id, collection_id,
                    new_collection_title=new_collection_title,
                    section_id=section_id,
                    section_title=section_title,
                )
                cur.execute(
                    """
                    INSERT INTO chapters (
                      user_id, id, section_id, collection_id, title, content, source_pages,
                      source_type, status, base_sha256, word_count, read_minutes, sort_order
                    )
                    VALUES (
                      %s, %s, %s, %s, %s, %s, %s, %s, 'active', %s, %s, %s,
                      (SELECT COALESCE(MAX(sort_order), -1) + 1 FROM chapters WHERE user_id = %s AND collection_id = %s)
                    )
                    """,
                    (user_id, cid, sid, col_id, clean_title, clean_content, source_pages, st, sha, words, mins, user_id, col_id),
                )
                cur.execute("UPDATE collections SET updated_at = NOW() WHERE user_id = %s AND id = %s", (user_id, col_id))
            conn.commit()
        return self.read_chapter(user_id, cid)

    def create_chapters_bulk(
        self,
        user_id: str,
        items: List[Dict[str, Any]],
        *,
        section_id: str = "pdf-imports",
        section_title: str = "PDF Imports",
        collection_id: Optional[str] = None,
        new_collection_title: Optional[str] = None,
        source_type: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        if not items:
            return []
        created_ids: List[str] = []
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                sid = self._ensure_section(cur, user_id, section_id, section_title)
                col_id, col_title = self._resolve_collection_id(
                    cur, user_id, collection_id,
                    new_collection_title=new_collection_title,
                    section_id=section_id,
                    section_title=section_title,
                )
                cur.execute(
                    "SELECT COALESCE(MAX(sort_order), -1) + 1 AS next_order FROM chapters WHERE user_id = %s AND collection_id = %s",
                    (user_id, col_id),
                )
                order = int((cur.fetchone() or {}).get("next_order", 0))
                rows = []
                for idx, item in enumerate(items):
                    clean_title = (str(item.get("title") or "Untitled Chapter")).strip()[:200]
                    clean_content = str(item.get("content") or "")
                    source_pages = str(item.get("source_pages") or "Markdown")
                    st = library_utils.infer_source_type(
                        explicit=item.get("source_type") or source_type,
                        source_pages=source_pages,
                        section_id=section_id,
                    )
                    sha = _sha256_text(clean_content)
                    words, mins = _word_stats(clean_content)
                    cid = f"{_slugify(clean_title, 'chapter')}-{uuid.uuid4().hex[:6]}"
                    created_ids.append(cid)
                    rows.append((user_id, cid, sid, col_id, clean_title, clean_content, source_pages, st, sha, words, mins, order + idx))
                cur.executemany(
                    """
                    INSERT INTO chapters (
                      user_id, id, section_id, collection_id, title, content, source_pages,
                      source_type, status, base_sha256, word_count, read_minutes, sort_order
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'active', %s, %s, %s, %s)
                    """,
                    rows,
                )
                cur.execute("UPDATE collections SET updated_at = NOW() WHERE user_id = %s AND id = %s", (user_id, col_id))
                cur.execute(
                    """
                    SELECT c.id, c.section_id, COALESCE(s.title, c.section_id) AS section_title,
                           c.collection_id, c.title, c.content, c.source_pages, c.source_type, c.status,
                           c.detected_language, c.base_sha256, c.word_count, c.read_minutes,
                           c.created_at, c.updated_at
                    FROM chapters c
                    LEFT JOIN sections s ON s.user_id = c.user_id AND s.id = c.section_id
                    WHERE c.user_id = %s AND c.id = ANY(%s)
                    ORDER BY c.sort_order, c.created_at
                    """,
                    (user_id, created_ids),
                )
                fetched = cur.fetchall()
            conn.commit()
        return [
            {
                "id": row["id"],
                "sectionId": row["section_id"],
                "sectionTitle": row["section_title"],
                "collectionId": row["collection_id"] or col_id,
                "collectionTitle": col_title,
                "title": row["title"],
                "content": row["content"],
                "sourcePages": row["source_pages"],
                "sourceType": row.get("source_type") or "pdf",
                "status": row.get("status") or "active",
                "attachmentCount": 0,
                "attachments": [],
                "detectedLanguage": row["detected_language"],
                "base_sha256": row["base_sha256"],
                "wordCount": row["word_count"],
                "readMinutes": row["read_minutes"],
                "createdAt": _iso(row["created_at"]),
                "updatedAt": _iso(row["updated_at"]),
            }
            for row in fetched
        ]

    def update_chapter(
        self,
        user_id: str,
        chapter_id: str,
        *,
        title: Optional[str] = None,
        content: Optional[str] = None,
        collection_id: Optional[str] = None,
        source_type: Optional[str] = None,
        base_sha256: Optional[str] = None,
    ) -> Dict[str, Any]:
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT title, content, base_sha256, collection_id, source_type FROM chapters WHERE user_id = %s AND id = %s FOR UPDATE",
                    (user_id, chapter_id),
                )
                row = cur.fetchone()
                if not row:
                    raise NotFoundError(f"Chapter not found: {chapter_id}")
                if base_sha256 and base_sha256 != row["base_sha256"]:
                    raise ConflictError("Chapter changed on disk since you opened it. Reload and retry.")
                new_title = (title if title is not None else row["title"]).strip()[:200] or "Untitled Chapter"
                new_content = content if content is not None else row["content"]
                new_col = row.get("collection_id") or library_utils.DEFAULT_COLLECTION_ID
                if collection_id is not None and collection_id.strip():
                    new_col, _ = self._resolve_collection_id(cur, user_id, collection_id)
                new_st = row.get("source_type") or "manual"
                if source_type and source_type.strip().lower() in library_utils.ALLOWED_SOURCE_TYPES:
                    new_st = source_type.strip().lower()
                sha = _sha256_text(new_content)
                words, mins = _word_stats(new_content)
                cur.execute(
                    """
                    UPDATE chapters
                    SET title = %s, content = %s, collection_id = %s, source_type = %s,
                        base_sha256 = %s, word_count = %s, read_minutes = %s, updated_at = NOW()
                    WHERE user_id = %s AND id = %s
                    """,
                    (new_title, new_content, new_col, new_st, sha, words, mins, user_id, chapter_id),
                )
            conn.commit()
        return self.read_chapter(user_id, chapter_id)

    def move_chapter(self, user_id: str, chapter_id: str, collection_id: str) -> Dict[str, Any]:
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT id, collection_id FROM chapters WHERE user_id = %s AND id = %s FOR UPDATE", (user_id, chapter_id))
                ch = cur.fetchone()
                if not ch:
                    raise NotFoundError(f"Chapter not found: {chapter_id}")
                target_id, _ = self._resolve_collection_id(cur, user_id, collection_id)
                cur.execute(
                    """
                    UPDATE chapters
                    SET collection_id = %s,
                        sort_order = (SELECT COALESCE(MAX(sort_order), -1) + 1 FROM chapters WHERE user_id = %s AND collection_id = %s),
                        updated_at = NOW()
                    WHERE user_id = %s AND id = %s
                    """,
                    (target_id, user_id, target_id, user_id, chapter_id),
                )
                cur.execute("UPDATE collections SET updated_at = NOW() WHERE user_id = %s AND id = ANY(%s)", (user_id, [target_id, ch["collection_id"] or target_id]))
            conn.commit()
        return self.read_chapter(user_id, chapter_id)

    def set_chapter_status(self, user_id: str, chapter_id: str, status: str) -> Dict[str, Any]:
        clean = (status or "").strip().lower()
        if clean not in library_utils.ALLOWED_CHAPTER_STATUSES:
            raise StoreError("Invalid status. Use active, archived, or trashed.")
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT id FROM chapters WHERE user_id = %s AND id = %s FOR UPDATE", (user_id, chapter_id))
                if not cur.fetchone():
                    raise NotFoundError(f"Chapter not found: {chapter_id}")
                cur.execute(
                    """
                    UPDATE chapters
                    SET status = %s,
                        archived_at = CASE WHEN %s = 'archived' THEN NOW() ELSE NULL END,
                        trashed_at = CASE WHEN %s = 'trashed' THEN NOW() ELSE NULL END,
                        updated_at = NOW()
                    WHERE user_id = %s AND id = %s
                    """,
                    (clean, clean, clean, user_id, chapter_id),
                )
            conn.commit()
        return self.read_chapter(user_id, chapter_id)

    def empty_trash(self, user_id: str) -> int:
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM chapters WHERE user_id = %s AND status = 'trashed'", (user_id,))
                count = cur.rowcount
            conn.commit()
        return count

    # ---- Documents & Reusable Chapter Attachments ----

    def _fetch_chapter_attachments(self, cur: Any, user_id: str, chapter_id: str) -> List[Dict[str, Any]]:
        cur.execute(
            """
            SELECT ca.id AS attachment_id, ca.chapter_id, ca.document_id, ca.created_at AS attached_at,
                   d.filename, d.mime_type, d.size_bytes, d.page_count, d.source_kind, d.source_url,
                   d.upload_status, d.sha256, (d.extracted_text IS NOT NULL AND d.extracted_text <> '') AS has_extracted_text
            FROM chapter_attachments ca
            JOIN documents d ON d.user_id = ca.user_id AND d.id = ca.document_id
            WHERE ca.user_id = %s AND ca.chapter_id = %s
            ORDER BY ca.sort_order ASC, ca.created_at ASC
            """,
            (user_id, chapter_id),
        )
        return [self._format_attachment(r) for r in cur.fetchall()]

    def store_document(
        self,
        user_id: str,
        file_bytes: bytes,
        filename: str,
        *,
        mime_type: str = "",
        page_count: Optional[int] = None,
        source_kind: str = "upload",
        source_url: Optional[str] = None,
        extracted_text: Optional[str] = None,
        chapter_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        if not file_bytes:
            raise StoreError("File is empty.")
        if len(file_bytes) > library_utils.MAX_UPLOAD_BYTES:
            raise StoreError(f"File exceeds {library_utils.MAX_UPLOAD_BYTES // (1024 * 1024)} MB limit.")
        clean_name = library_utils.sanitize_filename(filename, "document")
        detected_mime = library_utils.detect_document_mime(file_bytes, filename=clean_name, declared_mime=mime_type)
        digest = library_utils.sha256_bytes(file_bytes)
        pages = page_count
        if pages is None and detected_mime == "application/pdf":
            pages = library_utils.count_pdf_pages(file_bytes)
        skind = source_kind if source_kind in ("upload", "link", "camera", "import") else "upload"
        deduplicated = False
        attached = False
        attachment_obj = None
        duplicate_attachment = False

        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO document_blobs (user_id, sha256, data, size_bytes, mime_type)
                    VALUES (%s, %s, %s, %s, %s)
                    ON CONFLICT (user_id, sha256) DO NOTHING
                    """,
                    (user_id, digest, file_bytes, len(file_bytes), detected_mime),
                )
                cur.execute(
                    "SELECT * FROM documents WHERE user_id = %s AND sha256 = %s",
                    (user_id, digest),
                )
                existing = cur.fetchone()
                if existing:
                    doc_row = existing
                    deduplicated = True
                    if extracted_text and not existing.get("extracted_text"):
                        cur.execute(
                            "UPDATE documents SET extracted_text = %s, updated_at = NOW() WHERE user_id = %s AND id = %s RETURNING *",
                            (extracted_text, user_id, existing["id"]),
                        )
                        doc_row = cur.fetchone()
                else:
                    did = _uid("doc")
                    cur.execute(
                        """
                        INSERT INTO documents (
                          user_id, id, sha256, filename, mime_type, size_bytes, page_count,
                          source_kind, source_url, upload_status, extracted_text
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'ready', %s)
                        RETURNING *
                        """,
                        (user_id, did, digest, clean_name, detected_mime, len(file_bytes), pages, skind, source_url, extracted_text),
                    )
                    doc_row = cur.fetchone()

                if chapter_id:
                    cur.execute("SELECT id FROM chapters WHERE user_id = %s AND id = %s", (user_id, chapter_id))
                    if not cur.fetchone():
                        raise NotFoundError(f"Chapter not found: {chapter_id}")
                    att_res = self._link_attachment(cur, user_id, chapter_id, doc_row["id"])
                    attached = att_res["attached"]
                    duplicate_attachment = att_res["duplicate"]
                    attachment_obj = att_res["attachment"]
            conn.commit()
        return {
            "document": self._format_document(doc_row),
            "deduplicated": deduplicated,
            "attached": attached,
            "duplicateAttachment": duplicate_attachment,
            "attachment": attachment_obj,
        }

    def store_link_document(
        self,
        user_id: str,
        url: str,
        *,
        title: str = "",
        chapter_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        clean_url = library_utils.validate_http_url(url)
        label = library_utils.derive_link_label(clean_url, title)
        deduplicated = False
        attached = False
        duplicate_attachment = False
        attachment_obj = None
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT * FROM documents WHERE user_id = %s AND source_kind = 'link' AND source_url = %s",
                    (user_id, clean_url),
                )
                existing = cur.fetchone()
                if existing:
                    doc_row = existing
                    deduplicated = True
                else:
                    did = _uid("doc")
                    cur.execute(
                        """
                        INSERT INTO documents (
                          user_id, id, sha256, filename, mime_type, size_bytes, page_count,
                          source_kind, source_url, upload_status
                        )
                        VALUES (%s, %s, NULL, %s, 'text/uri-list', 0, NULL, 'link', %s, 'ready')
                        RETURNING *
                        """,
                        (user_id, did, label, clean_url),
                    )
                    doc_row = cur.fetchone()
                if chapter_id:
                    cur.execute("SELECT id FROM chapters WHERE user_id = %s AND id = %s", (user_id, chapter_id))
                    if not cur.fetchone():
                        raise NotFoundError(f"Chapter not found: {chapter_id}")
                    att_res = self._link_attachment(cur, user_id, chapter_id, doc_row["id"])
                    attached = att_res["attached"]
                    duplicate_attachment = att_res["duplicate"]
                    attachment_obj = att_res["attachment"]
            conn.commit()
        return {
            "document": self._format_document(doc_row),
            "deduplicated": deduplicated,
            "attached": attached,
            "duplicateAttachment": duplicate_attachment,
            "attachment": attachment_obj,
        }

    def _link_attachment(self, cur: Any, user_id: str, chapter_id: str, document_id: str) -> Dict[str, Any]:
        cur.execute(
            """
            SELECT ca.id AS attachment_id, ca.chapter_id, ca.document_id, ca.created_at AS attached_at,
                   d.filename, d.mime_type, d.size_bytes, d.page_count, d.source_kind, d.source_url,
                   d.upload_status, d.sha256, (d.extracted_text IS NOT NULL AND d.extracted_text <> '') AS has_extracted_text
            FROM chapter_attachments ca
            JOIN documents d ON d.user_id = ca.user_id AND d.id = ca.document_id
            WHERE ca.user_id = %s AND ca.chapter_id = %s AND ca.document_id = %s
            """,
            (user_id, chapter_id, document_id),
        )
        existing = cur.fetchone()
        if existing:
            return {"attached": False, "duplicate": True, "attachment": self._format_attachment(existing)}
        aid = _uid("att")
        cur.execute(
            """
            INSERT INTO chapter_attachments (user_id, id, chapter_id, document_id, sort_order)
            VALUES (
              %s, %s, %s, %s,
              (SELECT COALESCE(MAX(sort_order), -1) + 1 FROM chapter_attachments WHERE user_id = %s AND chapter_id = %s)
            )
            """,
            (user_id, aid, chapter_id, document_id, user_id, chapter_id),
        )
        cur.execute(
            """
            SELECT ca.id AS attachment_id, ca.chapter_id, ca.document_id, ca.created_at AS attached_at,
                   d.filename, d.mime_type, d.size_bytes, d.page_count, d.source_kind, d.source_url,
                   d.upload_status, d.sha256, (d.extracted_text IS NOT NULL AND d.extracted_text <> '') AS has_extracted_text
            FROM chapter_attachments ca
            JOIN documents d ON d.user_id = ca.user_id AND d.id = ca.document_id
            WHERE ca.user_id = %s AND ca.id = %s
            """,
            (user_id, aid),
        )
        return {"attached": True, "duplicate": False, "attachment": self._format_attachment(cur.fetchone())}

    def attach_document_to_chapter(self, user_id: str, chapter_id: str, document_id: str) -> Dict[str, Any]:
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT id FROM chapters WHERE user_id = %s AND id = %s", (user_id, chapter_id))
                if not cur.fetchone():
                    raise NotFoundError(f"Chapter not found: {chapter_id}")
                cur.execute("SELECT id FROM documents WHERE user_id = %s AND id = %s", (user_id, document_id))
                if not cur.fetchone():
                    raise NotFoundError(f"Document not found: {document_id}")
                res = self._link_attachment(cur, user_id, chapter_id, document_id)
            conn.commit()
        return res

    def list_chapter_attachments(self, user_id: str, chapter_id: str) -> List[Dict[str, Any]]:
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT id FROM chapters WHERE user_id = %s AND id = %s", (user_id, chapter_id))
                if not cur.fetchone():
                    raise NotFoundError(f"Chapter not found: {chapter_id}")
                return self._fetch_chapter_attachments(cur, user_id, chapter_id)

    def remove_chapter_attachment(self, user_id: str, chapter_id: str, attachment_id: str) -> None:
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "DELETE FROM chapter_attachments WHERE user_id = %s AND chapter_id = %s AND (id = %s OR document_id = %s)",
                    (user_id, chapter_id, attachment_id, attachment_id),
                )
                if cur.rowcount == 0:
                    raise NotFoundError(f"Attachment not found: {attachment_id}")
            conn.commit()

    def list_documents(
        self,
        user_id: str,
        *,
        query: str = "",
        collection_id: Optional[str] = None,
        chapter_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        q = (query or "").strip()
        clauses = ["d.user_id = %s"]
        params: List[Any] = [user_id]
        if q:
            clauses.append("(d.filename ILIKE %s OR coalesce(d.source_url, '') ILIKE %s)")
            like = f"%{q}%"
            params.extend([like, like])
        if collection_id:
            clauses.append(
                """EXISTS (
                  SELECT 1 FROM chapter_attachments ca2
                  JOIN chapters c2 ON c2.user_id = ca2.user_id AND c2.id = ca2.chapter_id
                  WHERE ca2.user_id = d.user_id AND ca2.document_id = d.id
                    AND c2.collection_id = %s AND c2.status = 'active'
                )"""
            )
            params.append(collection_id)
        if chapter_id:
            clauses.append(
                """EXISTS (
                  SELECT 1 FROM chapter_attachments ca3
                  WHERE ca3.user_id = d.user_id AND ca3.document_id = d.id AND ca3.chapter_id = %s
                )"""
            )
            params.append(chapter_id)
        sql = f"""
            SELECT d.id, d.sha256, d.filename, d.mime_type, d.size_bytes, d.page_count,
                   d.source_kind, d.source_url, d.upload_status, d.created_at, d.updated_at,
                   (d.extracted_text IS NOT NULL AND d.extracted_text <> '') AS has_extracted_text,
                   COUNT(DISTINCT ca.chapter_id) AS attachment_count,
                   COALESCE(ARRAY_AGG(DISTINCT ca.chapter_id) FILTER (WHERE ca.chapter_id IS NOT NULL), ARRAY[]::text[]) AS chapter_ids
            FROM documents d
            LEFT JOIN chapter_attachments ca ON ca.user_id = d.user_id AND ca.document_id = d.id
            WHERE {' AND '.join(clauses)}
            GROUP BY d.user_id, d.id
            ORDER BY d.created_at DESC
        """
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                rows = cur.fetchall()
        return [self._format_document(r) for r in rows]

    def get_document(self, user_id: str, document_id: str) -> Dict[str, Any]:
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT d.*,
                           COUNT(DISTINCT ca.chapter_id) AS attachment_count,
                           COALESCE(ARRAY_AGG(DISTINCT ca.chapter_id) FILTER (WHERE ca.chapter_id IS NOT NULL), ARRAY[]::text[]) AS chapter_ids
                    FROM documents d
                    LEFT JOIN chapter_attachments ca ON ca.user_id = d.user_id AND ca.document_id = d.id
                    WHERE d.user_id = %s AND d.id = %s
                    GROUP BY d.user_id, d.id
                    """,
                    (user_id, document_id),
                )
                row = cur.fetchone()
        if not row:
            raise NotFoundError(f"Document not found: {document_id}")
        out = self._format_document(row)
        out["extractedText"] = row.get("extracted_text") or ""
        return out

    def get_document_content(self, user_id: str, document_id: str) -> Dict[str, Any]:
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT d.id, d.filename, d.mime_type, d.size_bytes, d.source_kind, d.source_url, b.data
                    FROM documents d
                    LEFT JOIN document_blobs b ON b.user_id = d.user_id AND b.sha256 = d.sha256
                    WHERE d.user_id = %s AND d.id = %s
                    """,
                    (user_id, document_id),
                )
                row = cur.fetchone()
        if not row:
            raise NotFoundError(f"Document not found: {document_id}")
        return {
            "id": row["id"],
            "filename": row["filename"],
            "mimeType": row["mime_type"],
            "sizeBytes": int(row["size_bytes"] or 0),
            "sourceKind": row["source_kind"],
            "sourceUrl": row["source_url"],
            "data": bytes(row["data"]) if row["data"] is not None else None,
        }

    def set_document_extracted_text(self, user_id: str, document_id: str, text: str) -> None:
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE documents SET extracted_text = %s, updated_at = NOW() WHERE user_id = %s AND id = %s",
                    (text or "", user_id, document_id),
                )
            conn.commit()

    def delete_document(self, user_id: str, document_id: str) -> None:
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT sha256 FROM documents WHERE user_id = %s AND id = %s FOR UPDATE", (user_id, document_id))
                row = cur.fetchone()
                if not row:
                    raise NotFoundError(f"Document not found: {document_id}")
                sha = row.get("sha256")
                cur.execute("DELETE FROM documents WHERE user_id = %s AND id = %s", (user_id, document_id))
                if sha:
                    cur.execute("SELECT 1 FROM documents WHERE user_id = %s AND sha256 = %s LIMIT 1", (user_id, sha))
                    if not cur.fetchone():
                        cur.execute("DELETE FROM document_blobs WHERE user_id = %s AND sha256 = %s", (user_id, sha))
            conn.commit()

    def set_chapter_language(self, user_id: str, chapter_id: str, language_label: str) -> None:
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE chapters SET detected_language = %s, updated_at = NOW() WHERE user_id = %s AND id = %s",
                    ((language_label or "").strip()[:80], user_id, chapter_id),
                )
            conn.commit()

    def delete_chapter(self, user_id: str, chapter_id: str) -> None:
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM chapters WHERE user_id = %s AND id = %s", (user_id, chapter_id))
                if cur.rowcount == 0:
                    raise NotFoundError(f"Chapter not found: {chapter_id}")
                cur.execute(
                    """
                    UPDATE proposals
                    SET backup_content = NULL,
                        status = CASE WHEN status = 'pending' THEN 'rejected' ELSE status END,
                        updated_at = NOW()
                    WHERE user_id = %s AND chapter_id = %s
                    """,
                    (user_id, chapter_id),
                )
            conn.commit()

    # ---- Pull Requests / Proposals ----

    def _insert_proposal(
        self,
        user_id: str,
        *,
        chapter_id: str,
        section_id: str,
        section_title: str,
        title: str,
        kind: str,
        source: str,
        summary: str,
        rationale: str,
        original_content: str,
        proposed_content: str,
        base_sha256: str,
        collection_id: Optional[str] = None,
        source_document_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        pid = _uid("pr")
        diff = compute_line_diff(original_content, proposed_content)
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO proposals (
                      user_id, id, chapter_id, section_id, section_title, collection_id, source_document_id,
                      title, kind, source, summary, rationale, status, original_content, proposed_content,
                      base_sha256, diff_json
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'pending', %s, %s, %s, %s)
                    RETURNING *
                    """,
                    (
                        user_id, pid, chapter_id, section_id, section_title, collection_id, source_document_id,
                        title, kind, source, summary, rationale, original_content, proposed_content,
                        base_sha256, Jsonb(diff),
                    ),
                )
                row = cur.fetchone()
            conn.commit()
        return self._format_proposal(row, include_content=True)

    def propose_chapter_edit(
        self,
        user_id: str,
        chapter_id: str,
        proposed_content: str,
        summary: str,
        rationale: str = "",
        *,
        kind: str = "edit",
        source: str = "sarvam",
        base_sha256: Optional[str] = None,
    ) -> Dict[str, Any]:
        ch = self.read_chapter(user_id, chapter_id)
        if base_sha256 and base_sha256 != ch["base_sha256"]:
            raise ConflictError("Chapter changed since you started this proposal.")
        return self._insert_proposal(
            user_id,
            chapter_id=ch["id"],
            section_id=ch["sectionId"],
            section_title=ch["sectionTitle"],
            collection_id=ch.get("collectionId"),
            title=ch["title"],
            kind=kind,
            source=source,
            summary=summary,
            rationale=rationale,
            original_content=ch["content"],
            proposed_content=proposed_content,
            base_sha256=ch["base_sha256"],
        )

    def propose_new_chapter(
        self,
        user_id: str,
        title: str,
        content: str,
        *,
        section_id: str = "general",
        section_title: str = "General",
        collection_id: Optional[str] = None,
        source_document_id: Optional[str] = None,
        summary: str = "",
        rationale: str = "",
        source: str = "pdf",
    ) -> Dict[str, Any]:
        clean_title = (title or "Untitled Chapter").strip()[:200]
        return self._insert_proposal(
            user_id,
            chapter_id="",
            section_id=_slugify(section_id, "general"),
            section_title=(section_title or "General").strip()[:100],
            collection_id=collection_id,
            source_document_id=source_document_id,
            title=clean_title,
            kind="new_chapter",
            source=source,
            summary=summary or f"Add chapter '{clean_title}'",
            rationale=rationale or "Proposed new chapter awaiting approval.",
            original_content="",
            proposed_content=content or "",
            base_sha256="",
        )

    def get_proposal(self, user_id: str, proposal_id: str) -> Dict[str, Any]:
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT * FROM proposals WHERE user_id = %s AND id = %s",
                    (user_id, proposal_id),
                )
                row = cur.fetchone()
                if not row:
                    raise NotFoundError(f"Proposal not found: {proposal_id}")
                out = self._format_proposal(row, include_content=True)
                if row["status"] == "pending" and row["chapter_id"]:
                    cur.execute(
                        "SELECT base_sha256 FROM chapters WHERE user_id = %s AND id = %s",
                        (user_id, row["chapter_id"]),
                    )
                    ch = cur.fetchone()
                    if ch and row["base_sha256"] and ch["base_sha256"] != row["base_sha256"]:
                        out["hasConflict"] = True
        return out

    def update_proposal(self, user_id: str, proposal_id: str, *, proposed_content: Optional[str] = None, summary: Optional[str] = None) -> Dict[str, Any]:
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT * FROM proposals WHERE user_id = %s AND id = %s FOR UPDATE",
                    (user_id, proposal_id),
                )
                row = cur.fetchone()
                if not row:
                    raise NotFoundError(f"Proposal not found: {proposal_id}")
                if row["status"] != "pending":
                    raise StoreError("Only pending proposals can be edited.")
                new_content = proposed_content if proposed_content is not None else row["proposed_content"]
                new_summary = summary if summary is not None else row["summary"]
                diff = compute_line_diff(row["original_content"], new_content)
                cur.execute(
                    """
                    UPDATE proposals
                    SET proposed_content = %s, summary = %s, diff_json = %s, updated_at = NOW()
                    WHERE user_id = %s AND id = %s
                    RETURNING *
                    """,
                    (new_content, new_summary, Jsonb(diff), user_id, proposal_id),
                )
                updated = cur.fetchone()
            conn.commit()
        return self._format_proposal(updated, include_content=True)

    def merge_proposal(self, user_id: str, proposal_id: str, *, force: bool = False) -> Dict[str, Any]:
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT * FROM proposals WHERE user_id = %s AND id = %s FOR UPDATE",
                    (user_id, proposal_id),
                )
                row = cur.fetchone()
                if not row:
                    raise NotFoundError(f"Proposal not found: {proposal_id}")
                if row["status"] != "pending":
                    raise StoreError("Proposal is not pending.")

                merged_sha = _sha256_text(row["proposed_content"])
                words, mins = _word_stats(row["proposed_content"])
                backup_content: Optional[str] = None
                target_cid = row["chapter_id"]

                if not target_cid:
                    sid = self._ensure_section(cur, user_id, row["section_id"], row["section_title"])
                    col_id, _ = self._resolve_collection_id(
                        cur, user_id, row.get("collection_id"),
                        section_id=row["section_id"],
                        section_title=row["section_title"],
                    )
                    src_type = library_utils.infer_source_type(
                        source_pages=row.get("source") or "",
                        section_id=row["section_id"],
                    )
                    target_cid = f"{_slugify(row['title'], 'chapter')}-{uuid.uuid4().hex[:6]}"
                    cur.execute(
                        """
                        INSERT INTO chapters (
                          user_id, id, section_id, collection_id, title, content, source_pages,
                          source_type, status, base_sha256, word_count, read_minutes, sort_order
                        )
                        VALUES (
                          %s, %s, %s, %s, %s, %s, %s, %s, 'active', %s, %s, %s,
                          (SELECT COALESCE(MAX(sort_order), -1) + 1 FROM chapters WHERE user_id = %s AND collection_id = %s)
                        )
                        """,
                        (
                            user_id, target_cid, sid, col_id, row["title"], row["proposed_content"],
                            row["source"] or "PR", src_type, merged_sha, words, mins, user_id, col_id,
                        ),
                    )
                    if row.get("source_document_id"):
                        cur.execute(
                            "SELECT id FROM documents WHERE user_id = %s AND id = %s",
                            (user_id, row["source_document_id"]),
                        )
                        if cur.fetchone():
                            self._link_attachment(cur, user_id, target_cid, row["source_document_id"])
                else:
                    cur.execute(
                        "SELECT content, base_sha256 FROM chapters WHERE user_id = %s AND id = %s FOR UPDATE",
                        (user_id, target_cid),
                    )
                    ch = cur.fetchone()
                    if not ch:
                        raise NotFoundError(f"Target chapter not found: {target_cid}")
                    if not force and row["base_sha256"] and ch["base_sha256"] != row["base_sha256"]:
                        raise ConflictError("Target chapter changed since this PR was created.")
                    backup_content = ch["content"]
                    cur.execute(
                        """
                        UPDATE chapters
                        SET content = %s, base_sha256 = %s, word_count = %s, read_minutes = %s, updated_at = NOW()
                        WHERE user_id = %s AND id = %s
                        """,
                        (row["proposed_content"], merged_sha, words, mins, user_id, target_cid),
                    )

                cur.execute(
                    """
                    UPDATE proposals
                    SET status = 'approved', chapter_id = %s, merged_sha256 = %s,
                        backup_content = %s, updated_at = NOW()
                    WHERE user_id = %s AND id = %s
                    RETURNING *
                    """,
                    (target_cid, merged_sha, backup_content, user_id, proposal_id),
                )
                updated = cur.fetchone()
            conn.commit()
        return self._format_proposal(updated, include_content=True)

    def reject_proposal(self, user_id: str, proposal_id: str) -> Dict[str, Any]:
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE proposals SET status = 'rejected', updated_at = NOW()
                    WHERE user_id = %s AND id = %s AND status = 'pending'
                    RETURNING *
                    """,
                    (user_id, proposal_id),
                )
                row = cur.fetchone()
                if not row:
                    raise NotFoundError(f"Pending proposal not found: {proposal_id}")
            conn.commit()
        return self._format_proposal(row, include_content=True)

    def revert_proposal(self, user_id: str, proposal_id: str) -> Dict[str, Any]:
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT * FROM proposals WHERE user_id = %s AND id = %s FOR UPDATE",
                    (user_id, proposal_id),
                )
                row = cur.fetchone()
                if not row:
                    raise NotFoundError(f"Proposal not found: {proposal_id}")
                if row["status"] != "approved" or row["backup_content"] is None:
                    raise StoreError("This proposal cannot be reverted.")
                cur.execute(
                    "SELECT base_sha256 FROM chapters WHERE user_id = %s AND id = %s FOR UPDATE",
                    (user_id, row["chapter_id"]),
                )
                ch = cur.fetchone()
                if not ch:
                    raise NotFoundError("Target chapter no longer exists.")
                if row["merged_sha256"] and ch["base_sha256"] != row["merged_sha256"]:
                    raise ConflictError("Chapter was modified after this merge; refusing automatic revert.")
                restored = row["backup_content"]
                sha = _sha256_text(restored)
                words, mins = _word_stats(restored)
                cur.execute(
                    """
                    UPDATE chapters
                    SET content = %s, base_sha256 = %s, word_count = %s, read_minutes = %s, updated_at = NOW()
                    WHERE user_id = %s AND id = %s
                    """,
                    (restored, sha, words, mins, user_id, row["chapter_id"]),
                )
                cur.execute(
                    """
                    UPDATE proposals
                    SET status = 'reverted', backup_content = NULL, updated_at = NOW()
                    WHERE user_id = %s AND id = %s
                    RETURNING *
                    """,
                    (user_id, proposal_id),
                )
                updated = cur.fetchone()
            conn.commit()
        return self._format_proposal(updated, include_content=True)

    # ---- Notes ----

    def list_notes(self, user_id: str) -> List[Dict[str, Any]]:
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT id, chapter_id, chapter_title, tag, pinned, text, created_at FROM notes WHERE user_id = %s ORDER BY created_at ASC",
                    (user_id,),
                )
                rows = cur.fetchall()
        return [
            {
                "id": n["id"],
                "chapterId": n["chapter_id"],
                "chapterTitle": n["chapter_title"],
                "tag": n["tag"],
                "pinned": bool(n["pinned"]),
                "text": n["text"],
                "createdAt": _iso(n["created_at"]),
            }
            for n in rows
        ]

    def add_note(
        self,
        user_id: str,
        text: str,
        *,
        tag: str = "Note",
        chapter_id: str = "",
        chapter_title: str = "General",
        pinned: bool = False,
    ) -> Dict[str, Any]:
        clean = (text or "").strip()
        if not clean:
            raise StoreError("Note text is required.")
        nid = _uid("note")
        clean_tag = tag if tag in ("Note", "Goal", "Mistake") else "Note"
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO notes (user_id, id, chapter_id, chapter_title, tag, pinned, text)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    RETURNING id, chapter_id, chapter_title, tag, pinned, text, created_at
                    """,
                    (user_id, nid, chapter_id or "", (chapter_title or "General")[:200], clean_tag, bool(pinned), clean),
                )
                n = cur.fetchone()
            conn.commit()
        return {
            "id": n["id"],
            "chapterId": n["chapter_id"],
            "chapterTitle": n["chapter_title"],
            "tag": n["tag"],
            "pinned": bool(n["pinned"]),
            "text": n["text"],
            "createdAt": _iso(n["created_at"]),
        }

    def toggle_note_pin(self, user_id: str, note_id: str) -> Dict[str, Any]:
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE notes SET pinned = NOT pinned
                    WHERE user_id = %s AND id = %s
                    RETURNING id, chapter_id, chapter_title, tag, pinned, text, created_at
                    """,
                    (user_id, note_id),
                )
                n = cur.fetchone()
                if not n:
                    raise NotFoundError(f"Note not found: {note_id}")
            conn.commit()
        return {
            "id": n["id"],
            "chapterId": n["chapter_id"],
            "chapterTitle": n["chapter_title"],
            "tag": n["tag"],
            "pinned": bool(n["pinned"]),
            "text": n["text"],
            "createdAt": _iso(n["created_at"]),
        }

    def delete_note(self, user_id: str, note_id: str) -> None:
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM notes WHERE user_id = %s AND id = %s", (user_id, note_id))
            conn.commit()

    # ---- Quizzes ----

    def list_quizzes(self, user_id: str) -> List[Dict[str, Any]]:
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT id, chapter_id, title, questions_json, last_score, created_at FROM quizzes WHERE user_id = %s ORDER BY created_at ASC",
                    (user_id,),
                )
                rows = cur.fetchall()
        return [
            {
                "id": q["id"],
                "chapterId": q["chapter_id"],
                "title": q["title"],
                "questions": q["questions_json"] or [],
                "lastScore": q["last_score"],
                "createdAt": _iso(q["created_at"]),
            }
            for q in rows
        ]

    def save_quiz(self, user_id: str, title: str, questions: List[Dict[str, Any]], *, chapter_id: str = "") -> Dict[str, Any]:
        qid = _uid("quiz")
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO quizzes (user_id, id, chapter_id, title, questions_json)
                    VALUES (%s, %s, %s, %s, %s)
                    RETURNING id, chapter_id, title, questions_json, last_score, created_at
                    """,
                    (user_id, qid, chapter_id or "", (title or "Quiz")[:200], Jsonb(questions)),
                )
                q = cur.fetchone()
            conn.commit()
        return {
            "id": q["id"],
            "chapterId": q["chapter_id"],
            "title": q["title"],
            "questions": q["questions_json"] or [],
            "lastScore": q["last_score"],
            "createdAt": _iso(q["created_at"]),
        }

    def score_quiz(self, user_id: str, quiz_id: str, score: int, total: int) -> Dict[str, Any]:
        label = f"{int(score)}/{int(total)}"
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE quizzes SET last_score = %s
                    WHERE user_id = %s AND id = %s
                    RETURNING id, chapter_id, title, questions_json, last_score, created_at
                    """,
                    (label, user_id, quiz_id),
                )
                q = cur.fetchone()
                if not q:
                    raise NotFoundError(f"Quiz not found: {quiz_id}")
            conn.commit()
        return {
            "id": q["id"],
            "chapterId": q["chapter_id"],
            "title": q["title"],
            "questions": q["questions_json"] or [],
            "lastScore": q["last_score"],
            "createdAt": _iso(q["created_at"]),
        }

    def delete_quiz(self, user_id: str, quiz_id: str) -> None:
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM quizzes WHERE user_id = %s AND id = %s", (user_id, quiz_id))
            conn.commit()

    # ---- Pomodoro ----

    def get_pomodoro(self, user_id: str) -> Dict[str, Any]:
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT settings_json FROM pomodoro_settings WHERE user_id = %s", (user_id,))
                srow = cur.fetchone()
                cur.execute(
                    "SELECT id, chapter_id, chapter_title, minutes, completed_at FROM pomodoro_sessions WHERE user_id = %s ORDER BY completed_at ASC",
                    (user_id,),
                )
                rows = cur.fetchall()
        return {
            "settings": {**DEFAULT_POMODORO_SETTINGS, **((srow or {}).get("settings_json") or {})},
            "sessions": [
                {
                    "id": r["id"],
                    "chapterId": r["chapter_id"],
                    "chapterTitle": r["chapter_title"],
                    "minutes": r["minutes"],
                    "completedAt": _iso(r["completed_at"]),
                }
                for r in rows
            ],
        }

    def log_pomodoro_session(self, user_id: str, chapter_title: str, minutes: int = 25, *, chapter_id: str = "") -> Dict[str, Any]:
        sid = _uid("pom")
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO pomodoro_sessions (user_id, id, chapter_id, chapter_title, minutes)
                    VALUES (%s, %s, %s, %s, %s)
                    RETURNING id, chapter_id, chapter_title, minutes, completed_at
                    """,
                    (user_id, sid, chapter_id or "", (chapter_title or "Study Session")[:200], max(1, min(180, int(minutes)))),
                )
                r = cur.fetchone()
            conn.commit()
        return {
            "id": r["id"],
            "chapterId": r["chapter_id"],
            "chapterTitle": r["chapter_title"],
            "minutes": r["minutes"],
            "completedAt": _iso(r["completed_at"]),
        }

    def update_pomodoro_settings(self, user_id: str, settings: Dict[str, Any]) -> Dict[str, Any]:
        merged = {**DEFAULT_POMODORO_SETTINGS, **(settings or {})}
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO pomodoro_settings (user_id, settings_json)
                    VALUES (%s, %s)
                    ON CONFLICT (user_id) DO UPDATE SET settings_json = EXCLUDED.settings_json
                    """,
                    (user_id, Jsonb(merged)),
                )
            conn.commit()
        return merged

    # ---- Full-Text Search (Per-User) ----

    def search_all(self, user_id: str, query: str, limit: int = 6) -> Dict[str, Any]:
        q = (query or "").strip()
        if not q:
            return {"engine": "postgres", "collections": [], "chapters": [], "documents": [], "notes": [], "quizzes": [], "proposals": []}
        like = f"%{q}%"
        lim = max(1, min(25, int(limit)))
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                self._ensure_default_collection(cur, user_id)
                cur.execute(
                    """
                    SELECT col.id, col.title, col.description,
                           COUNT(DISTINCT c.id) FILTER (WHERE c.status = 'active') AS chapter_count
                    FROM collections col
                    LEFT JOIN chapters c ON c.user_id = col.user_id AND c.collection_id = col.id
                    WHERE col.user_id = %s AND (col.title ILIKE %s OR col.description ILIKE %s)
                    GROUP BY col.user_id, col.id
                    ORDER BY col.is_default DESC, col.title ASC
                    LIMIT %s
                    """,
                    (user_id, like, like, lim),
                )
                col_rows = cur.fetchall()
                cur.execute(
                    """
                    SELECT c.id, c.section_id, COALESCE(s.title, c.section_id) AS section_title,
                           COALESCE(c.collection_id, %s) AS collection_id,
                           COALESCE(col.title, %s) AS collection_title,
                           c.source_type, c.status, c.title, c.content
                    FROM chapters c
                    LEFT JOIN sections s ON s.user_id = c.user_id AND s.id = c.section_id
                    LEFT JOIN collections col ON col.user_id = c.user_id AND col.id = c.collection_id
                    WHERE c.user_id = %s AND c.status <> 'trashed'
                      AND (c.tsv @@ plainto_tsquery('simple', %s) OR c.title ILIKE %s OR c.content ILIKE %s OR COALESCE(col.title, '') ILIKE %s)
                    ORDER BY ts_rank(c.tsv, plainto_tsquery('simple', %s)) DESC, c.updated_at DESC
                    LIMIT %s
                    """,
                    (
                        library_utils.DEFAULT_COLLECTION_ID,
                        library_utils.DEFAULT_COLLECTION_TITLE,
                        user_id, q, like, like, like, q, lim,
                    ),
                )
                ch_rows = cur.fetchall()
                cur.execute(
                    """
                    SELECT id, filename, mime_type, size_bytes, source_kind, source_url
                    FROM documents
                    WHERE user_id = %s AND (filename ILIKE %s OR coalesce(source_url, '') ILIKE %s)
                    ORDER BY created_at DESC
                    LIMIT %s
                    """,
                    (user_id, like, like, lim),
                )
                doc_rows = cur.fetchall()
                cur.execute(
                    """
                    SELECT id, chapter_id, chapter_title, tag, text
                    FROM notes
                    WHERE user_id = %s
                      AND (tsv @@ plainto_tsquery('simple', %s) OR text ILIKE %s OR chapter_title ILIKE %s)
                    ORDER BY ts_rank(tsv, plainto_tsquery('simple', %s)) DESC, created_at DESC
                    LIMIT %s
                    """,
                    (user_id, q, like, like, q, lim),
                )
                note_rows = cur.fetchall()
                cur.execute(
                    """
                    SELECT id, title, chapter_id
                    FROM quizzes
                    WHERE user_id = %s AND title ILIKE %s
                    ORDER BY created_at DESC
                    LIMIT %s
                    """,
                    (user_id, like, lim),
                )
                quiz_rows = cur.fetchall()
                cur.execute(
                    """
                    SELECT id, title, summary, status
                    FROM proposals
                    WHERE user_id = %s AND (title ILIKE %s OR summary ILIKE %s)
                    ORDER BY created_at DESC
                    LIMIT %s
                    """,
                    (user_id, like, like, lim),
                )
                pr_rows = cur.fetchall()
            conn.commit()

        chapters = []
        for r in ch_rows:
            snippet, highlights = _snippet_and_highlights(r["content"], q)
            chapters.append({
                "id": r["id"],
                "title": r["title"],
                "sectionTitle": r["section_title"],
                "collectionId": r["collection_id"],
                "collectionTitle": r["collection_title"],
                "sourceType": r.get("source_type") or "manual",
                "status": r.get("status") or "active",
                "snippet": snippet,
                "highlights": highlights,
            })
        notes = []
        for r in note_rows:
            snippet, highlights = _snippet_and_highlights(r["text"], q)
            notes.append({
                "id": r["id"],
                "chapterId": r["chapter_id"],
                "chapterTitle": r["chapter_title"],
                "tag": r["tag"],
                "text": r["text"],
                "snippet": snippet,
                "highlights": highlights,
            })
        return {
            "engine": "postgres",
            "collections": [
                {
                    "id": r["id"],
                    "title": r["title"],
                    "description": r.get("description") or "",
                    "chapterCount": int(r.get("chapter_count") or 0),
                }
                for r in col_rows
            ],
            "chapters": chapters,
            "documents": [
                {
                    "id": r["id"],
                    "filename": r["filename"],
                    "mimeType": r["mime_type"],
                    "sizeBytes": int(r["size_bytes"] or 0),
                    "sourceKind": r["source_kind"],
                    "sourceUrl": r.get("source_url"),
                }
                for r in doc_rows
            ],
            "notes": notes,
            "quizzes": [{"id": r["id"], "title": r["title"], "chapterId": r["chapter_id"]} for r in quiz_rows],
            "proposals": [{"id": r["id"], "title": r["title"], "summary": r["summary"], "status": r["status"]} for r in pr_rows],
        }

    # ---- Per-User Idempotency & AI Cache ----

    def get_idempotency(self, user_id: str, endpoint: str, idem_key: str) -> Optional[Dict[str, Any]]:
        clean = (idem_key or "").strip()
        if not clean:
            return None
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT status_code, response_json, expires_at
                    FROM idempotency_keys
                    WHERE user_id = %s AND endpoint = %s AND idem_key = %s
                    """,
                    (user_id, endpoint, clean),
                )
                row = cur.fetchone()
                if not row:
                    return None
                if row["expires_at"] <= _now():
                    cur.execute(
                        "DELETE FROM idempotency_keys WHERE user_id = %s AND endpoint = %s AND idem_key = %s",
                        (user_id, endpoint, clean),
                    )
                    conn.commit()
                    return None
        return {"status": int(row["status_code"]), "payload": row["response_json"]}

    def save_idempotency(
        self,
        user_id: str,
        endpoint: str,
        idem_key: str,
        status_code: int,
        payload: Any,
        ttl_sec: int = 7 * 24 * 3600,
    ) -> None:
        clean = (idem_key or "").strip()
        if not clean:
            return
        expires = _now() + timedelta(seconds=ttl_sec)
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO idempotency_keys (user_id, endpoint, idem_key, status_code, response_json, expires_at)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    ON CONFLICT (user_id, endpoint, idem_key) DO UPDATE SET
                      status_code = EXCLUDED.status_code,
                      response_json = EXCLUDED.response_json,
                      expires_at = EXCLUDED.expires_at
                    """,
                    (user_id, endpoint, clean, int(status_code), Jsonb(payload), expires),
                )
            conn.commit()

    def get_ai_cache(self, user_id: str, cache_key: str) -> Optional[Dict[str, Any]]:
        if not user_id or not cache_key:
            return None
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT payload_json FROM ai_cache
                    WHERE user_id = %s AND cache_key = %s AND expires_at > NOW()
                    """,
                    (user_id, cache_key),
                )
                row = cur.fetchone()
        if not row:
            return None
        payload = row.get("payload_json")
        return payload if isinstance(payload, dict) else None

    def set_ai_cache(
        self,
        user_id: str,
        cache_key: str,
        kind: str,
        model: str,
        payload: Dict[str, Any],
        *,
        ttl_sec: float = 30 * 24 * 3600,
    ) -> None:
        if not user_id or not cache_key:
            return
        expires = _now() + timedelta(seconds=max(60, int(ttl_sec)))
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO ai_cache (user_id, cache_key, kind, model, payload_json, expires_at)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    ON CONFLICT (user_id, cache_key) DO UPDATE SET
                        kind = EXCLUDED.kind,
                        model = EXCLUDED.model,
                        payload_json = EXCLUDED.payload_json,
                        expires_at = EXCLUDED.expires_at
                    """,
                    (user_id, cache_key, (kind or "ai")[:64], (model or "")[:64], Jsonb(payload), expires),
                )
            conn.commit()

    def clear_ai_cache(self, user_id: str) -> None:
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM ai_cache WHERE user_id = %s", (user_id,))
            conn.commit()

    def ai_cache_stats(self, user_id: str) -> Dict[str, Any]:
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*) AS cnt FROM ai_cache WHERE user_id = %s", (user_id,))
                cnt = int((cur.fetchone() or {}).get("cnt", 0))
        return {"engine": "postgres", "entries": cnt}

    # ---- AI Learning Workspace (Topics, Materials, SM-2 Flashcards, Assessments, Mastery) ----

    def _format_topic(self, r: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "id": r["id"],
            "chapterId": r["chapter_id"],
            "parentTopicId": r.get("parent_topic_id"),
            "code": r.get("code") or "",
            "title": r["title"],
            "topicLabel": r.get("topic_label") or "",
            "kind": r.get("kind") or "topic",
            "marks": r.get("marks"),
            "pageRef": r.get("page_ref") or "",
            "sourceExcerpt": r.get("source_excerpt") or "",
            "warnings": r.get("warnings_json") or [],
            "status": r.get("status") or "pending_review",
            "masteryScore": round(float(r.get("mastery_score") or 0.0), 1),
            "masteryStatus": r.get("mastery_status") or "not_started",
            "sortOrder": int(r.get("sort_order") or 0),
            "createdAt": _iso(r.get("created_at")),
            "updatedAt": _iso(r.get("updated_at")),
        }

    def _format_flashcard(self, r: Dict[str, Any]) -> Dict[str, Any]:
        card = {
            "id": r["id"],
            "chapterId": r["chapter_id"],
            "topicId": r.get("topic_id"),
            "cardType": r.get("card_type") or "qa",
            "front": r["front"],
            "back": r["back"],
            "hint": r.get("hint") or "",
            "pageRef": r.get("page_ref") or "",
            "sourceExcerpt": r.get("source_excerpt") or "",
            "easeFactor": round(float(r.get("ease_factor") or 2.5), 4),
            "intervalDays": int(r.get("interval_days") or 0),
            "repetitions": int(r.get("repetitions") or 0),
            "lapses": int(r.get("lapses") or 0),
            "dueAt": _iso(r.get("due_at")),
            "lastReviewedAt": _iso(r.get("last_reviewed_at")) if r.get("last_reviewed_at") else None,
            "lastRating": r.get("last_rating"),
            "status": r.get("status") or "new",
            "createdAt": _iso(r.get("created_at")),
        }
        card["intervalPreviews"] = learning_engine.preview_sm2_intervals(card)
        return card

    def _format_assessment(self, r: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "id": r["id"],
            "chapterId": r.get("chapter_id") or "",
            "title": r["title"],
            "mode": r.get("mode") or "quiz",
            "difficulty": r.get("difficulty") or "medium",
            "totalMarks": int(r.get("total_marks") or 0),
            "timeLimitMin": int(r.get("time_limit_min") or 0),
            "language": r.get("language") or "en-IN",
            "model": r.get("model") or "sarvam-105b",
            "promptVersion": r.get("prompt_version") or "learn-v1",
            "questions": r.get("questions_json") or [],
            "attempts": r.get("attempts_json") or [],
            "lastScore": r.get("last_score"),
            "lastPercent": round(float(r["last_percent"]), 1) if r.get("last_percent") is not None else None,
            "createdAt": _iso(r.get("created_at")),
            "updatedAt": _iso(r.get("updated_at")),
        }

    def replace_chapter_topics(self, user_id: str, chapter_id: str, items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        self.read_chapter(user_id, chapter_id)
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT * FROM topics WHERE user_id = %s AND chapter_id = %s",
                    (user_id, chapter_id),
                )
                existing_rows = cur.fetchall()
                by_key: Dict[str, Dict[str, Any]] = {}
                for er in existing_rows:
                    key_code = (er.get("code") or "").strip().lower()
                    key_title = (er.get("title") or "").strip().lower()
                    if key_code:
                        by_key[f"c:{key_code}"] = er
                    if key_title:
                        by_key[f"t:{key_title}"] = er

                kept_ids: List[str] = []
                for idx, raw in enumerate(items):
                    code = str(raw.get("code") or "").strip()[:32]
                    title = str(raw.get("title") or "Untitled Topic").strip()[:280]
                    topic_label = str(raw.get("topic_label") or raw.get("topicLabel") or "").strip()[:120]
                    kind = str(raw.get("kind") or "topic").strip().lower()
                    if kind not in ("topic", "question", "subquestion", "concept", "formula"):
                        kind = "topic"
                    marks_raw = raw.get("marks")
                    marks = int(marks_raw) if marks_raw not in (None, "") else None
                    page_ref = str(raw.get("page_ref") or raw.get("pageRef") or "").strip()[:60]
                    excerpt = str(raw.get("source_excerpt") or raw.get("sourceExcerpt") or "").strip()[:800]
                    warnings = raw.get("warnings") if isinstance(raw.get("warnings"), list) else []

                    match = (
                        by_key.get(f"c:{code.lower()}") if code else None
                    ) or by_key.get(f"t:{title.lower()}")

                    if match and match["id"] not in kept_ids:
                        tid = match["id"]
                        kept_ids.append(tid)
                        cur.execute(
                            """
                            UPDATE topics
                            SET code = %s, title = %s, topic_label = %s, kind = %s, marks = %s,
                                page_ref = %s, source_excerpt = %s, warnings_json = %s,
                                sort_order = %s, updated_at = NOW()
                            WHERE user_id = %s AND id = %s
                            """,
                            (code, title, topic_label, kind, marks, page_ref, excerpt, Jsonb(warnings), idx, user_id, tid),
                        )
                    else:
                        tid = _uid("top")
                        kept_ids.append(tid)
                        cur.execute(
                            """
                            INSERT INTO topics (
                              user_id, id, chapter_id, code, title, topic_label, kind, marks,
                              page_ref, source_excerpt, warnings_json, status, sort_order
                            )
                            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'pending_review', %s)
                            """,
                            (user_id, tid, chapter_id, code, title, topic_label, kind, marks, page_ref, excerpt, Jsonb(warnings), idx),
                        )

                if kept_ids:
                    cur.execute(
                        "UPDATE flashcards SET topic_id = NULL WHERE user_id = %s AND chapter_id = %s AND topic_id IS NOT NULL AND NOT (topic_id = ANY(%s))",
                        (user_id, chapter_id, kept_ids),
                    )
                    cur.execute(
                        "DELETE FROM topics WHERE user_id = %s AND chapter_id = %s AND NOT (id = ANY(%s))",
                        (user_id, chapter_id, kept_ids),
                    )
                else:
                    cur.execute(
                        "UPDATE flashcards SET topic_id = NULL WHERE user_id = %s AND chapter_id = %s AND topic_id IS NOT NULL",
                        (user_id, chapter_id),
                    )
                    cur.execute("DELETE FROM topics WHERE user_id = %s AND chapter_id = %s", (user_id, chapter_id))
            conn.commit()
        return self.list_topics(user_id, chapter_id=chapter_id)

    def list_topics(self, user_id: str, *, chapter_id: Optional[str] = None) -> List[Dict[str, Any]]:
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                if chapter_id:
                    cur.execute(
                        "SELECT * FROM topics WHERE user_id = %s AND chapter_id = %s ORDER BY sort_order, created_at",
                        (user_id, chapter_id),
                    )
                else:
                    cur.execute(
                        "SELECT * FROM topics WHERE user_id = %s ORDER BY chapter_id, sort_order, created_at",
                        (user_id,),
                    )
                rows = cur.fetchall()
        return [self._format_topic(r) for r in rows]

    def get_topic(self, user_id: str, topic_id: str) -> Dict[str, Any]:
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM topics WHERE user_id = %s AND id = %s", (user_id, topic_id))
                row = cur.fetchone()
        if not row:
            raise NotFoundError(f"Topic not found: {topic_id}")
        return self._format_topic(row)

    def create_topic(self, user_id: str, chapter_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        self.read_chapter(user_id, chapter_id)
        tid = _uid("top")
        title = str(payload.get("title") or "").strip()[:280]
        if not title:
            raise StoreError("Topic title is required.")
        code = str(payload.get("code") or "").strip()[:32]
        topic_label = str(payload.get("topic_label") or payload.get("topicLabel") or "").strip()[:120]
        kind = str(payload.get("kind") or "topic").strip().lower()
        if kind not in ("topic", "question", "subquestion", "concept", "formula"):
            kind = "topic"
        marks_raw = payload.get("marks")
        marks = int(marks_raw) if marks_raw not in (None, "") else None
        page_ref = str(payload.get("page_ref") or payload.get("pageRef") or "Page 1").strip()[:60]
        excerpt = str(payload.get("source_excerpt") or payload.get("sourceExcerpt") or "").strip()[:800]
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO topics (
                      user_id, id, chapter_id, code, title, topic_label, kind, marks,
                      page_ref, source_excerpt, status, sort_order
                    )
                    VALUES (
                      %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'approved',
                      (SELECT COALESCE(MAX(sort_order), -1) + 1 FROM topics WHERE user_id = %s AND chapter_id = %s)
                    )
                    RETURNING *
                    """,
                    (user_id, tid, chapter_id, code, title, topic_label, kind, marks, page_ref, excerpt, user_id, chapter_id),
                )
                row = cur.fetchone()
            conn.commit()
        return self._format_topic(row)

    def update_topic(self, user_id: str, topic_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM topics WHERE user_id = %s AND id = %s FOR UPDATE", (user_id, topic_id))
                row = cur.fetchone()
                if not row:
                    raise NotFoundError(f"Topic not found: {topic_id}")
                title = str(payload.get("title") if payload.get("title") is not None else row["title"]).strip()[:280] or row["title"]
                code = str(payload.get("code") if payload.get("code") is not None else row["code"]).strip()[:32]
                topic_label = str(payload.get("topic_label") if payload.get("topic_label") is not None else (payload.get("topicLabel") if payload.get("topicLabel") is not None else row["topic_label"])).strip()[:120]
                kind = str(payload.get("kind") if payload.get("kind") is not None else row["kind"]).strip().lower()
                if kind not in ("topic", "question", "subquestion", "concept", "formula"):
                    kind = row["kind"]
                if "marks" in payload:
                    marks_raw = payload.get("marks")
                    marks = int(marks_raw) if marks_raw not in (None, "") else None
                else:
                    marks = row["marks"]
                page_ref = str(payload.get("page_ref") if payload.get("page_ref") is not None else (payload.get("pageRef") if payload.get("pageRef") is not None else row["page_ref"])).strip()[:60]
                excerpt = str(payload.get("source_excerpt") if payload.get("source_excerpt") is not None else (payload.get("sourceExcerpt") if payload.get("sourceExcerpt") is not None else row["source_excerpt"])).strip()[:800]
                status = str(payload.get("status") if payload.get("status") is not None else row["status"]).strip().lower()
                if status not in ("pending_review", "approved"):
                    status = row["status"]
                cur.execute(
                    """
                    UPDATE topics
                    SET code = %s, title = %s, topic_label = %s, kind = %s, marks = %s,
                        page_ref = %s, source_excerpt = %s, status = %s, updated_at = NOW()
                    WHERE user_id = %s AND id = %s
                    RETURNING *
                    """,
                    (code, title, topic_label, kind, marks, page_ref, excerpt, status, user_id, topic_id),
                )
                updated = cur.fetchone()
            conn.commit()
        return self._format_topic(updated)

    def approve_chapter_topics(self, user_id: str, chapter_id: str) -> List[Dict[str, Any]]:
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE topics SET status = 'approved', updated_at = NOW() WHERE user_id = %s AND chapter_id = %s",
                    (user_id, chapter_id),
                )
            conn.commit()
        return self.list_topics(user_id, chapter_id=chapter_id)

    def delete_topic(self, user_id: str, topic_id: str) -> None:
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE flashcards SET topic_id = NULL WHERE user_id = %s AND topic_id = %s", (user_id, topic_id))
                cur.execute("DELETE FROM topics WHERE user_id = %s AND id = %s", (user_id, topic_id))
                if cur.rowcount == 0:
                    raise NotFoundError(f"Topic not found: {topic_id}")
            conn.commit()

    def get_learning_material(self, user_id: str, topic_id: str, language: str = "en-IN") -> Optional[Dict[str, Any]]:
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT * FROM learning_materials WHERE user_id = %s AND topic_id = %s AND language = %s",
                    (user_id, topic_id, language),
                )
                row = cur.fetchone()
        if not row:
            return None
        return {
            "id": row["id"],
            "chapterId": row["chapter_id"],
            "topicId": row["topic_id"],
            "language": row["language"],
            "model": row["model"],
            "promptVersion": row["prompt_version"],
            "sourceSha256": row["source_sha256"],
            "material": row["material_json"] or {},
            "createdAt": _iso(row["created_at"]),
            "updatedAt": _iso(row["updated_at"]),
        }

    def save_learning_material(
        self,
        user_id: str,
        chapter_id: str,
        topic_id: str,
        *,
        language: str,
        model: str,
        prompt_version: str,
        source_sha256: str,
        material: Dict[str, Any],
    ) -> Dict[str, Any]:
        mid = _uid("mat")
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO learning_materials (
                      user_id, id, chapter_id, topic_id, language, model,
                      prompt_version, source_sha256, material_json, updated_at
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, NOW())
                    ON CONFLICT (user_id, topic_id, language) DO UPDATE SET
                      model = EXCLUDED.model,
                      prompt_version = EXCLUDED.prompt_version,
                      source_sha256 = EXCLUDED.source_sha256,
                      material_json = EXCLUDED.material_json,
                      updated_at = NOW()
                    RETURNING *
                    """,
                    (user_id, mid, chapter_id, topic_id, language, model, prompt_version, source_sha256, Jsonb(material)),
                )
                row = cur.fetchone()
            conn.commit()
        return {
            "id": row["id"],
            "chapterId": row["chapter_id"],
            "topicId": row["topic_id"],
            "language": row["language"],
            "model": row["model"],
            "promptVersion": row["prompt_version"],
            "sourceSha256": row["source_sha256"],
            "material": row["material_json"] or {},
            "createdAt": _iso(row["created_at"]),
            "updatedAt": _iso(row["updated_at"]),
        }

    def list_learning_materials(self, user_id: str, chapter_id: str) -> List[Dict[str, Any]]:
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT * FROM learning_materials WHERE user_id = %s AND chapter_id = %s ORDER BY updated_at DESC",
                    (user_id, chapter_id),
                )
                rows = cur.fetchall()
        return [
            {
                "id": row["id"],
                "chapterId": row["chapter_id"],
                "topicId": row["topic_id"],
                "language": row["language"],
                "model": row["model"],
                "promptVersion": row["prompt_version"],
                "sourceSha256": row["source_sha256"],
                "material": row["material_json"] or {},
                "createdAt": _iso(row["created_at"]),
                "updatedAt": _iso(row["updated_at"]),
            }
            for row in rows
        ]

    def create_flashcards_bulk(
        self,
        user_id: str,
        chapter_id: str,
        cards: List[Dict[str, Any]],
        *,
        topic_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        self.read_chapter(user_id, chapter_id)
        if not cards:
            return []
        created_ids: List[str] = []
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                for raw in cards:
                    front = str(raw.get("front") or "").strip()
                    back = str(raw.get("back") or "").strip()
                    if not front or not back:
                        continue
                    cid = _uid("fc")
                    created_ids.append(cid)
                    ctype = str(raw.get("card_type") or raw.get("cardType") or "qa").strip().lower()
                    if ctype not in ("qa", "definition", "formula", "example"):
                        ctype = "qa"
                    hint = str(raw.get("hint") or "").strip()[:300]
                    page_ref = str(raw.get("page_ref") or raw.get("pageRef") or "").strip()[:60]
                    excerpt = str(raw.get("source_excerpt") or raw.get("sourceExcerpt") or "").strip()[:500]
                    tid = raw.get("topic_id") or raw.get("topicId") or topic_id
                    cur.execute(
                        """
                        INSERT INTO flashcards (
                          user_id, id, chapter_id, topic_id, card_type, front, back,
                          hint, page_ref, source_excerpt
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        """,
                        (user_id, cid, chapter_id, tid or None, ctype, front[:600], back[:1500], hint, page_ref, excerpt),
                    )
                if not created_ids:
                    return []
                cur.execute(
                    "SELECT * FROM flashcards WHERE user_id = %s AND id = ANY(%s) ORDER BY created_at",
                    (user_id, created_ids),
                )
                rows = cur.fetchall()
            conn.commit()
        return [self._format_flashcard(r) for r in rows]

    def list_flashcards(
        self,
        user_id: str,
        *,
        chapter_id: Optional[str] = None,
        topic_id: Optional[str] = None,
        due_only: bool = False,
        status: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        clauses = ["user_id = %s"]
        params: List[Any] = [user_id]
        if chapter_id:
            clauses.append("chapter_id = %s")
            params.append(chapter_id)
        if topic_id:
            clauses.append("topic_id = %s")
            params.append(topic_id)
        if due_only:
            clauses.append("due_at <= NOW()")
        if status in ("new", "learning", "mastered", "forgotten"):
            clauses.append("status = %s")
            params.append(status)
        sql = f"SELECT * FROM flashcards WHERE {' AND '.join(clauses)} ORDER BY due_at ASC, created_at ASC"
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                rows = cur.fetchall()
        return [self._format_flashcard(r) for r in rows]

    def get_flashcard(self, user_id: str, card_id: str) -> Dict[str, Any]:
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM flashcards WHERE user_id = %s AND id = %s", (user_id, card_id))
                row = cur.fetchone()
        if not row:
            raise NotFoundError(f"Flashcard not found: {card_id}")
        return self._format_flashcard(row)

    def review_flashcard(self, user_id: str, card_id: str, rating: str) -> Dict[str, Any]:
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM flashcards WHERE user_id = %s AND id = %s FOR UPDATE", (user_id, card_id))
                row = cur.fetchone()
                if not row:
                    raise NotFoundError(f"Flashcard not found: {card_id}")
                sm2 = learning_engine.compute_sm2_review(
                    rating=rating,
                    ease_factor=float(row["ease_factor"]),
                    interval_days=int(row["interval_days"]),
                    repetitions=int(row["repetitions"]),
                    lapses=int(row["lapses"]),
                )
                cur.execute(
                    """
                    UPDATE flashcards
                    SET ease_factor = %s, interval_days = %s, repetitions = %s, lapses = %s,
                        due_at = %s, last_reviewed_at = NOW(), last_rating = %s, status = %s
                    WHERE user_id = %s AND id = %s
                    RETURNING *
                    """,
                    (
                        sm2["new_ease"], sm2["new_interval"], sm2["repetitions"], sm2["lapses"],
                        sm2["due_at"], sm2["rating"], sm2["status"], user_id, card_id,
                    ),
                )
                updated = cur.fetchone()
                rev_id = _uid("fcr")
                cur.execute(
                    """
                    INSERT INTO flashcard_reviews (
                      user_id, id, card_id, rating, quality, prev_interval,
                      new_interval, prev_ease, new_ease
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        user_id, rev_id, card_id, sm2["rating"], sm2["quality"],
                        sm2["prev_interval"], sm2["new_interval"], sm2["prev_ease"], sm2["new_ease"],
                    ),
                )
            conn.commit()
        self.record_learning_event(
            user_id,
            chapter_id=updated["chapter_id"],
            topic_id=updated.get("topic_id"),
            event_type="flashcard",
            score_pct=sm2["mastery_signal"],
            meta={"card_id": card_id, "rating": sm2["rating"], "interval_days": sm2["new_interval"]},
        )
        return {"card": self._format_flashcard(updated), "sm2": sm2}

    def delete_flashcard(self, user_id: str, card_id: str) -> None:
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM flashcards WHERE user_id = %s AND id = %s", (user_id, card_id))
            conn.commit()

    def list_flashcard_reviews(self, user_id: str, *, card_id: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
        lim = max(1, min(int(limit), 200))
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                if card_id:
                    cur.execute(
                        "SELECT * FROM flashcard_reviews WHERE user_id = %s AND card_id = %s ORDER BY reviewed_at DESC LIMIT %s",
                        (user_id, card_id, lim),
                    )
                else:
                    cur.execute(
                        "SELECT * FROM flashcard_reviews WHERE user_id = %s ORDER BY reviewed_at DESC LIMIT %s",
                        (user_id, lim),
                    )
                rows = cur.fetchall()
        return [
            {
                "id": r["id"],
                "cardId": r["card_id"],
                "rating": r["rating"],
                "quality": int(r["quality"]),
                "prevInterval": int(r["prev_interval"]),
                "newInterval": int(r["new_interval"]),
                "prevEase": float(r["prev_ease"]),
                "newEase": float(r["new_ease"]),
                "reviewedAt": _iso(r["reviewed_at"]),
            }
            for r in rows
        ]

    def save_assessment(self, user_id: str, chapter_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        aid = _uid("asmt")
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO assessments (
                      user_id, id, chapter_id, title, mode, difficulty, total_marks,
                      time_limit_min, language, model, prompt_version, questions_json
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    RETURNING *
                    """,
                    (
                        user_id, aid, chapter_id or "",
                        str(payload.get("title") or "Practice Assessment")[:180],
                        str(payload.get("mode") or "quiz"),
                        str(payload.get("difficulty") or "medium"),
                        int(payload.get("total_marks") or 0),
                        int(payload.get("time_limit_min") or 0),
                        str(payload.get("language") or "en-IN"),
                        str(payload.get("model") or "sarvam-105b"),
                        str(payload.get("prompt_version") or "learn-v1"),
                        Jsonb(payload.get("questions") or []),
                    ),
                )
                row = cur.fetchone()
            conn.commit()
        return self._format_assessment(row)

    def list_assessments(self, user_id: str, *, chapter_id: Optional[str] = None) -> List[Dict[str, Any]]:
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                if chapter_id:
                    cur.execute(
                        "SELECT * FROM assessments WHERE user_id = %s AND chapter_id = %s ORDER BY created_at DESC",
                        (user_id, chapter_id),
                    )
                else:
                    cur.execute(
                        "SELECT * FROM assessments WHERE user_id = %s ORDER BY created_at DESC",
                        (user_id,),
                    )
                rows = cur.fetchall()
        return [self._format_assessment(r) for r in rows]

    def get_assessment(self, user_id: str, assessment_id: str) -> Dict[str, Any]:
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM assessments WHERE user_id = %s AND id = %s", (user_id, assessment_id))
                row = cur.fetchone()
        if not row:
            raise NotFoundError(f"Assessment not found: {assessment_id}")
        return self._format_assessment(row)

    def record_assessment_attempt(self, user_id: str, assessment_id: str, attempt: Dict[str, Any]) -> Dict[str, Any]:
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM assessments WHERE user_id = %s AND id = %s FOR UPDATE", (user_id, assessment_id))
                row = cur.fetchone()
                if not row:
                    raise NotFoundError(f"Assessment not found: {assessment_id}")
                attempts = list(row.get("attempts_json") or [])
                attempts.append(attempt)
                attempts = attempts[-20:]
                score_label = f"{attempt.get('marksEarned', 0)}/{attempt.get('marksPossible', 0)}"
                pct = float(attempt.get("percent") or 0.0)
                cur.execute(
                    """
                    UPDATE assessments
                    SET attempts_json = %s, last_score = %s, last_percent = %s, updated_at = NOW()
                    WHERE user_id = %s AND id = %s
                    RETURNING *
                    """,
                    (Jsonb(attempts), score_label, pct, user_id, assessment_id),
                )
                updated = cur.fetchone()
            conn.commit()
        return self._format_assessment(updated)

    def delete_assessment(self, user_id: str, assessment_id: str) -> None:
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM assessments WHERE user_id = %s AND id = %s", (user_id, assessment_id))
            conn.commit()

    def record_learning_event(
        self,
        user_id: str,
        *,
        chapter_id: str = "",
        topic_id: Optional[str] = None,
        event_type: str,
        score_pct: float,
        marks_earned: Optional[float] = None,
        marks_possible: Optional[float] = None,
        meta: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        eid = _uid("lev")
        clamped = round(max(0.0, min(100.0, float(score_pct))), 2)
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO learning_events (
                      user_id, id, chapter_id, topic_id, event_type, score_pct,
                      marks_earned, marks_possible, meta_json
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                    RETURNING *
                    """,
                    (user_id, eid, chapter_id or "", topic_id or None, event_type, clamped, marks_earned, marks_possible, Jsonb(meta or {})),
                )
                ev_row = cur.fetchone()
                if topic_id:
                    cur.execute(
                        """
                        SELECT event_type, score_pct FROM learning_events
                        WHERE user_id = %s AND topic_id = %s
                        ORDER BY created_at ASC
                        """,
                        (user_id, topic_id),
                    )
                    t_events = cur.fetchall()
                    mastery = learning_engine.compute_topic_mastery(t_events)
                    cur.execute(
                        """
                        UPDATE topics
                        SET mastery_score = %s, mastery_status = %s, updated_at = NOW()
                        WHERE user_id = %s AND id = %s
                        """,
                        (mastery["mastery_score"], mastery["mastery_status"], user_id, topic_id),
                    )
            conn.commit()
        return {
            "id": ev_row["id"],
            "chapterId": ev_row["chapter_id"],
            "topicId": ev_row.get("topic_id"),
            "eventType": ev_row["event_type"],
            "scorePct": float(ev_row["score_pct"]),
            "createdAt": _iso(ev_row["created_at"]),
        }

    def list_learning_events(
        self,
        user_id: str,
        *,
        topic_id: Optional[str] = None,
        chapter_id: Optional[str] = None,
        limit: int = 100,
    ) -> List[Dict[str, Any]]:
        clauses = ["user_id = %s"]
        params: List[Any] = [user_id]
        if topic_id:
            clauses.append("topic_id = %s")
            params.append(topic_id)
        if chapter_id:
            clauses.append("chapter_id = %s")
            params.append(chapter_id)
        params.append(max(1, min(int(limit), 300)))
        sql = f"SELECT * FROM learning_events WHERE {' AND '.join(clauses)} ORDER BY created_at DESC LIMIT %s"
        with self.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                rows = cur.fetchall()
        return [
            {
                "id": r["id"],
                "chapterId": r["chapter_id"],
                "topicId": r.get("topic_id"),
                "eventType": r["event_type"],
                "scorePct": float(r["score_pct"]),
                "marksEarned": float(r["marks_earned"]) if r.get("marks_earned") is not None else None,
                "marksPossible": float(r["marks_possible"]) if r.get("marks_possible") is not None else None,
                "meta": r.get("meta_json") or {},
                "createdAt": _iso(r["created_at"]),
            }
            for r in rows
        ]

    def get_learning_dashboard(self, user_id: str) -> Dict[str, Any]:
        chapters = self.list_chapters(user_id)
        topics = self.list_topics(user_id)
        flashcards = self.list_flashcards(user_id)
        assessments = self.list_assessments(user_id)
        legacy_quizzes = self.list_quizzes(user_id)
        return learning_engine.build_dashboard_summary(
            chapters=chapters,
            topics=topics,
            flashcards=flashcards,
            assessments=assessments,
            legacy_quizzes=legacy_quizzes,
        )

    def export_user_data(self, user_id: str) -> Dict[str, Any]:
        user = self.get_user_by_id(user_id)
        book = self.get_book(user_id)
        full_chapters = [
            self.read_chapter(user_id, c["id"])
            for c in (self.list_chapters(user_id) + book.get("archivedChapters", []) + book.get("trashedChapters", []))
        ]
        return {
            "exportedAt": _now().isoformat(),
            "user": user,
            "collections": self.list_collections(user_id),
            "documents": self.list_documents(user_id),
            "chapters": full_chapters,
            "proposals": book["proposals"],
            "notes": book["notes"],
            "quizzes": book["quizzes"],
            "pomodoro": book["pomodoro"],
            "topics": self.list_topics(user_id),
            "flashcards": self.list_flashcards(user_id),
            "flashcardReviews": self.list_flashcard_reviews(user_id, limit=200),
            "assessments": self.list_assessments(user_id),
            "learningEvents": self.list_learning_events(user_id, limit=300),
        }
