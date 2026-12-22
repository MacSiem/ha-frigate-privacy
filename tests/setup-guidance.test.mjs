import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {JSDOM} from 'jsdom';

// The card without its integration, as after "Update" on the old Dashboard entry:
// Home Assistant answers every command of the integration with unknown_command.
const source = readFileSync(new URL('../ha-frigate-privacy.js', import.meta.url), 'utf8');
const settle = async () => { for (let i = 0; i < 6; i += 1) await new Promise(resolve => setTimeout(resolve, 0)); };

async function fixture({admin, language, config = {}, code = 'unknown_command'}) {
  const dom = new JSDOM('<html><body></body></html>', {runScripts:'dangerously', pretendToBeVisual:true, url:'http://localhost/'}), w = dom.window;
  w.eval(source);
  const card = w.document.createElement('ha-frigate-privacy');
  card.setConfig({type:'custom:ha-frigate-privacy', ...config});
  w.document.body.append(card);
  card.hass = {language, themes:{darkMode:false}, config:{time_zone:'UTC'}, user:{id:'u', is_admin:admin, is_active:true},
    connection:{connected:true}, states:{}, entities:{}, devices:{},
    callWS:async () => { throw Object.assign(new Error('refused'), {code}); }};
  await settle();
  return {text:card.shadowRoot.textContent.replace(/\s+/g, ' '), r:card.shadowRoot, close() { card.remove(); w.close(); }};
}

const FAILED = /The operation failed|Operacja nie powiodła się|current state|bieżący stan/;

for (const [language, words] of [
  ['en', [/Uninstall the old entry/, /same repository as an integration/, /Restart Home Assistant/, /Add Frigate Privacy in Settings/]],
  ['pl', [/Odinstaluj stary wpis/, /to samo repozytorium jako integrację/, /Uruchom ponownie Home Assistant/, /Dodaj Frigate Privacy w Ustawienia/]],
]) {
  test(`${language}: an administrator gets the steps, in order`, async () => {
    for (const config of [{}, {compact:true}]) {
      const f = await fixture({admin:true, language, config});
      try {
        const steps = [...f.r.querySelectorAll('[data-setup-steps] li')].map(node => node.textContent);
        assert.equal(steps.length, words.length);
        words.forEach((word, index) => assert.match(steps[index], word));
        assert.doesNotMatch(f.text, FAILED, 'no operation was tried, so none failed');
      } finally { f.close(); }
    }
  });

  test(`${language}: a household member is only asked to contact an administrator`, async () => {
    const f = await fixture({admin:false, language});
    try {
      assert.ok(f.r.querySelector('[data-household-missing]'));
      assert.equal(f.r.querySelector('[data-setup-steps]'), null);
      assert.match(f.text, language === 'pl' ? /Skontaktuj się z administratorem/ : /Please ask an administrator/);
      assert.doesNotMatch(f.text, /Marketplace|HACS|repozytorium|repository/);
    } finally { f.close(); }
  });

  test(`${language}: small sizes name the state in a few words`, async () => {
    for (const variant of ['button', 'tile', 'compact']) for (const admin of [true, false]) {
      const f = await fixture({admin, language, config:{variant}});
      try {
        const secondary = f.r.querySelector('.hat-l-secondary, .hat-l-summary').textContent.trim();
        assert.ok(secondary.length <= 24, secondary);
        assert.match(secondary, admin ? /Integration not running|Integracja nie działa/ : /Ask an administrator|Zapytaj administratora/);
      } finally { f.close(); }
    }
  });
}

test('a real error of the integration stays visible', async () => {
  const f = await fixture({admin:true, language:'en', code:'operation_failed'});
  try { assert.match(f.text, FAILED); } finally { f.close(); }
});
