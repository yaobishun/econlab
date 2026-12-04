"""Acceptance tests for docs/result-p4.md §E.1 (result-oriented scoring in evaluation.py)."""
import copy,json,sys,types,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import evaluation as ev
from test_evaluation import Base

FIXTURE=json.loads((Path(__file__).with_name('fixture_result_rubric.json')).read_text(encoding='utf-8'))
R={'actor':'Reviewer agent','model':'m','session':'s'}
HOST=('prov:1','cmp:1','res:1','run:1','map:1','chain:coverage','rob:1')
DIMS=['comparability','validity','evidence','mechanism']


def items(kind='internal'):
    out=[{'id':'p1','kind':'text','title':'','text':'叙述','latex':'','section':'','host_verified':False,'ref':{}}]
    kinds={'prov:1':'provenance','cmp:1':'indicator_compare','res:1':'residual','run:1':'run','map:1':'code_map','chain:coverage':'coverage','rob:1':'robustness'}
    out+=[{'id':i,'kind':k,'title':'','text':'host','latex':'','section':'','host_verified':kind=='internal','ref':{}} for i,k in kinds.items()]
    return out


def basis(rubric=('result_v1',1)):
    return {'rubric':{'id':rubric[0],'version':rubric[1]},'mode':'questions','common':{'description':'替代模型'},
        'questions':[
          {'id':'Q1','title':'外部自由化','weight':60,'core':True,'dimensions':DIMS,'description':'',
           'conclusions':[{'id':'Q1C1','statement':'两国福利上升','weight':70,'target':'direction','paper_ref':'表 1'},
                          {'id':'Q1C2','statement':'西国增益更大','weight':30,'target':'direction_rank','paper_ref':'表 1'}]},
          {'id':'Q2','title':'内部自由化','weight':40,'core':True,'dimensions':DIMS,'description':'','conclusions':[]},
          {'id':'Q3','title':'背景','weight':0,'core':False,'dimensions':DIMS,'description':'',
           'conclusions':[{'id':'Q3C1','statement':'背景','weight':100,'target':'direction','paper_ref':''}]}],
        'residual_cases':[],'traces':[],'conclusion_checks':[],'notes':''}


def cps(rubric,scope):
    return [(d['id'],c) for d in rubric['dimensions'] for c in d['checkpoints'] if scope in c['scopes']]


class ResultBase(Base):
    def setUp(self):
        super().setUp()
        doc=copy.deepcopy(FIXTURE)
        try:self.result=ev.rubric_get('result_v1',1)
        except ValueError:self.result=ev.rubric_save(doc,'EconLab','result rubric')
        self.addCleanup(sys.modules.pop,'result_study',None)

    def verdicts(self,doc,tier='full',override=None,skip=()):
        out=[];override=override or {}
        for q in doc['questions']:
            if q['weight']==0:continue
            pairs=[(c,q['id']) for _,c in cps(self.result,'question')]
            if q['conclusions']:pairs+=[(c,q['id']+':'+k['id']) for _,c in cps(self.result,'conclusion') for k in q['conclusions']]
            else:pairs+=[(c,q['id']) for _,c in cps(self.result,'conclusion')]
            for c,scope in pairs:
                if (scope,c['id']) in skip:continue
                t=override.get((scope,c['id']),tier)
                out.append({'checkpoint_id':c['id'],'scope':scope,'tier':t,'evidence':list(HOST),'finding':'','severity':'none','repair':'','targets':[]})
        return out

    def record(self,doc,verdicts,conclusions=(),status=None,kind='internal',revision=0,source=None):
        sub=ev.submission_save(self.pid,kind,'替代模型成果',items(kind))
        status=[{'scope':q,'status':'complete','note':''} for q in ('Q1','Q2')] if status is None else status
        kw={} if source is None else {'basis_source':source}
        return ev.review_record(sub['id'],doc,revision,verdicts,list(conclusions),status,R,**kw)


class Rubric(ResultBase):
    def test_result_rubric_validates(self):
        self.assertEqual(self.result['kind'],'result')
        self.assertEqual(sum(d['points'] for d in self.result['dimensions']),100)

    def test_scope_rules(self):
        bad=copy.deepcopy(FIXTURE);bad['dimensions'][0]['checkpoints'][0]['scopes']=['common']
        self.assertRaises(ValueError,ev.rubric_save,bad,'R','x')
        bad=copy.deepcopy(FIXTURE);bad['dimensions'][0]['checkpoints'][0]['scopes']=['question','conclusion']
        self.assertRaises(ValueError,ev.rubric_save,bad,'R','x')
        bad=copy.deepcopy(FIXTURE);bad['kind']='outcome'
        self.assertRaises(ValueError,ev.rubric_save,bad,'R','x')
        bad=copy.deepcopy(FIXTURE);bad['conclusion_blocks']='no'
        self.assertRaises(ValueError,ev.rubric_save,bad,'R','x')
        proc=ev.rubric_get('process_v2',1);bad=copy.deepcopy(proc);bad['dimensions'][4]['checkpoints'][0]['scopes']=['conclusion']
        self.assertRaises(ValueError,ev.rubric_save,bad,'R','x')

    def test_new_host_kinds(self):
        sub=ev.submission_save(self.pid,'internal','t',items())
        got={i['id']:(i['kind'],i['host_verified']) for i in ev.submission_get(sub['id'])['items']}
        self.assertEqual(got['prov:1'],('provenance',True));self.assertEqual(got['cmp:1'],('indicator_compare',True));self.assertEqual(got['rob:1'],('robustness',True))
        ext=ev.submission_save(self.pid,'external','t',items('external'))
        self.assertFalse(any(i['host_verified'] for i in ev.submission_get(ext['id'])['items']))

    def test_result_basis_rejects_host_specs(self):
        doc=basis();doc['residual_cases']=[{'id':'c','label':'c','steps':[],'bindings':[],'sources':[]}]
        self.assertRaises(ValueError,ev.basis_save,self.pid,doc,0,'A','x')


class Scoring(ResultBase):
    def test_conclusion_weighted_question_score(self):
        doc=basis();rv=self.record(doc,self.verdicts(doc,override={('Q1:Q1C2','C1'):'zero'}))
        s=rv['final_score'];scopes={x['scope']:x for x in s['scopes']}
        self.assertEqual(s['kind'],'result');self.assertNotIn('common',scopes)
        self.assertAlmostEqual(scopes['Q1']['score'],96.4,places=9)
        self.assertAlmostEqual(scopes['Q2']['score'],100,places=9)
        self.assertEqual(scopes['Q3']['status'],'background')
        self.assertAlmostEqual(s['total'],0.6*96.4+0.4*100,places=9)
        cs={c['conclusion_id']:c for c in scopes['Q1']['conclusion_scores']}
        self.assertEqual((cs['Q1C1']['earned'],cs['Q1C1']['applicable'],cs['Q1C1']['weight']),(30,30,70))
        self.assertEqual(cs['Q1C2']['earned'],18)
        self.assertIsNone(scopes['Q2']['conclusion_scores'])
        dims={d['id']:d for d in scopes['Q1']['dimensions']}
        self.assertAlmostEqual(dims['evidence']['earned'],26.4,places=9);self.assertEqual(dims['evidence']['applicable'],30)
        self.assertIsNone(s['result_total'])
        self.assertTrue(s['passed'],s['reasons'])

    def test_applicable_pairs(self):
        doc=basis();v=self.verdicts(doc)
        rv=self.record(doc,v)
        self.assertEqual(len(rv['verdicts']),10+3*2+13)
        self.assertTrue(all(x['scope']!='common' for x in rv['verdicts']))
        wrong=v+[{'checkpoint_id':'C1','scope':'Q1','tier':'full','evidence':['cmp:1'],'finding':'','severity':'none','repair':'','targets':[]}]
        self.assertRaises(ValueError,self.record,doc,wrong)
        wrong=v+[{'checkpoint_id':'O1','scope':'common','tier':'full','evidence':['p1'],'finding':'','severity':'none','repair':'','targets':[]}]
        self.assertRaises(ValueError,self.record,doc,wrong)

    def test_pending_conclusion_subscope_weighted(self):
        doc=basis();rv=self.record(doc,self.verdicts(doc,skip={('Q1:Q1C2','C3')}))
        p=[x for x in rv['final_score']['pending'] if x['scope']=='Q1:Q1C2']
        self.assertEqual(len(p),1);self.assertEqual(p[0]['checkpoint_id'],'C3');self.assertAlmostEqual(p[0]['points'],2.4,places=9)
        s=rv['final_score'];self.assertAlmostEqual(s['upper_bound'],100,places=9);self.assertAlmostEqual(s['total'],100-0.6*2.4,places=9)

    def test_full_requires_caps_claim_only(self):
        doc=basis();v=self.verdicts(doc)
        for x in v:
            if x['checkpoint_id']=='B3':x['evidence']=['p1']
        rv=self.record(doc,v)
        b3=[x for x in rv['verdicts'] if x['checkpoint_id']=='B3']
        self.assertTrue(all(x['tier']=='half' for x in b3))

    def test_direction_inconsistent_not_blocking_for_result(self):
        doc=basis();claims=[{'conclusion_id':'Q1C1','direction':'inconsistent','ranking':'na','magnitude':'na','evidence':['cmp:1'],'note':'方向相反'},
                            {'conclusion_id':'Q1C2','direction':'consistent','ranking':'consistent','magnitude':'na','evidence':['cmp:1'],'note':''}]
        rv=self.record(doc,self.verdicts(doc),claims)
        s=rv['final_score'];self.assertEqual(s['blocking'],[]);self.assertTrue(s['passed'],s['reasons'])
        q1=next(x for x in s['scopes'] if x['scope']=='Q1');self.assertEqual(q1['conclusions'],{'agreement':30.0,'judged':100.0})
        blocked=copy.deepcopy(FIXTURE);blocked['conclusion_blocks']=True;r2=ev.rubric_save(blocked,'R','blocking variant')
        rv=self.record(basis(('result_v1',r2['version'])),self.verdicts(doc),claims)
        self.assertFalse(rv['final_score']['passed']);self.assertTrue(any(b.get('conclusion_id')=='Q1C1' for b in rv['final_score']['blocking']))

    def test_blocking_severity_on_subscope(self):
        doc=basis();v=self.verdicts(doc)
        for x in v:
            if x['scope']=='Q1:Q1C1' and x['checkpoint_id']=='C1':x.update(tier='zero',severity='blocking',finding='方向算反')
        s=self.record(doc,v)['final_score']
        self.assertEqual([(b['scope'],b['checkpoint_id']) for b in s['blocking']],[('Q1:Q1C1','C1')]);self.assertFalse(s['passed'])

    def test_not_started_keeps_weight(self):
        doc=basis();v=[x for x in self.verdicts(doc) if not x['scope'].startswith('Q2')]
        rv=self.record(doc,v,status=[{'scope':'Q1','status':'complete','note':''},{'scope':'Q2','status':'not_started','note':''}])
        s=rv['final_score'];self.assertAlmostEqual(s['total'],60,places=9);self.assertAlmostEqual(s['upper_bound'],60,places=9)
        self.assertFalse(any(p['scope']=='Q2' for p in s['pending']))
        self.assertTrue(any('Q2' in r for r in s['reasons']))
        self.assertEqual(s['coverage']['completed_weight'],60)

    def test_single_mode(self):
        doc={**basis(),'mode':'single','questions':[]};v=[]
        for _,c in cps(self.result,'question')+cps(self.result,'conclusion'):
            v.append({'checkpoint_id':c['id'],'scope':'all','tier':'full','evidence':list(HOST),'finding':'','severity':'none','repair':'','targets':[]})
        s=self.record(doc,v,status=[])['final_score']
        self.assertEqual([x['scope'] for x in s['scopes']],['all']);self.assertAlmostEqual(s['total'],100,places=9)

    def test_process_scores_carry_kind(self):
        b=ev.basis_get(self.pid)['document'];rubric=ev.rubric_get('process_v2',1)
        s=ev.score(rubric,b,[],[],[],None);self.assertEqual(s['kind'],'process');self.assertIsNone(s['result_total'])


class StudySource(ResultBase):
    def fake(self,doc,digest='D1',confirmed=True,paper=None):
        state={'digest':digest}
        mod=types.ModuleType('result_study')
        def review_basis(study_id,revision):
            if study_id!='s1' or revision!=3:raise ValueError('未知研究')
            return {'paper_id':paper or self.pid,'basis':doc,'digest':state['digest'],'confirmed':confirmed}
        mod.review_basis=review_basis
        mod.current_digest=lambda study_id:state['digest'] if study_id=='s1' else None
        sys.modules['result_study']=mod
        return state

    def test_study_review_recorded_and_staleness(self):
        doc=basis();state=self.fake(doc)
        rv=self.record(doc,self.verdicts(doc),revision=3,source='study:s1')
        self.assertEqual(rv['basis_source'],'study:s1');self.assertEqual(rv['rubric_kind'],'result');self.assertFalse(rv['stale'])
        self.assertTrue(rv['basis_confirmed'])
        ev.basis_save(self.pid,{**ev.basis_get(self.pid)['document'],'notes':'paper basis edit'},0,'A','edit')
        self.assertFalse(ev.review_get(rv['id'])['stale'])
        state['digest']='D2'
        self.assertTrue(ev.review_get(rv['id'])['stale'])

    def test_study_review_rejections(self):
        doc=basis();self.fake(doc)
        v=self.verdicts(doc)
        self.assertRaises(ValueError,self.record,doc,v,revision=0,source='study:s1')
        self.assertRaises(ValueError,self.record,doc,v,revision=3,source='study:nope')
        self.assertRaises(ValueError,self.record,doc,v,revision=3,source='paper:s1')
        other=copy.deepcopy(doc);other['notes']='changed';self.assertRaises(ValueError,self.record,other,self.verdicts(other),revision=3,source='study:s1')
        self.fake(doc,confirmed=False);self.assertRaises(ValueError,self.record,doc,v,revision=3,source='study:s1')
        self.fake(doc,paper='someone-else');self.assertRaises(ValueError,self.record,doc,v,revision=3,source='study:s1')

    def test_tracks_listed_and_accepted_separately(self):
        doc=basis();self.fake(doc)
        rv=self.record(doc,self.verdicts(doc),revision=3,source='study:s1')
        ev.signoff(rv['id'],'accept','研究员','ok')
        rows=ev.review_list(self.pid);self.assertEqual(rows[0]['rubric_kind'],'result');self.assertEqual(rows[0]['basis_source'],'study:s1')
        self.assertEqual(ev.review_list(self.pid,kind='process'),[])
        self.assertEqual([r['id'] for r in ev.review_list(self.pid,kind='result',basis_source='study:s1')],[rv['id']])
        self.assertIsNone(ev.accepted_review(self.pid))
        self.assertEqual(ev.accepted_review(self.pid,kind='result')['id'],rv['id'])
        self.assertEqual(ev.accepted_review(self.pid,kind='result',basis_source='study:s1')['id'],rv['id'])
        self.assertIsNone(ev.accepted_review(self.pid,kind='result',basis_source='study:s2'))


class Report(ResultBase):
    def test_result_report(self):
        doc=basis();rv=self.record(doc,self.verdicts(doc,override={('Q1:Q1C2','C1'):'zero'}))
        ev.repair_log_save(self.pid,rv['id'],'solver','修正价格指数',['solver'],'第 2 版')
        ev.repair_log_save(self.pid,rv['id'],'mapping','改指标',['ind'],'ok');ev.repair_log_save(self.pid,rv['id'],'model','换模型',[],'ok')
        md=ev.render_markdown(rv['id'],companion={'id':'x','label':'过程复现','total':63.0,'final_total':65.0,'passed':False,'signoff':None})
        self.assertTrue(md.startswith('# 结果导向复现评价报告'))
        for text in ('逐条结论得分','Q1 · 结论 Q1C1','无公共部分','过程导向评分：过程复现，审稿 63 分，最终 65 分，未达标，尚未终审','求解器','映射','模型','跨模型方向不一致不自动否决'):
            self.assertIn(text,md)
        self.assertNotIn('（P4）',md)
        md=ev.render_markdown(rv['id']);self.assertIn('过程导向评分：尚无有效评审',md)

    def test_process_report_companion_line(self):
        from test_evaluation_p21 import basis as pbasis
        b=pbasis();sub=ev.submission_save(self.pid,'external','t',items('external'))
        rv=ev.review_record(sub['id'],b,0,[],[],[],R)
        md=ev.render_markdown(rv['id']);self.assertIn('结果导向评分：未开展',md);self.assertNotIn('（P4）',md)
        md=ev.render_markdown(rv['id'],companion={'id':'y','label':'替代模型 A','total':81.0,'final_total':82.5,'passed':True,'signoff':{'decision':'accept','current':True}})
        self.assertIn('结果导向评分：替代模型 A，审稿 81 分，最终 82.5 分，达标，已终审',md)


if __name__=='__main__':unittest.main()
