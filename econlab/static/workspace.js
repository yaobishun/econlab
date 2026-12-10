'use strict';

// Reuse the existing scientific editors, reviewers and run views inside four paper workspaces.
const originalPaperTab = renderPaperTab;
const originalRoute = route;
const originalLibraryPage = libraryPage;
const categoryNames = {trade:'贸易文献', spatial:'量化空间文献'};
const workspaceTabs = {card:'文献知识卡', process:'过程复现', results:'结果复现', evaluation:'复现评分'};
let activityTimer;
let activityRequest = false;

function workspaceHelp(text) {
 return `<p class="workspace-help">${text}</p>`;
}

function friendlyProblem(text) {
 if (/already has an active writer/i.test(text)) return '这项旧任务因原 Codex 对话被占用而未执行。重新继续时会从本地记录恢复独立会话。';
 if (/附录必须|附录需要|cannot.*PDF/i.test(text)) return '附件类型需要核对。MAT、CSV 等文件应标为输入数据，附录应使用 PDF。';
 if (/undeclared_symbol/.test(text)) return '公式中有尚未登记或名称不一致的符号，需要核对符号表。';
 if (/empty_section/.test(text)) return '章节名称与推导步骤没有对应，请核对推导范围。';
 if (/quota|usage.?limit|额度|rate.?limit/i.test(text)) return 'Codex 额度暂不可用，已有记录已保存。';
 return text || '请查看任务详情。';
}

route = async function () {
 clearTimeout(activityTimer);
 const parts = location.hash.slice(1).split('/');
 if (parts[0] === 'help') {
  routeEpoch++; current = null;
  document.querySelectorAll('header nav a').forEach(a=>a.classList.toggle('active',a.hash==='#help'));
  renderWorkspaceGuide();
  return;
 }
 if (parts[0] === 'projects') {
  routeEpoch++; current = null;
  document.querySelectorAll('header nav a').forEach(a=>a.classList.toggle('active',a.hash==='#projects'));
  await renderResearchProjects(parts[1]);
  return;
 }
 await originalRoute();
};
window.removeEventListener('hashchange', originalRoute);
window.addEventListener('hashchange', route);

libraryPage = async function (name, epoch) {
 if (name !== 'papers') {
  // Methods and tools stay browsable: result-oriented sign-off writes applicability notes to the method pages.
  return originalLibraryPage(name, epoch);
 }
 const papers = await api('/papers');
 const profiles = await Promise.all(papers.map(p => api('/papers/'+p.id+'/profile')));
 if (epoch !== routeEpoch) return;
 $('#app').innerHTML = title('ECONLAB','文献库','按研究领域查找论文，打开一篇论文后查看知识卡、过程复现、结果复现和评分。') +
  `<div class="library-toolbar"><div class="category-filters" role="group" aria-label="文献分类">
   <button data-category="all" class="active">全部文献</button><button data-category="trade">贸易文献</button>
   <button data-category="spatial">量化空间文献</button><button data-category="both">两者交叉</button>
   <button data-category="unclassified">待分类</button></div><button id="import">导入论文</button></div>
   <input id="search" class="search" placeholder="搜索标题、作者、年份或研究特征" aria-label="搜索文献">
   <div id="records" class="list"></div>`;
 let category = 'all';
 function draw() {
  const query = $('#search').value.toLowerCase();
  const selected = papers.map((paper,index) => ({paper,profile:profiles[index]})).filter(({paper,profile}) => {
   const tags = profile.categories;
   const matches = category === 'all' || (category === 'both' ? tags.includes('trade') && tags.includes('spatial') : category === 'unclassified' ? !tags.length : tags.includes(category));
   return matches && JSON.stringify([paper.title,paper.authors,paper.year,profile.features]).toLowerCase().includes(query);
  });
  $('#records').innerHTML = selected.map(({paper:p,profile}) => `<a href="#paper/${p.id}" class="item">
   <div class="row between"><h2>${esc(p.title)}</h2><span>${profile.categories.map(v=>badge(categoryNames[v])).join('')||badge('待分类')}</span></div>
   <p class="muted">${esc((p.authors||[]).join('、'))} · ${esc(p.year||'年份待确认')} ${profile.journal?'· '+esc(profile.journal):''}</p>
   <p>${esc((p.card.research_question?.text||'导入后可先生成知识卡，再选择复现任务。').slice(0,180))}</p>
   <div class="paper-features">${profile.features.map(v=>`<span>${esc(v)}</span>`).join('')}</div>
   <small>打开论文 →</small></a>`).join('') || '<p class="empty">当前筛选下没有论文。可以调整筛选，或导入 PDF。</p>';
 }
 document.querySelectorAll('[data-category]').forEach(button => button.onclick = () => {
  category = button.dataset.category;
  document.querySelectorAll('[data-category]').forEach(b=>b.classList.toggle('active',b===button));
  draw();
 });
 $('#search').oninput = draw;
 $('#import').onclick = importDialog;
 draw();
};

importDialog = function () {
 modal(`<h2>导入论文</h2><p>先保存 PDF 和生成文献知识卡。分类可同时选择，后续在论文页启动过程复现或结果复现。</p>
  <label for="pdf">论文 PDF</label><input id="pdf" type="file" accept=".pdf">
  <fieldset><legend>文献分类</legend>${Object.entries(categoryNames).map(([key,name])=>`<label><input type="checkbox" name="import-category" value="${key}"> ${name}</label>`).join('')}</fieldset>
  <label><input id="analyze" type="checkbox" checked> 导入后调用 Codex 逐页阅读并生成知识卡</label>
  <p class="muted">AI 阅读会将论文页面发送至 Codex 在线服务，并消耗账户额度。</p>
  <button id="do-import">导入论文</button><p id="import-status" role="status"></p>`);
 $('#do-import').onclick = async event => {
  const file = $('#pdf').files[0];
  if (!file) return notify('请选择 PDF');
  const categories = [...document.querySelectorAll('[name="import-category"]:checked')].map(e=>e.value);
  event.target.disabled = true;
  try {
   const form = new FormData(); form.append('file',file); form.append('analyze','false'); form.append('complete','false');
   const result = await api('/papers',{method:'POST',body:form});
   if (!result.duplicate && categories.length) await api('/papers/'+result.paper.id+'/profile',{method:'PUT',body:{revision:0,document:{categories}}});
   if ($('#analyze').checked && !result.duplicate) await api('/papers/'+result.paper.id+'/analyze',{method:'POST',body:{resume:true,complete:false}});
   $('#modal').close(); location.hash = '#paper/'+result.paper.id;
   notify(result.duplicate?'该论文已在文献库中':'论文已保存');
  } catch (error) { $('#import-status').textContent=error.message; event.target.disabled=false; }
 };
};

paperPage = async function (id, epoch) {
 const [paper,profile] = await Promise.all([api('/records/paper/'+id),api('/papers/'+id+'/profile')]);
 if (epoch !== routeEpoch) return;
 current = {...paper, workspaceProfile:profile};
 const requested = location.hash.split('/')[2];
 tab = workspaceTabs[requested] ? requested : 'card';
 $('#app').innerHTML = `<a class="muted" href="#papers">← 文献库</a>` + title('PAPER',esc(paper.title),esc((paper.authors||[]).join('、')+' '+paper.year)) +
  `<div class="row between"><div id="paper-category-labels">${profile.categories.map(c=>badge(categoryNames[c])).join('')||badge('待分类')}</div>
  <button class="secondary" id="edit-profile">修改文献信息与分类</button></div>
  <section id="activity-summary" class="panel activity-summary" aria-live="polite">正在读取任务进度…</section>
  <div id="todo-panel"></div>
  <div class="tabs workspace-tabs" role="tablist">${Object.entries(workspaceTabs).map(([key,name])=>`<button role="tab" aria-selected="${tab===key}" class="${tab===key?'active':''}" data-tab="${key}">${name}</button>`).join('')}</div>
  <div id="paper-content"></div><details class="supporting-records"><summary>资料与记录</summary>
   <div class="actions"><button class="secondary" data-support="assets">原文与附件</button><button class="secondary" data-support="chat">论文追问与已保存对话</button>
   <button class="secondary" data-support="links">关联方法与工具</button><button class="secondary" data-support="report">导出复现报告</button><button class="secondary" data-support="review">人工修订记录</button></div>
   <div id="support-content"></div></details>`;
 document.querySelectorAll('.workspace-tabs button').forEach(b=>b.onclick=()=>gotoPaperTab(b.dataset.tab));
 document.querySelectorAll('[data-support]').forEach(b=>b.onclick=()=>openSupportingTab(b.dataset.support));
 $('#edit-profile').onclick = editPaperProfile;
 renderTodo(current);
 await renderPaperTab();
 await refreshActivity(id,epoch);
};

gotoPaperTab = function (name) {
 const aliases = {derivation:'process', reproduction:'process'};
 name = aliases[name] || name;
 if (!workspaceTabs[name]) { openSupportingTab(name); return; }
 tab = name;
 document.querySelectorAll('.workspace-tabs button').forEach(button=>{
  const selected = button.dataset.tab === name;
  button.classList.toggle('active',selected); button.setAttribute('aria-selected',String(selected));
 });
 renderPaperTab();
};

refreshPaper = async function () {
 if (!current) return;
 const id = current.id, epoch = routeEpoch;
 const [paper,profile] = await Promise.all([api('/records/paper/'+id),api('/papers/'+id+'/profile')]);
 if (epoch !== routeEpoch || current?.id !== id) return;
 current = {...paper,workspaceProfile:profile};
 renderTodo(current);
 await renderPaperTab();
};

async function editPaperProfile() {
 const profile = current.workspaceProfile;
 modal(`<h2>文献信息与分类</h2><fieldset><legend>可同时属于两类</legend>${Object.entries(categoryNames).map(([key,name])=>`<label><input name="profile-category" type="checkbox" value="${key}" ${profile.categories.includes(key)?'checked':''}> ${name}</label>`).join('')}</fieldset>
  <label>期刊来源</label><input id="profile-journal" value="${esc(profile.journal)}">
  <label>研究特征（用中文逗号分隔）</label><input id="profile-features" value="${esc(profile.features.join('，'))}">
  <button id="save-profile">保存</button><p id="profile-error" role="status"></p>`);
 $('#save-profile').onclick=async()=>{
  try {
   await api('/papers/'+current.id+'/profile',{method:'PUT',body:{revision:profile.revision,document:{
    categories:[...document.querySelectorAll('[name="profile-category"]:checked')].map(e=>e.value),
    journal:$('#profile-journal').value,features:$('#profile-features').value.split(/[，,]/).map(v=>v.trim()).filter(Boolean)}}});
   $('#modal').close(); await paperPage(current.id,routeEpoch);
  } catch (error) { $('#profile-error').textContent=error.message; }
 };
}

renderPaperTab = async function () {
 const paper = current, box = $('#paper-content');
 if (!paper || !box) return;
 if (tab === 'card') {
  const profile = paper.workspaceProfile;
  const content = {research_question:'这篇文章在研究什么',model_sources:'模型来源与本文扩展',data_sources:'数据从哪里来',data_usage:'数据如何使用',findings:'主要结论',limitations:'适用范围与局限'};
  box.innerHTML = `<section class="panel"><div class="row between"><h2>文献知识卡</h2><div class="actions"><button class="secondary" id="edit-knowledge">修改知识卡</button><button id="read-knowledge">${paper.coverage.completed?'更新知识卡':'阅读并生成知识卡'}</button></div></div>
   ${workspaceHelp('先了解文章的研究问题、模型来源和数据用途。详细公式与均衡求解在“过程复现”中查看。')}
   <dl class="metadata-grid"><div><dt>作者</dt><dd>${esc(paper.authors.join('、')||'待确认')}</dd></div><div><dt>年份</dt><dd>${esc(paper.year||'待确认')}</dd></div>
   <div><dt>期刊</dt><dd>${esc(profile.journal||'待确认')}</dd></div><div><dt>DOI</dt><dd>${esc(paper.doi||'待确认')}</dd></div></dl>
   ${Object.entries(content).map(([key,label])=>`<div class="card-field"><h3>${label}</h3>${richText(paper.card[key]?.text||profile[key]||'尚待整理，可先生成或更新知识卡。')}${refHtml(paper.card[key]?.evidence)}</div>`).join('')}
   <details><summary>原始论文与逐页阅读记录</summary><iframe title="原始论文 PDF" src="/api/assets/${paper.original_asset}/file"></iframe></details><div id="knowledge-job"></div></section>`;
  $('#edit-knowledge').onclick=()=>editDialog('paper',paper);
  $('#read-knowledge').onclick=async event=>{
   event.target.disabled=true;
   try { const job=await api('/papers/'+paper.id+'/analyze',{method:'POST',body:{resume:true,complete:false}}); watchJob(job.id,'#knowledge-job',()=>refreshPaper()); }
   catch(error){notify(error.message);event.target.disabled=false;}
  };
 } else if (tab === 'process') {
  box.innerHTML = workspaceHelp('从基础假设和函数逐步推到论文公式，解释符号、上下标与关键步骤，再检查均衡条件、参数数据和实际求解。基础章节属于后续模型的来源时，应一并纳入范围。') +
   `<div class="process-outline"><span>假说与基础函数</span><span>公式与符号</span><span>均衡条件</span><span>参数与数据</span><span>基准与反事实求解</span></div>
   <div id="process-derivation"></div><section class="process-runtime"><h2>参数、数据与均衡求解任务</h2><div id="reproduction-panel"></div></section>
   <div id="ai-budget" class="card-field"></div><div class="actions"><button id="start-process">继续过程复现</button><span class="muted">启动后会调用 Codex，并在运行阶段使用本机 Python 或 MATLAB。</span></div><div id="process-job"></div>`;
  $('#reproduction-panel').innerHTML=reproductionHtml(paper); wireReproduction(paper);
   $('#reproduction-panel').querySelectorAll('details').forEach(detail=>{const section=document.createElement('section');section.className='process-runtime-section';for(const child of [...detail.childNodes]){if(child.nodeName==='SUMMARY'){const heading=document.createElement('h4');heading.innerHTML=child.innerHTML;section.appendChild(heading)}else section.appendChild(child)}detail.replaceWith(section)});
  await renderDerivation(paper,$('#process-derivation'));
  renderBudget(paper);
  $('#start-process').onclick=async event=>{
   event.target.disabled=true;
   if(!await budgetAllows(paper.id)){event.target.disabled=false;return}
   try { const job=await api('/papers/'+paper.id+'/process/run',{method:'POST',body:{}});watchJob(job.id,'#process-job',()=>refreshPaper()); }
   catch(error){notify(error.message);event.target.disabled=false;}
  };
 } else if (tab === 'results') {
  await renderResults(paper,box);
 } else if (tab === 'evaluation') {
  await renderEvaluation(paper,box);
 }
};

async function renderBudget(paper) {
 const box=$('#ai-budget');if(!box)return;
 box.innerHTML='<p class="muted">正在估算用量…</p>';
 let b;try{b=await api('/papers/'+paper.id+'/ai-budget')}catch(error){if($('#ai-budget')===box)box.innerHTML=`<p class="muted">${esc(error.message)}</p>`;return}
 if($('#ai-budget')!==box)return;
 box.innerHTML=`<p><b>预计用量</b> ${esc(budgetText(b))}</p>${b.drafts_available?'<div class="actions"><button class="secondary" id="import-drafts">导入已有的逐式讲解草稿（${b.drafts_available} 步）</button><span class="muted">只作为待审核草稿，不调用模型；导入后仍由审核模型逐项核对。</span></div>':''}`;
 if($('#import-drafts'))$('#import-drafts').onclick=async event=>{event.target.disabled=true;try{const r=await api('/papers/'+paper.id+'/process-analysis/import-drafts',{method:'POST',body:{}});notify('已导入 '+r.steps+' 步草稿，等待审核');refreshPaper()}catch(error){notify(error.message);event.target.disabled=false}};
}

async function openSupportingTab(name) {
 const box=$('#paper-content');
 if (!box || !current) return;
 const primary=tab;
 if (name==='assets') { renderWorkspaceAssets(current,box); return; }
 // The legacy editors target #paper-content, so show them as a clearly named support view.
 tab=name;
 await originalPaperTab();
 tab=primary;
 box.insertAdjacentHTML('afterbegin','<button class="secondary" id="back-primary">← 返回'+esc(workspaceTabs[primary])+'</button>');
 $('#back-primary').onclick=()=>renderPaperTab();
 if (name==='assets') {
  $('#asset-role').value='data';
  $('#asset-file').onchange=()=>{
   const files=[...$('#asset-file').files];
   if (files.length && files.every(f=>/\.(mat|csv|json|npz|dta|xlsx)$/i.test(f.name))) $('#asset-role').value='data';
  };
 }
}

function renderWorkspaceAssets(paper,box) {
 const roles={original:'论文原文',appendix:'附录 PDF',data:'输入数据',code:'实现代码',reference:'参考结果',derivation:'推导材料',other:'其他资料'};
 box.innerHTML=`<button class="secondary" id="back-primary">← 返回${esc(workspaceTabs[tab])}</button>
  <section class="panel"><h2>原文与附件</h2><p>这里保存你上传的文件，以及复现任务下载或生成的资料。上传只保存文件，后续在复现板块启动处理。</p>
  <table><tr><th>文件</th><th>用途</th><th>核对文件</th></tr>${paper.assets.map(a=>`<tr><td><a href="/api/assets/${a.id}/file" target="_blank" rel="noopener">${esc(a.name)}</a></td><td>${esc(roles[a.role]||a.role)}</td><td><details><summary>文件指纹</summary><small>用于识别文件是否重复或发生变化。</small><pre>${esc(a.sha256)}</pre></details></td></tr>`).join('')}</table>
  <label for="workspace-files">添加文件</label><input id="workspace-files" type="file" multiple>
  <label for="workspace-role">文件用途</label><select id="workspace-role">${Object.entries(roles).filter(([k])=>k!=='original').map(([key,label])=>`<option value="${key}" ${key==='data'?'selected':''}>${label}</option>`).join('')}</select>
  <p class="muted">MAT、CSV 等文件选择“输入数据”，论文补充说明的 PDF 选择“附录 PDF”。</p><button id="workspace-upload">保存附件</button><p id="workspace-upload-status" role="status"></p></section>`;
 $('#back-primary').onclick=()=>renderPaperTab();
 $('#workspace-files').onchange=()=>{
  const files=[...$('#workspace-files').files];
  if(files.length&&files.every(f=>f.name.toLowerCase().endsWith('.pdf')))$('#workspace-role').value='appendix';
  else $('#workspace-role').value='data';
 };
 $('#workspace-upload').onclick=async event=>{
  const files=[...$('#workspace-files').files];
  if(!files.length)return notify('请选择文件');
  const form=new FormData();files.forEach(file=>form.append('files',file));form.append('role',$('#workspace-role').value);
  event.target.disabled=true;
  try {
   await api('/papers/'+paper.id+'/assets',{method:'POST',body:form});
   const fresh=await api('/records/paper/'+paper.id);current={...fresh,workspaceProfile:current.workspaceProfile};
   renderWorkspaceAssets(current,box);notify('附件已保存，可返回复现板块继续任务');
  }catch(error){$('#workspace-upload-status').textContent=error.message;event.target.disabled=false;}
 };
}

async function refreshActivity(id,epoch) {
 if (epoch!==routeEpoch || current?.id!==id || !$('#activity-summary')) return;
 if (activityRequest) { activityTimer=setTimeout(()=>refreshActivity(id,epoch),2500);return; }
 activityRequest=true;
 try {
  const result=await api('/papers/'+id+'/activity');
  if (epoch!==routeEpoch || current?.id!==id) return;
  const active=result.jobs.filter(j=>['queued','running'].includes(j.status));
  const latest=result.jobs[0];
  const stage=active.length?active[0].stage:latest?.status==='failed'?friendlyProblem(latest.error):'选择下面的板块，查看资料或继续复现。';
  const wasOpen = $('#activity-summary>details')?.open;
  $('#activity-summary').classList.toggle('needs-attention',!active.length&&latest?.status==='failed');
  $('#activity-summary').innerHTML=`<div class="row between"><h2>${active.length?'正在处理':latest?.status==='failed'?'有任务需要处理':'论文工作区'}</h2>${active.length?'<button id="stop-paper" class="secondary">停止当前任务</button>':''}</div>
   <p>${esc(stage)}</p>${active.length>1?`<p class="muted">另有 ${active.length-1} 项任务正在执行或排队。</p>`:''}
   <details ${wasOpen?'open':''}><summary>查看任务与实时回复</summary><p class="muted">每 3 秒更新状态和 Codex 返回的回复文字，已完成的回复也会保存。</p>
   ${result.live_reply?.text?`<div class="message assistant"><b>当前回复</b><pre>${esc(result.live_reply.text)}</pre></div>`:''}
   ${result.jobs.slice(0,6).map(j=>`<div class="activity-line">${badge(j.status)} ${esc(j.stage)}${j.error?`<p>${esc(friendlyProblem(j.error))}</p><details><summary>技术详情</summary><pre>${esc(j.error)}</pre></details>`:''}</div>`).join('')}
   ${result.messages.slice(-4).map(m=>`<details><summary>${esc(m.kind)} · ${esc(new Date(m.created).toLocaleString())}</summary><pre>${esc(m.text)}</pre></details>`).join('')}</details>`;
  if ($('#stop-paper')) $('#stop-paper').onclick=async()=>{await api('/papers/'+id+'/stop',{method:'POST',body:{}});await refreshPaper();};
 } catch(error) {
  if ($('#activity-summary')) $('#activity-summary').textContent='任务状态暂时无法读取：'+error.message;
 } finally { activityRequest=false; }
 if (epoch===routeEpoch && current?.id===id) activityTimer=setTimeout(()=>refreshActivity(id,epoch),3000);
}

function renderWorkspaceGuide() {
 $('#app').innerHTML=title('ECONLAB','使用说明','从一篇论文开始，按自己的目标选择任务。')+`
  <section class="panel"><h2>第一次使用</h2><ol><li>在文献库导入 PDF。贸易与量化空间标签可以同时选择。</li>
  <li>打开论文的“文献知识卡”，了解研究问题、模型来源和数据用途。</li>
  <li>需要逐式理解原文时，进入“过程复现”；需要给定结论和数据后自主建模时，进入“结果复现”。</li>
  <li>在“复现评分”查看分数、依据和返修意见。审核 Agent 评分后，系统对可修复的问题迭代，再由研究员终审。</li></ol></section>
  <section class="panel"><h2>四个板块</h2><p><b>文献知识卡</b>保存作者、年份、期刊、研究问题、模型来源、数据来源与用途、结论和局限。</p>
  <p><b>过程复现</b>先识别全文的独立模型、扩展版本与政策实验。每个模型先给通俗介绍与模型说明表，再列假设、符号、逐行计算、经济解释、均衡与求解。左侧目录按模型和公式定位，正文全部展开。点击“识别模型、补全计算并审核”可升级已有推导；原文公式和历史版本保留。</p>
  <p><b>结果复现</b>接收研究问题、结论和获准数据，自主建立假说与模型。目标论文的全文推导和作者代码留在审核侧。</p>
  <p><b>复现评分</b>分别报告过程分和结果分。试行门槛均为80分，关键推导、均衡条件与实际重算也须有效。</p></section>
  <section class="panel" id="scoring-standards"><h2>复现评分标准</h2><p>过程导向和结果导向分别评分、分别验收。正在读取当前生效细则…</p><div id="scoring-standards-content"></div></section>
  <section class="panel" id="repair-policy"><h2>自动返修轮数</h2><div id="repair-policy-content">正在读取设置…</div></section>
  <section class="panel"><h2>Agent 怎样协作</h2><p>总控收集资料和分派任务。过程复现 Agent 负责推导与实现；结果复现 Agent 在独立会话中建模。
  审核Agent1在独立会话中逐项复算，核对中间计算、符号、成立条件及经济解释，最终公式正确但缺少必要过程也须返修。它读取完整材料，不截短计算。审核Agent2结合实际运行检查结果能否支持原文结论及其经济学合理性。模型或计算改变后，旧审核失效；达到返修轮数上限仍有缺口时保留待核对状态。</p>
  <p>自动返修达到现有轮数上限、缺少材料或需要改变研究目标时，会保留记录并等待研究者决定。</p></section>
  <section class="panel"><h2>查看进度与处理问题</h2><p>论文顶部显示当前任务。展开“查看任务与实时回复”可查看状态、正在返回的文字和完成的回复。不要通过反复新建任务解决同一个报错。</p>
  <p>MAT、CSV 文件属于输入数据，PDF 才能作为附录。符号未登记、章节名未对应属于结构检查，需要修正后再检查推导。</p>
  <p>AI 操作会消耗 Codex 账户额度；实际数值来自本机代码运行。模型假设、来源不明的数据和未决审核意见须在终审时核对。</p></section>`;
 loadWorkspaceScoringStandards();
}

async function renderResearchProjects(id) {
 const epoch=routeEpoch;
 if(id){
  const project=await api('/research-projects/'+id);
  if(epoch!==routeEpoch)return;
  const labels={name:'项目名称',question:'研究问题',assumptions:'准备修改的假设',equations:'受影响的方程与推导',parameters:'参数调整与取值依据',policy:'政策情景',data_needs:'所需数据与搜集计划',notes:'其他说明'};
  const base=project.baseline;
  $('#app').innerHTML='<a href="#projects">← 研究项目</a>'+title('RESEARCH',esc(project.document.name),'项目规划 · 尚未执行求解与审核')+
   `<section class="panel"><h2>已固定的基础模型</h2><p><a href="#paper/${base.paper.id}/process">${esc(base.paper.title)}</a> · ${esc(base.paper.year)} · 推导第 ${base.derivation.revision} 版</p>
   <p>基础模型按创建项目时的版本保存，修改项目计划会生成新版本。</p><details><summary>查看基础版本与复现质量</summary><pre>${esc(JSON.stringify({source:base.model_key,gate:base.derivation.gate,scorecard:base.scorecard,captured_at:base.captured_at},null,2))}</pre></details></section>
   <section class="panel"><h2>研究修改计划</h2><p class="notice">当前可保存研究计划和基础版本。数据自动检索、项目专属求解及审核尚待接入。</p>
   ${Object.entries(labels).map(([key,label])=>`<label for="project-${key}">${label}</label>${key==='name'?`<input id="project-${key}" value="${esc(project.document[key])}">`:`<textarea id="project-${key}">${esc(project.document[key])}</textarea>`}`).join('')}
   <div class="actions"><button id="save-project">保存计划</button><a class="button secondary" href="/api/research-projects/${id}/export" download>下载项目记录</a></div><p id="project-status" role="status"></p>
   <small>已保存第 ${project.revision} 版 · ${esc(new Date(project.updated).toLocaleString())}</small></section>`;
  $('#save-project').onclick=async event=>{
   event.target.disabled=true;
   try{await api('/research-projects/'+id,{method:'PUT',body:{revision:project.revision,document:Object.fromEntries(Object.keys(labels).map(key=>[key,$('#project-'+key).value]))}});await renderResearchProjects(id);notify('项目计划已保存');}
   catch(error){$('#project-status').textContent=error.message;event.target.disabled=false;}
  };
  return;
 }
 const [projects,candidates]=await Promise.all([api('/research-projects'),api('/research-projects/candidates')]);
 if(epoch!==routeEpoch)return;
 $('#app').innerHTML=title('RESEARCH','研究项目','提出问题，选择基础论文与模型版本，保存自己的修改计划。')+
  `<section class="panel"><h2>已有项目</h2><div class="list">${projects.map(p=>`<a class="item" href="#projects/${p.id}"><h3>${esc(p.document.name)}</h3><p>${esc(p.document.question)}</p><small>规划中 · 第 ${p.revision} 版 · 基础论文：${esc(p.baseline.paper.title)}</small></a>`).join('')||'<p class="muted">尚未创建研究项目。</p>'}</div></section>
   <section class="panel"><h2>从基础论文创建项目</h2><label for="new-project-question">你的研究问题</label><textarea id="new-project-question" placeholder="例如：通勤成本下降会如何影响城市内部人口分布？"></textarea>
   <div class="form-grid"><div><label for="project-category">文献分类</label><select id="project-category"><option value="all">全部</option><option value="trade">贸易文献</option><option value="spatial">量化空间文献</option><option value="both">两者交叉</option></select></div>
   <div><label for="project-search">研究特征或标题</label><input id="project-search" placeholder="例如：劳动力流动、住房、贸易成本"></div></div>
   <div id="project-candidates" class="list"></div><p id="new-project-status" role="status"></p></section>`;
 function draw(){
  const category=$('#project-category').value,query=$('#project-search').value.toLowerCase();
  const list=candidates.filter(c=>{
   const tags=c.profile.categories;
   return(category==='all'||(category==='both'?tags.includes('trade')&&tags.includes('spatial'):tags.includes(category)))&&JSON.stringify([c.paper,c.profile.features]).toLowerCase().includes(query);
  });
  $('#project-candidates').innerHTML=list.map((c,index)=>{
   const score=c.scorecard;
   const display=s=>s?.final_total!=null?s.final_total.toFixed(1)+'分':'尚无评分';
   return `<article class="item"><h3>${esc(c.paper.title)}</h3><p class="muted">${esc(c.paper.authors.join('、'))} · ${esc(c.paper.year)} · ${c.profile.categories.map(t=>esc(categoryNames[t])).join('、')||'待分类'}</p>
    <p>过程 ${display(score.process)} · 结果 ${display(score.result)}</p><div class="actions"><a class="button secondary" href="#paper/${c.paper.id}/evaluation">查看复现质量</a>
    ${c.models.length?`<select id="candidate-model-${index}" aria-label="${esc(c.paper.title)}的基础模型版本">${c.models.map(m=>`<option value="${esc(m.key)}">${esc(m.title)} · ${m.checked?'结构核验通过':'有待核对项'}</option>`).join('')}</select><button data-create-project="${index}">使用此版本创建项目</button>`:'<span class="muted">尚无模型推导版本，请先在论文页开始复现。</span>'}</div></article>`;
  }).join('')||'<p class="empty">没有符合条件的论文。</p>';
  document.querySelectorAll('[data-create-project]').forEach(button=>button.onclick=async()=>{
   const index=Number(button.dataset.createProject),source=list[index],question=$('#new-project-question').value.trim();
   if(!question)return notify('请先填写研究问题');
   button.disabled=true;
   const model=source.models.find(m=>m.key===$('#candidate-model-'+index).value);
   try{const project=await api('/research-projects',{method:'POST',body:{paper_id:source.paper.id,model_key:model.key,model_revision:model.revision,question}});location.hash='#projects/'+project.id;}
   catch(error){$('#new-project-status').textContent=error.message;button.disabled=false;}
  });
 }
 $('#project-category').onchange=draw;$('#project-search').oninput=draw;draw();
}

document.querySelector('header nav').innerHTML='<a href="#papers">文献库</a><a href="#projects">研究项目</a><a href="#methods">方法库</a><a href="#tools">工具库</a><a href="#solve">问题求解</a><a href="#help">使用说明</a>';
document.querySelector('footer').innerHTML='ECONLAB <span>论文资料与运行记录保存在本机</span>';
document.title='EconLab · 经济学复现工作台';
route();

function scoringTrackHtml(rubric,description) {
 return `<article class="scoring-track" data-scoring-track="${esc(rubric.kind)}"><h3>${esc(rubric.title)}</h3><p>${description}</p><p class="muted">${esc(rubric.id)} · 版本 ${Number(rubric.version)} · 基础维度总分 ${rubric.dimensions.reduce((n,d)=>n+d.points,0)} 分 · 试行通过线 ${Number(rubric.threshold)} 分</p>
 <table class="model-description"><thead><tr><th>评分维度</th><th>分值</th></tr></thead><tbody>${rubric.dimensions.map(d=>`<tr><td>${esc(d.title)}</td><td>${Number(d.points)}</td></tr>`).join('')}</tbody></table>
 <details class="scoring-checkpoints"><summary>查看逐项评分细则</summary>${rubric.dimensions.map(d=>`<h4>${esc(d.title)} · ${Number(d.points)}分</h4>${d.checkpoints.map(c=>`<div class="scoring-checkpoint"><p><b>${esc(c.id)} ${esc(c.title)} · ${Number(c.points)}分</b></p><p>${esc(c.criteria)}</p><dl><dt>满分</dt><dd>${esc(c.full)}</dd><dt>一半分值</dt><dd>${esc(c.half)}</dd><dt>零分</dt><dd>${esc(c.zero)}</dd></dl></div>`).join('')}`).join('')}</details></article>`;
}
async function loadWorkspaceScoringStandards() {
 const epoch=routeEpoch;
 try {
  const value=await api('/scoring-standards');
  if(epoch!==routeEpoch||!$('#scoring-standards-content'))return;
  $('#scoring-standards>p').textContent='两条复现路径各有一套100分细则，不把两个分数合并。以下分值直接读取系统正在执行的标准。';
  $('#scoring-standards-content').innerHTML=`<div class="scoring-track-grid">${scoringTrackHtml(value.process,'按原文复现假设、主体行为、逐式推导、均衡和政策实验。必要的求导、积分、代入和消元属于实质要求，最终公式正确但缺少过程也应返修。')}${scoringTrackHtml(value.result,'给定研究问题、结论和获准数据后自主建模。允许采用不同假设或模型，重点检查问题与冲击是否可比、自身模型和求解是否有效、结论是否有真实证据。')}</div>
   <p>每个检查点按满分、一半分值、零分或待核实评定。待核实暂计0分，保留待补证据的标记；只有“已经验证”的声明不能当作证据。</p>
   <p>达到各自通过线后，仍需通过相应的推导、实际运行和均衡验收，关键阻断问题必须处理。多研究问题的权重与适用项以论文页确认的“评价依据”为准；最终由研究员终审。</p>`;
  const policy=value.repair_policy;
  $('#repair-policy-content').innerHTML=`<p>建议默认最多<b>2轮</b>自动返修，必要时人工调整到3轮。${esc(policy.definition)}</p><p>连续两轮未减少同一批未解决问题时提前停止；材料不足而无法判断的意见保留待核实，不靠反复改写假设补齐。</p>
   <label for="max-review-repairs">审核后的自动返修上限</label><select id="max-review-repairs">${Array.from({length:policy.maximum+1},(_,n)=>`<option value="${n}" ${n===policy.max_review_repairs?'selected':''}>${n}轮${n===2?'（推荐）':n===0?'（只审核，不自动返修）':''}</option>`).join('')}</select>
   <button id="save-repair-policy">保存返修设置</button><p id="repair-policy-status" role="status"></p>
   <p class="muted">此设置用于过程计算审核、过程评分和结果评分的自动返修。算法内部的局部纠错及求解器重试另有限制。保存设置不会自动启动任务。</p>`;
  $('#save-repair-policy').onclick=async event=>{event.target.disabled=true;try{const result=await api('/repair-policy',{method:'PUT',body:{max_review_repairs:Number($('#max-review-repairs').value)}});$('#repair-policy-status').textContent='已保存：自动返修最多'+result.max_review_repairs+'轮。'}catch(error){$('#repair-policy-status').textContent=error.message}finally{event.target.disabled=false}};
 } catch(error) {
  if(epoch===routeEpoch&&$('#scoring-standards-content'))$('#scoring-standards-content').textContent='评分标准暂时无法读取：'+error.message;
 }
}
