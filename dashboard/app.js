'use strict';
const $=id=>document.getElementById(id), cams=['c007','c006','c009'];
const n=(v,d=2)=>typeof v==='number'&&Number.isFinite(v)?v.toFixed(d):'—';
const val=v=>v===null||v===undefined?'—':String(v);
function el(tag,txt,cls){const x=document.createElement(tag);if(txt!==undefined)x.textContent=val(txt);if(cls)x.className=cls;return x;}
function table(id,rows){const body=$(id);if(!rows.length){const tr=el('tr',undefined,'empty'),td=el('td','尚無資料');td.colSpan=body.closest('table').querySelectorAll('th').length;tr.append(td);body.replaceChildren(tr);return;}body.replaceChildren(...rows.map(row=>{const tr=el('tr');for(const v of row)tr.append(el('td',v));return tr;}));}
function pair(parent,key,value){const r=el('div',undefined,'metric');r.append(el('span',key,'muted'),el('strong',value));parent.append(r);}
function bar(parent,value,cls=''){if(typeof value!=='number'||!Number.isFinite(value))return;const p=el('progress',undefined,'bar '+cls);p.max=100;p.value=Math.min(100,Math.max(0,value));parent.append(p);}
async function api(path){const res=await fetch(path,{cache:'no-store'});if(!res.ok)throw Error('HTTP '+res.status);return res.json();}
function renderTopologyStatus(c,status){$('top-'+c).textContent=status;$('box-'+c).setAttribute('class',status.toLowerCase());}
function renderNodes(data){const cards=[],links=[];let online=0,ready=0;
 for(const c of cams){const r=data.nodes[c]||{},s=r.snapshot||{},g=s.container||{},w=s.reid||{},card=el('article',undefined,'node');
 const fresh=r.reachable&&s.stale===false;const status=!r.reachable?'OFFLINE':!fresh?'STALE':w.model_ready===false?'COLD':w.model_ready===true?'ONLINE':'UNKNOWN';if(fresh)online++;if(status==='ONLINE')ready++;
 const head=el('div',undefined,'nodehead');head.append(el('strong',c),el('span',status,status==='ONLINE'?'ok':status==='OFFLINE'?'bad':'warn'));card.append(head);renderTopologyStatus(c,status);
 if(!fresh){card.append(el('p',r.reachable?'監控快照已過期，暫不顯示負載。':r.error||'Resource API unavailable','muted'));}else{
 pair(card,'CPU / quota',`${n(g.cpu_quota_percent)} % / ${val(g.cpu_quota_cores)} core`);bar(card,g.cpu_quota_percent);
 pair(card,'Memory',`${n(typeof g.memory_current_bytes==='number'?g.memory_current_bytes/1048576:null)} / ${n(typeof g.memory_limit_bytes==='number'?g.memory_limit_bytes/1048576:null,0)} MiB`);bar(card,g.memory_limit_percent);
 pair(card,'Model ready',w.model_ready===true?'YES':w.model_ready===false?'NO · auto warm-up':'—');pair(card,'Queue / Active',`${val(w.queue_depth)} / ${val(w.active_inference)}`);pair(card,'Completed / Failed',`${val(w.completed)} / ${val(w.failed)}`);pair(card,'Last inference',n(w.last_inference_ms)+' ms');pair(card,'Sample age',n(s.sample_age_s)+' s');}
 cards.push(card);for(const t of cams.filter(x=>x!==c)){const p=(s.peers||{})[t]||{};const usable=fresh&&p.stale===false;links.push([c+' → '+t,usable&&p.http_healthy===true?n(p.http_probe_latency_ms)+' ms':'—',!usable?'UNKNOWN':p.http_healthy===true?'OK':p.http_healthy===false?'DOWN':'UNKNOWN']);}}
 $('nodes').replaceChildren(...cards);table('links',links);$('clock').textContent='Updated '+new Date(data.at).toLocaleTimeString();$('system-health').textContent=`${online}/3 ONLINE · ${ready}/3 READY`;$('system-health').className='system-health '+(ready===3?'ok':'warn');}
let selected='';
const stateLabel=s=>s==='complete'?'完成':s==='partial'?'未完成 / 執行中':'無實驗資料';
function clearRun(){window.cameraSelectionView.clear();window.predictiveView.clear();for(const id of ['stats','modes'])$(id).replaceChildren();for(const id of ['traffic','events','mapping'])table(id,[]);}
function renderList(runs){const old=selected;const select=$('runs');const newest=runs.find(r=>r.status!=='empty')||runs[0];
 selected=$('follow').checked?(newest?.id||''):(runs.some(r=>r.id===old)?old:(newest?.id||''));
 select.replaceChildren(...(runs.length?runs.map(r=>{const o=el('option',r.id+' · '+stateLabel(r.status)+' · '+(r.summary?.camera_selection?.mode??'—')+' · '+(r.summary?.handoff_schedule?.mode??'legacy/unknown'));o.value=r.id;return o;}):[el('option','No runs')]));select.value=selected;if(selected!==old)clearRun();
 table('compare',runs.map(r=>{const s=r.summary;if(!s)return[r.id,stateLabel(r.status),'—','—','—','—','—','—','—','—','—','—'];return[r.id,stateLabel(r.status),s.camera_selection?.mode??'legacy/unknown',(s.handoff_schedule?.mode??'legacy/unknown')+' / '+(s.handoff_schedule?.policy?.version??'—'),s.handoff_attempts??0,s.mode_float32??0,s.mode_int8??0,s.mode_jpeg??0,s.matched??0,s.unmatched??0,s.unique_target_assignments??'—',n(s.adapter_wall_s)];}));}
function renderRun(r){window.cameraSelectionView.render(r);window.predictiveView.render(r);const settings=r.settings||{};if(r.status==='empty'){clearRun();$('run-state').textContent=r.id+' | 無實驗資料：未完成啟動，或尚未寫入第一筆紀錄。';return;}
 const s=r.summary||r.partial_counts||{},total=s.handoff_attempts??0,matched=s.matched??0,unmatched=s.unmatched??0,attempts=matched+unmatched;
 const span=typeof settings.start_s==='number'&&typeof settings.end_s==='number'?` | ${settings.start_s}–${settings.end_s} s`:'';
 $('run-state').textContent=stateLabel(r.status)+' | '+r.id+span+' | Configured bandwidth: '+(settings.bandwidth_mbps==null?'unknown':settings.bandwidth_mbps+' Mbps')+' | '+r.records+' records'+((r.warnings||[]).length?' | '+r.warnings.join(' / '):'')+(s.timing_scope==='after_preflight'?' | Elapsed excludes warm-up':'');
 $('stats').replaceChildren(...[['Handoff',total],['Accepted',s.outcome_accepted??0],['Matched requests',matched],['Match rate (not accuracy)',attempts?n(matched/attempts*100)+'%':'—'],['Unique assignments',s.unique_target_assignments??'—']].map(([k,v])=>{const a=el('div',undefined,'stat');a.append(el('span',k,'muted'),el('b',v));return a;}));
 const mbox=$('modes');mbox.replaceChildren();for(const m of ['float32','int8','jpeg','defer']){const count=s['mode_'+m]??0;pair(mbox,m.toUpperCase(),count+' / '+total);bar(mbox,total?100*count/total:0,'mode-'+m);}
 table('traffic',Object.entries(r.traffic).map(([m,t])=>[m.toUpperCase(),t.payload_bytes==null?'—':val(t.payload_bytes)+' B',t.mean_rtt_ms==null?'—':n(t.mean_rtt_ms)+' ms ('+t.rtt_samples+')']));
 table('events',r.recent.map(e=>[n(e.time),val(e.camera)+' / '+val(e.local_id),e.target,e.mode||e.kind,e.reason||e.global_id,e.outcome,e.bytes,e.rtt_ms==null?'—':n(e.rtt_ms)]));
 table('mapping',r.mappings.map(m=>[m.camera,m.local_id,m.global_id,n(m.similarity==null||m.similarity===''?null:Number(m.similarity),4),n(m.assigned_time==null||m.assigned_time===''?null:Number(m.assigned_time))]));}
async function refreshResources(){try{renderNodes(await api('/api/resources'));}catch(e){$('clock').textContent='Resource refresh failed: '+e.message;$('system-health').textContent='UNKNOWN';$('system-health').className='system-health warn';$('nodes').replaceChildren(el('p','Live data unavailable; retrying.','empty'));table('links',[]);for(const c of cams)renderTopologyStatus(c,'UNKNOWN');}finally{setTimeout(refreshResources,2000);}}
async function refreshRuns(){try{const r=await api('/api/runs');renderList(r.runs);const id=selected;if(id){const data=await api('/api/run?id='+encodeURIComponent(id));if(selected===id)renderRun(data);}else{clearRun();$('run-state').textContent='No adaptive_tracking runs found.';}}catch(e){clearRun();$('run-state').textContent='Experiment refresh failed: '+e.message;}finally{setTimeout(refreshRuns,3000);}}
$('runs').addEventListener('change',()=>{$('follow').checked=false;selected=$('runs').value;$('run-state').textContent='Loading '+selected;clearRun();});refreshResources();refreshRuns();
