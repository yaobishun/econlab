"""Acceptance tests for equilibrium_check (docs/evaluation-p2.md §A)."""
import copy,json,sys,tempfile,time,unittest
from pathlib import Path
import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
sys.path.insert(0,str(Path(__file__).resolve().parent))
import equilibrium_check as eqc
import fixture_derivation as fx

GRID30=Path(__file__).resolve().parents[3]/'tmp'/'qse2017_extract'/'qse2017'/'Grid30.mat'


def economy(N=4,seed=0,sigma=5.0,F=1.0):
    """Random wages/populations; trade shares and price indices computed independently of the evaluator."""
    g=np.random.default_rng(seed)
    w=g.uniform(.5,2,N);L=g.uniform(1,10,N);A=g.uniform(.5,2,N);H=g.uniform(1,5,N)
    d=g.uniform(1.1,3,(N,N));np.fill_diagonal(d,1)
    num=L[None,:]*(d*(w/A)[None,:])**(1-sigma)              # [n,i]
    pi=num/num.sum(1,keepdims=True)                           # pi[n,i], rows = destination
    P=sigma/(sigma-1)*(1/(sigma*F))**(1/(1-sigma))*num.sum(1)**(1/(1-sigma))
    return {'w':w,'L':L,'A':A,'H':H,'d':d,'pi':pi,'P':P,'sigma':np.array(sigma),'F':np.array(F)}


def case(steps,**extra):
    c={'id':'c1','label':'test','steps':steps,'results':[],
       'bindings':[{'symbol':s,'expr':s} for s in ('w','L','A','H','d','pi','P')],
       'scalars':{},'masks':[],'tolerance':{'relative':1e-9}}
    c['bindings']+= [{'symbol':'sigma','expr':'sigma'},{'symbol':'F','expr':'F'}]
    c.update(extra);return c


def result(report,sid,index=0):
    return next(r for r in report['results'] if r['step_id']==sid and r['result_index']==index)


class Residuals(unittest.TestCase):
    def setUp(self):
        self.doc=fx.qse_chain();self.data=economy()

    def test_identities_pass_on_consistent_data(self):
        rep=eqc.evaluate(self.doc,case(['s15','s17','s19']),self.data)
        self.assertEqual(rep['status'],'pass',rep)
        for sid in ('s15','s17','s19'):
            r=result(rep,sid);self.assertEqual(r['status'],'pass',r);self.assertLess(r['max_rel'],1e-9)
        self.assertEqual(result(rep,'s17')['evaluated'],16)          # pi[n,i] over 4x4
        self.assertEqual(result(rep,'s15')['evaluated'],4)
        self.assertEqual(rep['sizes'],{'N':4})
        self.assertEqual(result(rep,'s15')['paper_equation'],'(8)')
        b=next(b for b in rep['bindings'] if b['symbol']=='d');self.assertEqual(b['shape'],[4,4]);self.assertEqual(len(b['sha256']),64)

    def test_goods_market_fails_off_equilibrium_and_reports_worst_position(self):
        rep=eqc.evaluate(self.doc,case(['s23']),self.data)
        r=result(rep,'s23');self.assertEqual(r['status'],'fail');self.assertEqual(rep['status'],'fail')
        lhs=self.data['w']*self.data['L'];rhs=(self.data['pi']*lhs[:,None]).sum(0)
        rel=np.abs(lhs-rhs)/np.maximum(np.abs(lhs),np.abs(rhs))
        self.assertAlmostEqual(r['max_rel'],rel.max(),places=12)
        self.assertEqual(r['worst']['indices'],{'i':int(rel.argmax())+1})   # 1-based
        self.assertAlmostEqual(r['worst']['lhs'],lhs[rel.argmax()],places=10)

    def test_single_perturbation_is_located(self):
        data=copy.deepcopy(self.data);data['pi'][2,1]*=1.01
        r=result(eqc.evaluate(self.doc,case(['s17']),data),'s17')
        self.assertEqual(r['status'],'fail');self.assertEqual(r['worst']['indices'],{'n':3,'i':2})

    def test_axes_transpose(self):
        data=copy.deepcopy(self.data);data['tradesh']=data['pi'].T   # author layout tradesh[i,n]
        c=case(['s17']);c['bindings']=[b for b in c['bindings'] if b['symbol']!='pi']+[{'symbol':'pi','expr':'tradesh','axes':['i','n']}]
        self.assertEqual(result(eqc.evaluate(self.doc,c,data),'s17')['status'],'pass')
        c['bindings'][-1]['axes']=['n','i']                           # wrong orientation is caught
        self.assertEqual(result(eqc.evaluate(self.doc,c,data),'s17')['status'],'fail')

    def test_data_expressions_build_bindings(self):
        data=copy.deepcopy(self.data);data['fund']=np.stack([data['A'],data['H']],1)
        data['dist']=data['d']/2;data['bord']=np.full((4,4),2.0)
        c=case(['s17']);c['bindings']=[b for b in c['bindings'] if b['symbol'] not in('A','d')]+[
            {'symbol':'A','expr':'fund[:,0]'},{'symbol':'d','expr':'dist*bord'}]
        self.assertEqual(result(eqc.evaluate(self.doc,c,data),'s17')['status'],'pass')

    def test_scalars_and_size_symbols(self):
        c=case(['s18']);c['bindings']=[b for b in c['bindings'] if b['symbol'] not in('sigma','F')];c['scalars']={'sigma':5,'F':1}
        self.assertEqual(result(eqc.evaluate(self.doc,c,self.data),'s18')['status'],'pass')   # Sum(pi[n,i],(i,1,N)) = 1

    def test_masks_restrict_free_and_summed_index(self):
        data=copy.deepcopy(self.data);data['west']=np.array([1,1,0,0.])
        rep=eqc.evaluate(self.doc,case(['s18'],masks=[{'index':'i','expr':'west==1'}]),data)
        r=result(rep,'s18');self.assertEqual(r['status'],'fail')        # partial sum over two sources
        expected=self.data['pi'][:,:2].sum(1)
        self.assertAlmostEqual(r['worst']['lhs'],expected[np.argmax(np.abs(expected-1)/np.maximum(expected,1))],places=10)
        rep=eqc.evaluate(self.doc,case(['s15'],masks=[{'index':'n','expr':'west==1'}]),data)
        self.assertEqual(result(rep,'s15')['evaluated'],2)

    def test_missing_binding_is_not_evaluable(self):
        c=case(['s17','s21']);c['bindings']=[b for b in c['bindings']]
        rep=eqc.evaluate(self.doc,c,self.data)
        r=result(rep,'s21');self.assertEqual(r['status'],'not_evaluable');self.assertIn('v',r['reason'])
        self.assertEqual(rep['status'],'partial');self.assertEqual(rep['counts']['pass'],1)

    def test_definitions_resolve_automatically(self):
        # s09 defines p[n,i] = d[n,i]*p0[i]; bind p0 only and check a result using p via an extra result
        doc=copy.deepcopy(self.doc)
        doc['steps'].append(fx.step('t1','algebra','Delivered price ratio',['s09'],[fx.eq('p[n,i]/p0[i]','d[n,i]')],[fx.check('identity',uses=['s09'])]))
        data=copy.deepcopy(self.data);data['p0']=5/4*data['w']/data['A']
        c=case(['t1']);c['bindings'].append({'symbol':'p0','expr':'p0'})
        rep=eqc.evaluate(doc,c,data)
        self.assertEqual(result(rep,'t1')['status'],'pass',rep);self.assertIn('p',rep['resolved_definitions'])

    def test_integrals_are_not_evaluable(self):
        r=result(eqc.evaluate(self.doc,case(['s14']),self.data),'s14')
        self.assertEqual(r['status'],'not_evaluable')

    def test_case_errors(self):
        for bad,code in ([{'symbol':'nope','expr':'w'}],'nope'),([{'symbol':'w','expr':'d'}],'axes'),([{'symbol':'w','expr':'__import__("os")'}],'data expression'):
            c=case(['s17']);c['bindings']=c['bindings']+bad
            rep=eqc.evaluate(self.doc,c,self.data);self.assertEqual(rep['status'],'error');self.assertTrue(rep['errors'])
        c=case(['missing_step']);rep=eqc.evaluate(self.doc,c,self.data);self.assertEqual(rep['status'],'error')
        data=copy.deepcopy(self.data);data['L']=np.ones(5)
        rep=eqc.evaluate(self.doc,case(['s17']),data);self.assertEqual(rep['status'],'error');self.assertTrue(any('size' in e for e in rep['errors']))

    def test_non_finite_is_error(self):
        data=copy.deepcopy(self.data);data['w'][1]=np.nan
        self.assertEqual(result(eqc.evaluate(self.doc,case(['s17']),data),'s17')['status'],'error')

    def test_data_expression_language(self):
        data={'x':np.array([[1.,2],[3,4]]),'m':np.array([1.,0])}
        np.testing.assert_allclose(eqc.data_eval('T(x)',data),data['x'].T)
        np.testing.assert_allclose(eqc.data_eval('diag(x)',data),[1,4])
        np.testing.assert_allclose(eqc.data_eval('sum(x,0)',data),[4,6])
        np.testing.assert_allclose(eqc.data_eval('(m==1)|(m>5)',data),[1,0])
        np.testing.assert_allclose(eqc.data_eval('exp(log(x))**2/2',data),data['x']**2/2)
        self.assertAlmostEqual(float(eqc.data_eval('geomean(m+1)',data)),np.sqrt(2))
        for bad in ('x.__class__','open("f")','x[m]','lambda: 1','[1,2]','x if m else x'):
            with self.assertRaises(ValueError):eqc.data_eval(bad,data)

    def test_performance_900(self):
        N=900;data=economy(N,seed=3)
        c=case(['s15','s17','s18','s19','s23'],tolerance={'relative':1e-6})
        start=time.perf_counter();rep=eqc.evaluate(self.doc,c,data);elapsed=time.perf_counter()-start
        self.assertLess(elapsed,5.0,f'{elapsed:.2f}s')
        self.assertEqual(result(rep,'s17')['status'],'pass');self.assertEqual(result(rep,'s17')['evaluated'],N*N)


class Loading(unittest.TestCase):
    def test_formats(self):
        from scipy.io import savemat
        with tempfile.TemporaryDirectory() as t:
            t=Path(t);savemat(t/'a.mat',{'w':np.ones((3,1)),'s':np.array([[2.0]]),'name':'text'})
            data=eqc.load(t/'a.mat');self.assertEqual(data['w'].shape,(3,));self.assertEqual(data['s'].shape,());self.assertNotIn('name',data)
            self.assertIn('base.w',eqc.load(t/'a.mat','base'))
            (t/'b.json').write_text(json.dumps({'x':[[1,2],[3,4]],'label':'no'}));self.assertEqual(eqc.load(t/'b.json')['x'].shape,(2,2))
            (t/'c.csv').write_text('a,b,c\n1,2,x\n3,4,y\n');d=eqc.load(t/'c.csv');np.testing.assert_allclose(d['b'],[2,4]);self.assertNotIn('c',d)
            np.savez(t/'d.npz',y=np.arange(3));self.assertEqual(eqc.load(t/'d.npz')['y'].shape,(3,))
            (t/'e.txt').write_text('x');self.assertRaises(ValueError,eqc.load,t/'e.txt')


class Trace(unittest.TestCase):
    def test_trace_selects_point_and_reports_changes(self):
        base={'L':np.array([1.,5,3,2]),'w':np.array([1.,2,3,4]),'west':np.array([1.,1,0,0])}
        cf={'L':np.array([1.,4,3,2]),'w':np.array([1.,3,3,4]),'west':base['west']}
        spec={'quantities':[{'id':'L','label':'人口','expr':'L','unit':''},{'id':'wl','label':'工资总额','expr':'w*L','unit':''},{'id':'bad','label':'x','expr':'nope','unit':''}],
              'point':{'select':'argmax','expr':'L','scenario':'baseline','mask':'west==1'},'grid':{'shape':[2,2],'order':'F'}}
        t=eqc.trace(spec,[{'id':'baseline','label':'基准','data':base},{'id':'cf','label':'反事实','data':cf}])
        self.assertEqual(t['point']['index'],2);self.assertEqual(t['point']['label'],'(2,1)')
        row=next(r for r in t['rows'] if r['id']=='L');self.assertEqual(row['values'],{'baseline':5.0,'cf':4.0});self.assertAlmostEqual(row['change_pct']['cf'],-20.0)
        self.assertAlmostEqual(next(r for r in t['rows'] if r['id']=='wl')['values']['cf'],12.0)
        self.assertIsNone(next(r for r in t['rows'] if r['id']=='bad')['values']['baseline']);self.assertTrue(t['errors'])
        t=eqc.trace({**spec,'point':{'index':4}},[{'id':'baseline','label':'b','data':base}]);self.assertEqual(t['point']['label'],'(2,2)')


@unittest.skipUnless(GRID30.exists(),'author archive not available locally')
class AuthorArchive(unittest.TestCase):
    """Local only: the author's archived equilibrium satisfies the derived trade-share and goods-market equations."""
    def test_grid30_baseline(self):
        data=eqc.load(GRID30)
        c={'id':'grid30','label':'Grid30 baseline','steps':['s17','s18','s23'],'results':[],
           'bindings':[{'symbol':'w','expr':'w'},{'symbol':'L','expr':'L'},{'symbol':'A','expr':'fund[:,0]'},
                       {'symbol':'d','expr':'dist*bord*bordcty','axes':['i','n']},{'symbol':'pi','expr':'tradesh','axes':['i','n']}],
           'scalars':{'sigma':float(data['sigma'])},'masks':[],'tolerance':{'relative':1e-6}}
        start=time.perf_counter();rep=eqc.evaluate(fx.qse_chain(),c,data)
        self.assertLess(time.perf_counter()-start,20)
        for sid in ('s17','s18','s23'):self.assertEqual(result(rep,sid)['status'],'pass',result(rep,sid))


if __name__=='__main__':unittest.main()
