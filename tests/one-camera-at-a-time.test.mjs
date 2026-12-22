// A camera whose privacy is being changed waits for the answer; the other cameras do not (S32).
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {JSDOM} from 'jsdom';

const tick = () => new Promise(resolve => setTimeout(resolve, 0));
const settle = async () => { for (let i = 0; i < 6; i += 1) await tick(); };
const record = {active:true, phase:'paused', stream_type:'all', ends_at:null, source:'manual'};
const cam = (id, on) => ({camera_id:id, name:id, ends_at:null, schedule:false, partial_scope:false, status:on ? 'on' : 'off', private:on, phase:on ? 'paused' : 'active', can_turn_on:!on});

for (const sourcePath of ['ha-frigate-privacy.js', 'custom_components/ha_frigate_privacy/www/ha-frigate-privacy-card.js']) {
  async function fixture(admin, config = {}) {
    const dom = new JSDOM('<html><body></body></html>', {runScripts:'dangerously', pretendToBeVisual:true, url:'http://localhost/'}), w = dom.window;
    w.eval(readFileSync(new URL('../' + sourcePath, import.meta.url), 'utf8'));
    const card = w.document.createElement('ha-frigate-privacy'), waiting = [], paused = {front:{...record}, back:{...record}};
    const answer = {
      get_state:() => ({cameras:['front', 'back', 'yard'].map(id => ({camera_id:id, name:id})), schedules:[], last_operations:{}, paused:JSON.parse(JSON.stringify(paused))}),
      household_state:() => ({allowed:!admin, recovery_ready:true, frigate_stopped:false, cameras:['front', 'back', 'yard'].map(id => cam(id, !!paused[id]))}),
    };
    card.setConfig({show_support:false, ...config}); w.document.body.append(card);
    card.hass = {language:'en', themes:{darkMode:false}, config:{time_zone:'UTC'}, user:{id:'one', is_admin:admin, is_active:true}, connection:{connected:true}, states:{}, entities:{}, devices:{},
      callWS:message => { const name = message.type.split('/').at(-1); return answer[name] ? Promise.resolve(answer[name]()) : new Promise(resolve => waiting.push({name, message, resolve})); }};
    await settle();
    const r = card.shadowRoot;
    return {card, r, waiting, paused, answer, button:selector => r.querySelector(selector), close() { card.remove(); w.close(); }};
  }

  test(sourcePath + ': the administrator changes another camera while one end waits', async () => {
    const f = await fixture(true);
    try {
      const ending = f.card._runMutation('resume_camera', {cameras:['front'], operation_id:'end-front'});
      assert.equal(f.button('[data-resume-camera="front"]').disabled, true);
      assert.equal(f.button('[data-resume-camera="back"]').disabled, false);
      assert.ok([...f.r.querySelectorAll('[data-quick-camera="yard"]')].every(b => !b.disabled));
      assert.ok([...f.r.querySelectorAll('[data-quick-all-minutes]')].every(b => !b.disabled), '"all" takes only the cameras that are not private');
      assert.equal(f.button('[data-action="resume-all"]').disabled, true, 'one of these waits');
      assert.equal(await f.card._runMutation('pause_camera', {cameras:['front'], stream_type:'all'}), false);
      f.button('[data-quick-camera="yard"]').click(); await settle();
      assert.equal(JSON.stringify(f.waiting.map(call => call.message.cameras)), '[["front"],["yard"]]');
      f.paused.yard = {...record};
      f.waiting[1].resolve({ok:true, phase:'paused', results:[{camera_id:'yard', paused:true, phase:'paused'}]}); await settle();
      assert.equal(f.card._cameraActions.yard.code, 'success');
      assert.equal(f.card._cameraActions.front.pending, true);
      assert.equal(f.button('[data-resume-camera="yard"]').disabled, false);
      assert.equal(f.button('[data-resume-camera="front"]').disabled, true, 'still waits');
      delete f.paused.front;
      f.waiting[0].resolve({ok:true, phase:'active', results:[{camera_id:'front', resumed:true, phase:'active'}]});
      assert.equal(await ending, true);
      assert.ok([...f.r.querySelectorAll('[data-quick-camera="front"]')].every(b => !b.disabled));
    } finally { f.close(); }
  });

  test(sourcePath + ': a household member changes another camera while one end waits', async () => {
    const f = await fixture(false), button = (id, action) => f.r.querySelector(`[data-household-camera="${id}"] [data-household-${action}]`);
    try {
      button('front', 'resume').click(); await settle();
      assert.match(f.r.querySelector('[data-household-camera="front"]').textContent, /Turning privacy off/);
      assert.equal(button('back', 'resume').disabled, false);
      assert.equal(button('yard', 'pause').disabled, false);
      assert.equal(f.button('[data-household-pause-all]').disabled, false);
      button('yard', 'pause').click(); await settle();
      assert.equal(JSON.stringify(f.waiting.map(call => [call.name, call.message.cameras])), '[["household_resume",["front"]],["household_pause",["yard"]]]');
      f.paused.yard = {...record};
      f.waiting[1].resolve({ok:true, ...f.answer.household_state()}); await settle();
      assert.equal(f.r.querySelector('[data-household-camera="yard"]').dataset.householdStatus, 'on');
      assert.equal(f.r.querySelector('[data-household-camera="front"]').dataset.householdStatus, 'ending', 'still waits');
      delete f.paused.front;
      f.waiting[0].resolve({ok:true, ...f.answer.household_state()}); await settle();
      assert.equal(f.r.querySelector('[data-household-camera="front"]').dataset.householdStatus, 'off');
      assert.equal(button('front', 'pause').disabled, false);
    } finally { f.close(); }
  });
}
