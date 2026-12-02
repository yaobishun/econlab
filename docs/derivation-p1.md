# P1 interface: verifiable derivation chains

Status: frozen interface for P1 (2026-12-01). Plan: `plans/2026-12-01_推导验证与复现评分/最终方案.md` (outside repo).

Goal: before any solver is prepared or data is run, the agent must produce a
**structured derivation chain** from the paper's assumptions to every in-scope
numbered equation. The host machine-checks every step it can (SymPy, numeric
probes, invariants), routes the rest to human review, and only opens the data
stage when the **derivation gate** passes. Economists may cite **verified
lemmas** (generic two-good CD/CES, Fréchet), but every paper equation must still
be derived from the lemma through an explicit `lemma_instance` step.

Ownership: `derivation.py`, `derivation_verifier.py`, `lemmas_seed.json` loading,
and their unit tests are the standalone backend (implemented to this spec).
Workflow/engine/app/frontend integration is done separately and must not be
touched by the backend task.

---

## 1. Expression language (machine-readable math)

Every machine-checked formula is a string in a restricted Python/SymPy syntax:

* Names must be declared in the document's `symbols` (or bound by a `Sum`,
  `Product`, `Integral` limit tuple). Undeclared name ⇒ `undeclared_symbol`.
* Indexed symbols are written `w[n]`, `d[n,i]`; the number of indices must equal
  the declared `indices` length (`index_arity`). A scalar may not be indexed and
  an indexed symbol may not appear bare.
* Allowed operators: `+ - * / **`, unary minus, parentheses, numeric literals
  (int/float), `Rational(a,b)`.
* Allowed functions: `exp log sqrt gamma Abs Min Max Sum Product Integral`,
  constants `oo pi E`. `Sum(expr,(k,1,N))`, `Product(expr,(k,1,N))`,
  `Integral(expr,(x,a,b))` — the limit variable must be a declared `index`
  (Sum/Product) or any declared or fresh-free name declared with role
  `variable` (Integral).
* Declared `function` symbols may be called: `F(z)` (arity = len(indices)).
* Economists reuse names: a **declared** symbol shadows a built-in constant of
  the same name (`pi` as a trade share, `E` as expenditure) and a built-in
  function name when used bare (`gamma` as a parameter). A call `gamma(x)`
  resolves to the built-in unless that name is declared with role `function`.
* Anything else (attribute access, subscripts on calls, lambdas, comprehensions,
  keywords, strings, dunder names, `__import__`, `eval`, …) ⇒ `parse_error`.
  **Parsing must never call `eval`, `exec`, `sympify` or `parse_expr` on the raw
  string**: walk a Python `ast` with a whitelist and build SymPy objects directly.

Free indices of an expression = index symbols appearing in `Indexed` arguments,
minus those bound by an enclosing `Sum`/`Product`. For every equation
(`results`, assumption `formulas`) free(lhs) must equal free(rhs), except that a
side with **no** free indices is allowed (broadcast scalar, e.g. `P[n] = 1`).
Violation ⇒ `index_mismatch`.

## 2. Document

All keys below are always present (strict JSON schema; unused ⇒ `""`, `[]`, `0`).

```jsonc
{
  "scope": {"sections": ["3", "4", "5.1"], "notes": ""},
  "paper_equations": [
    {"label": "(9)", "section": "3", "latex": "\\pi_{ni}=...", "in_scope": true,
     "evidence": [REF]}
  ],
  "symbols": [
    {"name": "w", "latex": "w_n", "meaning": "nominal wage",
     "role": "parameter|exogenous|endogenous|definition|multiplier|index|size|variable|function|constant",
     "domain": "positive|nonnegative|real|unit_interval|gt_one|positive_integer",
     "indices": ["n"],        // index symbol names; [] = scalar; for functions: argument placeholders
     "range": "",             // index symbols only: the size symbol, e.g. "N"
     "section": "3", "note": ""}
  ],
  "assumptions": [
    {"id": "A1", "category": "agents|preferences|technology|markets|mobility|other",
     "statement": "…", "latex": "…", "formulas": [EQ],
     "origin": "paper_explicit|paper_implicit|ai_supplement", "evidence": [REF]}
  ],
  "steps": [STEP],
  "notes": ""
}
REF = {"page": 7, "quote": "≥8 chars", "asset_id": ""}
EQ  = {"lhs": "expr", "rhs": "expr"}
```

Symbol names are unique; a letter that changes meaning in another section must
be registered under a new name (e.g. `alpha_h`) with the same `latex`.

### STEP

```jsonc
{
  "id": "s09", "section": "3",
  "type": "definition|optimization|algebra|lemma_instance|equilibrium|algorithm|counterfactual",
  "title": "Trade share", "premises": ["A2", "s05", "s08"],
  "paper_equation": "(9)",           // "" for AI-supplied intermediate steps
  "origin": "paper_explicit|paper_implicit|ai_supplement",
  "evidence": [REF],
  "operation": "substitute (8) and (4) into the expenditure share",
  "explanation": "economic reasoning, markdown + $LaTeX$",
  "intermediate_latex": ["…"],       // displayed intermediate expressions
  "result_latex": "\\pi_{ni} = …",
  "results": [EQ],                   // machine-readable results of this step
  "checks": [CHECK],
  "uncheckable_reason": "",          // required when a checkable type has no checks
  "detail": {
    "defines": [], "objective_latex": "", "choice_variables": [], "constraints_latex": [],
    "lagrangian_latex": "", "focs_latex": [], "multiplier_elimination_latex": [], "solution_latex": "",
    "lemma_id": "", "lemma_revision": 0, "generalization": "",
    "unknowns": [], "equations": [], "numeraire": "", "existence_conditions_latex": [],
    "why_numeric": "", "iteration_latex": [], "damping": "", "stopping_rule": "",
    "hat_definitions_latex": [], "welfare_cross_check": ""
  }
}
```

Required fields by type (missing ⇒ `missing_field`, with the field path):

| type | required non-empty |
|---|---|
| definition | `results` or `detail.defines` |
| optimization | `detail.objective_latex`, `choice_variables`, `constraints_latex` (≥1, or `["none"]` for unconstrained), `lagrangian_latex`, `focs_latex` (≥ len(choice_variables)), `multiplier_elimination_latex` (≥1 if constrained), `solution_latex`, `results`; **≥1 check of kind `optimization`** whose `choice_variables` equal `detail.choice_variables` |
| algebra | `operation`, `results`; checks or `uncheckable_reason` |
| lemma_instance | `detail.lemma_id`, `lemma_revision ≥1`, `generalization`, `results`; checks or `uncheckable_reason`; the lemma must be **approved at that revision** (`lemma_unapproved`) |
| equilibrium | `detail.unknowns`, `detail.equations` (step ids ⊆ premises), `numeraire`, `existence_conditions_latex` |
| algorithm | `why_numeric`, `iteration_latex`, `stopping_rule` |
| counterfactual | `hat_definitions_latex`, `results`; checks or `uncheckable_reason` |

Graph rules:
* ids unique across assumptions and steps (`duplicate_id`); premises exist
  (`unknown_premise`); acyclic (`cycle`).
* A step is **grounded** if every premise is an assumption or a grounded step;
  a step with no premises is grounded only if its type is `definition` or
  `lemma_instance` (`ungrounded`).
* `detail.defines` names are declared symbols and unique across all steps
  (`redefined_symbol`).
* `paper_explicit` steps/assumptions/equations need ≥1 evidence (`missing_evidence`).
* Every `in_scope` paper equation must be the `paper_equation` of a grounded
  step (`uncovered_equation`); a step may not cite an unknown label
  (`unknown_equation`). Every scope section needs ≥1 step (`empty_section`).

## 3. Checks

```jsonc
CHECK = {
  "kind": "identity|numeric|solve|optimization|homogeneity",
  "result_index": 0,                       // which step result the check proves; -1 if n/a
  "use": [{"step": "s08", "direction": "forward|reverse"}],   // rewrite rules
  "solve_from": [],  "unknowns": [],       // solve
  "sizes": [{"symbol": "N", "value": 3}],  // numeric index ranges (default 3)
  "objective": "", "sense": "max|min|", "constraints": [], "choice_variables": [],
  "multipliers": [], "solution": [EQ],     // optimization
  "expression": "", "scaled": [], "degree": "",   // homogeneity
  "note": ""
}
```

**Rewrite rules (`use`).** Each entry names an assumption or a step that must be
listed in this step's `premises` (`use_not_premise`). All `formulas`/`results`
of that source become rules lhs→rhs (`forward`) or rhs→lhs (`reverse`). The
pattern side must be a Symbol or an `Indexed` whose arguments are index symbols;
repeated index symbols form a diagonal pattern (`d[n,n] → 1` matches `d[2,2]`
but not `d[1,2]`). Index arguments are unified with the occurrence; bound
variables in the replacement are renamed to avoid capture. Rules are applied to
fixpoint (max 8 passes; a rule whose pattern recurs in its own replacement ⇒
`check_error`). Rules are applied again after numeric expansion of `Sum`/
`Product` to concrete indices.

| kind | semantics |
|---|---|
| `identity` | apply `use` to both sides of `results[result_index]`; pass if `simplify(lhs-rhs)==0` (positive/real assumptions from domains). If symbolic is inconclusive or exceeds its budget, fall back to the numeric probe and report `method:"numeric"`. |
| `numeric` | same equation, numeric probe only (Sums/Integrals). |
| `solve` | apply `use`; take every equation of the `solve_from` sources (⊆ premises) as a system; solve for `unknowns`; pass if some solution branch (respecting domains) makes `results[result_index]` hold (symbolically or numerically). |
| `optimization` | apply `use` to objective/constraints/solution. `L = objective − Σ multipliers[k]·constraints[k]` (constraints written as `g = 0`). Pass iff ∂L/∂x = 0 for every choice variable, every constraint = 0, at `solution` (which must give every choice variable and multiplier), **and** every step result holds after substituting the solution. Indexed choice variables (`c[j]`) are checked numerically after expanding sums with `sizes`, differentiating w.r.t. each concrete `c[1..J]`. |
| `homogeneity` | `expression(λ·s for s in scaled) == λ**degree · expression`, symbolically or numerically. |

**Numeric probe.** Draw ≥5 random points per check from each symbol's domain
(`positive`: log-uniform [0.3,3]; `nonnegative`: [0,3]; `unit_interval`:
[0.05,0.95]; `gt_one`: [1.5,6]; `real`: [−2,2]; `positive_integer` sizes from
`sizes` else 3). Indexed symbols become arrays over their index ranges; free
indices are enumerated over every concrete combination. `Integral` is evaluated
with mpmath quadrature (∞ limits allowed). Pass if max relative error
≤ 1e-8 (1e-6 when an Integral is present). On failure return the counterexample
(symbol values and the index combination). Non-finite values at a draw ⇒
redraw (max 50 tries) then `inconclusive`. Expressions with undeclared-body
`function` symbols cannot be probed ⇒ `inconclusive`.

Check result: `{index, kind, status: pass|fail|inconclusive|error, method,
message, counterexample, max_rel_error, seconds}`.

**Anti-gaming rules (added at review):**
* Every result of an `optimization`/`algebra`/`lemma_instance`/`counterfactual`
  step must be proved by an `identity`/`numeric`/`solve` check (or any
  `optimization` check); otherwise `unchecked_result`, unless
  `uncheckable_reason` is given, in which case the step needs human review.
  A `homogeneity` invariant alone proves no result.
* A `definition` step is `declared` (no review) only if every result's
  left-hand side is a symbol it lists in `detail.defines`, or it is a
  paper-stated (`paper_explicit`/`paper_implicit`) condition that covers no
  paper equation. Anything else needs human review — a derived claim cannot
  skip its checks by being labelled a definition.
* Probe sizes must be ≥ 2 so permuted indices remain observable.
* In `definition` steps the rhs may not carry a free index the lhs lacks
  (`Vbar = B[n]*…` silently claims the rhs is equal for every n). Proved steps
  and reviewed assumptions may state such “for all n” equalities.
* An `ai_supplement` assumption that carries `formulas` is an axiom for every
  later check: the gate blocks (`assumption_review`) until a researcher accepts
  it via `review_step(pid, assumption_id, …)`; editing it voids the acceptance.
* `RULES` (stored in each report) is bumped when these rules change; the
  derivation stage re-checks stored chains under the new rules (cached math reused).

**Step machine status:**
* `invalid` – structural issue on the step (incl. a check `error`)
* `failed` – any check `fail`
* `verified` – ≥1 check and all `pass`
* `declared` – type `definition` with no checks
* `needs_review` – types `equilibrium`/`algorithm` without checks, any step with
  `uncheckable_reason` and no checks, or some checks `inconclusive` and none failed
* plus `upstream_issue: true` when any premise (transitively) is invalid/failed.

**Effective status** merges human reviews bound to the current step digest:
`needs_review` + accept ⇒ `reviewed`; + reject ⇒ `rejected`.

**Step digest** = sha256 of the canonical step JSON + digests of its premises +
the symbol entries it references. Editing an upstream step therefore changes
every downstream digest, invalidating their reviews and cached results.

**Gate passes iff** no document-level issues, every step's effective status is
`verified`, `declared` or `reviewed`, every in-scope equation is covered by a
grounded step, and every scope section has a step.

**Isolation & time.** SymPy runs in a worker subprocess (`sys.executable -I`),
never in the web process. Results stream back per check; if one check exceeds
its budget (default 20 s) the worker is killed, that check becomes
`inconclusive` ("timeout"), and a fresh worker continues with the rest. Whole
document hard limit 300 s. Results are cached per (step digest, verifier
version).

## 4. Python API (`derivation.py`)

```python
init()                                  # tables + seed lemmas (from lemmas_seed.json) if absent
SCHEMA, STEP, PATCH, LEMMA_SCHEMA       # strict JSON schemas (all keys required, additionalProperties False)
validate(doc, lemma_lookup=None) -> list[Issue]        # pure, no DB, no SymPy
verify(doc, lemma_lookup=None, use_cache=True) -> Report   # validate + run checks
step_digests(doc) -> dict[str, str]
save(pid, doc, expected_revision, actor, reason) -> Record
patch(pid, changes, expected_revision, actor, reason) -> Record
get(pid) -> Record | None
history(pid) -> list[{revision, digest, actor, reason, created}]
review_step(pid, step_id, revision, reviewer, decision, opinion) -> dict
gate(pid) -> {"passed", "blocking": [Issue], "counts", "revision", "digest"}
feedback(pid) -> list[dict]             # compact repair list for the agent (blocking issues + failing check details)
render_markdown(record) -> str          # $…$/$$…$$ LaTeX, grouped by section, status per step
lemma_save(lemma_id, doc, expected_revision, actor, reason) -> LemmaRecord
lemma_get(lemma_id) -> LemmaRecord | None
lemma_list() -> list[LemmaRecord]
lemma_approve(lemma_id, revision, reviewer, opinion) -> LemmaRecord
lemma_lookup(lemma_id, revision) -> doc | None   # only if approved at exactly that revision and digest
```

* `Issue = {"code", "severity": "error", "step_id": str|"" , "path": str, "message": str}`.
* `Report = {"verifier_version", "digest", "issues": [Issue], "steps": {id: {"status",
  "digest", "cached", "upstream_issue", "issues": [Issue], "checks": [CheckResult]}},
  "equations": {label: {"covered_by": id|"", "grounded": bool}}, "counts": {status: n}}`.
* `Record = {"paper_id", "revision", "document", "digest", "verification": Report
  (each step also has "effective_status" and "review"), "gate", "actor", "reason", "updated"}`.
* `save`: raises `ValueError` on revision mismatch (`expected_revision` must equal
  the current revision, 0 for the first save) or on schema-shape errors
  (missing keys / wrong types). Scientific problems (failed checks, uncovered
  equations…) are **stored**, not raised, so the agent can repair them. Every
  REF list is normalised through `catalog.check_evidence(pid, refs, True)`.
* `gate.blocking` lists every document-level issue plus, for every step whose
  effective status is not `verified`/`declared`/`reviewed`, one Issue with that
  `step_id` (code `step_not_passed`, message names the status and first cause).
* `feedback(pid)` items: `{"step_id", "title", "status", "issues": [Issue],
  "checks": [CheckResult with counterexample]}` for blocking steps, plus
  `{"step_id": "", "issues": [...]}` for document-level issues.
* `LemmaRecord = {"lemma_id", "revision", "document", "digest", "status",
  "verification": Report, "approval": {"reviewer","opinion","created"} | None,
  "updated"}`.
* `patch(changes)` with `changes` shaped like `PATCH`:
  `{"steps_update":[STEP], "steps_add":[STEP], "steps_remove":[id],
  "symbols_upsert":[SYMBOL], "symbols_remove":[name],
  "assumptions_upsert":[ASSUMPTION], "assumptions_remove":[id],
  "paper_equations_upsert":[EQUATION], "reason": ""}`.
  Update targets must exist, add targets must not. Only changed/downstream steps
  are re-verified (cache).
* `review_step`: revision must equal current; step must have machine status
  `needs_review`; `decision ∈ {accept, reject}`; reviewer and opinion non-empty.
* Lemma doc = `{"name","statement","statement_latex","applicability","symbols",
  "assumptions","steps","notes"}`; lemma steps may not be `lemma_instance` and do
  not need evidence. Lemma status: `draft` (verification not clean) →
  `machine_verified` (every step verified/declared) → `approved` (human, bound
  to revision+digest). Saving a new revision clears approval.

Tables: `derivation_chains`, `derivation_history`, `derivation_reviews`,
`derivation_check_cache`, `lemmas`, `lemma_history`, `lemma_approvals`
(paper-bound tables `REFERENCES papers(id) ON DELETE CASCADE`).

## 5. Acceptance

* `tests/test_derivation.py` (QSE-like fixture, 3 seed lemmas, mutation suite,
  storage/gate/review/patch/lemma tests) passes unchanged.
* Every mutation in the suite is detected with the stated issue code or check
  failure; the unmodified fixture passes the gate.
* Parser never evaluates input (injection tests).
* Cold verification of the fixture < 60 s; re-verification after a one-step
  patch re-runs only that step and its descendants.
* Full existing suite still passes.
