"""Recover documented symbols without inventing meanings or weakening proof checks."""
import copy
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import derivation,derivation_agent
from derivation_symbols import guard_symbol_removals,propose_history_recovery
from fixture_derivation import qse_chain,sym,step,eq


class SymbolIntegrity(unittest.TestCase):
    def setUp(self):self.doc=qse_chain()

    def test_patch_cannot_remove_a_referenced_symbol(self):
        with self.assertRaisesRegex(ValueError,'symbol_still_referenced.*H'):
            derivation.apply_patch(self.doc,{'symbols_remove':['H']})
        self.assertIn('H',{s['name'] for s in self.doc['symbols']})

    def test_references_in_checks_and_assumptions_also_block_removal(self):
        doc=copy.deepcopy(self.doc);doc['steps']=[]
        doc['assumptions'][0]['formulas']=[eq('H[n]','1')]
        with self.assertRaisesRegex(ValueError,'symbol_still_referenced'):
            guard_symbol_removals(doc,{**doc,'symbols':[s for s in doc['symbols'] if s['name']!='H']})
        doc['assumptions']=[];doc['steps']=[step('x','algebra','check',[],[eq('1','1')])]
        from fixture_derivation import check
        doc['steps'][0]['checks']=[check('identity',expression='H[n]')]
        with self.assertRaisesRegex(ValueError,'symbol_still_referenced'):
            guard_symbol_removals(doc,{**doc,'symbols':[s for s in doc['symbols'] if s['name']!='H']})

    def test_unused_symbol_can_be_removed(self):
        self.doc['symbols'].append(sym('unused','unused'))
        result=derivation.apply_patch(self.doc,{'symbols_remove':['unused']})
        self.assertNotIn('unused',{s['name'] for s in result['symbols']})

    def test_atomic_name_and_index_normalization_is_allowed(self):
        historical=copy.deepcopy(self.doc)
        symbol=next(s for s in historical['symbols'] if s['name']=='H');symbol['name']='H[n]'
        canonical=copy.deepcopy(symbol);canonical['name']='H'
        result=derivation.apply_patch(historical,{'symbols_remove':['H[n]'],'symbols_upsert':[canonical]})
        self.assertIn('H',{s['name'] for s in result['symbols']})
        self.assertEqual(result['steps'],historical['steps'])

    def test_removal_with_inconsistent_replacement_is_rejected(self):
        replacement=next(copy.deepcopy(s) for s in self.doc['symbols'] if s['name']=='H');replacement['name']='H_new'
        with self.assertRaisesRegex(ValueError,'symbol_still_referenced'):
            derivation.apply_patch(self.doc,{'symbols_remove':['H'],'symbols_upsert':[replacement]})

    def test_recovery_uses_historical_meaning_and_preserves_checks(self):
        historical=copy.deepcopy(self.doc)
        symbol=next(s for s in historical['symbols'] if s['name']=='H');symbol['name']='H[n]'
        current=copy.deepcopy(self.doc);current['symbols']=[s for s in current['symbols'] if s['name']!='H']
        restored,report=propose_history_recovery(current,historical,3)
        restored_h=next(s for s in restored['symbols'] if s['name']=='H')
        self.assertEqual(restored_h['meaning'],symbol['meaning'])
        self.assertEqual(restored_h['indices'],symbol['indices'])
        self.assertEqual(restored['steps'],current['steps'])
        self.assertEqual(restored['assumptions'],current['assumptions'])
        self.assertIn('H',[s['name'] for s in report['recovered']])

    def test_unknown_definitions_are_reported_without_guessing(self):
        current=copy.deepcopy(self.doc);current['steps'][0]['results'].append(eq('unknown[n]','1'))
        restored,report=propose_history_recovery(current,self.doc,3)
        self.assertNotIn('unknown',{s['name'] for s in restored['symbols']})
        self.assertIn('unknown',[s['name'] for s in report['no_history']])

    def test_ambiguous_history_is_not_silently_merged(self):
        historical=copy.deepcopy(self.doc)
        symbol=next(s for s in historical['symbols'] if s['name']=='H')
        historical['symbols'].append({**symbol,'name':'H[i]','meaning':'different concept'})
        current=copy.deepcopy(self.doc);current['symbols']=[s for s in current['symbols'] if s['name']!='H']
        restored,report=propose_history_recovery(current,historical,3)
        self.assertNotIn('H',{s['name'] for s in restored['symbols']})
        self.assertIn('H',[s['name'] for s in report['ambiguous']])

    def test_model_specific_index_alias_does_not_change_other_models(self):
        historical=copy.deepcopy(self.doc)
        historical['symbols'].append(sym('pop[n]','city population',indices=['n'],section='4'))
        current=copy.deepcopy(self.doc)
        current['scope']['sections']=['3','4']
        current['steps'].append(step('city','definition','city',[],[eq('pop[n]','pop[n]')],section='4',defines=['pop[n]']))
        restored,_=propose_history_recovery(current,historical,3,index_aliases={'4':{'n':'n4'}})
        pop=next(s for s in restored['symbols'] if s['name']=='pop')
        self.assertEqual(pop['indices'],['n4'])
        self.assertEqual(restored['steps'][-1]['results'][0]['lhs'],'pop[n4]')
        self.assertEqual(restored['steps'][:-1],current['steps'][:-1])

    def test_compact_context_retains_meanings_and_provenance_notes(self):
        symbol=self.doc['symbols'][0];symbol['note']='history provenance'
        compact=derivation_agent._compact(self.doc)
        self.assertEqual(compact['symbols'][0]['meaning'],symbol['meaning'])
        self.assertEqual(compact['symbols'][0]['note'],'history provenance')


from test_evaluation import Base
import catalog,store


class PersistedSymbolIntegrity(Base):
    def test_full_save_cannot_delete_a_used_symbol(self):
        doc=qse_chain()
        with patch.object(catalog,'check_evidence',side_effect=lambda pid,refs,*args:refs):
            first=derivation.save(self.pid,doc,0,'test','original')
            removed=copy.deepcopy(doc);removed['symbols']=[s for s in doc['symbols'] if s['name']!='H']
            with self.assertRaisesRegex(ValueError,'symbol_still_referenced'):
                derivation.save(self.pid,removed,first['revision'],'test','unsafe delete')
        self.assertEqual(derivation.get(self.pid)['revision'],first['revision'])
