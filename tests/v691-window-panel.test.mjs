import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {createHash} from 'node:crypto';
import {JSDOM} from 'jsdom';
import {renderAll} from './golden-render.mjs';

const tick = () => new Promise(resolve => setTimeout(resolve, 0));
const settle = async () => { for (let i = 0; i < 8; i += 1) await tick(); };
const read = path => readFileSync(new URL('../' + path, import.meta.url), 'utf8');

// Golden render: the 6.9.0 render (c91f84f, scripts/write-legacy-golden.mjs) regenerated for 6.10.2 and then 6.11.0 after
// review of the intended differences only (6.10: live_view scope button, Frigate Camera Off label, restream/schedule
// boundary texts; 6.11: restream limit text, schedule camera/group targets, household administrator option, preview place in
// the camera tile, one calm sentence instead of instructions for a household member without the option).
// Named 6.9.1 exception, everything else stays byte for byte: the "6.9.1 tab
// rows" stylesheet block appended at the end of the card style, so the tabs
// wrap into even rows instead of being cut off on a phone.
const GOLDEN = JSON.parse(read('tests/fixtures/fp-6.11.0-full.json'));
const TAB_ROWS_691 = /\n\/\* 6\.9\.1 tab rows \*\/[\s\S]*?\/\* end 6\.9\.1 tab rows \*\//g;

function makeHass({admin = true, language = 'en', calls = [], dockedSidebar} = {}) {
  const state = {cameras:[{camera_id:'front', entity_id:'camera.front', name:'Front', switches:[]}], schedules:[], paused:{}, last_operations:{}, recovery_ready:true};
  return {language, themes:{darkMode:false}, config:{time_zone:'UTC'}, user:{id:admin ? 'owner' : 'member', is_admin:admin, is_active:true}, dockedSidebar,
    connection:{connected:true}, states:{}, entities:{}, devices:{},
    callWS:async message => {
      calls.push(message);
      const action = message.type.split('/').at(-1);
      if (action === 'get_state') return JSON.parse(JSON.stringify(state));
      if (action === 'get_periods') return null;
      if (action === 'household_state') return {allowed:false};
      throw new Error('unexpected ' + message.type);
    }};
}

for (const sourcePath of ['ha-frigate-privacy.js', 'custom_components/ha_frigate_privacy/www/ha-frigate-privacy-card.js']) {
  const source = read(sourcePath);
  function dom() {
    const d = new JSDOM('<html><body></body></html>', {runScripts:'dangerously', pretendToBeVisual:true, url:'http://localhost/'}), w = d.window;
    if (w.HTMLDialogElement && !w.HTMLDialogElement.prototype.showModal) {
      w.HTMLDialogElement.prototype.showModal = function () { this.setAttribute('open', ''); };
      w.HTMLDialogElement.prototype.close = function () { this.removeAttribute('open'); this.dispatchEvent(new w.Event('close')); };
    }
    w.eval(source);
    return w;
  }
  const close = w => { w.document.querySelectorAll('*').forEach(node => node.remove?.()); w.close(); };

  test(sourcePath + ': full card without variant renders byte for byte like 6.9.0 apart from the tab rows block', async () => {
    const current = await renderAll(source);
    assert.deepEqual(Object.keys(current), Object.keys(GOLDEN.cases));
    for (const [name, raw] of Object.entries(current)) {
      // Named 6.10 exception: the card renders into a [data-fp-surface] wrapper so the live preview is not reloaded by control changes.
      const html = raw.startsWith('<div data-fp-surface="">') && raw.endsWith('</div>') ? raw.slice('<div data-fp-surface="">'.length, -'</div>'.length) : raw;
      assert.equal((html.match(TAB_ROWS_691) || []).length, 1, `${name}: one 6.9.1 tab rows block`);
      assert.equal(html.replace(TAB_ROWS_691, ''), GOLDEN.cases[name], name);
    }
    assert.match(GOLDEN.cases['admin-control'], /role="tablist"/);
    assert.match(GOLDEN.cases['member-en'], /data-household/);
  });

  test(sourcePath + ': card layout module 1.0.3 is vendored from ha-tools-shared d057bff with one version constant', () => {
    const layout = read('shared/ha-tools-card-layout.js');
    assert.equal(createHash('sha256').update(layout).digest('hex'), '23dc9e1be8262e1f655f74cdb2d1e1de19738d269f8810832cf1f5a31af2a9a5');
    assert.match(source, /^\/\/ Pinned: ha-tools-shared main d057bff \(card layout LAYOUT_VERSION 1\.0\.3\)\.\n\/\/ Provenance: ha-tools-shared shared\/ha-tools-card-layout\.js 1\.0\.3 SHA256 23dc9e1be8262e1f655f74cdb2d1e1de19738d269f8810832cf1f5a31af2a9a5\n\/\/ HA_CARD_LAYOUT_START$/m);
    assert.equal(source.match(/const LAYOUT_VERSION = '1\.0\.3';/g)?.length, 1);
    assert.doesNotMatch(source, /\bconst VERSION\b/, 'no second version constant in the card');
  });

  for (const variant of ['button', 'tile', 'compact']) test(sourcePath + `: tapping the ${variant} opens the window and never enlarges the card in place`, async () => {
    const w = dom(), calls = [];
    try {
      const card = w.document.createElement('ha-frigate-privacy');
      card.setConfig({type:'custom:ha-frigate-privacy', variant, name:'Kamery', show_support:false});
      w.document.body.append(card);
      card.hass = makeHass({calls});
      await settle();
      const opener = card.shadowRoot.querySelector('[data-hat-open]');
      opener.click();
      await settle();
      const dialogs = [...w.document.body.children].filter(e => e.localName.startsWith('ha-tools-full-card-dialog'));
      assert.equal(dialogs.length, 1);
      const handle = dialogs[0], dialog = handle.shadowRoot.querySelector('dialog');
      assert.equal(handle.constructor.haToolsRevision, 2);
      assert.equal(dialog.getAttribute('aria-modal'), 'true');
      assert.equal(handle.shadowRoot.querySelector('#t').textContent, 'Kamery', 'the window title is the card name');
      const inner = handle.card;
      assert.equal(inner._layout.variant, 'full');
      assert.equal(inner._raw.show_title, false);
      assert.equal(inner.shadowRoot.querySelector('.header h2'), null, 'the title is shown once, in the window header');
      assert.equal(inner.shadowRoot.querySelector('.brand'), null);
      const pill = inner.shadowRoot.querySelector('.header .status-pill');
      assert.ok(pill, 'the status stays in the full card header');
      assert.equal(pill.getAttribute('style'), 'margin-inline-start:auto');
      assert.equal(inner.shadowRoot.querySelector('.header').getAttribute('style'), 'padding-block:12px', 'a one-row header without the title block');
      assert.ok(inner.shadowRoot.querySelector('.tabs[role="tablist"]'));
      assert.ok(card.shadowRoot.querySelector('.hat-l'), 'the small card stays small');
      assert.equal(card.shadowRoot.querySelector('.tabs'), null, 'no full card in place');
      assert.equal(calls.filter(m => !/\/(get_state|get_periods)$/.test(m.type)).length, 0, 'opening the window sends no change');
      handle.shadowRoot.querySelector('[data-close]').click();
      await settle();
      assert.equal([...w.document.body.children].some(e => e.localName.startsWith('ha-tools-full-card-dialog')), false);
    } finally { close(w); }
  });

  test(sourcePath + ': sidebar panel on a phone gets the toolbar and the title once, also when set before connect', async () => {
    const w = dom();
    try {
      const panel = w.document.createElement('ha-frigate-privacy');
      panel.setConfig({});
      // Home Assistant's order for a panel_custom element: hass, narrow, panel, then connect.
      panel.hass = makeHass();
      panel.narrow = true;
      panel.panel = {url_path:'ha-frigate-privacy', title:'Frigate Privacy', config:{}};
      w.document.body.append(panel);
      await settle();
      const root = panel.shadowRoot;
      const bar = root.firstElementChild;
      assert.equal(bar.className, 'hat-panel-toolbar');
      assert.equal(bar.querySelector('.hat-panel-title').textContent, 'Frigate Privacy');
      assert.ok(bar.querySelector('ha-menu-button'));
      assert.equal(root.querySelector('.header h2'), null, 'no second title under the toolbar');
      assert.ok(root.querySelector('.header .status-pill'));
      assert.equal(root.querySelectorAll('.hat-panel-toolbar').length, 1);
      // A re-render keeps one toolbar at the top.
      panel._lastHtml = ''; panel._updateUI();
      assert.equal(root.firstElementChild, bar);
      assert.equal(root.querySelectorAll('.hat-panel-toolbar').length, 1);
      // Wide screen: Home Assistant's own sidebar carries the title; the card's title comes back.
      panel.narrow = false;
      await settle();
      assert.equal(root.querySelector('.hat-panel-toolbar'), null);
      assert.equal(root.querySelector('.header h2').textContent, 'Frigate Privacy');
      // Sidebar hidden in the user profile shows the toolbar on a wide screen too.
      panel.hass = makeHass({dockedSidebar:'always_hidden'});
      await settle();
      assert.ok(root.querySelector('.hat-panel-toolbar'));
      assert.equal(root.querySelector('.header h2'), null);
      // A sidebar title the user chose is kept.
      panel.panel = {url_path:'ha-frigate-privacy', title:'Kamery', config:{}};
      assert.equal(root.querySelector('.hat-panel-title').textContent, 'Kamery');
    } finally { close(w); }
  });

  test(sourcePath + ': a dashboard card never gets the panel toolbar', async () => {
    const w = dom();
    try {
      const card = w.document.createElement('ha-frigate-privacy');
      card.setConfig({type:'custom:ha-frigate-privacy'});
      w.document.body.append(card);
      card.hass = makeHass({dockedSidebar:'always_hidden'});
      await settle();
      assert.equal(card.shadowRoot.querySelector('.hat-panel-toolbar'), null);
      assert.equal(card.shadowRoot.querySelector('.header h2').textContent, 'Frigate Privacy');
    } finally { close(w); }
  });

  test(sourcePath + ': six tabs wrap into even rows between 280 and 840 px', async () => {
    const w = dom();
    try {
      const card = w.document.createElement('ha-frigate-privacy');
      card.setConfig({type:'custom:ha-frigate-privacy'});
      w.document.body.append(card);
      card.hass = makeHass();
      await settle();
      const css = card.shadowRoot.querySelector('style').textContent;
      const block = css.match(TAB_ROWS_691);
      assert.equal(block?.length, 1);
      assert.match(block[0], /@container \(280px <= width < 840px\)\{/);
      assert.match(block[0], /\.card \.tabs:not\(\[hidden\]\)\{display:grid;grid-template-columns:repeat\(3,minmax\(0,1fr\)\)/);
      assert.ok(css.trimEnd().endsWith('/* end 6.9.1 tab rows */'), 'the block comes last and wins over the earlier tab rules');
      assert.equal(card.shadowRoot.querySelectorAll('.tabs .tab-btn').length, 6);
      assert.match(block[0], /\.card \.intro-banner:not\(\[open\]\)\{padding-block:0\}/, 'the collapsed help banner is one 44 px row');
    } finally { close(w); }
  });

  test(sourcePath + ': a household member gets no administrator control in the card, the panel or the window', async () => {
    const w = dom(), calls = [];
    try {
      const full = w.document.createElement('ha-frigate-privacy');
      full.setConfig({type:'custom:ha-frigate-privacy'});
      w.document.body.append(full);
      full.hass = makeHass({admin:false, calls});
      const tile = w.document.createElement('ha-frigate-privacy');
      tile.setConfig({type:'custom:ha-frigate-privacy', variant:'tile'});
      w.document.body.append(tile);
      tile.hass = makeHass({admin:false, calls});
      await settle();
      const r = full.shadowRoot;
      assert.ok(r.querySelector('[data-household]'));
      for (const selector of ['.tabs', '[data-quick-camera]', '[data-action]:not([data-action="retry"])', '[data-scope]', '.quick-all', '[data-hard-stop-confirm]', 'input', 'select:not([data-tab-picker])'])
        assert.equal(r.querySelector(selector), null, `no ${selector} for a household member`);
      assert.equal(r.querySelectorAll('button:disabled').length, 0, 'controls are left out, not disabled');
      assert.equal(tile.shadowRoot.querySelectorAll('[data-hat-action]').length, 0);
      tile.shadowRoot.querySelector('[data-hat-open]').click();
      await settle();
      const handle = [...w.document.body.children].find(e => e.localName.startsWith('ha-tools-full-card-dialog'));
      const inner = handle.card.shadowRoot;
      assert.ok(inner.querySelector('[data-household]'));
      assert.equal(inner.querySelector('.tabs'), null);
      assert.equal(inner.querySelector('[data-action]:not([data-action="retry"])'), null);
      assert.deepEqual([...r.querySelectorAll('button')].map(b => b.dataset.action || Object.keys(b.dataset)[0]).sort(), [], 'one calm sentence and nothing to press');
      assert.equal(calls.filter(m => !m.type.endsWith('/household_state')).length, 0, 'no admin-only WebSocket command is sent for a household member');
    } finally { close(w); }
  });
}
