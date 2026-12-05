import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {JSDOM} from 'jsdom';

// Opt-in "Stop Frigate completely" control (Frigate add-on hard stop).
const tick=()=>new Promise(resolve=>setTimeout(resolve,0));
const cams=[{camera_id:'front',entity_id:'camera.front',name:'Front',switches:[]},{camera_id:'garden',entity_id:'camera.garden',name:'Garden',switches:[]}];
const idle={available:true,allowed:true,unavailable_reason:null,addon:'ccab4aaf_frigate',addon_name:'Frigate',phase:'idle',active:false,problem:false,frigate_stopped:false,ends_at:null};

for(const sourcePath of ['ha-frigate-privacy.js','custom_components/ha_frigate_privacy/www/ha-frigate-privacy-card.js']){
 async function fixture({hardStop=idle,language='en',onCall}={}){
  const dom=new JSDOM('<html><body></body></html>',{runScripts:'dangerously',pretendToBeVisual:true,url:'http://localhost/'}),w=dom.window;
  w.eval(readFileSync(new URL('../'+sourcePath,import.meta.url),'utf8'));
  const c=w.document.createElement('ha-frigate-privacy');c.setConfig({show_support:false});w.document.body.append(c);
  const state={cameras:cams,paused:{},last_operations:{},schedules:[],recovery_ready:true,hard_stop:hardStop};
  const calls=[];
  const hass={language,user:{id:'owner',is_admin:true},connection:{connected:true},config:{time_zone:'UTC'},states:{},callWS:async msg=>{
   calls.push(msg);
   if(onCall){const answer=await onCall(msg,state);if(answer!==undefined)return answer;}
   return state;
  }};
  c.hass=hass;await tick();await tick();
  return {w,c,state,calls,r:c.shadowRoot,close(){c.remove();w.close();}};
 }

 for(const [label,hardStop] of [['absent',null],['Docker or Core install',{...idle,available:false,allowed:false,unavailable_reason:'not_supervisor',addon:null,addon_name:null}],['opt-in off',{...idle,allowed:false,unavailable_reason:'disabled'}]])
  test(`${sourcePath}: hard stop control is hidden when ${label}`,async()=>{
   const f=await fixture({hardStop});try{
    assert.ok(f.r.querySelector('[data-quick-all]'),'card rendered');
    assert.equal(f.r.querySelector('[data-hard-stop]'),null);
    assert.equal(f.r.querySelector('[data-hard-stop-minutes]'),null);
    assert.ok(f.calls.every(msg=>msg.type==='ha_frigate_privacy/get_state'));
   }finally{f.close();}
  });

 test(sourcePath+': stopping Frigate asks for confirmation that lists the consequences',async()=>{
  const f=await fixture({onCall:(msg,state)=>{
   if(msg.type.endsWith('/stop_frigate')){state.hard_stop={...idle,phase:'stopped',active:true,frigate_stopped:true,ends_at:new Date(Date.now()+30*60000).toISOString()};return {ok:true,phase:'stopped',hard_stop:state.hard_stop};}
  }});try{
   const box=f.r.querySelector('[data-hard-stop]'),quick=f.r.querySelector('[data-quick-all]');
   assert.ok(box,'shown when available and allowed');
   assert.equal(box.previousElementSibling,quick,'placed right after Privacy for all, as its own block');
   assert.deepEqual([...box.querySelectorAll('[data-hard-stop-minutes]')].map(b=>b.textContent),['15 min','30 min','1 h','Until started']);
   f.r.querySelector('[data-hard-stop-minutes="30"]').click();await tick();
   assert.ok(!f.calls.some(msg=>msg.type.endsWith('/stop_frigate')),'no request before confirmation');
   let dialog=f.r.querySelector('[data-hard-stop-confirm]');
   assert.ok(dialog&&dialog.hasAttribute('open'),'confirmation dialog is open');
   const text=dialog.textContent;
   for(const fragment of [/all cameras/i,/recording/i,/detection/i,/notifications/i,/live view/i,/Frigate UI is unavailable/,/go2rtc restream/,/audio/,/camera’s own app or stream is not affected/,/after 30 min/])assert.match(text,fragment);
   f.r.querySelector('[data-hard-stop-cancel]').click();await tick();
   assert.equal(f.r.querySelector('[data-hard-stop-confirm]'),null,'cancel closes without a request');
   assert.ok(!f.calls.some(msg=>msg.type.endsWith('/stop_frigate')));
   f.r.querySelector('[data-hard-stop-minutes="30"]').click();await tick();
   f.r.querySelector('[data-hard-stop-accept]').click();await tick();await tick();await tick();
   const sent=f.calls.filter(msg=>msg.type==='ha_frigate_privacy/stop_frigate');
   assert.equal(sent.length,1);assert.equal(sent[0].duration_minutes,30);
   const banner=f.r.querySelector('[data-hard-stop="stopped"]');
   assert.ok(banner,'confirmed stop shows the active banner');
   assert.match(banner.textContent,/Frigate stopped by Frigate Privacy/);
  }finally{f.close();}
 });

 test(sourcePath+': "Until started" sends no duration and says Frigate stays stopped',async()=>{
  const f=await fixture({onCall:msg=>msg.type.endsWith('/stop_frigate')?{ok:false,phase:'stop_failed'}:undefined});try{
   f.r.querySelector('[data-hard-stop-minutes="0"]').click();await tick();
   assert.match(f.r.querySelector('[data-hard-stop-duration]').textContent,/stays stopped until you start it/);
   f.r.querySelector('[data-hard-stop-accept]').click();await tick();await tick();await tick();
   const sent=f.calls.filter(msg=>msg.type==='ha_frigate_privacy/stop_frigate');
   assert.equal(sent.length,1);assert.equal('duration_minutes' in sent[0],false);
   assert.match(f.r.querySelector('.toast').textContent,/not confirmed/,'an unconfirmed stop is never reported as success');
  }finally{f.close();}
 });

 test(sourcePath+': active banner shows remaining time, blocks camera controls and starts Frigate',async()=>{
  const endsAt=new Date(Date.now()+90*60000).toISOString();
  const f=await fixture({hardStop:{...idle,phase:'stopped',active:true,frigate_stopped:true,ends_at:endsAt},onCall:(msg,state)=>{
   if(msg.type.endsWith('/start_frigate')){state.hard_stop={...idle,started_at:new Date().toISOString()};return {ok:true,phase:'idle'};}
  }});try{
   const banner=f.r.querySelector('[data-hard-stop="stopped"]');
   assert.ok(banner);
   assert.match(banner.textContent,/Frigate stopped by Frigate Privacy/);
   assert.match(banner.querySelector('[data-hard-stop-countdown]').textContent,/^Starts again in 1 h 30 min$/);
   assert.equal(f.r.querySelector('[data-hard-stop-minutes]'),null,'no second stop while active');
   assert.ok([...f.r.querySelectorAll('[data-quick-all-minutes]')].every(b=>b.disabled),'Privacy for all waits for Frigate');
   const perCamera=[...f.r.querySelectorAll('[data-quick-camera]')];
   assert.ok(perCamera.length>0&&perCamera.every(b=>b.disabled),'camera privacy buttons wait for Frigate');
   const pauseCustom=f.r.querySelector('[data-action="pause-custom"]');
   assert.ok(!pauseCustom||pauseCustom.disabled,'Enable privacy waits for Frigate');
   const previews=[...f.r.querySelectorAll('[data-preview-camera]')];
   assert.ok(previews.length>0&&previews.every(b=>b.disabled),'live preview waits for Frigate');
   assert.match(f.r.querySelector('.status-pill').textContent,/Frigate stopped by Frigate Privacy/);
   const start=banner.querySelector('[data-action="start-frigate"]');
   assert.equal(start.disabled,false);
   start.click();await tick();await tick();await tick();
   assert.equal(f.calls.filter(msg=>msg.type==='ha_frigate_privacy/start_frigate').length,1);
   assert.ok(f.r.querySelector('[data-hard-stop="idle"]'),'back to the stop control after a confirmed start');
   assert.ok([...f.r.querySelectorAll('[data-quick-camera]')].some(b=>!b.disabled),'camera privacy buttons are back after Frigate starts');
   assert.match(f.r.querySelector('.toast').textContent,/confirmed that Frigate started/);
  }finally{f.close();}
 });

 test(sourcePath+': unconfirmed start is a problem banner with a retry; Polish strings',async()=>{
  const f=await fixture({language:'pl',hardStop:{...idle,phase:'start_failed',active:true,problem:true}});try{
   const banner=f.r.querySelector('[data-hard-stop="start_failed"]');
   assert.ok(banner&&banner.classList.contains('problem'));
   assert.match(banner.textContent,/Nie potwierdzono uruchomienia Frigate/);
   assert.equal(banner.querySelector('[data-action="start-frigate"]').textContent,'Uruchom Frigate');
   const stopping=await fixture({language:'pl',hardStop:{...idle,phase:'stopping',active:true,frigate_stopped:true}});
   try{assert.ok(stopping.r.querySelector('[data-action="start-frigate"]').disabled,'no start while a stop is still being confirmed');}finally{stopping.close();}
  }finally{f.close();}
 });

 test(sourcePath+': per-camera refusal during a hard stop is explained',async()=>{
  const source=readFileSync(new URL('../'+sourcePath,import.meta.url),'utf8');
  assert.match(source,/frigate_hard_stopped:\['Frigate was stopped by Frigate Privacy/);
  assert.match(source,/\.card \.hard-stop\{[^}]*min-height:132px/,'space is reserved so idle and active states do not jump');
  assert.match(source,/\.card \.hard-stop-title\{[^}]*overflow-wrap:break-word/);
 });
}
