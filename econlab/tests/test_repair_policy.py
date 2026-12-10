import copy,sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from test_evaluation import Base
import repair_policy,store,paper_workspace as workspace,catalog

class PolicyAndCard(Base):
    def test_configured_limits_are_validated_and_shared(self):
        self.assertEqual(repair_policy.get()['max_review_repairs'],2)
        for bad in [-1,4,True,'2']:
            with self.assertRaises(ValueError):repair_policy.save({'max_review_repairs':bad})
        repair_policy.save({'max_review_repairs':0});self.assertEqual(repair_policy.limit(2),0)
        repair_policy.save({'max_review_repairs':3});self.assertEqual(repair_policy.limit(2),3)

    def test_no_progress_uses_outstanding_criteria_not_rephrased_findings(self):
        state={};item={'target':'step:price','math_valid':False,'calculation_complete':False,'finding':'A'}
        self.assertFalse(repair_policy.stalled(state,[item]))
        self.assertFalse(repair_policy.stalled(state,[{**item,'finding':'Same defect in new words'}]))
        self.assertTrue(repair_policy.stalled(state,[item]))
        self.assertFalse(repair_policy.stalled(state,[{**item,'math_valid':True}]))
        self.assertEqual(state['no_progress'],0)

    def test_api_publishes_real_independent_rubrics_and_saves_policy(self):
        from fastapi.testclient import TestClient
        from app import app
        with TestClient(app) as c:
            r=c.get('/api/scoring-standards');self.assertEqual(r.status_code,200,r.text)
            result=r.json()
            self.assertEqual(result['process']['id'],'process_v2');self.assertEqual(result['result']['id'],'result_v1')
            for track in ['process','result']:
                self.assertEqual(sum(d['points'] for d in result[track]['dimensions']),100)
                self.assertEqual(result[track]['threshold'],80)
            r=c.put('/api/repair-policy',headers={'X-EconLab':'1'},json={'max_review_repairs':3})
            self.assertEqual(r.status_code,200,r.text);self.assertEqual(r.json()['max_review_repairs'],3)
            self.assertEqual(c.put('/api/repair-policy',headers={'X-EconLab':'1'},json={'max_review_repairs':4}).status_code,400)

    def test_knowledge_saves_doi_and_marks_unknown_content_without_fabrication(self):
        paper=catalog.get('paper',self.pid)
        answer={'title':paper['title'],'authors':['Example'],'year':'2017','doi':'10.1234/example',
                'card':{k:{'text':'','evidence':[]} for k in workspace.CARD_FIELDS},
                'profile':{'categories':[],'features':[],'journal':'Example journal','model_sources':'','data_sources':'','data_usage':''}}
        saved=workspace.save_knowledge(self.pid,paper['revision'],answer,{},0)
        self.assertEqual(saved['doi'],'10.1234/example')
        self.assertTrue(all(v['text']=='原文未明确说明，待核对。' for v in saved['card'].values()))
        answer['doi']='';answer['card']={k:{'text':k,'evidence':[]} for k in workspace.CARD_FIELDS}
        saved=workspace.save_knowledge(self.pid,saved['revision'],answer,{},1)
        self.assertEqual(saved['doi'],'10.1234/example')

if __name__=='__main__':unittest.main()
