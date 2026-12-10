"""Behavioral checks for multi-model ownership, complete review and stale approvals."""
import copy,json,shutil,sys,unittest
from pathlib import Path
from unittest.mock import patch
import pymupdf
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import store,catalog,derivation,derivation_agent,process_analysis as analysis,process_agent
import fixture_derivation as fx

def model(document):
    value={k:[] if v['type']=='array' else '' for k,v in analysis.MODEL['properties'].items()}
    value.update(id='regions',title='地区贸易模型',kind='core',plain_intro='研究交通变化如何影响地区人口与工资。',purpose='解释地区人口分布',
        space_time='单国多地区，静态',mechanisms='市场准入与有限土地共同决定空间分布',construction='居民和企业最优化，再施加出清与人口流动条件',
        equilibrium='所有主体决策与土地劳动约束同时成立',step_ids=[s['id'] for s in document['steps']],
        assumption_ids=[a['id'] for a in document['assumptions']],symbol_names=[s['name'] for s in document['symbols']],source_pages=[1])
    return value

def readable(document):
    return {'models':[model(document)],'notes':'test','calculations':[
        {'step_id':s['id'],'starting_point':'按本步目标、约束和前置条件计算。',
         # One worked line; repeating only the final formula is rejected by process_analysis.result_only.
         'lines':[{'latex':r'\text{代入前置条件}\Rightarrow '+s['result_latex'],'reason':'解释此关系使用的条件和计算操作。'}],
         'conditions':['所有除数非零'],'economic_explanation':s['explanation'] or s['title'],
         'symbols':[],'gaps':[]} for s in document['steps']]}

def accepted(target,lines=1):return {'target':target,'verdict':'ok',**{k:True for k in analysis.CRITERIA},'checked_lines':list(range(1,lines+1)) if target.startswith('step:') else [],'recomputed_latex':['x=y'] if target.startswith('step:') else [],'severity':'none','finding':'已逐行核对起点、计算、条件及符号。','repair':''}

class ProcessAnalysis(unittest.TestCase):
    def setUp(self):
        self.previous=store.DATA;self.root=store.ROOT/'.local'/'checks'/('process-analysis-'+store.uid());store.DATA=self.root
        catalog.init();analysis.init();store.set_setting('process_framework','on')
        pdf=pymupdf.open();pdf.new_page().insert_text((40,50),fx.QUOTE);content=pdf.tobytes();pdf.close()
        self.pid=catalog.import_paper('model.pdf',content)[0]['id']
        self.record=derivation.save(self.pid,fx.qse_chain(),0,'test','fixture')
        self.document=readable(self.record['document'])
        self.saved=analysis.save(self.pid,self.document,self.record['digest'],0,'test','model description')
        self.addCleanup(self.cleanup)

    def cleanup(self):
        store.DATA=self.previous
        if self.root.resolve().is_relative_to(store.ROOT/'.local'/'checks'):shutil.rmtree(self.root,ignore_errors=True)

    def test_model_map_cannot_hide_steps_or_misclassify_citations(self):
        missing=copy.deepcopy(self.document);missing['models'][0]['step_ids'].pop()
        with self.assertRaisesRegex(ValueError,'遗漏'):analysis.validate(missing,self.record)
        cited=copy.deepcopy(self.document);cited['models'][0]['kind']='reference'
        with self.assertRaisesRegex(ValueError,'引用'):analysis.validate(cited,self.record)
        duplicate=copy.deepcopy(self.document);child=copy.deepcopy(duplicate['models'][0]);child.update(id='extension',kind='extension',parent_id='regions');duplicate['models'].append(child)
        with self.assertRaisesRegex(ValueError,'唯一归属'):analysis.validate(duplicate,self.record)
        child['step_ids']=[];analysis.validate(duplicate,self.record)

    def test_review_requires_every_step_and_all_five_criteria(self):
        with self.assertRaisesRegex(ValueError,'覆盖'):analysis.validate_review({'summary':'all ok','items':[]},['step:s1'])
        item=accepted('step:s1');item['calculation_complete']=False
        with self.assertRaisesRegex(ValueError,'不能给出通过'):analysis.validate_review({'summary':'ok','items':[item]},['step:s1'])
        with self.assertRaisesRegex(ValueError,'逐行核对'):analysis.validate_review({'summary':'ok','items':[accepted('step:s1')]},['step:s1'],{'step:s1':2})

    def test_prose_edits_invalidate_review_and_preserve_original_checks(self):
        targets=analysis.targets(self.record,self.saved)
        analysis.store_review(self.pid,{'summary':'ok','items':[accepted(t) for t in targets]},self.record,self.saved,1)
        self.assertTrue(analysis.review_status(self.pid)['current'])
        self.assertFalse(any(i['code'].startswith('process_') for i in derivation.gate(self.pid)['blocking']))
        before=derivation.get(self.pid)
        changed=copy.deepcopy(self.document);changed['calculations'][0]['lines'][0]['reason']='修改了公开计算解释'
        analysis.save(self.pid,changed,self.record['digest'],1,'test','prose edit')
        self.assertFalse(analysis.review_status(self.pid)['current'])
        after=derivation.get(self.pid)
        self.assertEqual(before['digest'],after['digest']);self.assertEqual(before['verification'],after['verification'])
        self.assertTrue(any(i['code']=='process_review_pending' for i in after['gate']['blocking']))

    def test_incomplete_math_still_blocks_after_readability_review(self):
        analysis.store_review(self.pid,{'summary':'ok','items':[accepted(t) for t in analysis.targets(self.record,self.saved)]},self.record,self.saved,1)
        self.assertFalse(derivation.gate(self.pid)['passed'])  # fixture still needs the original human/lemma checks
        changed=copy.deepcopy(self.document);changed['calculations'][0]['gaps']=['缺少需求的推导来源']
        saved=analysis.save(self.pid,changed,self.record['digest'],1,'test','gap')
        analysis.store_review(self.pid,{'summary':'ok','items':[accepted(t) for t in analysis.targets(self.record,saved)]},self.record,saved,1)
        self.assertTrue(any(i['code']=='process_incomplete' for i in derivation.gate(self.pid)['blocking']))

    def test_source_revision_and_optimistic_lock(self):
        with self.assertRaisesRegex(ValueError,'conflict'):analysis.save(self.pid,self.document,self.record['digest'],0,'test','stale')
        changed=copy.deepcopy(self.record['document']);changed['notes']+=' updated'
        derivation.save(self.pid,changed,1,'test','source changed')
        self.assertFalse(analysis.get(self.pid)['current'])
        with self.assertRaisesRegex(ValueError,'conflict'):analysis.save(self.pid,self.document,self.record['digest'],1,'test','stale source')

    def test_reviewer_gets_unabridged_calculations_and_symbol_meanings(self):
        source=copy.deepcopy(self.record['document']);source['steps'][0]['explanation']='重要的经济解释。'*400+'END_OF_EXPLANATION'
        source['steps'][0]['intermediate_latex']=['x=y+z','z=x-y']
        record=derivation.save(self.pid,source,1,'test','long explanation')
        material=derivation_agent._prereview_material(self.pid)
        self.assertTrue(material['steps'][0]['explanation'].endswith('END_OF_EXPLANATION'))
        self.assertEqual(material['steps'][0]['intermediate_latex'],['x=y+z','z=x-y'])
        self.assertIn('meaning',material['symbols'][0]);self.assertIn('note',material['symbols'][0])

    def test_fresh_review_batches_cover_all_steps_and_cache_only_current_material(self):
        calls=[]
        def ask(jid,pid,prompt,schema=None,images=None,kind=None,session=None):
            calls.append((prompt,session))
            targets=json.loads(prompt.split('本批必须覆盖的对象：')[1].split('\n完整审核材料：')[0])
            return {'summary':'已逐项核对','items':[accepted(t) for t in targets]}
        with patch('engine.ask',side_effect=ask):
            result=process_agent.review('job',self.pid,lambda *a,**k:None)
            process_agent.review('job',self.pid,lambda *a,**k:None)
        self.assertEqual({i['target'] for i in result['items']},set(analysis.targets(self.record,self.saved)))
        self.assertEqual(len(calls),1+(len(self.record['document']['steps'])+3)//4)
        self.assertEqual(len(set(s for _,s in calls)),len(calls))
        self.assertTrue(all('intermediate_latex' in p for p,_ in calls[1:]))

    def test_export_and_api_use_same_expanded_analysis(self):
        from fastapi.testclient import TestClient
        from app import app
        with TestClient(app) as c:
            response=c.get('/api/papers/'+self.pid+'/derivation')
            self.assertEqual(response.status_code,200,response.text)
            self.assertEqual(response.json()['analysis']['document']['models'][0]['title'],'地区贸易模型')
            markdown=c.get('/api/papers/'+self.pid+'/derivation/export.md').text
            self.assertIn('解释此关系使用的条件和计算操作',markdown)
            self.assertNotIn('原文明示',markdown)

    def test_dependency_aware_reuse_keeps_only_unchanged_calculations(self):
        before=analysis.get(self.pid,self.record)
        self.assertEqual(len(analysis.reusable_calculations(self.record,before)),len(self.document['calculations']))
        changed=copy.deepcopy(self.record['document']);changed['steps'][-1]['explanation']+=' added reasoning'
        updated=derivation.save(self.pid,changed,1,'test','change final step')
        reused=analysis.reusable_calculations(updated,before)
        self.assertNotIn(changed['steps'][-1]['id'],{c['step_id'] for c in reused})
        self.assertTrue(reused)

    def test_scoring_receives_full_calculations_and_invalidates_on_prose_change(self):
        import evaluation_agent
        items=evaluation_agent.internal_items(self.pid)
        body=next(i['text'] for i in items if i['id']=='step:'+self.document['calculations'][0]['step_id'])
        self.assertIn('逐行计算及解释',body)
        self.assertIn('解释此关系使用的条件和计算操作',body)
        before=evaluation_agent.state_digest(self.pid)
        changed=copy.deepcopy(self.document);changed['calculations'][0]['lines'][0]['reason']='修改说明，必须重新审核'
        analysis.save(self.pid,changed,self.record['digest'],1,'test','update explanation')
        self.assertNotEqual(before,evaluation_agent.state_digest(self.pid))

    def test_incomplete_calculation_is_repaired_then_reviewed_again(self):
        target=self.document['calculations'][0]['step_id'];rounds=0;author_calls=[]
        def ask(jid,pid,prompt,schema=None,images=None,kind=None,session=None):
            nonlocal rounds
            if kind=='process_calculation':
                author_calls.append(prompt);self.assertIn('必须展开求导',prompt)
                calc=copy.deepcopy(self.document['calculations'][0]);calc['lines'].append({'latex':'p=mc','reason':'展示一阶条件的具体整理。'})
                return {'calculations':[calc]}
            expected=json.loads(prompt.split('本批必须覆盖的对象：')[1].split('\n完整审核材料：')[0])
            material=json.loads(prompt.split('\n完整审核材料：')[1])
            counts={s['id']:len((s.get('calculation') or {}).get('lines',[])) for s in material['steps']}
            items=[accepted(t,counts.get(t[5:],0)) for t in expected]
            for i in items:
                if i['target']=='step:'+target and not rounds:
                    i.update(verdict='issue',calculation_complete=False,severity='major',finding='缺少求导到一阶条件的计算。',repair='必须展开求导并逐行整理一阶条件。');rounds+=1
            return {'summary':'逐项审核结果','items':items}
        with patch('engine.ask',side_effect=ask):result=process_agent.run('test',self.pid,lambda *a,**k:None)
        self.assertTrue(all(i['verdict']=='ok' for i in result['items']))
        self.assertEqual(len(author_calls),1)
        saved=analysis.get(self.pid);self.assertEqual(saved['revision'],2);self.assertTrue(saved['review']['current'])
        self.assertEqual(saved['document']['calculations'][1:],self.document['calculations'][1:])

    def test_scoring_does_not_crop_equation_derivations(self):
        import evaluation_agent
        text='详细计算。'*1200+'FINAL_CALCULATION'
        item=evaluation_agent._item('step:long','derivation_step','完整计算',text)
        self.assertEqual(item['text'],text)

    def test_zero_repair_setting_and_uncertain_material_do_not_start_author_turns(self):
        import repair_policy
        target='step:'+self.document['calculations'][0]['step_id']
        issue={**accepted(target),'verdict':'issue','math_valid':False,'severity':'major','repair':'补齐计算'}
        repair_policy.save({'max_review_repairs':0})
        with patch.object(process_agent,'review',return_value={'items':[issue]}),patch('engine.ask',side_effect=AssertionError('No author turn allowed')):
            out=process_agent.run('test',self.pid,lambda *a,**k:None)
        self.assertEqual(out['stop_reason'],'达到自动返修上限')
        repair_policy.save({'max_review_repairs':3})
        uncertain={**issue,'verdict':'uncertain','finding':'缺少外部资料'}
        with patch.object(process_agent,'review',return_value={'items':[uncertain]}),patch('engine.ask',side_effect=AssertionError('Wait for material')):
            out=process_agent.run('test',self.pid,lambda *a,**k:None)
        self.assertIn('材料不足',out['stop_reason'])

    def test_model_identification_precedes_section_derivation(self):
        empty=copy.deepcopy(self.record['document']);empty['steps']=[]
        derivation.save(self.pid,empty,1,'test','fresh derivation skeleton')
        order=[]
        def inventory(*args,**kwargs):
            self.assertTrue(kwargs.get('inventory_only'));self.assertFalse(derivation.get(self.pid)['document']['steps']);order.append('models')
        def build(*args,**kwargs):
            self.assertEqual(order,['models']);order.append('equations')
            current=derivation.get(self.pid);derivation.save(self.pid,self.record['document'],current['revision'],'test','section equations')
        def final(*args,**kwargs):self.assertEqual(order,['models','equations']);order.append('detailed review')
        with patch.object(process_agent,'ensure',side_effect=inventory),patch.object(derivation_agent,'build_section',side_effect=build),patch.object(derivation_agent,'_machine_repairs'),patch.object(process_agent,'run',side_effect=final):
            derivation_agent.stage('test',self.pid,lambda status,stage,**kwargs:{'status':status})
        self.assertEqual(order,['models','equations','detailed review'])

if __name__=='__main__':unittest.main()
