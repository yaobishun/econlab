"""P4 integration: result-oriented study controller with a mocked agent, real host runs and evidence,
independent review on result_v1, researcher confirmation and sign-off, knowledge write-back, API."""
import copy,functools,json,sys,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
sys.path.insert(0,str(Path(__file__).resolve().parent))
import catalog,store,evaluation,evaluation_agent
import result_study as rs,result_agent
from test_evaluation_p21_workflow import Base
from test_result_study import chain,GOOD,BAD,subprocess_executor


def study_answer(geo,orig):
    src=[{'alias':'b','scenario':'base'},{'alias':'s','scenario':'ext'}]
    return {'model':{'origin':'new','name':'三地区 Armington（劳动力不流动）','summary':'产地区分的 CES 需求，劳动不流动','method_id':'','source_paper_id':'',
             'changes':[{'aspect':'mobility','original':'国内劳动力自由流动','alternative':'劳动力不流动','why':'检验结论是否依赖迁移'}],
             'input_assets':[geo],'comparability_note':'福利用实际工资衡量'},
        'scenarios':[{'id':'base','label':'基准','parameters_json':'{"tau":1.5,"sigma":5}'},{'id':'ext','label':'外部贸易成本下降','parameters_json':'{"tau":1.2,"sigma":5}'}],
        'variants':[{'id':'s3','label':'σ=3','parameters_json':'{"sigma":3}'}],
        'indicators':[{'id':'dW','label':'各地区福利变化','unit':'%','definition':'实际工资变化率','comparability':'same','note':'',
            'alt_sources':src,'alt_expr':'100*(s.U/b.U-1)','original_sources':[{'alias':'g','ref':'asset:'+orig}],'original_define':[],'original_expr':'g.dV',
            'paper_value':None,'paper_value_ref':''}],
        'cards':[{'question_id':'Q1','title':'外部自由化','weight':60,'core':True,'object':'三地区','shock':'外部贸易成本下降 20%','scenarios':['ext'],'indicators':['dW'],
                  'conclusions':[{'id':'Q1C1','statement':'两国福利上升','weight':100,'target':'direction','paper_ref':'表 1',
                                  'claims':[{'id':'all','label':'全部地区','expr':'dW','expect':'positive','reduce':'all','min_share':0,'tolerance':0}]}]},
                 {'question_id':'Q2','title':'内部自由化','weight':40,'core':True,'object':'三地区','shock':'内部贸易成本下降','scenarios':[],'indicators':[],'conclusions':[]}],
        'notes':'Q2 需要国内地区结构，本模型未开展'}


CASES={'residual_cases':[{'id':'base_eq','label':'基准均衡','steps':['t2','t4'],
        'bindings':[{'symbol':s,'expr':'b.'+s,'axes':[]} for s in ('w','L','A','d','pi','sigma')],'scalars':[],'masks':[],
        'sources':[{'alias':'b','scenario':'base','variant':''}]}],'notes':''}
ANALYSIS={'questions':[{'question_id':'Q1','mechanism':'贸易成本下降使价格指数下降','applicability':'三地区','assumptions':'σ=3 时仍成立','comparison':'方向与原文一致'}],
          'summary':'外部自由化提高各地区福利','applicability':'劳动力不流动的多地区贸易','boundary':'σ 在 3–5 内方向不变'}


class ResultFlow(Base):
    def setUp(self):
        super().setUp();rs.init()
        try:evaluation.rubric_get('result_v1')
        except ValueError:evaluation.rubric_save(json.loads((Path(__file__).with_name('fixture_result_rubric.json')).read_text(encoding='utf-8')),'EconLab','seed')
        geo={'A':[1.0,1.2,0.9],'L':[1.0,0.8,1.3],'dist':[[1,1.5,2.0],[1.5,1,1.2],[2.0,1.2,1]]}
        self.geo=catalog.add_asset(self.pid,'geo.json',json.dumps(geo).encode(),'data')
        self.ref=catalog.add_asset(self.pid,'answer_key.json',json.dumps({'dV':[0.4,0.3,0.2]}).encode(),'reference')
        self.confirmed_basis();self.calls.clear()
        self.sid=rs.create(self.pid,'Armington 试点','研究员')['id']
        run=rs.run;self.run_patch=patch.object(rs,'run',functools.partial(run,executor=subprocess_executor));self.run_patch.start();self.addCleanup(self.run_patch.stop)

    def code_map(self,prompt):
        line=next(n for n,l in enumerate(GOOD.splitlines(),1) if 'sales=' in l)
        return {'entries':[{'step_id':'t4','file':'solver.py','start':line,'end':line+1,'note':'sales 对应 Σ π_ni w_n L_n'}],'notes':''}

    def reviewer(self,tier='full'):
        def answer(prompt):
            b=rs.review_basis(self.sid,rs.get(self.sid)['revision'])['basis'];rubric=evaluation.rubric_get('result_v1')
            ids=['prov','cmp:indicators','cmp:Q1C1','res:base_eq','run:base:base','run:ext:base','map:t4','chain:coverage','rob','analysis:Q1']
            v=[{'checkpoint_id':c['id'],'scope':scope,'tier':tier,'evidence':ids,'finding':'ok','severity':'none','repair':'' if tier=='full' else '补充','targets':[] if tier=='full' else ['code:solver','analysis:Q1']}
               for d,c,scope in result_agent.applicable(rubric,b)]
            return {'summary':'ok','verdicts':v,'conclusions':[{'conclusion_id':'Q1C1','direction':'consistent','ranking':'na','magnitude':'na','evidence':['cmp:Q1C1'],'note':''}],
                    'scope_status':[{'scope':'Q1','status':'complete','note':''},{'scope':'Q2','status':'not_started','note':'未开展'}]}
        return answer

    def to_confirmation(self):
        answers=[study_answer(self.geo['id'],self.ref['id']),chain(),{'code':GOOD,'notes':'Armington'},CASES,self.code_map,ANALYSIS]
        with self.agent(answers):out=result_agent.stage(self.job(),self.pid,self.sid)
        return out

    def test_controller_runs_to_confirmation_then_review_and_signoff(self):
        out=self.to_confirmation()
        self.assertEqual(out['status'],'awaiting_review');self.assertIn('确认',out['stage'])
        kinds=[c['kind'] for c in self.calls];self.assertEqual(kinds,['result_study','result_derivation','result_solver','result_residuals','result_code_map','result_analysis'])
        self.assertTrue(all(c['session'][0] in ('result_author_v2','result_code_map') for c in self.calls))
        # The authoring agent never receives the reference answer file or the author's code.
        self.assertNotIn(self.ref['id']+'"', self.calls[2]['prompt']);self.assertIn('data/geo.json',self.calls[2]['prompt'])
        g=rs.gates(self.sid);self.assertEqual(g,{'non_original':True,'alt_derivation':True,'alt_residuals':True,'runs':True})
        self.assertIn('结果导向研究方案待确认',[x['label'] for x in evaluation_agent.todo(self.pid)])
        view=rs.get(self.sid);rs.confirm(self.sid,view['revision'],'研究员','试点方案可以')
        with self.agent([self.reviewer()]):out=result_agent.stage(self.job(),self.pid,self.sid)
        self.assertEqual(self.calls[-1]['session'][0],'audit_outcome');self.assertIn('达标',out['stage'])
        rv=evaluation.review_get(out['review_id'],gates=rs.gates(self.sid))
        s=rv['final_score'];self.assertEqual(s['kind'],'result')
        self.assertAlmostEqual(s['total'],60.0,places=6)            # Q2 (40 %) not started keeps its weight
        self.assertFalse(s['passed']);self.assertTrue(any('Q2' in r for r in s['reasons']))
        self.assertIsNone(evaluation_agent.signed_off(self.pid))      # the process track is unaffected
        detail=evaluation_agent.review_detail(self.pid,out['review_id'])
        self.assertEqual(detail['track'],'result');self.assertTrue(detail['current_state'])
        self.assertIn('Q1:Q1C1',{v['scope'] for v in detail['review']['final_verdicts']})
        # Researcher rules Q2 out of scope for this pilot: the 40 % stays, so the study cannot pass.
        self.assertRaises(ValueError,result_agent.signoff,self.pid,out['review_id'],'accept','研究员','')
        md=evaluation.render_markdown(out['review_id'],gates=detail['gates'],companion=detail['companion'])
        self.assertIn('# 结果导向复现评价报告',md);self.assertIn('过程导向评分',md)

    def test_signoff_writes_knowledge(self):
        self.to_confirmation();view=rs.get(self.sid)
        doc=copy.deepcopy(view['document']);doc['cards'][0]['weight']=100;doc['cards'][1]['weight']=0;doc['cards'][1]['core']=False
        rs.save(self.sid,doc,view['revision'],'研究员','Q2 作背景');rs.confirm(self.sid,view['revision']+1,'研究员','ok')
        with self.agent([ANALYSIS,self.reviewer()]):out=result_agent.stage(self.job(),self.pid,self.sid)
        rv=evaluation.review_get(out['review_id'],gates=rs.gates(self.sid));self.assertTrue(rv['final_score']['passed'],rv['final_score']['reasons'])
        d=result_agent.signoff(self.pid,out['review_id'],'accept','研究员','试点通过')
        self.assertEqual(d['review']['signoff']['decision'],'accept')
        k=rs.knowledge_list(paper_id=self.pid);self.assertEqual(len(k),1);self.assertIn('劳动力不流动',k[0]['applicability'])
        card=result_agent.scorecard(self.pid);self.assertAlmostEqual(card['result']['final_total'],100.0,places=6)
        self.assertEqual({q['question_id']:q['result'] and q['result']['status'] for q in card['questions']},{'Q1':'complete','Q2':'background'})
        self.assertIsNone(evaluation.accepted_review(self.pid))      # process acceptance stays separate

    def test_review_findings_trigger_targeted_repair(self):
        self.to_confirmation();view=rs.get(self.sid);rs.confirm(self.sid,view['revision'],'研究员','ok')
        answers=[self.reviewer('half'),{'code':GOOD+'\n# revised\n','notes':'修正'},self.code_map,ANALYSIS,self.reviewer('half'),{'code':GOOD+'\n# again\n','notes':'再修正'},self.code_map,ANALYSIS,self.reviewer('half')]
        with self.agent(answers):out=result_agent.stage(self.job(),self.pid,self.sid)
        self.assertIn('已自动返修 2 轮',out['stage'])
        logs=evaluation.repair_log_list(self.pid);self.assertEqual({x['kind'] for x in logs},{'solver','report'})
        self.assertEqual(rs.get(self.sid)['solver']['revision'],3)

    def test_fake_solver_fails_own_equilibrium(self):
        answers=[study_answer(self.geo['id'],self.ref['id']),chain(),{'code':BAD,'notes':''},CASES,self.code_map,ANALYSIS]
        with self.agent(answers):result_agent.stage(self.job(),self.pid,self.sid)
        self.assertFalse(rs.gates(self.sid)['alt_residuals'])

    def test_sandbox_failure_stops_instead_of_rewriting_solver(self):
        self.run_patch.stop()
        broken=lambda root,cmd,env,t:(_ for _ in ()).throw(RuntimeError('exec failed: windows sandbox: orchestrator_helper_exit_nonzero'))
        with patch.object(rs,'run',functools.partial(rs.run,executor=broken)):
            with self.agent([study_answer(self.geo['id'],self.ref['id']),chain(),{'code':GOOD,'notes':''}]):
                with self.assertRaisesRegex(ValueError,'运行环境故障'):result_agent.stage(self.job(),self.pid,self.sid)
        self.assertEqual([c['kind'] for c in self.calls].count('result_solver'),1)
        self.run_patch.start()

    def test_run_outputs_live_in_run_directory(self):
        self.to_confirmation()
        with store.db() as c:sizes=[r[0] for r in c.execute('SELECT length(result) FROM result_runs')]
        self.assertTrue(sizes and max(sizes)<20000,sizes)
        run=rs.current_runs(self.sid)[('base','')];self.assertIn('U',run['outputs'])
        self.assertEqual(rs.get(self.sid)['runs'][0]['output_names']['pi'],[3,3])
        # Rows written by the first P4 build kept outputs inline; init() moves them out.
        with store.db() as c:
            row=c.execute("SELECT id,result FROM result_runs WHERE scenario='ext' AND variant=''").fetchone()
            old=store.decode(row['result']);old['outputs']=dict(run['outputs'],big=[0.0]*60000);old.pop('output_names',None)
            c.execute('UPDATE result_runs SET result=? WHERE id=?',(store.encode(old),row['id']))
        rs.init()
        with store.db() as c:fixed=store.decode(c.execute('SELECT result FROM result_runs WHERE id=?',(row['id'],)).fetchone()[0])
        self.assertNotIn('outputs',fixed);self.assertIn('U',fixed['output_names'])
        self.assertTrue(rs.gates(self.sid)['runs'])

    def test_evidence_accepts_numpy_scalars(self):
        import numpy as np
        rs.evidence_save(self.sid,'code_map','m',{'n':np.int64(3),'x':np.float64(1.5),'a':np.arange(2),'b':np.bool_(True)},'d')
        row=rs.evidence_list(self.sid,'code_map')[0]['payload'];self.assertEqual(row,{'n':3,'x':1.5,'a':[0,1],'b':True})

    def test_sandbox_drops_proxy_overrides(self):
        import sandbox_runtime
        seen={}
        class Client:
            def rpc(self,method,params,timeout=None):seen.update(params['env']);return {'exitCode':0,'stdout':'','stderr':''}
        cmd=sandbox_runtime.Command.__new__(sandbox_runtime.Command);cmd.client=Client();cmd.root=store.DATA/'runs';cmd.id='x';cmd.stopped=False
        (store.DATA/'runs').mkdir(parents=True,exist_ok=True)
        cmd.execute(['python'],{'HTTPS_PROXY':'http://127.0.0.1:1','http_proxy':'x','KEEP':'1'},10)
        self.assertNotIn('HTTPS_PROXY',seen);self.assertNotIn('http_proxy',seen);self.assertEqual(seen['KEEP'],'1')

    def test_api(self):
        from fastapi.testclient import TestClient
        from app import app
        self.to_confirmation();h={'X-EconLab':'1'}
        with TestClient(app) as c:
            r=c.get('/api/papers/'+self.pid+'/results');self.assertEqual(r.status_code,200,r.text)
            self.assertEqual(r.json()['studies'][0]['id'],self.sid);self.assertIn('scorecard',r.json())
            r=c.get('/api/papers/'+self.pid+'/results/'+self.sid);self.assertEqual(r.status_code,200,r.text)
            d=r.json();self.assertEqual(d['gates']['runs'],True);self.assertTrue(d['evidence']['indicator_compare'])
            self.assertEqual(c.post('/api/papers/'+self.pid+'/results/'+self.sid+'/confirm',headers=h,json={'revision':d['study']['revision'],'reviewer':'','opinion':''}).status_code,400)
            r=c.post('/api/papers/'+self.pid+'/results/'+self.sid+'/confirm',headers=h,json={'revision':d['study']['revision'],'reviewer':'研究员','opinion':'ok'})
            self.assertEqual(r.status_code,200,r.text);self.assertTrue(r.json()['confirmation']['current'])
            r=c.post('/api/papers/'+self.pid+'/results',headers=h,json={'title':'第二个'});self.assertEqual(r.status_code,200,r.text)
            r=c.delete('/api/papers/'+self.pid+'/results/'+r.json()['id'],headers=h);self.assertEqual(r.status_code,200,r.text)
            r=c.post('/api/settings',headers=h,json={'result_allow_new_model':'off'});self.assertEqual(r.status_code,200,r.text)
            self.assertFalse(result_agent.allow_new())
            r=c.get('/api/papers/'+self.pid+'/evaluation');self.assertEqual(r.status_code,200,r.text)
            self.assertFalse(any(s['meta'].get('track')=='result' for s in r.json()['submissions']))


if __name__=='__main__':unittest.main()
