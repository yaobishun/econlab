"""Acceptance tests for docs/evaluation-p2.md §D.1 (P2.1 amendments to evaluation.py)."""
import copy,sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import evaluation as ev
from test_evaluation import Base,checkpoints,items

R={'actor':'Reviewer agent','model':'m','session':'s'}


def basis(rubric='process_v2'):
    return {'rubric':{'id':rubric,'version':1},'mode':'questions','common':{'description':'共用模型'},
        'questions':[
          {'id':'Q1','title':'外部自由化','weight':40,'core':True,'dimensions':['derivation','counterfactual','conclusions'],'description':'',
           'conclusions':[{'id':'Q1C1','statement':'两国福利上升','weight':60,'target':'direction','paper_ref':'表 1'},
                          {'id':'Q1C2','statement':'内部增益大于外部','weight':40,'target':'direction_rank','paper_ref':'表 1'}]},
          {'id':'Q2','title':'内部自由化','weight':40,'core':True,'dimensions':['derivation','counterfactual','conclusions'],'description':'','conclusions':[]},
          {'id':'Q3','title':'市场准入','weight':20,'core':True,'dimensions':['derivation','equilibrium','conclusions'],'description':'','conclusions':[]},
          {'id':'Q4','title':'城市内部分布','weight':0,'core':False,'dimensions':['conclusions'],'description':'',
           'conclusions':[{'id':'Q4C1','statement':'背景','weight':100,'target':'direction','paper_ref':''}]}],
        'residual_cases':[],'traces':[],'conclusion_checks':[],'notes':''}


def check(**over):
    c={'id':'chk_q1','conclusion_id':'Q1C1','label':'福利上升','sources':[{'alias':'g','ref':'asset:abc'}],'define':[],
       'claims':[{'id':'west','label':'西国','expr':'g.dV','expect':'positive','reduce':'all','mask':'','tolerance':0}]}
    c.update(over);return c


class P21(Base):
    def setUp(self):
        super().setUp();self.rubric=ev.rubric_get('process_v2',1)

    def verdicts(self,doc,tier='full',evidence=('res:baseline','run:1','p1'),skip=()):
        out=[]
        for scope in ['common']+[q['id'] for q in doc['questions'] if q['weight']>0]:
            q=next((q for q in doc['questions'] if q['id']==scope),None)
            for dim,c in checkpoints(self.rubric):
                ok=('common' in c['scopes']) if q is None else ('question' in c['scopes'] and dim in q['dimensions'])
                if ok and (scope,c['id']) not in skip:
                    out.append({'checkpoint_id':c['id'],'scope':scope,'tier':tier,'evidence':list(evidence),'finding':'','severity':'none','repair':'','targets':[]})
        return out

    def record(self,doc,verdicts,conclusions=(),status=None,kind='internal'):
        sub=ev.submission_save(self.pid,kind,'t',items(kind)+[
            {'id':'chk:chk_q1','kind':'conclusion_check','title':'','text':'','latex':'','section':'','host_verified':True,'ref':{}},
            {'id':'map:s3_27','kind':'code_map','title':'','text':'','latex':'','section':'','host_verified':True,'ref':{}}] if kind=='internal' else items(kind))
        status=[{'scope':q,'status':'complete','note':''} for q in ('Q1','Q2','Q3')] if status is None else status
        return ev.review_record(sub['id'],doc,0,verdicts,list(conclusions),status,R)

    # 1 kinds
    def test_new_item_and_evidence_kinds(self):
        doc=basis();rev=self.record(doc,self.verdicts(doc,evidence=('chk:chk_q1','map:s3_27','res:baseline')))
        got=ev.submission_get(rev['submission_id'])
        kinds={i['id']:(i['kind'],i['host_verified']) for i in got['items']}
        self.assertEqual(kinds['chk:chk_q1'],('conclusion_check',True));self.assertEqual(kinds['map:s3_27'],('code_map',True))
        a=ev.evidence_save(self.pid,'conclusion','c',{'status':'consistent'},'d');b=ev.evidence_save(self.pid,'code_map','m',{'ok':1},'d')
        self.assertEqual([e['id'] for e in ev.evidence_list(self.pid,'conclusion')],[a]);self.assertEqual([e['id'] for e in ev.evidence_list(self.pid,'code_map')],[b])
        r=copy.deepcopy(self.rubric);r['dimensions'][4]['checkpoints'][0]['full_requires']=['conclusion_check'];ev.rubric_save(r,'R','x')

    # 2 default basis
    def test_default_basis_uses_v2_and_has_checks(self):
        d=ev.basis_get(self.pid)['document']
        self.assertEqual(d['rubric'],{'id':'process_v2','version':1});self.assertEqual(d['conclusion_checks'],[])
        old=basis('process_v1');del old['conclusion_checks'];ev.basis_save(self.pid,old,0,'A','legacy')
        self.assertEqual(ev.basis_get(self.pid)['document'].get('conclusion_checks',[]),[])

    # 3 conclusion checks validation
    def test_conclusion_check_validation(self):
        doc=basis();doc['conclusion_checks']=[check()];ev.basis_save(self.pid,doc,0,'A','ok')
        bads=[check(conclusion_id='QX'),check(sources=[]),check(sources=[{'alias':'g','ref':'file:x'}]),check(claims=[]),
              check(claims=[{'id':'a','label':'','expr':'','expect':'positive','reduce':'all'}]),
              check(claims=[{'id':'a','label':'','expr':'x','expect':'up','reduce':'all'}]),
              check(claims=[{'id':'a','label':'','expr':'x','expect':'positive','reduce':'share'}]),
              check(claims=[{'id':'a','label':'','expr':'x','expect':'positive','reduce':'share','min_share':1.5}]),
              check(claims=[{'id':'a','label':'','expr':'x','expect':'positive','reduce':'all','tolerance':-1}]),
              check(claims=[{'id':'a','label':'','expr':'x','expect':'positive','reduce':'all'}]*2),
              check(define=[{'name':'1bad','expr':'x'}]),check(id='bad id!')]
        for n,bad in enumerate(bads):
            d=basis();d['conclusion_checks']=[bad]
            with self.assertRaises(ValueError,msg=n):ev.basis_save(self.pid,d,1,'A','bad')
        d=basis();d['residual_cases']=[{'id':'chk_q1','label':'x','steps':[],'results':[],'bindings':[],'scalars':{},'masks':[],'tolerance':{'relative':1e-6},'sources':[{'alias':'g','ref':'asset:a'}]}]
        d['conclusion_checks']=[check()]
        with self.assertRaises(ValueError):ev.basis_save(self.pid,d,1,'A','dup id')

    # 4 background questions
    def test_weight_zero_question_is_background(self):
        doc=basis();v=self.verdicts(doc)
        bad=v+[{'checkpoint_id':'K1','scope':'Q4','tier':'zero','evidence':['p1'],'finding':'','severity':'blocking','repair':'','targets':[]}]
        with self.assertRaises(ValueError):self.record(doc,bad)
        status=[{'scope':q,'status':'complete','note':''} for q in ('Q1','Q2','Q3')]+[{'scope':'Q4','status':'not_started','note':''}]
        concl=[{'conclusion_id':'Q4C1','direction':'inconsistent','ranking':'na','magnitude':'na','evidence':[],'note':''}]
        s=ev.review_get(self.record(doc,v,concl,status)['id'])['score']
        q4=next(x for x in s['scopes'] if x['scope']=='Q4')
        self.assertEqual((q4['status'],q4['score'],q4['weight'],q4['dimensions']),('background',None,0,[]))
        self.assertFalse(s['blocking']);self.assertAlmostEqual(s['total'],100);self.assertTrue(s['passed'],s['reasons'])

    # 5 not_started
    def test_not_started_has_no_pending(self):
        doc=basis();v=self.verdicts(doc,tier='pending')
        status=[{'scope':'Q1','status':'complete','note':''},{'scope':'Q2','status':'not_started','note':''},{'scope':'Q3','status':'complete','note':''}]
        s=ev.review_get(self.record(doc,v,status=status)['id'])['score']
        self.assertFalse(any(p['scope']=='Q2' for p in s['pending']));self.assertTrue(any(p['scope']=='Q1' for p in s['pending']))
        q2=next(x for x in s['scopes'] if x['scope']=='Q2');self.assertEqual((q2['status'],q2['score']),('not_started',0))
        self.assertAlmostEqual(s['upper_bound'],0.3*100+0.7*(0.4*100+0.2*100))

    # 6 adjudication severity
    def test_adjudication_clears_blocking(self):
        doc=basis();v=self.verdicts(doc);d2=next(x for x in v if x['scope']=='Q1' and x['checkpoint_id']=='D2')
        d2.update(tier='zero',severity='blocking')
        rev=self.record(doc,v);self.assertFalse(ev.review_get(rev['id'])['final_score']['passed'])
        ev.adjudicate(rev['id'],'D2','Q1','full','Economist','审稿误判')
        got=ev.review_get(rev['id']);f=next(x for x in got['final_verdicts'] if x['scope']=='Q1' and x['checkpoint_id']=='D2')
        self.assertEqual((f['tier'],f['severity']),('full','none'));self.assertTrue(got['final_score']['passed'],got['final_score']['reasons'])
        self.assertFalse(got['score']['passed'])
        ev.adjudicate(rev['id'],'D2','Q1','half','Economist','有一处跳步')                 # None keeps reviewer's severity
        self.assertEqual(next(x for x in ev.review_get(rev['id'])['final_verdicts'] if x['scope']=='Q1' and x['checkpoint_id']=='D2')['severity'],'blocking')
        ev.adjudicate(rev['id'],'D2','Q1','half','Economist','跳步不推翻结论',severity='major')
        got=ev.review_get(rev['id']);self.assertFalse(got['final_score']['blocking'])
        self.assertRaises(ValueError,ev.adjudicate,rev['id'],'D2','Q1','half','E','x',severity='fatal')

    # 7 conclusion and scope adjudication
    def test_conclusion_and_scope_adjudication(self):
        doc=basis();concl=[{'conclusion_id':'Q1C1','direction':'inconsistent','ranking':'na','magnitude':'na','evidence':['run:1'],'note':'误读'}]
        status=[{'scope':'Q1','status':'partial','note':''},{'scope':'Q2','status':'complete','note':''},{'scope':'Q3','status':'complete','note':''}]
        rev=self.record(doc,self.verdicts(doc),concl,status)
        s=ev.review_get(rev['id'])['final_score'];self.assertFalse(s['passed'])
        ev.adjudicate_conclusion(rev['id'],'Q1C1','consistent','na','na','Economist','符号与表 1 一致')
        ev.adjudicate_scope(rev['id'],'Q1','complete','Economist','已完成')
        got=ev.review_get(rev['id'])
        self.assertEqual(next(c for c in got['final_conclusions'] if c['conclusion_id']=='Q1C1')['direction'],'consistent')
        self.assertEqual(next(c for c in got['final_conclusions'] if c['conclusion_id']=='Q1C1')['adjudicated']['reviewer'],'Economist')
        self.assertEqual(next(x for x in got['final_scope_status'] if x['scope']=='Q1')['status'],'complete')
        self.assertTrue(got['final_score']['passed'],got['final_score']['reasons']);self.assertFalse(got['score']['passed'])
        self.assertRaises(ValueError,ev.adjudicate_conclusion,rev['id'],'QX','consistent','na','na','E','x')
        self.assertRaises(ValueError,ev.adjudicate_conclusion,rev['id'],'Q1C1','yes','na','na','E','x')
        self.assertRaises(ValueError,ev.adjudicate_scope,rev['id'],'common','complete','E','x')
        self.assertRaises(ValueError,ev.adjudicate_scope,rev['id'],'Q1','done','E','x')

    # 8 score additions
    def test_conclusion_agreement_coverage_result_total(self):
        doc=basis()
        concl=[{'conclusion_id':'Q1C1','direction':'consistent','ranking':'inconsistent','magnitude':'na','evidence':[],'note':''},
               {'conclusion_id':'Q1C2','direction':'consistent','ranking':'inconsistent','magnitude':'na','evidence':[],'note':''}]
        status=[{'scope':'Q1','status':'complete','note':''},{'scope':'Q2','status':'partial','note':''},{'scope':'Q3','status':'not_started','note':''}]
        s=ev.review_get(self.record(doc,self.verdicts(doc),concl,status)['id'])['score']
        q1=next(x for x in s['scopes'] if x['scope']=='Q1');self.assertEqual(q1['conclusions'],{'agreement':60,'judged':100})
        self.assertIsNone(next(x for x in s['scopes'] if x['scope']=='Q2')['conclusions'])
        self.assertIsNone(next(x for x in s['scopes'] if x['scope']=='common')['conclusions'])
        self.assertEqual(s['coverage'],{'completed_weight':40,'started_weight':80,'total_weight':100})
        self.assertIsNone(s['result_total'])
        single={'rubric':{'id':'process_v2','version':1},'mode':'single','common':{'description':''},'questions':[],'residual_cases':[],'traces':[],'conclusion_checks':[],'notes':''}
        sub=ev.submission_save(self.pid,'internal','t',items());v=[{'checkpoint_id':c['id'],'scope':'all','tier':'full','evidence':['p1'],'finding':'','severity':'none','repair':'','targets':[]} for _,c in checkpoints(self.rubric)]
        s=ev.review_get(ev.review_record(sub['id'],single,0,v,[],[],R)['id'])['score'];self.assertIsNone(s['coverage']);self.assertIsNone(s['scopes'][0]['conclusions'])

    # 9 sign-off
    def test_signoff(self):
        doc=basis();rev=self.record(doc,self.verdicts(doc))
        self.assertIsNone(ev.signoff_get(rev['id']));self.assertIsNone(ev.accepted_review(self.pid))
        self.assertRaises(ValueError,ev.signoff,rev['id'],'accept','','x')
        self.assertRaises(ValueError,ev.signoff,rev['id'],'maybe','E','x')
        with self.assertRaises(ValueError):ev.signoff(rev['id'],'accept','E','x',gates={'derivation':False})
        so=ev.signoff(rev['id'],'accept','Economist','同意',gates={'derivation':True})
        self.assertEqual((so['decision'],so['current']),('accept',True))
        self.assertTrue(ev.signoff_get(rev['id'],gates={'derivation':True})['current'])
        self.assertFalse(ev.signoff_get(rev['id'],gates={'derivation':False})['current'])     # gates changed
        self.assertEqual(ev.accepted_review(self.pid,gates={'derivation':True})['id'],rev['id'])
        self.assertEqual(ev.review_get(rev['id'],gates={'derivation':True})['signoff']['decision'],'accept')
        self.assertEqual(ev.review_list(self.pid)[0]['signoff']['decision'],'accept')
        ev.adjudicate(rev['id'],'D2','Q1','half','Economist','补一条')                         # adjudication changes the final state
        self.assertFalse(ev.signoff_get(rev['id'],gates={'derivation':True})['current'])
        self.assertIsNone(ev.accepted_review(self.pid,gates={'derivation':True}))
        ev.signoff(rev['id'],'return','Economist','退回补推导')
        self.assertEqual(ev.signoff_get(rev['id'])['decision'],'return')
        ext=self.record(doc,self.verdicts(doc,evidence=('p1',)),kind='external')
        self.assertIsNone(ev.accepted_review(self.pid))

    # 10 repair log
    def test_repair_log(self):
        doc=basis();rev=self.record(doc,self.verdicts(doc))
        a=ev.repair_log_save(self.pid,rev['id'],'derivation','补出式 16 指数定义',['step:s3_32'],'推导链第 12 版，闸门通过')
        b=ev.repair_log_save(self.pid,rev['id'],'execution','重跑网格实验',['exp:grid_baseline'],'运行通过')
        rows=ev.repair_log_list(self.pid,rev['id']);self.assertEqual([r['id'] for r in rows],[b,a])
        self.assertEqual(rows[1]['targets'],['step:s3_32']);self.assertEqual(len(ev.repair_log_list(self.pid)),2)
        self.assertRaises(ValueError,ev.repair_log_save,self.pid,rev['id'],'magic','x',[],'')

    # 11 report
    def test_report_additions(self):
        doc=basis();concl=[{'conclusion_id':'Q1C1','direction':'inconsistent','ranking':'na','magnitude':'na','evidence':[],'note':''}]
        rev=self.record(doc,self.verdicts(doc),concl)
        md=ev.render_markdown(rev['id']);self.assertIn('尚未终审',md);self.assertIn('结果导向评分：未开展',md);self.assertIn('背景（不计分）',md)
        self.assertIn('已完成问题权重',md)
        ev.adjudicate_conclusion(rev['id'],'Q1C1','consistent','na','na','Economist','符号一致')
        ev.repair_log_save(self.pid,rev['id'],'derivation','补出式 16 指数定义',['step:s3_32'],'闸门通过')
        ev.signoff(rev['id'],'accept','Economist','同意')
        md=ev.render_markdown(rev['id'])
        for word in ('返修记录','补出式 16 指数定义','Economist','符号一致','同意'):self.assertIn(word,md)


if __name__=='__main__':unittest.main()
