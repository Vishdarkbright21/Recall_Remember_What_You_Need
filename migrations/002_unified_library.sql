-- Migration: 002_unified_library.sql
-- Purpose: Non-destructive schema upgrade for Unified Library, Collections,
--          reusable Documents (with SHA-256 deduplicated blobs), Chapter Attachments,
--          chapter source types, and Archive/Trash lifecycle statuses.
-- Safety:  Idempotent. Preserves all existing chapter IDs, content, PDF imports,
--          proposals/PRs, notes, quizzes, topics, flashcards, assessments, and user links.

BEGIN;

-- 1. Collections table
CREATE TABLE IF NOT EXISTS collections (
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  id TEXT NOT NULL,
  title TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  visibility TEXT NOT NULL DEFAULT 'private',
  color TEXT NOT NULL DEFAULT '#0f766e',
  is_default BOOLEAN NOT NULL DEFAULT FALSE,
  sort_order INT NOT NULL DEFAULT 0,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  PRIMARY KEY (user_id, id)
);
CREATE INDEX IF NOT EXISTS idx_collections_user_sort ON collections(user_id, sort_order, title);

-- 2. Non-destructive columns on chapters
ALTER TABLE chapters ADD COLUMN IF NOT EXISTS collection_id TEXT;
ALTER TABLE chapters ADD COLUMN IF NOT EXISTS source_type TEXT NOT NULL DEFAULT 'manual';
ALTER TABLE chapters ADD COLUMN IF NOT EXISTS status TEXT NOT NULL DEFAULT 'active';
ALTER TABLE chapters ADD COLUMN IF NOT EXISTS archived_at TIMESTAMPTZ;
ALTER TABLE chapters ADD COLUMN IF NOT EXISTS trashed_at TIMESTAMPTZ;
CREATE INDEX IF NOT EXISTS idx_chapters_user_collection ON chapters(user_id, collection_id, status, sort_order);

-- 3. Physical document blobs (per-user SHA-256 deduplicated)
CREATE TABLE IF NOT EXISTS document_blobs (
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  sha256 TEXT NOT NULL,
  data BYTEA NOT NULL,
  size_bytes INT NOT NULL DEFAULT 0,
  mime_type TEXT NOT NULL DEFAULT 'application/octet-stream',
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  PRIMARY KEY (user_id, sha256)
);

-- 4. Documents / Library files metadata
CREATE TABLE IF NOT EXISTS documents (
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  id TEXT NOT NULL,
  sha256 TEXT,
  filename TEXT NOT NULL,
  mime_type TEXT NOT NULL DEFAULT 'application/octet-stream',
  size_bytes INT NOT NULL DEFAULT 0,
  page_count INT,
  source_kind TEXT NOT NULL DEFAULT 'upload',
  source_url TEXT,
  upload_status TEXT NOT NULL DEFAULT 'ready',
  extracted_text TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  PRIMARY KEY (user_id, id),
  FOREIGN KEY (user_id, sha256) REFERENCES document_blobs(user_id, sha256)
);
CREATE INDEX IF NOT EXISTS idx_documents_user_created ON documents(user_id, created_at DESC);
CREATE UNIQUE INDEX IF NOT EXISTS idx_documents_user_sha_uniq ON documents(user_id, sha256) WHERE sha256 IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS idx_documents_user_url_uniq ON documents(user_id, source_url) WHERE source_url IS NOT NULL AND source_kind = 'link';

-- 5. Many-to-many Chapter <-> Document attachments
CREATE TABLE IF NOT EXISTS chapter_attachments (
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  id TEXT NOT NULL,
  chapter_id TEXT NOT NULL,
  document_id TEXT NOT NULL,
  sort_order INT NOT NULL DEFAULT 0,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  PRIMARY KEY (user_id, id),
  UNIQUE (user_id, chapter_id, document_id),
  FOREIGN KEY (user_id, chapter_id) REFERENCES chapters(user_id, id) ON DELETE CASCADE,
  FOREIGN KEY (user_id, document_id) REFERENCES documents(user_id, id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_attachments_user_chapter ON chapter_attachments(user_id, chapter_id, sort_order, created_at);
CREATE INDEX IF NOT EXISTS idx_attachments_user_doc ON chapter_attachments(user_id, document_id);

-- 6. Ensure default unified 'my-library' collection for all users who exist
INSERT INTO collections (user_id, id, title, description, is_default, sort_order)
SELECT u.id, 'my-library', 'My Library', 'Unified collection for notes, PDF imports, and scanned documents.', TRUE, 0
FROM users u
ON CONFLICT (user_id, id) DO NOTHING;

-- 7. Migrate named (non-legacy-bucket) sections into collections
INSERT INTO collections (user_id, id, title, is_default, sort_order)
SELECT s.user_id, s.id, s.title, FALSE, s.sort_order + 1
FROM sections s
WHERE lower(s.id) NOT IN ('general', 'pdf-imports', 'extracted-scans', 'my-library')
ON CONFLICT (user_id, id) DO NOTHING;

-- 8. Backfill chapters.collection_id without changing chapter IDs, content, or section_id
UPDATE chapters c
SET collection_id = CASE
  WHEN lower(c.section_id) IN ('general', 'pdf-imports', 'extracted-scans') THEN 'my-library'
  WHEN EXISTS (SELECT 1 FROM collections col WHERE col.user_id = c.user_id AND col.id = c.section_id) THEN c.section_id
  ELSE 'my-library'
END
WHERE c.collection_id IS NULL OR c.collection_id = '';

-- 9. Backfill chapters.source_type non-destructively (keeps manual vs pdf/image indicators accurate)
UPDATE chapters
SET source_type = CASE
  WHEN lower(coalesce(source_pages, '')) LIKE '%image%' OR lower(section_id) = 'extracted-scans' THEN 'image'
  WHEN lower(section_id) = 'pdf-imports'
    OR lower(coalesce(source_pages, '')) LIKE '%pdf%'
    OR lower(coalesce(source_pages, '')) LIKE '%vision ocr%'
    OR lower(coalesce(source_pages, '')) LIKE '%doc-ai%'
    OR source_pages ~* '\mpp?\.\s*\d'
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
    OR source_pages ~* '\mpp?\.\s*\d'
  );

-- 10. Optional source document attachment link metadata on proposals (keeps existing PRs intact)
ALTER TABLE proposals ADD COLUMN IF NOT EXISTS collection_id TEXT;
ALTER TABLE proposals ADD COLUMN IF NOT EXISTS source_document_id TEXT;

COMMIT;
