import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import ai_cache
import app_fastapi
import sarvam_service as svc
import translation_utils as tu


class _FakeHttpError(Exception):
    def __init__(self, message: str, status_code: int, headers=None):
        super().__init__(message)
        self.status_code = status_code
        self.headers = headers or {}


class _MemoryTranslateStore:
    """Minimal multi-user fake store implementing per-user AI cache and PRs."""

    def __init__(self):
        self.users = {
            "u1": {"user_id": "u1", "email": "a@example.com", "displayName": "Alice", "csrf_token": "csrf-1"},
            "u2": {"user_id": "u2", "email": "b@example.com", "displayName": "Bob", "csrf_token": "csrf-2"},
        }
        self.sessions = {"tok-1": self.users["u1"], "tok-2": self.users["u2"]}
        self.keys = {"u1": "key-alice", "u2": "key-bob"}
        self.chapters = {
            ("u1", "ch-1"): {
                "id": "ch-1",
                "title": "System Design",
                "content": "## Page 1\n\nCaching reduces latency.\n\n```python\nx = 1\n```",
                "base_sha256": "sha-1",
                "collectionId": "my-library",
                "sourcePages": "p. 1",
            },
            ("u2", "ch-1"): {
                "id": "ch-1",
                "title": "System Design",
                "content": "## Page 1\n\nCaching reduces latency.\n\n```python\nx = 1\n```",
                "base_sha256": "sha-1",
                "collectionId": "my-library",
                "sourcePages": "p. 1",
            },
        }
        self.cache = {}
        self.proposals = {}

    def ping(self):
        return True

    def close(self):
        pass

    def get_session(self, raw_token):
        return self.sessions.get(raw_token)

    def resolve_api_token(self, raw_token):
        return None

    def get_user_api_key_meta(self, user_id):
        key = self.keys.get(user_id)
        return {"configured": bool(key), "key_last4": (key or "")[-4:], "masked": "****"}

    def get_decrypted_user_api_key(self, user_id):
        return self.keys.get(user_id)

    def read_chapter(self, user_id, chapter_id):
        ch = self.chapters.get((user_id, chapter_id))
        if not ch:
            raise KeyError(chapter_id)
        return dict(ch)

    def get_ai_cache(self, user_id, cache_key):
        return self.cache.get((user_id, cache_key))

    def set_ai_cache(self, user_id, cache_key, kind, model, payload, ttl_sec=3600):
        self.cache[(user_id, cache_key)] = dict(payload)

    def propose_chapter_edit(self, user_id, chapter_id, proposed_content, summary, rationale, *, kind="edit", source="sarvam", base_sha256=None):
        pid = f"pr-{len(self.proposals) + 1}"
        orig = self.chapters[(user_id, chapter_id)]["content"]
        pr = {
            "id": pid,
            "chapterId": chapter_id,
            "summary": summary,
            "rationale": rationale,
            "kind": kind,
            "source": source,
            "status": "pending",
            "originalContent": orig,
            "proposedContent": proposed_content,
            "base_sha256": base_sha256 or "",
        }
        self.proposals[(user_id, pid)] = pr
        return pr


class TestLanguageCatalogAndCapabilities(unittest.TestCase):
    def test_all_23_sarvam_translate_languages_registered(self):
        caps = svc.get_translation_capabilities()
        self.assertEqual(caps["language_count"], 23)
        non_alias = [l for l in caps["languages"] if not l["is_alias"]]
        self.assertEqual(len(non_alias), 23)
        codes = {l["code"] for l in non_alias}
        for required in (
            "en-IN", "hi-IN", "bn-IN", "ta-IN", "te-IN", "mr-IN", "gu-IN", "kn-IN", "ml-IN", "pa-IN", "od-IN",
            "as-IN", "brx-IN", "doi-IN", "kok-IN", "ks-IN", "mai-IN", "mni-IN", "ne-IN", "sa-IN", "sat-IN", "sd-IN", "ur-IN",
        ):
            self.assertIn(required, codes)
        # Exactly 11 languages support mayura:v1 / TTS / Transliterate.
        mayura_codes = {l["code"] for l in non_alias if l["mayura_supported"]}
        self.assertEqual(len(mayura_codes), 11)
        rtl_codes = {l["code"] for l in non_alias if l["rtl"]}
        self.assertEqual(rtl_codes, {"ur-IN", "ks-IN", "sd-IN"})

    def test_tts_and_transliterate_guard_unsupported_languages(self):
        with self.assertRaises(ValueError):
            svc.synthesize_speech("السلام علیکم", language="ur-IN")
        with self.assertRaises(ValueError):
            svc.transliterate_text("অসমীয়া", source_language="as-IN", target_language="en-IN")

    def test_model_routing_and_output_script_rules(self):
        # Urdu with colloquial style auto-routes to sarvam-translate:v1 formal and drops output_script.
        cfg = svc._resolve_translate_config(
            "en-IN", "ur-IN", "colloquial", output_script="roman", numerals_format="native"
        )
        self.assertEqual(cfg["model"], "sarvam-translate:v1")
        self.assertEqual(cfg["mode"], "formal")
        self.assertIsNone(cfg["output_script"])
        self.assertEqual(cfg["numerals_format"], "native")
        self.assertTrue(cfg["model_note"])

        # Hinglish routes to mayura:v1 code-mixed and keeps output_script.
        h_cfg = svc._resolve_translate_config("en-IN", "hinglish", "formal", output_script="roman")
        self.assertEqual(h_cfg["model"], "mayura:v1")
        self.assertEqual(h_cfg["mode"], "code-mixed")
        self.assertEqual(h_cfg["target_code"], "hi-IN")
        self.assertEqual(h_cfg["output_script"], "roman")

        # Invalid target language rejected.
        with self.assertRaises(ValueError):
            svc._resolve_translate_config("en-IN", "xx-ZZ", "formal")


class TestMarkdownPreservationAndChunking(unittest.TestCase):
    def test_preserves_code_math_tables_links_page_refs_and_structure(self):
        sample = "\n".join([
            "## Page 2",
            "",
            "# Central Tendency",
            "",
            "Compute the mean using `compute_mean()` and $x_1 + x_2 = \\mu$ with [`docs`](https://example.com/stats).",
            "",
            "$$",
            "\\bar{x} = \\frac{1}{n} \\sum_{i=1}^{n} x_i",
            "$$",
            "",
            "```python",
            "def mean(xs):",
            "    return sum(xs) / len(xs)",
            "```",
            "",
            "| Metric | Value | Note |",
            "| :--- | ---: | :--- |",
            "| Mean | 42.5 | Good |",
            "| Score | 98% | Pass |",
            "",
            "- [x] First item with `flag_a`",
            "  - Nested item",
            "> Quote line with \\(a * b\\)",
            "",
            "---",
            "pp. 3–4",
        ])

        seen_inputs = []

        def fake_translate(**kwargs):
            seen_inputs.append(kwargs["input"])
            # Translate line-by-line keeping placeholders, inject stray pipe in a cell to verify escaping!
            out_lines = []
            for ln in kwargs["input"].split("\n"):
                if ln == "Good":
                    out_lines.append("अच्छा | श्रेष्ठ")
                else:
                    out_lines.append(f"TR({ln})")
            return SimpleNamespace(translated_text="\n".join(out_lines), source_language_code="en-IN")

        fake_client = SimpleNamespace(text=SimpleNamespace(translate=fake_translate))
        with (
            patch.object(svc, "_make_client", return_value=fake_client),
            patch.object(ai_cache, "get_json", return_value=None),
            patch.object(ai_cache, "set_json"),
        ):
            res = svc.translate_chapter("Stats", sample, target_language="hi-IN", source_language="en-IN")

        out = res["proposed_content"]
        joined_sent = "\n".join(seen_inputs)

        # Fenced code, display math, page markers, and pure numbers must never be sent to Sarvam Translate.
        self.assertNotIn("def mean(xs):", joined_sent)
        self.assertNotIn("\\sum_{i=1}^{n}", joined_sent)
        self.assertNotIn("https://example.com/stats", joined_sent)
        self.assertNotIn("42.5", joined_sent)
        self.assertNotIn("98%", joined_sent)
        self.assertNotIn("## Page 2", joined_sent)

        # Output preserves structure verbatim.
        self.assertIn("## Page 2", out)
        self.assertIn("# TR(Central Tendency)", out)
        self.assertIn("`compute_mean()`", out)
        self.assertIn("$x_1 + x_2 = \\mu$", out)
        self.assertIn("(https://example.com/stats)", out)
        self.assertIn("$$\n\\bar{x} = \\frac{1}{n} \\sum_{i=1}^{n} x_i\n$$", out)
        self.assertIn("```python\ndef mean(xs):\n    return sum(xs) / len(xs)\n```", out)
        self.assertIn("| :--- | ---: | :--- |", out)
        self.assertIn("| TR(Mean) | 42.5 | अच्छा \\| श्रेष्ठ |", out)
        self.assertIn("| TR(Score) | 98% | TR(Pass) |", out)
        self.assertIn("- [x] TR(First item with [[RC0]])".replace("[[RC0]]", "`flag_a`"), out)
        self.assertIn("  - TR(Nested item)", out)
        self.assertIn("\\(a * b\\)", out)
        self.assertIn("pp. 3–4", out)
        self.assertEqual(res["missing_placeholders"], 0)
        self.assertGreaterEqual(res["protected_stats"]["code_blocks"], 1)
        self.assertGreaterEqual(res["protected_stats"]["tables"], 1)
        self.assertGreaterEqual(res["protected_stats"]["display_math"], 1)
        self.assertGreaterEqual(res["protected_stats"]["inline_math"], 2)
        self.assertGreaterEqual(res["protected_stats"]["page_refs"], 2)

    def test_native_digit_placeholder_and_missing_token_recovery(self):
        # Devanagari digit ० inside [[RC०]] must still restore token 0!
        restored, missing = tu.restore_inline("मूल्य [[RC०]] है", {"0": "`price_usd`"})
        self.assertEqual(missing, 0)
        self.assertEqual(restored, "मूल्य `price_usd` है")

        # Dropped token must be appended safely rather than silently lost.
        restored2, missing2 = tu.restore_inline("फ़ॉर्मूला महत्वपूर्ण है", {"0": "$E=mc^2$"})
        self.assertEqual(missing2, 1)
        self.assertIn("$E=mc^2$", restored2)

    def test_batch_alignment_fallback_splits_on_line_mismatch(self):
        calls = []

        def flaky_translate(text):
            calls.append(text)
            if "\n" in text and text.count("\n") >= 2:
                # Simulate API merging lines into one.
                return text.replace("\n", " ")
            return "\n".join(f"OK:{line}" for line in text.split("\n"))

        out = tu.translate_masked_batch(["Alpha", "Beta", "Gamma", "Delta"], flaky_translate, 1000)
        self.assertEqual(out, ["OK:Alpha", "OK:Beta", "OK:Gamma", "OK:Delta"])
        self.assertGreater(len(calls), 1)

    def test_long_document_exceeds_old_10_chunk_cap_and_preserves_order(self):
        # Create > 22,000 chars across numbered paragraphs -> > 12 chunks for sarvam-translate:v1 (1750 char cap).
        paragraphs = [f"Paragraph {i:02d}: " + ("Active recall strengthens memory. " * 12) for i in range(55)]
        long_md = "\n\n".join(paragraphs)

        def fake_translate(**kwargs):
            lines = [f"[{kwargs['target_language_code']}] {ln}" for ln in kwargs["input"].split("\n")]
            return SimpleNamespace(translated_text="\n".join(lines), source_language_code="en-IN")

        fake_client = SimpleNamespace(text=SimpleNamespace(translate=fake_translate))
        with (
            patch.object(svc, "_make_client", return_value=fake_client),
            patch.object(ai_cache, "get_json", return_value=None),
            patch.object(ai_cache, "set_json"),
        ):
            res = svc.translate_chapter("Long Notes", long_md, target_language="ta-IN", source_language="en-IN")

        self.assertGreater(res["total_chunks"], 12)
        self.assertEqual(res["chunks_translated"], res["total_chunks"])
        self.assertFalse(res["truncated"])
        # Verify exact document order from Paragraph 00 to Paragraph 54.
        positions = [res["proposed_content"].find(f"Paragraph {i:02d}:") for i in range(55)]
        self.assertTrue(all(p >= 0 for p in positions))
        self.assertEqual(positions, sorted(positions))

    def test_lid_sample_strips_code_and_math_and_auto_routes_urdu(self):
        urdu_md = "```python\nprint('hello world')\n```\n\n$$a^2 + b^2 = c^2$$\n\nयह اختبار اردو ہے"
        sample = tu.extract_lid_sample(urdu_md)
        self.assertNotIn("print", sample)
        self.assertNotIn("a^2", sample)

        captured = {}

        def fake_translate(**kwargs):
            captured.update(kwargs)
            return SimpleNamespace(translated_text="This is an Urdu test.", source_language_code="ur-IN")

        fake_client = SimpleNamespace(text=SimpleNamespace(translate=fake_translate))
        with (
            patch.object(svc, "_make_client", return_value=fake_client),
            patch.object(svc, "identify_text_language", return_value={"language_code": "ur-IN", "language_label": "Urdu (اردو)"}),
            patch.object(ai_cache, "get_json", return_value=None),
            patch.object(ai_cache, "set_json"),
        ):
            res = svc.translate_chapter("Urdu Note", urdu_md, target_language="en-IN", source_language="auto", style="colloquial")

        # Must route to sarvam-translate:v1 (formal), NOT fall back to en-IN!
        self.assertEqual(captured["source_language_code"], "ur-IN")
        self.assertEqual(captured["model"], "sarvam-translate:v1")
        self.assertEqual(captured["mode"], "formal")
        self.assertNotIn("output_script", captured)
        self.assertTrue(res["model_note"])

    def test_odia_uses_od_in_and_rtl_flag_returned_for_urdu(self):
        fake_client = SimpleNamespace(
            text=SimpleNamespace(
                translate=lambda **kwargs: SimpleNamespace(translated_text="ଓଡ଼ିଆ ପାଠ", source_language_code="en-IN")
            )
        )
        with (
            patch.object(svc, "_make_client", return_value=fake_client),
            patch.object(ai_cache, "get_json", return_value=None),
            patch.object(ai_cache, "set_json"),
        ):
            res_od = svc.translate_chapter("Odia", "Hello lesson", target_language="od-IN", source_language="en-IN")
        self.assertEqual(res_od["target_language_code"], "od-IN")
        self.assertFalse(res_od["rtl"])

        fake_client_ur = SimpleNamespace(
            text=SimpleNamespace(
                translate=lambda **kwargs: SimpleNamespace(translated_text="ہیلو سبق", source_language_code="en-IN")
            )
        )
        with (
            patch.object(svc, "_make_client", return_value=fake_client_ur),
            patch.object(ai_cache, "get_json", return_value=None),
            patch.object(ai_cache, "set_json"),
        ):
            res_ur = svc.translate_chapter("Urdu", "Hello lesson", target_language="ur-IN", source_language="en-IN")
        self.assertTrue(res_ur["rtl"])


class TestRetryAndFastApiTranslateEndpoints(unittest.TestCase):
    def test_retry_handles_429_and_exhaustion(self):
        attempts = {"n": 0}
        sleeps = []

        def flaky():
            attempts["n"] += 1
            if attempts["n"] < 3:
                raise _FakeHttpError("rate limit", 429, headers={"Retry-After": "1"})
            return "success"

        val = tu.call_with_retry(flaky, max_attempts=3, sleep_fn=sleeps.append, jitter=False)
        self.assertEqual(val, "success")
        self.assertEqual(sleeps, [1.0, 1.0])

        with self.assertRaises(tu.TranslationRateLimitError):
            tu.call_with_retry(
                lambda: (_ for _ in ()).throw(_FakeHttpError("Too many requests", 429)),
                max_attempts=2,
                sleep_fn=lambda _: None,
                jitter=False,
            )

        with self.assertRaises(tu.TranslationTimeoutError):
            tu.call_with_retry(
                lambda: (_ for _ in ()).throw(TimeoutError("timed out")),
                max_attempts=2,
                sleep_fn=lambda _: None,
                jitter=False,
            )

    def test_fastapi_languages_per_user_cache_chunking_and_pr_preservation(self):
        st = _MemoryTranslateStore()
        app = app_fastapi.create_app(store=st)
        client = TestClient(app)

        h1 = {"Cookie": "recall_session=tok-1", "X-CSRF-Token": "csrf-1"}
        h2 = {"Cookie": "recall_session=tok-2", "X-CSRF-Token": "csrf-2"}

        # 1. Language capabilities endpoint returns all 23 languages.
        lang_resp = client.get("/api/ai/translate/languages", headers=h1)
        self.assertEqual(lang_resp.status_code, 200)
        self.assertEqual(lang_resp.json()["language_count"], 23)

        call_count = {"n": 0}

        def fake_translate(**kwargs):
            call_count["n"] += 1
            translated_lines = [f"HI({ln})" for ln in kwargs["input"].split("\n")]
            return SimpleNamespace(
                translated_text="\n".join(translated_lines),
                source_language_code="en-IN",
            )

        fake_sdk = SimpleNamespace(text=SimpleNamespace(translate=fake_translate))
        with patch.object(svc, "_make_client", return_value=fake_sdk):
            # 2. First call for Alice hits Sarvam once.
            r1 = client.post("/api/ai/translate", headers=h1, json={
                "chapter_id": "ch-1",
                "source_language": "en-IN",
                "target_language": "hi-IN",
                "style": "formal",
            })
            self.assertEqual(r1.status_code, 200)
            self.assertFalse(r1.json()["cached"])
            self.assertEqual(call_count["n"], 1)

            # 3. Repeat call for Alice hits Alice's per-user Postgres cache (0 new API calls).
            r2 = client.post("/api/ai/translate", headers=h1, json={
                "chapter_id": "ch-1",
                "source_language": "en-IN",
                "target_language": "hi-IN",
                "style": "formal",
            })
            self.assertEqual(r2.status_code, 200)
            self.assertTrue(r2.json()["cached"])
            self.assertEqual(call_count["n"], 1)

            # 4. Bob MUST NOT hit Alice's cache (tenant isolation!).
            r_bob = client.post("/api/ai/translate", headers=h2, json={
                "chapter_id": "ch-1",
                "source_language": "en-IN",
                "target_language": "hi-IN",
                "style": "formal",
            })
            self.assertEqual(r_bob.status_code, 200)
            self.assertFalse(r_bob.json()["cached"])
            self.assertEqual(call_count["n"], 2)

            # 5. Plan -> chunk_index -> assemble_only workflow (stateless, preserves original!).
            plan = client.post("/api/ai/translate", headers=h1, json={
                "title": "Note",
                "content": "First line.\n\nSecond line.",
                "source_language": "en-IN",
                "target_language": "bn-IN",
                "plan_only": True,
            }).json()
            self.assertEqual(plan["total_chunks"], 1)
            ch0 = client.post("/api/ai/translate", headers=h1, json={
                "title": "Note",
                "content": "First line.\n\nSecond line.",
                "source_language": "en-IN",
                "target_language": "bn-IN",
                "chunk_index": 0,
            }).json()
            seg_dict = {str(sid): txt for sid, txt in zip(ch0["segment_ids"], ch0["segments"])}
            assembled = client.post("/api/ai/translate", headers=h1, json={
                "title": "Note",
                "content": "First line.\n\nSecond line.",
                "source_language_code": "en-IN",
                "target_language": "bn-IN",
                "assemble_only": True,
                "translated_segments": seg_dict,
            }).json()
            self.assertIn("HI(First line.)", assembled["proposed_content"])
            self.assertIn("HI(Second line.)", assembled["proposed_content"])

            # 6. create_pr queues a reviewable PR without modifying original chapter content.
            pr_resp = client.post("/api/ai/translate", headers=h1, json={
                "chapter_id": "ch-1",
                "source_language": "en-IN",
                "target_language": "hi-IN",
                "create_pr": True,
            })
            self.assertEqual(pr_resp.status_code, 200)
            self.assertEqual(pr_resp.json()["kind"], "translation")
            self.assertEqual(st.chapters[("u1", "ch-1")]["content"], "## Page 1\n\nCaching reduces latency.\n\n```python\nx = 1\n```")

        # 7. Exhausted 429 maps cleanly to HTTP 429 with retryable=True.
        rate_sdk = SimpleNamespace(
            text=SimpleNamespace(
                translate=lambda **kwargs: (_ for _ in ()).throw(_FakeHttpError("429 Too Many Requests", 429))
            )
        )
        with patch.object(svc, "_make_client", return_value=rate_sdk), patch.object(tu.time, "sleep"):
            r429 = client.post("/api/ai/translate", headers=h1, json={
                "title": "Rate Test",
                "content": "Fresh uncached sentence.",
                "source_language": "en-IN",
                "target_language": "sa-IN",
                "force_refresh": True,
            })
            self.assertEqual(r429.status_code, 429)
            self.assertEqual(r429.json()["code"], "rate_limited")
            self.assertTrue(r429.json()["retryable"])


if __name__ == "__main__":
    unittest.main()
