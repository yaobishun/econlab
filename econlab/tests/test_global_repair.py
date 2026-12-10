"""Representation fixes, session recovery and preservation of scientific checks."""
import copy
import queue
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from test_evaluation import Base
from fixture_derivation import qse_chain
import catalog,store,engine,derivation,derivation_agent
from derivation_structure import normalize,missing_dependencies


class GlobalRepair(Base):
    def test_dependency_diagnostics_identify_root_without_rewriting_ids(self):
        document={'steps':[
            {'id':'modelAA_05','title':'labor','section':'3','premises':[]},
            {'id':'city_05','title':'city labor','section':'4','premises':[]},
            {'id':'modelA_06','title':'price','section':'3','premises':['modelA_05']}], 'assumptions':[]}
        before=copy.deepcopy(document)
        issues=missing_dependencies(document)
        self.assertEqual(issues[0]['missing_premise'],'modelA_05')
        self.assertEqual([c['id'] for c in issues[0]['candidates']],['modelAA_05'])
        self.assertEqual(before,document)
    def events(self,text='continued'):
        events=queue.Queue()
        events.put({'method':'item/agentMessage/delta','params':{'turnId':'turn','delta':text}})
        events.put({'method':'turn/completed','params':{'turn':{'id':'turn','status':'completed'}}})
        return events

    def test_normalization_preserves_math_and_maps_unambiguous_sections(self):
        doc=qse_chain();doc['scope']['sections']=['第3节：地区模型']
        for table in ('symbols','steps','paper_equations'):
            for item in doc[table]:item['section']='第3节'
        doc['symbols'][0]['range']='N'
        fixed,changes=normalize(doc)
        self.assertTrue(changes)
        self.assertEqual(fixed['scope'],doc['scope'])
        self.assertEqual(fixed['assumptions'],doc['assumptions'])
        for before,after in zip(doc['steps'],fixed['steps']):
            self.assertEqual(after['section'],'第3节：地区模型')
            self.assertEqual({k:v for k,v in before.items() if k!='section'},{k:v for k,v in after.items() if k!='section'})

    def test_ambiguous_sections_and_unknown_ranges_are_left_for_review(self):
        doc=qse_chain();doc['scope']['sections']=['第3节：模型A','第3节：模型B']
        doc['steps'][0]['section']='第3节'
        doc['symbols'][0].update(role='parameter',domain='positive',range='(0,1)')
        fixed,_=normalize(doc)
        self.assertEqual(fixed['steps'][0]['section'],'第3节')
        self.assertEqual(fixed['symbols'][0]['range'],'(0,1)')

    def test_duplicate_domain_moves_range_to_description(self):
        doc=qse_chain();symbol=doc['symbols'][0]
        symbol.update(role='parameter',domain='unit_interval',range='(0,1)')
        fixed,_=normalize(doc)
        self.assertEqual(fixed['symbols'][0]['range'],'')
        self.assertEqual(fixed['symbols'][0]['domain'],'unit_interval')
        self.assertIn('(0,1)',fixed['symbols'][0]['meaning'])

    def test_active_writer_recovers_only_the_requested_scope(self):
        shared=catalog.session('paper',self.pid)
        catalog.message(shared['id'],'assistant','PRIVATE_TARGET_EQUATIONS')
        scope=('result_author_v2','study')
        local=catalog.session(*scope)
        catalog.save_session(local['id'],'occupied-thread','own summary')
        catalog.message(local['id'],'assistant','OWN_MODEL_CONTEXT')
        job=catalog.job('result_study',self.pid)
        calls=[]
        def begin(prompt,*args,**kwargs):
            calls.append((prompt,kwargs))
            if len(calls)==1:raise RuntimeError('thread occupied-thread already has an active writer')
            return 'fresh-thread','turn',self.events(),'test-model'
        with patch.object(engine.bridge,'begin',side_effect=begin),patch.object(engine.bridge,'interrupt') as interrupt:
            reply=engine.ask(job['id'],self.pid,'Continue own model',session=scope)
        self.assertEqual(reply,'continued')
        self.assertEqual(calls[0][1]['thread_id'],'occupied-thread')
        self.assertNotIn('thread_id',calls[1][1])
        self.assertIn('OWN_MODEL_CONTEXT',calls[1][0])
        self.assertNotIn('PRIVATE_TARGET_EQUATIONS',calls[1][0])
        self.assertEqual(catalog.session(*scope)['thread_id'],'fresh-thread')
        interrupt.assert_not_called()

    def test_other_provider_errors_do_not_fork_a_conversation(self):
        local=catalog.session('paper',self.pid);catalog.save_session(local['id'],'old')
        job=catalog.job('chat',self.pid)
        with patch.object(engine.bridge,'begin',side_effect=RuntimeError('usage limit')) as begin:
            with self.assertRaisesRegex(RuntimeError,'usage limit'):engine.ask(job['id'],self.pid,'Continue')
        self.assertEqual(begin.call_count,1)
        self.assertEqual(catalog.session('paper',self.pid)['thread_id'],'old')

    def test_same_scope_turns_are_serialized(self):
        first_started=threading.Event();second_waiting=threading.Event();release=threading.Event();calls=[]
        jobs=[catalog.job('chat')['id'] for _ in range(2)]
        original=catalog.job_update
        def update(jid,**values):
            if values.get('stage','').startswith('等待同一研究会话'):second_waiting.set()
            return original(jid,**values)
        def ask(*args,**kwargs):
            calls.append(args[0]);first_started.set()
            if len(calls)==1:self.assertTrue(release.wait(5))
            return 'ok'
        with patch.object(engine,'_ask',side_effect=ask),patch.object(catalog,'job_update',side_effect=update),ThreadPoolExecutor(2) as pool:
            one=pool.submit(engine.ask,jobs[0],self.pid,'one')
            self.assertTrue(first_started.wait(3))
            two=pool.submit(engine.ask,jobs[1],self.pid,'two')
            try:
                self.assertTrue(second_waiting.wait(3));self.assertEqual(calls,[jobs[0]])
            finally:release.set()
            self.assertEqual(one.result(timeout=5),'ok');self.assertEqual(two.result(timeout=5),'ok')

    def test_stale_agent_patch_does_not_overwrite_a_new_revision(self):
        doc=qse_chain()
        with patch.object(catalog,'check_evidence',side_effect=lambda pid,refs,*args:refs):
            derivation.save(self.pid,doc,0,'test','first')
            def answer(*args,**kwargs):
                current=derivation.get(self.pid)
                derivation.save(self.pid,current['document'],current['revision'],'Researcher','manual edit')
                return derivation_agent._empty_patch('stale answer')
            with patch.object(engine,'ask',side_effect=answer) as ask:
                with self.assertRaisesRegex(ValueError,'revision_mismatch'):
                    derivation_agent._apply(catalog.job('derivation',self.pid)['id'],self.pid,'repair','derivation_repair','repair')
            self.assertEqual(ask.call_count,1)
            self.assertEqual(derivation.get(self.pid)['actor'],'Researcher')

    def test_aliases_do_not_generate_duplicate_sections(self):
        doc=qse_chain();doc['scope']['sections']=['第3节：地区模型']
        store.set_setting('derivation_prereview','off')
        with store.db() as connection:
            connection.execute('UPDATE papers SET coverage=? WHERE id=?',(store.encode({'completed':store.now()}),self.pid))
        with patch.object(catalog,'check_evidence',side_effect=lambda pid,refs,*args:refs):
            derivation.save(self.pid,doc,0,'test','legacy section labels')
            with patch.object(derivation_agent,'build_section',side_effect=AssertionError('Existing section was rebuilt')),patch.object(derivation_agent,'_machine_repairs',return_value=None):
                derivation_agent.run_job(catalog.job('derivation',self.pid)['id'],self.pid,{})
        current=derivation.get(self.pid)
        self.assertEqual(len(current['document']['steps']),len(doc['steps']))
        self.assertEqual({s['section'] for s in current['document']['steps']},{'第3节：地区模型'})

    def test_global_repair_cannot_hide_an_in_scope_equation(self):
        doc=qse_chain()
        with patch.object(catalog,'check_evidence',side_effect=lambda pid,refs,*args:refs):
            current=derivation.save(self.pid,doc,0,'test','first')
        equation={**doc['paper_equations'][0],'in_scope':False}
        changes={**derivation_agent._empty_patch('hide missing proof'),'paper_equations_upsert':[equation]}
        with patch.object(engine,'ask',return_value=changes):
            with self.assertRaisesRegex(ValueError,'范围外'):
                derivation_agent._apply(catalog.job('derivation',self.pid)['id'],self.pid,'fix','derivation_global_repair','fix')
        self.assertEqual(derivation.get(self.pid)['revision'],current['revision'])
