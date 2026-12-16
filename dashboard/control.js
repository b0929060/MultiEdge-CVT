'use strict';
(()=>{
 const by=id=>document.getElementById(id), value=id=>by(id).value, num=id=>Number(value(id));
 let busy=false,running=false;
 const buttons=()=>{for(const id of ['ctl-apply','ctl-clear','ctl-run'])by(id).disabled=busy||running;by('ctl-show').disabled=busy;by('ctl-stop').disabled=busy||!running||by('ctl-state').textContent==='STOPPING';for(const id of ['ctl-camera-selection','ctl-offset7','ctl-model-refresh','ctl-handoff-schedule'])by(id).disabled=busy||running;by('ctl-camera-model').disabled=busy||running||(value('ctl-camera-selection')==='broadcast'&&value('ctl-handoff-schedule')==='fixed');by('ctl-predictive-policy').disabled=busy||running||value('ctl-handoff-schedule')==='fixed';};
 const message=(text,error=false)=>{by('ctl-message').textContent=text;by('ctl-message').className=error?'bad':'muted';};
 async function call(path,data){const opts=data===undefined?{cache:'no-store'}:{method:'POST',headers:{'Content-Type':'application/json','X-MultiEdge-Control':'1'},body:JSON.stringify(data)};const r=await fetch('/api/control/'+path,opts);const result=await r.json();if(!r.ok)throw Error(result.error||'HTTP '+r.status);return result;}
 function display(s){running=['running','stopping'].includes(s.state);by('ctl-state').textContent=s.state.toUpperCase();by('ctl-output').textContent=s.output||'尚無執行輸出';const j=s.job;by('ctl-job').textContent=j?`${j.id} | ${j.start}–${j.end}s | ${j.camera_selection??'broadcast'} | ${j.handoff_schedule??'fixed'} / ${j.predictive_policy??'v1'} | offset7: ${j.offset7??'—'} | c007 egress: ${j.configured_bandwidth_mbps??'unknown'} Mbps | exit: ${s.exit_code??'—'}`:'尚未啟動。';buttons();}
 async function perform(fn){if(busy)return;busy=true;buttons();message('處理中…');try{await fn();message('完成');}catch(e){message(e.message,true);}finally{busy=false;buttons();}}
 const network=async(action)=>{const r=await call('network',{action,edge:value('ctl-edge'),rate_mbps:num('ctl-rate'),delay_ms:num('ctl-delay'),loss_pct:num('ctl-loss')});by('ctl-network').textContent=r.output;};
 by('net-form').addEventListener('submit',e=>{e.preventDefault();perform(()=>network('set'));});
 by('ctl-show').addEventListener('click',()=>perform(()=>network('show')));
 by('ctl-clear').addEventListener('click',()=>perform(()=>network('clear')));
 by('track-form').addEventListener('submit',e=>{e.preventDefault();perform(async()=>display(await call('start',{start:num('ctl-start'),end:num('ctl-end'),interval:num('ctl-interval'),target:value('ctl-target'),benchmark:by('ctl-bench').checked,web_preview:by('ctl-preview').checked,offset7:num('ctl-offset7'),camera_selection:value('ctl-camera-selection'),camera_model:value('ctl-camera-model'),handoff_schedule:value('ctl-handoff-schedule'),predictive_policy:value('ctl-handoff-schedule')==='fixed'?'v1':value('ctl-predictive-policy')})));});
 by('ctl-stop').addEventListener('click',()=>perform(async()=>{display(await call('stop',{}));}));
 async function poll(){try{if(!busy)display(await call('status'));}catch(e){message('狀態讀取失敗：'+e.message,true);}finally{setTimeout(poll,2000);}}
 by('ctl-camera-selection').addEventListener('change',buttons);by('ctl-handoff-schedule').addEventListener('change',buttons);buttons();
 poll();
})();
