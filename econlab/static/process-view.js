'use strict';
/* A model-scoped, fully expanded reading view. Diagnostic strings stay out of prose. */
let processObserver,processScrollHandler;
const processKinds={core:'基础模型',extension:'扩展版本',reference:'引用模型'};
const processCategories={agents:'经济主体',preferences:'偏好',technology:'生产技术',markets:'市场制度',mobility:'流动条件',other:'其他设定'};
const processDomains={positive:'大于零',nonnegative:'非负',real:'实数',unit_interval:'0 到 1 之间',gt_one:'大于 1',positive_integer:'正整数'};
function processEquationLabel(label){return String(label||'').split('::').pop()}
function processList(values){return values?.length?`<ul>${values.map(v=>`<li>${richText(v)}</li>`).join('')}</ul>`:'<span class="muted">尚待说明</span>'}
function processAnchor(id,label,cls=''){return `<a class="${cls}" href="#${esc(id)}" data-process-anchor="${esc(id)}">${esc(label)}</a>`}
function processSources(pages,paper){return pages?.length?`<p class="process-source">原文：${[...new Set(pages)].map(p=>`<a href="/api/assets/${esc(paper.original_asset)}/file#page=${Number(p)}" target="_blank" rel="noopener">PDF 第 ${Number(p)} 页</a>`).join('、')}</p>`:''}
function processModelTable(m){
 const fields=[['研究目的',richText(m.purpose)],['模型来源',processList(m.sources)],['经济主体',processList(m.actors)],['空间与时间',richText(m.space_time)],
  ['核心假设及理由',m.assumptions.map(a=>`<p>${richText(a.statement)}<br><span class="muted">${a.reason_source==='interpretation'?'理解说明：':a.reason_source==='unspecified'?'原文未明确说明理由：':'采用理由：'}${richText(a.reason)}</span></p>`).join('')],
  ['经济机制',richText(m.mechanisms)],['给定量',processList(m.exogenous)],['待求量',processList(m.endogenous)],['方程如何构建',richText(m.construction)],['均衡含义',richText(m.equilibrium)]];
 if(m.changes)fields.push(['相对基础模型的改动',richText(m.changes)]);
 if(m.foundation_sections.length)fields.push(['需要追溯的基础部分',m.foundation_sections.map(esc).join('、')]);
 return `<table class="model-description"><tbody>${fields.map(([label,value])=>`<tr><th scope="row">${label}</th><td>${value||'尚待说明'}</td></tr>`).join('')}</tbody></table>`;
}
function processSymbolTable(model,doc){
 const names=new Set(model.symbol_names),symbols=doc.symbols.filter(s=>names.has(s.name));
 return symbols.length?`<div class="process-table-scroll"><table class="deriv-table"><thead><tr><th>记号</th><th>含义</th><th>下标与范围</th><th>取值条件</th></tr></thead><tbody>${symbols.map(s=>`<tr><td>${mathInline(s.latex)||esc(s.name)}</td><td>${richText(s.meaning)}${s.note?`<br><span class="muted">${richText(s.note)}</span>`:''}</td><td>${esc((s.indices||[]).join('、'))}${s.range?'；1 至 '+esc(s.range):''}</td><td>${esc(processDomains[s.domain]||s.domain)}</td></tr>`).join('')}</tbody></table></div>`:'';
}
function processStepHtml(s,v,lookup,calculation,equations,review){
 const state=v?.effective_status||v?.status||'invalid',problem=derivationIssueSummary(v||{});
 const original=equations.find(e=>e.label===s.paper_equation);
 const verdict=review?.current?review.items.find(i=>i.target==='step:'+s.id):null;
 const complete=calculation&&!calculation.gaps.length&&calculation.starting_point&&calculation.economic_explanation&&(s.type==='definition'||s.type==='algorithm'||calculation.lines.length);
 const status=verdict?.verdict==='ok'&&complete?'逐项审核通过':verdict&&verdict.verdict!=='ok'?'需要返修':complete?'待审核Agent1验收':'计算过程待补齐';
 let body=calculation?`<div class="calculation-start"><h5>从哪里开始</h5>${richText(calculation.starting_point)}</div>
  ${calculation.symbols.length?`<dl class="inline-symbols">${calculation.symbols.map(x=>`<div><dt>${mathInline(x.latex)}</dt><dd>${richText(x.meaning)}</dd></div>`).join('')}</dl>`:''}
  ${calculation.lines.length?`<h5>逐步计算 · ${calculation.lines.length} 行</h5><ol class="calculation-lines">${calculation.lines.map(row=>`<li>${mathBlock(row.latex)}<div class="calculation-reason">${richText(row.reason)}</div></li>`).join('')}</ol>`:''}
  ${calculation.conditions.length?`<h5>成立条件</h5>${processList(calculation.conditions)}`:''}
  <h5>经济含义</h5>${richText(calculation.economic_explanation)}
  ${calculation.gaps.length?`<div class="notice"><b>尚需补齐</b>${processList(calculation.gaps)}</div>`:''}`:
  `<p class="notice">已有公式与中间式保留在下方；逐行计算及对应理由尚待补齐，不能据此认定推导完整。</p>
   ${s.operation?`<p>${richText(s.operation)}</p>`:''}${s.explanation?`<p>${richText(s.explanation)}</p>`:''}
   ${(s.intermediate_latex||[]).map(mathBlock).join('')}${stepDetailHtml(s,lookup)}`;
 return `<article class="process-step" id="step-${esc(s.id)}" data-process-section>
  <div class="row between"><h4>${esc(s.title)}${s.paper_equation?' · 原文式 '+esc(processEquationLabel(s.paper_equation)):''}</h4><span class="badge ${verdict?.verdict==='ok'&&complete?'good':''}">${status}</span></div>
  ${mathBlock(original?.latex||s.result_latex)}
  ${original&&bareLatex(original.latex)!==bareLatex(s.result_latex)?`<p class="muted">现有推导写法与原文转写有所不同，需在逐步计算中核对二者关系。</p>`:''}
  ${body}
  ${problem?`<p class="notice"><b>需要核对：</b>${esc(problem)}</p>`:''}
  ${v?.upstream_issue?'<p class="muted">相关前置步骤有待修正，完成后需要重新核对本步。</p>':''}
  ${verdict&&verdict.verdict!=='ok'?`<p class="notice"><b>审核Agent1：</b>${richText(verdict.finding)}<br><b>修改要求：</b>${richText(verdict.repair)}</p>`:''}
  <p class="process-verification">公式检查：${derivationBadge(state)}${v?.review?' · 研究员意见：'+esc(v.review.opinion):''}</p>
  ${v?.status==='needs_review'?`<button class="secondary" data-review-step="${esc(s.id)}">记录人工核对意见</button>`:''}
 </article>`;
}
function processFallback(doc){
 return [{id:'unassigned',title:'模型尚待识别',kind:'core',parent_id:'',plain_intro:'这篇论文的模型结构尚未完成整理。已有推导全部保留，请先识别模型并补全计算。',purpose:'',sources:[],sections:doc.scope.sections,foundation_sections:[],actors:[],space_time:'',assumptions:[],mechanisms:'',exogenous:[],endogenous:[],construction:'',equilibrium:'',changes:'',experiments:[],step_ids:doc.steps.map(s=>s.id),assumption_ids:doc.assumptions.map(a=>a.id),symbol_names:doc.symbols.map(s=>s.name),source_pages:[]}];
}
renderDerivation=async function(paper,box){
 if(processObserver)processObserver.disconnect();
 if(processScrollHandler)window.removeEventListener('scroll',processScrollHandler);
 box.innerHTML='<p class="muted">读取模型与逐式推导…</p>';
 let response;try{response=await api('/papers/'+paper.id+'/derivation')}catch(e){box.innerHTML=`<p class="notice">${esc(e.message)}</p>`;return}
 if(!box.isConnected||current?.id!==paper.id)return;
 const rec=response.record,doc=rec?.document,gate=rec?.gate||{blocking:[]},ver=rec?.verification||{steps:{}},companion=response.analysis;
 const modelDoc=companion?.document,review=companion?.review;
 const validMap=doc&&modelDoc&&modelDoc.models.flatMap(m=>m.step_ids).length===doc.steps.length&&doc.steps.every(s=>modelDoc.models.some(m=>m.step_ids.includes(s.id)));
 const models=doc?(validMap?modelDoc.models:processFallback(doc)):[];
 let tocState={};try{tocState=JSON.parse(sessionStorage.getItem('econlab-toc:'+paper.id)||'{}')||{}}catch{}
 const calc=new Map((companion?.current?modelDoc?.calculations||[]:[]).map(c=>[c.step_id,c]));
 const lookup=Object.fromEntries((doc?.steps||[]).map(s=>[s.id,s]));
 const counts=Object.entries(gate.counts||{}).filter(([,n])=>n).map(([k,n])=>(derivationStatuses[k]||k)+' '+n).join(' · ');
 box.innerHTML=`<section class="panel process-introduction" id="process-overview" data-process-section><div class="row between"><h2>模型与过程复现</h2><span class="badge ${gate.passed?'good':''}">${gate.passed?'过程验收通过':'仍有待补齐或核对的内容'}</span></div>
 <p>先读懂每个模型在研究什么，再按原文公式逐行跟算。模型说明、假设、计算过程和经济解释全部展开。</p>
 ${rec?`<p class="muted">推导第 ${rec.revision} 版${companion?' · 模型分析第 '+companion.revision+' 版':''} · ${doc.steps.length} 个推导步骤 · ${calc.size} 个计算讲解草稿</p>`:'<p>尚未建立原文推导记录。</p>'}
 ${companion&&!companion.current?'<p class="notice">原文推导已变化；以下模型目录供参考，计算与审核需要按新版本更新。</p>':''}
 <div class="actions"><button id="process-analysis-run" ${doc?'':'disabled'}>识别模型、补全计算并审核</button><button class="secondary" id="derivation-run">${rec?'继续推导与返修':'建立原文推导'}</button><button class="secondary" id="derivation-scope">设定推导范围</button><button class="secondary" id="lemma-library">引理库</button>${rec?`<a class="button secondary" href="/api/papers/${esc(paper.id)}/derivation/export.md">导出完整推导</a>`:''}</div><div id="derivation-job"></div>
 ${gate.blocking.length?`<p class="muted">已有记录仍有计算缺口或待核对的公式；具体要求列在对应条目旁。计算完整性和数学正确性分别核对。</p>`:''}
 ${(ver.issues||[]).length?globalDerivationIssues(ver.issues,response.missing_dependencies||[]):''}
 </section>
 ${lemmaNotice(response.lemmas||[])}
 ${doc?`<div class="process-layout"><aside class="process-toc" aria-label="模型与公式目录"><h3>模型目录</h3>${processAnchor('process-overview','过程概览')}${models.map(m=>`<details class="toc-model" data-toc-model="${esc(m.id)}" ${tocState[m.id]?'open':''}><summary>${esc(m.title)}</summary><div class="toc-model-content">${processAnchor('model-'+m.id,'模型概览','toc-model-title')}${processAnchor('model-'+m.id+'-description','模型说明')}${m.assumption_ids.length||m.symbol_names.length?processAnchor('model-'+m.id+'-assumptions','假设与符号'):''}${m.step_ids.map(sid=>{const s=lookup[sid];return processAnchor('step-'+sid,(s.paper_equation?'式 '+processEquationLabel(s.paper_equation)+' · ':'')+s.title,'toc-equation')}).join('')}${m.experiments.length?processAnchor('model-'+m.id+'-experiments','政策实验'):''}</div></details>`).join('')}${processAnchor('process-review','审核Agent1意见')}</aside>
 <div class="process-reading">${models.map(m=>{
  const assumptions=doc.assumptions.filter(a=>m.assumption_ids.includes(a.id));
  return `<section class="panel process-model" id="model-${esc(m.id)}" data-process-section><div class="row between"><h2>${esc(m.title)}</h2><span class="badge">${processKinds[m.kind]}</span></div>
   ${m.parent_id?`<p class="muted">基础模型：${processAnchor('model-'+m.parent_id,models.find(x=>x.id===m.parent_id)?.title||'待核对')}</p>`:''}
   <div class="model-plain-language">${richText(m.plain_intro)}</div>
   <section id="model-${esc(m.id)}-description" data-process-section><h3>模型说明</h3>${processModelTable(m)}</section>${processSources(m.source_pages,paper)}
   ${assumptions.length||m.symbol_names.length?`<section id="model-${esc(m.id)}-assumptions" data-process-section><h3>假设与符号</h3>${assumptions.map(a=>{const human=rec.assumption_reviews?.[a.id];return `<div class="process-assumption" id="model-${esc(m.id)}-assumption-${esc(a.id)}"><h4>${esc(processCategories[a.category]||'模型设定')}</h4><p>${richText(a.statement)}</p>${mathBlock(a.latex)}${human?`<p class="notice">补充的公式型假设需要研究员核对。${human.review?'已有意见：'+esc(human.review.opinion):''}</p><button class="secondary" data-review-step="${esc(a.id)}">核对这项假设</button>`:''}</div>`}).join('')}${processSymbolTable(m,doc)}</section>`:''}
   ${m.step_ids.length?`<h3>方程构建与逐步推导</h3>${m.step_ids.map(sid=>processStepHtml(lookup[sid],ver.steps[sid],lookup,calc.get(sid),doc.paper_equations,review)).join('')}`:m.kind==='extension'?'<p>基础方程继承自上面的基础模型；本版本重点说明边界条件和实验设置的改变。</p>':''}
   ${m.experiments.length?`<section id="model-${esc(m.id)}-experiments" data-process-section><h3>政策实验</h3>${m.experiments.map(e=>`<h4>${esc(e.title)}</h4><p>${richText(e.description)}</p>`).join('')}</section>`:''}
  </section>`;
 }).join('')}
 <section class="panel" id="process-review" data-process-section><h2>审核Agent1：过程验收</h2><p>逐项核对计算完整性、数学正确性、符号与下标、成立条件和经济解释。最终公式正确但必要计算缺失时，也应补齐后再验收。</p>
 ${review?`<p class="notice">${review.current?'当前版本的审核意见':'这份审核已过期，不能作为当前版本通过的依据'}</p>${richText(review.summary)}${review.items.filter(i=>i.verdict!=='ok').map(i=>`<div class="process-review-issue">${i.target.startsWith('step:')?processAnchor('step-'+i.target.slice(5),lookup[i.target.slice(5)]?.title||'查看对应公式'):processAnchor('model-'+i.target.slice(6),models.find(m=>m.id===i.target.slice(6))?.title||'查看对应模型')}<p>${richText(i.finding)}</p><p><b>修改要求：</b>${richText(i.repair)}</p></div>`).join('')}`:'<p class="muted">尚未按新标准完成逐项审核。旧的机器检查结果保留，不能代替计算完整性验收。</p>'}</section>
 </div></div>`:''}`;
 const start=async endpoint=>{try{const job=await api('/papers/'+paper.id+endpoint,{method:'POST',body:{}});watchJob(job.id,'#derivation-job',()=>refreshPaper())}catch(e){notify(e.message)}};
 box.querySelector('#derivation-run').onclick=()=>start('/derivation/run');
 box.querySelector('#process-analysis-run').onclick=()=>start('/process-analysis/run');
 box.querySelector('#lemma-library').onclick=()=>lemmaLibrary(response.lemmas||[],paper);
 if(box.querySelector('#derivation-fix-global'))box.querySelector('#derivation-fix-global').onclick=()=>start('/derivation/repair-global');
 box.querySelector('#derivation-scope').onclick=()=>{modal(`<h2>设定推导范围</h2><p>填写目标章节，每行一个。后续模型依赖的基础章节可一并列入，并在说明中写清采用的组件。</p><textarea id="scope-sections">${esc((response.summary?.scope?.sections||doc?.scope.sections||[]).join('\n'))}</textarea><label>说明</label><textarea id="scope-notes">${esc(response.summary?.scope?.notes||'')}</textarea><button id="save-scope">保存范围</button>`);$('#save-scope').onclick=async()=>{try{await api('/papers/'+paper.id+'/derivation/scope',{method:'POST',body:{sections:$('#scope-sections').value.split('\n').map(x=>x.trim()).filter(Boolean),notes:$('#scope-notes').value}});$('#modal').close();await renderPaperTab()}catch(e){notify(e.message)}}};
 box.querySelectorAll('[data-process-anchor]').forEach(a=>a.onclick=e=>{e.preventDefault();document.getElementById(a.dataset.processAnchor)?.scrollIntoView({behavior:'smooth',block:'start'})});
 box.querySelectorAll('[data-review-step]').forEach(button=>button.onclick=()=>{
  const id=button.dataset.reviewStep,asm=doc.assumptions.find(a=>a.id===id),name=lookup[id]?.title||asm?.statement||'模型设定';
  // An accepted assumption becomes a premise of later machine checks: show exactly what is being accepted.
  const formulas=(asm?.formulas||[]).length?`<p class="notice">认可后，以下公式将作为后续机器核验的前提：${asm.formulas.map(f=>`<code>${esc(f.lhs)} = ${esc(f.rhs)}</code>`).join('；')}</p>`:lookup[id]?.uncheckable_reason?`<p class="muted">无法机器核验的原因：${richText(lookup[id].uncheckable_reason)}</p>`:'';
  modal(`<h2>记录人工核对意见</h2><p>${esc(name)}</p>${formulas}<label>审核人</label><input id="step-reviewer"><label>结论</label><select id="step-decision"><option value="accept">通过</option><option value="reject">退回</option></select><label>具体核对内容及依据</label><textarea id="step-opinion"></textarea><p class="muted">人工意见与逐项过程审核分别记录，补齐计算的要求仍需满足。</p><button id="save-step-review">保存意见</button>`);
  $('#save-step-review').onclick=async()=>{try{await api('/papers/'+paper.id+'/derivation/steps/'+encodeURIComponent(id)+'/review',{method:'POST',body:{revision:rec.revision,reviewer:$('#step-reviewer').value.trim(),decision:$('#step-decision').value,opinion:$('#step-opinion').value.trim()}});$('#modal').close();await refreshPaper()}catch(e){notify(e.message)}};
 });
 const nav=box.querySelector('.process-toc');
 box.querySelectorAll('[data-toc-model]').forEach(detail=>detail.addEventListener('toggle',()=>{tocState[detail.dataset.tocModel]=detail.open;try{sessionStorage.setItem('econlab-toc:'+paper.id,JSON.stringify(tocState))}catch{}}));
 if(nav){
  const targets=[...nav.querySelectorAll('[data-process-anchor]')].map(a=>({a,element:document.getElementById(a.dataset.processAnchor)})).filter(x=>x.element);
  let scheduled=false;
  processScrollHandler=()=>{if(scheduled||!box.isConnected)return;scheduled=true;requestAnimationFrame(()=>{scheduled=false;let chosen=targets[0],best=-Infinity;for(const item of targets){const top=item.element.getBoundingClientRect().top;if(top<=185&&top>best){chosen=item;best=top}}for(const item of targets){const active=item===chosen;item.a.classList.toggle('active',active);if(active)item.a.setAttribute('aria-current','location');else item.a.removeAttribute('aria-current')}nav.querySelectorAll('details.toc-model').forEach(detail=>detail.classList.toggle('active-model',!!detail.querySelector('[aria-current="location"]')));})};
  window.addEventListener('scroll',processScrollHandler,{passive:true});processScrollHandler();
 }
};
