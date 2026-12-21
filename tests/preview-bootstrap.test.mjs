import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {JSDOM} from 'jsdom';

const tick=()=>new Promise(resolve=>setTimeout(resolve,0));
for(const path of ['ha-frigate-privacy.js','custom_components/ha_frigate_privacy/www/ha-frigate-privacy-card.js']){
 async function fixture({method='_getRoutes',lazy=false,reject=false,held=false,moreInfo=false}={}){
  const dom=new JSDOM('<html><body></body></html>',{runScripts:'dangerously',pretendToBeVisual:true,url:'http://localhost/'}),w=dom.window;
  const made=[],loads=[],imports=[];let complete,privacyEvent;
  class Picture extends w.HTMLElement {
   setConfig(config){this.previewConfig=config;}
   set hass(value){assert.ok(this.previewConfig,'configuration precedes hass');this.realHass=value;}
  }
  const define=()=>{if(!w.customElements.get('hui-picture-entity-card'))w.customElements.define('hui-picture-entity-card',Picture);};
  if(!lazy)define();
  const helpers={...(moreInfo?{importMoreInfoControl(domain){imports.push(domain);if(!w.customElements.get('ha-camera-stream'))w.customElements.define('ha-camera-stream',class extends w.HTMLElement{});}}:{}),createCardElement(config){const node=w.document.createElement('hui-picture-entity-card');made.push(node);if(node.setConfig)node.setConfig(config);else w.customElements.whenDefined(node.localName).then(()=>{w.customElements.upgrade(node);node.setConfig(config);});return node;}};
  class Resolver extends w.HTMLElement{}
  Resolver.prototype[method]=function(panels){assert.equal(this.isConnected,false);const name=panels[0].url_path;return {routes:{[name]:{load:async()=>{loads.push(name);if(held)await new Promise(resolve=>{complete=resolve;});if(reject)throw Error('PRIVATE_LOADER_ERROR');w.loadCardHelpers=async()=>helpers;}}}};};
  w.customElements.define('partial-panel-resolver',Resolver);
  w.eval(readFileSync(new URL('../'+path,import.meta.url),'utf8'));
  const c=w.document.createElement('ha-frigate-privacy');c.setConfig({show_support:false});w.document.body.append(c);
  const state={cameras:[{camera_id:'front',entity_id:'camera.front',name:'Front',switches:[]}],paused:{},last_operations:{},schedules:[]};
  const hass={language:'en',user:{id:'admin',is_admin:true},connection:{connected:true,subscribeEvents:async callback=>{privacyEvent=callback;return ()=>{};}},config:{time_zone:'UTC'},states:{},callWS:async()=>state};c.hass=hass;await tick();
  return {c,w,made,loads,imports,hass,define,firePrivacy:data=>privacyEvent({data}),release:()=>complete(),open:()=>c.shadowRoot.querySelector('[data-preview-camera]').click(),close(){c.remove();w.close();}};
 }
 for(const method of ['_getRoutes','getRoutes'])test(path+': standalone preview bootstraps native route via '+method,async()=>{
  const f=await fixture({method});try{assert.equal(f.loads.length,0);f.open();await tick();assert.equal(f.loads.length,1);assert.equal(f.made.length,1);assert.equal(f.made[0].isConnected,true);assert.equal(f.made[0].previewConfig.entity,'camera.front');assert.equal(f.made[0].realHass,f.hass);assert.equal(f.w.location.pathname,'/');assert.equal(f.w.document.querySelector('partial-panel-resolver'),null);}finally{f.close();}
 });
 test(path+': lazy native card is upgraded before hass and mount',async()=>{
  const f=await fixture({lazy:true});try{f.open();await tick();assert.equal(f.made.length,1);const node=f.made[0];assert.equal(node.isConnected,false);assert.equal(Object.hasOwn(node,'hass'),false);f.define();await tick();assert.equal(node.isConnected,true);assert.equal(node.realHass,f.hass);assert.equal(Object.hasOwn(node,'hass'),false);}finally{f.close();}
 });
 test(path+': bootstrap settling after close or role change never creates media',async()=>{
  for(const revoke of ['close','role']){const f=await fixture({held:true});try{f.open();await tick();assert.equal(f.loads.length,1);if(revoke==='close')f.open();else f.c.hass={...f.hass,user:{id:'household',is_admin:false}};f.release();await tick();assert.equal(f.made.length,0);assert.equal(f.c.shadowRoot.querySelector('[data-preview-host]'),null);}finally{f.close();}}
 });
 test(path+': rejected bootstrap is explicit, redacted and only retries on user action',async()=>{
  const f=await fixture({reject:true});try{f.open();await tick();assert.equal(f.loads.length,1);assert.match(f.c.shadowRoot.querySelector('[data-preview-host]').textContent,/unavailable/);assert.doesNotMatch(f.c.shadowRoot.textContent,/PRIVATE_LOADER_ERROR/);f.c.hass=f.hass;await tick();assert.equal(f.loads.length,1);f.open();f.open();await tick();assert.equal(f.loads.length,2);}finally{f.close();}
 });
 test(path+': closing during lazy card import prevents a late mount',async()=>{
  const f=await fixture({lazy:true});try{f.open();await tick();assert.equal(f.made.length,1);f.open();f.define();await tick();assert.equal(f.made[0].isConnected,false);assert.equal(f.made[0].realHass,undefined);}finally{f.close();}
 });
 test(path+': unsupported resolver and stalled import produce a bounded failure',async()=>{
  for(const stalled of [false,true]){const f=await fixture({method:'unsupported',held:stalled});try{
   if(stalled){const resolver=f.w.customElements.get('partial-panel-resolver');resolver.prototype._getRoutes=resolver.prototype.unsupported;}
   const schedule=f.w.setTimeout.bind(f.w);f.w.setTimeout=(callback,ms,...args)=>schedule(callback,ms===10000?0:ms,...args);
   f.open();await tick();await tick();await tick();assert.match(f.c.shadowRoot.querySelector('[data-preview-host]').textContent,/unavailable/);assert.equal(f.made.length,0);
   if(stalled){f.release();await tick();assert.equal(f.made.length,0);}
  }finally{f.close();}}
 });
 test(path+': whole camera pause closes media before sending and waits for authoritative state',async()=>{
  for(const scope of ['all','camera','live_view']){const f=await fixture();try{
   f.open();await tick();assert.equal(f.made[0].isConnected,true);
   let resolvePause,resolveState;const original=f.c._callIntegration.bind(f.c);
   f.c._callIntegration=(command,payload)=>{if(command==='pause_camera'){assert.equal(f.made[0].isConnected,false);assert.equal(f.c._previewAllowed('camera.front'),false);return new Promise(resolve=>{resolvePause=resolve;});}if(command==='get_state')return new Promise(resolve=>{resolveState=resolve;});return original(command,payload);};
   const pending=f.c._runMutation('pause_camera',{cameras:['front'],stream_type:scope});assert.equal(f.c.shadowRoot.querySelector('[data-preview-camera]').disabled,true);
   resolvePause({paused:true,phase:'paused'});await tick();resolveState({cameras:[{camera_id:'front',entity_id:'camera.front',name:'Front',switches:[]}],schedules:[],paused:{front:{active:true,phase:'paused',stream_type:scope}}});await pending;
   assert.equal(f.c._previewAllowed('camera.front'),false);assert.equal(f.c.shadowRoot.querySelector('[data-preview-camera]').disabled,true);
   f.c._applyState({cameras:f.c._cameras,schedules:[],paused:{},last_operations:{}});assert.equal(f.c._previewAllowed('camera.front'),true);
  }finally{f.close();}}
 });
 test(path+': event from another panel immediately removes the player and waits for state',async()=>{
  const f=await fixture();try{
   f.open();await tick();const node=f.made[0];assert.equal(node.isConnected,true);
   let resolveState;f.c._callIntegration=()=>new Promise(resolve=>{resolveState=resolve;});
   f.firePrivacy({preview_blocked:true,preview_entity_id:'camera.front'});assert.equal(node.isConnected,false);assert.equal(f.c._previewAllowed('camera.front'),false);
   await tick();resolveState({cameras:f.c._cameras,schedules:[],paused:{front:{active:true,phase:'paused',stream_type:'live_view'}}});await tick();
   assert.equal(f.c._previewAllowed('camera.front'),false);
  }finally{f.close();}
 });
 test(path+': unrelated events preserve a playing camera across instances and readback',async()=>{
  const f=await fixture();try{
   f.c._applyState({cameras:[{camera_id:'site-one:front',entity_id:'camera.front',name:'Front',switches:[]},{camera_id:'site-two:front',entity_id:'camera.other',name:'Other',switches:[]}],schedules:[],paused:{},last_operations:{}});
   f.open();await tick();const node=f.made[0];
   for(const event of [{camera_id:'site-one:front'},{camera_id:'site-two:front',preview_blocked:true,preview_entity_id:'camera.other'}]){
    let resolveState;f.c._callIntegration=()=>new Promise(resolve=>{resolveState=resolve;});
    f.firePrivacy(event);assert.equal(node.isConnected,true);await tick();
    resolveState({cameras:f.c._cameras,schedules:[],paused:{'site-one:front':{active:true,phase:'paused',stream_type:'recordings'}},last_operations:{}});await tick();assert.equal(node.isConnected,true); assert.equal(f.c.shadowRoot.querySelector('[data-camera-feedback=\"site-one:front\"] [data-camera-phase]').dataset.cameraPhase,'paused');
   }
  }finally{f.close();}
 });
 test(path+': native preview sound is opt-in, local, and resets on privacy',async()=>{
  const f=await fixture();try{
   class Stream extends f.w.HTMLElement {}
   f.w.customElements.define('ha-camera-stream',Stream);
   f.hass.states['camera.front']={entity_id:'camera.front',state:'streaming',attributes:{}};
   f.open();await tick();const stream=f.c.shadowRoot.querySelector('ha-camera-stream');const button=f.c.shadowRoot.querySelector('[data-preview-audio]');
   assert.ok(stream);assert.equal(stream.muted,true);assert.equal(stream.controls,false);assert.equal(stream.stateObj.entity_id,'camera.front');
   button.click();assert.equal(stream.muted,false);assert.equal(button.getAttribute('aria-pressed'),'true');
   f.c._applyState({cameras:f.c._cameras,schedules:[],paused:{},last_operations:{}});assert.equal(stream.isConnected,true);assert.equal(stream.muted,false);
   f.firePrivacy({preview_blocked:true,preview_entity_id:'camera.front'});assert.equal(stream.isConnected,false);assert.equal(stream.muted,true);
  }finally{f.close();}
 });
 test(path+': no stream player for a camera that is off or unavailable (QA D5, GET /undefined)',async()=>{
  for(const value of ['unavailable','off','unknown']){const f=await fixture();try{
   class Stream extends f.w.HTMLElement {}
   f.w.customElements.define('ha-camera-stream',Stream);
   f.hass.states['camera.front']={entity_id:'camera.front',state:value,attributes:{}};
   f.open();await tick();
   assert.equal(f.c.shadowRoot.querySelector('ha-camera-stream'),null,value);assert.equal(f.made.length,0,value);assert.equal(f.loads.length,0,value);
   f.hass.states['camera.front']={entity_id:'camera.front',state:'streaming',attributes:{}};
   f.c.hass={...f.hass};await tick();
   f.open();await tick();
   assert.ok(f.c.shadowRoot.querySelector('ha-camera-stream'),value+': the player mounts once the camera is on');
   f.hass.states['camera.front']={entity_id:'camera.front',state:value,attributes:{}};
   f.c.hass={...f.hass};await tick();
   assert.equal(f.c.shadowRoot.querySelector('ha-camera-stream'),null,value+': an open player closes when the camera goes off');
  }finally{f.close();}}
 });
 test(path+': the camera player is mounted without creating and dropping a picture-entity card (QA D5)',async()=>{
  // HA's player module already loaded: no card at all.
  let f=await fixture();try{
   f.w.customElements.define('ha-camera-stream',class extends f.w.HTMLElement{});
   f.hass.states['camera.front']={entity_id:'camera.front',state:'streaming',attributes:{}};
   f.open();await tick();
   assert.ok(f.c.shadowRoot.querySelector('ha-camera-stream'));assert.equal(f.made.length,0,'no picture-entity card is created');
  }finally{f.close();}
  // Not loaded yet: HA's camera more-info control loads it, still no card.
  f=await fixture({moreInfo:true});try{
   f.hass.states['camera.front']={entity_id:'camera.front',state:'streaming',attributes:{}};
   f.open();await tick();await tick();
   assert.deepEqual(f.imports,['camera']);assert.ok(f.c.shadowRoot.querySelector('ha-camera-stream'));assert.equal(f.made.length,0);
  }finally{f.close();}
 });
 test(path+': combined checkbox sends selected features and live view',async()=>{
  const f=await fixture();try{
   f.c._applyState({cameras:[{camera_id:'front',entity_id:'camera.front',name:'Front',switches:[],feature_scopes:['recordings']}],schedules:[],paused:{},last_operations:{}});
   f.c.shadowRoot.querySelector('[data-scope="recordings"]').click();
   const check=f.c.shadowRoot.querySelector('[data-combine-preview]');assert.equal(check.parentElement.hidden,false);check.checked=true;check.dispatchEvent(new f.w.Event('change'));
   let payload;f.c._runMutation=(_command,value)=>{payload=value;return true;};f.c.shadowRoot.querySelector('[data-action="pause-custom"]').click();
   assert.deepEqual(Array.from(payload.features),['recordings','live_view']);assert.equal(payload.stream_type,undefined);
  }finally{f.close();}
 });
 test(path+': recording-only mutation keeps the player mounted',async()=>{
  const f=await fixture();try{
   f.open();await tick();const node=f.made[0];
   const state={cameras:f.c._cameras,schedules:[],paused:{front:{active:true,phase:'paused',stream_type:'recordings'}},last_operations:{}};
   f.c._callIntegration=async command=>command==='get_state'?state:{paused:true,phase:'paused'};
   const pending=f.c._runMutation('pause_camera',{cameras:['front'],stream_type:'recordings'});
   assert.equal(node.isConnected,true);await pending;assert.equal(node.isConnected,true);
  }finally{f.close();}
 });
 test(path+': newer blocking event survives an older state read',async()=>{
  const f=await fixture();try{
   f.open();await tick();let reads=[];f.c._callIntegration=()=>new Promise(resolve=>reads.push(resolve));
   const old=f.c._connectIntegration();f.firePrivacy({preview_blocked:true,preview_entity_id:'camera.front'});
   assert.equal(f.c._previewAllowed('camera.front'),false);
   reads.shift()({cameras:f.c._cameras,schedules:[],paused:{},last_operations:{}});await old;await tick();
   assert.equal(f.c._previewAllowed('camera.front'),false);assert.equal(reads.length,1);
   reads.shift()({cameras:f.c._cameras,schedules:[],paused:{front:{active:true,phase:'paused',stream_type:'live_view'}},last_operations:{}});await tick();
   assert.equal(f.c._previewAllowed('camera.front'),false);
  }finally{f.close();}
 });
 test(path+': external transitions block only all and camera previews until off',async()=>{
  const f=await fixture();try{
   for(const scope of ['all','camera','live_view'])for(const phase of ['pausing','paused','partial','resuming','error']){
    f.c._applyState({cameras:f.c._cameras,schedules:[],paused:{},last_operations:{}});f.open();await tick();const node=f.made.at(-1);assert.equal(node.isConnected,true);
    f.c._applyState({cameras:f.c._cameras,schedules:[],paused:{front:{active:phase!=='partial',phase,stream_type:scope}},last_operations:{}});assert.equal(node.isConnected,false);assert.equal(f.c.shadowRoot.querySelector('[data-preview-camera]').disabled,true);
   }
   for(const scope of ['recordings','snapshots','audio_detection','main','sub','detect','motion','review_alerts','review_detections']){
    f.c._applyState({cameras:f.c._cameras,schedules:[],paused:{front:{active:true,phase:'paused',stream_type:scope}},last_operations:{}});assert.equal(f.c._previewAllowed('camera.front'),true);assert.equal(f.c.shadowRoot.querySelector('[data-preview-camera]').disabled,false);
   }
  }finally{f.close();}
 });

}
