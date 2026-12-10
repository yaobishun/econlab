"""P2.1 integration: deduplicated reading notes, residual gate, foreign data, background questions, conclusion checks,
equation-code map, derivation pre-review, controller scoring stage with repair rounds and researcher sign-off, API."""
import copy,json,shutil,sys,unittest
from pathlib import Path
from unittest.mock import patch
import fitz
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
sys.path.insert(0,str(Path(__file__).resolve().parent))
import catalog,store,derivation,derivation_agent,evaluation,evaluation_agent,workflow
import fixture_derivation as fx
from test_evaluation_workflow import data_file,basis_answer,review_answer
from test_derivation_workflow import empty_patch

SOLVER='''import numpy as np

def trade_shares(w, L, A, d, sigma):
    num = L[None, :] * (d * (w / A)[None, :]) ** (1 - sigma)
    return num / num.sum(1, keepdims=True)

def solve(L, A, d, sigma):
    w = np.ones_like(L)
    for _ in range(500):
        pi = trade_shares(w, L, A, d, sigma)
        w = 0.5 * w + 0.5 * (pi.T @ (w * L)) / L
    return w
'''


class Base(unittest.TestCase):
    def setUp(self):
        self.previous=store.DATA;self.root=store.ROOT/'.local'/'checks'/('evaluation-p21-'+store.uid());store.DATA=self.root
        self.addCleanup(self.cleanup)
        catalog.init();evaluation.init()
        pdf=fitz.open()
        for n in range(4):pdf.new_page().insert_text((40,50),fx.QUOTE+f' page {n+1}.')
        content=pdf.tobytes();pdf.close()
        self.pid=catalog.import_paper('qse-like.pdf',content)[0]['id']
        with store.db() as c:
            c.execute('UPDATE papers SET coverage=? WHERE id=?',(store.encode({'completed':store.now(),'mode':'synthetic_fixture'}),self.pid))
            for n,note in ((1,'batch A'),(2,'batch A'),(3,'batch B'),(4,'batch A')):c.execute('UPDATE pages SET visual_notes=? WHERE paper_id=? AND page=?',(note,self.pid,n))
        for lemma in derivation.lemma_list():
            if lemma['status']=='machine_verified':derivation.lemma_approve(lemma['lemma_id'],lemma['revision'],'Test economist','Checked')
        derivation.save(self.pid,fx.qse_chain(),0,'Test agent','fixture')
        self.asset=catalog.add_asset(self.pid,'equilibrium.json',data_file(),'data')
        self.calls=[]

    def cleanup(self):
        store.DATA=self.previous
        if self.root.resolve().is_relative_to(store.ROOT/'.local'/'checks'):shutil.rmtree(self.root,ignore_errors=True)

    def agent(self,answers):
        queue=list(answers)
        def ask(jid,pid,prompt,schema=None,images=None,kind='analysis',task=None,session=None):
            self.calls.append({'kind':kind,'prompt':prompt,'session':session})
            if not queue:raise AssertionError('unexpected agent call: '+kind)
            # Both roles receive the same synthetic full answer; production filters each role's checkpoints.
            answer=queue[0] if kind=='audit_process' else queue.pop(0)
            return answer(prompt) if callable(answer) else answer
        return patch('engine.ask',side_effect=ask)

    def job(self,kind='evaluation'):
        # One active job per paper: reuse it for every agent turn in a test.
        if not getattr(self,'_job',None):self._job=catalog.job(kind,self.pid)['id']
        return self._job

    def confirmed_basis(self,checks=()):
        with self.agent([basis_answer(self.asset['id'])]):evaluation_agent.propose_basis(self.job(),self.pid,{})
        b=evaluation.basis_get(self.pid);doc=copy.deepcopy(b['document']);doc['conclusion_checks']=list(checks)
        if checks:b=evaluation.basis_save(self.pid,doc,b['revision'],'R','checks')
        evaluation.basis_confirm(self.pid,b['revision'],'Economist','ok')
        return evaluation.basis_get(self.pid)


class Inputs(Base):
    def test_notes_are_sent_once_per_batch(self):
        n=derivation_agent.notes_by_batch(self.pid)
        self.assertEqual(n,[{'pages':'1–2','notes':'batch A'},{'pages':'3','notes':'batch B'},{'pages':'4','notes':'batch A'}])
        rubric=evaluation.rubric_get('process_v2');sub=evaluation_agent.snapshot_internal(self.pid)
        prompt=evaluation_agent.review_prompt(self.pid,rubric,evaluation_agent.single_basis(),sub)
        self.assertEqual(prompt.count('batch A'),2);self.assertNotIn('（截断）',prompt.split('原文页面阅读记录')[1])

    def test_residual_gate_needs_an_evaluated_equation_and_own_data(self):
        b=self.confirmed_basis();doc=copy.deepcopy(b['document'])
        evaluation_agent.compute_evidence(self.pid);self.assertTrue(evaluation_agent.gates(self.pid)['residuals'])
        other=catalog.import_paper('other.pdf',fitz.open().tobytes() if False else self._pdf())[0]['id']
        foreign=catalog.add_asset(other,'x.json',data_file(),'data')
        doc['residual_cases'][0]['sources']=[{'alias':'','ref':'asset:'+foreign['id']}]
        evaluation.basis_save(self.pid,doc,b['revision'],'R','foreign');evaluation_agent.compute_evidence(self.pid)
        p=evaluation_agent.current_evidence(self.pid)['residual'][0]['evidence']['payload']
        self.assertEqual(p['status'],'error');self.assertIn('不属于本论文',p['errors'][0])
        partial={'status':'partial','counts':{'pass':0,'not_evaluable':3}}
        with patch.object(evaluation_agent,'current_evidence',return_value={'residual':[{'evidence':{'payload':partial}}],'trace':[],'conclusion':[]}):
            self.assertFalse(evaluation_agent.gates(self.pid)['residuals'])
        partial['counts']['pass']=1
        with patch.object(evaluation_agent,'current_evidence',return_value={'residual':[{'evidence':{'payload':partial}}],'trace':[],'conclusion':[]}):
            self.assertTrue(evaluation_agent.gates(self.pid)['residuals'])

    def _pdf(self):
        pdf=fitz.open();pdf.new_page().insert_text((40,50),'Another paper for ownership checks.');c=pdf.tobytes();pdf.close();return c

    def test_background_question_is_not_reviewed(self):
        b=self.confirmed_basis();doc=copy.deepcopy(b['document'])
        doc['questions'][1]['weight']=0;doc['questions'][0]['weight']=100;doc['questions'][1]['core']=False
        rubric=evaluation.rubric_get('process_v2')
        self.assertFalse(any(scope=='Q2' for _,_,scope in evaluation_agent.applicable(rubric,doc)))

    def test_derivation_items_replace_free_text_report_derivations(self):
        import reproduction_report
        raw=reproduction_report.raw(self.pid)
        with patch.object(reproduction_report,'raw',return_value={**raw,'document':{**raw['document'],'models':[{'method_id':'m','derivations':[{'title':'old','objective':'x','steps':[]}]}]}}):
            ids={i['id'] for i in evaluation_agent.internal_items(self.pid)}
        self.assertFalse(any(i.startswith('rep:m:') for i in ids));self.assertIn('step:s17',ids)


class HostEvidence(Base):
    def check(self,expect='positive'):
        return {'id':'chk_l','conclusion_id':'Q1C1','label':'人口为正','sources':[{'alias':'g','ref':'asset:'+self.asset['id']}],'define':[],
                'claims':[{'id':'pos','label':'各地人口','expr':'g.L','expect':expect,'reduce':'all','mask':'','tolerance':0}]}

    def test_conclusion_check_evidence_and_item(self):
        self.confirmed_basis([self.check()])
        evaluation_agent.compute_evidence(self.pid)
        ev=evaluation_agent.current_evidence(self.pid)['conclusion'][0]['evidence']['payload']
        self.assertEqual(ev['status'],'consistent');self.assertEqual(ev['claims'][0]['satisfied'],3)
        items={i['id']:i for i in evaluation_agent.internal_items(self.pid)}
        self.assertEqual(items['chk:chk_l']['kind'],'conclusion_check');self.assertTrue(items['chk:chk_l']['host_verified'])
        self.assertIn('方向成立',items['chk:chk_l']['text'])

    def test_code_map_is_cut_from_real_files(self):
        method=catalog.create_method(self.pid,'QSE',{})
        catalog.create_tool(self.pid,method['id'],'solver',{},SOLVER)
        answer={'entries':[{'step_id':'s23','file':next(iter(evaluation_agent._code_files(self.pid)[0])),'start':3,'end':5,'note':'num 对应 L_i (d_ni w_i/A_i)^{1-σ}'},
                           {'step_id':'s25','file':next(iter(evaluation_agent._code_files(self.pid)[0])),'start':9,'end':99,'note':'越界'},
                           {'step_id':'ghost','file':'x.py','start':1,'end':1,'note':''}],'notes':'s24 未找到实现'}
        with self.agent([answer]):evaluation_agent.map_code(self.job(),self.pid)
        self.assertIn('s23',self.calls[0]['prompt']);self.assertIn('   3| def trade_shares',self.calls[0]['prompt'])
        cm=evaluation_agent.current_code_map(self.pid)['evidence']['payload']
        self.assertEqual((cm['ok'],cm['errors'],cm['dropped']),(1,1,['ghost']))
        items={i['id']:i for i in evaluation_agent.internal_items(self.pid)}
        self.assertIn('   3| def trade_shares',items['map:s23']['text']);self.assertEqual(items['map:s23']['kind'],'code_map')
        self.assertNotIn('map:s25',items);self.assertIn('s24 未找到实现',items['map:notes']['text'])
        with self.agent([]):evaluation_agent.map_code(self.job(),self.pid)          # unchanged chain and code: no new agent turn
        tool=catalog.get('paper',self.pid)['tools'][0]
        with store.db() as c:c.execute('UPDATE tools SET code=? WHERE id=?',(SOLVER+'\n# changed\n',tool['id']))
        self.assertTrue(evaluation_agent.current_code_map(self.pid)['stale'])


class PreReview(Base):
    def test_prereview_repairs_serious_findings_then_keeps_advice(self):
        store.set_setting('derivation_prereview','on')
        checkpoints=[];cp=lambda status,stage,**k:checkpoints.append((status,stage)) or {'status':status,'stage':stage,**k}
        s22=fx.find(derivation.get(self.pid)['document'],'s22')
        first={'summary':'s22 缺少理由','items':[{'target':'step:s22','verdict':'issue','severity':'major','finding':'没有说明地价来自土地市场出清','repair':'补出土地市场出清'}]}
        second={'summary':'无阻断问题','items':[{'target':'step:s22','verdict':'issue','severity':'minor','finding':'措辞可改进','repair':''}]}
        repaired=copy.deepcopy(s22);repaired['explanation']+=' 地价由土地市场出清给出。'
        with self.agent([first,empty_patch(steps_update=[repaired]),second]):
            out=derivation_agent.prereview(self.job('derivation'),self.pid,cp)
        kinds=[c['kind'] for c in self.calls];self.assertEqual(kinds,['derivation_prereview','derivation_review_repair','derivation_prereview'])
        self.assertEqual(self.calls[0]['session'][0],'prereview');self.assertNotEqual(self.calls[0]['session'],self.calls[2]['session'])
        self.assertIn('没有说明地价',self.calls[1]['prompt'])
        self.assertEqual(out['summary'],'无阻断问题')
        got=derivation_agent.prereview_get(self.pid);self.assertTrue(got['current']);self.assertEqual(got['round'],2)
        with self.agent([]):derivation_agent.prereview(self.job('derivation'),self.pid,cp)   # same chain: cached, no new call

    def test_stage_runs_prereview_only_when_human_review_remains(self):
        store.set_setting('derivation_prereview','on')
        ok={'summary':'ok','items':[]}
        with self.agent([ok]):state=derivation_agent.run_job(self.job('derivation'),self.pid,{})
        self.assertEqual(state['status'],'awaiting_review');self.assertEqual([c['kind'] for c in self.calls],['derivation_prereview'])
        store.set_setting('derivation_prereview','off');self.calls.clear()
        with self.agent([]):derivation_agent.run_job(self.job('derivation'),self.pid,{})


class ControllerStage(Base):
    def setUp(self):
        super().setUp();self.points=[]
        self.cp=lambda status,stage,**k:self.points.append((status,stage)) or {'status':status,'stage':stage,**k}

    def reviewer(self,tier='full',targets=()):
        def answer(prompt):
            b=evaluation.basis_get(self.pid)['document'];rubric=evaluation.rubric_get('process_v2')
            a=review_answer(rubric,b,['res:base','step:s17'])
            if tier!='full':
                for v in a['verdicts']:
                    if v['checkpoint_id']=='D2':v.update(tier=tier,severity='blocking',repair='补中间步',targets=list(targets))
            return a
        return answer

    def test_basis_must_be_confirmed_first(self):
        with self.agent([basis_answer(self.asset['id'])]):out=evaluation_agent.stage(self.job(),self.pid,self.cp)
        self.assertEqual(out['status'],'awaiting_review');self.assertIn('确认',out['stage'])

    def test_pass_waits_for_signoff_and_signoff_expires_with_state(self):
        self.confirmed_basis()
        with patch.object(evaluation_agent,'gates',return_value={'derivation':True,'residuals':True}):
            with self.agent([self.reviewer()]):out=evaluation_agent.stage(self.job(),self.pid,self.cp)
            self.assertEqual(out['status'],'awaiting_review');self.assertIn('终审',out['stage'])
            self.assertIsNone(evaluation_agent.signed_off(self.pid))
            self.assertTrue(any(t['label'].startswith('复现评分已达标') for t in evaluation_agent.todo(self.pid)))
            evaluation_agent.signoff(self.pid,out['review_id'],'accept','Economist','同意')
            self.assertEqual(evaluation_agent.signed_off(self.pid)['id'],out['review_id'])
            with self.agent([]):self.assertIsNone(evaluation_agent.stage(self.job(),self.pid,self.cp))
            evaluation_agent.compute_evidence(self.pid)                                  # new host evidence = new state
            self.assertIsNone(evaluation_agent.signed_off(self.pid))
            with self.assertRaises(ValueError):evaluation_agent.signoff(self.pid,out['review_id'],'accept','Economist','旧材料')

    def test_failing_review_gets_two_repair_rounds_then_goes_to_researcher(self):
        self.confirmed_basis();self.calls.clear()
        s17=fx.find(derivation.get(self.pid)['document'],'s17')
        def repaired(n):
            s=copy.deepcopy(s17);s['explanation']+=f' 补充第 {n} 轮。';return empty_patch(steps_update=[s])
        answers=[self.reviewer('zero',['step:s17']),repaired(1),self.reviewer('zero',['step:s17']),repaired(2),self.reviewer('zero',['step:s17'])]
        with patch.object(evaluation_agent,'gates',return_value={'derivation':True,'residuals':True}),\
             patch.object(derivation_agent,'stage',return_value=None),self.agent(answers):
            out=evaluation_agent.stage(self.job(),self.pid,self.cp)
        self.assertEqual([c['kind'] for c in self.calls],['audit_process','audit_outcome','derivation_review_repair']*2+['audit_process','audit_outcome'])
        self.assertEqual(out['status'],'awaiting_review');self.assertIn('自动定点返修 2 轮',out['stage'])
        logs=evaluation.repair_log_list(self.pid);self.assertEqual(len(logs),2);self.assertEqual(logs[0]['targets'],['step:s17'])
        with patch.object(evaluation_agent,'gates',return_value={'derivation':True,'residuals':True}),self.agent([]):
            out=evaluation_agent.stage(self.job(),self.pid,self.cp)                  # rounds are spent for this basis
        self.assertEqual(out['status'],'awaiting_review')

    def test_workflow_finish_and_gate_setting(self):
        with patch.object(evaluation_agent,'stage',return_value={'status':'awaiting_review','stage':'x'}) as st,patch.object(workflow,'checkpoint',side_effect=lambda jid,pid,status,stage,**k:{'status':status,'stage':stage}):
            self.assertEqual(workflow._finish('j',self.pid)['status'],'awaiting_review')
            st.return_value=None;self.assertEqual(workflow._finish('j',self.pid)['status'],'complete')
        store.set_setting('evaluation_gate','off');self.assertFalse(evaluation_agent.required())
        with self.agent([]):self.assertIsNone(evaluation_agent.stage(self.job(),self.pid,self.cp))

    def test_api(self):
        from fastapi.testclient import TestClient
        from app import app
        self.confirmed_basis()
        with patch.object(evaluation_agent,'gates',return_value={'derivation':True,'residuals':True}):
            with self.agent([self.reviewer()]):out=evaluation_agent.stage(self.job(),self.pid,self.cp)
            rid=out['review_id'];h={'X-EconLab':'1'}
            with TestClient(app) as c:
                base='/api/papers/'+self.pid+'/evaluation/reviews/'+rid
                r=c.post(base+'/conclusions/adjudicate',headers=h,json={'conclusion_id':'Q1C1','direction':'consistent','ranking':'na','magnitude':'na','reviewer':'E','opinion':'ok'})
                self.assertEqual(r.status_code,200,r.text);self.assertEqual(r.json()['review']['final_conclusions'][0]['adjudicated']['reviewer'],'E')
                r=c.post(base+'/scope/adjudicate',headers=h,json={'scope':'Q1','status':'complete','reviewer':'E','opinion':'ok'});self.assertEqual(r.status_code,200,r.text)
                r=c.post(base+'/adjudicate',headers=h,json={'checkpoint_id':'D2','scope':'Q1','tier':'half','severity':'minor','reviewer':'E','opinion':'x'});self.assertEqual(r.status_code,200,r.text)
                d2=next(v for v in r.json()['review']['final_verdicts'] if v['checkpoint_id']=='D2' and v['scope']=='Q1');self.assertEqual((d2['tier'],d2['severity']),('half','minor'))
                r=c.post(base+'/signoff',headers=h,json={'decision':'return','reviewer':'E','opinion':'补推导'});self.assertEqual(r.status_code,200,r.text)
                self.assertEqual(r.json()['review']['signoff']['decision'],'return')
                self.assertEqual(c.post(base+'/signoff',headers=h,json={'decision':'accept','reviewer':'','opinion':''}).status_code,400)
                r=c.get('/api/papers/'+self.pid+'/todo');self.assertEqual(r.status_code,200,r.text)
                self.assertIsInstance(r.json(),list)
                r=c.get('/api/papers/'+self.pid+'/derivation');self.assertIn('prereview',r.json())
                r=c.post('/api/settings',headers=h,json={'evaluation_gate':'off','derivation_prereview':'off'});self.assertEqual(r.status_code,200,r.text)
                b=c.get('/api/bootstrap').json();self.assertEqual((b['evaluation_gate'],b['derivation_prereview'],b['derivation_gate']),('off','off','on'))
                self.assertFalse(evaluation_agent.required())
                self.assertEqual(c.post('/api/settings',headers=h,json={'evaluation_gate':'maybe'}).status_code,400)


if __name__=='__main__':unittest.main()
