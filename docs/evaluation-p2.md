# P2 interface: independent review, scoring, equilibrium residuals

Status: frozen interface for P2 (2026-12-02). Builds on `docs/derivation-p1.md`.
Plan: `plans/2026-12-01_推导验证与复现评分/最终方案.md` (outside repo).

Goal: score a reproduction the way the economists' 《复现评价标准》 does —
an **independent reviewer agent** gives each rubric checkpoint a tier
(full / half / zero / pending) with **evidence ids**, the **host** validates the
citations and computes every number, and host-computed evidence (equation
residuals on the actual solution, single-point traces) backs the equilibrium and
counterfactual checkpoints. Calibration reference: the experts scored their own
QSE sample report 假设 15/15, 推导 10/25, 均衡求解 5/25, 反事实 5/15, 结论 18/20
(53) — mostly because claims such as “均经核对” came without submitted numbers.

Ownership (standalone backend, implemented to this spec, each with its own tests):

| Module | Owner task |
|---|---|
| `econlab/equilibrium_check.py` | A — evaluate derivation-chain equations on real equilibrium data; single-point trace |
| `econlab/evaluation.py` (+ `econlab/rubrics/*.json` loading) | B — rubric, evaluation basis, submissions, reviews, scoring, adjudication, calibration, report |
| `econlab/docx_import.py` | C — Word report → evidence items, OMML → LaTeX |

Agent prompts, workflow/engine/app/frontend integration are done separately and
must not be touched by these tasks. Do not modify `derivation.py`;
`derivation_verifier.py` may only receive **additive** helpers (no behaviour
change; all its tests keep passing).

---

## A. `equilibrium_check.py`

Pure computation (numpy, scipy for loading). No database.

### A.1 Data loading

```python
load(path: str|Path, alias: str = "") -> dict[str, np.ndarray]
```
* `.mat` (scipy `loadmat`, v5/v7; ignore `__header__`-style keys and the
  duplicate-`None` warning; skip non-numeric entries), `.npz`, `.json`
  (top-level object of numbers / nested lists; non-numeric values skipped),
  `.csv` (header row; each numeric column becomes a 1-D array).
* Every array is `np.asarray(float)` and **squeezed** (`(900,1)` → `(900,)`,
  `(1,1)` → 0-d).
* With `alias`, keys become `alias.name`.
* Unsupported extension / unreadable file ⇒ `ValueError`.

### A.2 Data expressions

Bindings, masks and trace quantities use a tiny array language over the loaded
names, parsed with a Python `ast` whitelist (**never** `eval`):

* names (dotted names allowed when aliased: `base.w`), int/float literals;
* `+ - * / **`, unary minus, comparisons `== != < <= > >=` (yield 0/1 arrays),
  `&` `|` on masks;
* subscripts with integer constants and full slices only: `fund[:,0]`, `x[3]`;
* functions `exp log sqrt abs T` (`T(x)` = transpose), `diag(x)` (matrix → its
  diagonal, vector → diagonal matrix), `sum(x, axis)` with integer axis,
  `geomean(x)`;
* numpy broadcasting semantics. Anything else ⇒ `ValueError("data expression: …")`.

`data_eval(expr: str, data: dict) -> np.ndarray`

### A.3 Residual case

```jsonc
CASE = {
  "id": "baseline_s3",            // [A-Za-z0-9_.-]{1,64}
  "label": "基准均衡 · 第 3 节",
  "steps": ["s3_14", "s3_16"],     // derivation step ids; every result of each is evaluated
  "results": [{"step_id": "s3_19", "result_index": 1}],   // optional extra single results
  "bindings": [
    {"symbol": "w_h",  "expr": "w"},
    {"symbol": "pi_h", "expr": "tradesh", "axes": ["i", "n"]},
    {"symbol": "d_h",  "expr": "dist*bord*bordcty", "axes": ["i", "n"]},
    {"symbol": "A_h",  "expr": "fund[:,0]"}
  ],
  "scalars": {"sigma": 5, "F_h": 1},
  "masks": [{"index": "n", "expr": "Iwest==1"}],
  "tolerance": {"relative": 1e-6}
}
```

Semantics:

* `doc` is a P1 derivation document (`docs/derivation-p1.md` §2). Expressions
  are parsed with the P1 language (reuse `derivation_verifier`'s parser; the
  same declared-symbol rules apply).
* **Binding.** `expr` is a data expression (A.2). The resulting array must have
  exactly as many axes as the symbol's declared `indices`. `axes` names, for
  each array axis in order, which declared index of the symbol it carries
  (default: declared order). E.g. `pi_h` declared `[n,i]`, data `tradesh[i,n]`
  ⇒ `"axes": ["i","n"]`. Scalar symbols bind to 0-d results or come from
  `scalars`.
* **Sizes.** The size of every index range (size symbol, P1 `range`) is inferred
  from bound array shapes; disagreement ⇒ case error `size_conflict`. A size
  symbol appearing in a formula takes its inferred value.
* **Definitions resolve automatically.** An unbound symbol that is the plain
  left side of exactly one result of a `definition` step (P1 “declared”
  definition: `X` or `X[n,…]` with its declared indices) is computed from that
  result's right side, recursively; cycles ⇒ `definition_cycle`. Any other
  unbound symbol ⇒ the result is `not_evaluable` with reason
  `missing_binding: <names>`.
* **Evaluation.** For a result `lhs = rhs`, evaluate both sides for every
  combination of its free indices (1-based positions in reports). `Sum`/
  `Product` over an index range are evaluated in vectorised numpy (no Python
  loop over elements). `Integral`, declared `function` calls, `Min`/`Max` over
  arrays that cannot be vectorised ⇒ `not_evaluable` with the reason.
  `gamma` = scipy gamma.
* **Masks.** `{"index": "n", "expr": …}` restricts index symbol `n` to the
  positions where the mask is non-zero — both where `n` is free and where it is
  a `Sum`/`Product` variable. Mask length must equal the index range size.
* **Residual.** `abs = |l − r|`; `rel = abs / max(|l|, |r|, floor)` with
  `floor = 1e-12 · max(1, max|l|, max|r|)` over the evaluated set. Non-finite
  value on either side at any evaluated position ⇒ `error` (`non_finite`, with
  the first such position).
* Result `pass` iff `max_rel ≤ tolerance.relative` (default `1e-6`), else `fail`.

```python
evaluate(doc: dict, case: dict, data: dict[str, np.ndarray], deadline: float = 120) -> REPORT
REPORT = {
  "case_id", "label",
  "status": "pass|fail|partial|error",   // pass: all evaluated results pass and none error;
                                          // fail: any fail; partial: no fail but some not_evaluable
  "counts": {"pass": n, "fail": n, "not_evaluable": n, "error": n},
  "sizes": {"N": 900},
  "bindings": [{"symbol", "expr", "axes", "shape", "sha256"}],   // sha256 of the float64 bytes
  "resolved_definitions": ["B_h", "K0_h"],
  "results": [{
     "step_id", "result_index", "paper_equation", "lhs", "rhs",
     "status": "pass|fail|not_evaluable|error",
     "evaluated": 900,                    // number of free-index combinations evaluated
     "max_abs", "max_rel", "median_rel",
     "worst": {"indices": {"n": 15}, "lhs": 1.0, "rhs": 1.1},     // null if not evaluated
     "reason": ""
  }],
  "seconds": 0.8,
  "errors": ["…"]                         // case-level problems (bad binding, size conflict, …)
}
```
* Case-level problems (unknown step id, binding to undeclared symbol, a symbol
  bound twice or both bound and in `scalars`, wrong number of axes, bad data expression, size conflict) ⇒ `status: "error"`,
  listed in `errors`, `results` for unaffected steps still reported when possible.
* Over the `deadline` (seconds) ⇒ remaining results `error` / `timeout`.
* **Performance:** N = 900 with the QSE-like set — gravity share
  `pi[n,i] = L[i]*(d[n,i]*w[i]/A[i])**(1-sigma)/Sum(L[k]*(d[n,k]*w[k]/A[k])**(1-sigma),(k,1,N))`,
  CES price index with a `Sum` over 900, and five pointwise equations — must
  evaluate in **< 5 s** total on one core.

### A.4 Single-point trace

```python
trace(spec: dict, scenarios: list[dict]) -> TRACE
spec = {
  "quantities": [{"id": "L", "label": "人口", "expr": "L", "unit": ""}],   // per scenario, data expr giving a vector
  "point": {"index": 465}                                  // 1-based position, or:
         | {"select": "argmax|argmin", "expr": "L", "scenario": "baseline", "mask": "Iwest==1"},
  "grid": {"shape": [30, 30], "order": "F"}               // optional: label position as (row, col), 1-based; F = column-major
}
scenarios = [{"id": "baseline", "label": "基准", "data": {...}}, ...]   // first scenario is the comparison base
TRACE = {"point": {"index": 465, "label": "(15,16)"},
         "rows": [{"id", "label", "unit", "values": {"baseline": x, …},
                   "change_pct": {"external": y, …}}],    // vs first scenario; null when base is 0
         "errors": []}
```
A quantity whose expression fails in one scenario gets `null` there and an
entry in `errors`; it never aborts the whole trace.

---

## B. `evaluation.py`

SQLite through `store` (same conventions as `derivation.py`: `store.db()`,
`store.encode/decode`, `store.uid()`, `store.now()`, `store.digest()`).
Validation problems raise `ValueError` with a readable message.

### B.1 Rubric

Rubrics are JSON files in `econlab/rubrics/` (seeded on `init()`, idempotent;
an edited file with a new `version` adds a new version, never rewrites an old
one). Researchers can save edited versions.

```jsonc
RUBRIC = {
  "id": "process_v1", "version": 1, "title": "过程导向复现评分（试行）",
  "kind": "process", "threshold": 80,
  "dimensions": [{
    "id": "assumptions", "title": "假设理解", "points": 15,
    "checkpoints": [{
      "id": "A1", "title": "主体、偏好与技术", "points": 5,
      "scopes": ["common"],              // subset of ["common","question"]; used in questions mode
      "criteria": "…", "full": "…", "half": "…", "zero": "…",
      "full_requires": []                // evidence kinds; full tier needs ≥1 cited item of one of these kinds
    }]
  }]
}
```
Rules (`rubric_validate`): ids unique (dimension ids and checkpoint ids across
the rubric); checkpoint points > 0 and multiples of 0.5; checkpoint points sum to
the dimension points; dimension points sum to 100; `scopes` non-empty;
`full_requires` ⊆ evidence kinds (B.3).

API: `rubric_get(rubric_id, version=None)` (latest if None),
`rubric_list()` (latest of each), `rubric_save(doc, actor, reason) -> doc`
(validated; version = previous max + 1).

### B.2 Evaluation basis (评价依据)

One per paper, versioned like derivation chains (`revision`, optimistic lock,
history with actor/reason).

```jsonc
BASIS = {
  "rubric": {"id": "process_v1", "version": 1},
  "mode": "single|questions",
  "common": {"description": "共用假设、模型、数据参数与基准均衡"},
  "questions": [{                        // empty in single mode
    "id": "Q1", "title": "外部贸易自由化", "weight": 40, "core": true,
    "dimensions": ["derivation", "counterfactual", "conclusions"],   // rubric dimensions scored for this question
    "description": "",
    "conclusions": [{"id": "Q1C1", "statement": "两国福利均上升", "weight": 50,
                     "target": "direction|direction_rank|value", "paper_ref": "表 1"}]
  }],
  "residual_cases": [CASE_WITH_SOURCE],    // §A.3 CASE + "sources"
  "traces": [TRACE_SPEC_WITH_SOURCE],      // §A.4 spec + "id","label","scenarios":[{"id","label","sources"}]
  "notes": ""
}
CASE_WITH_SOURCE = CASE + {"sources": [{"alias": "", "ref": "asset:<asset_id>|run:<run_id>"}]}
```
Rules: question ids unique; weights are numbers ≥ 0 summing to 100 (questions
mode, ≥1 question); conclusion weights within a question sum to 100 (or the list
is empty); `dimensions` ⊆ rubric dimension ids; in single mode `questions` is
empty; the rubric must exist; case/trace ids unique; a question with weight 0
is allowed (recorded, contributes nothing).

API: `basis_get(pid)` → `{"paper_id","revision","document","digest","confirmation"}`
(`revision` 0 with an empty single-mode default when none saved);
`basis_save(pid, doc, expected_revision, actor, reason)`;
`basis_confirm(pid, revision, reviewer, opinion)` → stores a confirmation bound
to the basis digest; `confirmation` is `null` or `{reviewer, opinion, created,
current: bool}` (`current` false once the basis changes).

### B.3 Submissions (what is being evaluated)

```jsonc
SUBMISSION = {
  "id", "paper_id", "kind": "internal|external", "label",
  "items": [ITEM], "meta": {}, "digest", "created"
}
ITEM = {"id": "p12", "kind": KIND, "title": "", "text": "", "latex": "",
        "section": "", "host_verified": false, "ref": {}}
KIND ∈ text equation table figure                      // narrative submitted by the author
     | assumption derivation_step coverage            // P1 chain content
     | experiment run result_file comparison code      // execution evidence
     | residual trace                                  // host-computed evidence
```
Rules: item ids unique, `[A-Za-z0-9_.:-]{1,80}`; kind valid; at least one item.
`host_verified` is **forced false** for kinds `text equation table figure` and
for `external` submissions. Submissions are immutable; the digest is over
items + meta.

API: `submission_save(pid, kind, label, items, meta=None) -> SUBMISSION`,
`submission_get(sid)`, `submission_list(pid)` (newest first, without items,
with `item_count`).

### B.4 Reviews

```python
review_record(sid, basis_doc, basis_revision, verdicts, conclusions, scope_status,
              reviewer: dict, raw: str = "") -> REVIEW
```
* `basis_doc` is the basis snapshot used (a confirmed paper basis, or an ad-hoc
  single-mode basis for an external calibration run, `basis_revision` 0).
* `scopes` = `["all"]` in single mode; `["common", *question ids]` in questions mode.
* Applicable checkpoints per scope: single mode — every checkpoint;
  questions mode — `common`: checkpoints whose `scopes` contain `"common"`;
  a question: checkpoints whose `scopes` contain `"question"` **and** whose
  dimension is in that question's `dimensions`.

```jsonc
VERDICT = {"checkpoint_id": "D2", "scope": "all|common|Q1",
           "tier": "full|half|zero|pending",
           "evidence": ["p12", "eq4"], "finding": "…",
           "severity": "blocking|major|minor|none",
           "repair": "…",                   // what to change; "" when full
           "targets": ["s3_03"]}            // item ids the repair applies to (may be [])
CONCLUSION = {"conclusion_id": "Q1C1",
              "direction": "consistent|inconsistent|pending|na",
              "ranking":   "consistent|inconsistent|pending|na",
              "magnitude": "consistent|inconsistent|pending|na",
              "evidence": [...], "note": ""}
SCOPE_STATUS = {"scope": "Q1", "status": "complete|partial|not_started", "note": ""}
```
Host normalisation (recorded per verdict in `adjustments`, never silent):
1. Exactly one verdict per (applicable checkpoint, scope); missing ⇒ inserted as
   `pending` with finding “审稿未给出判断” (`missing`); duplicates or
   non-applicable pairs ⇒ `ValueError`.
2. Evidence ids not in the submission are dropped (`unknown_evidence:<id>`).
3. A non-pending verdict with no remaining evidence ⇒ `pending` (`uncited`).
4. `full` whose checkpoint has `full_requires` and no cited item of a required
   kind with `host_verified` true ⇒ capped to `half` (`full_requires:<kinds>`).
   For `external` submissions this cap always applies to such checkpoints.
5. `targets` not in the submission are dropped.
Conclusions: one per basis conclusion (missing ⇒ all `pending`); unknown ids ⇒
`ValueError`. Scope status: one per question scope (missing ⇒ `partial`).

Stored: id, submission id+digest, basis snapshot+revision+digest, rubric id+version,
reviewer `{actor, model, session}`, normalised verdicts with `adjustments`,
conclusions, scope status, raw text, created. Reviews are immutable.

### B.5 Scoring (pure, deterministic)

```python
score(rubric, basis_doc, verdicts, conclusions, scope_status, gates: dict[str, bool|None]) -> SCORE
```
Tier factors: full 1, half 0.5, zero 0, pending 0.

* **Scope score** = Σ points·factor over applicable checkpoints / Σ applicable
  points × 100 (0 if no applicable points). Also per dimension:
  `{earned, applicable, pending_points}`.
* **Single mode**: `total` = the `all` scope score.
* **Questions mode**: `total = 0.3·common + 0.7·Σ_q (weight_q/100)·score_q`.
  A question whose status is `not_started` scores 0 but keeps its weight.
* `upper_bound` = total recomputed with every pending verdict as full.
* **Question status** reported: `pending_verification` if any pending verdict in
  its scope, else the reviewer's status.
* **Conclusion verdict**: blocking if `direction == "inconsistent"`;
  ranking/magnitude inconsistencies are recorded, not blocking (expert rule:
  direction must agree; ranking and magnitude are explained).
* **Pass** iff `total ≥ threshold` and every question with `core` true and
  weight > 0 has status `complete`, and there is no `blocking`-severity
  verdict, and no blocking conclusion, and no gate is `False` (`None` = not
  applicable). `reasons` lists every failed condition in Chinese.

```jsonc
SCORE = {"total": 53.0, "upper_bound": 61.0, "threshold": 80, "passed": false,
         "mode": "single", "scopes": [{"scope": "all", "title": "全文", "weight": null,
           "score": 53.0, "status": "partial",
           "dimensions": [{"id": "assumptions", "title": "假设理解", "earned": 15, "applicable": 15, "pending_points": 0}]}],
         "pending": [{"checkpoint_id", "scope", "points"}],
         "blocking": [{"checkpoint_id"|"conclusion_id", "scope", "finding"}],
         "gates": {"derivation": true}, "reasons": ["…"]}
```
Scores are rounded to 2 decimals only for display; comparisons use exact values.

### B.6 Adjudication, gates, calibration, report

* `adjudicate(review_id, checkpoint_id, scope, tier, reviewer, opinion)` —
  researcher's final tier for one verdict (latest wins; history kept;
  `pending` allowed). `review_get(review_id, gates=None)` returns the stored
  review plus `final_verdicts` (adjudications applied, each marked
  `adjudicated: {reviewer, opinion, created}` or null), `score` (reviewer tiers)
  and `final_score` (adjudicated tiers), both via `score()` with the given gates,
  and `stale: bool` (submission digest no longer exists, or — for a review made
  on a confirmed paper basis — the paper basis digest changed).
* `review_list(pid)` (newest first, summary only: id, submission label/kind,
  created, total, final total, passed).
* `reference_save(sid, scorer, dimensions: {dimension_id: points}, note)` —
  an expert's score for the same submission (dimension level; points within
  0..dimension points; latest per scorer wins).
  `calibration(review_id)` → per reference scorer:
  `{"scorer", "rows": [{"dimension", "reference", "review", "final", "delta_review", "delta_final"}],
    "total": {...}, "max_abs_delta": x}`. In single mode dimension points are
  `earned` of the `all` scope; in questions mode calibration is not defined
  (return `[]`).
* `evidence_save(pid, kind, label, payload, inputs_digest) -> id`,
  `evidence_get(id)`, `evidence_list(pid, kind=None)` — host-computed evidence
  records (`residual`, `trace`), newest first.
* `render_markdown(review_id, gates=None) -> str` — Chinese one-page evaluation
  report: header (paper, submission, rubric, reviewer, date, stale warning),
  total / upper bound / threshold / pass with reasons, per scope and dimension
  table, every checkpoint (tier in Chinese 满分/一半/零分/待核实, points,
  finding, evidence ids, repair, adjustments, adjudication), conclusions table
  (方向/排序/数值), pending list, calibration table when references exist.

---

## C. `docx_import.py`

```python
parse(content: bytes, *, drop_colors=("FF0000",), drop_mode="annotations") -> {
  "title": str,
  "items": [ITEM],            // §B.3 kinds text|equation|table|figure, host_verified false
  "dropped": [{"item_id", "text"}],   // runs removed because of their font colour (reviewer annotations)
  "stats": {"paragraphs", "equations_inline", "equations_display", "tables", "figures", "unconverted"}
}
```
* Reads `word/document.xml` with `zipfile` + `xml.etree` / `lxml`
  (python-docx optional). No network, no macros, no external entity resolution.
* Item ids: `p1, p2, …` paragraphs; `eq1, …` display equations
  (`m:oMathPara`, or a paragraph whose only content is one `m:oMath`);
  `t1, …` tables (text = rows joined by newline, cells by ` | `, inline math as
  `$…$`); `f1, …` figures (drawing/picture; text = alt text/description, title
  = following caption paragraph if its style or text starts with 图/Figure).
* `section` = text of the latest Heading/标题/Title-style paragraph; heading
  paragraphs are items of kind `text` with `title` = their text and `ref.level`.
* Inline `m:oMath` inside a text paragraph is rendered into `text` as `$…$`;
  display equations get `latex` (no delimiters) and `text` = `$$…$$`.
* **OMML → LaTeX** must cover: `m:r`/`m:t` (map Unicode math italic/bold
  letters to ASCII, Greek letters and common operators to LaTeX commands:
  α…ω, Α…Ω, ∑ ∏ ∫ ∞ ≤ ≥ ≠ ≈ × · ∂ ∇ ∈ → ⇒ ± − ′), `m:f` (`\frac`, also
  `type="lin"` → `a/b`), `m:sSub`, `m:sSup`, `m:sSubSup`, `m:sPre`, `m:rad`
  (with/without degree), `m:nary` (`\sum`/`\prod`/`\int`/other chr, with
  sub/sup, `m:subHide`/`m:supHide`), `m:d` (delimiters incl. `begChr`/`endChr`/
  `sepChr`, `\left( … \right)`), `m:func` + `m:fName`, `m:acc` (hat, tilde,
  bar, dot), `m:bar`, `m:limLow`, `m:limUpp`, `m:groupChr`, `m:box`,
  `m:borderBox`, `m:eqArr` (`\begin{aligned}` rows), `m:m` (`\begin{matrix}`),
  `m:sty` normal text → `\mathrm{}` for multi-letter runs, except standard
  operator names (`sin cos tan log ln exp max min lim det sup inf arg`) which
  become `\ln`, `\max`, … (also inside `m:fName`). `%` → `\%`.
* Paragraphs inside a table belong only to that table item; a figure's caption
  paragraph is consumed as the figure `title` (neither becomes a `text` item). Unknown elements:
  concatenate their converted children and count one `unconverted`.
* Coloured runs (`w:color` in `drop_colors`, case-insensitive) — reviewer marks.
  `drop_mode="annotations"` (default): reviewers colour both the passage they
  criticise and their bracketed comment, so only the comment goes — within each
  sequence of consecutive coloured leaves of a paragraph (text and math runs),
  the leaves lying wholly inside a bracketed span `（…）`/`(…)`/`【…】`.
  `drop_mode="runs"`: every coloured run is removed. Removed runs are recorded
  in `dropped`; afterwards remove now-empty bracket pairs `（）`, `()`, `【】`
  and collapse doubled spaces.
  (Changed 2026-12-02 after the expert sample showed the criticised `V_n`
  equation itself in red: removing it would hide the error being calibrated.)
* Empty paragraphs are skipped (they do not consume an id).


---

## D. P2.1 amendments (2026-12-02, review of P2 against the original requirements)

Frozen interface for the second round. Plan: `plans/…/复查_合并方案.md`.
Ownership: D.1 → `evaluation.py` (task E), D.2 → `equilibrium_check.py`
(task F), D.3 → new `code_map.py` (task G). Everything else (agent, workflow,
app, frontend, rubric JSON) is done separately. All existing tests must keep
passing; where an existing test pins behaviour that D changes, D wins and the
test is updated in the same task with a comment.

### D.1 `evaluation.py`

1. **Kinds.** Item kinds add `conclusion_check` and `code_map` (host kinds:
   `host_verified` allowed like `residual`). Evidence kinds (`evidence_save`,
   `evidence_list`) add `conclusion` and `code_map`. Both item kinds may appear
   in a rubric's `full_requires`.
2. **Default basis** uses rubric `{"id": "process_v2", "version": 1}` and has
   `"conclusion_checks": []`. A stored basis without `conclusion_checks` reads
   as `[]` (no rewrite of stored rows).
3. **Conclusion checks in the basis** (`conclusion_checks`, list, optional):
   ```jsonc
   CHECK = {"id": "chk_q1_welfare", "conclusion_id": "Q1C1", "label": "两国福利上升",
            "sources": [{"alias": "g", "ref": "asset:<id>|run:<id>"}],
            "define": [{"name": "V0", "expr": "g.realwage"}],          // optional, may be []
            "claims": [{"id": "west", "label": "西国", "expr": "g.cV_west/g.V_west-1",
                        "expect": "positive|negative|nonnegative|nonpositive",
                        "reduce": "all|share", "min_share": 0.5,       // min_share required iff share, 0 < x <= 1
                        "mask": "", "tolerance": 0}]}                  // mask / tolerance optional ("" / 0)
   ```
   Validation: ids unique together with residual case and trace ids, same id
   regex as residual cases; `conclusion_id` must be a conclusion of a question
   in this basis (so single mode cannot have checks); `sources` non-empty, each
   `ref` starting `asset:` or `run:`; ≥1 claim, claim ids unique within the
   check; `expr` non-empty string; `define` names match
   `[A-Za-z_][A-Za-z0-9_]*`; `tolerance` number ≥ 0.
4. **Weight-0 questions are background.** They have **no applicable
   checkpoints** (`review_record` treats verdicts for them like any other
   non-applicable pair). In `score()` they appear in `scopes` with
   `status: "background"`, `score: null`, `weight: 0`, `dimensions: []`; their
   conclusions are recorded but never blocking; a scope status given for them
   is accepted and ignored. They are not core-checked.
5. **`not_started`** questions: score 0 and upper bound 0, and their
   checkpoints are **not** added to `pending`; status stays `not_started`.
6. **Adjudication with severity.**
   `adjudicate(review_id, checkpoint_id, scope, tier, reviewer, opinion, severity=None)`.
   `severity` ∈ blocking/major/minor/none or None. None ⇒ `none` when `tier`
   is `full`, else the reviewer's severity. Stored (add the column with an
   `ALTER TABLE` migration when missing; old rows read as NULL ⇒ the None rule).
   `final_verdicts` carry the adjudicated `tier` **and** `severity`; the final
   score uses both (a cleared blocking no longer blocks).
7. **Conclusion and scope adjudication.**
   `adjudicate_conclusion(review_id, conclusion_id, direction, ranking, magnitude, reviewer, opinion)`
   and `adjudicate_scope(review_id, scope, status, reviewer, opinion)` (status
   complete/partial/not_started; scope must be a question of the review's
   basis; conclusion must be one of the review's conclusions). Latest wins,
   history kept. Both return the review like `adjudicate`. `review_get` adds
   `final_conclusions` and `final_scope_status` (every row has
   `adjudicated: {reviewer, opinion, created}` or null); `final_score` is
   computed from final verdicts, final conclusions and final scope status.
8. **Score additions** (both `score` and `final_score`):
   * each question scope with weight > 0 gets
     `conclusions: {"agreement": x, "judged": y}` — `agreement` = Σ weight of
     its conclusions judged consistent (direction consistent, and for target
     `direction_rank` also ranking consistent); `judged` = Σ weight of
     conclusions whose direction is not `pending` (both on the 0–100 weight
     scale). Questions without conclusions, the common scope and the single
     `all` scope get `conclusions: null`.
   * top level `coverage`: questions mode → `{"completed_weight": Σ weight of
     questions with status complete, "started_weight": Σ weight of questions
     whose status is not not_started, "total_weight": 100}` (background
     questions excluded); single mode → `null`.
   * top level `result_total: null` (result-oriented scoring is P4).
9. **Researcher sign-off (终审).**
   `signoff(review_id, decision, reviewer, opinion, gates=None)`; decision
   `accept|return`; reviewer non-empty. `accept` requires the final score with
   these gates to pass and the review not to be stale, else `ValueError`
   listing the reasons in Chinese. Stored with a digest over the final
   verdict tiers+severities, final conclusions, final scope status, the gates
   and the review's stale flag. `signoff_get(review_id, gates=None)` → latest
   `{decision, reviewer, opinion, created, current}` or None (`current` false
   when that digest no longer matches). `review_get(..., gates)` adds `signoff`
   (same shape); `review_list` rows add `signoff: {"decision", "current"} | null`
   (computed with gates None). `accepted_review(pid, gates=None)` → the newest
   review of an `internal` submission whose latest sign-off is a current
   `accept` (summary row as in `review_list`), or None.
10. **Repair log.** `repair_log_save(pid, review_id, kind, summary, targets, outcome)`
    (kind derivation/execution/report/other; targets list of str; summary and
    outcome text) → id; `repair_log_list(pid, review_id=None)` newest first,
    rows `{id, paper_id, review_id, kind, summary, targets, outcome, created}`.
11. **Report** (`render_markdown`) adds: sign-off line (or “尚未终审”);
    coverage line “已完成问题权重 x%，已开展 y%” in questions mode; per
    question conclusion agreement; background questions listed as
    “背景（不计分）”; final conclusions with their adjudication; a “返修记录”
    section from this review's repair log; the line “结果导向评分：未开展（P4）”.

### D.2 `equilibrium_check.conclusion_check`

```python
conclusion_check(spec: dict, data: dict, deadline: float = 60) -> CHECK_REPORT
```
`spec` = CHECK without `sources`; `data` = flat dict as for `data_eval`
(already aliased, e.g. `g.L`). Steps: evaluate `define` in order with
`data_eval` (results added to the namespace under their names); for each claim
evaluate `expr` (scalar or array); if `mask` is non-empty evaluate it (bool or
0/1 array broadcastable to the value's shape) and keep only masked elements.
Any non-finite kept element ⇒ claim `error`. Comparison per element with
`tolerance` t (default 0): positive `v > t`, negative `v < -t`, nonnegative
`v ≥ -t`, nonpositive `v ≤ t`. `reduce: all` ⇒ pass iff ≥1 kept element and
every kept element satisfies; `share` ⇒ pass iff ≥1 kept element and
satisfied/kept ≥ `min_share`.
```jsonc
CHECK_REPORT = {"check_id", "conclusion_id", "label",
  "status": "consistent|inconsistent|error",   // error if any claim errors or a define fails; else inconsistent if any claim fails
  "claims": [{"id","label","expr","expect","reduce","status": "pass|fail|error",
              "size": n, "satisfied": k, "share": k/n or null, "min": x|null, "max": x|null,
              "value": x|null,                   // the scalar when size == 1
              "error": ""}],
  "errors": []}                                  // define failures etc.; never raises for data problems
```
Invalid spec structure (missing claims, bad expect/reduce, share without
min_share) ⇒ `ValueError`. Deadline exceeded ⇒ remaining claims `error`
“超时”. Must reuse `data_eval` (same whitelist; no new evaluator).

### D.3 `code_map.py` (new, pure, no DB)

```python
index(files: dict[str, str]) -> list[UNIT]
UNIT = {"file", "name", "kind": "function|class|method|script", "start", "end"}   // 1-based inclusive lines
```
* `.py`: `ast` — top-level functions (`function`), classes (`class`), methods
  (`method`, name `Class.method`), nested functions (`function`, name
  `outer.inner`); `end` = `end_lineno`. Syntax error ⇒ one `script` unit for
  the whole file.
* `.m`: MATLAB/Octave. `function` declarations (any signature form:
  `function f`, `function y = f(x)`, `function [a,b] = f(x)`); block end found
  by counting block keywords (`if for parfor while switch try function
  classdef methods properties events enumeration spmd`) against `end` used as a
  statement keyword, ignoring `%` line comments, `%{ … %}` block comments,
  `...` continuation comments, string literals ('…' and "…"; a `'` directly
  after an identifier, digit, `)`, `]`, `}`, `.` or another `'` is the transpose
  operator, not a string), and `end` inside `()`/`{}`/`[]` (`x(end)`,
  `a(2:end,:)`). Files whose functions have no closing `end`: a function ends
  on the last non-blank line before the next `function` line (or file end).
  Nested functions get `outer.inner`. Code before the first function that is
  not blank/comment ⇒ a `script` unit from its first to its last code line.
* Any other extension ⇒ one `script` unit for the whole file (name = file).
  Empty / whitespace-only files ⇒ no units. Units sorted by (file, start).

```python
validate(mapping: list[dict], files: dict[str, str], max_lines: int = 60) -> MAP_REPORT
mapping entry = {"step_id", "file", "start", "end", "note"}   // note optional
MAP_REPORT = {"entries": [{"step_id","file","start","end","note","unit": "name or ''",
                           "status": "ok|error","error": "","truncated": bool,
                           "snippet": "  12| code\n  13| …"}],
              "ok": n, "errors": n}
```
Errors (entry kept with `status: error`, empty snippet, Chinese message):
unknown file; non-integer bounds (bool is not an integer); `start < 1`,
`end < start`, `end` beyond the file's line count. Snippet = lines start..end,
each `f"{n:>{w}}| {line}"` with w = max(4, digits of the file's line count),
joined by `\n`, cut to the first `max_lines` lines (`truncated: true`).
`unit` = name of the innermost unit fully containing the range, else of the
innermost unit containing `start`, else `''`.
`numbered(text, start, end) -> str` is the snippet helper (no truncation).
Performance: index + validate of 20 files × 2,000 lines < 1 s.
