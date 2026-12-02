"""Regression tests for exact scoring and the evidence retained by reviews."""
import copy
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

from tests.test_evaluation import Base, EXPERT, catalog, ev, items, store


class ScoringAndSnapshots(Base):
    def test_seed_directory_adds_versions_without_rewriting_snapshots(self):
        rubrics = self.root / 'rubrics'
        rubrics.mkdir()
        first = {**self.rubric, 'id': 'trade', 'title': '贸易'}
        second = {**self.rubric, 'id': 'geography', 'title': '地理'}
        trade_file, geo_file = rubrics / 'a.json', rubrics / 'b.json'
        trade_file.write_text(store.encode(first), encoding='utf-8')
        geo_file.write_text(store.encode(second), encoding='utf-8')
        with patch.object(ev, '__file__', str(self.root / 'evaluation.py')):
            ev.init()
            self.assertEqual(ev.rubric_get('trade'), first)
            self.assertEqual(ev.rubric_get('geography'), second)
            revised = {**first, 'version': 2, 'title': '贸易（修订）'}
            trade_file.write_text(store.encode(revised), encoding='utf-8')
            geo_file.write_text(store.encode({**second, 'title': '同版本修改'}), encoding='utf-8')
            ev.init()
            ev.init()
            self.assertEqual(ev.rubric_get('trade', 1), first)
            self.assertEqual(ev.rubric_get('trade'), revised)
            self.assertEqual(ev.rubric_get('geography'), second)
            self.assertEqual([r for r in ev.rubric_list() if r['id'] == 'trade'], [revised])

    def test_unrounded_weighted_score_and_pending_unstarted_question(self):
        # The checkpoint shared by Q1 and Q2 is deliberately worth half a point.
        rubric = copy.deepcopy(self.rubric)
        dim = rubric['dimensions'][0]
        rubric['dimensions'] = [dim]
        dim['points'] = 100
        dim['checkpoints'] = dim['checkpoints'][:2]
        common, question = dim['checkpoints']
        common.update(points=99.5, scopes=['common'])
        question.update(points=0.5, scopes=['question'])
        basis = ev.basis_get(self.pid)['document']
        basis.update(mode='questions', questions=[
            dict(id='Q1', title='已完成', core=True, weight=71.428,
                 dimensions=[dim['id']], description='', conclusions=[]),
            dict(id='Q2', title='未开始', core=False, weight=28.572,
                 dimensions=[dim['id']], description='', conclusions=[])])
        verdicts = [
            dict(checkpoint_id=cp['id'], scope=scope, tier=tier, severity='none',
                 evidence=['p1'], finding='', repair='', targets=[])
            for cp, scope, tier in ((common, 'common', 'full'), (question, 'Q1', 'full'),
                                    (question, 'Q2', 'pending'))]
        status = [dict(scope='Q1', status='complete', note=''),
                  dict(scope='Q2', status='not_started', note='')]
        with patch.object(store, 'db', side_effect=AssertionError('score accessed the database')):
            below = ev.score(rubric, basis, verdicts, [], status, {})
            self.assertFalse(below['passed'])  # 30 + 0.7 * 71.428 = 79.9996
            self.assertEqual(below['upper_bound'], below['total'])
            q2 = next(s for s in below['scopes'] if s['scope'] == 'Q2')
            self.assertEqual((q2['status'], q2['score']), ('not_started', 0))  # §D.1.5
            rubric['threshold'] = 79
            basis['questions'][0]['weight'], basis['questions'][1]['weight'] = 70, 30
            exact = ev.score(rubric, basis, verdicts, [], status, {})
            self.assertEqual(exact['total'], 79)
            self.assertTrue(exact['passed'], exact['reasons'])

    def test_confirmed_snapshot_and_adhoc_review_across_basis_edits(self):
        doc = ev.basis_get(self.pid)['document']
        saved = ev.basis_save(self.pid, doc, 0, '研究者', '确定范围')
        ev.basis_confirm(self.pid, saved['revision'], '经济学家', '同意')
        sub = ev.submission_save(self.pid, 'external', '外部报告', items('external'))
        reviewer = dict(actor='审稿人', model='test', session='snapshot')
        def record(revision):
            return ev.review_record(sub['id'], doc, revision, [], [], [], reviewer)['id']
        confirmed, adhoc = record(saved['revision']), record(0)
        same = ev.basis_save(self.pid, doc, saved['revision'], '研究者', '重新保存')
        self.assertEqual(same['digest'], saved['digest'])
        self.assertTrue(same['confirmation']['current'])
        self.assertFalse(ev.review_get(confirmed)['stale'])
        ev.basis_save(self.pid, {**doc, 'notes': '修改范围'}, same['revision'], '研究者', '修订')
        self.assertTrue(ev.review_get(confirmed)['stale'])
        self.assertFalse(ev.review_get(adhoc)['stale'])

        rubric = ev.rubric_get(doc['rubric']['id'])  # §D.1.2 The default snapshot now uses process_v2.
        ev.rubric_save({**rubric, 'threshold': 70}, '研究者', '调整通过标准')
        ev.init()
        self.assertEqual(ev.review_get(confirmed)['score']['threshold'], 80)
        self.assertEqual(ev.rubric_get(rubric['id'])['threshold'], 70)

    def test_concurrent_editors_cannot_both_save_revision_zero(self):
        base = ev.basis_get(self.pid)['document']
        start = Barrier(2)
        def edit(note):
            start.wait(timeout=10)
            try:
                ev.basis_save(self.pid, {**base, 'notes': note}, 0, note, '编辑')
            except ValueError:
                return None
            return note
        with ThreadPoolExecutor(max_workers=2) as pool:
            winners = [note for note in pool.map(edit, ['甲', '乙']) if note]
        self.assertEqual(len(winners), 1)
        saved = ev.basis_get(self.pid)
        self.assertEqual((saved['revision'], saved['document']['notes']), (1, winners[0]))

    def test_explicitly_confirmed_default_basis_is_digest_bound(self):
        doc = ev.basis_get(self.pid)['document']
        ev.basis_confirm(self.pid, 0, '研究者', '按默认依据评审')
        sub = ev.submission_save(self.pid, 'internal', '内部报告', items())
        review = ev.review_record(sub['id'], doc, 0, [], [], [], dict(actor='审稿人', model='', session=''))
        self.assertFalse(review['stale'])
        ev.basis_save(self.pid, {**doc, 'notes': '新口径'}, 0, '研究者', '修订')
        self.assertTrue(ev.review_get(review['id'])['stale'])

    def test_review_survives_missing_submission_until_paper_deletion(self):
        sub = ev.submission_save(self.pid, 'external', '报告', items('external'))
        doc = ev.basis_get(self.pid)['document']
        reviewer = dict(actor='审稿人', model='test', session='missing')
        rid = ev.review_record(sub['id'], doc, 0, [], [], [], reviewer)['id']
        eid = ev.evidence_save(self.pid, 'residual', '原始基准', {'status': 'pass'}, 'snapshot')
        with store.db() as conn:
            conn.execute('DELETE FROM evaluation_submissions WHERE id=?', (sub['id'],))
        self.assertTrue(ev.review_get(rid)['stale'])
        self.assertIn('过期', ev.render_markdown(rid))
        catalog.delete_paper(self.pid)
        with self.assertRaises(ValueError):
            ev.review_get(rid)
        with self.assertRaises(ValueError):
            ev.evidence_get(eid)

    def test_citation_adjustments_and_latest_human_scores(self):
        sub = ev.submission_save(self.pid, 'internal', '报告', items())
        doc = ev.basis_get(self.pid)['document']
        reviewer = dict(actor='审稿人', model='test', session='history')
        verdict = self.all_verdicts(only=lambda dim, cp: cp['id'] == 'A1')[0]
        verdict.update(evidence=['missing-citation'], targets=['p1', 'missing-target'])
        rid = ev.review_record(sub['id'], doc, 0, [verdict], [], [], reviewer)['id']
        normalized = {v['checkpoint_id']: v for v in ev.review_get(rid)['verdicts']}
        self.assertEqual(normalized['A1']['targets'], ['p1'])
        self.assertEqual(normalized['A1']['evidence'], [])
        adjustments = normalized['A1']['adjustments']
        self.assertIn('unknown_evidence:missing-citation', adjustments)
        self.assertIn('uncited', adjustments)
        self.assertGreaterEqual(len(adjustments), 3)  # dropping a target must also be recorded
        self.assertIn('missing', normalized['A2']['adjustments'])
        self.assertEqual(normalized['A2']['finding'], '审稿未给出判断')
        ev.adjudicate(rid, 'A1', 'all', 'half', '甲', '初裁')
        ev.adjudicate(rid, 'A1', 'all', 'full', '乙', '复核')
        review = ev.review_get(rid)
        self.assertEqual(review['score']['total'], 0)
        self.assertEqual(review['final_score']['total'], 5)
        final = next(v for v in review['final_verdicts'] if v['checkpoint_id'] == 'A1')
        self.assertEqual(final['adjudicated']['reviewer'], '乙')
        ev.reference_save(sub['id'], '专家', EXPERT, '初评')
        ev.reference_save(sub['id'], '专家', {**EXPERT, 'assumptions': 5}, '复评')
        calibration = ev.calibration(rid)
        self.assertEqual(len(calibration), 1)
        a = next(r for r in calibration[0]['rows'] if r['dimension'] == 'assumptions')
        self.assertEqual((a['reference'], a['delta_review'], a['delta_final']), (5, -5, 0))
