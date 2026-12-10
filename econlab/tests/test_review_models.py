"""Integration of the second-model reviewer: routing, isolation, pause/resume, records. No real model is called."""
import copy,json,os,shutil,sys,unittest
from pathlib import Path
from unittest.mock import patch
import pymupdf
sys.path.insert(0,str(Path(__file__).resolve().parents[1]));sys.path.insert(0,str(Path(__file__).resolve().parent))
import store,catalog,engine,derivation,process_analysis as analysis,process_agent,review_models,gemini_cli,automation,workflow
import fixture_derivation as fx
from test_process_analysis import readable,accepted


def targets_in(prompt):return json.loads(prompt.split('本批必须覆盖的对象：')[1].split('\n完整审核材料：')[0])


class Reviewer(unittest.TestCase):
    def setUp(self):
        self.previous=store.DATA;self.root=store.ROOT/'.local'/'checks'/('reviewer-'+store.uid());store.DATA=self.root;self.addCleanup(self.cleanup)
        catalog.init();analysis.init();store.set_setting('process_framework','on');store.set_setting('review_provider','gemini')
        pdf=pymupdf.open();pdf.new_page().insert_text((40,50),fx.QUOTE);content=pdf.tobytes();pdf.close()
        self.pid=catalog.import_paper('model.pdf',content)[0]['id'];self.jid=catalog.job('process_analysis',self.pid)['id']
        self.record=derivation.save(self.pid,fx.qse_chain(),0,'test','fixture')
        self.saved=analysis.save(self.pid,readable(self.record['document']),self.record['digest'],0,'test','model description')
        self.calls=[];self.opens=True;self.codex=patch.object(engine,'ask',side_effect=AssertionError('review must not fall back to Codex'));self.codex.start();self.addCleanup(self.codex.stop)

    def cleanup(self):
        store.DATA=self.previous
        if self.root.resolve().is_relative_to(store.ROOT/'.local'/'checks'):shutil.rmtree(self.root,ignore_errors=True)

    def gemini(self,fail=None):
        def ask(prompt,schema,images=None,model=None,check=None,on_text=None,timeout=1800,deny_roots=()):
            self.calls.append({'prompt':prompt,'images':images,'model':model,'deny':deny_roots});check();on_text('部分')
            if fail:fail(len(self.calls))
            return {'answer':{'summary':'已逐项核对','items':[accepted(t) for t in targets_in(prompt)]},'model':model,'usage':{'total_tokens':1},'seconds':1.0,'tools':[],'pages_opened':[i['page'] for i in images or []] if self.opens else []}
        return patch.object(gemini_cli,'ask',side_effect=ask)

    def review(self):return process_agent.review(self.jid,self.pid,lambda *a,**k:None)

    def test_process_review_runs_on_gemini_with_pages_and_says_so(self):
        with self.gemini():result=self.review()
        self.assertEqual({i['target'] for i in result['items']},set(analysis.targets(self.record,self.saved)))
        self.assertTrue(result['current']);self.assertEqual(result['reviewer_model'],'Gemini · gemini-4-neon-high');self.assertTrue(result['author_model'].startswith('Codex'));self.assertTrue(result['independent'])
        self.assertTrue(all(c['images'] and c['images'][0]['page']==1 for c in self.calls))
        self.assertTrue(all(str(store.DATA.resolve()) in c['deny'] for c in self.calls))
        self.assertEqual(analysis.review_status(self.pid)['reviewer_model'],result['reviewer_model'])
        # Gemini turns are logged in their own sessions and never reuse or leave a Codex thread id.
        with store.db() as c:rows=c.execute("SELECT scope,thread_id FROM sessions WHERE scope LIKE 'process_reviewer1%'").fetchall()
        self.assertEqual(len(rows),len(self.calls));self.assertTrue(all(r[0].endswith(':gemini') and not r[1] for r in rows))

    def test_quota_pauses_and_resumes_at_the_open_batch(self):
        def fail(n):
            if n==3:raise gemini_cli.GeminiError('quota','weekly limit reached')
        with self.gemini(fail),self.assertRaisesRegex(review_models.ReviewerUnavailable,'额度已用完.*没有改用其他模型'):self.review()
        self.assertEqual(len(self.calls),3);first=[c['prompt'] for c in self.calls];self.calls.clear()
        with self.gemini():self.review()
        self.assertEqual(self.calls[0]['prompt'],first[2]);self.assertFalse({c['prompt'] for c in self.calls}&set(first[:2]))

    def test_reviewed_batches_are_reused_until_the_cycle_ends(self):
        with self.gemini():self.review()
        with store.db() as c:self.assertEqual(c.execute('SELECT count(*) FROM review_batches').fetchone()[0],len(self.calls))
        process_agent.run(self.jid,self.pid,lambda *a,**k:None)
        with store.db() as c:self.assertEqual(c.execute('SELECT count(*) FROM review_batches').fetchone()[0],0)

    def test_a_malformed_answer_is_retried_once_but_account_problems_are_not(self):
        def once(kind,until):
            def fail(n):
                if n<=until:raise gemini_cli.GeminiError(kind,'x')
            return fail
        ask=lambda:review_models.ask(self.jid,self.pid,'本批必须覆盖的对象：[]\n完整审核材料：'+store.uid(),analysis.REVIEW,'process_review',('process_reviewer1',store.uid()))
        with self.gemini(once('protocol',1)):ask()
        self.assertEqual(len(self.calls),2);self.calls.clear()
        with self.gemini(once('isolation',9)),self.assertRaises(review_models.ReviewerUnavailable):ask()
        self.assertEqual(len(self.calls),2);self.calls.clear()
        with self.gemini(once('login',9)),self.assertRaisesRegex(review_models.ReviewerUnavailable,'尚未登录'):ask()
        self.assertEqual(len(self.calls),1)

    def test_an_answer_given_without_looking_at_the_originals_is_rejected(self):
        self.opens=False;page=[{'page':1,'url':'data:image/png;base64,AA=='}]
        with self.gemini(),self.assertRaisesRegex(review_models.ReviewerUnavailable,'没有按要求查看论文原页'):
            review_models.ask(self.jid,self.pid,'本批必须覆盖的对象：[]\n完整审核材料：x',analysis.REVIEW,'process_review',('process_reviewer1','p'),images=page)
        self.assertEqual(len(self.calls),2);self.assertTrue(self.calls[0]['prompt'].startswith('第一步'))
        with store.db() as c:self.assertEqual(c.execute('SELECT count(*) FROM review_batches').fetchone()[0],0)

    def test_invalid_answers_are_never_kept(self):
        def reject(a):raise ValueError('缺项')
        with self.gemini(),self.assertRaises(ValueError):review_models.ask(self.jid,self.pid,'本批必须覆盖的对象：[]\n完整审核材料：x',analysis.REVIEW,'process_review',('process_reviewer1','x'),validate=reject)
        with store.db() as c:self.assertEqual(c.execute('SELECT count(*) FROM review_batches').fetchone()[0],0)

    def test_automatic_check_uses_an_independent_session_for_either_reviewer(self):
        packet={'record':{'evidence':[{'page':1,'quote':'q'},{'page':9,'quote':'q','asset_id':'other-file'}]}}
        # Stored references name the paper's own PDF; references into other files do not point at its pages.
        own=catalog.get('paper',self.pid)['original_asset'];self.assertEqual(review_models.evidence_pages(self.pid,{'a':[{'page':3,'quote':'q','asset_id':own},{'page':4,'quote':'q','asset_id':'x'}]}),[3])
        answer={'decision':'accept','summary':'ok','checks':['逐项核对'],'issues':[]}
        with patch.object(gemini_cli,'ask',side_effect=lambda prompt,schema,**k:(self.calls.append(k),{'answer':answer,'model':k['model'],'pages_opened':[1]})[1]):
            r=automation.inspect(self.jid,self.pid,'method','m1','s1',packet,lambda:'s1')
        self.assertEqual([i['page'] for i in self.calls[0]['images']],[1]);self.assertEqual(r['reviewer_model'],'Gemini · gemini-4-neon-high')
        store.set_setting('review_provider','codex');seen=[]
        def codex(jid,pid,prompt,schema,**k):seen.append(k);return dict(answer)
        with patch.object(engine,'ask',side_effect=codex):
            for stamp in ('s2','s3'):automation.inspect(self.jid,self.pid,'method','m1',stamp,packet,lambda stamp=stamp:stamp)
        self.assertEqual(len({k['session'] for k in seen}),2);self.assertNotIn('paper',{k['session'][0] for k in seen});self.assertNotIn('images',seen[0])

    def test_a_paused_job_says_why_and_the_controller_waits(self):
        with store.db() as c:c.execute('INSERT OR REPLACE INTO paper_controllers VALUES(?,?,?)',(self.pid,store.encode({'status':'deriving','stage':'审核'}),store.now()))
        catalog.job_update(self.jid,status='completed')
        def work(jid,pid):raise review_models.ReviewerUnavailable('login','please sign in')
        with patch.object(engine.POOL,'submit',side_effect=lambda f:f()):job=engine.submit('process_analysis',self.pid,work)
        job=catalog.job_get(job['id']);self.assertEqual(job['status'],'interrupted');self.assertIn('尚未登录',job['error'])
        self.assertEqual(workflow.state(self.pid)['status'],'waiting_account')
        with store.db() as c:c.execute('UPDATE paper_controllers SET state=? WHERE paper_id=?',(store.encode({'status':'awaiting_review','stage':'等研究员'}),self.pid))
        workflow.pause(self.pid,'x');self.assertEqual(workflow.state(self.pid)['status'],'awaiting_review')

    def test_scoring_review_resumes_the_finished_half_and_records_both_models(self):
        import evaluation,evaluation_agent as ea
        sub=ea.snapshot_internal(self.pid);calls=[]
        def ask(prompt,schema,**k):
            calls.append(prompt);self.assertEqual([i['page'] for i in k['images']],[1])
            if len(calls)==2:raise gemini_cli.GeminiError('quota','limit')
            return {'answer':{'summary':'审稿','verdicts':[],'conclusions':[],'scope_status':[]},'model':k['model'],'pages_opened':[1]}
        with patch.object(gemini_cli,'ask',side_effect=ask):
            with self.assertRaises(review_models.ReviewerUnavailable):ea.run_review(self.jid,self.pid,{'submission_id':sub['id'],'basis':'single'})
            out=ea.run_review(self.jid,self.pid,{'submission_id':sub['id'],'basis':'single'})
        self.assertEqual(len(calls),3)
        who=evaluation.review_get(out['review_id'])['reviewer'];self.assertEqual(who['model'],'Gemini · gemini-4-neon-high');self.assertTrue(who['author_model'].startswith('Codex'))
        with store.db() as c:self.assertEqual(c.execute('SELECT count(*) FROM review_batches').fetchone()[0],0)

    def test_explanations_go_out_in_small_batches_and_omissions_are_asked_again(self):
        ids=[s['id'] for s in self.record['document']['steps']][:6];doc=copy.deepcopy(self.saved['document']);done={c['step_id']:c for c in doc['calculations']}
        doc['calculations']=[c for c in doc['calculations'] if c['step_id'] not in ids];analysis.save(self.pid,doc,self.record['digest'],1,'test','drop');batches=[]
        def author(jid,pid,prompt,schema=None,images=None,kind=None,session=None):
            batch=json.loads(prompt.split('数学结果：')[1].split('\n')[0]);batches.append(batch)
            return {'calculations':[done[i] for i in (batch[:-1] if len(batches)==1 else batch)]}
        before=process_agent.estimate(self.pid);self.assertEqual((before['steps'],before['explained']),(len(done),len(done)-6));self.assertEqual(before['author_calls'],2)
        with patch.object(engine,'ask',side_effect=author):process_agent.ensure(self.jid,self.pid,lambda *a,**k:None)
        self.assertEqual(batches,[ids[:4],[ids[3]],ids[4:]]);self.assertEqual(process_agent.estimate(self.pid)['author_calls'],0)

    def test_explanations_wait_for_the_machine_checks(self):
        import derivation_agent
        bad=copy.deepcopy(self.record['document']);step=next(s for s in bad['steps'] if s['checks'] and s['results']);step['results'][0]['rhs']+=' + 1';derivation.save(self.pid,bad,1,'test','break')
        self.assertTrue(derivation_agent.mechanical_failures({**derivation.gate(self.pid),'paper_id':self.pid}))
        with self.assertRaisesRegex(ValueError,'没有通过机器核验'):process_agent.run_job(self.jid,self.pid)

    def test_imported_drafts_fill_gaps_only_and_never_touch_the_chain(self):
        import import_reference_calculations as drafts
        doc=copy.deepcopy(self.saved['document']);step=next(s for s in self.record['document']['steps'] if s['paper_equation']);other=doc['calculations'][-1]['step_id']
        doc['calculations']=[c for c in doc['calculations'] if c['step_id']!=step['id']];analysis.save(self.pid,doc,self.record['digest'],1,'test','drop')
        with store.db() as c:sha=c.execute('SELECT a.sha256 FROM papers p JOIN assets a ON a.id=p.original_asset WHERE p.id=?',(self.pid,)).fetchone()[0]
        one={'label':step['paper_equation'],'original_latex':'x=y','starting_point':'起点','lines':[{'latex':'x=y','reason':'r'}],'conditions':[],'economic_explanation':'e','symbols':[],'gaps':[]}
        path=self.root/'bundle.json';path.write_text(json.dumps({'source_sha256':sha,'equations':[one]}),encoding='utf-8')
        catalog.job_update(self.jid,status='completed');out=drafts.import_bundle(self.pid,path,drafts_only=True)
        self.assertEqual((out['steps'],out['corrected_originals']),(1,[]));self.assertEqual(derivation.get(self.pid)['revision'],1)
        got={c['step_id']:c for c in analysis.get(self.pid)['document']['calculations']};self.assertEqual(got[step['id']]['gaps'],[]);self.assertEqual(got[other],self.saved['document']['calculations'][-1])
        with self.assertRaisesRegex(ValueError,'没有需要'):drafts.import_bundle(self.pid,path,drafts_only=True)

    def test_settings_and_budget_api(self):
        import ai_budget
        from fastapi.testclient import TestClient
        from app import app
        fake=str(Path(__file__).with_name('fake_agy.py'));h={'X-EconLab':'1'}
        with patch.dict(os.environ,{'ECONLAB_AGY_BIN':fake,'FAKE_AGY':'ok'}),patch.object(ai_budget,'codex_limits',return_value=[{'id':'codex-primary','name':'每周额度','window':'weekly','remaining_percent':7.0,'reset_time':None}]),TestClient(app) as c:
            g=c.get('/api/gemini?refresh=true').json();self.assertTrue(g['connected']);self.assertEqual(len(g['models']),2)
            self.assertEqual(c.post('/api/settings',json={'review_provider':'codex','review_model':'gemini-4-carbon-high'},headers=h).status_code,200)
            self.assertEqual(c.get('/api/bootstrap').json()['review_provider'],'codex')
            self.assertEqual(c.post('/api/settings',json={'review_provider':'other'},headers=h).status_code,400);self.assertEqual(c.post('/api/settings',json={'review_model':'nope'},headers=h).status_code,400)
            c.post('/api/settings',json={'review_provider':'gemini'},headers=h)
            b=c.get('/api/papers/'+self.pid+'/ai-budget').json();self.assertEqual(b['low'],['Codex']);self.assertEqual(b['review_model'],'gemini-4-carbon-high');self.assertEqual(b['process']['author_calls'],0);self.assertFalse(b['drafts_available'])
            self.assertEqual(c.post('/api/papers/'+self.pid+'/process-analysis/import-drafts',json={},headers=h).status_code,400)
        with patch.dict(os.environ,{'ECONLAB_AGY_BIN':str(self.root/'none')}):
            with self.assertRaises(ValueError):review_models.configure({'review_provider':'gemini'})


if __name__=='__main__':unittest.main()
