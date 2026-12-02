"""Compatibility with stored P2 reviews and selection of signed-off reviews."""
import json

from tests.test_evaluation import Base, ev, items, store
from tests.test_evaluation_p21 import R, basis


class StoredReviews(Base):
    def test_migrate_confirmed_basis_and_legacy_adjudications(self):
        doc = basis('process_v1')
        del doc['conclusion_checks']
        sub = ev.submission_save(self.pid, 'internal', '旧评审', items())
        old_json = store.encode(doc)
        digest = store.digest(json.dumps(doc, sort_keys=True, separators=(',', ':'),
                                         ensure_ascii=False).encode('utf-8'))

        # Recreate the P2 schema and data, including checkpoints for the old Q4 scope.
        evidence = ('res:baseline', 'run:1')
        verdicts = self.all_verdicts(scope='common', evidence=evidence, only=lambda _, cp: 'common' in cp['scopes'])
        for q in doc['questions']:
            verdicts.extend(self.all_verdicts(scope=q['id'], evidence=evidence,
                only=lambda dim, cp: dim in q['dimensions'] and 'question' in cp['scopes']))
        for v in verdicts:
            v['adjustments'] = []
            if v['scope'] == 'Q1' and v['checkpoint_id'] in ('D1', 'D2'):
                v.update(tier='zero', severity='blocking')
            if v['scope'] == 'Q4':
                v.update(tier='pending', severity='blocking')
        claims = [dict(conclusion_id=claim['id'], direction='pending', ranking='pending', magnitude='pending',
                       note='', evidence=[], adjustments=['missing'])
                  for q in doc['questions'] for claim in q['conclusions']]
        statuses = [dict(scope=q['id'], status='complete', note='') for q in doc['questions']]
        rid, created = store.uid(), store.now()
        with store.db() as c:
            c.executescript('''
                DROP TABLE evaluation_conclusion_adjudications;
                DROP TABLE evaluation_scope_adjudications;
                DROP TABLE evaluation_signoffs;
                DROP TABLE evaluation_repair_log;
                DROP TABLE evaluation_adjudications;
                CREATE TABLE evaluation_adjudications(
                    paper_id TEXT NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
                    review_id TEXT NOT NULL REFERENCES evaluation_reviews(id) ON DELETE CASCADE,
                    checkpoint_id TEXT NOT NULL, scope TEXT NOT NULL, tier TEXT NOT NULL,
                    reviewer TEXT NOT NULL, opinion TEXT NOT NULL, created TEXT NOT NULL);
                CREATE INDEX evaluation_adjudication_review ON evaluation_adjudications(review_id);
            ''')
            c.execute('INSERT INTO evaluation_basis_history VALUES(?,?,?,?,?,?,?)',
                      (self.pid, 1, old_json, digest, 'E', '初版', created))
            c.execute('INSERT INTO evaluation_confirmations VALUES(?,?,?,?,?,?)',
                      (self.pid, 1, digest, 'E', '已确认', created))
            c.execute('INSERT INTO evaluation_reviews VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                      (rid, self.pid, sub['id'], sub['digest'], sub['label'], sub['kind'], old_json, 1, digest, 1,
                       'process_v1', 1, store.encode(R), store.encode(verdicts), store.encode(claims),
                       store.encode(statuses), '', created))
            c.executemany('INSERT INTO evaluation_adjudications VALUES(?,?,?,?,?,?,?,?)',
                          [(self.pid, rid, cid, 'Q1', tier, 'E', '复核', created)
                           for cid, tier in [('D1', 'full'), ('D2', 'half')]])

        ev.init()
        ev.init()
        with store.db() as c:
            self.assertEqual(c.execute('SELECT document FROM evaluation_basis_history').fetchone()[0], old_json)
            self.assertEqual([r[0] for r in c.execute('SELECT severity FROM evaluation_adjudications')], [None, None])
        saved = ev.basis_get(self.pid)
        self.assertEqual(saved['document']['conclusion_checks'], [])
        self.assertTrue(saved['confirmation']['current'])
        review = ev.review_get(rid)
        self.assertFalse(review['stale'])
        final = {v['checkpoint_id']:v for v in review['final_verdicts'] if v['scope'] == 'Q1'}
        self.assertEqual((final['D1']['tier'], final['D1']['severity']), ('full', 'none'))
        self.assertEqual((final['D2']['tier'], final['D2']['severity']), ('half', 'blocking'))
        scope = next(s for s in review['final_score']['scopes'] if s['scope'] == 'Q4')
        self.assertEqual((scope['status'], scope['score']), ('background', None))
        self.assertEqual([b['scope'] for b in review['final_score']['blocking']], ['Q1'])
        self.assertIn('背景（不计分）', ev.render_markdown(rid))

        ev.adjudicate(rid, 'D2', 'Q1', 'full', 'E', '完成复核', severity='minor')
        self.assertTrue(ev.signoff(rid, 'accept', 'E', '通过')['current'])
        new_review = ev.review_record(sub['id'], saved['document'], saved['revision'], [], [], [], R)
        self.assertTrue(new_review['basis_confirmed'])
        self.assertFalse(new_review['stale'])

    def test_latest_current_internal_acceptance(self):
        doc = ev.basis_get(self.pid)['document']
        doc['rubric'] = {'id':'process_v1', 'version':1}
        for kind in ('internal', 'internal', 'external'):
            sub = ev.submission_save(self.pid, kind, kind, items(kind))
            evidence = ('p1',) if kind == 'external' else ('p1', 'res:baseline', 'run:1')
            rid = ev.review_record(sub['id'], doc, 0, self.all_verdicts(evidence=evidence), [], [], R)['id']
            ev.signoff(rid, 'accept', 'E', '通过')
        external, newest, older = ev.review_list(self.pid)
        self.assertEqual(external['submission_kind'], 'external')
        self.assertEqual(ev.accepted_review(self.pid), newest)
        ev.signoff(newest['id'], 'return', 'E', '退回')
        self.assertEqual(ev.accepted_review(self.pid), older)
        with store.db() as c:
            sid = c.execute('SELECT submission_id FROM evaluation_reviews WHERE id=?', (older['id'],)).fetchone()[0]
            c.execute('DELETE FROM evaluation_submissions WHERE id=?', (sid,))
        self.assertFalse(ev.signoff_get(older['id'])['current'])
        self.assertIsNone(ev.accepted_review(self.pid))
        with self.assertRaises(ValueError):
            ev.signoff(older['id'], 'accept', 'E', '过期')
