# Recall Android (Flet) — Remember What You Need

> **Material 3 Android & Web-Preview Study OS powered by Sarvam AI**  
> Built with **Flet 1.2.1** (`flet-audio`, `flet-audio-recorder`) on top of the **FastAPI + PostgreSQL BYOK** Recall backend — featuring **100/100 REST API parity**, all **12 Sarvam AI integrations**, **PR-safe diff & revert**, **collapsible book PR grouping**, **SM-2 flashcards**, **interactive quizzes & assessments**, **Speak-to-Recall**, **Bulbul TTS**, **Saaras STT**, and **Light / Sepia / Dark** themes.

---

## Architecture

```mermaid
flowchart LR
  UI["Recall Android App (Flet 1.2.1) — flet_app.py + flet_ai_studio.py + flet_extra_views.py"] --> MOB["Mobile Helpers — flet_mobile.py (Mic, Speaker, SafeArea, Uploads)"]
  UI --> CLIENT["API Client — recall_client.py (100/100 REST routes)"]
  CLIENT -->|"HTTPS + Cookies + X-CSRF-Token"| API["FastAPI Backend — app_fastapi.py"]
  API --> DB["PostgreSQL (RDS / Neon)"]
  API --> VAULT["AES-256-GCM Vault — crypto_vault.py"]
  API --> AI["Sarvam AI (12 Integrations)"]
```

---

## Screens & Navigation (5-Tab Material 3 Shell)

1. **Home** — Real mastery dashboard KPIs (`Progress %`, `Due Cards`, `Quiz Accuracy %`, `Pending PRs`), weak topics alert card, and quick **Generate Quiz** / **Docs / PDF AI** actions.
2. **Library** — Full-text server search, **Active / Archive / Trash** filters, Collections (create/edit/delete), **+ New Chapter**, **Empty Trash**, newest-first chapter sorting, and **Documents & Doc AI** hub (`Parse PDF → PR`, `Save Raw File`, `Smart Doc AI`, `Vision / Extract PR`, `Import from Link`, `Create PR (Auto)`).
3. **Study** — 4 segmented views:
   - **Quizzes** — Generate AI quizzes (`Sarvam 105B` / Token Factory), interactive MCQ **Quiz Player** (feedback, explanations, Save Score), **Assessments** runner (MCQ/Short/Long/Numerical + `/submit` grading).
   - **Cards (SM-2)** — `Due` / `All` toggle, tap-to-flip cards, `Again / Hard / Good / Easy` ratings, AI generator, delete.
   - **PRs** — Multi-chapter PDF uploads auto-group into **1 collapsible book card** (`Approve All (N)` + expandable chapter rows), colored **unified diff viewer**, **Edit Draft**, **Sarvam Prism Merge Risk Check**, **Approve / Reject / Revert**.
   - **Timer** — Pomodoro (`Focus / Break / Long`) with live non-flickering updates, session count, and configurable settings.
4. **Voice** — Grounded **Tutor Chat** (multi-turn, starter prompts, Bulbul TTS auto-speak & replay) and **Speak-to-Recall** (mic / audio upload → **Saaras STT** → editable transcript → **Sarvam 105B** Score / Verdict / Strengths / Missed Points / Model Answer + Read Aloud).
5. **More** — Live **Light / Sepia / Dark** switcher, **Notes Log** (Pin/Delete, **Prism Auto-Tag**, **Dictate `dictate-v1`**), **Python Math & Stats Verifier**, **Pronunciation Glossary** (list/add/delete), **AI Cache Stats / Clear & Rebuild Search**, **BYOK Sarvam Key** (Save/Test/Delete), **MCP Tokens** (Create/Revoke), **Account Export JSON**, **Delete Account**, **Sign Out**.

**Chapter Reader & Overlays:** Theme-aware Markdown styling (`Newsreader` / `Inter` / `JetBrains Mono`), **Read Aloud (`Bulbul TTS`)** docked mini-player (`0.5x–2.0x`), **Edit Chapter** (draft preservation + starter placeholder cleanup), **AI Studio (`✨`)**, **Topics & Learning Packs** (Extract AI/Local, Approve All, Add/Edit/Delete, Learning Packs, Export `.md`), **Attachments**, **Move**, **Archive**, and inline **Translate**.

---

## Project Layout

### Android / Flet Client Files
| File | Purpose |
| --- | --- |
| [flet_app.py](./flet_app.py) | Main Flet Material 3 app shell, Auth (Sign In / Sign Up), 5 tabs, Reader/Editor, Audio & FilePicker handlers |
| [flet_ai_studio.py](./flet_ai_studio.py) | Chapter AI Studio, interactive Quiz Player, SM-2 Flashcards, PR Diff Viewer / Draft Editor / Prism check, Math Verifier |
| [flet_extra_views.py](./flet_extra_views.py) | Full Exam Assessment Runner (`/submit`), Topics & Learning Packs, Documents / Doc AI Hub, Chapter Attachments |
| [flet_mobile.py](./flet_mobile.py) | Android/iOS helpers: WAV/AACLC mic recorder config, speaker `AudioContext` + release cleanup, persistent Bulbul TTS WAV cache (`60 MB` LRU), `SafeArea` & platform checks, 25 MB memory-safe `FilePicker`, live HTTPS default URL |
| [recall_client.py](./recall_client.py) | `httpx` client covering **100 / 100** FastAPI REST routes with cookies, `X-CSRF-Token`, and split mobile timeouts |
| [theme_tokens.py](./theme_tokens.py) | Light / Sepia / Dark color palettes, spacing/radius/font constants, `SUPPORTED_LANGUAGES`, `TRANSLATE_STYLES`, `TTS_SPEEDS` |
| [pyproject.toml](./pyproject.toml) | Flet Android/iOS build config, pinned dependencies, Android permissions, and iOS usage descriptions |

### UI Prep Kit & Backend
- `FLET_UI_SPEC.md`, `index.html`, `images/` — Material 3 design blueprint & 8 mobile UI mockups.
- `app_fastapi.py`, `pg_store.py`, `sarvam_service.py`, `sarvam_extensions.py`, `learning_engine.py`, `learning_ai.py`, `document_ai_service.py`, `translation_utils.py`, `remote_mcp.py`, `static/`, `tests/` — Complete multi-user BYOK Recall backend & PWA web app.

---

## Quick Start (Local)

1. **Install dependencies:**
   ```powershell
   pip install -r requirements.txt
   pip install flet==1.2.1 flet-web==1.2.1 flet-audio==1.2.1 flet-audio-recorder==1.2.1
   ```
2. **Configure `.env`** (copy from `.env.example`):
   ```env
   DATABASE_URL=postgresql://<user>:<pass>@<host>/<db>?sslmode=require
   RECALL_MASTER_KEY=<64-hex-char-key>
   RECALL_COOKIE_SECURE=0
   ```
3. **Start backend (`:8000`):**
   ```powershell
   uvicorn app_fastapi:app --host 127.0.0.1 --port 8000
   ```
4. **Start Flet Android UI preview (`:8550`):**
   ```powershell
   python flet_app.py --web
   ```
   Open `http://127.0.0.1:8550` (use demo logins or click **Create Account**).

*(For APK/AAB building, Android SDK/JDK setup, and HTTPS backend deployment, see `RUN_AND_DEPLOY_ANDROID.md` in your `run deploy` folder.)*

---

## Mobile Protections Built In

- **Mic (`saaras:v3` / `dictate-v1`):** Prefers 16 kHz mono WAV (falls back to `AACLC` `.m4a` with `AndroidAudioSource.DEFAULT_SOURCE`), noise suppression, echo cancel, auto-gain, Bluetooth routing, tiny-clip guard (< 500 bytes), temp-file cleanup, and stops/cancels cleanly on logout.
- **Speaker (`bulbul:v4-flash`):** Persistent local WAV cache on mobile (`FLET_APP_STORAGE_DATA/recall_tts_cache`, 60 MB LRU) + per-user server cache (`cache/tts/users/<hashed-user-id>/`, 30-day TTL), `TTS (Text-to-Speech)` toggle, `DUCK_OTHERS` + `respect_silence=False`, Markdown stripping before TTS, `on_state_change` reset, `pause() → release()` cleanup, and auto-stops TTS before starting the mic.
- **Layout & Stability:** `ft.SafeArea` on every screen, guarded desktop `page.window.*` sizing, `threading.RLock()` around UI updates, and `with_data=False` file streaming on Android (25 MB guard).
- **Web Preview Note:** Browser mic recordings return a `blob:` URL that Python can't read directly — use **Upload Audio** next to the mic button during `--web` preview; native Android APKs read local recording paths directly.

---

## Key Backend Fixes Included

- **`app_fastapi.py`:** Fixed `grade_spoken_answer` argument order (`title, content, question, answer, ...`), preventing `TypeError: got multiple values for argument 'question'` on **Speak-to-Recall**, and routed `/api/ai/tts` and `/api/ai/voice-tutor` through per-user persistent Bulbul WAV caching (`ai_cache.py`).
- **`sarvam_extensions.py`:** Defensively deduplicates a trailing matching `user` message in `voice_tutor_turn`.
- **`pg_store.py`:** Added `pg_advisory_xact_lock(724319551)` to serialize `init_schema()` across concurrent Uvicorn workers and prevent startup `DeadlockDetected`.

---

## Verification

```powershell
python -m unittest discover -s tests -q
node --test tests/frontend.test.mjs
python -m py_compile flet_app.py flet_ai_studio.py flet_extra_views.py flet_mobile.py recall_client.py theme_tokens.py
```

- Python engine & unit tests: **75 / 75 passed**
- Frontend JS tests: **10 / 10 passed**
- REST API coverage: **100 / 100 routes** (only external JSON-RPC `POST /api/mcp` omitted from `recall_client.py`)
- Live Sarvam AI & learning engines: **32 / 32 passed**
