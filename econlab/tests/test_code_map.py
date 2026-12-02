"""Acceptance tests for docs/evaluation-p2.md §D.3 (code_map.py)."""
import sys,time,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import code_map as cm

PY='''import numpy as np

def solve(w, L):
    """Fixed point."""
    def inner(x):
        return x * 2
    return inner(w)


class Model:
    def step(self, x):
        return x

    def clear(self):
        pass
'''

M_ENDED='''% QSE grid solver
clear; load Grid30.mat
x = solve(a, L);

function [w, L] = solve(a, L)
  % comment with end and if inside: end if
  s = 'it''s the end';  t = "end";
  for k = 1:10
    if k > 2, w = a(end); end
    v = L(2:end, :)';
    z = {L(end)};
  end
  %{
  for i=1:3
  %}
  y = helper(w) ...  end in continuation comment
      + 1;
end

function out = helper(w)
  out = w';
  switch out
    case 1
      out = 2;
    otherwise
      out = 3;
  end
end
'''

M_OPEN='''function r = main(x)
r = sub(x);

function y = sub(x)
y = x.^2;

'''


def units(files):
    return {(u['file'],u['name']):u for u in cm.index(files)}


class Index(unittest.TestCase):
    def test_python(self):
        u=units({'s.py':PY})
        self.assertEqual((u[('s.py','solve')]['kind'],u[('s.py','solve')]['start'],u[('s.py','solve')]['end']),('function',3,7))
        self.assertEqual((u[('s.py','solve.inner')]['start'],u[('s.py','solve.inner')]['end']),(5,6))
        self.assertEqual((u[('s.py','Model')]['kind'],u[('s.py','Model')]['start'],u[('s.py','Model')]['end']),('class',10,15))
        self.assertEqual((u[('s.py','Model.step')]['kind'],u[('s.py','Model.step')]['start'],u[('s.py','Model.step')]['end']),('method',11,12))
        self.assertEqual(u[('s.py','Model.clear')]['end'],15)
        bad=cm.index({'b.py':'def f(:\n  pass\n'});self.assertEqual([(x['kind'],x['start'],x['end']) for x in bad],[('script',1,2)])

    def test_matlab_with_end(self):
        u=units({'solve.m':M_ENDED})
        self.assertEqual((u[('solve.m','solve')]['kind'],u[('solve.m','solve')]['start'],u[('solve.m','solve')]['end']),('function',5,18))
        self.assertEqual((u[('solve.m','helper')]['start'],u[('solve.m','helper')]['end']),(20,28))
        s=next(x for x in cm.index({'solve.m':M_ENDED}) if x['kind']=='script')
        self.assertEqual((s['start'],s['end']),(2,3))

    def test_matlab_without_end(self):
        u=units({'main.m':M_OPEN})
        self.assertEqual((u[('main.m','main')]['start'],u[('main.m','main')]['end']),(1,2))
        self.assertEqual((u[('main.m','sub')]['start'],u[('main.m','sub')]['end']),(4,5))
        self.assertFalse(any(x['kind']=='script' for x in cm.index({'main.m':M_OPEN})))

    def test_matlab_nested(self):
        src='function a\n  b();\n  function b\n    disp(1)\n  end\nend\n'
        u=units({'n.m':src});self.assertEqual((u[('n.m','a')]['start'],u[('n.m','a')]['end']),(1,6))
        self.assertEqual((u[('n.m','a.b')]['start'],u[('n.m','a.b')]['end']),(3,5))

    def test_other_and_empty(self):
        self.assertEqual([(x['kind'],x['name'],x['start'],x['end']) for x in cm.index({'run.jl':'a=1\nb=2\n'})],[('script','run.jl',1,2)])
        self.assertEqual(cm.index({'e.m':'  \n\n','f.py':''}),[])
        files={'b.py':PY,'a.m':M_OPEN};out=cm.index(files)
        self.assertEqual(out,sorted(out,key=lambda x:(x['file'],x['start'])))


class Validate(unittest.TestCase):
    def test_ok_and_unit(self):
        r=cm.validate([{'step_id':'s3_27','file':'solve.m','start':8,'end':12,'note':'商品出清迭代'}],{'solve.m':M_ENDED})
        self.assertEqual((r['ok'],r['errors']),(1,0));e=r['entries'][0]
        self.assertEqual((e['status'],e['unit'],e['truncated'],e['note']),('ok','solve',False,'商品出清迭代'))
        lines=e['snippet'].split('\n');self.assertEqual(len(lines),5)
        self.assertEqual(lines[0],'   8|   for k = 1:10');self.assertTrue(lines[-1].startswith('  12| '))

    def test_errors_and_truncation(self):
        files={'s.py':PY}
        r=cm.validate([{'step_id':'a','file':'x.py','start':1,'end':2},{'step_id':'b','file':'s.py','start':0,'end':2},
                       {'step_id':'c','file':'s.py','start':5,'end':4},{'step_id':'d','file':'s.py','start':3,'end':99},
                       {'step_id':'e','file':'s.py','start':True,'end':2},{'step_id':'f','file':'s.py','start':'3','end':4},
                       {'step_id':'g','file':'s.py','start':1,'end':15}],files,max_lines=4)
        self.assertEqual((r['ok'],r['errors']),(1,6))
        for e in r['entries'][:6]:self.assertEqual((e['status'],e['snippet']),('error',''),e['step_id']);self.assertTrue(e['error'])
        g=r['entries'][6];self.assertTrue(g['truncated']);self.assertEqual(len(g['snippet'].split('\n')),4);self.assertEqual(g['unit'],'')
        self.assertEqual(cm.validate([{'step_id':'h','file':'s.py','start':11,'end':12}],files)['entries'][0]['unit'],'Model.step')
        self.assertEqual(cm.validate([{'step_id':'i','file':'s.py','start':11,'end':15}],files)['entries'][0]['unit'],'Model')
        self.assertEqual(cm.validate([{'step_id':'j','file':'s.py','start':6,'end':9}],files)['entries'][0]['unit'],'solve.inner')

    def test_numbered_and_width(self):
        text='\n'.join(f'x{i}' for i in range(1,12001))
        self.assertEqual(cm.numbered(text,9999,10000),' 9999| x9999\n10000| x10000')
        self.assertEqual(cm.numbered('a\nb',2,2),'   2| b')

    def test_speed(self):
        body=''.join(f'def f{i}(x):\n    y = x + {i}\n    return y\n\n' for i in range(500))
        mfile=''.join(f'function y = g{i}(x)\n  if x > 0\n    y = x(end);\n  else\n    y = 0;\n  end\nend\n' for i in range(280))
        files={**{f'p{i}.py':body for i in range(10)},**{f'm{i}.m':mfile for i in range(10)}}
        t=time.perf_counter();u=cm.index(files)
        cm.validate([{'step_id':str(i),'file':'p0.py','start':1,'end':40} for i in range(50)],files)
        self.assertLess(time.perf_counter()-t,1);self.assertEqual(len(u),10*500+10*280)


if __name__=='__main__':unittest.main()
