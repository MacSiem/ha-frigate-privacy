import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {JSDOM} from 'jsdom';
const tick=()=>new Promise(resolve=>setTimeout(resolve,0));
const EVIL='<img src=x onerror="window.__pwned=1">';
const EVIL2='"><svg onload="window.__pwned=1">';
const cams=[
 {camera_id:'front',entity_id:'camera.front',name:EVIL,switches:[]},
 {camera_id:EVIL2,entity_id:'camera.evil',name:EVIL2,switches:[]},
];
const paused={front:{camera_id:'front',phase:'error',active:true,stream_type:'all',started_at:'2026-12-04T10:00:00Z',ends_at:'2999-01-01T00:00:00Z',error:EVIL,message:EVIL,targets:[{entity_id:EVIL,label:EVIL,state:EVIL}]}};
const schedules=[{id:EVIL,name:EVIL,days:[0],start:'22:00',end:'23:00',cameras:['front'],enabled:true,stream_type:'all'}];
for(const sourcePath of ['ha-frigate-privacy.js','custom_components/ha_frigate_privacy/www/ha-frigate-privacy-card.js'])
for(const compact of [false,true])for(const language of ['en','pl'])
test(`${sourcePath}: hostile camera, schedule and error text never becomes markup (${compact?'compact':'full'}, ${language})`,async()=>{
 const dom=new JSDOM('<html><body></body></html>',{runScripts:'dangerously',pretendToBeVisual:true,url:'http://localhost/'}),w=dom.window;
 try{
  w.eval(readFileSync(new URL('../'+sourcePath,import.meta.url),'utf8'));
  const c=w.document.createElement('ha-frigate-privacy');c.setConfig({show_support:false,compact});w.document.body.append(c);
  const state={cameras:cams,paused,last_operations:{},schedules,recovery_ready:true,hard_stop:{addon:EVIL,active:false}};
  c.hass={language,user:{id:'o',is_admin:true},connection:{connected:true},config:{time_zone:'UTC'},states:{},callWS:async()=>state};
  await tick();await tick();await tick();
  const r=c.shadowRoot;
  assert.equal(w.__pwned,undefined,'no injected handler ran');
  assert.equal(r.querySelectorAll('img[src="x"], svg[onload], [onerror], [onload]').length,0,'no injected element or handler attribute');
  assert.ok(r.textContent.includes('onerror'),'hostile text is rendered as visible text, so the sink was exercised');
 }finally{w.close();}
});
