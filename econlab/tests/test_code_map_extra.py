"""MATLAB and Octave source-span regressions for code_map."""
import unittest

import code_map as cm


class MatlabSpans(unittest.TestCase):
    def test_class_blocks_and_local_function(self):
        source = """classdef Model
    properties
        rate
    end
    methods
        function y = step(obj)
            y = obj.rate;
        end
        function reset(obj)
            obj.rate = 0;
        end
    end
end

function y = helper(x)
    y = x;
end
"""
        units = cm.index({'Model.m': source})
        self.assertEqual([(u['kind'], u['start'], u['end']) for u in units],
                         [('script', 1, 5), ('function', 6, 8),
                          ('function', 9, 11), ('function', 15, 17)])
        self.assertEqual([u['name'] for u in units[1:]], ['step', 'reset', 'helper'])

    def test_octave_typed_endings(self):
        source = """function y = solve(x)
  if x
    y = update(x);
  endif
  function z = update(v)
    z = v;
  endfunction
endfunction
function done
endfunction
"""
        self.assertEqual([(u['name'], u['end']) for u in cm.index({'run.m': source})],
                         [('solve', 8), ('solve.update', 7), ('done', 10)])

    def test_crlf_tabs_and_implicit_end(self):
        source = "function a\r\n\tx = 1;\r\n\t% end\r\n\t\r\nfunction b\r\n\t% notes\r\n\r\n"
        self.assertEqual([(u['name'], u['start'], u['end'])
                          for u in cm.index({'a.m': source})], [('a', 1, 3), ('b', 5, 6)])
        self.assertEqual(cm.numbered(source, 2, 3), '   2| \tx = 1;\n   3| \t% end')

    def test_continued_signature_and_statement_end(self):
        source = """%{
function fake
%}
function [a, ... end; function fake
          b] = pair(x)
    if x(1), a = x(end).'; end
    if x(2), b = 'it''s %; end'; end
    if x(3), disp("text ""%""; end"); end
end
"""
        self.assertEqual(cm.index({'pair.m': source}), [
            {'file': 'pair.m', 'name': 'pair', 'kind': 'function', 'start': 4, 'end': 9}
        ])

    def test_double_quotes_in_both_dialects(self):
        octave = r'''function f
  disp("a\"b");
endfunction
function g
endfunction
'''
        matlab = r'''function f
  folder = "C:\"; if ready, disp("ready"); end
end
function g
end
'''
        for text in (octave, octave.replace('endfunction', 'end'), matlab):
            with self.subTest(text=text):
                units = cm.index({'run.m': text})
                self.assertEqual([(u['name'], u['start'], u['end']) for u in units],
                                 [('f', 1, 3), ('g', 4, 5)])
