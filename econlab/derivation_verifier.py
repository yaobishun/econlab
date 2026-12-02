"""Restricted expression language and isolated derivation checks."""

import ast
import itertools
import math
import operator
import random


class ExpressionError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


_OPERATORS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
              ast.Div: operator.truediv, ast.Pow: operator.pow}
_CONSTANTS = {'pi', 'E', 'oo'}
_FUNCTIONS = {'exp', 'log', 'sqrt', 'gamma', 'Abs', 'Min', 'Max', 'Rational'}
_BINDERS = {'Sum', 'Product', 'Integral'}


def _arithmetic(op, left, right):
    # Exact simplification can allocate an enormous integer in a single C call,
    # before the supervisor can interrupt the check. Estimate its bit size first.
    if op is ast.Pow and left.is_Rational and right.is_Integer and abs(left) not in (0, 1):
        bits = max(abs(left.p).bit_length(), left.q.bit_length())
        if bits * abs(right) > 1_000_000:
            raise _Unprobeable('exact power exceeds the numeric work budget')
    return _OPERATORS[op](left, right)


def _name(node):
    if not isinstance(node, ast.Name) or '__' in node.id:
        raise ExpressionError('parse_error', 'expected a plain identifier without a dunder')
    return node.id


class _Reader:
    """The host and the worker share this grammar. Only the worker builds math objects."""
    def __init__(self, entries, ctx=None):
        self.entries = entries
        self.ctx = ctx
        self.refs = set()
        self.indices = set()

    def read(self, source):
        try:
            root = ast.parse(source.strip(), mode='eval')
            return self.visit(root.body)
        except (SyntaxError, RecursionError, TypeError, OverflowError) as exc:
            raise ExpressionError('parse_error', f'invalid expression: {exc}') from None

    def entry(self, name):
        if name not in self.entries:
            raise ExpressionError('undeclared_symbol', f'symbol {name!r} is not declared')
        self.refs.add(name)
        return self.entries[name]

    def visit(self, node, bound=frozenset(), in_index=False):
        ctx = self.ctx
        if isinstance(node, ast.Constant):
            value = node.value
            if type(value) is int:
                return ctx.sp.Integer(value) if ctx else None
            if type(value) is float and math.isfinite(value):
                return ctx.sp.Float(value) if ctx else None
            raise ExpressionError('parse_error', 'expected a finite numeric literal')
        if isinstance(node, ast.Name):
            name = _name(node)
            if name in _CONSTANTS and name not in self.entries:
                return getattr(ctx.sp, name) if ctx else None
            entry = self.entry(name)
            if entry['indices'] or entry['role'] == 'function':
                raise ExpressionError('index_arity', f'{name} requires {len(entry["indices"])} arguments')
            if entry['role'] == 'index' and in_index and name not in bound:
                self.indices.add(name)
            return ctx.symbols[name] if ctx else None
        if isinstance(node, ast.Subscript):
            name = _name(node.value)
            entry = self.entry(name)
            slots = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
            if not slots or entry['role'] == 'function' or len(slots) != len(entry['indices']):
                raise ExpressionError('index_arity', f'{name} has {len(entry["indices"])} indices, got {len(slots)}')
            args = tuple(self.visit(slot, bound, True) for slot in slots)
            return ctx.symbols[name][args] if ctx else None
        if isinstance(node, ast.BinOp) and type(node.op) in _OPERATORS:
            left = self.visit(node.left, bound, in_index)
            right = self.visit(node.right, bound, in_index)
            # Array residuals must retain operations such as x/x at zero.
            if ctx and hasattr(ctx, 'numeric_node'):
                return ctx.numeric_node(type(node.op), left, right)
            return _arithmetic(type(node.op), left, right) if ctx else None
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            arg = self.visit(node.operand, bound, in_index)
            if ctx and hasattr(ctx, 'numeric_node'):
                return ctx.numeric_node(ast.USub, arg)
            return -arg if ctx else None
        if isinstance(node, ast.Call) and not node.keywords:
            name = _name(node.func)
            entry = self.entries.get(name)
            if entry and entry['role'] == 'function':
                self.refs.add(name)
                if len(node.args) != len(entry['indices']):
                    raise ExpressionError('index_arity', f'{name} expects {len(entry["indices"])} arguments')
                args = [self.visit(arg, bound, in_index) for arg in node.args]
                return ctx.symbols[name](*args) if ctx else None
            if name in _BINDERS:
                if len(node.args) != 2 or not isinstance(node.args[1], ast.Tuple) or len(node.args[1].elts) != 3:
                    raise ExpressionError('parse_error', f'{name} requires a body and (variable, lower, upper)')
                var, lower, upper = node.args[1].elts
                key = _name(var)
                role = 'variable' if name == 'Integral' else 'index'
                if self.entry(key)['role'] != role:
                    raise ExpressionError('parse_error', f'{name} bound variable {key} must have role {role}')
                a = self.visit(lower, bound, in_index)
                b = self.visit(upper, bound, in_index)
                body = self.visit(node.args[0], bound | {key}, in_index)
                return getattr(ctx.sp, name)(body, (ctx.symbols[key], a, b)) if ctx else None
            if name not in _FUNCTIONS:
                raise ExpressionError('parse_error', f'call to {name} is not allowed')
            argc = len(node.args)
            minimum = 2 if name == 'Rational' else 1
            if argc < minimum or (name not in ('Min', 'Max') and argc > minimum):
                raise ExpressionError('parse_error', f'incorrect number of arguments for {name}')
            args = [self.visit(arg, bound, in_index) for arg in node.args]
            if ctx:
                if hasattr(ctx, 'numeric_node'):
                    return ctx.numeric_node(name, *args)
                if name == 'gamma' and args[0].is_Rational and abs(args[0]) > 50_000:
                    raise _Unprobeable('exact gamma exceeds the numeric work budget')
                if name == 'Rational' and any(not arg.is_Integer for arg in args):
                    return args[0] / args[1]
                return getattr(ctx.sp, name)(*args)
            return None
        raise ExpressionError('parse_error', f'{type(node).__name__} is not allowed')


def inspect_expression(text, symbols):
    """Return referenced declarations and lexically free indices, without importing SymPy."""
    entries = symbols if isinstance(symbols, dict) else {s['name']: s for s in symbols}
    reader = _Reader(entries)
    reader.read(text)
    return reader.refs, reader.indices


def _assumptions(domain):
    if domain == 'positive_integer':
        return {'positive': True, 'integer': True}
    if domain == 'real':
        return {'real': True}
    if domain == 'nonnegative':
        return {'nonnegative': True}
    return {'positive': True}


class Expressions:
    """Symbol environment used exclusively inside a verification worker."""
    def __init__(self, symbols, sizes=()):
        import sympy as sp
        self.sp = sp
        self.entries = {s['name']: s for s in symbols}
        self.sizes = dict(sizes) if isinstance(sizes, dict) else {s['symbol']: s['value'] for s in sizes}
        if any(type(n) is not int or n < 1 for n in self.sizes.values()):
            raise ExpressionError('check_error', 'each numeric size must be a positive integer')
        self.symbols = {}
        for name, row in self.entries.items():
            assumptions = _assumptions(row['domain'])
            if row['role'] == 'function':
                value = sp.Function(name)
            elif row['indices']:
                value = sp.IndexedBase(sp.Symbol(name, **assumptions), **assumptions)
            else:
                value = sp.Symbol(name, **assumptions)
            self.symbols[name] = value
        self._indices = {self.symbols[name] for name, row in self.entries.items() if row['role'] == 'index'}
        self._size_values = {self.symbols[name]: sp.Integer(self.sizes.get(name, 3))
                             for name, row in self.entries.items() if row['role'] == 'size'}
        self._parsed = {}

    def parse(self, text):
        if text not in self._parsed:
            self._parsed[text] = _Reader(self.entries, self).read(text)
        return self._parsed[text]

    def _match(self, pattern, node):
        if isinstance(pattern, self.sp.Symbol):
            return {} if pattern == node else None
        if not isinstance(node, self.sp.Indexed) or pattern.base != node.base:
            return None
        bindings = {}
        for var, value in zip(pattern.indices, node.indices, strict=True):
            if var in bindings and value != bindings[var]:
                return None
            bindings[var] = value
        return bindings

    def rules(self, pairs):
        sp = self.sp
        rules = list(pairs)
        for lhs, rhs in rules:
            if not (isinstance(lhs, sp.Symbol) or
                    isinstance(lhs, sp.Indexed) and all(arg in self._indices for arg in lhs.indices)):
                raise ExpressionError('check_error', f'invalid rewrite pattern {lhs}')
            free_rhs = self._rename(rhs, {lhs}) if isinstance(lhs, sp.Symbol) else rhs
            if any(self._match(lhs, node) is not None for node in sp.preorder_traversal(free_rhs)
                   if isinstance(node, (sp.Symbol, sp.Indexed))):
                raise ExpressionError('check_error', f'recursive rewrite rule for {lhs}')
        return rules

    def _rename(self, expr, avoid, env=None):
        """Alpha-convert conflicting binders. A limit binds its body and inner limits only."""
        sp = self.sp
        if env and expr in env:
            return env[expr]
        if isinstance(expr, (sp.Sum, sp.Product, sp.Integral)):
            scope = dict(env or {})
            limits = []
            for var, lo, hi in reversed(expr.limits):
                fresh = sp.Dummy(var.name, **var.assumptions0) if var in avoid else var
                limits.append((fresh, self._rename(lo, avoid, scope), self._rename(hi, avoid, scope)))
                scope[var] = fresh
            return expr.func(self._rename(expr.function, avoid, scope), *reversed(limits))
        if not expr.args or isinstance(expr, sp.IndexedBase):
            return expr
        args = tuple(self._rename(arg, avoid, env) for arg in expr.args)
        return expr if args == expr.args else expr.func(*args)

    def substitute(self, expr, bindings):
        """Simultaneous substitution for free occurrences, preserving bound variables."""
        if not bindings:
            return expr
        bindings = {key: self.sp.Integer(v) if type(v) is int else v for key, v in bindings.items()}
        avoid = set(bindings)
        for value in bindings.values():
            avoid.update(getattr(value, 'free_symbols', ()))
        return self._rename(expr, avoid).xreplace(bindings)

    def rewrite(self, expr, rules):
        if not rules:
            return expr
        sp = self.sp
        avoid = set()
        for lhs, rhs in rules:
            if isinstance(lhs, sp.Indexed):
                avoid.update(rhs.free_symbols.difference(lhs.indices))
            else:
                avoid.update(rhs.free_symbols | {lhs})

        def replace(node):
            for lhs, rhs in rules:
                binding = self._match(lhs, node)
                if binding is not None:
                    # Binding both the actual and formal index locally must preserve scope.
                    inner_avoid = set(binding)
                    for actual in binding.values():
                        inner_avoid.update(actual.free_symbols)
                    return self._rename(rhs, inner_avoid).xreplace(binding) if binding else rhs
            if not node.args or isinstance(node, sp.IndexedBase):
                return node
            if isinstance(node, sp.Indexed):
                return node.base[tuple(replace(arg) for arg in node.indices)]
            args = tuple(replace(arg) for arg in node.args)
            return node if args == node.args else node.func(*args)

        seen = set()
        for _ in range(8):
            expr = self._rename(expr, avoid)
            seen.add(expr)
            result = replace(expr)
            if result == expr:
                return result
            if result in seen:
                raise ExpressionError('check_error', 'cycle in rewrite rules')
            expr = result
        if replace(expr) != expr:
            raise ExpressionError('check_error', 'rewrite did not reach a fixpoint in eight passes')
        return expr

    def assignments(self, exprs):
        names = set().union(*(e.free_symbols for e in exprs)) & self._indices
        variables = sorted(names, key=str)
        ranges = [range(1, self.sizes.get(self.entries[v.name]['range'], 3) + 1) for v in variables]
        for values in itertools.product(*ranges):
            yield dict(zip(variables, values))

    def expand(self, expr, rules=()):
        sp = self.sp

        def expand_node(node):
            if isinstance(node, (sp.Sum, sp.Product)):
                var, lo, hi = node.limits[-1]
                lo, hi = expand_node(lo), expand_node(hi)
                if not lo.is_Integer or not hi.is_Integer:
                    raise _Unprobeable(f'non-integer limits in {node}')
                inner = node.func(node.function, *node.limits[:-1]) if len(node.limits) > 1 else node.function
                if hi < lo - 1:  # Karr convention for reversed finite sums and products.
                    terms = (expand_node(self.substitute(inner, {var: sp.Integer(i)})) for i in range(int(hi)+1, int(lo)))
                    return -sp.Add(*terms) if isinstance(node, sp.Sum) else 1/sp.Mul(*terms)
                terms = (expand_node(self.substitute(inner, {var: sp.Integer(i)})) for i in range(int(lo), int(hi)+1))
                return sp.Add(*terms) if isinstance(node, sp.Sum) else sp.Mul(*terms)
            if not node.args or isinstance(node, sp.IndexedBase):
                return node
            args = tuple(expand_node(arg) for arg in node.args)
            return node if args == node.args else node.func(*args)

        # A concrete diagonal can introduce a new Sum/Product via its rewrite.
        for _ in range(9):
            expr = self.rewrite(expand_node(expr.xreplace(self._size_values)), rules)
            if not expr.has(sp.Sum, sp.Product):
                return expr
        raise ExpressionError('check_error', 'numeric expansion did not reach a fixpoint')

    def probe(self, pairs, rules=(), contexts=None):
        import mpmath as mp
        from sympy.core.function import AppliedUndef

        def report(status, message, error=None, example=None):
            return dict(status=status, method='numeric', message=message,
                        max_rel_error=error, counterexample=example)

        inputs = {}
        programs = []
        try:
            for pos, (lhs, rhs) in enumerate(pairs):
                lhs, rhs = self.rewrite(lhs, rules), self.rewrite(rhs, rules)
                for indices in self.assignments([lhs, rhs]):
                    a, b = (self.expand(self.substitute(e, indices), rules) for e in (lhs, rhs))
                    if a.has(AppliedUndef) or b.has(AppliedUndef):
                        raise _Unprobeable('cannot sample a declared function without a body')
                    integral = a.has(self.sp.Integral) or b.has(self.sp.Integral)
                    build = _NumericProgram(self, inputs, mp if integral else math)
                    # A residual written as a sum equated to zero needs the scale
                    # of its constituent terms to measure cancellation error.
                    residual = a if b == 0 else b if a == 0 else None
                    terms = [build.compile(t) for t in residual.args] if residual is not None and residual.is_Add else []
                    point = {**(contexts[pos] if contexts else {}), **indices}
                    programs.append((build.compile(a), build.compile(b), terms, point, pos, 1e-6 if integral else 1e-8))
        except _Unprobeable as exc:
            return report('inconclusive', str(exc))

        rng = random.Random(731813)
        maximum = 0.
        valid = 0
        for _ in range(50):
            values = {symbol: self._sample(rng, name) for symbol, name in inputs.items()}
            try:
                for left, right, terms, indices, pos, tolerance in programs:
                    a, b = float(left(values)), float(right(values))
                    if not math.isfinite(a) or not math.isfinite(b):
                        raise ValueError('non-finite value')
                    scale = max([abs(a), abs(b)] + [abs(float(term(values))) for term in terms])
                    if not math.isfinite(scale):
                        raise ValueError('non-finite residual term')
                    error = abs(a/scale - b/scale) if scale else 0.
                    maximum = max(maximum, error)
                    if error > tolerance:
                        example = {'symbols': {str(k): v for k, v in values.items()},
                                   'indices': {str(k): int(v) for k, v in indices.items()},
                                   'equation_index': pos, 'lhs': a, 'rhs': b}
                        return report('fail', f'counterexample {example}', maximum, example)
            except (ValueError, TypeError, ArithmeticError):
                continue
            valid += 1
            if valid == 5:
                return report('pass', 'five finite domain draws at every free-index combination', maximum)
        return report('inconclusive', 'insufficient finite domain draws after 50 attempts')

    def _sample(self, rng, name):
        domain = self.entries[name]['domain']
        if domain == 'positive':
            return math.exp(rng.uniform(math.log(.3), math.log(3)))
        if domain == 'positive_integer':
            return self.sizes.get(name, 3) if self.entries[name]['role'] == 'size' else rng.randint(1, 6)
        lo, hi = {'nonnegative': (0, 3), 'unit_interval': (.05, .95),
                  'gt_one': (1.5, 6), 'real': (-2, 2)}[domain]
        return rng.uniform(lo, hi)


class _Unprobeable(ValueError):
    pass


class _NumericProgram:
    """Compile math nodes to closures over a draw. No string or generated code execution."""
    def __init__(self, ctx, inputs, lib):
        self.ctx = ctx
        self.inputs = inputs
        self.lib = lib

    def compile(self, expr, bound=frozenset()):
        sp, lib = self.ctx.sp, self.lib
        if isinstance(expr, (sp.Symbol, sp.Indexed)):
            if expr not in bound:
                name = str(expr.base.label) if isinstance(expr, sp.Indexed) else expr.name
                if name not in self.ctx.entries:
                    raise _Unprobeable(f'missing domain for {name}')
                if isinstance(expr, sp.Indexed):
                    for arg, key in zip(expr.indices, self.ctx.entries[name]['indices']):
                        limit = self.ctx.sizes.get(self.ctx.entries[key]['range'], 3)
                        if not arg.is_Integer or not 1 <= int(arg) <= limit:
                            raise _Unprobeable(f'{expr} is outside the declared index range')
                self.inputs[expr] = name
            return lambda values: values[expr]
        if isinstance(expr, sp.Integral):
            var, lo, hi = expr.limits[-1]
            lower, upper = self.compile(lo, bound), self.compile(hi, bound)
            integrand = (sp.Integral(expr.function, *expr.limits[:-1]) if len(expr.limits)>1
                         else expr.function)
            body = self.compile(integrand, bound | {var})
            def integrate(v):
                local = v.copy()
                def f(x):
                    local[var] = x
                    return body(local)
                return lib.quad(f, [lower(v), upper(v)])
            return integrate
        if expr is sp.zoo or expr is sp.nan:
            return lambda v: math.nan
        if expr.is_Number or expr in (sp.pi, sp.E):
            if expr is sp.oo:
                value = math.inf
            elif expr is -sp.oo:
                value = -math.inf
            elif expr.is_Integer:
                value = int(expr)
            else:
                value = float(expr)
            return lambda v: value
        ops = {sp.Add: sum, sp.Mul: math.prod, sp.Min: min, sp.Max: max}
        args = tuple(self.compile(arg, bound) for arg in expr.args)
        if expr.func in ops:
            reduce = ops[expr.func]
            return lambda v: reduce(arg(v) for arg in args)
        if expr.func == sp.Pow:
            base, power = args
            return lambda v: base(v) ** power(v)
        unary = {sp.log: lib.log, sp.exp: lib.exp, sp.Abs: abs, sp.gamma: lib.gamma,
                 sp.floor: lib.floor, sp.re: lambda x: x.real, sp.im: lambda x: x.imag}
        if expr.func in unary:
            f, arg = unary[expr.func], args[0]
            return lambda v: f(arg(v))
        raise _Unprobeable(f'numeric evaluation unavailable for {expr.func.__name__}')

# Check execution
import json
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path


VERSION = "p1.1"


def _outcome(status, message, method="symbolic", counterexample=None, max_rel_error=None):
    return dict(status=status, message=message, method=method,
                counterexample=counterexample, max_rel_error=max_rel_error)


def _symbolic(pairs, timed=False):
    import sympy as sp
    for lhs, rhs in pairs:
        difference = lhs - rhs
        if difference == 0:
            continue
        # Closed forms can cost more than enumeration or direct quadrature.
        if not timed and (difference.has(sp.Sum, sp.Product, sp.Integral) or sp.count_ops(difference) > 50):
            return False
        try:
            equal = sp.simplify(difference) == 0
        except (ArithmeticError, NotImplementedError, ValueError, TypeError):
            equal = False
        if not equal:
            return False
    return True


def _compare(ctx, pairs, rules, numeric=False, contexts=None):
    if not numeric and _symbolic(pairs):
        return _outcome("pass", "equal symbolically", max_rel_error=0.0)
    return ctx.probe(pairs, rules, contexts=contexts)


def _branch_domain(ctx, branch):
    """Return numeric obligations for bounds SymPy assumptions cannot express."""
    import sympy as sp
    checks = []
    for unknown, value in branch.items():
        name = str(unknown.base.label if isinstance(unknown, sp.Indexed) else unknown)
        domain = ctx.entries[name]["domain"]
        if value.is_real is False:
            return None
        if value.is_real is None:
            checks.append((sp.im(value), sp.S.Zero))
        if domain == "real":
            continue
        if domain == "positive_integer":
            if value.is_integer is False:
                return None
            if value.is_integer is None:
                checks.append((sp.floor(value), value))
        bounds = [value - 1] if domain == "gt_one" else [value]
        if domain == "unit_interval":
            bounds.append(1 - value)
        for margin in bounds:
            strict = domain not in ("nonnegative", "unit_interval")
            sign = margin.is_positive if strict else margin.is_nonnegative
            if sign is False:
                return None
            if sign is None:
                checks.append((margin / sp.Abs(margin), sp.S.One) if strict
                              else (margin, sp.Abs(margin)))
    return checks


def _solve_check(ctx, check, source, target, rules, expr):
    import sympy as sp
    unknowns = [ctx.parse(name) for name in check["unknowns"]]
    if not unknowns or any(not isinstance(u, (sp.Symbol, sp.Indexed)) for u in unknowns):
        raise ValueError("unknowns must list variables to solve for")
    equations = [expr(eq["lhs"]) - expr(eq["rhs"])
                 for key in check["solve_from"] for eq in source[key]]
    if not equations:
        raise ValueError("solve_from must supply equations")
    nontrivial = [eq for eq in equations if eq != 0]
    try:
        solutions = sp.solve(nontrivial, unknowns, dict=True) if nontrivial else [{}]
    except NotImplementedError as exc:
        return _outcome("inconclusive", f"system could not be solved: {exc}")
    last_failure = uncertain = None
    for branch in solutions:
        bounds = _branch_domain(ctx, branch)
        if bounds is None:
            continue
        lhs, rhs = (ctx.substitute(side, branch) for side in target)
        report = _compare(ctx, [(lhs, rhs), *bounds], rules)
        if report["status"] == "pass":
            return report
        if report["status"] == "fail":
            last_failure = report
        else:
            uncertain = report
    return uncertain or last_failure or _outcome("fail", "no solution branch in the declared domains",
        counterexample={"branches": [{str(k): str(v) for k, v in b.items()} for b in solutions]})


def _optimization(ctx, check, results, rules, expr):
    import sympy as sp
    choices = [ctx.parse(t) for t in check["choice_variables"]]
    multipliers = [ctx.parse(t) for t in check["multipliers"]]
    variables = choices + multipliers
    if not choices or len(set(variables)) != len(variables) or any(
            not isinstance(x, (sp.Symbol, sp.Indexed)) for x in variables):
        raise ValueError("choice_variables and multipliers must be distinct variables")
    if len(check["constraints"]) != len(multipliers):
        raise ValueError("constraints require one multiplier each")
    if check["sense"] not in ("max", "min"):
        raise ValueError("sense must be max or min")
    def expanded(text):
        return ctx.expand(expr(text), rules)

    objective = expanded(check["objective"])
    constraints = [expanded(t) for t in check["constraints"]]
    solutions = [(expanded(eq["lhs"]), expanded(eq["rhs"])) for eq in check["solution"]]
    results = [(expanded(eq["lhs"]), expanded(eq["rhs"])) for eq in results]
    indexed = any(isinstance(v, sp.Indexed) for v in variables)
    pairs, contexts, labels = [], [], []
    def obligation(lhs, rhs, point, label):
        pairs.append((lhs, rhs))
        contexts.append(point)
        labels.append(label)

    for outer in ctx.assignments([objective, *constraints, *multipliers]):
        # Free outer indices identify distinct problems (e.g. one per region).
        # Indices summed inside the objective identify that problem's vector of choices.
        def instances(expressions):
            localized = [ctx.substitute(v, outer) for v in expressions]
            for point in ctx.assignments(localized):
                yield tuple(ctx.substitute(v, point) for v in localized), {**outer, **point}

        def concrete(templates):
            return [(v, point) for template in templates for (v,), point in instances([template])]

        local_choices = concrete(choices)
        wanted = {v for v, point in local_choices + concrete(multipliers)}
        values = {}
        for solution in solutions:
            for (key, value), point in instances(solution):
                if key not in wanted:
                    raise ValueError(f"solution gives non-choice/non-multiplier {key}")
                if key in values and values[key] != value:
                    raise ValueError(f"conflicting solution values for {key}")
                values[key] = value
        if wanted - values.keys():
            missing = ", ".join(sorted(map(str, wanted - values.keys())))
            raise ValueError(f"solution missing choice variable or multiplier: {missing}")
        local_constraints = [ctx.substitute(v, outer) for v in constraints]
        lagrangian = ctx.substitute(objective, outer) - sum(
            ctx.substitute(m, outer)*g for m, g in zip(multipliers, local_constraints))
        for x, point in local_choices:
            obligation(ctx.substitute(lagrangian.diff(x), values), sp.S.Zero, point, f"FOC for {x}")
        for i, constraint in enumerate(local_constraints):
            obligation(ctx.substitute(constraint, values), sp.S.Zero, outer, f"constraints[{i}]")
        for i, result in enumerate(results):
            for (lhs, rhs), point in instances(result):
                obligation(ctx.substitute(lhs, values), ctx.substitute(rhs, values), point, f"results[{i}]")
    report = _compare(ctx, pairs, rules, numeric=indexed, contexts=contexts)
    if report["status"] == "fail":
        condition = report["counterexample"]["equation_index"]
        report["message"] = f"{labels[condition]}: {report['message']}"
    return report


def _homogeneity(ctx, check, scale, rules, expr):
    import sympy as sp
    expression = expr(check["expression"])
    degree = ctx.parse(check["degree"])
    names = set(check["scaled"]) & ctx.entries.keys()
    selected = {ctx.parse(name) for name in check["scaled"] if name not in names}
    selected.update(ctx.symbols[name] for name in names)
    def scaled(node, bound):
        if node in selected and node not in bound:
            return scale * node
        if isinstance(node, sp.Indexed):
            return scale * node if node.base in selected else node
        if isinstance(node, (sp.Sum, sp.Product, sp.Integral)):
            limits = []
            for var, low, high in reversed(node.limits):
                limits.append((var, scaled(low, bound), scaled(high, bound)))
                bound = bound | {var}
            return node.func(scaled(node.function, bound), *reversed(limits))
        if not node.args:
            return node
        return node.func(*(scaled(child, bound) for child in node.args))

    return _compare(ctx, [(scaled(expression, set()), scale**degree * expression)], rules)


def _calculate(doc, step, check, phase):
    symbols = doc["symbols"]
    if check["kind"] == "homogeneity":
        scale_name = "scale_factor"
        used = {s["name"] for s in symbols}
        while scale_name in used:
            scale_name += "_"
        symbols = [*symbols, dict(name=scale_name, role="parameter", domain="positive",
                                  indices=[], range="")]
    ctx = Expressions(symbols, check["sizes"])
    source = doc["source"]
    pairs = []
    for use in check["use"]:
        if use["step"] not in step["premises"]:
            raise ValueError(f"use_not_premise: {use['step']}")
        for equation in source[use["step"]]:
            lhs, rhs = (ctx.parse(equation[k]) for k in ("lhs", "rhs"))
            pairs.append((lhs, rhs) if use["direction"] == "forward" else (rhs, lhs))
    rules = ctx.rules(pairs)
    def expr(text):
        return ctx.rewrite(ctx.parse(text), rules)

    kind = check["kind"]
    if kind in ("identity", "numeric", "solve"):
        index = check["result_index"]
        if not 0 <= index < len(step["results"]):
            raise ValueError(f"result_index {index} is outside results")
        target = tuple(expr(step["results"][index][k]) for k in ("lhs", "rhs"))
        if kind == "solve":
            if set(check["solve_from"]) - set(step["premises"]):
                raise ValueError("solve_from must name direct premises")
            return _solve_check(ctx, check, source, target, rules, expr)
        if phase == "symbolic":
            if _symbolic([target], timed=True):
                return _outcome("pass", "equal symbolically", max_rel_error=0.0)
            return None    # ask the supervisor for numeric fallback
        return ctx.probe([target], rules)
    if kind == "optimization":
        return _optimization(ctx, check, step["results"], rules, expr)
    if kind == "homogeneity":
        return _homogeneity(ctx, check, ctx.symbols[scale_name], rules, expr)
    raise ValueError(f"unknown check kind {kind}")


def _worker():
    # The ready frame separates SymPy startup (document budget) from a check's
    # compute budget. All subsequent frames are JSON and carry exactly one job.
    doc = json.loads(sys.stdin.buffer.readline())
    import sympy
    print('{"ready":true}', flush=True)
    for line in sys.stdin.buffer:
        sid, index, phase = json.loads(line)
        step = doc["steps"][sid]
        try:
            result = _calculate(doc, step, step["checks"][index], phase)
            payload = json.dumps(result, allow_nan=False)
        except _Unprobeable as exc:
            payload = json.dumps(_outcome("inconclusive", str(exc), "numeric"))
        except Exception as exc:
            payload = json.dumps(_outcome("error", f"check_error: {type(exc).__name__}: {exc}"))
        print(payload, flush=True)


class _Worker:
    def __init__(self):
        self.process = subprocess.Popen([sys.executable, "-I", str(Path(__file__).resolve()), "--worker"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.requests = queue.Queue()
        self.responses = queue.Queue()
        self.io = threading.Thread(target=self._exchange, daemon=True)
        self.io.start()

    def _exchange(self):
        # A large header can fill a pipe before the interpreter starts. Keep
        # both blocking operations off the supervisor so its deadline covers I/O.
        while (data := self.requests.get()) is not None:
            try:
                self.process.stdin.write(data + b"\n")
                self.process.stdin.flush()
                self.responses.put(self.process.stdout.readline())
            except OSError as exc:
                self.responses.put(exc)
                return

    def request(self, data, deadline):
        self.requests.put(data)
        try:
            line = self.responses.get(timeout=max(0, deadline - time.monotonic()))
        except queue.Empty:
            raise TimeoutError("timeout") from None
        if isinstance(line, OSError):
            raise line
        if not line:
            raise OSError("isolated verification worker exited before replying")
        return json.loads(line)

    def close(self):
        if self.process.poll() is None:
            self.process.kill()
        self.process.wait()
        self.requests.put(None)
        self.io.join()
        try:
            self.process.stdin.close()
        except BrokenPipeError:
            pass  # a worker killed during a write can leave buffered bytes
        self.process.stdout.close()


def run_checks(doc, jobs, timeout=20, document_timeout=300):
    """Yield (step id, check result) from an isolated, restartable JSON-lines worker."""
    deadline = time.monotonic() + min(document_timeout, 300)
    steps = {s["id"]: {k: s[k] for k in ("premises", "results", "checks")} for s in doc["steps"]}
    source = {a["id"]: a["formulas"] for a in doc["assumptions"]}
    source.update({key: step["results"] for key, step in steps.items()})
    header = json.dumps(dict(symbols=doc["symbols"], steps=steps, source=source),
                        ensure_ascii=True, allow_nan=False).encode("ascii")
    worker = None
    def start(until):
        nonlocal worker
        if worker is None:
            if time.monotonic() >= until:
                raise TimeoutError("timeout")
            worker = _Worker()
            if worker.request(header, until) != {"ready": True}:
                raise OSError("verification worker initialization failed")

    def stop():
        nonlocal worker
        if worker is not None:
            worker.close()
            worker = None

    try:
        for sid, index in jobs:
            kind = steps[sid]["checks"][index]["kind"]
            began = time.monotonic()
            result = None
            try:
                if began >= deadline:
                    raise TimeoutError("document timeout")
                start(deadline)
                check_deadline = min(time.monotonic() + timeout, deadline)
                if kind == "identity":
                    # Windows cannot interrupt simplify in-process. Reserve a
                    # fraction of the job for a fresh worker to probe numerically.
                    symbolic_deadline = min(check_deadline, time.monotonic() + min(1.5, timeout * 0.35))
                    try:
                        result = worker.request(json.dumps([sid, index, "symbolic"]).encode(), symbolic_deadline)
                    except TimeoutError:
                        stop()
                if result is None:
                    start(check_deadline)
                    result = worker.request(json.dumps([sid, index, "check"]).encode(), check_deadline)
            except TimeoutError:
                stop()
                msg = "document timeout" if time.monotonic() >= deadline else "timeout"
                result = _outcome("inconclusive", msg, "worker")
            except (OSError, ValueError) as exc:
                stop()
                result = _outcome("error", f"check_error: {exc}", "worker")
            if result["status"] != "pass":
                message = f"{sid}.checks[{index}]: {result['status']}: {result['message']}"
                if result["counterexample"] and "counterexample" not in message:
                    message += " " + json.dumps(result["counterexample"], ensure_ascii=False)
                result["message"] = message
            result.update(index=index, kind=kind, seconds=round(time.monotonic() - began, 6))
            yield sid, result
    finally:
        stop()


if __name__ == "__main__" and sys.argv[1:] == ["--worker"]:
    _worker()
