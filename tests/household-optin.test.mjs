import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {JSDOM} from 'jsdom';

const tick = () => new Promise(resolve => setTimeout(resolve, 0));
const settle = async () => { for (let i = 0; i < 6; i += 1) await tick(); };
const plain = value => JSON.parse(JSON.stringify(value));
const XSS = '<img src=x onerror="window.__xss=1">';

for (const sourcePath of ['ha-frigate-privacy.js', 'custom_components/ha_frigate_privacy/www/ha-frigate-privacy-card.js']) {
  async function fixture({admin = false, language = 'en', household, state, config = {}, reply} = {}) {
    const dom = new JSDOM('<html><body></body></html>', {runScripts:'dangerously', pretendToBeVisual:true, url:'http://localhost/'}), w = dom.window;
    w.eval(readFileSync(new URL('../' + sourcePath, import.meta.url), 'utf8'));
    const card = w.document.createElement('ha-frigate-privacy');
    card.setConfig({show_support:false, ...config});
    w.document.body.append(card);
    const calls = [];
    card.hass = {language, themes:{darkMode:false}, config:{time_zone:'UTC'}, user:{id:admin ? 'owner' : 'kid', is_admin:admin, is_active:true},
      connection:{connected:true}, states:{}, entities:{}, devices:{},
      callWS:async message => {
        calls.push(message);
        const action = message.type.split('/').at(-1);
        if (reply) { const answer = await reply(message, action); if (answer !== undefined) return answer; }
        if (action === 'household_state') return household ?? {allowed:false};
        if (action === 'get_state') return JSON.parse(JSON.stringify(state));
        if (action === 'get_periods') return null;
        throw Object.assign(new Error('unexpected ' + message.type), {code:'unknown'});
      }};
    await settle();
    return {w, card, r:card.shadowRoot, calls, close() { card.remove(); w.close(); }};
  }
  const view = (cameras, extra = {}) => ({allowed:true, recovery_ready:true, cameras, ...extra});

  test(sourcePath + ': with the option off a household member sees one calm sentence', async () => {
    const f = await fixture();
    try {
      assert.ok(f.r.querySelector('[data-household]'));
      assert.equal(f.r.querySelector('[data-household-controls]'), null);
      assert.deepEqual(f.calls.map(m => m.type), ['ha_frigate_privacy/household_state']);
    } finally { f.close(); }
  });

  test(sourcePath + ': with the option on a household member pauses and resumes, names are escaped', async () => {
    let household = view([
      {camera_id:'bedroom', name:XSS, private:false, phase:'active', ends_at:null, schedule:false},
      {camera_id:'hall', name:'Hall', private:true, phase:'paused', ends_at:null, schedule:true},
    ]);
    const f = await fixture({household, reply:async (message, action) => {
      if (action === 'household_pause') { household = view([{...household.cameras[0], private:true, phase:'paused'}, household.cameras[1]], {ok:true}); return household; }
      if (action === 'household_resume') return view(household.cameras.map(cam => cam.camera_id === 'bedroom' ? {...cam, private:false, phase:'active'} : cam), {ok:true});
      return undefined;
    }});
    try {
      const section = f.r.querySelector('[data-household-controls]');
      assert.ok(section, 'opt-in controls replace the instructions');
      assert.equal(f.r.querySelector('[data-household]'), null);
      assert.equal(f.w.__xss, undefined);
      assert.equal(section.querySelector('img'), null, 'camera names are text');
      assert.match(section.textContent, /<img src=x/);
      assert.equal(f.r.querySelector('.tabs'), null, 'no administrator tabs');
      // A schedule-held camera has no off button for a household member.
      assert.equal(f.r.querySelector('[data-household-resume="hall"]'), null);
      assert.match(f.r.querySelector('[data-household-camera="hall"]').textContent, /Private \(schedule\)/);
      f.r.querySelector('[data-household-pause="bedroom"]').click();
      await settle();
      assert.deepEqual(plain(f.calls.at(-1)), {type:'ha_frigate_privacy/household_pause', cameras:['bedroom']});
      f.card._tapped.clear();  // the guard against a second tap has its own test
      f.r.querySelector('[data-household-resume="bedroom"]').click();
      await settle();
      assert.deepEqual(plain(f.calls.at(-1)), {type:'ha_frigate_privacy/household_resume', cameras:['bedroom']});
      assert.ok(f.r.querySelector('[data-household-pause="bedroom"]'));
      const admin = f.calls.filter(m => !/household_(state|pause|resume)$/.test(m.type));
      assert.deepEqual(plain(admin), [], 'no admin-only command');
    } finally { f.close(); }
  });

  test(sourcePath + ': allowed household members are not told the card is for administrators only', async () => {
    const cameras = [{camera_id:'hall', name:'Hall', private:false, phase:'active', ends_at:null, schedule:false}];
    for (const [language, off, on] of [['en', 'Privacy off', 'Privacy on'], ['pl', 'Prywatność wyłączona', 'Prywatność włączona']]) {
      const f = await fixture({language, household:view(cameras), reply:async (message, action) => action === 'household_pause' ? view([{...cameras[0], private:true, phase:'paused'}], {ok:true}) : undefined});
      try {
        assert.equal(f.r.querySelector('.notice.error'), null);
        assert.doesNotMatch(f.r.querySelector('.card').textContent, /administrator/i);
        assert.equal(f.r.querySelector('.status-pill').textContent.trim(), off);
        f.r.querySelector('[data-household-pause="hall"]').click();
        await settle();
        assert.equal(f.r.querySelector('.status-pill').textContent.trim(), on);
      } finally { f.close(); }
    }
  });

  test(sourcePath + ': State tab keeps the phase beside the name and the stream limits on their own full row', async () => {
    const f = await fixture({admin:true, config:{default_tab:'state'}, state:adminState({paused:{front:{active:true, phase:'paused', name:'Front', ends_at:null}}})});
    try {
      const row = f.r.querySelector('.state-row');
      const children = [...row.children];
      assert.ok(children[1].classList.contains('phase'));
      assert.ok(children[2].hasAttribute('data-stream-boundary'));
      assert.match(f.r.querySelector('style').textContent, /\.state-row > \[data-stream-boundary\] \{ grid-column: 1 \/ -1; \}/);
    } finally { f.close(); }
  });

  test(sourcePath + ': option switched off meanwhile falls back to the calm sentence (PL)', async () => {
    const f = await fixture({language:'pl', household:view([{camera_id:'hall', name:'Hol', private:false, phase:'active', ends_at:null, schedule:false}]),
      reply:async (message, action) => action === 'household_pause' ? Promise.reject(Object.assign(new Error('no'), {code:'unauthorized'})) : undefined});
    try {
      assert.match(f.r.querySelector('[data-household-controls]').textContent, /Włącz prywatność/);
      f.r.querySelector('[data-household-pause="hall"]').click();
      await settle();
      assert.equal(f.r.querySelector('[data-household-controls]'), null);
      assert.ok(f.r.querySelector('[data-household]'));
      assert.match(f.r.querySelector('.toast').textContent, /Administrator wyłączył/);
    } finally { f.close(); }
  });

  const adminState = extra => ({cameras:[{camera_id:'front', entity_id:'camera.front', name:'Front', switches:[]}, {camera_id:'back', entity_id:'camera.back', name:'Back', switches:[]}],
    schedules:[], paused:{}, last_operations:{}, recovery_ready:true, ...extra});

  test(sourcePath + ': administrator switches the household option from the Actions tab', async () => {
    const f = await fixture({admin:true, state:adminState({household_can_pause:false}), config:{default_tab:'actions'},
      reply:async (message, action) => action === 'set_household' ? null : undefined});
    try {
      const toggle = f.r.querySelector('[data-household-toggle]');
      assert.ok(toggle);
      assert.equal(toggle.checked, false);
      toggle.checked = true;
      toggle.dispatchEvent(new f.w.Event('change'));
      await settle();
      assert.deepEqual(plain(f.calls.find(m => m.type.endsWith('/set_household'))), {type:'ha_frigate_privacy/set_household', enabled:true});
      assert.equal(f.calls.filter(m => m.type.endsWith('/household_state')).length, 0, 'administrators use the full state');
    } finally { f.close(); }
  });

  test(sourcePath + ': schedule targets cameras and Frigate groups, list shows the target, values are escaped', async () => {
    const state = adminState({camera_groups:[{name:XSS, cameras:['front']}],
      schedules:[{id:'s1', enabled:true, days:[1], startHour:20, startMin:0, endHour:21, endMin:0, label:'Night', cameras:['back']}]});
    const f = await fixture({admin:true, state, config:{default_tab:'schedule'},
      reply:async (message, action) => action === 'set_schedule' ? {ok:true, schedules:[...state.schedules, message.schedule]} : undefined});
    try {
      assert.match(f.r.querySelector('[data-schedule-target]').textContent, /^Back$/);
      assert.equal(f.r.querySelector('[data-schedule-targets] img'), null);
      assert.equal(f.w.__xss, undefined);
      f.r.querySelector('[data-schedule-camera="front"]').click();
      await settle();
      f.r.querySelector('[data-schedule-group]').click();
      await settle();
      assert.equal(f.r.querySelector('[data-schedule-camera="front"]').getAttribute('aria-pressed'), 'true');
      f.r.querySelector('[data-action="save-schedule"]').click();
      await settle();
      const saved = f.calls.find(m => m.type.endsWith('/set_schedule'));
      assert.deepEqual(plain(saved.schedule.cameras), ['front']);
      assert.deepEqual(plain(saved.schedule.camera_groups), [XSS]);
    } finally { f.close(); }
  });

  test(sourcePath + ': household view refreshes at once when a privacy sensor changes elsewhere (QA O2)', async () => {
    let household = view([{camera_id:'bedroom', name:'Bedroom', private:true, phase:'paused', ends_at:null, schedule:false}]);
    const f = await fixture({reply:async (message, action) => action === 'household_state' ? household : undefined});
    try {
      assert.ok(f.r.querySelector('[data-household-resume="bedroom"]'));
      const entities = {'sensor.bedroom_privacy_state':{entity_id:'sensor.bedroom_privacy_state', platform:'ha_frigate_privacy', translation_key:'privacy_state'}};
      const base = f.card._hass;
      f.card.hass = {...base, entities, states:{'sensor.bedroom_privacy_state':{state:'paused'}}};
      await settle();
      const before = f.calls.filter(m => m.type.endsWith('/household_state')).length;
      // Resumed from another device: the integration's own sensor changes, no event reaches a household member.
      household = view([{camera_id:'bedroom', name:'Bedroom', private:false, phase:'active', ends_at:null, schedule:false}]);
      f.card.hass = {...base, entities, states:{'sensor.bedroom_privacy_state':{state:'active'}}};
      await settle();
      assert.equal(f.calls.filter(m => m.type.endsWith('/household_state')).length, before + 1);
      assert.ok(f.r.querySelector('[data-household-pause="bedroom"]'), 'the card shows the camera as visible again');
      assert.match(f.r.querySelector('[data-household-camera="bedroom"]').textContent, /Visible/);
      // An unrelated hass update does not reload.
      f.card.hass = {...base, entities, states:{'sensor.bedroom_privacy_state':{state:'active'}, 'light.x':{state:'on'}}};
      await settle();
      assert.equal(f.calls.filter(m => m.type.endsWith('/household_state')).length, before + 1);
    } finally { f.close(); }
  });

  test(sourcePath + ': schedule camera and group buttons keep whole names (QA D3)', async () => {
    const long = 'Front door camera with a very long name';
    const state = adminState({cameras:[{camera_id:'front', entity_id:'camera.front', name:long, switches:[]}], camera_groups:[{name:'Inside', cameras:['front']}]});
    const f = await fixture({admin:true, state, config:{default_tab:'schedule'}});
    try {
      const camera = f.r.querySelector('[data-schedule-camera="front"]'), group = f.r.querySelector('[data-schedule-group="Inside"]');
      for (const button of [camera, group]) {
        assert.ok(button.classList.contains('target-btn'));
        assert.equal(button.classList.contains('day-btn'), false, 'not the fixed-width day button');
      }
      assert.equal(camera.getAttribute('title'), long);
      assert.equal(group.getAttribute('title'), 'Group Inside');
      assert.ok(camera.parentElement.classList.contains('targets'));
      const css = f.r.querySelector('style').textContent;
      assert.match(css, /\.form-grid > \.field \{ min-width: 0; \}/, 'a long name never widens the form past the card');
      assert.match(css, /\.targets \{ display: flex; flex-wrap: wrap;/);
      assert.match(css, /\.target-btn \{[^}]*width: auto; min-width: 0;[^}]*padding-inline: 12px;[^}]*white-space: nowrap; overflow: hidden; text-overflow: ellipsis;/);
    } finally { f.close(); }
  });

  test(sourcePath + ': ended pause whose restream go2rtc could not restore says what happened (QA D2)', async () => {
    for (const [language, pattern] of [['pl', /Prywatność wyłączona: kamera jest znów włączona.*port 1984.*restarcie Frigate.*co 30 s/], ['en', /Privacy is off: the camera is on again.*port 1984.*Frigate restart.*every 30 s/]]) {
      const record = {camera_id:'front', phase:'active', active:false, stream_type:'all', source:'manual',
        restream:{status:'restore_failed', reason:'go2rtc_unreachable', cut:0, uncovered:0, open_sessions:0, verified_at:null, reapplied:0}};
      const f = await fixture({admin:true, language, state:adminState({last_operations:{front:record}})});
      try {
        const note = f.r.querySelector('[data-restream-ended]');
        assert.ok(note, language);
        assert.match(note.textContent, pattern);
        assert.equal(f.r.querySelector('[data-restream-status="detached"]'), null, 'never "restream removed" for an ended pause');
      } finally { f.close(); }
    }
  });

  test(sourcePath + ': targets of unknown earlier state left off after a pause are named (owner 21.12)', async () => {
    for (const [language, text] of [['pl', 'Stan sprzed pauzy nieznany. Pozostawiono wyłączone: Front Door, Front Door Motion. Włącz ręcznie, jeśli trzeba.'], ['en', 'State before the pause unknown. Left off: Front Door, Front Door Motion. Turn on manually if needed.']]) {
      const record = {camera_id:'front', phase:'active', active:false, stream_type:'all', source:'manual',
        unknown_left_off:['camera.front', 'switch.front_motion'], unknown_left_off_names:['Front Door', 'Front Door Motion']};
      const f = await fixture({admin:true, language, state:adminState({last_operations:{front:record}})});
      try {
        const note = f.r.querySelector('[data-unknown-left-off]');
        assert.ok(note, language);
        assert.equal(note.textContent, text, 'the same names and wording as the notification');
        assert.doesNotMatch(note.textContent, /HA camera entity|Encja kamery HA/);
      } finally { f.close(); }
    }
    const f = await fixture({admin:true, state:adminState({last_operations:{front:{camera_id:'front', phase:'active', active:false, stream_type:'all', source:'manual'}}})});
    try { assert.equal(f.r.querySelector('[data-unknown-left-off]'), null); } finally { f.close(); }
  });

  test(sourcePath + ': an on target being checked as a possible echo is never shown as confirmed (QA D8)', async () => {
    for (const [language, pattern] of [['pl', /Sprawdzam zmianę spoza Frigate Privacy \(do 10 s\)/], ['en', /Checking a change made outside Frigate Privacy \(up to 10 s\)/]]) {
      const record = {camera_id:'front', phase:'partial', active:true, stream_type:'all', source:'manual',
        verifying_targets:['switch.front_motion'], target_outcomes:{'switch.front_motion':'paused', 'switch.front_detect':'paused'}};
      const f = await fixture({admin:true, language, state:adminState({paused:{front:record}})});
      try {
        const note = f.r.querySelector('[data-verifying]');
        assert.ok(note, language);
        assert.match(note.textContent, pattern);
        assert.equal(f.r.querySelector('[data-confirmed-stopped]'), null, 'nothing confirmed while checking');
      } finally { f.close(); }
    }
  });

  test(sourcePath + ': a pause being re-applied after a restart says privacy is being restored (QA O1)', async () => {
    for (const [language, pattern] of [['pl', /Przywracam prywatność po restarcie Home Assistant.*Prywatność pozostaje włączona/], ['en', /Restoring privacy after the Home Assistant restart.*Privacy stays on/]]) {
      const record = {camera_id:'front', phase:'paused', active:true, stream_type:'all', source:'manual'};
      const f = await fixture({admin:true, language, state:adminState({paused:{front:record}, reapplying:['front']})});
      try {
        const note = f.r.querySelector('[data-reapplying="front"]');
        assert.ok(note, language);
        assert.match(note.textContent, pattern);
      } finally { f.close(); }
    }
    const f = await fixture({admin:true, state:adminState({paused:{front:{camera_id:'front', phase:'paused', active:true, stream_type:'all', source:'manual'}}})});
    try { assert.equal(f.r.querySelector('[data-reapplying]'), null, 'no note once the targets read back off'); } finally { f.close(); }
  });

  test(sourcePath + ': outcomes stored before a restart are not shown as confirmed while re-applying (QA D6b)', async () => {
    const record = {camera_id:'front', phase:'partial', active:true, stream_type:'all', source:'manual',
      target_outcomes:{'switch.front_recordings':'paused', 'switch.front_snapshots':'paused'}, channel_outcomes:{birdseye:'paused'}};
    for (const language of ['pl', 'en']) {
      const f = await fixture({admin:true, language, state:adminState({paused:{front:record}, reapplying:['front']})});
      try {
        assert.equal(f.r.querySelector('[data-confirmed-stopped]'), null, language);
        const note = f.r.querySelector('[data-reapply-unconfirmed]');
        assert.ok(note, language);
        assert.match(note.textContent, language === 'pl' ? /Nie potwierdzono po restarcie Home Assistant/ : /Not confirmed since the Home Assistant restart/);
      } finally { f.close(); }
    }
    const f = await fixture({admin:true, state:adminState({paused:{front:{...record, phase:'paused'}}})});
    try { assert.ok(f.r.querySelector('[data-confirmed-stopped]'), 'confirmed again after the re-apply'); } finally { f.close(); }
  });

  test(sourcePath + ': paused camera shows restream status, open sessions and who turned privacy on', async () => {
    const record = {camera_id:'front', phase:'paused', active:true, stream_type:'all', source:'manual', request_user_id:'u1',
      restream:{status:'detached', reason:null, cut:1, uncovered:0, open_sessions:2, verified_at:'2026-12-20T10:00:00+00:00', reapplied:0}};
    const f = await fixture({admin:true, language:'pl', state:adminState({paused:{front:record}, users:{u1:{name:XSS, admin:false}}})});
    try {
      const status = f.r.querySelector('[data-restream-status="detached"]');
      assert.ok(status);
      assert.match(status.textContent, /Obraz z Frigate odcięty \(strumienie: 1\).*Kto oglądał już wcześniej \(2\)/);
      const audit = f.r.querySelector('[data-audit]');
      assert.match(audit.textContent, /^Włączył: <img src=x.*\(domownik\)$/);
      assert.equal(audit.querySelector('img'), null);
      assert.equal(f.w.__xss, undefined);
    } finally { f.close(); }
  });

  test(sourcePath + ': a picture that may not be cut is never left without a sentence', async () => {
    const base = {camera_id:'front', phase:'paused', active:true, stream_type:'all', source:'manual'};
    for (const [language, text] of [['en', /not known whether the picture is cut.*Others may still see the picture/], ['pl', /Nie wiadomo, czy obraz jest odcięty.*Inni mogą nadal widzieć obraz/]])
      for (const reason of ['frigate_config_unavailable', 'camera_not_in_config', 'stream_topology_unknown']) {
        const f = await fixture({admin:true, language, state:adminState({paused:{front:{...base, restream:{status:'unknown', reason, cut:0, uncovered:0, open_sessions:0}}}})});
        try { assert.match(f.r.querySelector('[data-restream-status="unknown"]').textContent, text, reason); } finally { f.close(); }
      }
    for (const status of ['pending', 'partial', 'unavailable', 'failed', 'restore_failed', 'unsupported', 'unknown']) {
      const f = await fixture({admin:true, state:adminState({paused:{front:{...base, restream:{status, reason:null, cut:0, uncovered:1, open_sessions:0}}}})});
      try { assert.ok(f.r.querySelector(`[data-restream-status="${status}"]`)?.textContent.trim(), status); } finally { f.close(); }
    }
  });

  test(sourcePath + ': unsupported restream explains the Frigate role or version', async () => {
    const base = {camera_id:'front', phase:'partial', active:true, stream_type:'all', source:'manual'};
    for (const [reason, text] of [['frigate_admin_required', /no administrator role in Frigate/], ['frigate_version', /needs Frigate 0\.17 or newer/]]) {
      const f = await fixture({admin:true, state:adminState({paused:{front:{...base, restream:{status:'unsupported', reason, cut:0, uncovered:0, open_sessions:0}}}})});
      try { assert.match(f.r.querySelector('[data-restream-status="unsupported"]').textContent, text); } finally { f.close(); }
    }
  });
}

for (const sourcePath of ['ha-frigate-privacy.js', 'custom_components/ha_frigate_privacy/www/ha-frigate-privacy-card.js']) {
  const plain = value => JSON.parse(JSON.stringify(value));
  async function admin({language = 'en', state, config = {}}) {
    const dom = new JSDOM('<html><body></body></html>', {runScripts:'dangerously', pretendToBeVisual:true, url:'http://localhost/'}), w = dom.window;
    w.eval(readFileSync(new URL('../' + sourcePath, import.meta.url), 'utf8'));
    const card = w.document.createElement('ha-frigate-privacy');
    card.setConfig({show_support:false, ...config});
    w.document.body.append(card);
    const calls = [];
    card.hass = {language, themes:{darkMode:false}, config:{time_zone:'UTC'}, user:{id:'owner', is_admin:true, is_active:true},
      connection:{connected:true}, states:{}, entities:{}, devices:{},
      callWS:async message => { calls.push(message); const action = message.type.split('/').at(-1);
        if (action === 'get_state') return JSON.parse(JSON.stringify(state)); if (action === 'get_periods') return null; if (action === 'set_restream_literal') return null;
        throw new Error('unexpected ' + message.type); }};
    await settle();
    return {w, card, r:card.shadowRoot, calls, close() { card.remove(); w.close(); }};
  }
  const base = extra => ({cameras:[{camera_id:'front', entity_id:'camera.front', name:'Front', switches:[]}], schedules:[], paused:{}, last_operations:{}, recovery_ready:true, ...extra});

  test(sourcePath + ': a literal camera password keeps the restream and the card says why (PL and EN)', async () => {
    const record = {camera_id:'front', phase:'paused', active:true, stream_type:'all', source:'manual',
      restream:{status:'unsupported', reason:'literal_credentials', cut:0, uncovered:1, open_sessions:null}};
    for (const [language, text] of [['en', /password is written in the Frigate config.*add-on log.*\{FRIGATE_\*\}/], ['pl', /hasło kamery jest wpisane wprost.*logu dodatku.*\{FRIGATE_\*\}/]]) {
      const f = await admin({language, state:base({paused:{front:record}})});
      try { assert.match(f.r.querySelector('[data-restream-status="unsupported"]').textContent, text); } finally { f.close(); }
    }
  });

  test(sourcePath + ': the literal-password opt-in is an explicit, warned administrator switch', async () => {
    const f = await admin({state:base({restream_literal_credentials:false}), config:{default_tab:'actions'}});
    try {
      const section = f.r.querySelector('[data-literal-admin]');
      assert.match(section.textContent, /\{FRIGATE_\*\}/);
      assert.match(section.textContent, /password goes to the Frigate log/);
      const toggle = section.querySelector('[data-literal-toggle]');
      assert.equal(toggle.checked, false, 'off by default');
      toggle.checked = true; toggle.dispatchEvent(new f.w.Event('change')); await settle();
      assert.deepEqual(plain(f.calls.find(m => m.type.endsWith('/set_restream_literal'))), {type:'ha_frigate_privacy/set_restream_literal', enabled:true});
    } finally { f.close(); }
  });

  test(sourcePath + ': collapsed details keep their arrow', () => {
    const css = readFileSync(new URL('../' + sourcePath, import.meta.url), 'utf8');
    assert.doesNotMatch(css, /(?:^|[,}\s])summary\s*\{[^}]*display:\s*flex/m);
    assert.match(css, /summary\{display:list-item;list-style-position:inside/);
  });
}
