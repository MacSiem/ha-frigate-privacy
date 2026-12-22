import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {JSDOM} from 'jsdom';

const tick = () => new Promise(resolve => setTimeout(resolve, 0));
const settle = async () => { for (let i = 0; i < 6; i += 1) await tick(); };
const OWNER_YAML = {type:'custom:ha-frigate-privacy', title:'Prywatność kamer', compact:true, tabs:['control'], default_tab:'control', show_help:false, show_support:false, grid_options:{columns:'full'}};
const plain = value => JSON.parse(JSON.stringify(value));
const inMinutes = minutes => new Date(Date.now() + minutes * 60000).toISOString();

for (const sourcePath of ['ha-frigate-privacy.js', 'custom_components/ha_frigate_privacy/www/ha-frigate-privacy-card.js']) {
  const source = readFileSync(new URL('../' + sourcePath, import.meta.url), 'utf8');

  async function fixture(config = {}, {admin = true, language = 'en', names = {}, paused = {}, hard_stop} = {}) {
    const dom = new JSDOM('<html><body></body></html>', {runScripts:'dangerously', pretendToBeVisual:true, url:'http://localhost/'}), w = dom.window;
    if (w.HTMLDialogElement && !w.HTMLDialogElement.prototype.showModal) { w.HTMLDialogElement.prototype.showModal = function () { this.setAttribute('open', ''); }; w.HTMLDialogElement.prototype.close = function () { this.removeAttribute('open'); this.dispatchEvent(new w.Event('close')); }; }
    w.eval(source);
    const calls = [];
    const state = {cameras:[
      {camera_id:'front', entity_id:'camera.front', name:names.front || 'Front', switches:[]},
      {camera_id:'garden', entity_id:'camera.garden', name:names.garden || 'Garden', switches:[]},
    ], schedules:[], paused:{...paused}, last_operations:{}, recovery_ready:true, hard_stop};
    const hass = {language, themes:{darkMode:true}, config:{time_zone:'UTC'}, user:{id:admin ? 'owner' : 'member', is_admin:admin, is_active:true}, connection:{connected:true}, states:{}, entities:{}, devices:{},
      callWS:async message => {
        calls.push(message);
        const action = message.type.split('/').at(-1);
        if (action === 'get_state') return JSON.parse(JSON.stringify(state));
        if (action === 'get_periods') return null;
        if (action === 'pause_camera') { for (const id of message.cameras) state.paused[id] = {active:true, phase:'paused', stream_type:message.stream_type, started_at:new Date().toISOString(), ends_at:inMinutes(message.duration_minutes)}; return {ok:true, phase:'paused', results:message.cameras.map(id => ({camera_id:id, paused:true, phase:'paused'}))}; }
        if (action === 'extend_privacy') { for (const id of message.cameras) state.paused[id].ends_at = inMinutes(30); return {ok:true, phase:'paused', results:message.cameras.map(id => ({camera_id:id, extended:true, phase:'paused'}))}; }
        if (action === 'resume_camera') { for (const id of message.cameras) delete state.paused[id]; return {ok:true, phase:'active', results:message.cameras.map(id => ({camera_id:id, resumed:true, phase:'active'}))}; }
        throw new Error('unexpected ' + message.type);
      }};
    const card = w.document.createElement('ha-frigate-privacy');
    card.setConfig({show_support:false, ...config});
    w.document.body.append(card);
    card.hass = hass;
    await settle();
    return {w, card, r:card.shadowRoot, hass, calls, state, mutations:() => calls.filter(m => !/\/(get_state|get_periods|get_hard_stop|list_|household_state)/.test(m.type)), close() { w.document.querySelectorAll('*').forEach(node => node.remove?.()); w.close(); }};
  }

  test(sourcePath + ': the owner YAML keeps the 6.8 compact card, grid and size', async () => {
    const f = await fixture(OWNER_YAML);
    try {
      assert.deepEqual(plain(f.card.getGridOptions()), {columns:6, min_rows:2, min_columns:3});
      assert.equal(f.card.getCardSize(), 3);
      assert.equal(f.r.querySelector('.hat-l'), null);
      assert.equal(f.r.querySelector('[data-fp-small]'), null);
      assert.ok(f.r.querySelector('.card.compact'));
      assert.ok(f.r.querySelector('.header h2')?.textContent.includes('Prywatność kamer'));
      assert.ok(f.r.querySelector('[data-open-full]'), 'compact keeps its own path to the full controls');
      assert.equal(f.card._config.compact, true);
    } finally { f.close(); }
  });

  test(sourcePath + ': a button or tile shows a long name on two lines instead of cutting it', async () => {
    for (const variant of ['button', 'tile']) {
      const f = await fixture({variant});
      try {
        const css = f.r.querySelector('style').textContent;
        const rule = css.match(new RegExp(`@container \\(min-width:141px\\)\\{[^}]*\\.hat-l\\[data-variant=${variant}\\] \\.hat-l-name[^}]*\\{([^}]*)\\}`))?.[1] || '';
        assert.match(rule, /-webkit-line-clamp:2/); assert.match(rule, /white-space:normal/); assert.match(rule, /line-height:16px/);
        assert.equal(f.r.querySelector('.hat-l-name').title, f.r.querySelector('.hat-l-name').textContent);
      } finally { f.close(); }
    }
  });

  test(sourcePath + ': a button without room for three actions keeps "15 min" and "Resume", and the whole state', async () => {
    const paused = {front:{active:true, phase:'paused', stream_type:'all', started_at:new Date().toISOString(), ends_at:inMinutes(20)}};
    for (const [quick_actions, extra] of [[undefined, 'extend_15'], [['pause_all_15','pause_all_30','resume_all'], 'pause_all_30'], [['extend_15','pause_all_30','resume_all'], 'extend_15'], [['resume_all','extend_15'], null]]) {
      const f = await fixture({variant:'button', ...(quick_actions ? {quick_actions} : {})}, {paused});
      try {
        const buttons = [...f.r.querySelectorAll('.hat-l-actions button')];
        assert.equal(buttons.length, extra ? 3 : 2);
        assert.deepEqual(buttons.filter(button => button.hasAttribute('data-fp-extra')).map(button => button.dataset.hatAction), extra ? [extra] : []);
        const css = f.r.querySelector('style').textContent;
        assert.match(css, /@container \(max-width:479px\)\{\.hat-l\[data-variant=button\] \.hat-l-actions button\[data-fp-extra\][^}]*\{display:none\}/);
        // An end time without room leaves as a whole; the paused count is never cut for it.
        assert.match(css, /@container \(min-width:240px\)\{\.hat-l\[data-variant=button\] \.hat-l-line\{display:flex;flex-wrap:wrap;/);
      } finally { f.close(); }
    }
  });

  test(sourcePath + ': no variant keeps the full card grid; variant full drops legacy compact', async () => {
    const f = await fixture({});
    try {
      assert.deepEqual(plain(f.card.getGridOptions()), {columns:12, min_rows:4, min_columns:3});
      assert.equal(f.card.getCardSize(), 7);
      assert.ok(f.r.querySelector('.card .header'));
      f.card.setConfig({compact:true, variant:'full', show_header:false});
      assert.deepEqual(plain(f.card.getGridOptions()), {columns:12, min_rows:4, min_columns:3});
      assert.equal(f.r.querySelector('.card.compact'), null);
      assert.equal(f.r.querySelector('.card .header'), null, 'show_header: false hides the header');
      assert.ok(f.r.querySelector('.card .body'));
    } finally { f.close(); }
  });

  for (const [variant, grid, size] of [
    ['button', {columns:6, rows:1, min_columns:3, min_rows:1, max_rows:1}, 1],
    ['tile', {columns:6, rows:1, min_columns:3, min_rows:1, max_rows:2}, 1],
    ['compact', {columns:12, rows:'auto', min_rows:2, min_columns:6}, 3],
  ]) test(sourcePath + `: ${variant} renders one summary with the shared grid`, async () => {
    const f = await fixture({variant, appearance:'pill'}, {paused:{front:{active:true, phase:'paused', ends_at:inMinutes(40)}}});
    try {
      assert.deepEqual(plain(f.card.getGridOptions()), grid);
      assert.equal(f.card.getCardSize(), size);
      const root = f.r.querySelector(`.hat-l[data-variant="${variant}"]`);
      assert.ok(root);
      assert.equal(f.r.querySelector('.card'), null, 'the full card is not rendered');
      assert.equal(root.dataset.state, 'ok');
      assert.equal(root.dataset.appearance, 'pill');
      assert.equal(root.querySelector('.hat-l-name').textContent, 'Camera privacy');
      assert.equal(root.querySelector('.hat-l-value').textContent, '1 of 2 paused');
      assert.match(root.querySelector('[data-hat-open]').getAttribute('aria-label'), /Camera privacy, 1 of 2 paused, Until \d{1,2}:\d\d/);
      assert.equal(root.querySelector('ha-icon').getAttribute('icon'), 'mdi:shield-lock');
      const actions = [...root.querySelectorAll('[data-hat-action]')].map(button => button.dataset.hatAction);
      assert.deepEqual(actions, variant === 'tile' ? ['pause_all_15'] : ['pause_all_15', 'resume_all', 'extend_15']);
      if (variant !== 'tile') assert.equal(root.querySelector('[data-hat-action="resume_all"]').dataset.fpShort, 'Resume');
    } finally { f.close(); }
  });

  test(sourcePath + ': cameras scope and Polish text', async () => {
    const f = await fixture({variant:'tile', cameras:['camera.front']}, {language:'pl', paused:{front:{active:true, phase:'paused'}}});
    try {
      assert.equal(f.r.querySelector('.hat-l-name').textContent, 'Prywatność kamer');
      assert.equal(f.r.querySelector('.hat-l-value').textContent, 'Wstrzymane');
      assert.equal(f.r.querySelector('.hat-l-secondary').textContent, 'Bez terminu');
      assert.equal(f.r.querySelectorAll('[data-hat-action]').length, 1);
      assert.equal(f.r.querySelector('[data-hat-action]').dataset.hatAction, 'resume_all');
    } finally { f.close(); }
  });

  test(sourcePath + ': the small sizes say in plain words that Frigate is stopped', async () => {
    for (const [language, text] of [['pl', 'Frigate stoi'], ['en', 'Frigate stopped']]) {
      const hard_stop = {available:true, allowed:true, phase:'stopped', active:true, frigate_stopped:true, problem:false};
      const f = await fixture({variant:'tile'}, {language, hard_stop});
      try {
        assert.equal(f.r.querySelector('.hat-l-value').textContent, text);
      } finally { f.close(); }
    }
  });

  test(sourcePath + ': a household member gets a read-only summary from the entities', async () => {
    const f = await fixture({variant:'button'}, {admin:false});
    try {
      const until = inMinutes(25);
      const entity = (entity_id, translation_key, device_id) => ({entity_id, translation_key, device_id, platform:'ha_frigate_privacy'});
      f.card.hass = {...f.hass,
        entities:{
          'sensor.front_privacy_state':entity('sensor.front_privacy_state', 'privacy_state', 'd1'),
          'sensor.front_privacy_until':entity('sensor.front_privacy_until', 'privacy_until', 'd1'),
          'sensor.garden_privacy_state':entity('sensor.garden_privacy_state', 'privacy_state', 'd2'),
          'binary_sensor.frigate_hard_stop':entity('binary_sensor.frigate_hard_stop', 'frigate_hard_stop', 'hub'),
        },
        devices:{d1:{name:'Front', identifiers:[['ha_frigate_privacy', 'front']]}, d2:{name:'Garden', identifiers:[['ha_frigate_privacy', 'garden']]}},
        states:{
          'sensor.front_privacy_state':{state:'paused', attributes:{resume_blocked:false}},
          'sensor.front_privacy_until':{state:until, attributes:{}},
          'sensor.garden_privacy_state':{state:'active', attributes:{}},
          'binary_sensor.frigate_hard_stop':{state:'off', attributes:{}},
        }};
      await settle();
      assert.equal(f.r.querySelector('.hat-l-value').textContent, '1 of 2 paused');
      assert.match(f.r.querySelector('.hat-l-secondary').textContent, /^Until \d{1,2}:\d\d( [AP]M)?$/);
      assert.equal(f.r.querySelectorAll('[data-hat-action]').length, 0, 'no controls without administrator rights');
      assert.equal(f.mutations().length, 0);
      assert.equal(f.calls.filter(m => !m.type.endsWith('/household_state')).length, 0, 'the admin-only state is never requested');
      f.card.hass = {...f.card._hass, states:{...f.card._hass.states, 'sensor.garden_privacy_state':{state:'error', attributes:{}}}};
      await settle();
      assert.equal(f.r.querySelector('.hat-l').dataset.state, 'error');
      assert.equal(f.r.querySelector('.hat-l-value').textContent, '1 problem');
    } finally { f.close(); }
  });

  test(sourcePath + ': without the integration the summary is an error state', async () => {
    const f = await fixture({variant:'tile'}, {admin:false});
    try {
      assert.equal(f.r.querySelector('.hat-l').dataset.state, 'error');
      assert.equal(f.r.querySelector('.hat-l-value').textContent, 'Unavailable');
    } finally { f.close(); }
  });

  test(sourcePath + ': quick actions send the full card requests and resume needs confirmation', async () => {
    const full = await fixture({});
    let fullPause;
    try {
      full.r.querySelector('[data-quick-all-minutes="15"]').click();
      await settle();
      fullPause = full.mutations().find(m => m.type.endsWith('/pause_camera'));
      assert.ok(fullPause);
    } finally { full.close(); }
    const f = await fixture({variant:'compact'});
    try {
      f.r.querySelector('[data-hat-action="pause_all_15"]').click();
      await settle();
      const pause = f.mutations().find(m => m.type.endsWith('/pause_camera'));
      const strip = ({operation_id, id, ...rest}) => rest;
      assert.deepEqual(strip(pause), strip(fullPause));
      assert.deepEqual(pause.cameras, ['front', 'garden']);
      assert.equal(pause.stream_type, 'all');
      assert.equal(pause.duration_minutes, 15);
      assert.match(pause.operation_id, /^quick-pause-all-/);
      assert.equal(f.r.querySelector('.hat-l-value').textContent, 'All paused');

      f.r.querySelector('[data-hat-action="extend_15"]').click();
      await settle();
      const extend = f.mutations().find(m => m.type.endsWith('/extend_privacy'));
      assert.deepEqual([extend.type, extend.cameras, extend.duration_minutes], ['ha_frigate_privacy/extend_privacy', ['front', 'garden'], 15]);

      f.r.querySelector('[data-hat-action="resume_all"]').click();
      await settle();
      assert.equal(f.mutations().filter(m => m.type.endsWith('/resume_camera')).length, 0, 'resume waits for confirmation');
      const dialog = f.r.querySelector('dialog[data-resume-confirm]');
      assert.ok(dialog);
      f.r.querySelector('[data-resume-cancel]').click();
      await settle();
      assert.equal(f.r.querySelector('dialog[data-resume-confirm]'), null);
      assert.equal(f.mutations().filter(m => m.type.endsWith('/resume_camera')).length, 0);
      f.r.querySelector('[data-hat-action="resume_all"]').click();
      await settle();
      f.r.querySelector('[data-resume-accept]').click();
      await settle();
      const resume = f.mutations().find(m => m.type.endsWith('/resume_camera'));
      assert.deepEqual(resume.cameras, ['front', 'garden']);
      assert.equal(f.r.querySelector('.hat-l-value').textContent, 'All recording');
    } finally { f.close(); }
  });

  test(sourcePath + ': selected quick actions and the 30 minute pause', async () => {
    const f = await fixture({variant:'button', quick_actions:['pause_all_15', 'pause_all_30', 'resume_all']});
    try {
      assert.deepEqual([...f.r.querySelectorAll('[data-hat-action]')].map(b => b.dataset.fpShort), ['15 min', '30 min']);
      f.r.querySelector('[data-hat-action="pause_all_30"]').click();
      await settle();
      assert.equal(f.mutations().find(m => m.type.endsWith('/pause_camera')).duration_minutes, 30);
    } finally { f.close(); }
  });

  test(sourcePath + ': tapping the summary opens the full card in a dialog', async () => {
    const f = await fixture({variant:'tile', title:'Kamery', appearance:'pill'});
    try {
      f.r.querySelector('[data-hat-open]').click();
      await settle();
      const dialog = f.w.document.querySelector('ha-tools-full-card-dialog-v1');
      assert.ok(dialog);
      const inner = dialog.shadowRoot.querySelector('ha-frigate-privacy');
      assert.ok(inner);
      assert.equal(inner._layout.variant, 'full');
      assert.equal(inner._config.appearance, undefined);
      assert.equal(inner._config.title, 'Kamery');
      assert.ok(inner.shadowRoot.querySelector('.card .body'));
    } finally { f.close(); }
  });

  test(sourcePath + ': camera names and titles are escaped', async () => {
    const evil = '<img src=x onerror="globalThis.hacked=1">';
    const f = await fixture({variant:'compact', title:evil}, {names:{front:evil}, paused:{front:{active:true, phase:'paused'}}});
    try {
      assert.equal(f.r.querySelector('img'), null);
      assert.equal(f.r.querySelector('.hat-l-name').textContent, evil);
      f.r.querySelector('[data-hat-action="resume_all"]').click();
      await settle();
      const dialog = f.r.querySelector('dialog[data-resume-confirm]');
      assert.ok(dialog.textContent.includes(evil));
      assert.equal(f.r.querySelector('img'), null);
      assert.equal(f.w.hacked, undefined);
    } finally { f.close(); }
  });

  test(sourcePath + ': the editor merges to minimal YAML', async () => {
    const f = await fixture({});
    try {
      const editor = f.w.document.createElement('ha-frigate-privacy-editor');
      editor.hass = f.hass;
      editor.setConfig({type:'custom:ha-frigate-privacy', variant:'button'});
      f.w.document.body.append(editor);
      let saved;
      editor.addEventListener('config-changed', event => { saved = event.detail.config; editor.setConfig(saved); });
      const form = editor.shadowRoot.querySelector('ha-form');
      form.dispatchEvent(new f.w.CustomEvent('value-changed', {detail:{value:{...form.data, appearance:'pill'}}}));
      assert.deepEqual(JSON.parse(JSON.stringify(saved)), {type:'custom:ha-frigate-privacy', variant:'button', appearance:'pill'});
      form.dispatchEvent(new f.w.CustomEvent('value-changed', {detail:{value:{...form.data, appearance:'card', variant:undefined}}}));
      assert.deepEqual(JSON.parse(JSON.stringify(saved)), {type:'custom:ha-frigate-privacy'});
    } finally { f.close(); }
  });

  test(sourcePath + ': invalid new keys throw, invalid old keys keep their own checks', async () => {
    const f = await fixture({});
    try {
      assert.throws(() => f.card.setConfig({variant:'huge'}), /variant/);
      assert.throws(() => f.card.setConfig({appearance:'neon'}), /appearance/);
      assert.throws(() => f.card.setConfig({tabs:['nope']}), /tabs/);
      assert.doesNotThrow(() => f.card.setConfig({cameras:['front'], show_help:'no'}));
    } finally { f.close(); }
  });
}
