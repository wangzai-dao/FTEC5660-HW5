#!/usr/bin/env python3
"""FTEC5660 HW5 starter: a self-improving analyst for an equity research desk.

How this file works
-------------------
Step 1. You run:  python3 hw5.py --desk public_desk
Step 2. The provided code loads the desk's three files:
          learn.json  last quarter's questions WITH the desk's answers
          check.json  more answered questions, to test a new version
          test.json   new questions (used only at the end, to score you)
Step 3. improve() (YOUR CODE) starts from INITIAL_INSTRUCTIONS, finds the
        analyst's mistakes on learn.json, asks an LLM to rewrite the
        instructions, keeps a new version only if it is better, and repeats.
Step 4. The provided code answers test.json with your best instructions,
        writes best_instructions.txt, history.csv and results.csv, and
        prints your score.

You write the part marked ### YOUR CODE HERE. You may also change
INITIAL_INSTRUCTIONS and answer(). Everything below the line
"Everything below is provided" is ready to use: read it to see what the
helpers do.

Grading: we run YOUR improve() on a DIFFERENT desk whose house style is not
the same as this desk's. Rules you copy from this desk's answers will not
help there: only a loop that really learns will.
"""

from __future__ import annotations

import argparse
import ast
import csv
import json
import operator
import os
import random
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

MODEL_NAME = "deepseek-v4-flash"
MAX_ROUNDS = 5      # improve() may rewrite the instructions at most this often
MAX_CALLS = 1500    # model calls improve() may make (about US$0.40)
WORKERS = 16        # questions answered at the same time

# ===========================================================================
# MY CODE: a self-improving analyst (all of this section is written by me)
# ===========================================================================
#
# The loop has two halves that work together:
#
#   1. A *reading* step.  For every question the analyst copies the relevant
#      numbers out of the table/notes once and keeps them.  The reading step
#      is independent of the house style: it only reports values and years.
#
#   2. A *style* step.  The house style is a per-kind convention (is a change
#      an amount or a percentage? is growth total or per year? ...).  The loop
#      treats the convention as a small hypothesis and tests the hypotheses
#      against the desk's corrected answers (learn.json); the analyst then
#      applies the best-scoring formula with the provided calc().  Nothing
#      about a particular desk is written here: every convention is a
#      candidate and the data chooses it.
#
#   3. An *optimizer* step (llm_creative).  Each round the optimizer reads a
#      sample of the current mistakes of different kinds, proposes formulas
#      and new natural-language instructions; the formulas become extra
#      candidates, the instructions are re-composed with the fitted rules and
#      are scored on check.json.  A new version is kept only if it improves
#      the check score, and the loop stops when a round does not improve.

QUESTION_KINDS = ("change", "growth", "share", "by how much", "average", "ratio")

# The starting point: plain instructions with no house style in them.
INITIAL_INSTRUCTIONS = (
    "You are an analyst at an equity research desk. You answer questions about "
    "a company's annual report using the table and its notes. One number per "
    "question, no explanation."
)

# The reply format (kept from the starter; used for the fallback call).
ANSWER_FORMAT = """
Reply with JSON only: {"answer": <a number>}
Give amounts in the units of the table (no $ or commas) and percentages as a
number (12.5 means 12.5%). Do not round to fewer than 4 decimals."""

KEEP_MARGIN = 0.5       # a new version must win by at least one question
ROUND_TIME_LIMIT = 20 * 60   # never risk the 30-minute limit


# ---------------------------------------------------------------------------
# Reading a question: kind, years, and the numbers from the table
# ---------------------------------------------------------------------------

READ_SYSTEM = (
    "You read company annual-report tables and their notes and copy numbers "
    "exactly. Reply with a JSON object only. Numbers are in the units of the "
    "table: write 1452.4, not 1,452.4, and no $ sign or commas. A number in "
    "parentheses, e.g. (1,244), is negative (-1244). An em dash or a '-' cell "
    "is 0. Never round: copy the exact value from the table."
)


def _question_kind(question: str) -> str:
    """Which of the six question kinds this is (the wording is fixed)."""
    text = str(question).strip().lower()
    if text.startswith("how did ") and "as a share of" in text:
        return "share"
    if text.startswith("what was the ratio of"):
        return "ratio"
    if text.startswith("what was the average"):
        return "average"
    if text.startswith("by how much"):
        return "by how much"
    if text.startswith("what was the growth in"):
        return "growth"
    if text.startswith("what was the change in"):
        return "change"
    if "as a share of" in text:
        return "share"
    if "ratio of" in text:
        return "ratio"
    if "by how much" in text:
        return "by how much"
    if "average" in text:
        return "average"
    if "growth" in text:
        return "growth"
    if "change" in text:
        return "change"
    return "other"


def _question_years(question: str) -> list[int]:
    """The years the question is about, in the order that matters for us."""
    text = str(question)
    match = re.search(r"from\s+((?:19|20)\d{2})\s+to\s+((?:19|20)\d{2})", text)
    if match:
        return [int(match.group(1)), int(match.group(2))]
    match = re.search(r"over\s+([^?]+)", text)
    if match:
        years = [int(y) for y in re.findall(r"(?:19|20)\d{2}", match.group(1))]
        if years:
            return years
    match = re.search(r"in\s+((?:19|20)\d{2})", text)
    if match:
        return [int(match.group(1))]
    return [int(y) for y in re.findall(r"(?:19|20)\d{2}", text)][:2]


def _denominator_name(question: str, kind: str) -> str:
    """For share/ratio questions: the item the question divides by."""
    text = str(question)
    if kind == "share":
        match = re.search(r"as a share of\s+(.+?)\s+change[ds]?\s+from", text, re.I)
        return match.group(1).strip() if match else ""
    if kind == "ratio":
        match = re.search(
            r"ratio of\s+(.+?)\s+to\s+(.+?)\s+in\s+(?:19|20)\d{2}", text, re.I)
        return match.group(2).strip() if match else ""
    return ""


def _read_prompt(item: dict, kind: str, years: list[int], denominator: str) -> str:
    lines = ["REPORT (the table, then its notes):", item["report"], "",
             "QUESTION: " + item["question"], ""]
    if kind in ("change", "growth", "by how much", "share") and len(years) >= 2:
        order = list(range(years[0], years[-1] + 1))
        lines.append(
            "Find the value the question asks about for each of these years, in "
            f"this order: {order}. Use the row that matches the item named in the "
            "question, and the notes when the table does not have the number.")
        if kind == "share":
            lines.append(
                f'It is a share of "{denominator}". Report that item\'s value for '
                "the same years, in the same order.")
            schema = ('{"entity": "<item>", "values": [<one value per year>], '
                      '"denominator_values": [<one value per year>], '
                      '"answer": <number>}')
        else:
            schema = ('{"entity": "<item>", "values": [<one value per year>], '
                      '"answer": <number>}')
    elif kind == "average":
        lines.append(
            "Find the value of the item the question asks about for each of these "
            f"years, in this order: {years}.")
        schema = ('{"entity": "<item>", "values": [<one value per year>], '
                  '"answer": <number>}')
    elif kind == "ratio":
        lines.append(
            f'Find the two items of the ratio and their values for {years[0]}. '
            f'The second item is "{denominator}".')
        schema = ('{"entity": "<first item>", "values": [<value in the year>], '
                  '"denominator_values": [<value of the second item>], '
                  '"answer": <number>}')
    else:
        schema = '{"entity": "<item>", "values": [<values>], "answer": <number>}'
    lines += ["", "Return JSON only, in this shape: " + schema,
              '"answer" is your own best numeric answer to the question.',
              "Use null for a value you cannot find. Do not round."]
    return "\n".join(lines)


_READINGS: dict[tuple[str, str], dict] = {}


def _read_one(llm: Any, item: dict) -> dict:
    """Copy the numbers a question needs out of the report (cached per item)."""
    key = (item["report"], item["question"])
    cached = _READINGS.get(key)
    if cached is not None:
        return cached
    kind = _question_kind(item["question"])
    years = _question_years(item["question"])
    denominator = _denominator_name(item["question"], kind)
    reading: dict[str, Any] = {"kind": kind, "years": years, "values": [],
                               "denominator_values": None, "answer": None,
                               "entity": None}
    if years:
        reply = ask(llm, READ_SYSTEM, _read_prompt(item, kind, years, denominator))
        data = parse_json(reply)
        raw_values = data.get("values")
        if isinstance(raw_values, list):
            reading["values"] = [to_float(value) for value in raw_values]
        raw_denominator = data.get("denominator_values")
        if isinstance(raw_denominator, list):
            reading["denominator_values"] = [to_float(v) for v in raw_denominator]
        reading["answer"] = to_float(data.get("answer"))
        reading["entity"] = data.get("entity")
    _READINGS[key] = reading
    return reading


# ---------------------------------------------------------------------------
# Applying a house-style formula to a reading
# ---------------------------------------------------------------------------

def _mean(values: list[Any]) -> float | None:
    numbers = [float(value) for value in values if value is not None]
    return sum(numbers) / len(numbers) if numbers else None


def _mean_abs(values: list[Any]) -> float | None:
    numbers = [abs(float(value)) for value in values if value is not None]
    return sum(numbers) / len(numbers) if numbers else None


def _avg_yearly_pct(reading: dict) -> float | None:
    """Mean of the year-on-year percentage changes (needs every year)."""
    values = [value for value in (reading.get("values") or []) if value is not None]
    if len(values) < 3:
        return None
    changes = []
    for previous, current in zip(values, values[1:]):
        if previous == 0:
            return None
        changes.append((current - previous) / previous * 100)
    return sum(changes) / len(changes)


_LIBRARY_FNS: dict[str, Any] = {
    "mean": lambda reading: _mean(reading.get("values") or []),
    "mean_abs": lambda reading: _mean_abs(reading.get("values") or []),
    "avg_yearly_pct": _avg_yearly_pct,
}


def _formula_env(reading: dict) -> dict[str, float]:
    """The variables a candidate formula may use, with their values."""
    values = reading.get("values") or []
    denominator = reading.get("denominator_values") or []
    years = reading.get("years") or []
    n = years[-1] - years[0] if len(years) >= 2 else 1
    env: dict[str, float] = {"n": float(max(n, 1))}
    for index, value in enumerate(values[:10]):
        if value is not None:
            env[f"v{index}"] = float(value)
    for index, value in enumerate(denominator[:10]):
        if value is not None:
            env[f"d{index}"] = float(value)
    if values and values[0] is not None:
        env["vfirst"] = float(values[0])
    if values and values[-1] is not None:
        env["vlast"] = float(values[-1])
    if denominator and denominator[0] is not None:
        env["dfirst"] = float(denominator[0])
    if denominator and denominator[-1] is not None:
        env["dlast"] = float(denominator[-1])
    return env


def _eval_formula(formula: str, reading: dict) -> float | None:
    """Substitute the reading's values into a formula string and calc() it."""
    env = _formula_env(reading)
    text = str(formula)
    for name in sorted(env, key=len, reverse=True):
        text = re.sub(r"(?<![A-Za-z0-9_.])" + re.escape(name) + r"(?![A-Za-z0-9_])",
                      "(" + repr(env[name]) + ")", text)
    return calc(text)


def _candidate_value(candidate: dict, reading: dict) -> float | None:
    """The number a candidate convention gives for one reading."""
    formula = candidate.get("formula")
    if formula:
        return _eval_formula(formula, reading)
    function = _LIBRARY_FNS.get(
        str(candidate.get("fn_name") or candidate.get("id") or ""))
    if function is not None:
        try:
            return function(reading)
        except Exception:
            return None
    return None


# ---------------------------------------------------------------------------
# The candidate conventions (a hypothesis per kind; nothing is fixed)
# ---------------------------------------------------------------------------

def _library_candidates(kind: str) -> list[dict]:
    """Standard readings of each question kind, most common first.

    These are candidate hypotheses only.  Which one a desk uses is decided by
    the loop from the desk's corrected answers, so the same code works for any
    desk.
    """
    if kind == "change":
        return [
            {"name": "pct_change", "formula": "(vlast-vfirst)/vfirst*100",
             "text": "give the change as a percentage: (value[Y2] - value[Y1]) / value[Y1] * 100."},
            {"name": "pct_change_abs_base", "formula": "(vlast-vfirst)/abs(vfirst)*100",
             "text": "give the change as a percentage of the absolute size of value[Y1]."},
            {"name": "pct_change_per_year", "formula": "((vlast-vfirst)/vfirst*100)/n",
             "text": "give the percentage change divided by the number of years between Y1 and Y2."},
            {"name": "abs_pct_change", "formula": "abs((vlast-vfirst)/vfirst*100)",
             "text": "give the percentage change as a positive number."},
            {"name": "amount_change", "formula": "vlast-vfirst",
             "text": "give the change as an amount in the table's units, not as a percentage."},
            {"name": "abs_amount_change", "formula": "abs(vlast-vfirst)",
             "text": "give the change as a positive amount in the table's units."},
            {"name": "amount_change_per_year", "formula": "(vlast-vfirst)/n",
             "text": "give the amount of the change divided by the years between Y1 and Y2."},
        ]
    if kind == "growth":
        return [
            {"name": "cagr_pct", "formula": "((vlast/vfirst)**(1/n)-1)*100",
             "text": "give the compound annual growth rate as a percentage: ((value[Y2]/value[Y1]) ** (1/n) - 1) * 100, where n = the number of years."},
            {"name": "total_pct", "formula": "(vlast-vfirst)/vfirst*100",
             "text": "give the total growth as a percentage: (value[Y2] - value[Y1]) / value[Y1] * 100 over the whole period."},
            {"name": "total_pct_abs_base", "formula": "(vlast-vfirst)/abs(vfirst)*100",
             "text": "give the total growth as a percentage of the absolute size of value[Y1]."},
            {"name": "pct_per_year", "formula": "((vlast-vfirst)/vfirst*100)/n",
             "text": "give the total percentage growth divided by the number of years."},
            {"name": "avg_yearly_pct", "fn_name": "avg_yearly_pct",
             "text": "give the average of the year-on-year percentage growth rates."},
            {"name": "amount_growth", "formula": "vlast-vfirst",
             "text": "give the growth as an amount in the table's units."},
            {"name": "abs_amount_growth", "formula": "abs(vlast-vfirst)",
             "text": "give the growth as a positive amount in the table's units."},
            {"name": "amount_per_year", "formula": "(vlast-vfirst)/n",
             "text": "give the amount of growth divided by the number of years."},
        ]
    if kind == "share":
        return [
            {"name": "pp_change", "formula": "(vlast/dlast-vfirst/dfirst)*100",
             "text": "give the change in the share in percentage points: (X[Y2]/Y[Y2] - X[Y1]/Y[Y1]) * 100."},
            {"name": "abs_pp_change", "formula": "abs(vlast/dlast-vfirst/dfirst)*100",
             "text": "give the change in the share in percentage points as a positive number."},
            {"name": "rel_pct", "formula": "(vlast/dlast-vfirst/dfirst)/(vfirst/dfirst)*100",
             "text": "give the relative change of the share as a percentage: ((X/Y)[Y2] - (X/Y)[Y1]) / (X/Y)[Y1] * 100."},
            {"name": "abs_rel_pct", "formula": "abs((vlast/dlast-vfirst/dfirst)/(vfirst/dfirst)*100)",
             "text": "give the relative change of the share as a positive percentage."},
        ]
    if kind == "by how much":
        return [
            {"name": "amount", "formula": "vlast-vfirst",
             "text": "give the amount value[Y2] - value[Y1] in the table's units."},
            {"name": "abs_amount", "formula": "abs(vlast-vfirst)",
             "text": "give the amount as a positive number: abs(value[Y2] - value[Y1])."},
            {"name": "pct_change", "formula": "(vlast-vfirst)/vfirst*100",
             "text": "give the change as a percentage: (value[Y2] - value[Y1]) / value[Y1] * 100."},
            {"name": "abs_pct_change", "formula": "abs((vlast-vfirst)/vfirst*100)",
             "text": "give the change as a positive percentage."},
            {"name": "pct_change_abs_base", "formula": "(vlast-vfirst)/abs(vfirst)*100",
             "text": "give the percentage change using the absolute size of value[Y1]."},
        ]
    if kind == "average":
        return [
            {"name": "mean", "fn_name": "mean",
             "text": "give the arithmetic mean of the item's values over the years named in the question."},
            {"name": "mean_abs", "fn_name": "mean_abs",
             "text": "give the arithmetic mean of the absolute values over the years named."},
        ]
    if kind == "ratio":
        return [
            {"name": "ratio", "formula": "vfirst/dfirst",
             "text": "give the ratio value[X] / other[X] as a plain number."},
            {"name": "ratio_pct", "formula": "vfirst/dfirst*100",
             "text": "give the ratio as a percentage: value[X] / other[X] * 100."},
            {"name": "inverse_ratio", "formula": "dfirst/vfirst",
             "text": "give the ratio the other way round: other[X] / value[X]."},
            {"name": "inverse_ratio_pct", "formula": "dfirst/vfirst*100",
             "text": "give the inverse ratio as a percentage: other[X] / value[X] * 100."},
        ]
    return []


def _spec_code(candidate: dict) -> dict:
    """The compact machine-readable form of a chosen convention."""
    if candidate.get("formula"):
        return {"formula": candidate["formula"]}
    return {"id": candidate.get("fn_name") or candidate.get("name")}


# ---------------------------------------------------------------------------
# Fitting the desk's conventions from its corrected answers (learn.json)
# ---------------------------------------------------------------------------

def _fit_style(learn: list[dict], extra: dict[str, list[dict]] | None = None) -> dict[str, dict]:
    """Pick, for each kind, the convention that explains most of learn.json."""
    extra = extra or {}
    specs: dict[str, dict] = {}
    for kind in QUESTION_KINDS:
        items = [item for item in learn
                 if _question_kind(item.get("question", "")) == kind]
        if not items:
            continue
        candidates = list(extra.get(kind) or []) + _library_candidates(kind)
        best: dict | None = None
        best_key: tuple | None = None
        for priority, candidate in enumerate(candidates):
            hits = covered = 0
            for item in items:
                reading = _READINGS.get((item["report"], item["question"]))
                if reading is None:
                    continue
                value = _candidate_value(candidate, reading)
                if value is None:
                    continue
                covered += 1
                if is_correct(value, to_float(item.get("answer"))):
                    hits += 1
            key = (hits, covered, -priority)
            if best_key is None or key > best_key:
                best_key, best = key, candidate
        if best is None or best_key is None:
            continue
        hits, covered, _ = best_key
        if covered >= 0.5 * len(items) and hits >= 0.65 * len(items):
            specs[kind] = best
    return specs


# ---------------------------------------------------------------------------
# Writing the instructions
# ---------------------------------------------------------------------------

STYLE_MARKER = "STYLE_CODES: "
_ROUNDING_RULE = re.compile(
    r"\b(round|rounding)\b[^.\n]*\b(decimal|percent|number|answer|place)", re.I)


def _sanitize(text: Any) -> str:
    """Keep the optimizer's prose, dropping rules that would hurt (no rounding)."""
    if not isinstance(text, str):
        return ""
    kept: list[str] = []
    for line in text.splitlines():
        low = line.strip().lower()
        if not low:
            continue
        if low.startswith("style_codes") or low.startswith("house style"):
            continue
        if _ROUNDING_RULE.search(line) and "not round" not in low:
            continue
        kept.append(line.rstrip())
    return "\n".join(kept).strip()


def _compose_instructions(prose: str, specs: dict[str, dict]) -> str:
    """The instructions the analyst follows: prose + fitted rules + codes."""
    header = _sanitize(prose) or INITIAL_INSTRUCTIONS
    lines = [header, "",
             "HOUSE STYLE (learned from this desk's last-quarter answers; apply exactly):"]
    for kind in QUESTION_KINDS:
        spec = specs.get(kind)
        if spec:
            lines.append(f"- {kind} questions: {spec['text']}")
    lines += [
        "",
        "GENERAL:",
        "- Read every number from the table or its notes, in the units of the table.",
        "- A number in parentheses is negative; a dash cell means 0 or missing.",
        "- Never round: give at least 4 decimal places.",
        "- Apply the learned rule for the question kind; do not choose another reading.",
        "",
        STYLE_MARKER + json.dumps(
            {kind: _spec_code(spec) for kind, spec in specs.items()},
            sort_keys=True),
    ]
    return "\n".join(lines)


def _style_specs(instructions: str) -> dict[str, dict]:
    """Read the machine-readable conventions out of the instructions."""
    text = str(instructions or "")
    position = text.rfind(STYLE_MARKER)
    if position < 0:
        return {}
    specs = parse_json(text[position + len(STYLE_MARKER):])
    return {kind: spec for kind, spec in specs.items()
            if kind in QUESTION_KINDS and isinstance(spec, dict)}


# ---------------------------------------------------------------------------
# The analyst: read the numbers once, then apply the learned convention
# ---------------------------------------------------------------------------

def answer(llm: Any, instructions: str, item: dict) -> float | None:
    """Answer ONE question by reading the table and applying the learned rule."""
    reading = _read_one(llm, item)
    spec = _style_specs(instructions).get(reading["kind"])
    if spec:
        value = _candidate_value(spec, reading)
        if value is not None:
            return value
    if reading.get("answer") is not None:
        return reading["answer"]
    # Last resort (only when the reading failed): one plain call.
    reply = ask(llm, instructions + "\n" + ANSWER_FORMAT,
                item["report"] + "\n\nQUESTION: " + item["question"])
    return to_float(parse_json(reply).get("answer"))


# ---------------------------------------------------------------------------
# The optimizer: an LLM reads the mistakes and proposes rules and formulas
# ---------------------------------------------------------------------------

OPTIMIZER_SYSTEM = (
    "You are an optimizer that improves an equity-research analyst. The analyst "
    "answers questions about annual-report tables in a research desk's house "
    "style, which is not written down anywhere: it has to be inferred from the "
    "desk's corrected answers. Reply with a JSON object only."
)

FORMULA_HELP = (
    "Formula variables: v0, v1, ... are the item's values in consecutive years "
    "(vfirst = first named year, vlast = last named year); d0, d1, ... are the "
    "values of the other item for share and ratio questions (dfirst, dlast); n "
    "is the number of years between the first and last year. You may use + - * "
    "/ ** and abs(). A percentage is a plain number (12.5 means 12.5%). "
    "Never add rounding."
)


def _optimizer_prompt(best_instructions: str, mistakes: list[dict]) -> str:
    blocks: list[str] = []
    for kind in QUESTION_KINDS:
        rows = [row for row in mistakes
                if _question_kind(row.get("question", "")) == kind][:2]
        for row in rows:
            blocks.append(f"[{kind} question] " + mistake_text(row).replace(
                "--- " + str(row.get("id")), ""))
    lines = [
        "The analyst must learn the desk's house style from the corrected answers.",
        "",
        "CURRENT INSTRUCTIONS:",
        best_instructions, "",
        "MISTAKES (report, question, the analyst's answer and the desk's answer):",
        "\n\n".join(blocks[:8]), "",
        "Do two things.",
        "1. For each of the six kinds (change, growth, share, by how much, average, "
        "ratio) infer the exact formula the desk uses. Give a general rule for the "
        "kind, never a rule about one company or one table.",
        FORMULA_HELP,
        "2. Write improved instructions for the analyst: a few general lines that "
        "would make it apply these rules and pick the right numbers.",
        "",
        "Reply JSON only:",
        '{"instructions": "<improved general instructions, 3-10 lines>",',
        ' "formulas": {"change": "<formula>", "growth": "<formula>", "...": "..."},',
        ' "rules": {"change": "<one plain-English line>", "...": "..."}}',
        "Include only the kinds you are confident about.",
    ]
    return "\n".join(lines)


def _parse_optimizer(reply: str) -> tuple[str, dict[str, list[dict]]]:
    data = parse_json(reply)
    instructions = data.get("instructions")
    prose = instructions if isinstance(instructions, str) else ""
    raw_formulas = data.get("formulas") if isinstance(data.get("formulas"), dict) else {}
    rules = data.get("rules") if isinstance(data.get("rules"), dict) else {}
    candidates: dict[str, list[dict]] = {}
    for kind in QUESTION_KINDS:
        formula = raw_formulas.get(kind)
        if not isinstance(formula, str) or not formula.strip():
            continue
        formula = formula.strip().strip("`").strip()
        rule = rules.get(kind)
        candidates[kind] = [{
            "name": f"optimizer_{kind}",
            "formula": formula,
            "text": rule.strip() if isinstance(rule, str) and rule.strip()
            else f"compute {formula} from the table's values.",
        }]
    return prose, candidates


# ---------------------------------------------------------------------------
# The loop
# ---------------------------------------------------------------------------

def _sample_mistakes(rows: list[dict]) -> list[dict]:
    """Wrong rows of different kinds for the optimizer.

    One mistake of every kind that has one, then a second mistake of kinds that
    have more, so all six kinds are represented before any kind gets two.
    """
    mistakes = [row for row in rows if not row.get("correct")]
    by_kind: dict[str, list[dict]] = {}
    for kind in QUESTION_KINDS:
        same = [row for row in mistakes
                if _question_kind(row.get("question", "")) == kind]
        same.sort(key=lambda row: str(row.get("id", "")))
        by_kind[kind] = same
    picked = [by_kind[kind][0] for kind in QUESTION_KINDS if by_kind[kind]]
    for kind in QUESTION_KINDS:
        if len(by_kind[kind]) > 1 and len(picked) < 8:
            picked.append(by_kind[kind][1])
    return picked[:8]


def improve(llm: Any, llm_creative: Any, learn: list[dict], check: list[dict],
            max_rounds: int = MAX_ROUNDS) -> tuple[str, list[dict]]:
    """My self-improving loop.  Returns (best instructions, history).

    Round 0 scores the plain starting instructions on both files (this also
    reads every table once, and the readings are cached).  Each later round:
    the optimizer reads a sample of the current mistakes and proposes formulas
    and prose; the formulas plus the candidate library are fitted to learn.json
    per question kind; the instructions are re-composed; they are scored on
    check.json; they are kept only if the check score improves by more than
    KEEP_MARGIN.  The loop stops when a round does not improve, when the check
    score is essentially perfect, or when it is running out of time.
    """
    rounds = max(1, min(int(max_rounds or MAX_ROUNDS), MAX_ROUNDS))
    started = time.time()
    history: list[dict] = []

    # Round 0: where the loop starts, with plain instructions.
    best = INITIAL_INSTRUCTIONS
    best_check, _ = score(llm, best, check)
    learn_score, learn_rows = score(llm, best, learn)
    history.append({"round": 0, "learn_score": round(learn_score, 2),
                    "check_score": round(best_check, 2), "kept": False,
                    "instructions": best,
                    "note": "starting point: plain instructions, nothing learned"})
    mistakes = _sample_mistakes(learn_rows)

    for round_number in range(1, rounds + 1):
        if time.time() - started > ROUND_TIME_LIMIT:
            break
        prose, formula_candidates = "", {}
        if mistakes:
            try:
                reply = ask(llm_creative, OPTIMIZER_SYSTEM,
                            _optimizer_prompt(best, mistakes))
                prose, formula_candidates = _parse_optimizer(reply)
            except Exception:
                prose, formula_candidates = "", {}
        specs = _fit_style(learn, formula_candidates)
        candidate = _compose_instructions(prose, specs)
        candidate_check, _ = score(llm, candidate, check)
        candidate_learn, candidate_rows = score(llm, candidate, learn)
        kept = candidate_check > best_check + KEEP_MARGIN
        if kept:
            best, best_check = candidate, candidate_check
            mistakes = _sample_mistakes(candidate_rows)
        history.append({
            "round": round_number,
            "learn_score": round(candidate_learn, 2),
            "check_score": round(candidate_check, 2),
            "kept": kept,
            "instructions": candidate,
            "note": ("kept: the check score improved" if kept else
                     "rejected: the check score did not improve"),
        })
        if best_check >= 99.5 or not kept:
            break
    return best, history


# Everything below is provided. No edits are needed.


def load_env_file(path: Path = Path(".env")) -> None:
    """Load the simple KEY=VALUE entries used by this homework."""
    if not path.is_file():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


class LimitedLLM:
    """A DeepSeek model that counts its calls and tokens.

    After ``limit`` calls it stops calling DeepSeek and returns an empty
    reply, so a loop that runs too long cannot cost a lot of money.
    Use it like the usual model: llm.invoke(messages) or
    llm.with_structured_output(MyClass).invoke(messages).
    """

    def __init__(self, model: Any, limit: int, counter: dict | None = None,
                 structured: bool = False):
        from langchain_core.callbacks import UsageMetadataCallbackHandler

        self._model = model
        self._structured = structured
        self.limit = limit
        self.counter = counter if counter is not None else {
            "calls": 0, "lock": threading.Lock(),
            "usage": UsageMetadataCallbackHandler()}

    def invoke(self, messages: Any, config: dict | None = None, **kwargs: Any):
        from langchain_core.messages import AIMessage

        with self.counter["lock"]:
            self.counter["calls"] += 1
            over = self.counter["calls"] > self.limit
        if over:
            return None if self._structured else AIMessage(content="")
        config = dict(config or {})
        config["callbacks"] = list(config.get("callbacks") or []) + [
            self.counter["usage"]]
        return self._model.invoke(messages, config=config, **kwargs)

    def with_structured_output(self, schema: Any, **kwargs: Any) -> "LimitedLLM":
        inner = self._model.with_structured_output(schema, **kwargs)
        return LimitedLLM(inner, self.limit, self.counter, structured=True)

    def calls(self) -> int:
        return min(self.counter["calls"], self.limit)

    def tokens(self) -> tuple[int, int]:
        meta = self.counter["usage"].usage_metadata.values()
        return (sum(m.get("input_tokens", 0) for m in meta),
                sum(m.get("output_tokens", 0) for m in meta))


def make_llms(limit: int) -> tuple[LimitedLLM, LimitedLLM]:
    """llm (temperature 0) does the work; llm_creative (0.8) rewrites.

    Both share one call counter and one limit.
    """
    from langchain_deepseek import ChatDeepSeek

    kw: dict[str, Any] = dict(model=os.environ.get("HW5_MODEL", MODEL_NAME),
                              timeout=60, max_retries=2)
    if os.environ.get("DEEPSEEK_API_BASE"):
        kw["api_base"] = os.environ["DEEPSEEK_API_BASE"]
    llm = LimitedLLM(ChatDeepSeek(temperature=0, **kw), limit)
    creative = LimitedLLM(ChatDeepSeek(temperature=0.8, **kw), limit, llm.counter)
    return llm, creative


def ask(llm: Any, system: str, user: str) -> str:
    """One call: a system message and a user message; returns the reply text."""
    try:
        reply = llm.invoke([("system", system), ("user", user)])
    except Exception as exc:  # a failed call counts as an empty reply
        print(f"  (model call failed: {str(exc)[:80]})")
        return ""
    return str(getattr(reply, "content", reply) or "")


def parse_json(text: str) -> dict:
    """The first {...} in the text as a dictionary ({} if there is none)."""
    match = re.search(r"\{.*\}", str(text), re.S)
    if not match:
        return {}
    try:
        value = json.loads(match.group(0))
    except json.JSONDecodeError:
        return {}
    return value if isinstance(value, dict) else {}


def to_float(value: Any) -> float | None:
    """12.5, '12.5', '12.5%', '$1,452.4', '(135)' -> a float; else None."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(",", "").replace("$", "").replace("%", "")
    negative = text.startswith("(") and text.endswith(")")
    try:
        number = float(text.strip("()"))
    except ValueError:
        return None
    return -number if negative else number


_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
        ast.Div: operator.truediv, ast.Pow: operator.pow,
        ast.USub: operator.neg, ast.UAdd: operator.pos}


def calc(formula: str) -> float | None:
    """A safe calculator: + - * / ** ( ), round() and abs() on numbers.

    calc("(1496.5 - 1202.9) / 1202.9 * 100") -> 24.408...
    Returns None if the formula is not valid.
    """

    def ev(node: ast.AST) -> float:
        if isinstance(node, ast.Expression):
            return ev(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return node.value
        if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
            right = ev(node.right)
            if isinstance(node.op, ast.Pow) and abs(right) > 100:
                raise ValueError("power too large")
            return _OPS[type(node.op)](ev(node.left), right)
        if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
            return _OPS[type(node.op)](ev(node.operand))
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id in ("round", "abs") and not node.keywords):
            return {"round": round, "abs": abs}[node.func.id](*map(ev, node.args))
        raise ValueError("not allowed")

    try:
        text = re.sub(r"(?<=\d),(?=\d{3})", "", str(formula))  # 1,452.4 -> 1452.4
        return float(ev(ast.parse(text, mode="eval")))
    except Exception:
        return None


def is_correct(model_answer: float | None, correct_answer: float) -> int:
    """1 if within 0.5% of the correct number (or within 0.01), else 0."""
    if model_answer is None:
        return 0
    tolerance = max(0.005 * abs(correct_answer), 0.01)
    return int(abs(model_answer - correct_answer) <= tolerance)


def question_only(item: dict) -> dict:
    """The item without its answer: what answer() is allowed to see."""
    return {"id": item["id"], "report": item["report"], "question": item["question"]}


def score(llm: Any, instructions: str, items: list[dict],
          answer_fn: Any = None) -> tuple[float, list[dict]]:
    """Answer every item (WORKERS at a time); return (accuracy %, rows)."""
    answer_fn = answer_fn or answer

    def one(item: dict) -> float | None:
        try:
            return answer_fn(llm, instructions, question_only(item))
        except Exception as exc:
            print(f"  (answer() failed on {item['id']}: {str(exc)[:80]})")
            return None

    with ThreadPoolExecutor(WORKERS) as pool:
        answers = list(pool.map(one, items))
    rows = []
    for item, model_answer in zip(items, answers):
        rows.append({"id": item["id"], "question": item["question"],
                     "report": item["report"], "model_answer": model_answer,
                     "correct_answer": item["answer"],
                     "correct": is_correct(model_answer, item["answer"])})
    accuracy = 100 * sum(r["correct"] for r in rows) / max(len(rows), 1)
    return accuracy, rows


def mistake_text(row: dict) -> str:
    """One wrong answer as text, ready to paste into an optimizer prompt."""
    return (f"--- {row['id']}\n{row['report']}\n\nQUESTION: {row['question']}\n"
            f"ANALYST ANSWERED: {row['model_answer']}\n"
            f"CORRECT ANSWER: {row['correct_answer']}")


def load_desk(folder: Path) -> dict[str, Any]:
    """The desk's name and its learn, check and test questions."""
    desk = json.loads((folder / "desk.json").read_text(encoding="utf-8"))
    for name in ("learn", "check", "test"):
        desk[name] = json.loads((folder / f"{name}.json").read_text(encoding="utf-8"))
    return desk


def write_history(history: Any, path: Path) -> None:
    rows = [h for h in (history or []) if isinstance(h, dict)]
    keys = sorted({k for h in rows for k in h}, key=lambda k: (k == "instructions", k))
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=keys or ["round"])
        writer.writeheader()
        writer.writerows(rows)


def write_results(rows: list[dict], path: Path) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["id", "question", "model_answer", "correct_answer", "correct"])
        for r in rows:
            writer.writerow([r["id"], r["question"], r["model_answer"],
                             r["correct_answer"], r["correct"]])


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run FTEC5660 HW5 on one desk")
    parser.add_argument("--desk", required=True, type=Path,
                        help="folder with desk.json, learn.json, check.json, test.json")
    parser.add_argument("--rounds", type=int, default=MAX_ROUNDS,
                        help=f"rounds for improve() (at most {MAX_ROUNDS})")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    load_env_file()                                        # read the API key
    desk = load_desk(args.desk)                            # Step 2
    print(f"Desk: {desk['desk']}  learn {len(desk['learn'])}, "
          f"check {len(desk['check'])}, test {len(desk['test'])}")
    start = time.time()

    llm, creative = make_llms(MAX_CALLS)                   # Step 3: your loop
    instructions, history = improve(llm, creative, desk["learn"], desk["check"],
                                    min(args.rounds, MAX_ROUNDS))
    if not isinstance(instructions, str) or not instructions.strip():
        raise SystemExit("improve() must return the instructions as text")
    t_in, t_out = llm.tokens()
    print(f"improve(): {llm.calls()} model calls, {t_in:,} / {t_out:,} tokens"
          + ("  (call limit reached!)" if llm.calls() >= MAX_CALLS else ""))
    Path("best_instructions.txt").write_text(instructions, encoding="utf-8")
    write_history(history, Path("history.csv"))

    test_llm, _ = make_llms(5 * len(desk["test"]))         # Step 4: the test
    accuracy, rows = score(test_llm, instructions, desk["test"])
    write_results(rows, Path("results.csv"))
    minutes = (time.time() - start) / 60
    print(f"Wrote best_instructions.txt, history.csv, results.csv ({minutes:.1f} min).")
    print(f"Test score: {sum(r['correct'] for r in rows)}/{len(rows)} "
          f"({accuracy:.1f}%)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
