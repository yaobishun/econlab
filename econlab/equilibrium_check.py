"""Evaluate derivation equations on numeric equilibrium data and trace a single point."""

import ast
import csv
import hashlib
import json
import re
import warnings
from pathlib import Path
from time import perf_counter

import numpy as np
import sympy as sp
from scipy.io import loadmat
from scipy.sparse import issparse
from scipy.special import gamma
from sympy.core.function import AppliedUndef

from derivation_verifier import ExpressionError, Expressions, inspect_expression


def _csv_columns(path):
    with path.open(encoding='utf-8-sig', newline='') as stream:
        reader = csv.reader(stream)
        header = next(reader, None)
        if not header:
            raise ValueError('expected a CSV header')
        columns = [[] for _ in header]
        for row in reader:
            if not row:
                continue
            if len(row) != len(header):
                raise ValueError(f'CSV row {reader.line_num} has {len(row)} fields, expected {len(header)}')
            for column, field in zip(columns, row):
                column.append(field)
        numeric = {}
        for name, column in zip(header, columns):
            try:
                numeric[name] = np.asarray(column, dtype=float)
            except ValueError:
                continue
        return numeric


def load(path, alias=""):
    """Load numeric entries as squeezed float arrays, optionally prefixing their names."""
    path = Path(path)
    suffix = path.suffix.lower()
    try:
        if suffix == '.mat':
            with warnings.catch_warnings():
                warnings.filterwarnings('ignore', message='Duplicate variable name "None" in stream')
                raw = {k: v for k, v in loadmat(path).items() if not k.startswith('__')}
        elif suffix == '.npz':
            raw = {}
            with np.load(path, allow_pickle=False) as archive:
                for key in archive.files:
                    try:
                        raw[key] = archive[key]
                    except ValueError as exc:
                        if 'Object arrays cannot be loaded' not in str(exc):
                            raise
        elif suffix == '.json':
            with path.open(encoding='utf-8-sig') as stream:
                raw = json.load(stream)
            if not isinstance(raw, dict):
                raise ValueError('expected a top-level JSON object')
        elif suffix == '.csv':
            raw = _csv_columns(path)
        else:
            raise ValueError(f'unsupported extension {suffix!r}')
        arrays = {}
        for key, value in raw.items():
            try:
                array = value.toarray() if issparse(value) else np.asarray(value)
            except (ValueError, TypeError):
                continue  # Ragged lists in a JSON object are not numeric arrays.
            if array.dtype.kind in 'biufc':
                arrays[f'{alias}.{key}' if alias else key] = np.asarray(array, dtype=float).squeeze()
        return arrays
    except Exception as exc:
        raise ValueError(f'cannot load {path}: {exc}') from exc


_DATA_BINARY = {ast.Add: np.add, ast.Sub: np.subtract, ast.Mult: np.multiply,
                ast.Div: np.divide, ast.Pow: np.power, ast.BitAnd: np.logical_and,
                ast.BitOr: np.logical_or}
_DATA_COMPARE = {ast.Eq: np.equal, ast.NotEq: np.not_equal, ast.Lt: np.less,
                 ast.LtE: np.less_equal, ast.Gt: np.greater, ast.GtE: np.greater_equal}
_DATA_FUNCTIONS = {'exp': np.exp, 'log': np.log, 'sqrt': np.sqrt, 'abs': np.abs,
                   'T': np.transpose, 'diag': np.diag,
                   'geomean': lambda x: np.exp(np.mean(np.log(x)))}


def _data_integer(node):
    if isinstance(node, ast.Constant) and type(node.value) is int:
        return node.value
    if (isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub)
            and isinstance(node.operand, ast.Constant) and type(node.operand.value) is int):
        return -node.operand.value
    raise ValueError('expected an integer constant')


def _data_slot(node):
    if isinstance(node, ast.Slice) and node.lower is node.upper is node.step is None:
        return slice(None)
    return _data_integer(node)


def _data_name(node):
    if isinstance(node, ast.Name) and '__' not in node.id:
        return node.id
    if isinstance(node, ast.Attribute) and '__' not in node.attr:
        return _data_name(node.value) + '.' + node.attr
    raise ValueError('expected a data name or dotted alias')


def data_eval(expr, data):
    """Interpret only numeric array expressions and exact name lookups in data."""
    def read(node):
        if isinstance(node, ast.Constant) and type(node.value) in (float, int):
            return np.asarray(node.value, dtype=float)
        if isinstance(node, (ast.Name, ast.Attribute)):
            key = _data_name(node)
            if key not in data:
                raise ValueError(f'unknown data name {key!r}')
            return np.asarray(data[key], dtype=float)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            return -read(node.operand)
        if isinstance(node, ast.BinOp) and type(node.op) in _DATA_BINARY:
            value = _DATA_BINARY[type(node.op)](read(node.left), read(node.right))
            return np.asarray(value, dtype=float)
        if isinstance(node, ast.Compare):
            left = read(node.left)
            matches = True
            for op, arg in zip(node.ops, node.comparators):
                if type(op) not in _DATA_COMPARE:
                    raise ValueError(f'unsupported comparison {type(op).__name__}')
                right = read(arg)
                matches = np.logical_and(matches, _DATA_COMPARE[type(op)](left, right))
                left = right
            return np.asarray(matches, dtype=float)
        if isinstance(node, ast.Subscript):
            slots = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
            if not slots:
                raise ValueError('expected an integer subscript or full slice')
            return read(node.value)[tuple(_data_slot(slot) for slot in slots)]
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
            name = node.func.id
            if name == 'sum' and len(node.args) == 2:
                return np.sum(read(node.args[0]), axis=_data_integer(node.args[1]))
            if name in _DATA_FUNCTIONS and len(node.args) == 1:
                return _DATA_FUNCTIONS[name](read(node.args[0]))
            raise ValueError(f'unknown function or incorrect arguments for {name!r}')
        raise ValueError(f'unsupported data syntax {type(node).__name__}')

    try:
        if not isinstance(expr, str):
            raise ValueError('expected a string')
        with np.errstate(all='ignore'):
            return np.asarray(read(ast.parse(expr.strip(), mode='eval').body), dtype=float)
    except (ValueError, SyntaxError, TypeError, IndexError, RecursionError, OverflowError) as exc:
        raise ValueError(f'data expression: {exc}') from None


def _bindings(case, data, entries, report):
    values, sizes, errors = {}, report['sizes'], report['errors']

    def items(key, kind):
        value = case.get(key, kind())
        if not isinstance(value, kind):
            errors.append(f'{key}: expected a {kind.__name__}')
            return kind()
        return value

    def bind(name, array, axes):
        if name not in entries:
            raise ValueError(f'undeclared symbol {name!r}')
        if name in values:
            raise ValueError(f'duplicate binding for {name}')
        declared = entries[name]['indices']
        if axes is None:
            axes = declared
        if (not isinstance(axes, list) or not all(isinstance(a, str) for a in axes)
                or sorted(axes) != sorted(declared) or array.ndim != len(axes)):
            raise ValueError(f'axes {axes!r} for shape {array.shape} must match declared indices {declared}')

        # Check the whole binding before adding any inferred sizes to the report.
        dimensions = [(entries[a]['range'], n) for a, n in zip(axes, array.shape)]
        if entries[name]['role'] == 'size':
            n = float(array)
            if not n.is_integer() or n < 1:
                raise ValueError(f'size {name} must be a positive integer, got {n}')
            dimensions.append((name, int(n)))
        inferred = {}
        for size, n in dimensions:
            if not 1 <= n <= np.iinfo(np.intp).max:
                raise ValueError(f'size {size}={n} is outside the positive NumPy index range')
            old = inferred.get(size, sizes.get(size))
            if old is not None and old != n:
                raise ValueError(f'size_conflict: {size} has sizes {old} and {n}')
            inferred[size] = n
        remaining, permutation = list(axes), []
        for axis in declared:
            slot = remaining.index(axis)
            permutation.append(slot)
            remaining[slot] = None
        values[name] = array.transpose(permutation)
        sizes.update(inferred)
        return axes

    for row in items('bindings', list):
        try:
            if not isinstance(row, dict):
                raise ValueError('expected an object with symbol and expr')
            name, expr = row['symbol'], row['expr']
            array = data_eval(expr, data)
            axes = bind(name, array, row.get('axes'))
            report['bindings'].append(dict(symbol=name, expr=expr, axes=list(axes),
                shape=list(array.shape), sha256=hashlib.sha256(np.ascontiguousarray(array)).hexdigest()))
        except (KeyError, ValueError, TypeError) as exc:
            label = row.get('symbol', '?') if isinstance(row, dict) else '?'
            errors.append(f'binding {label}: {exc}')
    for name, value in items('scalars', dict).items():
        try:
            array = np.asarray(value)
            if array.ndim or array.dtype.kind not in 'ifu':
                raise ValueError('expected a numeric scalar')
            bind(name, np.asarray(array, dtype=float), [])
        except (KeyError, ValueError, TypeError) as exc:
            errors.append(f'scalar {name}: {exc}')

    ranges = {key: range(1, n + 1) for key, n in sizes.items()}
    positions = {name: ranges[row['range']] for name, row in entries.items()
                 if row['role'] == 'index' and row['range'] in ranges}
    for mask in items('masks', list):
        try:
            if not isinstance(mask, dict):
                raise ValueError('expected an object with index and expr')
            index = mask['index']
            if index not in positions:
                raise ValueError(f'index {index!r} has no known range')
            full = ranges[entries[index]['range']]
            selected = data_eval(mask['expr'], data)
            if selected.shape != (len(full),):
                raise ValueError(f'expected a vector of length {len(full)}, got shape {selected.shape}')
            current = positions[index]
            if isinstance(current, range):
                positions[index] = np.flatnonzero(selected) + 1
            else:
                positions[index] = current[selected[current - 1] != 0]
        except (KeyError, ValueError, TypeError) as exc:
            label = mask.get('index', '?') if isinstance(mask, dict) else '?'
            errors.append(f'mask {label}: {exc}')
    return values, positions


class _Quotient(sp.Function):
    """Keep division as one floating-point operation, including for Rational(a,b)."""
    nargs = 2


class _NumericExpressions(Expressions):
    """Use the P1 reader, preserving operations such as w[n]/w[n] at a zero wage."""
    def numeric_node(self, op, *args):
        if op in (ast.Div, 'Rational'):
            return _Quotient(*args)
        if op == ast.USub:
            return sp.Mul(-1, args[0], evaluate=False)
        if op == ast.Sub:
            return sp.Add(args[0], sp.Mul(-1, args[1], evaluate=False), evaluate=False)
        factory = getattr(sp, op) if isinstance(op, str) else {
            ast.Add: sp.Add, ast.Mult: sp.Mul, ast.Pow: sp.Pow}[op]
        return factory(*args, evaluate=False)


class _Field:
    """An ndarray with one distinct index per dimension. Scalars have no axes."""
    def __init__(self, value, axes=()):
        self.value = np.asarray(value)
        self.axes = axes

    def align(self, axes):
        if axes == self.axes:
            return self.value
        order = [self.axes.index(axis) for axis in axes if axis in self.axes]
        slots = tuple(slice(None) if axis in self.axes else None for axis in axes)
        return self.value.transpose(order)[slots]


def _axes(fields):
    return tuple(dict.fromkeys(axis for field in fields for axis in field.axes))


class _Unavailable(ValueError):
    """A well-formed equation whose inputs or numeric operation are unavailable."""


_MATH_OPS = {sp.Add: np.add, sp.Mul: np.multiply, sp.Pow: np.float_power, _Quotient: np.divide,
             sp.exp: np.exp, sp.log: np.log, sp.Abs: np.abs, sp.gamma: gamma,
             sp.Min: np.minimum, sp.Max: np.maximum}


class _Evaluator:
    def __init__(self, math, steps, values, positions, report, stop):
        self.math, self.values, self.positions = math, values, positions
        self.report, self.stop = report, stop
        self.free = {}  # Materialize unmasked coordinates only when a free index is used.
        self.values.update(report['sizes'])
        self.definitions = {}
        # Match the literal declared left side before any symbolic simplification.
        patterns = {name + ('[' + ','.join(s['indices']) + ']' if s['indices'] else ''): name
                    for name, s in math.entries.items() if s['role'] not in ('function', 'index')}
        for step in steps:
            if step['type'] == 'definition':
                for eq in step['results']:
                    lhs = re.sub(r'\s*([\[\],])\s*', r'\1', eq['lhs'].strip())
                    name = patterns.get(lhs)
                    if name is not None:
                        self.definitions.setdefault(name, []).append(eq['rhs'])

    def check_time(self):
        if perf_counter() >= self.stop:
            raise TimeoutError('timeout')

    def prepare(self, expressions):
        """Find all missing leaves and materialize unique definitions in dependency order."""
        missing, pending = set(), {}

        def visit(expr, trail):
            self.check_time()
            if expr.has(sp.Integral):
                raise _Unavailable('Integral is not supported on equilibrium arrays')
            functions = expr.atoms(AppliedUndef)
            if functions:
                names = ', '.join(sorted({f.func.__name__ for f in functions}))
                raise _Unavailable(f'declared function: {names}')
            for symbol in sorted(expr.atoms(sp.Symbol), key=str):
                name = symbol.name
                entry = self.math.entries[name]
                if entry['role'] == 'index':
                    if name not in self.positions:
                        missing.add(entry['range'] or name)
                elif name not in self.values and name not in pending:
                    definitions = self.definitions.get(name, ())
                    if len(definitions) != 1:
                        missing.add(name)
                        continue
                    if name in trail:
                        raise ValueError('definition_cycle: ' + ' -> '.join((*trail, name)))
                    rhs = self.math.parse(definitions[0])
                    visit(rhs, (*trail, name))
                    for index in entry['indices']:
                        if index not in self.positions:
                            missing.add(self.math.entries[index]['range'] or index)
                    pending[name] = rhs

        for expr in expressions:
            visit(expr, ())
        if missing:
            raise _Unavailable('missing_binding: ' + ', '.join(sorted(missing)))
        for name, rhs in pending.items():
            # Formal axes cover their full domains. Use-site indices apply their own
            # masks at lookup, while binders inside the definition retain their masks.
            axes = tuple(self.math.entries[name]['indices'])
            scope = self.free.copy()
            for axis in axes:
                size = self.report['sizes'][self.math.entries[axis]['range']]
                scope[axis] = _Field(np.arange(1, size + 1), (axis,))
            field = self.expr(rhs, scope)
            if not set(field.axes).issubset(axes):
                raise ValueError(f'definition {name} has unexpected free indices {field.axes}')
            shape = tuple(scope[a].value.size for a in axes)
            self.values[name] = np.broadcast_to(field.align(axes), shape)
            self.report['resolved_definitions'].append(name)

    def expr(self, node, scope):
        self.check_time()
        if isinstance(node, sp.Symbol):
            name = node.name
            if name in scope:
                return scope[name]
            if name in self.positions:
                if name not in self.free:
                    pos = self.positions[name]
                    if isinstance(pos, range):
                        pos = np.arange(pos.start, pos.stop, dtype=np.intp)
                    self.free[name] = _Field(pos, (name,))
                return self.free[name]
            return _Field(self.values[name])
        if isinstance(node, sp.Indexed):
            array = self.values[node.base.label.name]
            slots = [self.expr(arg, scope) for arg in node.indices]
            axes = _axes(slots)
            offsets, valid = [], True
            for slot, length in zip(slots, array.shape):
                index = slot.align(axes)
                inside = (index >= 1) & (index <= length) & (np.floor(index) == index)
                if not np.all(inside):
                    valid = valid & inside
                    index = np.where(inside, index, 1)
                offsets.append(index.astype(np.intp) - 1)
            # Out-of-domain accesses matter only at evaluated positions. An enclosing
            # variable-limit sum may discard them with its range mask.
            value = array[tuple(offsets)]
            return _Field(value if valid is True else np.where(valid, value, np.nan), axes)
        if isinstance(node, (sp.Sum, sp.Product)):
            return self.reduce(node, node.limits, scope)
        if node.is_Number or node in (sp.pi, sp.E):
            return _Field(float(node))
        op = _MATH_OPS.get(node.func)
        if op is None:
            raise _Unavailable(f'cannot vectorize {node.func.__name__}')
        fields = [self.expr(arg, scope) for arg in node.args]
        axes = _axes(fields)
        args = [np.asarray(f.align(axes), dtype=float) for f in fields]
        if len(args) == 1:
            return _Field(op(args[0]), axes)
        value = args[0]
        for arg in args[1:]:
            value = op(value, arg)
        return _Field(value, axes)

    def reduce(self, node, limits, scope):
        if not limits:
            return self.expr(node.function, scope)
        symbol, lower, upper = limits[-1]
        lo, hi = (self.expr(bound, scope) for bound in (lower, upper))
        bounds_axes = _axes((lo, hi))
        lo, hi = lo.align(bounds_axes), hi.align(bounds_axes)
        # P1 uses the Karr convention for reversed bounds: (4,1) reduces positions 2,3.
        reverse = hi < lo
        first, last = np.where(reverse, hi + 1, lo), np.where(reverse, lo - 1, hi)
        name = symbol.name
        size = self.report['sizes'][self.math.entries[name]['range']]
        valid = (np.isfinite(lo) & np.isfinite(hi) & (np.floor(lo) == lo) & (np.floor(hi) == hi)
                 & ((first > last) | ((first >= 1) & (last <= size))))
        if not np.all(valid):
            # A definition or enclosing sum may never use the invalid coordinates.
            first, last = np.where(valid, first, 1), np.where(valid, last, 0)
        positions = self.positions[name]
        if isinstance(positions, range):
            start = max(1, int(first.min())) if first.size else 1
            end = min(size, int(last.max())) if last.size else 0
            positions = np.arange(start, end + 1, dtype=np.intp)
        elif first.size:
            positions = positions[(positions >= first.min()) & (positions <= last.max())]

        # A fresh axis gives even a shadowed binder its own lexical scope.
        axis = object()
        coord = _Field(positions, (axis,))
        body = self.reduce(node, limits[:-1], {**scope, name: coord})
        axes = _axes((body, _Field(first, bounds_axes), coord))
        dim = axes.index(axis)
        values = body.align(axes)
        summing = isinstance(node, sp.Sum)
        if bounds_axes:
            indices = coord.align(axes)
            active = (indices >= _Field(first, bounds_axes).align(axes)) & (
                indices <= _Field(last, bounds_axes).align(axes))
            values = np.where(active, values, 0. if summing else 1.)
        else:
            shape = list(values.shape)
            shape[dim] = len(positions)
            values = np.broadcast_to(values, shape)
        result = (np.sum if summing else np.prod)(values, axis=dim, dtype=float)
        free = tuple(a for a in axes if a != axis)
        if np.any(reverse):
            flipped = -result if summing else np.reciprocal(result)
            result = np.where(_Field(reverse, bounds_axes).align(free), flipped, result)
        if not np.all(valid):
            result = np.where(_Field(valid, bounds_axes).align(free), result, np.nan)
        return _Field(result, free)

    def equation(self, row, tolerance):
        self.check_time()
        a, b = (inspect_expression(row[side], self.math.entries)[1] for side in ('lhs', 'rhs'))
        if a and b and a != b:
            raise ValueError(f'index_mismatch: free indices {sorted(a)} on lhs and {sorted(b)} on rhs')
        lhs, rhs = (self.math.parse(row[side]) for side in ('lhs', 'rhs'))
        with np.errstate(all='ignore'):
            self.prepare((lhs, rhs))
            left, right = self.expr(lhs, self.free), self.expr(rhs, self.free)
            axes = tuple(a for a in self.positions if a in left.axes or a in right.axes)
            shape = tuple(len(self.positions[a]) for a in axes)
            left, right = (np.broadcast_to(f.align(axes), shape) for f in (left, right))
            metrics = {}
            _residual(metrics, left, right, axes, self.positions, tolerance)
            self.check_time()
            row.update(metrics)


def _residual(row, lhs, rhs, axes, positions, tolerance):
    row.update(evaluated=lhs.size, max_abs=None, max_rel=None, median_rel=None,
               worst=None, reason='')
    if not lhs.size:
        row.update(status='not_evaluable', reason='empty_index_range')
        return

    def point(flat_index):
        slot = np.unravel_index(flat_index, lhs.shape)
        return {'indices': {a: int(positions[a][i]) for a, i in zip(axes, slot)},
                'lhs': float(lhs[slot]) if np.isfinite(lhs[slot]) else None,
                'rhs': float(rhs[slot]) if np.isfinite(rhs[slot]) else None}

    invalid = ~(np.isfinite(lhs) & np.isfinite(rhs))
    if np.any(invalid):
        row.update(status='error', reason='non_finite', worst=point(np.argmax(invalid)))
        return

    scale = np.maximum(np.abs(lhs), np.abs(rhs))
    floor = 1e-12 * max(1., scale.max())
    scale = np.maximum(scale, floor)
    with np.errstate(over='ignore', under='ignore'):
        absolute = np.abs(lhs - rhs)
        relative = absolute / scale
        max_abs = float(absolute.max())
        if np.isinf(max_abs):
            # Opposite-sign finite doubles can differ by more than float64 can store.
            relative = np.where(np.isinf(absolute), np.abs(lhs / scale - rhs / scale), relative)
            largest = np.argmax(np.abs(lhs * .5 - rhs * .5))
            max_abs = abs(int(lhs.flat[largest]) - int(rhs.flat[largest]))

    worst = np.argmax(relative)
    max_rel = float(relative.flat[worst])
    row.update(status='pass' if max_rel <= tolerance else 'fail', max_abs=max_abs,
               max_rel=max_rel, median_rel=float(np.median(relative)), worst=point(worst))


def _selection(steps, case, errors):
    by_id = {s['id']: s for s in steps}
    selected = {}
    step_ids, results = case.get('steps', []), case.get('results', [])
    if not isinstance(step_ids, list):
        errors.append('steps must be a list of step ids')
        step_ids = []
    if not isinstance(results, list):
        errors.append('results must be a list of selected results')
        results = []
    for sid in step_ids:
        if not isinstance(sid, str) or sid not in by_id:
            errors.append(f'unknown step: {sid}')
            continue
        for i in range(len(by_id[sid]['results'])):
            selected[sid, i] = by_id[sid]
    for item in results:
        if not isinstance(item, dict):
            errors.append('expected a result with step_id and result_index')
            continue
        sid, i = item.get('step_id'), item.get('result_index')
        if not isinstance(sid, str) or sid not in by_id:
            errors.append(f'unknown step: {sid}')
        elif type(i) is not int or not 0 <= i < len(by_id[sid]['results']):
            errors.append(f'{sid}: invalid result_index {i!r}')
        else:
            selected[sid, i] = by_id[sid]
    return selected


def evaluate(doc, case, data, deadline=120):
    """Evaluate selected P1 equations on equilibrium arrays and report worst residuals."""
    start = perf_counter()
    counts = dict.fromkeys(('pass', 'fail', 'not_evaluable', 'error'), 0)
    errors = []
    report = dict(case_id=case.get('id', ''), label=case.get('label', ''), status='pass',
                  counts=counts, sizes={}, bindings=[], resolved_definitions=[], results=[], errors=errors)
    if not isinstance(report['case_id'], str) or not re.fullmatch(r'[A-Za-z0-9_.-]{1,64}', report['case_id']):
        errors.append('case id must match [A-Za-z0-9_.-]{1,64}')
    try:
        tolerance = case.get('tolerance', {}).get('relative', 1e-6)
        if isinstance(tolerance, bool) or not np.isfinite(tolerance) or tolerance < 0:
            raise ValueError
    except (ValueError, AttributeError, TypeError):
        errors.append('tolerance.relative must be a finite nonnegative number')
        tolerance = 1e-6
    math = _NumericExpressions(doc['symbols'])
    values, positions = _bindings(case, data, math.entries, report)
    evaluator = _Evaluator(math, doc['steps'], values, positions, report, start + deadline)
    for (sid, index), step in _selection(doc['steps'], case, errors).items():
        row = dict(step_id=sid, result_index=index, paper_equation=step.get('paper_equation', ''),
                   **step['results'][index], evaluated=0, max_abs=None, max_rel=None, median_rel=None,
                   worst=None, reason='')
        try:
            evaluator.equation(row, tolerance)
        except _Unavailable as exc:
            row.update(status='not_evaluable', reason=str(exc))
        except ExpressionError as exc:
            row.update(status='error', reason=f'{exc.code}: {exc}')
        except MemoryError:
            row.update(status='error', reason='insufficient memory for the evaluated index ranges')
        except (ValueError, TimeoutError, IndexError, ArithmeticError, RecursionError, TypeError) as exc:
            row.update(status='error', reason=str(exc))
        report['results'].append(row)
        counts[row['status']] += 1
    if errors:
        report['status'] = 'error'
    elif counts['fail']:
        report['status'] = 'fail'
    elif counts['error']:
        report['status'] = 'error'
    elif counts['not_evaluable']:
        report['status'] = 'partial'
    report['seconds'] = perf_counter() - start
    return report


def _trace_vector(expr, data):
    values = data_eval(expr, data)
    if values.ndim != 1:
        raise ValueError(f'expected a vector for {expr!r}, got shape {values.shape}')
    return values


def _trace_index(point, datasets):
    if 'index' in point:
        index = point['index']
        if isinstance(index, bool) or not isinstance(index, (int, np.integer)) or index < 1:
            raise ValueError('point index must be a positive 1-based integer')
        return int(index)
    method = point.get('select')
    if method not in ('argmax', 'argmin'):
        raise ValueError('point select must be argmax or argmin')
    sid = point.get('scenario', next(iter(datasets)))
    if sid not in datasets:
        raise ValueError(f'unknown point selection scenario {sid!r}')
    data = datasets[sid]
    values = _trace_vector(point['expr'], data)
    positions = np.arange(values.size)
    if 'mask' in point:
        mask = _trace_vector(point['mask'], data)
        if mask.shape != values.shape:
            raise ValueError(f'point mask length {mask.size} differs from vector length {values.size}')
        positions = positions[mask != 0]
    if not positions.size:
        raise ValueError('point selection contains no positions')
    selected = values[positions]
    if not np.isfinite(selected).all():
        raise ValueError('point selection contains non-finite values')
    offset = np.argmax(selected) if method == 'argmax' else np.argmin(selected)
    return int(positions[offset]) + 1


def trace(spec: dict, scenarios: list[dict]) -> dict:
    """Compare scenario quantities at one fixed or data-selected position."""
    report = {'point': {'index': None, 'label': ''}, 'rows': [], 'errors': []}
    errors = report['errors']
    try:
        datasets = {}
        for scenario in scenarios:
            sid = scenario['id']
            if not isinstance(sid, str) or not sid or sid in datasets:
                raise ValueError(f'invalid or duplicate scenario id {sid!r}')
            datasets[sid] = scenario['data']
        if not datasets:
            raise ValueError('at least one trace scenario is required')
        index = _trace_index(spec['point'], datasets)
    except (KeyError, TypeError, ValueError) as exc:
        errors.append(f'trace point: {exc}')
        return report

    report['point'] = {'index': index, 'label': str(index)}
    if 'grid' in spec:
        try:
            grid = spec['grid']
            shape = grid['shape']
            if len(shape) != 2 or any(isinstance(n, bool) or not isinstance(n, (int, np.integer))
                                      or n < 1 for n in shape):
                raise ValueError('grid shape must contain two positive integers')
            row, col = np.unravel_index(index - 1, shape, order=grid.get('order', 'F'))
            report['point']['label'] = f'({row + 1},{col + 1})'
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            errors.append(f'trace grid: {exc}')

    base = next(iter(datasets))
    for quantity in spec.get('quantities', []):
        qid = quantity['id']
        row = {'id': qid, 'label': quantity.get('label', qid), 'unit': quantity.get('unit', ''),
               'values': {}, 'change_pct': {}}
        for sid, data in datasets.items():
            value = None
            try:
                values = _trace_vector(quantity['expr'], data)
                if index > values.size:
                    raise ValueError(f'point index {index} exceeds vector length {values.size}')
                if not np.isfinite(values[index - 1]):
                    raise ValueError(f'non-finite value at position {index}')
                value = float(values[index - 1])
            except (KeyError, TypeError, ValueError) as exc:
                errors.append(f'trace quantity {qid}, scenario {sid}: {exc}')
            row['values'][sid] = value
            if sid != base:
                initial = row['values'][base]
                change = None
                if initial not in (None, 0) and value is not None:
                    change = (value / initial - 1) * 100
                    if not np.isfinite(change):
                        errors.append(f'trace quantity {qid}, scenario {sid}: non-finite percentage change')
                        change = None
                row['change_pct'][sid] = change
        report['rows'].append(row)
    return report


_CLAIM_TESTS = {'positive': (np.greater, 1), 'negative': (np.less, -1),
                'nonnegative': (np.greater_equal, -1), 'nonpositive': (np.less_equal, 1)}


def _validate_conclusion_spec(spec):
    def text(value):
        return isinstance(value, str) and bool(value.strip())

    def number(value):
        return isinstance(value, (int, float, np.integer, np.floating)) and not isinstance(value, bool)

    if not isinstance(spec, dict):
        raise ValueError('conclusion check must be an object')
    if not text(spec.get('id')) or not re.fullmatch(r'[A-Za-z0-9_.-]{1,64}', spec['id']):
        raise ValueError('check id must match [A-Za-z0-9_.-]{1,64}')
    if not text(spec.get('conclusion_id')):
        raise ValueError('conclusion_id must be a non-empty string')
    if not isinstance(spec.get('label', ''), str):
        raise ValueError('check label must be a string')

    definitions = spec.get('define', [])
    if not isinstance(definitions, list):
        raise ValueError('define must be a list')
    for i, definition in enumerate(definitions):
        name = definition.get('name') if isinstance(definition, dict) else None
        if not text(name) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', name):
            raise ValueError(f'define[{i}].name must match [A-Za-z_][A-Za-z0-9_]*')
        if not text(definition.get('expr')):
            raise ValueError(f'define {name}: expr must be a non-empty string')

    claims = spec.get('claims')
    if not isinstance(claims, list) or not claims:
        raise ValueError('claims must be a non-empty list')
    ids = set()
    for i, claim in enumerate(claims):
        cid = claim.get('id') if isinstance(claim, dict) else None
        if not text(cid) or cid in ids:
            raise ValueError(f'claims[{i}]: missing, invalid or duplicate claim id {cid!r}')
        ids.add(cid)
        if not text(claim.get('expr')):
            raise ValueError(f'claim {cid}: expr must be a non-empty string')
        for field in ('label', 'mask'):
            if not isinstance(claim.get(field, ''), str):
                raise ValueError(f'claim {cid}: {field} must be a string')
        expect = claim.get('expect')
        if not isinstance(expect, str) or expect not in _CLAIM_TESTS:
            raise ValueError(f'claim {cid}: expect must be one of {", ".join(_CLAIM_TESTS)}')
        if claim.get('reduce') not in ('all', 'share'):
            raise ValueError(f'claim {cid}: reduce must be all or share')
        if claim['reduce'] == 'share':
            threshold = claim.get('min_share')
            if not number(threshold) or not 0 < threshold <= 1:
                raise ValueError(f'claim {cid}: min_share must be a number in (0, 1]')
        tolerance = claim.get('tolerance', 0)
        if not number(tolerance) or not 0 <= tolerance < float('inf'):
            raise ValueError(f'claim {cid}: tolerance must be a finite nonnegative number')


def conclusion_check(spec: dict, data: dict, deadline: float = 60) -> dict:
    """Check directional claims on selected equilibrium values in a local namespace."""
    stop = perf_counter() + deadline
    _validate_conclusion_spec(spec)
    errors, rows = [], []
    if isinstance(data, dict):
        namespace = data.copy()
    else:
        errors.append('data must be a dictionary of numeric values')
        namespace = {}

    def check_time():
        if perf_counter() >= stop:
            raise TimeoutError('超时')

    for definition in spec.get('define', []):
        name = definition['name']
        try:
            check_time()
            namespace[name] = data_eval(definition['expr'], namespace)
        except (ValueError, TimeoutError, MemoryError) as exc:
            errors.append(f'define {name}: {str(exc) or "insufficient memory"}')

    for claim in spec['claims']:
        row = dict(id=claim['id'], label=claim.get('label', ''), expr=claim['expr'],
                   expect=claim['expect'], reduce=claim['reduce'], status='error', size=0,
                   satisfied=0, share=None, min=None, max=None, value=None, error='')
        rows.append(row)
        try:
            check_time()
            values = data_eval(claim['expr'], namespace)
            check_time()
            mask_expr = claim.get('mask')
            if mask_expr:
                mask = data_eval(mask_expr, namespace)
                if not ((mask == 0) | (mask == 1)).all():
                    raise ValueError(f'mask {mask_expr!r} must contain only 0 or 1')
                try:
                    selected = np.broadcast_to(mask.astype(bool), values.shape)
                except ValueError:
                    raise ValueError(f'mask {mask_expr!r} shape {mask.shape} cannot broadcast '
                                     f'to value shape {values.shape}') from None
                values = values[selected]
            size = row['size'] = int(values.size)
            if not np.isfinite(values).all():
                raise ValueError('non-finite value among selected elements')
            if size:
                compare, sign = _CLAIM_TESTS[claim['expect']]
                # Values are finite float64, even when a JSON integer tolerance exceeds their range.
                tolerance = min(claim.get('tolerance', 0), float(np.finfo(float).max))
                satisfied = int(np.count_nonzero(compare(values, sign * float(tolerance))))
                share = satisfied / size
                passed = satisfied == size if claim['reduce'] == 'all' else share >= claim['min_share']
                row.update(satisfied=satisfied, share=share, min=float(values.min()),
                           max=float(values.max()), value=values.item() if size == 1 else None)
            else:
                passed = False
            check_time()
            row['status'] = 'pass' if passed else 'fail'
        except (ValueError, TimeoutError, OverflowError, MemoryError) as exc:
            row['error'] = '超时' if perf_counter() >= stop else str(exc) or 'insufficient memory'

    status = 'consistent'
    if errors or any(r['status'] == 'error' for r in rows):
        status = 'error'
    elif any(r['status'] == 'fail' for r in rows):
        status = 'inconsistent'
    return dict(check_id=spec['id'], conclusion_id=spec['conclusion_id'], label=spec.get('label', ''),
                status=status, claims=rows, errors=errors)
