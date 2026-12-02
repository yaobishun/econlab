"""Acceptance tests for docx_import (docs/evaluation-p2.md §C)."""
import io,re,sys,unittest,zipfile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import docx_import

EXPERT_DOC=Path(__file__).resolve().parents[3]/'QSE论文复现_从方程到均衡与结论.docx'
W='xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math" '\
  'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '\
  'xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture"'


def r(text,color=None):
    rpr=f'<w:rPr><w:color w:val="{color}"/></w:rPr>' if color else ''
    return f'<w:r>{rpr}<w:t xml:space="preserve">{text}</w:t></w:r>'
def mr(text,normal=False):
    sty='<m:rPr><m:sty m:val="p"/></m:rPr>' if normal else ''
    return f'<m:r>{sty}<m:t>{text}</m:t></m:r>'
def e(*inner):return '<m:e>'+''.join(inner)+'</m:e>'
def para(*inner,style=None):
    ppr=f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>' if style else ''
    return '<w:p>'+ppr+''.join(inner)+'</w:p>'
def omath(*inner):return '<m:oMath>'+''.join(inner)+'</m:oMath>'

FRAC='<m:f><m:num>'+mr('𝑎')+'</m:num><m:den>'+mr('𝑏')+'</m:den></m:f>'
LINFRAC='<m:f><m:fPr><m:type m:val="lin"/></m:fPr><m:num>'+mr('x')+'</m:num><m:den>'+mr('y')+'</m:den></m:f>'
SUB='<m:sSub><m:e>'+mr('𝑤')+'</m:e><m:sub>'+mr('𝑛')+'</m:sub></m:sSub>'
SUP='<m:sSup><m:e>'+mr('𝑥')+'</m:e><m:sup>'+mr('2')+'</m:sup></m:sSup>'
SUBSUP='<m:sSubSup><m:e>'+mr('𝑃')+'</m:e><m:sub>'+mr('𝑛')+'</m:sub><m:sup>'+mr('1−σ')+'</m:sup></m:sSubSup>'
PRE='<m:sPre><m:sub>'+mr('a')+'</m:sub><m:sup>'+mr('b')+'</m:sup><m:e>'+mr('X')+'</m:e></m:sPre>'
RAD='<m:rad><m:radPr><m:degHide m:val="1"/></m:radPr><m:deg/><m:e>'+mr('z')+'</m:e></m:rad>'
RAD3='<m:rad><m:deg>'+mr('3')+'</m:deg><m:e>'+mr('z')+'</m:e></m:rad>'
SUM='<m:nary><m:naryPr><m:chr m:val="∑"/></m:naryPr><m:sub>'+mr('𝑖=1')+'</m:sub><m:sup>'+mr('𝑁')+'</m:sup><m:e>'+mr('𝜋')+'</m:e></m:nary>'
INT='<m:nary><m:naryPr><m:chr m:val="∫"/><m:supHide m:val="1"/></m:naryPr><m:sub>'+mr('0')+'</m:sub><m:sup/><m:e>'+mr('f')+'</m:e></m:nary>'
DELIM='<m:d><m:dPr><m:begChr m:val="["/><m:endChr m:val="]"/><m:sepChr m:val=","/></m:dPr><m:e>'+mr('a')+'</m:e><m:e>'+mr('b')+'</m:e></m:d>'
FUNC='<m:func><m:fName>'+mr('ln',True)+'</m:fName><m:e>'+mr('x')+'</m:e></m:func>'
ACC='<m:acc><m:accPr><m:chr m:val="̂"/></m:accPr><m:e>'+mr('w')+'</m:e></m:acc>'
BAR='<m:bar><m:e>'+mr('L')+'</m:e></m:bar>'
LIMLOW='<m:limLow><m:e>'+mr('max',True)+'</m:e><m:lim>'+mr('c')+'</m:lim></m:limLow>'
EQARR='<m:eqArr><m:e>'+mr('a=1')+'</m:e><m:e>'+mr('b=2')+'</m:e></m:eqArr>'
MATRIX='<m:m><m:mr><m:e>'+mr('1')+'</m:e><m:e>'+mr('0')+'</m:e></m:mr><m:mr><m:e>'+mr('0')+'</m:e><m:e>'+mr('1')+'</m:e></m:mr></m:m>'
UNKNOWN='<m:phant><m:e>'+mr('q')+'</m:e></m:phant>'
DRAWING='<w:r><w:drawing><wp:inline><wp:docPr id="1" name="Picture 1" descr="人口份额图"/><a:graphic><a:graphicData><pic:pic/></a:graphicData></a:graphic></wp:inline></w:drawing></w:r>'


def build(body):
    xml=f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document {W}><w:body>{body}</w:body></w:document>'
    buf=io.BytesIO()
    with zipfile.ZipFile(buf,'w') as z:
        z.writestr('[Content_Types].xml','<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
        z.writestr('word/document.xml',xml)
    return buf.getvalue()


class Synthetic(unittest.TestCase):
    def setUp(self):
        body=''.join([
            para(r('量化空间经济学复现'),style='Title'),
            para(r('一　居民怎样消费'),style='Heading1'),
            para(r('商品与住宅用地之间的分配'),r('（缺乏详细推导过程）','FF0000'),style='Heading2'),
            para(r('居民收入为 '),omath(SUB),r(' ，偏好为 Cobb-Douglas。')),
            para(),                                                    # empty paragraph: skipped
            '<m:oMathPara>'+omath(FRAC,mr('+'),LINFRAC)+'</m:oMathPara>',
            para(omath(SUP,mr('='),SUBSUP)),                           # paragraph containing only one oMath = display
            para(r('得到间接效用'),r('（不是','ff0000'),r('V而是U）','ff0000'),r('。')),
            para(r('红色正文保留','FF0000'),r('（批注）','FF0000')),
            '<w:tbl><w:tr><w:tc>'+para(r('情景'))+'</w:tc><w:tc>'+para(r('福利'))+'</w:tc></w:tr>'
            '<w:tr><w:tc>'+para(r('外部'))+'</w:tc><w:tc>'+para(omath(mr('0.26%')))+'</w:tc></w:tr></w:tbl>',
            para(DRAWING),para(r('图　两大城市的人口份额')),
            para(r('二　企业'),style='Heading1'),
            para(omath(PRE,RAD,RAD3,SUM,INT,DELIM,FUNC,ACC,BAR,LIMLOW,EQARR,MATRIX,UNKNOWN))])
        self.out=docx_import.parse(build(body))
        self.items={i['id']:i for i in self.out['items']}

    def test_items_ids_and_sections(self):
        self.assertEqual(self.out['title'],'量化空间经济学复现')
        kinds=[(i['id'],i['kind']) for i in self.out['items']]
        self.assertEqual(kinds[:4],[('p1','text'),('p2','text'),('p3','text'),('p4','text')])
        self.assertIn(('eq1','equation'),kinds);self.assertIn(('eq2','equation'),kinds);self.assertIn(('t1','table'),kinds);self.assertIn(('f1','figure'),kinds)
        self.assertEqual(self.items['p4']['section'],'商品与住宅用地之间的分配')
        self.assertEqual(self.items['p2']['ref'].get('level'),1)
        self.assertTrue(all(not i['host_verified'] for i in self.out['items']))
        self.assertEqual(self.items['f1']['text'],'人口份额图');self.assertEqual(self.items['f1']['title'],'图　两大城市的人口份额')
        self.assertEqual(self.out['stats']['equations_display'],3);self.assertGreaterEqual(self.out['stats']['equations_inline'],2)

    def test_red_annotations_are_dropped(self):
        text=' '.join(i['text']+i['title'] for i in self.out['items'])
        self.assertNotIn('缺乏详细推导过程',text);self.assertNotIn('不是V而是U',text);self.assertNotIn('（）',text)
        self.assertEqual([d['text'] for d in self.out['dropped']],['（缺乏详细推导过程）','（不是','V而是U）','（批注）'])
        self.assertIn('红色正文保留',text)               # coloured criticised text stays; only bracketed comments go
        self.assertIn('得到间接效用。',text)
        texts=[i['text'] for i in self.out['items'] if i['kind']=='text']
        self.assertNotIn('图　两大城市的人口份额',texts);self.assertNotIn('情景',texts)

    def test_inline_and_display_math(self):
        self.assertIn('$w_{n}$',self.items['p4']['text'])
        self.assertEqual(self.items['eq1']['latex'].replace(' ',''),r'\frac{a}{b}+x/y')
        self.assertEqual(self.items['eq1']['text'],'$$'+self.items['eq1']['latex']+'$$')
        self.assertEqual(self.items['eq2']['latex'].replace(' ',''),r'x^{2}=P_{n}^{1-\sigma}')
        self.assertIn('$0.26',self.items['t1']['text'])
        self.assertIn('情景 | 福利',self.items['t1']['text'])

    def test_constructs(self):
        latex=self.items['eq3']['latex'].replace(' ','')
        for piece in (r'{}_{a}^{b}X',r'\sqrt{z}',r'\sqrt[3]{z}',r'\sum_{i=1}^{N}\pi',r'\int_{0}f',r'\left[a,b\right]',
                      r'\ln',r'\hat{w}',r'\overline{L}',r'\max_{c}',r'\begin{aligned}',r'\begin{matrix}1&0\\0&1\end{matrix}','q'):
            self.assertIn(piece,latex)
        self.assertEqual(self.out['stats']['unconverted'],1)

    def test_rejects_non_docx(self):
        self.assertRaises(ValueError,docx_import.parse,b'not a zip')


@unittest.skipUnless(EXPERT_DOC.exists(),'expert sample report not available locally')
class ExpertSample(unittest.TestCase):
    def test_expert_report(self):
        out=docx_import.parse(EXPERT_DOC.read_bytes())
        s=out['stats'];self.assertGreaterEqual(s['equations_display'],30);self.assertGreaterEqual(s['equations_inline']+s['equations_display'],150)
        self.assertLessEqual(s['unconverted'],5)
        text='\n'.join(i['text'] for i in out['items'])
        self.assertNotIn('缺乏详细推导过程',text);self.assertTrue(any('缺乏' in d['text'] for d in out['dropped']))
        self.assertNotIn('$$$$',text);self.assertNotIn('$ $',text)
        latex=' '.join(i['latex'] for i in out['items'] if i['kind']=='equation')
        for piece in (r'\frac',r'\sigma',r'\alpha',r'\sum'):self.assertIn(piece,latex)
        self.assertTrue(any(i['kind']=='figure' for i in out['items']))
        self.assertTrue(any('均衡' in i['section'] for i in out['items']))


if __name__=='__main__':unittest.main()
