'use strict';
const legacyView=view, legacyRender=render;
const livePR=new Map(), issueData=new Map();
let prSync='', issueSync='', flowId='daily';
let theme='light';
try{theme=localStorage.getItem('tm-theme')||'light';}catch{}
document.documentElement.dataset.theme=theme;
links.splice(5,0,['completed','✓','Completed tasks']);
const isAccepted=x=>status(x)==='accepted';
const confirmed=(x,id)=>x.gates?.[id]?.state==='confirmed';
const blocked=x=>Boolean(x.blockers?.length||x.state==='blocked'||(x.approval_state==='approved'&&readiness(x).length));
const started=x=>Object.values(x.gates??{}).some(g=>g.state==='confirmed');
const approved=()=>t.scope_state==='approved'&&t.inventory_complete===true;
const mandatory=xs=>xs.filter(x=>x.scope==='mandatory'&&x.approval_state==='approved');
const gatePercent=(xs,ids)=>{
 const applicable=xs.flatMap(x=>(t.scoring[x.gate_profile]??[]).filter(g=>ids.includes(g.id)).map(g=>confirmed(x,g.id)));
 return applicable.length?Math.round(1000*applicable.filter(Boolean).length/applicable.length)/10:null;
};
const current=()=>live()?idx.get(t.current_task_id)??t.tasks.find(x=>x.approval_state==='approved'&&x.state==='in_progress'&&!x.hold&&!isAccepted(x)):null;
const held=x=>Boolean(x.hold);
const requirementId=x=>x.requirement_id??'';
const stateOf=x=>isAccepted(x)?'accepted':held(x)?'held':blocked(x)?'blocked':x.state==='in_progress'?'in progress':started(x)?'evidence recorded':'pending';
const dash=x=>x==null?'Unavailable':esc(x);
const scoreCell=x=>'<span class="value">'+pct(score(x))+'</span>'+bar(score(x),x.id+' gate credit');
const txt=(s)=>esc(s??'Unavailable');
const list=(items)=>items?.length?'<ul>'+items.map(i=>'<li>'+esc(typeof i==='string'?i:i.title??i.description??i.id??'Unnamed record')+'</li>').join('')+'</ul>':'<p class="muted">None recorded.</p>';
const select=(id,label,items,selected)=>'<select id="'+id+'" aria-label="'+esc(label)+'">'+items.map(([v,n])=>'<option value="'+esc(v)+'" '+(selected===v?'selected':'')+'>'+esc(n)+'</option>').join('')+'</select>';
const allPR=(xs=t.tasks)=>[...new Set(xs.flatMap(x=>x.prs??[]))];
const scopeText=()=>approved()?'Approved scope':'Scope approval pending';
const evidenceLink=s=>esc(s??'Unavailable').replace(/https:\/\/github\.com\/nareshgudiganti\/swingtrademl\/(?:pull|issues|actions\/runs)\/\d+/g,u=>a(u,u));
const sourceBranch=()=>version.sourceRef??version.ref??(version.sha?'Pinned commit':'Proposal branch');
const acceptedRelease=r=>Boolean(r.state==='accepted');
const completionDate=x=>x.completed_at??x.accepted_at??x.gates?.accept?.verified_at;
const deadline=()=>new Date().toLocaleString();
function expanded(title,body,cls=''){return '<details class="card expand '+cls+'"><summary>'+title+'</summary><div class="expanded-body">'+body+'</div></details>';}
function ring(label,n,note){
 return '<section class="card ring-card"><h2>'+esc(label)+'</h2><div class="ring '+(n===100?'ring-full':'')+'" style="--amount:'+(n??0)+'%" role="'+(n==null?'img':'progressbar')+'" aria-label="'+esc(n==null?label+' unmeasured':label)+'" '+(n==null?'':'aria-valuemin="0" aria-valuemax="100" aria-valuenow="'+n+'"')+'><span>'+ (n==null?'—':pct(n))+'</span></div><small class="muted">'+esc(note)+'</small></section>';
}
function prStats(xs=t.tasks){
 const nums=allPR(xs), values=nums.map(n=>livePR.get(n)).filter(Boolean), failures=values.map(v=>v.ci).filter(Number.isFinite);
 return {nums,values,open:values.filter(v=>v.state==='open').length,merged:values.filter(v=>v.merged).length,held:allPR(xs.filter(held)).length,ci:failures.length?failures.reduce((a,b)=>a+b,0):null,conflicts:values.filter(v=>v.mergeable===false&&v.state==='open').length,review:values.filter(v=>v.state==='open'&&v.review==='required').length};
}
function metricTile(label,value,caption,href){
 return '<section class="card mini"><span>'+esc(label)+'</span><strong>'+dash(value)+'</strong><small class="muted">'+esc(caption)+'</small>'+(href?'<a href="'+href+'">View records</a>':'')+'</section>';
}
function overview(){
 const xs=t.tasks, m=mandatory(xs), st=prStats(), c=current(), active=t.releases.find(r=>r.state==='acceptance_pending'||r.state==='in_progress');
 const rings=[['Overall version',approved()?credit(m):null,approved()?m.length+' mandatory tasks':scopeText()],...[
 ['Implementation',['artifact']],['Integration',['merge']],['Testing',['tests','test']],['Deployment',['deploy']],['Final acceptance',['accept']]
 ].map(([name,ids])=>[name,gatePercent(xs,ids),'Confirmed applicable gates · tracked scope'])];
 const counts=[
 ['Total requirements',Array.isArray(t.requirements)?t.requirements.length:null,'Repository requirement inventory'],
 ['Total tasks',xs.length,'Selected version','#tasks'],
 ['Completed tasks',xs.filter(isAccepted).length,'Fully accepted','#completed'],
 ['In-progress tasks',xs.filter(x=>x.state==='in_progress'&&!held(x)).length,'Explicitly recorded','#tasks'],
 ['Pending tasks',xs.filter(x=>!started(x)&&!held(x)&&!blocked(x)&&x.state!=='in_progress').length,'Awaiting confirmed work','#tasks'],
 ['Blocked tasks',xs.filter(blocked).length,'Explicit blockers or approved dependency gaps','#continue'],
 ['Open PRs',st.values.length?st.open:null,st.values.length+'/'+st.nums.length+' tracked PRs checked','#prs'],
 ['Merged PRs',st.values.length?st.merged:null,st.values.length+'/'+st.nums.length+' tracked PRs checked','#prs'],
 ['Held PRs',st.held,'Tracker hold markers','#prs'],
 ['Failed CI checks',st.ci,'Checked PR heads only','#prs']
 ];
 return '<section class="card status-board"><div><small>ACTIVE VERSION</small><h2>'+esc(version.title)+'</h2>'+pill(t.scope_state)+'</div><div><small>CURRENT RELEASE</small><h3>'+txt(active?.id?active.id+' · '+active.title:null)+'</h3><p class="sub">'+esc(active?human(active.state):'No active release recorded')+'</p></div><div><small>DEVELOPMENT PRIORITY</small><p>'+esc(c?.title??t.next_action?.task??'Unavailable')+'</p></div></section><div class="ring-grid">'+rings.map(x=>ring(...x)).join('')+'</div><div class="mini-grid">'+counts.map(x=>metricTile(...x)).join('')+'</div><div class="grid two">'+card('Continue development',continueCards(true))+card('Evidence status','<p>'+esc(t.baseline?.pr_metadata??'See repository tracker.')+'</p><p class="sub">Source · '+esc(sourceBranch())+'</p><p class="sub">Tracker evidence date · '+txt(t.as_of_date)+'</p><p class="sub">Last successful refresh · '+(checkedAt?esc(new Date(checkedAt).toLocaleString()):'Unavailable')+'</p><a href="#versions">Open release tracker</a>')+'</div>';
}
function inventory(xs){return tbl(['Task','Status','Gate credit','Dependencies','PRs'],xs.map(x=>[taskBtn(x,x.id+' · '+x.title),pill(stateOf(x)),scoreCell(x),esc((x.depends_on??[]).join(', ')||'—'),(x.prs??[]).map(pr).join(' ')]));}
function acceptance(gs){return gs.length?'<ul class="checks">'+gs.map(g=>'<li><span aria-hidden="true">'+(g.state==='confirmed'?'✓':'○')+'</span><div><strong>'+txt(g.id+' · '+g.title)+'</strong> '+pill(g.state)+'<p>'+evidenceLink(g.evidence??g.evidence_needed)+'</p></div></li>').join('')+'</ul>':'<p class="muted">Release acceptance checklist unavailable.</p>';}
function releases(){
 return '<div class="sequence">'+t.releases.map(r=>{
 const xs=t.tasks.filter(x=>x.release===r.id), done=xs.filter(isAccepted).length, m=mandatory(xs), n=acceptedRelease(r)?100:approved()?credit(m):null, gs=t.release_gates.filter(g=>g.release===r.id);
 const label='<span class="step">'+(acceptedRelease(r)?'✓':esc(r.id))+'</span><span><strong>'+esc(r.title)+'</strong><small>'+done+' / '+xs.length+' accepted tasks · '+esc(human(r.state))+'</small></span><span class="value">'+pct(n)+'</span>';
 const summary=[['Active',xs.filter(x=>x.state==='in_progress'&&!held(x)).length],['Pending',xs.filter(x=>!started(x)&&!held(x)&&!blocked(x)&&x.state!=='in_progress').length],['Held',xs.filter(held).length],['Blocked',xs.filter(blocked).length]].map(([k,v])=>pill(k+' '+v)).join(' ');
 return expanded(label,(n==null?'<p class="sub">Overall release percentage requires approved scope. Documented task gate credit '+pct(credit(xs))+'.</p>':bar(n,r.id+' progress'))+'<div class="actions">'+summary+'</div><p><strong>Dependencies</strong> '+esc((r.depends_on??[]).join(', ')||'None listed')+' · '+esc(human(r.dependency_state))+'</p><p>'+txt(r.exit)+'</p><p>'+txt(r.note)+'</p><h3>Blockers</h3>'+list(xs.filter(blocked).map(x=>x.id+' · '+x.title))+'<h3>Acceptance and deployment verification</h3>'+acceptance(gs)+'<h3>Task inventory</h3>'+inventory(xs),acceptedRelease(r)?'release accepted':'release');
 }).join('')+'</div>';
}
const anchorsFor=(prefix)=>new Map(version.architecture.split('\n').filter(l=>l.startsWith('| '+prefix)).map(l=>{const cs=l.split('|').slice(1,-1).map(v=>v.trim());return [cs[0].split(' ')[0],cs.slice(1)];}));
const sourceRefs=s=>esc(s??'Unavailable');
function architecture(){
 const anchors=anchorsFor('L');
 const sections=[...t.layers].sort((a,b)=>b.id.localeCompare(a.id,undefined,{numeric:true})).filter(l=>l.id!=='LX').concat(t.layers.filter(l=>l.id==='LX'));
 return '<p class="muted">Select a layer to inspect source anchors, integration evidence and tracked work. Percentages express documented gate credit for mapped tasks.</p><div class="stack">'+sections.map((l,i)=>{
 const xs=t.tasks.filter(x=>x.layers?.includes(l.id)), n=credit(xs), record=anchors.get(l.id)??[], modules=t.modules?.filter(m=>m.layer===l.id)??[];
 const registry=l.id==='L4'?version.architecture.split('## Brain registry')[1]?.split('## Flows')[0]:l.id==='L6'?version.architecture.split('## Application registry')[1]?.split('## Brain registry')[0]:null;
 const title='<span class="layer-id">'+esc(l.id)+'</span><span><strong>'+esc(l.name)+'</strong><small>'+esc(record[0]??'')+'</small></span><span>'+pct(n)+'</span>';
 return expanded(title,(n==null?'':bar(n,l.name+' recorded gate credit'))+'<p><strong>Source anchors</strong> '+sourceRefs(record.slice(1).join(' · '))+' · '+a(source('ARCHITECTURE-FLOWS.md'),'Architecture evidence')+'</p><p><strong>Integration</strong> '+pct(gatePercent(xs,['merge']))+' of applicable merge gates confirmed</p><p><strong>Accepted mapped tasks</strong> '+xs.filter(isAccepted).length+' / '+xs.length+'</p><h3>Modules and components</h3>'+(modules.length?list(modules):registry?'<pre>'+esc(registry.trim())+'</pre>':'<p class="muted">See source anchors for recorded components.</p>')+(l.id==='LX'?'<p>Security · Scheduler · Monitoring · Deployment · Testing · Recovery</p>':'')+inventory(xs),'layer layer-'+esc(l.id)+' layer-tone-'+(i%7));
 }).join('')+'</div>';
}
const flowDefs={
 daily:['Daily research intelligence',[['Market data','F01'],['Permanent stock identity','F05'],['Data quality and processing','F01'],['Daily scanning','F01'],['Feature engineering','F02'],['ML research scores','F02'],['Central Intelligence Brain','F03'],['Stored historical evidence','F03'],['Application services','F04'],['API and presentation','F04'],['Isolated paper research','F06'],['Research evaluation and diagnostics','F06']]],
 auth:['Authentication and access',[['Capability and entitlement registry','F07'],['API and role checks','F07'],['Authorized screens and data','F07']]],
 identity:['Stock identity',[['Symbol and alias inputs','F05'],['Permanent identity resolution','F05'],['Identity and score records','F05']]],
 model:['Model lifecycle',[['Feature engineering','F02'],['Training and evaluation','F02'],['Model registry','F02'],['Prediction and research scores','F02']]],
 scheduler:['Scheduler',[['Scheduled jobs','F08'],['Ingest and scan','F01'],['Job health evidence','F08']]],
 notifications:['Notifications',[['Job or feed state','F08'],['Alert or quiet-feed status','F08']]],
 deployment:['Deployment',[['Release candidate evidence','F09'],['Owner approval and deployment','F09'],['Running commit verification','F09']]],
 recovery:['Recovery',[['Retained rollback artifact','F09'],['Backup and recovery check','F09'],['Owner-sanitized evidence','F09']]],
 admin:['Admin configuration',[['Capability registry','F10'],['Admin views and controls','F10'],['Verified configuration state','F10']]]};
const nodeStatus=(xs,name)=>name.includes('Brain')?'brain':xs.length&&xs.every(isAccepted)?'accepted':xs.some(blocked)?'blocked':xs.some(x=>x.state==='in_progress')?'active':'unknown';
function flowPage(){
 const [title,nodes]=flowDefs[flowId], anchors=anchorsFor('F');
 const graph=nodes.map(([label,id],i)=>{
 const xs=t.tasks.filter(x=>x.flows?.includes(id)), n=credit(xs);
 return '<button class="flow-node '+nodeStatus(xs,label)+'" data-node="'+i+'" aria-controls="node-detail"><small>'+esc(id)+'</small><strong>'+esc(label)+'</strong><span>'+pct(n)+'</span></button>';
 });
 const path=flowId==='daily'?'<div class="flow-chain">'+graph.slice(0,8).join('<span class="edge" aria-hidden="true">→</span>')+'</div><div class="branches"><section><h3>Application path from stored evidence</h3><div class="flow-chain">'+graph.slice(8,10).join('<span class="edge" aria-hidden="true">→</span>')+'</div></section><section><h3>Isolated research path from stored evidence</h3><div class="flow-chain">'+graph.slice(10).join('<span class="edge" aria-hidden="true">→</span>')+'</div></section></div>':'<div class="flow-chain">'+graph.join('<span class="edge" aria-hidden="true">→</span>')+'</div>';
 return card(title,'<div class="filters">'+select('flow-choice','Application flow',Object.entries(flowDefs).map(([id,[n]])=>[id,n]),flowId)+'</div><p class="sub">Conceptual connections mapped to the repository architecture baseline. Exact runtime call chains and pending integrations require source verification. Node values are gate credit for mapped flow tasks.</p>'+path+'<div id="node-detail" tabindex="-1"><p>Select a node to inspect its source anchors and related tasks.</p></div><p>'+a(source('ARCHITECTURE-FLOWS.md'),'Repository architecture and flow evidence')+'</p>');
}
function showNode(i){const nodes=flowDefs[flowId][1], node=nodes[i];if(!node)return;
 const [label,id]=node, rows=anchorsFor('F').get(id)??[], input=flowId==='daily'&&i===10?nodes[7][0]:nodes[i-1]?.[0], outputs=flowId==='daily'&&i===7?[nodes[8][0],nodes[10][0]]:flowId==='daily'&&i===9?[]:[nodes[i+1]?.[0]].filter(Boolean);
 const xs=t.tasks.filter(x=>x.flows?.includes(id));
 const el=$('#node-detail');el.innerHTML='<h3>'+esc(label)+'</h3><p>'+pill(nodeStatus(xs,label))+' · '+pct(credit(xs))+' mapped gate credit</p><p><strong>Input</strong> '+esc(input??'Flow entry')+' · <strong>Output</strong> '+esc(outputs.join(', ')||'Flow exit')+'</p><p><strong>Source anchors</strong> '+txt(rows[0])+'</p><p><strong>Pending verification</strong> '+txt(rows[1])+'</p>'+inventory(xs);el.focus();}

let stage='all', period='weekly', metric='development', prOffset=0, prFilters={};
const stages={all:()=>true,'in progress':x=>x.state==='in_progress'&&!held(x),implemented:x=>confirmed(x,'artifact'),tested:x=>confirmed(x,'tests')||confirmed(x,'test'),merged:x=>confirmed(x,'merge'),deployed:x=>confirmed(x,'deploy'),accepted:isAccepted,blocked,deferred:x=>x.scope==='deferred'||x.state==='deferred'};
results=function(){
 const completed=page==='completed', q=(filter.q??'').trim().toLowerCase();
 const xs=t.tasks.filter(x=>(completed?isAccepted(x):stages[stage](x))&&(!filter.release||x.release===filter.release)&&(!filter.state||status(x)===filter.state)&&(!filter.association||[...(x.layers??[]),...(x.flows??[])].includes(filter.association))&&(!q||[x.id,x.title,x.note,x.requirement_id,x.module,x.acceptance,x.next,...(x.prs??[]).map(n=>'#'+n),...(x.issues??[]).map(n=>'#'+n),...Object.values(x.gates??{}).map(g=>g.evidence)].join(' ').toLowerCase().includes(q)));
 const end=Math.min(xs.length,offset+30);
 $('#results').innerHTML=(xs.length?tbl(['Task','Status','Credit','Release',completed?'Completion date':'Dependencies','Evidence'],xs.slice(offset,end).map(x=>[taskBtn(x,(isAccepted(x)?'✓ ':'')+x.id+' · '+x.title),pill(stateOf(x)),scoreCell(x),txt(x.release),completed?txt(completionDate(x)):esc((x.depends_on??[]).join(', ')||'—'),[...(x.prs??[]).map(pr),...(x.issues??[]).map(n=>a(git+'/issues/'+n,'Issue #'+n))].join(' ')])):'<p class="empty">'+(completed?'No fully accepted tasks match this view.':'No tasks match these filters.')+'</p>')+(stage==='deferred'&&!completed&&t.deferred?.length?tbl(['Deferred scope','Reason'],t.deferred.map(d=>[txt(d.item),txt(d.reason)])):'')+'<div class="pager"><span role="status">'+(xs.length?(offset+1)+'–'+end+' of '+xs.length:'0 tasks')+'</span><button data-page="-1" '+(!offset?'disabled':'')+'>Previous</button><button data-page="1" '+(end>=xs.length?'disabled':'')+'>Next</button></div>';
};
function checks(x){
 return '<ol class="checks">'+(t.scoring[x.gate_profile]??[]).map(v=>{const g=x.gates?.[v.id];return '<li><span aria-hidden="true">'+(g?.state==='confirmed'?'✓':g?.state==='reported'?'◐':g?.state==='pending'?'○':'?')+'</span><details><summary><strong>'+esc(v.label)+'</strong> <small>'+esc(v.weight)+'%</small> '+pill(g?.state??'unknown')+'</summary><p>'+evidenceLink(g?.evidence)+'</p></details></li>';}).join('')+'</ol>';
}
drill=function(id){
 const x=idx.get(id);if(!x)return;
 const deps=x.depends_on??[], criteria=x.acceptance_criteria??x.acceptance, req=t.requirements?.find(r=>r.id===requirementId(x));
 $('#detail-content').innerHTML='<p>'+pill(stateOf(x))+'</p><h2>'+esc(x.id+' · '+x.title)+'</h2><p class="sub">'+esc(version.title)+' · '+txt(x.release)+'</p>'+scoreCell(x)+'<dl class="facts"><dt>Requirement</dt><dd>'+txt(req?.title??(requirementId(x)||null))+'</dd><dt>Architecture</dt><dd>'+txt(x.layers?.map(y=>t.layers.find(l=>l.id===y)?.name??y).join(', ')||null)+'</dd><dt>Application flow</dt><dd>'+txt(x.flows?.map(y=>t.flows.find(f=>f.id===y)?.name??y).join(', ')||null)+'</dd><dt>Module</dt><dd>'+txt(Array.isArray(x.modules)?x.modules.join(', '):x.module)+'</dd></dl><h3>Completion checklist</h3>'+checks(x)+'<h3>Dependencies</h3><div class="actions">'+(deps.length?deps.map(d=>idx.has(d)?taskBtn(idx.get(d),d+' · '+stateOf(idx.get(d))):esc(d+' unavailable')).join(' '):'None listed')+'</div><h3>Blockers and eligibility</h3>'+list([...new Set([...(x.blockers??[]),...readiness(x)])])+'<h3>Acceptance criteria</h3>'+list(Array.isArray(criteria)?criteria:criteria?[criteria]:[])+'<h3>Remaining work</h3>'+list((t.scoring[x.gate_profile]??[]).filter(g=>!confirmed(x,g.id)).map(g=>g.label))+'<h3>Next action</h3><p>'+txt(x.next)+'</p><p>'+esc(x.note)+'</p><div class="actions">'+[...(x.prs??[]).map(pr),...(x.issues??[]).map(n=>a(git+'/issues/'+n,'Issue #'+n))].join(' ')+'</div>';
 if(!$('#detail').open)$('#detail').showModal();
};
function continueCards(compact=false){
 const c=current(), next=continuation(), x=next.next;
 const why=[...(!live()?['Refresh needed to verify current tracker evidence.']:[]),...(!approved()?['Approved mandatory scope and a complete inventory are required.']:[]),...(t.next_action?.blockers??[]),...(approved()&&live()&&!x?[...new Set(t.tasks.filter(y=>!isAccepted(y)).flatMap(readiness))].slice(0,12):[])];
 const buttons=y=>'<div class="actions">'+[taskBtn(y,'View task details'),...(y.issues??[]).map(n=>a(git+'/issues/'+n,'Issue #'+n)),...(y.prs??[]).map(pr)].join(' ')+'</div>';
 const criteria=x?.acceptance_criteria??x?.acceptance;
 return '<div class="execution"><section><h3>Current task</h3>'+(c?'<p><strong>'+esc(c.id+' · '+c.title)+'</strong></p><p>'+esc(version.title+' · '+c.release)+'</p>'+scoreCell(c)+buttons(c)+(compact?'':checks(c)+list(c.blockers)):'<p>Current approved task unavailable.</p>')+'</section><section><h3>Next eligible task</h3>'+(x?'<p><strong>'+esc(x.id+' · '+x.title)+'</strong></p><p>Highest-priority eligible task with accepted prerequisites.</p>'+list(x.depends_on.map(d=>d+' · accepted'))+'<p>'+txt(x.next)+'</p>'+list(Array.isArray(criteria)?criteria:criteria?[criteria]:[])+buttons(x):'<p><strong>No approved dependency-ready task verified.</strong></p>'+list(why)+'<p>'+esc(next.guidance)+'</p>')+'</section></div><div class="actions"><button class="primary" data-copy-prompt>Copy Claude prompt</button><span data-copy-result role="status"></span>'+(compact?'<a href="#continue">View blockers and task guidance</a>':'<button data-refresh-action>Refresh progress</button>')+'</div>';
}
function prsPage(){
 const st=prStats(), q=(prFilters.q??'').trim().toLowerCase(), state=prFilters.status;
 const grouped=new Map();for(const x of t.tasks)for(const n of x.prs??[]){if(!grouped.has(n))grouped.set(n,[]);grouped.get(n).push(x);}
 const entries=[...grouped].map(([n,tasks])=>({n,tasks,v:livePR.get(n)})).filter(({n,tasks,v})=>(!state||(state==='held'&&tasks.some(held))||(state==='merged'&&v?.merged)||(state==='open'&&v?.state==='open')||(state==='unknown'&&!v))&&(!prFilters.release||tasks.some(x=>x.release===prFilters.release))&&(!q||[n,v?.title,...tasks.flatMap(x=>[x.id,x.title,x.module,...(x.modules??[]),...(x.issues??[]).map(i=>'#'+i)])].join(' ').toLowerCase().includes(q)));
 return '<div class="mini-grid">'+[['Tracked PRs',st.nums.length,'Selected version'],['Open PRs',st.values.length?st.open:null,st.values.length+' checked'],['Merged PRs',st.values.length?st.merged:null,st.values.length+' checked'],['Held PRs',st.held,'Tracker hold markers'],['Review requested',st.values.length?st.review:null,'Checked PRs'],['Merge conflicts',st.values.length?st.conflicts:null,'Checked open PRs'],['Failed CI checks',st.ci,'Checked PR heads']].map(x=>metricTile(...x)).join('')+'</div>'+card('Tracked pull requests','<p>'+pr(data.pr.number)+' '+esc(data.pr.title)+' '+pill(data.pr.state)+'</p><p class="sub">Counts apply to the selected tracker. '+a(git+'/pulls','Project-wide pull requests')+'. Repository-wide totals are unavailable here.</p><div class="actions"><button data-sync="prs">Refresh tracked PRs and CI</button><button data-sync="issues">Refresh linked issues</button></div><p class="sub" id="pr-sync" role="status">'+esc(prSync||'Live PR evidence has not been checked in this session.')+'</p><p class="sub" id="issue-sync" role="status">'+esc(issueSync)+'</p><div class="filters"><input id="pr-q" aria-label="Search PRs by issue, task or module" placeholder="PR, issue, task or module" value="'+esc(prFilters.q)+'">'+select('pr-release','PR release',[['','All releases'],...t.releases.map(r=>[r.id,r.id])],prFilters.release??'')+select('pr-status','PR status',[['','All states'],...['open','merged','held','unknown'].map(x=>[x,human(x)])],prFilters.status??'')+'</div>'+tbl(['PR','State','CI failures','Review and merge','Linked tasks and issues','Owner gate'],entries.slice(prOffset,prOffset+30).map(({n,v,tasks})=>[pr(n)+(v?.title?'<br>'+txt(v.title):''),pill(v?.merged?'merged':v?.state??'unknown'),dash(v?.ci),v?esc((v.review==='required'?'Review requested':'Review state unverified')+(v.mergeable===false?' · conflict':'')):'Unavailable',tasks.map(x=>taskBtn(x,x.id)+' '+(x.issues??[]).map(i=>a(git+'/issues/'+i,'#'+i)+(issueData.has(i)?' '+pill(issueData.get(i).state):'')).join(' ')).join('<br>'),tasks.some(held)?'Hold · owner approval required':'See tracker and GitHub']))+'<div class="pager"><span>'+entries.length+' matching PRs</span><button data-pr-page="-1" '+(!prOffset?'disabled':'')+'>Previous</button><button data-pr-page="1" '+(prOffset+30>=entries.length?'disabled':'')+'>Next</button></div>');
}
const syncing=new Set();
async function syncRefs(kind){
 if(syncing.has(kind))return;syncing.add(kind);
 const pull=kind==='prs', key=pull?'#pr-sync':'#issue-sync', cache=pull?livePR:issueData;
 const wanted=pull?allPR():[...new Set(t.tasks.flatMap(x=>x.issues??[]))], batch=wanted.filter(n=>!cache.has(n));
 const nums=(batch.length?batch:wanted).slice(0,pull?12:20);let ok=0;
 if($(key))$(key).textContent='Checking '+nums.length+' GitHub records…';
 for(let i=0;i<nums.length;i+=4)await Promise.all(nums.slice(i,i+4).map(async n=>{
 try{
  const v=await json(api+(pull?'/pulls/':'/issues/')+encodeURIComponent(n));
  if(pull){
   let ci=null;
   if(/^[a-f0-9]{40}$/.test(v.head?.sha))try{const x=await json(api+'/commits/'+v.head.sha+'/check-runs?per_page=100');if(x.check_runs?.length===x.total_count)ci=x.check_runs.filter(r=>['failure','timed_out','startup_failure'].includes(r.conclusion)).length;}catch{}
   cache.set(n,{state:v.state,merged:v.merged,title:v.title,review:v.requested_reviewers?.length||v.requested_teams?.length?'required':null,mergeable:v.mergeable,ci});
  }else cache.set(n,{state:v.state});
  ok++;
 }catch{}
 }));
 const message=ok+' of '+nums.length+' records refreshed · '+deadline()+(ok<nums.length?' · Some records unavailable; retained values may be stale.':'')+(wanted.length>nums.length?' · Bounded batch; refresh again for unchecked records.':'');
 if(pull)prSync=message;else issueSync=message;syncing.delete(kind);render();
}
const hm={development:['Development gate credit','known_pr_gate_credit_percent'],integrated:['Integrated functionality','integrated_percent'],accepted:['Accepted functionality','accepted_percent'],completed:['Completed tasks','fully_accepted_known_tasks'],open:['Open PRs','open_pr_count'],blockers:['Blockers','blocker_count'],release:['Release completion','release_completion_percent']};
function historyPage(){
 const [label,key]=hm[metric], groups=new Map();
 for(const s of [...version.history.snapshots].sort((a,b)=>a.date.localeCompare(b.date))){
  const d=new Date(s.date+'T00:00:00Z');if(Number.isNaN(d.valueOf()))continue;
  if(period==='weekly')d.setUTCDate(d.getUTCDate()-(d.getUTCDay()+6)%7);
  const date=d.toISOString().slice(0,10), bucket=period==='monthly'?date.slice(0,7):period==='release'?(s.release??'Release unassigned'):date;
  groups.set(bucket,s);
 }
 const points=[...groups].filter(([,s])=>Number.isFinite(s[key])), pctAxis=key.endsWith('percent'), max=pctAxis?100:Math.max(1,...points.map(([,s])=>s[key]));
 return card('Recorded progress','<div class="filters">'+select('history-period','History interval',['daily','weekly','monthly','release'].map(x=>[x,human(x)]),period)+select('history-metric','Progress metric',Object.entries(hm).map(([k,[n]])=>[k,n]),metric)+'</div><p class="sub">Latest recorded snapshot in each group. Scope and inventory changes retain their original snapshot labels.</p>'+(points.length?points.map(([when,s])=>'<div class="release-meter"><div class="release-title"><strong>'+esc(when)+'</strong><span class="value">'+esc(s[key])+(pctAxis?'%':'')+'</span></div>'+bar(s[key]*100/max,label+' '+when)+'<small>'+esc(human(s.scope_state))+'</small></div>').join(''):'<p class="empty">No recorded snapshots contain '+esc(label.toLowerCase())+'.</p>'))+legacyView();
}
view=function(){
 switch(page){
 case 'dashboard':return overview();
 case 'versions':return releases();
 case 'architecture':return architecture();
 case 'flows':return flowPage();
 case 'tasks':return '<div class="actions task-tabs" aria-label="Task views">'+Object.keys(stages).map(k=>'<button aria-pressed="'+(stage===k)+'" data-stage="'+esc(k)+'">'+esc(k[0].toUpperCase()+k.slice(1))+'</button>').join('')+'</div>'+taskTable();
 case 'completed':return taskTable();
 case 'prs':return prsPage();
 case 'history':return historyPage();
 case 'continue':return card('Development queue',continueCards())+card('Claude instruction','<textarea id="prompt" readonly aria-label="Claude instruction">'+esc(prompt)+'</textarea><button class="primary" data-copy-prompt>Copy Claude prompt</button> <span data-copy-result role="status"></span>');
 default:return legacyView();
 }
};
render=function(){
 legacyRender();
 if(page==='completed')results();
 const banner=$('.banner');if(banner)banner.insertAdjacentHTML('beforeend','<span>Branch · '+esc(sourceBranch())+'</span>');
 if(!$('#theme-toggle'))$('.toolbar').insertAdjacentHTML('beforeend','<button id="theme-toggle" aria-label="Toggle color theme">'+(theme==='dark'?'Light':'Dark')+'</button>');
};
document.addEventListener('click',async e=>{
 const b=e.target.closest('button');if(!b)return;
 if(b.dataset.stage){stage=b.dataset.stage;offset=0;render();}
 if(b.dataset.node!==undefined)showNode(Number(b.dataset.node));
 if(b.dataset.prPage){prOffset+=30*Number(b.dataset.prPage);render();}
 if(b.dataset.sync)await syncRefs(b.dataset.sync);
 if(b.hasAttribute('data-refresh-action'))await refresh();
 if(b.hasAttribute('data-copy-prompt')){
  const receiver=b.parentElement.querySelector('[data-copy-result]');
  try{await navigator.clipboard.writeText(prompt);if(receiver)receiver.textContent='Copied';}
  catch{if($('#prompt'))$('#prompt').select();else location.hash='continue';if(receiver)receiver.textContent='Use keyboard copy from the prompt field.';}
 }
 if(b.id==='theme-toggle'){theme=theme==='dark'?'light':'dark';document.documentElement.dataset.theme=theme;b.textContent=theme==='dark'?'Light':'Dark';try{localStorage.setItem('tm-theme',theme);}catch{}}
});
document.addEventListener('change',e=>{
 const x=e.target;
 if(x.id==='flow-choice')flowId=x.value;
 else if(x.id==='history-period')period=x.value;
 else if(x.id==='history-metric')metric=x.value;
 else if(['pr-release','pr-status','pr-q'].includes(x.id)){prFilters[x.id.slice(3)]=x.value;prOffset=0;}
 else return;
 render();$('#'+x.id)?.focus();
});
window.addEventListener('hashchange',()=>{if(!data)return;offset=0;if(page==='completed'||page==='tasks')results();});


const workflowItems=[
 ['Finish the current Claude session','Ask Claude to report the task, branch, PR, checks run, remaining work and blockers. Link it to the existing tracker task where there is a clear match.'],
 ['Reconcile the release candidate','Verify the exact release candidate and regression/10-flow evidence. Collect owner evidence for E6 role/security, E7 corporate-action gap and E8 backup/recovery.'],
 ['Approve scope and dependencies','Reconcile the mandatory inventory with the roadmap, identify the active task and record owner approval and verified dependency order in GitHub.'],
 ['Pick one eligible task','After refreshing GitHub, use the next eligible task and copy its task-specific implementation prompt.'],
 ['Record the outcome','Record evidence in the existing GitHub issue or PR and have the approved tracker updated. Refresh DevCenter and check which gates now have evidence.']
];
const handoffPrompt='Finish the work already in progress. When done, report: task title and tracker ID if verified, existing GitHub issue and PR links, branch and exact HEAD SHA, changes delivered, tests and CI results with evidence links, independent review, merge status, deployment and runtime acceptance evidence if available, remaining work, and blockers. For each item mark confirmed, reported, pending, or unknown. Identify the existing tracker task or say mapping is unresolved. Draft a sanitized update for the existing issue or PR and a proposed tracker evidence update for owner review. Preserve release holds and do not start another task, merge, deploy, or mark acceptance without authorization.';
const phaseIds={Implementation:['artifact'],Integration:['merge'],Testing:['tests','test'],Deployment:['deploy'],'Final acceptance':['accept']};
const countGates=(xs,ids)=>xs.flatMap(x=>(t.scoring[x.gate_profile]??[]).filter(g=>ids.includes(g.id)).map(g=>[x,g]));
const originalRing=ring, originalContinue=continueCards;
ring=function(label,n,note){return originalRing(label,n,note).replace('</section>','<button class="explain-progress" data-progress="'+esc(label)+'">See calculation</button></section>');};
continueCards=function(compact=false){
 const body=originalContinue(compact);
 const title=continuation().next?'Copy implementation prompt':'Copy verification prompt';
 const steps='<ol class="workflow">'+workflowItems.map(([h,d])=>'<li><strong>'+esc(h)+'</strong><p>'+esc(d)+'</p></li>').join('')+'</ol>';
 const queue=t.tasks.filter(x=>!isAccepted(x)).map(x=>[x,readiness(x)]).sort(([a,ar],[b,br])=>ar.length-br.length||a.id.localeCompare(b.id,undefined,{numeric:true}));
 const preview=queue.slice(0,30).map(([x,r])=>[taskBtn(x,x.id+' · '+x.title),esc((x.depends_on??[]).join(', ')||'None listed'),esc(r.join(' · ')||'Dependencies checked; see scope approval and refresh above')]);
 return body.replace('Copy Claude prompt',title)+(compact?'<p><a href="#continue">Open the step-by-step workflow</a></p>':'<hr><h2>Development workflow</h2>'+steps+'<h3>Task queue and prerequisites</h3><p class="sub">The rows show open tracker tasks and what each one needs. Their display order is for inspection. Approved work is selected above after scope and prerequisites are verified.</p>'+tbl(['Task','Depends on','Why it is waiting'],preview)+(queue.length>30?'<p><a href="#tasks">View the full paginated inventory</a></p>':'')+'<h3>Claude is already working</h3><p>Use this handoff prompt in the existing Claude session once its current work is done. Review its draft, record the evidence in the linked issue or PR, and update the tracker through your normal review process. DevCenter refreshes published tracker evidence.</p><textarea id="handoff-prompt" aria-label="Current work handoff prompt" readonly>'+esc(handoffPrompt)+'</textarea><button data-copy-handoff>Copy handoff prompt</button> <span id="handoff-result" role="status"></span>');
};
const previousView=view;
view=function(){return previousView().replace('<button class="primary" data-copy-prompt>Copy Claude prompt</button>', '<button class="primary" data-copy-prompt>'+(continuation().next?'Copy implementation prompt':'Copy verification prompt')+'</button>');};
function explainProgress(label){
 const overall=label==='Overall version', xs=overall?mandatory(t.tasks):t.tasks, checks=overall?[]:countGates(xs,phaseIds[label]??[]);
 const done=checks.filter(([x,g])=>confirmed(x,g.id)).length, taskCount=new Set(checks.map(([x])=>x.id)).size;
 const deliverables=Array.isArray(t.requirements)?t.requirements.length+' tracked requirements':'Feature and requirement totals are unavailable in this tracker.';
 const counts='<p><strong>'+t.tasks.length+' tracked tasks</strong> · <strong>'+t.tasks.filter(isAccepted).length+' fully accepted</strong> · '+esc(deliverables)+'</p>';
 const method=overall?(approved()?'<p>Average of weighted task scores across '+xs.length+' approved mandatory tasks.</p>':'<p>Overall version completion is unmeasured until GitHub records approved mandatory scope and a complete task inventory.</p>'):'<p><strong>'+done+' of '+checks.length+' applicable checks confirmed</strong> across '+taskCount+' tasks. The ring divides confirmed checks by applicable checks. A task can qualify for one stage and still have other checks outstanding.</p>'+tbl(['Task','Required check','Status'],checks.slice(0,30).map(([x,g])=>[taskBtn(x,x.id+' · '+x.title),esc(g.label),pill(x.gates?.[g.id]?.state??'unknown')]))+(checks.length>30?'<p><a href="#tasks" data-close-detail>View all tasks</a></p>':'');
 const code=t.scoring.code??[];
 $('#detail-content').innerHTML='<h2>'+esc(label)+'</h2>'+counts+method+'<h3>How task percentages work</h3><p>A gate is a required check. For an individual task, each confirmed check earns its listed weight. Reported, pending and unknown checks earn zero credit until confirmed. A task is fully accepted when every applicable check is confirmed.</p>'+tbl(['Required check for a code task','Weight'],code.map(g=>[esc(g.label),esc(g.weight)+'%']))+'<p class="sub">Other task types use their own scoring profiles. Merge confirms the integration check. Runtime acceptance requires separate evidence.</p>';
 $('#detail').showModal();
}
document.addEventListener('click',async e=>{
 const b=e.target.closest('button,a');if(!b)return;
 if(b.dataset.progress)explainProgress(b.dataset.progress);
 if(b.hasAttribute('data-close-detail'))$('#detail').close();
 if(b.hasAttribute('data-copy-handoff')){try{await navigator.clipboard.writeText(handoffPrompt);$('#handoff-result').textContent='Copied';}catch{$('#handoff-prompt').select();$('#handoff-result').textContent='Selected. Use your keyboard to copy.';}}
});


let workflowRelease='', workflowLayer='';
const workflowView=view;
function orderedWorkflow(){
 const r=t.releases.find(x=>x.id===workflowRelease)??t.releases.find(x=>x.state==='acceptance_pending'||x.state==='in_progress')??t.releases.find(x=>x.state!=='accepted')??t.releases[0];
 if(!r)return card('Development order','<p>No releases are recorded for this version.</p>');
 const releaseTasks=t.tasks.filter(x=>x.release===r.id);
 const layers=t.layers.filter(l=>releaseTasks.some(x=>x.layers?.includes(l.id)));
 const layer=layers.find(l=>l.id===workflowLayer);
 const items=releaseTasks.filter(x=>!layer||x.layers?.includes(layer.id));
 const phase=continuation();
 const next=phase.next;
 return card('Run one task at a time',
 '<div class="filters">'+select('workflow-release','Workflow release',t.releases.map(x=>[x.id,(x.state==='accepted'?'✓ ':'')+x.id+' · '+x.title]),r.id)+select('workflow-layer','Workflow architecture layer',[['','All mapped layers'],...layers.map(x=>[x.id,x.id+' · '+x.name])],layer?.id??'')+'</div>'+
 '<p class="sub">'+esc(version.title)+' · Release dependencies '+esc((r.depends_on??[]).join(', ')||'none listed')+' · '+esc(human(r.dependency_state))+'. Layers group the work. The tracker’s verified dependencies determine what can start.</p>'+
 '<div class="actions"><strong>Version → Release → Layer → Task → Evidence → Acceptance</strong></div>'+
 '<p>'+items.filter(isAccepted).length+' of '+items.length+' tasks accepted in this selection.</p>'+
 (next?'<p><strong>Next approved task for this version</strong> '+taskBtn(next,next.id+' · '+next.title)+'</p>':'<p><strong>No implementation task is eligible yet.</strong> Use the verification prompt below for the current release obligations.</p>')+
 '<h3>Tasks in this selection</h3>'+tbl(['Task','Stage','Prerequisites'],items.slice(0,30).map(x=>[taskBtn(x,(isAccepted(x)?'✓ ':'')+x.id+' · '+x.title),pill(stateOf(x)),esc((x.depends_on??[]).join(', ')||'None listed')]))+
 (items.length>30?'<p><button data-filter="release" data-value="'+esc(r.id)+'">Open full release inventory</button></p>':'')+
 '<h3>Who marks a task finished?</h3><ol class="workflow"><li><strong>Claude implements one task.</strong> It reuses the approved issue or PR and reports the commit, checks, evidence links and remaining work.</li><li><strong>GitHub supplies evidence.</strong> A passing check or merge supports the corresponding gate. Runtime acceptance has its own evidence.</li><li><strong>Claude drafts the tracker update.</strong> You or the designated reviewer verify the evidence and approve the update in the existing tracker workflow.</li><li><strong>DevCenter calculates the result.</strong> Click Refresh GitHub. The task appears in Completed Tasks once every applicable gate is confirmed.</li></ol>');
}
view=function(){const body=workflowView();return page==='continue'?orderedWorkflow()+body:body;};
document.addEventListener('change',e=>{
 if(e.target.id==='workflow-release'){workflowRelease=e.target.value;workflowLayer='';}
 else if(e.target.id==='workflow-layer')workflowLayer=e.target.value;
 else return;
 render();$('#'+e.target.id)?.focus();
});
$('#version').addEventListener('change',()=>{workflowRelease='';workflowLayer='';if(page==='continue')render();});


const detailedDrill=drill;
drill=function(id){
 const x=idx.get(id);if(!x)return;
 detailedDrill(id);
 const profile=t.scoring[x.gate_profile]??[], done=profile.filter(g=>confirmed(x,g.id)), pending=profile.filter(g=>!confirmed(x,g.id));
 const merged=confirmed(x,'merge'), release=t.releases.find(r=>r.id===x.release);
 const stageLabel=isAccepted(x)?'Finished and accepted':x.hold?'On hold':merged?'Merged · verification pending':started(x)?'Evidence recorded · checks remaining':'Awaiting verified evidence';
 const action=isAccepted(x)?'Continue to the next approved task.':x.hold?'Wait for approval to lift the hold. Review the prerequisite releases below.':merged?'Check the existing PR and release evidence. Start with '+(pending[0]?.label.toLowerCase()??'the remaining acceptance evidence')+'. Reuse the merged work.':x.next??'Check Continue Development for approval and the next action.';
 const deps=[...(release?.depends_on??[]).map(r=>r+' release · '+human(t.releases.find(y=>y.id===r)?.state)),...(x.depends_on??[]).map(d=>d+' · '+(idx.has(d)?stateOf(idx.get(d)):'unavailable'))];
 const html='<section class="card"><h3>'+esc(stageLabel)+'</h3><p><strong>Next action</strong> '+esc(action)+'</p><p><strong>'+done.length+' of '+profile.length+' checks verified</strong> · '+score(x)+'% weighted checklist credit</p><h3>Verified</h3>'+list(done.map(g=>g.label))+'<h3>Still needs evidence</h3>'+list(pending.map(g=>g.label))+'<h3>Prerequisites</h3>'+ (deps.length?list(deps):'<p>No direct prerequisite is recorded in GitHub.</p>')+'</section>';
 const content=$('#detail-content'), facts=content.querySelector('.facts');
 facts.insertAdjacentHTML('beforebegin',html);
 const checklist=[...content.querySelectorAll('h3')].find(h=>h.textContent==='Completion checklist');
 const detail=document.createElement('details'), summary=document.createElement('summary');summary.textContent='View scoring weights and source evidence';
 detail.append(summary);const rows=checklist.nextElementSibling;checklist.replaceWith(detail);detail.append(rows);
};


function taskStage(x){
 if(isAccepted(x))return 'Accepted';
 if(confirmed(x,'merge'))return 'Merged · verification pending';
 if(confirmed(x,'artifact'))return 'Implementation submitted · '+(x.hold?'merge on hold':'awaiting merge');
 if(x.hold)return 'On hold';
 if(blocked(x))return 'Blocked';
 if(x.state==='in_progress')return 'In progress';
 return 'Awaiting evidence';
}
const taskPageRender=render;
render=function(){
 taskPageRender();
 if(page!=='tasks'&&page!=='completed')return;
 $('#main h1').insertAdjacentHTML('afterend','<details class="card" style="margin:12px 0"><summary><strong>ⓘ How to read task status</strong></summary><ul><li><strong>In progress</strong> means the tracker explicitly records active work.</li><li><strong>Implementation submitted · awaiting merge</strong> means the PR artifact is verified. Tests, review and approval may still be needed.</li><li><strong>Merged · verification pending</strong> means the code is on main. Open the task to see its remaining checks.</li><li><strong>Accepted</strong> means all applicable checks are confirmed.</li></ul><p>A checked item has confirmed evidence in the GitHub tracker. These checklists are read-only. Update evidence in GitHub, then click Refresh GitHub.</p></details>');
};
const taskResultsWithCredit=results;
results=function(){
 taskResultsWithCredit();
 for(const row of document.querySelectorAll('#results tbody tr')){
  const x=idx.get(row.querySelector('[data-task]')?.dataset.task);if(!x)continue;
  const profile=t.scoring[x.gate_profile]??[], count=profile.filter(g=>confirmed(x,g.id)).length;
  row.cells[1].innerHTML=pill(taskStage(x));
  row.cells[2].textContent=count+' / '+profile.length+' verified';
 }
 const heading=$('#results thead th:nth-child(3)');if(heading)heading.textContent='Checklist';
};
const taskDetailWithSummary=drill;
drill=function(id){
 const x=idx.get(id);if(!x)return;
 taskDetailWithSummary(id);
 const content=$('#detail-content'), card=content.querySelector('section.card');
 card.querySelector('h3').textContent=taskStage(x);
 const profile=t.scoring[x.gate_profile]??[];
 const rows=profile.map(g=>'<li><span aria-hidden="true">'+(confirmed(x,g.id)?'☑':'☐')+'</span><div><strong>'+esc(g.label)+'</strong><br><small>'+esc(confirmed(x,g.id)?'Verified':x.gates?.[g.id]?.state==='reported'?'Reported · awaiting verification':x.gates?.[g.id]?.state==='pending'?'Pending':'Evidence unavailable')+'</small></div></li>');
 const sections=[...card.querySelectorAll('h3')];
 for(const header of sections.slice(1,3)){header.nextElementSibling.remove();header.remove();}
 sections[3].insertAdjacentHTML('beforebegin','<h3>Task checklist</h3><ul class="checks">'+rows.join('')+'</ul>');
 const related=new Map(t.tasks.filter(y=>y.parent_id===id||y.parent_task_id===id).map(y=>[y.id,y]));
 for(const child of [...(Array.isArray(x.subtask_ids)?x.subtask_ids:[]),...(Array.isArray(x.subtasks)?x.subtasks:[])]){
  const childId=typeof child==='object'?child?.id:child;
  if(childId&&!related.has(childId))related.set(childId,idx.get(childId));
 }
 if(related.size)sections[3].insertAdjacentHTML('beforebegin','<h3>Subtasks</h3><ul class="checks">'+[...related].map(([childId,child])=>'<li><span aria-hidden="true">'+(child&&isAccepted(child)?'☑':'☐')+'</span><div>'+(child?taskBtn(child,child.id+' · '+child.title)+'<br><small>'+esc(taskStage(child))+'</small>':esc(childId)+' · Tracker record unavailable')+'</div></li>').join('')+'</ul>');
 content.querySelector('p > .pill').textContent=taskStage(x);
};


function workDecision(x){
 if(isAccepted(x))return 'Move on · accepted';
 if(x.hold)return 'Wait · on hold';
 if(confirmed(x,'merge'))return 'Verify existing work';
 if(confirmed(x,'artifact'))return 'Review existing PR';
 if(live()&&approved()&&!readiness(x).length&&x.approval_state==='approved')return 'Ready for approved work';
 return 'Wait · approval or prerequisites';
}
function releaseTaskOverview(){
 const byLayer=new Map(t.layers.map(l=>[l.id,l.name]));
 const overview=t.releases.map(r=>{
  const rows=t.tasks.filter(x=>x.release===r.id), groups=new Map();
  for(const x of rows){
   const key=x.primary_layer??x.layers?.[0]??'';
   if(!groups.has(key))groups.set(key,[]);groups.get(key).push(x);
  }
  const counts=xs=>[xs.length,xs.filter(isAccepted).length,xs.filter(x=>!isAccepted(x)&&confirmed(x,'merge')).length,xs.filter(x=>!isAccepted(x)&&x.hold).length];
  const [total,done,verify,holds]=counts(rows);
  const modules=[...groups].sort(([a],[b])=>a.localeCompare(b,undefined,{numeric:true})).map(([id,xs])=>{
   const c=counts(xs);
   return [(id?esc(id+' · '):'')+esc(byLayer.get(id)??'Unassigned layer'),...c.map(String),'<button data-decision-release="'+esc(r.id)+'" data-decision-layer="'+esc(id)+'">View tasks</button>'];
  });
  return '<details><summary><strong>'+esc(r.id+' · '+r.title)+'</strong> <small> · '+done+'/'+total+' accepted · '+verify+' merged awaiting verification · '+holds+' held</small></summary><p class="sub">Release status · '+esc(human(r.state))+' · Prerequisite releases · '+esc((r.depends_on??[]).join(', ')||'None listed')+'</p>'+tbl(['Architecture layer','Tasks','Accepted','Merged awaiting verification','Held',''],modules)+'</details>';
 }).join('');
 return '<details class="card" style="margin:12px 0" open><summary><strong>Release and module overview</strong></summary><p class="sub">Expand a release for numbered layers and counts. For counts, each task is assigned to its primary or first recorded layer. Tasks can still appear under other related layers in the task details.</p>'+overview+'</details>';
}
const decisionRender=render;
render=function(){
 decisionRender();
 if(page==='tasks')$('#results').closest('section').insertAdjacentHTML('beforebegin',releaseTaskOverview());
};
const decisionResults=results;
results=function(){
 decisionResults();
 if(page!=='tasks')return;
 const header=$('#results thead tr');
 if(header){const th=document.createElement('th');th.scope='col';th.textContent='What to do';header.insertBefore(th,header.children[2]);}
 for(const row of document.querySelectorAll('#results tbody tr')){
  const x=idx.get(row.querySelector('[data-task]')?.dataset.task);if(x)row.insertCell(2).textContent=workDecision(x);
 }
};
document.addEventListener('click',e=>{
 const b=e.target.closest('[data-decision-release]');if(!b)return;
 stage='all';offset=0;filter={release:b.dataset.decisionRelease,association:b.dataset.decisionLayer};render();$('#search')?.focus();
});


const progressOverview=overview;
overview=function(){
 const xs=t.tasks, accepted=xs.filter(isAccepted), waiting=xs.filter(x=>!isAccepted(x)&&x.hold);
 const verify=xs.filter(x=>!isAccepted(x)&&!x.hold&&confirmed(x,'merge'));
 const active=xs.filter(x=>!isAccepted(x)&&!x.hold&&!confirmed(x,'merge'));
 const release=t.releases.find(r=>r.state==='acceptance_pending'||r.state==='in_progress')??t.releases.find(r=>r.state!=='accepted');
 const gs=t.release_gates.filter(g=>g.release===release?.id), done=gs.filter(g=>g.state==='confirmed').length;
 const label=s=>s==='confirmed'?'Verified':s==='reported'?'Reported · needs evidence':s==='pending'?'Pending':'Evidence missing';
 const taskSummary='<div class="mini-grid">'+[
 ['Accepted',accepted.length,'All task checks verified','#completed'],
 ['Merged · needs verification',verify.length,'Review existing work','#tasks'],
 ['Held',waiting.length,'Waiting for a hold to be released','#tasks'],
 ['Other open tasks',active.length,'Check task status and prerequisites','#tasks']
 ].map(x=>metricTile(...x)).join('')+'</div>';
 const releaseSummary=card((release?.id??'Current release')+' · Acceptance checklist',
 '<p><strong>'+done+' of '+gs.length+' release checks verified</strong> · '+esc(human(release?.state))+'</p>'+
 (gs.length?bar(Math.round(done*100/gs.length),'Verified release checklist share'):'')+
 '<p class="sub">This counts confirmed checklist items. It is separate from version completion.</p>'+
 tbl(['Release check','Status','Evidence or next step'],gs.map(g=>[esc(g.id+' · '+g.title),pill(label(g.state)),evidenceLink(g.evidence??g.evidence_needed)]))+
 '<p><a href="#testing">Open testing and acceptance</a></p>');
 const existing=progressOverview();
 const rings=existing.indexOf('<div class="ring-grid">'), after=existing.indexOf('<div class="mini-grid">',rings);
 const detail=existing.slice(rings,after);
 const overviewLabel=approved()?pct(credit(mandatory(xs))):'Unmeasured · scope approval pending';
 return '<section class="card"><h2>'+esc(version.title)+' · Where we stand</h2><p><strong>'+accepted.length+' accepted out of '+xs.length+' tracked tasks.</strong> Overall version completion: '+esc(overviewLabel)+'.</p><p class="sub">The tracked task inventory can be reviewed now. Overall completion requires the approved mandatory inventory.</p></section>'+taskSummary+'<div class="grid two">'+releaseSummary+card('What to do next','<p><strong>Review open release checks.</strong> Follow the evidence links for the active release and record any missing results in GitHub.</p><p>For implementation, start only when Continue Development shows an approved task whose dependencies are complete.</p><p><a href="#continue">Open Continue Development</a></p>')+'</div><details class="card"><summary><strong>Detailed evidence percentages</strong></summary><p class="sub">Each ring counts confirmed checks among tasks to which that check applies. For example, Implementation counts submitted artifacts for code tasks.</p>'+detail+'</details>';
};


