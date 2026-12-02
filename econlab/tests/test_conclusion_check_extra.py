"""Regression cases for conclusion masks, namespaces and deadlines."""
import unittest
from unittest.mock import patch

import numpy as np

import equilibrium_check as eq
from tests.test_conclusion_check import claim, spec


class ConclusionCheckExtra(unittest.TestCase):
    def test_broadcast_mask_excludes_nonfinite_values(self):
        data = {'x': np.array([[np.nan, 3.], [np.inf, -1.]]), 'cols': np.array([0, 1])}
        report = eq.conclusion_check(spec([claim('x', reduce='share', min_share=0.5,
                                                  mask='cols')]), data)
        row = report['claims'][0]
        self.assertEqual((row['status'], row['size'], row['satisfied'], row['share']),
                         ('pass', 2, 1, 0.5))
        self.assertEqual((row['min'], row['max'], row['value']), (-1., 3., None))

    def test_mask_must_be_binary_and_fit_value_shape(self):
        data = {'x': np.ones((2, 1)), 'cols': np.ones(2)}
        for mask in ('cols', 'x * 2', 'x / 0'):
            with self.subTest(mask=mask):
                report = eq.conclusion_check(spec([claim('x', mask=mask),
                                                   claim('-1', id='fails')]), data)
                self.assertEqual(report['status'], 'error')
                self.assertEqual([r['status'] for r in report['claims']], ['error', 'fail'])
                self.assertTrue(report['claims'][0]['error'])

    def test_ordered_definitions_empty_and_singleton_selections(self):
        data = {'g.x': np.array([1., 2.])}
        definitions = [{'name': 'base', 'expr': 'g.x+1'}, {'name': 'v', 'expr': 'base*2'}]
        claims = [claim('v', id='one', mask='v>4'), claim('v', id='none', mask='0'),
                  claim('v', id='share', reduce='share', min_share=0.5, mask='0')]
        report = eq.conclusion_check(spec(claims, definitions), data)
        one, *empty = report['claims']
        self.assertEqual((one['status'], one['value'], one['size']), ('pass', 6., 1))
        for row in empty:
            self.assertEqual((row['status'], row['size'], row['satisfied']), ('fail', 0, 0))
            self.assertEqual((row['share'], row['min'], row['max'], row['value']), (None,) * 4)
        self.assertEqual(set(data), {'g.x'})

    def test_expired_deadline_marks_each_remaining_claim(self):
        now, evaluated = 0., []
        read = eq.data_eval

        def timed_read(expr, data):
            nonlocal now
            evaluated.append(expr)
            if expr == '2':
                now = 2.
            return read(expr, data)

        claims = [claim('1'), claim('2', id='second'), claim('3', id='third')]
        with patch.object(eq, 'perf_counter', lambda: now), patch.object(eq, 'data_eval', timed_read):
            report = eq.conclusion_check(spec(claims), {}, deadline=1)
        self.assertEqual(report['status'], 'error')
        self.assertEqual(evaluated, ['1', '2'])
        self.assertEqual([(r['status'], r['error']) for r in report['claims']],
                         [('pass', ''), ('error', '超时'), ('error', '超时')])
