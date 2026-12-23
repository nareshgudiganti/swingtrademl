'use strict';
const repo='nareshgudiganti/swingtrademl', git='https://github.com/'+repo, api='https://api.github.com/repos/'+repo;
const links=[['dashboard','▦','Dashboard'],['versions','◫','Versions and releases'],['architecture','▱','Architecture and modules'],['flows','⌘','Application flows'],['tasks','☷','Tasks and dependencies'],['prs','⑂','Pull requests'],['testing','☑','Testing and acceptance'],['deployments','◇','Deployments'],['history','◷','Progress history'],['knowledge','▤','Knowledge center'],['continue','▶','Continue development']];
const $=s=>document.querySelector(s);
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const human=s=>String(s??'unknown').replaceAll('_',' ');
const a=(url,label)=>'<a href="'+esc(url)+'" target="_blank" rel="noopener noreferrer">'+esc(label)+'</a>';
const pr=n=>a(git+'/pull/'+encodeURIComponent(n),'#'+n);
const pill=s=>'<span class="pill '+esc(s)+'">'+esc(human(s))+'</span>';
const bar=(n,name)=>'<progress class="bar '+(n===100?'full':'')+'" max="100" value="'+n+'" aria-label="'+esc(name)+'">'+n+'%</progress>';
const card=(title,body)=>'<section class="card"><h2>'+esc(title)+'</h2>'+body+'</section>';
const tbl=(head,rows)=>rows.length?'<div class="tablewrap"><table><thead><tr>'+head.map(x=>'<th scope="col">'+esc(x)+'</th>').join('')+'</tr></thead><tbody>'+rows.map(row=>'<tr>'+row.map(c=>'<td>'+c+'</td>').join('')+'</tr>').join('')+'</tbody></table></div>':'<p class="muted">No matching records.</p>';
const taskBtn=(t,label=t.id)=>'<button type="button" data-task="'+esc(t.id)+'">'+esc(label)+'</button>';
const line=(label,value)=>'<div class="row"><span>'+label+'</span><span>'+value+'</span></div>';
const cacheKey='trademind-devcenter-v1';
let seed, data, selected, page, checkedAt, failed, loading=false, filter={}, offset=0, prompt='', prDetails=new Map();
let version,t,idx;
function restore(){try{return JSON.parse(localStorage.getItem(cacheKey));}catch{return null;}}
function status(x){return x.gates?.accept?.state==='confirmed'&&score(x)===100?'accepted':x.hold?'held':x.gates?.merge?.state==='confirmed'?'merged':x.dependency_state?.startsWith('proposed')?'proposed':'pending';}
function score(x){return (t.scoring[x.gate_profile]??[]).reduce((n,g)=>n+(x.gates?.[g.id]?.state==='confirmed'?g.weight:0),0);}
function credit(xs){return xs.length?Number((xs.reduce((n,x)=>n+score(x),0)/xs.length).toFixed(1)):null;}
const pct=n=>n===null?'Unmeasured':n+'%';
const source=(file)=>git+'/blob/'+encodeURIComponent(version.sha||data.pr.head_sha)+'/'+version.path+'/'+file;
const docs=[['RELEASE-TRACKER.md','Release tracker'],['ARCHITECTURE-FLOWS.md','Architecture and flows'],['EXECUTION.md','Claude execution rules'],['tracker.json','Structured task inventory'],['progress-history.json','Progress records']];
function pageName(){return links.find(x=>x[0]===page)?.[2]??'Dashboard';}
function readiness(x){
 const release=t.releases.find(r=>r.id===x.release);
 const reasons=[];
 if(x.hold)reasons.push('Task is held');
 if(x.approval_state!=='approved')reasons.push('Task approval needs evidence');
 if(x.dependency_state!=='confirmed'||!Array.isArray(x.depends_on))reasons.push('Task dependencies need confirmation');
 if(!release||release.dependency_state!=='confirmed'||!Array.isArray(release.depends_on))reasons.push('Release dependencies need confirmation');
 if(['deferred','optional','parked'].includes(x.scope))reasons.push('Task is outside the mandatory queue');
 for(const id of x.depends_on??[])if(!idx.has(id)||status(idx.get(id))!=='accepted')reasons.push(id+' needs acceptance');
 for(const id of release?.depends_on??[])if(!t.releases.some(r=>r.id===id&&r.state==='accepted'))reasons.push(id+' needs release acceptance');
 return reasons;
}
const live=()=>checkedAt&&!failed&&Date.now()-new Date(checkedAt)<86400000;
function continuation(){
 const approved=live()&&t.scope_state==='approved'&&t.inventory_complete===true;
 const next=approved?t.tasks.filter(x=>status(x)!=='accepted'&&!readiness(x).length).sort((a,b)=>(a.priority??Infinity)-(b.priority??Infinity)||a.id.localeCompare(b.id,undefined,{numeric:true}))[0]:null;
 const guidance=t.next_action?.task??'Reconcile scope and verify current evidence with the owner.';
 prompt=['Work in '+repo+'. Read CLAUDE.md, AGENTS.md, docs/ROADMAP.md and '+version.path+'/EXECUTION.md. Review the tracker at commit '+(version.sha||data.pr.head_sha)+'.',next?'Resume '+next.id+' — '+next.title+'. '+(next.next??'')+'\nAcceptance: '+(next.acceptance??'')+'\nDependencies: '+(next.depends_on.join(', ')||'none')+'\nExisting PRs/issues: '+[...(next.prs??[]).map(n=>git+'/pull/'+n),...(next.issues??[]).map(n=>git+'/issues/'+n)].join(', '):'Verification and preparation only. '+guidance+' Verify current GitHub evidence, reuse existing work and obtain owner approval for scope and sequencing before selecting implementation.', 'Record exact evidence and unresolved blockers. Preserve required independent review and owner approval. Keep paper-only and frozen experiments intact. Do not merge, deploy, access production, change model behavior or expose credentials.'].join('\n\n');
 return {next,guidance};
}
function dashboard(){
 const xs=t.tasks.filter(x=>x.prs?.length), accepted=t.tasks.filter(x=>status(x)==='accepted').length, confirmed=t.release_gates.filter(g=>g.state==='confirmed').length;
 const mandatory=t.tasks.filter(x=>x.scope==='mandatory'&&x.approval_state==='approved');
 const overall=t.scope_state==='approved'&&t.inventory_complete===true?credit(mandatory):null;
 const next=continuation();
 const metrics=[['Version gate credit',pct(overall),overall===null?'Approved mandatory scope and complete inventory required':mandatory.length+' approved mandatory tasks'],['PR-backed gate credit',pct(credit(xs)),xs.length+' tracked tasks with linked PRs'],['Accepted tasks',accepted+' / '+t.tasks.length,'All applicable task gates confirmed'],['Release gates',confirmed+' / '+t.release_gates.length,'Directly confirmed evidence']];
 return '<div class="grid">'+metrics.map(([k,v,s])=>'<section class="card"><strong>'+k+'</strong><span class="metric">'+v+'</span><span class="sub">'+s+'</span></section>').join('')+'</div>'+
 '<div class="grid two">'+card('Release evidence', '<p class="sub">Average confirmed gate weight across PR-backed tasks in each release.</p><div class="scale" aria-hidden="true"><span>0%</span><span>25%</span><span>50%</span><span>75%</span><span>100%</span></div>'+t.releases.map(r=>{const group=xs.filter(x=>x.release===r.id), n=credit(group);return '<div class="release-meter"><div class="release-title"><strong>'+esc(r.id)+' · '+esc(r.title)+'</strong><small class="muted">'+(n===null?'Unmeasured':'<span class="value">'+pct(n)+'</span> · '+group.length+' '+(group.length===1?'task':'tasks'))+'</small></div>'+(n===null?'':bar(n,r.id+' documented gate credit'))+'</div>';}).join(''))+
 card('Next action','<p>'+pill(next.next?'approved':'verification only')+'</p><p>'+esc(next.next?.title??next.guidance)+'</p><a href="#continue">Open Continue Development</a><h3 style="margin-top:22px">Current blockers</h3><ul>'+ (t.next_action?.blockers??[]).map(s=>'<li>'+esc(s)+'</li>').join('')+'</ul><h3>Source</h3><p>'+pr(data.pr.number)+' · '+esc(data.pr.state)+' · <span class="mono">'+esc(data.pr.head_sha.slice(0,8))+'</span></p></div>')+'</div>';
}
function taskTable(){
 const values=(list,label,val)=>'<option value="">'+esc(label)+'</option>'+list.map(([id,name])=>'<option value="'+esc(id)+'" '+(val===id?'selected':'')+'>'+esc(name)+'</option>').join('');
 const controls='<div class="filters"><input id="search" type="search" aria-label="Search tasks" placeholder="Search tasks, IDs, PRs or evidence" value="'+esc(filter.q)+'"><select id="release" aria-label="Release">'+values(t.releases.map(r=>[r.id,r.id+' · '+r.title]),'All releases',filter.release)+'</select><select id="state" aria-label="Task state">'+values(['accepted','held','merged','proposed','pending'].map(s=>[s,human(s)]),'All states',filter.state)+'</select><select id="association" aria-label="Layer or flow">'+values([...t.layers,...t.flows].map(r=>[r.id,r.id+' · '+r.name]),'All layers and flows',filter.association)+'</select></div>';
 return '<section class="card">'+controls+'<div id="results"></div></section>';
}
function results(){
 const q=(filter.q??'').trim().toLowerCase();
 const xs=t.tasks.filter(x=>(!filter.release||x.release===filter.release)&&(!filter.state||status(x)===filter.state)&&(!filter.association||[...(x.layers??[]),...(x.flows??[])].includes(filter.association))&&(!q||[x.id,x.title,x.note,x.acceptance,x.next,...(x.prs??[]).map(n=>'#'+n),...(x.issues??[]).map(n=>'#'+n),...Object.values(x.gates??{}).map(g=>g.evidence)].join(' ').toLowerCase().includes(q)));
 const size=30, end=Math.min(xs.length,offset+size);
 $('#results').innerHTML=tbl(['Task','State','Gate credit','Dependencies','PRs'],xs.slice(offset,end).map(x=>[taskBtn(x,x.id+' · '+x.title),pill(status(x)),pct(score(x))+bar(score(x),x.id+' gate credit'),esc((x.depends_on??[]).join(', ')||'None listed'),(x.prs??[]).map(pr).join(' ')]))+'<div class="pager"><span class="sub" role="status">'+(xs.length?(offset+1)+'–'+end+' of '+xs.length:'0 tasks')+'</span><button data-page="-1" '+(!offset?'disabled':'')+'>Previous</button><button data-page="1" '+(end>=xs.length?'disabled':'')+'>Next</button></div>';
}
function mapView(kind){
 const prefix=kind==='layers'?'L':'F';
 const rows=new Map(version.architecture.split('\n').filter(l=>l.startsWith('| '+prefix)).map(l=>{const cols=l.split('|').slice(1,-1).map(s=>s.trim());return [cols[0].split(' ')[0],cols.slice(1)];}));
 const tiles=t[kind].map(x=>{const related=t.tasks.filter(y=>y[kind]?.includes(x.id));return card(x.id+' · '+x.name,'<p>'+esc(rows.get(x.id)?.join(' · ')??'Source mapping unavailable.')+'</p><button data-filter="association" data-value="'+esc(x.id)+'">'+related.length+' mapped tasks</button>');}).join('');
 const modules=kind==='layers'?card('Application and Brain registries','<pre>'+esc(version.architecture.split('## Application registry')[1]?.split('## Flows')[0]?.replace(/^.*\n/,'').replaceAll('## ','')??'Registry evidence unavailable.')+'</pre>'):'';
 return '<p>'+a(source('ARCHITECTURE-FLOWS.md'),'Source anchors and conceptual flow diagram')+'</p><div class="tiles">'+tiles+'</div>'+modules;
}
function view(){
 switch(page){
 case 'versions':return '<section class="card"><h2>'+esc(version.title)+'</h2><p>'+pill(t.scope_state)+'</p>'+tbl(['Release','State','Dependencies','Exit criteria','Tasks'],t.releases.map(r=>[esc(r.id+' · '+r.title),pill(r.state),esc((r.depends_on??[]).join(', ')||'None listed')+'<br><small>'+esc(human(r.dependency_state))+'</small>',esc(r.exit),'<button data-filter="release" data-value="'+esc(r.id)+'">View tasks</button>']))+'</section>';
 case 'architecture':return mapView('layers');
 case 'flows':return mapView('flows');
 case 'tasks':return taskTable();
 case 'prs':{const entries=new Map();for(const x of t.tasks)for(const n of x.prs??[])entries.set(n,[...(entries.get(n)??[]),x]);return card('Tracker pull requests','<p>'+pr(data.pr.number)+' '+esc(data.pr.title)+' '+pill(data.pr.state)+'</p><p class="sub">Task states come from the tracker. Use GitHub to verify the current PR status.</p>'+tbl(['PR','Tasks','Recorded task state'],[...entries].map(([n,xs])=>[pr(n),xs.map(x=>taskBtn(x,x.id+' · '+x.title)).join('<br>'),[...new Set(xs.map(status))].map(pill).join(' ')])));}
 case 'testing':return card('Release acceptance checklist',tbl(['Gate','State','Evidence needed'],t.release_gates.map(g=>[esc(g.id+' · '+g.title),pill(g.state),esc(g.evidence_needed)]))+'<p><a href="#tasks">Open task-level test, review and acceptance evidence</a></p>');
 case 'deployments':return card('Production evidence','<p>Last reported commit <strong class="mono">'+esc(t.baseline.last_reported_production??'Unavailable')+'</strong> '+pill(t.baseline.last_reported_production?'reported':'unknown')+'</p><p>'+esc(t.baseline.production_evidence??'Deployment evidence unavailable.')+'</p><p>'+a(git+'/actions','GitHub Actions')+' · '+a(git+'/deployments','GitHub deployments')+'</p>'+tbl(['Deployment gate','State','Evidence needed'],t.release_gates.filter(g=>/deploy|backup|production|artifact/i.test(g.title)).map(g=>[esc(g.id+' · '+g.title),pill(g.state),esc(g.evidence_needed)])));
 case 'history':return card('Repository progress records','<p class="sub">Historical scope and credit are shown as recorded. '+a(source('progress-history.json'),'Open progress history')+'</p>'+tbl(['Date','Scope','Overall','PR-backed gate credit','Notes'],version.history.snapshots.map(s=>[esc(s.date),esc(human(s.scope_state)),pct(s.overall_percent??s.overall_v1_percent??null),pct(s.known_pr_gate_credit_percent??null)+' · '+esc(s.known_pr_tasks??'—')+' tasks',esc(s.notes)+'<br><small>'+esc(s.source)+'</small>'])));
 case 'knowledge':return card('Repository references','<div class="rows">'+docs.map(([f,n])=>line(esc(n),a(source(f),f))).join('')+['docs/ROADMAP.md','CLAUDE.md','AGENTS.md'].map(f=>line(esc(f),a(git+'/blob/HEAD/'+f,'Open on GitHub'))).join('')+'</div><h3 style="margin-top:18px">Scoring rules</h3><p>'+esc(t.scoring.rule)+'</p>');
 case 'continue':{const c=continuation();return '<div class="grid two">'+card('Next approved task',c.next?'<p>'+taskBtn(c.next,c.next.id+' · '+c.next.title)+'</p>':'<p><strong>No approved dependency-ready task verified.</strong></p><p class="muted">'+(live()?'The tracker requires approved scope, complete inventory and confirmed dependencies.':'Refresh GitHub to confirm the latest tracker evidence.')+'</p><h3>Verification and preparation</h3><p>'+esc(c.guidance)+'</p><ul>'+(t.next_action?.blockers??[]).map(s=>'<li>'+esc(s)+'</li>').join('')+'</ul>')+card('Claude instruction','<textarea id="prompt" readonly aria-label="Claude instruction">'+esc(prompt)+'</textarea><button class="primary" id="copy">Copy instruction</button> <span id="copy-status" role="status"></span>')+'</div>';}
 default:return dashboard();
 }
}
function render(){
 version=data.versions.find(v=>v.id===selected)??data.versions[0];selected=version.id;t=version.tracker;idx=new Map(t.tasks.map(x=>[x.id,x]));
 page=location.hash.slice(1).split('?')[0];if(!links.some(x=>x[0]===page))page='dashboard';
 $('#version').innerHTML=data.versions.map(v=>'<option value="'+esc(v.id)+'" '+(v.id===selected?'selected':'')+'>'+esc(v.title)+'</option>').join('');
 $('#nav').innerHTML='<small>WORKSPACE</small>'+links.map(([id,icon,name],i)=>(i===10?'<small>EXECUTION</small>':'')+'<a href="#'+id+'" '+(page===id?'aria-current="page"':'')+'><span aria-hidden="true">'+icon+'</span>'+name+'</a>').join('');
 const freshness=failed?'Refresh unavailable · showing retained evidence. '+failed:checkedAt?(live()?'GitHub checked ':'Stale · last GitHub check ')+new Date(checkedAt).toLocaleString():'Pinned GitHub baseline · live freshness unverified';
 if(page==='v2'){
   $('#main').innerHTML='<h1>'+esc(pageName())+'</h1>'+view();
   return;
 }
 $('#main').innerHTML='<h1>'+(page==='dashboard'?'Development overview':esc(pageName()))+'</h1><p class="muted">'+esc(version.title)+' · Repository evidence as of '+esc(t.as_of_date??'unknown')+'</p><div class="banner '+(!live()?'warn':'')+'"><span>'+esc(freshness)+'</span><span>Tracker '+pr(data.pr.number)+' · '+esc((version.sha||data.pr.head_sha).slice(0,8))+'</span></div>'+view()+'<footer>GitHub source of truth · '+a(git,repo)+'</footer>';
 if(page==='tasks')results();
}
function drill(id){
 const x=idx.get(id);if(!x)return;
 $('#detail-content').innerHTML='<p>'+pill(status(x))+'</p><h2>'+esc(x.id+' · '+x.title)+'</h2><p>Documented gate credit <strong>'+pct(score(x))+'</strong></p>'+bar(score(x),x.id+' gate credit')+tbl(['Gate','Weight','State','Evidence'],(t.scoring[x.gate_profile]??[]).map(g=>[esc(g.label),esc(g.weight),pill(x.gates?.[g.id]?.state??'unknown'),esc(x.gates?.[g.id]?.evidence??'Unavailable')]))+'<h3 style="margin-top:18px">Dependencies and blockers</h3><div class="actions">'+(x.depends_on??[]).map(d=>idx.has(d)?taskBtn(idx.get(d),d+' · '+status(idx.get(d))):esc(d+' unavailable')).join(' ')+'</div><ul>'+readiness(x).map(r=>'<li>'+esc(r)+'</li>').join('')+'</ul><h3>Acceptance criteria</h3><p>'+esc(x.acceptance)+'</p><h3>Next step</h3><p>'+esc(x.next)+'</p><p>'+esc(x.note)+'</p><p>'+[...(x.prs??[]).map(pr),...(x.issues??[]).map(n=>a(git+'/issues/'+encodeURIComponent(n),'Issue #'+n))].join(' · ')+'</p>';
 if(!$('#detail').open)$('#detail').showModal();
}
async function json(url,optional=false){const r=await fetch(url,{cache:'no-store',credentials:'omit',signal:AbortSignal.timeout(12000)});if(optional&&r.status===404)return null;if(!r.ok)throw Error(r.status===403||r.status===429?'GitHub access or rate limit.':'GitHub returned HTTP '+r.status+'.');return r.json();}
function raw(sha,path){return 'https://raw.githubusercontent.com/'+repo+'/'+sha+'/'+path;}
function valid(v){const x=v.tracker;return x?.schema_version===1&&x.repository===repo&&['tasks','releases','release_gates','layers','flows'].every(k=>Array.isArray(x[k]))&&x.scoring&&new Set(x.tasks.map(y=>y.id)).size===x.tasks.length&&Array.isArray(v.history?.snapshots)&&typeof v.architecture==='string';}
async function refresh(){
 if(loading)return;loading=true;$('#refresh').disabled=true;$('#refresh').textContent='Refreshing…';$('#sync').textContent='Refreshing GitHub evidence';
 try{
 const meta=await json(api+'/pulls/'+seed.pr.number);
 if(!/^[a-f0-9]{40}$/.test(meta.head?.sha)||meta.head?.repo?.full_name?.toLowerCase()!==repo)throw Error('Unexpected tracker source.');
 const main=await json(api+'/commits/HEAD');
 if(!/^[a-f0-9]{40}$/.test(main.sha))throw Error('Default branch unavailable.');
 const registry=await json(raw(main.sha,'docs/ai/devcenter/versions.json'),true);
 const entries=registry?.versions??[];
 if(!Array.isArray(entries)||entries.length>100||new Set(entries.map(v=>v.id)).size!==entries.length)throw Error('Invalid version registry.');
 const mainSource=meta.merged===true&&typeof meta.base?.ref==='string';
 const specs=new Map(seed.versions.map(v=>[v.id,{id:v.id,title:v.title,path:v.path,sha:mainSource?main.sha:meta.head.sha,sourceRef:mainSource?meta.base.ref:meta.head.ref??v.ref}]));
 for(const v of entries){
 if(!/^[a-z0-9][a-z0-9-]{0,63}$/.test(v.id)||typeof v.title!=='string'||!/^docs\/ai\/[a-zA-Z0-9_-]+(?:\/[a-zA-Z0-9_-]+)*$/.test(v.path)||!(/^[a-f0-9]{40}$/.test(v.sha)||v.sha===undefined))throw Error('Invalid version source.');
 specs.set(v.id,{id:v.id,title:v.title,path:v.path,sha:v.sha??main.sha,sourceRef:v.sha?'Pinned commit':main.commit?.url?meta.base?.ref??'Default branch':'Default branch'});
 }
 const versions=[];
 for(const v of specs.values()){
 const prefix=raw(v.sha,v.path+'/');
 const [tracker,history,architecture]=await Promise.all([json(prefix+'tracker.json'),json(prefix+'progress-history.json'),fetch(prefix+'ARCHITECTURE-FLOWS.md',{credentials:'omit',cache:'no-store',signal:AbortSignal.timeout(12000)}).then(r=>{if(!r.ok)throw Error('Architecture evidence unavailable.');return r.text();})]);
 const result={...v,tracker,history,architecture};if(!valid(result))throw Error('Version evidence failed validation.');
 versions.push(result);
 }
 data={pr:{number:meta.number,title:meta.title,state:meta.merged?'merged':meta.state,head_sha:meta.head.sha},versions:[...versions,...data.versions.filter(v=>!specs.has(v.id))]};
 checkedAt=new Date().toISOString();failed='';
 try{localStorage.setItem(cacheKey,JSON.stringify({data,checkedAt}));}catch{}
 $('#sync').textContent='GitHub refresh complete.';
 }catch(e){failed=e instanceof TypeError?'Network access to the public GitHub API is unavailable.':e.message;$('#sync').textContent='GitHub refresh unavailable.';}
 finally{loading=false;$('#refresh').disabled=false;$('#refresh').innerHTML='↻ &nbsp; Refresh GitHub';render();}
}
document.addEventListener('click',async e=>{
 const b=e.target.closest('button');if(!b)return;
 if(b.dataset.task)drill(b.dataset.task);
 if(b.dataset.page){offset+=Number(b.dataset.page)*30;results();}
 if(b.dataset.filter){filter={[b.dataset.filter]:b.dataset.value};offset=0;if(page==='tasks')render();else location.hash='tasks';}
 if(b.id==='menu'){const on=$('#sidebar').classList.toggle('expanded');b.setAttribute('aria-expanded',String(on));}
 if(b.id==='copy'){try{await navigator.clipboard.writeText(prompt);$('#copy-status').textContent='Copied';}catch{$('#prompt').select();$('#copy-status').textContent='Selected. Use your keyboard to copy.';}}
});
document.addEventListener('input',e=>{if(e.target.id==='search'){filter.q=e.target.value;offset=0;results();}});
document.addEventListener('change',e=>{if(['release','state','association'].includes(e.target.id)){filter[e.target.id]=e.target.value;offset=0;results();}});
$('#version').addEventListener('change',e=>{selected=e.target.value;offset=0;filter={};render();});
$('#refresh').addEventListener('click',refresh);
window.addEventListener('hashchange',()=>{$('#sidebar').classList.remove('expanded');$('#menu').setAttribute('aria-expanded','false');if(data)render();});
(async()=>{try{seed=await json('./baseline.json');const saved=restore();data=saved?.data?.versions?.length&&saved.data.versions.every(valid)?saved.data:seed;checkedAt=data===seed?null:saved.checkedAt;render();}catch{$('#main').textContent='The repository baseline is unavailable. Reload and try again.';$('#refresh').disabled=true;}})();
