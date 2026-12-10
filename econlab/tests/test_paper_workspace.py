"""Paper-first import, classification concurrency and result-author isolation."""
import copy
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_evaluation import Base
import catalog
import engine
import paper_workspace as workspace
import result_agent
import store
import evaluation_agent
import research_projects


class PaperWorkspace(Base):
    def test_import_has_no_automatic_models_or_tools(self):
        paper = catalog.get('paper', self.pid)
        self.assertEqual(paper['methods'], [])
        self.assertEqual(paper['tools'], [])

    def test_categories_are_multi_select_and_conflicts_preserve_edits(self):
        saved = workspace.save_profile(self.pid, {'categories': ['trade', 'spatial'], 'journal': 'Research journal'}, 0)
        self.assertEqual(saved['categories'], ['trade', 'spatial'])
        with self.assertRaisesRegex(ValueError, 'conflict'):
            workspace.save_profile(self.pid, {'categories': []}, 0)
        self.assertEqual(workspace.profile(self.pid)['journal'], 'Research journal')

    def test_knowledge_import_stops_before_model_extraction(self):
        answer = {
            'title': 'Trade and spatial economics', 'authors': ['Researcher'], 'year': '2026',
            'card': {key: {'text': key, 'evidence': []} for key in workspace.CARD_FIELDS},
            'profile': {'categories': ['trade', 'spatial'], 'features': ['mobility'], 'journal': 'Journal',
                        'model_sources': 'Source paper', 'data_sources': 'Census', 'data_usage': 'Calibration'}}
        job = catalog.job('analysis', self.pid)
        with patch.object(engine, 'ask', side_effect=['Page read', answer]), patch('workflow.plan', side_effect=AssertionError('Must not plan automatically')):
            result = engine.import_workflow(job['id'], self.pid)
        self.assertTrue(result['knowledge_card'])
        paper = catalog.get('paper', self.pid)
        self.assertEqual(paper['methods'], [])
        self.assertEqual(paper['tools'], [])
        self.assertNotIn('equations', paper['card'])
        self.assertEqual(workspace.profile(self.pid)['categories'], ['trade', 'spatial'])

    def test_manual_profile_survives_ai_reading(self):
        workspace.save_profile(self.pid, {'categories': ['trade'], 'journal': 'Manually verified'}, 0)
        paper = catalog.get('paper', self.pid)
        answer = {'title': paper['title'], 'authors': [], 'year': '',
                  'card': {key: {'text': '', 'evidence': []} for key in workspace.CARD_FIELDS},
                  'profile': {'categories': ['spatial'], 'features': [], 'journal': 'AI proposal',
                              'model_sources': '', 'data_sources': '', 'data_usage': ''}}
        workspace.save_knowledge(self.pid, paper['revision'], answer, {'completed': store.now()}, 1)
        self.assertEqual(workspace.profile(self.pid)['categories'], ['trade'])
        self.assertEqual(workspace.profile(self.pid)['journal'], 'Manually verified')

    def test_data_file_cannot_be_uploaded_as_pdf_appendix(self):
        with self.assertRaisesRegex(ValueError, '输入数据'):
            catalog.add_asset(self.pid, 'Grid20.mat', b'example', 'appendix')
        asset = catalog.add_asset(self.pid, 'Grid20.mat', b'example', 'data')
        self.assertEqual(asset['role'], 'data')

    def test_result_author_allowlist_omits_model_and_reading_notes(self):
        paper = catalog.get('paper', self.pid)
        catalog.update('paper', self.pid, {'card': {
            'equations': {'text': 'PRIVATE_EQUATION', 'evidence': []},
            'model_sources': {'text': 'PRIVATE_MODEL', 'evidence': []},
            'findings': {'text': 'Welfare rises', 'evidence': []}}}, paper['revision'], 'test')
        targets = workspace.store.encode(result_agent._author_targets(self.pid))
        self.assertIn('Welfare rises', targets)
        self.assertNotIn('PRIVATE_', targets)
        code = catalog.add_asset(self.pid, 'author.py', b'pass', 'code')
        data = catalog.add_asset(self.pid, 'input.json', b'{"A":[1,2]}', 'data')
        ids = [a['asset_id'] for a in result_agent._data(self.pid)['solver_inputs']]
        self.assertNotIn(code['id'], ids)
        self.assertIn(data['id'], ids)
        self.assertEqual(result_agent._session('study')[0], 'result_author_v2')

    def test_live_output_failure_never_aborts_the_agent_turn(self):
        workspace.save_live_output('deleted-job','text')                    # foreign key fails, silently

    def test_waiting_for_a_busy_session_can_be_cancelled(self):
        import threading
        lock=threading.RLock();held=threading.Event();release=threading.Event()
        def hold():
            with lock:held.set();release.wait(20)
        thread=threading.Thread(target=hold);thread.start();held.wait(5);self.addCleanup(release.set)
        job=catalog.job('derivation',self.pid);catalog.job_update(job['id'],status='cancelled')
        with patch.dict(engine.SESSION_LOCKS,{('busy',self.pid):lock}),self.assertRaisesRegex(ValueError,'cancelled'):
            engine.ask(job['id'],self.pid,'x',session=('busy',self.pid))

    def test_live_output_contains_only_saved_reply(self):
        job = catalog.job('analysis', self.pid)
        catalog.job_update(job['id'], status='running')
        workspace.save_live_output(job['id'], 'Public response')
        self.assertEqual(workspace.activity(self.pid)['live_reply']['text'], 'Public response')
        catalog.job_update(job['id'], status='completed')
        self.assertIsNone(workspace.activity(self.pid)['live_reply'])

    def test_two_reviewers_have_separate_fresh_sessions_and_checkpoint_permissions(self):
        job=catalog.job('evaluation',self.pid)
        calls=[]
        def ask(jid,pid,prompt,schema,**kwargs):
            calls.append({'prompt':prompt,**kwargs})
            return {'summary':'review','verdicts':[
                {'checkpoint_id':'A1','scope':'all','tier':'full'},
                {'checkpoint_id':'K1','scope':'all','tier':'zero'}],
                'conclusions':[{'conclusion_id':kwargs['kind']}],'scope_status':[]}
        need=[{'checkpoint_id':'A1','scope':'all'},{'checkpoint_id':'K1','scope':'all'}]
        submission={'items':[{'id':'theory','kind':'text','text':'ASSUMPTION'},
                             {'id':'run','kind':'run','text':'ACTUAL_RESULT'}]}
        with patch.object(engine,'ask',side_effect=ask):
            result=evaluation_agent.review_two_stages(job['id'],self.pid,{'id':'process_v1'}, {'questions':[]},submission,need)
            evaluation_agent.review_two_stages(job['id'],self.pid,{'id':'process_v1'}, {'questions':[]},submission,need)
        self.assertNotIn('ACTUAL_RESULT',calls[0]['prompt'])
        self.assertIn('ACTUAL_RESULT',calls[1]['prompt'])
        self.assertEqual([c['session'][0] for c in calls],['audit_process','audit_outcome']*2)
        self.assertNotEqual(calls[0]['session'][1],calls[2]['session'][1])
        self.assertEqual(len(result['verdicts']),2)
        self.assertEqual(result['conclusions'],[{'conclusion_id':'audit_outcome'}])

    def test_legacy_study_cannot_resume_in_independent_author_session(self):
        import result_study
        study=result_study.create(self.pid,'Legacy','test')
        with patch.object(result_agent,'_study',return_value={**study,'document':{'model':{}}}):
            with self.assertRaisesRegex(ValueError,'新建结果复现任务'):
                result_agent._require_author_policy(self.pid,study['id'])

    def test_project_baseline_is_immutable_and_plan_is_versioned(self):
        import derivation
        from fixture_derivation import qse_chain
        derivation.save(self.pid,qse_chain(),0,'test','fixture')
        with self.assertRaisesRegex(ValueError,'基础模型版本已变化'):
            research_projects.create(self.pid,'process','How does trade affect location?',model_revision=0)
        project=research_projects.create(self.pid,'process','How does trade affect location?',model_revision=1)
        document={**project['document'],'policy':'Lower trade costs'}
        saved=research_projects.save(project['id'],document,1)
        self.assertEqual(saved['revision'],2)
        self.assertEqual(saved['baseline'],project['baseline'])
        self.assertEqual(saved['execution_status'],'not_started')
        self.assertEqual(len(saved['history']),2)
        with self.assertRaisesRegex(ValueError,'conflict'):
            research_projects.save(project['id'],document,1)
        self.assertTrue(research_projects.candidates()[0]['models'])
        row=research_projects.listing()[0]
        self.assertEqual(row['baseline'],{'paper':project['baseline']['paper']})      # no derivation/code in lists
        self.assertEqual(row['document']['name'],research_projects.get(project['id'])['document']['name'])

    def test_attachment_api_saves_without_starting_agent(self):
        from fastapi.testclient import TestClient
        from app import app
        with patch.object(engine,'submit',side_effect=AssertionError('Unexpected AI task')):
            with TestClient(app) as client:
                response=client.post('/api/papers/'+self.pid+'/assets',headers={'X-EconLab':'1'},
                    data={'role':'data'},files={'file':('new.csv',b'x,y\n1,2','text/csv')})
        self.assertEqual(response.status_code,200,response.text)
        self.assertIsNone(response.json()['job'])
