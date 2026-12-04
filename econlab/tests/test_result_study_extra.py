"""Regression coverage for result-oriented replication studies."""
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from test_result_study import StudyBase

import catalog
import store


class ProcessOnlyLibrary(unittest.TestCase):
    def test_reading_a_legacy_library_and_creating_its_first_study(self):
        import result_study as rs

        with TemporaryDirectory() as directory, patch.object(store, 'DATA', Path(directory)):
            with store.db() as c:
                c.execute('CREATE TABLE papers(id TEXT PRIMARY KEY)')
                c.execute("INSERT INTO papers VALUES('p')")
            self.assertEqual(rs.list('p'), [])
            self.assertEqual(rs.knowledge_list(paper_id='p'), [])
            self.assertIsNone(rs.current_digest('unknown'))
            with self.assertRaises(ValueError):
                rs.review_basis('unknown', 1)
            with store.db() as c:
                self.assertIsNone(c.execute("SELECT 1 FROM sqlite_master WHERE name='result_studies'").fetchone())
            created = rs.create('p', '首个研究', '研究员')
            self.assertEqual(rs.list('p')[0]['id'], created['id'])


class SolverIsolation(StudyBase):
    def test_copy_rechecks_current_asset_roles(self):
        rs = self.rs
        rs.save(self.sid, self.doc(), 0, 'Codex', '')
        rs.solver_save(self.sid, 'def run(request, workdir):\n    return {}\n', 'Codex', '')
        with store.db() as db:
            db.execute("UPDATE assets SET role='reference' WHERE id=?", (self.geo['id'],))
        attempted = []
        record, = rs.run(self.sid, [('base', '')], executor=lambda *args: attempted.append(args))
        self.assertEqual(attempted, [])
        self.assertEqual(record['status'], 'failed')
        self.assertIn('参考答案', record['error'])
        data_dir = store.DATA / 'runs' / record['id'] / 'data'
        self.assertFalse(any(p.is_file() for p in data_dir.rglob('*')))

    def test_basename_collisions_and_bad_output_are_isolated(self):
        rs = self.rs
        extra = catalog.add_asset(self.pid, 'geo.json', b'{"region":17}', 'data')
        doc = self.doc()
        doc['model']['input_assets'].append(extra['id'])
        with store.db() as db:
            db.execute('UPDATE assets SET name=? WHERE id=?', ('../../geo.json', self.geo['id']))
        rs.save(self.sid, doc, 0, 'Codex', '')
        rs.solver_save(self.sid, 'def run(request, workdir):\n    return {}\n', 'Codex', '')
        def execute(root, command, env, timeout):
            self.assertEqual({p.name for p in (root / 'data').iterdir()},
                             {a['id'] + '_geo.json' for a in (extra, self.geo)})
            self.assertFalse((root / 'geo.json').exists())
            (root / 'result.json').write_text('{"price": NaN}', encoding='utf-8')
            return {'exitCode': 0, 'stdout': 'ran test', 'stderr': 'diagnostics'}
        record, = rs.run(self.sid, [('base', '')], executor=execute)
        self.assertEqual(record['status'], 'failed')
        with store.db() as db:
            data = store.decode(db.execute('SELECT result FROM result_runs WHERE id=?',
                                           (record['id'],)).fetchone()[0])
        self.assertEqual(data['stdout'], 'ran test')
        self.assertEqual(data['stderr'], 'diagnostics')
        self.assertNotIn('outputs', record)


class StudyRevisions(StudyBase):
    def test_confirmation_follows_content_and_history_survives_competing_saves(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier

        rs = self.rs
        first = rs.save(self.sid, self.doc(), 0, '研究员', '拟定')
        rs.confirm(self.sid, 1, '研究员', '')
        barrier = Barrier(2)

        def edit(note):
            doc = self.doc()
            doc['notes'] = note
            barrier.wait(timeout=10)
            try:
                return rs.save(self.sid, doc, 1, '研究员', note)['revision']
            except ValueError:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(pool.map(edit, ['编辑一', '编辑二']), [2, None])
        self.assertFalse(rs.list(self.pid)[0]['confirmed'])
        restored = rs.save(self.sid, self.doc(), 2, '研究员', '恢复内容')
        self.assertEqual(restored['digest'], first['digest'])
        self.assertTrue(restored['confirmation']['current'])
        self.assertTrue(rs.review_basis(self.sid, 3)['confirmed'])
        self.assertEqual([h['revision'] for h in rs.history(self.sid)], [1, 2, 3])

    def test_deleting_a_study_cascades_only_its_records(self):
        rs = self.rs
        survivor = rs.create(self.pid, '第二个研究', '研究员')['id']
        rs.save(self.sid, self.doc(), 0, '研究员', '拟定')
        rs.confirm(self.sid, 1, '研究员', '')
        rs.knowledge_save(self.sid, 'rv1', '', '', '摘要', '研究员')
        rs.delete(self.sid)
        self.assertIsNone(rs.current_digest(self.sid))
        self.assertEqual(rs.knowledge_list(paper_id=self.pid), [])
        self.assertEqual(rs.history(self.sid), [])
        self.assertEqual([s['id'] for s in rs.list(self.pid)], [survivor])


class StudyEvidence(StudyBase):
    @staticmethod
    def executor(root, command, env, timeout):
        # This fixture supplies deterministic result bytes through the executor contract.
        (root / 'result.json').write_text('{"U":[1.0,2.0]}', encoding='utf-8')
        return {'exitCode': 0, 'stdout': '', 'stderr': ''}

    def prepare(self, doc):
        rs = self.rs
        rs.save(self.sid, doc, 0, '研究员', '拟定')
        rs.solver_save(self.sid, 'def run(request, workdir):\n    return {}\n', '研究员', '求解器')
        rs.run(self.sid, executor=self.executor)

    def test_original_files_and_paper_owned_runs_invalidate_comparisons(self):
        rs = self.rs
        doc = self.doc()
        doc['residual_cases'] = []
        doc['variants'] = []
        rid = store.uid()
        with store.db() as c:
            c.execute('INSERT INTO runs(id,paper_id,result) VALUES(?,?,?)',
                      (rid, self.pid, store.encode({'outputs': {'v': [3, 4]}})))
        doc['indicators'][1]['original'] = {
            'sources': [{'alias': 'r', 'ref': 'run:' + rid}], 'define': [], 'expr': 'r.v[1]'}
        self.prepare(doc)
        rs.compute_evidence(self.sid)
        def comparison():
            return rs.current_evidence(self.sid)['indicator_compare']

        self.assertEqual(comparison()['payload']['indicators'][1]['original']['value'], 4)
        with store.db() as c:
            c.execute('UPDATE runs SET paper_id=? WHERE id=?', ('unrelated-paper', rid))
        self.assertIsNone(comparison())
        rs.compute_evidence(self.sid)
        self.assertTrue(comparison()['payload']['indicators'][1]['original']['error'])
        catalog.asset_path(self.ref['id']).write_text('{"dV":[-1]}', encoding='utf-8')
        self.assertIsNone(comparison())

    def test_mask_indicator_controls_original_availability(self):
        rs = self.rs
        doc = self.doc()
        doc['residual_cases'] = []
        doc['variants'] = []
        doc['indicators'][1]['original'] = None
        claim = doc['cards'][0]['conclusions'][0]['claims'][0]
        claim.update(expr='dW', expect='nonnegative', mask='dW1 >= 0')
        self.prepare(doc)
        rs.compute_evidence(self.sid)
        evidence = rs.current_evidence(self.sid)
        conclusion = evidence['indicator_compare']['payload']['conclusions'][0]
        self.assertEqual(conclusion['alt']['status'], 'consistent')
        self.assertIsNone(conclusion['original'])
        self.assertIsNone(conclusion['agree'])
        self.assertIsNone(evidence['robustness'])
        self.assertIsNone(rs.gates(self.sid)['alt_residuals'])

    def test_default_executor_uses_the_sandbox(self):
        rs = self.rs
        doc = self.doc()
        rs.save(self.sid, doc, 0, '研究员', '拟定')
        code = 'raise RuntimeError("只能在沙箱中导入")\ndef run(request, workdir):\n    return {}\n'
        rs.solver_save(self.sid, code, '研究员', '')
        with patch('sandbox_runtime.Command') as command_class:
            def execute(command, env, timeout):
                root = command_class.call_args.args[0]
                self.assertEqual(command[:3], [sys.executable, '-I', '-c'])
                self.assertEqual((root / 'tool.py').read_text(encoding='utf-8'), code)
                return self.executor(root, command, env, timeout)
            command_class.return_value.execute.side_effect = execute
            result = rs.run(self.sid, [('base', '')], timeout=5)
            command_class.return_value.execute.assert_called_once()
        self.assertEqual(result[0]['status'], 'passed')


class StudyValidation(StudyBase):
    def test_only_a_library_methods_source_paper_can_supply_inputs(self):
        import fitz

        with fitz.open() as pdf:
            pdf.new_page().insert_text((40, 50), 'An independent source for another model.')
            source_pid = catalog.import_paper('alternative.pdf', pdf.tobytes())[0]['id']
        asset = catalog.add_asset(source_pid, 'calibration.json', b'{}', 'data')
        method = catalog.create_method(self.pid, '本论文的方法', {'equations': 'Y=X'})
        doc = self.doc()
        doc['model'].update(origin='library', method_id=method['id'], source_paper_id=source_pid,
                            input_assets=[asset['id']])
        with self.assertRaisesRegex(ValueError, '方法的来源'):
            self.rs.save(self.sid, doc, 0, '研究员', '')
        method = catalog.create_method(source_pid, '来源论文的方法', {'equations': 'Y=2*X'})
        doc['model']['method_id'] = method['id']
        self.assertEqual(self.rs.save(self.sid, doc, 0, '研究员', '')['revision'], 1)

    def test_unaliased_residual_without_extra_result_selectors(self):
        from test_result_study import chain

        rs = self.rs
        doc = self.doc()
        case = doc['residual_cases'][0]
        case.pop('results')
        case['steps'] = ['t2']
        case['sources'][0]['alias'] = ''
        for binding in case['bindings']:
            binding['expr'] = binding['symbol']
        doc['cards'][0]['conclusions'][0]['claims'][0]['expr'] = ' dW '
        rs.save(self.sid, doc, 0, '研究员', '')
        model = chain()
        model['steps'] = [model['steps'][1]]
        model['paper_equations'] = [model['paper_equations'][1]]
        rs.derivation_save(self.sid, model, 0, '研究员', '')
        rs.solver_save(self.sid, 'def run(request, workdir):\n    return {}\n', '研究员', '')

        def executor(root, command, env, timeout):
            outputs = {'A': [1], 'w': [1], 'L': [1], 'pi': [[1]], 'sigma': 3, 'd': [[1]]}
            (root / 'result.json').write_text(store.encode(outputs), encoding='utf-8')
            return {'exitCode': 0, 'stdout': '', 'stderr': ''}

        rs.run(self.sid, [('base', '')], executor=executor)
        rs.compute_evidence(self.sid)
        report = rs.current_evidence(self.sid)['residual'][0]['evidence']['payload']
        self.assertEqual(report['status'], 'pass', report)

    def test_pure_patch_result_is_independent_of_both_inputs(self):
        from copy import deepcopy
        import derivation
        from test_result_study import chain

        source = chain()
        changes = {'steps_update': [deepcopy(source['steps'][0])]}
        result = derivation.apply_patch(source, changes)
        result['steps'][0]['detail']['defines'].clear()
        self.assertEqual(source['steps'][0]['detail']['defines'], ['P'])
        self.assertEqual(changes['steps_update'][0]['detail']['defines'], ['P'])
        changes['steps_remove'] = ['t1']
        with self.assertRaisesRegex(ValueError, 'duplicate_patch_target'):
            derivation.apply_patch(source, changes)


class MaskedIndicators(StudyBase):
    def test_mask_keeps_finite_entries_and_variant_comparison_uses_its_own_runs(self):
        rs = self.rs
        doc = self.doc()
        doc['residual_cases'] = []
        doc['indicators'][0]['alt'] = {'sources': [{'alias': 'b', 'scenario': 'base'}], 'expr': '1/(b.U-1)'}
        doc['indicators'][1]['alt'] = {'sources': [{'alias': 'b', 'scenario': 'base', 'variant': 's3'}],
                                      'expr': 'b.U', 'define': [{'name': 'x', 'expr': 'undefined'}]}
        doc['cards'][0]['conclusions'][0]['claims'][0]['mask'] = 'dW1 == 2'
        rs.save(self.sid, doc, 0, '研究员', '掩码比较')
        rs.solver_save(self.sid, 'def run(request, workdir):\n    return {}\n', '研究员', '')

        def executor(root, command, env, timeout):
            request = store.decode((root / 'request.json').read_text(encoding='utf-8'))
            values = [1, 1] if request['variant'] == 's3' else [1, 2]
            (root / 'result.json').write_text(store.encode({'U': values}), encoding='utf-8')
            return dict(exitCode=0, stdout='', stderr='')

        rs.run(self.sid, [('base', vid) for vid in ('', 's3', 's8')], executor=executor)
        rs.compute_evidence(self.sid)
        evidence = rs.current_evidence(self.sid)
        comparison = evidence['indicator_compare']['payload']
        self.assertTrue(comparison['indicators'][0]['alt']['error'])
        self.assertEqual(comparison['conclusions'][0]['alt']['status'], 'consistent')
        robustness = evidence['robustness']['payload']
        self.assertEqual(robustness['conclusions'], [{'conclusion_id': 'Q1C1', 'total': 2, 'holds': 1, 'share': 0.5}])
