'use strict';
// Separate selection topology: never overwrite resource/preview link states.
window.cameraSelectionView = (() => {
 const by = id => document.getElementById(id);
 const show = (id, value) => { by(id).textContent = value == null ? '—' : String(value); };
 const list = v => Array.isArray(v) ? (v.join(', ') || 'None') : '—';
 const pct = (a,b) => typeof a==='number' && typeof b==='number' && b>0 ? (100*a/b).toFixed(2)+'%' : '—';
 const number = v => typeof v==='number' ? v.toLocaleString('en-US') : '—';
 const seconds = v => typeof v==='number' && Number.isFinite(v) ? v.toFixed(3) : '—';
 let currentRun=null, lastResult=null;
 const rows = (id, values, columns) => {
  const body=by(id); body.replaceChildren();
  if(!values.length){const tr=document.createElement('tr'),td=document.createElement('td');td.colSpan=columns;td.textContent='尚無資料';tr.append(td);body.append(tr);return;}
  for(const valuesRow of values){const tr=document.createElement('tr');for(const v of valuesRow){const td=document.createElement('td');td.textContent=v??'—';tr.append(td);}body.append(tr);}
 };
 function link(camera, e, mode){
  const line=by('cs-link-'+camera), label=by('cs-route-'+camera);
  let state='—', color='#64748b', dash='5 4';
  if(e && e.candidate_targets.includes(camera)){
   const attempted=e.attempted_targets.includes(camera), recommended=e.recommended_targets.includes(camera), accepted=e.accepted_targets.includes(camera), transmitted=e.transmitted_targets.includes(camera);
   if(!attempted){state='FILTERED';color='#e6a15c';}
   else if(mode==='shadow'&&!recommended){state='SHADOW EXCLUDE · '+(accepted?'ACCEPTED':transmitted?'SENT':'ATTEMPT');color='#e6a15c';dash='none';}
   else{state=accepted?'ACCEPTED':transmitted?'SENT · NOT ACCEPTED':'ATTEMPT · NO TX';color=accepted?'#65c3af':'#9aaab4';dash='none';}
  }else if(e){state='NOT CANDIDATE';}
  line.setAttribute('stroke',color);line.setAttribute('stroke-dasharray',dash);label.textContent=state;label.setAttribute('fill',color);
 }
 function render(r){
  if((r?.id??null)!==currentRun){currentRun=r?.id??null;by('cs-focus').value='latest';by('cs-filter').value='all';}
  lastResult=r;
  const v=r?.camera_selection_view, mode=v?.mode, m=v?.model||{}, ctx=v?.context||{}, c=v?.counts||{};
  const e=(by('cs-focus').value==='narrowed'?v?.recent_narrowed:v?.recent)?.[0];
  const filtered=by('cs-filter').value;
  const recent=filtered==='narrowed'?v?.recent_narrowed:filtered==='fallback'?v?.recent_fallback:v?.recent;
  show('cs-run',r ? r.id+' · '+(r.status==='complete'?'HISTORICAL':'PARTIAL / latest logged') : '尚未選擇 Run');
  show('cs-mode',mode?.toUpperCase());
  const modelPath=m.model_path||'';
  const modelParts=modelPath.replaceAll('\\','/').split('/');
  show('cs-model',modelPath?(modelParts.at(-2)||modelParts.at(-1)):(mode==='broadcast'?'Not used':'—'));
  by('cs-model').title=modelPath;
  show('cs-compat',m.model_compatible===true?'COMPATIBLE':m.model_compatible===false?'INCOMPATIBLE · Broadcast fallback':mode==='broadcast'?'Not required':'—');
  show('cs-error',m.model_error || '—'); show('cs-hash',m.model_sha256?m.model_sha256.slice(0,12)+'…':null);by('cs-hash').title=m.model_sha256||'';show('cs-offset',ctx.manual_offsets_s?.c007);show('cs-policy',m.policy?.version);
  for(const k of ['decisions','candidate_attempts','narrowed_decisions','filtered_attempts','attempts','transmissions','http_body_bytes','potential_skips','potential_body_bytes'])show('cs-'+k,number(c[k]));
  show('cs-reduction',mode==='active'?pct(c.filtered_attempts,c.candidate_attempts):mode==='shadow'?pct(c.potential_skips,c.candidate_attempts):'—');
  show('cs-reduction-label',mode==='active'?'Actual dispatch filtering / candidates':mode==='shadow'?'Potential attempt reduction / candidates':'Dispatch reduction');
  by('cs-shadow-panel').hidden=mode!=='shadow';
  show('cs-shadow-pct',mode==='shadow'&&v.complete_groups?pct(c.potential_body_bytes,c.http_body_bytes):'—');
  const message=(v?.warnings||[]).join(' / ');show('cs-warning',message || (mode==='broadcast'?'Broadcast 不產生 Selector 決策事件。':mode==='legacy/unknown'?'舊版 Run：無 Camera Selection metadata。':'—'));
  show('cs-time',e ? `${seconds(e.global_time)} s · frame ${e.frame_id} · L${e.local_id}`:null);
  for(const key of ['candidate_targets','recommended_targets','actual_targets','transmitted_targets','accepted_targets'])show('cs-'+key,list(e?.[key]));
  show('cs-reason',e?.fallback_reason||e?.reason);show('cs-geometry',e?`${e.current_zone??'—'} / ${e.direction??'—'} / exit proxy: ${e.exit_proxy?'yes':'no'}`:null);
  for(const camera of ['c006','c009'])link(camera,e,mode);
  rows('cs-fallbacks',Object.entries(v?.fallback_reasons||{}).sort((a,b)=>b[1]-a[1]),2);
  rows('cs-recommendations',Object.entries(v?.recommendations||{}),2);
  rows('cs-targets',Object.entries(v?.per_target||{}).map(([camera,p])=>[camera,number(p.attempts??0),number(p.transmissions??0),number(p.http_body_bytes??0),mode==='active'?number(p.filtered_attempts??0):mode==='shadow'?number(p.potential_skips??0):'—']),5);
  const evidence=[];for(const [level,targets] of Object.entries(e?.evidence||{}))for(const [camera,s] of Object.entries(targets))evidence.push([level,camera,s.eligible_source_ids??'—',s.observed_arrivals??'—',pct(s.observed_arrivals,s.eligible_source_ids)]);
  rows('cs-evidence',evidence,5);
  rows('cs-recent',(recent||[]).map(x=>[seconds(x.global_time),x.local_id,list(x.recommended_targets),list(x.actual_targets),list(x.transmitted_targets),x.fallback_reason||x.reason]),6);
 }
 async function models(){
  const select=by('ctl-camera-model'), old=select.value;
  try{const response=await fetch('/api/camera-models',{cache:'no-store'});if(!response.ok)throw Error('HTTP '+response.status);const data=await response.json();
   const choices=data.models.length?data.models:[data.default];select.replaceChildren(...choices.map(id=>{const o=document.createElement('option');o.value=id;o.textContent=id;return o;}));select.value=choices.includes(old)?old:choices.includes(data.default)?data.default:choices[0];
   show('ctl-model-status',data.models.length?'模型檔案已列出；執行時檢查相容性。':'未找到模型；Shadow / Active 或 Predictive 排程啟動會被拒絕。');
  }catch(e){show('ctl-model-status','模型列表讀取失敗：'+e.message);}
 }
 by('cs-focus').addEventListener('change',()=>render(lastResult));
 by('cs-filter').addEventListener('change',()=>render(lastResult));
 by('ctl-model-refresh').addEventListener('click',models); models();
 return {render,clear:()=>render(null)};
})();
