CREATE TABLE IF NOT EXISTS users (
  id TEXT PRIMARY KEY,
  email TEXT UNIQUE NOT NULL,
  display_name TEXT NOT NULL DEFAULT '',
  password_hash TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS user_api_keys (
  user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
  provider TEXT NOT NULL DEFAULT 'sarvam',
  encrypted_key BYTEA NOT NULL,
  nonce BYTEA NOT NULL,
  key_last4 TEXT NOT NULL,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS api_tokens (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  label TEXT NOT NULL DEFAULT 'API Token',
  token_hash TEXT UNIQUE NOT NULL,
  token_last4 TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  revoked_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_api_tokens_user ON api_tokens(user_id);

CREATE TABLE IF NOT EXISTS sessions (
  id_hash TEXT PRIMARY KEY,
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  csrf_token TEXT NOT NULL,
  expires_at TIMESTAMPTZ NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
CREATE INDEX IF NOT EXISTS idx_sessions_expires ON sessions(expires_at);

CREATE TABLE IF NOT EXISTS sections (
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  id TEXT NOT NULL,
  title TEXT NOT NULL,
  sort_order INT NOT NULL DEFAULT 0,
  PRIMARY KEY (user_id, id)
);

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

CREATE TABLE IF NOT EXISTS chapters (
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  id TEXT NOT NULL,
  section_id TEXT NOT NULL,
  collection_id TEXT,
  title TEXT NOT NULL,
  content TEXT NOT NULL DEFAULT '',
  source_pages TEXT NOT NULL DEFAULT 'Markdown',
  source_type TEXT NOT NULL DEFAULT 'manual',
  status TEXT NOT NULL DEFAULT 'active',
  archived_at TIMESTAMPTZ,
  trashed_at TIMESTAMPTZ,
  detected_language TEXT,
  base_sha256 TEXT NOT NULL,
  word_count INT NOT NULL DEFAULT 0,
  read_minutes INT NOT NULL DEFAULT 1,
  sort_order INT NOT NULL DEFAULT 0,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  tsv tsvector GENERATED ALWAYS AS (
    to_tsvector('simple', coalesce(title, '') || ' ' || coalesce(content, ''))
  ) STORED,
  PRIMARY KEY (user_id, id)
);
ALTER TABLE chapters ADD COLUMN IF NOT EXISTS collection_id TEXT;
ALTER TABLE chapters ADD COLUMN IF NOT EXISTS source_type TEXT NOT NULL DEFAULT 'manual';
ALTER TABLE chapters ADD COLUMN IF NOT EXISTS status TEXT NOT NULL DEFAULT 'active';
ALTER TABLE chapters ADD COLUMN IF NOT EXISTS archived_at TIMESTAMPTZ;
ALTER TABLE chapters ADD COLUMN IF NOT EXISTS trashed_at TIMESTAMPTZ;
CREATE INDEX IF NOT EXISTS idx_chapters_user_section ON chapters(user_id, section_id, sort_order);
CREATE INDEX IF NOT EXISTS idx_chapters_user_collection ON chapters(user_id, collection_id, status, sort_order);
CREATE INDEX IF NOT EXISTS idx_chapters_tsv ON chapters USING GIN(tsv);

CREATE TABLE IF NOT EXISTS document_blobs (
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  sha256 TEXT NOT NULL,
  data BYTEA NOT NULL,
  size_bytes INT NOT NULL DEFAULT 0,
  mime_type TEXT NOT NULL DEFAULT 'application/octet-stream',
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  PRIMARY KEY (user_id, sha256)
);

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

CREATE TABLE IF NOT EXISTS proposals (
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  id TEXT NOT NULL,
  chapter_id TEXT NOT NULL DEFAULT '',
  section_id TEXT NOT NULL DEFAULT 'general',
  section_title TEXT NOT NULL DEFAULT 'General',
  collection_id TEXT,
  source_document_id TEXT,
  title TEXT NOT NULL DEFAULT 'Untitled Chapter',
  kind TEXT NOT NULL DEFAULT 'edit',
  source TEXT NOT NULL DEFAULT 'sarvam',
  summary TEXT NOT NULL DEFAULT '',
  rationale TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'pending',
  original_content TEXT NOT NULL DEFAULT '',
  proposed_content TEXT NOT NULL DEFAULT '',
  base_sha256 TEXT NOT NULL DEFAULT '',
  merged_sha256 TEXT NOT NULL DEFAULT '',
  backup_content TEXT,
  diff_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  PRIMARY KEY (user_id, id)
);
ALTER TABLE proposals ADD COLUMN IF NOT EXISTS collection_id TEXT;
ALTER TABLE proposals ADD COLUMN IF NOT EXISTS source_document_id TEXT;
CREATE INDEX IF NOT EXISTS idx_proposals_user_status ON proposals(user_id, status, created_at DESC);

CREATE TABLE IF NOT EXISTS notes (
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  id TEXT NOT NULL,
  chapter_id TEXT NOT NULL DEFAULT '',
  chapter_title TEXT NOT NULL DEFAULT 'General',
  tag TEXT NOT NULL DEFAULT 'Note',
  pinned BOOLEAN NOT NULL DEFAULT FALSE,
  text TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  tsv tsvector GENERATED ALWAYS AS (
    to_tsvector('simple', coalesce(text, '') || ' ' || coalesce(chapter_title, '') || ' ' || coalesce(tag, ''))
  ) STORED,
  PRIMARY KEY (user_id, id)
);
CREATE INDEX IF NOT EXISTS idx_notes_user_created ON notes(user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_notes_tsv ON notes USING GIN(tsv);

CREATE TABLE IF NOT EXISTS quizzes (
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  id TEXT NOT NULL,
  chapter_id TEXT NOT NULL DEFAULT '',
  title TEXT NOT NULL,
  questions_json JSONB NOT NULL DEFAULT '[]'::jsonb,
  last_score TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  PRIMARY KEY (user_id, id)
);
CREATE INDEX IF NOT EXISTS idx_quizzes_user_created ON quizzes(user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS pomodoro_settings (
  user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
  settings_json JSONB NOT NULL DEFAULT '{"focusMin":25,"shortBreakMin":5,"longBreakMin":15,"soundEnabled":true}'::jsonb
);

CREATE TABLE IF NOT EXISTS pomodoro_sessions (
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  id TEXT NOT NULL,
  chapter_id TEXT NOT NULL DEFAULT '',
  chapter_title TEXT NOT NULL DEFAULT 'Study Session',
  minutes INT NOT NULL DEFAULT 25,
  completed_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  PRIMARY KEY (user_id, id)
);
CREATE INDEX IF NOT EXISTS idx_pomodoro_user_completed ON pomodoro_sessions(user_id, completed_at DESC);

CREATE TABLE IF NOT EXISTS idempotency_keys (
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  endpoint TEXT NOT NULL,
  idem_key TEXT NOT NULL,
  status_code INT NOT NULL,
  response_json JSONB NOT NULL,
  expires_at TIMESTAMPTZ NOT NULL,
  PRIMARY KEY (user_id, endpoint, idem_key)
);

CREATE TABLE IF NOT EXISTS ai_cache (
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  cache_key TEXT NOT NULL,
  kind TEXT NOT NULL,
  model TEXT NOT NULL,
  payload_json JSONB NOT NULL,
  expires_at TIMESTAMPTZ NOT NULL,
  PRIMARY KEY (user_id, cache_key)
);
CREATE INDEX IF NOT EXISTS idx_ai_cache_expires ON ai_cache(expires_at);

-- === AI Learning Workspace Tables (Strictly Per-User, Separate from Source Chapters) ===

CREATE TABLE IF NOT EXISTS topics (
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  id TEXT NOT NULL,
  chapter_id TEXT NOT NULL,
  parent_topic_id TEXT,
  code TEXT NOT NULL DEFAULT '',
  title TEXT NOT NULL,
  topic_label TEXT NOT NULL DEFAULT '',
  kind TEXT NOT NULL DEFAULT 'topic',
  marks INT,
  page_ref TEXT NOT NULL DEFAULT '',
  source_excerpt TEXT NOT NULL DEFAULT '',
  warnings_json JSONB NOT NULL DEFAULT '[]'::jsonb,
  status TEXT NOT NULL DEFAULT 'pending_review',
  mastery_score REAL NOT NULL DEFAULT 0,
  mastery_status TEXT NOT NULL DEFAULT 'not_started',
  sort_order INT NOT NULL DEFAULT 0,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  PRIMARY KEY (user_id, id),
  FOREIGN KEY (user_id, chapter_id) REFERENCES chapters(user_id, id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_topics_user_chapter ON topics(user_id, chapter_id, sort_order);

CREATE TABLE IF NOT EXISTS learning_materials (
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  id TEXT NOT NULL,
  chapter_id TEXT NOT NULL,
  topic_id TEXT NOT NULL,
  language TEXT NOT NULL DEFAULT 'en-IN',
  model TEXT NOT NULL DEFAULT 'sarvam-105b',
  prompt_version TEXT NOT NULL DEFAULT 'learn-v1',
  source_sha256 TEXT NOT NULL DEFAULT '',
  material_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  PRIMARY KEY (user_id, id),
  UNIQUE (user_id, topic_id, language),
  FOREIGN KEY (user_id, chapter_id) REFERENCES chapters(user_id, id) ON DELETE CASCADE,
  FOREIGN KEY (user_id, topic_id) REFERENCES topics(user_id, id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_materials_user_chapter ON learning_materials(user_id, chapter_id);

CREATE TABLE IF NOT EXISTS flashcards (
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  id TEXT NOT NULL,
  chapter_id TEXT NOT NULL,
  topic_id TEXT,
  card_type TEXT NOT NULL DEFAULT 'qa',
  front TEXT NOT NULL,
  back TEXT NOT NULL,
  hint TEXT NOT NULL DEFAULT '',
  page_ref TEXT NOT NULL DEFAULT '',
  source_excerpt TEXT NOT NULL DEFAULT '',
  ease_factor REAL NOT NULL DEFAULT 2.5,
  interval_days INT NOT NULL DEFAULT 0,
  repetitions INT NOT NULL DEFAULT 0,
  lapses INT NOT NULL DEFAULT 0,
  due_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  last_reviewed_at TIMESTAMPTZ,
  last_rating TEXT,
  status TEXT NOT NULL DEFAULT 'new',
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  PRIMARY KEY (user_id, id),
  FOREIGN KEY (user_id, chapter_id) REFERENCES chapters(user_id, id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_flashcards_user_due ON flashcards(user_id, due_at);
CREATE INDEX IF NOT EXISTS idx_flashcards_user_chapter ON flashcards(user_id, chapter_id);

CREATE TABLE IF NOT EXISTS flashcard_reviews (
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  id TEXT NOT NULL,
  card_id TEXT NOT NULL,
  rating TEXT NOT NULL,
  quality INT NOT NULL,
  prev_interval INT NOT NULL,
  new_interval INT NOT NULL,
  prev_ease REAL NOT NULL,
  new_ease REAL NOT NULL,
  reviewed_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  PRIMARY KEY (user_id, id),
  FOREIGN KEY (user_id, card_id) REFERENCES flashcards(user_id, id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_fc_reviews_user_card ON flashcard_reviews(user_id, card_id, reviewed_at DESC);

CREATE TABLE IF NOT EXISTS assessments (
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  id TEXT NOT NULL,
  chapter_id TEXT NOT NULL DEFAULT '',
  title TEXT NOT NULL,
  mode TEXT NOT NULL DEFAULT 'quiz',
  difficulty TEXT NOT NULL DEFAULT 'medium',
  total_marks INT NOT NULL DEFAULT 0,
  time_limit_min INT NOT NULL DEFAULT 0,
  language TEXT NOT NULL DEFAULT 'en-IN',
  model TEXT NOT NULL DEFAULT 'sarvam-105b',
  prompt_version TEXT NOT NULL DEFAULT 'learn-v1',
  questions_json JSONB NOT NULL DEFAULT '[]'::jsonb,
  attempts_json JSONB NOT NULL DEFAULT '[]'::jsonb,
  last_score TEXT,
  last_percent REAL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  PRIMARY KEY (user_id, id)
);
CREATE INDEX IF NOT EXISTS idx_assessments_user_created ON assessments(user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS learning_events (
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  id TEXT NOT NULL,
  chapter_id TEXT NOT NULL DEFAULT '',
  topic_id TEXT,
  event_type TEXT NOT NULL,
  score_pct REAL NOT NULL,
  marks_earned REAL,
  marks_possible REAL,
  meta_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  PRIMARY KEY (user_id, id)
);
CREATE INDEX IF NOT EXISTS idx_learning_events_user_topic ON learning_events(user_id, topic_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_learning_events_user_chapter ON learning_events(user_id, chapter_id, created_at DESC);
