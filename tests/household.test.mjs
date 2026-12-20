import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {JSDOM} from 'jsdom';
const tick=()=>new Promise(resolve=>setTimeout(resolve,0));
for(const sourcePath of ['ha-frigate-privacy.js','custom_components/ha_frigate_privacy/www/ha-frigate-privacy-card.js']){
 async function fixture({language='en',user={id:'kid',is_admin:false},entities}={}){
  const dom=new JSDOM('<html><body></body></html>',{runScripts:'dangerously',pretendToBeVisual:true,url:'http://localhost/'}),w=dom.window;
  const copied=[];Object.defineProperty(w.navigator,'clipboard',{value:{writeText:async text=>{copied.push(text);}},configurable:true});
  w.eval(readFileSync(new URL('../'+sourcePath,import.meta.url),'utf8'));
  const c=w.document.createElement('ha-frigate-privacy');c.setConfig({show_support:false});w.document.body.append(c);
  const calls=[];
  c.hass={language,user,connection:{connected:true},config:{time_zone:'UTC'},states:{},entities,callWS:async msg=>{calls.push(msg);return {cameras:[],paused:{},last_operations:{},schedules:[],recovery_ready:true};}};
  await tick();await tick();
  return {w,c,calls,copied,r:c.shadowRoot,close(){c.remove();w.close();}};
 }
 const entities={
  'binary_sensor.garden_privacy_active':{entity_id:'binary_sensor.garden_privacy_active',platform:'ha_frigate_privacy'},
  'binary_sensor.front_door_privacy_active':{entity_id:'binary_sensor.front_door_privacy_active',platform:'ha_frigate_privacy'},
  'switch.front_door_privacy':{entity_id:'switch.front_door_privacy',platform:'ha_frigate_privacy'},
  'binary_sensor.other':{entity_id:'binary_sensor.other',platform:'other_integration'},
 };
 test(sourcePath+': non-admin sees a household path with copyable card and automation YAML',async()=>{
  const f=await fixture({entities});try{
   assert.deepEqual(f.calls.map(m=>m.type),['ha_frigate_privacy/household_state'],'non-admins only ask for the household opt-in view');
   const section=f.r.querySelector('[data-household]');
   assert.ok(section,'household instructions are rendered in the access-denied state');
   assert.match(section.textContent,/For household members/);
   assert.match(section.textContent,/Trusted automations and scripts/);
   const card=section.querySelector('[data-household-yaml="card"]').value;
   assert.match(card,/^type: entities\n/);
   assert.match(card,/- entity: input_boolean\.frigate_privacy\n/);
   assert.ok(card.indexOf('binary_sensor.front_door_privacy_active')<card.indexOf('binary_sensor.garden_privacy_active'),'sorted status sensors');
   assert.doesNotMatch(card,/binary_sensor\.other|switch\.front_door_privacy/,'only own read-only status sensors; admin-guarded switches are not offered');
   const automation=section.querySelector('[data-household-yaml="automation"]').value;
   assert.match(automation,/entity_id: input_boolean\.frigate_privacy/);
   assert.match(automation,/action: ha_frigate_privacy\.pause_camera/);
   assert.match(automation,/action: ha_frigate_privacy\.resume_camera/);
   assert.doesNotMatch(automation,/\bservice:|platform:/,'current HA syntax');
   section.querySelector('[data-household-copy="card"]').click();await tick();
   section.querySelector('[data-household-copy="automation"]').click();await tick();
   assert.deepEqual(f.copied,[card,automation]);
   const readme=readFileSync(new URL('../README.md',import.meta.url),'utf8');
   assert.match(readme,/^### For household members \(non-admin\)$/m,'README documents the household path');
   assert.ok(readme.includes('```yaml\n'+automation+'\n```'),'README automation matches the card exactly');
  }finally{f.close();}
 });
 test(sourcePath+': household path is localized and has a placeholder without registry entries',async()=>{
  const f=await fixture({language:'pl'});try{
   const section=f.r.querySelector('[data-household]');
   assert.match(section.textContent,/Dla domowników/);
   assert.match(section.querySelector('[data-household-copy="card"]').textContent,/Kopiuj YAML karty/);
   assert.match(section.querySelector('[data-household-yaml="card"]').value,/# Opcjonalnie: binary_sensor\.<kamera>_privacy_active/);
  }finally{f.close();}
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
   assert.doesNotMatch(f.r.querySelector('.status-pill').textContent,/Connecting/);
   assert.ok(f.calls.every(m=>m.type==='ha_frigate_privacy/household_state'),'reattach never calls admin-only WebSocket commands');
  }finally{f.close();}
 });
}
