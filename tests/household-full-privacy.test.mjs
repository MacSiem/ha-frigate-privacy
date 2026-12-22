// The household card says "privacy on" only for complete, confirmed privacy.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {JSDOM} from 'jsdom';

const tick = () => new Promise(resolve => setTimeout(resolve, 0));
const settle = async () => { for (let i = 0; i < 6; i += 1) await tick(); };
const plain = value => JSON.parse(JSON.stringify(value));
const BASE = {off:{private:false, phase:'active'}, on:{private:true, phase:'paused'}, limited:{private:true, phase:'paused', partial_scope:true},
  incomplete:{private:true, phase:'partial'}, starting:{private:true, phase:'pausing'}, ending:{private:false, phase:'resuming'}};
const cam = (id, status, extra = {}) => ({camera_id:id, name:id, ends_at:null, schedule:false, partial_scope:false, status, can_turn_on:['off', 'limited', 'incomplete'].includes(status), ...BASE[status], ...extra});
const view = (cameras, extra = {}) => ({allowed:true, recovery_ready:true, frigate_stopped:false, cameras, ...extra});

for (const sourcePath of ['ha-frigate-privacy.js', 'custom_components/ha_frigate_privacy/www/ha-frigate-privacy-card.js']) {
  async function fixture({language = 'en', reply, config = {}, hass = {}}) {
    const dom = new JSDOM('<html><body></body></html>', {runScripts:'dangerously', pretendToBeVisual:true, url:'http://localhost/'}), w = dom.window;
    w.eval(readFileSync(new URL('../' + sourcePath, import.meta.url), 'utf8'));
    const card = w.document.createElement('ha-frigate-privacy'), calls = [];
    card.setConfig({show_support:false, ...config});
    w.document.body.append(card);
    card.hass = {language, themes:{darkMode:false}, config:{time_zone:'UTC'}, user:{id:'kid', is_admin:false, is_active:true}, connection:{connected:true}, states:{}, entities:{}, devices:{}, ...hass,
      callWS:async message => { calls.push(message); return reply(message.type.split('/').at(-1), message); }};
    await settle();
    const r = card.shadowRoot;
    return {w, card, r, calls, row:id => r.querySelector(`[data-household-camera="${id}"]`), pill:() => r.querySelector('.status-pill').textContent.trim(),
      buttons:id => [...r.querySelectorAll(`[data-household-camera="${id}"] button`)].map(b => b.textContent), close() { card.remove(); w.close(); }};
  }
  const show = (cameras, extra, language) => fixture({language, reply:() => view(cameras, extra)});

  test(sourcePath + ': a part paused by an administrator is named, never called private (PL, EN)', async () => {
    for (const [language, text, pill, buttons] of [
      ['pl', 'Administrator wstrzymał tylko część funkcji. Kamera może nadal nagrywać.', 'Prywatność częściowa', ['Włącz pełną prywatność', 'Wyłącz prywatność']],
      ['en', 'An administrator paused only some functions. The camera may still record.', 'Partly private', ['Turn full privacy on', 'Turn privacy off']]]) {
      const f = await show([cam('hall', 'limited'), cam('yard', 'on')], {}, language);
      try {
        assert.equal(f.row('hall').querySelector('.state-meta').textContent, text);
        assert.equal(f.pill(), pill);
        assert.deepEqual(f.buttons('hall'), buttons);
      } finally { f.close(); }
    }
  });

  test(sourcePath + ': the header label is true for every mix of cameras', async () => {
    for (const [states, label] of [[['on', 'on'], 'Privacy on'], [['off', 'off'], 'Privacy off'], [['on', 'off', 'off'], '1 of 3 private'], [['on', 'limited'], 'Partly private'],
      [['on', 'incomplete'], 'Privacy not complete'], [['on', 'starting'], 'Changing'], [['ending'], 'Changing'], [[], 'Privacy off']]) {
      const f = await show(states.map((state, i) => cam('c' + i, state)));
      try { assert.equal(f.pill(), label, states.join()); } finally { f.close(); }
    }
  });

  test(sourcePath + ': incomplete privacy offers another try; while privacy ends it can be turned on again', async () => {
    const f = await show([cam('a', 'incomplete'), cam('b', 'incomplete', {can_turn_on:false}), cam('c', 'starting'), cam('d', 'ending'), cam('e', 'incomplete', {schedule:true})]);
    try {
      assert.match(f.row('a').textContent, /may still record/);
      assert.deepEqual(['a', 'b', 'c', 'd', 'e'].map(f.buttons), [['Try again', 'Turn privacy off'], ['Turn privacy off'], [], ['Turn privacy on'], ['Try again']]);
      assert.match(f.row('c').textContent, /Turning privacy on…/);
      assert.match(f.row('d').textContent, /Turning privacy off…/);
    } finally { f.close(); }
  });

  test(sourcePath + ': "for all" covers partly private cameras and leaves out the ones a schedule holds', async () => {
    const f = await show([cam('off', 'off'), cam('part', 'limited'), cam('bad', 'incomplete'), cam('on', 'on'), cam('night', 'on', {schedule:true})]);
    try {
      f.r.querySelector('[data-household-pause-all]').click(); await settle();
      assert.deepEqual(plain(f.calls.at(-1)), {type:'ha_frigate_privacy/household_pause', cameras:['off', 'part', 'bad']});
      f.card._tapped.clear();
      f.r.querySelector('[data-household-resume-all]').click(); await settle();
      assert.deepEqual(plain(f.calls.at(-1)), {type:'ha_frigate_privacy/household_resume', cameras:['part', 'bad', 'on']});
    } finally { f.close(); }
    const all = await show([cam('on', 'on')]);
    try { assert.equal(all.r.querySelector('[data-household-pause-all]'), null); } finally { all.close(); }
  });

  test(sourcePath + ': the card shows, counts and changes only the cameras chosen in its settings', async () => {
    const f = await fixture({config:{cameras:['hall', 'camera.yard']}, reply:() => view([cam('hall', 'on'), cam('yard', 'off'), cam('secret', 'incomplete'), cam('attic', 'on')])});
    try {
      assert.equal(f.pill(), '1 of 2 private');
      assert.deepEqual([...f.r.querySelectorAll('[data-household-camera]')].map(row => row.dataset.householdCamera), ['hall', 'yard']);
      f.r.querySelector('[data-household-pause-all]').click(); await settle();
      assert.deepEqual(plain(f.calls.at(-1).cameras), ['yard']);
      f.card._tapped.clear();
      f.r.querySelector('[data-household-resume-all]').click(); await settle();
      assert.deepEqual(plain(f.calls.at(-1).cameras), ['hall']);
    } finally { f.close(); }
  });

  test(sourcePath + ': more than 64 cameras go in groups and one failed group is not hidden', async () => {
    const ids = Array.from({length:130}, (_, i) => 'c' + i);
    for (const failing of [null, 'refused', 'incomplete']) {
      const on = new Set();
      const f = await fixture({reply:(action, message) => {
        if (action === 'household_pause') {
          if (failing && message.cameras.includes('c0')) {
            if (failing === 'refused') return Promise.reject(Object.assign(new Error('x'), {code:'pause_failed'}));
            return view(ids.map(id => cam(id, 'off')), {ok:false});
          }
          message.cameras.forEach(id => on.add(id));
          return view(ids.map(id => cam(id, on.has(id) ? 'on' : 'off')), {ok:true});
        }
        return view(ids.map(id => cam(id, on.has(id) ? 'on' : 'off')));
      }});
      try {
        f.r.querySelector('[data-household-pause-all]').click(); await settle(); await settle();
        const sent = f.calls.filter(message => message.type.endsWith('household_pause')).map(message => plain(message.cameras));
        assert.deepEqual(sent.map(list => list.length), [64, 64, 2]);
        assert.deepEqual(sent.flat(), ids);
        assert.equal(f.r.querySelector('.toast').textContent, failing ? 'Privacy is not complete. The camera may still record.' : 'Done');
        assert.equal(f.pill(), failing ? '66 of 130 private' : 'Privacy on');
      } finally { f.close(); }
    }
  });

  test(sourcePath + ': a private camera whose live view may still work says so (PL, EN)', async () => {
    for (const [language, text] of [['pl', 'Nie nagrywa, ale podgląd może nadal działać.'], ['en', 'Not recording, but the live view may still work.']]) {
      const f = await show([cam('hall', 'on', {live_view_may_work:true}), cam('yard', 'on', {live_view_may_work:false}), cam('old', 'on'), cam('off', 'off')], {}, language);
      try {
        assert.equal(f.row('hall').querySelector('[data-household-live]').textContent, text);
        assert.deepEqual(['yard', 'old', 'off'].map(id => f.row(id).querySelector('[data-household-live]')), [null, null, null]);
        assert.match(f.r.querySelector('[data-household-controls] .helper').textContent, language === 'pl' ? /podgląd może nadal działać, karta mówi/ : /live view may still work, the card says so/);
      } finally { f.close(); }
    }
  });

  test(sourcePath + ': right after an action only its own cameras ignore a second tap', async () => {
    const state = {hall:'off', yard:'off'};
    const f = await fixture({reply:(action, message) => {
      if (action === 'household_pause') message.cameras.forEach(id => { state[id] = 'on'; });
      return view(Object.entries(state).map(([id, status]) => cam(id, status)), {ok:true});
    }});
    try {
      const sent = () => f.calls.filter(m => /household_(pause|resume)$/.test(m.type)).map(m => [m.type.split('_').at(-1), ...m.cameras].join(' '));
      f.r.querySelector('[data-household-pause="hall"]').click(); await settle();
      f.r.querySelector('[data-household-resume="hall"]').click(); await settle();
      f.r.querySelector('[data-household-pause-all]').click(); await settle();
      assert.deepEqual(sent(), ['pause hall', 'pause yard'], '"all" is for the other camera');
      f.r.querySelector('[data-household-resume-all]').click(); await settle();
      assert.equal(sent().length, 2);
    } finally { f.close(); }
  });

  test(sourcePath + ': while Frigate is stopped or state is being read nothing is claimed or offered', async () => {
    for (const [extra, label, text] of [[{frigate_stopped:true}, 'Not available now', /Frigate is stopped/], [{recovery_ready:false}, 'Checking cameras', /Checking the cameras/]]) {
      const f = await show([cam('hall', 'on')], extra);
      try {
        assert.equal(f.pill(), label);
        assert.match(f.r.querySelector('[data-household-locked]').textContent, text);
        assert.equal(f.r.querySelector('.household button'), null);
        assert.equal(f.row('hall'), null);
      } finally { f.close(); }
    }
  });

  test(sourcePath + ': a slow answer, a double tap and a held key send one request', async () => {
    let answer, state = cam('hall', 'off');
    const f = await fixture({reply:action => action === 'household_pause' ? new Promise(resolve => { answer = resolve; }) : view([state])});
    try {
      const sent = () => f.calls.filter(m => /household_(pause|resume)$/.test(m.type)).length;
      const button = f.r.querySelector('[data-household-pause="hall"]');
      button.focus(); button.click(); button.click(); await settle();
      assert.equal(sent(), 1);
      assert.match(f.row('hall').textContent, /Turning privacy on…/);
      assert.equal(f.pill(), 'Changing', 'not on before the answer');
      state = cam('hall', 'on'); answer(view([state], {ok:true})); await settle();
      const off = f.r.querySelector('[data-household-resume="hall"]');
      assert.equal(f.r.activeElement, off, 'keyboard focus stays in the row');
      off.click(); await settle();
      assert.equal(sent(), 1, 'the second tap does not turn privacy off again');
      const held = new f.w.KeyboardEvent('keydown', {key:'Enter', repeat:true, cancelable:true});
      off.dispatchEvent(held);
      assert.equal(held.defaultPrevented, true);
      f.card._tapped.set('hall', Date.now() - 800);
      off.click(); await settle();
      assert.equal(sent(), 2);
    } finally { f.close(); }
  });

  test(sourcePath + ': an older state answer never replaces the result of an action', async () => {
    let late; const answers = [];
    const f = await fixture({reply:action => {
      if (action === 'household_resume') return view([cam('hall', 'off')], {ok:true});
      answers.push(action);
      if (answers.length === 2) return new Promise(resolve => { late = resolve; });
      return view([cam('hall', answers.length === 1 ? 'on' : 'off')]);
    }});
    try {
      f.card._loadHousehold(true); await settle();
      f.r.querySelector('[data-household-resume="hall"]').click(); await settle();
      late(view([cam('hall', 'on')])); await settle();
      assert.equal(f.pill(), 'Privacy off');
      assert.equal(answers.length, 3, 'read once more instead');
    } finally { f.close(); }
  });

  test(sourcePath + ': an unconfirmed or refused request says what it means', async () => {
    const error = code => Promise.reject(Object.assign(new Error(code), {code}));
    for (const [answer, text] of [[() => view([cam('hall', 'incomplete')], {ok:false}), 'Prywatność nie jest pełna. Kamera może nadal nagrywać.'],
      [() => error('frigate_hard_stopped'), 'Frigate teraz nie działa. Spróbuj, gdy znów ruszy.'], [() => error('recovery_pending'), 'Frigate Privacy jeszcze się uruchamia. Spróbuj za chwilę.']]) {
      let reads = 0;
      const f = await fixture({language:'pl', reply:action => action === 'household_pause' ? answer() : (reads += 1, view([cam('hall', 'off')]))});
      try {
        f.r.querySelector('[data-household-pause="hall"]').click(); await settle();
        assert.equal(f.r.querySelector('.toast').textContent, text);
        if (text.startsWith('Fr')) assert.equal(reads, 2, 'the real state is read again');
      } finally { f.close(); }
    }
  });

  test(sourcePath + ': a failed read is not shown as a missing permission, and a scope change refreshes the card', async () => {
    let fail = true, state = cam('hall', 'limited');
    const f = await fixture({reply:() => fail ? Promise.reject(Object.assign(new Error('x'), {code:'timeout'})) : view([state])});
    try {
      assert.ok(f.r.querySelector('[data-household-failed]'));
      assert.doesNotMatch(f.r.querySelector('.body').textContent, /ask for access/);
      fail = false;
      const entities = {'sensor.hall_privacy_state':{entity_id:'sensor.hall_privacy_state', platform:'ha_frigate_privacy', translation_key:'privacy_state'}};
      const push = async full_privacy => { f.card.hass = {...f.card._hass, entities, states:{'sensor.hall_privacy_state':{state:'paused', attributes:{full_privacy}}}}; await settle(); };
      await push(false);
      assert.equal(f.pill(), 'Partly private');
      state = cam('hall', 'on'); await push(true);
      assert.equal(f.pill(), 'Privacy on', 'the second card follows a scope change with the same state');
    } finally { f.close(); }
  });

  test(sourcePath + ': the row shows until when privacy lasts', async () => {
    const f = await show([cam('hall', 'on', {ends_at:new Date(Date.now() + 3600000).toISOString()})]);
    try { assert.match(f.row('hall').querySelector('.state-meta').textContent, /^Private until \d/); } finally { f.close(); }
  });

  test(sourcePath + ': small sizes never count a partly paused camera as paused', async () => {
    const entities = {}, devices = {}, states = {};
    for (const [id, full_privacy] of [['hall', true], ['yard', false]]) {
      entities[`sensor.${id}_privacy_state`] = {entity_id:`sensor.${id}_privacy_state`, platform:'ha_frigate_privacy', translation_key:'privacy_state', device_id:id};
      devices[id] = {name:id, identifiers:[['ha_frigate_privacy', id]]};
      states[`sensor.${id}_privacy_state`] = {state:'paused', attributes:{full_privacy, resume_blocked:false}};
    }
    for (const variant of ['button', 'tile', 'compact']) for (const [language, value, detail] of [['pl', 'Tylko część', 'Kamera może nadal nagrywać'], ['en', 'Only partly', 'A camera may still record']]) {
      const f = await fixture({language, config:{type:'custom:ha-frigate-privacy', variant}, hass:{entities, devices, states}, reply:() => view([])});
      try {
        const small = f.r.querySelector('[data-fp-small]');
        assert.match(small.textContent, new RegExp(value));
        assert.match(small.innerHTML, new RegExp(detail));
        assert.doesNotMatch(small.textContent, /Wstrzymane|All paused/);
        assert.equal(small.querySelector('[data-state]').dataset.state, 'warn');
      } finally { f.close(); }
    }
  });
}
