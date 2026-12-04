"""Edge cases for result rubric scoring, adjudication, and study-backed reviews."""
import copy
import sys
from types import SimpleNamespace
from unittest.mock import patch

from test_result_scoring import HOST, ResultBase, basis, ev, items


class ResultScoringExtra(ResultBase):
    def test_mixed_scopes_in_one_dimension_with_fractional_weights(self):
        rubric = copy.deepcopy(self.result)
        rubric['dimensions'][0]['checkpoints'][1]['scopes'] = ['conclusion']
        rubric['threshold'] = 78.07
        saved = ev.rubric_save(rubric, 'R', '逐条评价可比指标')
        doc = basis((saved['id'], saved['version']))
        question = doc['questions'][0]
        question.update(weight=100, core=False, dimensions=['comparability'])
        doc['questions'] = [question]
        first, second = question['conclusions']
        first['weight'], second['weight'] = 80.2, 19.8
        verdicts = [{'scope': scope, 'checkpoint_id': cid, 'tier': tier, 'evidence': list(HOST)}
                    for scope, cid, tier in [('Q1', 'O1', 'full'), ('Q1', 'O3', 'half'),
                                             ('Q1:Q1C1', 'O2', 'full')]]
        review = self.record(doc, verdicts, status=[{'scope': 'Q1', 'status': 'complete'}])
        score = review['final_score']
        row, = score['scopes']
        dim, = row['dimensions']
        self.assertEqual((dim['earned'], dim['applicable'], dim['pending_points']), (15.614, 20, 1.386))
        self.assertEqual((score['total'], score['upper_bound'], score['passed']), (78.07, 85, True))
        self.assertEqual(score['pending'], [{'scope': 'Q1:Q1C2', 'checkpoint_id': 'O2', 'points': 1.386}])
        self.assertEqual(row['conclusion_scores'], [
            {'conclusion_id': 'Q1C1', 'weight': 80.2, 'earned': 7, 'applicable': 7, 'pending_points': 0},
            {'conclusion_id': 'Q1C2', 'weight': 19.8, 'earned': 0, 'applicable': 7, 'pending_points': 7},
        ])
        amended = ev.adjudicate(review['id'], 'O2', 'Q1:Q1C2', 'half', 'R', '核对数据')
        self.assertEqual(amended['score'], score)
        self.assertEqual(amended['final_score']['total'], 81.535)
        self.assertEqual(amended['final_score']['pending'], [])

    def test_not_started_suppresses_conclusion_subscope_pending(self):
        doc = basis()
        verdicts = [v for v in self.verdicts(doc) if v['scope'] == 'Q2']
        statuses = [{'scope': 'Q1', 'status': 'not_started'}, {'scope': 'Q2', 'status': 'complete'}]
        review = self.record(doc, verdicts, status=statuses)
        score = review['final_score']
        self.assertEqual((score['total'], score['upper_bound'], score['pending']), (40, 40, []))
        q1 = next(q for q in score['scopes'] if q['scope'] == 'Q1')
        self.assertEqual(q1['status'], 'not_started')
        self.assertEqual(q1['score'], 0)
        changed = ev.adjudicate_scope(review['id'], 'Q1', 'partial', 'R', '研究已开展')
        self.assertEqual(changed['final_score']['upper_bound'], 100)
        self.assertIn('Q1:Q1C2', {p['scope'] for p in changed['final_score']['pending']})

    def test_zero_weight_conclusion_still_has_a_pending_verdict(self):
        doc = basis()
        first, second = doc['questions'][0]['conclusions']
        first['weight'], second['weight'] = 100, 0
        review = self.record(doc, self.verdicts(doc, skip={('Q1:Q1C2', 'C1')}))
        score = review['final_score']
        self.assertEqual((score['total'], score['upper_bound']), (100, 100))
        self.assertEqual(score['pending'], [{'scope': 'Q1:Q1C2', 'checkpoint_id': 'C1', 'points': 0}])
        q1 = next(q for q in score['scopes'] if q['scope'] == 'Q1')
        self.assertEqual(q1['status'], 'pending_verification')
        self.assertEqual(q1['conclusion_scores'][1]['pending_points'], 12)
        self.assertFalse(score['passed'])

    def test_result_rejects_trace_and_valid_conclusion_check(self):
        from test_evaluation_p21 import check
        for field, item in [('traces', {'id': 't'}), ('conclusion_checks', check())]:
            with self.subTest(field=field):
                doc = basis()
                doc[field] = [item]
                with self.assertRaises(ValueError):
                    ev.basis_save(self.pid, doc, 0, 'R', '检查规范')

    def test_external_claimed_host_kinds_are_unverified(self):
        submission = ev.submission_save(self.pid, 'external', '外部提交', items('internal'))
        new_kinds = {'provenance', 'indicator_compare', 'robustness'}
        flags = {i['kind']: i['host_verified'] for i in submission['items'] if i['kind'] in new_kinds}
        self.assertEqual(flags, dict.fromkeys(new_kinds, False))

    def test_report_handles_question_id_that_looks_like_a_background_subscope(self):
        doc = basis()
        question, background = doc['questions'][1:]
        background.update(id='policy')
        background['conclusions'][0]['id'] = 'trade'
        question.update(id='policy:trade', weight=100)
        doc['questions'] = [background, question]
        review = self.record(doc, self.verdicts(doc), status=[{'scope': 'policy:trade', 'status': 'complete'}])
        report = ev.render_markdown(review['id'])
        self.assertIn('| policy:trade 内部自由化 | C1 变化方向 | 12/12 |', report)

    def test_no_auto_block_if_process_rubric_opts_out(self):
        from test_evaluation_p21 import basis as process_basis
        doc = process_basis()
        rubric = ev.rubric_get('process_v2', 1)
        claim = {'conclusion_id': 'Q1C1', 'direction': 'inconsistent', 'ranking': 'na',
                 'magnitude': 'na', 'note': '', 'evidence': []}
        for blocks in (True, False):
            with self.subTest(blocks=blocks):
                variant = {**rubric, 'conclusion_blocks': blocks}
                score = ev.score(variant, doc, [], [claim], [], None)
                self.assertEqual(bool(score['blocking']), blocks)
                self.assertTrue(all(q['conclusion_scores'] is None for q in score['scopes']))

    def test_study_disappears_after_signoff(self):
        doc = basis()
        state = {'digest': 'study-revision-3'}

        def review_basis(study_id, revision):
            self.assertEqual((study_id, revision), ('example', 3))
            return {'paper_id': self.pid, 'basis': doc, 'digest': state['digest'], 'confirmed': True}

        study = SimpleNamespace(review_basis=review_basis, current_digest=lambda study_id: state['digest'])
        with patch.dict(sys.modules, result_study=study):
            review = self.record(doc, self.verdicts(doc), revision=3, source='study:example')
            ev.signoff(review['id'], 'accept', 'R', '通过')
            with patch.dict(sys.modules, result_study=None):
                self.assertIsNone(ev.accepted_review(self.pid))
                self.assertEqual(ev.review_list(self.pid, kind='process'), [])
            state['digest'] = None
            stale = ev.review_get(review['id'])
            self.assertTrue(stale['stale'])
            self.assertFalse(stale['signoff']['current'])
            self.assertIsNone(ev.accepted_review(self.pid, kind='result', basis_source='study:example'))

    def test_paper_reviews_work_without_study_module(self):
        doc = basis()
        with patch.dict(sys.modules, result_study=None):
            review = self.record(doc, self.verdicts(doc))
            ev.signoff(review['id'], 'accept', 'R', '同意')
            summary = ev.accepted_review(self.pid, kind='result')
            self.assertIsNone(summary['basis_source'])
            self.assertEqual(ev.review_list(self.pid), [summary])

    def test_study_authentication_uses_exact_basis_content(self):
        doc = basis()
        source = SimpleNamespace(
            review_basis=lambda study_id, revision: {
                'basis': doc, 'digest': 'D', 'paper_id': self.pid, 'confirmed': True,
            },
            current_digest=lambda study_id: 'D',
        )
        without_checks = {key: value for key, value in doc.items() if key != 'conclusion_checks'}
        with patch.dict(sys.modules, result_study=source):
            with self.assertRaises(ValueError):
                self.record(without_checks, [], revision=1, source='study:one')
