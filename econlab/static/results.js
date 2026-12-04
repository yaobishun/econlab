'use strict';
/* Result-oriented replication (P4): another reasonable model for the paper's research questions. docs/result-p4.md */
const originZh={library:'方法库（其他论文的模型）',new:'自建替代模型'};
const aspectZh={preferences:'偏好',technology:'技术',market:'市场结构',mobility:'要素流动',geography:'地理',trade:'贸易',other:'其他'};
const compZh={same:'同义',proxy:'代理',unavailable:'无法提供'};
const checkStateZh={pass:'通过',fail:'不通过',warn:'提醒',na:'不适用'};
const claimStateZh={consistent:'成立',inconsistent:'不成立',error:'出错'};

function scorecardHtml(card){
 if(!card)return '';
 const p=card.process,r=card.result,tot=x=>x?`<b>${pts(x.final_total)}</b> 分 ${x.passed?'<span class="badge good">达标</span>':'<span class="badge">未达标</span>'} ${x.signoff&&x.signoff.decision==='accept'&&x.signoff.current?'<span class="badge good">已终审</span>':'<span class="badge">未终审</span>'}`:'<span class="muted">尚无有效评审</span>';
 const cell=x=>x?`${x.score==null?'—':pts(x.score)}<br><span class="muted">${esc(scopeStatusZh[x.status]||x.status||'')}</span>`:'—';
 return `<section class="panel"><h3>两类评分并列</h3><p class="muted">《复现评价标准》要求过程分与结果分分别报告：过程总分 = 公共部分 × 30% + 各问题加权 × 70%；结果总分 = 各问题结果分按权重的加权平均。两类总分均以 80 分为试行门槛。</p>
 <div class="score-pair"><div class="card-field"><b>过程导向</b><p>${tot(p)}</p></div><div class="card-field"><b>结果导向</b>${r?`<span class="muted"> · ${esc(r.label||'')}</span>`:''}<p>${tot(r)}</p></div></div>
 ${card.questions.length?`<table class="deriv-table"><tr><th>研究问题</th><th>权重</th><th>过程分</th><th>结果分</th></tr>${card.questions.map(q=>`<tr><td><b>${esc(q.question_id)}</b> ${esc(q.title)}</td><td>${q.weight?q.weight+'%':'0（背景）'}</td><td>${cell(q.process)}</td><td>${cell(q.result)}</td></tr>`).join('')}</table>`:''}</section>`;
}

async function renderResults(p,box){
 box.innerHTML='<p class="muted">读取结果导向复现…</p>';
 let r;try{r=await api('/papers/'+p.id+'/results')}catch(e){box.innerHTML=`<p class="notice">${esc(e.message)}</p>`;return}
 const passedLib=r.library.filter(m=>(m.process||[]).some(x=>x.signed_off)).length;
 box.innerHTML=`<section class="panel"><div class="row between"><h2>结果导向复现</h2><span class="muted">${esc(r.rubric.title)} · 门槛 ${r.rubric.threshold} 分</span></div>
 <p class="muted">围绕原文的研究问题和核心结论，换一个非原文的合理模型重新研究：可比 20 · 模型与求解有效 30 · 结论证据 30 · 机制与边界 20。宿主实际运行替代模型，把它自己的均衡方程代入它的解，按真实输出检验每条结论，并用同一组判据在原文模型数据上计算作对照；独立审稿 Agent 逐检查点评分，研究员终审。结果导向不影响原文方法的开放。</p>
 <p>方法库中可作替代的其他论文模型 <b>${r.library.length}</b> 个（已通过过程复现终审 ${passedLib} 个）· 自建替代模型 ${r.allow_new?'<span class="badge good">允许</span>':'<span class="badge">已关闭</span>'}</p>
 ${r.library.length<10?'<p class="notice">原定在方法库积累约 10–20 篇已通过过程复现的论文后正式开展结果导向复现。目前不满足这一条件，本页结果属于试点，替代模型多为 Agent 自建。</p>':''}
 <p>问题卡来自评价依据${r.basis.revision?`第 ${r.basis.revision} 版 ${r.basis.confirmed?'<span class="badge good">已确认</span>':'<span class="badge bad">尚未确认</span>'}`:'（尚未拟定，Agent 将自行拆分研究问题，需研究员确认）'}</p>
 <div class="actions"><button id="res-new">新建结果导向研究</button></div><div id="res-job"></div></section>
 ${scorecardHtml(r.scorecard)}
 <section class="panel"><h3>研究（${r.studies.length}）</h3>${r.studies.length?`<table class="deriv-table"><tr><th>研究</th><th>替代模型</th><th>方案</th><th>推导链</th><th></th></tr>${r.studies.map(s=>`<tr><td>${esc(s.title)}</td><td>${s.model?esc(s.model.name)+'<br><span class="muted">'+esc(originZh[s.model.origin]||s.model.origin)+'</span>':'—'}</td><td>${s.revision?'第 '+s.revision+' 版 '+(s.confirmed?'<span class="badge good">已确认</span>':'<span class="badge">待确认</span>'):'尚未拟定'}</td><td>${s.gate==null?'—':s.gate?'<span class="badge good">核验通过</span>':'<span class="badge bad">未通过</span>'}</td><td><button class="secondary" data-open-study="${esc(s.id)}">查看</button></td></tr>`).join('')}</table>`:'<p class="muted">尚无研究。新建后，Agent 拟定替代模型方案、写推导链和求解器并实际运行；研究员核对方案后再独立审稿。</p>'}</section>
 <div id="res-study"></div>`;
 $('#res-new').onclick=()=>{
  modal(`<h2>新建结果导向研究</h2><label>名称</label><input id="rn-title" placeholder="如：Armington 模型重做贸易自由化问题"><label>替代模型来源</label><select id="rn-origin"><option value="">由 Agent 选择（优先方法库）</option>${r.library.length?'<option value="library">方法库中的其他论文模型</option>':''}${r.allow_new?'<option value="new">自建替代模型</option>':''}</select>${r.library.length?`<label>指定方法（可选）</label><select id="rn-method"><option value="">—</option>${r.library.map(m=>`<option value="${esc(m.method_id)}">${esc(m.name)}（${esc(m.source_papers.map(x=>x.title).join('、'))}）</option>`).join('')}</select>`:''}<label>给 Agent 的说明（可选）</label><textarea id="rn-ins" placeholder="如：用不含劳动力流动的模型，检验结论是否依赖迁移"></textarea><div class="actions"><button id="rn-go">新建并开始</button></div>`);
  $('#rn-go').onclick=async()=>{const title=$('#rn-title').value.trim();if(!title){notify('请填写名称');return}
   try{const st=await api('/papers/'+p.id+'/results',{method:'POST',body:{title}});const body={instructions:$('#rn-ins').value.trim(),origin:$('#rn-origin').value,method_id:$('#rn-method')?$('#rn-method').value:''};
    const j=await api('/papers/'+p.id+'/results/'+st.id+'/run',{method:'POST',body});$('#modal').close();watchJob(j.id,'#res-job',()=>renderResults(p,box));renderStudy(p,st.id)}catch(e){notify(e.message)}}};
 box.querySelectorAll('[data-open-study]').forEach(b=>b.onclick=()=>renderStudy(p,b.dataset.openStudy));
 if(r.studies.length)renderStudy(p,r.studies[0].id);
}

function planHtml(doc){
 if(!doc)return '<p class="muted">方案尚未拟定。</p>';
 const m=doc.model;
 return `<div class="card-field"><b>${esc(m.name)}</b> <span class="badge">${esc(originZh[m.origin]||m.origin)}</span>${m.method_id?' <code>'+esc(m.method_id)+'</code>':''}<p>${richText(m.summary)}</p>
 <table class="deriv-table"><tr><th>方面</th><th>原文模型</th><th>替代模型</th><th>原因</th></tr>${m.changes.map(c=>`<tr><td>${esc(aspectZh[c.aspect]||c.aspect)}</td><td>${richText(c.original)}</td><td>${richText(c.alternative)}</td><td>${richText(c.why)}</td></tr>`).join('')}</table>${m.comparability_note?`<p class="muted">可比性：${richText(m.comparability_note)}</p>`:''}</div>
 <h4>问题卡</h4><table class="deriv-table"><tr><th>研究问题</th><th>权重</th><th>研究对象与政策冲击</th><th>情景</th><th>待检验结论与判据</th></tr>${doc.cards.map(c=>`<tr><td><b>${esc(c.question_id)}</b> ${esc(c.title)}</td><td>${c.weight?c.weight+'%':'0（背景）'}${c.core?'<br><span class="muted">核心</span>':''}</td><td>${richText(c.object)}<br><span class="muted">冲击：</span>${richText(c.shock)}</td><td>${c.scenarios.length?c.scenarios.map(esc).join('、'):'<span class="badge">未开展</span>'}</td><td>${c.conclusions.map(k=>`<div><b>${esc(k.id)}</b> ${esc(k.statement)}（${k.weight}%）${k.claims.map(x=>`<br><code>${esc(x.expr)}</code> ${esc(expectZh[x.expect]||x.expect)}${x.reduce==='share'?'（至少 '+Math.round(x.min_share*100)+'%）':''}`).join('')}</div>`).join('')||'—'}</td></tr>`).join('')}</table>
 <h4>指标映射</h4><table class="deriv-table"><tr><th>指标</th><th>可比性</th><th>替代模型算法</th><th>原文模型数据算法</th><th>原文报告值</th></tr>${doc.indicators.map(i=>`<tr><td><code>${esc(i.id)}</code> ${esc(i.label)}${i.unit?' ('+esc(i.unit)+')':''}${i.definition?'<br><span class="muted">'+esc(i.definition)+'</span>':''}</td><td>${esc(compZh[i.comparability]||i.comparability)}${i.note?'<br><span class="muted">'+esc(i.note)+'</span>':''}</td><td>${i.alt?`<code>${esc(i.alt.expr)}</code><br><span class="muted">${i.alt.sources.map(s=>esc(s.alias+'='+s.scenario)).join('，')}</span>`:'—'}</td><td>${i.original?`<code>${esc(i.original.expr)}</code><br><span class="muted">${i.original.sources.map(s=>esc(s.alias+'='+s.ref)).join('，')}</span>`:'—'}</td><td>${i.paper_value?fmt(i.paper_value.value)+' <span class="muted">'+esc(i.paper_value.ref)+'</span>':'—'}</td></tr>`).join('')}</table>
 <details><summary>情景、敏感性变体与残差设置</summary><table class="deriv-table"><tr><th>情景 / 变体</th><th>参数</th></tr>${doc.scenarios.map(s=>`<tr><td><code>${esc(s.id)}</code> ${esc(s.label)}</td><td><code>${esc(JSON.stringify(s.parameters))}</code></td></tr>`).join('')}${doc.variants.map(s=>`<tr><td>变体 <code>${esc(s.id)}</code> ${esc(s.label)}</td><td><code>${esc(JSON.stringify(s.parameters))}</code></td></tr>`).join('')}</table>
 ${doc.residual_cases.map(k=>`<p><b>${esc(k.label)}</b> <code>${esc(k.id)}</code> · 步骤 ${k.steps.map(esc).join('、')} · 数据 ${k.sources.map(s=>esc(s.alias+'='+s.scenario+(s.variant?'/'+s.variant:''))).join('、')}</p>`).join('')||'<p class="muted">残差设置在求解器运行成功后由 Agent 拟定。</p>'}</details>
 ${doc.notes?`<p class="muted">${richText(doc.notes)}</p>`:''}`;
}

function derivationBrief(rec){
 if(!rec)return '<p class="muted">替代模型推导链尚未建立。</p>';
 const g=rec.gate,v=rec.verification;
 return `<p>第 ${rec.revision} 版 · ${g.passed?'<span class="badge good">机器核验通过</span>':'<span class="badge bad">未通过</span>'} <span class="muted">${esc(Object.entries(g.counts||{}).map(([k,n])=>k+' '+n).join(' · '))}${g.unreviewed.length?' · 无法机检、交审稿判断：'+g.unreviewed.map(esc).join('、'):''}</span></p>
 ${g.blocking.length?`<div class="notice">${g.blocking.slice(0,12).map(b=>`<p><code>${esc(b.step_id||'')}</code> ${esc(b.message)}</p>`).join('')}</div>`:''}
 <details><summary>推导步骤（${rec.document.steps.length}）</summary>${rec.document.assumptions.map(a=>`<p><b>${esc(a.id)}</b> ${esc(a.category)}：${richText(a.statement)}</p>`).join('')}
 ${rec.document.steps.map(s=>{const st=(v.steps[s.id]||{}).status||'';return `<div class="card-field"><p><code>${esc(s.id)}</code> ${esc(s.title)} ${s.paper_equation?esc(s.paper_equation):''} ${derivationBadge(st)}</p>${mathBlock(s.result_latex)}${s.explanation?`<p class="muted">${richText(s.explanation)}</p>`:''}</div>`}).join('')}</details>`;
}

function resultEvidenceHtml(ev){
 const pend=(label,e)=>`<div class="card-field"><b>${label}</b> <span class="badge">${e&&e.stale?'输入已变化，需重新计算':'尚未计算'}</span></div>`;
 let out='';
 if(ev.provenance){const pr=ev.provenance.payload;out+=`<div class="card-field"><b>出处证明</b> <span class="badge ${pr.status==='pass'?'good':'bad'}">${pr.status==='pass'?'非原文模型':'未通过'}</span><table class="deriv-table">${pr.checks.map(c=>`<tr><td>${esc(c.label||c.id)}</td><td>${esc(checkStateZh[c.status]||c.status)}</td><td class="muted">${esc(c.detail||'')}</td></tr>`).join('')}</table></div>`}else out+=pend('出处证明');
 out+=evidenceHtml({residual:ev.residual||[],trace:[],conclusion:[]},ev.code_map?{evidence:ev.code_map,stale:false}:null).replace(/^<section class="panel"><h3>主机证据<\/h3><p class="muted">[^<]*<\/p>/,'').replace(/<\/section>$/,'');
 if(ev.indicator_compare){const c=ev.indicator_compare.payload,side=s=>!s?'—':s.error?'<span class="muted">'+esc(s.error)+'</span>':s.value!=null?fmt(s.value):`${s.size} 个位置<br><span class="muted">${fmt(s.min)} 至 ${fmt(s.max)}</span>`;
  out+=`<div class="card-field"><b>指标对照</b><p class="muted">同一指标：原文报告值 · 原文模型数据（宿主按原文作者的解计算）· 替代模型（宿主按替代模型的实际运行计算）。</p><table class="deriv-table"><tr><th>指标</th><th>可比性</th><th>原文报告</th><th>原文模型数据</th><th>替代模型</th><th>比值</th><th>符号</th></tr>${c.indicators.map(i=>`<tr><td><code>${esc(i.id)}</code> ${esc(i.label)}${i.unit?' ('+esc(i.unit)+')':''}</td><td>${esc(compZh[i.comparability]||i.comparability)}</td><td>${i.paper_value?fmt(i.paper_value.value):'—'}</td><td>${side(i.original)}</td><td>${side(i.alt)}</td><td>${i.ratio==null?'—':fmt(i.ratio)}</td><td>${i.sign_agree==null?'—':i.sign_agree?'一致':'<span class="badge bad">相反</span>'}</td></tr>`).join('')}</table>
  <table class="deriv-table concl-table"><tr><th>结论</th><th>替代模型</th><th>原文模型数据</th><th>两者</th></tr>${c.conclusions.map(k=>`<tr><td><code>${esc(k.conclusion_id)}</code> ${esc(k.alt?.label||'')}</td><td>${esc(claimStateZh[k.alt?.status]||k.alt?.status||'—')}${(k.alt?.claims||[]).map(x=>'<br><span class="muted">'+esc(x.label||x.id)+'：'+(x.value!=null?fmt(x.value):x.size?x.satisfied+'/'+x.size:'')+'</span>').join('')}</td><td>${k.original?esc(claimStateZh[k.original.status]||k.original.status):'—'}</td><td>${k.agree==null?'—':k.agree?'<span class="badge good">一致</span>':'<span class="badge bad">不同</span>'}</td></tr>`).join('')}</table></div>`}else out+=pend('指标对照');
 if(ev.robustness){const b=ev.robustness.payload;out+=`<div class="card-field"><b>稳健性（敏感性变体）</b><table class="deriv-table"><tr><th>结论</th><th>基准</th>${b.variants.map(x=>`<th>${esc(x.label)}</th>`).join('')}<th>成立比例</th></tr>${b.conclusions.map(k=>`<tr><td><code>${esc(k.conclusion_id)}</code></td><td>${esc(claimStateZh[b.baseline[k.conclusion_id]]||b.baseline[k.conclusion_id]||'—')}</td>${b.variants.map(x=>`<td>${esc(claimStateZh[x.conclusions[k.conclusion_id]]||x.conclusions[k.conclusion_id]||'—')}</td>`).join('')}<td>${k.holds}/${k.total}</td></tr>`).join('')}</table></div>`}
 return out;
}

async function renderStudy(p,sid){
 const box=$('#res-study');if(!box)return;box.innerHTML='<p class="muted">读取研究…</p>';
 let d;try{d=await api('/papers/'+p.id+'/results/'+sid)}catch(e){box.innerHTML=`<p class="notice">${esc(e.message)}</p>`;return}
 const st=d.study,doc=st.document,c=st.confirmation,a=d.analysis;
 const conf=!st.revision?'<span class="badge">尚未拟定</span>':c&&c.current?`<span class="badge good">已由 ${esc(c.reviewer)} 确认</span>`:c?'<span class="badge bad">确认后已修改，需重新确认</span>':'<span class="badge">待研究员确认</span>';
 const g=d.gates||{},gate=(k,t)=>`${t} ${gateText(g[k]===undefined?null:g[k])}`;
 box.innerHTML=`<section class="panel"><div class="row between"><h3>${esc(st.title)}${st.revision?' · 方案第 '+st.revision+' 版':''}</h3>${conf}</div>
 <p>${gate('non_original','非原文模型')} · ${gate('alt_derivation','替代模型推导')} · ${gate('runs','全部情景运行')} · ${gate('alt_residuals','自身均衡残差')}</p>
 <div class="actions"><button id="st-run">运行总控（继续下一步）</button><button class="secondary" id="st-repropose">按说明重新拟定方案</button><button class="secondary" id="st-evidence">重新计算证据与解释</button><button class="secondary" id="st-edit" ${doc?'':'disabled'}>编辑方案</button>${st.revision&&!(c&&c.current)?'<button id="st-confirm">确认方案</button>':''}<button class="secondary" id="st-delete">删除</button></div>
 <p class="muted">总控依次：拟定方案 → 替代模型推导链（机器核验，失败自动修正至多 3 轮）→ 求解器（实际运行，失败按日志修正至多 3 轮）→ 自身残差设置 → 宿主证据与结果解释 → 研究员确认方案 → 独立审稿 → 未达标定点返修至多 2 轮 → 研究员终审。</p></section>
 <section class="panel"><h3>方案</h3>${planHtml(doc)}</section>
 <section class="panel"><h3>替代模型推导链</h3>${derivationBrief(st.derivation)}</section>
 <section class="panel"><h3>求解器与运行</h3>${st.solver?`<details><summary>求解器第 ${st.solver.revision} 版（${esc(st.solver.reason||'')}）</summary><pre>${esc(st.solver.code)}</pre></details>`:'<p class="muted">尚无求解器。</p>'}
 ${d.runs.length?`<table class="deriv-table"><tr><th>情景</th><th>变体</th><th>状态</th><th>时间</th></tr>${d.runs.map(x=>`<tr><td>${esc(x.scenario)}</td><td>${esc(x.variant||'—')}</td><td>${x.status==='passed'?'<span class="badge good">成功</span>':'<span class="badge bad">失败</span>'}${x.error?'<br><span class="muted">'+esc(String(x.error).slice(0,300))+'</span>':''}</td><td>${esc(String(x.created||'').slice(0,16))}</td></tr>`).join('')}</table>`:''}${d.missing_runs.length?`<p class="muted">待运行：${d.missing_runs.map(x=>esc(x[0]+(x[1]?'/'+x[1]:''))).join('、')}</p>`:''}</section>
 <section class="panel"><h3>宿主证据</h3><p class="muted">全部由宿主计算，Agent 不能自填：出处证明、替代模型自身方程代入其解的残差、指标与结论判据（替代模型与原文模型数据各算一遍）、敏感性变体下结论是否成立、方程—代码映射（片段由宿主截取）。</p>${doc?resultEvidenceHtml(d.evidence):''}</section>
 <section class="panel"><h3>结果解释</h3>${a?`${a.current?'':'<p class="notice">证据已更新，解释需要重写（运行“重新计算证据与解释”）。</p>'}${a.answer.questions.map(q=>`<div class="card-field"><b>${esc(q.question_id)}</b><p><b>机制</b> ${richText(q.mechanism)}</p><p><b>适用范围</b> ${richText(q.applicability)}</p><p><b>假设变化的影响</b> ${richText(q.assumptions)}</p><p><b>与原文比较</b> ${richText(q.comparison)}</p></div>`).join('')}<p>${richText(a.answer.summary)}</p>`:'<p class="muted">证据计算后由 Agent 依据真实输出撰写。</p>'}</section>
 <section class="panel"><h3>审稿记录（${d.reviews.length}）</h3>${d.reviews.length?`<table class="deriv-table"><tr><th>时间</th><th>审稿分</th><th>终审分</th><th>达标</th><th>终审</th><th></th></tr>${d.reviews.map(v=>`<tr><td>${esc(String(v.created||'').slice(0,16))}</td><td>${pts(v.total)}</td><td>${pts(v.final_total)}</td><td>${v.passed?'<span class="badge good">达标</span>':'<span class="badge">未达标</span>'}</td><td>${v.signoff?`<span class="badge ${v.signoff.decision==='accept'&&v.signoff.current?'good':''}">${v.signoff.decision==='accept'?'通过':'退回'}${v.signoff.current?'':'（已过期）'}</span>`:'—'}</td><td><button class="secondary" data-open-rreview="${esc(v.id)}">查看</button></td></tr>`).join('')}</table>`:'<p class="muted">研究员确认方案后，总控打包材料并由独立审稿 Agent 评审。</p>'}<div id="res-review"></div></section>
 ${d.knowledge.filter(k=>k.study_id===sid).length?`<section class="panel"><h3>已写入方法库的适用范围与边界</h3>${d.knowledge.filter(k=>k.study_id===sid).map(k=>`<div class="card-field"><p><b>适用范围</b> ${richText(k.applicability)}</p><p><b>边界</b> ${richText(k.boundary)}</p><p class="muted">${esc(k.reviewer)} · ${esc(String(k.created||'').slice(0,16))}</p></div>`).join('')}</section>`:''}`;
 const job=async(path,body)=>{try{const j=await api('/papers/'+p.id+'/results/'+sid+path,{method:'POST',body:body||{}});watchJob(j.id,'#res-job',()=>renderStudy(p,sid));$('#res-job').scrollIntoView({behavior:'smooth',block:'center'})}catch(e){notify(e.message)}};
 $('#st-run').onclick=()=>job('/run');
 $('#st-repropose').onclick=()=>{modal(`<h2>重新拟定方案</h2><p class="muted">Agent 参考当前方案（保留研究员的修改）重新拟定；保存后需要重新确认。</p><label>说明</label><textarea id="rp-ins"></textarea><div class="actions"><button id="rp-go">重新拟定并继续</button></div>`);$('#rp-go').onclick=()=>{$('#modal').close();job('/run',{repropose:true,instructions:$('#rp-ins').value.trim()})}};
 $('#st-evidence').onclick=()=>job('/evidence');
 $('#st-edit').onclick=()=>{modal(`<h2>编辑结果导向研究方案</h2><p class="muted">JSON 格式，字段见 docs/result-p4.md §E.2.2。保存后需要重新确认。</p><textarea id="st-json" style="min-height:420px;font-family:monospace">${esc(JSON.stringify(doc,null,2))}</textarea><label>修改说明</label><input id="st-reason"><div class="actions"><button id="st-save">保存</button></div>`);$('#st-save').onclick=async()=>{let x;try{x=JSON.parse($('#st-json').value)}catch{notify('JSON 格式有误');return}try{await api('/papers/'+p.id+'/results/'+sid+'/document',{method:'POST',body:{document:x,revision:st.revision,reason:$('#st-reason').value.trim()}});$('#modal').close();renderStudy(p,sid)}catch(e){notify(e.message)}}};
 if($('#st-confirm'))$('#st-confirm').onclick=()=>{modal(`<h2>确认结果导向研究方案</h2><p>确认替代模型、问题卡、冲击与指标映射、敏感性变体和残差设置。确认后才能正式审稿；之后修改方案会使确认失效，已有审稿标为过期。</p>${whoFields('stc')}<div class="actions"><button id="stc-ok">确认</button></div>`);$('#stc-ok').onclick=async()=>{try{await api('/papers/'+p.id+'/results/'+sid+'/confirm',{method:'POST',body:{revision:st.revision,reviewer:$('#stc-reviewer').value.trim(),opinion:$('#stc-opinion').value.trim()}});$('#modal').close();renderStudy(p,sid)}catch(e){notify(e.message)}}};
 $('#st-delete').onclick=async()=>{if(!confirm('删除这份结果导向研究（方案、推导链、运行与证据）？审稿记录保留但标为过期。'))return;try{await api('/papers/'+p.id+'/results/'+sid,{method:'DELETE'});box.innerHTML='';notify('已删除');refreshPaper()}catch(e){notify(e.message)}};
 box.querySelectorAll('[data-open-rreview]').forEach(b=>b.onclick=()=>openReview(p,b.dataset.openRreview,'#res-review','#res-job'));
 if(d.reviews.length)openReview(p,d.reviews[0].id,'#res-review','#res-job');
}
