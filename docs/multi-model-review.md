# Multi-model review: interface

Status: frozen interface (2026-12-10). Plan: `plans/2026-12-10_多模型分工/` (outside repo).

Goal: the model that writes a replication must not be the model that reviews it. Review
calls can run on Gemini through the **unmodified official Antigravity CLI** (`agy`), signed
in with the user's own subscription. EconLab never reads, stores or forwards its credentials.
A second goal is to stop re-sending the whole symbol table with every explained step.

| Part | Module | Owner |
|---|---|---|
| A | `econlab/gemini_cli.py` (new) | task G1 |
| B | `econlab/process_material.py` (new) | task G2 |
| C | routing in `engine.py`, review call sites, resume, settings, pages | integration |

## A. `gemini_cli.py`

Standard library only. No database access and no import of other EconLab modules.

```python
class GeminiError(RuntimeError):      # .kind in: missing login quota timeout isolation protocol failed
    def __init__(self, kind, message)

executable() -> list[str]             # command prefix
version() -> str
limits() -> list[dict]                # [{"id","name","window","remaining_percent": float,"reset_time": str|None}]
status(force=False) -> dict           # never raises; cached 60 s
models() -> list[dict]                # [{"model": "gemini-4-neon-high", "name": "Gemini 4 Neon (High)"}]
open_login() -> None
ask(prompt, schema, images=None, model=None, check=None, on_text=None, timeout=1800, deny_roots=()) -> dict
```

### A.1 Executable
`ECONLAB_AGY_BIN` (a missing file ⇒ `GeminiError('missing')`; a `.py` file runs as
`[sys.executable, path]`, used by tests), else `shutil.which('agy')`, else
`%LOCALAPPDATA%/agy/bin/agy.exe`, else `GeminiError('missing', …)` with a Chinese message
that says how to install. Every subprocess: no console window on Windows
(`CREATE_NO_WINDOW`), UTF-8, environment without variables whose upper-case name contains
`API_KEY`, `TOKEN`, `SECRET` or `PASSWORD`. Proxy variables are kept (agy needs the network).

### A.2 Status
`limits()` runs `agy usage --json` (timeout 30 s) and reads
`command.data.groups[].buckets[]` of the group whose `name` contains "Gemini"
(case-insensitive): `id`, `name`, `window`, `remaining_fraction` ×100 (rounded to 1 decimal),
`reset_time`. Output that is not JSON or has no such group ⇒ `GeminiError('protocol')`, unless the
text (stdout or stderr) says the user is not signed in ⇒ `login`.
`status()` = `{"available": bool, "connected": bool, "version": str, "limits": [...], "error": str}`:
missing executable ⇒ available false; limits readable ⇒ connected true. Cached for 60 s
unless `force`. Thread-safe.
`models()` parses `agy models` lines `<id><whitespace><label>`; keeps ids starting `gemini-`,
drops ids containing `orchestrator`.
`open_login()` starts the plain interactive `agy` in a **new console window** on Windows
(`CREATE_NEW_CONSOLE`); elsewhere `GeminiError('login', …)` telling the user to run `agy` in a terminal.

### A.3 `ask`
One question, one process, no conversation reuse.
* `model` default `gemini-4-neon-high`.
* Fresh workspace `tempfile.mkdtemp(prefix='econlab-gemini-')`, always removed afterwards
  (also on error/cancel). `images` = `[{"page": int, "url": "data:image/jpeg|png;base64,…"}]` are
  written as `page-<page>.jpg|png`; a bad page number (bool/<1/non-int), duplicate page or bad
  data URL ⇒ `ValueError`. `schema.json` is written there too.
* Command: `[*executable(), '--model', model, '--input-format','stream-json','--output-format','stream-json',
  '--json-schema', <schema.json path>, '--disable-slash-commands', '--settings', <json>]`, `cwd` = workspace.
* `--settings` JSON: `{"permissions": {"deny": ["command(*)","write_file(*)","read_url(*)","execute_url(*)","mcp(*)",
  "read_file(<root>)" for every deny root]}}`. Roots use forward slashes, absolute. A deny root that
  contains the workspace ⇒ `ValueError`.
* The prompt goes to **stdin** as one UTF-8 line
  `{"event":"user","message":{"content": "<text>"}}`, then stdin is closed. Never on the command line.
  When there are images the text gets a Chinese suffix that lists the files with their absolute PDF page
  numbers, asks to open them with the file-reading tool, and forbids web search and any other file.
  Without images the prompt is sent unchanged.
* stdout is NDJSON (non-JSON lines are ignored). Read it in a thread. `step_update` events with
  `text_delta` ⇒ `on_text(full text so far)` (exceptions from `on_text` are ignored). stderr is drained in
  a thread and its last 4000 characters kept.
* `check()` is called at least once per second while waiting; if it raises, the process tree is killed
  and the exception propagates unchanged. Over `timeout` seconds ⇒ kill, `GeminiError('timeout')`.
  Kill the **tree** (Windows: `taskkill /PID <pid> /T /F`; elsewhere a new session + `killpg`).
* Isolation audit: every `step_update` with `step_type == "tool"` is inspected. `tool_info.parameters`
  may be a dict or a JSON string. Allowed: tools whose name starts with `read_file`, `view_file` or
  `list_dir` **and** whose every path-like parameter (key containing `path`, `file` or `dir`,
  case-insensitive, string value; `file://` prefix accepted) resolves inside the workspace; relative
  paths resolve against it. A tool that failed (`tool_info.error`) is not a violation. Updates whose
  `state` is not `DONE` are ignored for the audit. A successful tool
  outside this rule (e.g. `search_web`, a file elsewhere) ⇒ kill, `GeminiError('isolation', …)` naming
  the tool. Tool names `finish`/empty are ignored.
* Success: the `result` event has status `SUCCESS` and `structured_output` is an object ⇒ return
  `{"answer": structured_output, "model": model, "usage": result.usage, "conversation_id", "seconds": float, "tools": [names]}`.
  `SUCCESS` without `structured_output` ⇒ `protocol`.
* Failure classification (case-insensitive search in `result.error`, `result.response` when status is not
  SUCCESS, and stderr): quota / rate limit / resource exhausted (also `RESOURCE_EXHAUSTED`) / 429 /
  limit reached ⇒ `quota`; authentication required / not logged in / not signed in / unauthenticated /
  401 ⇒ `login`; otherwise `failed`. No `result` event at all ⇒ same classification on stderr, default
  `protocol`. Messages are Chinese, short, and include the first 300 characters of the original error.
* Concurrent calls are allowed (no global lock).

## B. `process_material.py`

Pure functions over a derivation record (`derivation.get`) and the companion analysis
(`process_analysis.get`, may be None). May import `store`, `derivation_symbols`. Inputs are never mutated.

```python
used_symbols(document, step_ids) -> list[symbol]        # document order
material(record, model, step_ids, companion, full=False) -> dict
batches(record, model, step_ids, companion, max_steps=4, budget=60000, full=False) -> list[list[str]]
estimate(record, companion, author_overhead, review_overhead, max_steps=4, budget=60000) -> dict
```
* `used_symbols`: symbols whose `name` occurs in the machine expressions of these steps
  (`derivation_symbols.expression_slots` + `names`) or whose non-empty `latex` occurs in any string field
  whose key ends in `latex` (recursively, lists included) of these steps; plus, transitively, the names in
  their `indices` and `range`. A LaTeX match must not be part of a longer command or identifier
  (`\alpha` must not match inside `\alphabet`; `L` must not match inside `\Lambda` or `Label`).
* `material(...)`:
  `{"model": {id,title,kind,parent_id,plain_intro,purpose,mechanisms,exogenous,endogenous,construction,equilibrium,assumptions},
    "symbols": used_symbols of the targets and of the listed premises,
    "assumptions": the assumptions that are premises of the targets,
    "paper_equations": catalogue entries whose label is a target's or listed premise's `paper_equation`,
    "steps": [full target step + "calculation" (companion's, or null) + "machine_status"],
    "premises": [...]}`
  `machine_status` = `{"status","effective_status","issues":[message…],"checks":[{"kind","status"}…]}`
  from `record["verification"]["steps"][id]` (missing values ⇒ ""/[]).
  `full=False`: `premises` = direct premise **steps** not among the targets, each
  `{id,title,type,paper_equation,results,result_latex,origin}` plus `"calculated"`: whether the
  companion has a calculation for it; for these, `symbols` covers the premise's `results` and
  `result_latex` only. `full=True`: transitive premise steps, whole step objects plus
  `calculation` and `machine_status`. Both in document order. Unknown step id ⇒ `ValueError`.
* `batches`: keeps the order of `step_ids`; greedy; a batch closes when it has `max_steps` steps or when adding
  the next step would make `len(store.encode(material(batch)))` exceed `budget`. A single step over the
  budget forms its own batch. Every step appears exactly once.
* `estimate`: over the companion's models (kind ≠ reference), or one pseudo model with all steps when there
  is no companion: `{"steps", "explained" (steps with a calculation), "author_calls","author_chars","review_calls","review_chars"}`.
  Author batches cover steps without a calculation; review batches cover all steps, plus one review call per
  model whose size is `len(store.encode(model))`. `chars` = Σ(overhead + encoded material size).
* Performance: `batches` + `estimate` on a 110-step / 160-symbol document < 2 s.
