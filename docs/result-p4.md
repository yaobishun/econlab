# P4 interface: result-oriented replication (结果导向复现)

Status: frozen interface for P4 (2026-12-03). Builds on `docs/derivation-p1.md`
and `docs/evaluation-p2.md` (§A–§D). Plan: `plans/…/P4_合并方案.md` (outside repo).

Goal: the experts' 《复现评价标准》 §三 — answer the source paper's research
questions with **another reasonable model**, and score it on
可比 20 / 模型与求解有效 30 / 结论证据 30 / 机制与边界 20. The result total is the
weighted average of per-question result scores (**no 30 % common part**); the
“结论证据” dimension is first judged **per conclusion** and weighted by the
conclusion weights. Process and result totals are reported side by side.

A **study** (研究) = one alternative model applied to the paper's questions. The
host — never the agent — runs the model, substitutes the model's own
equations into its own solution, evaluates every conclusion on the model's real
outputs, evaluates the same model-free claims on the original model's data, runs
sensitivity variants, and certifies that the model is not the original one.

| Part | Module | Owner task |
|---|---|---|
| E.1 | `econlab/evaluation.py` — result-kind rubrics and scoring, study-sourced reviews, report | K |
| E.2 | `econlab/result_study.py` (new) + additive `derivation.apply_patch` | L |
| E.3 | `econlab/rubrics/result_v1.json` (content: `tests/fixture_result_rubric.json`) | integration (not K/L) |

Agent prompts, the controller, `app.py`, the frontend and `workflow.py` are done
separately and must not be touched by K or L. All existing tests must keep
passing.

---

## E.1 `evaluation.py` (task K)

1. **Rubric kinds.** `kind` ∈ `process`, `result` (ValueError otherwise; the
   shipped `process_v1/v2` are `process`). Checkpoint `scopes` ⊆
   `common`, `question`, `conclusion`. In a **result** rubric every checkpoint's
   `scopes` is exactly `["question"]` or `["conclusion"]`; in a **process** rubric
   `conclusion` is not allowed. Optional top-level boolean `conclusion_blocks`
   (default `true` for process, `false` for result; non-boolean ⇒ ValueError).
   The rubric file `econlab/rubrics/result_v1.json` will be added later with
   exactly the content of `tests/fixture_result_rubric.json`; `init()` must seed
   it like the others.
2. **Item kinds.** Add host kinds `provenance`, `indicator_compare`,
   `robustness` (`host_verified` allowed like `residual`; forced false in
   external submissions as for every kind). They may appear in `full_requires`.
3. **Basis with a result rubric.** Same BASIS shape. Additional rules:
   `residual_cases`, `traces`, `conclusion_checks` must be empty (a study keeps
   its own); everything else as for process (weights, conclusion weights,
   dimensions ⊆ rubric dimension ids, single mode ⇒ no questions).
4. **Applicable checkpoints, result rubric.**
   * single mode: scope `all`, every checkpoint (conclusion-scoped ones judged once at `all`).
   * questions mode: **no `common` scope**. For each question with weight > 0:
     checkpoints with scope `question` whose dimension ∈ `q.dimensions` at scope
     `q.id`; checkpoints with scope `conclusion` whose dimension ∈ `q.dimensions`:
     if `q.conclusions` is non-empty, one per conclusion at scope
     **`"<qid>:<cid>"`** (e.g. `Q1:Q1C1`), else at scope `q.id`.
     Weight-0 questions are background (nothing applicable), as in §D.1.4.
   `review_record` normalisation (missing ⇒ pending, non-applicable ⇒ ValueError, …)
   works on these pairs unchanged. Scope status stays one per question.
5. **Score, result rubric** (`score()` — process rubrics unchanged):
   * question score = Σ over its question-scoped checkpoints `points·factor`
     + Σ over its conclusion-scoped checkpoints Σ_c `(w_c/100)·points·factor(tier at "<qid>:<c>")`,
     divided by the applicable points (each checkpoint counted once at full
     `points`) × 100. `dimensions` rows aggregate the same way
     (`earned`, `applicable`, `pending_points` with the `w_c/100` weighting).
   * `pending` entries for a conclusion sub-scope: `{"scope": "Q1:Q1C1", "checkpoint_id", "points": points·w_c/100}`.
   * a verdict with severity `blocking` at any (sub)scope blocks (`blocking`
     entry keeps the sub-scope string).
   * question scope rows add `conclusion_scores`:
     `[{"conclusion_id","weight","earned","applicable","pending_points"}]` — over the
     conclusion-scoped checkpoints of that conclusion, **unweighted** (applicable =
     Σ their points). `null` for process rubrics, single mode and questions without conclusions.
   * `total = Σ_q (weight_q/100)·score_q`, `upper_bound` analogous (pending as full);
     `not_started` ⇒ 0 / 0 and its (sub)scope checkpoints are not added to `pending`.
     Single mode: `total` = the `all` score.
   * conclusion `direction == "inconsistent"` adds a blocking entry **only when
     the rubric's `conclusion_blocks` is true** (process default). The
     `conclusions` agreement summary is computed as before either way.
   * `SCORE` adds `"kind": rubric kind` (process scores too). `result_total` stays `null`.
   * Core-question, threshold, gates and reasons rules are unchanged.
6. **Study-sourced reviews.**
   `review_record(sid, basis_doc, basis_revision, verdicts, conclusions, scope_status, reviewer, raw='', basis_source=None)`.
   * `basis_source=None` ⇒ exactly the current behaviour.
   * `basis_source="study:<study_id>"` ⇒ import `result_study` lazily and call
     `result_study.review_basis(study_id, basis_revision)` →
     `{"paper_id","basis","digest","confirmed"}` (raises ValueError when unknown).
     Require `paper_id` = the submission's paper, `confirmed` true,
     `basis_revision ≥ 1` and `_digest(basis_doc) == _digest(basis)`; else
     ValueError (Chinese message). Store `basis_digest` = the returned `digest`,
     `basis_confirmed` 1, and the source (new column `basis_source TEXT`, added by
     `ALTER TABLE` when missing; old rows NULL).
   * Any other `basis_source` value ⇒ ValueError.
   * `_review_get`: for a study-sourced review `stale` = submission missing or
     `result_study.current_digest(study_id)` (None when the study no longer
     exists) ≠ stored `basis_digest`. The paper-basis comparison is **not** applied to them.
   * `review_get` adds `basis_source` (None for paper reviews) and `rubric_kind`.
7. **Listing and acceptance by track.**
   `review_list(pid, kind=None, basis_source=None)` — rows add `rubric_kind`,
   `basis_source`; optional filters. `accepted_review(pid, gates=None, kind='process', basis_source=None)`
   — only reviews whose rubric kind is `kind` (and source when given). The default
   therefore never returns a result review.
8. **Repair log kinds** add `model`, `solver`, `mapping`.
9. **Report.** `render_markdown(review_id, gates=None, companion=None)`.
   * result rubric: title `# 结果导向复现评价报告`; the 30 %/70 % sentence is
     replaced by “结果总分为各问题结果分按权重的加权平均（无公共部分）；结论证据维度先逐条结论评价，再按结论权重汇总。未开展的问题按 0 分计入。”;
     a section `## 逐条结论得分` (question, conclusion id + statement, weight,
     earned/applicable from `conclusion_scores`); conclusion sub-scopes are
     labelled `Q1 · 结论 Q1C1` in the checkpoint table; the conclusion table keeps
     方向/排序/数值 and notes “跨模型方向不一致不自动否决，由审稿与研究员据证据判断” when `conclusion_blocks` is false.
   * the line `结果导向评分：未开展（P4）` is replaced. For a process review:
     `companion` None ⇒ `结果导向评分：未开展`; else
     `结果导向评分：{label}，审稿 {total} 分，最终 {final_total} 分，{达标|未达标}，{终审状态}` (numbers formatted like report cells: at most 2 decimals, trailing zeros stripped — 63.0 → 63, 82.50 → 82.5).
     For a result review the same line reads `过程导向评分：…` (None ⇒ `过程导向评分：尚无有效评审`).
     `companion` = a `review_list` row plus optional `label`; 终审状态 =
     `已终审` (signoff accept and current) / `终审已失效` / `尚未终审`.
   * repair kinds in Chinese: model 模型, solver 求解器, mapping 映射.

Acceptance: `econlab/tests/test_result_scoring.py` (given). Add your own extra
tests in `econlab/tests/test_result_scoring_extra.py`.

---

## E.2 `result_study.py` (task L)

SQLite through `store` (`store.db()` has `PRAGMA foreign_keys=ON`), conventions
as `evaluation.py` (ValueError with a readable Chinese message on bad input,
optimistic revisions, immutable history). `init()` idempotent.

### E.2.1 Tables (all cascade from `papers` / `result_studies`)

`result_studies(id, paper_id, title, created, updated)`,
`result_study_history(study_id, revision, document, digest, actor, reason, created)`,
`result_confirmations(study_id, revision, digest, reviewer, opinion, created)`,
`result_derivations(study_id, revision, document, digest, verification, actor, reason, created)`,
`result_solvers(study_id, revision, code, digest, actor, reason, created)`,
`result_runs(id, study_id, scenario, variant, solver_revision, solver_digest, request_digest, request, status, result, created)`,
`result_evidence(id, study_id, kind, label, payload, inputs_digest, created)`,
`result_knowledge(id, study_id, paper_id, method_id, review_id, applicability, boundary, summary, reviewer, created)`.

### E.2.2 Study document

```jsonc
STUDY = {
  "rubric": {"id": "result_v1", "version": 1},
  "source": {"basis_revision": 4, "basis_digest": "…"},       // process basis the cards came from (0 / "" if none)
  "model": {
    "origin": "library|new", "name": "…", "summary": "…",
    "method_id": "",            // library: a method in the catalog; new: ""
    "source_paper_id": "",      // library: the method's source paper (optional); new: ""
    "changes": [{"aspect": "preferences|technology|market|mobility|geography|trade|other",
                 "original": "…", "alternative": "…", "why": "…"}],      // ≥ 1, alternative non-empty
    "input_assets": ["<asset id>"],   // files the solver may read (copied into each run dir)
    "comparability_note": ""
  },
  "scenarios": [{"id": "base", "label": "基准", "parameters": {…}}],     // ≥ 1; first = baseline
  "variants":  [{"id": "sigma4", "label": "σ=4", "parameters": {…}}],    // sensitivity; may be []
  "indicators": [{
    "id": "dW_ext_west",                       // [A-Za-z_][A-Za-z0-9_]{0,63}, unique
    "label": "外部自由化：西国福利变化", "unit": "%", "definition": "…",
    "alt": {"sources": [{"alias": "b", "scenario": "base"}, {"alias": "s", "scenario": "ext"}],
            "expr": "100*(s.U/b.U-1)"} ,           // null iff comparability == "unavailable"
    "original": {"sources": [{"alias": "g", "ref": "asset:<id>|run:<id>"}],
                 "define": [{"name": "x", "expr": "…"}], "expr": "…"},      // or null
    "paper_value": {"value": 0.26, "ref": "表 1"},                            // or null
    "comparability": "same|proxy|unavailable", "note": ""
  }],
  "cards": [{
    "question_id": "Q1", "title": "外部贸易自由化", "weight": 40, "core": true,
    "object": "研究对象", "shock": "政策冲击（经济含义、方向、幅度）",
    "scenarios": ["ext"],                   // scenario ids implementing the shock; [] = not addressed
    "indicators": ["dW_ext_west"],
    "conclusions": [{"id": "Q1C1", "statement": "…", "weight": 100,
                     "target": "direction|direction_rank|value", "paper_ref": "表 1",
                     "claims": [CLAIM]}]
  }],
  "residual_cases": [CASE],                 // §A.3 CASE with "sources": [{"alias", "scenario", "variant": ""}]
  "notes": ""
}
CLAIM = {"id","label","expr","expect","reduce","min_share"?,"mask"?,"tolerance"?}   // §D.1.3 claim
```

Validation (`save`) — every violation ⇒ ValueError:
* all keys present with the types above; ids `[A-Za-z0-9_.-]{1,64}` for scenarios,
  variants, residual cases, conclusions, claims; scenario/variant ids unique
  (together); question ids unique.
* `rubric` refers to an existing rubric row (`evaluation_rubrics`, any kind).
* `model.origin` ∈ library/new; `name` non-empty; `changes` ≥ 1 with valid
  `aspect` and non-empty `alternative`. library ⇒ `method_id` exists in `methods`;
  new ⇒ `method_id == "" and source_paper_id == ""`.
* `input_assets`: each an asset of the study's paper or of `model.source_paper_id`,
  role `data` or `code` (a `reference` asset ⇒ ValueError “参考答案不能进入替代模型的运行目录”).
* indicator `alt` is null iff `comparability == "unavailable"`; alt/original
  sources non-empty, aliases identifiers unique within the list, alt `scenario`
  ids exist, original `ref` starts with `asset:` or `run:`; `expr` non-empty.
* cards: weights 0…100 summing to 100; conclusion weights per card sum to 100
  when the list is non-empty; `scenarios` ⊆ scenario ids; `indicators` ⊆ indicator
  ids; conclusion ids unique across the study; claims valid per §D.1.3 and
  `expr` parses with Python `ast` and every `Name` is an indicator id or one of
  the data-expression functions (`exp log sqrt abs T diag sum geomean`).
* residual case: §A.3 structure (id, label, steps list, bindings, …) plus
  `sources` with existing scenario ids and `variant` "" or an existing variant id.

### E.2.3 API

```python
init()
create(pid, title, actor) -> STUDY_VIEW            # revision 0, document None
get(sid) -> STUDY_VIEW
list(pid) -> [summary]                             # newest first: id,title,revision,confirmed(bool current),model name/origin,updated
save(sid, doc, expected_revision, actor, reason) -> STUDY_VIEW
history(sid) -> [{revision,digest,actor,reason,created}]
confirm(sid, revision, reviewer, opinion) -> STUDY_VIEW   # revision must be current; bound to its digest
delete(sid)
current_digest(sid) -> str | None                  # digest of the latest revision; None if study unknown or no revision
review_basis(sid, revision) -> {"paper_id","basis","digest","confirmed"}
evaluation_basis(doc, dimension_ids) -> BASIS      # pure
STUDY_VIEW = {id, paper_id, title, revision, document, digest, confirmation: null|{reviewer,opinion,created,current},
              derivation: null|DERIVATION_RECORD, solver: null|{revision,code,digest,actor,reason,created},
              runs: [current run summaries], created, updated}
```
`evaluation_basis(doc, dims)` = `{"rubric": doc.rubric, "mode": "questions",
"common": {"description": model.name + "：" + model.summary},
"questions": [{"id": question_id, "title", "weight", "core", "dimensions": dims,
"description": "研究对象：…\n政策冲击：…", "conclusions": [{id, statement, weight, target, paper_ref}]}],
"residual_cases": [], "traces": [], "conclusion_checks": [], "notes": doc.notes}`.
`review_basis` uses the rubric's dimension ids (`evaluation.rubric_get`);
`confirmed` = a confirmation exists whose digest equals that revision's digest.

**Alternative-model derivation chain** (P1 document format):
```python
derivation_save(sid, doc, expected_revision, actor, reason) -> DERIVATION_RECORD
derivation_patch(sid, changes, expected_revision, actor, reason) -> DERIVATION_RECORD   # derivation.PATCH semantics
derivation_get(sid) -> DERIVATION_RECORD | None
DERIVATION_RECORD = {revision, document, digest, verification, gate, actor, reason, created}
GATE = {"passed": bool, "blocking": [{"code","step_id","message"}], "unreviewed": [step ids], "counts": {...}}
```
* Shape checked against `derivation.SCHEMA`; verified with
  `derivation.verify(doc, derivation.lemma_lookup)`. Evidence refs are kept as
  given (no page validation; the model is the agent's own). The model's own
  equations go in `paper_equations` (labels such as `(M1)`); they have no paper
  evidence, so document-level issues with code `missing_evidence` are moved from
  `verification.issues` to `verification.ignored_issues` before storing.
* Add to `derivation.py` a **pure** `apply_patch(doc, changes) -> new doc`
  (exactly the add/update/upsert/remove logic and errors of `derivation.patch`,
  without saving); `derivation.patch` must call it (behaviour unchanged, all
  derivation tests pass).
* GATE passes iff `verification.issues` empty, no step status
  `invalid`/`failed`, no `upstream_issue`, ≥ 1 step of type `equilibrium`, and
  every `paper_equations` entry with `in_scope` true has a non-null
  `covered_by` in `verification.equations`. `needs_review` steps do not block;
  they are listed in `unreviewed`.

**Solver and runs**
```python
solver_save(sid, code, actor, reason) -> {revision, digest, ...}
    # Python source that parses and defines a top-level `def run(request, workdir)`; else ValueError
run(sid, pairs=None, executor=None, timeout=900, progress=None) -> [RUN]
    # pairs: list of (scenario_id, variant_id or "") ; None = every scenario × ("" + every variant)
missing_runs(sid) -> [(scenario, variant)]   # pairs without a passed current run
current_runs(sid) -> {(scenario, variant): RUN}   # latest run per pair whose solver revision is current
                                                  # and whose request digest matches the current document
RUN = {id, scenario, variant, status: "passed|failed", error, solver_revision, created, outputs?: {...}}
```
* Requires a saved document and solver. For each pair: `rid = store.uid()`,
  `root = store.DATA/'runs'/rid`; copy every `input_assets` file to
  `root/data/<basename of asset name>` (duplicate basenames ⇒ prefix the asset
  id); re-check roles (never copy `reference`). Write `tool.py` = solver code and
  `request.json` = `{"scenario": id, "variant": vid, "parameters": {**scenario.parameters, **variant.parameters}}`.
  Command: `[sys.executable, "-I", "-c", HOST]` with HOST as in `runner.execute`
  (imports `tool.run`, writes `result.json`).
* `executor(root, command, env, timeout) -> {"exitCode", "stdout", "stderr"}`.
  Default: `sandbox_runtime.Command(root).execute(command, env, timeout)`
  (workspace-write, no network). Tests inject a subprocess executor.
* Outputs: `runner.jsonable` of `result.json`; a non-zero exit, missing or
  invalid `result.json` ⇒ `failed` with `error` and stdout/stderr tails kept in
  the stored result. Stored request digest = digest of the request JSON.

**Host evidence**
```python
compute_evidence(sid, progress=None) -> [evidence ids]
evidence_save(sid, kind, label, payload, inputs_digest) -> id     # kinds: provenance residual indicator_compare robustness code_map
evidence_list(sid, kind=None) -> [rows newest first]               # rows: id,kind,label,payload,inputs_digest,created
current_evidence(sid) -> {"provenance": row|None, "residual": [{"spec_id","label","evidence","stale"}],
                          "indicator_compare": row|None, "robustness": row|None, "code_map": row|None}
code_map_digest(sid) -> str      # over the derivation step digests of equilibrium/algorithm/counterfactual steps + solver digest
gates(sid) -> {"non_original": bool, "alt_derivation": bool, "alt_residuals": bool|None, "runs": bool}
state_digest(sid) -> str         # study digest, derivation digest, solver digest, current run ids+status, evidence ids
```
* **provenance** payload `{"status": "pass|fail", "origin", "method_id", "checks": [{"id","label","status": "pass|fail|warn|na","detail"}]}`,
  checks: `not_source_method` (library: method not linked to the study's paper
  via `method_sources`; new: na), `distinct_identity` (library: method
  `identity` differs from every method linked to the paper; new: na),
  `source_gate` (library with source paper: that paper's `derivation.gate`
  passed ⇒ pass else **warn**; otherwise na), `structural_change` (≥ 1 change
  whose aspect is not `other` ⇒ pass else fail), `inputs` (no reference asset
  ⇒ pass), `no_reference_names` (solver code contains none of the file names
  of the paper's `reference` assets ⇒ pass else warn). `status` fail iff a check fails.
* **residual** — one record per case: sources resolved to `current_runs`
  outputs (aliased); missing run ⇒ report `status: "error"`, error “缺少运行：…”.
  Otherwise `equilibrium_check.evaluate(study derivation document, case without sources, data)`.
* **indicator_compare** — one record: for each indicator evaluate `alt` on the
  variant-"" runs and `original` (assets of the study's paper only, loaded with
  `equilibrium_check.load`; `run:` refs from the `runs` table of that paper, as
  `evaluation_agent._source_data` does) after its `define`s, with `data_eval`.
  `{"indicators": [{"id","label","unit","comparability","paper_value",
  "alt": SIDE|null, "original": SIDE|null, "ratio": alt/original (both scalar and original ≠ 0) | null,
  "sign_agree": bool|null (both scalar; sign(alt)==sign(original))}],
  "conclusions": [{"conclusion_id","question_id","alt": CHECK_REPORT,"original": CHECK_REPORT|null,"agree": bool|null}]}`
  with `SIDE = {"value": scalar|null, "size", "min", "max", "error": ""}`. Claims
  are evaluated with `equilibrium_check.conclusion_check({"id": cid, "conclusion_id": cid, "label": statement, "define": [], "claims": claims}, {indicator id: value})`
  on each side (original side only if every indicator it names has an original);
  `agree` = both statuses not `error` and equal.
* **robustness** — one record when variants exist:
  `{"baseline": {cid: status}, "variants": [{"id","label","conclusions": {cid: status}}],
  "conclusions": [{"conclusion_id","holds": k,"total": n,"share": k/n}]}`
  (status from the alt claims on that variant's runs; `holds` counts `consistent`).
* inputs digests change when the document, derivation, solver, the runs used or
  the original source files change; `current_evidence` only returns rows whose
  digest matches the current inputs (`stale` true when an older row exists).
* `gates`: `non_original` = current provenance passes; `alt_derivation` = derivation
  gate passed; `alt_residuals` = None with no cases, else every case current
  and `pass` (or `partial` with ≥ 1 passing result); `runs` = every scenario has a
  passed current variant-"" run. Missing evidence ⇒ False.

**Knowledge write-back**
```python
knowledge_save(sid, review_id, applicability, boundary, summary, reviewer) -> id   # texts; reviewer non-empty
knowledge_list(paper_id=None, method_id=None) -> [rows newest first]               # method_id = study.model.method_id
```

Performance: validation of a 50-indicator study < 0.2 s; `compute_evidence`
on 900-element outputs with 10 indicators, 3 variants < 3 s (excluding runs).

Acceptance: `econlab/tests/test_result_study.py` (given). Add your own extra
tests in `econlab/tests/test_result_study_extra.py`.
