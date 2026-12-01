// Unit checks for static/richtext.js (no browser, no server): node tools/richtext_unit.mjs
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';

const source = fs.readFileSync(new URL('../static/richtext.js', import.meta.url), 'utf8');
const context = { esc: s => String(s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c])) };
vm.createContext(context);
vm.runInContext(source + '\nthis.richText=richText;', context);
const { richText } = context;

const cases = [
  // Legacy plain-text math gets real sub/superscripts.
  ['U_n=(C_n/α)^α[b_n/(1−α)]^(1−α)', 'U<sub>n</sub>=(C<sub>n</sub>/α)<sup>α</sup>[b<sub>n</sub>/(1−α)]<sup>1−α</sup>'],
  ['P_n=[Σ_i∫₀^{M_i}p_ni(j)^(1−σ)dj]^[1/(1−σ)]', 'P<sub>n</sub>=[Σ<sub>i</sub>∫₀<sup>M<sub>i</sub></sup>p<sub>ni</sub>(j)<sup>1−σ</sup>dj]<sup>1/(1−σ)</sup>'],
  ['r_n=(1−α)w_nL_n/(αH_n)', 'r<sub>n</sub>=(1−α)w<sub>n</sub>L<sub>n</sub>/(αH<sub>n</sub>)'],
  ['κ_niQ_n^(1−β)', 'κ<sub>ni</sub>Q<sub>n</sub><sup>1−β</sup>'],
  ['λ_{ni|n}=L_Ms/K_s', 'λ<sub>ni|n</sub>=L<sub>Ms</sub>/K<sub>s</sub>'],
  ['V̄=B_nL_n^−e/K', 'V̄=B<sub>n</sub>L<sub>n</sub><sup>−e</sup>/K'],
  ['dist^0.33，x^-1', 'dist<sup>0.33</sup>，x<sup>-1</sup>'],
  // Identifiers stay as written; backticks become code; ambiguity is not guessed.
  ['grid_baseline、Helpman_E.m、ECONLAB_OCTAVE、pages_audited', 'grid_baseline、Helpman_E.m、ECONLAB_OCTAVE、pages_audited'],
  ['`grid_calibration`', '<code>grid_calibration</code>'],
  ['H_n=L_nb_n', 'H<sub>n</sub>=L_nb_n'],
  // LaTeX segments are passed through untouched for KaTeX; HTML is escaped.
  ['行内 $x_i^{2}$ 与 $$\\frac{a}{b}$$，x_i', '行内 $x_i^{2}$ 与 $$\\frac{a}{b}$$，x<sub>i</sub>'],
  ['\\(a_b\\) and \\[c^d\\]', '\\(a_b\\) and \\[c^d\\]'],
  ['a<b & "c"', 'a&lt;b &amp; &quot;c&quot;'],
  ['`<script>`', '<code>&lt;script&gt;</code>'],
  ['', ''],
  // Markdown bold headings from model answers.
  ['**商品价格指数**（式（8））：$$P_n$$', '<strong>商品价格指数</strong>（式（8））：$$P_n$$'],
  ['**x_i 的含义**', '<strong>x<sub>i</sub> 的含义</strong>'],
  ['2**3 与 a*b', '2**3 与 a*b'],
];
for (const [input, expected] of cases) assert.equal(richText(input), expected, input);
assert.equal(richText(null), '');
console.log(`richtext: ${cases.length + 1} checks passed`);
