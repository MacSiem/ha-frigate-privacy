import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {JSDOM} from 'jsdom';
const tick=()=>new Promise(r=>setTimeout(r,0));
async function fixture(config={},history=null){
 const dom=new JSDOM('<html><body></body></html>',{runScripts:'dangerously',pretendToBeVisual:true,url:'http://localhost/'}),w=dom.window;
 w.eval(readFileSync(new URL('../ha-frigate-privacy.js',import.meta.url),'utf8'));
 const c=w.document.createElement('ha-frigate-privacy');c.setConfig({show_support:false,...config});w.document.body.append(c);
 const calls=[],state={cameras:[{camera_id:'front',entity_id:'camera.front',name:'Front',switches:[]},{camera_id:'garden',entity_id:'camera.garden',name:'Garden',switches:[]}],schedules:[],paused:{},last_operations:{},recovery_ready:true};
 const hass={language:'en',user:{id:'owner',is_admin:true},connection:{connected:true},config:{time_zone:'UTC'},states:{},callWS:async m=>{calls.push(m);if(m.type.endsWith('/get_state'))return state;if(m.type.endsWith('/get_periods'))return history;
  const action=m.type.split('/').at(-1),id=m.cameras[0];
  if(action==='pause_camera'){state.paused[id]={active:true,phase:'paused',stream_type:m.stream_type,started_at:'2026-10-18T10:00:00Z',ends_at:'2026-10-18T10:15:00Z'};return {ok:true,phase:'paused',results:[{camera_id:id,paused:true,phase:'paused'}]};}
  if(action==='extend_privacy'){state.paused[id].ends_at='2026-10-18T10:30:00Z';return {ok:true,phase:'paused',results:[{camera_id:id,extended:true,phase:'paused',ends_at:'2026-10-18T10:30:00Z'}]};}
  if(action==='resume_camera'){delete state.paused[id];return {ok:true,phase:'active',results:[{camera_id:id,resumed:true,phase:'active'}]};}
  throw Error('Unexpected action');}};
 c.hass=hass;await tick();return{w,c,r:c.shadowRoot,hass,calls,state,close(){c.remove();w.close();}};
}
test('one camera quick timer ignores bulk selection; extension retains recording scope',async()=>{
 const f=await fixture();try{
  f.r.querySelector('[data-camera="garden"]').click();f.r.querySelector('[data-scope="main"]').click();
  const quick=f.r.querySelector('[data-quick-camera="front"][data-quick-minutes="15"]');assert.ok(quick,'quick action belongs to the camera');quick.click();await tick();
  const pause=f.calls.find(m=>m.type.endsWith('/pause_camera'));assert.deepEqual(Array.from(pause.cameras),['front']);assert.equal(pause.duration_minutes,15);assert.equal(pause.stream_type,'main');assert.ok(pause.operation_id);assert.equal(f.state.paused.garden,undefined);
  const extend=f.r.querySelector('[data-extend-camera="front"]');assert.ok(extend);extend.click();await tick();
  assert.equal(f.state.paused.front.stream_type,'main');assert.equal(f.state.paused.front.ends_at,'2026-10-18T10:30:00Z');assert.equal(f.calls.filter(m=>m.type.endsWith('/pause_camera')).length,1);
  assert.equal(f.r.querySelector('[data-action-result] [data-result-state]').dataset.resultState,'success');
 }finally{f.close();}
});
test('resume requires an explicit camera-naming confirmation and cancel does not mutate',async()=>{
 const f=await fixture();try{
  f.state.paused.front={active:true,phase:'paused',ends_at:'2026-10-18T10:15:00Z',stream_type:'main'};f.c._applyState(f.state);
  f.r.querySelector('[data-resume-camera="front"]').click();let dialog=f.r.querySelector('[data-resume-confirm]');assert.ok(dialog);assert.match(dialog.textContent,/Front/);assert.match(dialog.textContent,/privacy/i);assert.equal(f.calls.filter(m=>m.type.endsWith('/resume_camera')).length,0);
  dialog.querySelector('[data-resume-cancel]').click();assert.equal(f.calls.filter(m=>m.type.endsWith('/resume_camera')).length,0);
  f.r.querySelector('[data-action="resume"]').click();dialog=f.r.querySelector('[data-resume-confirm]');dialog.querySelector('[data-resume-accept]').click();await tick();assert.equal(f.calls.filter(m=>m.type.endsWith('/resume_camera')).length,1);assert.equal(f.state.paused.front,undefined);
 }finally{f.close();}
});
test('camera filter scopes bulk actions and compact uses narrow grid without exposing another camera',async()=>{
 const f=await fixture({cameras:['front'],compact:true,tabs:['control','state'],default_tab:'state',show_help:false});try{
  assert.equal(f.c._activeTab,'state');assert.equal(f.r.querySelector('[data-intro]'),null);assert.deepEqual(Array.from(f.r.querySelectorAll('[data-tab]'),e=>e.dataset.tab),['control','state']);
  f.c.setActiveTab('control');assert.equal(f.r.querySelector('[data-camera="garden"]'),null);assert.ok(f.c.getGridOptions().min_columns<=3);
  f.r.querySelector('[data-action="pause-custom"]')?.click();await tick();
  for(const m of f.calls.filter(m=>m.type.endsWith('/pause_camera')))assert.deepEqual(Array.from(m.cameras),['front']);
  assert.throws(()=>f.c.setConfig({tabs:['control'],default_tab:'history'}),/tab/i);
 }finally{f.close();}
});
test('visual editor saves all applicable options, preserves unknown keys, rejects hidden default',async()=>{
 const f=await fixture();try{
  const e=f.w.document.createElement('ha-frigate-privacy-editor');e.hass=f.hass;e.setConfig({title:'Example',compact:true,future:{keep:true}});f.w.document.body.append(e);let config;e.addEventListener('config-changed',v=>{config=v.detail.config;e.setConfig(config);});
  const form=e.shadowRoot.querySelector('ha-form');const change=value=>form.dispatchEvent(new f.w.CustomEvent('value-changed',{detail:{value}}));
  const names=[];const walk=items=>items.forEach(item=>item.schema?walk(item.schema):names.push(item.name));walk(form.schema);
  for(const name of ['variant','title','tabs','default_tab','cameras','quick_actions','show_header','show_help','show_support','appearance','tap_target'])assert.ok(names.includes(name),name);
  const cameras=form.schema.flatMap(item=>item.schema||[item]).find(item=>item.name==='cameras');assert.deepEqual(JSON.parse(JSON.stringify(cameras.selector)),{entity:{multiple:true,filter:{domain:'camera'}}});
  change({...form.data,cameras:['camera.front','camera.garden']});assert.deepEqual(Array.from(config.cameras),['camera.front','camera.garden']);assert.equal(config.compact,true,'legacy compact stays until a size is chosen');assert.equal(config.future.keep,true);
  change({...form.data,variant:'tile',show_help:false});assert.equal(config.variant,'tile');assert.equal(config.compact,true,'the chosen size wins at render time; compact stays so clearing the size restores the earlier layout');assert.equal(config.show_help,false);
  change({...form.data,tabs:['schedule','state'],default_tab:'control'});assert.deepEqual(Array.from(config.tabs),['schedule','state']);assert.equal('default_tab' in config,false,'a hidden default tab is not saved');
  change({...form.data,tabs:['control','schedule','state','history','actions','info'],default_tab:'control',cameras:[],show_help:true});
  assert.deepEqual(JSON.parse(JSON.stringify(config)),{title:'Example',compact:true,future:{keep:true},variant:'tile'});
  change({...form.data,variant:undefined});assert.deepEqual(JSON.parse(JSON.stringify(config)),{title:'Example',compact:true,future:{keep:true}},'clearing the size restores the earlier compact layout');
 }finally{f.close();}
});

test('compact card is one camera tile with quick actions and an explicit path to full controls',async()=>{
 const f=await fixture({compact:true,show_help:false});try{
  assert.equal(f.r.querySelectorAll('.camera-tile').length,1,'compact shows one camera at a time');
  assert.equal(f.r.querySelector('[data-action="pause-custom"]'),null,'bulk controls belong to the expanded view');
  const open=f.r.querySelector('[data-open-full]');assert.ok(open);open.click();assert.ok(f.r.querySelector('[data-action="pause-custom"]'));assert.ok(f.r.querySelector('[data-close-full]'));
 }finally{f.close();}
});

test('ordinary state refresh keeps the same-account resume confirmation usable',async()=>{
 const f=await fixture();try{
  f.state.paused.front={active:true,phase:'paused',ends_at:'2026-10-18T10:15:00Z',stream_type:'main'};f.c._applyState(f.state);
  f.r.querySelector('[data-resume-camera="front"]').click();await f.c._connectIntegration();
  f.r.querySelector('[data-resume-accept]').click();await tick();
  assert.equal(f.calls.filter(m=>m.type.endsWith('/resume_camera')).length,1,'ordinary reads must not revoke a same-account confirmation');
 }finally{f.close();}
});

for (const [name,config,selector] of [
 ['compact camera',{compact:true,cameras:['front']},'[data-resume-camera="front"]'],
 ['full camera',{},'[data-resume-camera="front"]'],
 ['bulk',{},'[data-action="resume"]'],
 ['state retry',{},'[data-retry-camera="front"]'],
]) test(`cancel resume returns keyboard focus to its ${name} trigger without mutations`,async()=>{
 const f=await fixture(config);try{
  f.state.paused.front={active:true,phase:name==='state retry'?'partial':'paused',ends_at:'2026-10-18T10:15:00Z',stream_type:'main'};f.c._applyState(f.state);
  if(name==='state retry')f.c.setActiveTab('state');
  const origin=f.r.querySelector(selector);assert.ok(origin);origin.focus();origin.click();
  assert.ok(f.r.querySelector('[data-resume-confirm]'));
  f.r.querySelector('[data-resume-cancel]').click();
  assert.equal(f.r.activeElement,f.r.querySelector(selector),'the initiating control remains the keyboard return point after dialog cancellation');
  assert.equal(f.calls.filter(m=>m.type.endsWith('/resume_camera')).length,0);
 }finally{f.close();}
});

test('compact more options opens full controls with the same explicit camera and no mutation',async()=>{
 const f=await fixture({compact:true,cameras:['front']});try{
  let revealed=null;f.w.HTMLElement.prototype.scrollIntoView=function(){revealed=this;};f.w.requestAnimationFrame=callback=>{callback();return 1;};
  f.r.querySelector('[data-camera-more="front"]').click();
  const input=f.r.querySelector('.input-minutes');assert.ok(input,'more options must expose duration and scope');
  assert.ok(f.r.querySelector('[data-close-full]'));assert.equal(f.r.activeElement,input);
  assert.equal(revealed,input,'the opened duration field must be brought into view, not only focused outside the viewport');
  assert.deepEqual(Array.from(f.c._selectedCameraIds()),['front']);
  assert.equal(f.calls.filter(m=>!m.type.endsWith('/get_state')).length,0);
 }finally{f.close();}
});
test('camera filter scopes state evidence, header and visible camera count',async()=>{
 const f=await fixture({cameras:['garden'],default_tab:'state'});try{
  f.state.paused.front={active:true,phase:'partial',name:'Front hidden'};
  f.state.last_operations={front:{active:false,phase:'active',name:'Front hidden previous'},garden:{active:false,phase:'active',name:'Garden selected'}};
  f.c._applyState(f.state);
  assert.doesNotMatch(f.r.textContent,/Front hidden/);assert.match(f.r.textContent,/Garden selected/);
  assert.doesNotMatch(f.r.querySelector('.status-pill').textContent,/partial/i,'hidden camera must not determine the scoped header');
  f.c.setActiveTab('control');assert.equal(f.r.querySelector('.section-head .helper').textContent,'1');
  assert.equal(f.r.querySelector('[data-action="resume"]'),null,'hidden active records do not expose a bulk resume');
 }finally{f.close();}
});
test('camera-filtered history retains only matching validated producer rows and original IDs',async()=>{
 const html=readFileSync(new URL('../docs/screenshots/_harness.html',import.meta.url),'utf8');
 const history=JSON.parse(html.match(/const periods=(\{[\s\S]*?\n\});/)[1]);
 const f=await fixture({cameras:['garden'],default_tab:'history'},history);try{
  await f.c._refreshPeriods();
  const wanted=history.periods.filter(row=>row.camera_id==='garden').map(row=>row.id);
  assert.ok(wanted.length);assert.deepEqual(Array.from(f.r.querySelectorAll('[data-period-select]'),b=>b.dataset.periodSelect),wanted);
  assert.doesNotMatch(f.r.querySelector('.period-timeline').textContent,/Front Door|front_door/);
 }finally{f.close();}
});
test('visual editor gives the default-tab and camera fields localized accessible names',async()=>{
 const f=await fixture();try{
  const e=f.w.document.createElement('ha-frigate-privacy-editor');e.hass=f.hass;e.setConfig({future:{keep:true}});f.w.document.body.append(e);
  const form=e.shadowRoot.querySelector('ha-form');
  assert.equal(form.computeLabel({name:'default_tab'}),'First tab');assert.match(form.computeLabel({name:'cameras'}),/Cameras/);
  const tabs=form.schema.flatMap(item=>item.schema||[item]).find(item=>item.name==='tabs');assert.equal(tabs.selector.select.options.find(o=>o.value==='actions').label,'Notifications and actions');
  e.hass={...f.hass,language:'pl'};
  assert.equal(form.computeLabel({name:'default_tab'}),'Pierwsza zakładka');assert.match(form.computeLabel({name:'cameras'}),/Kamery/);
  const plTabs=form.schema.flatMap(item=>item.schema||[item]).find(item=>item.name==='tabs');assert.equal(plTabs.selector.select.options.find(o=>o.value==='control').label,'Sterowanie');
 }finally{f.close();}
});

test('reconnected saved state card refreshes immediately without waiting for the periodic poll',async()=>{
 const f=await fixture({compact:true,cameras:['garden'],default_tab:'state',tabs:['control','state'],show_help:false});try{
  assert.match(f.r.textContent,/Integration ready/);
  const reads=f.calls.length;f.c.remove();f.w.document.body.append(f.c);await tick();
  assert.ok(f.calls.length>reads,'HA can move a saved card after its hass setter; reconnect must renew its read immediately');
  assert.match(f.r.textContent,/Integration ready/);
  assert.ok(f.r.querySelector('[data-tab="state"][aria-selected="true"]'));
 }finally{f.close();}
});
