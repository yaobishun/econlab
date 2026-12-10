"""Acceptance tests for docs/multi-model-review.md §B (send a model only what the step needs)."""
import copy,sys,time,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]));sys.path.insert(0,str(Path(__file__).resolve().parent))
import derivation,store,process_material as pm,fixture_derivation as fx
from test_process_analysis import model


class Material(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        doc=fx.qse_chain();v=derivation.verify(doc,fx.lemma_lookup,use_cache=False)
        cls.r={'document':doc,'verification':v,'digest':v['digest']}
        cls.d=doc;cls.m=model(doc);cls.ids=[s['id'] for s in doc['steps']]

    def size(self,ids,**k):return len(store.encode(pm.material(self.r,self.m,ids,None,**k)))

    def test_used_symbols(self):
        n=[s['name'] for s in pm.used_symbols(self.d,['s21'])]
        self.assertTrue({'v','w','alpha','n','N'}<=set(n));self.assertFalse({'sigma','pi','cv','J'}&set(n))
        order=[s['name'] for s in self.d['symbols']];self.assertEqual(n,sorted(n,key=order.index))

    def test_latex_matching_is_token_aware(self):
        d=copy.deepcopy(self.d);s=d['steps'][0]
        s.update(results=[],checks=[],result_latex=r'\Lambda + \alphabet + Label',intermediate_latex=[],detail=copy.deepcopy(fx.DETAIL))
        self.assertEqual(pm.used_symbols(d,[s['id']]),[])
        s['intermediate_latex']=[r'\mu_n=1'];self.assertEqual({x['name'] for x in pm.used_symbols(d,[s['id']])},{'mu','n','N'})

    def test_trimmed_material(self):
        before=copy.deepcopy(self.r);c={'document':{'models':[self.m],'calculations':[{'step_id':'s20','lines':[]},{'step_id':'s21','lines':[1]}]}}
        x=pm.material(self.r,self.m,['s21','s22'],c)
        self.assertEqual([s['id'] for s in x['steps']],['s21','s22']);self.assertEqual(x['steps'][0]['detail'],fx.find(self.d,'s21')['detail'])
        self.assertEqual(x['steps'][0]['calculation'],{'step_id':'s21','lines':[1]});self.assertIsNone(x['steps'][1]['calculation'])
        ms=x['steps'][0]['machine_status'];self.assertEqual(set(ms),{'status','effective_status','issues','checks'})
        self.assertEqual(ms['status'],'verified');self.assertEqual(set(ms['checks'][0]),{'kind','status'})
        self.assertEqual([p['id'] for p in x['premises']],['s20'])
        self.assertEqual(set(x['premises'][0]),{'id','title','type','paper_equation','results','result_latex','origin','calculated'});self.assertTrue(x['premises'][0]['calculated'])
        self.assertEqual({e['label'] for e in x['paper_equations']},{'(11)','(12)'});self.assertTrue({'H','r'}<={s['name'] for s in x['symbols']})
        self.assertNotIn('step_ids',x['model']);self.assertEqual(x['model']['title'],self.m['title'])
        self.assertEqual([a['id'] for a in pm.material(self.r,self.m,['s20'],None)['assumptions']],['A5'])
        self.assertEqual(self.r,before)
        with self.assertRaises(ValueError):pm.material(self.r,self.m,['nope'],None)

    def test_full_material_is_the_transitive_closure(self):
        x=pm.material(self.r,self.m,['s24'],None,full=True);ids=[p['id'] for p in x['premises']]
        self.assertIn('s01',ids);self.assertIn('s08',ids);self.assertNotIn('s24',ids);self.assertEqual(ids,[i for i in self.ids if i in ids])
        self.assertIn('detail',x['premises'][0]);self.assertIn('machine_status',x['premises'][0]);self.assertIn('calculation',x['premises'][0])
        self.assertLess(self.size(['s24']),self.size(['s24'],full=True)/2)

    def test_batches(self):
        b=pm.batches(self.r,self.m,self.ids,None)
        self.assertEqual([i for x in b for i in x],self.ids);self.assertLessEqual(max(map(len,b)),4);self.assertLess(len(b),len(self.ids)/2)
        limit=min(map(self.size,b[:-1]))-1;tight=pm.batches(self.r,self.m,self.ids,None,budget=limit);self.assertEqual([i for x in tight for i in x],self.ids);self.assertGreater(len(tight),len(b))
        for x in tight:
            if len(x)>1:self.assertLessEqual(self.size(x),limit)
        self.assertEqual(pm.batches(self.r,self.m,self.ids[:3],None,budget=10),[[i] for i in self.ids[:3]]);self.assertEqual(pm.batches(self.r,self.m,[],None),[])

    def test_estimate(self):
        e=pm.estimate(self.r,None,1000,2000);self.assertEqual((e['steps'],e['explained']),(len(self.ids),0))
        self.assertEqual(e['author_calls'],len(pm.batches(self.r,self.m,self.ids,None)))
        self.assertGreater(e['author_chars'],1000*e['author_calls']);self.assertEqual(e['review_calls'],e['author_calls']+1)
        done=[{'step_id':i,'lines':[]} for i in self.ids];ref={**self.m,'id':'ref','kind':'reference','step_ids':[]}
        e=pm.estimate(self.r,{'document':{'models':[self.m,ref],'calculations':done}},1000,2000)
        self.assertEqual((e['explained'],e['author_calls'],e['author_chars']),(len(self.ids),0,0));self.assertGreater(e['review_calls'],1)

    def test_speed_on_a_large_document(self):
        d=copy.deepcopy(self.d)
        for k in range(1,5):
            for s in self.d['steps']:
                t=copy.deepcopy(s);t['id']=f'{s["id"]}_{k}';t['premises']=[p if p.startswith('A') else f'{p}_{k}' for p in s['premises']];d['steps'].append(t)
            d['symbols']+=[{**copy.deepcopy(x),'name':f'{x["name"]}_{k}'} for x in self.d['symbols']]
        r={'document':d,'verification':{'steps':{}},'digest':'x'};m=model(d);t=time.time()
        pm.batches(r,m,m['step_ids'],None);pm.estimate(r,None,0,0);self.assertLess(time.time()-t,2)


if __name__=='__main__':unittest.main()
