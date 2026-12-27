import json
import os
import secrets
import sys
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from unittest.mock import patch

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import app_fastapi
import learning_ai
import learning_engine
import sarvam_service
from recall_store import NotFoundError
from tests.test_multiuser_byok import InMemoryMultiUserStore

RESEARCH_METHODOLOGY_SAMPLE = """## Page 1

### Q1(a) What are the types of research? Explain Fundamental Research and Applied Research with examples. [10 marks]
Discuss conceptual goals and practical applications.

### Q1(b) Explain primary data collection methods. [10 marks]

### Q2(a) Explain the steps of the Scientific Method. [10 marks]

## Page 2

### Q3(c) Discuss Measures of Central Tendency. [10 marks]

### Q4(a) In a study, 25 patients were tested for blood sugar levels. Calculate the arithmetic mean. [5 marks]
Values: 100, 102, 105, 108, 110, 112, 114, 115, 118, 120, 121, 122, 124, 125, 126, 128, 130, 132, 135, 136, 138, 140, 142, 145

| Class | Frequency | Cumulative Frequency |
| :--- | ---: | ---: |
| 0-10 | 4 | 4 |
| 10-20 | 6 | 11 |
| 20-30 | 5 | 15 |
"""


class LearningMemoryStore(InMemoryMultiUserStore):
    def __init__(self) -> None:
        super().__init__()
        self.topics: Dict[Tuple[str, str], Dict[str, Any]] = {}
        self.materials: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
        self.flashcards: Dict[Tuple[str, str], Dict[str, Any]] = {}
        self.fc_reviews: List[Dict[str, Any]] = []
        self.assessments: Dict[Tuple[str, str], Dict[str, Any]] = {}
        self.events: List[Dict[str, Any]] = []

    def list_chapters(self, user_id: str) -> List[Dict[str, Any]]:
        return [v for (u, _), v in self.chapters.items() if u == user_id]

    def list_quizzes(self, user_id: str) -> List[Dict[str, Any]]:
        return [v for (u, _), v in self.quizzes.items() if u == user_id]

    def replace_chapter_topics(self, user_id: str, chapter_id: str, items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        self.read_chapter(user_id, chapter_id)
        self.topics = {k: v for k, v in self.topics.items() if not (k[0] == user_id and v["chapterId"] == chapter_id)}
        for idx, raw in enumerate(items):
            tid = f"top_{uuid.uuid4().hex[:8]}"
            self.topics[(user_id, tid)] = {
                "id": tid,
                "chapterId": chapter_id,
                "code": raw.get("code", ""),
                "title": raw.get("title", "Topic"),
                "topicLabel": raw.get("topic_label", ""),
                "kind": raw.get("kind", "topic"),
                "marks": raw.get("marks"),
                "pageRef": raw.get("page_ref", "Page 1"),
                "sourceExcerpt": raw.get("source_excerpt", ""),
                "warnings": raw.get("warnings", []),
                "status": "pending_review",
                "masteryScore": 0.0,
                "masteryStatus": "not_started",
                "sortOrder": idx,
            }
        return self.list_topics(user_id, chapter_id=chapter_id)

    def list_topics(self, user_id: str, *, chapter_id: Optional[str] = None) -> List[Dict[str, Any]]:
        out = [v for (u, _), v in self.topics.items() if u == user_id and (chapter_id is None or v["chapterId"] == chapter_id)]
        out.sort(key=lambda x: x.get("sortOrder", 0))
        return out

    def get_topic(self, user_id: str, topic_id: str) -> Dict[str, Any]:
        rec = self.topics.get((user_id, topic_id))
        if not rec:
            raise NotFoundError("Topic not found.")
        return rec

    def create_topic(self, user_id: str, chapter_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        self.read_chapter(user_id, chapter_id)
        tid = f"top_{uuid.uuid4().hex[:8]}"
        rec = {
            "id": tid, "chapterId": chapter_id, "code": payload.get("code", ""),
            "title": payload.get("title", "Untitled"), "topicLabel": payload.get("topic_label", ""),
            "kind": payload.get("kind", "topic"), "marks": payload.get("marks"),
            "pageRef": payload.get("page_ref", "Page 1"), "sourceExcerpt": payload.get("source_excerpt", ""),
            "warnings": [], "status": "approved", "masteryScore": 0.0, "masteryStatus": "not_started",
            "sortOrder": len(self.topics),
        }
        self.topics[(user_id, tid)] = rec
        return rec

    def update_topic(self, user_id: str, topic_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        rec = self.get_topic(user_id, topic_id)
        for src, dst in [("title", "title"), ("code", "code"), ("topic_label", "topicLabel"), ("marks", "marks"), ("page_ref", "pageRef")]:
            if src in payload:
                rec[dst] = payload[src]
        return rec

    def approve_chapter_topics(self, user_id: str, chapter_id: str) -> List[Dict[str, Any]]:
        for t in self.list_topics(user_id, chapter_id=chapter_id):
            t["status"] = "approved"
        return self.list_topics(user_id, chapter_id=chapter_id)

    def delete_topic(self, user_id: str, topic_id: str) -> None:
        if (user_id, topic_id) not in self.topics:
            raise NotFoundError("Topic not found.")
        del self.topics[(user_id, topic_id)]

    def get_learning_material(self, user_id: str, topic_id: str, language: str = "en-IN") -> Optional[Dict[str, Any]]:
        return self.materials.get((user_id, topic_id, language))

    def save_learning_material(self, user_id: str, chapter_id: str, topic_id: str, **kwargs: Any) -> Dict[str, Any]:
        rec = {
            "id": f"mat_{uuid.uuid4().hex[:8]}",
            "chapterId": chapter_id,
            "topicId": topic_id,
            "language": kwargs["language"],
            "model": kwargs["model"],
            "promptVersion": kwargs["prompt_version"],
            "sourceSha256": kwargs["source_sha256"],
            "material": kwargs["material"],
        }
        self.materials[(user_id, topic_id, kwargs["language"])] = rec
        return rec

    def list_learning_materials(self, user_id: str, chapter_id: str) -> List[Dict[str, Any]]:
        return [v for (u, _, _), v in self.materials.items() if u == user_id and v["chapterId"] == chapter_id]

    def create_flashcards_bulk(self, user_id: str, chapter_id: str, cards: List[Dict[str, Any]], *, topic_id: Optional[str] = None) -> List[Dict[str, Any]]:
        out = []
        now = datetime.now(timezone.utc).isoformat()
        for c in cards:
            cid = f"fc_{uuid.uuid4().hex[:8]}"
            rec = {
                "id": cid, "chapterId": chapter_id, "topicId": c.get("topic_id") or topic_id,
                "cardType": c.get("card_type", "qa"), "front": c["front"], "back": c["back"],
                "hint": c.get("hint", ""), "pageRef": c.get("page_ref", ""), "sourceExcerpt": c.get("source_excerpt", ""),
                "easeFactor": 2.5, "intervalDays": 0, "repetitions": 0, "lapses": 0,
                "dueAt": now, "status": "new",
            }
            rec["intervalPreviews"] = learning_engine.preview_sm2_intervals(rec)
            self.flashcards[(user_id, cid)] = rec
            out.append(rec)
        return out

    def list_flashcards(self, user_id: str, *, chapter_id=None, topic_id=None, due_only=False, status=None) -> List[Dict[str, Any]]:
        out = []
        for (u, _), c in self.flashcards.items():
            if u != user_id:
                continue
            if chapter_id and c["chapterId"] != chapter_id:
                continue
            if topic_id and c.get("topicId") != topic_id:
                continue
            if status and c.get("status") != status:
                continue
            out.append(c)
        return out

    def review_flashcard(self, user_id: str, card_id: str, rating: str) -> Dict[str, Any]:
        c = self.flashcards.get((user_id, card_id))
        if not c:
            raise NotFoundError("Card not found.")
        sm2 = learning_engine.compute_sm2_review(
            rating=rating, ease_factor=c["easeFactor"], interval_days=c["intervalDays"],
            repetitions=c["repetitions"], lapses=c["lapses"],
        )
        c.update({
            "easeFactor": sm2["new_ease"], "intervalDays": sm2["new_interval"],
            "repetitions": sm2["repetitions"], "lapses": sm2["lapses"],
            "dueAt": sm2["due_at"], "status": sm2["status"], "lastRating": sm2["rating"],
        })
        c["intervalPreviews"] = learning_engine.preview_sm2_intervals(c)
        self.fc_reviews.append({"user_id": user_id, "card_id": card_id, **sm2})
        self.record_learning_event(user_id, chapter_id=c["chapterId"], topic_id=c.get("topicId"), event_type="flashcard", score_pct=sm2["mastery_signal"])
        return {"card": c, "sm2": sm2}

    def delete_flashcard(self, user_id: str, card_id: str) -> None:
        self.flashcards.pop((user_id, card_id), None)

    def save_assessment(self, user_id: str, chapter_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        aid = f"asmt_{uuid.uuid4().hex[:8]}"
        rec = {
            "id": aid, "chapterId": chapter_id, "title": payload["title"],
            "mode": payload["mode"], "difficulty": payload["difficulty"],
            "totalMarks": payload["total_marks"], "timeLimitMin": payload["time_limit_min"],
            "language": payload["language"], "model": payload["model"],
            "promptVersion": payload["prompt_version"], "questions": payload["questions"],
            "attempts": [], "lastScore": None, "lastPercent": None,
        }
        self.assessments[(user_id, aid)] = rec
        return rec

    def list_assessments(self, user_id: str, *, chapter_id: Optional[str] = None) -> List[Dict[str, Any]]:
        return [v for (u, _), v in self.assessments.items() if u == user_id and (chapter_id is None or v["chapterId"] == chapter_id)]

    def get_assessment(self, user_id: str, assessment_id: str) -> Dict[str, Any]:
        rec = self.assessments.get((user_id, assessment_id))
        if not rec:
            raise NotFoundError("Assessment not found.")
        return rec

    def record_assessment_attempt(self, user_id: str, assessment_id: str, attempt: Dict[str, Any]) -> Dict[str, Any]:
        rec = self.get_assessment(user_id, assessment_id)
        rec["attempts"].append(attempt)
        rec["lastScore"] = f"{attempt['marksEarned']}/{attempt['marksPossible']}"
        rec["lastPercent"] = attempt["percent"]
        return rec

    def delete_assessment(self, user_id: str, assessment_id: str) -> None:
        self.assessments.pop((user_id, assessment_id), None)

    def record_learning_event(self, user_id: str, **kwargs: Any) -> Dict[str, Any]:
        ev = {"user_id": user_id, "topic_id": kwargs.get("topic_id"), "event_type": kwargs["event_type"], "score_pct": kwargs["score_pct"]}
        self.events.append(ev)
        tid = kwargs.get("topic_id")
        if tid and (user_id, tid) in self.topics:
            tevs = [e for e in self.events if e["user_id"] == user_id and e["topic_id"] == tid]
            m = learning_engine.compute_topic_mastery(tevs)
            self.topics[(user_id, tid)]["masteryScore"] = m["mastery_score"]
            self.topics[(user_id, tid)]["masteryStatus"] = m["mastery_status"]
        return ev

    def get_learning_dashboard(self, user_id: str) -> Dict[str, Any]:
        return learning_engine.build_dashboard_summary(
            chapters=self.list_chapters(user_id),
            topics=self.list_topics(user_id),
            flashcards=self.list_flashcards(user_id),
            assessments=self.list_assessments(user_id),
            legacy_quizzes=self.list_quizzes(user_id),
        )


class TestLearningEngine(unittest.TestCase):
    def test_sm2_progression_and_lapse(self):
        r1 = learning_engine.compute_sm2_review(rating="medium", ease_factor=2.5, interval_days=0, repetitions=0)
        self.assertEqual(r1["new_interval"], 1)
        self.assertEqual(r1["repetitions"], 1)
        self.assertEqual(r1["status"], "learning")

        r2 = learning_engine.compute_sm2_review(rating="medium", ease_factor=r1["new_ease"], interval_days=1, repetitions=1)
        self.assertEqual(r2["new_interval"], 6)
        self.assertEqual(r2["status"], "mastered")

        r3 = learning_engine.compute_sm2_review(rating="easy", ease_factor=r2["new_ease"], interval_days=6, repetitions=2)
        self.assertGreater(r3["new_interval"], 10)
        self.assertGreater(r3["new_ease"], r2["new_ease"])

        lapse = learning_engine.compute_sm2_review(rating="again", ease_factor=1.35, interval_days=15, repetitions=3, lapses=0)
        self.assertEqual(lapse["new_interval"], 0)
        self.assertEqual(lapse["repetitions"], 0)
        self.assertEqual(lapse["lapses"], 1)
        self.assertEqual(lapse["new_ease"], 1.3)
        self.assertEqual(lapse["status"], "forgotten")

    def test_statistics_grouped_and_safe_eval(self):
        stats = learning_engine.compute_statistics([10, 20, 20, 30, 40])
        self.assertEqual(stats["count"], 5)
        self.assertEqual(stats["sum"], 120.0)
        self.assertEqual(stats["mean"], 24.0)
        self.assertEqual(stats["median"], 20.0)
        self.assertEqual(stats["mode"], [20.0])
        self.assertEqual(stats["range"], 30.0)

        grouped = learning_engine.compute_grouped_statistics([(0, 10), (10, 20), (20, 30)], [4, 6, 5])
        self.assertEqual(grouped["total_frequency"], 15.0)
        self.assertEqual(grouped["median_class"], "10–20")
        self.assertEqual(grouped["modal_class"], "10–20")

        self.assertEqual(learning_engine.safe_eval_expression("(12 + 18) / 3 + sqrt(16)"), 14.0)
        with self.assertRaises(ValueError):
            learning_engine.safe_eval_expression("__import__('os').system('echo hi')")
        with self.assertRaises(ValueError):
            learning_engine.safe_eval_expression("10 ** 999")

    def test_document_validation_catches_25_vs_24_and_cf_mismatch(self):
        val = learning_engine.validate_document_text(RESEARCH_METHODOLOGY_SAMPLE, "Research Methodology")
        kinds = [w["kind"] for w in val["warnings"]]
        self.assertIn("count_mismatch", kinds)
        self.assertIn("cumulative_frequency_mismatch", kinds)
        mismatch = next(w for w in val["warnings"] if w["kind"] == "count_mismatch")
        self.assertEqual(mismatch["expected"], 25)
        self.assertEqual(mismatch["actual"], 24)
        self.assertEqual(mismatch["page_ref"], "Page 2")

    def test_heuristic_extraction_and_duplicate_detection(self):
        ext = learning_engine.extract_structure_heuristic("Research Methodology", RESEARCH_METHODOLOGY_SAMPLE)
        codes = [t["code"] for t in ext["topics"]]
        self.assertIn("Q1(a)", codes)
        self.assertIn("Q4(a)", codes)
        q1a = next(t for t in ext["topics"] if t["code"] == "Q1(a)")
        self.assertEqual(q1a["marks"], 10)
        self.assertEqual(q1a["page_ref"], "Page 1")
        self.assertIn("missing_subquestion", [w["kind"] for w in ext["warnings"]])

        dups = learning_engine.detect_duplicate_questions([
            {"id": "a", "chapterId": "p1", "chapterTitle": "Paper 2024", "code": "Q1(a)", "title": "What are the types of research? Explain Fundamental and Applied Research with examples."},
            {"id": "b", "chapterId": "p2", "chapterTitle": "Paper 2025", "code": "Q2(b)", "title": "Explain types of research: Fundamental Research and Applied Research with examples."},
        ])
        self.assertEqual(len(dups), 1)
        self.assertGreaterEqual(dups[0]["similarity"], 0.72)

    def test_mastery_and_objective_grading(self):
        self.assertEqual(learning_engine.compute_topic_mastery([])["mastery_status"], "not_started")
        weak = learning_engine.compute_topic_mastery([{"event_type": "mcq", "score_pct": 25.0}])
        self.assertEqual(weak["mastery_status"], "weak")
        mastered = learning_engine.compute_topic_mastery([
            {"event_type": "mcq", "score_pct": 100.0},
            {"event_type": "flashcard", "score_pct": 90.0},
        ])
        self.assertEqual(mastered["mastery_status"], "mastered")

        num_ok = learning_engine.grade_numerical_answer({"expected_value": 24.0, "marks": 5, "tolerance": 0.1}, "24.05")
        self.assertTrue(num_ok["is_correct"])
        self.assertEqual(num_ok["marks_earned"], 5.0)
        num_bad = learning_engine.grade_numerical_answer({"expected_value": 24.0, "marks": 5, "tolerance": 0.1}, "19")
        self.assertFalse(num_bad["is_correct"])
        self.assertEqual(num_bad["marks_earned"], 0.0)


class TestLearningAiOverrides(unittest.TestCase):
    def test_assessment_overrides_llm_math_with_python(self):
        fake_json = json.dumps({
            "title": "Central Tendency Mock",
            "questions": [
                {
                    "id": "q1", "kind": "numerical",
                    "prompt": "Find the mean of 10, 20, 30, 40.",
                    "marks": 5, "numbers": [10, 20, 30, 40],
                    "operation": "mean", "expected_value": 99999,
                    "topic_label": "Central Tendency",
                }
            ],
        })
        with patch.object(learning_ai, "_chat", return_value=fake_json):
            res = learning_ai.generate_assessment("Stats", "Mean formula...", num_mcq=0, num_short=0, num_long=0, num_numerical=1)
        q = res["questions"][0]
        self.assertEqual(q["expected_value"], 25.0)
        self.assertEqual(q["verified_by"], "python-deterministic")
        self.assertTrue(len(q["steps"]) >= 3)

    def test_learning_pack_verifies_worked_examples_in_python(self):
        fake_pack = json.dumps({
            "simple_explanation": "Mean is the average value.",
            "detailed_explanation": "Sum divided by count.",
            "exam_ready_answer": "## Arithmetic Mean\nFormula: x̄ = Σx / n",
            "real_world_examples": ["Class test scores"],
            "important_keywords": ["Mean", "Median"],
            "one_minute_summary": "Add all values and divide by n.",
            "common_mistakes": ["Forgetting to count duplicates"],
            "prerequisites": ["Addition and division"],
            "worked_examples": [{
                "problem": "Find mean of 2, 4, 6",
                "numbers": [2, 4, 6],
                "operation": "mean",
                "steps": ["wrong step"],
                "final_answer": "999",
            }],
            "practice_prompts": ["Compute mean of 5, 10, 15"],
            "source_citations": [{"page_ref": "Page 2", "excerpt": "Central Tendency"}],
        })
        with patch.object(learning_ai, "_chat", return_value=fake_pack):
            res = learning_ai.generate_topic_learning_pack(
                "Stats", RESEARCH_METHODOLOGY_SAMPLE,
                {"code": "Q4(a)", "title": "Arithmetic Mean", "marks": 5, "pageRef": "Page 2", "sourceExcerpt": "25 patients..."},
            )
        ex = res["material"]["worked_examples"][0]
        self.assertTrue(ex["python_verified"])
        self.assertEqual(ex["verified_value"], 4.0)
        self.assertIn("4", ex["final_answer"])
        self.assertTrue(len(res["material"]["validation_warnings"]) >= 1)

    def test_flashcards_unwraps_nested_card_cards_and_skips_malformed(self):
        malformed_json = json.dumps({
            "cards": [
                {"card_type": "qa", "front": "What is horizontal scaling?", "back": "Adding more servers behind a load balancer."},
                {"bad_entry": True},
                {
                    "card_cards": [
                        {"card_type": "definition", "front": "What is SPOF?", "back": "Single Point of Failure."},
                        {"card_type": "example", "question": "Give a cache example.", "answer": "Redis cache-aside pattern."},
                    ]
                },
            ]
        })
        with patch.object(learning_ai, "_chat", return_value=malformed_json):
            res = learning_ai.generate_flashcards("System Design", "Scaling and SPOF...", count=8)
        fronts = [c["front"] for c in res["cards"]]
        self.assertEqual(len(fronts), 3)
        self.assertIn("What is SPOF?", fronts)
        self.assertIn("Give a cache example.", fronts)

    def test_api_hides_raw_pydantic_validation_errors(self):
        from pydantic import BaseModel

        class Dummy(BaseModel):
            front: str
            back: str

        try:
            Dummy.model_validate({})
        except Exception as exc:
            resp = app_fastapi._map_exception(exc)
        self.assertEqual(resp.status_code, 502)
        body = json.loads(resp.body.decode("utf-8"))
        self.assertNotIn("errors.pydantic.dev", body["error"])
        self.assertEqual(body["code"], "ai_parse_error")


class TestLearningApiEndpoints(unittest.TestCase):
    def setUp(self) -> None:
        self.env_patch = patch.dict(os.environ, {
            "RECALL_MASTER_KEY": secrets.token_hex(32),
            "RECALL_COOKIE_SECURE": "0",
            "RECALL_ALLOW_SHARED_KEY": "0",
        })
        self.env_patch.start()
        self.store = LearningMemoryStore()
        self.app = app_fastapi.create_app(store=self.store)

    def tearDown(self) -> None:
        self.env_patch.stop()

    def test_end_to_end_learning_workspace_and_user_isolation(self):
        alice = TestClient(self.app)
        bob = TestClient(self.app)
        a_tok = alice.post("/api/auth/signup", json={"email": "a@example.com", "password": "Password!123"}).json()["csrf_token"]
        b_tok = bob.post("/api/auth/signup", json={"email": "b@example.com", "password": "Password!123"}).json()["csrf_token"]
        a_hdr = {"X-CSRF-Token": a_tok}
        b_hdr = {"X-CSRF-Token": b_tok}

        # Upload/create chapter & save Alice's BYOK key
        ch = alice.post("/api/chapters", json={"title": "Research Methodology", "content": RESEARCH_METHODOLOGY_SAMPLE}, headers=a_hdr).json()
        cid = ch["id"]
        alice.post("/api/settings/api-key", json={"api_key": "sk_alice_learn_KEY1"}, headers=a_hdr)

        # Heuristic extraction works with NO AI call
        ext = alice.post(f"/api/learning/chapters/{cid}/extract-structure", json={"use_ai": False}, headers=a_hdr).json()
        self.assertGreaterEqual(len(ext["topics"]), 4)
        self.assertTrue(any(w["kind"] == "count_mismatch" for w in ext["warnings"]))
        tid = ext["topics"][0]["id"]

        # Bob cannot see Alice's chapter learning workspace
        self.assertEqual(bob.get(f"/api/learning/chapter/{cid}").status_code, 404)
        self.assertEqual(bob.put(f"/api/learning/topics/{tid}", json={"title": "Hijack"}, headers=b_hdr).status_code, 404)

        # Approve & edit topic
        alice.put(f"/api/learning/topics/{tid}", json={"marks": 10}, headers=a_hdr)
        approved = alice.post(f"/api/learning/chapters/{cid}/topics/approve", json={}, headers=a_hdr).json()
        self.assertTrue(all(t["status"] == "approved" for t in approved["topics"]))

        # Learning pack generates once and hits DB cache on second call
        with patch.object(learning_ai, "generate_topic_learning_pack") as mock_pack:
            mock_pack.return_value = {
                "material": {"simple_explanation": "Simple", "one_minute_summary": "Quick"},
                "model": "sarvam-105b", "prompt_version": learning_ai.PROMPT_VERSION,
            }
            p1 = alice.post(f"/api/learning/topics/{tid}/generate-pack", json={"language": "en-IN"}, headers=a_hdr).json()
            p2 = alice.post(f"/api/learning/topics/{tid}/generate-pack", json={"language": "en-IN"}, headers=a_hdr).json()
            self.assertFalse(p1["cached"])
            self.assertTrue(p2["cached"])
            self.assertEqual(mock_pack.call_count, 1)

        # Create & review SM-2 flashcard -> updates topic mastery & dashboard
        fc = alice.post("/api/learning/flashcards", json={
            "chapter_id": cid, "topic_id": tid, "card_type": "definition",
            "front": "What is Fundamental Research?", "back": "Research aimed at expanding core theoretical knowledge.",
        }, headers=a_hdr).json()
        rev = alice.post(f"/api/learning/flashcards/{fc['id']}/review", json={"rating": "easy"}, headers=a_hdr).json()
        self.assertEqual(rev["sm2"]["new_interval"], 4)
        self.assertEqual(rev["card"]["status"], "mastered")

        # Validate math endpoint
        mv = alice.post("/api/learning/validate-math", json={"numbers": [10, 20, 30], "operation": "mean", "claimed": 20}, headers=a_hdr).json()
        self.assertTrue(mv["check"]["verified"])

        # Assessment submit with MCQ + Python numerical + mocked descriptive rubric
        asmt_payload = {
            "title": "RM Mock", "mode": "mock_exam", "difficulty": "medium",
            "total_marks": 11, "time_limit_min": 20, "language": "en-IN",
            "model": "sarvam-105b", "prompt_version": "learn-v1",
            "questions": [
                {"id": "q1", "kind": "mcq", "prompt": "Fundamental research expands?", "marks": 1, "options": ["Theory", "Sales", "Bugs", "Cost"], "answer_index": 0, "explanation": "Yes.", "topic_id": tid, "topic_label": "Types of Research"},
                {"id": "q2", "kind": "numerical", "prompt": "Mean of 10,20,30", "marks": 5, "expected_value": 20.0, "tolerance": 0.1, "topic_id": tid, "topic_label": "Central Tendency"},
                {"id": "q3", "kind": "short", "prompt": "Define Applied Research", "marks": 5, "rubric_points": ["Solves practical problem"], "model_answer": "Solves real problems.", "topic_id": tid, "topic_label": "Types of Research"},
            ],
        }
        saved_asmt = self.store.save_assessment(self.store.users[next(iter(self.store.users))]["id"], cid, asmt_payload)
        with patch.object(learning_ai, "evaluate_descriptive_answer") as mock_eval:
            mock_eval.return_value = {
                "marks_earned": 4.0, "marks_possible": 5.0, "score_pct": 80.0,
                "verdict": "Solid answer.", "strengths": ["Practical focus"], "missed_points": [],
                "why_wrong_or_missing": "", "improved_answer": "Solves real problems.",
            }
            sub = alice.post(f"/api/learning/assessments/{saved_asmt['id']}/submit", json={
                "answers": {"q1": 0, "q2": "20", "q3": "It solves real-world problems."},
            }, headers=a_hdr).json()
        self.assertEqual(sub["attempt"]["marksEarned"], 10.0)
        self.assertEqual(sub["attempt"]["marksPossible"], 11.0)
        self.assertGreater(sub["attempt"]["percent"], 90.0)

        # Dashboard reflects mastery, and export-pack returns Markdown
        dash = alice.get("/api/learning/dashboard").json()
        self.assertGreater(dash["overallProgressPct"], 0.0)
        self.assertEqual(dash["masteredCardsCount"], 1)
        self.assertGreater(dash["quizAccuracyPct"], 90.0)

        exp = alice.get(f"/api/learning/chapters/{cid}/export-pack").json()
        self.assertIn("Study Pack", exp["markdown"])
        self.assertIn("Fundamental Research", exp["markdown"])


if __name__ == "__main__":
    unittest.main()
