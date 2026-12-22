import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {JSDOM} from 'jsdom';
const tick=()=>new Promise(resolve=>setTimeout(resolve,0));
for(const sourcePath of ['ha-frigate-privacy.js','custom_components/ha_frigate_privacy/www/ha-frigate-privacy-card.js']){
 async function fixture({language='en',user={id:'kid',is_admin:false},entities}={}){
  const dom=new JSDOM('<html><body></body></html>',{runScripts:'dangerously',pretendToBeVisual:true,url:'http://localhost/'}),w=dom.window;
  w.eval(readFileSync(new URL('../'+sourcePath,import.meta.url),'utf8'));
  const c=w.document.createElement('ha-frigate-privacy');c.setConfig({show_support:false});w.document.body.append(c);
  const calls=[];
  c.hass={language,user,connection:{connected:true},config:{time_zone:'UTC'},states:{},entities,callWS:async msg=>{calls.push(msg);return {cameras:[],paused:{},last_operations:{},schedules:[],recovery_ready:true};}};
  await tick();await tick();
  return {w,c,calls,r:c.shadowRoot,close(){c.remove();w.close();}};
 }
 const entities={
  'binary_sensor.garden_privacy_active':{entity_id:'binary_sensor.garden_privacy_active',platform:'ha_frigate_privacy'},
  'binary_sensor.front_door_privacy_active':{entity_id:'binary_sensor.front_door_privacy_active',platform:'ha_frigate_privacy'},
  'switch.front_door_privacy':{entity_id:'switch.front_door_privacy',platform:'ha_frigate_privacy'},
  'binary_sensor.other':{entity_id:'binary_sensor.other',platform:'other_integration'},
 };
 for(const [language,sentence] of [['en','An administrator looks after camera privacy. If you would like to turn it on yourself, ask for access.'],['pl','Prywatnością kamer zajmuje się administrator. Jeśli chcesz włączać ją samodzielnie, poproś o dostęp.']])test(sourcePath+': household member without the option sees one calm sentence, no YAML or steps ('+language+')',async()=>{
  const f=await fixture({entities,language});try{
   assert.deepEqual(f.calls.map(m=>m.type),['ha_frigate_privacy/household_state'],'non-admins only ask for the household opt-in view');
   assert.equal(f.r.querySelector('.body').textContent.trim(),sentence);
   assert.equal(f.r.querySelector('textarea,button,ol,a'),null,'nothing to copy, retry or configure');
   const seen=[...f.r.querySelectorAll('.card')].map(node=>node.textContent).join(' ');
   assert.doesNotMatch(seen,/YAML|input_boolean|integra|topology|required|Wymagane/i);
   assert.equal(f.r.querySelector('.status-pill'),null,'no error state for a normal account');
  }finally{f.close();}
 });
 test(sourcePath+': README keeps the helper recipe for administrators',()=>{
  const readme=readFileSync(new URL('../README.md',import.meta.url),'utf8');
  assert.match(readme,/^### For household members \(non-admin\)$/m);
  assert.match(readme,/entity_id: input_boolean\.frigate_privacy/);
  assert.match(readme,/action: ha_frigate_privacy\.pause_camera/);
  assert.match(readme,/action: ha_frigate_privacy\.resume_camera/);
  assert.doesNotMatch(readme,/shows \*\*For household members\*\* instead|widzi w karcie sekcję/);
 });
 test(sourcePath+': administrators never get the household block',async()=>{
  const f=await fixture({user:{id:'owner',is_admin:true},entities});try{
   assert.equal(f.r.querySelector('[data-household]'),null);
  }finally{f.close();}
 });
 test(sourcePath+': non-admin gate survives a Lovelace detach and reattach without a new hass',async()=>{
  const f=await fixture({entities});try{
   assert.ok(f.r.querySelector('[data-household]'),'gate before detach');
   const parent=f.c.parentNode;f.c.remove();await tick();parent.append(f.c);await tick();
   assert.ok(f.r.querySelector('[data-household]'),'household section is back after reattach');
   assert.match(f.r.textContent,/Administrator|administrator/);
   assert.doesNotMatch(f.r.textContent.replace(f.r.querySelector('style').textContent,''),/Connecting/);
   assert.ok(f.calls.every(m=>m.type==='ha_frigate_privacy/household_state'),'reattach never calls admin-only WebSocket commands');
  }finally{f.close();}
 });
}
