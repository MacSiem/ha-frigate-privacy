// A camera whose privacy is being changed waits for the answer; the other cameras do not (S32).
// Only turning privacy on again never waits for its end.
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
      assert.ok([...f.r.querySelectorAll('[data-quick-all-minutes]')].every(b => !b.disabled), '"all" takes the cameras that are not private or about to be shown');
      assert.equal(f.button('[data-action="resume-all"]').disabled, true, 'one of these waits');
      assert.equal(await f.card._runMutation('extend_privacy', {cameras:['front'], duration_minutes:15}), false);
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

  const ids = f => JSON.stringify(f.waiting.map(call => [call.name, call.message.cameras]));
  const later = f => { const now = f.card.ownerDocument.defaultView.Date.now; f.card.ownerDocument.defaultView.Date.now = () => now() + 1000; };
  const row = (id, resumed) => ({camera_id:id, resumed, phase:resumed ? 'active' : 'partial', decision:{reason:resumed ? null : 'overruled'}});
  const toast = f => f.r.querySelector('.toast').textContent;

  test(sourcePath + ': S38 the administrator turns privacy on again while it ends', async () => {
    const f = await fixture(true);
    try {
      const ending = f.card._runMutation('resume_camera', {cameras:['front'], operation_id:'end'});
      const again = () => [...f.r.querySelectorAll('[data-quick-camera="front"]')];
      assert.equal(again().length, 3);
      assert.ok(again().every(b => !b.disabled));
      assert.equal(f.button('[data-resume-camera="front"]').disabled, true);
      assert.equal(f.button('[data-extend-camera="front"]'), null);
      again()[0].click(); await settle();
      assert.equal(ids(f), '[["resume_camera",["front"]]]', 'a second tap on "resume" is not a new wish');
      later(f); again()[0].click(); again()[0]?.click(); await settle();
      assert.equal(ids(f), '[["resume_camera",["front"]],["pause_camera",["front"]]]', 'sent once');
      assert.ok([...f.r.querySelectorAll('[data-camera-feedback="front"] [data-camera-pending]')].length);
      // The end that was broken off answers while the new request is under way.
      f.paused.front = {...record, phase:'partial', resume_blocked:true};
      f.waiting[0].resolve({ok:false, phase:'error', results:[row('front', false)]});
      assert.equal(await ending, false); await settle();
      assert.equal(toast(f), ''); assert.equal(f.card._error, '');
      assert.equal(f.card._cameraActions.front.pending, true);
      assert.equal(f.card._paused.front.phase, 'paused', 'nothing older is shown');
      f.paused.front = {...record};
      f.waiting[1].resolve({ok:true, phase:'paused', results:[{camera_id:'front', paused:true, phase:'paused'}]}); await settle();
      assert.equal(f.card._cameraActions.front.code, 'success');
      assert.equal(f.button('[data-resume-camera="front"]').disabled, false);
    } finally { f.close(); }
  });

  test(sourcePath + ': S38 the administrator resumes all, then pauses one or all again', async () => {
    for (const variant of [undefined, 'button', 'tile', 'compact']) for (const one of variant ? [false] : [true, false]) {
      const f = await fixture(true, variant ? {variant} : {});
      try {
        const ending = f.card._runMutation('resume_camera', {cameras:['front', 'back'], operation_id:'end-all'});
        later(f);
        const all = f.button(variant ? '[data-hat-action="pause_all_15"]' : '[data-quick-all-minutes="15"]');
        const resume = f.button(variant ? '[data-hat-action="resume_all"]' : '[data-action="resume-all"]');
        assert.equal(all.disabled, false, String(variant)); if (resume) assert.equal(resume.disabled, true);
        if (one) f.button('[data-quick-camera="back"]').click(); else all.click();
        (one ? f.button('[data-quick-camera="back"]') : f.button(variant ? '[data-hat-action="pause_all_15"]' : '[data-quick-all-minutes="15"]'))?.click();
        await settle();
        assert.equal(f.waiting.length, 2);
        assert.equal(JSON.stringify(f.waiting[1].message.cameras), one ? '["back"]' : '["front","back","yard"]');
        if (one) {
          delete f.paused.front;
          f.waiting[0].resolve({ok:false, phase:'error', results:[row('front', true), row('back', false)]});
          assert.equal(await ending, true, 'what was still asked for ended');
          assert.equal(f.card._cameraActions.front.code, 'success');
          assert.equal(f.card._cameraActions.back.pending, true);
        } else {
          f.waiting[0].resolve({ok:false, phase:'error', results:[row('front', false), row('back', false)]});
          await ending; await settle();
          assert.equal(toast(f), '');
        }
        for (const id of one ? ['back'] : ['front', 'back', 'yard']) f.paused[id] = {...record};
        f.waiting[1].resolve({ok:true, phase:'paused', results:f.waiting[1].message.cameras.map(id => ({camera_id:id, paused:true, phase:'paused'}))}); await settle();
        assert.equal(f.card._mutationOutcome.code, 'success');
      } finally { f.close(); }
    }
  });

  test(sourcePath + ': S38 an end on another card of the page is broken off without an error there', async () => {
    const f = await fixture(true, {variant:'button'});
    try {
      const ending = f.card._runMutation('resume_camera', {cameras:['front'], operation_id:'end'});
      const w = f.card.ownerDocument.defaultView, full = w.document.createElement('ha-frigate-privacy');
      f.paused.front = {...record, phase:'resuming'};
      full.setConfig({show_support:false}); w.document.body.append(full); full.hass = f.card._hass; await settle();
      full.shadowRoot.querySelector('[data-quick-camera="front"]').click(); await settle();
      assert.equal(ids(f), '[["resume_camera",["front"]],["pause_camera",["front"]]]');
      f.waiting[0].resolve({ok:false, phase:'error', results:[row('front', false)]}); await ending; await settle();
      assert.equal(toast(f), '');
      full.remove();
    } finally { f.close(); }
  });

  test(sourcePath + ': S38 a household member turns privacy on again while it ends', async () => {
    const button = (f, id, action) => f.r.querySelector(`[data-household-camera="${id}"] [data-household-${action}]`);
    const status = (f, id) => f.r.querySelector(`[data-household-camera="${id}"]`).dataset.householdStatus;
    for (const how of ['one', 'all then one', 'all']) {
      const f = await fixture(false);
      try {
        const start = how === 'one' ? button(f, 'front', 'resume') : f.button('[data-household-resume-all]');
        start.click(); await settle();
        assert.equal(button(f, 'front', 'pause').disabled, false); assert.equal(button(f, 'front', 'resume'), null);
        button(f, 'front', 'pause').click(); await settle();
        assert.equal(f.waiting.length, 1, 'a second tap is not a new wish');
        later(f);
        const again = () => how === 'all' ? f.button('[data-household-pause-all]') : button(f, 'front', 'pause');
        again().click(); again()?.click(); await settle();
        assert.equal(JSON.stringify(f.waiting.slice(1).map(call => call.message.cameras)), how === 'all' ? '[["front","back","yard"]]' : '[["front"]]');
        assert.equal(status(f, 'front'), 'starting');
        // The new request is answered first; the end that was broken off comes later and is older.
        if (how === 'all') f.paused.yard = {...record};
        f.waiting[1].resolve({ok:true, ...f.answer.household_state()}); await settle();
        assert.equal(status(f, 'front'), 'on');
        if (how === 'all then one') { assert.equal(status(f, 'back'), 'ending'); delete f.paused.back; }
        const message = toast(f), old = f.answer.household_state();
        old.cameras = old.cameras.map(item => item.camera_id === 'front' ? {...item, status:'incomplete', phase:'partial'} : item);
        const fresh = f.answer.household_state; let reads = 0; f.answer.household_state = () => { reads += 1; return fresh(); };
        f.waiting[0].resolve({ok:false, ...old});
        for (let i = 0; i < 3; i += 1) { await Promise.resolve(); assert.equal(status(f, 'front'), 'on'); }
        await settle();
        assert.equal(status(f, 'front'), 'on'); assert.equal(reads, 1, 'read again');
        assert.doesNotMatch(toast(f), /could not/);
        if (how !== 'all then one') assert.equal(toast(f), message); else assert.equal(status(f, 'back'), 'off');
      } finally { f.close(); }
    }
  });

  test(sourcePath + ': S41 a part asked for after an end that failed says that more is still paused', async () => {
    const f = await fixture(true);
    try {
      const asked = f.card._runMutation('pause_camera', {cameras:['front'], stream_type:'detect', operation_id:'part'});
      f.waiting[0].resolve({ok:false, phase:'partial', results:[{camera_id:'front', paused:false, phase:'paused', reason:'wider_privacy_not_ended'}]});
      assert.equal(await asked, false);
      assert.match(f.card._error, /more than you chose is still paused/);
    } finally { f.close(); }
  });

  test(sourcePath + ': S38 an end that really failed still says so', async () => {
    const f = await fixture(false);
    try {
      f.button('[data-household-resume-all]').click(); await settle(); later(f);
      f.r.querySelector('[data-household-camera="front"] [data-household-pause]').click(); await settle();
      f.waiting[0].resolve({ok:false, ...f.answer.household_state()}); await settle();
      assert.match(toast(f), /could not be fully turned off/, 'back is still private');
    } finally { f.close(); }
  });
}
