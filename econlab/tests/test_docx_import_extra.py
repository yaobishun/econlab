"""Regression cases for report structure, reviewer colours and OMML run boundaries."""
import io
import unittest
import zipfile

from tests.test_docx_import import DRAWING, W, build, e, mr, omath, para, r
from docx_import import parse


class DocumentStructure(unittest.TestCase):
    def test_localized_style_and_paragraph_outline(self):
        body = (para(r('Baseline'), style='S42') + para(r('Output')) +
                para('<w:pPr><w:outlineLvl w:val="2"/></w:pPr>', r('Regions')) +
                para(r('Employment')))
        buf = io.BytesIO(build(body))
        with zipfile.ZipFile(buf, 'a') as archive:
            archive.writestr('word/styles.xml',
                             f'<w:styles {W}><w:style w:type="paragraph" w:styleId="S42">'
                             '<w:name w:val="报告标题 2"/></w:style></w:styles>')
        first, output, third, employment = parse(buf.getvalue())['items']
        self.assertEqual((first['title'], output['section']), ('Baseline', 'Baseline'))
        self.assertEqual((third['title'], third['ref']['level'], employment['section']),
                         ('Regions', 3, 'Regions'))

    def test_custom_color_in_table_and_caption(self):
        body = ('<w:tbl><w:tr><w:tc>' + para(r('Rate'), r('edit', '00AaFF')) +
                '</w:tc></w:tr></w:tbl>' + para(DRAWING) +
                para(r('Regional shares'), r('draft', '00aaff'), style='FigureCaption') +
                para(r('Later', 'FF0000')))
        out = parse(build(body), drop_colors=('00AAFF',), drop_mode='runs')
        self.assertEqual([item['id'] for item in out['items']], ['t1', 'f1', 'p1'])
        table, figure, paragraph = out['items']
        self.assertEqual((table['text'], figure['title'], paragraph['text']),
                         ('Rate', 'Regional shares', 'Later'))
        self.assertEqual(out['dropped'], [{'item_id': 't1', 'text': 'edit'},
                                          {'item_id': 'f1', 'text': 'draft'}])

    def test_missing_document_part(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w') as archive:
            archive.writestr('word/styles.xml', '<unused/>')
        with self.assertRaises(ValueError):
            parse(buf.getvalue())

    def test_xml_entities_are_not_expanded(self):
        buf = io.BytesIO()
        xml = ('<!DOCTYPE w:document [<!ENTITY label "entity-replacement">]>'
               f'<w:document {W}><w:body>{para(r("Result &label;"))}</w:body></w:document>')
        with zipfile.ZipFile(buf, 'w') as archive:
            archive.writestr('word/document.xml', xml)
        try:
            out = parse(buf.getvalue())
        except ValueError:
            return
        self.assertNotIn('entity-replacement', repr(out))

    def test_remove_only_newly_empty_brackets(self):
        body = para(r('f()  works （【'), r('edit', 'FF0000'), r('】） here'))
        self.assertEqual(parse(build(body), drop_mode='runs')['items'][0]['text'], 'f() works here')


class MathRuns(unittest.TestCase):
    def test_commands_end_at_run_boundaries(self):
        formula = omath(mr('α'), mr('x'), mr('+'), mr('GDP', normal=True),
                        mr('='), mr('Δ'), mr('y'), mr('1%'))
        latex = parse(build(para(formula)))['items'][0]['latex']
        for command in (r'\alpha', r'\Delta', r'\mathrm{GDP}', r'\%'):
            self.assertIn(command, latex)
        self.assertNotIn(r'\alphax', latex)
        self.assertNotIn(r'\Deltay', latex)

    def test_compound_base_and_split_function_name(self):
        formula = omath('<m:sSup>' + e(mr('x+y')) + '<m:sup>' + mr('2') +
                        '</m:sup></m:sSup>', mr('+'),
                        '<m:func><m:fName>' + mr('lo', normal=True) +
                        mr('g', normal=True) + '</m:fName>' + e(mr('z')) + '</m:func>')
        latex = parse(build(para(formula)))['items'][0]['latex']
        self.assertIn('{x+y}^{2}', latex.replace(' ', ''))
        self.assertIn(r'\log', latex)
        self.assertNotIn(r'\logz', latex)

    def test_completely_filtered_fraction(self):
        red = '<w:rPr><w:color w:val="FF0000"/></w:rPr>'
        numerator = '<m:r>' + red + '<m:t>first</m:t></m:r>'
        denominator = '<m:r>' + red + '<m:t>second</m:t></m:r><m:r>' + red + '</m:r>'
        fraction = omath('<m:f><m:num>' + numerator + '</m:num><m:den>' +
                         denominator + '</m:den></m:f>')
        out = parse(build(para(r('Value ('), fraction, r(') shown'))), drop_mode='runs')
        self.assertEqual([item['text'] for item in out['items']], ['Value shown'])
        self.assertEqual(out['stats']['equations_inline'], 0)
        self.assertEqual([(d['item_id'], d['text']) for d in out['dropped'] if d['text']],
                         [('p1', 'first'), ('p1', 'second')])

    def test_hidden_limit_degree_and_colored_math_run(self):
        note = ('<m:r><w:rPr><w:color w:val="fF0000"/></w:rPr>'
                '<m:t>query</m:t></m:r>')
        formula = omath('<m:nary><m:naryPr><m:chr m:val="∏"/>'
                        '<m:subHide m:val="1"/><m:supHide m:val="0"/></m:naryPr>'
                        '<m:sub>' + mr('unused') + '</m:sub><m:sup>' + mr('N') +
                        '</m:sup>' + e(mr('v'), note) + '</m:nary>',
                        '<m:rad><m:radPr><m:degHide m:val="1"/></m:radPr>'
                        '<m:deg>' + mr('8') + '</m:deg>' + e(mr('x')) + '</m:rad>')
        out = parse(build(para(formula)), drop_mode='runs')
        latex = out['items'][0]['latex']
        self.assertIn(r'\prod', latex)
        self.assertIn('^{N}', latex)
        self.assertIn('v', latex)
        self.assertIn(r'\sqrt{x}', latex)
        self.assertNotIn('unused', latex)
        self.assertNotIn('query', latex)
        self.assertEqual(out['dropped'], [{'item_id': 'eq1', 'text': 'query'}])
