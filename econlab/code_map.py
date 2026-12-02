"""Locate source units and validate line citations without running submitted code."""
import ast
import re


def _lines(text):
    # Use physical source lines, including across CRLF, as Python's AST does.
    if not text:
        return []
    return text.replace('\r\n', '\n').replace('\r', '\n').removesuffix('\n').split('\n')


def _unit(file, name, kind, start, end):
    return {'file': file, 'name': name, 'kind': kind, 'start': start, 'end': end}


def _python_units(file, text, lines):
    try:
        tree = ast.parse(text)
    except (SyntaxError, UnicodeEncodeError):
        return [_unit(file, file, 'script', 1, len(lines))]

    units = []

    def visit(node, scope, in_class):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            scope = f'{scope}.{node.name}' if scope else node.name
            if isinstance(node, ast.ClassDef):
                kind = 'class'
            else:
                kind = 'method' if in_class else 'function'
            units.append(_unit(file, scope, kind, node.lineno, node.end_lineno))
            in_class = kind == 'class'
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.stmt, ast.ExceptHandler, ast.match_case)):
                visit(child, scope, in_class)

    visit(tree, '', False)
    return units


# A quote immediately after a value is transpose. Inside either kind of
# string, a doubled delimiter is literal, and comments have no special role.
def _token_pattern(double_string):
    return re.compile(r'\.\.\..*|[%#].*|' + double_string
                      + r"""|(?<![\w)\]}.'])'(?:''|[^'])*(?:'|$)|\w+|\S""")


_TOKEN = _token_pattern(r'"(?:""|[^"])*"')
_OCTAVE_TOKEN = _token_pattern(r'"(?:\\.|""|[^"\\])*"')
_SIGNATURE = re.compile(r'function\s+(?:(?:\[[^\]]*\]|\w+)\s*=\s*)?([^\W\d]\w*(?:\s*\.\s*\w+)?)')
_CLASS_SECTIONS = {'methods', 'properties', 'events', 'enumeration'}
_BLOCKS = set('if for parfor while switch try function classdef spmd'.split()) | _CLASS_SECTIONS
_ENDINGS = {'end' + block: block for block in _BLOCKS - {'try', 'spmd'}}
_ENDINGS['end_try_catch'] = 'try'
_OCTAVE_MARKER = re.compile(r'\s*(?:#|(?:' + '|'.join(sorted(_ENDINGS)) + r')\b)')


def _outside_block_comments(lines):
    block_comments = 0
    for n, line in enumerate(lines, 1):
        marker = line.strip()
        if marker in ('%{', '#{'):
            block_comments += 1
            continue
        if block_comments:
            if marker in ('%}', '#}'):
                block_comments -= 1
            continue
        yield n, line


def _matlab_statements(lines):
    """Yield physical start/end lines and tokens for each logical statement."""
    tokens = []
    depth = first = last = 0
    octave = None
    for n, line in _outside_block_comments(lines):
        continued = False
        pattern = _TOKEN
        if '\\"' in line:
            # Octave accepts backslash-escaped quotes. MATLAB treats the
            # backslash in e.g. "C:\" as literal. Prefer MATLAB when both
            # readings are valid and there is no Octave-specific syntax.
            if octave is None:
                octave = any(_OCTAVE_MARKER.match(s) for _, s in _outside_block_comments(lines))
            if octave or any(m[0] == '"' for m in _TOKEN.finditer(line)):
                pattern = _OCTAVE_TOKEN
        for match in pattern.finditer(line):
            token = match[0]
            if token.startswith(('...', '%', '#')):
                continued = token.startswith('...')
                break
            if not tokens:
                first = n
            last = n
            if token in (',', ';') and not depth:
                yield first, last, tokens or [token]
                tokens = []
                continue
            tokens.append(token)
            if token in ('(', '[', '{'):
                depth += 1
            elif token in (')', ']', '}') and depth:
                depth -= 1
        if tokens and last == n and not depth and not continued:
            yield first, last, tokens
            tokens = []
    if tokens:
        yield first, last, tokens


def _matlab_units(file, lines):
    functions = []
    blocks = []
    enclosing = None
    script_start = script_end = 0
    for start, end, tokens in _matlab_statements(lines):
        head = tokens[0]
        if head == 'function':
            signature = _SIGNATURE.match(' '.join(tokens))
            if signature:
                name = signature[1].replace(' ', '')
                unit = _unit(file, name, 'function', start, None)
                functions.append((unit, enclosing))
                blocks.append((head, enclosing))
                enclosing = unit
                continue
        if not functions:
            script_start = script_start or start
            script_end = end
        if head in _CLASS_SECTIONS and (not blocks or blocks[-1][0] != 'classdef'):
            continue  # These are ordinary identifiers outside a class body.
        if head in _BLOCKS and head != 'function':
            blocks.append((head, enclosing))
        elif len(tokens) == 1 and blocks and (head == 'end' or _ENDINGS.get(head) == blocks[-1][0]):
            block, parent = blocks.pop()
            if block == 'function':
                enclosing['end'] = end
                enclosing = parent

    # Only a matched function block establishes a nested name. In files
    # using implicit endings, successive declarations are siblings.
    for unit, parent in functions:
        if parent and parent['end'] is not None:
            unit['name'] = parent['name'] + '.' + unit['name']

    units = [_unit(file, file, 'script', script_start, script_end)] if script_start else []
    for i, (unit, _) in enumerate(functions):
        if unit['end'] is None:
            end = functions[i + 1][0]['start'] - 1 if i + 1 < len(functions) else len(lines)
            while end > unit['start'] and not lines[end - 1].strip():
                end -= 1
            unit['end'] = max(end, unit['start'])
        units.append(unit)
    return units


def _file_units(file, text, lines):
    if not text.strip():
        return []
    if file.lower().endswith('.py'):
        return _python_units(file, text, lines)
    if file.lower().endswith('.m'):
        return _matlab_units(file, lines)
    return [_unit(file, file, 'script', 1, len(lines))]


def index(files: dict[str, str]) -> list[dict]:
    """Return source units in file and starting-line order."""
    units = [unit for file, text in files.items() for unit in _file_units(file, text, _lines(text))]
    return sorted(units, key=lambda u: (u['file'], u['start']))


def _numbered(lines, start, end):
    width = max(4, len(str(len(lines))))
    numbers = range(max(1, start), min(end, len(lines)) + 1)
    return '\n'.join(f'{n:>{width}}| {lines[n - 1]}' for n in numbers)


def numbered(text: str, start: int, end: int) -> str:
    """Return an inclusive excerpt with its original file line numbers."""
    return _numbered(_lines(text), start, end)


def validate(mapping: list[dict], files: dict[str, str], max_lines: int = 60) -> dict:
    """Check each citation independently and attach its unit and numbered excerpt."""
    entries = []
    lines_by_file = {}
    units_by_file = {}
    ok = 0
    for item in mapping:
        file, start, end = item.get('file'), item.get('start'), item.get('end')
        entry = {'step_id': item.get('step_id', ''), 'file': file, 'start': start, 'end': end,
                 'note': item.get('note', ''), 'unit': '', 'status': 'error', 'error': '',
                 'truncated': False, 'snippet': ''}
        entries.append(entry)
        if not isinstance(file, str) or file not in files:
            entry['error'] = f'未找到文件：{file}'
            continue
        if not isinstance(start, int) or isinstance(start, bool):
            entry['error'] = f'起始行必须是整数，收到 {start!r}。'
            continue
        if not isinstance(end, int) or isinstance(end, bool):
            entry['error'] = f'结束行必须是整数，收到 {end!r}。'
            continue
        if file not in lines_by_file:
            lines_by_file[file] = _lines(files[file])
        lines = lines_by_file[file]
        if start < 1:
            entry['error'] = f'起始行 {start} 小于 1。'
        elif end < start:
            entry['error'] = f'结束行 {end} 小于起始行 {start}。'
        elif end > len(lines):
            entry['error'] = f'结束行 {end} 超出文件 {file} 的总行数 {len(lines)}。'
        else:
            if file not in units_by_file:
                units_by_file[file] = _file_units(file, files[file], lines)
            candidates = (u for u in reversed(units_by_file[file]) if u['start'] <= start <= u['end'])
            unit = min(candidates, key=lambda u: (u['end'] < end, u['end'] - u['start']), default=None)
            last = min(end, start + max_lines - 1)
            entry.update(status='ok', unit=unit['name'] if unit else '',
                         truncated=last < end, snippet=_numbered(lines, start, last))
            ok += 1
    return {'entries': entries, 'ok': ok, 'errors': len(entries) - ok}
