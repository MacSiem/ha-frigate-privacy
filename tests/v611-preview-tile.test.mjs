import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {JSDOM} from 'jsdom';

const tick = () => new Promise(resolve => setTimeout(resolve, 0));
const settle = async () => { for (let i = 0; i < 8; i += 1) await tick(); };

for (const path of ['ha-frigate-privacy.js', 'custom_components/ha_frigate_privacy/www/ha-frigate-privacy-card.js']) {
  async function fixture({language = 'en', config = {}, paused = {}, held = false} = {}) {
    const dom = new JSDOM('<html><body></body></html>', {runScripts:'dangerously', pretendToBeVisual:true, url:'http://localhost/'}), w = dom.window;
    const life = [], calls = [];
    let release = () => {};
    const Stream = class extends w.HTMLElement {
      connectedCallback() { life.push('connected'); }
      disconnectedCallback() { life.push('disconnected'); }
    };
    const define = () => w.customElements.define('ha-camera-stream', Stream);
    if (!held) define();
    w.loadCardHelpers = async () => ({importMoreInfoControl() { release = define; }, createCardElement() { throw new Error('no picture card expected'); }});
    w.eval(readFileSync(new URL('../' + path, import.meta.url), 'utf8'));
    const camera = (id, name) => ({camera_id:id, entity_id:'camera.' + id, name, switches:[{suffix:'_detect', state:'on', entity_id:`switch.${id}_detect`}]});
    const state = {cameras:[camera('front', 'Front <Door>'), camera('back', 'Back')], paused, last_operations:{}, schedules:[], recovery_ready:true};
    const entity = id => ({entity_id:id, state:'streaming', attributes:{}});
    const hass = {language, user:{id:'owner', is_admin:true, is_active:true}, connection:{connected:true}, config:{time_zone:'UTC'}, themes:{},
      states:{'camera.front':entity('camera.front'), 'camera.back':entity('camera.back')},
      callWS:async message => {
        calls.push(message);
        if (message.type.endsWith('/get_state')) return structuredClone(state);
        if (!message.type.endsWith('/pause_camera')) return null;
        state.paused = {front:{active:true, phase:'paused', stream_type:message.stream_type || 'custom', features:message.features}};
        return {ok:true, phase:'paused', results:[{camera_id:'front', paused:true, phase:'paused'}]};
      }};
    const c = w.document.createElement('ha-frigate-privacy');
    c.setConfig({type:'custom:ha-frigate-privacy', show_support:false, ...config});
    w.document.body.append(c);
    c.hass = hass;
    await settle();
    const q = selector => c.shadowRoot.querySelector(selector);
    return {c, w, q, hass, state, life, calls, release:() => release(),
      button:id => q(`[data-preview-camera="camera.${id}"]`),
      async refresh() { c._lastHtml = ''; c._updateUI(); await tick(); },
      close() { c.remove(); w.close(); }};
  }

  test(path + ': the preview opens in the tile of its camera with the hint, not at the end of the card', async () => {
    for (const [language, hint] of [['en', /HA preview on demand/], ['pl', /Podgląd HA na żądanie/]]) {
      const f = await fixture({language});
      try {
        assert.equal(f.button('back').hasAttribute('aria-controls'), false, 'no reference to an element that is not there');
        f.button('back').click();
        await settle();
        const tile = f.button('back').closest('.camera-tile'), area = tile.querySelector('.camera-preview');
        assert.ok(area, 'the preview area is in the tile');
        assert.equal(f.button('back').nextElementSibling, area, 'directly under the button');
        assert.equal(f.q('#' + f.button('back').getAttribute('aria-controls')), area, 'aria-controls names the open area');
        assert.match(area.querySelector(':scope > .helper:last-child').textContent, hint);
        const slot = area.querySelector('[data-preview-host] slot');
        const stream = f.c.querySelector('ha-camera-stream');
        assert.equal(stream.slot, slot.name, 'the player is shown in the slot of the tile');
        assert.equal(f.c.shadowRoot.querySelectorAll('[data-preview-host]').length, 1);
      } finally { f.close(); }
    }
  });

  test(path + ': the loading text shows until the player is there', async () => {
    const f = await fixture({held:true, language:'pl'});
    try {
      f.button('front').click();
      await settle();
      assert.match(f.q('.camera-tile [data-preview-host]').textContent, /\S/);
      assert.equal(f.q('.camera-tile [data-preview-host]').textContent, f.c._cameraStrings().loading);
      f.release();
      await settle();
      assert.equal(f.q('.camera-tile [data-preview-host]').textContent, '');
      assert.ok(f.c.querySelector('ha-camera-stream'));
    } finally { f.close(); }
  });

  test(path + ': card refreshes never disconnect the player and keep sound and focus', async () => {
    const f = await fixture();
    try {
      f.button('front').click();
      await settle();
      const stream = f.c.querySelector('ha-camera-stream'), tile = f.button('front').closest('.camera-tile');
      f.q('[data-preview-audio]').focus();
      f.q('[data-preview-audio]').click();
      assert.equal(stream.muted, false);
      for (let i = 0; i < 6; i += 1) await f.refresh();
      assert.notEqual(f.button('front').closest('.camera-tile'), tile, 'the tile itself was rendered anew');
      assert.deepEqual(f.life, ['connected']);
      assert.equal(f.c.querySelector('ha-camera-stream'), stream);
      assert.equal(stream.muted, false);
      assert.ok(f.q('.camera-tile .camera-preview [data-preview-audio]'), 'the sound button is in the tile');
      assert.equal(f.q('[data-preview-audio]').getAttribute('aria-pressed'), 'true');
      assert.equal(f.c.shadowRoot.activeElement, f.q('[data-preview-audio]'));
      assert.match(f.q('style').textContent, /\[data-fp-surface\] \{ overflow-anchor:none; \}/, 'a refresh does not move the page');
    } finally { f.close(); }
  });

  test(path + ': another tab, closing, a pause, a hidden camera and lost rights all end the stream', async () => {
    const ends = {
      tab:f => f.c.setActiveTab('state'),
      close:f => f.button('front').click(),
      'other camera':f => f.button('back').click(),
      pause:f => f.c._applyState({...f.state, paused:{front:{active:true, phase:'paused', stream_type:'live_view'}}}),
      filter:f => f.c.setConfig({type:'custom:ha-frigate-privacy', cameras:['back']}),
      rights:f => { f.c.hass = {...f.hass, user:{id:'owner', is_admin:false, is_active:true}}; },
      removed:f => f.c.remove(),
    };
    for (const [name, end] of Object.entries(ends)) {
      const f = await fixture();
      try {
        f.button('front').click();
        await settle();
        const stream = f.c.querySelector('ha-camera-stream');
        assert.ok(stream?.isConnected, name);
        stream.muted = false;
        end(f);
        await settle();
        assert.equal(stream.isConnected, false, name + ': the stream is removed');
        assert.equal(stream.muted, true, name + ': and muted');
        assert.equal(f.life.filter(event => event === 'disconnected').length, 1, name);
        assert.equal(f.button('front')?.getAttribute('aria-expanded') ?? 'false', 'false', name);
      } finally { f.close(); }
    }
  });

  test(path + ': the message after a pause names what was really paused (EN and PL)', async () => {
    const only = {en:/^The live view .* Frigate Privacy panel is paused\. This did not change recording or detection in Frigate/, pl:/^Wstrzymano podgląd .* w panelu Frigate Privacy\. Nie zmieniło to nagrywania ani detekcji we Frigate/};
    const frigate = {en:/requested Frigate pause/, pl:/pauzę we Frigate/}, live = {en:/^Live view of the selected cameras/, pl:/^Wstrzymano podgląd wybranych kamer/};
    for (const language of ['en', 'pl']) {
      const f = await fixture({language});
      try {
        const say = async payload => { await f.c._runMutation('pause_camera', {cameras:['front'], ...payload}); await settle(); return f.q('[data-action-result] p').textContent; };
        const single = await say({stream_type:'live_view'});
        assert.match(single, only[language]);
        assert.doesNotMatch(single, frigate[language]);
        assert.doesNotMatch(single, /go2rtc/);
        // The camera may already be in full privacy, so the message must not claim that nothing else is paused.
        assert.doesNotMatch(single, /^Only|\bonly\b|tylko/);
        const both = await say({features:['motion', 'live_view']});
        assert.match(both, live[language]);
        assert.match(both, frigate[language]);
        const detect = await say({stream_type:'all'});
        assert.match(detect, frigate[language]);
        assert.doesNotMatch(detect, live[language]);
      } finally { f.close(); }
    }
  });

  test(path + ': a pause of the live view alone lists no missing Frigate confirmation', async () => {
    const f = await fixture({paused:{front:{active:true, phase:'paused', stream_type:'live_view', source:'manual', target_outcomes:{}, last_verified_actual_state:{}}}});
    try {
      const feedback = f.q('[data-camera-feedback="front"]');
      assert.match(feedback.textContent, /Live view blocked in the Frigate Privacy panel/);
      assert.equal(feedback.querySelector('[data-confirmed-stopped]'), null);
    } finally { f.close(); }
  });

  test(path + ': three buttons in a row fit at every width', () => {
    // Widths measured in Chrome with Roboto: icon, gap, padding and the longest Polish label.
    const css = readFileSync(new URL('../' + path, import.meta.url), 'utf8');
    const until = rule => Number(css.match(new RegExp(`@container \\(max-width:(\\d+)px\\)\\{\\.hat-l\\[data-variant=compact\\] \\.hat-l-actions:has\\(button:nth-child\\(3\\)\\) ${rule}`))?.[1]);
    const each = width => (width - 16 - 2 * 4) / 3, short = until('button\\[data-fp-short\\] \\.hat-l-action-label\\{display:none'), tight = until('button\\{gap:3px;padding:0 2px');
    assert.ok(each(short + 1) >= 206, `full labels from ${short + 1} px`);
    assert.ok(each(tight + 1) >= 90, `short labels from ${tight + 1} px`);
  });

  test(path + ': shortened names on small cards have the full name as a tooltip; the phone buttons have a gap', async () => {
    const name = 'Prywatność kamer na parterze & piętrze';
    for (const variant of ['button', 'tile', 'compact']) {
      const f = await fixture({language:'pl', config:{variant, title:name}});
      try {
        const label = f.q('.hat-l-name');
        assert.equal(label.textContent, name, variant);
        assert.equal(label.title, name, variant);
      } finally { f.close(); }
    }
    const f = await fixture({paused:{front:{active:true, phase:'paused', stream_type:'main', source:'manual'}}});
    try {
      assert.ok(f.q('.duration-row + [data-action="resume"]'));
      assert.match(f.q('style').textContent, /\.duration-row \+ \[data-action="resume"\] \{ margin-top: 12px; \}/);
    } finally { f.close(); }
  });
}
