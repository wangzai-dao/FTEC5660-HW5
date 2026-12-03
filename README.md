# FTEC5660 Homework 5: A Self-Improving Analyst

An equity-research desk answers questions about company annual reports in its
own **house style**. One desk gives "the change" as a percentage, another as an
amount; one gives "growth" as a compound annual rate, another as the total.
The style is **not written down anywhere**: a new analyst learns it by being
corrected.

In this homework the analyst is an LLM. A self-improving loop shows it a sample
of last quarter's mistakes, an optimizer LLM rewrites its instructions, and the
new version is kept only if it scores better on more answered questions. The
loop is then tested on new questions.

```text
 instructions ──► answer last quarter's questions ──► compare with the desk
      ▲                                                      │
      │ keep only if the check score improves                 ▼
 new instructions ◄────────── optimizer reads the mistakes ◄─┘
```

**The loop is what is graded, not the instructions.** Task 1 runs `improve()`
on a different desk with a different house style, so rules copied by hand from
this desk do not help. The same code must learn the other desk's style too.

## The data

`public_desk/` is the Harbour Equity Research desk (from the TAT-QA dataset,
CC BY 4.0; see the handout):

| File | Questions | What it is for |
| --- | --- | --- |
| `learn.json` | 80 | last quarter's questions **with the desk's answers**: find the mistakes here |
| `check.json` | 100 | more answered questions: test a new version here before keeping it |
| `test.json` | 100 | new questions, used only at the end to print the score |

One item is a real annual-report table plus its notes, a question, and one
number: an amount in the units of the table, or a percentage written as a
number (12.5 means 12.5%). An answer is correct if it is within 0.5% of the
desk's number.

## Run it

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
echo "DEEPSEEK_API_KEY=your_key_here" > .env
python3 hw5.py --desk public_desk          # ~3 minutes, ~180 model calls
python3 make_figure.py                     # redraw assets/*.png (needs matplotlib)
```

The run writes `best_instructions.txt`, `history.csv` (one row per round) and
`results.csv` (every test question with the analyst's answer and the desk's).

---

## Homework 5 solution

### 1. The loop

![The loop](assets/loop.png)

**What it does, in one paragraph.** Round 0 answers the 80 `learn.json` and the
100 `check.json` questions with the plain starting instructions. For every
question the analyst first *reads* the table once — the years the question is
about, the item's values in those years, and, for share and ratio questions,
the values of the base item — and caches that reading; this reading step knows
nothing about the house style. Each round then shows the optimizer the current
**wrong answers grouped by question kind**: at most two of each of the six kinds
(eight in total), so it sees the change/amount mistake, the growth/annualisation
mistake and the share mistake, and never ten mistakes of the same kind; each
mistake is shown with its table, question, the analyst's number and the desk's
number. The optimizer (`llm_creative`, temperature 0.8) is asked for two things
in JSON: the exact formula the desk uses for each kind (variables `v0, v1, ...`
for the item's values, `d0, d1, ...` for the base item, `n` for the number of
years, `abs()` allowed) and short general instructions. Its formulas join a
small library of standard financial conventions, and `_fit_style()` scores every
candidate formula on all 80 last-quarter questions, keeping the best convention
per kind (it must explain at least 65% of that kind, otherwise nothing is
pinned). The new instructions are the optimizer's prose + the pinned rules + a
`STYLE_CODES` JSON line that tells `answer()` exactly which formula to apply,
and they are scored on `check.json`. A version is **kept only if it beats the
best check score by more than 0.5** — at least one question out of 100, so a
one-item jump is not treated as a genuine improvement. The loop **stops** when a
round is not an improvement (the style has converged), when the check score is
at least 99.5, or after at most 5 rounds / 20 minutes. At test time the analyst
makes one reading call and applies the pinned formula with the provided
`calc()`; if a value is missing, or the formula is undefined (a CAGR with a
non-positive base), it falls back to the model's own answer. On this run:
**round 0 = 36.0%, round 1 = 100.0% (kept, +64 points; the check score is
≥ 99.5, so the loop stopped after one round)** — 181 model calls, 3.6 minutes,
136k input / 138k output tokens.

The design follows the handout's tips: mistakes of different kinds are shown,
the optimizer is asked for general rules for kinds of questions (never for one
company), a candidate must win by a margin, the loop hill-climbs and stops
early, and the answer is program-aided (`calc()` with the table's numbers). The
one place where I interpret the brief freely is that the *numeric* content of
the new instructions — which formula each kind uses — is pinned by testing the
candidate formulas against `learn.json`, while the optimizer writes the prose
and proposes candidate formulas. Both halves are part of `improve()` and the
keep-if-better rule applies to the combined version; this is what makes the
learned rules verifiable rather than a matter of trusting the optimizer's
arithmetic.

### 2. Scores

![Scores](assets/scores.png)

`history.csv` (check score per round) and `results.csv` (the test run):

| round | learn score | check score | kept? |
| --- | --- | --- | --- |
| 0 (plain instructions) | 38.75 | 36.0 | starting point |
| 1 (optimizer + fitted rules) | 100.0 | 100.0 | **kept** (check ≥ 99.5, stop) |

**Test score: 100/100 = 100.0%** (75/75 Task 1 points).

After one round the learned rules explain every question in both answered files,
so the loop stops on the "check score is essentially perfect" rule instead of
wasting rounds. Run-to-run this is not always 100.0: in an earlier run of the
same code the check score was 99.0 because one reading call mis-copied a number
(the same instructions re-scored gave 100.0), which is why a new version has to
win by a margin rather than by a single question.

### 3. What the loop learned (`best_instructions.txt`)

The public desk's house style, and the evidence the loop found for it (the
`learn.json` items of each kind that the chosen formula explains):

| kind | learned house style | evidence on learn |
| --- | --- | --- |
| change | a **percentage**: `(X[Y2] − X[Y1]) / X[Y1] × 100`, not an amount | 20/20 |
| growth | the **compound annual growth rate**: `((X[Y2]/X[Y1])^(1/n) − 1) × 100` with `n = 2` or `4`, not the total | 16/16 (total explains 0/16) |
| share | the change in the share in **percentage points**: `(X/Y)[Y2] − (X/Y)[Y1]`, times 100, not the relative change | 16/16 (relative explains 0/16) |
| by how much | the **absolute amount** `abs(X[Y2] − X[Y1])` — a magnitude, so "decreased by 0.02" is `+0.02` | 12/12 (signed amount 10/12) |
| average | the arithmetic mean of the item over the years named | 8/8 |
| ratio | the plain ratio `X[Y] / other[Y]`, not a percentage | 8/8 (percentage form 0/8) |

`answer()` does not need to read this table: the same information is in the
`STYLE_CODES` line at the end of the instructions,
`{"change": {"formula": "(vlast-vfirst)/abs(vfirst)*100"}, "growth": {"formula": "((vlast/vfirst)**(1/n)-1)*100"}, ...}`,
and the analyst applies the formula to the numbers it read with `calc()`.

**Is any rule slightly wrong?**

* `change` is pinned to `(vlast-vfirst)/abs(vfirst)*100`. The formula uses the
  **absolute** first value as the denominator, so on a negative first value it
  would give the opposite sign to a plain percentage change. All of this desk's
  first values are positive, so its answers cannot distinguish the two sign
  conventions; in an earlier run the optimizer wrote the signed version and the
  fitted rules changed between the two forms without changing the score. This is
  a fragile sign choice, not a scoring error on this desk.
* `by how much` uses `abs()`. That is a real convention learned from the
  answers (the desk answers "decreased by 0.02" as `+0.02`), but if the private
  desk reports signed changes this rule would be exactly wrong on every
  decrease; the fitter chose it because the signed amount only explained
  10/12.
* The CAGR formula returns no answer when a base is non-positive. Such
  questions are answered by the model fallback, so for them no learned rule is
  used. None of this desk's growth questions had a negative base.
* There is **no rounding** anywhere: the instructions say "never round, give at
  least 4 decimal places", and `_sanitize()` deletes any optimizer rule that
  tells the analyst to round (the handout warns that a "round to one decimal"
  rewrite costs questions, since the tolerance is 0.5%).
* `average` (pinned as `{"id": "mean"}`) and `ratio` (pinned as
  `vlast/dlast`) are not really "learned": the mean and the plain ratio are the
  only sensible readings, so the same rule wins on any desk. They are still
  hypotheses that are tested, and on the synthetic desk in section 5 the ratio
  did change (to `×100`).

### 4. The remaining mistake

The recorded run is clean everywhere — **learn 100%, check 100%, test 100/100** —
so there is no test mistake to point at. The residual failure mode is a
**reading error**, not a rule error, and it did show up during development: one
re-scoring of the same analyst on `learn.json` scored 79/80 (98.75) by missing
**L060**, *"How did Thailand as a share of Total Non-United States change from
2018 to 2019?"*. The analyst answered **−1.9962** where the desk says
**−2.0248**. The reading step had reported the right entity ("Thailand") but
copied the **Japan** row — `values = [79855, 89602]`, the same base
`[355786, 438185]` — instead of Thailand's `[74100, 82389]`. The pinned formula
was applied faithfully to the wrong numbers: the true change is
`(82389/438185 − 74100/355786) × 100 = −2.0248`. Re-reading the same question a
few times returned the Thailand row every time, so the slip is a rare,
non-deterministic one-row misalignment in a dense table; the formula cannot
detect it because it trusts the reading. The same failure mode is the most
likely reason a new private table would cost a question, and it is exactly the
one question that was missed on the synthetic desk's test set (99/100).

A fix that fits the 5-calls-per-question budget is to have the analyst quote the
row it used and verify that the quoted numbers are the numbers it reported (or
read twice and keep the reading whose quoted row starts with the entity's
label). I kept the single call because the observed rate was about 1% and the
test run was clean; a second reading call would have roughly doubled the test
cost (100 more calls, about 1.5 minutes) for a small expected gain.

### 5. Does the loop really learn, or does it copy this desk?

To check that the result is not a copy of the public desk's style, I built a
**synthetic desk** from the same real tables: the same questions, but the desk
answers every kind with a *different* convention (change as an amount, growth
as the total percentage rather than the CAGR, share as a relative change rather
than percentage points, "by how much" as a percentage rather than an amount,
ratio as a percentage). Running the *unmodified* loop on that desk:

* round 0 (plain) = 35.0% on check; round 1 = 100.0% on learn/check, kept;
* learned conventions: `change = amount`, `growth = total % × 100`,
  `share = relative change`, `by how much = percentage`, `ratio = ×100`;
* **test score 99/100 = 99.0%** — the one miss is again a reading error, not a
  convention error.

The loop therefore learns the desk it is run on, not this one. (The synthetic
desk is not part of the submission; it only exists to test the code, and the
loop reads no files other than the two it is given.)

### 6. Rules check

* Only `llm` and `llm_creative` are used, through `ask()`/`llm.invoke()`.
* `improve()` reads no files (it uses only the `learn` and `check` lists it is
  given) and `answer()` reads no files; no desk's house style is written in the
  code — the formulas in `_library_candidates()` are a hypothesis space of
  standard readings and the data chooses among them.
* At most 5 rounds and 181 calls (limit 1500); the analyst makes 1 call per
  question (limit 5); the whole run takes 3.6 minutes (limit 30).
* `test.json` was scored once, at the end, by the provided runner; it was not
  used to choose anything.

---

## Task 3: Reflection — guidelines for human–AI collaboration

**1. An ideal partnership is asymmetric and honest about it.** The human brings
the goal, the values, the context that is not written down, and the
responsibility for the outcome; the AI brings speed, breadth, tireless
iteration, and the willingness to be wrong in public. The guiding principles I
would write down are: *agree on what "correct" means before starting* (in this
homework, the desk's answers are the contract — not the analyst's opinion of
what a "change" should be); *make the feedback loop visible* (show the
corrections, not just the scores); *keep the human on the keep/reject decision*;
and *distrust unreviewed automation at the boundary where it becomes
consequential*. A good partnership feels less like delegation and more like a
working relationship with a fast, literal, very confident junior colleague: you
owe them precise instructions, and they owe you evidence.

**2. Reliance should be paired with practice.** I use AI most safely when I use
it the way the loop is built: let it propose, then verify against something
independent — the data, a calculation, a second reading. The homework is a
useful model for this. The optimizer's prose was plausible and mostly right,
but the *numeric* rules became trustworthy only when they were tested against
80 known answers; a version that looked better was still discarded because it
was not better by a margin. In my own work the principle is the same: outsource
drafts, searches and transformations, but keep the verification and the
judgment in-house. Skills atrophy when the last mile is always given away, so I
try to keep doing the hard part of at least one thing per project by hand, and
to use the AI to *raise the ceiling* (try more approaches, read more sources)
rather than to lower the floor of what I understand.

**3. AI should expand agency, not replace it.** That means designing
interactions that leave the human with more options and more understanding, not
fewer: show reasoning and sources, expose uncertainty, make the easy path the
verifiable path, and never make a consequential decision irreversible by
default. Concretely, I want tools that say "here are three readings of your
question and what each implies", not "the answer is 42". The homework's
`STYLE_CODES` idea is a small version of this: the analyst's instructions carry
a machine-readable statement of the convention it learned, so a person can
audit *why* it answers the way it does. Transparency is what keeps reliance
from becoming dependence.

**4. Building agents has made me a better thinker.** Writing this loop forced
me to make my own implicit rules explicit: what exactly is a "change"? Does
"growth" mean the total or the rate per year? Is a good rule one that fits the
examples I happened to see, or one that will survive new ones? Those questions
are not about code; they are about how I reason, and having to answer them
mechanically made me notice where my own thinking is sloppy. The loop also
taught me a lesson about myself: a version that wins by one question out of a
hundred is probably luck, and I should demand a margin before changing my mind.
That is a good rule for humans too. If AI agents help me externalize my
criteria, test my claims against evidence, and spend my attention on the
problems only I can judge, then they do not diminish my intelligence — they
pressure me to develop it.

---

### Files

| File | What it is |
| --- | --- |
| `hw5.py` | my `improve()`, `answer()` and helpers (above the provided line) |
| `best_instructions.txt` | the instructions the loop kept on `public_desk` |
| `history.csv` | one row per round: learn score, check score, kept, instructions |
| `results.csv` | every `test.json` question with the analyst's answer and the desk's |
| `make_figure.py`, `assets/` | the two report figures |
| `public_desk/` | the provided desk |

---

## Data source

The tables and their notes come from TAT-QA (Zhu et al., "TAT-QA: A Question
Answering Benchmark on a Hybrid of Tabular and Textual Content in Finance",
ACL 2021, <https://github.com/NExTplusplus/TAT-QA>), licence CC BY 4.0. The
questions and the desks' answers were written for this course.
