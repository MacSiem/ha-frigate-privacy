import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {JSDOM} from 'jsdom';
const tick=()=>new Promise(resolve=>setTimeout(resolve,0));
for(const sourcePath of ['ha-frigate-privacy.js','custom_components/ha_frigate_privacy/www/ha-frigate-privacy-card.js']){
 async function fixture({language='en',schedules=[],reject=null}={}){
  const dom=new JSDOM('<html><body></body></html>',{runScripts:'dangerously',pretendToBeVisual:true,url:'http://localhost/'}),w=dom.window;
  w.eval(readFileSync(new URL('../'+sourcePath,import.meta.url),'utf8'));
  const c=w.document.createElement('ha-frigate-privacy');c.setConfig({show_support:false});w.document.body.append(c);
  const state={cameras:[{camera_id:'front',entity_id:'camera.front',name:'Front',switches:[]}],paused:{},last_operations:{},schedules,recovery_ready:true};
  const calls=[];
  c.hass={language,user:{id:'owner',is_admin:true},connection:{connected:true},config:{time_zone:'UTC'},states:{},callWS:async msg=>{
   calls.push(msg);
   if(msg.type.endsWith('/set_schedule')&&reject)throw {code:reject,message:'rejected'};
   return state;
  }};
  await tick();c.setActiveTab('schedule');await tick();
  return {w,c,calls,r:c.shadowRoot,close(){c.remove();w.close();}};
 }
 const setTime=(f,selector,value)=>{const input=f.r.querySelector(selector);input.value=value;input.dispatchEvent(new f.w.Event('change'));};
 const saves=f=>f.calls.filter(msg=>msg.type.endsWith('/set_schedule'));
 test(sourcePath+': equal start and end blocks saving with a visible reason',async()=>{
  const f=await fixture({language:'pl'});try{
   setTime(f,'.input-start','20:00');
   const alert=f.r.querySelector('[data-schedule-error]'),save=f.r.querySelector('[data-action="save-schedule"]');
   assert.equal(alert.getAttribute('role'),'alert');
   assert.equal(alert.textContent,'Początek i koniec muszą się różnić.');
   assert.equal(save.disabled,true);
   save.disabled=false;save.click();await tick();
   assert.equal(saves(f).length,0,'an ambiguous window is never sent');
   setTime(f,'.input-end','21:30');
   assert.equal(f.r.querySelector('[data-schedule-error]').textContent,'');
   assert.equal(f.r.querySelector('[data-action="save-schedule"]').disabled,false);
   f.r.querySelector('[data-action="save-schedule"]').click();await tick();await tick();
   const sent=saves(f);
   assert.equal(sent.length,1);
   assert.deepEqual([sent[0].schedule.startHour,sent[0].schedule.startMin,sent[0].schedule.endHour,sent[0].schedule.endMin],[20,0,21,30]);
  }finally{f.close();}
 });
 test(sourcePath+': clearing every day explains why saving is unavailable',async()=>{
  const f=await fixture();try{
   for(const day of [1,2,3,4,5]){f.r.querySelector(`[data-day="${day}"]`).click();await tick();}
   assert.equal(f.r.querySelector('[data-schedule-error]').textContent,'Choose at least one day.');
   assert.equal(f.r.querySelector('[data-action="save-schedule"]').disabled,true);
   f.r.querySelector('[data-day="6"]').click();await tick();
   assert.equal(f.r.querySelector('[data-schedule-error]').textContent,'');
  }finally{f.close();}
 });
 test(sourcePath+': backend validation codes are shown as a definite, readable error',async()=>{
  const legacy={id:'legacy',enabled:true,days:[1],startHour:7,startMin:0,endHour:7,endMin:0,repeat:true,label:'Old'};
  const f=await fixture({schedules:[legacy],reject:'schedule_same_start_end'});try{
   f.r.querySelector('[data-schedule-toggle="0"]').click();await tick();await tick();
   const result=f.r.querySelector('[data-action-result]');
   assert.match(result.textContent,/Start and end must differ\./);
   f.r.querySelector('[data-schedule-edit="0"]').click();await tick();
   assert.equal(f.r.querySelector('[data-schedule-error]').textContent,'Start and end must differ.','editing a legacy window shows what to fix');
  }finally{f.close();}
 });
}
