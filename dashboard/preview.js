'use strict';
(()=>{
 const by=id=>document.getElementById(id), cameras=['c007','c006','c009'];
 let lastRun='',lastSeq=null,frames={};
 const fmt=(v,d=2)=>typeof v==='number'&&Number.isFinite(v)?v.toFixed(d):'—';
 function clear(){frames={};for(const c of cameras){const img=by('pv-img-'+c);img.hidden=true;img.removeAttribute('src');by('pv-empty-'+c).hidden=false;by('pv-meta-'+c).textContent='—';}by('pv-event').replaceChildren();by('pv-event-state').textContent='—';for(const c of cameras)by('pv-node-'+c).removeAttribute('class');for(const c of cameras.slice(1))by('pv-link-'+c).removeAttribute('class');}
 function eventRow(key,value){const dt=document.createElement('dt'),dd=document.createElement('dd');dt.textContent=key;dd.textContent=value??'—';by('pv-event').append(dt,dd);}
 function render(data){
  const changed=lastRun!==data.id;if(changed){clear();lastRun=data.id;lastSeq=null;}
  const rows=data.frames||{},count=Object.keys(rows).length;
  const stale=Object.values(rows).some(r=>typeof r.age_s==='number'&&r.age_s>5);
  const missing=count<cameras.length;
  const state=!count?'尚無可讀預覽':data.complete?'已完成 · 最後可用影格':stale?'影格暫未更新 · 非播放進度':missing?'部分影格尚未取得':'最新快照 · 非即時速度保證';
  by('pv-state').textContent=data.id+' · '+state;
  by('pv-state').className=!data.complete&&(stale||missing)?'warn':'muted';
  for(const c of cameras){
   const r=rows[c],meta=by('pv-meta-'+c);
   if(!r){meta.textContent=frames[c]!==undefined?'暫無新資料 · 保留上一影格':'等待影格';meta.className='warn';continue;}
   const img=by('pv-img-'+c);if(frames[c]!==r.at){img.src='data:image/jpeg;base64,'+r.jpeg_b64;frames[c]=r.at;}
   img.hidden=false;by('pv-empty-'+c).hidden=true;
   const old=typeof r.age_s==='number'&&r.age_s>5;
   meta.textContent=`影片 ${fmt(r.video_time)}s · L ${r.tracked} / G ${r.mapped} · ${data.complete?'最後可用影格':(old?'暫未更新 ':'更新於 ')+fmt(r.age_s,1)+' 秒前'}`;
   meta.className=!data.complete&&old?'warn':'muted';
  }
  const e=data.event;if(!e)return;
  const isNew=!changed&&lastSeq!==null&&lastSeq!==e.seq;
  if(lastSeq===e.seq&&!changed){by('pv-event-state').textContent=data.complete?'HISTORICAL':'LAST EVENT';if(data.complete)for(const c of cameras.slice(1))by('pv-link-'+c).classList.remove('pulse');return;}
  lastSeq=e.seq;by('pv-event').replaceChildren();by('pv-event-state').textContent=data.complete?'HISTORICAL':'LAST EVENT';
  eventRow('Video time',fmt(e.video_time)+' s');eventRow('Direction',`${e.source??'—'} → ${e.target??'—'}`);eventRow('Mode / outcome',`${String(e.mode??'—').toUpperCase()} / ${e.outcome??'—'}`);eventRow('Reason',e.reason);eventRow(e.outcome==='accepted'?'Global ID':'Proposed Global ID',e.global_id);eventRow('Re-ID executed at',(e.placement||[]).join(', ')||'未確認 / 未執行');eventRow('JSON body',e.payload_bytes==null?'—':e.payload_bytes+' B');eventRow('HTTP RTT',fmt(e.rtt_ms)+' ms');
  for(const c of cameras)by('pv-node-'+c).setAttribute('class',(e.placement||[]).includes(c)?'placement':'');
  for(const c of cameras.slice(1)){const link=by('pv-link-'+c);link.removeAttribute('class');if(e.target===c&&e.outcome==='accepted'){link.setAttribute('class','accepted');if(isNew&&!data.complete&&typeof e.age_s==='number'&&e.age_s<5){void link.getBoundingClientRect();link.setAttribute('class','accepted pulse');}}}
 }
 async function poll(){try{const id=by('runs').value;if(!id){clear();lastRun='';lastSeq=null;by('pv-state').className='muted';by('pv-state').textContent='等待實驗';return;}const r=await fetch('/api/preview?id='+encodeURIComponent(id),{cache:'no-store'});if(!r.ok)throw Error('HTTP '+r.status);const data=await r.json();if(by('runs').value===id)render(data);}catch(e){clear();lastRun='';lastSeq=null;by('pv-state').className='warn';by('pv-state').textContent='Preview unavailable: '+e.message;}finally{setTimeout(poll,850);}}
 by('runs').addEventListener('change',()=>{clear();lastRun='';lastSeq=null;by('pv-state').textContent='讀取預覽…';});poll();
})();
