"""Deterministic learning engine for Recall.

Handles SM-2 spaced repetition, safe Python math/statistics verification,
document consistency validation (count mismatches, cumulative frequency checks,
missing subquestions, duplicate questions across papers), heuristic structure
extraction, deterministic grading, topic mastery analytics, and Markdown export.
"""

from __future__ import annotations

import ast
import math
import operator
import re
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
from typing import Any, Dict, List, Optional, Sequence, Tuple


# ---------------------------------------------------------------------------
# SM-2 Spaced Repetition
# ---------------------------------------------------------------------------

SM2_RATING_QUALITY: Dict[str, int] = {
    "again": 1,
    "forgotten": 1,
    "hard": 3,
    "medium": 4,
    "good": 4,
    "easy": 5,
}


def _parse_iso(value: Any) -> Optional[datetime]:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if not value:
        return None
    raw = str(value).strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def compute_sm2_review(
    *,
    rating: str,
    ease_factor: float = 2.5,
    interval_days: int = 0,
    repetitions: int = 0,
    lapses: int = 0,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Compute the next SM-2 scheduling state for a single flashcard review."""
    norm = (rating or "").strip().lower()
    if norm not in SM2_RATING_QUALITY:
        raise ValueError("Rating must be one of: again, hard, medium, easy.")

    ts = now or datetime.now(timezone.utc)
    quality = SM2_RATING_QUALITY[norm]
    prev_ef = max(1.3, float(ease_factor or 2.5))
    prev_iv = max(0, int(interval_days or 0))
    prev_reps = max(0, int(repetitions or 0))
    prev_lapses = max(0, int(lapses or 0))

    if norm in ("again", "forgotten"):
        new_reps = 0
        new_lapses = prev_lapses + 1
        new_iv = 0
        new_ef = max(1.3, round(prev_ef - 0.20, 4))
        due_at = ts + timedelta(minutes=10)
        status = "forgotten"
        label = "10m"
    elif norm == "hard":
        new_reps = prev_reps + 1
        new_lapses = prev_lapses
        if prev_reps == 0:
            new_iv = 1
        else:
            new_iv = max(1, int(round(max(1, prev_iv) * 1.2)))
        new_ef = max(1.3, round(prev_ef - 0.14, 4))
        due_at = ts + timedelta(days=new_iv)
        status = "learning"
        label = f"{new_iv}d"
    elif norm in ("medium", "good"):
        new_reps = prev_reps + 1
        new_lapses = prev_lapses
        if prev_reps == 0:
            new_iv = 1
        elif prev_reps == 1:
            new_iv = 6
        else:
            new_iv = max(2, int(round(max(1, prev_iv) * prev_ef)))
        # SM-2 formula: EF' = EF + (0.1 - (5 - q)*(0.08 + (5 - q)*0.02)); for q=4 => +0.0
        new_ef = max(1.3, round(prev_ef + (0.1 - (5 - quality) * (0.08 + (5 - quality) * 0.02)), 4))
        due_at = ts + timedelta(days=new_iv)
        status = "mastered" if (new_reps >= 2 and new_iv >= 6) else "learning"
        label = f"{new_iv}d"
    else:  # easy
        new_reps = prev_reps + 1
        new_lapses = prev_lapses
        if prev_reps == 0:
            new_iv = 4
        elif prev_reps == 1:
            new_iv = 10
        else:
            new_iv = max(4, int(round(max(1, prev_iv) * prev_ef * 1.3)))
        new_ef = max(1.3, round(prev_ef + 0.15, 4))
        due_at = ts + timedelta(days=new_iv)
        status = "mastered" if new_iv >= 4 else "learning"
        label = f"{new_iv}d"

    canonical_rating = "again" if norm == "forgotten" else ("medium" if norm == "good" else norm)
    return {
        "rating": canonical_rating,
        "quality": quality,
        "prev_ease": round(prev_ef, 4),
        "new_ease": new_ef,
        "prev_interval": prev_iv,
        "new_interval": new_iv,
        "repetitions": new_reps,
        "lapses": new_lapses,
        "due_at": due_at.isoformat(),
        "status": status,
        "interval_label": label,
        "mastery_signal": 100.0 if canonical_rating == "easy" else (82.0 if canonical_rating == "medium" else (55.0 if canonical_rating == "hard" else 15.0)),
    }


def preview_sm2_intervals(card: Dict[str, Any]) -> Dict[str, str]:
    """Return human-readable next interval labels for all 4 SM-2 buttons."""
    out: Dict[str, str] = {}
    for rating in ("again", "hard", "medium", "easy"):
        res = compute_sm2_review(
            rating=rating,
            ease_factor=float(card.get("easeFactor") or card.get("ease_factor") or 2.5),
            interval_days=int(card.get("intervalDays") or card.get("interval_days") or 0),
            repetitions=int(card.get("repetitions") or 0),
            lapses=int(card.get("lapses") or 0),
        )
        out[rating] = res["interval_label"]
    return out


# ---------------------------------------------------------------------------
# Safe Deterministic Math & Statistics Verifier
# ---------------------------------------------------------------------------

_SAFE_BINOPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_SAFE_UNARYOPS = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}
_SAFE_FUNCS = {
    "sqrt": math.sqrt,
    "abs": abs,
    "round": round,
    "log": math.log,
    "log10": math.log10,
    "ln": math.log,
    "floor": math.floor,
    "ceil": math.ceil,
}
_SAFE_CONSTS = {
    "pi": math.pi,
    "e": math.e,
}


def safe_eval_expression(expression: str) -> float:
    """Safely evaluate simple mathematical expressions via AST (no eval)."""
    cleaned = (expression or "").strip().replace("^", "**").replace("×", "*").replace("÷", "/")
    if not cleaned or len(cleaned) > 200:
        raise ValueError("Expression is empty or too long.")
    try:
        tree = ast.parse(cleaned, mode="eval")
    except SyntaxError as exc:
        raise ValueError(f"Invalid math expression: {expression}") from exc

    def _eval(node: ast.AST) -> float:
        if isinstance(node, ast.Expression):
            return _eval(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            return float(node.value)
        if isinstance(node, ast.Name) and node.id.lower() in _SAFE_CONSTS:
            return float(_SAFE_CONSTS[node.id.lower()])
        if isinstance(node, ast.UnaryOp) and type(node.op) in _SAFE_UNARYOPS:
            return float(_SAFE_UNARYOPS[type(node.op)](_eval(node.operand)))
        if isinstance(node, ast.BinOp) and type(node.op) in _SAFE_BINOPS:
            left = _eval(node.left)
            right = _eval(node.right)
            if isinstance(node.op, ast.Pow) and abs(right) > 100:
                raise ValueError("Exponent too large.")
            if isinstance(node.op, (ast.Div, ast.FloorDiv, ast.Mod)) and right == 0:
                raise ValueError("Division by zero.")
            return float(_SAFE_BINOPS[type(node.op)](left, right))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            fn = _SAFE_FUNCS.get(node.func.id.lower())
            if not fn:
                raise ValueError(f"Unsupported function: {node.func.id}")
            args = [_eval(a) for a in node.args]
            return float(fn(*args))
        raise ValueError("Unsupported syntax in mathematical expression.")

    result = _eval(tree)
    if not math.isfinite(result):
        raise ValueError("Result is not finite.")
    return round(result, 6)


def _median_sorted(vals: List[float]) -> float:
    n = len(vals)
    mid = n // 2
    if n % 2 == 1:
        return vals[mid]
    return (vals[mid - 1] + vals[mid]) / 2.0


def compute_statistics(values: Sequence[float | int]) -> Dict[str, Any]:
    """Compute verified descriptive statistics and step-by-step derivations."""
    nums = [float(v) for v in values]
    if not nums:
        raise ValueError("At least one numeric value is required.")
    if any(not math.isfinite(v) for v in nums):
        raise ValueError("Values must be finite numbers.")

    n = len(nums)
    sorted_vals = sorted(nums)
    total = sum(nums)
    mean = total / n
    median = _median_sorted(sorted_vals)

    counts = Counter(nums)
    max_freq = max(counts.values())
    modes = sorted(k for k, c in counts.items() if c == max_freq) if max_freq > 1 else []

    sq_diffs = [(x - mean) ** 2 for x in nums]
    var_pop = sum(sq_diffs) / n
    var_sample = sum(sq_diffs) / (n - 1) if n > 1 else 0.0
    std_pop = math.sqrt(var_pop)
    std_sample = math.sqrt(var_sample)

    lower_half = sorted_vals[: n // 2]
    upper_half = sorted_vals[(n + 1) // 2 :]
    q1 = _median_sorted(lower_half) if lower_half else median
    q3 = _median_sorted(upper_half) if upper_half else median

    steps = [
        f"Count (n) = {n}",
        f"Sum (Σx) = {_fmt_num(total)}",
        f"Mean (x̄) = Σx / n = {_fmt_num(total)} / {n} = {_fmt_num(mean)}",
        f"Sorted data = [{', '.join(_fmt_num(v) for v in sorted_vals)}]",
        f"Median = {_fmt_num(median)}",
        (
            f"Mode = {', '.join(_fmt_num(m) for m in modes)} (frequency = {max_freq})"
            if modes
            else "Mode = No repeated value (no unique mode)"
        ),
        f"Population Variance (σ²) = {_fmt_num(var_pop)}, Std Dev (σ) = {_fmt_num(std_pop)}",
    ]
    if n > 1:
        steps.append(f"Sample Variance (s²) = {_fmt_num(var_sample)}, Std Dev (s) = {_fmt_num(std_sample)}")

    return {
        "count": n,
        "sum": round(total, 6),
        "mean": round(mean, 6),
        "median": round(median, 6),
        "mode": [round(m, 6) for m in modes],
        "mode_frequency": max_freq if modes else 1,
        "min": round(sorted_vals[0], 6),
        "max": round(sorted_vals[-1], 6),
        "range": round(sorted_vals[-1] - sorted_vals[0], 6),
        "q1": round(q1, 6),
        "q3": round(q3, 6),
        "iqr": round(q3 - q1, 6),
        "variance_pop": round(var_pop, 6),
        "std_dev_pop": round(std_pop, 6),
        "variance_sample": round(var_sample, 6),
        "std_dev_sample": round(std_sample, 6),
        "sorted_values": [round(v, 6) for v in sorted_vals],
        "steps": steps,
        "verified_by": "python-deterministic",
    }


def compute_grouped_statistics(
    classes: Sequence[Tuple[float, float]],
    frequencies: Sequence[int | float],
) -> Dict[str, Any]:
    """Verify grouped frequency distribution (mean, median, mode, CF table)."""
    if not classes or len(classes) != len(frequencies):
        raise ValueError("Classes and frequencies must be non-empty and equal length.")
    n = sum(float(f) for f in frequencies)
    if n <= 0:
        raise ValueError("Total frequency must be greater than zero.")

    rows = []
    cf = 0.0
    fx_sum = 0.0
    for (lo, hi), f in zip(classes, frequencies):
        f_val = float(f)
        mid = (float(lo) + float(hi)) / 2.0
        fx = mid * f_val
        cf += f_val
        fx_sum += fx
        rows.append({
            "class": f"{_fmt_num(lo)}–{_fmt_num(hi)}",
            "lower": float(lo),
            "upper": float(hi),
            "midpoint": round(mid, 6),
            "frequency": round(f_val, 6),
            "fx": round(fx, 6),
            "cumulative_frequency": round(cf, 6),
        })

    mean = fx_sum / n
    half_n = n / 2.0
    median_idx = next((i for i, r in enumerate(rows) if r["cumulative_frequency"] >= half_n), 0)
    med_row = rows[median_idx]
    prev_cf = rows[median_idx - 1]["cumulative_frequency"] if median_idx > 0 else 0.0
    width = med_row["upper"] - med_row["lower"]
    grouped_median = (
        med_row["lower"] + ((half_n - prev_cf) / med_row["frequency"]) * width
        if med_row["frequency"] > 0
        else med_row["midpoint"]
    )

    modal_idx = max(range(len(rows)), key=lambda i: rows[i]["frequency"])
    mod_row = rows[modal_idx]
    f1 = mod_row["frequency"]
    f0 = rows[modal_idx - 1]["frequency"] if modal_idx > 0 else 0.0
    f2 = rows[modal_idx + 1]["frequency"] if modal_idx + 1 < len(rows) else 0.0
    denom = (2 * f1 - f0 - f2)
    mod_width = mod_row["upper"] - mod_row["lower"]
    grouped_mode = (
        mod_row["lower"] + ((f1 - f0) / denom) * mod_width
        if denom != 0
        else mod_row["midpoint"]
    )

    return {
        "total_frequency": round(n, 6),
        "sum_fx": round(fx_sum, 6),
        "mean": round(mean, 6),
        "median": round(grouped_median, 6),
        "mode": round(grouped_mode, 6),
        "median_class": med_row["class"],
        "modal_class": mod_row["class"],
        "table": rows,
        "steps": [
            f"Total N = Σf = {_fmt_num(n)}",
            f"Grouped Mean = Σ(f·x) / N = {_fmt_num(fx_sum)} / {_fmt_num(n)} = {_fmt_num(mean)}",
            f"Median class ({med_row['class']}) at N/2 = {_fmt_num(half_n)} → Median = {_fmt_num(grouped_median)}",
            f"Modal class ({mod_row['class']}) with max f = {_fmt_num(f1)} → Mode = {_fmt_num(grouped_mode)}",
        ],
        "verified_by": "python-deterministic",
    }


def _fmt_num(val: float) -> str:
    if abs(val - round(val)) < 1e-9:
        return str(int(round(val)))
    return f"{val:.4f}".rstrip("0").rstrip(".")


def verify_numerical_claim(
    expected_value: float,
    claimed_value: float,
    tolerance: float = 0.05,
) -> Dict[str, Any]:
    diff = abs(float(expected_value) - float(claimed_value))
    ok = diff <= max(0.0, float(tolerance))
    return {
        "verified": ok,
        "expected": round(float(expected_value), 6),
        "claimed": round(float(claimed_value), 6),
        "difference": round(diff, 6),
        "tolerance": float(tolerance),
    }


def compute_operation(
    operation: str,
    numbers: Optional[Sequence[float | int]] = None,
    expression: Optional[str] = None,
) -> Dict[str, Any]:
    """Compute a verified value for an assessment numerical problem."""
    op = (operation or "").strip().lower()
    if op == "expression" or (expression and not numbers):
        val = safe_eval_expression(expression or "")
        return {
            "expected_value": val,
            "steps": [f"Evaluate: {expression} = {_fmt_num(val)}"],
            "verified_by": "python-deterministic",
        }
    if not numbers:
        raise ValueError("numbers or expression is required for deterministic verification.")
    stats = compute_statistics(numbers)
    mapping = {
        "mean": stats["mean"],
        "arithmetic_mean": stats["mean"],
        "average": stats["mean"],
        "median": stats["median"],
        "mode": stats["mode"][0] if stats["mode"] else stats["median"],
        "sum": stats["sum"],
        "count": float(stats["count"]),
        "min": stats["min"],
        "max": stats["max"],
        "range": stats["range"],
        "variance": stats["variance_pop"],
        "variance_pop": stats["variance_pop"],
        "variance_sample": stats["variance_sample"],
        "std_dev": stats["std_dev_pop"],
        "std_dev_pop": stats["std_dev_pop"],
        "std_dev_sample": stats["std_dev_sample"],
        "iqr": stats["iqr"],
        "q1": stats["q1"],
        "q3": stats["q3"],
    }
    if op not in mapping:
        op = "mean"
    return {
        "operation": op,
        "expected_value": round(float(mapping[op]), 4),
        "stats": stats,
        "steps": stats["steps"],
        "verified_by": "python-deterministic",
    }


# ---------------------------------------------------------------------------
# Document Validation & Inconsistency Detection
# ---------------------------------------------------------------------------

_PAGE_HEADING_RE = re.compile(r"^#{1,3}\s*Page\s+(\d+)\b.*$", re.IGNORECASE | re.MULTILINE)
_OBSERVATION_CLAIM_RE = re.compile(
    r"\b(\d{1,4})\s+(patients|students|observations|values|samples|respondents|items|scores|workers|entries|numbers|participants|subjects|people|readings)\b",
    re.IGNORECASE,
)
_NUMBER_LIST_RE = re.compile(r"(?:(?:-?\d+(?:\.\d+)?)\s*[,;]\s*){4,}(?:-?\d+(?:\.\d+)?)")
_QUESTION_LINE_RE = re.compile(
    r"^\s*(?:#{1,4}\s*)?(?:Q(?:uestion)?\s*\.?\s*)?(\d{1,2})\s*(?:[\.\)]\s*)?(?:\(([a-z])\)|\b([a-z])[\.\)])?\s+(.+)$",
    re.IGNORECASE,
)
_MARKS_RE = re.compile(r"[\[\(]?\b(\d{1,3})\s*(?:marks?|mks?|pts?|points?)\b[\]\)]?", re.IGNORECASE)
_TABLE_SEP_RE = re.compile(r"^\|?[\s:-]+(?:\|[\s:-]+)+\|?$")
_FORMULA_RE = re.compile(r"(?:Σ|\\sum|√|σ|x̄|mean\s*=|median\s*=|mode\s*=|\$\$[^$]+\$\$|\$[^$]{2,}\$|[A-Za-z]\s*=\s*[^=\n]{3,40}[+\-*/÷×][^=\n]{1,40})", re.IGNORECASE)


def _split_pages(content: str) -> List[Tuple[str, str]]:
    """Return list of (page_ref, text) segments preserving ## Page N markers."""
    text = (content or "").replace("\r\n", "\n")
    matches = list(_PAGE_HEADING_RE.finditer(text))
    if not matches:
        return [("Page 1", text)]
    pages: List[Tuple[str, str]] = []
    if matches[0].start() > 0:
        preamble = text[: matches[0].start()].strip()
        if preamble:
            pages.append(("Page 1", preamble))
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        body = text[m.end() : end].strip()
        pages.append((f"Page {m.group(1)}", body))
    return pages


def _extract_numeric_runs(text: str) -> List[List[float]]:
    runs: List[List[float]] = []
    for m in _NUMBER_LIST_RE.finditer(text or ""):
        raw = m.group(0)
        vals: List[float] = []
        for token in re.split(r"[,;]+", raw):
            t = token.strip()
            if not t:
                continue
            try:
                vals.append(float(t))
            except ValueError:
                pass
        if len(vals) >= 5:
            runs.append(vals)
    return runs


def verify_frequency_table_rows(headers: List[str], rows: List[List[str]]) -> List[Dict[str, Any]]:
    """Check Markdown frequency / cumulative frequency table arithmetic."""
    warnings: List[Dict[str, Any]] = []
    low_headers = [h.strip().lower() for h in headers]
    f_idx = next((i for i, h in enumerate(low_headers) if h in ("f", "freq", "frequency") or "frequency" in h and "cum" not in h), None)
    cf_idx = next((i for i, h in enumerate(low_headers) if "cum" in h or h in ("cf", "c.f.", "c.f")), None)
    if f_idx is None or cf_idx is None:
        return warnings

    running = 0.0
    for r_i, row in enumerate(rows):
        if max(f_idx, cf_idx) >= len(row):
            continue
        f_txt = re.sub(r"[^0-9.\-]", "", row[f_idx])
        cf_txt = re.sub(r"[^0-9.\-]", "", row[cf_idx])
        if not f_txt or not cf_txt:
            continue
        try:
            f_val = float(f_txt)
            cf_val = float(cf_txt)
        except ValueError:
            continue
        if "total" in " ".join(row).lower():
            continue
        running += f_val
        if abs(running - cf_val) > 1e-6:
            warnings.append({
                "kind": "cumulative_frequency_mismatch",
                "severity": "error",
                "message": (
                    f"Cumulative frequency mismatch at table row {r_i + 1}: "
                    f"expected {_fmt_num(running)} (running sum), found {_fmt_num(cf_val)}."
                ),
            })
    return warnings


def validate_document_text(content: str, title: str = "") -> Dict[str, Any]:
    """Detect data inconsistencies, tables, formulas, and numeric datasets."""
    warnings: List[Dict[str, Any]] = []
    datasets: List[Dict[str, Any]] = []
    tables_count = 0
    formulas_count = len(_FORMULA_RE.findall(content or ""))

    for page_ref, body in _split_pages(content):
        # 1) Check count claims vs comma/semicolon-separated numeric observations.
        lines = body.split("\n")
        for m in _OBSERVATION_CLAIM_RE.finditer(body):
            claimed_n = int(m.group(1))
            noun = m.group(2)
            if claimed_n < 5:
                continue
            window_start = max(0, m.start() - 40)
            window_end = min(len(body), m.end() + 650)
            window = body[window_start:window_end]
            runs = _extract_numeric_runs(window)
            for run in runs:
                actual_n = len(run)
                if actual_n != claimed_n and abs(actual_n - claimed_n) <= max(5, int(claimed_n * 0.25)):
                    excerpt = window[:260].replace("\n", " ").strip()
                    warnings.append({
                        "kind": "count_mismatch",
                        "severity": "error",
                        "page_ref": page_ref,
                        "expected": claimed_n,
                        "actual": actual_n,
                        "excerpt": excerpt,
                        "message": (
                            f"Data inconsistency on {page_ref}: text states {claimed_n} {noun}, "
                            f"but {actual_n} numeric values were found. Verify the source paper "
                            "before computing the final answer — Recall will not invent missing values."
                        ),
                    })
                    break

        # 2) Collect datasets for quick deterministic verification in UI
        for run in _extract_numeric_runs(body):
            datasets.append({
                "page_ref": page_ref,
                "count": len(run),
                "values": run[:120],
                "preview": ", ".join(_fmt_num(v) for v in run[:10]) + ("…" if len(run) > 10 else ""),
            })

        # 3) Check Markdown tables & cumulative frequency consistency
        i = 0
        while i < len(lines):
            trimmed = lines[i].strip()
            if trimmed.startswith("|") and i + 1 < len(lines) and _TABLE_SEP_RE.match(lines[i + 1].strip()):
                tables_count += 1
                headers = [c.strip() for c in trimmed.strip("|").split("|")]
                body_rows: List[List[str]] = []
                i += 2
                while i < len(lines) and lines[i].strip().startswith("|"):
                    body_rows.append([c.strip() for c in lines[i].strip().strip("|").split("|")])
                    i += 1
                for tw in verify_frequency_table_rows(headers, body_rows):
                    tw["page_ref"] = page_ref
                    warnings.append(tw)
                continue
            i += 1

    # Deduplicate identical warning messages
    deduped: List[Dict[str, Any]] = []
    seen_msgs = set()
    for w in warnings:
        key = (w.get("kind"), w.get("page_ref"), w.get("expected"), w.get("actual"), w.get("message"))
        if key in seen_msgs:
            continue
        seen_msgs.add(key)
        deduped.append(w)

    return {
        "warnings": deduped,
        "datasets": datasets[:8],
        "tables_count": tables_count,
        "formulas_count": formulas_count,
    }


def validate_extracted_structure(topics: Sequence[Dict[str, Any]], content: str = "") -> List[Dict[str, Any]]:
    """Validate extracted question numbers, subquestions, and marks."""
    warnings: List[Dict[str, Any]] = []
    sub_by_q: Dict[int, List[str]] = defaultdict(list)
    q_nums = set()

    for t in topics:
        code = str(t.get("code") or "").strip()
        m = re.match(r"^Q?(\d{1,2})\s*(?:\(([a-z])\)|([a-z]))?", code, re.IGNORECASE)
        if m:
            q_num = int(m.group(1))
            q_nums.add(q_num)
            sub = (m.group(2) or m.group(3) or "").lower()
            if sub:
                sub_by_q[q_num].append(sub)

    for q_num, subs in sorted(sub_by_q.items()):
        uniq = sorted(set(subs))
        if uniq and ord(uniq[-1]) > ord("a"):
            expected_ords = list(range(ord("a"), ord(uniq[-1]) + 1))
            missing = [chr(o) for o in expected_ords if chr(o) not in uniq]
            if missing:
                warnings.append({
                    "kind": "missing_subquestion",
                    "severity": "warning",
                    "message": (
                        f"Question Q{q_num} has subquestions ({', '.join(uniq)}) — "
                        f"missing ({', '.join(missing)}). Verify extraction against the original paper."
                    ),
                })

    if len(q_nums) >= 2:
        sorted_q = sorted(q_nums)
        missing_q = [q for q in range(sorted_q[0], sorted_q[-1] + 1) if q not in q_nums]
        if missing_q and len(missing_q) <= 3:
            warnings.append({
                "kind": "missing_question",
                "severity": "warning",
                "message": (
                    f"Possible missing question number(s): {', '.join(f'Q{q}' for q in missing_q)}. "
                    "Review and add manually if present in the source."
                ),
            })

    if content:
        doc_val = validate_document_text(content)
        for dw in doc_val["warnings"]:
            warnings.append(dw)

    return warnings


# ---------------------------------------------------------------------------
# Duplicate Question Detection Across Uploaded Papers
# ---------------------------------------------------------------------------

_STOPWORDS = {
    "the", "a", "an", "of", "and", "or", "in", "to", "for", "with", "on", "by",
    "what", "is", "are", "explain", "define", "discuss", "write", "note", "short",
    "briefly", "describe", "following", "any", "two", "between", "its", "your",
}


def _norm_question_tokens(text: str) -> Tuple[str, set[str]]:
    clean = re.sub(r"[^a-z0-9\s]", " ", (text or "").lower())
    clean = re.sub(r"\s+", " ", clean).strip()
    tokens = {w for w in clean.split() if len(w) > 2 and w not in _STOPWORDS}
    return clean, tokens


def detect_duplicate_questions(
    items: Sequence[Dict[str, Any]],
    *,
    threshold: float = 0.72,
) -> List[Dict[str, Any]]:
    """Find duplicate or near-duplicate questions across distinct chapters."""
    prepared = []
    for item in items:
        title = str(item.get("title") or "").strip()
        if len(title) < 12:
            continue
        clean, tokens = _norm_question_tokens(title)
        if len(tokens) < 2:
            continue
        prepared.append((item, clean, tokens))

    duplicates: List[Dict[str, Any]] = []
    seen_pairs = set()
    for i in range(len(prepared)):
        a, clean_a, tok_a = prepared[i]
        for j in range(i + 1, len(prepared)):
            b, clean_b, tok_b = prepared[j]
            if a.get("chapterId") == b.get("chapterId"):
                continue
            inter = len(tok_a & tok_b)
            union = len(tok_a | tok_b)
            jaccard = inter / union if union else 0.0
            seq = SequenceMatcher(None, clean_a, clean_b).ratio()
            score = max(jaccard, 0.55 * jaccard + 0.45 * seq)
            if score >= threshold:
                pair_key = tuple(sorted([str(a.get("id")), str(b.get("id"))]))
                if pair_key in seen_pairs:
                    continue
                seen_pairs.add(pair_key)
                duplicates.append({
                    "similarity": round(score, 2),
                    "first": {
                        "topicId": a.get("id"),
                        "chapterId": a.get("chapterId"),
                        "chapterTitle": a.get("chapterTitle", ""),
                        "code": a.get("code", ""),
                        "title": a.get("title", ""),
                        "marks": a.get("marks"),
                    },
                    "second": {
                        "topicId": b.get("id"),
                        "chapterId": b.get("chapterId"),
                        "chapterTitle": b.get("chapterTitle", ""),
                        "code": b.get("code", ""),
                        "title": b.get("title", ""),
                        "marks": b.get("marks"),
                    },
                })
    duplicates.sort(key=lambda d: d["similarity"], reverse=True)
    return duplicates[:20]


# ---------------------------------------------------------------------------
# Fast Deterministic Structure Extractor (Offline / No-AI Seed)
# ---------------------------------------------------------------------------

def extract_structure_heuristic(title: str, content: str) -> Dict[str, Any]:
    """Extract topics, questions, marks, and page refs without an LLM call."""
    topics: List[Dict[str, Any]] = []
    pages = _split_pages(content)

    for page_ref, body in pages:
        lines = body.split("\n")
        for idx, raw_line in enumerate(lines):
            line = raw_line.strip()
            if not line:
                continue
            # Exam question lines like "Q1(a) What are the types of research? [10 marks]"
            qm = _QUESTION_LINE_RE.match(line)
            if qm and (
                re.match(r"^(?:#{1,4}\s*)?Q", line, re.IGNORECASE)
                or re.search(r"\b(explain|define|what|calculate|find|discuss|compare|state|compute|write|describe|differentiate|evaluate)\b", qm.group(4), re.IGNORECASE)
            ):
                q_num = qm.group(1)
                sub = (qm.group(2) or qm.group(3) or "").lower()
                q_text = qm.group(4).strip()
                marks = None
                mm = _MARKS_RE.search(q_text)
                if mm:
                    marks = int(mm.group(1))
                    q_text = _MARKS_RE.sub("", q_text).strip(" -:–—")
                code = f"Q{q_num}({sub})" if sub else f"Q{q_num}"
                excerpt_lines = [line]
                for nxt in lines[idx + 1 : idx + 5]:
                    nt = nxt.strip()
                    if not nt or _QUESTION_LINE_RE.match(nt) or nt.startswith("#"):
                        break
                    excerpt_lines.append(nt)
                excerpt = " ".join(excerpt_lines)[:400]
                topic_label = _guess_topic_label(q_text)
                topics.append({
                    "code": code,
                    "title": q_text[:240],
                    "topic_label": topic_label,
                    "kind": "subquestion" if sub else "question",
                    "marks": marks,
                    "page_ref": page_ref,
                    "source_excerpt": excerpt,
                })
                continue

            # Markdown H2/H3 section headings as study topics
            hm = re.match(r"^(#{2,3})\s+(.+)$", line)
            if hm:
                htitle = hm.group(2).strip()
                if re.match(r"^page\s+\d+", htitle, re.IGNORECASE) or htitle.lower() in ("notes", "extraction details"):
                    continue
                excerpt_lines = []
                for nxt in lines[idx + 1 : idx + 6]:
                    nt = nxt.strip()
                    if nt.startswith("#"):
                        break
                    if nt:
                        excerpt_lines.append(nt)
                topics.append({
                    "code": f"§{len(topics) + 1}",
                    "title": htitle[:200],
                    "topic_label": htitle[:80],
                    "kind": "topic",
                    "marks": None,
                    "page_ref": page_ref,
                    "source_excerpt": " ".join(excerpt_lines)[:400],
                })

    if not topics:
        excerpt = re.sub(r"\s+", " ", (content or "").strip())[:400]
        topics.append({
            "code": "T1",
            "title": (title or "Core Concepts").strip()[:200],
            "topic_label": (title or "General").strip()[:80],
            "kind": "topic",
            "marks": None,
            "page_ref": pages[0][0] if pages else "Page 1",
            "source_excerpt": excerpt,
        })

    doc_val = validate_document_text(content, title)
    struct_warnings = validate_extracted_structure(topics, content)
    # Attach page-level warnings onto relevant topics where possible
    for t in topics:
        t_warnings = [w for w in struct_warnings if w.get("page_ref") and w.get("page_ref") == t.get("page_ref")]
        if t.get("source_excerpt") and re.search(r"\d+\s*(?:patients|students|observations|values)", t["source_excerpt"], re.IGNORECASE):
            for dw in doc_val["warnings"]:
                if dw not in t_warnings:
                    t_warnings.append(dw)
        t["warnings"] = t_warnings

    return {
        "topics": topics[:40],
        "warnings": struct_warnings,
        "datasets": doc_val["datasets"],
        "tables_count": doc_val["tables_count"],
        "formulas_count": doc_val["formulas_count"],
        "engine": "heuristic",
    }


def _guess_topic_label(text: str) -> str:
    clean = re.sub(r"[^a-zA-Z0-9\s-]", " ", text or "")
    words = [w for w in clean.split() if len(w) > 2 and w.lower() not in _STOPWORDS]
    return " ".join(w.capitalize() for w in words[:3]) or "Core Topic"


# ---------------------------------------------------------------------------
# Deterministic Objective & Numerical Grading
# ---------------------------------------------------------------------------

def grade_mcq_answer(question: Dict[str, Any], student_choice: Any) -> Dict[str, Any]:
    marks = max(1, int(question.get("marks") or 1))
    correct_idx = int(question.get("answer_index", 0))
    picked = None if student_choice in (None, "") else int(student_choice)
    is_correct = picked == correct_idx
    return {
        "kind": "mcq",
        "is_correct": is_correct,
        "marks_earned": float(marks if is_correct else 0),
        "marks_possible": float(marks),
        "score_pct": 100.0 if is_correct else 0.0,
        "expected": question.get("options", [])[correct_idx] if 0 <= correct_idx < len(question.get("options", [])) else str(correct_idx),
        "explanation": question.get("explanation", ""),
    }


def grade_numerical_answer(question: Dict[str, Any], student_answer: Any) -> Dict[str, Any]:
    marks = max(1, int(question.get("marks") or 5))
    expected = float(question.get("expected_value") or 0.0)
    tol = float(question.get("tolerance") if question.get("tolerance") is not None else max(0.05, abs(expected) * 0.01))
    raw = str(student_answer or "").strip()
    num_match = re.search(r"-?\d+(?:\.\d+)?", raw.replace(",", ""))
    if not num_match:
        return {
            "kind": "numerical",
            "is_correct": False,
            "marks_earned": 0.0,
            "marks_possible": float(marks),
            "score_pct": 0.0,
            "expected": round(expected, 4),
            "submitted": None,
            "explanation": f"No numeric answer submitted. Expected {_fmt_num(expected)}" + (f" {question.get('unit')}" if question.get("unit") else "") + ".",
        }
    submitted = float(num_match.group(0))
    diff = abs(submitted - expected)
    is_correct = diff <= tol
    partial = (not is_correct) and (diff <= tol * 3)
    earned = float(marks) if is_correct else (round(marks * 0.5, 2) if partial else 0.0)
    pct = (earned / marks) * 100.0 if marks else 0.0
    unit = f" {question.get('unit')}" if question.get("unit") else ""
    return {
        "kind": "numerical",
        "is_correct": is_correct,
        "marks_earned": earned,
        "marks_possible": float(marks),
        "score_pct": round(pct, 1),
        "expected": round(expected, 4),
        "submitted": submitted,
        "tolerance": round(tol, 4),
        "verified_by": "python-deterministic",
        "explanation": (
            f"Exact match (Python verified: {_fmt_num(expected)}{unit})."
            if is_correct
            else f"Expected {_fmt_num(expected)}{unit} (±{_fmt_num(tol)}), got {_fmt_num(submitted)}{unit}."
        ),
    }


# ---------------------------------------------------------------------------
# Mastery & Analytics
# ---------------------------------------------------------------------------

def compute_topic_mastery(events: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """Compute real mastery score (0..100) and status from learning evidence."""
    if not events:
        return {
            "mastery_score": 0.0,
            "mastery_status": "not_started",
            "quiz_pct": None,
            "flashcard_pct": None,
            "recall_pct": None,
            "evidence_count": 0,
        }

    buckets: Dict[str, List[float]] = {"quiz": [], "flashcard": [], "recall": []}
    for ev in events:
        etype = str(ev.get("eventType") or ev.get("event_type") or "").lower()
        score = max(0.0, min(100.0, float(ev.get("scorePct") if ev.get("scorePct") is not None else ev.get("score_pct") or 0.0)))
        if etype in ("mcq", "numerical", "quiz", "assessment"):
            buckets["quiz"].append(score)
        elif etype in ("flashcard", "sm2"):
            buckets["flashcard"].append(score)
        else:
            buckets["recall"].append(score)

    def _weighted_avg(vals: List[float]) -> Optional[float]:
        if not vals:
            return None
        # Recency bias: newer items carry slightly higher weight.
        weights = [1.0 + 0.15 * i for i in range(len(vals))]
        return sum(v * w for v, w in zip(vals, weights)) / sum(weights)

    q_avg = _weighted_avg(buckets["quiz"])
    f_avg = _weighted_avg(buckets["flashcard"])
    r_avg = _weighted_avg(buckets["recall"])

    weighted_parts = []
    if q_avg is not None:
        weighted_parts.append((q_avg, 0.40))
    if f_avg is not None:
        weighted_parts.append((f_avg, 0.35))
    if r_avg is not None:
        weighted_parts.append((r_avg, 0.25))

    total_w = sum(w for _, w in weighted_parts)
    mastery_score = sum(v * w for v, w in weighted_parts) / total_w if total_w else 0.0
    evidence_count = len(events)

    if mastery_score < 55.0:
        status = "weak"
    elif mastery_score >= 80.0 and evidence_count >= 2:
        status = "mastered"
    else:
        status = "learning"

    return {
        "mastery_score": round(mastery_score, 1),
        "mastery_status": status,
        "quiz_pct": round(q_avg, 1) if q_avg is not None else None,
        "flashcard_pct": round(f_avg, 1) if f_avg is not None else None,
        "recall_pct": round(r_avg, 1) if r_avg is not None else None,
        "evidence_count": evidence_count,
    }


def build_dashboard_summary(
    *,
    chapters: Sequence[Dict[str, Any]],
    topics: Sequence[Dict[str, Any]],
    flashcards: Sequence[Dict[str, Any]],
    assessments: Sequence[Dict[str, Any]],
    legacy_quizzes: Sequence[Dict[str, Any]] = (),
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Aggregate workspace learning progress, weak topics, due cards, and schedule."""
    ts = now or datetime.now(timezone.utc)
    today_end = ts.replace(hour=23, minute=59, second=59, microsecond=999999)

    topics_by_ch: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for t in topics:
        topics_by_ch[t.get("chapterId") or ""].append(t)

    cards_by_ch: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    due_now = 0
    mastered_cards = 0
    forgotten_cards = 0
    schedule_buckets: Dict[str, int] = defaultdict(int)
    for c in flashcards:
        cards_by_ch[c.get("chapterId") or ""].append(c)
        due_dt = _parse_iso(c.get("dueAt") or c.get("due_at"))
        status = c.get("status") or "new"
        if status == "mastered":
            mastered_cards += 1
        elif status == "forgotten":
            forgotten_cards += 1
        if due_dt is None or due_dt <= ts:
            due_now += 1
            schedule_buckets["Today"] += 1
        elif due_dt <= today_end:
            due_now += 1
            schedule_buckets["Today"] += 1
        else:
            delta_days = max(1, (due_dt.date() - ts.date()).days)
            if delta_days == 1:
                schedule_buckets["Tomorrow"] += 1
            elif delta_days <= 3:
                schedule_buckets["In 2–3 days"] += 1
            elif delta_days <= 7:
                schedule_buckets["In 4–7 days"] += 1
            else:
                schedule_buckets["Later"] += 1

    # Quiz accuracy across assessments and legacy quizzes
    acc_values: List[float] = []
    for a in assessments:
        pct = a.get("lastPercent")
        if pct is not None:
            acc_values.append(float(pct))
    for q in legacy_quizzes:
        ls = str(q.get("lastScore") or "")
        m = re.match(r"^\s*(\d+)\s*/\s*(\d+)\s*$", ls)
        if m and int(m.group(2)) > 0:
            acc_values.append((int(m.group(1)) / int(m.group(2))) * 100.0)
    quiz_accuracy = round(sum(acc_values) / len(acc_values), 1) if acc_values else None

    ch_progress: List[Dict[str, Any]] = []
    for ch in chapters:
        cid = ch["id"]
        ctopics = topics_by_ch.get(cid, [])
        ccards = cards_by_ch.get(cid, [])
        ch_due = sum(1 for c in ccards if (_parse_iso(c.get("dueAt")) or ts) <= ts)
        if ctopics:
            progress_pct = round(sum(float(t.get("masteryScore") or 0.0) for t in ctopics) / len(ctopics), 1)
            mastered_cnt = sum(1 for t in ctopics if t.get("masteryStatus") == "mastered")
            weak_cnt = sum(1 for t in ctopics if t.get("masteryStatus") == "weak")
        else:
            progress_pct = 0.0
            mastered_cnt = 0
            weak_cnt = 0
        ch_progress.append({
            "chapterId": cid,
            "title": ch.get("title", "Untitled"),
            "sectionTitle": ch.get("sectionTitle", "General"),
            "collectionId": ch.get("collectionId"),
            "collectionTitle": ch.get("collectionTitle", ch.get("sectionTitle", "My Library")),
            "sourceType": ch.get("sourceType", "manual"),
            "attachmentCount": int(ch.get("attachmentCount") or 0),
            "sourcePages": ch.get("sourcePages", ""),
            "topicCount": len(ctopics),
            "masteredTopics": mastered_cnt,
            "weakTopics": weak_cnt,
            "cardCount": len(ccards),
            "dueCards": ch_due,
            "progressPct": progress_pct,
            "topics": [
                {
                    "id": t["id"],
                    "code": t.get("code", ""),
                    "title": t.get("title", ""),
                    "topicLabel": t.get("topicLabel", ""),
                    "marks": t.get("marks"),
                    "masteryScore": float(t.get("masteryScore") or 0.0),
                    "masteryStatus": t.get("masteryStatus", "not_started"),
                    "pageRef": t.get("pageRef", ""),
                }
                for t in ctopics[:12]
            ],
        })

    if topics:
        overall_progress = round(sum(float(t.get("masteryScore") or 0.0) for t in topics) / len(topics), 1)
    elif ch_progress:
        overall_progress = 0.0
    else:
        overall_progress = 0.0

    weak_topics = sorted(
        [
            {
                "id": t["id"],
                "chapterId": t.get("chapterId", ""),
                "chapterTitle": next((c.get("title", "") for c in chapters if c["id"] == t.get("chapterId")), ""),
                "code": t.get("code", ""),
                "title": t.get("title", ""),
                "topicLabel": t.get("topicLabel", ""),
                "marks": t.get("marks"),
                "masteryScore": float(t.get("masteryScore") or 0.0),
                "masteryStatus": t.get("masteryStatus", "weak"),
            }
            for t in topics
            if t.get("masteryStatus") == "weak"
        ],
        key=lambda x: x["masteryScore"],
    )

    duplicates = detect_duplicate_questions(
        [
            {
                **t,
                "chapterTitle": next((c.get("title", "") for c in chapters if c["id"] == t.get("chapterId")), ""),
            }
            for t in topics
            if t.get("kind") in ("question", "subquestion")
        ]
    )

    ordered_schedule = [
        {"label": lbl, "count": schedule_buckets.get(lbl, 0)}
        for lbl in ("Today", "Tomorrow", "In 2–3 days", "In 4–7 days", "Later")
        if schedule_buckets.get(lbl, 0) > 0
    ]

    return {
        "overallProgressPct": overall_progress,
        "chapterCount": len(chapters),
        "topicCount": len(topics),
        "masteredTopicCount": sum(1 for t in topics if t.get("masteryStatus") == "mastered"),
        "learningTopicCount": sum(1 for t in topics if t.get("masteryStatus") == "learning"),
        "weakTopicCount": len(weak_topics),
        "totalCards": len(flashcards),
        "dueCardsCount": due_now,
        "masteredCardsCount": mastered_cards,
        "forgottenCardsCount": forgotten_cards,
        "quizAccuracyPct": quiz_accuracy,
        "assessmentCount": len(assessments),
        "chapters": ch_progress,
        "weakTopics": weak_topics,
        "revisionSchedule": ordered_schedule,
        "duplicateQuestions": duplicates,
        "recentAssessments": list(assessments[:6]),
    }


# ---------------------------------------------------------------------------
# Markdown Study Pack Export
# ---------------------------------------------------------------------------

def export_study_pack_markdown(
    chapter: Dict[str, Any],
    topics: Sequence[Dict[str, Any]],
    materials_by_topic: Dict[str, Dict[str, Any]],
    flashcards: Sequence[Dict[str, Any]],
    warnings: Sequence[Dict[str, Any]] = (),
) -> str:
    """Export structured learning material, flashcards, citations, and warnings as Markdown."""
    lines = [
        f"# Study Pack — {chapter.get('title', 'Untitled')}",
        "",
        f"> Source: `{chapter.get('sourcePages', 'Markdown')}` · Generated separately from source content.",
        "",
    ]
    if warnings:
        lines.append("## Document Validation Warnings")
        lines.append("")
        for w in warnings:
            lines.append(f"- **[{w.get('severity', 'warning').upper()}]** {w.get('message', '')}")
        lines.append("")

    lines.append("## Topics & Learning Material")
    lines.append("")
    for t in topics:
        code = f"{t.get('code')} · " if t.get("code") else ""
        marks = f" ({t.get('marks')} marks)" if t.get("marks") else ""
        lines.append(f"### {code}{t.get('title', 'Topic')}{marks}")
        meta = []
        if t.get("pageRef"):
            meta.append(f"Source: {t['pageRef']}")
        meta.append(f"Mastery: {t.get('masteryStatus', 'not_started')} ({t.get('masteryScore', 0)}%)")
        lines.append("*" + " · ".join(meta) + "*")
        lines.append("")

        mat = materials_by_topic.get(t["id"], {}).get("material") or {}
        if mat:
            if mat.get("simple_explanation"):
                lines.extend(["**Simple Explanation**", "", mat["simple_explanation"], ""])
            if mat.get("exam_ready_answer"):
                lines.extend(["**Exam-Ready Answer**", "", mat["exam_ready_answer"], ""])
            if mat.get("one_minute_summary"):
                lines.extend(["**One-Minute Revision Summary**", "", mat["one_minute_summary"], ""])
            if mat.get("important_keywords"):
                lines.append("**Keywords:** " + ", ".join(f"`{k}`" for k in mat["important_keywords"]))
                lines.append("")
            if mat.get("common_mistakes"):
                lines.append("**Common Mistakes**")
                for cm in mat["common_mistakes"]:
                    lines.append(f"- {cm}")
                lines.append("")
            if mat.get("math_verification"):
                mv = mat["math_verification"]
                lines.append("**Verified Calculation (Python)**")
                for st in mv.get("steps") or []:
                    lines.append(f"- {st}")
                lines.append("")

    if flashcards:
        lines.extend(["## Flashcards", ""])
        for i, fc in enumerate(flashcards, 1):
            lines.append(f"**{i}. [{fc.get('cardType', 'qa').upper()}]** {fc.get('front', '')}")
            lines.append(f"- *Answer:* {fc.get('back', '')}")
            if fc.get("pageRef"):
                lines.append(f"- *Ref:* {fc['pageRef']}")
            lines.append("")

    return "\n".join(lines).strip() + "\n"


_PAGE_HEADER_RE = re.compile(r"^#{1,3}\s+Page\s+(\d+)\b", re.IGNORECASE | re.MULTILINE)
_INLINE_MATH_RE = re.compile(r"\\\((.+?)\\\)|\$(?!\s)((?:\\.|[^$\\\n])+?)(?<!\s)\$(?![\d$])")
_DISPLAY_MATH_RE = re.compile(r"\$\$([\s\S]*?)\$\$|\\\[([\s\S]*?)\\\]")
_EQUATION_LINE_RE = re.compile(r"\b[A-Za-z][A-Za-z0-9_'\s*/+-]{0,20}\s*=\s*[^=\n]{1,60}")
_DEF_PREFIX_RE = re.compile(
    r"^(?:[-*+]\s+)?(?:\*\*)?(Definition|Law|Theorem|Formula|Important|Note|Key Takeaway|Principle|Rule)(?:\*\*)?\s*:\s*(.+)$",
    re.IGNORECASE,
)
_BOLD_DEF_RE = re.compile(r"^(?:[-*+]\s+)?\*\*([^*]{2,48})\*\*\s*[:—–-]\s+(.{8,240})$")
_OCR_CONFUSABLE_RE = re.compile(r"(?:\dO|O\d|\uFFFD|□)")
_TRAILING_OP_RE = re.compile(r"(?:[=+\-*/]|\\(?:frac|sqrt|times|div))\s*$")


def check_page_coverage(markdown: str, expected_pages: Optional[int] = None) -> Dict[str, Any]:
    text = str(markdown or "")
    found = sorted({int(m.group(1)) for m in _PAGE_HEADER_RE.finditer(text)})
    exp: Optional[int] = int(expected_pages) if expected_pages and int(expected_pages) > 0 else None
    if exp is None and len(found) >= 2:
        exp = max(found)
    missing: List[int] = []
    if exp is not None:
        if found:
            missing = [p for p in range(1, exp + 1) if p not in found]
        elif exp > 1:
            missing = list(range(1, exp + 1))
    has_gaps = bool(missing)
    if has_gaps and exp is not None:
        preview = ", ".join(f"Page {p}" for p in missing[:8])
        suffix = f" (+{len(missing) - 8} more)" if len(missing) > 8 else ""
        message = (
            f"Page coverage: {len(found) or (1 if text.strip() and exp == 1 else 0)} / {exp} "
            f"pages extracted — Missing: {preview}{suffix}."
        )
    else:
        message = ""
    return {
        "expected_pages": exp,
        "extracted_pages": found,
        "extracted_count": len(found) if found else (1 if text.strip() else 0),
        "missing_pages": missing,
        "has_gaps": has_gaps,
        "message": message,
    }


def check_formula_confidence(markdown: str) -> List[Dict[str, Any]]:
    lines = str(markdown or "").replace("\r\n", "\n").split("\n")
    flags: List[Dict[str, Any]] = []
    current_page = "Page 1"
    in_code = False

    def add_flag(line_no: int, formula: str, reason: str, severity: str = "warning") -> None:
        snippet = formula.strip()[:140]
        if any(f["line"] == line_no and f["reason"] == reason for f in flags):
            return
        flags.append({
            "line": line_no,
            "page_ref": current_page,
            "formula": snippet,
            "reason": reason,
            "severity": severity,
        })

    for idx, raw in enumerate(lines, 1):
        stripped = raw.strip()
        if stripped.startswith("```"):
            in_code = not in_code
            continue
        if in_code or not stripped:
            continue
        pm = _PAGE_HEADER_RE.match(stripped)
        if pm:
            current_page = f"Page {pm.group(1)}"
            continue

        if re.search(r"\[(?:illegible|\?)\]", stripped, re.IGNORECASE):
            add_flag(idx, stripped, "Contains [illegible] or [?] marker — verify against source.", "error")

        unescaped_dollars = len(re.findall(r"(?<!\\)\$", stripped))
        if unescaped_dollars % 2 == 1 and stripped != "$$":
            add_flag(idx, stripped, "Unbalanced '$' math delimiter.", "warning")

        if stripped.count(r"\(") != stripped.count(r"\)") or stripped.count(r"\[") != stripped.count(r"\]"):
            add_flag(idx, stripped, "Unbalanced LaTeX bracket delimiter.", "warning")

        math_spans = [m.group(1) or m.group(2) for m in _INLINE_MATH_RE.finditer(stripped)]
        if not math_spans and ("=" in stripped) and not stripped.startswith("|") and not stripped.startswith("#"):
            if _EQUATION_LINE_RE.search(stripped):
                math_spans = [stripped]

        for span in math_spans:
            if span.count("{") != span.count("}"):
                add_flag(idx, span, "Unbalanced curly braces inside formula.", "warning")
            if span.count("(") != span.count(")"):
                add_flag(idx, span, "Unbalanced parentheses inside formula.", "warning")
            if _OCR_CONFUSABLE_RE.search(span):
                add_flag(idx, span, "Possible OCR confusable character (e.g. 'O' next to digit or replacement symbol).", "warning")
            cleaned = re.sub(r"[`*_]+$", "", span).strip()
            if _TRAILING_OP_RE.search(cleaned):
                add_flag(idx, span, "Formula appears incomplete (trailing operator).", "warning")

    return flags[:30]


def extract_key_points_and_formulas(markdown: str) -> Dict[str, Any]:
    text = str(markdown or "").replace("\r\n", "\n")
    formulas: List[str] = []
    definitions: List[str] = []
    seen_f = set()
    seen_d = set()
    in_code = False

    for raw in text.split("\n"):
        stripped = raw.strip()
        if stripped.startswith("```"):
            in_code = not in_code
            continue
        if in_code or not stripped or stripped.startswith("## Key Points & Formulas"):
            continue
        if stripped.startswith("_Extracted via "):
            continue

        for m in _INLINE_MATH_RE.finditer(stripped):
            expr = (m.group(1) or m.group(2) or "").strip()
            if expr and len(expr) <= 120 and expr.lower() not in seen_f:
                seen_f.add(expr.lower())
                formulas.append(f"${expr}$")

        for bm in re.finditer(r"\*\*([^*\n]{3,80})\*\*", stripped):
            cand = bm.group(1).strip()
            if "=" in cand and cand.lower() not in seen_f:
                seen_f.add(cand.lower())
                formulas.append(cand)

        dm = _DEF_PREFIX_RE.match(stripped)
        if dm:
            entry = f"**{dm.group(1).strip()}:** {dm.group(2).strip()[:220]}"
            if entry.lower() not in seen_d:
                seen_d.add(entry.lower())
                definitions.append(entry)
            continue

        bm_def = _BOLD_DEF_RE.match(stripped)
        if bm_def and "=" not in bm_def.group(1):
            entry = f"**{bm_def.group(1).strip()}:** {bm_def.group(2).strip()[:220]}"
            if entry.lower() not in seen_d:
                seen_d.add(entry.lower())
                definitions.append(entry)

    for m in _DISPLAY_MATH_RE.finditer(text):
        expr = (m.group(1) or m.group(2) or "").strip().replace("\n", " ")
        if expr and len(expr) <= 160 and expr.lower() not in seen_f:
            seen_f.add(expr.lower())
            formulas.append(f"$${expr}$$")

    val_warnings = [w.get("message", "") for w in validate_document_text(text).get("warnings", []) if w.get("message")]
    formula_flags = check_formula_confidence(text)
    if formula_flags:
        val_warnings.append(f"{len(formula_flags)} formula line(s) flagged for review — check against the source file before merging.")

    return {
        "formulas": formulas[:12],
        "definitions": definitions[:10],
        "warnings": val_warnings[:8],
    }


def append_key_points_section(markdown: str) -> str:
    text = str(markdown or "").strip()
    if not text or re.search(r"^##\s+Key Points\s*&\s*Formulas\b", text, re.IGNORECASE | re.MULTILINE):
        return text
    summary = extract_key_points_and_formulas(text)
    if not summary["formulas"] and not summary["definitions"] and not summary["warnings"]:
        return text
    block = ["## Key Points & Formulas", ""]
    if summary["formulas"]:
        block.append("### Formulas")
        for f in summary["formulas"]:
            block.append(f"- {f}")
        block.append("")
    if summary["definitions"]:
        block.append("### Definitions & Takeaways")
        for d in summary["definitions"]:
            block.append(f"- {d}")
        block.append("")
    if summary["warnings"]:
        block.append("### Review Warnings")
        for w in summary["warnings"]:
            block.append(f"- {w}")
        block.append("")
    return f"{text}\n\n" + "\n".join(block).strip()
