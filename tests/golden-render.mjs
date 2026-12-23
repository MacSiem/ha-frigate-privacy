// Full-card render (no `variant`) of a card source in jsdom, for the golden
// comparison with an earlier release. Shared by tests/legacy-golden.test.mjs
// and scripts/write-legacy-golden.mjs; not a test file itself.
import {JSDOM} from 'jsdom';

const tick = () => new Promise(resolve => setTimeout(resolve, 0));
const settle = async () => { for (let i = 0; i < 8; i += 1) await tick(); };

export const GOLDEN_CASES = {
  'admin-control': {config:{}, admin:true, language:'en'},
  'admin-schedule': {config:{default_tab:'schedule'}, admin:true, language:'en'},
  'admin-state': {config:{default_tab:'state'}, admin:true, language:'en'},
  'admin-history': {config:{default_tab:'history'}, admin:true, language:'en'},
  'admin-actions': {config:{default_tab:'actions'}, admin:true, language:'en'},
  'admin-info': {config:{default_tab:'info'}, admin:true, language:'en'},
  'admin-control-pl': {config:{title:'Prywatność kamer'}, admin:true, language:'pl'},
  'admin-no-header': {config:{show_header:false, tabs:['control', 'state']}, admin:true, language:'en'},
  'owner-compact-pl': {config:{title:'Prywatność kamer', compact:true, tabs:['control'], default_tab:'control', show_help:false, grid_options:{columns:'full'}}, admin:true, language:'pl'},
  'member-en': {config:{}, admin:false, language:'en'},
  'member-pl': {config:{}, admin:false, language:'pl'},
};

export async function renderGolden(source, {config, admin, language}) {
  const dom = new JSDOM('<html><body></body></html>', {runScripts:'dangerously', pretendToBeVisual:true, url:'http://localhost/'}), w = dom.window;
  w.eval(source);
  const state = {cameras:[
    {camera_id:'front', entity_id:'camera.front', name:'Front', switches:[]},
    {camera_id:'garden', entity_id:'camera.garden', name:'Garden', switches:[]},
  ], schedules:[], paused:{}, last_operations:{}, recovery_ready:true};
  const hass = {language, themes:{darkMode:false}, config:{time_zone:'UTC'}, user:{id:admin ? 'owner' : 'member', is_admin:admin, is_active:true},
    connection:{connected:true}, states:{}, entities:{}, devices:{},
    callWS:async message => {
      const action = message.type.split('/').at(-1);
      if (action === 'get_state') return JSON.parse(JSON.stringify(state));
      if (action === 'get_periods') return null;
      if (action === 'household_state') return {allowed:false};
      throw new Error('unexpected ' + message.type);
    }};
  const card = w.document.createElement('ha-frigate-privacy');
  card.setConfig({type:'custom:ha-frigate-privacy', show_support:false, ...config});
  w.document.body.append(card);
  card.hass = hass;
  await settle();
  // The history tab names the browser's time zone; the baseline must not depend on the runner's.
  const html = card.shadowRoot.innerHTML.replace(/((?:Display time zone|Strefa wyświetlania|Time zone|Strefa czasowa): )[^<]*(<\/p>)/g, '$1<runner time zone>$2');
  card.remove(); w.close();
  return html;
}

export async function renderAll(source) {
  const out = {};
  for (const [name, spec] of Object.entries(GOLDEN_CASES)) out[name] = await renderGolden(source, spec);
  return out;
}
