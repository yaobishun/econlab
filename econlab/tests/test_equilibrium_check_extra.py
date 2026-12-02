"""Regression cases for vectorized index ranges and automatic definitions."""
import unittest

import numpy as np

import equilibrium_check as eqc
from tests import fixture_derivation as fx


class IndexEvaluation(unittest.TestCase):
    def setUp(self):
        self.doc = fx.qse_chain()

    def evaluate(self, equations, data, masks=()):
        self.doc['steps'].append(fx.step('check', 'algebra', 'Array check', ['A3'],
                                         [fx.eq(lhs, rhs) for lhs, rhs in equations]))
        case = {'id': 'extra', 'steps': ['check'], 'masks': list(masks),
                'bindings': [{'symbol': name, 'expr': name} for name in data]}
        return eqc.evaluate(self.doc, case, data)

    def test_mask_on_renamed_definition_diagonal(self):
        # s09 defines p[n,i] = d[n,i]*p0[i]. Both lookups use this same definition.
        d = np.arange(1., 17.).reshape(4, 4)
        p0 = np.array([2., 3., 4., 5.])
        w = d.diagonal() * p0
        w[2] += 1
        report = self.evaluate([('p[n,n]', 'w[n]'), ('p[k,k]', 'w[k]')],
                               {'d': d, 'p0': p0, 'w': w},
                               [{'index': 'n', 'expr': 'p0 < 4'}])
        masked, full = report['results']
        self.assertEqual((masked['status'], masked['evaluated']), ('pass', 2), masked)
        self.assertEqual((full['status'], full['evaluated']), ('fail', 4), full)
        self.assertEqual(full['worst']['indices'], {'k': 3})

    def test_reduction_bounds_and_constant_body(self):
        # i is masked to positions 1, 3, 4. Intersecting with [2,4] leaves 3 and 4.
        data = {'w': np.arange(1., 6.)}
        report = self.evaluate([('Product(w[i],(i,2,4))', '12'),
                                ('Sum(2,(i,2,4))', '4')], data,
                               [{'index': 'i', 'expr': '(w==1)|(w==3)|(w==4)'}])
        self.assertEqual(report['counts']['pass'], 2, report)
        self.assertEqual([r['evaluated'] for r in report['results']], [1, 1])

    def test_index_arithmetic_uses_float64(self):
        # Products of integer index coordinates overflow int64 before their sum.
        report = self.evaluate([('Sum(k*k*k*k*k*k*k*k*k*k,(k,1,N))',
                                 'Sum(k**10,(k,1,N))')], {'w': np.ones(100)})
        self.assertEqual(report['status'], 'pass', report)

    def test_ambiguous_and_cyclic_definitions_leave_independent_result(self):
        for rhs in ('p0[i]', '2*p0[i]'):
            self.doc['steps'].append(fx.step('B' + str(len(self.doc['steps'])),
                                             'definition', 'Define B', ['A3'], [fx.eq('B[i]', rhs)]))
        self.doc['steps'].append(fx.step('loop', 'definition', 'Define x', ['A3'],
                                         [fx.eq('x[i]', 'x[i]+1')], defines=['x']))
        report = self.evaluate([('B[i]', '2'), ('x[i]', '1'), ('w[n]', '1')],
                               {'w': np.ones(3)})
        missing, cycle, passed = report['results']
        self.assertEqual(missing['status'], 'not_evaluable', missing)
        self.assertIn('missing_binding', missing['reason'])
        self.assertIn('B', missing['reason'])
        self.assertIn('definition_cycle', cycle['reason'])
        self.assertEqual(passed['status'], 'pass', passed)

    def test_relative_floor_over_masked_positions(self):
        # The excluded NaN must not enter the scale. With max(|lhs|)=1e12 the floor is 1.
        data = {'w': np.array([np.nan, 1.e12, 0.]), 'L': np.array([0., 1.e12, 1.e-8])}
        report = self.evaluate([('w[n]', 'L[n]')], data, [{'index': 'n', 'expr': 'L>0'}])
        result = report['results'][0]
        self.assertEqual(result['status'], 'pass', result)
        self.assertAlmostEqual(result['max_rel'], 1.e-8, places=15)
        self.assertEqual(result['worst']['indices'], {'n': 3})

    def test_invalid_definition_bound_outside_selected_positions(self):
        self.doc['steps'].append(fx.step('prefix', 'definition', 'Prefix sum', ['A3'],
                                         [fx.eq('x[i]', 'Sum(w[k],(k,1,p0[i]))')], defines=['x']))
        data = {'w': np.array([1., 2., 3.]), 'p0': np.array([1., 2., np.nan]),
                'L': np.array([1., 3., 0.])}
        report = self.evaluate([('x[n]', 'L[n]')], data, [{'index': 'n', 'expr': 'L>0'}])
        result = report['results'][0]
        self.assertEqual((result['status'], result['evaluated']), ('pass', 2), result)

    def test_division_at_zero_preserves_nonfinite_position(self):
        report = self.evaluate([('w[n]/w[n]', '1')], {'w': np.array([2., 0., 3.])})
        result = report['results'][0]
        self.assertEqual(result['status'], 'error', result)
        self.assertIn('non_finite', result['reason'])
        self.assertEqual(result['worst']['indices'], {'n': 2})
