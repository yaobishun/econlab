"""Acceptance tests for docs/evaluation-p2.md §D.2 (equilibrium_check.conclusion_check)."""
import sys,time,unittest
from pathlib import Path
import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import equilibrium_check as eq


def spec(claims,define=()):
    return {'id':'chk','conclusion_id':'Q1C1','label':'福利','define':list(define),'claims':claims}


def claim(expr,expect='positive',reduce='all',**k):
    return {'id':k.pop('id','c'),'label':k.pop('label',''),'expr':expr,'expect':expect,'reduce':reduce,**k}


DATA={'g.V':np.array([1.0,2.0]),'g.cV':np.array([1.003,2.05]),'g.ccV':np.array([1.02,2.1]),
      'g.L':np.array([5.,1.,1.,3.]),'g.cL':np.array([4.,2.,1.5,3.]),'g.border':np.array([0,1,1,0]),'g.x':np.array([1.,np.nan])}


class ConclusionCheck(unittest.TestCase):
    def test_sign_and_rank(self):
        r=eq.conclusion_check(spec([claim('g.cV/g.V-1',id='ext'),claim('(g.ccV/g.V)-(g.cV/g.V)',id='rank')]),DATA)
        self.assertEqual(r['status'],'consistent');self.assertEqual([c['status'] for c in r['claims']],['pass','pass'])
        self.assertEqual((r['check_id'],r['conclusion_id'],r['label']),('chk','Q1C1','福利'))
        c=r['claims'][0];self.assertEqual((c['size'],c['satisfied'],c['share']),(2,2,1.0));self.assertIsNone(c['value'])
        self.assertAlmostEqual(c['min'],0.003);self.assertAlmostEqual(c['max'],0.025)

    def test_failure_and_scalar_value(self):
        r=eq.conclusion_check(spec([claim('g.cV[0]/g.V[0]-1',expect='negative')]),DATA)
        self.assertEqual(r['status'],'inconsistent');c=r['claims'][0]
        self.assertEqual((c['status'],c['size'],c['satisfied']),('fail',1,0));self.assertAlmostEqual(c['value'],0.003)

    def test_mask_share_and_define(self):
        d=[{'name':'dL','expr':'g.cL-g.L'}]
        r=eq.conclusion_check(spec([claim('dL',mask='g.border==1',id='border'),
                                     claim('dL','positive','share',min_share=0.5,id='half'),
                                     claim('dL','positive','share',min_share=0.75,id='most')],d),DATA)
        st={c['id']:c for c in r['claims']}
        self.assertEqual(st['border']['status'],'pass');self.assertEqual(st['border']['size'],2)
        self.assertEqual(st['half']['status'],'pass');self.assertEqual(st['half']['share'],0.5)
        self.assertEqual(st['most']['status'],'fail');self.assertEqual(r['status'],'inconsistent')

    def test_tolerance_and_nonstrict(self):
        data={'z':np.array([0.0,1e-12,2.0])}
        self.assertEqual(eq.conclusion_check(spec([claim('z','nonnegative')]),data)['status'],'consistent')
        self.assertEqual(eq.conclusion_check(spec([claim('z','positive')]),data)['status'],'inconsistent')
        self.assertEqual(eq.conclusion_check(spec([claim('z-2','nonpositive')]),data)['status'],'consistent')
        self.assertEqual(eq.conclusion_check(spec([claim('z-1e-9','negative',tolerance=1e-10,mask='z<1')]),data)['status'],'consistent')
        self.assertEqual(eq.conclusion_check(spec([claim('z','positive',tolerance=0.5)]),data)['status'],'inconsistent')

    def test_errors_never_raise_for_data(self):
        r=eq.conclusion_check(spec([claim('g.x'),claim('missing_name',id='m'),claim('g.V',id='ok')]),DATA)
        self.assertEqual(r['status'],'error');st={c['id']:c for c in r['claims']}
        self.assertEqual(st['c']['status'],'error');self.assertEqual(st['m']['status'],'error');self.assertTrue(st['m']['error'])
        self.assertEqual(st['ok']['status'],'pass')
        r=eq.conclusion_check(spec([claim('g.V')],[{'name':'bad','expr':'nope+1'}]),DATA)
        self.assertEqual(r['status'],'error');self.assertTrue(r['errors'])
        r=eq.conclusion_check(spec([claim('g.V',mask='g.V>10')]),DATA)                    # nothing kept
        self.assertNotEqual(r['claims'][0]['status'],'pass')

    def test_whitelist_is_reused(self):
        r=eq.conclusion_check(spec([claim("__import__('os').getcwd()")]),DATA)
        self.assertEqual(r['claims'][0]['status'],'error')

    def test_invalid_spec(self):
        for bad in (spec([]),spec([claim('g.V',expect='up')]),spec([claim('g.V',reduce='most')]),
                    spec([claim('g.V',reduce='share')]),{'id':'x','conclusion_id':'Q1C1','label':'','define':[]}):
            with self.assertRaises(ValueError):eq.conclusion_check(bad,DATA)

    def test_speed(self):
        big={'a':np.random.default_rng(0).random(200_000)+0.1}
        t=time.perf_counter();r=eq.conclusion_check(spec([claim('a',id=str(i)) for i in range(10)]),big)
        self.assertEqual(r['status'],'consistent');self.assertLess(time.perf_counter()-t,2)


if __name__=='__main__':unittest.main()
