import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {JSDOM} from 'jsdom';
const tick=()=>new Promise(resolve=>setTimeout(resolve,0));
const cams=[
 {camera_id:'front',entity_id:'camera.front',name:'Front',switches:[]},
 {camera_id:'garden',entity_id:'camera.garden',name:'Garden',switches:[]},
 {camera_id:'hidden',entity_id:'camera.hidden',name:'Hidden',switches:[]},
];
for(const sourcePath of ['ha-frigate-privacy.js','custom_components/ha_frigate_privacy/www/ha-frigate-privacy-card.js']){
 async function fixture({config={},paused={},language='en'}={}){
  const dom=new JSDOM('<html><body></body></html>',{runScripts:'dangerously',pretendToBeVisual:true,url:'http://localhost/'}),w=dom.window;
  w.eval(readFileSync(new URL('../'+sourcePath,import.meta.url),'utf8'));
  const c=w.document.createElement('ha-frigate-privacy');c.setConfig({show_support:false,cameras:['front','garden'],...config});w.document.body.append(c);
  const state={cameras:cams,paused,last_operations:{},schedules:[],recovery_ready:true};
  const calls=[];
  const hass={language,user:{id:'owner',is_admin:true},connection:{connected:true},config:{time_zone:'UTC'},states:{},callWS:async msg=>{
   calls.push(msg);
   if(msg.type.endsWith('/pause_camera'))return {ok:true,phase:'paused',results:msg.cameras.map(id=>({camera_id:id,paused:true,phase:'paused'})),state};
   return state;
  }};
  c.hass=hass;await tick();await tick();
  return {w,c,state,calls,r:c.shadowRoot,close(){c.remove();w.close();}};
 }
 for(const compact of [false,true])test(`${sourcePath}: ${compact?'compact':'full'} card leads with one-tap privacy for all visible cameras`,async()=>{
  const f=await fixture({config:{compact}});try{
   const body=f.r.querySelector('.body'),row=f.r.querySelector('[data-quick-all]');
   assert.ok(row,'quick-all row is rendered');
   assert.equal(body.firstElementChild,row,'row is the first body element: reachable at the top without scrolling');
   assert.equal(row.getAttribute('role'),'group');
   const buttons=[...row.querySelectorAll('[data-quick-all-minutes]')];
   assert.deepEqual(buttons.map(b=>b.textContent),['15 min','30 min','1 h']);
   assert.ok(buttons.every(b=>!b.disabled));
   assert.ok(row.querySelector('[data-action="resume-all"]').disabled,'nothing to resume yet');
   assert.match(row.textContent,/Frigate processing/);
   const before=f.calls.length;
   buttons[0].click();await tick();await tick();
   const sent=f.calls.slice(before).filter(msg=>msg.type==='ha_frigate_privacy/pause_camera');
   assert.equal(sent.length,1,'one tap = one pause request');
   assert.deepEqual(sent[0].cameras,['front','garden'],'all visible cameras, never hidden ones');
   assert.equal(sent[0].stream_type,'all','fixed Frigate processing scope');
   assert.equal(sent[0].duration_minutes,15);
   assert.match(sent[0].operation_id,/^quick-pause-all-/);
  }finally{f.close();}
 });
 test(sourcePath+': quick-all ignores the Control scope draft and skips already paused cameras',async()=>{
  const f=await fixture({paused:{front:{camera_id:'front',phase:'paused',active:true,stream_type:'main',started_at:'2026-12-04T10:00:00Z',ends_at:'2999-01-01T00:00:00Z'}}});try{
   f.r.querySelector('[data-scope="sub"]')?.click();await tick();
   const before=f.calls.length;
   f.r.querySelector('[data-quick-all-minutes="60"]').click();await tick();await tick();
   const sent=f.calls.slice(before).filter(msg=>msg.type==='ha_frigate_privacy/pause_camera');
   assert.equal(sent.length,1);
   assert.deepEqual(sent[0].cameras,['garden']);
   assert.equal(sent[0].stream_type,'all');
   assert.equal(sent[0].duration_minutes,60);
  }finally{f.close();}
 });
 test(sourcePath+': resume all confirms every paused visible camera before any request',async()=>{
  const record=id=>({camera_id:id,phase:'paused',active:true,stream_type:'all',started_at:'2026-12-04T10:00:00Z',ends_at:'2999-01-01T00:00:00Z'});
  const f=await fixture({paused:{front:record('front'),garden:record('garden'),hidden:record('hidden')}});try{
   const row=f.r.querySelector('[data-quick-all]');
   assert.ok([...row.querySelectorAll('[data-quick-all-minutes]')].every(b=>b.disabled),'all visible cameras are already private');
   const before=f.calls.length;
   row.querySelector('[data-action="resume-all"]').click();await tick();
   assert.equal(f.calls.slice(before).filter(msg=>msg.type.endsWith('/resume_camera')).length,0,'resume needs confirmation');
   const dialog=f.r.querySelector('[data-resume-confirm]');
   assert.deepEqual([...dialog.querySelectorAll('li')].map(li=>li.textContent),['Front','Garden']);
   dialog.querySelector('[data-resume-accept]').click();await tick();await tick();
   const sent=f.calls.slice(before).filter(msg=>msg.type.endsWith('/resume_camera'));
   assert.equal(sent.length,1);
   assert.deepEqual(sent[0].cameras,['front','garden']);
  }finally{f.close();}
 });
 test(sourcePath+': quick-all row is localized and absent behind the access gate',async()=>{
  const f=await fixture({language:'pl'});try{
   const row=f.r.querySelector('[data-quick-all]');
   assert.match(row.textContent,/Prywatność wszystkich/);
   assert.match(row.textContent,/Wznów wszystkie/);
   assert.doesNotMatch(row.getAttribute('aria-label'),/Privacy/);
  }finally{f.close();}
  const dom=new JSDOM('<html><body></body></html>',{runScripts:'dangerously',pretendToBeVisual:true,url:'http://localhost/'}),w=dom.window;
  try{
   w.eval(readFileSync(new URL('../'+sourcePath,import.meta.url),'utf8'));
   const c=w.document.createElement('ha-frigate-privacy');c.setConfig({show_support:false});w.document.body.append(c);
   c.hass={language:'en',user:{id:'guest',is_admin:false},connection:{connected:true},config:{time_zone:'UTC'},states:{},callWS:async()=>{throw new Error('must not call');}};
   await tick();
   assert.equal(c.shadowRoot.querySelector('[data-quick-all]'),null);
  }finally{w.close();}
 });
}
