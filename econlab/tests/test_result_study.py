"""Acceptance tests for docs/result-p4.md §E.2 (result_study.py)."""
import copy,json,subprocess,sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import store,catalog,derivation,evaluation as ev
from test_evaluation import Base
from fixture_derivation import step,sym,assumption,check,eq,lemma_lookup

FIXTURE=json.loads((Path(__file__).with_name('fixture_result_rubric.json')).read_text(encoding='utf-8'))
PI='(d[n,i]*w[i]/A[i])**(1-sigma)/Sum((d[n,k]*w[k]/A[k])**(1-sigma),(k,1,N))'

# A small Armington model with immobile labour: the "alternative model" of these tests.
SOLVER=r'''
import json
import numpy as np
def run(request,workdir):
    geo=json.loads((workdir/'data'/'geo.json').read_text(encoding='utf-8'))
    p=request['parameters'];sigma=float(p['sigma']);tau=float(p['tau'])
    A=np.array(geo['A']);L=np.array(geo['L']);dist=np.array(geo['dist'])
    d=np.where(np.eye(len(A))>0,1.0,tau*dist)
    w=np.ones(len(A))
    for _ in range(20000):
        x=(d*(w/A)[None,:])**(1-sigma);pi=x/x.sum(axis=1,keepdims=True)
        sales=(pi*(w*L)[:,None]).sum(axis=0)
        new=w*(sales/(w*L))**0.5;new=new/(new*L).sum()
        if np.max(np.abs(new/w-1))<1e-15:w=new;break
        w=new
    x=(d*(w/A)[None,:])**(1-sigma);pi=x/x.sum(axis=1,keepdims=True)
    P=x.sum(axis=1)**(1/(1-sigma))
    BROKEN
    return {'w':w.tolist(),'L':L.tolist(),'A':A.tolist(),'d':d.tolist(),'pi':pi.tolist(),'P':P.tolist(),'U':(w/P).tolist(),'sigma':sigma}
'''
GOOD=SOLVER.replace('BROKEN','pass')
BAD=SOLVER.replace('BROKEN','w=w*np.array([1.0,1.05,0.97])')


def chain():
    symbols=[sym('n','destination','index','positive_integer',range='N',section='M'),sym('i','source','index','positive_integer',range='N',section='M'),
      sym('k','summation','index','positive_integer',range='N',section='M'),sym('N','regions','size','positive_integer',section='M'),
      sym('sigma','Armington elasticity','parameter','gt_one',section='M'),sym('w','wage',indices=['n'],section='M'),
      sym('L','labour endowment','exogenous',indices=['n'],section='M'),sym('A','productivity','exogenous',indices=['n'],section='M'),
      sym('d','trade cost','exogenous',indices=['n','i'],section='M'),sym('P','price index','definition',indices=['n'],section='M'),
      sym('pi','trade share','definition',indices=['n','i'],section='M')]
    asm=[assumption('A1','preferences','CES over goods differentiated by origin (Armington)',origin='ai_supplement'),
         assumption('A2','mobility','Labour is immobile across regions',origin='ai_supplement')]
    steps=[step('t1','definition','Price index',['A1'],[eq('P[n]','Sum((d[n,k]*w[k]/A[k])**(1-sigma),(k,1,N))**(1/(1-sigma))')],section='M',paper_equation='(M1)',defines=['P']),
      step('t2','definition','Trade share',['A1'],[eq('pi[n,i]',PI)],section='M',paper_equation='(M2)',defines=['pi']),
      step('t3','algebra','Shares sum to one',['t2'],[eq('Sum(pi[n,i],(i,1,N))','1')],[check('identity',uses=['t2'])],section='M',paper_equation='(M3)',operation='sum over sources'),
      step('t4','equilibrium','Goods market clearing',['A2','t2'],[eq('w[i]*L[i]','Sum(pi[n,i]*w[n]*L[n],(n,1,N))')],section='M',paper_equation='(M4)',
           unknowns=['w[n]'],equations=['t2'],numeraire='\\sum_n w_nL_n=1',existence_conditions_latex=['\\sigma>1'])]
    return {'scope':{'sections':['M'],'notes':''},'paper_equations':[{'label':l,'section':'M','latex':'','in_scope':True,'evidence':[]} for l in ('(M1)','(M2)','(M3)','(M4)')],
            'symbols':symbols,'assumptions':asm,'steps':steps,'notes':''}


def subprocess_executor(root,command,env,timeout):
    p=subprocess.run(command,cwd=root,capture_output=True,text=True,timeout=timeout)
    return {'exitCode':p.returncode,'stdout':p.stdout,'stderr':p.stderr}


class StudyBase(Base):
    def setUp(self):
        super().setUp()
        import result_study as rs
        self.rs=rs;rs.init()
        try:ev.rubric_get('result_v1',1)
        except ValueError:
            # Inserted directly so this suite does not depend on task K's rubric validation.
            with store.db() as c:c.execute('INSERT INTO evaluation_rubrics VALUES(?,?,?,?,?,?)',('result_v1',1,store.encode(FIXTURE),'EconLab','test',store.now()))
        geo={'A':[1.0,1.2,0.9],'L':[1.0,0.8,1.3],'dist':[[1,1.5,2.0],[1.5,1,1.2],[2.0,1.2,1]]}
        self.geo=catalog.add_asset(self.pid,'geo.json',json.dumps(geo).encode(),'data')
        self.ref=catalog.add_asset(self.pid,'answer_key.json',json.dumps({'dV':[0.4,0.3,0.2],'dVint':[1.0,0.9,0.5]}).encode(),'reference')
        self.sid=rs.create(self.pid,'Armington 替代模型','Codex')['id']

    def doc(self):
        return {'rubric':{'id':'result_v1','version':1},'source':{'basis_revision':0,'basis_digest':''},
          'model':{'origin':'new','name':'三地区 Armington（劳动力不流动）','summary':'用产地区分的 CES 需求，劳动不流动',
                   'method_id':'','source_paper_id':'',
                   'changes':[{'aspect':'mobility','original':'国内劳动力自由流动','alternative':'劳动力不流动','why':'检验结论是否依赖迁移'},
                              {'aspect':'technology','original':'垄断竞争','alternative':'Armington 完全竞争','why':'替换品种机制'}],
                   'input_assets':[self.geo['id']],'comparability_note':''},
          'scenarios':[{'id':'base','label':'基准','parameters':{'tau':1.5,'sigma':5}},{'id':'ext','label':'贸易成本下降','parameters':{'tau':1.2,'sigma':5}}],
          'variants':[{'id':'s3','label':'σ=3','parameters':{'sigma':3}},{'id':'s8','label':'σ=8','parameters':{'sigma':8}}],
          'indicators':[{'id':'dW','label':'各地区福利变化','unit':'%','definition':'实际工资变化率',
               'alt':{'sources':[{'alias':'b','scenario':'base'},{'alias':'s','scenario':'ext'}],'expr':'100*(s.U/b.U-1)'},
               'original':{'sources':[{'alias':'g','ref':'asset:'+self.ref['id']}],'define':[],'expr':'g.dV'},
               'paper_value':{'value':0.3,'ref':'表 1'},'comparability':'same','note':''},
              {'id':'dW1','label':'地区 1 福利变化','unit':'%','definition':'',
               'alt':{'sources':[{'alias':'b','scenario':'base'},{'alias':'s','scenario':'ext'}],'expr':'100*(s.U[0]/b.U[0]-1)'},
               'original':{'sources':[{'alias':'g','ref':'asset:'+self.ref['id']}],'define':[{'name':'x','expr':'g.dV'}],'expr':'x[0]'},
               'paper_value':None,'comparability':'proxy','note':''}],
          'cards':[{'question_id':'Q1','title':'贸易自由化','weight':100,'core':True,'object':'三地区','shock':'双边贸易成本下降 20%',
                    'scenarios':['ext'],'indicators':['dW','dW1'],
                    'conclusions':[{'id':'Q1C1','statement':'各地区福利上升','weight':100,'target':'direction','paper_ref':'表 1',
                                    'claims':[{'id':'all','label':'全部地区','expr':'dW','expect':'positive','reduce':'all'}]}]}],
          'residual_cases':[{'id':'base_eq','label':'基准均衡','steps':['t2','t4'],'results':[],
               'bindings':[{'symbol':'w','expr':'b.w'},{'symbol':'L','expr':'b.L'},{'symbol':'A','expr':'b.A'},{'symbol':'d','expr':'b.d'},
                           {'symbol':'pi','expr':'b.pi'},{'symbol':'sigma','expr':'b.sigma'}],
               'scalars':{},'masks':[],'tolerance':{'relative':1e-6},'sources':[{'alias':'b','scenario':'base','variant':''}]}],
          'notes':''}

    def ready(self,code=GOOD,doc=None):
        rs=self.rs;view=rs.get(self.sid)
        rs.save(self.sid,doc or self.doc(),view['revision'],'Codex','拟定')
        d=rs.derivation_get(self.sid);rs.derivation_save(self.sid,chain(),d['revision'] if d else 0,'Codex','替代模型推导')
        rs.solver_save(self.sid,code,'Codex','求解器')
        return rs.run(self.sid,executor=subprocess_executor,timeout=120)


class Document(StudyBase):
    def test_save_confirm_history_and_basis(self):
        rs=self.rs
        self.assertEqual(rs.get(self.sid)['revision'],0);self.assertIsNone(rs.current_digest(self.sid))
        v=rs.save(self.sid,self.doc(),0,'Codex','拟定')
        self.assertEqual(v['revision'],1);self.assertRaises(ValueError,rs.save,self.sid,self.doc(),0,'Codex','stale')
        self.assertIsNone(v['confirmation'])
        rs.confirm(self.sid,1,'研究员','可以');self.assertTrue(rs.get(self.sid)['confirmation']['current'])
        self.assertRaises(ValueError,rs.confirm,self.sid,2,'研究员','x')
        got=rs.review_basis(self.sid,1)
        self.assertEqual((got['paper_id'],got['confirmed'],got['digest']),(self.pid,True,rs.current_digest(self.sid)))
        b=got['basis'];self.assertEqual(b['mode'],'questions');self.assertEqual(b['residual_cases'],[])
        q=b['questions'][0];self.assertEqual(q['dimensions'],[d['id'] for d in FIXTURE['dimensions']])
        self.assertEqual(q['conclusions'],[{'id':'Q1C1','statement':'各地区福利上升','weight':100,'target':'direction','paper_ref':'表 1'}])
        self.assertEqual(rs.evaluation_basis(rs.get(self.sid)['document'],['a']),{**b,'questions':[{**q,'dimensions':['a']}]})
        d2=self.doc();d2['notes']='改';rs.save(self.sid,d2,1,'Codex','改')
        self.assertFalse(rs.get(self.sid)['confirmation']['current']);self.assertFalse(rs.review_basis(self.sid,2)['confirmed'])
        self.assertTrue(rs.review_basis(self.sid,1)['confirmed'])
        self.assertEqual([h['revision'] for h in rs.history(self.sid)],[1,2])
        self.assertEqual([s['id'] for s in rs.list(self.pid)],[self.sid])
        self.assertRaises(ValueError,rs.review_basis,'nope',1)

    def test_validation(self):
        rs=self.rs
        def bad(fn):
            d=self.doc();fn(d);return d
        cases=[lambda d:d['model'].update(changes=[]),
               lambda d:d['model'].update(origin='library',method_id='missing'),
               lambda d:d['model'].update(origin='new',method_id='x'),
               lambda d:d['model'].update(input_assets=[self.ref['id']]),
               lambda d:d['model'].update(input_assets=['nope']),
               lambda d:d['cards'][0].update(weight=90),
               lambda d:d['cards'][0].update(scenarios=['nope']),
               lambda d:d['cards'][0].update(indicators=['nope']),
               lambda d:d['cards'][0]['conclusions'][0]['claims'][0].update(expr='dW+unknown_name'),
               lambda d:d['cards'][0]['conclusions'][0]['claims'][0].update(expect='up'),
               lambda d:d['cards'][0]['conclusions'][0].update(weight=50),
               lambda d:d['indicators'][0].update(alt=None),
               lambda d:d['indicators'][0]['alt']['sources'][0].update(scenario='nope'),
               lambda d:d['indicators'][0]['original']['sources'][0].update(ref='file:x'),
               lambda d:d['scenarios'].append({'id':'s3','label':'dup','parameters':{}}),
               lambda d:d.update(scenarios=[]),
               lambda d:d['residual_cases'][0]['sources'][0].update(scenario='nope'),
               lambda d:d['residual_cases'][0]['sources'][0].update(variant='nope'),
               lambda d:d.update(rubric={'id':'nope','version':1}),
               lambda d:d.pop('notes')]
        for n,fn in enumerate(cases):
            with self.subTest(n=n):self.assertRaises(ValueError,rs.save,self.sid,bad(fn),0,'Codex','x')
        ok=self.doc();ok['indicators'][1].update(alt=None,comparability='unavailable');ok['cards'][0]['indicators']=['dW']
        rs.save(self.sid,ok,0,'Codex','ok')

    def test_library_origin_and_delete_cascade(self):
        rs=self.rs
        method=catalog.create_method(self.pid,'QSE 原文模型',{'problem':'x','equations':'e','assumptions':'a'})
        d=self.doc();d['model'].update(origin='library',method_id=method['id'],source_paper_id='')
        rs.save(self.sid,d,0,'Codex','冒用原文方法')
        rs.solver_save(self.sid,GOOD,'Codex','s')
        rs.compute_evidence(self.sid)
        prov=rs.current_evidence(self.sid)['provenance']['payload']
        self.assertEqual(prov['status'],'fail');self.assertEqual({c['id']:c['status'] for c in prov['checks']}['not_source_method'],'fail')
        self.assertFalse(rs.gates(self.sid)['non_original'])
        catalog.delete_paper(self.pid)
        self.assertEqual(rs.list(self.pid),[])
        with store.db() as c:self.assertIsNone(c.execute('SELECT 1 FROM result_study_history WHERE study_id=?',(self.sid,)).fetchone())


class Derivation(StudyBase):
    def test_gate_and_patch(self):
        rs=self.rs;rec=rs.derivation_save(self.sid,chain(),0,'Codex','推导')
        self.assertTrue(rec['gate']['passed'],rec['gate']);self.assertEqual(rec['gate']['unreviewed'],['t4'])
        self.assertTrue(rec['verification']['ignored_issues']);self.assertEqual(rec['verification']['issues'],[])
        broken=copy.deepcopy(chain());broken['steps'][2]['results']=[eq('Sum(pi[n,i],(i,1,N))','2')]
        rec=rs.derivation_save(self.sid,broken,1,'Codex','错误')
        self.assertFalse(rec['gate']['passed']);self.assertIn('t3',[b['step_id'] for b in rec['gate']['blocking']])
        fixed=copy.deepcopy(chain()['steps'][2])
        rec=rs.derivation_patch(self.sid,{'steps_update':[fixed],'steps_add':[],'steps_remove':[],'symbols_upsert':[],'symbols_remove':[],'assumptions_upsert':[],
            'assumptions_remove':[],'paper_equations_upsert':[],'reason':'修正'},2,'Codex','修正')
        self.assertEqual(rec['revision'],3);self.assertTrue(rec['gate']['passed'])
        noeq=copy.deepcopy(chain());noeq['steps']=noeq['steps'][:3];noeq['paper_equations']=noeq['paper_equations'][:3]
        self.assertFalse(rs.derivation_save(self.sid,noeq,3,'Codex','无均衡')['gate']['passed'])
        uncovered=copy.deepcopy(chain());uncovered['paper_equations'].append({'label':'(M5)','section':'M','latex':'','in_scope':True,'evidence':[]})
        self.assertFalse(rs.derivation_save(self.sid,uncovered,4,'Codex','未覆盖')['gate']['passed'])

    def test_apply_patch_is_pure(self):
        doc=chain();before=copy.deepcopy(doc)
        new=derivation.apply_patch(doc,{'steps_remove':['t3'],'reason':'x'})
        self.assertEqual(doc,before);self.assertNotIn('t3',[s['id'] for s in new['steps']])
        self.assertRaises(ValueError,derivation.apply_patch,doc,{'steps_remove':['zz'],'reason':'x'})


class Runs(StudyBase):
    def test_solver_contract(self):
        rs=self.rs
        self.assertRaises(ValueError,rs.solver_save,self.sid,'def main(r,w):\n  return {}\n','Codex','x')
        self.assertRaises(ValueError,rs.solver_save,self.sid,'def run(:\n','Codex','x')
        self.assertEqual(rs.solver_save(self.sid,GOOD,'Codex','s')['revision'],1)

    def test_runs_isolated_and_current(self):
        rs=self.rs;runs=self.ready()
        self.assertEqual(len(runs),6);self.assertTrue(all(r['status']=='passed' for r in runs),[r.get('error') for r in runs])
        self.assertEqual(rs.missing_runs(self.sid),[])
        cur=rs.current_runs(self.sid);self.assertEqual(set(cur),{(s,v) for s in ('base','ext') for v in ('','s3','s8')})
        root=store.DATA/'runs'/cur[('base','')]['id']
        self.assertTrue((root/'data'/'geo.json').is_file());self.assertFalse(any(p.name=='answer_key.json' for p in root.rglob('*')))
        req=json.loads((root/'request.json').read_text(encoding='utf-8'));self.assertEqual(req,{'scenario':'base','variant':'','parameters':{'tau':1.5,'sigma':5}})
        req=json.loads((store.DATA/'runs'/cur[('ext','s3')]['id']/'request.json').read_text(encoding='utf-8'));self.assertEqual(req['parameters'],{'tau':1.2,'sigma':3})
        d=self.doc();d['scenarios'][1]['parameters']['tau']=1.1;rs.save(self.sid,d,rs.get(self.sid)['revision'],'Codex','改冲击')
        self.assertEqual(sorted(rs.missing_runs(self.sid)),[('ext',''),('ext','s3'),('ext','s8')])
        rs.solver_save(self.sid,GOOD+'\n','Codex','新版本');self.assertEqual(len(rs.missing_runs(self.sid)),6)
        failed=rs.run(self.sid,pairs=[('base','')],executor=lambda root,cmd,env,t:{'exitCode':1,'stdout':'','stderr':'boom'})
        self.assertEqual(failed[0]['status'],'failed');self.assertTrue(failed[0]['error'])


class Evidence(StudyBase):
    def test_host_evidence_and_gates(self):
        rs=self.rs;self.ready()
        ids=rs.compute_evidence(self.sid);self.assertTrue(ids)
        ev_=rs.current_evidence(self.sid)
        self.assertEqual(ev_['provenance']['payload']['status'],'pass')
        res=ev_['residual'][0];self.assertFalse(res['stale']);self.assertEqual(res['evidence']['payload']['status'],'pass',res['evidence']['payload'])
        cmp_=ev_['indicator_compare']['payload'];ind={i['id']:i for i in cmp_['indicators']}
        self.assertEqual(ind['dW']['alt']['size'],3);self.assertGreater(ind['dW']['alt']['min'],0);self.assertIsNone(ind['dW']['ratio'])
        self.assertIsNotNone(ind['dW1']['alt']['value']);self.assertAlmostEqual(ind['dW1']['ratio'],ind['dW1']['alt']['value']/0.4)
        self.assertTrue(ind['dW1']['sign_agree'])
        c=cmp_['conclusions'][0];self.assertEqual((c['alt']['status'],c['original']['status'],c['agree']),('consistent','consistent',True))
        rob=ev_['robustness']['payload'];self.assertEqual(rob['conclusions'][0]['total'],2);self.assertEqual(rob['conclusions'][0]['holds'],2)
        self.assertEqual(rob['baseline'],{'Q1C1':'consistent'})
        self.assertEqual(rs.gates(self.sid),{'non_original':True,'alt_derivation':True,'alt_residuals':True,'runs':True})
        digest=rs.state_digest(self.sid)
        eid=rs.evidence_save(self.sid,'code_map','方程—代码映射',{'entries':[]},rs.code_map_digest(self.sid))
        self.assertEqual(rs.current_evidence(self.sid)['code_map']['id'],eid);self.assertNotEqual(rs.state_digest(self.sid),digest)
        rs.solver_save(self.sid,GOOD+'#\n','Codex','改');self.assertIsNone(rs.current_evidence(self.sid)['code_map'])
        self.assertTrue(rs.current_evidence(self.sid)['residual'][0]['stale']);self.assertFalse(rs.gates(self.sid)['runs'])

    def test_fake_solution_fails_own_equilibrium(self):
        rs=self.rs;self.ready(BAD);rs.compute_evidence(self.sid)
        p=rs.current_evidence(self.sid)['residual'][0]['evidence']['payload'];self.assertEqual(p['status'],'fail')
        self.assertFalse(rs.gates(self.sid)['alt_residuals'])

    def test_reversed_shock_is_inconsistent(self):
        rs=self.rs;d=self.doc();d['scenarios'][1]['parameters']['tau']=2.5;self.ready(doc=d);rs.compute_evidence(self.sid)
        c=rs.current_evidence(self.sid)['indicator_compare']['payload']['conclusions'][0]
        self.assertEqual(c['alt']['status'],'inconsistent');self.assertFalse(c['agree'])

    def test_missing_run_reported(self):
        rs=self.rs;rs.save(self.sid,self.doc(),0,'Codex','x');rs.derivation_save(self.sid,chain(),0,'Codex','d');rs.solver_save(self.sid,GOOD,'Codex','s')
        rs.compute_evidence(self.sid)
        p=rs.current_evidence(self.sid)['residual'][0]['evidence']['payload'];self.assertEqual(p['status'],'error');self.assertIn('缺少运行',' '.join(p['errors']))
        self.assertFalse(rs.gates(self.sid)['runs'])

    def test_knowledge(self):
        rs=self.rs;kid=rs.knowledge_save(self.sid,'rv1','三地区贸易','劳动力不流动时结论成立','σ 在 3–8 内方向不变','研究员')
        rows=rs.knowledge_list(paper_id=self.pid);self.assertEqual([r['id'] for r in rows],[kid])
        self.assertRaises(ValueError,rs.knowledge_save,self.sid,'rv1','a','b','c','')


if __name__=='__main__':unittest.main()
