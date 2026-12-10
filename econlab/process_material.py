"""Step-scoped derivation material, greedy batching, and prompt budget estimation."""
from __future__ import annotations

from collections import defaultdict
import copy
import re

import derivation_symbols
import store

MODEL_KEYS = (
    'id', 'title', 'kind', 'parent_id', 'plain_intro', 'purpose',
    'mechanisms', 'exogenous', 'endogenous', 'construction',
    'equilibrium', 'assumptions',
)
PREMISE_KEYS = ('id', 'title', 'type', 'paper_equation', 'results', 'result_latex', 'origin')
_EMPTY_MODEL = {
    'id': '', 'title': '', 'kind': 'core', 'parent_id': '', 'plain_intro': '', 'purpose': '',
    'sources': [], 'sections': [], 'foundation_sections': [], 'actors': [], 'space_time': '',
    'assumptions': [], 'mechanisms': '', 'exogenous': [], 'endogenous': [], 'construction': '',
    'equilibrium': '', 'changes': '', 'experiments': [], 'step_ids': [], 'assumption_ids': [],
    'symbol_names': [], 'source_pages': [],
}
_OUTER_OVERHEAD = len(store.encode({
    'model': 0, 'symbols': 0, 'assumptions': 0,
    'paper_equations': 0, 'steps': 0, 'premises': 0,
})) - 6

_WS = re.compile(r'\s+')
_TOKEN_AT = re.compile(
    r'\\[A-Za-z]+'
    r'|\\.'
    r'|[A-Za-z][A-Za-z0-9]*'
    r'|[0-9]+(?:\.[0-9]+)?'
    r'|\S',
    re.DOTALL,
)


def _latex_tokens(text: str) -> tuple[str, ...]:
    raw: list[str] = []
    pos = 0
    n = len(text)
    while pos < n:
        ws = _WS.match(text, pos)
        if ws:
            pos = ws.end()
            if pos >= n:
                break
        ch = text[pos]
        # Unbraced _ and ^ bind only a single alphanumeric character in TeX (e.g. \mu_nP_n).
        if ch in ('_', '^'):
            raw.append(ch)
            pos += 1
            ws = _WS.match(text, pos)
            if ws:
                pos = ws.end()
            if pos < n and text[pos].isascii() and text[pos].isalnum():
                raw.append(text[pos])
                pos += 1
            continue
        match = _TOKEN_AT.match(text, pos)
        tok = match.group(0)
        if tok not in (r'\left', r'\right'):
            raw.append(tok)
        pos = match.end()
    # Collapse single-token _{x} / ^{x} so \mu_{n} and \mu_n share one representation.
    out: list[str] = []
    i = 0
    m = len(raw)
    while i < m:
        if i + 3 < m and raw[i] in ('_', '^') and raw[i + 1] == '{' and raw[i + 3] == '}':
            out.append(raw[i])
            out.append(raw[i + 2])
            i += 4
        else:
            out.append(raw[i])
            i += 1
    return tuple(out)


def _latex_strings(value, active: bool = False):
    if isinstance(value, dict):
        for k, v in value.items():
            yield from _latex_strings(v, isinstance(k, str) and k.endswith('latex'))
    elif isinstance(value, list):
        for item in value:
            yield from _latex_strings(item, active)
    elif active and isinstance(value, str) and value:
        yield value


def _trim_model(model: dict | None) -> dict:
    source = model or _EMPTY_MODEL
    return {k: source[k] if k in source else _EMPTY_MODEL[k] for k in MODEL_KEYS}


def _list_len(lengths) -> int:
    total = 0
    count = 0
    for length in lengths:
        total += length
        count += 1
    return total + 2 * count if count else 2


class _SymbolIndex:
    def __init__(self, document: dict):
        self.symbols = document['symbols']
        self.by_name = {s['name']: s for s in self.symbols}
        self.declared = set(self.by_name)
        pat_names: dict[tuple[str, ...], list[str]] = defaultdict(list)
        for sym in self.symbols:
            latex = sym.get('latex') or ''
            if latex:
                toks = _latex_tokens(latex)
                if toks:
                    pat_names[toks].append(sym['name'])
        self.single: dict[str, list[str]] = {}
        self.multi: dict[str, list[tuple[int, tuple[str, ...], list[str]]]] = defaultdict(list)
        for toks, names in pat_names.items():
            if len(toks) == 1:
                self.single[toks[0]] = names
            else:
                self.multi[toks[0]].append((len(toks), toks, names))

    def match_latex(self, text: str, out: set[str]) -> None:
        toks = _latex_tokens(text)
        limit = len(toks)
        for i, tok in enumerate(toks):
            hit = self.single.get(tok)
            if hit:
                out.update(hit)
            for size, pat, names in self.multi.get(tok, ()):
                if i + size <= limit and toks[i:i + size] == pat:
                    out.update(names)

    def close(self, raw: set[str]) -> frozenset[str]:
        used = {n for n in raw if n in self.declared}
        stack = list(used)
        while stack:
            sym = self.by_name.get(stack.pop())
            if not sym:
                continue
            linked = set(derivation_symbols.names(sym.get('range') or ''))
            if sym.get('role') != 'function':
                linked.update(sym.get('indices') or ())
            for name in linked:
                if name in self.declared and name not in used:
                    used.add(name)
                    stack.append(name)
        return frozenset(used)

    def for_step(self, step: dict, trimmed: bool = False) -> frozenset[str]:
        raw: set[str] = set()
        if trimmed:
            for eq in step.get('results') or ():
                raw.update(derivation_symbols.names(eq.get('lhs') or ''))
                raw.update(derivation_symbols.names(eq.get('rhs') or ''))
            if step.get('result_latex'):
                self.match_latex(step['result_latex'], raw)
        else:
            for container, key in derivation_symbols.expression_slots(step):
                raw.update(derivation_symbols.names(container[key]))
            for text in _latex_strings(step):
                self.match_latex(text, raw)
        return self.close(raw)


class _Context:
    def __init__(self, record: dict, companion: dict | None):
        self.doc = doc = record['document']
        self.steps_list = doc['steps']
        self.steps_by_id = {s['id']: s for s in self.steps_list}
        self.step_order = {s['id']: i for i, s in enumerate(self.steps_list)}
        self.v_steps = ((record.get('verification') or {}).get('steps')) or {}
        comp_doc = (companion or {}).get('document') or {}
        self.calcs = {c['step_id']: c for c in (comp_doc.get('calculations') or ())}
        self.sym_index = _SymbolIndex(doc)

        self._full_syms: dict[str, frozenset[str]] = {}
        self._trim_syms: dict[str, frozenset[str]] = {}
        self._trans_prems: dict[str, frozenset[str]] = {}
        self._full_steps: dict[str, dict] = {}
        self._trim_prems: dict[str, dict] = {}
        self._full_lens: dict[str, int] = {}
        self._trim_lens: dict[str, int] = {}
        self._sym_lens: list[int] | None = None
        self._asm_lens: list[int] | None = None
        self._eq_lens: list[int] | None = None

    def require_steps(self, step_ids) -> list[str]:
        ids = list(step_ids)
        for sid in ids:
            if sid not in self.steps_by_id:
                raise ValueError(f'未知推导步骤：{sid}')
        return list(dict.fromkeys(ids))

    def full_syms(self, sid: str) -> frozenset[str]:
        res = self._full_syms.get(sid)
        if res is None:
            res = self.sym_index.for_step(self.steps_by_id[sid], trimmed=False)
            self._full_syms[sid] = res
        return res

    def trim_syms(self, sid: str) -> frozenset[str]:
        res = self._trim_syms.get(sid)
        if res is None:
            res = self.sym_index.for_step(self.steps_by_id[sid], trimmed=True)
            self._trim_syms[sid] = res
        return res

    def machine_status(self, sid: str) -> dict:
        raw = self.v_steps.get(sid) or {}
        return {
            'status': raw.get('status') or '',
            'effective_status': raw.get('effective_status') or '',
            'issues': [
                (i.get('message') or '') if isinstance(i, dict) else str(i)
                for i in (raw.get('issues') or ())
            ],
            'checks': [
                {'kind': c.get('kind') or '', 'status': c.get('status') or ''}
                for c in (raw.get('checks') or ())
            ],
        }

    def full_step(self, sid: str) -> dict:
        obj = self._full_steps.get(sid)
        if obj is None:
            obj = {
                **self.steps_by_id[sid],
                'calculation': self.calcs.get(sid),
                'machine_status': self.machine_status(sid),
            }
            self._full_steps[sid] = obj
        return obj

    def trimmed_premise(self, sid: str) -> dict:
        obj = self._trim_prems.get(sid)
        if obj is None:
            step = self.steps_by_id[sid]
            obj = {**{k: step[k] for k in PREMISE_KEYS}, 'calculated': sid in self.calcs}
            self._trim_prems[sid] = obj
        return obj

    def full_step_len(self, sid: str) -> int:
        length = self._full_lens.get(sid)
        if length is None:
            length = len(store.encode(self.full_step(sid)))
            self._full_lens[sid] = length
        return length

    def trimmed_premise_len(self, sid: str) -> int:
        length = self._trim_lens.get(sid)
        if length is None:
            length = len(store.encode(self.trimmed_premise(sid)))
            self._trim_lens[sid] = length
        return length

    def sym_lens(self) -> list[int]:
        if self._sym_lens is None:
            self._sym_lens = [len(store.encode(s)) for s in self.doc['symbols']]
        return self._sym_lens

    def asm_lens(self) -> list[int]:
        if self._asm_lens is None:
            self._asm_lens = [len(store.encode(a)) for a in self.doc['assumptions']]
        return self._asm_lens

    def eq_lens(self) -> list[int]:
        if self._eq_lens is None:
            self._eq_lens = [len(store.encode(e)) for e in self.doc['paper_equations']]
        return self._eq_lens

    def transitive_premises(self, sid: str) -> frozenset[str]:
        cached = self._trans_prems.get(sid)
        if cached is not None:
            return cached
        visited: set[str] = set()
        stack = [p for p in self.steps_by_id[sid]['premises'] if p in self.steps_by_id]
        while stack:
            cur = stack.pop()
            if cur in visited:
                continue
            visited.add(cur)
            known = self._trans_prems.get(cur)
            if known is not None:
                visited.update(known)
            else:
                for p in self.steps_by_id[cur]['premises']:
                    if p in self.steps_by_id and p not in visited:
                        stack.append(p)
        res = frozenset(visited)
        self._trans_prems[sid] = res
        return res

    def _selection(self, target_ids: list[str], full: bool):
        target_set = set(target_ids)
        if full:
            prem_set: set[str] = set()
            for sid in target_ids:
                prem_set.update(self.transitive_premises(sid))
            prem_set.difference_update(target_set)
        else:
            prem_set = {
                p
                for sid in target_ids
                for p in self.steps_by_id[sid]['premises']
                if p in self.steps_by_id and p not in target_set
            }
        prem_ids = sorted(prem_set, key=self.step_order.__getitem__)
        sym_names: set[str] = set()
        for sid in target_ids:
            sym_names.update(self.full_syms(sid))
        for pid in prem_ids:
            sym_names.update(self.full_syms(pid) if full else self.trim_syms(pid))
        asm_ids = {p for sid in target_ids for p in self.steps_by_id[sid]['premises']}
        eq_labels = {
            self.steps_by_id[sid]['paper_equation']
            for sid in (*target_ids, *prem_ids)
            if self.steps_by_id[sid]['paper_equation']
        }
        return prem_ids, sym_names, asm_ids, eq_labels

    def build_material(self, model: dict, step_ids, full: bool = False) -> dict:
        target_ids = self.require_steps(step_ids)
        prem_ids, sym_names, asm_ids, eq_labels = self._selection(target_ids, full)
        return copy.deepcopy({
            'model': _trim_model(model),
            'symbols': [s for s in self.doc['symbols'] if s['name'] in sym_names],
            'assumptions': [a for a in self.doc['assumptions'] if a['id'] in asm_ids],
            'paper_equations': [e for e in self.doc['paper_equations'] if e['label'] in eq_labels],
            'steps': [self.full_step(sid) for sid in target_ids],
            'premises': [self.full_step(pid) if full else self.trimmed_premise(pid) for pid in prem_ids],
        })

    def material_size(self, model_len: int, target_ids: list[str], full: bool = False) -> int:
        prem_ids, sym_names, asm_ids, eq_labels = self._selection(target_ids, full)
        sym_lens = self.sym_lens()
        asm_lens = self.asm_lens()
        eq_lens = self.eq_lens()
        return (
            _OUTER_OVERHEAD
            + model_len
            + _list_len(sym_lens[i] for i, s in enumerate(self.doc['symbols']) if s['name'] in sym_names)
            + _list_len(asm_lens[i] for i, a in enumerate(self.doc['assumptions']) if a['id'] in asm_ids)
            + _list_len(eq_lens[i] for i, e in enumerate(self.doc['paper_equations']) if e['label'] in eq_labels)
            + _list_len(self.full_step_len(sid) for sid in target_ids)
            + _list_len((self.full_step_len(pid) if full else self.trimmed_premise_len(pid)) for pid in prem_ids)
        )


def _batches_and_sizes(
    ctx: _Context, model_len: int, target_ids: list[str], max_steps: int, budget: int, full: bool,
    need_sizes: bool = False,
) -> tuple[list[list[str]], list[int]]:
    if isinstance(max_steps, bool) or not isinstance(max_steps, int) or max_steps < 1:
        raise ValueError('每批最多步骤数必须为正整数')
    out: list[list[str]] = []
    sizes: list[int] = []
    current: list[str] = []
    current_size: int | None = None
    for sid in target_ids:
        if not current:
            current = [sid]
            current_size = None
            continue
        if len(current) < max_steps:
            candidate = [*current, sid]
            cand_size = ctx.material_size(model_len, candidate, full)
            if cand_size <= budget:
                current = candidate
                current_size = cand_size
                continue
        out.append(current)
        if need_sizes:
            sizes.append(ctx.material_size(model_len, current, full) if current_size is None else current_size)
        current = [sid]
        current_size = None
    if current:
        out.append(current)
        if need_sizes:
            sizes.append(ctx.material_size(model_len, current, full) if current_size is None else current_size)
    return out, sizes


def used_symbols(document: dict, step_ids) -> list[dict]:
    steps_by_id = {s['id']: s for s in document['steps']}
    ids = list(step_ids)
    for sid in ids:
        if sid not in steps_by_id:
            raise ValueError(f'未知推导步骤：{sid}')
    index = _SymbolIndex(document)
    used: set[str] = set()
    for sid in dict.fromkeys(ids):
        used.update(index.for_step(steps_by_id[sid], trimmed=False))
    return [copy.deepcopy(s) for s in document['symbols'] if s['name'] in used]


def material(record: dict, model: dict, step_ids, companion: dict | None, full: bool = False) -> dict:
    return _Context(record, companion).build_material(model, step_ids, full=full)


def batches(
    record: dict, model: dict, step_ids, companion: dict | None,
    max_steps: int = 4, budget: int = 60000, full: bool = False,
) -> list[list[str]]:
    ctx = _Context(record, companion)
    target_ids = ctx.require_steps(step_ids)
    model_len = len(store.encode(_trim_model(model)))
    return _batches_and_sizes(ctx, model_len, target_ids, max_steps, budget, full, need_sizes=False)[0]


def estimate(
    record: dict, companion: dict | None, author_overhead: int, review_overhead: int,
    max_steps: int = 4, budget: int = 60000,
) -> dict:
    ctx = _Context(record, companion)
    if companion:
        models = [
            m for m in ((companion.get('document') or {}).get('models') or ())
            if m.get('kind') != 'reference'
        ]
    else:
        models = [{**_EMPTY_MODEL, 'step_ids': [s['id'] for s in ctx.steps_list]}]

    total_steps = 0
    explained = 0
    author_calls = 0
    author_chars = 0
    review_calls = 0
    review_chars = 0

    for m in models:
        step_ids = ctx.require_steps(m.get('step_ids') or ())
        total_steps += len(step_ids)
        unexplained = [sid for sid in step_ids if sid not in ctx.calcs]
        explained += len(step_ids) - len(unexplained)

        model_len = len(store.encode(_trim_model(m)))
        a_batches, a_sizes = _batches_and_sizes(
            ctx, model_len, unexplained, max_steps, budget, False, need_sizes=True,
        )
        author_calls += len(a_batches)
        author_chars += sum(author_overhead + sz for sz in a_sizes)

        if len(unexplained) == len(step_ids):
            r_batches, r_sizes = a_batches, a_sizes
        else:
            r_batches, r_sizes = _batches_and_sizes(
                ctx, model_len, step_ids, max_steps, budget, False, need_sizes=True,
            )
        review_calls += len(r_batches) + 1
        review_chars += sum(review_overhead + sz for sz in r_sizes) + review_overhead + len(store.encode(m))

    return {
        'steps': total_steps,
        'explained': explained,
        'author_calls': author_calls,
        'author_chars': author_chars,
        'review_calls': review_calls,
        'review_chars': review_chars,
    }
