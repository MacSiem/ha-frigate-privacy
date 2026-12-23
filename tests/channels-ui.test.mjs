import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {JSDOM} from 'jsdom';
const tick=()=>new Promise(resolve=>setTimeout(resolve,0));
const channels={object_descriptions:{status:'supported',reason:null,via:'mqtt',state:'off'},review_descriptions:{status:'supported',reason:null,via:'switch',state:'on'},birdseye:{status:'unsupported',reason:'mqtt_unavailable',via:null,state:null},notifications:{status:'supported',reason:null,via:'mqtt',state:null},audio_transcription:{status:'unknown',reason:'frigate_config_unavailable',via:null,state:null}};
const camera={camera_id:'front',entity_id:'camera.front',name:'Front',camera_state:'off',feature_scopes:['recordings','camera'],switches:[{suffix:'_recordings',state:'off'}],channels};
const record={active:true,phase:'paused',stream_type:'all',source:'manual',started_at:'2026-12-04T10:00:00Z',ends_at:'2099-12-04T10:30:00Z',
 target_outcomes:{'camera.front':'paused','switch.front_recordings':'paused','switch.front_detect':'readback_failed'},
 channel_outcomes:{object_descriptions:'paused',review_descriptions:'preexisting_off',birdseye:'unsupported',notifications:'unknown',audio_transcription:'unknown'}};
for(const path of ['ha-frigate-privacy.js','custom_components/ha_frigate_privacy/www/ha-frigate-privacy-card.js']){
 const source=readFileSync(new URL('../'+path,import.meta.url),'utf8');
 async function mount(state,language='en'){
  const dom=new JSDOM('<html><body></body></html>',{runScripts:'dangerously',url:'http://localhost/'}),w=dom.window;
  w.eval(source);const c=w.document.createElement('ha-frigate-privacy');c.setConfig({show_support:false});w.document.body.append(c);
  c.hass={language,user:{id:'a',is_admin:true,is_active:true},connection:{connected:true},config:{time_zone:'UTC'},states:{},callWS:async m=>m.type.endsWith('/get_state')?state:{ok:true}};
  await tick();return {c,root:c.shadowRoot,close(){c.remove();w.close();}};
 }
 test(path+': extra channel chips show only confirmed stops as stopped',async()=>{
  const f=await mount({cameras:[camera],paused:{front:record},last_operations:{},schedules:[]});try{
   const chip=name=>f.root.querySelector(`[data-channel="${name}"]`);
   assert.equal(chip('object-descriptions').dataset.channelState,'confirmed');assert.match(chip('object-descriptions').textContent,/Stopped \(confirmed\)/);
   assert.equal(chip('review-descriptions').dataset.channelState,'confirmed');
   assert.equal(chip('birdseye').dataset.channelState,'unsupported');assert.match(chip('birdseye').textContent,/Not supported/);
   assert.equal(chip('notifications').dataset.channelState,'unknown');
   assert.equal(chip('audio-transcription').dataset.channelState,'unknown');
   const stopped=f.root.querySelector('[data-confirmed-stopped]').textContent;
   assert.match(stopped,/Confirmed stopped: .*HA camera entity.*Recording.*Object descriptions.*Review descriptions/);
   assert.doesNotMatch(stopped,/Birdseye|Detection|notifications|transcription/i);
   const open=f.root.querySelector('[data-not-confirmed]').textContent;
   assert.match(open,/Detection/);assert.match(open,/Birdseye/);assert.match(open,/Frigate notifications/);
   assert.match(f.root.querySelector('[data-live-view-blocked]').textContent,/Live view blocked in the Frigate Privacy panel/);
   assert.equal(f.root.querySelector('[data-preview-camera="camera.front"]').disabled,true);
   assert.match(f.root.querySelector('[data-camera-feedback="front"]').textContent,/nobody new gets the picture from Frigate.*the card says so.*already watching.*connected directly to the camera.*may still see and hear it.*Other scopes do not cut the picture.*latest snapshot may remain/s);
  }finally{f.close();}
 });
 test(path+': without a pause, capability is shown but nothing is claimed as stopped',async()=>{
  const f=await mount({cameras:[camera],paused:{},last_operations:{},schedules:[]});try{
   assert.equal(f.root.querySelector('[data-channel="object-descriptions"]').dataset.channelState,'off');
   assert.equal(f.root.querySelector('[data-channel="review-descriptions"]').dataset.channelState,'on');
   assert.equal(f.root.querySelector('[data-confirmed-stopped]'),null);assert.equal(f.root.querySelector('[data-live-view-blocked]'),null);
   assert.equal(f.root.querySelectorAll('[data-channel-state="confirmed"]').length,0);
  }finally{f.close();}
 });
 test(path+': explicit features label the scope and block live view only with the camera feature',async()=>{
  const custom={...record,stream_type:'custom',features:['birdseye','recordings'],target_outcomes:{'switch.front_recordings':'paused'},channel_outcomes:{birdseye:'unsupported'}};
  let f=await mount({cameras:[camera],paused:{front:custom},last_operations:{},schedules:[]});try{
   assert.match(f.root.querySelector('[data-camera-feedback="front"]').textContent,/Birdseye, Recording/);
   assert.equal(f.root.querySelector('[data-live-view-blocked]'),null);
  }finally{f.close();}
  f=await mount({cameras:[camera],paused:{front:{...custom,features:['camera']}},last_operations:{},schedules:[]});try{
   assert.ok(f.root.querySelector('[data-live-view-blocked]'));
  }finally{f.close();}
 });
 test(path+': Polish copy for chips, confirmed list and stream limits',async()=>{
  const f=await mount({cameras:[camera],paused:{front:record},last_operations:{},schedules:[]},'pl');try{
   assert.match(f.root.querySelector('[data-channel="birdseye"]').textContent,/Nieobsługiwane/);
   assert.match(f.root.querySelector('[data-confirmed-stopped]').textContent,/Potwierdzono zatrzymanie/);
   assert.match(f.root.querySelector('[data-live-view-blocked]').textContent,/Podgląd zablokowany w panelu Frigate Privacy/);
   assert.match(f.root.querySelector('[data-camera-feedback="front"]').textContent,/nikt nowy nie dostanie obrazu.*aplikacja połączona wprost z kamerą.*Inne zakresy nie odcinają obrazu/s);
  }finally{f.close();}
 });
 test(path+': primary button and status dot follow theme variables',()=>{
  // The shared HA_CARD_UI block owns its own dark palette; the card's own rule must not hard-code a gradient.
  assert.doesNotMatch(source,/linear-gradient\(135deg, #4f46e5, #7c3aed\)/);
  assert.match(source,/\.btn-primary \{ color: var\(--text-primary-color, #fff\); background: var\(--primary-color, #2563eb\); \}/);
  assert.match(source,/\.status-dot \{[^}]*background: var\(--secondary-text-color, #98a2b3\)/);
 });
}
