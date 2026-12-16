'use strict';
window.predictiveView=(()=>{
 const by=id=>document.getElementById(id), show=(id,v)=>{by(id).textContent=v==null?'—':String(v);};
 const fmt=v=>typeof v==='number'&&Number.isFinite(v)?v.toLocaleString('en-US'):'—';
 const sec=v=>typeof v==='number'&&Number.isFinite(v)?v.toFixed(3):'—';
 const flag=v=>v===true?'ON':v===false?'OFF':'Unknown';
 const targets=['c006','c009'];
 const rows=(id,values,n)=>{const b=by(id);b.replaceChildren();if(!values.length){const tr=document.createElement('tr'),td=document.createElement('td');td.colSpan=n;td.textContent='尚無資料';tr.append(td);b.append(tr);return;}for(const a of values){const tr=document.createElement('tr');for(const v of a){const td=document.createElement('td');td.textContent=v??'—';tr.append(td);}b.append(tr);}};
 let current=null,last=null;
 function render(r){
  if((r?.id??null)!==current){current=r?.id??null;by('ph-filter').value='all';}last=r;
  const v=r?.predictive_view||{},c=v.counts||{},p=v.performance||{},mode=v.mode;
  show('ph-run',r?`${r.id} · ${r.status==='complete'?'HISTORICAL':'PARTIAL / logged only'}`:'尚未選擇 Run');
  show('ph-mode',mode);show('ph-policy',v.policy);show('ph-model',v.model_compatible===true?'COMPATIBLE':v.model_compatible===false?'INCOMPATIBLE · fallback':null);show('ph-model-error',v.model_error);show('ph-freshness',v.freshness_semantics);
  show('ph-warning',(v.warnings||[]).join(' / ')||(mode==='fixed'?'Fixed 不產生 Predictive 決策。':mode==='legacy/unknown'?'舊版紀錄未提供排程 metadata。':'—'));
  for(const k of ['evaluated','recommended_gates','actual_gates','skip_refresh','predictive_share','periodic_fallback'])show('ph-'+k,fmt(c[k]));
  show('ph-groups',fmt(v.groups));show('ph-reuse-setting',flag(v.source_reuse_enabled));show('ph-cache-setting',flag(v.resource_cache_enabled));
  for(const k of ['source_reid_calls','source_reuse_hits','resource_fetch_calls','resource_cache_hits','http_body_bytes','attempts','transmissions','accepted'])show('ph-'+k,fmt(p[k]));
  show('ph-target-reid',fmt(r?.summary?.target_local_reid_calls));
  rows('ph-reasons',Object.entries(v.reasons||{}).sort((a,b)=>b[1]-a[1]),2);
  rows('ph-targets',Object.entries(v.per_target||{}).map(([k,x])=>[k,fmt(x.attempts),fmt(x.transmissions),fmt(x.accepted),fmt(x.source_reid_calls),fmt(x.source_reuse_hits),fmt(x.http_body_bytes)]),7);
  const recent=v.recent?.[by('ph-filter').value]||[];
  const ack=(e,t)=>{const a=e.acks?.[t];return a?`${a.outcome} / ${a.mode??'—'}${a.transmitted?' · TX':' · no TX'}`:!e.candidate_targets.includes(t)?'Not candidate':e.actual_gate?'Pending / missing':'No dispatch';};
  const fresh=(e,t)=>{const f=e.freshness?.[t]||{};const a=mode==='shadow'?f.virtual_accepted_time:f.actual_accepted_time;return `${f.fresh_proxy===true?'Fresh proxy':f.fresh_proxy===false?'Stale proxy':'Unknown'} · prior ACK ${sec(a)} s`;};
  rows('ph-recent',recent.map(e=>[sec(e.global_time),e.local_id,e.decision,e.reason,e.candidate_targets.join(', '),e.recommended_gate?'YES':'NO',e.actual_gate?'YES':'NO',...targets.map(t=>ack(e,t)),...targets.map(t=>fresh(e,t))]),11);
  const h=r?.predictive_config;show('ph-config-source',h?.source||'此 Run 無已保存的 compiled-model 報告');
  rows('ph-config',Object.entries(h?.cameras||{}).map(([k,x])=>[k,x.profile,x.threads,x.streams,x.precision,x.version]),6);
 }
 by('ph-filter').addEventListener('change',()=>render(last));
 const button=by('ph-deploy-refresh');
 button.addEventListener('click',async()=>{button.disabled=true;show('ph-deploy-status','讀取目前容器…');rows('ph-deploy',[],7);try{const res=await fetch('/api/deployment',{cache:'no-store'});const x=await res.json();if(!res.ok)throw Error(x.error||'HTTP '+res.status);show('ph-deploy-status',`目前容器最後一次編譯紀錄（非歷史 Run） · Dashboard Host source reuse: ${x.host_source_reuse}`);rows('ph-deploy',Object.entries(x.cameras).map(([k,z])=>[k,z.env?.MULTIEDGE_OV_PROFILE,z.compiled?`${z.compiled.threads} / ${z.compiled.streams}`:'未取得',z.env?.MULTIEDGE_RESOURCE_CACHE,z.env?.MULTIEDGE_RPC_KEEPALIVE,z.env?.MULTIEDGE_RPC_DIAGNOSTICS,z.error||'—']),7);}catch(e){show('ph-deploy-status',e.message);}finally{button.disabled=false;}});
 return {render,clear:()=>render(null)};
})();
