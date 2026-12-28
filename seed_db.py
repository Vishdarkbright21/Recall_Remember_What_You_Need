"""Apply schema and idempotent SQL seed migrations to a PostgreSQL database.

Usage:
    python seed_db.py
    python seed_db.py --database-url "postgresql://postgres:PASS@HOST:5432/DB"
    python seed_db.py --dry-run
    python seed_db.py --reset
    python seed_db.py --reset-only
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import List
from urllib.parse import urlparse

from env_config import load_env

ROOT = Path(__file__).resolve().parent
SCHEMA_PATH = ROOT / "db_schema.sql"
MIGRATIONS_DIR = ROOT / "migrations"
SEED_USER_PREFIX = "usr_seed_%"


def _mask_dsn(dsn: str) -> str:
    try:
        parsed = urlparse(dsn)
        host = parsed.hostname or "<unknown-host>"
        port = f":{parsed.port}" if parsed.port else ""
        db = (parsed.path or "").lstrip("/") or "<default-db>"
        user = parsed.username or "<unknown-user>"
        return f"{parsed.scheme or 'postgresql'}://{user}:***@{host}{port}/{db}"
    except Exception:
        return "<unparseable DATABASE_URL>"


def _is_neon_host(dsn: str) -> bool:
    try:
        host = (urlparse(dsn).hostname or "").lower()
        return host.endswith(".neon.tech") or host == "neon.tech"
    except Exception:
        return False


def _list_migrations(migrations_dir: Path) -> List[Path]:
    if not migrations_dir.exists():
        return []
    return sorted(p for p in migrations_dir.glob("*.sql") if p.is_file())


def main() -> int:
    parser = argparse.ArgumentParser(description="Initialize schema and run SQL seed migrations.")
    parser.add_argument(
        "--database-url",
        default="",
        help="Override DATABASE_URL from .env/environment.",
    )
    parser.add_argument(
        "--skip-schema",
        action="store_true",
        help="Skip running db_schema.sql before migrations.",
    )
    parser.add_argument(
        "--reset",
        action="store_true",
        help="Delete previously seeded demo users (id LIKE 'usr_seed_%') before re-seeding.",
    )
    parser.add_argument(
        "--reset-only",
        action="store_true",
        help="Delete previously seeded demo users (id LIKE 'usr_seed_%') and exit.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Test database connectivity, print PostgreSQL version, and exit.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show target database and migration files without executing SQL.",
    )
    parser.add_argument(
        "--allow-neon",
        action="store_true",
        help="Allow running seed migrations against a Neon (*.neon.tech) host.",
    )
    args = parser.parse_args()

    load_env()
    dsn = (args.database_url or os.environ.get("DATABASE_URL") or "").strip()
    if not dsn:
        print("Error: DATABASE_URL is missing. Set it in .env or pass --database-url.", file=sys.stderr)
        return 1

    migrations = _list_migrations(MIGRATIONS_DIR)
    print(f"Target DB: {_mask_dsn(dsn)}")
    if not args.skip_schema and not args.reset_only:
        print(f"Schema:    {SCHEMA_PATH.name}")
    if not args.reset_only:
        if migrations:
            print(f"Migrations ({len(migrations)}): {', '.join(m.name for m in migrations)}")
        else:
            print("Migrations: (none found in migrations/)")

    if _is_neon_host(dsn) and not args.allow_neon:
        print(
            "\nRefusing to modify a Neon (*.neon.tech) database without --allow-neon.\n"
            "Update DATABASE_URL in .env to your instance Postgres URL, pass --database-url,\n"
            "or re-run with --allow-neon if you intentionally want to seed Neon.",
            file=sys.stderr,
        )
        return 2

    if args.dry_run:
        print("\nDry run complete. No database changes were made.")
        return 0

    import psycopg

    with psycopg.connect(dsn, autocommit=True, connect_timeout=10) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT version()")
            version = cur.fetchone()[0]
            print(f"Connected: {version}")
            if args.check:
                return 0

            if not args.skip_schema and not args.reset_only:
                print(f"Applying {SCHEMA_PATH.name}...")
                cur.execute(SCHEMA_PATH.read_text(encoding="utf-8"))

            if args.reset or args.reset_only:
                cur.execute("DELETE FROM users WHERE id LIKE %s", (SEED_USER_PREFIX,))
                print(f"Removed {cur.rowcount} seeded demo user(s).")
                if args.reset_only:
                    return 0

            env_name = (os.environ.get("APP_ENV") or os.environ.get("ENV") or os.environ.get("NODE_ENV") or "").strip().lower()
            seed_demo = (os.environ.get("RECALL_SEED_DEMO") or "").strip().lower() in ("1", "true", "yes", "on")
            is_prod = env_name in ("prod", "production")

            for mig in migrations:
                if "dummy_users" in mig.name.lower():
                    if is_prod or not seed_demo:
                        reason = "production environment" if is_prod else "RECALL_SEED_DEMO=1 not set"
                        print(f"Skipping {mig.relative_to(ROOT)} ({reason}).")
                        continue
                print(f"Applying {mig.relative_to(ROOT)}...")
                cur.execute(mig.read_text(encoding="utf-8"))

            if seed_demo and not is_prod:
                cur.execute(
                    "SELECT id, email, display_name FROM users WHERE id LIKE %s ORDER BY id",
                    (SEED_USER_PREFIX,),
                )
                seeded = cur.fetchall()
                print(f"\nDone. Seeded demo users present ({len(seeded)}):")
                for uid, email, name in seeded:
                    print(f"  - {email} ({name}, id={uid})")
                print("Demo password: RecallDemo@123")
            else:
                print("\nDone. Demo user seeding skipped.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
