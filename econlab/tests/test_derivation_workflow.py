"""Integration of the P1 derivation stage: agent turns -> host verification -> gate -> data stage."""
import copy,shutil,sys,unittest
from pathlib import Path
from unittest.mock import patch
import fitz
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import catalog,store,derivation,derivation_agent,experiments,workflow
import fixture_derivation as fx


def empty_patch(**changes):
    return {'steps_update':[],'steps_add':[],'steps_remove':[],'symbols_upsert':[],'symbols_remove':[],'assumptions_upsert':[],'assumptions_remove':[],'paper_equations_upsert':[],'reason':'test',**changes}


class DerivationStage(unittest.TestCase):
    def setUp(self):
        self.previous=store.DATA;self.root=store.ROOT/'.local'/'checks'/('derivation-flow-'+store.uid());store.DATA=self.root
        self.addCleanup(self.cleanup)
        catalog.init()
        pdf=fitz.open();pdf.new_page().insert_text((40,50),fx.QUOTE+' and derivations.');content=pdf.tobytes();pdf.close()
        self.pid=catalog.import_paper('qse-like.pdf',content)[0]['id']
        with store.db() as c:c.execute('UPDATE papers SET coverage=? WHERE id=?',(store.encode({'completed':store.now(),'mode':'synthetic_fixture'}),self.pid))
        for lemma in derivation.lemma_list():
            if lemma['status']=='machine_verified':derivation.lemma_approve(lemma['lemma_id'],lemma['revision'],'Test economist','Checked')
        self.job=catalog.job('derivation',self.pid)
        self.prompts=[]
        store.set_setting('derivation_prereview','off')   # the independent pre-review has its own tests (test_evaluation_p21_workflow)

    def cleanup(self):
        store.DATA=self.previous
        if self.root.resolve().is_relative_to(store.ROOT/'.local'/'checks'):shutil.rmtree(self.root,ignore_errors=True)

    def agent(self,answers):
        """Scripted Codex: returns the queued answers in order and records each prompt."""
        queue=list(answers)
        def ask(jid,pid,prompt,schema=None,images=None,kind='analysis',task=None,session=None):
            self.prompts.append((kind,prompt,[i['page'] for i in images or []]))
            if not queue:raise AssertionError('unexpected agent call: '+kind)
            return queue.pop(0)
        return patch('engine.ask',side_effect=ask)

    def scope_answer(self):
        doc=fx.qse_chain()
        return {**{k:doc[k] for k in ('scope','paper_equations','symbols','assumptions','notes')},'section_pages':[{'section':'3','pages':[1]}]}

    def run_stage(self,answers):
        with self.agent(answers):return derivation_agent.run_job(self.job['id'],self.pid,{})

    def test_stage_builds_verifies_repairs_and_waits_for_human_review(self):
        steps=fx.qse_chain()['steps'];wrong=copy.deepcopy(steps)
        fx.find({'steps':wrong},'s22')['results'][0]['rhs']='1/alpha*w[n]*L[n]/H[n]'
        fixed=fx.find({'steps':steps},'s22')
        state=self.run_stage([self.scope_answer(),empty_patch(steps_add=wrong),empty_patch(steps_update=[fixed])])
        kinds=[k for k,_,_ in self.prompts]
        self.assertEqual(kinds,['derivation_scope','derivation_section','derivation_repair'])
        self.assertEqual(self.prompts[1][2],[1])                       # section pages are sent as images
        self.assertIn('s22',self.prompts[2][1]);self.assertIn('fail',self.prompts[2][1])   # repair names the failing step and check
        self.assertEqual(state['status'],'awaiting_review')
        gate=derivation.gate(self.pid)
        self.assertEqual({i['step_id'] for i in gate['blocking']},{'s23','s25'})
        self.assertFalse(derivation_agent.summary(self.pid)['passed'])
        record=derivation.get(self.pid)
        for sid in ('s23','s25'):derivation.review_step(self.pid,sid,record['revision'],'Test economist','accept','Matches the paper')
        self.assertTrue(derivation_agent.summary(self.pid)['passed'])
        state=self.run_stage([])                                         # resumes: no new agent turns once the gate passes
        self.assertEqual(state['status'],'preparing')

    def test_unfixed_failures_block_with_counterexamples(self):
        wrong=fx.qse_chain()['steps'];fx.find({'steps':wrong},'s11')['results'][0]['rhs']='sigma*A[i]*F'
        bad=fx.find({'steps':copy.deepcopy(wrong)},'s11')
        state=self.run_stage([self.scope_answer(),empty_patch(steps_add=wrong),empty_patch(steps_update=[bad])])
        # The second repair round is skipped because the blocking set did not change.
        self.assertEqual([k for k,_,_ in self.prompts],['derivation_scope','derivation_section','derivation_repair'])
        self.assertEqual(state['status'],'blocked')
        self.assertTrue(any('s11' in g for g in state['gaps']))

    def test_assumptions_awaiting_review_are_not_sent_back_for_repair(self):
        scope=self.scope_answer()
        scope['assumptions'].append(fx.assumption('A9','markets','Domestic trade is free',[fx.eq('d[n,n]','1')],origin='ai_supplement'))
        state=self.run_stage([scope,empty_patch(steps_add=fx.qse_chain()['steps'])])
        self.assertEqual([k for k,_,_ in self.prompts],['derivation_scope','derivation_section'])   # no repair turn
        self.assertEqual(state['status'],'awaiting_review')
        self.assertIn('A9',{i['step_id'] for i in derivation.gate(self.pid)['blocking']})

    def test_researcher_scope_overrides_agent_scope(self):
        derivation_agent.set_scope(self.pid,['3'],'Main text model only')
        answer=self.scope_answer();answer['scope']={'sections':['3','4'],'notes':'agent guess'}
        self.run_stage([answer,empty_patch(steps_add=fx.qse_chain()['steps'])])
        self.assertIn('研究员已确定推导范围',self.prompts[0][1])
        self.assertEqual(derivation.get(self.pid)['document']['scope']['sections'],['3'])
        with self.assertRaises(ValueError):derivation_agent.set_scope(self.pid,[],'')

    def test_patch_contract_errors_are_sent_back_once(self):
        steps=fx.qse_chain()['steps']
        broken=empty_patch(steps_update=[{**steps[0],'id':'missing-step'}])
        self.run_stage([self.scope_answer(),broken,empty_patch(steps_add=steps)])
        self.assertEqual([k for k,_,_ in self.prompts],['derivation_scope','derivation_section','derivation_section'])
        self.assertIn('宿主拒绝了上次提交',self.prompts[2][1])

    def test_gate_controls_eligibility_and_can_be_disabled(self):
        self.assertTrue(derivation_agent.required())
        self.assertFalse(derivation_agent.satisfied(self.pid))
        store.set_setting('derivation_gate','off')
        self.assertTrue(derivation_agent.satisfied(self.pid))

    def test_api_routes(self):
        from fastapi.testclient import TestClient
        from app import app
        derivation.save(self.pid,fx.qse_chain(),0,'Test agent','fixture')
        h={'X-EconLab':'1'}
        with TestClient(app) as c:
            r=c.get('/api/papers/'+self.pid+'/derivation');self.assertEqual(r.status_code,200,r.text)
            body=r.json();self.assertEqual(body['record']['revision'],1);self.assertFalse(body['summary']['passed']);self.assertEqual(len(body['lemmas']),3)
            md=c.get('/api/papers/'+self.pid+'/derivation/export.md');self.assertEqual(md.status_code,200);self.assertIn('$$',md.text)
            r=c.post('/api/papers/'+self.pid+'/derivation/steps/s23/review',headers=h,json={'revision':1,'reviewer':'Economist','decision':'accept','opinion':'ok'})
            self.assertEqual(r.status_code,200,r.text)
            self.assertEqual(r.json()['record']['verification']['steps']['s23']['effective_status'],'reviewed')
            self.assertEqual(c.post('/api/papers/'+self.pid+'/derivation/steps/s17/review',headers=h,json={'revision':1,'reviewer':'E','decision':'accept','opinion':'x'}).status_code,400)
            self.assertEqual(c.post('/api/papers/'+self.pid+'/derivation/scope',headers=h,json={'sections':['3','4','5.1']}).status_code,200)
            self.assertEqual(c.post('/api/papers/'+self.pid+'/derivation/run',headers=h,json={'bogus':True}).status_code,400)
            self.assertEqual(c.get('/api/records/paper/'+self.pid).json()['derivation']['revision'],1)
            self.assertEqual(c.post('/api/lemmas/frechet_max/approve',headers=h,json={'revision':1,'reviewer':'E','opinion':'again'}).status_code,400)


class WorkflowGate(unittest.TestCase):
    """The data stage never starts while the derivation gate is closed."""
    def setUp(self):
        self.previous=store.DATA;self.root=store.ROOT/'.local'/'checks'/('derivation-gate-'+store.uid());store.DATA=self.root
        self.addCleanup(lambda:(setattr(store,'DATA',self.previous),shutil.rmtree(self.root,ignore_errors=True)))
        catalog.init()
        pdf=fitz.open();pdf.new_page().insert_text((40,50),fx.QUOTE);content=pdf.tobytes();pdf.close()
        self.pid=catalog.import_paper('gate.pdf',content)[0]['id']
        with store.db() as c:c.execute('UPDATE papers SET coverage=? WHERE id=?',(store.encode({'completed':store.now(),'mode':'synthetic_fixture'}),self.pid))

    def test_run_stops_at_derivation_stage_before_any_experiment_work(self):
        job=catalog.job('paper_workflow',self.pid)
        stopped={'status':'awaiting_review','stage':'derivation'}
        with patch('workflow.plan') as plan,patch.object(experiments,'raw',return_value={'revision':1,'document':{'appendices':[],'experiments':[]}}),\
             patch.object(experiments,'appendix_bindings',return_value=[]),patch.object(experiments,'separate_legacy_design'),\
             patch.object(derivation_agent,'stage',return_value=stopped) as stage,patch.object(experiments,'summary') as summary:
            self.assertEqual(workflow.run(job['id'],self.pid,{}),stopped)
        stage.assert_called_once();summary.assert_not_called();plan.assert_not_called()


if __name__=='__main__':unittest.main()
