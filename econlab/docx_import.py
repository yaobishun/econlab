"""Import narrative evidence and Office Math from the document part of a Word file."""
import io
import re
import unicodedata
import zipfile
from typing import NamedTuple

from lxml import etree


W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
M = '{http://schemas.openxmlformats.org/officeDocument/2006/math}'
MC = '{http://schemas.openxmlformats.org/markup-compatibility/2006}'
WP = '{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}'
PIC = '{http://schemas.openxmlformats.org/drawingml/2006/picture}'
V = '{urn:schemas-microsoft-com:vml}'
XML_PICTURES = (W+'drawing', W+'pict', PIC+'pic', V+'imagedata')

OPERATORS = set('sin cos tan log ln exp max min lim det sup inf arg'.split())
SYMBOLS = dict(zip('αβγδεζηθικλμνξοπρςστυφχψω', (
    r'\alpha \beta \gamma \delta \epsilon \zeta \eta \theta \iota \kappa \lambda \mu '
    r'\nu \xi o \pi \rho \varsigma \sigma \tau \upsilon \phi \chi \psi \omega').split()))
SYMBOLS.update(zip('ΑΒΓΔΕΖΗΘΙΚΛΜΝΞΟΠΡΣΤΥΦΧΨΩ', (
    r'A B \Gamma \Delta E Z H \Theta I K \Lambda M N \Xi O \Pi P \Sigma T '
    r'\Upsilon \Phi X \Psi \Omega').split()))
SYMBOLS.update({
    'ϵ': r'\varepsilon', 'ϕ': r'\varphi', 'ϑ': r'\vartheta', 'ϱ': r'\varrho',
    'ϖ': r'\varpi', 'ϰ': r'\varkappa', '∑': r'\sum', '∏': r'\prod', '∫': r'\int',
    '∬': r'\iint', '∭': r'\iiint', '∮': r'\oint', '⋃': r'\bigcup', '⋂': r'\bigcap',
    '∞': r'\infty', '≤': r'\leq', '≥': r'\geq', '≠': r'\neq', '≈': r'\approx',
    '×': r'\times', '·': r'\cdot', '⋅': r'\cdot', '∂': r'\partial', '∇': r'\nabla',
    '∈': r'\in', '→': r'\to', '⇒': r'\Rightarrow', '±': r'\pm', '−': '-', '′': "'",
    '∝': r'\propto', '∗': r'\ast', '∣': r'\mid', '‖': r'\Vert', '…': r'\ldots',
    '%': r'\%', '$': r'\$', '&': r'\&', '#': r'\#', '_': r'\_', '\\': r'\backslash',
    '{': r'\{', '}': r'\}', '^': r'\hat{}', '~': r'\sim', '\u200b': '', '\u2061': '',
    '\u2001': r'\quad', '\u2003': r'\quad', '\u2009': r'\,', '\xa0': '~',
})
DELIMITERS = {'⟨': r'\langle', '⟩': r'\rangle', '〈': r'\langle', '〉': r'\rangle',
              '⌊': r'\lfloor', '⌋': r'\rfloor', '⌈': r'\lceil', '⌉': r'\rceil',
              '‖': r'\Vert', '∥': r'\Vert', '∣': '|', '{': r'\{', '}': r'\}'}
ACCENTS = {c: name for name, chars in [(r'\hat', '̂^ˆ'), (r'\tilde', '̃~˜'),
          (r'\bar', '̄¯'), (r'\overline', '̅‾'), (r'\dot', '̇˙'), (r'\ddot', '̈¨'),
          (r'\vec', '⃗→'), (r'\check', '̌ˇ'), (r'\breve', '̆˘')] for c in chars}
CONTROL_WORD = re.compile(r'\\[a-zA-Z]+$')
REDACTED = '{urn:econlab:docx-import}removed'
ARGUMENTS = {M+n for n in ('e', 'num', 'den', 'sub', 'sup', 'deg', 'lim', 'fName')}
WORD_CONTAINERS = {W+n for n in ('body', 'p', 'r', 'hyperlink', 'sdt', 'sdtContent', 'ins',
                   'moveTo', 'smartTag', 'customXml', 'fldSimple', 'tbl', 'tr', 'tc', 'object')}
WORD_METADATA = {W+n for n in ('del', 'moveFrom', 'tblGrid', 'bookmarkStart', 'bookmarkEnd',
                'proofErr', 'lastRenderedPageBreak', 'fldChar', 'instrText', 'commentReference',
                'commentRangeStart', 'commentRangeEnd', 'permStart', 'permEnd')}


def _join(parts):
    """Keep a TeX control word separate from the next letter, also across Word runs."""
    out = []
    previous = ''
    for part in parts:
        if part:
            if part[0].isascii() and part[0].isalpha() and CONTROL_WORD.search(previous):
                out.append(' ')
            out.append(part)
            if part != '\0':
                previous = part
    return ''.join(out)


def _literal(text, normal=False):
    # NFKC on the entire run would also change delimiters, spaces and superscripts.
    text = ''.join(unicodedata.normalize('NFKC', c)
                   if '\U0001d400' <= c <= '\U0001d7ff' or '\u2100' <= c <= '\u214f'
                   else c for c in text)
    parts = []
    for token in re.findall(r'[a-zA-Z]{2,}|.', text, re.S):
        if token in OPERATORS:
            parts.append('\\' + token)
        elif normal and len(token) > 1:
            parts.append(r'\mathrm{' + token + '}')
        else:
            parts.append(SYMBOLS.get(token, token))
    return _join(parts)


def _val(node, path, default=None, ns=W):
    element = node.find(path)
    return default if element is None else element.get(ns+'val', default)


def _compound(arg, latex, script=False):
    """Does this argument need grouping before applying a script or inline division?"""
    if not latex or arg is None:
        return False
    children = [c for c in arg if c.tag != REDACTED and not c.tag.endswith('Pr')]
    if len(children) != 1:
        return True
    tag = children[0].tag
    if tag in (M+'r', M+'t', W+'r', W+'t'):
        return not re.fullmatch(r'[a-zA-Z]|\d+(?:\.\d+)?|\\[a-zA-Z]+|\\mathrm\{[a-zA-Z]+\}', latex)
    if tag == M+'f':
        return _val(children[0], M+'fPr/'+M+'type', ns=M) == 'lin'
    return tag in (M+'nary', M+'func') or (script and tag in (
        M+'sSub', M+'sSup', M+'sSubSup', M+'sPre', M+'limLow', M+'limUpp'))


def _latex(node, stats):
    tag = node.tag
    name = etree.QName(node).localname

    def slot(key):
        child = node.find(M+key)
        return '' if child is None else _latex(child, stats)

    def prop(key, default):
        return _val(node, M+name+'Pr/'+M+key, default, M)

    def hidden(key):
        flag = node.find(M+name+'Pr/'+M+key)
        return flag is not None and flag.get(M+'val', '1').lower() not in ('0', 'false', 'off')

    def rows(key, separator):
        return separator.join(_latex(child, stats) for child in node.findall(M+key))

    if tag == REDACTED:
        return '\0'
    if tag in (M+'r', W+'r'):
        normal = (_val(node, M+'rPr/'+M+'sty', ns=M) == 'p'
                  or node.find(M+'rPr/'+M+'nor') is not None)
        return _literal(''.join(t.text or '' for t in node.iter(M+'t', W+'t')), normal)
    if tag in (M+'t', W+'t'):
        return _literal(node.text or '')
    if name.endswith('Pr') or tag == M+'argSz':
        return ''
    if tag == M+'f':
        num, den = slot('num'), slot('den')
        if prop('type', '') == 'lin':
            if _compound(node.find(M+'num'), num):
                num = '(' + num + ')'
            if _compound(node.find(M+'den'), den):
                den = '(' + den + ')'
            return num + '/' + den
        return r'\frac{' + num + '}{' + den + '}'
    if name in ('sSub', 'sSup', 'sSubSup', 'sPre', 'nary'):
        base = slot('e')
        sub = '' if hidden('subHide') else slot('sub')
        sup = '' if hidden('supHide') else slot('sup')
        scripts = ('_{'+sub+'}' if sub else '') + ('^{'+sup+'}' if sup else '')
        if name == 'nary':
            return _join((_literal(prop('chr', '∫')), scripts, base))
        if name == 'sPre':
            return '{}' + scripts + base
        # A script acts on its whole base, including any earlier scripts.
        if scripts and _compound(node.find(M+'e'), base, script=True):
            base = '{' + base + '}'
        return (base or '{}') + scripts
    if tag == M+'rad':
        degree = '' if hidden('degHide') else slot('deg')
        return r'\sqrt' + ('['+degree+']' if degree else '') + '{' + slot('e') + '}'
    if tag == M+'d':
        start, end, sep = prop('begChr', '('), prop('endChr', ')'), prop('sepChr', '|')
        left = r'\left' + DELIMITERS.get(start, start or '.')
        right = r'\right' + DELIMITERS.get(end, end or '.')
        body = []
        for child in node.findall(M+'e'):
            if body:
                body.append(DELIMITERS.get(sep, _literal(sep)))
            body.append(_latex(child, stats))
        return _join((left, _join(body), right))
    if tag == M+'func':
        return _join((slot('fName'), slot('e')))
    if tag == M+'fName' and all(c.tag in (M+'r', W+'r', REDACTED) for c in node):
        name_text = ''.join(t.text or '' for t in node.iter(M+'t', W+'t'))
        if name_text in OPERATORS:
            return '\\' + name_text
    if tag == M+'acc':
        char = prop('chr', '̂')
        command = ACCENTS.get(char, r'\overset{' + _literal(char) + '}')
        return command + '{' + slot('e') + '}'
    if tag == M+'bar':
        command = r'\underline' if prop('pos', 'top') == 'bot' else r'\overline'
        return command + '{' + slot('e') + '}'
    if name in ('limLow', 'limUpp'):
        base = slot('e')
        if _compound(node.find(M+'e'), base, script=True):
            base = '{' + base + '}'
        return base + ('_{' if name == 'limLow' else '^{') + slot('lim') + '}'
    if tag == M+'groupChr':
        char = prop('chr', '⏟')
        if char in ('⏟', '⏞'):
            command = r'\overbrace' if prop('pos', 'top' if char == '⏞' else 'bot') == 'top' else r'\underbrace'
        else:
            command = (r'\overset' if prop('pos', 'bot') == 'top' else r'\underset')
            command += '{' + _literal(char) + '}'
        return command + '{' + slot('e') + '}'
    if name in ('box', 'borderBox'):
        return (r'\boxed' if name == 'borderBox' else '') + '{' + slot('e') + '}'
    if tag == M+'eqArr':
        return r'\begin{aligned}' + rows('e', r'\\') + r'\end{aligned}'
    if tag == M+'m':
        return r'\begin{matrix}' + rows('mr', r'\\') + r'\end{matrix}'
    if tag == M+'mr':
        return rows('e', '&')
    if tag == M+'oMathPara':
        lines = [v for c in node if (v := _latex(c, stats)).strip('\0 ')]
        if len(lines) > 1:
            return r'\begin{aligned}' + r'\\'.join(lines) + r'\end{aligned}'
        return ''.join(lines)
    if tag != M+'oMath' and tag not in ARGUMENTS:
        stats['unconverted'] += 1
    content = _join(_latex(child, stats) for child in node)
    if '\0' in content:
        content = _clean(content)
    if tag == M+'fName' and content in OPERATORS:
        return '\\' + content
    return content


def _children(node, stats):
    # Word often stores DrawingML and a legacy copy of the same picture together.
    if node.tag == MC+'AlternateContent':
        branch = node.find(MC+'Choice')
        if branch is None:
            branch = node.find(MC+'Fallback')
        return () if branch is None else branch
    if node.tag.endswith('Pr') or node.tag in WORD_METADATA:
        return ()
    if node.tag not in WORD_CONTAINERS:
        stats['unconverted'] += 1
    return node


def _blocks(node, targets, stats):
    if node.tag in targets:
        yield node
    else:
        for child in _children(node, stats):
            yield from _blocks(child, targets, stats)


def _description(pic):
    for el in pic.iter(WP+'docPr', PIC+'cNvPr', V+'shape', V+'imagedata'):
        for key in ('descr', 'alt', 'title', '{urn:schemas-microsoft-com:office:office}title'):
            if el.get(key):
                return el.get(key)
    return ''


# NUL cannot occur in XML. It marks a removed run until we can see its neighbours.
PAIRS = {')': '(', '）': '（', '】': '【'}


def _clean(text):
    if '\0' in text:
        parts = []
        for token in re.findall(r'[()（）【】]|[ \0]+|[^()（）【】 \0]+', text):
            if token in PAIRS:
                i = len(parts)
                while i and parts[i-1][0] in ' \0':
                    i -= 1
                if i and parts[i-1] == PAIRS[token] and any('\0' in t for t in parts[i:]):
                    parts[i-1:] = ['\0']
                    continue
            parts.append(token)
        text = ''.join(parts).replace('\0', '')
    return re.sub(' {2,}', ' ', text).strip()


class _Part(NamedTuple):
    kind: str
    text: str
    drops: tuple = ()


class _Report:
    def __init__(self, styles, colors, mode='annotations'):
        if mode not in ('annotations', 'runs'):
            raise ValueError('drop_mode must be "annotations" or "runs"')
        self.mode = mode
        self.marked = set()
        self.styles = {} if styles is None else {
            s.get(W+'styleId'): s for s in styles.findall(W+'style')}
        self.colors = {c.upper() for c in colors}
        self.items = []
        self.dropped = []
        self.stats = dict.fromkeys(('paragraphs', 'equations_inline', 'equations_display',
                                    'tables', 'figures', 'unconverted'), 0)
        self.section = self.title = ''
        self.caption_for = None

    def style(self, paragraph):
        props = W+'pPr/'
        outline = _val(paragraph, props+W+'outlineLvl')
        style = _val(paragraph, props+W+'pStyle', '')
        names, seen = [], set()
        while style and style not in seen:
            seen.add(style)
            names.append(style)
            entry = self.styles.get(style)
            if entry is None:
                break
            names.append(_val(entry, W+'name', ''))
            if outline is None:
                outline = _val(entry, props+W+'outlineLvl')
            style = _val(entry, W+'basedOn')
        label = ' '.join(names)
        numbered = re.search(r'(?:heading|标题|title)\s*([1-9])', label, re.I)
        is_title = any(s.lower() == 'title' for s in names)
        level = None
        if re.fullmatch('[0-8]', outline or ''):
            level = int(outline) + 1
        elif numbered:
            level = int(numbered.group(1))
        elif re.search(r'heading|标题|title', label, re.I):
            level = 0 if is_title else 1
        caption = any(s.lower().startswith(('figure', '图', 'caption', '题注')) for s in names)
        return level, is_title, caption

    def coloured(self, run):
        return _val(run, W+'rPr/'+W+'color', '').upper() in self.colors

    def red(self, run):
        return run in self.marked if self.mode == 'annotations' else self.coloured(run)

    def mark_annotations(self, body):
        """Reviewers colour both the passage they criticise and their bracketed comment.
        Only the comment is removed: within each run of consecutive coloured leaves, the
        leaves lying wholly inside a bracketed span such as （缺乏详细推导过程） or （不是 V 而是 U）."""
        def flush(group):
            text = ''.join(t for _, t in group)
            spans, depth, start = [], 0, 0
            for k, ch in enumerate(text):
                if ch in '（(【':
                    if depth == 0:
                        start = k
                    depth += 1
                elif ch in '）)】' and depth:
                    depth -= 1
                    if depth == 0:
                        spans.append((start, k + 1))
            pos = 0
            for leaf, t in group:
                end = pos + len(t)
                if t and any(a <= pos and end <= b for a, b in spans):
                    self.marked.add(leaf)
                pos = end
        for paragraph in body.iter(W+'p'):
            group = []
            for leaf in paragraph.iter(W+'r', M+'r'):
                if leaf.tag == W+'r' and leaf.getparent() is not None and leaf.getparent().tag == M+'r':
                    continue
                text = ''.join(t.text or '' for t in leaf.iter(W+'t', M+'t'))
                if self.coloured(leaf):
                    group.append((leaf, text))
                elif text.strip():
                    flush(group)
                    group = []
            flush(group)

    def drop(self, run):
        text = ''.join(t.text or '' for t in run.iter(W+'t', M+'t'))
        entry = {'item_id': '', 'text': text}
        self.dropped.append(entry)
        return entry

    def redact_math(self, node, drops):
        """Mark removed leaves, propagating removal through otherwise empty structures."""
        if node.tag in (M+'r', W+'r'):
            if not self.red(node):
                return False
            drops.append(self.drop(node))
            return True
        if node.tag.endswith('Pr'):
            return False
        changed = remaining = False
        for child in node:
            if self.redact_math(child, drops):
                # Keep argument positions, especially cells in partially red matrices.
                if child.tag not in ARGUMENTS and child.tag != M+'mr':
                    child.clear()
                    child.tag = REDACTED
                changed = True
            elif not child.tag.endswith('Pr') and (child.tag not in ARGUMENTS or len(child)):
                remaining = True
        return changed and not remaining

    def math(self, node):
        drops = []
        latex = '' if self.redact_math(node, drops) else _latex(node, self.stats).strip()
        return _Part('display' if node.tag == M+'oMathPara' else 'inline', latex, tuple(drops))

    def parts(self, node):
        tag = node.tag
        if tag in (M+'oMath', M+'oMathPara'):
            yield self.math(node)
        elif tag == W+'r' and self.red(node):
            yield _Part('text', '', (self.drop(node),))
        elif tag in XML_PICTURES:
            yield _Part('figure', _description(node))
        elif tag == W+'t':
            yield _Part('text', node.text or '')
        elif tag in (W+'tab', W+'br', W+'cr'):
            yield _Part('text', '\t' if tag == W+'tab' else '\n')
        else:
            for child in _children(node, self.stats):
                yield from self.parts(child)

    @staticmethod
    def text(parts):
        return _clean(''.join('$'+p.text+'$' if p.kind in ('inline', 'display') and p.text
                              else p.text or ('\0' if p.drops else '') for p in parts))

    @staticmethod
    def claim(parts, item):
        for p in parts:
            for drop in p.drops:
                drop['item_id'] = item['id']

    def add(self, kind, text, *, title='', latex='', level=None):
        prefix, counter = {'text': ('p', 'paragraphs'), 'equation': ('eq', 'equations_display'),
                           'table': ('t', 'tables'), 'figure': ('f', 'figures')}[kind]
        self.stats[counter] += 1
        item = {'id': prefix+str(self.stats[counter]), 'kind': kind, 'text': text,
                'title': title, 'latex': latex, 'section': self.section, 'host_verified': False,
                'ref': {} if level is None else {'level': level}}
        self.items.append(item)
        return item

    def paragraph(self, node):
        parts = list(self.parts(node))
        level, is_title, caption = self.style(node)
        plain = all(p.kind in ('text', 'inline') for p in parts)
        text = self.text(parts) if plain else ''
        visible = [p for p in parts if p.kind == 'inline' and p.text]
        if plain and not text:
            return
        previous, self.caption_for = self.caption_for, None
        if plain and text and previous and (caption or text.lower().startswith(('图', 'figure'))):
            previous['title'] = text
            self.stats['equations_inline'] += len(visible)
            self.claim(parts, previous)
            return
        if plain and len(visible) == 1 and text == self.text(visible) and level is None:
            latex = visible[0].text
            self.claim(parts, self.add('equation', '$$'+latex+'$$', latex=latex))
            return

        def narrative(group):
            text = self.text(group)
            if not text:
                return
            if level is not None:
                self.section = text
                if is_title and not self.title:
                    self.title = text
            self.stats['equations_inline'] += sum(p.kind == 'inline' and bool(p.text) for p in group)
            self.claim(group, self.add('text', text, title=text if level is not None else '', level=level))

        start = len(self.items)
        group = []
        for p in parts:
            if p.kind == 'figure' or (p.kind == 'display' and p.text):
                narrative(group)
                group.clear()
                if p.kind == 'figure':
                    item = self.add('figure', p.text)
                else:
                    item = self.add('equation', '$$'+p.text+'$$', latex=p.text)
                self.claim([p], item)
            else:
                group.append(p)
        narrative(group)
        if len(self.items) == start + 1:
            self.claim(parts, self.items[-1])
        self.caption_for = next((i for i in reversed(self.items[start:]) if i['kind'] == 'figure'), None)

    def table(self, node):
        self.caption_for = None
        item = self.add('table', '')
        lines = []
        for row in _blocks(node, (W+'tr',), self.stats):
            cells = []
            for cell in _blocks(row, (W+'tc',), self.stats):
                paragraphs = []
                for p in _blocks(cell, (W+'p', M+'oMathPara', M+'oMath'), self.stats):
                    parts = list(self.parts(p))
                    self.claim(parts, item)
                    self.stats['equations_inline'] += sum(
                        x.kind in ('inline', 'display') and bool(x.text) for x in parts)
                    if text := self.text(parts):
                        paragraphs.append(text)
                cells.append('\n'.join(paragraphs))
            lines.append(' | '.join(cells))
        item['text'] = '\n'.join(lines)


def _read_xml(archive, part):
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False,
                             remove_comments=True, remove_pis=True)
    try:
        root = etree.fromstring(archive.read(part), parser)
    except KeyError as exc:
        raise ValueError(f'DOCX is missing {part}') from exc
    except etree.XMLSyntaxError as exc:
        raise ValueError(f'Invalid XML in {part}: {exc}') from exc
    except (zipfile.BadZipFile, RuntimeError, OSError) as exc:
        raise ValueError(f'Cannot read {part}: {exc}') from exc
    if root.getroottree().docinfo.doctype:
        raise ValueError(f'DTD declarations are not supported in {part}')
    return root


def parse(content: bytes, *, drop_colors=("FF0000",), drop_mode='annotations') -> dict:
    """Return evidence in document order, plus the original text of each removed run."""
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            root = _read_xml(archive, 'word/document.xml')
            styles = _read_xml(archive, 'word/styles.xml') if 'word/styles.xml' in archive.namelist() else None
    except zipfile.BadZipFile as exc:
        raise ValueError('Invalid DOCX: expected a ZIP archive') from exc
    body = root.find(W+'body')
    if body is None:
        raise ValueError('word/document.xml is missing the Word document body')
    report = _Report(styles, drop_colors, drop_mode)
    if drop_mode == 'annotations':
        report.mark_annotations(body)
    blocks = (W+'p', W+'tbl', M+'oMathPara', M+'oMath', *XML_PICTURES)
    for block in _blocks(body, blocks, report.stats):
        if block.tag == W+'tbl':
            report.table(block)
        else:
            report.paragraph(block)
    title = report.title or next((i['text'] for i in report.items if i['kind'] == 'text'), '')
    return {'title': title, 'items': report.items, 'dropped': report.dropped, 'stats': report.stats}
