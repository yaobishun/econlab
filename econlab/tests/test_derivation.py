"""Acceptance tests for P1 derivation chains (interface: docs/derivation-p1.md)."""
import copy,shutil,sys,tempfile,time,unittest
from pathlib import Path
import fitz
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import catalog,store,derivation
import fixture_derivation as fx


def codes(issues):return {i['code'] for i in issues}


def conforms(value,schema,path='$'):
    """Minimal strict-schema walker: every key present, no extra keys, basic types."""
    t=schema.get('type')
    if 'enum' in schema:assert value in schema['enum'],(path,value)
    if t=='object':
        assert isinstance(value,dict),path
        assert schema.get('additionalProperties') is False,path
        assert set(schema['required'])==set(schema['properties']),path
        assert set(value)==set(schema['properties']),(path,sorted(set(value)^set(schema['properties'])))
        for k,sub in schema['properties'].items():conforms(value[k],sub,path+'.'+k)
    elif t=='array':
        assert isinstance(value,list),path
        for i,v in enumerate(value):conforms(v,schema['items'],f'{path}[{i}]')
    elif t=='string':assert isinstance(value,str),path
    elif t=='integer':assert type(value) is int,path
    elif t=='boolean':assert type(value) is bool,path


class Pure(unittest.TestCase):
    def test_fixture_is_structurally_clean(self):
        self.assertEqual(derivation.validate(fx.qse_chain(),fx.lemma_lookup),[])

    def test_fixture_and_seed_match_strict_schemas(self):
        conforms(fx.qse_chain(),derivation.SCHEMA)
        for doc in fx.lemmas().values():conforms(doc,derivation.LEMMA_SCHEMA)
        conforms({'steps_update':[],'steps_add':[fx.find(fx.qse_chain(),'s04')],'steps_remove':[],'symbols_upsert':[],'symbols_remove':[],
            'assumptions_upsert':[],'assumptions_remove':[],'paper_equations_upsert':[],'reason':'x'},derivation.PATCH)

    def test_parser_never_evaluates_input(self):
        marker=Path(tempfile.gettempdir())/('econlab-derivation-'+store.uid())
        hostile=[f"__import__('pathlib').Path({str(marker)!r}).write_text('x')","w[n].__class__","(lambda q: q)(1)","[q for q in (1,2)]",
            "open('x')","eval('1')","exec('1')","w[n] if alpha else 1","alpha.real","sympify('1')","getattr(alpha,'x')","alpha;1"]
        for text in hostile:
            doc=fx.qse_chain();fx.find(doc,'s04')['results'][0]['rhs']=text
            issues=derivation.validate(doc,fx.lemma_lookup)
            self.assertIn('parse_error',codes([i for i in issues if i['step_id']=='s04']),text)
            derivation.verify(doc,fx.lemma_lookup,use_cache=False) if text==hostile[0] else None
        self.assertFalse(marker.exists())

    def test_builtin_names_can_be_shadowed(self):
        # 'pi' is the trade-share symbol in the fixture; gamma(...) stays the built-in in the Frechet lemma.
        report=derivation.verify(fx.qse_chain(),fx.lemma_lookup,use_cache=False)
        self.assertEqual(report['steps']['s17']['status'],'verified')
        lemma=derivation.verify(fx.lemmas()['frechet_max'],None,use_cache=False)
        self.assertEqual(lemma['steps']['l3']['status'],'verified')


class Stored(unittest.TestCase):
    def setUp(self):
        self.previous=store.DATA;self.root=store.ROOT/'.local'/'checks'/('derivation-'+store.uid());store.DATA=self.root
        self.addCleanup(self.cleanup)
        catalog.init()
        pdf=fitz.open();pdf.new_page().insert_text((40,50),fx.QUOTE+' and derivations.');content=pdf.tobytes();pdf.close()
        self.pid=catalog.import_paper('qse-like.pdf',content)[0]['id']
        for lemma in derivation.lemma_list():
            if lemma['lemma_id']!='frechet_max':derivation.lemma_approve(lemma['lemma_id'],lemma['revision'],'Test economist','Checked the generic derivation')

    def cleanup(self):
        store.DATA=self.previous
        if self.root.resolve().is_relative_to(store.ROOT/'.local'/'checks'):shutil.rmtree(self.root,ignore_errors=True)

    def save(self,doc,reason='fixture'):
        current=derivation.get(self.pid)
        return derivation.save(self.pid,doc,current['revision'] if current else 0,'Test agent',reason)

    def status(self,record,sid):return record['verification']['steps'][sid]['effective_status']
    def step_codes(self,record,sid):
        s=record['verification']['steps'][sid];return codes(s['issues'])|{c['status'] for c in s['checks']}

    # --- lemmas -----------------------------------------------------------
    def test_seed_lemmas_are_machine_verified_and_approval_is_revision_bound(self):
        rows={l['lemma_id']:l for l in derivation.lemma_list()}
        self.assertEqual(set(rows),{'cd_two_good','ces_two_good','frechet_max'})
        self.assertEqual(rows['frechet_max']['status'],'machine_verified')
        self.assertEqual(rows['ces_two_good']['status'],'approved')
        for lemma_id in rows:
            report=rows[lemma_id]['verification']
            self.assertTrue(all(s['status'] in ('verified','declared') for s in report['steps'].values()),lemma_id)
        self.assertIsNone(derivation.lemma_lookup('frechet_max',1))
        self.assertIsNotNone(derivation.lemma_lookup('ces_two_good',1))
        self.assertIsNone(derivation.lemma_lookup('ces_two_good',2))
        with self.assertRaises(ValueError):derivation.lemma_approve('frechet_max',2,'Test economist','wrong revision')
        doc=copy.deepcopy(rows['cd_two_good']['document']);doc['notes']='edited'
        saved=derivation.lemma_save('cd_two_good',doc,1,'Test editor','note')
        self.assertEqual((saved['revision'],saved['status']),(2,'machine_verified'))
        self.assertIsNone(derivation.lemma_lookup('cd_two_good',1))
        bad=copy.deepcopy(doc);bad['steps'][2]['results'][0]['rhs']='v/(P**alpha*r**alpha)'
        self.assertEqual(derivation.lemma_save('cd_two_good',bad,2,'Test editor','break')['status'],'draft')
        with self.assertRaises(ValueError):derivation.lemma_approve('cd_two_good',3,'Test economist','draft cannot be approved')

    # --- full chain -------------------------------------------------------
    def test_fixture_verifies_and_gate_waits_for_human_review_of_uncheckable_steps(self):
        started=time.monotonic();record=self.save(fx.qse_chain())
        self.assertLess(time.monotonic()-started,60)
        steps=record['verification']['steps']
        for sid in ('s02','s04','s06','s07','s08','s11','s13','s15','s17','s18','s19','s21','s22','s24'):
            self.assertEqual(steps[sid]['status'],'verified',(sid,steps[sid]))
        for sid in ('s01','s03','s05','s09','s10','s12','s14','s16','s20'):self.assertEqual(steps[sid]['status'],'declared',sid)
        self.assertEqual({steps['s23']['status'],steps['s25']['status']},{'needs_review'})
        self.assertEqual([c['status'] for c in steps['s17']['checks']],['pass','pass'])
        self.assertTrue(all(v['covered_by'] and v['grounded'] for v in record['verification']['equations'].values()))
        gate=record['gate'];self.assertFalse(gate['passed'])
        self.assertEqual({i['step_id'] for i in gate['blocking']},{'s23','s25'})
        for sid in ('s23','s25'):derivation.review_step(self.pid,sid,record['revision'],'Test economist','accept','Goods clearing and algorithm match the paper')
        self.assertTrue(derivation.gate(self.pid)['passed'])
        self.assertEqual(self.status(derivation.get(self.pid),'s23'),'reviewed')
        text=derivation.render_markdown(derivation.get(self.pid))
        self.assertIn('$$',text);self.assertIn('Trade share',text);self.assertIn('(9)',text);self.assertIn('\\mathcal L',text)

    def test_mutations_are_caught(self):
        self.save(fx.qse_chain())
        def set_rhs(sid,rhs,index=0):
            def apply(doc):fx.find(doc,sid)['results'][index]['rhs']=rhs
            return apply
        def edit(fn):return fn
        mutations={
            'undeclared V tilde':(set_rhs('s04','v[n]/(Pt[n]**alpha*r[n]**(1-alpha))'),'s04','undeclared_symbol'),
            'U written as V':(edit(lambda d:(fx.find(d,'s01')['results'][0].update(lhs='V[n]'),fx.find(d,'s01')['detail'].update(defines=['V']))),('s01','s03'),'redefined_symbol'),
            'dropped 1-alpha':(set_rhs('s22','1/alpha*w[n]*L[n]/H[n]'),'s22','fail'),
            'swapped trade index':(set_rhs('s17',fx.PI9.replace('d[n,i]','d[i,n]',1)),'s17','fail'),
            'wrong population exponent':(set_rhs('s24',fx.V14.replace('L[n]**(-(sigma','L[n]**((sigma')),'s24','fail'),
            'missing Lagrangian':(edit(lambda d:fx.find(d,'s02')['detail'].update(lagrangian_latex='')),'s02','missing_field'),
            'wrong multiplier':(edit(lambda d:fx.find(d,'s02')['checks'][0]['solution'].__setitem__(2,fx.eq('mu[n]','v[n]'))),'s02','fail'),
            'rewrite source not a premise':(edit(lambda d:fx.find(d,'s19')['premises'].remove('s17')),'s19','use_not_premise'),
            'lemma not approved at revision':(edit(lambda d:fx.find(d,'s06')['detail'].update(lemma_revision=2)),'s06','lemma_unapproved'),
            'index mismatch':(set_rhs('s23','Sum(pi[k,i]*w[n]*L[n],(k,1,N))'),'s23','index_mismatch'),
            'wrong markup':(edit(lambda d:(fx.find(d,'s08')['results'][0].update(rhs='sigma/(sigma+1)*w[i]/A[i]'),fx.find(d,'s08')['checks'][0]['solution'][0].update(rhs='sigma/(sigma+1)*w[i]/A[i]'))),'s08','fail'),
            'scalar indexed':(set_rhs('s04','v[n]/(P[n]**alpha[n]*r[n]**(1-alpha))'),'s04','index_arity'),
            'missing evidence':(edit(lambda d:fx.find(d,'s15').update(evidence=[])),'s15','missing_evidence'),
            'no checks and no reason':(edit(lambda d:fx.find(d,'s18').update(checks=[])),'s18','missing_field'),
            'wrong firm size':(set_rhs('s11','sigma*A[i]*F'),'s11','fail'),
            'cycle':(edit(lambda d:fx.find(d,'s05')['premises'].append('s07')),('s05','s06','s07'),'cycle'),
        }
        for name,(mutate,sids,expected) in mutations.items():
            with self.subTest(name):
                doc=fx.qse_chain();mutate(doc)
                record=self.save(doc,name)
                sids=(sids,) if isinstance(sids,str) else sids
                sid=next((s for s in sids if expected in self.step_codes(record,s)),sids[0])
                self.assertIn(expected,self.step_codes(record,sid),record['verification']['steps'][sid])
                self.assertIn(self.status(record,sid),('invalid','failed'))
                self.assertFalse(record['gate']['passed'])
                self.assertIn(sid,{i['step_id'] for i in record['gate']['blocking']})
        doc=fx.qse_chain();doc['paper_equations'].append({'label':'(16)','section':'3','latex':'','in_scope':True,'evidence':copy.deepcopy(fx.REF)})
        record=self.save(doc,'orphan equation')
        self.assertIn('uncovered_equation',codes(record['verification']['issues']));self.assertFalse(record['gate']['passed'])
        doc=fx.qse_chain();doc['steps'].append(fx.step('s99','algebra','Floating identity',[],[fx.eq('alpha','alpha')],[fx.check('identity')]))
        self.assertIn('ungrounded',self.step_codes(self.save(doc,'ungrounded'),'s99'))
        # Loopholes: an unproved extra result, a derived claim relabelled as a definition, a size-one probe.
        doc=fx.qse_chain();fx.find(doc,'s21')['results'].append(fx.eq('r[n]','w[n]'))
        self.assertIn('unchecked_result',self.step_codes(self.save(doc,'unproved extra result'),'s21'))
        doc=fx.qse_chain();s11=fx.find(doc,'s11');s11.update(type='definition',checks=[])
        record=self.save(doc,'derived claim as definition')
        self.assertEqual(self.status(record,'s11'),'needs_review');self.assertFalse(record['gate']['passed'])
        doc=fx.qse_chain();fx.find(doc,'s17')['checks'][0]['sizes']=[{'symbol':'N','value':1}]
        self.assertIn('check_error',self.step_codes(self.save(doc,'size one'),'s17'))
        # Found in the QSE pilot: a scalar "defined" by an indexed expression silently claims it is
        # constant across the index; a definition that also constrains its symbol is a condition.
        doc=fx.qse_chain();doc['symbols'].append(fx.sym('Vbar','common utility','definition'))
        doc['steps'].append(fx.step('s98','definition','Common utility',['s04'],[fx.eq('Vbar','V[n]')],defines=['Vbar']))
        self.assertIn('index_mismatch',self.step_codes(self.save(doc,'scalar from indexed'),'s98'))
        doc=fx.qse_chain();fx.find(doc,'s09')['results'].append(fx.eq('p[n,i]','d[n,i]*w[i]'))
        self.assertEqual(self.status(self.save(doc,'definition with a constraint'),'s09'),'needs_review')
        record=self.save(fx.qse_chain(),'restore')
        self.assertTrue(all(record['verification']['steps'][s]['status']!='failed' for s in record['verification']['steps']))

    def test_failure_feedback_names_the_step_and_counterexample(self):
        doc=fx.qse_chain();fx.find(doc,'s22')['results'][0]['rhs']='1/alpha*w[n]*L[n]/H[n]'
        self.save(doc)
        items=derivation.feedback(self.pid)
        item=next(i for i in items if i.get('step_id')=='s22')
        self.assertTrue(any(c['status']=='fail' and c.get('counterexample') for c in item['checks']),item)

    # --- patch, cache, reviews --------------------------------------------
    def test_patch_reverifies_only_changed_and_downstream_steps(self):
        record=self.save(fx.qse_chain())
        s21=copy.deepcopy(fx.find(record['document'],'s21'));s21['explanation']='Income equals wages plus redistributed rents.'
        changes={'steps_update':[s21],'steps_add':[],'steps_remove':[],'symbols_upsert':[],'symbols_remove':[],'assumptions_upsert':[],'assumptions_remove':[],'paper_equations_upsert':[],'reason':'clarify'}
        patched=derivation.patch(self.pid,changes,record['revision'],'Test agent','clarify')
        steps=patched['verification']['steps']
        self.assertEqual(patched['revision'],record['revision']+1)
        self.assertFalse(steps['s21']['cached']);self.assertFalse(steps['s24']['cached'])
        for sid in ('s02','s15','s17','s22'):self.assertTrue(steps[sid]['cached'],sid)
        with self.assertRaises(ValueError):derivation.patch(self.pid,changes,record['revision'],'Test agent','stale revision')
        bad={**changes,'steps_update':[{**s21,'id':'nope'}]}
        with self.assertRaises(ValueError):derivation.patch(self.pid,bad,patched['revision'],'Test agent','unknown step')

    def test_upstream_edit_invalidates_downstream_review(self):
        record=self.save(fx.qse_chain())
        derivation.review_step(self.pid,'s23',record['revision'],'Test economist','accept','ok')
        s17=copy.deepcopy(fx.find(record['document'],'s17'));s17['operation']='substitute (8) into the share, then simplify'
        changes={'steps_update':[s17],'steps_add':[],'steps_remove':[],'symbols_upsert':[],'symbols_remove':[],'assumptions_upsert':[],'assumptions_remove':[],'paper_equations_upsert':[],'reason':'edit'}
        patched=derivation.patch(self.pid,changes,record['revision'],'Test agent','edit')
        self.assertEqual(self.status(patched,'s23'),'needs_review')
        self.assertNotEqual(patched['verification']['steps']['s23']['digest'],record['verification']['steps']['s23']['digest'])

    def test_review_rules(self):
        record=self.save(fx.qse_chain())
        with self.assertRaises(ValueError):derivation.review_step(self.pid,'s17',record['revision'],'Test economist','accept','machine verified already')
        with self.assertRaises(ValueError):derivation.review_step(self.pid,'s23',record['revision']+1,'Test economist','accept','stale')
        with self.assertRaises(ValueError):derivation.review_step(self.pid,'s23',record['revision'],'Test economist','accept','')
        with self.assertRaises(ValueError):derivation.review_step(self.pid,'s23',record['revision'],'Test economist','maybe','x')
        derivation.review_step(self.pid,'s23',record['revision'],'Test economist','reject','Numeraire is not stated as in the paper')
        current=derivation.get(self.pid)
        self.assertEqual(self.status(current,'s23'),'rejected')
        self.assertIn('s23',{i['step_id'] for i in current['gate']['blocking']})

    def test_ai_supplied_formula_assumption_is_an_axiom_a_human_must_accept(self):
        doc=fx.qse_chain();doc['assumptions'].append(fx.assumption('A9','other','Firm output shortcut',[fx.eq('x[i]','(sigma-1)*A[i]*F')],origin='ai_supplement'))
        fx.find(doc,'s11')['premises'].append('A9')
        record=self.save(doc)
        self.assertIn('A9',{i['step_id'] for i in record['gate']['blocking']})
        self.assertIn('A9',{i['step_id'] for i in derivation.feedback(self.pid)})
        for sid in ('s23','s25'):derivation.review_step(self.pid,sid,record['revision'],'Test economist','accept','ok')
        self.assertFalse(derivation.gate(self.pid)['passed'])
        derivation.review_step(self.pid,'A9',record['revision'],'Test economist','reject','Not an assumption of the paper')
        self.assertFalse(derivation.gate(self.pid)['passed'])
        derivation.review_step(self.pid,'A9',record['revision'],'Test economist','accept','Equivalent to free entry with the markup')
        self.assertTrue(derivation.gate(self.pid)['passed'])
        # Editing the axiom invalidates its acceptance.
        doc['assumptions'][-1]['formulas'][0]['rhs']='sigma*A[i]*F'
        self.assertIn('A9',{i['step_id'] for i in self.save(doc,'edit axiom')['gate']['blocking']})

    # --- storage contract -------------------------------------------------
    def test_save_contract(self):
        with self.assertRaises(ValueError):derivation.save(self.pid,fx.qse_chain(),3,'Test agent','wrong first revision')
        record=self.save(fx.qse_chain())
        with self.assertRaises(ValueError):derivation.save(self.pid,fx.qse_chain(),0,'Test agent','stale')
        broken=fx.qse_chain();del broken['steps']
        with self.assertRaises(ValueError):derivation.save(self.pid,broken,record['revision'],'Test agent','shape')
        short=fx.qse_chain();fx.find(short,'s15')['evidence']=[{'page':1,'quote':'short','asset_id':''}]
        with self.assertRaises(ValueError):derivation.save(self.pid,short,record['revision'],'Test agent','short quote')
        self.save(fx.qse_chain(),'second')
        self.assertEqual([h['revision'] for h in derivation.history(self.pid)],[1,2])
        self.assertEqual(fx.find(derivation.get(self.pid)['document'],'s15')['evidence'][0]['verification'],'text')
        with store.db() as c:c.execute('DELETE FROM papers WHERE id=?',(self.pid,))
        self.assertIsNone(derivation.get(self.pid))


if __name__=='__main__':unittest.main()
