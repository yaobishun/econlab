"""Acceptance tests for evaluation (docs/evaluation-p2.md §B)."""
import copy,json,shutil,sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import store,catalog,evaluation as ev

RUBRIC_FILE=Path(__file__).resolve().parents[1]/'rubrics'/'process_v1.json'
EXPERT={'assumptions':15,'derivation':10,'equilibrium':5,'counterfactual':5,'conclusions':18}


def checkpoints(rubric):
    return [(d['id'],c) for d in rubric['dimensions'] for c in d['checkpoints']]


def items(kind='internal'):
    out=[{'id':'p1','kind':'text','title':'','text':'Cobb-Douglas utility …','latex':'','section':'一','host_verified':True,'ref':{}},
         {'id':'eq1','kind':'equation','title':'','text':'$$U=…$$','latex':'U=…','section':'一','host_verified':False,'ref':{}}]
    if kind=='internal':
        out+=[{'id':'res:baseline','kind':'residual','title':'基准残差','text':'pass','latex':'','section':'','host_verified':True,'ref':{}},
              {'id':'run:1','kind':'run','title':'基准运行','text':'','latex':'','section':'','host_verified':True,'ref':{}},
              {'id':'step:s3_03','kind':'derivation_step','title':'CD','text':'','latex':'','section':'3','host_verified':True,'ref':{}}]
    return out


class Base(unittest.TestCase):
    def setUp(self):
        self.previous=store.DATA;self.root=store.ROOT/'.local'/'checks'/('evaluation-'+store.uid());store.DATA=self.root
        self.addCleanup(self.cleanup)
        catalog.init();ev.init()
        import fitz
        pdf=fitz.open();pdf.new_page().insert_text((40,50),'Quantitative spatial economics test paper');content=pdf.tobytes();pdf.close()
        self.pid=catalog.import_paper('p.pdf',content)[0]['id']
        self.rubric=ev.rubric_get('process_v1')

    def cleanup(self):
        store.DATA=self.previous
        if self.root.resolve().is_relative_to(store.ROOT/'.local'/'checks'):shutil.rmtree(self.root,ignore_errors=True)

    def all_verdicts(self,tier='full',scope='all',evidence=('p1',),only=None):
        out=[]
        for dim,c in checkpoints(self.rubric):
            if only and not only(dim,c):continue
            out.append({'checkpoint_id':c['id'],'scope':scope,'tier':tier,'evidence':list(evidence),'finding':'ok','severity':'none','repair':'','targets':[]})
        return out


class Rubric(Base):
    def test_seeded_rubric_is_valid_and_idempotent(self):
        self.assertEqual(self.rubric['version'],1);self.assertEqual(sum(d['points'] for d in self.rubric['dimensions']),100)
        ev.init();self.assertEqual(len([r for r in ev.rubric_list() if r['id']=='process_v1']),1)
        self.assertEqual(json.loads(RUBRIC_FILE.read_text(encoding='utf-8'))['dimensions'],self.rubric['dimensions'])

    def test_validation(self):
        bad=copy.deepcopy(self.rubric);bad['dimensions'][0]['checkpoints'][0]['points']+=1
        self.assertRaises(ValueError,ev.rubric_save,bad,'R','x')
        bad=copy.deepcopy(self.rubric);bad['dimensions'][1]['checkpoints'][0]['id']='A1'
        self.assertRaises(ValueError,ev.rubric_save,bad,'R','x')
        bad=copy.deepcopy(self.rubric);bad['dimensions'][2]['checkpoints'][1]['full_requires']=['magic']
        self.assertRaises(ValueError,ev.rubric_save,bad,'R','x')
        bad=copy.deepcopy(self.rubric);bad['dimensions'][0]['checkpoints'][0]['points']=4.3;bad['dimensions'][0]['checkpoints'][1]['points']=4.7
        self.assertRaises(ValueError,ev.rubric_save,bad,'R','x')
        good=copy.deepcopy(self.rubric);good['dimensions'][0]['checkpoints'][0]['criteria']+='（修订）'
        saved=ev.rubric_save(good,'Researcher','clarify');self.assertEqual(saved['version'],2)
        self.assertEqual(ev.rubric_get('process_v1')['version'],2);self.assertEqual(ev.rubric_get('process_v1',1)['version'],1)


class Basis(Base):
    def questions_basis(self):
        return {'rubric':{'id':'process_v1','version':1},'mode':'questions','common':{'description':'共用模型'},
            'questions':[
              {'id':'Q1','title':'外部自由化','weight':40,'core':True,'dimensions':['derivation','counterfactual','conclusions'],'description':'',
               'conclusions':[{'id':'Q1C1','statement':'两国福利上升','weight':100,'target':'direction','paper_ref':'表 1'}]},
              {'id':'Q2','title':'内部自由化','weight':40,'core':True,'dimensions':['derivation','counterfactual','conclusions'],'description':'','conclusions':[]},
              {'id':'Q3','title':'市场准入','weight':20,'core':True,'dimensions':['derivation','equilibrium','conclusions'],'description':'','conclusions':[]},
              {'id':'Q4','title':'城市内部分布','weight':0,'core':False,'dimensions':['conclusions'],'description':'','conclusions':[]}],
            'residual_cases':[],'traces':[],'notes':''}

    def test_default_save_confirm_and_staleness(self):
        b=ev.basis_get(self.pid);self.assertEqual(b['revision'],0);self.assertEqual(b['document']['mode'],'single');self.assertIsNone(b['confirmation'])
        saved=ev.basis_save(self.pid,self.questions_basis(),0,'Agent','proposal');self.assertEqual(saved['revision'],1)
        self.assertRaises(ValueError,ev.basis_save,self.pid,self.questions_basis(),0,'Agent','stale')
        ev.basis_confirm(self.pid,1,'Economist','权重按专家答复');self.assertTrue(ev.basis_get(self.pid)['confirmation']['current'])
        doc=self.questions_basis();doc['notes']='changed';ev.basis_save(self.pid,doc,1,'R','edit')
        self.assertFalse(ev.basis_get(self.pid)['confirmation']['current'])
        self.assertRaises(ValueError,ev.basis_confirm,self.pid,1,'E','old revision')

    def test_validation(self):
        for mutate in (lambda d:d['questions'][0].__setitem__('weight',50),                       # weights sum 110
                       lambda d:d['questions'][1].__setitem__('id','Q1'),
                       lambda d:d['questions'][0].__setitem__('dimensions',['nope']),
                       lambda d:d['questions'][0]['conclusions'][0].__setitem__('weight',60),
                       lambda d:d.__setitem__('rubric',{'id':'missing','version':1}),
                       lambda d:d.__setitem__('mode','single')):                                   # single mode with questions
            doc=self.questions_basis();mutate(doc)
            with self.assertRaises(ValueError):ev.basis_save(self.pid,doc,0,'A','bad')


class Reviews(Base):
    def submission(self,kind='internal'):
        return ev.submission_save(self.pid,kind,'test',items(kind),{'source':'unit'})

    def single(self):
        return {'rubric':{'id':'process_v1','version':1},'mode':'single','common':{'description':''},'questions':[],'residual_cases':[],'traces':[],'notes':''}

    def record(self,sub,verdicts,basis=None,conclusions=(),status=()):
        return ev.review_record(sub['id'],basis or self.single(),0,verdicts,list(conclusions),list(status),{'actor':'Reviewer agent','model':'m','session':'s'},'raw')

    def test_submission_rules(self):
        sub=self.submission('external')
        self.assertTrue(all(not i['host_verified'] for i in ev.submission_get(sub['id'])['items']))
        sub=self.submission('internal');got={i['id']:i for i in ev.submission_get(sub['id'])['items']}
        self.assertFalse(got['p1']['host_verified']);self.assertTrue(got['res:baseline']['host_verified'])
        self.assertRaises(ValueError,ev.submission_save,self.pid,'internal','x',[items()[0],items()[0]])
        self.assertRaises(ValueError,ev.submission_save,self.pid,'internal','x',[{**items()[0],'kind':'magic'}])
        self.assertRaises(ValueError,ev.submission_save,self.pid,'internal','x',[])
        self.assertEqual(ev.submission_list(self.pid)[0]['item_count'],5)

    def test_all_full_internal_with_host_evidence_scores_100(self):
        sub=self.submission();rev=self.record(sub,self.all_verdicts(evidence=('p1','res:baseline','run:1')))
        got=ev.review_get(rev['id'],gates={'derivation':True})
        self.assertEqual(got['score']['total'],100);self.assertTrue(got['score']['passed'],got['score']['reasons'])
        self.assertFalse(got['stale'])

    def test_normalisation_caps_uncited_unknown_missing(self):
        sub=self.submission('external')
        verdicts=self.all_verdicts(evidence=('p1',))
        verdicts=[v for v in verdicts if v['checkpoint_id']!='K4']                     # missing -> pending
        next(v for v in verdicts if v['checkpoint_id']=='A1')['evidence']=['ghost']   # unknown -> uncited -> pending
        rev=self.record(sub,verdicts);got=ev.review_get(rev['id'])
        final={v['checkpoint_id']:v for v in got['verdicts']}
        self.assertEqual(final['K4']['tier'],'pending');self.assertEqual(final['A1']['tier'],'pending')
        self.assertTrue(any('unknown_evidence' in a for a in final['A1']['adjustments']))
        for cid in ('E2','E3','E4','C3'):                                               # full_requires on an external report
            self.assertEqual(final[cid]['tier'],'half',cid);self.assertTrue(any('full_requires' in a for a in final[cid]['adjustments']))
        s=got['score'];self.assertEqual(s['mode'],'single')
        # 100 - A1 5 - K4 4 - (E2 7 + E3 4 + E4 8 + C3 4)/2 = 79.5
        self.assertAlmostEqual(s['total'],79.5);self.assertAlmostEqual(s['upper_bound'],100-11.5)
        self.assertEqual({p['checkpoint_id'] for p in s['pending']},{'A1','K4'})
        self.assertFalse(s['passed'])

    def test_full_requires_needs_host_verified_kind(self):
        sub=self.submission()
        v=self.all_verdicts(evidence=('p1','step:s3_03'))                            # derivation step is host verified but not a required kind
        final={x['checkpoint_id']:x for x in ev.review_get(self.record(sub,v)['id'])['verdicts']}
        self.assertEqual(final['E4']['tier'],'half');self.assertEqual(final['D2']['tier'],'full')

    def test_errors(self):
        sub=self.submission();v=self.all_verdicts()
        self.assertRaises(ValueError,self.record,sub,v+[v[0]])                         # duplicate
        bad=copy.deepcopy(v);bad[0]['tier']='great';self.assertRaises(ValueError,self.record,sub,bad)
        bad=copy.deepcopy(v);bad[0]['scope']='Q1';self.assertRaises(ValueError,self.record,sub,bad)

    def test_expert_like_external_review_and_calibration(self):
        sub=self.submission('external')
        tiers={'A1':'full','A2':'full','A3':'full','A4':'full','D1':'half','D2':'zero','D3':'half','D4':'full',
               'E1':'half','E2':'zero','E3':'half','E4':'zero','C1':'full','C2':'half','C3':'zero','C4':'zero',
               'K1':'full','K2':'full','K3':'full','K4':'half'}
        v=self.all_verdicts();[x.__setitem__('tier',tiers[x['checkpoint_id']]) for x in v]
        rev=self.record(sub,v);s=ev.review_get(rev['id'])['score']
        dims={d['id']:d['earned'] for d in s['scopes'][0]['dimensions']}
        self.assertEqual(dims,{'assumptions':15,'derivation':10,'equilibrium':5,'counterfactual':5,'conclusions':18})
        self.assertAlmostEqual(s['total'],53)
        ev.reference_save(sub['id'],'Economist A',EXPERT,'expert score of own sample')
        cal=ev.calibration(rev['id']);self.assertEqual(len(cal),1);self.assertEqual(cal[0]['max_abs_delta'],0)
        ev.adjudicate(rev['id'],'D2','all','half','Economist A','部分推导有')
        got=ev.review_get(rev['id']);self.assertAlmostEqual(got['final_score']['total'],58);self.assertAlmostEqual(got['score']['total'],53)
        self.assertEqual(next(v for v in got['final_verdicts'] if v['checkpoint_id']=='D2')['adjudicated']['reviewer'],'Economist A')
        row=next(r for r in ev.calibration(rev['id'])[0]['rows'] if r['dimension']=='derivation');self.assertEqual(row['delta_final'],5)
        md=ev.render_markdown(rev['id']);self.assertIn('53',md);self.assertIn('Economist A',md)
        for word in ('假设理解','模型推导','均衡求解','反事实执行','结论解释','满分','一半','零分'):self.assertIn(word,md)
        self.assertRaises(ValueError,ev.reference_save,sub['id'],'X',{'assumptions':16},'over')

    def test_questions_mode_weights_status_and_pass(self):
        basis=Basis.questions_basis(self);sub=self.submission()
        rubric=self.rubric;verdicts=[]
        def applicable(scope,dim,c):
            if scope=='common':return 'common' in c['scopes']
            q=next(q for q in basis['questions'] if q['id']==scope);return 'question' in c['scopes'] and dim in q['dimensions']
        for scope in ('common','Q1','Q2','Q3'):  # §D.1.4 Q4 is background and has no checkpoints.
            for dim,c in checkpoints(rubric):
                if applicable(scope,dim,c):
                    tier='zero' if scope=='Q2' else 'full'
                    verdicts.append({'checkpoint_id':c['id'],'scope':scope,'tier':tier,'evidence':['res:baseline','run:1'],'finding':'','severity':'none','repair':'','targets':[]})
        status=[{'scope':q,'status':'complete','note':''} for q in ('Q1','Q3','Q4')]+[{'scope':'Q2','status':'not_started','note':'未执行'}]
        conclusions=[{'conclusion_id':'Q1C1','direction':'consistent','ranking':'inconsistent','magnitude':'na','evidence':['run:1'],'note':'东西排序不同'}]
        rev=ev.review_record(sub['id'],basis,0,verdicts,conclusions,status,{'actor':'R','model':'m','session':'s'})
        s=ev.review_get(rev['id'])['score']
        self.assertAlmostEqual(s['total'],0.3*100+0.7*(0.4*100+0.4*0+0.2*100))   # 72
        self.assertFalse(s['passed']);self.assertTrue(any('Q2' in r for r in s['reasons']))
        self.assertEqual(next(x for x in s['scopes'] if x['scope']=='Q2')['status'],'not_started')
        self.assertFalse(s['blocking'])                                                  # ranking mismatch is not blocking
        conclusions[0]['direction']='inconsistent'
        rev=ev.review_record(sub['id'],basis,0,verdicts,conclusions,status,{'actor':'R','model':'m','session':'s'})
        self.assertTrue(any(b.get('conclusion_id')=='Q1C1' for b in ev.review_get(rev['id'])['score']['blocking']))
        self.assertEqual(ev.calibration(rev['id']),[])
        # common applicable checkpoints exclude question-only ones
        common={v['checkpoint_id'] for v in verdicts if v['scope']=='common'}
        self.assertNotIn('C2',common);self.assertNotIn('K1',common);self.assertIn('C1',common)

    def test_gates_and_blocking_severity(self):
        sub=self.submission();v=self.all_verdicts(evidence=('res:baseline','run:1'))
        rev=self.record(sub,v)
        s=ev.review_get(rev['id'],gates={'derivation':False,'residuals':None})['score']
        self.assertFalse(s['passed']);self.assertEqual(s['gates'],{'derivation':False,'residuals':None})
        v[0]['severity']='blocking';rev=self.record(sub,v)
        self.assertFalse(ev.review_get(rev['id'])['score']['passed'])

    def test_staleness_on_basis_change(self):
        basis=Basis.questions_basis(self);ev.basis_save(self.pid,basis,0,'A','p');ev.basis_confirm(self.pid,1,'E','ok')
        sub=self.submission();b=ev.basis_get(self.pid)
        rev=ev.review_record(sub['id'],b['document'],b['revision'],[],[],[],{'actor':'R','model':'m','session':'s'})
        self.assertFalse(ev.review_get(rev['id'])['stale'])
        basis['notes']='x';ev.basis_save(self.pid,basis,1,'A','edit')
        self.assertTrue(ev.review_get(rev['id'])['stale'])
        self.assertEqual(ev.review_list(self.pid)[0]['id'],rev['id'])

    def test_evidence_records(self):
        a=ev.evidence_save(self.pid,'residual','基准残差',{'status':'pass'},'d1');b=ev.evidence_save(self.pid,'trace','单点',{'rows':[]},'d2')
        self.assertEqual(ev.evidence_get(a)['payload'],{'status':'pass'})
        self.assertEqual([e['id'] for e in ev.evidence_list(self.pid)],[b,a]);self.assertEqual([e['id'] for e in ev.evidence_list(self.pid,'residual')],[a])
        self.assertRaises(ValueError,ev.evidence_save,self.pid,'text','x',{},'d')


if __name__=='__main__':unittest.main()
