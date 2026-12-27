"""Sarvam AI structured learning generators for Recall.

Uses sarvam-105b (via sarvam_service._chat) for structured JSON generation of:
- Document structure (topics, questions, subquestions, marks, page refs)
- Per-topic Learning Packs (simple, detailed, exam-ready, examples, summary, citations)
- Spaced-repetition flashcards (QA, definition, formula, example)
- Multi-format assessments (MCQ, short answer, long answer, numerical)
- Rubric-based descriptive answer evaluation

All arithmetic and numerical expected values are verified deterministically in Python
via learning_engine — never blindly trusting LLM math.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Sequence

from pydantic import BaseModel, Field, field_validator

import learning_engine
from sarvam_service import (
    SUPPORTED_LANGUAGES,
    _chat,
    _truncate_for_prompt,
    extract_json_object,
    resolve_chat_model,
)

PROMPT_VERSION = "learn-v1"


# ---------------------------------------------------------------------------
# Pydantic Output Schemas
# ---------------------------------------------------------------------------

class ExtractedTopicItem(BaseModel):
    code: str = ""
    title: str = Field(min_length=2)
    topic_label: str = ""
    kind: str = "topic"
    marks: Optional[int] = None
    page_ref: str = "Page 1"
    source_excerpt: str = ""

    @field_validator("kind")
    @classmethod
    def _clean_kind(cls, val: str) -> str:
        low = (val or "topic").strip().lower()
        return low if low in ("topic", "question", "subquestion", "concept", "formula") else "topic"

    @field_validator("marks")
    @classmethod
    def _clean_marks(cls, val: Optional[int]) -> Optional[int]:
        if val is None:
            return None
        try:
            n = int(val)
            return n if 1 <= n <= 200 else None
        except Exception:
            return None


class StructureExtractionPayload(BaseModel):
    topics: List[ExtractedTopicItem] = Field(min_length=1, max_length=40)


class WorkedExampleItem(BaseModel):
    problem: str = ""
    numbers: List[float] = Field(default_factory=list)
    operation: str = ""
    expression: str = ""
    steps: List[str] = Field(default_factory=list)
    final_answer: str = ""


class CitationItem(BaseModel):
    page_ref: str = ""
    excerpt: str = ""


class LearningPackPayload(BaseModel):
    simple_explanation: str = Field(min_length=4)
    detailed_explanation: str = Field(min_length=4)
    exam_ready_answer: str = Field(min_length=4)
    real_world_examples: List[str] = Field(default_factory=list)
    important_keywords: List[str] = Field(default_factory=list)
    one_minute_summary: str = Field(min_length=4)
    common_mistakes: List[str] = Field(default_factory=list)
    prerequisites: List[str] = Field(default_factory=list)
    worked_examples: List[WorkedExampleItem] = Field(default_factory=list)
    practice_prompts: List[str] = Field(default_factory=list)
    source_citations: List[CitationItem] = Field(default_factory=list)


class GeneratedFlashcardItem(BaseModel):
    card_type: str = "qa"
    front: str = Field(min_length=3)
    back: str = Field(min_length=1)
    hint: str = ""
    page_ref: str = ""
    source_excerpt: str = ""

    @field_validator("card_type")
    @classmethod
    def _clean_type(cls, val: str) -> str:
        low = (val or "qa").strip().lower()
        return low if low in ("qa", "definition", "formula", "example") else "qa"


class FlashcardsPayload(BaseModel):
    cards: List[GeneratedFlashcardItem] = Field(min_length=1, max_length=25)


class RubricEvalPayload(BaseModel):
    marks_earned: float = Field(ge=0)
    verdict: str = Field(min_length=2)
    criteria_scores: List[Dict[str, Any]] = Field(default_factory=list)
    strengths: List[str] = Field(default_factory=list)
    missed_points: List[str] = Field(default_factory=list)
    why_wrong_or_missing: str = ""
    improved_answer: str = ""


def _lang_prompt(language: str) -> str:
    return SUPPORTED_LANGUAGES.get(language, SUPPORTED_LANGUAGES["en-IN"])["prompt_name"]


# ---------------------------------------------------------------------------
# 1) Smart Document Structure Extraction + Deterministic Validation
# ---------------------------------------------------------------------------

def extract_document_structure(
    title: str,
    content: str,
    *,
    model: Optional[str] = None,
) -> Dict[str, Any]:
    chosen_model = resolve_chat_model(model)
    system_prompt = (
        "You are Recall's document intelligence extractor. Analyze the uploaded document or exam paper "
        "and return structured JSON listing all topics, exam questions, subquestions, marks, page references, "
        "and short verbatim source excerpts. Preserve original page numbers (`Page 1`, `Page 2`, etc.) from "
        "any `## Page N` markers. Never invent missing questions or missing numbers. "
        "Return ONLY valid JSON matching:\n"
        '{"topics": [{"code": "Q1(a) or §1", "title": "string", "topic_label": "short topic name", '
        '"kind": "topic|question|subquestion|concept|formula", "marks": 10 or null, '
        '"page_ref": "Page 1", "source_excerpt": "short verbatim quote"}]}'
    )
    user_prompt = (
        f"Document title: {title}\n\n"
        f"Document content:\n{_truncate_for_prompt(content, limit=16000)}"
    )
    raw = ""
    last_err: Optional[Exception] = None
    for attempt in range(2):
        raw = _chat(
            system_prompt,
            user_prompt,
            model=chosen_model,
            json_mode=True,
            temperature=0.15 if attempt == 0 else 0.05,
            max_tokens=5000,
            reasoning_effort="low",
        )
        try:
            obj = extract_json_object(raw)
            raw_topics = obj.get("topics") or obj.get("questions") or obj.get("items") or []
            if not isinstance(raw_topics, list):
                raw_topics = []
            cleaned_topics = []
            for item in raw_topics:
                if isinstance(item, dict) and str(item.get("title") or "").strip():
                    cleaned_topics.append(item)
            parsed = StructureExtractionPayload.model_validate({"topics": cleaned_topics})
            break
        except Exception as exc:
            last_err = exc
    else:
        raise ValueError("Could not parse document structure from AI response. Please try again or use Quick Parse (Local).") from last_err
    topics = [t.model_dump() for t in parsed.topics]

    doc_val = learning_engine.validate_document_text(content, title)
    warnings = learning_engine.validate_extracted_structure(topics, content)
    for t in topics:
        t_warnings = [
            w for w in warnings
            if w.get("page_ref") and w.get("page_ref") == t.get("page_ref")
        ]
        if t.get("source_excerpt") and re.search(
            r"\d+\s*(?:patients|students|observations|values|samples|items)",
            t["source_excerpt"],
            re.IGNORECASE,
        ):
            for dw in doc_val["warnings"]:
                if dw not in t_warnings:
                    t_warnings.append(dw)
        t["warnings"] = t_warnings

    return {
        "topics": topics,
        "warnings": warnings,
        "datasets": doc_val["datasets"],
        "tables_count": doc_val["tables_count"],
        "formulas_count": doc_val["formulas_count"],
        "engine": "sarvam-ai",
        "model": chosen_model,
        "prompt_version": PROMPT_VERSION,
    }


# ---------------------------------------------------------------------------
# 2) Topic Learning Pack Generator (+ Python Math Verification)
# ---------------------------------------------------------------------------

def _verify_worked_examples(worked_examples: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    verified_examples: List[Dict[str, Any]] = []
    for ex in worked_examples:
        item = dict(ex)
        nums = item.get("numbers") or []
        op = str(item.get("operation") or "").strip().lower()
        expr = str(item.get("expression") or "").strip()
        if nums:
            try:
                stats = learning_engine.compute_statistics(nums)
                item["python_verified"] = True
                item["verified_stats"] = {
                    "count": stats["count"],
                    "sum": stats["sum"],
                    "mean": stats["mean"],
                    "median": stats["median"],
                    "mode": stats["mode"],
                    "range": stats["range"],
                    "std_dev_pop": stats["std_dev_pop"],
                    "std_dev_sample": stats["std_dev_sample"],
                }
                if op:
                    op_res = learning_engine.compute_operation(op, numbers=nums)
                    item["verified_value"] = op_res["expected_value"]
                    item["steps"] = op_res["steps"]
                    item["final_answer"] = f"{op.replace('_', ' ').title()} = {op_res['expected_value']}"
                else:
                    item["steps"] = stats["steps"]
            except Exception:
                item["python_verified"] = False
        elif expr:
            try:
                val = learning_engine.safe_eval_expression(expr)
                item["python_verified"] = True
                item["verified_value"] = val
                item["final_answer"] = f"{val}"
            except Exception:
                item["python_verified"] = False
        verified_examples.append(item)
    return verified_examples


def generate_topic_learning_pack(
    chapter_title: str,
    chapter_content: str,
    topic: Dict[str, Any],
    *,
    language: str = "en-IN",
    model: Optional[str] = None,
) -> Dict[str, Any]:
    chosen_model = resolve_chat_model(model)
    lang_prompt = _lang_prompt(language)
    marks = topic.get("marks")
    marks_guidance = (
        f"Calibrate `exam_ready_answer` specifically for a {marks}-mark university exam question "
        f"(clear heading structure, definitions, examples, formula/table if applicable, and concise conclusion)."
        if marks
        else "Write a crisp, well-structured `exam_ready_answer` suitable for revision and interviews."
    )

    doc_val = learning_engine.validate_document_text(chapter_content, chapter_title)
    excerpt = str(topic.get("sourceExcerpt") or topic.get("source_excerpt") or "")
    topic_warnings = list(topic.get("warnings") or [])
    for dw in doc_val["warnings"]:
        if dw.get("page_ref") == (topic.get("pageRef") or topic.get("page_ref")) and dw not in topic_warnings:
            topic_warnings.append(dw)

    # Check if excerpt contains a numeric dataset so Python computes ground-truth stats.
    math_verification = None
    excerpt_runs = learning_engine._extract_numeric_runs(excerpt)
    if excerpt_runs:
        try:
            math_verification = learning_engine.compute_statistics(excerpt_runs[0])
            math_verification["page_ref"] = topic.get("pageRef") or topic.get("page_ref") or "Page 1"
        except Exception:
            math_verification = None

    warnings_clause = ""
    if topic_warnings:
        warnings_clause = (
            "\n\nCRITICAL DOCUMENT VALIDATION WARNINGS (must be explicitly noted; DO NOT invent missing data):\n"
            + "\n".join(f"- {w.get('message', '')}" for w in topic_warnings)
        )

    math_clause = ""
    if math_verification:
        math_clause = (
            "\n\nVERIFIED PYTHON STATISTICS (use these exact figures — do not recompute differently):\n"
            + "\n".join(f"- {s}" for s in math_verification["steps"])
        )

    system_prompt = (
        "You are Recall's AI Learning Engine. Turn the requested topic/question from the student's uploaded "
        "document into a complete, trustworthy study guide — NOT a generic summary.\n"
        f"{marks_guidance}\n"
        "Stay strictly grounded in the source document. If a dataset inconsistency warning is listed, "
        "acknowledge it transparently and NEVER fabricate missing numbers.\n"
        "For mathematical/statistical worked examples, include `numbers` (array of numbers) and `operation` "
        "(mean|median|mode|variance|std_dev|range|sum) OR `expression` so our Python backend verifies arithmetic.\n"
        "Return ONLY valid JSON with these exact keys:\n"
        "{\n"
        '  "simple_explanation": "beginner-friendly explanation",\n'
        '  "detailed_explanation": "in-depth conceptual Markdown explanation",\n'
        '  "exam_ready_answer": "structured Markdown answer calibrated to marks",\n'
        '  "real_world_examples": ["example 1", "example 2"],\n'
        '  "important_keywords": ["term 1", "term 2"],\n'
        '  "one_minute_summary": "concise rapid-revision summary",\n'
        '  "common_mistakes": ["misconception 1"],\n'
        '  "prerequisites": ["prereq 1"],\n'
        '  "worked_examples": [{"problem": "string", "numbers": [], "operation": "", "expression": "", "steps": ["step 1"], "final_answer": "string"}],\n'
        '  "practice_prompts": ["self-test question 1"],\n'
        '  "source_citations": [{"page_ref": "Page 1", "excerpt": "short verbatim quote"}]\n'
        "}"
    )

    user_prompt = (
        f"Language: {lang_prompt}\n"
        f"Document: {chapter_title}\n"
        f"Topic Code: {topic.get('code') or ''}\n"
        f"Topic / Question: {topic.get('title') or ''}\n"
        f"Topic Category: {topic.get('topicLabel') or topic.get('topic_label') or ''}\n"
        f"Marks: {marks if marks is not None else 'Not specified'}\n"
        f"Page Reference: {topic.get('pageRef') or topic.get('page_ref') or 'Page 1'}\n"
        f"Source Excerpt: {excerpt or '(see document below)'}"
        f"{warnings_clause}"
        f"{math_clause}\n\n"
        f"Source Document Context:\n{_truncate_for_prompt(chapter_content, limit=13000)}"
    )

    last_err: Optional[Exception] = None
    payload: Optional[LearningPackPayload] = None
    for attempt in range(2):
        raw = _chat(
            system_prompt,
            user_prompt,
            model=chosen_model,
            json_mode=True,
            temperature=0.35 if attempt == 0 else 0.1,
            max_tokens=6000,
            reasoning_effort="low",
        )
        try:
            payload = LearningPackPayload.model_validate(extract_json_object(raw))
            break
        except Exception as exc:
            last_err = exc
    if payload is None:
        raise ValueError("AI returned an incomplete learning guide. Please click Generate again.") from last_err
    material = payload.model_dump()
    material["worked_examples"] = _verify_worked_examples(material.get("worked_examples") or [])
    if not material.get("source_citations"):
        material["source_citations"] = [{
            "page_ref": topic.get("pageRef") or topic.get("page_ref") or "Page 1",
            "excerpt": (excerpt or chapter_content[:260]).strip(),
        }]
    if math_verification:
        material["math_verification"] = math_verification
    material["validation_warnings"] = topic_warnings

    return {
        "material": material,
        "language": language,
        "model": chosen_model,
        "prompt_version": PROMPT_VERSION,
    }


# ---------------------------------------------------------------------------
# 3) Flashcard Generator (QA, Definition, Formula, Example)
# ---------------------------------------------------------------------------

def _flatten_flashcard_candidates(node: Any) -> List[Dict[str, Any]]:
    """Recursively unwrap nested flashcard payloads (e.g. {'card_cards': [...]}) from LLM JSON."""
    out: List[Dict[str, Any]] = []
    if isinstance(node, list):
        for elem in node:
            out.extend(_flatten_flashcard_candidates(elem))
        return out
    if not isinstance(node, dict):
        return out

    front = str(node.get("front") or node.get("question") or node.get("prompt") or "").strip()
    back = str(node.get("back") or node.get("answer") or node.get("definition") or "").strip()
    if front and back:
        out.append({
            "card_type": str(node.get("card_type") or node.get("type") or "qa").strip().lower(),
            "front": front,
            "back": back,
            "hint": str(node.get("hint") or "").strip(),
            "page_ref": str(node.get("page_ref") or node.get("pageRef") or "").strip(),
            "source_excerpt": str(node.get("source_excerpt") or node.get("sourceExcerpt") or "").strip(),
        })
        return out

    for key in ("cards", "card_cards", "flashcards", "items", "data"):
        if key in node and isinstance(node[key], (list, dict)):
            out.extend(_flatten_flashcard_candidates(node[key]))
    return out


def generate_flashcards(
    chapter_title: str,
    chapter_content: str,
    topic: Optional[Dict[str, Any]] = None,
    *,
    count: int = 8,
    language: str = "en-IN",
    model: Optional[str] = None,
) -> Dict[str, Any]:
    chosen_model = resolve_chat_model(model)
    safe_count = max(2, min(int(count or 8), 20))
    lang_prompt = _lang_prompt(language)

    scope = (
        f"Focus on this specific topic/question:\n- Code: {topic.get('code', '')}\n"
        f"- Title: {topic.get('title', '')}\n- Page: {topic.get('pageRef', 'Page 1')}\n"
        f"- Excerpt: {topic.get('sourceExcerpt', '')}\n"
        if topic
        else "Cover the most important concepts, definitions, formulas, and examples across the chapter."
    )

    system_prompt = (
        "You are Recall's flashcard designer for spaced-repetition learning (SM-2). "
        "Create concise, atomic flashcards that test active recall (one clear fact/formula/concept per card). "
        "Mix `card_type` across `qa`, `definition`, `formula`, and `example`. "
        "Preserve `page_ref` and short verbatim `source_excerpt`. "
        "Return ONLY a flat JSON object with a `cards` array (never nest arrays or objects inside `cards`):\n"
        '{"cards": [{"card_type": "qa|definition|formula|example", "front": "prompt", '
        '"back": "concise accurate answer", "hint": "optional clue", "page_ref": "Page 1", "source_excerpt": "short quote"}]}'
    )
    user_prompt = (
        f"Language: {lang_prompt}\n"
        f"Number of flashcards: {safe_count}\n"
        f"Document: {chapter_title}\n"
        f"{scope}\n\n"
        f"Source content:\n{_truncate_for_prompt(chapter_content, limit=13000)}"
    )
    last_err: Optional[Exception] = None
    for attempt in range(2):
        raw = _chat(
            system_prompt,
            user_prompt,
            model=chosen_model,
            json_mode=True,
            temperature=0.35 if attempt == 0 else 0.1,
            max_tokens=4500,
            reasoning_effort="low",
        )
        try:
            candidates = _flatten_flashcard_candidates(extract_json_object(raw))
            seen = set()
            valid_cards: List[GeneratedFlashcardItem] = []
            for cand in candidates:
                sig = (cand["front"].lower(), cand["back"].lower())
                if sig in seen:
                    continue
                seen.add(sig)
                try:
                    valid_cards.append(GeneratedFlashcardItem.model_validate(cand))
                except Exception:
                    continue
                if len(valid_cards) >= max(safe_count, 25):
                    break
            if not valid_cards:
                raise ValueError("No valid flashcards returned.")
            return {
                "cards": [c.model_dump() for c in valid_cards[:safe_count]],
                "language": language,
                "model": chosen_model,
                "prompt_version": PROMPT_VERSION,
            }
        except Exception as exc:
            last_err = exc
    raise ValueError("Could not generate clean flashcards right now. Please try again.") from last_err


# ---------------------------------------------------------------------------
# 4) Rich Assessment / Mock Exam Generator (+ Python Numerical Verification)
# ---------------------------------------------------------------------------

def generate_assessment(
    chapter_title: str,
    chapter_content: str,
    *,
    topics: Optional[Sequence[Dict[str, Any]]] = None,
    mode: str = "quiz",
    difficulty: str = "medium",
    num_mcq: int = 4,
    num_short: int = 2,
    num_long: int = 1,
    num_numerical: int = 0,
    total_marks: Optional[int] = None,
    time_limit_min: int = 25,
    language: str = "en-IN",
    model: Optional[str] = None,
) -> Dict[str, Any]:
    chosen_model = resolve_chat_model(model)
    safe_diff = difficulty if difficulty in ("easy", "medium", "hard") else "medium"
    safe_mode = mode if mode in ("quiz", "mock_exam", "weak_topics") else "quiz"
    n_mcq = max(0, min(int(num_mcq), 12))
    n_short = max(0, min(int(num_short), 6))
    n_long = max(0, min(int(num_long), 4))
    n_num = max(0, min(int(num_numerical), 5))
    if n_mcq + n_short + n_long + n_num == 0:
        n_mcq = 4

    lang_prompt = _lang_prompt(language)
    topic_lines = ""
    if topics:
        topic_lines = "Target topics (tag each question's `topic_id` & `topic_label` from this list when relevant):\n" + "\n".join(
            f"- id={t.get('id')} | {t.get('code', '')} {t.get('title', '')} ({t.get('topicLabel', '')})"
            for t in list(topics)[:15]
        )

    system_prompt = (
        "You are Recall's exam simulator and assessment designer. Generate grounded questions matching the exact counts requested. "
        "Question types supported:\n"
        "- `mcq`: 4 options, `answer_index` (0-3), `explanation`, `marks` (1-2)\n"
        "- `short`: concise descriptive prompt, `rubric_points` (array of 2-4 key grading points), `model_answer`, `marks` (3-5)\n"
        "- `long`: essay/structured exam prompt, `rubric_points` (array of 3-5 key grading points), `model_answer`, `marks` (8-10)\n"
        "- `numerical`: calculation problem with `numbers` (array of numeric values if statistical), "
        "`operation` (`mean|median|mode|variance|std_dev|range|sum|expression`), `expression` (optional math expr), "
        "`unit` (optional), `marks` (5). Our Python backend will compute and override `expected_value` & `steps`.\n"
        "Return ONLY valid JSON matching:\n"
        '{"title": "string", "questions": [{"id": "q1", "kind": "mcq|short|long|numerical", "prompt": "string", '
        '"marks": 2, "difficulty": "easy|medium|hard", "topic_id": "optional", "topic_label": "string", '
        '"page_ref": "Page 1", "options": ["A","B","C","D"], "answer_index": 0, "explanation": "string", '
        '"rubric_points": [], "model_answer": "", "numbers": [], "operation": "", "expression": "", "unit": ""}]}'
    )
    user_prompt = (
        f"Language: {lang_prompt}\n"
        f"Mode: {safe_mode}\n"
        f"Difficulty: {safe_diff}\n"
        f"Requested counts: mcq={n_mcq}, short={n_short}, long={n_long}, numerical={n_num}\n"
        f"Document: {chapter_title}\n"
        f"{topic_lines}\n\n"
        f"Source Content:\n{_truncate_for_prompt(chapter_content, limit=13000)}"
    )

    last_err: Optional[Exception] = None
    data: Dict[str, Any] = {}
    raw_qs: List[Any] = []
    for attempt in range(2):
        raw = _chat(
            system_prompt,
            user_prompt,
            model=chosen_model,
            json_mode=True,
            temperature=0.35 if attempt == 0 else 0.1,
            max_tokens=6500,
            reasoning_effort="low",
        )
        try:
            data = extract_json_object(raw)
            cand_qs = data.get("questions") or []
            if isinstance(cand_qs, list) and cand_qs:
                raw_qs = cand_qs
                break
            raise ValueError("Model returned no assessment questions.")
        except Exception as exc:
            last_err = exc
    if not raw_qs:
        raise ValueError("Could not generate assessment questions right now. Please try again.") from last_err

    normalized: List[Dict[str, Any]] = []
    computed_marks = 0
    for idx, q in enumerate(raw_qs, 1):
        if not isinstance(q, dict):
            continue
        kind = str(q.get("kind") or "mcq").strip().lower()
        if kind not in ("mcq", "short", "long", "numerical"):
            kind = "mcq"
        default_marks = 1 if kind == "mcq" else (4 if kind == "short" else (10 if kind == "long" else 5))
        marks = max(1, min(int(q.get("marks") or default_marks), 25))
        item: Dict[str, Any] = {
            "id": str(q.get("id") or f"q{idx}"),
            "kind": kind,
            "prompt": str(q.get("prompt") or q.get("question") or "").strip(),
            "marks": marks,
            "difficulty": str(q.get("difficulty") or safe_diff),
            "topic_id": str(q.get("topic_id") or "") or None,
            "topic_label": str(q.get("topic_label") or "").strip(),
            "page_ref": str(q.get("page_ref") or "Page 1"),
        }
        if not item["prompt"]:
            continue
        if kind == "mcq":
            opts = [str(o).strip() for o in (q.get("options") or [])][:4]
            if len(opts) != 4:
                continue
            item["options"] = opts
            item["answer_index"] = max(0, min(int(q.get("answer_index") or 0), 3))
            item["explanation"] = str(q.get("explanation") or "")
        elif kind in ("short", "long"):
            item["rubric_points"] = [str(r).strip() for r in (q.get("rubric_points") or []) if str(r).strip()][:8]
            item["model_answer"] = str(q.get("model_answer") or "").strip()
        elif kind == "numerical":
            nums = []
            for v in (q.get("numbers") or []):
                try:
                    nums.append(float(v))
                except Exception:
                    pass
            expr = str(q.get("expression") or "").strip()
            op = str(q.get("operation") or "mean").strip().lower()
            try:
                calc = learning_engine.compute_operation(op, numbers=nums or None, expression=expr or None)
                item["numbers"] = nums
                item["operation"] = op
                item["expression"] = expr
                item["unit"] = str(q.get("unit") or "").strip()
                item["expected_value"] = calc["expected_value"]
                item["tolerance"] = round(max(0.05, abs(float(calc["expected_value"])) * 0.01), 4)
                item["steps"] = calc["steps"]
                item["verified_by"] = "python-deterministic"
            except Exception:
                # If LLM failed to provide verifiable inputs, convert gracefully to short-answer rubric question
                item["kind"] = "short"
                item["rubric_points"] = ["Formula stated correctly", "Accurate substitution", "Clear final answer"]
                item["model_answer"] = str(q.get("model_answer") or q.get("explanation") or "")

        computed_marks += int(item["marks"])
        normalized.append(item)

    if not normalized:
        raise ValueError("No valid questions could be parsed from model output.")

    default_title_prefix = (
        "Weak Topics Practice"
        if safe_mode == "weak_topics"
        else ("Mock Exam" if safe_mode == "mock_exam" else "Practice Quiz")
    )
    title = str(data.get("title") or f"{default_title_prefix}: {chapter_title}")[:160]
    return {
        "title": title,
        "mode": safe_mode,
        "difficulty": safe_diff,
        "total_marks": int(total_marks or computed_marks) if not computed_marks else computed_marks,
        "time_limit_min": max(0, min(int(time_limit_min or 0), 240)),
        "language": language,
        "model": chosen_model,
        "prompt_version": PROMPT_VERSION,
        "questions": normalized,
    }


# ---------------------------------------------------------------------------
# 5) Rubric-based Descriptive Answer Evaluation
# ---------------------------------------------------------------------------

def evaluate_descriptive_answer(
    chapter_title: str,
    chapter_content: str,
    question: str,
    model_answer: str,
    rubric_points: Sequence[str],
    student_answer: str,
    max_marks: float,
    *,
    language: str = "en-IN",
    model: Optional[str] = None,
) -> Dict[str, Any]:
    clean_answer = (student_answer or "").strip()
    if not clean_answer:
        return {
            "marks_earned": 0.0,
            "marks_possible": float(max_marks),
            "score_pct": 0.0,
            "verdict": "No answer submitted.",
            "criteria_scores": [],
            "strengths": [],
            "missed_points": list(rubric_points),
            "why_wrong_or_missing": "Answer box was left blank.",
            "improved_answer": model_answer,
        }

    chosen_model = resolve_chat_model(model)
    lang_prompt = _lang_prompt(language)
    rubric_text = "\n".join(f"- {r}" for r in rubric_points) or "- Accuracy, completeness, clarity, examples"

    system_prompt = (
        "You are Recall's fair academic examiner evaluating a student's descriptive answer using a rubric. "
        f"Maximum marks for this question: {max_marks}. "
        "Award credit proportionally for accurate ideas even if phrased differently or written in Hinglish/Indian languages. "
        "Return ONLY valid JSON matching:\n"
        '{"marks_earned": number, "verdict": "one sentence summary", '
        '"criteria_scores": [{"criterion": "string", "met": true, "comment": "string"}], '
        '"strengths": ["..."], "missed_points": ["..."], '
        '"why_wrong_or_missing": "clear explanation of errors or gaps", '
        '"improved_answer": "concise model answer"}'
    )
    user_prompt = (
        f"Feedback language: {lang_prompt}\n"
        f"Chapter: {chapter_title}\n"
        f"Question ({max_marks} marks): {question}\n"
        f"Rubric points:\n{rubric_text}\n\n"
        f"Reference model answer:\n{model_answer}\n\n"
        f"Student's answer:\n{clean_answer}\n\n"
        f"Source excerpt:\n{_truncate_for_prompt(chapter_content, limit=6000)}"
    )
    last_err: Optional[Exception] = None
    parsed: Optional[RubricEvalPayload] = None
    for attempt in range(2):
        raw = _chat(
            system_prompt,
            user_prompt,
            model=chosen_model,
            json_mode=True,
            temperature=0.2 if attempt == 0 else 0.05,
            max_tokens=3000,
            reasoning_effort="low",
        )
        try:
            parsed = RubricEvalPayload.model_validate(extract_json_object(raw))
            break
        except Exception as exc:
            last_err = exc
    if parsed is None:
        raise ValueError("Could not grade descriptive answer right now. Please try submitting again.") from last_err
    clamped = round(max(0.0, min(float(parsed.marks_earned), float(max_marks))), 2)
    pct = round((clamped / max_marks) * 100.0, 1) if max_marks else 0.0
    return {
        **parsed.model_dump(),
        "marks_earned": clamped,
        "marks_possible": float(max_marks),
        "score_pct": pct,
        "model": chosen_model,
    }
