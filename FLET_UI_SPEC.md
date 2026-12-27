# Recall Android (Flet) — UI Prep & Full Feature-Parity Blueprint

This guide maps **every single feature** of the Recall web application into a clean, native-feeling **Android Material 3** architecture built with **Flet**.

---

## 1. Visual Design System

Matches `static/styles.css` 1:1 across **Light**, **Sepia**, and **Dark** themes. Ready-to-use Python tokens are in [`theme_tokens.py`](./theme_tokens.py).

| Token | Light | Sepia | Dark | Purpose |
| --- | --- | --- | --- | --- |
| `bg` | `#FAF9F6` | `#F4ECD8` | `#141412` | Scaffold background |
| `surface` | `#FFFFFF` | `#FBF6E9` | `#1D1D1A` | Cards, bottom sheets, dialogs |
| `sidebar` | `#F3F1EC` | `#ECE1C6` | `#181815` | Bottom nav, drawer, input wells |
| `border` | `#E4E0D7` | `#D9CBB0` | `#2E2D28` | 1 px hairline borders |
| `ink` | `#1C1917` | `#3C2F1E` | `#F2EFE9` | Primary text |
| `muted` | `#6B645C` | `#6E5A42` | `#A39D92` | Captions, metadata, hints |
| `accent` | `#0F766E` | `#8B5A2B` | `#2DD4BF` | Primary CTA, active nav pill |
| `accent_soft` | `#E6F4F1` | `rgba(139,90,43,0.12)` | `rgba(45,212,191,0.14)` | Active chips, soft highlights |
| `amber` / `amber_soft` | `#B45309` / `#FEF3C7` | `#9A5200` / soft | `#FBBF24` / soft | Pending PRs & Due flashcards |
| `add_bg` / `add_ink` | `#DCFCE7` / `#166534` | soft green / `#14532D` | dark green / `#86EFAC` | Diff additions, Mastered |
| `del_bg` / `del_ink` | `#FEE2E2` / `#991B1B` | soft red / `#7F1D1D` | dark red / `#FCA5A5` | Diff removals, Weak, Trash |

**Typography:**
- **Newsreader** (serif) — Brand mark `R`, hero titles, chapter headings, flashcard prompts.
- **Inter** (sans) — Controls, cards, lists, tabs, chips, body UI.
- **JetBrains Mono** (mono) — Unified diff viewer, Pomodoro clock, model names (`sarvam-105b`), glossary entries.

---

## 2. Mobile Navigation Architecture (Web → Android)

The desktop 3-pane layout (`sidebar` + `main-pane` + `study-panel`) adapts cleanly to **one thumb-friendly Material 3 shell**:

### Persistent `ft.NavigationBar` (5 Destinations)
1. **Home** → Mastery Dashboard (`dashboard-view`) + KPI cards + Weak Topics + Progress overview
2. **Library** → Collections, Chapters, Search, Create/Import FAB, Archive & Trash links
3. **Study** → Segmented tabs: `Practice` (Quizzes) · `Flashcards` (SM-2) · `Revise` · `Progress`
4. **Voice** → Dedicated **Voice Tutor Agent** (`saaras:v3` + LLM + `bulbul:v4-flash`) + Speak-to-Recall
5. **More** → Drawer / Sheet with **Pull Requests**, **Notes Log**, **Pomodoro Timer**, **Math Verifier**, **Archive**, **Trash**, **Theme (Light/Sepia/Dark)**, **Settings (BYOK, MCP Tokens, Export/Delete)**, **Logout**

### Contextual Overlays (Zero Feature Loss)
- **FAB `+ Create / Import`** → `ft.BottomSheet` with all 6 actions:
  1. New Blank Chapter
  2. New Collection
  3. Upload PDF / Images
  4. Smart Doc AI (`printed`, `handwritten`, `mixed` → PR)
  5. Extract Image / PDF (Vision Markdown `gemma4` / `qwen38-27b` / `glm5.3-flash` / `deepseekv4.1-flash-1017`, or Doc AI Basic / Advanced with custom JSON schema & auto-orient)
  6. Import from Link
- **Chapter AI Studio** → Floating pill inside Reader opening a 5-tab `ft.BottomSheet` (`AI | Voice | Quiz | Notes | Timer`)
- **Bulbul TTS Audio Bar** → Persistent docked mini-player above bottom nav when Read Aloud is active

---

## 3. Complete Screen Gallery (`images/`)

| File | Screen | Key Webapp Features Covered |
| --- | --- | --- |
| `01_home_dashboard.jpg` | Home Dashboard & Mastery | Brand mark, Online/Sync status pill, KPIs (`Progress %`, `Mastered`, `Weak`, `Due`), Weak Topics alert list, Chapter progress, Create FAB |
| `02_library_collections.jpg` | Library & Import Sheet | Search, Collection chips, Chapter cards (source icon, files badge, lang, pending PR), all 6 Create/Import actions, Archive/Trash peek |
| `03_reader_bilingual_tts.jpg` | Chapter Reader & TTS | Newsreader serif heading, Mode tabs (`Read/Learn/Practice/Cards/Revise`), Pending PR banner, Bilingual `Original/Translation/Split`, Formal/Spoken/Code-Mixed, Bulbul TTS player (`0.8x–1.5x`, Prev/Next chunk) |
| `04_ai_studio_sheet.jpg` | AI Studio Sheet | Token Factory model picker, Propose AI Edit PR presets (`Simplify`/`Structure`/`Add example`), Translate Chapter (23 langs), Explain in Your Language, Script Transliterate, TTS Pronunciation Glossary |
| `05_voice_tutor_stt.jpg` | Voice Tutor Agent | Multi-turn grounded chat, `saaras:v3` voice input, `bulbul:v4-flash` auto-speak toggle & replay waveform, Hinglish support, Speak-to-Recall shortcut |
| `06_pull_request_diff.jpg` | Pull Requests & Diff | Status/stats/SHA-256 verification, unified monospace diff (`+`/`-`), Prism Merge Check, `Approve & Merge`, `Edit Draft`, `Reject`, `Revert Merge` safety |
| `07_practice_quiz_flashcards.jpg` | Quizzes, SM-2 & Revise | Offline-ready pill, `Practice | Flashcards | Revise` tabs, SM-2 card flip & ratings (`Again/Hard/Good/Easy`), saved offline MCQ quiz |
| `08_notes_timer_settings.jpg` | Notes, Timer & Dark Mode | Dark theme (`#141412` / `#2DD4BF`), circular Pomodoro (`25/5/15m`, Chime, Sessions), Notes Log (`Note/Goal/Mistake`, Prism auto-tag, Dictate Clean, Voice STT), BYOK AES-256-GCM & MCP Tokens |

---

## 4. Full Feature-Parity Checklist (12 Sarvam Integrations + Core)

- [x] **Multi-user Auth**: Sign In / Create Account (`scrypt` + revocable sessions + CSRF)
- [x] **BYOK Security**: AES-256-GCM encrypted `SARVAM_API_KEY` per user, masked display
- [x] **Offline-First Storage**: Local SQLite / JSON cache per user + Sync Queue badge (`0 pending`)
- [x] **1. Sarvam 105B**: Quizzes, PR edits, explanations, Speak-to-Recall grading
- [x] **2. Token Factory**: Live model refresh & picker (`completions_v2`)
- [x] **3. Sarvam Prism**: Chapter triage (difficulty/mode), Note auto-tagging, PR merge-risk check
- [x] **4. Sarvam Dictate**: Clean dictated notes with active chapter vocabulary
- [x] **5. Saaras STT**: Voice notes, audio file upload, Speak-to-Recall, Voice Tutor mic
- [x] **6. Bulbul TTS**: Chunked Read Aloud, tutor voice picker, speed (`0.8x–1.5x`), glossary `dict_id`
- [x] **7. Translate & Mayura**: Bilingual reader (`Original/Translation/Split`), Translate Studio, Translate as PR (`formal`, `colloquial`, `code-mixed`)
- [x] **8. Language ID & Transliterate**: Auto-detect chapter script & Roman ↔ native conversion
- [x] **9. Document AI**: Smart PDF import (printed/handwritten/mixed) + Extract modal (Vision & Doc AI Basic/Advanced + JSON schema)
- [x] **10. Voice Tutor Agent**: Grounded multi-turn spoken study session
- [x] **11. Pronunciation Dictionary**: Custom `term=spoken` glossaries for Bulbul TTS
- [x] **12. Remote MCP Tokens**: Create/revoke `rcl_...` Bearer tokens in Settings
- [x] **Editor & Chapter Ops**: Title/Markdown editor, word count, Move collection, Archive, Trash, Restore, Delete
- [x] **Topic / Question Editor**: Code, kind (`topic/question/subquestion/concept/formula`), label, marks, page ref, excerpt
- [x] **Python Math & Stats Verifier**: Mean, Median, Mode, Variance, SD, expression evaluator & claimed-answer check
- [x] **Pomodoro Timer**: Focus 25m / Break 5m / Long 15m, chime toggle, session counter, export `POMODORO_LOG.md`
- [x] **Export & Backup**: Export notes `.md`, Pomodoro `.md`, full account JSON backup, Delete account
