'use strict';
/* Theory derivation chain (P1): every step's machine check, human review and the derivation gate. */
const derivationStatuses={verified:'机器核验通过',declared:'定义 / 原文条件',needs_review:'待人工审核',reviewed:'人工审核通过',rejected:'人工审核退回',failed:'核验失败',invalid:'推导记录待修正'};
const derivationTypes={assumption:'假设',definition:'定义',optimization:'最优化',algebra:'代数变换',lemma_instance:'引理实例化',equilibrium:'均衡系统',algorithm:'求解算法',counterfactual:'反事实'};
const derivationOrigins={paper_explicit:'原文明示',paper_implicit:'原文隐含',ai_supplement:'AI 补充'};
const checkKinds={identity:'恒等式',numeric:'数值探针',solve:'解方程',optimization:'一阶条件',homogeneity:'齐次性'};
const lemmaStatuses={draft:'草稿（核验未通过）',machine_verified:'机器核验通过 · 待批准',approved:'已批准，可引用'};
function derivationBadge(status){return `<span class="badge ${['verified','declared','reviewed'].includes(status)?'good':['failed','invalid','rejected'].includes(status)?'bad':''}">${esc(derivationStatuses[status]||status)}</span>`}

function globalDerivationIssues(issues,dependencies=[]){
 const groups={};
 for(const issue of issues){
  const label=issue.path?.startsWith('symbols[')&&issue.path.endsWith('.range')?'符号的范围填写位置需要修正':
   issue.code==='empty_section'?'章节名称与已有步骤没有对应':
   issue.code==='uncovered_equation'?'原文公式缺少完整的推导依据':
   issue.code==='undeclared_symbol'?'假设或公式使用了尚未登记的符号':'其他共用设置或依赖问题';
  groups[label]=(groups[label]||0)+1;
 }
 return `<div class="notice"><b>全局问题（${issues.length} 项）</b><p>这些问题涉及多个推导步骤共用的设置或依据，应先处理，再核验各条公式。修复后仍需检查每一步的数学正确性。</p>
  <ul>${Object.entries(groups).map(([name,count])=>`<li>${esc(name)}：${count} 项</li>`).join('')}</ul>
  ${dependencies.length?`<p><b>共同断点：</b>${dependencies.length} 处前置步骤编号未找到，可能连带导致后续公式报错。应先核对这些引用。</p><details><summary>查看依赖断点</summary>${dependencies.map(d=>`<p>${esc(d.step_id)} 引用的 ${esc(d.missing_premise)} 不存在。${d.candidates.length?'同节同序号候选：'+d.candidates.map(c=>esc(c.id+' · '+c.title)).join('；'):'需要检查是否遗漏前置推导。'}</p>`).join('')}</details>`:''}
  <button id="derivation-fix-global">优先修复全局问题</button><p class="muted">保留已有推导和历史版本，必要时由 Codex 对照原文补齐。</p>
  <details><summary>查看具体错误</summary>${issues.map(i=>`<p><code>${esc(i.code)}</code> ${esc(i.message)}</p>`).join('')}</details></div>`;
}
// Agents often send LaTeX that already carries $…$, $$…$$, \[…\] or \(…\) delimiters (and a trailing full stop).
function bareLatex(latex){let t=String(latex||'').trim();for(let k=0;k<3;k++){const m=t.match(/^\$\$([\s\S]*)\$\$\.?$/)||t.match(/^\$([\s\S]*)\$\.?$/)||t.match(/^\\\[([\s\S]*)\\\]\.?$/)||t.match(/^\\\(([\s\S]*)\\\)\.?$/);if(!m)break;t=m[1].trim()}return t.replace(/[.。]$/,'')}
function mathBlock(latex){const t=bareLatex(latex);return t&&t!=='none'?`<div class="formula">$$${esc(t)}$$</div>`:''}
function mathInline(latex){const t=bareLatex(latex);return t&&t!=='none'?`$${esc(t)}$`:''}
function derivationSummaryHtml(p){
 const d=p.derivation;if(!d||!d.required)return '';
 return `<div class="notice">理论推导链：${d.passed?'<strong>已通过闸门</strong>':'<strong>未通过闸门</strong>，求解与数据阶段暂不开放'} · 版本 ${d.revision||0}${d.blocking?' · '+d.blocking+' 处待处理':''} · 见“过程复现”</div>`;
}
const checkStatuses={pass:'通过',fail:'不成立',inconclusive:'无法判定',error:'检查出错'};
const fmt=v=>typeof v==='number'?Number(v.toPrecision(6)).toString():String(v);
function shortReason(text){
 let t=String(text||'').replace(/^.*?step_not_passed: /,'').replace(/\s*counterexample[\s\S]*$/,'').replace(/^(failed|needs_review|invalid|rejected|reviewed): /,'').replace(/^[\w.\[\]]+: (fail|inconclusive|error):\s*/,'').trim();
 if(/^[\w.\[\]]+: (fail|inconclusive|error):?$/.test(t)||/checks\[\d+\]: fail:?$/.test(t))t='';
 if(!t&&/counterexample/.test(String(text)))t='代入随机数值后等式不成立，见步骤内反例';
 if(t==='human review required')t='机器无法完整核验，需要研究员审核';
 if(/assumption_review/.test(String(text)))t=/rejected/.test(String(text))?'研究员已退回此假设':'AI 补充的公式型假设，须研究员认可后才能作为核验前提';
 return t.slice(0,160)}
function counterexampleHtml(x){
 if(!x||!x.symbols)return x?`<pre>${esc(JSON.stringify(x,null,1))}</pre>`:'';
 const at=Object.entries(x.indices||{}).map(([k,v])=>k+'='+v).join(', ');
 return `<details><summary>反例：${at?'在 '+esc(at)+' 处，':''}左边 ${esc(fmt(x.lhs))} ≠ 右边 ${esc(fmt(x.rhs))}</summary><table class="deriv-table">${Object.entries(x.symbols).map(([k,v])=>`<tr><td><code>${esc(k)}</code></td><td>${esc(fmt(v))}</td></tr>`).join('')}</table></details>`;
}
function checkHtml(c){
 const reason=c.status==='pass'?'':shortReason(c.message);
 return `<li><span class="badge ${c.status==='pass'?'good':['fail','error'].includes(c.status)?'bad':''}">${esc(checkStatuses[c.status]||c.status)}</span> ${esc(checkKinds[c.kind]||c.kind)}${c.method?' · '+esc({symbolic:'符号运算',numeric:'随机数值',worker:'核验进程'}[c.method]||c.method):''}${c.max_rel_error!=null&&c.max_rel_error>0?' · 最大相对误差 '+Number(c.max_rel_error).toExponential(1):''}${reason?`<br><span class="muted">${esc(reason)}</span>`:''}${counterexampleHtml(c.counterexample)}</li>`;
}
function derivationSectionLabel(section){const t=String(section||'');return /^第/.test(t)?t:'第 '+t+' 节'}
function derivationTechnicalHtml(content){return content?`<details class="derivation-technical"><summary>技术详情</summary>${content}</details>`:''}
function machineExpressionsHtml(results){
 const expressions=(results||[]).filter(r=>String(r.lhs||'').trim()!==String(r.rhs||'').trim());
 return expressions.length?`<p class="muted">机器校验表达式：${expressions.map(r=>`<code>${esc(r.lhs)} = ${esc(r.rhs)}</code>`).join('；')}</p>`:'';
}
function derivationIssueSummary(v){
 const descriptions={unknown_equation:'原文公式编号尚未与公式清单对应。',parse_error:'机器无法解析部分公式，需要核对符号与表达式写法。',index_mismatch:'等式两边的自由下标没有对应，需要核对。',index_arity:'符号使用的下标数量与登记不一致。',unchecked_result:'部分结论尚缺核验依据或不能核验的说明。',missing_field:'必要的推导信息尚未填写完整。',check_error:'机器检查执行出错，需要核对校验设置。'};
 const messages=(v.issues||[]).map(i=>{
  if(i.code==='undeclared_symbol'){const m=String(i.message||'').match(/symbol '([^']+)' is not declared/);return m?`符号 ${m[1]} 尚未登记含义与下标。`:'公式使用了尚未登记的符号。'}
  if(i.code==='missing_field'&&String(i.path||'').endsWith('.numeraire'))return '尚未说明均衡求解采用的计价单位。';
  return descriptions[i.code]||'推导记录有信息需要核对，具体位置见技术详情。';
 });
 if(!messages.length&&v.status==='failed')messages.push('机器核验未通过，需要核对推导步骤及所用条件。');
 return [...new Set(messages)].join(' ');
}
function stepDetailHtml(s,lookup={}){
 const d=s.detail||{},rows=[];
 if(s.type==='optimization'){
  rows.push(`<p><b>目标</b> ${mathInline(d.objective_latex)}　<b>选择变量</b> <code>${esc((d.choice_variables||[]).join(', '))}</code></p>`);
  rows.push(`<p><b>约束</b> ${(d.constraints_latex||[]).map(mathInline).join('；')}</p>`,`<p><b>拉格朗日函数</b></p>${mathBlock(d.lagrangian_latex)}`);
  rows.push(`<p><b>一阶条件</b></p>${(d.focs_latex||[]).map(mathBlock).join('')}`,`<p><b>消去乘子</b></p>${(d.multiplier_elimination_latex||[]).map(mathBlock).join('')}`,`<p><b>最优解</b></p>${mathBlock(d.solution_latex)}`);
 }
 if(s.type==='lemma_instance')rows.push(`<p><b>引用引理</b> <code>${esc(d.lemma_id)}</code> 第 ${esc(d.lemma_revision)} 版</p><p><b>推广</b> ${richText(d.generalization||'')}</p>`);
 if(s.type==='equilibrium')rows.push(`<p><b>未知量</b> <code>${esc((d.unknowns||[]).join(', '))}</code> · <b>方程</b> ${(d.equations||[]).map(id=>esc(lookup[id]?.title||'待核对的方程')).join('、')} · <b>计价单位</b> ${mathInline(d.numeraire)}</p><p><b>存在性/唯一性条件</b> ${(d.existence_conditions_latex||[]).map(mathInline).join('；')}</p>`);
 if(s.type==='algorithm')rows.push(`<p><b>为何数值求解</b> ${richText(d.why_numeric||'')}</p>${(d.iteration_latex||[]).map(mathBlock).join('')}<p><b>阻尼</b> ${esc(d.damping)} · <b>停止规则</b> ${richText(d.stopping_rule||'')}</p>`);
 if(s.type==='counterfactual')rows.push(`<p><b>变化量定义</b></p>${(d.hat_definitions_latex||[]).map(mathBlock).join('')}<p><b>福利交叉核对</b> ${richText(d.welfare_cross_check||'')}</p>`);
 return rows.join('');
}
function stepHtml(s,v,lookup){
 v=v||{};const status=v.effective_status||v.status||'invalid',open=['failed','invalid','rejected','needs_review'].includes(status);
 const issueSummary=derivationIssueSummary(v);
 const technical=`<p class="muted">内部编号：<code>${esc(s.id)}</code></p>
 <p class="muted">前置记录：${(s.premises||[]).map(id=>lookup[id]?`<a href="#step-${esc(id)}" data-step-link="${esc(id)}">${esc(id)}</a>`:esc(id)).join('、')||'无（起点）'}</p>
 ${s.type==='equilibrium'?`<p class="muted">方程记录：${esc((s.detail?.equations||[]).join('、'))}</p>`:''}
 ${machineExpressionsHtml(s.results)}
 ${(v.issues||[]).length?`<div class="notice">${v.issues.map(i=>`<p><code>${esc(i.code)}</code> ${esc(i.path||'')} ${esc(i.message)}</p>`).join('')}</div>`:''}
 ${(v.checks||[]).length?`<p><b>机器核验</b>${v.cached?' <span class="muted">（沿用缓存结果）</span>':''}</p><ul>${v.checks.map(checkHtml).join('')}</ul>`:''}`;
 return `<details class="card-field deriv-step" id="step-${esc(s.id)}" ${open?'open':''}><summary>${derivationBadge(status)} ${esc(s.title)} · ${esc(derivationTypes[s.type]||s.type)}${s.paper_equation?' · 原文式 '+esc(s.paper_equation):''} · <span class="muted">${esc(derivationOrigins[s.origin]||s.origin)}</span></summary>
 ${mathBlock(s.result_latex)}
 ${(s.intermediate_latex||[]).length?`<details><summary>展开中间推导（${s.intermediate_latex.length} 式）</summary>${s.intermediate_latex.map(mathBlock).join('')}</details>`:''}
 ${s.operation?`<p><b>操作</b> ${richText(s.operation)}</p>`:''}${s.explanation?`<p>${richText(s.explanation)}</p>`:''}
 ${stepDetailHtml(s,lookup)}
 ${v.upstream_issue?'<p class="notice">上游步骤存在问题，本步结论需在上游修正后重新核验。</p>':''}
 ${issueSummary?`<p class="notice"><b>需要核对：</b>${esc(issueSummary)}</p>`:''}
 ${s.uncheckable_reason?`<p><b>待人工核对的原因</b> ${richText(s.uncheckable_reason)}</p>`:''}
 ${v.review?`<p class="muted">人工审核：${esc(v.review.reviewer)} · ${esc(v.review.decision==='accept'?'通过':'退回')} · ${esc(v.review.opinion)}</p>`:''}
 ${v.status==='needs_review'?`<button class="secondary" data-review-step="${esc(s.id)}">人工审核本步</button>`:''}
 ${(s.evidence||[]).length?`<details class="derivation-evidence"><summary>原文依据（${s.evidence.length} 条）</summary>${refHtml(s.evidence)}</details>`:''}
 ${derivationTechnicalHtml(technical)}</details>`;
}
async function renderDerivation(p,box){
 box.innerHTML='<p class="muted">读取推导链…</p>';
 let r;try{r=await api('/papers/'+p.id+'/derivation')}catch(e){box.innerHTML=`<p class="notice">${esc(e.message)}</p>`;return}
 const rec=r.record,sum=r.summary||{},doc=rec?.document,ver=rec?.verification||{steps:{},issues:[],equations:{}},gate=rec?.gate||{blocking:[]};
 const lookup=Object.fromEntries([...(doc?.assumptions||[]).map(a=>({...a,title:a.statement})),...(doc?.steps||[])].map(s=>[s.id,s]));
 const sections=doc?.scope?.sections||[];
 const counts=Object.entries(gate.counts||ver.counts||{}).filter(([,n])=>n).map(([k,n])=>`${derivationStatuses[k]||k} ${n}`).join(' · ');
 box.innerHTML=`<section class="panel"><div class="row between"><h2>理论推导链</h2><span class="badge ${gate.passed?'good':''}">${gate.passed?'已通过推导闸门 · 可进入求解与数据阶段':rec?'未通过推导闸门':'尚未建立'}</span></div>
 <p class="muted">过程导向复现：先由 Codex 从初始假设逐步推到每个原文公式，宿主用 SymPy 与随机数值逐步核验；无法机器核验的步骤由研究员审核。推导闸门通过前不会准备求解器或运行数据。</p>
 ${rec?`<p>版本 ${rec.revision} · ${esc(counts)} · 推导范围：第 ${esc(sections.join('、'))} 节${sum.scope?'（研究员指定）':''}</p>`:`<p>${sum.scope?'研究员已指定推导范围：第 '+esc(sum.scope.sections.join('、'))+' 节。':'尚未指定推导范围，将由 Codex 根据全文判断。'}</p>`}
 <div class="actions"><button id="derivation-run">${rec?'继续推导与返修':'建立推导链'}</button><button class="secondary" id="derivation-scope">设定推导范围</button>${rec?`<button class="secondary" id="derivation-restart">重新建立推导链</button><a class="button secondary" href="/api/papers/${esc(p.id)}/derivation/export.md">导出推导文档</a>`:''}<button class="secondary" id="lemma-library">已验证引理库（${(r.lemmas||[]).length}）</button></div>
 <div id="derivation-job"></div>
 ${(ver.issues||[]).length?globalDerivationIssues(ver.issues,r.missing_dependencies||[]):''}
 ${gate.blocking?.length?`<details class="derivation-blockers"><summary>查看待处理步骤（${gate.blocking.length}）</summary>${gate.blocking.map(i=>{const v=ver.steps[i.step_id]||(i.code==='assumption_review'?{effective_status:/rejected/.test(i.message)?'rejected':'needs_review'}:{}),st=v.effective_status||v.status;return `<p>${i.step_id?`<a href="#step-${esc(i.step_id)}" data-step-link="${esc(i.step_id)}">${esc(lookup[i.step_id]?.title||(i.code==='assumption_review'?'AI 补充的公式型假设':'待核对的步骤'))}</a> · ${derivationBadge(st)}${v.upstream_issue?' <span class="muted">（上游步骤有问题）</span>':''} `:`<code>${esc(i.code)}</code> `}<span class="muted">${esc(derivationIssueSummary(v)||shortReason(i.message))}</span></p>`}).join('')}</details>`:''}
 </section>
 ${lemmaNotice(r.lemmas||[])}${prereviewHtml(r.prereview)}
${doc?`<section class="panel"><h3>原文公式覆盖（${doc.paper_equations.length}）</h3><table class="deriv-table"><tr><th>原文式</th><th>节</th><th>公式</th><th>推导到达</th></tr>${doc.paper_equations.map(e=>{const q=ver.equations?.[e.label]||{};return `<tr><td>${esc(e.label)}</td><td>${esc(e.section)}</td><td>${mathInline(e.latex)}</td><td>${q.covered_by?`<a href="#step-${esc(q.covered_by)}" data-step-link="${esc(q.covered_by)}">${esc(lookup[q.covered_by]?.title||'查看推导')}</a> ${derivationBadge(ver.steps[q.covered_by]?.effective_status||ver.steps[q.covered_by]?.status)} ${q.grounded?'':'（未接到假设）'}`:e.in_scope?'<span class="badge bad">未覆盖</span>':'范围外'}</td></tr>`}).join('')}</table>
 <details><summary>符号表（${doc.symbols.length}）</summary><table class="deriv-table"><tr><th>名称</th><th>记号</th><th>含义</th><th>类别</th><th>定义域</th><th>下标</th><th>节</th></tr>${doc.symbols.map(s=>`<tr><td><code>${esc(s.name)}</code></td><td>${mathInline(s.latex)}</td><td>${esc(s.meaning)}</td><td>${esc(s.role)}</td><td>${esc(s.domain)}</td><td>${esc((s.indices||[]).join(','))}${s.range?' ∈1..'+esc(s.range):''}</td><td>${esc(s.section)}</td></tr>`).join('')}</table></details>
 <details ${Object.values(rec.assumption_reviews||{}).some(x=>x.review?.decision!=='accept')?'open':''}><summary>假设清单（${doc.assumptions.length}）${Object.keys(rec.assumption_reviews||{}).length?' · AI 补充的公式型假设 '+Object.keys(rec.assumption_reviews).length+' 条须人工认可':''}</summary>${doc.assumptions.map(a=>{const ar=(rec.assumption_reviews||{})[a.id];return `<div class="card-field" id="step-${esc(a.id)}"><p><code>${esc(a.id)}</code> · ${esc(a.category)} · ${esc(derivationOrigins[a.origin]||a.origin)}${ar?' '+derivationBadge(ar.review?(ar.review.decision==='accept'?'reviewed':'rejected'):'needs_review'):''}</p><p>${richText(a.statement)}</p>${mathBlock(a.latex)}${derivationTechnicalHtml(`<p>内部编号：<code>${esc(a.id)}</code></p>${machineExpressionsHtml(a.formulas)}`)}${ar?`<p class="muted">这是 AI 补充的公式型假设，后续所有机器核验都以它为前提，必须由研究员认可。${ar.review?'审核：'+esc(ar.review.reviewer)+' · '+esc(ar.review.opinion):''}</p><button class="secondary" data-review-step="${esc(a.id)}">人工审核此假设</button>`:''}${refHtml(a.evidence)}</div>`}).join('')}</details></section>
 ${sections.map(sec=>{const steps=doc.steps.filter(s=>s.section===sec).sort((a,b)=>a.id.localeCompare(b.id,undefined,{numeric:true}));return `<section class="panel"><h3>${esc(derivationSectionLabel(sec))} · ${steps.length} 步</h3>${steps.map(s=>stepHtml(s,ver.steps[s.id],lookup)).join('')||'<p class="muted">本节尚未推导。</p>'}</section>`}).join('')}`:''}`;
 const start=async body=>{if(!await budgetAllows(p.id))return;try{const j=await api('/papers/'+p.id+'/derivation/run',{method:'POST',body});watchJob(j.id,'#derivation-job',()=>refreshPaper())}catch(e){notify(e.message)}};
 $('#derivation-run').onclick=()=>start({});
 if($('#derivation-fix-global'))$('#derivation-fix-global').onclick=async event=>{
  event.target.disabled=true;
  try{const job=await api('/papers/'+p.id+'/derivation/repair-global',{method:'POST',body:{}});watchJob(job.id,'#derivation-job',()=>refreshPaper());}
  catch(error){notify(error.message);event.target.disabled=false;}
 };
 if($('#derivation-restart'))$('#derivation-restart').onclick=()=>{if(confirm('重新建立会保留历史版本，但当前推导链与人工审核需要重新完成。继续？'))start({restart:true})};
 $('#derivation-scope').onclick=()=>{modal(`<h2>设定推导范围</h2><p>填写需要从假设推导到结论的正文章节号，每行一个（例如 3、4、5.1）。只综述文献、没有建立模型的章节不必列入。</p><label>章节</label><textarea id="scope-sections">${esc((sum.scope?.sections||sections).join('\n'))}</textarea><label>说明（可选）</label><textarea id="scope-notes">${esc(sum.scope?.notes||'')}</textarea><button id="save-scope">保存范围</button>`);$('#save-scope').onclick=async()=>{try{await api('/papers/'+p.id+'/derivation/scope',{method:'POST',body:{sections:$('#scope-sections').value.split('\n').map(v=>v.trim()).filter(Boolean),notes:$('#scope-notes').value.trim()}});$('#modal').close();renderPaperTab()}catch(e){notify(e.message)}}};
 $('#lemma-library').onclick=()=>lemmaLibrary(r.lemmas||[],p);
 box.querySelectorAll('[data-step-link]').forEach(a=>a.onclick=ev=>{ev.preventDefault();const el=document.getElementById('step-'+a.dataset.stepLink);if(el){if(el.tagName==='DETAILS')el.open=true;for(let parent=el.parentElement;parent;parent=parent.parentElement){if(parent.tagName==='DETAILS')parent.open=true}el.scrollIntoView({behavior:'smooth',block:'start'})}});
 box.querySelectorAll('[data-review-step]').forEach(b=>b.onclick=()=>{const s=lookup[b.dataset.reviewStep]||(a=>a&&{id:a.id,title:a.statement,type:'assumption'})(doc.assumptions.find(a=>a.id===b.dataset.reviewStep));modal(`<h2>人工审核推导步骤 ${esc(s.id)}</h2><p>${esc(s.title)} · ${esc(derivationTypes[s.type]||s.type)}</p><p class="muted">此步无法由机器完整核验。请对照原文核对经济学理由、所用假设和结论；审核只对当前版本有效，上游步骤修改后需重新审核。</p><label>审核人</label><input id="step-reviewer"><label>结论</label><select id="step-decision"><option value="accept">通过</option><option value="reject">退回修改</option></select><label>核对意见</label><textarea id="step-opinion"></textarea><button id="save-step-review">保存审核</button>`);$('#save-step-review').onclick=async()=>{try{await api('/papers/'+p.id+'/derivation/steps/'+encodeURIComponent(s.id)+'/review',{method:'POST',body:{revision:rec.revision,reviewer:$('#step-reviewer').value.trim(),decision:$('#step-decision').value,opinion:$('#step-opinion').value.trim()}});$('#modal').close();refreshPaper()}catch(e){notify(e.message)}}});
}
function lemmaLibrary(lemmas,p){
 modal(`<h2>已验证引理库</h2><p class="muted">通用推导（两商品 Cobb-Douglas、CES、Fréchet 等）验证一次后可被各论文引用；论文中的变形式仍须通过“引理实例化”步骤单独推出。引理须机器核验通过并经研究员批准才可引用，修改后需重新批准。</p>
 ${lemmas.map(l=>`<div class="card-field"><p><b>${esc(l.document.name)}</b> <code>${esc(l.lemma_id)}</code> 第 ${l.revision} 版 · <span class="badge ${l.status==='approved'?'good':l.status==='draft'?'bad':''}">${esc(lemmaStatuses[l.status]||l.status)}</span></p><p>${esc(l.document.statement)}</p>${mathBlock(l.document.statement_latex)}<p class="muted">适用范围：${esc(l.document.applicability)}</p>${l.approval?`<p class="muted">批准：${esc(l.approval.reviewer)} · ${esc(l.approval.opinion)}</p>`:''}${l.status==='machine_verified'?`<label>审核人</label><input id="lemma-reviewer-${esc(l.lemma_id)}"><label>意见</label><input id="lemma-opinion-${esc(l.lemma_id)}"><button class="secondary" data-approve-lemma="${esc(l.lemma_id)}" data-revision="${l.revision}">批准引用</button>`:''}</div>`).join('')||'<p>引理库为空。</p>'}`);
 document.querySelectorAll('[data-approve-lemma]').forEach(b=>b.onclick=async()=>{const id=b.dataset.approveLemma;try{await api('/lemmas/'+encodeURIComponent(id)+'/approve',{method:'POST',body:{revision:Number(b.dataset.revision),reviewer:$('#lemma-reviewer-'+id).value.trim(),opinion:$('#lemma-opinion-'+id).value.trim()}});$('#modal').close();renderPaperTab()}catch(e){notify(e.message)}});
}

function lemmaNotice(lemmas){
 const waiting=lemmas.filter(l=>l.status!=='approved');
 return waiting.length?`<section class="panel"><p class="notice">${waiting.length} 条引理尚未批准（${waiting.map(l=>esc(l.lemma_id)).join('、')}）。批准前推导链不能用“引理实例化”引用它们，只能逐步重推。请在“引理库”中审阅后批准。</p></section>`:'';
}
const prereviewSeverity={blocking:'阻断',major:'主要',minor:'次要',none:''};
function prereviewHtml(pre){
 if(!pre)return '';
 const items=pre.items||[],issues=items.filter(i=>i.verdict==='issue');
 const target=t=>{const id=String(t).replace(/^(step|asm):/,'');return /^step:/.test(t)?`<a href="#step-${esc(id)}" data-step-link="${esc(id)}">${esc(t)}</a>`:`<code>${esc(t)}</code>`};
 return `<section class="panel"><div class="row between"><h3>独立预审意见</h3><span class="muted">第 ${esc(pre.round||1)} 轮 · 推导链第 ${esc(pre.revision)} 版 · ${esc(String(pre.created||'').slice(0,16))}${pre.current?'':' · <span class="badge bad">推导链已修改，意见可能过期</span>'}</span></div>
 <p class="muted">机器核验之后、研究员审核之前，由未参与撰写的审稿 Agent 在新会话中通读推导链，检查跳步理由、符号与假设。阻断和主要问题已自动定点返修（最多两轮）；以下意见只供研究员参考，不构成批准。</p>
 ${modelsHtml(pre)}<p>${richText(pre.summary||'')}</p>
 <table class="deriv-table verdict-table"><tr><th>对象</th><th>意见</th><th>说明</th><th>修改建议</th></tr>${items.map(i=>`<tr><td>${target(i.target)}</td><td>${i.verdict==='ok'?'<span class="badge good">无问题</span>':`<span class="badge ${i.severity==='blocking'?'bad':''}">${esc(prereviewSeverity[i.severity]||'问题')}</span>`}</td><td>${richText(i.finding)}</td><td>${richText(i.repair||'')}</td></tr>`).join('')}</table>
 ${issues.length?'':'<p class="muted">没有发现问题。</p>'}</section>`;
}
