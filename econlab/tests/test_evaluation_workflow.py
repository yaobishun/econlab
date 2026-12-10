"""P2 integration: basis proposal, host evidence on real data, internal/external submissions, independent review, API."""
import copy,json,shutil,sys,unittest
from pathlib import Path
from unittest.mock import patch
import numpy as np
import fitz
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
sys.path.insert(0,str(Path(__file__).resolve().parent))
import catalog,store,derivation,evaluation,evaluation_agent
import fixture_derivation as fx
from test_docx_import import build,para,r,omath,mr,FRAC


def data_file():
    g=np.random.default_rng(1);N=3;sigma=5.0
    w=g.uniform(.5,2,N);L=g.uniform(1,10,N);A=g.uniform(.5,2,N);d=g.uniform(1.1,3,(N,N));np.fill_diagonal(d,1)
    num=L[None,:]*(d*(w/A)[None,:])**(1-sigma);pi=num/num.sum(1,keepdims=True)
    return json.dumps({'w':w.tolist(),'L':L.tolist(),'A':A.tolist(),'d':d.tolist(),'tradesh':pi.T.tolist(),'sigma':sigma}).encode()


def basis_answer(asset_id):
    src=[{'alias':'','ref':'asset:'+asset_id}]
    return {'mode':'questions','common_description':'共用模型与基准均衡',
        'questions':[{'id':'Q1','title':'外部自由化','weight':60,'core':True,'dimensions':['derivation','counterfactual','conclusions'],'description':'',
                      'conclusions':[{'id':'Q1C1','statement':'两国福利上升','weight':100,'target':'direction','paper_ref':'表 1'}]},
                     {'id':'Q2','title':'内部自由化','weight':40,'core':True,'dimensions':['counterfactual','conclusions'],'description':'','conclusions':[]}],
        'residual_cases':[{'id':'base','label':'基准均衡','steps':['s17','s18'],'bindings':[{'symbol':'w','expr':'w','axes':[]},{'symbol':'L','expr':'L','axes':[]},
            {'symbol':'A','expr':'A','axes':[]},{'symbol':'d','expr':'d','axes':[]},{'symbol':'pi','expr':'tradesh','axes':['i','n']}],
            'scalars':[{'symbol':'sigma','value':5}],'masks':[],'sources':src}],
        'traces':[{'id':'big','label':'最大城市','quantities':[{'id':'L','label':'人口','expr':'L','unit':''}],
            'point':{'select':'argmax','expr':'L','scenario':'base','mask':'','index':0},'grid_shape':[],'grid_order':'',
            'scenarios':[{'id':'base','label':'基准','sources':src}]}],'notes':''}


def review_answer(rubric,basis,evidence):
    verdicts=[{'checkpoint_id':c['id'],'scope':scope,'tier':'full','evidence':list(evidence),'finding':'ok','severity':'none','repair':'','targets':[]}
              for d,c,scope in evaluation_agent.applicable(rubric,basis)]
    conclusions=[{'conclusion_id':k['id'],'direction':'consistent','ranking':'na','magnitude':'na','evidence':list(evidence),'note':''} for q in basis['questions'] for k in q['conclusions']]
    status=[{'scope':q['id'],'status':'complete','note':''} for q in basis['questions']]
    return {'summary':'ok','verdicts':verdicts,'conclusions':conclusions,'scope_status':status}


class EvaluationFlow(unittest.TestCase):
    def setUp(self):
        self.previous=store.DATA;self.root=store.ROOT/'.local'/'checks'/('evaluation-flow-'+store.uid());store.DATA=self.root
        self.addCleanup(self.cleanup)
        catalog.init();evaluation.init()
        pdf=fitz.open();pdf.new_page().insert_text((40,50),fx.QUOTE+' and derivations.');content=pdf.tobytes();pdf.close()
        self.pid=catalog.import_paper('qse-like.pdf',content)[0]['id']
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

    def job(self,kind):return catalog.job(kind,self.pid)['id']

    def propose_and_confirm(self):
        with self.agent([basis_answer(self.asset['id'])]):evaluation_agent.propose_basis(self.job('evaluation_basis'),self.pid,{})
        b=evaluation.basis_get(self.pid)
        self.assertEqual(b['document']['residual_cases'][0]['scalars'],{'sigma':5})
        self.assertNotIn('axes',b['document']['residual_cases'][0]['bindings'][0])
        evaluation.basis_confirm(self.pid,b['revision'],'Economist','ok')
        return b

    def test_evidence_snapshot_review_and_gates(self):
        self.propose_and_confirm()
        self.assertIn('数据目录',self.calls[0]['prompt']);self.assertIn('equilibrium.json',self.calls[0]['prompt'])
        evaluation_agent.evidence_job(self.job('evaluation_evidence'),self.pid,{})
        ev=evaluation_agent.current_evidence(self.pid)
        res=ev['residual'][0]['evidence']['payload'];self.assertEqual(res['status'],'pass',res)
        self.assertEqual(ev['trace'][0]['evidence']['payload']['rows'][0]['values']['base'],max(json.loads(data_file())['L']))
        self.assertTrue(evaluation_agent.gates(self.pid)['residuals'])
        sub=evaluation_agent.snapshot_internal(self.pid)
        ids={i['id']:i for i in sub['items']}
        self.assertTrue(ids['res:base']['host_verified']);self.assertEqual(ids['step:s17']['kind'],'derivation_step');self.assertIn('chain:coverage',ids)
        basis=evaluation.basis_get(self.pid)['document'];rubric=evaluation.rubric_get('process_v2')
        jid=self.job('evaluation_review')
        evaluation.reference_save(sub['id'],'Economist A',{'assumptions':15},'secret reference')
        with self.agent([review_answer(rubric,basis,['res:base','step:s17'])]):
            out=evaluation_agent.run_review(jid,self.pid,{'submission_id':sub['id']})
        call=self.calls[-1]
        self.assertEqual(call['session'][0],'audit_outcome')                 # independent conversation
        self.assertNotIn('secret reference',call['prompt']);self.assertNotIn('Economist A',call['prompt'])
        self.assertIn('res:base',call['prompt'])
        detail=evaluation_agent.review_detail(self.pid,out['review_id'])
        s=detail['review']['score'];self.assertEqual(s['gates']['residuals'],True)
        self.assertFalse(s['passed'])                                    # derivation gate not passed (s23/s25 await review)
        self.assertEqual(s['gates']['derivation'],False)
        # changing the chain makes the residual evidence stale and closes the residual gate
        rec=derivation.get(self.pid);doc=copy.deepcopy(rec['document']);fx.find(doc,'s17')['explanation']='edited'
        derivation.save(self.pid,doc,rec['revision'],'Test','edit')
        self.assertTrue(evaluation_agent.current_evidence(self.pid)['residual'][0]['stale'])
        self.assertFalse(evaluation_agent.gates(self.pid)['residuals'])

    def test_review_requires_confirmed_basis_for_internal(self):
        sub=evaluation_agent.snapshot_internal(self.pid)
        with self.assertRaises(ValueError):evaluation_agent.run_review(self.job('evaluation_review'),self.pid,{'submission_id':sub['id']})

    def test_external_docx_single_basis_review(self):
        body=''.join([para(r('一　居民'),style='Heading1'),para(r('效用推导'),r('（缺乏详细推导过程）','FF0000')),'<m:oMathPara>'+omath(FRAC)+'</m:oMathPara>'])
        sub=evaluation_agent.import_docx(self.pid,'expert.docx',build(body))
        self.assertEqual(sub['kind'],'external');self.assertEqual(len(sub['meta']['dropped']),1)
        rubric=evaluation.rubric_get('process_v2')
        def answer(prompt):
            self.assertNotIn('缺乏详细推导过程',prompt);return review_answer(rubric,evaluation_agent.single_basis(),['p2','eq1'])
        with self.agent([answer]):out=evaluation_agent.run_review(self.job('evaluation_review'),self.pid,{'submission_id':sub['id']})
        v=evaluation_agent.review_detail(self.pid,out['review_id'])['review']
        capped={x['checkpoint_id'] for x in v['verdicts'] if x['tier']=='half'}
        self.assertEqual(capped,{'E2','E3','E4','C2','C3'})             # numeric checkpoints (and C2 in v2) need host evidence
        self.assertAlmostEqual(v['score']['total'],100-13.5)   # E2 7 + E3 4 + E4 8 + C2 4 + C3 4 halved

    def test_invented_conclusions_and_scopes_are_ignored(self):
        sub=evaluation_agent.snapshot_internal(self.pid);rubric=evaluation.rubric_get('process_v2')
        ans=review_answer(rubric,evaluation_agent.single_basis(),['chain:coverage'])
        ans['conclusions']=[{'conclusion_id':'external_welfare','direction':'consistent','ranking':'na','magnitude':'na','evidence':[],'note':''}]
        ans['scope_status']=[{'scope':'Q9','status':'complete','note':''}]
        ans['verdicts'].append({**ans['verdicts'][0],'scope':'Q9'})
        with self.agent([ans]):out=evaluation_agent.run_review(self.job('evaluation_review'),self.pid,{'submission_id':sub['id'],'basis':'single'})
        v=evaluation_agent.review_detail(self.pid,out['review_id'])['review']
        self.assertEqual(v['conclusions'],[]);self.assertIn('external_welfare',v['raw'])
        self.assertIn('没有预设的待检验结论',self.calls[-1]['prompt'])

    def test_trace_scenarios_map_variables_from_one_file(self):
        b=self.propose_and_confirm();doc=copy.deepcopy(b['document'])
        content=json.loads(data_file());content['cL']=[x*2 for x in content['L']]
        asset=catalog.add_asset(self.pid,'two.json',json.dumps(content).encode(),'data');src=[{'alias':'g','ref':'asset:'+asset['id']}]
        doc['traces']=[{'id':'t','label':'t','quantities':[{'id':'L','label':'人口','expr':'L','unit':''}],'point':{'select':'argmax','expr':'L','scenario':'b'},
            'scenarios':[{'id':'b','label':'基准','sources':src,'define':[{'name':'L','expr':'g.L'}]},{'id':'c','label':'反事实','sources':src,'define':[{'name':'L','expr':'g.cL'}]}]}]
        evaluation.basis_save(self.pid,doc,b['revision'],'R','trace')
        evaluation_agent.compute_evidence(self.pid)
        row=evaluation_agent.current_evidence(self.pid)['trace'][0]['evidence']['payload']['rows'][0]
        self.assertAlmostEqual(row['change_pct']['c'],100.0)

    def test_api(self):
        from fastapi.testclient import TestClient
        from app import app
        h={'X-EconLab':'1'}
        with TestClient(app) as c:
            r=c.get('/api/papers/'+self.pid+'/evaluation');self.assertEqual(r.status_code,200,r.text)
            body=r.json();self.assertEqual(body['basis']['revision'],0);self.assertEqual(body['rubric']['id'],'process_v2')
            r=c.post('/api/papers/'+self.pid+'/evaluation/submissions/internal',headers=h,json={});self.assertEqual(r.status_code,200,r.text)
            sid=r.json()['id']
            docx=build(para(r_('正文')))
            r=c.post('/api/papers/'+self.pid+'/evaluation/submissions/docx',headers=h,files={'file':('a.docx',docx)});self.assertEqual(r.status_code,200,r.text)
            self.assertEqual(c.post('/api/papers/'+self.pid+'/evaluation/submissions/docx',headers=h,files={'file':('a.txt',b'x')}).status_code,400)
            self.assertEqual(c.post('/api/papers/'+self.pid+'/evaluation/review',headers=h,json={'submission_id':sid,'bogus':1}).status_code,400)
            r=c.post('/api/papers/'+self.pid+'/evaluation/submissions/'+sid+'/reference',headers=h,json={'scorer':'E','dimensions':{'assumptions':15},'note':''})
            self.assertEqual(r.status_code,200,r.text)
            doc=evaluation_agent.single_basis();doc['notes']='manual'
            r=c.post('/api/papers/'+self.pid+'/evaluation/basis',headers=h,json={'document':doc,'revision':0,'reason':'manual'});self.assertEqual(r.status_code,200,r.text)
            r=c.post('/api/papers/'+self.pid+'/evaluation/basis/confirm',headers=h,json={'revision':1,'reviewer':'E','opinion':'ok'});self.assertEqual(r.status_code,200,r.text)
            self.assertTrue(r.json()['basis']['confirmation']['current'])


def r_(text):return r(text)


if __name__=='__main__':unittest.main()
