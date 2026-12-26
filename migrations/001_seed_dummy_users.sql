-- Migration: 001_seed_dummy_users.sql
-- Purpose: Idempotent seed of demo users and isolated sample study data for PostgreSQL.
-- Demo password for all seeded accounts: RecallDemo@123
-- Note: Run after db_schema.sql. Safe to re-run (uses ON CONFLICT DO NOTHING).
-- Seed via Python: python seed_db.py
-- Seed via psql:   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f migrations/001_seed_dummy_users.sql

BEGIN;

-- 1. Dummy Users
INSERT INTO users (id, email, display_name, password_hash)
VALUES
  ('usr_seed_aarav', 'aarav@recall.demo', 'Aarav Sharma', 'scrypt$16384$8$1$cmVjYWxsLXNlZWQtMDAwMQ$5eoo_z5B7iVXOqVFPmjh8xRZ9CkTKCcvBPTeBTna83I'),
  ('usr_seed_priya', 'priya@recall.demo', 'Priya Nair', 'scrypt$16384$8$1$cmVjYWxsLXNlZWQtMDAwMg$L10AHcj6KAmdt4dlHsKgCYFz39XJFbGpbv8oqt9Hu-s'),
  ('usr_seed_rohan', 'rohan@recall.demo', 'Rohan Verma', 'scrypt$16384$8$1$cmVjYWxsLXNlZWQtMDAwMw$f9kB6D0FMHwncTNh0kpW_I1Rd0JzTQOmRBPUiosNWOk')
ON CONFLICT (id) DO NOTHING;

-- 2. Sections
INSERT INTO sections (user_id, id, title, sort_order)
VALUES
  ('usr_seed_aarav', 'physics', 'Physics', 0),
  ('usr_seed_aarav', 'computer-science', 'Computer Science', 1),
  ('usr_seed_priya', 'polity', 'Indian Polity', 0),
  ('usr_seed_rohan', 'databases', 'Databases', 0)
ON CONFLICT (user_id, id) DO NOTHING;

-- 3. Chapters
INSERT INTO chapters (user_id, id, section_id, title, content, source_pages, detected_language, base_sha256, word_count, read_minutes, sort_order)
VALUES
  ('usr_seed_aarav', 'newtons-laws-seed01', 'physics', 'Newton''s Laws of Motion', '# Newton''s Laws of Motion

## First Law (Inertia)
An object remains at rest or in uniform straight-line motion unless acted upon by a net external force.

## Second Law (F = ma)
The rate of change of momentum is directly proportional to the applied unbalanced force and takes place in the direction of that force. For constant mass, **F = m * a**.

## Third Law (Action-Reaction)
For every action force, there is an equal and opposite reaction force acting on **different** bodies.

## Quick Takeaway
Always draw a free-body diagram (FBD) before writing force equations.
', 'Seed Data', 'English', '12ebf3e79ed688f07cd542288b14a045ab2ed3ef084f416d4473dee099262950', 97, 1, 0),
  ('usr_seed_aarav', 'process-scheduling-seed02', 'computer-science', 'Operating Systems: Process Scheduling', '# Operating Systems: Process Scheduling

## Key Metrics
- **Turnaround Time:** Completion Time - Arrival Time
- **Waiting Time:** Turnaround Time - Burst Time
- **Response Time:** First CPU Run - Arrival Time

## Common Algorithms
1. **FCFS:** Simple FIFO queue; suffers from the convoy effect.
2. **SJF:** Minimizes average waiting time; risks starvation for long jobs.
3. **Round Robin:** Preemptive time-quantum scheduling; ideal for interactive systems.
', 'Seed Data', 'English', '011f8acb39af393459e3ab3abe79804bf27e86cf77e76efc3c037b2b94934d2a', 67, 1, 0),
  ('usr_seed_priya', 'fundamental-rights-seed01', 'polity', 'Indian Polity: Fundamental Rights', '# Indian Polity: Fundamental Rights

Part III of the Constitution of India (Articles 12 to 35) guarantees Fundamental Rights to protect individual liberty and equality.

- **Right to Equality (Articles 14-18)**
- **Right to Freedom (Articles 19-22)**
- **Right against Exploitation (Articles 23-24)**
- **Right to Freedom of Religion (Articles 25-28)**
- **Cultural and Educational Rights (Articles 29-30)**
- **Right to Constitutional Remedies (Article 32)**
', 'Seed Data', 'English', 'e1bebd94b2005b5101b309f2dd14bc613de06351319514a178b7e1fcbdd2b9a0', 65, 1, 0),
  ('usr_seed_rohan', 'sql-indexing-seed01', 'databases', 'SQL Indexing Basics', '# SQL Indexing Basics

Indexes speed up read queries using **B-Tree** or **GIN** structures at the cost of extra disk space and slightly slower writes.

## PostgreSQL Tips
- Use **B-Tree** for equality and range lookups (`=`, `<`, `>`, `BETWEEN`).
- Use **GIN** for full-text search (`tsvector`) and `jsonb` containment queries.
- Run `EXPLAIN ANALYZE` to confirm the planner uses your index instead of a sequential scan.
', 'Seed Data', 'English', '39a6c93ed59e53c705bada507ee7ce1b8bb5d4ed8663e373721e66a07fdf0cc8', 67, 1, 0)
ON CONFLICT (user_id, id) DO NOTHING;

-- 4. Proposals (one pending PR for Aarav to demo diff review)
INSERT INTO proposals (user_id, id, chapter_id, section_id, section_title, title, kind, source, summary, rationale, status, original_content, proposed_content, base_sha256, merged_sha256, diff_json)
VALUES (
  'usr_seed_aarav', 'prop_seed_001', 'newtons-laws-seed01', 'physics', 'Physics', 'Newton''s Laws of Motion',
  'edit', 'sarvam', 'Add common exam trap section', 'Helps avoid confusing action-reaction pairs during exams.', 'pending',
  '# Newton''s Laws of Motion

## First Law (Inertia)
An object remains at rest or in uniform straight-line motion unless acted upon by a net external force.

## Second Law (F = ma)
The rate of change of momentum is directly proportional to the applied unbalanced force and takes place in the direction of that force. For constant mass, **F = m * a**.

## Third Law (Action-Reaction)
For every action force, there is an equal and opposite reaction force acting on **different** bodies.

## Quick Takeaway
Always draw a free-body diagram (FBD) before writing force equations.
', '# Newton''s Laws of Motion

## First Law (Inertia)
An object remains at rest or in uniform straight-line motion unless acted upon by a net external force.

## Second Law (F = ma)
The rate of change of momentum is directly proportional to the applied unbalanced force and takes place in the direction of that force. For constant mass, **F = m * a**.

## Third Law (Action-Reaction)
For every action force, there is an equal and opposite reaction force acting on **different** bodies.

## Quick Takeaway
Always draw a free-body diagram (FBD) before writing force equations.

## Common Exam Trap
Action and reaction forces never cancel each other out because they act on two separate objects.
', '12ebf3e79ed688f07cd542288b14a045ab2ed3ef084f416d4473dee099262950', '', '{"additions": 3, "deletions": 0, "has_changes": true, "rows": [{"type": "equal", "old_line": 1, "new_line": 1, "text": "# Newton''s Laws of Motion"}, {"type": "equal", "old_line": 2, "new_line": 2, "text": ""}, {"type": "equal", "old_line": 3, "new_line": 3, "text": "## First Law (Inertia)"}, {"type": "equal", "old_line": 4, "new_line": 4, "text": "An object remains at rest or in uniform straight-line motion unless acted upon by a net external force."}, {"type": "equal", "old_line": 5, "new_line": 5, "text": ""}, {"type": "equal", "old_line": 6, "new_line": 6, "text": "## Second Law (F = ma)"}, {"type": "equal", "old_line": 7, "new_line": 7, "text": "The rate of change of momentum is directly proportional to the applied unbalanced force and takes place in the direction of that force. For constant mass, **F = m * a**."}, {"type": "equal", "old_line": 8, "new_line": 8, "text": ""}, {"type": "equal", "old_line": 9, "new_line": 9, "text": "## Third Law (Action-Reaction)"}, {"type": "equal", "old_line": 10, "new_line": 10, "text": "For every action force, there is an equal and opposite reaction force acting on **different** bodies."}, {"type": "equal", "old_line": 11, "new_line": 11, "text": ""}, {"type": "equal", "old_line": 12, "new_line": 12, "text": "## Quick Takeaway"}, {"type": "equal", "old_line": 13, "new_line": 13, "text": "Always draw a free-body diagram (FBD) before writing force equations."}, {"type": "add", "old_line": null, "new_line": 14, "text": ""}, {"type": "add", "old_line": null, "new_line": 15, "text": "## Common Exam Trap"}, {"type": "add", "old_line": null, "new_line": 16, "text": "Action and reaction forces never cancel each other out because they act on two separate objects."}]}'::jsonb
)
ON CONFLICT (user_id, id) DO NOTHING;

-- 5. Notes
INSERT INTO notes (user_id, id, chapter_id, chapter_title, tag, pinned, text)
VALUES
  ('usr_seed_aarav', 'note_seed_001', 'newtons-laws-seed01', 'Newton''s Laws of Motion', 'Goal', TRUE, 'Revise free-body diagrams with friction before Friday mock test.'),
  ('usr_seed_aarav', 'note_seed_002', 'process-scheduling-seed02', 'Operating Systems: Process Scheduling', 'Mistake', FALSE, 'Confused turnaround time with waiting time — turnaround includes burst time.'),
  ('usr_seed_priya', 'note_seed_003', 'fundamental-rights-seed01', 'Indian Polity: Fundamental Rights', 'Note', TRUE, 'Remember Article 32 was called the heart and soul of the Constitution.'),
  ('usr_seed_rohan', 'note_seed_004', 'sql-indexing-seed01', 'SQL Indexing Basics', 'Goal', FALSE, 'Benchmark GIN index on chapters.tsv with 10k rows.')
ON CONFLICT (user_id, id) DO NOTHING;

-- 6. Quizzes
INSERT INTO quizzes (user_id, id, chapter_id, title, questions_json, last_score)
VALUES
  ('usr_seed_aarav', 'quiz_seed_001', 'newtons-laws-seed01', 'Newton''s Laws Quick Check', '[{"question": "According to Newton''s Second Law, for constant mass, force equals:", "options": ["m + a", "m * a", "m / a", "m * v"], "answer_index": 1, "explanation": "For constant mass, F = m * a."}, {"question": "Action and reaction forces act on:", "options": ["The same body", "Different bodies", "Only moving bodies", "Only stationary bodies"], "answer_index": 1, "explanation": "Third Law pairs always act on two different bodies."}]'::jsonb, '2/2'),
  ('usr_seed_priya', 'quiz_seed_002', 'fundamental-rights-seed01', 'Fundamental Rights Check', '[{"question": "Which Article covers the Right to Constitutional Remedies?", "options": ["Article 14", "Article 19", "Article 21", "Article 32"], "answer_index": 3, "explanation": "Article 32 guarantees the Right to Constitutional Remedies."}]'::jsonb, NULL),
  ('usr_seed_rohan', 'quiz_seed_003', 'sql-indexing-seed01', 'PostgreSQL Indexes Check', '[{"question": "Which PostgreSQL index type is best suited for tsvector full-text search?", "options": ["B-Tree", "GIN", "Hash", "BRIN"], "answer_index": 1, "explanation": "GIN indexes are designed for composite values such as tsvector and jsonb."}]'::jsonb, '1/1')
ON CONFLICT (user_id, id) DO NOTHING;

-- 7. Pomodoro Settings & Sample Sessions
INSERT INTO pomodoro_settings (user_id, settings_json)
VALUES
  ('usr_seed_aarav', '{"focusMin":25,"shortBreakMin":5,"longBreakMin":15,"soundEnabled":true}'::jsonb),
  ('usr_seed_priya', '{"focusMin":30,"shortBreakMin":5,"longBreakMin":15,"soundEnabled":true}'::jsonb),
  ('usr_seed_rohan', '{"focusMin":50,"shortBreakMin":10,"longBreakMin":20,"soundEnabled":false}'::jsonb)
ON CONFLICT (user_id) DO NOTHING;

INSERT INTO pomodoro_sessions (user_id, id, chapter_id, chapter_title, minutes)
VALUES
  ('usr_seed_aarav', 'pom_seed_001', 'newtons-laws-seed01', 'Newton''s Laws of Motion', 25),
  ('usr_seed_priya', 'pom_seed_002', 'fundamental-rights-seed01', 'Indian Polity: Fundamental Rights', 30),
  ('usr_seed_rohan', 'pom_seed_003', 'sql-indexing-seed01', 'SQL Indexing Basics', 50)
ON CONFLICT (user_id, id) DO NOTHING;

COMMIT;
