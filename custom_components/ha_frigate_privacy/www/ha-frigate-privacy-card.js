/* Frigate Privacy v6.11.0 — integration-owned Home Assistant card */
(function () {
  'use strict';
  // Why a stream with a literal password keeps its restream (shown with that status).
  const FP_LITERAL = {
    en: "go2rtc (port 1984) does not respond to Home Assistant, and bringing the picture back any other way would write the password to the Frigate add-on log, which is often attached to bug reports. Camera Off still stops recording and detection, but others can still open this camera's picture from Frigate. An administrator can allow the cut anyway in the Buttons and automations tab; in a Docker install a {FRIGATE_*} variable keeps the password out of the log.",
    pl: 'go2rtc (port 1984) nie odpowiada, a przywrócenie obrazu inną drogą zapisałoby hasło w logu dodatku Frigate, który bywa dołączany do zgłoszeń błędów. Wyłączenie kamery nadal zatrzymuje nagrywanie i detekcję, ale inni mogą wciąż otworzyć obraz tej kamery z Frigate. Administrator może mimo to zezwolić na odcinanie w zakładce Przyciski i automatyzacje; w instalacji Docker hasło nie trafi do logu, gdy użyjesz zmiennej {FRIGATE_*}.',
  };
  // What a Frigate pause cannot stop; shown wherever a pause is offered or reported.
  const FP_LIMIT = {
    en: 'With "Frigate processing" or "Frigate Camera Off" (Frigate 0.17 or newer), nobody new gets the picture from Frigate. If the picture cannot be cut, the card says so next to that camera. Someone who is already watching, or an app connected directly to the camera, may still see and hear it. Other scopes do not cut the picture. After Frigate or go2rtc restarts, the picture may return for up to about 30 seconds. The latest snapshot may remain visible.',
    pl: 'Przy zakresie „Przetwarzanie we Frigate” lub „Kamera wyłączona we Frigate” (Frigate 0.17 lub nowszy) nikt nowy nie dostanie obrazu z Frigate. Jeśli obrazu nie da się odciąć, karta mówi o tym przy tej kamerze. Obraz i dźwięk może jeszcze mieć ktoś, kto już ogląda, oraz aplikacja połączona wprost z kamerą. Inne zakresy nie odcinają obrazu. Po restarcie Frigate lub go2rtc obraz może wrócić najwyżej na około 30 sekund. Ostatnie zdjęcie może pozostać widoczne.',
  };

// HA_FORMAT_UI_START
// Localized presentation; raw values remain available to callers for details/export.
function createFormatUi(language = 'en', timeZone = 'UTC', preferences = {}) {
  const hourCycle = preferences.hourCycle || 'h23';
  const dateLanguage = preferences.dateLanguage || language;
  const stamp = value => typeof value === 'number' ? (Number.isFinite(value) ? value : NaN) : typeof value === 'string' && /^\d{4}-\d{2}-\d{2}T/.test(value) ? Date.parse(value) : NaN;
  const localized = (value, options, locale = language) => {
    const time = stamp(value);
    if (!Number.isFinite(time)) return null;
    try { return new Intl.DateTimeFormat(locale, {timeZone, ...options}).format(time); } catch (_) { return null; }
  };
  const clock = (value, withOffset = false) => localized(value, {hour:'2-digit', minute:'2-digit', hourCycle, ...(withOffset ? {timeZoneName:'shortOffset'} : {})});
  const date = (value, short = false) => localized(value, {day:'numeric', month:'short', ...(short ? {} : {year:'numeric'})}, dateLanguage);
  const pointLabel = value => localized(value, {year:'numeric', month:'short', day:'numeric', hour:'2-digit', minute:'2-digit', hourCycle, timeZoneName:'shortOffset'}, dateLanguage);
  const chartLabels = (values, resolution = 'hour') => {
    const showDate = resolution === 'day' || values.length > 1 && stamp(values.at(-1)) - stamp(values[0]) >= 86400000;
    const labels = values.map(value => resolution === 'day' ? date(value, true) : `${showDate ? date(value, true) + ' ' : ''}${clock(value)}`);
    const counts = new Map();
    for (const label of labels) counts.set(label, (counts.get(label) || 0) + 1);
    return labels.map((label, index) => counts.get(label) < 2 ? label : resolution === 'day' ? pointLabel(values[index])
      : `${showDate ? date(values[index], true) + ' ' : ''}${clock(values[index], true)}`);
  };
  const key = JSON.stringify([language, timeZone, hourCycle, dateLanguage]);
  const numbers = new Intl.NumberFormat(language);
  const plurals = new Intl.PluralRules(language);
  const count = (value, forms) => `${numbers.format(value)} ${forms[plurals.select(value)] || forms.other}`;
  const dateTime = value => {
    if (typeof value !== 'string' || !/^\d{4}-\d{2}-\d{2}T/.test(value)) return null;
    const time = Date.parse(value);
    if (!Number.isFinite(time)) return null;
    try { return new Intl.DateTimeFormat(dateLanguage, {timeZone, dateStyle:'medium', timeStyle:'short', hourCycle}).format(new Date(time)); }
    catch (_) { return null; }
  };
  const range = (from, to) => {
    const first = Date.parse(from), last = Date.parse(to);
    if (!Number.isFinite(first) || !Number.isFinite(last) || last < first) return null;
    try {
      const day = new Intl.DateTimeFormat(dateLanguage, {timeZone, dateStyle:'medium'});
      const clock = new Intl.DateTimeFormat(language, {timeZone, hour:'2-digit', minute:'2-digit', hourCycle});
      return day.format(first) === day.format(last)
        ? `${day.format(first)} (${clock.format(first)}–${clock.format(last)})`
        : `${dateTime(from)} – ${dateTime(to)}`;
    } catch (_) { return null; }
  };
  const escape = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const periodMarkup = ({start, end, label, source, measured, expected, unit, details = '', sourceTimeZone = ''}) => {
    const local = range(start, end);
    if (!local) return '';
    const coverage = typeof measured === 'number' && Number.isFinite(measured) && typeof expected === 'number' && Number.isFinite(expected)
      ? `${numbers.format(measured)}/${numbers.format(expected)} ${unit}` : '';
    const pl = String(language).startsWith('pl');
    return `<div class="energy-period-v4" style="overflow-wrap:anywhere"><p data-energy-period-summary>${[source, label, local, coverage, timeZone].filter(Boolean).map(escape).join(' · ')}</p><details data-energy-period-details data-energy-period-key="${escape(start + '|' + end)}"><summary style="min-height:44px;box-sizing:border-box;padding:12px 0;display:list-item;list-style-position:inside;cursor:pointer">${pl ? 'Źródło i szczegóły czasu' : 'Source and time details'}</summary><p>${escape(details)}</p>${sourceTimeZone && sourceTimeZone !== timeZone ? `<p>${escape(pl ? 'Strefa pomiarów i granic okresu' : 'Measurement calendar time zone')}: ${escape(sourceTimeZone)}</p>` : ''}<p>UTC: ${escape(start)} — ${escape(end)}</p></details></div>`;
  };
  const capturePeriods = (root, previous, current) => {
    if (!previous || ['epoch','connection','user'].some(key => previous[key] !== current[key])) return [];
    return [...root.querySelectorAll('[data-energy-period-key]')].map(element => ({
      key:element.dataset.energyPeriodKey, open:element.open, focused:root.activeElement === element.querySelector('summary')
    }));
  };
  const restorePeriods = (root, records) => {
    for (const element of root.querySelectorAll('[data-energy-period-key]')) {
      const record = records.find(row => row.key === element.dataset.energyPeriodKey);
      if (!record) continue;
      element.open = record.open;
      if (record.focused) element.querySelector('summary')?.focus({preventScroll:true});
    }
  };
  return {timeZone, key, clock, date, pointLabel, chartLabels, number:(value, options)=>options ? new Intl.NumberFormat(language, options).format(value) : numbers.format(value), count, dateTime, range, periodMarkup, capturePeriods, restorePeriods};
}
// Presentation follows the HA profile; measurement and tariff calendars remain separate.
createFormatUi.forHass = hass => {
  const locale = hass?.locale || {};
  const systemLanguage = typeof navigator !== 'undefined' ? navigator.language : undefined;
  const language = locale.language || hass?.language || systemLanguage || 'en';
  const validZone = value => {
    if (typeof value !== 'string' || !(value === 'UTC' || value.includes('/')) || /^[+-]/.test(value)) return null;
    try { new Intl.DateTimeFormat('en', {timeZone:value}).format(0); return value; } catch (_) { return null; }
  };
  let systemZone;
  try { systemZone = validZone(Intl.DateTimeFormat().resolvedOptions().timeZone); } catch (_) {}
  const serverZone = validZone(hass?.config?.time_zone);
  const timeZone = (locale.time_zone === 'server' ? serverZone : systemZone) || serverZone || 'UTC';
  const clockLanguage = locale.time_format === 'system' ? systemLanguage || language : language;
  const hourCycle = locale.time_format === '12' ? 'h12' : locale.time_format === '24' ? 'h23'
    : new Intl.DateTimeFormat(clockLanguage, {hour:'numeric'}).resolvedOptions().hourCycle;
  return createFormatUi(language, timeZone, {hourCycle, dateLanguage:locale.date_format === 'system' ? systemLanguage || language : language});
};
// HA_FORMAT_UI_END
// HA_LIST_UI_START
// Shared list presentation. No registry writes, storage or global state.
function createListUi(language = 'en') {
  const collator = new Intl.Collator(language, {numeric:true, sensitivity:'base'});
  const compare = (a,b) => collator.compare(String(a ?? ''), String(b ?? ''));
  const createdAt = value => {
    if (typeof value === 'number') return Number.isFinite(value) && value > 0 ? value * 1000 : 0;
    if (typeof value !== 'string' || !value.trim() || /^0(?:\.0+)?$/.test(value.trim())) return 0;
    const time = Date.parse(value);
    return Number.isFinite(time) && time > 0 ? time : 0;
  };
  const isNew = (value, now = Date.now()) => {
    const time = createdAt(value);
    return time > 0 && time <= now && now - time < 7 * 86400000;
  };
  return {compare, createdAt, isNew};
}
// HA_LIST_UI_END

// BEGIN canonical W4 closure SHA256 029c06206e55abad9aa09dfcf65bb13027ec24ce6a0bfacc45a938891b27254e
// HA Tools v3: vendored inside each consumer's own closure, never a window API.
function createUiV3({ language = 'en' } = {}) {
  const pl = String(language).startsWith('pl');
  const states = {
    success: ['Success', 'Sukces', '✓'],
    partial: ['Partial', 'Częściowo', '½'],
    unconfirmed: ['Unconfirmed', 'Niepotwierdzony', '?'],
    error: ['Error', 'Błąd', '✕'],
    not_checked: ['Not checked', 'Nie sprawdzono', '–'],
    no_data: ['No data', 'Brak danych', '∅'],
  };
  const status = (value) => {
    const code = typeof value === 'string' && Object.hasOwn(states, value) ? value : 'not_checked';
    const row = states[code];
    return { code, label: row[pl ? 1 : 0], icon: row[2], countsAsSuccess: code === 'success' };
  };
  const statusHtml = (value) => {
    const result = status(value);
    const esc = (v) => String(v == null ? '' : v).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'})[c]);
    return `<span class="ht-result-state ht-result-state--${esc(result.code)}" data-result-state="${esc(result.code)}"><span aria-hidden="true">${esc(result.icon)}</span> ${esc(result.label)}</span>`;
  };
  const css = `
.ht-result-state { display:inline-flex;align-items:center;gap:4px;padding:3px 8px;border:1px solid currentColor;border-radius:6px;font-size:12px;line-height:1.4;white-space:normal; }
.ht-result-state--success { color:#237b3d;background:rgba(35,123,61,.10); }
.ht-result-state--partial { color:#966400;background:rgba(150,100,0,.10); }
.ht-result-state--unconfirmed { color:#ad5200;background:rgba(173,82,0,.10); }
.ht-result-state--error { color:#c32b2b;background:rgba(195,43,43,.10); }
.ht-result-state--not_checked,.ht-result-state--no_data { color:var(--secondary-text-color,#666);background:transparent; }
.ht-result-state--no_data { border-style:dashed; }
:host(.bento-dark) .ht-result-state--success { color:#81cf99; }
:host(.bento-dark) .ht-result-state--partial { color:#efd080; }
:host(.bento-dark) .ht-result-state--unconfirmed { color:#ffb97b; }
:host(.bento-dark) .ht-result-state--error { color:#ff9999; }
`;
  return { status, statusHtml, css };
}
// END canonical W4 closure


  const sharedEsc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'})[c]);
  const _esc = (s) => sharedEsc(String(s == null ? '' : s));
  const haToolsPersistence = {
    loadSync(key) { try { return localStorage.getItem(key); } catch (_) { return null; } },
    save(key, value) { try { localStorage.setItem(key, String(value)); } catch (_) { /* optional UI preference */ } },
  };

// HA_CARD_UI_START
// Shared card presentation. No data access, state mutations or permissions.
function createCardUi() {
  const css = `
:host{--ht-action-bg:#2563eb;--ht-action-text:#fff;--ht-focus:#2563eb;--fp-primary:#1d4ed8;display:block;max-width:1200px;margin-inline:auto;color-scheme:light}
:host(.bento-dark){--ht-action-bg:#4f46e5;--ht-action-text:#fff;--ht-focus:#a5b4fc;--fp-primary:#a5b4fc;color-scheme:dark}
.card{width:100%;max-width:1200px;font-size:14px}
.card p,.card input,.card select,.card textarea,.card button{font-size:14px}
.card .helper{font-size:14px}
.card .channel-badge,.card .phase,.card .camera-countdown,.card .subtitle{font-size:12px;letter-spacing:normal}
.card .btn-primary{background:var(--ht-action-bg);color:var(--ht-action-text);border-color:var(--ht-action-bg)}
.card .btn-primary:hover{filter:brightness(.9)}
.card .btn-primary:disabled{opacity:1;filter:none;background:var(--fp-soft);color:var(--fp-muted);border-color:var(--fp-border);cursor:not-allowed}
.card .btn-danger{background:transparent;color:#b42318;border:1px solid #b42318}
:host(.bento-dark) .card .btn-danger{background:transparent;color:#ffb4ab;border-color:#ffb4ab}
.card :is(button,input,select,textarea,a,summary,[role="button"]):focus-visible{outline:3px solid var(--ht-focus);outline-offset:2px}
.card .tabs{display:flex;flex-wrap:nowrap;overflow-x:auto;gap:4px;scrollbar-width:thin;overscroll-behavior-inline:contain;max-width:100%;padding:4px}
.card .tab-btn{flex:0 0 auto;white-space:nowrap;overflow-wrap:normal;min-height:44px}
.card input,.card select,.card textarea{background:var(--fp-card);color:var(--fp-text);accent-color:var(--ht-action-bg)}
.card .seg-item{flex:1 1 auto;padding:10px 8px;white-space:nowrap;overflow-wrap:normal}
.camera-quick-actions,.duration-presets{display:flex;align-items:center;flex-wrap:wrap;gap:8px;margin-block:10px}
.camera-quick-actions .btn{padding:8px 12px;min-height:44px}
.duration-label{display:flex;align-items:center;gap:8px;min-width:0;font-size:14px}
.duration-label input{width:90px;min-width:64px}
.card .duration-row{display:flex;align-items:center;flex-wrap:wrap;gap:12px}
.card .intro-banner{padding:8px 12px;margin-bottom:12px}
.card .intro-banner summary,.notification-help summary{min-height:44px;cursor:pointer;display:list-item;list-style-position:inside}
.card .camera-grid{grid-template-columns:repeat(auto-fit,minmax(min(100%,280px),1fr))}
.card [data-camera="__all__"]{margin-bottom:12px}
.card .channel-badge{max-width:100%;box-sizing:border-box;flex-wrap:wrap}
.card.compact .btn{max-width:100%;box-sizing:border-box;white-space:normal;overflow-wrap:anywhere}
.card.compact .toast{max-width:calc(100% - 16px);box-sizing:border-box;overflow-wrap:anywhere}
.card .camera-name{font-size:14px;overflow-wrap:break-word}
.card dialog{max-width:min(480px,calc(100% - 32px));box-sizing:border-box;border:1px solid var(--fp-border);border-radius:16px;background:var(--fp-card);color:var(--fp-text);padding:20px}
.card dialog::backdrop{background:rgba(0,0,0,.5)}
.card.compact .header{padding:16px}.card.compact .body{padding:12px}.card.compact .subtitle{display:none}
@container(max-width:500px){.card .brand-mark{display:none}.card .header{gap:8px}.card .body,.card .header{padding:12px}.card .status-pill{margin-left:0}.card .camera-grid{grid-template-columns:minmax(0,1fr)}}
@container(max-width:280px){
.card .section{padding:8px}.card .section-head{flex-wrap:wrap;gap:4px}
.card .seg,.card .duration-row,.card .duration-label{display:flex;flex-direction:column;align-items:stretch}
.card .seg-item{white-space:normal;overflow-wrap:anywhere;min-height:44px;max-width:100%}
.card .duration-label input{width:100%;max-width:100%;min-width:0}
.card .btn{max-width:100%;box-sizing:border-box;white-space:normal;overflow-wrap:anywhere}
.card .helper,.card .section-head h3{overflow-wrap:anywhere}
.card .channel-badge{display:block;overflow-wrap:anywhere}
.card .camera-card{gap:4px;padding:8px}.card .camera-card>ha-icon:first-child{display:none}
.card .camera-check{--mdc-icon-size:18px}
.card .toast{max-width:calc(100% - 16px);box-sizing:border-box;overflow-wrap:anywhere}
}
`;
  return {css};
}
// HA_CARD_UI_END
// Pinned: ha-tools-shared main d057bff (card layout LAYOUT_VERSION 1.0.3).
// Provenance: ha-tools-shared shared/ha-tools-card-layout.js 1.0.3 SHA256 23dc9e1be8262e1f655f74cdb2d1e1de19738d269f8810832cf1f5a31af2a9a5
// HA_CARD_LAYOUT_START
// HA Tools card layout DB1 1.0.3 (ha-tools-shared shared/ha-tools-card-layout.js):
// variants, sections grid, appearance, tap/hold/double actions, small-card
// summary rendering, full-card dialog, ha-form editor schema and guarded
// registration. Vendored inside each consumer's closure, never a window API.
//
// Contract for consumers (one card):
//   const L = createCardLayoutV1();
//   setConfig(raw)      { this._raw = raw; this._layout = L.normalizeCardLayoutConfig(raw, SPEC); }
//   getGridOptions()    { return L.cardGridOptions(this._layout, SPEC); }
//   getCardSize()       { return L.cardSize(this._layout, SPEC); }
//   render small        root.innerHTML = `<style>${L.layoutCss}</style>` +
//                         L.renderSummary(this._layout, SPEC.summary(hass, this._layout), esc);
//                       L.bindCardActions(root.querySelector('[data-hat-open]'), {
//                         tap: () => L.fireTapAction(this, L.tapAction(this._layout), {tagName, config: L.fullConfigFor(this._raw), hass}),
//                         hold: ..., doubleTap: ... });
//   full card         reads showTitle(config): false inside the full-card dialog, where
//                       only the card's own title text is hidden (actions, status stay).
//   `variant` absent (normalized.variant === null) means the tool's own legacy
//   rendering and SPEC.fullGrid: existing YAML must render exactly as before.
//   Persist the raw config; the normalized object is runtime-only.
function createCardLayoutV1() {
  // Not named VERSION: frontend publish checks take a plugin's own version from
  // a version constant of that name in the asset, and this module is vendored into plugins.
  const LAYOUT_VERSION = '1.0.3';
  const VARIANTS = ['button', 'tile', 'compact', 'full'];
  const TAP_KINDS = ['full', 'more-info', 'navigate'];
  const GESTURE_KINDS = ['none', 'full', 'more-info', 'navigate'];
  const APPEARANCES = ['card', 'flat', 'pill'];
  const ACCENTS = ['state', 'theme'];
  const STATES = ['ok', 'warn', 'error', 'idle'];
  const BOOLEANS = ['show_header', 'show_help', 'show_support', 'show_icon', 'show_name', 'show_state'];
  const MAX_QUICK_ACTIONS = 3;
  const BASE_DEFAULTS = {show_header:true, show_help:true, show_support:true, show_icon:true, show_name:true,
    show_state:true, appearance:'card', accent:'state', tap_target:'full', hold_action:'none', double_tap_action:'none'};
  const GRID = {
    button: {columns:6, rows:1, min_columns:3, min_rows:1, max_rows:1},
    tile: {columns:6, rows:1, min_columns:3, min_rows:1, max_rows:2},
    compact: {columns:12, rows:'auto', min_rows:2, min_columns:6},
  };
  const DEFAULT_FULL_GRID = {columns:12, min_rows:3, min_columns:6};
  // Shared by layoutCss and estimateRows: every text line is nowrap+ellipsis
  // and actions never wrap, so heights do not depend on the card width.
  const METRICS = {row:56, gap:8, pad:8, icon:36, line:20, small:16, action:36, lineGap:4};
  // Button and tile wider than 140 px follow Bubble Card's button (measured on
  // a live dashboard): 42 px icon circle, 24 px glyph, 10 px to the text, 13/18
  // name, 12/18 state at 70 % opacity, 16 px after the text.
  const BUTTON = {icon:42, glyph:24, textGap:10, name:13, state:12, line:18, end:16, stateOpacity:0.7};
  const ENTITY_ID = /^[a-z0-9_]+\.[a-z0-9_]+$/;
  const ICON = /^[a-z0-9-]+:[a-z0-9-]+$/;
  const own = (object, key) => Object.prototype.hasOwnProperty.call(object, key);
  const copy = value => Array.isArray(value) ? value.map(copy) : value && typeof value === 'object' ? Object.fromEntries(Object.entries(value).map(([k, v]) => [k, copy(v)])) : value;
  const label = (value, language) => {
    if (value && typeof value === 'object') return String(String(language).startsWith('pl') ? value.pl ?? value.en ?? '' : value.en ?? value.pl ?? '');
    return value == null ? '' : String(value);
  };
  const validPath = value => typeof value === 'string' && value.length <= 512 && /^\/(?!\/)[^\s\\\u0000-\u001f\u007f]*$/.test(value);

  // ---- spec ---------------------------------------------------------------
  function checkSpec(spec = {}) {
    if (!spec || typeof spec !== 'object') throw new TypeError('card layout spec must be an object');
    const tabs = spec.tabs || [];
    if (!Array.isArray(tabs) || new Set(tabs).size !== tabs.length || tabs.some(id => typeof id !== 'string' || !id)) throw new TypeError('spec.tabs must be unique tab ids');
    if (spec.defaultTab !== undefined && !tabs.includes(spec.defaultTab)) throw new TypeError('spec.defaultTab must be one of spec.tabs');
    const variants = spec.variants || VARIANTS;
    if (!Array.isArray(variants) || !variants.length || variants.some(v => !VARIANTS.includes(v))) throw new TypeError('spec.variants must be a subset of ' + VARIANTS.join(', '));
    const quick = spec.quickActions || [];
    if (!Array.isArray(quick) || new Set(quick.map(a => a?.id)).size !== quick.length || quick.some(a => typeof a?.id !== 'string' || !a.id)) throw new TypeError('spec.quickActions must have unique ids');
    for (const [key, scope] of Object.entries(spec.scope || {})) {
      if (!['entity', 'area', 'select', 'text'].includes(scope?.selector)) throw new TypeError(`spec.scope.${key}.selector must be entity / area / select / text`);
      if (scope.selector === 'select' && !Array.isArray(scope.options)) throw new TypeError(`spec.scope.${key}.options must be a list`);
    }
    return {tabs, variants, quick, defaults:{...BASE_DEFAULTS, ...(spec.defaults || {})}, lenient:new Set(spec.lenientKeys || [])};
  }
  const defaultQuickActions = s => s.quick.filter(a => a.default === true).map(a => a.id).slice(0, MAX_QUICK_ACTIONS);
  const defaultTabFor = (spec, visible) => spec.defaultTab !== undefined && visible.includes(spec.defaultTab) ? spec.defaultTab : visible[0];

  // ---- normalization ------------------------------------------------------
  // Throws only for keys this module introduces. Keys listed in
  // spec.lenientKeys existed in the tool before DB1: an invalid value falls
  // back to the default exactly as the tool tolerated it. `title` never throws.
  function normalizeCardLayoutConfig(config, spec = {}) {
    if (config === undefined) config = {};
    if (!config || typeof config !== 'object' || Array.isArray(config)) throw new Error('Invalid configuration: expected an object');
    const s = checkSpec(spec);
    const out = {...config};
    const fail = (key, message) => { if (!s.lenient.has(key)) throw new Error(`${key}: ${message}`); return undefined; };
    const given = key => own(config, key) && config[key] !== undefined;

    // Variant. compact:true is the legacy flag; spec.legacyCompact keeps the
    // tool's old compact rendering (variant stays null, config.compact passes through).
    let variant = null;
    if (given('variant')) {
      variant = s.variants.includes(config.variant) ? config.variant : fail('variant', `expected one of ${s.variants.join(' / ')}`) ?? null;
    } else if (config.compact === true && !spec.legacyCompact && s.variants.includes('compact')) variant = 'compact';
    out.variant = variant;

    for (const key of BOOLEANS) out[key] = given(key) ? (typeof config[key] === 'boolean' ? config[key] : fail(key, 'expected true or false') ?? s.defaults[key]) : s.defaults[key];
    out.appearance = given('appearance') ? (APPEARANCES.includes(config.appearance) ? config.appearance : fail('appearance', 'expected card / flat / pill') ?? s.defaults.appearance) : s.defaults.appearance;
    out.accent = given('accent') ? (ACCENTS.includes(config.accent) ? config.accent : fail('accent', 'expected state / theme') ?? s.defaults.accent) : s.defaults.accent;
    if (given('icon') && !(typeof config.icon === 'string' && ICON.test(config.icon))) { fail('icon', 'expected an icon such as mdi:shield'); delete out.icon; }
    if (given('name') && typeof config.name !== 'string') { fail('name', 'expected text'); delete out.name; }
    if (given('title') && typeof config.title !== 'string' && typeof config.title !== 'number') delete out.title;

    // Entity and path used by tap/hold/double. spec.entityKey names a legacy
    // key (EO: `entity`) read when tap_entity is absent.
    const entity = given('tap_entity') ? config.tap_entity : spec.entityKey && given(spec.entityKey) ? config[spec.entityKey] : undefined;
    out.tap_entity = null;
    if (entity !== undefined) {
      if (typeof entity === 'string' && ENTITY_ID.test(entity)) out.tap_entity = entity;
      else if (given('tap_entity')) fail('tap_entity', 'expected an entity id such as sensor.example');
    }
    out.navigation_path = null;
    if (given('navigation_path')) {
      if (validPath(config.navigation_path)) out.navigation_path = config.navigation_path;
      else fail('navigation_path', 'expected a Home Assistant path starting with a single /');
    }
    const gesture = (key, kinds) => {
      if (!given(key)) return s.defaults[key];
      let value = config[key];
      if (typeof value === 'string' && value.startsWith('/') && kinds === TAP_KINDS) {
        // DH/Baby shipped `tap_target: /panel` before DB1.
        return validPath(value) ? {action:'navigate', navigation_path:value} : fail(key, 'path must start with a single /') ?? s.defaults[key];
      }
      if (typeof value === 'string' && spec.tapAliases && own(spec.tapAliases, value)) value = spec.tapAliases[value];
      if (typeof value === 'string') return kinds.includes(value) ? value : fail(key, `expected one of ${kinds.join(' / ')}`) ?? s.defaults[key];
      if (value && typeof value === 'object' && !Array.isArray(value) && kinds.includes(value.action)) {
        if (value.entity !== undefined && !(typeof value.entity === 'string' && ENTITY_ID.test(value.entity))) return fail(key, 'entity must be an entity id') ?? s.defaults[key];
        if (value.navigation_path !== undefined && !validPath(value.navigation_path)) return fail(key, 'navigation_path must start with a single /') ?? s.defaults[key];
        return {...value};
      }
      return fail(key, `expected one of ${kinds.join(' / ')}`) ?? s.defaults[key];
    };
    out.tap_target = gesture('tap_target', TAP_KINDS);
    out.hold_action = gesture('hold_action', GESTURE_KINDS);
    out.double_tap_action = gesture('double_tap_action', GESTURE_KINDS);
    for (const key of ['tap_target', 'hold_action', 'double_tap_action']) {
      const kind = typeof out[key] === 'string' ? out[key] : out[key].action;
      if (kind === 'more-info' && !(out[key].entity || out.tap_entity)) fail(key, 'more-info needs tap_entity');
      if (kind === 'navigate' && !(out[key].navigation_path || out.navigation_path)) fail(key, 'navigate needs navigation_path');
    }

    // Tabs exist only for tools that declare them; otherwise the keys pass through.
    if (s.tabs.length) {
      let visible = s.tabs;
      if (given('tabs')) {
        const tabs = config.tabs;
        if (Array.isArray(tabs) && tabs.length && new Set(tabs).size === tabs.length && tabs.every(id => s.tabs.includes(id))) visible = [...tabs];
        else fail('tabs', `expected a non-empty list of unique tabs from ${s.tabs.join(', ')}`);
      }
      out.tabs = visible;
      out.default_tab = defaultTabFor(spec, visible);
      if (given('default_tab')) {
        if (visible.includes(config.default_tab)) out.default_tab = config.default_tab;
        else fail('default_tab', `must be one of the visible tabs (${visible.join(', ')})`);
      }
    }

    if (s.quick.length) {
      out.quick_actions = defaultQuickActions(s);
      if (given('quick_actions')) {
        const ids = config.quick_actions, known = s.quick.map(a => a.id);
        if (Array.isArray(ids) && ids.length <= MAX_QUICK_ACTIONS && new Set(ids).size === ids.length && ids.every(id => known.includes(id))) out.quick_actions = [...ids];
        else fail('quick_actions', `expected up to ${MAX_QUICK_ACTIONS} unique actions from ${known.join(', ')}`);
      }
    }

    for (const [key, scope] of Object.entries(spec.scope || {})) {
      if (!given(key)) continue;
      const value = config[key], list = Array.isArray(value) ? value : [value];
      const ok = (scope.multiple ? Array.isArray(value) : !Array.isArray(value)) && list.every(item =>
        scope.selector === 'entity' ? typeof item === 'string' && ENTITY_ID.test(item) && (!scope.domain || item.startsWith(scope.domain + '.'))
          : scope.selector === 'select' ? scope.options.some(option => (option?.value ?? option) === item)
            : typeof item === 'string' && item.length > 0);
      // A lenient (pre-DB1) scope key keeps the tool's own handling of its value.
      if (!ok) fail(key, `invalid ${scope.selector}${scope.multiple ? ' list' : ''}`);
    }
    return out;
  }

  // ---- grid ---------------------------------------------------------------
  function cardGridOptions(normalized, spec = {}, state = {}) {
    const variant = normalized?.variant ?? null;
    if (state.expanded !== true && GRID[variant]) return {...GRID[variant]};
    if (variant === null && normalized?.compact === true && spec.legacyCompact?.grid) return {...spec.legacyCompact.grid};
    return {...(spec.fullGrid || DEFAULT_FULL_GRID)};
  }
  function cardSize(normalized, spec = {}, state = {}) {
    const variant = normalized?.variant ?? null;
    if (state.expanded !== true && (variant === 'button' || variant === 'tile')) return 1;
    if (state.expanded !== true && variant === 'compact') return spec.compactCardSize ?? 3;
    if (variant === null && normalized?.compact === true && spec.legacyCompact?.cardSize) return spec.legacyCompact.cardSize;
    return spec.fullCardSize ?? 6;
  }
  // Rows the small variant needs in a sections grid (56 px rows, 8 px gaps).
  function estimateRows(variant, shape = {}) {
    const m = METRICS;
    let height;
    if (variant === 'button' || variant === 'tile') height = m.row;
    else if (variant === 'compact') {
      height = m.pad * 2 + m.icon;
      if (shape.secondary) height += m.lineGap + m.line;
      if (Math.min(shape.actions || 0, MAX_QUICK_ACTIONS) > 0) height += m.lineGap + m.action;
    } else return null;
    return Math.max(1, Math.ceil((height + m.gap) / (m.row + m.gap)));
  }

  // ---- actions ------------------------------------------------------------
  // Descriptor: {kind:'open-full'|'more-info'|'navigate'|'none', entityId?, path?}
  function tapAction(normalized, which = 'tap') {
    const key = which === 'hold' ? 'hold_action' : which === 'double_tap' ? 'double_tap_action' : 'tap_target';
    const value = normalized?.[key] ?? (key === 'tap_target' ? 'full' : 'none');
    const kind = typeof value === 'string' ? value : value?.action;
    if (kind === 'more-info') {
      const entityId = value?.entity || normalized.tap_entity;
      return entityId ? {kind:'more-info', entityId} : {kind:'none'};
    }
    if (kind === 'navigate') {
      const path = value?.navigation_path || normalized.navigation_path;
      return validPath(path) ? {kind:'navigate', path} : {kind:'none'};
    }
    if (kind === 'full') return {kind:'open-full'};
    return {kind:'none'};
  }
  // Dispatches HA's own frontend events; never calls services. Returns true
  // when handled. 'open-full' needs fullCard = {tagName, config, hass?, title?, language?};
  // the dialog title is the small card's name, title or tool name (displayNameFor).
  function fireTapAction(host, descriptor, fullCard) {
    const win = host?.ownerDocument?.defaultView || (typeof window !== 'undefined' ? window : null);
    if (!win || !descriptor) return false;
    const Custom = win.CustomEvent || (typeof CustomEvent !== 'undefined' ? CustomEvent : null);
    if (descriptor.kind === 'more-info' && typeof descriptor.entityId === 'string' && ENTITY_ID.test(descriptor.entityId)) {
      host.dispatchEvent(new Custom('hass-more-info', {detail:{entityId:descriptor.entityId}, bubbles:true, composed:true}));
      return true;
    }
    if (descriptor.kind === 'navigate' && validPath(descriptor.path)) {
      win.history.pushState(null, '', descriptor.path);
      win.dispatchEvent(new Custom('location-changed', {detail:{replace:false}}));
      return true;
    }
    if (descriptor.kind === 'open-full' && fullCard?.tagName) return !!openFullCardDialog(host, fullCard.tagName, fullCard.config, fullCard);
    return false;
  }
  // Pointer, click and keyboard (Enter/Space) on the [data-hat-open] element.
  // Without a doubleTap handler a tap fires immediately.
  function bindCardActions(element, handlers = {}, options = {}) {
    const holdMs = options.holdMs ?? 500, doubleMs = options.doubleMs ?? 250;
    let holdTimer = null, tapTimer = null, held = false;
    const clearHold = () => { if (holdTimer !== null) clearTimeout(holdTimer); holdTimer = null; };
    const tap = () => {
      if (!handlers.doubleTap) { handlers.tap?.(); return; }
      if (tapTimer !== null) { clearTimeout(tapTimer); tapTimer = null; handlers.doubleTap(); return; }
      tapTimer = setTimeout(() => { tapTimer = null; handlers.tap?.(); }, doubleMs);
    };
    const down = event => {
      if (!handlers.hold || (event.button !== undefined && event.button !== 0)) return;
      held = false; clearHold();
      holdTimer = setTimeout(() => { holdTimer = null; held = true; handlers.hold(); }, holdMs);
    };
    const click = event => { clearHold(); if (held) { held = false; event.preventDefault?.(); return; } tap(); };
    const key = event => {
      if (event.repeat || (event.key !== 'Enter' && event.key !== ' ')) return;
      event.preventDefault?.(); handlers.tap?.();
    };
    const menu = event => { if (handlers.hold) event.preventDefault?.(); };
    const listeners = [['pointerdown', down], ['pointerup', clearHold], ['pointercancel', clearHold], ['pointerleave', clearHold], ['click', click], ['keydown', key], ['contextmenu', menu]];
    for (const [type, fn] of listeners) element.addEventListener(type, fn);
    return () => { clearHold(); if (tapTimer !== null) clearTimeout(tapTimer); tapTimer = null; for (const [type, fn] of listeners) element.removeEventListener(type, fn); };
  }
  // The config given to the full card inside the dialog: same tool settings,
  // full layout, no small-card keys (prevents a dialog opening a dialog).
  // The dialog header already shows the title, so show_title: false asks the
  // card to hide only its own title text; its header actions and status stay.
  // show_header is never set here: an explicit value in the YAML passes through.
  // A card that ignores show_title shows the title twice, which is harmless.
  function fullConfigFor(config = {}) {
    const out = copy(config);
    for (const key of ['compact', 'tap_target', 'tap_entity', 'navigation_path', 'hold_action', 'double_tap_action', 'appearance', 'accent', 'show_icon', 'show_name', 'show_state', 'icon', 'name', 'quick_actions']) delete out[key];
    out.variant = 'full';
    out.show_title = config?.show_title === true;
    return out;
  }
  // Whether a card shows its own title text (false only for show_title: false).
  const showTitle = config => config?.show_title !== false;
  // The full-card dialog title of a small card: its `name`, then its `title`,
  // then the tool's name, as renderSummary writes it on the [data-hat-open]
  // element; '' when absent.
  function displayNameFor(host) {
    const el = host?.shadowRoot?.querySelector?.('[data-hat-open][data-hat-name]');
    return el ? el.getAttribute('data-hat-name') || '' : '';
  }

  // ---- full card dialog ---------------------------------------------------
  const DIALOG_TAG = 'ha-tools-full-card-dialog-v1';
  // Behaviour revision of the dialog element. A window defines the element
  // once; when an older bundle defined it first, this copy uses its own tag
  // (DIALOG_TAG-r<revision>) instead of the older behaviour.
  const DIALOG_REVISION = 2;
  const DIALOG_CSS = `:host{position:fixed;inset:0;z-index:8;pointer-events:none}
dialog{pointer-events:auto;box-sizing:border-box;inline-size:min(calc(100vw - 32px),960px);max-inline-size:none;max-block-size:calc(100dvh - 32px);padding:0;border:var(--ha-card-border-width,1px) solid var(--ha-card-border-color,var(--divider-color,#e0e0e0));border-radius:var(--ha-dialog-border-radius,var(--ha-card-border-radius,12px));background:var(--ha-dialog-surface-background,var(--card-background-color,#fff));color:var(--primary-text-color,#212121);overflow:hidden;display:flex;flex-direction:column}
dialog:not([open]){display:none}
dialog::backdrop{background:var(--ha-dialog-scrim-color,var(--dialog-backdrop-color,rgba(0,0,0,.32)))}
header{display:flex;align-items:center;gap:8px;padding:8px 8px 8px 16px;border-block-end:1px solid var(--divider-color,#e0e0e0)}
h2{flex:1;min-inline-size:0;margin:0;font-size:18px;line-height:24px;font-weight:500;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
button{display:grid;place-items:center;inline-size:44px;block-size:44px;padding:0;border:0;border-radius:50%;background:transparent;color:inherit;font:inherit;cursor:pointer}
button:focus-visible{outline:2px solid var(--primary-color,#03a9f4);outline-offset:2px}
.body{overflow:auto;overscroll-behavior:contain;padding:8px;min-block-size:0}
[data-hat-guard]{position:absolute;inline-size:1px;block-size:1px;overflow:hidden;opacity:0}
@media (max-width:599px){dialog{inline-size:100vw;block-size:100dvh;max-block-size:100dvh;margin:0;border:0;border-radius:0}}`;
  // Sequential focus order of a subtree, across open shadow roots and slots
  // (flat tree order). Hidden, disabled and inert elements are skipped.
  function tabbableElements(root) {
    const out = [];
    const visible = el => typeof el.checkVisibility === 'function' ? el.checkVisibility({visibilityProperty:true, checkVisibilityCSS:true}) : el.getClientRects?.().length > 0;
    const tabbable = el => el.tabIndex >= 0 && el.disabled !== true && !el.matches?.(':disabled') && !el.inert && !el.hasAttribute?.('data-hat-guard') && visible(el);
    const children = node => {
      if (node.shadowRoot) return [...node.shadowRoot.children];
      if (node.localName === 'slot' && typeof node.assignedElements === 'function') {
        const assigned = node.assignedElements({flatten:true});
        if (assigned.length) return assigned;
      }
      return [...(node.children || [])];
    };
    const visit = node => { for (const el of children(node)) { if (el.inert) continue; if (tabbable(el)) out.push(el); visit(el); } };
    visit(root);
    return out;
  }
  // Where Tab / Shift+Tab must move focus so it never leaves the modal dialog;
  // null lets the browser move it. `inside` = focus is in the dialog,
  // `active` = the deepest focused element, `list` = tabbableElements(dialog).
  function tabTrapTarget({shift = false, inside = true, active = null, list = []} = {}) {
    if (!list.length) return null;
    const first = list[0], last = list[list.length - 1];
    if (!inside) return shift ? last : first;
    if (!shift && active === last) return first;
    if (shift && active === first) return last;
    return null;
  }
  // Where focus goes when the dialog closes: the opener while it is still in
  // the page; after the small card re-rendered (opener replaced), the
  // [data-hat-open] element of the same card, then the card itself.
  function returnTarget(opener, host) {
    if (opener?.isConnected) return opener;
    if (!host?.isConnected) return null;
    const open = host.shadowRoot?.querySelector?.('[data-hat-open]');
    return open?.isConnected ? open : host;
  }
  // Focused elements from the document down through open shadow roots.
  function activeChain(doc) {
    const chain = [];
    for (let a = doc.activeElement; a; a = a.shadowRoot?.activeElement) chain.push(a);
    return chain;
  }
  // True when `el` sits inside an open modal <dialog> other than `own`.
  function inOtherModal(el, own) {
    for (let n = el; n; n = n.parentNode || n.host) if (n !== own && n.localName === 'dialog' && n.matches?.(':modal')) return true;
    return false;
  }
  // Defined once per window, whichever bundle loads first.
  function defineFullCardDialog(win) {
    const existing = win.customElements.get(DIALOG_TAG);
    if (existing && (existing.haToolsRevision || 0) >= DIALOG_REVISION) return DIALOG_TAG;
    const tag = existing ? `${DIALOG_TAG}-r${DIALOG_REVISION}` : DIALOG_TAG;
    if (win.customElements.get(tag)) return tag;
    win.customElements.define(tag, class extends win.HTMLElement {
      static get haToolsRevision() { return DIALOG_REVISION; }
      open({tagName, config, hass, title, language, opener, host}) {
        const doc = this.ownerDocument, view = doc.defaultView, pl = String(language || '').startsWith('pl');
        const root = this.shadowRoot || this.attachShadow({mode:'open'});
        root.innerHTML = `<style>${DIALOG_CSS}</style><dialog aria-labelledby="t" aria-modal="true"><header><h2 id="t"></h2><button type="button" data-close autofocus><ha-icon icon="mdi:close" aria-hidden="true"></ha-icon></button></header><div class="body"></div><span data-hat-guard tabindex="0" aria-hidden="true"></span></dialog>`;
        root.querySelector('h2').textContent = title ? String(title) : '';
        const close = root.querySelector('[data-close]');
        close.setAttribute('aria-label', pl ? 'Zamknij' : 'Close');
        const card = doc.createElement(tagName);
        card.setConfig(copy(config || {}));
        if (hass) card.hass = hass;
        root.querySelector('.body').append(card);
        this._card = card; this._opener = opener || null; this._host = host || null;
        this._id = Math.random().toString(36).slice(2);
        this._popstate = () => { if (view.history.state?.haToolsFullCard !== this._id) this.close(true); };
        const dialog = root.querySelector('dialog');
        dialog.addEventListener('cancel', event => { event.preventDefault(); this.close(); });
        close.addEventListener('click', () => this.close());
        // Focus trap: Tab after the last control and Shift+Tab before the close
        // button wrap around, so focus never reaches the page or browser chrome.
        // A dialog Home Assistant opens on top (more-info from a row in the
        // full card) keeps its own focus; ours resumes when it closes.
        this._keydown = event => {
          if (event.key !== 'Tab' || event.altKey || event.ctrlKey || event.metaKey) return;
          const chain = activeChain(doc), active = chain[chain.length - 1] || null, inside = chain.includes(this);
          if (!inside && inOtherModal(active, dialog)) return;
          const target = tabTrapTarget({shift:event.shiftKey, inside, active, list:tabbableElements(dialog)});
          if (target) { event.preventDefault(); target.focus(); }
        };
        this._lastFocus = null;
        dialog.addEventListener('focusin', event => { this._lastFocus = event.composedPath()[0] || null; });
        this._dialogClosed = () => setTimeout(() => {
          if (!this._id) return;
          const chain = activeChain(doc), active = chain[chain.length - 1] || null;
          if (chain.includes(this) || inOtherModal(active, dialog)) return;
          (this._lastFocus?.isConnected ? this._lastFocus : close).focus({preventScroll:true});
        }, 0);
        // Navigation from inside the full card leaves the dialog behind.
        this._href = view.location.href;
        this._location = () => { if (view.location.href !== this._href) this.close(true); };
        root.querySelector('[data-hat-guard]').addEventListener('focus', () => close.focus());
        doc.addEventListener('keydown', this._keydown, true);
        view.history.pushState({...(view.history.state || {}), haToolsFullCard:this._id}, '', view.location.href);
        view.addEventListener('popstate', this._popstate);
        view.addEventListener('location-changed', this._location);
        view.addEventListener('dialog-closed', this._dialogClosed);
        dialog.showModal();
        this._setBackground(true);
        if (root.activeElement !== close) close.focus();
        return this;
      }
      // The page behind the modal is inert and hidden from assistive technology
      // while it is open; only what this dialog changed is restored. Mounted in
      // Home Assistant's root, that is the branch holding the page and the
      // opener plus the other body children; HA's own dialogs mounted beside
      // it stay usable, so more-info opened from the full card works.
      _backgroundTargets() {
        const doc = this.ownerDocument, mount = this.parentNode;
        const skip = el => el === this || el.inert || ['script', 'style', 'link', 'template', 'meta'].includes(el.localName);
        if (!mount || mount === doc.body) return [...doc.body.children].filter(el => !skip(el));
        let branch = null;
        for (let n = this._opener; n; n = n.parentNode || n.host) if (n.parentNode === mount) { branch = n; break; }
        return [...[...mount.children].filter(el => !skip(el) && (el === branch || el.localName === 'home-assistant-main')),
          ...[...doc.body.children].filter(el => el !== mount.host && !skip(el))];
      }
      _setBackground(hidden) {
        if (hidden) {
          this._background = [];
          for (const el of this._backgroundTargets()) {
            this._background.push([el, el.getAttribute('aria-hidden')]);
            el.inert = true; el.setAttribute('aria-hidden', 'true');
          }
          return;
        }
        for (const [el, aria] of this._background || []) {
          el.inert = false;
          if (aria === null) el.removeAttribute('aria-hidden'); else el.setAttribute('aria-hidden', aria);
        }
        this._background = [];
      }
      set hass(value) { if (this._card) this._card.hass = value; }
      get card() { return this._card || null; }
      disconnectedCallback() { if (this._id) this.close(true); }
      close(fromHistory = false) {
        if (!this._id) return;
        const doc = this.ownerDocument, view = doc.defaultView, id = this._id;
        this._id = null;
        view.removeEventListener('popstate', this._popstate);
        view.removeEventListener('location-changed', this._location);
        view.removeEventListener('dialog-closed', this._dialogClosed);
        doc.removeEventListener('keydown', this._keydown, true);
        this._setBackground(false);
        this.shadowRoot?.querySelector('dialog')?.close();
        if (!fromHistory && view.history.state?.haToolsFullCard === id) view.history.back();
        this.remove();
        returnTarget(this._opener, this._host)?.focus({preventScroll:true});
        this.dispatchEvent(new view.CustomEvent('closed'));
      }
    });
    return tag;
  }
  const openDialogs = new WeakMap();
  // Native <dialog>.showModal() plus a focus trap and an inert page behind it:
  // Tab wraps inside, Esc and browser back close it, focus returns to the
  // opener, full-screen sheet below 600 px. Forward hass with handle.hass = hass.
  // Mounted where Home Assistant mounts its own dialogs (the home-assistant
  // shadow root; document.body elsewhere), so the frontend events of the full
  // card (hass-more-info, hass-action, show-dialog, hass-notification,
  // context-request ...) reach HA's root listeners on their normal path.
  // The title is the small card's name, then its title, then the tool's name
  // (displayNameFor), then options.title, then the config's title.
  function openFullCardDialog(host, tagName, fullConfig, options = {}) {
    const doc = host.ownerDocument, win = doc.defaultView;
    const current = openDialogs.get(host);
    if (current?.isConnected) return current;
    const element = doc.createElement(defineFullCardDialog(win));
    const ha = doc.querySelector('home-assistant');
    (ha?.shadowRoot || doc.body).append(element);
    const opener = options.opener || host.shadowRoot?.activeElement || host;
    try {
      element.open({tagName, config:fullConfig, hass:options.hass ?? host.hass ?? host._hass,
        title:displayNameFor(host) || options.title || fullConfig?.title, language:options.language ?? (host.hass ?? host._hass)?.language, opener, host});
    } catch (error) { element.remove(); throw error; }
    openDialogs.set(host, element);
    element.addEventListener('closed', () => { if (openDialogs.get(host) === element) openDialogs.delete(host); });
    return element;
  }

  // ---- appearance and small-card rendering --------------------------------
  // Inline custom properties for the .hat-l root. Theme and card-mod users
  // override --ha-tools-* on the card host; defaults produce no overrides.
  function appearanceVars(normalized = {}) {
    const vars = {};
    if (normalized.appearance === 'pill') vars['--hat-l-radius'] = 'var(--ha-tools-card-radius,999px)';
    if (normalized.appearance === 'flat') {
      vars['--hat-l-bg'] = 'var(--ha-tools-card-background,transparent)';
      vars['--hat-l-border'] = 'var(--ha-tools-card-border,none)';
      vars['--hat-l-shadow'] = 'var(--ha-tools-card-box-shadow,none)';
    }
    if (normalized.accent === 'theme') {
      vars['--hat-l-accent'] = 'var(--ha-tools-accent,var(--primary-color,#03a9f4))';
      vars['--hat-l-glyph'] = 'var(--hat-l-accent)';
    }
    return vars;
  }
  const styleAttr = vars => Object.entries(vars).map(([k, v]) => `${k}:${v}`).join(';');
  const m = METRICS, b = BUTTON;
  const layoutCss = `.hat-l{container-type:inline-size;box-sizing:border-box;min-inline-size:0;block-size:100%;overflow:hidden;font:inherit;color:var(--primary-text-color,#212121);
--hat-l-state:var(--secondary-text-color,#727272);
--hat-l-bg:var(--ha-tools-card-background,var(--ha-card-background,var(--card-background-color,#fff)));
--hat-l-border:var(--ha-tools-card-border,var(--ha-card-border-width,1px) solid var(--ha-card-border-color,var(--divider-color,#e0e0e0)));
--hat-l-radius:var(--ha-tools-card-radius,var(--ha-card-border-radius,12px));
--hat-l-shadow:var(--ha-tools-card-box-shadow,var(--bubble-button-box-shadow,var(--bubble-box-shadow,var(--ha-card-box-shadow,none))));
--hat-l-pill-h:var(--ha-tools-pill-height,${m.row}px);
--hat-l-accent:var(--ha-tools-accent,var(--hat-l-state));
--hat-l-icon-bg:var(--ha-tools-icon-background,var(--bubble-button-icon-background-color,var(--bubble-icon-background-color,var(--secondary-background-color,#e5e5e5))));
--hat-l-glyph:var(--ha-tools-icon-color,var(--bubble-icon-color,var(--primary-text-color,#212121)));
background:var(--hat-l-bg);border:var(--hat-l-border);border-radius:var(--hat-l-radius);box-shadow:var(--hat-l-shadow);display:flex;align-items:center;gap:8px;padding:0 ${m.pad}px}
.hat-l[data-state=ok]{--hat-l-state:var(--success-color,#43a047)}
.hat-l[data-state=warn]{--hat-l-state:var(--warning-color,#ffa600)}
.hat-l[data-state=error]{--hat-l-state:var(--error-color,#db4437)}
.hat-l[data-state=idle]{--hat-l-state:var(--disabled-text-color,var(--secondary-text-color,#727272))}
.hat-l[data-state=warn],.hat-l[data-state=error]{--hat-l-glyph:var(--hat-l-accent)}
.hat-l[data-variant=button]{block-size:var(--hat-l-pill-h)}
.hat-l-main{flex:1 1 auto;min-inline-size:0;display:flex;align-items:center;gap:${b.textGap}px;align-self:stretch;cursor:pointer;border-radius:inherit;outline:none;-webkit-tap-highlight-color:transparent;user-select:none}
.hat-l-main:focus-visible,.hat-l button:focus-visible{outline:2px solid var(--primary-color,#03a9f4);outline-offset:-2px}
.hat-l-icon{flex:none;display:grid;place-items:center;inline-size:${m.icon}px;block-size:${m.icon}px;border-radius:50%;color:var(--hat-l-accent);background:color-mix(in srgb,var(--hat-l-accent) 18%,transparent);--mdc-icon-size:22px}
.hat-l-text{flex:1 1 auto;min-inline-size:0;display:grid}
.hat-l-name,.hat-l-line,.hat-l-secondary{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;min-inline-size:0}
.hat-l-name{font-size:14px;line-height:${m.line}px;font-weight:500}
.hat-l-line{font-size:12px;line-height:${m.small}px;color:var(--secondary-text-color,#727272)}
.hat-l-value{font-weight:600;color:var(--primary-text-color,#212121)}
.hat-l[data-variant=button] .hat-l-icon,.hat-l[data-variant=tile] .hat-l-icon{inline-size:${b.icon}px;block-size:${b.icon}px;--mdc-icon-size:${b.glyph}px;color:var(--hat-l-glyph);background:var(--hat-l-icon-bg)}
.hat-l[data-variant=button] .hat-l-text,.hat-l[data-variant=tile] .hat-l-text{padding-inline-end:${b.end - m.pad}px}
.hat-l[data-variant=button] .hat-l-name,.hat-l[data-variant=tile] .hat-l-name{font-size:${b.name}px;line-height:${b.line}px;font-weight:600}
.hat-l[data-variant=button] .hat-l-line,.hat-l[data-variant=tile] .hat-l-line{font-size:${b.state}px;line-height:${b.line}px;color:var(--primary-text-color,#212121);opacity:${b.stateOpacity}}
.hat-l[data-variant=button] .hat-l-value,.hat-l[data-variant=tile] .hat-l-value{font-weight:400;color:inherit}
.hat-l-line .hat-l-secondary::before{content:" · "}
.hat-l-actions{flex:none;display:flex;flex-wrap:nowrap;gap:4px;min-inline-size:0}
.hat-l-actions button{display:inline-flex;align-items:center;justify-content:center;gap:6px;block-size:${m.action}px;min-inline-size:${m.action}px;padding:0 8px;border:0;border-radius:var(--ha-tools-action-radius,999px);background:color-mix(in srgb,var(--hat-l-accent) 14%,transparent);color:var(--primary-text-color,#212121);font:inherit;font-size:13px;cursor:pointer;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;--mdc-icon-size:20px}
.hat-l-actions button:disabled{opacity:.5;cursor:default}
.hat-l[data-variant=button] .hat-l-actions button{padding:0;inline-size:${m.action}px;border-radius:50%}
.hat-l[data-variant=button] .hat-l-action-label{display:none}
.hat-l[data-variant=compact]{display:grid;grid-template-columns:minmax(0,1fr);align-content:start;gap:${m.lineGap}px;padding:${m.pad}px}
.hat-l[data-variant=compact] .hat-l-main{align-self:auto;block-size:${m.icon}px}
.hat-l[data-variant=compact] .hat-l-text{grid-template-columns:minmax(0,1fr) auto;column-gap:8px;align-items:baseline}
.hat-l[data-variant=compact] .hat-l-line{font-size:14px;line-height:${m.line}px;text-align:end}
.hat-l-summary{font-size:13px;line-height:${m.line}px;color:var(--secondary-text-color,#727272);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.hat-l[data-variant=compact] .hat-l-actions button{flex:1 1 0;min-inline-size:0}
@container (max-width:239px){.hat-l[data-variant=button] .hat-l-actions,.hat-l[data-variant=tile] .hat-l-actions,.hat-l[data-variant=button] .hat-l-line .hat-l-secondary,.hat-l[data-variant=tile] .hat-l-line .hat-l-secondary{display:none}.hat-l-action-label{display:none}}
@container (max-width:140px){.hat-l-name,.hat-l-line .hat-l-secondary,.hat-l[data-variant=button] .hat-l-actions,.hat-l[data-variant=tile] .hat-l-actions{display:none}.hat-l-main{gap:6px}.hat-l[data-variant=button] .hat-l-icon,.hat-l[data-variant=tile] .hat-l-icon{inline-size:${m.icon}px;block-size:${m.icon}px;--mdc-icon-size:22px}.hat-l[data-variant=button] .hat-l-text,.hat-l[data-variant=tile] .hat-l-text{padding-inline-end:0}.hat-l[data-variant=button] .hat-l-line,.hat-l[data-variant=tile] .hat-l-line{line-height:${m.small}px}}
@container (max-width:90px){.hat-l-icon{display:none}}`;

  function sanitizeSummary(summary = {}) {
    const text = value => value == null ? '' : typeof value === 'string' ? value : typeof value === 'number' && Number.isFinite(value) ? String(value) : '';
    return {
      icon: typeof summary.icon === 'string' && ICON.test(summary.icon) ? summary.icon : 'mdi:information-outline',
      name: text(summary.name), value: text(summary.value), secondary: text(summary.secondary),
      state: STATES.includes(summary.state) ? summary.state : 'idle',
      actions: (Array.isArray(summary.actions) ? summary.actions : []).filter(a => a && typeof a.id === 'string' && a.id)
        .map(a => ({id:a.id, label:text(a.label) || a.id, icon:typeof a.icon === 'string' && ICON.test(a.icon) ? a.icon : '', disabled:a.disabled === true})),
    };
  }
  // Renders the button / tile / compact surface from one tool summary.
  // `esc` must escape & < > " ' (the tool's own HTML escaper). The
  // [data-hat-open] element is role=button tabindex=0: the consumer binds
  // bindCardActions() (click, hold, double tap, Enter and Space) to it, and
  // delegated clicks on [data-hat-action] buttons run quick actions.
  function renderSummary(normalized, summary, esc) {
    if (typeof esc !== 'function') throw new TypeError('renderSummary needs an HTML escape function');
    const n = normalized || {}, s = sanitizeSummary(summary);
    const variant = ['button', 'tile', 'compact'].includes(n.variant) ? n.variant : 'tile';
    const icon = typeof n.icon === 'string' && ICON.test(n.icon) ? n.icon : s.icon;
    const name = typeof n.name === 'string' && n.name ? n.name : s.name;
    // Dialog title: the card's name, then its title, then the tool's name.
    const title = (typeof n.title === 'string' || typeof n.title === 'number') ? String(n.title) : '';
    const dialogName = typeof n.name === 'string' && n.name ? n.name : title || s.name;
    const showIcon = n.show_icon !== false, showName = n.show_name !== false, showState = n.show_state !== false;
    const limit = variant === 'tile' ? 1 : MAX_QUICK_ACTIONS;
    const allowed = Array.isArray(n.quick_actions) ? n.quick_actions : null;
    const actions = (allowed ? allowed.map(id => s.actions.find(a => a.id === id)).filter(Boolean) : s.actions).slice(0, limit);
    const spoken = [name, s.value, s.secondary].filter(Boolean).join(', ');
    const style = styleAttr(appearanceVars(n));
    const line = showState && (s.value || s.secondary) ? `<span class="hat-l-line">${s.value ? `<span class="hat-l-value">${esc(s.value)}</span>` : ''}${s.secondary && variant !== 'compact' ? `<span class="hat-l-secondary">${esc(s.secondary)}</span>` : ''}</span>` : '';
    const main = `<div class="hat-l-main" role="button" tabindex="0" data-hat-open data-hat-name="${esc(dialogName)}" aria-label="${esc(spoken || name || icon)}">`
      + (showIcon ? `<span class="hat-l-icon" aria-hidden="true"><ha-icon icon="${esc(icon)}"></ha-icon></span>` : '')
      + `<span class="hat-l-text">${showName && name ? `<span class="hat-l-name">${esc(name)}</span>` : ''}${line}</span></div>`;
    const summaryRow = variant === 'compact' && showState && s.secondary ? `<div class="hat-l-summary">${esc(s.secondary)}</div>` : '';
    const buttons = actions.length ? `<div class="hat-l-actions">${actions.map(a => `<button type="button" data-hat-action="${esc(a.id)}" aria-label="${esc(a.label)}"${variant === 'button' ? ` title="${esc(a.label)}"` : ''}${a.disabled ? ' disabled' : ''}>${a.icon ? `<ha-icon icon="${esc(a.icon)}" aria-hidden="true"></ha-icon>` : ''}<span class="hat-l-action-label">${esc(a.label)}</span></button>`).join('')}</div>` : '';
    return `<div class="hat-l" data-variant="${variant}" data-appearance="${esc(APPEARANCES.includes(n.appearance) ? n.appearance : 'card')}" data-state="${s.state}"${style ? ` style="${esc(style)}"` : ''}>${main}${summaryRow}${buttons}</div>`;
  }
  // The original DB1 tile API: one value, one secondary line, one action.
  function tileMarkup({icon, name, value, secondary, state, actionLabel} = {}, esc) {
    return renderSummary({variant:'tile'}, {icon, name, value, secondary, state, actions:actionLabel ? [{id:'primary', label:actionLabel}] : []}, esc);
  }
  // Calls spec.summary(hass, normalized) and renders it; a throwing summary
  // renders an idle surface instead of breaking the dashboard.
  function renderCardSummary(spec, hass, normalized, esc) {
    let summary;
    try { summary = typeof spec?.summary === 'function' ? spec.summary(hass, normalized) : null; } catch (_) { summary = null; }
    return renderSummary(normalized, summary || {state:'idle'}, esc);
  }

  // ---- editor ---------------------------------------------------------------
  const LABELS = {
    title:['Title', 'Tytuł'], variant:['Card size', 'Rozmiar karty'], appearance_group:['Appearance', 'Wygląd'],
    interactions_group:['Interactions', 'Interakcje'], content_group:['Content', 'Zawartość'],
    appearance:['Style', 'Styl'], accent:['Colour', 'Kolor'], icon:['Icon', 'Ikona'], name:['Name', 'Nazwa'],
    show_icon:['Show icon', 'Pokaż ikonę'], show_name:['Show name', 'Pokaż nazwę'], show_state:['Show state', 'Pokaż stan'],
    show_header:['Show header', 'Pokaż nagłówek'], show_help:['Show help', 'Pokaż pomoc'], show_support:['Show support (administrator)', 'Pokaż wsparcie (administrator)'],
    tap_target:['Tap action', 'Akcja dotknięcia'], hold_action:['Hold action', 'Akcja przytrzymania'], double_tap_action:['Double tap action', 'Akcja podwójnego dotknięcia'],
    tap_entity:['Entity for details', 'Encja do szczegółów'], navigation_path:['Navigation path', 'Ścieżka widoku'],
    tabs:['Visible tabs', 'Widoczne zakładki'], default_tab:['First tab', 'Pierwsza zakładka'], quick_actions:['Quick actions (max 3)', 'Szybkie akcje (maks. 3)'],
  };
  const OPTION_LABELS = {
    button:['Button', 'Przycisk'], tile:['Tile', 'Kafelek'], compact:['Compact', 'Kompaktowa'], full:['Full', 'Pełna'],
    card:['Card', 'Karta'], flat:['Flat (no background)', 'Płaska (bez tła)'], pill:['Pill', 'Pigułka'],
    state:['By state', 'Według stanu'], theme:['Theme colour', 'Kolor motywu'],
    none:['Nothing', 'Nic'], 'more-info':['Entity details', 'Szczegóły encji'], navigate:['Open view', 'Otwórz widok'],
  };
  const OPTION_LABEL_FULL_ACTION = ['Open full card', 'Otwórz pełną kartę'];
  function editorLabels(language = 'en') {
    const i = String(language).startsWith('pl') ? 1 : 0;
    return Object.fromEntries(Object.entries(LABELS).map(([k, v]) => [k, v[i]]));
  }
  // ha-form schema. Pass {config} to hide fields that do not apply (entity
  // only for more-info, path only for navigate); omit it for the full list.
  function editorSchema(spec = {}, options = {}) {
    const s = checkSpec(spec), language = options.language || 'en', i = String(language).startsWith('pl') ? 1 : 0;
    const config = options.config, opt = id => ({value:id, label:OPTION_LABELS[id][i]});
    const action = id => id === 'full' ? {value:'full', label:OPTION_LABEL_FULL_ACTION[i]} : opt(id);
    const select = (ids, make = opt, extra = {}) => ({select:{mode:'dropdown', options:ids.map(make), ...extra}});
    const kinds = config ? ['tap_target', 'hold_action', 'double_tap_action'].map(k => typeof config[k] === 'string' ? config[k] : config[k]?.action) : null;
    const content = [{name:'title', selector:{text:{}}}];
    if (s.tabs.length) {
      const tabOptions = s.tabs.map(id => ({value:id, label:label(spec.tabLabels?.[id] ?? id, language)}));
      const visible = config && Array.isArray(config.tabs) && config.tabs.length ? tabOptions.filter(o => config.tabs.includes(o.value)) : tabOptions;
      content.push({name:'tabs', selector:{select:{multiple:true, mode:'list', options:tabOptions}}}, {name:'default_tab', selector:{select:{mode:'dropdown', options:visible}}});
    }
    for (const [key, scope] of Object.entries(spec.scope || {})) {
      const selector = scope.selector === 'entity' ? {entity:{multiple:!!scope.multiple, ...(scope.domain ? {filter:{domain:scope.domain}} : {})}}
        : scope.selector === 'area' ? {area:{multiple:!!scope.multiple}}
          : scope.selector === 'select' ? {select:{multiple:!!scope.multiple, mode:'dropdown', options:scope.options.map(o => typeof o === 'object' ? {value:o.value, label:label(o.label ?? o.value, language)} : {value:o, label:String(o)})}}
            : {text:{}};
      content.push({name:key, selector});
    }
    if (s.quick.length) content.push({name:'quick_actions', selector:{select:{multiple:true, mode:'list', options:s.quick.map(a => ({value:a.id, label:label(a.label ?? a.id, language)}))}}});
    content.push({name:'show_header', selector:{boolean:{}}}, {name:'show_help', selector:{boolean:{}}}, {name:'show_support', selector:{boolean:{}}});
    const appearance = [
      {name:'appearance', selector:select(APPEARANCES)}, {name:'accent', selector:select(ACCENTS)},
      {name:'icon', selector:{icon:{}}}, {name:'name', selector:{text:{}}},
      {name:'show_icon', selector:{boolean:{}}}, {name:'show_name', selector:{boolean:{}}}, {name:'show_state', selector:{boolean:{}}},
    ];
    const interactions = [
      {name:'tap_target', selector:select(TAP_KINDS, action)},
      {name:'hold_action', selector:select(GESTURE_KINDS, action)},
      {name:'double_tap_action', selector:select(GESTURE_KINDS, action)},
    ];
    if (!kinds || kinds.includes('more-info')) interactions.push({name:'tap_entity', selector:{entity:{}}});
    if (!kinds || kinds.includes('navigate')) interactions.push({name:'navigation_path', selector:{navigation:{}}});
    return [
      {name:'variant', selector:select(s.variants)},
      {name:'content_group', type:'expandable', flatten:true, schema:content},
      {name:'appearance_group', type:'expandable', flatten:true, schema:appearance},
      {name:'interactions_group', type:'expandable', flatten:true, schema:interactions},
    ];
  }
  const fieldNames = schema => schema.flatMap(item => item.type === 'expandable' ? fieldNames(item.schema) : [item.name]);
  // HA getConfigForm() result (HA 2025.2+): {schema, computeLabel, assertConfig}.
  function configForm(spec = {}, options = {}) {
    const labels = editorLabels(options.language);
    return {schema:editorSchema(spec, options), computeLabel:item => labels[item.name] ?? item.name,
      assertConfig:config => { normalizeCardLayoutConfig(config, spec); }};
  }
  // Applies an ha-form value-changed value to the stored config and removes
  // every DB1 key that equals its default, so YAML stays minimal. Keys the
  // form does not own (type, tool options, unknown legacy keys) are kept.
  function mergeEditorValue(config = {}, value = {}, spec = {}) {
    const s = checkSpec(spec), out = {...config}, owned = fieldNames(editorSchema(spec));
    for (const key of owned) {
      if (own(value, key) && value[key] !== undefined && value[key] !== null && value[key] !== '') out[key] = copy(value[key]);
      else delete out[key];
    }
    for (const [key, item] of Object.entries(value)) if (!owned.includes(key) && item !== undefined) out[key] = copy(item);
    // A chosen size wins over legacy compact:true at render time, so compact is kept:
    // clearing the size brings the card back to its earlier layout. Only a pure
    // alias (variant compact on a tool without legacy compact rendering) is dropped.
    if (out.variant === 'compact' && !spec.legacyCompact) delete out.compact;
    for (const key of [...BOOLEANS, 'appearance', 'accent', 'tap_target', 'hold_action', 'double_tap_action']) if (own(out, key) && out[key] === s.defaults[key]) delete out[key];
    const kinds = ['tap_target', 'hold_action', 'double_tap_action'].map(k => typeof out[k] === 'string' ? out[k] : out[k]?.action ?? (k === 'tap_target' ? 'full' : 'none'));
    if (!kinds.includes('more-info')) delete out.tap_entity;
    if (!kinds.includes('navigate')) delete out.navigation_path;
    if (s.tabs.length) {
      const visible = Array.isArray(out.tabs) && out.tabs.length ? out.tabs : s.tabs;
      if (Array.isArray(out.tabs) && (!out.tabs.length || (out.tabs.length === s.tabs.length && out.tabs.every((id, n) => id === s.tabs[n])))) delete out.tabs;
      if (own(out, 'default_tab') && (out.default_tab === defaultTabFor(spec, visible) || !visible.includes(out.default_tab))) delete out.default_tab;
    }
    if (Array.isArray(out.quick_actions)) {
      const fallback = defaultQuickActions(s);
      if (out.quick_actions.length === fallback.length && out.quick_actions.every((id, n) => id === fallback[n])) delete out.quick_actions;
    }
    for (const key of Object.keys(spec.scope || {})) if (Array.isArray(out[key]) && !out[key].length) delete out[key];
    return out;
  }

  // ---- registration -------------------------------------------------------
  // A resource loaded twice (HACS + manual, two dashboards) must not throw.
  function registerCardOnce(win, tag, ctor, customCardEntry) {
    let defined = false, listed = false;
    if (!win.customElements.get(tag)) { win.customElements.define(tag, ctor); defined = true; }
    if (customCardEntry) {
      if (!Array.isArray(win.customCards)) win.customCards = [];
      if (!win.customCards.some(card => card && card.type === customCardEntry.type)) { win.customCards.push({...customCardEntry}); listed = true; }
    }
    return {defined, listed};
  }

  return {
    VERSION:LAYOUT_VERSION, VARIANTS, METRICS, BUTTON_METRICS:copy(BUTTON), GRID:copy(GRID), DIALOG_TAG, DIALOG_REVISION, layoutCss, tileCss:layoutCss,
    normalizeCardLayoutConfig, cardGridOptions, cardSize, estimateRows,
    tapAction, fireTapAction, bindCardActions, fullConfigFor, showTitle, displayNameFor, defineFullCardDialog, openFullCardDialog, tabbableElements, tabTrapTarget, returnTarget,
    appearanceVars, renderSummary, renderCardSummary, tileMarkup,
    editorSchema, editorLabels, configForm, mergeEditorValue, registerCardOnce,
  };
}
// HA_CARD_LAYOUT_END

  const CSS = `
    :host {
      --fp-primary: var(--primary-color, #6366f1); --fp-primary-2: #8b5cf6;
      --fp-card: var(--card-background-color, #ffffff); --fp-bg: var(--primary-background-color, #f6f7fb);
      --fp-soft: color-mix(in srgb, var(--fp-primary) 9%, var(--fp-card));
      --fp-border: var(--divider-color, #e4e7ec); --fp-text: var(--primary-text-color, #101828);
      --fp-muted: var(--secondary-text-color, #667085); --fp-success: #18763b; --fp-warning: #795100; --fp-danger: #b42318; --fp-on-danger: #fff;
      display: block; color: var(--fp-text); font-family: Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; font-size: 15px; line-height: 1.55; -webkit-font-smoothing: antialiased;
    }
    :host(.bento-dark) {
      --fp-card: var(--card-background-color, #151821); --fp-bg: var(--primary-background-color, #0e1117);
      --fp-border: var(--divider-color, #2b3140); --fp-text: var(--primary-text-color, #f4f6fb);
      --fp-success:#81cf99; --fp-warning:#efd080; --fp-danger:#ff9999; --fp-on-danger:#101828;
      --fp-muted: var(--secondary-text-color, #aab2c0); --fp-soft: color-mix(in srgb, var(--fp-primary) 15%, var(--fp-card)); color-scheme: dark;
    }
    :host .ht-result-state { background:transparent; }
    :host(:not(.bento-dark)) .ht-result-state--partial { color:#795100; }
    * { box-sizing: border-box; } button, input, select, textarea { font: inherit; } .channel-badge{display:inline-flex;align-items:center;gap:5px;padding:4px 7px;border:1px solid var(--fp-border);border-radius:8px;background:var(--fp-soft)} .channel-badge ha-icon{--mdc-icon-size:17px} .channel-hint{margin-top:12px} .action-example{width:100%;min-height:240px;resize:vertical;padding:12px;background:var(--fp-bg);color:var(--fp-text);border:1px solid var(--fp-border);border-radius:12px;font:13px/1.6 ui-monospace,monospace;white-space:pre} .card .quick-all{display:flex;align-items:center;flex-wrap:wrap;gap:8px;margin-bottom:12px} .card .quick-all .btn{padding:8px 12px;min-height:44px} .card .quick-all-label{font-weight:600;font-size:14px} .card .quick-all .helper{flex-basis:100%;margin:0} .card .hard-stop{display:grid;gap:8px;margin-bottom:12px;padding:12px;min-height:132px;border:1px solid var(--fp-border);border-left:4px solid var(--fp-danger);border-radius:12px;background:var(--fp-card);color:var(--fp-text)} .card .hard-stop.stopped,.card .hard-stop.stopping,.card .hard-stop.starting{border-left-color:var(--fp-warning);background:var(--fp-soft)} .card .hard-stop.problem{border-left-color:var(--fp-danger);background:var(--fp-soft)} .card .hard-stop-head{display:flex;align-items:center;gap:8px;min-width:0;font-weight:600;font-size:14px} .card .hard-stop-head ha-icon{flex:0 0 auto;--mdc-icon-size:20px;color:var(--fp-danger)} .card .hard-stop.stopped .hard-stop-head ha-icon{color:var(--fp-warning)} .card .hard-stop-title{min-width:0;overflow-wrap:break-word} .card .hard-stop-text{margin:0;min-height:2.6em;overflow-wrap:break-word;color:var(--fp-muted)} .card .hard-stop-countdown{display:block;color:var(--fp-text);font-weight:600} .card .hard-stop-actions{display:flex;flex-wrap:wrap;align-items:center;gap:8px} .card .hard-stop-actions .btn{padding:8px 12px;min-height:44px} .card dialog[data-hard-stop-confirm] li{overflow-wrap:break-word;margin-block:4px} .card .household{margin-top:16px} .action-kind{max-width:100%;min-height:44px;margin-bottom:12px;background:var(--fp-card);color:var(--fp-text);border:1px solid var(--fp-border);border-radius:10px;padding:8px} .action-links{display:flex;flex-wrap:wrap;gap:12px;margin-top:14px} .check-row{display:flex;align-items:center;gap:10px;min-height:44px;margin-bottom:8px} .card .check-row input[type="checkbox"]{flex:0 0 auto;width:22px;height:22px;min-height:22px;min-width:22px;padding:0;margin:11px;accent-color:var(--fp-primary)}
    button:focus-visible, input:focus-visible, select:focus-visible, a:focus-visible { outline: 3px solid color-mix(in srgb, var(--fp-primary) 35%, transparent); outline-offset: 2px; }
    .card { overflow: hidden; background: var(--fp-card); border: 1px solid var(--fp-border); border-radius: 24px; box-shadow: 0 18px 50px rgba(16, 24, 40, .10); }
    .header { display: flex; align-items: center; justify-content: space-between; gap: 16px; padding: 24px 24px 18px; border-bottom: 1px solid var(--fp-border); background: linear-gradient(135deg, var(--fp-soft), transparent 62%); }
    .brand { display: flex; align-items: center; gap: 13px; min-width: 0; }
    .brand-mark { width: 44px; height: 44px; border-radius: 14px; display: grid; place-items: center; color: white; background: linear-gradient(135deg, var(--fp-primary), var(--fp-primary-2)); box-shadow: 0 8px 24px color-mix(in srgb, var(--fp-primary) 30%, transparent); }
    .brand-mark ha-icon { --mdc-icon-size: 24px; } h2, h3, p { margin: 0; } h2 { font-size: 22px; line-height: 1.25; letter-spacing: -.025em; }
    .subtitle { margin-top: 5px; color: var(--fp-muted); font-size: 14px; line-height: 1.45; }
    .status-pill { display: inline-flex; align-items: center; gap: 8px; min-height: 36px; padding: 7px 12px; border-radius: 999px; border: 1px solid var(--fp-border); background: var(--fp-card); color: var(--fp-muted); font-size: 13px; line-height: 1.35; font-weight: 750; }
    .status-dot { width: 8px; height: 8px; border-radius: 50%; background: var(--secondary-text-color, #98a2b3); }
    .status-pill.paused .status-dot { background: var(--fp-success); box-shadow: 0 0 0 4px color-mix(in srgb, var(--fp-success) 16%, transparent); }
    .status-pill.resuming .status-dot, .status-pill.recovering .status-dot { background: var(--fp-warning); } .status-pill.partial .status-dot, .status-pill.error .status-dot { background: var(--fp-danger); }
    .body { padding: 20px 24px 24px; }
    .intro-banner, .notice, .donate-section { border: 1px solid var(--fp-border); border-radius: 18px; background: var(--fp-soft); }
    .intro-banner { position: relative; padding: 18px 50px 18px 18px; margin-bottom: 18px; }
    .intro-headline { padding-right:48px; display: flex; align-items: center; gap: 10px; font-size: 16px; line-height: 1.4; font-weight: 800; } .intro-headline ha-icon { color: var(--fp-primary); }
    .intro-steps { margin: 13px 0 0; padding-left: 24px; color: var(--fp-muted); font-size: 14px; line-height: 1.65; }
    .intro-dismiss { position: absolute; top: 12px; right: 12px; width: 44px; height: 44px; display: grid; place-items: center; border: 1px solid var(--fp-border); border-radius: 999px; background: var(--fp-card); color: var(--fp-muted); cursor: pointer; }
    .intro-dismiss ha-icon { --mdc-icon-size: 17px; }
    .notice { display: flex; gap: 14px; padding: 18px; } .notice > ha-icon { flex: 0 0 auto; color: var(--fp-primary); } .notice.error > ha-icon { color: var(--fp-danger); }
    .notice h3 { margin-bottom: 6px; font-size: 16px; line-height: 1.35; } .notice p, .notice ol { color: var(--fp-muted); font-size: 14px; line-height: 1.6; } .notice ol { margin: 6px 0 0; padding-inline-start: 20px; overflow-wrap: anywhere; }
    .tabs { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 4px; padding: 4px; margin-bottom: 18px; border-radius: 14px; background: var(--fp-bg); }
    .tab-btn { min-height: 44px; padding: 9px 10px; border: 0; border-radius: 11px; background: transparent; color: var(--fp-muted); cursor: pointer; font-size: 13.5px; line-height: 1.35; font-weight: 750; }
    .tab-btn.active { background: var(--fp-card); color: var(--fp-primary); box-shadow: 0 2px 9px rgba(16,24,40,.08); }
    .section { margin-top: 18px; padding: 20px; border: 1px solid var(--fp-border); border-radius: 18px; } .section:first-child { margin-top: 0; }
    .section-head { display: flex; align-items: center; justify-content: space-between; gap: 14px; margin-bottom: 16px; } .section h3 { font-size: 16px; line-height: 1.4; letter-spacing: -.01em; }
    .helper { color: var(--fp-muted); font-size: 13.5px; line-height: 1.6; }
    .camera-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; align-items: start; }
    .camera-card { display: flex; align-items: center; gap: 11px; min-height: 58px; padding: 14px; border: 1px solid var(--fp-border); border-radius: 14px; background: var(--fp-card); cursor: pointer; transition: border-color .18s, background .18s, transform .18s; }
    .camera-grid > .camera-card { grid-column: 1 / -1; }
    .camera-card:hover { transform: translateY(-1px); border-color: color-mix(in srgb, var(--fp-primary) 45%, var(--fp-border)); } .camera-card.selected { border-color: var(--fp-primary); background: var(--fp-soft); }
    .camera-card ha-icon { flex: 0 0 auto; color: var(--fp-primary); --mdc-icon-size: 22px; } .camera-name { min-width: 0; overflow-wrap: break-word; font-size: 14px; line-height: 1.4; font-weight: 700; } .camera-check { margin-left: auto; color: var(--fp-primary); }
    .camera-tile { min-width: 0; padding: 8px; border: 1px solid var(--fp-border); border-radius: 14px; } .camera-tile .camera-card { border: 0; padding: 7px; min-height: 42px; }
    .channel-status { display: flex; flex-wrap: wrap; gap: 5px; margin: 8px 0; } .channel-status span { padding: 3px 7px; border-radius: 7px; background: var(--fp-bg); color: var(--fp-muted); font-size: 12px; }
    .preview-btn { min-height: 34px; padding: 5px 8px; border: 1px solid var(--fp-border); border-radius: 8px; background: var(--fp-card); color: var(--fp-primary); cursor: pointer; font-size: 12px; font-weight: 700; } .preview-btn:disabled { cursor: not-allowed; opacity: .55; }
    .channel-status .channel-badge[data-channel-state="on"] { color:var(--fp-success);border-color:currentColor; }
    .channel-status .channel-badge[data-channel-state="off"],.channel-status .channel-badge[data-channel-state="idle"] { color:var(--fp-muted); }
    .channel-status .channel-badge[data-channel-state="unknown"],.channel-status .channel-badge[data-channel-state="mixed"] { color:var(--fp-warning);border-color:currentColor; }
    .channel-status .channel-badge[data-channel-state="unavailable"] { color:var(--fp-danger);border-color:currentColor; }
    .channel-status .channel-badge[data-channel-state="confirmed"] { color:var(--fp-success);border-color:currentColor; } .channel-status .channel-badge[data-channel-state="unsupported"] { color:var(--fp-muted);border-style:dashed; }
    .confirmed-stopped,.not-confirmed,.live-view-blocked { min-width:0; overflow-wrap:break-word; } .live-view-blocked { color:var(--fp-success); font-weight:600; }
    .camera-feedback { display:grid;gap:8px;padding:12px 0;margin:8px 0;border-top:1px solid var(--fp-border);overflow-wrap:anywhere; }
    [data-video-stop-unconfirmed] { color:var(--fp-warning); }
    .camera-feedback .phase { justify-self:start; } .phase.pausing { color:var(--fp-warning); }
    .camera-deadline-row {display:flex;align-items:baseline;justify-content:space-between;gap:8px;flex-wrap:wrap}.camera-progress{width:100%;height:5px;accent-color:var(--fp-primary);display:block;margin:7px 0}.notification-steps{padding-inline-start:24px;line-height:1.6}.notification-steps li+li{margin-top:8px}.notification-actions{display:flex;flex-wrap:wrap;gap:8px;margin:12px 0}.notification-actions .btn{min-height:44px;text-align:center;text-decoration:none}.status-pill[data-camera-summary]{cursor:pointer;font:inherit;min-height:44px}.status-pill[data-camera-summary]:focus-visible{outline:2px solid var(--fp-primary);outline-offset:3px}
    .camera-countdown { font-weight:750;font-variant-numeric:tabular-nums;overflow-wrap:anywhere; }
    .camera-preview { margin-top:12px;display:grid;gap:8px;min-width:0; } [data-fp-surface] { overflow-anchor:none; } [data-preview-host] { min-width:0;overflow:hidden;border-radius:12px; } .camera-preview > .preview-btn { justify-self:start; } ::slotted([slot="fp-preview"]) { display:block;width:100%; }
    .duration-row + [data-action="resume"] { margin-top: 12px; }
    .seg { display: flex; gap: 5px; padding: 4px; border-radius: 13px; background: var(--fp-bg); }
    .seg-item { flex: 1; min-height: 42px; padding: 8px 10px; border: 0; border-radius: 10px; background: transparent; color: var(--fp-muted); cursor: pointer; font-size: 13.5px; line-height: 1.35; font-weight: 700; }
    .seg-item.selected { background: var(--fp-card); color: var(--fp-primary); box-shadow: 0 2px 8px rgba(16,24,40,.08); }
    .duration-row { display: grid; grid-template-columns: 1fr auto; gap: 10px; margin-top: 12px; }
    input, select { min-height: 42px; width: 100%; padding: 9px 11px; border: 1px solid var(--fp-border); border-radius: 11px; background: var(--fp-card); color: var(--fp-text); }
    .btn { min-height: 44px; padding: 10px 16px; border: 1px solid transparent; border-radius: 12px; cursor: pointer; font-size: 14px; line-height: 1.35; font-weight: 800; } .btn:disabled { cursor: not-allowed; opacity: .55; }
    .btn-primary { color: var(--text-primary-color, #fff); background: var(--primary-color, #2563eb); } .btn-secondary { color: var(--fp-text); background: var(--fp-card); border-color: var(--fp-border); } .btn-danger { color: var(--fp-on-danger); background: var(--fp-danger); } .btn-full { width: 100%; margin-top: 14px; }
    .state-grid { display: grid; gap: 12px; } .state-row > [data-stream-boundary] { grid-column: 1 / -1; } .state-row { display: grid; grid-template-columns: minmax(0,1fr) auto; gap: 14px 16px; padding: 16px; border: 1px solid var(--fp-border); border-radius: 14px; }
    .household-actions { display: flex; flex-wrap: wrap; gap: 9px; align-items: center; justify-content: flex-end; } @container(max-width:620px) { .household-actions { justify-content: flex-start; } } .household .state-meta { display: flex; gap: 6px; } .household .state-meta ha-icon { flex: none; --mdc-icon-size: 18px; color: var(--fp-warning); }
    .state-name { font-size: 15px; line-height: 1.4; font-weight: 750; } .state-meta { margin-top: 7px; color: var(--fp-muted); font-size: 13px; line-height: 1.6; overflow-wrap: break-word; }
    .evidence { grid-column: 1 / -1; color: var(--fp-muted); font-size: 12.5px; line-height: 1.55; } .evidence summary { cursor: pointer; font-weight: 750; } .evidence-list { display: grid; gap: 6px; margin-top: 9px; overflow-wrap: anywhere; }
    .state-actions { grid-column: 1 / -1; display: flex; flex-wrap: wrap; gap: 9px; }
    .phase { align-self: start; padding: 6px 10px; border-radius: 999px; background: var(--fp-bg); font-size: 12.5px; line-height: 1.35; font-weight: 800; } .phase.paused { color: var(--fp-success); } .phase.resuming { color: var(--fp-warning); } .phase.partial, .phase.error { color: var(--fp-danger); }
    .schedule-list { display: grid; gap: 11px; } .schedule-item { display: grid; grid-template-columns: minmax(0,1fr) auto; gap: 14px; padding: 15px; border: 1px solid var(--fp-border); border-radius: 14px; }
    .schedule-title { font-size: 14px; line-height: 1.4; font-weight: 750; } .schedule-meta { margin-top: 6px; color: var(--fp-muted); font-size: 13px; line-height: 1.5; overflow-wrap: break-word; } .schedule-actions { display: flex; gap: 7px; }
    .icon-btn { width: 34px; height: 34px; display: grid; place-items: center; border: 1px solid var(--fp-border); border-radius: 10px; background: var(--fp-card); color: var(--fp-muted); cursor: pointer; } .icon-btn ha-icon { --mdc-icon-size: 18px; }
    .form-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 13px; } .field label { display: block; margin-bottom: 7px; color: var(--fp-muted); font-size: 13px; line-height: 1.4; font-weight: 700; } .field-wide { grid-column: 1 / -1; }
    .days { display: grid; grid-template-columns: repeat(7, minmax(0,1fr)); gap: 5px; } .day-btn { min-height: 40px; padding: 7px 4px; border: 1px solid var(--fp-border); border-radius: 9px; background: var(--fp-card); color: var(--fp-muted); cursor: pointer; font-size: 12.5px; line-height: 1.3; font-weight: 800; } .day-btn.selected { border-color: var(--fp-primary); background: var(--fp-soft); color: var(--fp-primary); } .form-grid > .field { min-width: 0; } .targets { display: flex; flex-wrap: wrap; gap: 6px; min-width: 0; } .target-btn { flex: 0 1 auto; width: auto; min-width: 0; max-width: 100%; min-height: 40px; padding: 7px 12px; padding-inline: 12px; border: 1px solid var(--fp-border); border-radius: 9px; background: var(--fp-card); color: var(--fp-muted); cursor: pointer; font-size: 12.5px; line-height: 1.3; font-weight: 800; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; overflow-wrap: normal; word-break: normal; } .target-btn.selected { border-color: var(--fp-primary); background: var(--fp-soft); color: var(--fp-primary); }
    .form-actions { display: flex; gap: 9px; margin-top: 13px; }
    .donate-section { display: flex; align-items: center; justify-content: flex-start; gap: 8px; margin-top: 8px; padding: 4px 0; font-size: 11px; background:none; border:0; box-shadow:none; } .donate-section button { margin-left:auto; padding:2px 6px; min-height:0; line-height:1; border:0; background:transparent; color:var(--fp-muted); cursor:pointer; } .donate-section .donate-btn { min-height:0; padding:0; border:0; border-radius:0; background:none; color:var(--fp-muted); text-decoration:underline; font-size:11px; line-height:1.35; font-weight:400; } .donate-text h3 { font-size: 15px; line-height: 1.4; } .donate-text p { margin-top: 6px; color: var(--fp-muted); font-size: 13.5px; line-height: 1.55; }
    .donate-buttons { display: flex; gap: 9px; } .donate-btn { display: inline-flex; align-items: center; gap: 7px; min-height: 42px; padding: 9px 12px; border: 1px solid var(--fp-border); border-radius: 11px; background: var(--fp-card); color: var(--fp-text); text-decoration: none; font-size: 13px; line-height: 1.35; font-weight: 750; } .donate-btn ha-icon { --mdc-icon-size: 18px; color: var(--fp-primary); }
    .toast { position: fixed; left: 50%; bottom: 24px; z-index: 10; max-width: min(90vw, 520px); transform: translate(-50%, 90px); opacity: 0; pointer-events: none; padding: 12px 17px; border-radius: 11px; background: #101828; color: #fff; transition: .22s; font-size: 14px; line-height: 1.45; } .toast.show { transform: translate(-50%, 0); opacity: 1; } .toast.error { color:var(--fp-on-danger); background: var(--fp-danger); }
    .empty { padding: 24px; text-align: center; color: var(--fp-muted); font-size: 14px; line-height: 1.55; }

    .donate-section button, .donate-section .donate-btn { min-width:44px;min-height:44px; }
    .history-panel { min-width:0;container-type:inline-size; } .period-toolbar { display:flex;flex-wrap:wrap;gap:10px;align-items:end;margin:16px 0; }
    .period-toolbar label { color:var(--fp-muted);font-size:13px; } .period-toolbar select { display:block;min-height:44px;min-width:100px;margin-top:5px; }
    .period-timeline { list-style:none;padding:0;margin:18px 0;display:grid;gap:10px; }
    .period-timeline li { display:grid;grid-template-columns:minmax(90px,.6fr) minmax(0,1.6fr) auto;gap:12px;align-items:start;border:1px solid var(--fp-border);border-left:3px solid var(--fp-primary);padding:14px;border-radius:12px;background:var(--fp-bg); }
    .period-select { min-height:44px;min-width:44px;max-width:100%;padding:9px 12px;border:1px solid var(--fp-border);border-radius:10px;background:var(--fp-card);color:var(--fp-text);overflow-wrap:anywhere;text-align:start;cursor:pointer; }
    .period-select.selected { border-color:var(--fp-primary);background:var(--fp-soft);box-shadow:inset 0 0 0 1px var(--fp-primary); }
    .period-event { display:grid;gap:2px;font-size:14px;overflow-wrap:anywhere; } .period-event > span:nth-child(odd) { color:var(--fp-muted);font-size:12px; }
    .period-pagination { display:flex;flex-wrap:wrap;gap:10px;align-items:center;justify-content:space-between;margin:16px 0;font-size:13px; }
    .period-detail { padding:18px;margin-top:16px;border:1px solid var(--fp-border);border-radius:14px;overflow-wrap:anywhere; }
    .period-detail h3 { margin-bottom:12px; } .period-detail p { margin:10px 0; }
    .period-detail dl { display:grid;grid-template-columns:minmax(120px,.8fr) minmax(0,1.2fr);gap:6px 12px;margin:12px 0; }
    .period-detail dt { color:var(--fp-muted);font-size:13px; } .period-detail dd { margin:0;font-size:14px; }
    .period-evidence { margin-top:18px; } .period-evidence h4 { margin:0 0 10px; } .period-evidence > div { border-top:1px solid var(--fp-border);padding:12px 0; } .period-evidence code { display:block;font-size:12px;overflow-wrap:anywhere; }
    .period-table-wrap { max-width:100%;overflow:auto;overscroll-behavior:contain; } .period-table { width:100%;border-collapse:collapse;font-size:13px; } .period-table caption { text-align:start;color:var(--fp-muted);padding:10px 0; }
    .period-table th,.period-table td { text-align:start;vertical-align:top;border-bottom:1px solid var(--fp-border);padding:10px;overflow-wrap:anywhere; } .period-table th { font-weight:700;color:var(--fp-muted); }
    .history-panel button,.history-panel select { min-height:44px; } .history-panel button:focus-visible,.history-panel select:focus-visible { outline:3px solid var(--fp-primary);outline-offset:3px; }
    @media (max-width:620px) { .period-timeline li { grid-template-columns:1fr; } .period-detail dl { grid-template-columns:1fr;gap:3px; } .period-detail dd { margin-bottom:9px; } .period-toolbar > button { flex:1; } .period-table th,.period-table td { min-width:110px; } }

    @container (max-width:499px) {
      .period-table,.period-table tbody { display:block; }
      .period-table thead { position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%); }
      .period-table tr { display:grid;gap:8px;border:1px solid var(--fp-border);border-radius:12px;margin:12px 0;padding:12px; }
      .period-table td { display:block;min-width:0;border:0;padding:0; }
      .period-table td::before { content:attr(data-label);display:block;color:var(--fp-muted);font-size:12px;margin-bottom:4px; }
      .period-table-wrap { overflow:visible; }
    }

    :host{container-type:inline-size}
    button,input,select,textarea,a,[role="button"],summary{min-height:44px;min-width:44px;max-width:100%;box-sizing:border-box}
    button,select,summary,a{white-space:normal;overflow-wrap:anywhere}
    .icon-btn{width:44px;height:44px}.camera-tile .camera-card,.preview-btn,.seg-item,.day-btn,.target-btn{min-height:44px}.target-btn{white-space:nowrap;overflow-wrap:normal;min-width:0}
    .tabs{display:flex;flex-wrap:wrap}.tab-btn{flex:1 1 auto}.seg,.schedule-actions,.form-actions,.days{display:flex;flex-wrap:wrap}.seg-item{flex:1 1 90px}.day-btn{flex:0 0 44px}
    .tab-picker{margin-bottom:18px}.brand>div:last-child{min-width:0}.brand-mark{flex:0 0 44px}.brand h2{overflow-wrap:anywhere}
    .action-links a{display:flex;align-items:center}summary{display:list-item;list-style-position:inside;padding-block:11px;line-height:22px}button:focus-visible,input:focus-visible,select:focus-visible,a:focus-visible,[role="button"]:focus-visible,summary:focus-visible{outline:3px solid var(--fp-primary);outline-offset:2px}
    [hidden]{display:none!important}
    @container(max-width:620px){.header,.body{padding-left:16px;padding-right:16px}.header{align-items:flex-start;flex-wrap:wrap}.brand{width:100%}.status-pill{max-width:100%;margin-left:0}.camera-grid,.form-grid,.state-row,.schedule-item,.duration-row{grid-template-columns:minmax(0,1fr)}.field-wide{grid-column:auto}.section{padding:14px}.period-timeline li{grid-template-columns:minmax(0,1fr)}.period-detail dl{grid-template-columns:minmax(0,1fr)}.phase{justify-self:start}.donate-section{flex-wrap:wrap}}
    @media (prefers-reduced-motion: reduce) { * { scroll-behavior: auto !important; transition: none !important; } }
    @media (max-width: 620px) { .header, .body { padding-left: 16px; padding-right: 16px; } .header { align-items: flex-start; flex-wrap: wrap; } .brand { width: 100%; } .status-pill { max-width: 100%; margin-left: 57px; } .tabs { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 6px; } .camera-grid, .form-grid, .state-row, .schedule-item { grid-template-columns: 1fr; } .phase { justify-self: start; } .field-wide { grid-column: auto; } .days { grid-template-columns: repeat(4, minmax(0, 1fr)); } .donate-section { flex-direction: row; align-items: center; } .donate-buttons { flex-direction: column; } .duration-row { grid-template-columns: 1fr; } }
  `;

  // Card sizes (button / tile / compact / full) from the shared layout module.
  // No `variant` keeps the 6.8 full card; `compact: true` keeps its own 6.8 look.
  const LAYOUT = createCardLayoutV1();
  const FP_TAG = 'ha-frigate-privacy';
  const FP_DOMAIN = 'ha_frigate_privacy';
  const FP_LAYOUT = {
    tabs: ['control','schedule','state','history','actions','info'], defaultTab: 'control',
    tabLabels: {control:{en:'Control',pl:'Sterowanie'},schedule:{en:'Schedule',pl:'Harmonogram'},state:{en:'State',pl:'Stan'},history:{en:'History',pl:'Historia'},actions:{en:'Notifications and actions',pl:'Powiadomienia i akcje'},info:{en:'Information',pl:'Informacje'}},
    quickActions: [
      {id:'pause_all_15', label:{en:'Pause all 15 min',pl:'Wstrzymaj wszystkie 15 min'}, default:true},
      {id:'resume_all', label:{en:'Resume all',pl:'Wznów wszystkie'}, default:true},
      {id:'extend_15', label:{en:'Extend +15 min',pl:'Przedłuż +15 min'}, default:true},
      {id:'pause_all_30', label:{en:'Pause all 30 min',pl:'Wstrzymaj wszystkie 30 min'}},
    ],
    scope: {cameras:{selector:'entity', domain:'camera', multiple:true}},
    // Keys read before 6.9 never start throwing; their own checks stay in setConfig.
    lenientKeys: ['title','compact','tabs','default_tab','cameras','show_help','show_support'],
    legacyCompact: {grid:{columns:6, min_rows:2, min_columns:3}, cardSize:3},
    fullGrid: {columns:12, min_rows:4, min_columns:3}, fullCardSize:7, compactCardSize:3,
    summary: (hass, config) => fpSummary(hass, config, null),
  };
  const FP_SMALL_VARIANTS = ['button','tile','compact'];
  // Short text for the pill sub-buttons of a wide button; the full label stays the accessible name.
  const FP_SHORT_LABELS = {pause_all_15:{en:'15 min',pl:'15 min'}, pause_all_30:{en:'30 min',pl:'30 min'}, resume_all:{en:'Resume',pl:'Wznów'}, extend_15:{en:'+15 min',pl:'+15 min'}};
  // At most two of them fit next to a whole name and state on a phone; these give way first.
  const FP_GIVE_WAY = ['extend_15', 'pause_all_30'];
  const fpShortLabels = (html, pl) => {
    const ids = [...html.matchAll(/ data-hat-action="([a-z0-9_]+)"/g)].map(match => match[1]);
    const extra = FP_GIVE_WAY.filter(id => ids.includes(id)).slice(0, Math.max(0, ids.length - 2));
    return html.replace(/ data-hat-action="([a-z0-9_]+)"/g, (match, id) => FP_SHORT_LABELS[id] ? `${match} data-fp-short="${_esc(FP_SHORT_LABELS[id][pl ? 'pl' : 'en'])}"${extra.includes(id) ? ' data-fp-extra' : ''}` : match);
  };
  // A long name takes two lines on a button or tile; one that is still cut keeps its full text as a tooltip.
  const fpNameTitles = html => html.replace(/<span class="hat-l-name">([^<]*)<\/span>/g, (match, name) => `<span class="hat-l-name" title="${name}">${name}</span>`);
  // The ends of privacy this page waits for, from every card on it. Whoever turns
  // privacy on again meanwhile takes these cameras out of the end.
  const fpEnds = new Set();
  const fpOverrule = (cameras, user) => {
    for (const end of fpEnds) if (end.user === user) {
      const taken = end.cameras.filter(id => cameras.includes(id));
      end.cameras = end.cameras.filter(id => !taken.includes(id)); end.overruled.push(...taken);
    }
  };
  // A second tap on "turn off" must not hit the "turn on" that appears in its place,
  // also when privacy has already ended by then. Other cameras answer at once.
  const FP_SECOND_TAP = 700;
  const FP_RECORD_PHASES = ['pausing','paused','partial','resuming','error'];
  // A pause of everything, not of a part an administrator chose. A schedule widens a pause (extension).
  const fpFullScope = record => record?.extension === true || (!(record?.features?.length) && (record?.stream_type || 'all') === 'all');
  const fpIsoTime = value => typeof value === 'string' && /^\d{4}-\d{2}-\d{2}T/.test(value) && Number.isFinite(Date.parse(value)) ? value : null;
  const fpCameraFilter = config => Array.isArray(config?.cameras) && config.cameras.length ? config.cameras : null;
  const fpInScope = (filter, id, entityId) => !filter || filter.includes(id) || filter.includes(`camera.${id}`) || (!!entityId && filter.includes(entityId));

  // Read-only state from the integration's own entities (household members, or
  // before the admin-only state has loaded). Cached per entity registry object.
  const fpEntityIndex = new WeakMap();
  function fpEntities(hass) {
    const registry = hass?.entities;
    if (!registry || typeof registry !== 'object') return null;
    let index = fpEntityIndex.get(registry);
    if (!index) {
      const own = Object.values(registry).filter(item => item && item.platform === FP_DOMAIN && typeof item.entity_id === 'string');
      index = {
        cameras: own.filter(item => item.translation_key === 'privacy_state' && item.entity_id.startsWith('sensor.')),
        until: own.filter(item => item.translation_key === 'privacy_until' && item.entity_id.startsWith('sensor.')),
        hardStop: own.find(item => item.translation_key === 'frigate_hard_stop')?.entity_id || null,
        hardStopProblem: own.find(item => item.translation_key === 'frigate_hard_stop_problem')?.entity_id || null,
        any: own.length > 0,
      };
      fpEntityIndex.set(registry, index);
    }
    return index;
  }
  function fpEntitySnapshot(hass, config) {
    const index = fpEntities(hass);
    if (!index || !index.any) return {available:false};
    const filter = fpCameraFilter(config), states = hass.states || {};
    const cameraId = item => {
      const identifiers = hass.devices?.[item.device_id]?.identifiers;
      const match = Array.isArray(identifiers) ? identifiers.find(pair => Array.isArray(pair) && pair[0] === FP_DOMAIN && pair[1] !== FP_DOMAIN) : null;
      return match ? String(match[1]) : item.entity_id.slice(7).replace(/_privacy_state$/, '');
    };
    const cameras = [], records = {};
    let unavailable = 0;
    for (const item of index.cameras) {
      const id = cameraId(item);
      if (!fpInScope(filter, id)) continue;
      const state = states[item.entity_id], device = hass.devices?.[item.device_id];
      cameras.push({id, name:device?.name_by_user || device?.name || id});
      if (!state || state.state === 'unavailable' || state.state === 'unknown') { unavailable += 1; continue; }
      if (!FP_RECORD_PHASES.includes(state.state)) continue;
      const until = index.until.find(other => other.device_id && other.device_id === item.device_id);
      records[id] = {phase:state.state, ends_at:fpIsoTime(states[until?.entity_id]?.state), resume_blocked:state.attributes?.resume_blocked === true, limited:state.state === 'paused' && state.attributes?.full_privacy === false};
    }
    const on = entityId => !!entityId && states[entityId]?.state === 'on';
    return {available:true, recovering:cameras.length > 0 && unavailable === cameras.length, cameras, records,
      hardStop:index.hardStop ? {active:on(index.hardStop), problem:on(index.hardStopProblem), endsAt:fpIsoTime(states[index.hardStop]?.attributes?.ends_at)} : null,
      schedules:null, actions:[]};
  }
  // Next start of an enabled schedule (days 1 = Monday … 7 = Sunday) in HA's time zone.
  function fpNextSchedule(schedules, timeZone, now = Date.now()) {
    if (!Array.isArray(schedules) || !schedules.length) return null;
    let parts;
    try { parts = Object.fromEntries(new Intl.DateTimeFormat('en-US', {timeZone, weekday:'short', hour:'2-digit', minute:'2-digit', hourCycle:'h23'}).formatToParts(now).map(part => [part.type, part.value])); } catch (_) { return null; }
    const today = ['Mon','Tue','Wed','Thu','Fri','Sat','Sun'].indexOf(parts.weekday) + 1, minute = Number(parts.hour) * 60 + Number(parts.minute);
    if (!today) return null;
    let best = null;
    for (const item of schedules) {
      if (!item || item.enabled === false || !Array.isArray(item.days)) continue;
      const start = (Number(item.startHour) || 0) * 60 + (Number(item.startMin) || 0);
      for (let offset = 0; offset < 8; offset += 1) {
        const day = (today - 1 + offset) % 7 + 1;
        if (!item.days.includes(day) || (offset === 0 && start <= minute)) continue;
        const delta = offset * 1440 + start - minute;
        if (!best || delta < best.delta) best = {delta, offset, day, start};
        break;
      }
    }
    return best;
  }
  // One summary for the button, tile and compact sizes. `snapshot` is the
  // administrator's integration state; without it the entities are used.
  function fpSummary(hass, config = {}, snapshot = null) {
    const pl = String(hass?.language || hass?.locale?.language || '').startsWith('pl');
    const title = typeof config?.title === 'number' ? String(config.title) : typeof config?.title === 'string' ? config.title.trim() : '';
    const name = title || (pl ? 'Prywatność kamer' : 'Camera privacy');
    const data = snapshot || fpEntitySnapshot(hass, config);
    const format = createFormatUi.forHass(hass);
    const actions = Array.isArray(data.actions) ? data.actions : [];
    if (!data.available) return {icon:'mdi:shield-off-outline', name, value:pl ? 'Niedostępna' : 'Unavailable', secondary:hass?.user?.is_admin === true ? (pl ? 'Integracja nie działa' : 'Integration not running') : (pl ? 'Zapytaj administratora' : 'Ask an administrator'), state:'error', actions:[]};
    const until = value => {
      const time = Date.parse(value), text = format.clock(value);
      if (!text) return '';
      const day = time - Date.now() > 20 * 3600000 ? `${format.date(value, true)} ` : '';
      return `${pl ? 'Do' : 'Until'} ${day}${text}`;
    };
    if (data.hardStop?.active || data.hardStop?.problem) {
      return {icon:'mdi:shield-lock', name, value:data.hardStop.problem ? (pl ? 'Błąd Frigate' : 'Frigate error') : (pl ? 'Frigate stoi' : 'Frigate stopped'),
        secondary:data.hardStop.endsAt ? until(data.hardStop.endsAt) : '', state:data.hardStop.problem ? 'error' : 'ok', actions:[]};
    }
    if (data.recovering) return {icon:'mdi:shield-sync-outline', name, value:pl ? 'Odzyskiwanie' : 'Recovering', secondary:'', state:'warn', actions:[]};
    const cameras = data.cameras || [], records = data.records || {};
    const phaseOf = id => records[id]?.phase || null;
    const total = cameras.length;
    // Paused only in part: the camera may still record, so it never counts as paused.
    const limited = cameras.filter(camera => phaseOf(camera.id) === 'paused' && records[camera.id].limited).length;
    const paused = cameras.filter(camera => phaseOf(camera.id) === 'paused').length - limited;
    const moving = cameras.filter(camera => ['pausing','resuming'].includes(phaseOf(camera.id))).length;
    const failing = cameras.filter(camera => ['partial','error'].includes(phaseOf(camera.id)) || records[camera.id]?.resume_blocked).length;
    const anyPrivate = cameras.some(camera => phaseOf(camera.id));
    let value;
    // Short enough to read in full on the smallest tile (about 14 characters).
    if (failing) value = pl ? `${format.number(failing)} z problemem` : format.count(failing, {one:'problem', other:'problems'});
    else if (!total) value = pl ? 'Brak kamer' : 'No cameras';
    else if (moving) value = pl ? 'Trwa zmiana' : 'Applying';
    else if (limited) value = pl ? 'Tylko część' : 'Only partly';
    else if (!paused) value = pl ? 'Nagrywają' : 'All recording';
    else if (paused === total) value = pl ? 'Wstrzymane' : 'All paused';
    else value = pl ? `Pauza: ${format.number(paused)} z ${format.number(total)}` : `${format.number(paused)} of ${format.number(total)} paused`;
    const ends = cameras.map(camera => fpIsoTime(records[camera.id]?.ends_at)).filter(Boolean).filter(value => Date.parse(value) > Date.now()).sort((a, b) => Date.parse(a) - Date.parse(b));
    let secondary = '';
    if (limited && !failing && !moving && !snapshot) secondary = pl ? 'Kamera może nadal nagrywać' : 'A camera may still record';
    else if (ends.length) secondary = until(ends[0]);
    else if (anyPrivate) secondary = pl ? 'Bez terminu' : 'No end time';
    else {
      const next = fpNextSchedule(data.schedules, format.timeZone);
      if (next) {
        const clock = `${String(Math.floor(next.start / 60)).padStart(2, '0')}:${String(next.start % 60).padStart(2, '0')}`;
        const days = pl ? ['pn','wt','śr','cz','pt','so','nd'] : ['Mon','Tue','Wed','Thu','Fri','Sat','Sun'];
        secondary = `${pl ? 'Harmonogram' : 'Schedule'} ${next.offset ? days[next.day - 1] + ' ' : ''}${clock}`;
      }
    }
    return {icon:anyPrivate ? 'mdi:shield-lock' : 'mdi:shield-lock-outline', name, value, secondary,
      state:failing ? 'error' : moving || limited ? 'warn' : paused ? 'ok' : 'idle', actions};
  }
  // Consumer styles for the small sizes: state tint like the owner's dashboard
  // buttons, the resume confirmation and the result toast.
  const FP_SMALL_CSS = `:host{display:block;block-size:100%;font-family:var(--ha-font-family-body,var(--paper-font-body1_-_font-family,inherit))}
[data-fp-small]{block-size:100%}
.hat-l[data-variant=button] .hat-l-name{font-weight:600}
@container (min-width:141px){.hat-l[data-variant=button] .hat-l-name,.hat-l[data-variant=tile] .hat-l-name{display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:2;white-space:normal;overflow-wrap:anywhere;line-height:16px}}
@container (max-width:480px){.hat-l:is([data-variant=compact],[data-variant=tile]) .hat-l-actions button[data-fp-short] .hat-l-action-label{display:none}.hat-l:is([data-variant=compact],[data-variant=tile]) .hat-l-actions button[data-fp-short]::after{content:attr(data-fp-short)}}
@container (max-width:760px){.hat-l[data-variant=compact] .hat-l-actions:has(button:nth-child(3)) button[data-fp-short] .hat-l-action-label{display:none}.hat-l[data-variant=compact] .hat-l-actions:has(button:nth-child(3)) button[data-fp-short]::after{content:attr(data-fp-short)}}
@container (max-width:300px){.hat-l[data-variant=compact] .hat-l-actions:has(button:nth-child(3)) button{gap:3px;padding:0 2px;font-size:12px}}
@container (max-width:479px){.hat-l[data-variant=button] .hat-l-actions button[data-fp-extra]{display:none}.hat-l[data-variant=button] .hat-l-text:not(:only-child){padding-inline-end:0}}
@container (min-width:240px){.hat-l[data-variant=button] .hat-l-line{display:flex;flex-wrap:wrap;block-size:16px;line-height:16px}.hat-l[data-variant=button] .hat-l-line>*{max-inline-size:100%;overflow:hidden;text-overflow:ellipsis}.hat-l[data-variant=button] .hat-l-line .hat-l-secondary::before{white-space:pre}}
@container (min-width:300px){.hat-l[data-variant=button] .hat-l-actions button[data-fp-short]{inline-size:auto;block-size:30px;min-inline-size:44px;padding:0 10px;gap:4px;border-radius:var(--ha-tools-action-radius,999px);font-size:12px;font-weight:600;--mdc-icon-size:16px}.hat-l[data-variant=button] .hat-l-actions button[data-fp-short]::after{content:attr(data-fp-short)}}
.hat-l[data-state=warn]:not([style*="--hat-l-accent"]),.hat-l[data-state=error]:not([style*="--hat-l-accent"]){background:color-mix(in srgb,var(--hat-l-state) 22%,var(--hat-l-bg))}
dialog[data-resume-confirm]{box-sizing:border-box;inline-size:min(calc(100vw - 32px),420px);padding:20px;border:1px solid var(--divider-color,#e0e0e0);border-radius:var(--ha-dialog-border-radius,16px);background:var(--ha-dialog-surface-background,var(--card-background-color,#fff));color:var(--primary-text-color,#212121);font:inherit}
dialog[data-resume-confirm]::backdrop{background:var(--ha-dialog-scrim-color,rgba(0,0,0,.32))}
dialog[data-resume-confirm] h3{margin:0 0 8px;font-size:18px;line-height:1.3}
dialog[data-resume-confirm] p,dialog[data-resume-confirm] ul{margin:0 0 8px;color:var(--secondary-text-color,#727272);font-size:14px;line-height:1.5;overflow-wrap:anywhere}
dialog[data-resume-confirm] .form-actions{display:flex;flex-wrap:wrap;justify-content:flex-end;gap:8px;margin-top:12px}
dialog[data-resume-confirm] .btn{min-block-size:44px;min-inline-size:44px;padding:10px 16px;border:1px solid var(--divider-color,#e0e0e0);border-radius:12px;background:var(--card-background-color,#fff);color:var(--primary-text-color,#212121);font:inherit;font-weight:700;cursor:pointer}
dialog[data-resume-confirm] .btn-danger{border-color:transparent;background:var(--error-color,#db4437);color:var(--text-primary-color,#fff)}
dialog[data-resume-confirm] .btn:focus-visible{outline:2px solid var(--primary-color,#03a9f4);outline-offset:2px}
.toast{position:fixed;inset-inline-start:50%;inset-block-end:24px;z-index:10;max-inline-size:min(calc(100vw - 32px),520px);box-sizing:border-box;transform:translate(-50%,90px);opacity:0;pointer-events:none;padding:12px 16px;border-radius:12px;background:#101828;color:#fff;font-size:14px;line-height:1.45;overflow-wrap:anywhere;transition:.22s}
.toast.show{transform:translate(-50%,0);opacity:1}.toast.error{background:var(--error-color,#db4437)}
@media (prefers-reduced-motion:reduce){.toast{transition:none}}`;


  // ===== Tab rows (6.9.1) =====
  // When the six tabs do not fit on one line (a phone, a narrow Sections column
  // or the full-card window on a phone) they wrap into even rows instead of
  // being cut off at the edge: six as 3 + 3, five as 3 + 2, four as 2 + 2. A
  // label wider than its cell wraps inside it. Below 280 px the tab picker
  // takes over; from 840 px the tabs stay on one line (six Polish labels need
  // about 780 px). The collapsed help
  // banner is one 44 px row with its summary centred in it.
  const FP_TAB_ROWS_CSS = `
/* 6.9.1 tab rows */
@container (280px <= width < 840px){
.card .tabs:not([hidden]){display:grid;grid-template-columns:repeat(3,minmax(0,1fr));align-items:stretch;overflow-x:visible}
.card .tabs:has(> .tab-btn:nth-child(4):last-child),.card .tabs:has(> .tab-btn:nth-child(2):last-child){grid-template-columns:repeat(2,minmax(0,1fr))}
.card .tabs:has(> .tab-btn:only-child){grid-template-columns:minmax(0,1fr)}
.card .tabs > .tab-btn{min-width:0;padding-inline:2px;text-align:center;white-space:normal;overflow-wrap:break-word;line-height:1.25;font-size:13px}
}
.card .intro-banner:not([open]){padding-block:0}
.card .intro-banner > summary{box-sizing:border-box;min-height:44px;padding-block:11px;line-height:22px}
/* end 6.9.1 tab rows */`;

// HA_PANEL_TOOLBAR_START
// HA Tools panel toolbar 1.0.0: self-contained, no dependencies; copy as is.
// A sidebar panel registered with panel_custom (embed_iframe: false) receives
// hass, narrow and panel from Home Assistant but no header of its own. On a
// phone (narrow) or with the sidebar hidden, Home Assistant's own panels show
// a toolbar with ha-menu-button and the title; this adds the same toolbar and
// leaves the wide layout untouched. Usage in the panel element:
//   this._toolbar = createPanelToolbar();
//   set panel(v) / set narrow(v) / set hass(v): store the value, then sync;
//   after every render that replaces the shadow root's content: sync again.
//   sync: this._toolbar.sync(this.shadowRoot, { hass, narrow, panel, title })
// Cards (no panel property) never get a toolbar.
const createPanelToolbar = () => {
  const CSS = '.hat-panel-toolbar{display:flex;align-items:center;box-sizing:border-box;' +
    'height:calc(var(--header-height,56px) + var(--safe-area-inset-top,0px));padding:var(--safe-area-inset-top,0px) 12px 0;' +
    'position:sticky;top:0;z-index:4;font-size:20px;font-weight:400;' +
    'background:var(--app-header-background-color,var(--primary-color));color:var(--app-header-text-color,var(--text-primary-color,#fff));' +
    'border-bottom:var(--app-header-border-bottom,none)}' +
    '.hat-panel-toolbar .hat-panel-title{margin-inline-start:24px;flex:1;min-width:0;line-height:20px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}';
  let bar = null, menu = null, heading = null;
  return {
    sync(root, { hass, narrow, panel, title } = {}) {
      const wanted = !!root && !!panel && !!hass && (narrow === true || hass.dockedSidebar === 'always_hidden');
      if (!wanted) { if (bar?.parentNode) bar.remove(); return false; }
      if (!bar) {
        const doc = root.ownerDocument || document;
        bar = doc.createElement('div');
        bar.className = 'hat-panel-toolbar';
        const style = doc.createElement('style');
        style.textContent = CSS;
        menu = doc.createElement('ha-menu-button');
        heading = doc.createElement('div');
        heading.className = 'hat-panel-title';
        bar.append(style, menu, heading);
      }
      menu.hass = hass;
      menu.narrow = narrow === true;
      const text = String(title || panel.title || '');
      if (heading.textContent !== text) heading.textContent = text;
      if (root.firstChild !== bar) root.prepend(bar);
      return true;
    },
  };
};
// HA_PANEL_TOOLBAR_END

  class HaFrigatePrivacy extends HTMLElement {
    constructor() {
      super(); this.attachShadow({ mode: 'open' }); this._config = {}; this._hass = null; this._helpOpen = null;
      this._lang = (navigator.language || '').startsWith('pl') ? 'pl' : 'en'; this._activeTab = 'control';
      this._integrationChecked = false; this._integrationAvailable = false; this._recoveryReady = true; this._permissionDenied = false; this._declaredAdmin = false; this._calls = new Set(); this._stateAsked = 0; this._stateShown = 0; this._mutationOutcome = null; this._error = '';
      this._requestEpoch = 0; this._connectPromise = null; this._lastStatePollAt = 0; this._connection = null; this._userId = null; this._instanceId = null; this._declaredActive = true; this._cameras = []; this._schedules = []; this._paused = {}; this._lastOperations = {}; this._selectedCameras = new Set();
      this._customMinutes = Number(haToolsPersistence.loadSync('ha-frigate-privacy-pause-minutes')) || 30;
      const storedScope = haToolsPersistence.loadSync('ha-frigate-privacy-pause-stream-type'); this._pauseStreamType = ['all','main','sub','recordings','snapshots','detect','motion','audio_detection','review_alerts','review_detections','camera'].includes(storedScope) ? storedScope : 'all';
      this._periodEpoch = 0; this._periods = []; this._periodInfo = null; this._periodState = 'idle';
      this._periodDays = 30; this._periodPage = 0; this._periodView = 'timeline'; this._periodSelected = null;
      this._periodWire = null; this._periodDeadline = null; this._periodContextKey = null; this._periodProducerKey = null;
      this._periodCallWS = null; this._periodContextConnection = null; this._periodBoundConnection = null;
      this._periodConnectionOffline = false; this._historyBrowserOnline = navigator.onLine !== false;
      this._periodDisconnected = () => { this._periodConnectionOffline = true; this._clearPrivateState(); this._invalidatePeriods('offline'); this._updateUI(); };
      this._periodReady = () => { this._periodConnectionOffline = false; this._invalidatePeriods('discarded'); if (this._permissionDenied) this._loadHousehold(true); this._updateUI(); };
      this._periodOffline = () => { this._historyBrowserOnline = false; this._clearPrivateState(); this._invalidatePeriods('offline'); this._updateUI(); };
      this._periodOnline = () => { this._historyBrowserOnline = true; this._invalidatePeriods('discarded'); this._updateUI(); };
      this._editingScheduleIdx = null; this._scheduleForm = this._emptySchedule(); this._lastHtml = ''; this._toastTimer = null;
      this._alsoPausePreview = false; this._previewCamera = null; this._previewNode = null; this._previewLoad = null; this._previewEpoch = 0; this._previewFailed = false;
      this._cameraActions = Object.create(null); this._previewPending = new Set(); this._previewRecords = {};
      this._notifications=null;this._notificationWire=null;this._notificationResult=null;this._notificationEpoch=0;this._notificationTimer=null;
      this._hardStop=null;this._hardStopRequest=null;this._hardStopWire=null;
      this._privacyEventConnection=null; this._privacyUnsubscribe=null; this._privacyEventGeneration=0; this._privacyEventSeq=0;
      this._household=null; this._householdCalls=[]; this._householdEpoch=0; this._tapped=new Map();
    }

    connectedCallback() {
      this._bindPeriodConnection(); this._bindPrivacyEvents();
      window.addEventListener('offline', this._periodOffline);
      window.addEventListener('online', this._periodOnline);
      // Lovelace can reconnect a saved card without assigning hass again: restore the
      // non-admin gate here, since disconnectedCallback reset _integrationChecked.
      if (this._hass && (this._permissionDenied || this._hass.user?.is_admin !== true || this._hass.user?.is_active === false)) { this._permissionDenied = true; this._integrationChecked = true; this._integrationAvailable = false; }
      this._invalidatePeriods('idle'); if (this._permissionDenied) this._loadHousehold(); this._updateUI();
      // Lovelace can reconnect a saved card without assigning hass again.
      if (this._hass?.user?.is_admin === true && this._hass.user.is_active !== false && this._historyBrowserOnline && !this._periodConnectionOffline && !this._permissionDenied && !this._integrationChecked && !this._connectPromise && !this._busy) this._connectIntegration();
      if (!this._countdownTimer) this._countdownTimer = setInterval(() => this._tickCountdowns(), 1000);
      if (this._statePollTimer) return;
      this._statePollTimer = setInterval(() => {
        if (this.isConnected && this._permissionDenied) this._loadHousehold();
        if (this.isConnected && this._hass?.user?.is_admin === true && this._hass.user.is_active !== false && this._historyBrowserOnline && !this._periodConnectionOffline && !this._permissionDenied && !this._connectPromise && !this._busy && Date.now() - this._lastStatePollAt >= 15000) this._connectIntegration();
      }, 15000);
    }

    static getConfigElement() { return document.createElement('ha-frigate-privacy-editor'); }
    static getStubConfig() { return { type: 'custom:ha-frigate-privacy', title: 'Frigate Privacy' }; }
    getCardSize() { return LAYOUT.cardSize(this._layout || {variant:null, compact:this._config.compact === true}, FP_LAYOUT); }
    getGridOptions() { return LAYOUT.cardGridOptions(this._layout || {variant:null, compact:this._config.compact === true}, FP_LAYOUT); }
    _isSmall() { return FP_SMALL_VARIANTS.includes(this._layout?.variant); }
    // Card layout show_title: false (set by the full-card window, whose header
    // carries the title) and the sidebar panel's toolbar (narrow screen) each
    // leave out the card's own title block; the status pill stays.
    _fpShowTitle() { return LAYOUT.showTitle(this._raw) && this._panelToolbarShown !== true; }
    // Sidebar panel only (Home Assistant sets panel and narrow on the panel
    // element; cards get neither): on a phone or with the sidebar hidden the
    // panel gets Home Assistant's toolbar with the menu button and the title.
    _syncPanelToolbar() {
      if (!this._panel && !this._panelToolbar) return;
      if (!this.shadowRoot) return;
      if (!this._panelToolbar) this._panelToolbar = createPanelToolbar();
      const shown = this._isSmall() ? this._panelToolbar.sync(this.shadowRoot, {})
        : this._panelToolbar.sync(this.shadowRoot, {hass:this._hass, narrow:this._narrow, panel:this._panel, title:this._fpPanelTitle()});
      if (this._panelToolbarShown === shown) return;
      this._panelToolbarShown = shown;
      // Home Assistant sets hass, narrow and panel before it connects the
      // element, so the heading is rebuilt whether or not it is connected yet.
      if (!this._isSmall() && this._hass && this._lastHtml) { this._lastHtml = ''; this._updateUI(); }
    }
    // Frigate Privacy has the same name in every language: a sidebar title the
    // user set is kept, otherwise the tool's name.
    _fpPanelTitle() { return String(this._panel?.title || '').trim() || 'Frigate Privacy'; }
    set panel(panel) { this._panel = panel || null; this._syncPanelToolbar(); }
    get panel() { return this._panel || null; }
    set narrow(narrow) { this._narrow = narrow === true; this._syncPanelToolbar(); }
    get narrow() { return this._narrow === true; }
    // Integration state for the small sizes; null until the admin-only state is loaded.
    _smallSnapshot() {
      if (this._permissionDenied || !this._integrationChecked || !this._integrationAvailable || !this._periodAuthority()) return null;
      const cameras = this._visibleCameras().map(camera => ({id:camera.camera_id, name:camera.name}));
      const records = Object.fromEntries(Object.entries(this._visibleRecords(this._paused)).map(([id, record]) => [id, {phase:FP_RECORD_PHASES.includes(record?.phase) ? record.phase : 'paused', ends_at:fpIsoTime(record?.ends_at), resume_blocked:record?.resume_blocked === true, limited:record?.phase === 'paused' && !fpFullScope(record)}]));
      for (const {id} of cameras) {
        const command = this._cameraCall(id)?.command;
        if (command === 'pause_camera' || command === 'resume_camera') records[id] = {ends_at:null, limited:false, ...records[id], phase:command === 'pause_camera' ? 'pausing' : 'resuming', resume_blocked:false};
      }
      return {available:true, recovering:!this._recoveryReady, cameras, records, schedules:this._schedules,
        hardStop:this._hardStop ? {active:this._hardStop.active, problem:this._hardStop.problem, endsAt:this._hardStop.endsAt} : null,
        actions:this._smallActions()};
    }
    _extendTargets() { return this._visibleCameras().filter(camera => { const record = this._ownCameraRecord(this._paused, camera.camera_id); return record?.active !== false && record?.phase === 'paused' && this._canExtend(record); }).map(camera => camera.camera_id); }
    // After an end that failed no time is running any more: what is left is to turn privacy off.
    _canExtend(record) { return !!record && !record.resume_blocked && Number.isFinite(Date.parse(record.ends_at)); }
    // Same requests, confirmation and readback as the full card's buttons.
    _smallActions() {
      const pl = this._lang === 'pl', blocked = (ids, pausing) => !!(this._blocked(ids, pausing) || !this._recoveryReady || this._hardStopBlocks());
      const actions = [];
      if (this._quickAllTargets().length) actions.push({id:'pause_all_15', label:pl ? 'Wstrzymaj wszystkie 15 min' : 'Pause all 15 min', icon:'mdi:timer-lock-outline', disabled:blocked(this._quickAllTargets(), true)}, {id:'pause_all_30', label:pl ? 'Wstrzymaj wszystkie 30 min' : 'Pause all 30 min', icon:'mdi:timer-lock-outline', disabled:blocked(this._quickAllTargets(), true)});
      if (this._quickAllPaused().length) actions.push({id:'resume_all', label:pl ? 'Wznów wszystkie' : 'Resume all', icon:'mdi:play-circle-outline', disabled:blocked(this._quickAllPaused())});
      if (this._extendTargets().length) actions.push({id:'extend_15', label:pl ? 'Przedłuż +15 min' : 'Extend +15 min', icon:'mdi:timer-plus-outline', disabled:blocked(this._extendTargets())});
      return actions;
    }
    _runSmallAction(id) {
      if (id === 'pause_all_15') return this._quickPauseAll(15);
      if (id === 'pause_all_30') return this._quickPauseAll(30);
      if (id === 'resume_all') return this._resume(this._quickAllPaused());
      if (id === 'extend_15') {
        const cameras = this._extendTargets();
        if (!cameras.length) return false;
        return this._runMutation('extend_privacy', {cameras, duration_minutes:15, operation_id:this._newOperationId('extend-all')});
      }
      return false;
    }
    _smallGesture(which) {
      const descriptor = LAYOUT.tapAction(this._layout, which);
      if (descriptor.kind === 'open-full') {
        const title = fpSummary(this._hass, this._config, {available:true, cameras:[]}).name;
        this._fullDialog = LAYOUT.openFullCardDialog(this, FP_TAG, LAYOUT.fullConfigFor(this._raw), {hass:this._hass, title, language:this._hass?.language});
        return true;
      }
      return LAYOUT.fireTapAction(this, descriptor, null);
    }
    _renderSmall() {
      const root = this.shadowRoot;
      if (this._renderedMode !== 'small' || !root.querySelector('[data-fp-small]')) {
        this._unbindSmall?.(); this._unbindSmall = null;
        root.innerHTML = `<style>${LAYOUT.layoutCss}${FP_SMALL_CSS}</style><div data-fp-small></div><div class="toast" role="status" aria-live="polite"></div>`;
        this._renderedMode = 'small'; this._lastSmallHtml = null; this._lastHtml = '';
      }
      const host = root.querySelector('[data-fp-small]');
      const summary = fpSummary(this._hass, this._config, this._smallSnapshot());
      const html = fpNameTitles(fpShortLabels(LAYOUT.renderSummary(this._layout, summary, _esc), this._lang === 'pl')) + this._resumeDialog();
      if (html === this._lastSmallHtml) { this._showResumeDialog(); return; }
      const active = root.activeElement, focusAction = active?.dataset?.hatAction, focusOpen = active?.hasAttribute?.('data-hat-open');
      this._unbindSmall?.();
      this._lastSmallHtml = html; host.innerHTML = html;
      const open = host.querySelector('[data-hat-open]');
      const gesture = which => LAYOUT.tapAction(this._layout, which).kind !== 'none' ? () => this._smallGesture(which) : undefined;
      this._unbindSmall = open ? LAYOUT.bindCardActions(open, {tap:() => this._smallGesture('tap'), hold:gesture('hold'), doubleTap:gesture('double_tap')}) : null;
      host.querySelectorAll('[data-hat-action]').forEach(button => button.addEventListener('click', event => { event.stopPropagation(); this._runSmallAction(button.dataset.hatAction); }));
      host.querySelector('[data-resume-cancel]')?.addEventListener('click', () => { this._cancelResume(); if (!root.activeElement) root.querySelector('[data-hat-action="resume_all"]:not([disabled])')?.focus({preventScroll:true}); });
      host.querySelector('[data-resume-accept]')?.addEventListener('click', () => this._acceptResume());
      host.querySelector('[data-resume-confirm]')?.addEventListener('cancel', event => { event.preventDefault(); host.querySelector('[data-resume-cancel]')?.click(); });
      this._showResumeDialog();
      const refocus = focusAction ? host.querySelector(`[data-hat-action="${CSS.escape ? CSS.escape(focusAction) : focusAction}"]:not([disabled])`) : focusOpen ? open : null;
      if (refocus && !host.querySelector('dialog[open]')) refocus.focus({preventScroll:true});
      else if ((focusAction || focusOpen) && !root.activeElement && !host.querySelector('dialog[open]')) open?.focus({preventScroll:true});
    }
    _repairMojibake(str) { if (!str) return str; try { return decodeURIComponent(escape(str)); } catch (_) { return str; } }

    get _t() {
      const strings = {
        pl: { subtitle:'Prywatność kamer we Frigate',online:'Integracja gotowa',connecting:'Łączenie',recovering:'Czekam na Frigate',recoveringHint:'Kamery Frigate nie są jeszcze dostępne. Zapisany stan prywatności jest zachowany, a przyciski zadziałają, gdy Frigate odpowie.',adminRequired:'Wymagane uprawnienia administratora',adminHint:'Stan kamer i harmonogramy mogą ujawniać rytm domu. Ta karta jest dostępna wyłącznie dla administratorów Home Assistant.',unavailable:'Integracja Frigate Privacy jest niedostępna',unavailableHint:'Dodaj Frigate Privacy w Ustawienia → Urządzenia oraz usługi albo sprawdź tam, co nie działa. Jeśli nie ma go na liście do dodania:',unavailableSteps:['Odinstaluj stary wpis tej karty w Marketplace lub HACS i usuń to repozytorium z listy.','Dodaj to samo repozytorium jako integrację i zainstaluj ją.','Uruchom ponownie Home Assistant.','Dodaj Frigate Privacy w Ustawienia → Urządzenia oraz usługi.'],retry:'Spróbuj ponownie',retryResume:'Ponów bezpieczne wznowienie',introTitle:'Bezpieczny tryb prywatności',intro1:'Wybierz kamery, zakres i czas.',intro2:'Program zapamięta, co było włączone, i potem to przywróci.',intro3:'Gdy coś się nie uda, karta to pokaże.',control:'Sterowanie',schedule:'Harmonogram',state:'Stan',info:'Informacje',cameras:'Kamery',all:'Wszystkie kamery',scope:'Zakres',allScope:'Przetwarzanie we Frigate',main:'Nagrywanie',sub:'Detekcja',duration:'Czas w minutach',pause:'Włącz prywatność',resume:'Wznów',noCameras:'Nie znaleziono kamer Frigate.',schedules:'Okna prywatności',noSchedules:'Brak harmonogramów.',add:'Dodaj harmonogram',edit:'Edytuj',save:'Zapisz',cancel:'Anuluj',remove:'Usuń',label:'Etykieta',start:'Początek',end:'Koniec',enabled:'Aktywny',days:['Pn','Wt','Śr','Cz','Pt','So','Nd'],currentState:'Obecny stan prywatności',noActive:'Prywatność nie jest teraz włączona.',lastVerified:'Ostatnio zakończona prywatność',noHistory:'Żadna prywatność jeszcze się nie zakończyła.',source:'Źródło',deadline:'Planowany koniec',reason:'Powód',operation:'Numer operacji',observed:'Sprawdzono',attempts:'Próby wznowienia',evidence:'Dowody',architecture:'Jak działa to narzędzie',architectureText:'Karta tylko pokazuje stan i przekazuje polecenia. Kamerami, harmonogramem i przywracaniem po restarcie zajmuje się integracja, więc prywatność działa także po zamknięciu przeglądarki.',support:'Podoba Ci się Frigate Privacy?',supportText:'Możesz wesprzeć dalszy rozwój i testy.',saved:'Zapisano',failed:'Operacja nie powiodła się',close:'Zamknij',snapshots:'Zdjęcia',detection:'Detekcja',soundHint:'Stan detekcji dźwięku nie mówi, czy mikrofon działa ani czy ktoś słucha.',actions:'Przyciski i automatyzacje',actionHint:'Wybierz kamery, zakres i czas w Sterowaniu, a następnie użyj gotowej akcji w Home Assistant.',trustHint:'Jeśli prywatność ma włączać automatyzacja lub fizyczny przycisk: najpierw utwórz automatyzację w HA z poniższą akcją i własnym wyzwalaczem. Następnie otwórz Ustawienia → Urządzenia i usługi → Frigate Privacy → Konfiguruj. W polu Zaufane automatyzacje i skrypty wybierz tylko tę automatyzację i zapisz. Bez tego automatyzacja nie może sterować prywatnością.',example:'Przykład przypisania',copy:'Kopiuj',copied:'Skopiowano',notificationSettings:'Powiadomienia i zaufane akcje',buttonPause:'Przycisk pauzy',buttonResume:'Przycisk wznowienia',scriptPause:'Skrypt pauzy',scriptResume:'Skrypt wznowienia',automationPause:'Akcja automatyzacji / fizycznego przycisku',sceneHelper:'Scena z pomocnikiem',sceneHint:'Sceny HA zapisują stany. Dodaj pomocnik Przełącznik, ustaw go w scenie, a poniższą automatyzację dodaj do zaufanych akcji. Wybierz własny wyzwalacz fizycznego przycisku w edytorze HA.',video:'Obraz',recording:'Nagrywanie',soundDetection:'Detekcja dźwięku',preview:'Podgląd w HA',statusOn:'Wł.',statusOff:'Wył.',statusIdle:'Gotowa',statusUnavailable:'Niedostępna',statusUnknown:'Nieznany' },
        en: { subtitle:'Camera privacy for Frigate',online:'Integration ready',connecting:'Connecting',recovering:'Waiting for Frigate',recoveringHint:'The Frigate cameras are not available yet. The saved privacy state is kept, and the buttons work again once Frigate responds.',adminRequired:'Administrator permission required',adminHint:'The camera list and schedules can reveal household routines. This card is available only to Home Assistant administrators.',unavailable:'Frigate Privacy integration is unavailable',unavailableHint:'Add Frigate Privacy in Settings → Devices & services, or check there what is wrong. If you cannot find it to add:',unavailableSteps:['Uninstall the old entry of this card in the Marketplace or HACS and remove this repository from the list.','Add the same repository as an integration and install it.','Restart Home Assistant.','Add Frigate Privacy in Settings → Devices & services.'],retry:'Retry',retryResume:'Retry safe resume',introTitle:'Safe privacy control',intro1:'Choose cameras, scope, and duration.',intro2:'It remembers what was on and restores it afterwards.',intro3:'If something does not work, the card shows it.',control:'Control',schedule:'Schedule',state:'State',info:'Information',cameras:'Cameras',all:'All cameras',scope:'Scope',allScope:'Frigate processing',main:'Recording',sub:'Detection',duration:'Duration in minutes',pause:'Enable privacy',resume:'Resume',noCameras:'No Frigate cameras were found.',schedules:'Privacy windows',noSchedules:'No schedules.',add:'Add schedule',edit:'Edit',save:'Save',cancel:'Cancel',remove:'Delete',label:'Label',start:'Start',end:'End',enabled:'Enabled',days:['Mon','Tue','Wed','Thu','Fri','Sat','Sun'],currentState:'Current privacy state',noActive:'Privacy is not on right now.',lastVerified:'Privacy that ended last',noHistory:'No privacy has ended yet.',source:'Source',deadline:'Planned end',reason:'Reason',operation:'Operation ID',observed:'Checked',attempts:'Resume attempts',evidence:'Evidence',architecture:'How this tool works',architectureText:'The card only shows the state and passes on your commands. The integration handles the cameras, the schedule and recovery after a restart, so privacy keeps working after you close the browser.',support:'Enjoying Frigate Privacy?',supportText:'You can support continued development and testing.',saved:'Saved',failed:'The operation failed',close:'Close',snapshots:'Snapshots',detection:'Detection',soundHint:'The sound detection state does not tell whether the microphone is on or someone is listening.',actions:'Buttons and automations',actionHint:'Choose cameras, scope and duration under Control, then use the generated action in Home Assistant.',trustHint:'To enable privacy from an automation or physical button, first create an HA automation using the action below and your own trigger. Then open Settings → Devices & services → Frigate Privacy → Configure. Under Trusted automations and scripts, select only that automation and save. Until then, the automation cannot control privacy.',example:'Binding example',copy:'Copy',copied:'Copied',notificationSettings:'Notifications and trusted actions',buttonPause:'Pause button',buttonResume:'Resume button',scriptPause:'Pause script',scriptResume:'Resume script',automationPause:'Automation / physical-button action',sceneHelper:'Scene with a helper',sceneHint:'HA scenes store states. Add a Toggle helper, select its state in a scene, and trust the automation below. Choose your physical-button trigger in the HA editor.',video:'Video',recording:'Recording',soundDetection:'Sound detection',preview:'Preview in HA',statusOn:'On',statusOff:'Off',statusIdle:'Idle',statusUnavailable:'Unavailable',statusUnknown:'Unknown' },
      }; return strings[this._lang] || strings.en;
    }

    _tabChoices() { const t=this._t;return [['control',t.control],['schedule',t.schedule],['state',t.state],['history',this._periodStrings().title],['actions',t.actions],['info',t.info]]; }
    _visibleTabs() { return this._tabChoices().filter(([id])=>!this._config.tabs||this._config.tabs.includes(id)); }
    _visibleCameras() { return this._cameras.filter(camera=>!this._config.cameras?.length||this._config.cameras.includes(camera.camera_id)||this._config.cameras.includes(camera.entity_id)); }
    _isVisibleCameraId(id) { const filter=this._config.cameras;return !filter?.length||filter.includes(id)||this._cameras.some(camera=>camera.camera_id===id&&filter.includes(camera.entity_id)); }
    _visibleRecords(records) { return Object.fromEntries(Object.entries(records||{}).filter(([id])=>this._isVisibleCameraId(id))); }
    setConfig(config) {
      const known=['control','schedule','state','history','actions','info'];
      if(config.tabs!==undefined&&(!Array.isArray(config.tabs)||!config.tabs.length||new Set(config.tabs).size!==config.tabs.length||config.tabs.some(tab=>!known.includes(tab))))throw new Error('tabs: choose at least one valid, unique tab');
      if(config.default_tab!==undefined&&(!known.includes(config.default_tab)||config.tabs&&!config.tabs.includes(config.default_tab)))throw new Error('default_tab must be a visible tab');
      if(config.cameras!==undefined&&(!Array.isArray(config.cameras)||config.cameras.some(id=>typeof id!=='string'||!id.trim())))throw new Error('cameras must contain camera IDs');
      const layout=LAYOUT.normalizeCardLayoutConfig(config,FP_LAYOUT);
      const previous=this._config;this._raw=config;this._layout=layout;this._config={...config};if(layout.variant!==null)delete this._config.compact;
      if(!this._configured||previous.default_tab!==config.default_tab||!this._visibleTabs().some(([id])=>id===this._activeTab))this._activeTab=config.default_tab||this._visibleTabs()[0][0];
      this._configured=true;this._resumeRequest=null;this._invalidatePeriods('discarded');this._periodContextKey=this._periodContext(this._hass);this._updateUI();
    }
    set hass(hass) {
      if (this._fullDialog?.isConnected) this._fullDialog.hass = hass; else this._fullDialog = null;
      const identityChanged = !!this._hass && (this._connection !== (hass?.connection || null) || this._userId !== (hass?.user?.id || null) || this._declaredAdmin !== (hass?.user?.is_admin === true) || this._instanceId !== (hass?.config?.instance_id || null));
      const context = this._periodContext(hass);
      const changed = context !== this._periodContextKey || this._periodCallWS !== hass?.callWS || this._periodContextConnection !== hass?.connection;
      const authorityChanged = !!this._hass && this._declaredActive !== (hass?.user?.is_active !== false);
      this._hass = hass; this._instanceId = hass?.config?.instance_id || null; this._declaredActive = hass?.user?.is_active !== false;
      if (changed) this._invalidatePeriods('discarded');
      this._periodContextKey = context; this._periodCallWS = hass?.callWS; this._periodContextConnection = hass?.connection;
      if (identityChanged || authorityChanged || !hass) this._clearPrivateState();
      if (this._connection !== (hass?.connection || null)) this._periodConnectionOffline = hass?.connection?.connected === false;
      this._bindPeriodConnection(); this._bindPrivacyEvents();
      if (!hass) { this._connection = null; this._userId = null; this._permissionDenied = true; this._updateUI(); return; }
      this._lang = String(hass.language || 'en').startsWith('pl') ? 'pl' : 'en';
      this._connection = hass.connection || null; this._userId = hass.user?.id || null;
      this.classList.toggle('bento-dark', !!hass.themes?.darkMode); this._declaredAdmin = hass.user?.is_admin === true; if (identityChanged || authorityChanged || !this._integrationChecked) this._permissionDenied = !this._declaredAdmin || hass.user?.is_active === false;
      if (this._permissionDenied) { this._integrationChecked = true; this._integrationAvailable = false; this._loadHousehold(this._householdEntitiesChanged(hass)); this._updateUI(); return; }
      if (this._historyBrowserOnline && !this._periodConnectionOffline && !this._connectPromise && !this._busy && (!this._integrationChecked || Date.now() - this._lastStatePollAt >= 15000)) this._connectIntegration();
      if (this._previewCamera && !this._previewSourceReady(this._previewCamera)) this._closePreview();
      this._updateUI();
    }
    disconnectedCallback() {
      if (this._countdownTimer) clearInterval(this._countdownTimer); this._countdownTimer = null;
      this._navigationObserver?.disconnect(); this._navigationObserver = null; this._pendingControlFocus = null;
      window.removeEventListener('offline', this._periodOffline); window.removeEventListener('online', this._periodOnline);
      if (this._periodBoundConnection?.removeEventListener) {
        this._periodBoundConnection.removeEventListener('disconnected', this._periodDisconnected);
        this._periodBoundConnection.removeEventListener('ready', this._periodReady);
      }
      this._periodBoundConnection = null;
      this._unbindPrivacyEvents();
      this._clearPrivateState(); this._invalidatePeriods('discarded'); this._updateUI();
      if (this._statePollTimer) clearInterval(this._statePollTimer); this._statePollTimer = null; this._requestEpoch += 1; this._connectPromise = null; this._lastStatePollAt = 0; this._integrationChecked = false; this._integrationAvailable = false; if (this._toastTimer) clearTimeout(this._toastTimer); }
    _unbindPrivacyEvents() {
      this._privacyEventGeneration++; this._privacyEventConnection=null;
      if (this._privacyUnsubscribe) this._privacyUnsubscribe();
      this._privacyUnsubscribe=null;
    }
    _bindPrivacyEvents() {
      const connection=this._hass?.connection;
      if (!this.isConnected || this._hass?.user?.is_admin !== true || !connection?.subscribeEvents) { this._unbindPrivacyEvents(); return; }
      if (this._privacyEventConnection===connection) return;
      this._unbindPrivacyEvents(); this._privacyEventConnection=connection;
      const generation=this._privacyEventGeneration;
      Promise.resolve().then(() => connection.subscribeEvents(event => {
        if (generation!==this._privacyEventGeneration) return;
        this._privacyEventSeq++;
        // The entity ID uniquely identifies the target even when camera names collide.
        // This is an intent hint, never confirmation; only get_state can clear it.
        const data=event?.data, cam=data?.preview_blocked===true && this._cameras.find(item=>item.entity_id===data.preview_entity_id);
        if (cam) {
          this._previewPending.add(cam.camera_id);
          if (this._previewCamera===cam.entity_id) this._closePreview();
          this._updateUI();
        }
        const refresh=async()=>{
          if (this._connectPromise) await this._connectPromise;
          if (generation!==this._privacyEventGeneration || this._busy) return;
          await this._connectIntegration();
        };
        void refresh();
      }, 'ha_frigate_privacy_state_changed')).then(unsubscribe=>{
        if (generation!==this._privacyEventGeneration) { if(typeof unsubscribe==='function') unsubscribe(); return; }
        if(typeof unsubscribe==='function') this._privacyUnsubscribe=unsubscribe;
      }).catch(()=>{ if(generation===this._privacyEventGeneration) this._privacyEventConnection=null; });
    }
    _clearPrivateState() {
      this._resumeRequest=null;this._helpOpen=null;
      this._notifications=null;this._notificationResult=null;this._notificationEpoch+=1;
      this._hardStop=null;this._hardStopRequest=null;this._hardStopWire=null;
      if(this._notificationTimer)clearTimeout(this._notificationTimer);this._notificationTimer=null;
      this._closePreview();
      this._cameraActions = Object.create(null); this._previewPending.clear(); this._previewRecords = {};
      this._pendingControlFocus = null;
      this._invalidatePeriods('discarded');
      this.shadowRoot.activeElement?.blur(); this._mutationOutcome = null; this._error = ''; this._editingScheduleIdx = null; this._scheduleForm = this._emptySchedule();
      if (this._toastTimer) clearTimeout(this._toastTimer);
      this._requestEpoch += 1; this._connectPromise = null; this._lastStatePollAt = 0; this._integrationChecked = false; this._integrationAvailable = false;
      this._cameras = []; this._schedules = []; this._paused = {}; this._lastOperations = {}; this._users = {}; this._cameraGroups = []; this._householdOption = false; this._household = null; this._householdAt = 0; this._householdWire = null; this._householdSignature = undefined; this._householdStale = false; this._householdCalls = []; this._householdEpoch += 1; this._selectedCameras.clear(); this._periodProducerKey = null;
    }
    _denyAccess() { this._clearPrivateState(); this._permissionDenied = true; this._integrationChecked = true; this._updateUI(); }
    _emptySchedule() { return { enabled:true,days:[1,2,3,4,5],startHour:18,startMin:0,endHour:20,endMin:0,repeat:true,label:'',cameras:[],camera_groups:[] }; }
    _scheduleTargetText(schedule) {
      const pl=this._lang==='pl',cameras=Array.isArray(schedule?.cameras)?schedule.cameras:[],groups=Array.isArray(schedule?.camera_groups)?schedule.camera_groups:[];
      if(!cameras.length&&!groups.length)return pl?'Wszystkie kamery':'All cameras';
      const names=cameras.map(id=>this._cameras.find(cam=>cam.camera_id===id)?.name||id);
      return [...names,...groups.map(name=>(pl?'grupa ':'group ')+name)].join(', ');
    }
    async _callIntegration(command, payload = {}) {
      if (!this._hass || (this._hass.user?.is_admin !== true || this._hass.user?.is_active === false)) throw Object.assign(new Error('admin_required'), { code: 'unauthorized' });
      return this._hass.callWS({ type: `ha_frigate_privacy/${command}`, ...payload });
    }
    async _connectIntegration() {
      const seq = this._privacyEventSeq; const epoch = ++this._requestEpoch; const refresh = this._integrationChecked && this._integrationAvailable; this._lastStatePollAt = Date.now(); if (!refresh) this._integrationChecked = false; this._error = '';
      const asked = ++this._stateAsked;
      this._connectPromise = this._callIntegration('get_state').then((state) => { if (epoch !== this._requestEpoch) return; if (!state || !Array.isArray(state.cameras) || !Array.isArray(state.schedules) || !state.paused || typeof state.paused !== 'object' || Array.isArray(state.paused)) throw new Error('invalid_state'); this._permissionDenied = false; this._integrationAvailable = true; this._integrationChecked = true; this._showState(state, asked, seq===this._privacyEventSeq); })
        .catch((error) => { if (epoch !== this._requestEpoch) return; if (error?.code === 'unauthorized') { this._denyAccess(); return; } this._integrationAvailable = false; this._integrationChecked = true; this._closePreview(); this._invalidatePeriods('discarded'); this._error = error?.code === 'unknown_command' ? '' : this._safeError(error); })
        .finally(() => { if (epoch === this._requestEpoch) { this._connectPromise = null; this._updateUI(); } });
      this._updateUI(); return this._connectPromise;
    }
    // An answer that was asked for earlier than the one shown says nothing new.
    _showState(state, asked, clearPending) { if (asked < this._stateShown) return; this._stateShown = asked; this._applyState(state, clearPending); }
    _applyState(state, clearPending=true) {
      const safe = state && typeof state === 'object' && !Array.isArray(state) ? state : {};
      const n=safe.notifications;
      this._notifications=n&&typeof n==='object'&&!Array.isArray(n)&&typeof n.destination==='string'&&typeof n.available==='boolean'?{destination:n.destination,label:typeof n.label==='string'?n.label:n.destination,available:n.available,events:n.events&&typeof n.events==='object'?n.events:{}}:null;
      this._hardStop=this._parseHardStop(safe.hard_stop);
      this._reapplying=Array.isArray(safe.reapplying)?safe.reapplying.filter(id=>typeof id==='string'):[];
      const producerKey = JSON.stringify([safe.paused || {}, safe.last_operations || {}]);
      if (producerKey !== this._periodProducerKey && (this._periodInfo || this._periodWire)) this._invalidatePeriods('discarded');
      this._periodProducerKey = producerKey;
      this._users = safe.users && typeof safe.users === 'object' && !Array.isArray(safe.users) ? safe.users : {}; this._householdOption = safe.household_can_pause === true; this._literalOption = safe.restream_literal_credentials === true; this._cameraGroups = Array.isArray(safe.camera_groups) ? safe.camera_groups.filter(group => group && typeof group.name === 'string') : []; this._recoveryReady = safe.recovery_ready !== false; this._cameras = Array.isArray(safe.cameras) ? safe.cameras : []; this._schedules = Array.isArray(safe.schedules) ? safe.schedules : []; const records = safe.paused && typeof safe.paused === 'object' && !Array.isArray(safe.paused) ? safe.paused : {}; const terminal = safe.last_operations && typeof safe.last_operations === 'object' && !Array.isArray(safe.last_operations) ? safe.last_operations : {}; this._previewRecords = records; this._paused = Object.fromEntries(Object.entries(records).filter(([,record]) => record && record.active !== false && record.phase !== 'active')); this._lastOperations = Object.fromEntries(Object.entries(terminal).filter(([,record]) => record && record.active === false && record.phase === 'active'));
      if (!this._calls.size && clearPending) this._previewPending.clear();
      if (this._previewCamera && !this._previewAllowed(this._previewCamera)) this._closePreview();
      this._updateUI();
    }
    _safeError(error) {
      const messages = {
        replay_saturated:['Replay protection reached its safe limit. The integration blocked the change before controlling cameras.','Ochrona przed powtórzeniem operacji osiągnęła bezpieczny limit. Integracja zablokowała zmianę przed sterowaniem kamerami.'],
        replay_integrity:['Replay-protection integrity could not be verified. Controls remain safely blocked.','Nie można potwierdzić integralności ochrony operacji. Sterowanie pozostaje bezpiecznie zablokowane.'],
        storage_failed:['The state could not be saved, so this change does not count as done. Try again.','Nie udało się zapisać stanu, więc ta zmiana nie jest uznana za wykonaną. Spróbuj ponownie.'],
        invalid_payload:['Check the action settings and try again.','Sprawdź ustawienia operacji i spróbuj ponownie.'],
        schedule_same_start_end:['Start and end must differ.','Początek i koniec muszą się różnić.'],
        schedule_no_days:['Choose at least one day.','Wybierz co najmniej jeden dzień.'],
        recovery_pending:['State recovery is pending. Wait before trying again.','Odzyskiwanie stanu trwa. Poczekaj przed ponowieniem.'],
        unauthorized:['Administrator permission is required.','Wymagane są uprawnienia administratora.'],
        frigate_hard_stopped:['Frigate was stopped by Frigate Privacy. Start Frigate before changing privacy for a camera; existing pauses are re-applied when Frigate is back.','Frigate został zatrzymany przez Frigate Privacy. Uruchom Frigate, zanim zmienisz prywatność kamery; istniejące pauzy zostaną ponownie zastosowane po powrocie Frigate.'],
        hard_stop_unavailable:['Stopping Frigate is not available or not allowed. Check the Frigate Privacy options.','Zatrzymanie Frigate jest niedostępne lub niedozwolone. Sprawdź opcje Frigate Privacy.'],
        hard_stop_busy:['Frigate is already being stopped or started. Wait for the result.','Frigate jest właśnie zatrzymywany lub uruchamiany. Poczekaj na wynik.'],
        operation_failed:['The operation could not be completed. Check the current state before retrying.','Nie udało się zakończyć operacji. Sprawdź bieżący stan przed ponowieniem.'],
        partial:['Only part of the operation was confirmed. Check the camera state before retrying.','Potwierdzono tylko część operacji. Sprawdź stan kamer przed ponowieniem.'],
        wider_privacy_not_ended:['Turning privacy off failed before, so more than you chose is still paused. Nothing was changed. Turn privacy off again first, then pause the part you want.','Wcześniej nie udało się wyłączyć prywatności, więc nadal wstrzymane jest więcej, niż wybrano. Nic nie zmieniono. Najpierw wyłącz prywatność jeszcze raz, a potem wstrzymaj wybraną część.'],
        unconfirmed:['The change may have been applied, but its result could not be confirmed. Check the current state before retrying.','Zmiana mogła zostać wykonana, ale jej wyniku nie potwierdzono. Sprawdź bieżący stan przed ponowieniem.'],
        not_checked:['The operation is in progress. Its result has not been checked yet.','Operacja trwa. Jej wynik nie został jeszcze sprawdzony.'],
        success:['The operation and current state were confirmed.','Potwierdzono wykonanie operacji i bieżący stan.'],
        success_pause:['The requested Frigate pause for the selected cameras and the integration state were confirmed. Only the functions listed per camera are confirmed stopped. '+FP_LIMIT.en,'Potwierdzono żądaną pauzę we Frigate dla wybranych kamer i stan integracji. Potwierdzone jest zatrzymanie tylko funkcji wymienionych przy kamerze. '+FP_LIMIT.pl],
        success_pause_with_preview:['Live view of the selected cameras in the Frigate Privacy panel is paused. The requested Frigate pause for the selected cameras and the integration state were confirmed. Only the functions listed per camera are confirmed stopped. '+FP_LIMIT.en,'Wstrzymano podgląd wybranych kamer w panelu Frigate Privacy. Potwierdzono żądaną pauzę we Frigate dla wybranych kamer i stan integracji. Potwierdzone jest zatrzymanie tylko funkcji wymienionych przy kamerze. '+FP_LIMIT.pl],
        success_pause_preview:['The live view of the selected cameras in the Frigate Privacy panel is paused. This did not change recording or detection in Frigate, and the picture may still be visible elsewhere.','Wstrzymano podgląd wybranych kamer w panelu Frigate Privacy. Nie zmieniło to nagrywania ani detekcji we Frigate, a obraz może być nadal widoczny w innych miejscach.'],
        success_extend:['The new deadline was saved and confirmed. The applied scope is unchanged.','Nowy termin zapisano i potwierdzono. Zastosowany zakres pozostaje bez zmian.'],
        success_resume:['The requested safe resume for the selected cameras and the integration state were confirmed.','Potwierdzono żądane bezpieczne wznowienie wybranych kamer i stan integracji.'],
        success_schedule_upsert:['The schedule was saved and confirmed in the current integration state.','Harmonogram zapisano i potwierdzono w bieżącym stanie integracji.'],
        success_schedule_delete:['Schedule deletion was confirmed in the current integration state.','Usunięcie harmonogramu potwierdzono w bieżącym stanie integracji.'],
      };
      const row = Object.hasOwn(messages, error?.code) ? messages[error.code] : messages.operation_failed;
      return row[this._lang === 'pl' ? 1 : 0];
    }
    _mutationResult(command, result, expectedIds) {
      const object = value => !!value && typeof value === 'object' && !Array.isArray(value);
      if (!object(result)) return 'unconfirmed';
      if (command === 'set_schedule') return 'unconfirmed'; // Confirmed separately against saved state.
      if (!['pause_camera','resume_camera','extend_privacy'].includes(command)) return 'unconfirmed';
      const flag = command === 'extend_privacy' ? 'extended' : command === 'pause_camera' ? 'paused' : 'resumed';
      const phase = command !== 'resume_camera' ? 'paused' : 'active';
      const rows = Array.isArray(result.results) ? result.results : [];
      if (result.phase === 'partial' || rows.some(row => object(row) && row.phase === 'partial')) return 'partial';
      const validRows = rows.length > 0 && rows.every(row => object(row) && typeof row.camera_id === 'string' && row.camera_id.length > 0 && typeof row[flag] === 'boolean' && ['paused','active','partial','error','recovering','pausing','resuming'].includes(row.phase));
      if (validRows && rows.some(row => row[flag] === true && row.phase === phase) && rows.some(row => row[flag] !== true || row.phase !== phase)) return 'partial';
      if (result.ok === false && result.phase === 'error' && (!rows.length || validRows && rows.every(row => row[flag] === false))) return 'error';
      const ids = rows.map(row => row?.camera_id);
      const complete = expectedIds.length > 0 && ids.length === expectedIds.length && new Set(ids).size === ids.length && expectedIds.every(id => ids.includes(id));
      return result.ok === true && result.phase === phase && validRows && complete && rows.every(row => row[flag] === true && row.phase === phase) ? 'success' : 'unconfirmed';
    }
    _mutationReadback(command, payload, result, state, expectedIds) {
      const object = value => !!value && typeof value === 'object' && !Array.isArray(value);
      if (!object(state) || !Array.isArray(state.cameras) || !Array.isArray(state.schedules) || !object(state.paused)) return false;
      if (command === 'set_schedule') {
        if (!object(result) || result.ok === false || !state.schedules.every(object)) return false;
        if (payload.action === 'delete') return result.deleted === true && typeof payload.schedule_id === 'string' && !state.schedules.some(item => item.id === payload.schedule_id);
        if (payload.action !== 'upsert' || !object(result.schedule) || typeof result.schedule.id !== 'string' || !result.schedule.id || !object(payload.schedule)) return false;
        const fields = ['label','enabled','days','startHour','startMin','endHour','endMin','repeat'];
        const equal = (left,right) => fields.every(key => key === 'days' ? Array.isArray(left.days) && Array.isArray(right.days) && JSON.stringify([...left.days].sort()) === JSON.stringify([...right.days].sort()) : left[key] === right[key]);
        const requested = payload.schedule;
        if (requested.id && requested.id !== result.schedule.id || !equal(requested,result.schedule)) return false;
        const matches = state.schedules.filter(item => item.id === result.schedule.id);
        return matches.length === 1 && equal(matches[0],result.schedule);
      }
      if(command==='extend_privacy')return expectedIds.length>0&&expectedIds.every(id=>{
        const rows=Array.isArray(result?.results)?result.results.filter(row=>row?.camera_id===id):[],record=state.paused[id];
        return rows.length===1&&rows[0].extended===true&&rows[0].phase==='paused'&&typeof rows[0].ends_at==='string'&&Number.isFinite(Date.parse(rows[0].ends_at))&&record?.active===true&&record.phase==='paused'&&record.ends_at===rows[0].ends_at;
      });
      const known = new Set(state.cameras.map(camera => camera?.camera_id));
      return expectedIds.length > 0 && expectedIds.every(id => known.has(id) && (command === 'pause_camera' ? object(state.paused[id]) && state.paused[id].phase === 'paused' && state.paused[id].active !== false : !state.paused[id] || state.paused[id].active === false || state.paused[id].phase === 'active'));
    }
    _buildMutationResult() {
      if (!this._mutationOutcome) return '';
      const ui = createUiV3({language:this._lang});
      return `<div class="notice" data-action-result role="status" style="margin-bottom:16px"><div>${ui.statusHtml(this._mutationOutcome.code)}<p>${_esc(this._safeError({code:this._mutationOutcome.reason}))}</p></div></div>`;
    }
    _newOperationId(action) { const random = globalThis.crypto?.randomUUID?.() || `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`; return `${action}-${random}`.slice(0, 128); }
    _cameraMutationResults(command,result,state,expectedIds) {
      const flag = command === 'extend_privacy' ? 'extended' : command === 'pause_camera' ? 'paused' : 'resumed';
      const phase = command !== 'resume_camera' ? 'paused' : 'active';
      const rows = Array.isArray(result?.results) ? result.results : [];
      return Object.fromEntries(expectedIds.map(id => {
        const matches = rows.filter(row=>row && typeof row==='object' && !Array.isArray(row) && row.camera_id===id);
        const row = matches.length===1 ? matches[0] : null;
        let code = 'unconfirmed';
        if (row && typeof row[flag]==='boolean') {
          if (row[flag]===true && row.phase===phase && this._mutationReadback(command,{},result,state,[id])) code='success';
          else if (row[flag]===false && row.phase==='error') code='error';
          else if (row[flag]===false && row.phase==='partial') code='partial';
        }
        return [id,code];
      }));
    }
    // A call that this connection still waits for: the state is read again when it answers.
    get _busy() { return [...this._calls].some(call => call.epoch === this._requestEpoch); }
    // Only the cameras of a running call wait for it. No list: the schedules.
    // Turning privacy on does not wait for an end: the integration breaks it off.
    _blocked(cameras = null, pausing = false) { return [...this._calls].some(call => cameras ? !!call.cameras && !(pausing && call.command === 'resume_camera') && cameras.some(id => call.cameras.includes(id)) : !call.cameras); }
    _cameraCall(id) { return [...this._calls].find(call => call.cameras?.includes(id)); }
    // Privacy is being turned off, from this card or from anywhere else.
    _ending(id) { const call = this._cameraCall(id); return call ? call.command === 'resume_camera' : this._ownCameraRecord(this._paused, id)?.phase === 'resuming'; }
    _markTapped(cameras) { const now = Date.now(); for (const id of cameras) this._tapped.set(id, now); }
    _withoutSecondTap(cameras) { return cameras.filter(id => !(Date.now() - this._tapped.get(id) < FP_SECOND_TAP)); }
    async _runMutation(command, payload = {}) {
      if (!this._integrationAvailable || !this._recoveryReady) return false;
      if (command !== 'set_schedule' && this._hardStopBlocks()) return false;
      const epoch = this._requestEpoch; const seq = this._privacyEventSeq;
      const pausedIds = Object.keys(this._paused);
      const expectedIds = [...(payload.cameras?.length ? payload.cameras : command === 'resume_camera' && pausedIds.length ? pausedIds : this._cameras.map(camera => camera.camera_id))];
      const call = {epoch,command,user:this._userId,overruled:[],cameras:command === 'set_schedule' ? null : [...expectedIds]}; if (this._blocked(call.cameras, command === 'pause_camera')) return false;
      if (command === 'pause_camera') fpOverrule(expectedIds, this._userId);
      if (command === 'pause_camera' && (['all','camera','live_view'].includes(payload.stream_type) || (Array.isArray(payload.features) && payload.features.some(item=>['camera','live_view'].includes(item))))) for (const id of expectedIds) this._previewPending.add(id);
      if (this._previewCamera && !this._previewAllowed(this._previewCamera)) this._closePreview();
      if (['pause_camera','resume_camera','extend_privacy'].includes(command)) for (const id of expectedIds) this._cameraActions[id] = {pending:true,code:'not_checked'};
      this._calls.add(call); if (command === 'resume_camera') { fpEnds.add(call); this._markTapped(call.cameras); } this._error = ''; this._mutationOutcome = {code:'not_checked',reason:'not_checked'}; this._updateUI();
      let accepted = false; let outcome = 'unconfirmed'; let cameraResults = null; let failed = false; let reread = false;
      // Cameras that the same person made private again meanwhile are no longer part of this end.
      const answered = () => { if (call.overruled.length) expectedIds.splice(0, expectedIds.length, ...call.cameras); return !call.overruled.length || expectedIds.length > 0; };
      try {
        let result = await this._callIntegration(command, payload); accepted = true;
        if (epoch !== this._requestEpoch) return false;
        if (command === 'resume_camera') {
          // Someone else asked for privacy again meanwhile: a newer command, not an end that failed.
          const others = (Array.isArray(result?.results) ? result.results : []).filter(row => row?.resumed === false && row.decision?.reason === 'overruled').map(row => row.camera_id).filter(id => call.cameras.includes(id));
          if (others.length) {
            call.cameras = call.cameras.filter(id => !others.includes(id)); call.overruled.push(...others);
            for (const id of others) delete this._cameraActions[id];
            if (!call.cameras.length) { this._mutationOutcome = null; reread = true; }
          }
        }
        if (!answered()) return false;
        const judge = () => {
          if (call.overruled.length && Array.isArray(result?.results)) {
            const results = result.results.filter(row => !call.overruled.includes(row?.camera_id)), ok = results.length > 0 && results.every(row => row?.resumed === true);
            result = {...result, results, ok, phase:ok ? 'active' : 'error'};
          }
          return this._mutationResult(command, result, expectedIds);
        };
        outcome = judge();
        const asked = ++this._stateAsked, nextState = await this._callIntegration('get_state');
        if (epoch !== this._requestEpoch || !answered()) return false;
        outcome = judge();
        const verified = this._mutationReadback(command, payload, result, nextState, expectedIds);
        if (['pause_camera','resume_camera','extend_privacy'].includes(command)) cameraResults = this._cameraMutationResults(command,result,nextState,expectedIds);
        if (command === 'set_schedule') outcome = verified ? 'success' : 'unconfirmed';
        else if (outcome === 'success' && !verified) outcome = 'unconfirmed';
        if (nextState && typeof nextState === 'object' && !Array.isArray(nextState) && Array.isArray(nextState.cameras) && Array.isArray(nextState.schedules) && nextState.paused && typeof nextState.paused === 'object' && !Array.isArray(nextState.paused)) { if (seq===this._privacyEventSeq) for (const id of expectedIds) this._previewPending.delete(id); this._showState(nextState, asked, seq===this._privacyEventSeq); }
        const successReason = command === 'extend_privacy' ? 'success_extend' : command === 'pause_camera' ? this._pauseSuccessReason(payload) : command === 'resume_camera' ? 'success_resume' : payload.action === 'delete' ? 'success_schedule_delete' : 'success_schedule_upsert';
        this._mutationOutcome = {code:outcome,reason:outcome === 'success' ? successReason : command === 'pause_camera' && result.results?.some?.(row => row?.reason === 'wider_privacy_not_ended') ? 'wider_privacy_not_ended' : outcome === 'error' ? 'operation_failed' : outcome};
        this._error = outcome === 'success' ? '' : this._safeError({code:this._mutationOutcome.reason});
        this._showToast(outcome === 'success' ? this._t.saved : this._error, outcome);
        return outcome === 'success';
      } catch (error) {
        if (epoch !== this._requestEpoch) return false;
        if (error?.code === 'unauthorized') { this._denyAccess(); return false; }
        if (!answered()) return false;
        const rejected = !accepted && ['invalid_payload','replay_saturated','replay_integrity','recovery_pending','schedule_same_start_end','schedule_no_days','frigate_hard_stopped'].includes(error?.code);
        const code = accepted && outcome === 'partial' ? outcome : rejected ? 'error' : 'unconfirmed';
        const reason = rejected || error?.code === 'storage_failed' ? error.code : code === 'error' ? 'operation_failed' : code;
        failed = code === 'error'; this._mutationOutcome = {code,reason}; this._error = this._safeError({code:reason}); this._showToast(this._error, code); return false;
      } finally {
        this._calls.delete(call); fpEnds.delete(call);
        if (epoch === this._requestEpoch) {
          if ((reread || this._previewPending.size) && !this._busy && !this._connectPromise) void this._connectIntegration();
          if (['pause_camera','resume_camera','extend_privacy'].includes(command)) for (const id of expectedIds) this._cameraActions[id] = {pending:false,code:cameraResults?.[id] || (failed?'error':'unconfirmed')};
        }
        this._updateUI();
      }
    }
    _pauseSuccessReason(payload) {
      const scopes=Array.isArray(payload.features)?payload.features:[payload.stream_type];
      return !scopes.includes('live_view')?'success_pause':scopes.every(scope=>scope==='live_view')?'success_pause_preview':'success_pause_with_preview';
    }
    _scopeLabels() {
      const pl=this._lang==='pl', t=this._t;
      return {all:t.allScope,main:t.main,sub:t.sub,live_view:pl?'Podgląd w Frigate Privacy':'Live view in Frigate Privacy',recordings:pl?'Same nagrania':'Recordings only',snapshots:t.snapshots,detect:pl?'Sama detekcja obiektów':'Object detection only',motion:pl?'Ruch':'Motion',audio_detection:t.soundDetection,review_alerts:pl?'Alerty przeglądu':'Review alerts',review_detections:pl?'Detekcje przeglądu':'Review detections',camera:pl?'Kamera wyłączona we Frigate':'Frigate Camera Off'};
    }
    _scopeSupported(cam, scope) { return ['all','main','sub','live_view'].includes(scope) || (Array.isArray(cam?.feature_scopes) && cam.feature_scopes.includes(scope)); }
    _selectedScopeSupported(scope=this._pauseStreamType) {
      const ids=this._selectedCameraIds(); return ids.length>0 && (!this._selectedCameras.size || ids.length===this._selectedCameras.size) && this._visibleCameras().filter(cam=>ids.includes(cam.camera_id)).every(cam=>this._scopeSupported(cam,scope));
    }
    _selectedCameraIds() { return this._visibleCameras().filter(camera=>!this._selectedCameras.size||this._selectedCameras.has(camera.camera_id)).map(camera=>camera.camera_id); }
    _combinedFeatures() { const scope=this._pauseStreamType; if(scope==='main') return ['recordings','snapshots']; if(['recordings','snapshots','detect','motion','audio_detection','review_alerts','review_detections'].includes(scope)) return [scope]; return null; }
    _pausePayloadScope() { const features=this._combinedFeatures(); return this._alsoPausePreview && features && features.every(scope=>this._selectedScopeSupported(scope)) ? {features:[...features,'live_view']} : {stream_type:this._pauseStreamType}; }
    _pause() {
      const cameras=this._withoutSecondTap(this._selectedCameraIds());if(!cameras.length||!this._selectedScopeSupported())return false;
      const minutes=Math.max(1,Math.min(1440,Number.parseInt(this._customMinutes,10)||30));this._customMinutes=minutes;haToolsPersistence.save('ha-frigate-privacy-pause-minutes',minutes);
      return this._runMutation('pause_camera',{cameras,duration_minutes:minutes,...this._pausePayloadScope(),operation_id:this._newOperationId('pause')});
    }
    _quickPause(id,minutes) {
      if(!this._visibleCameras().some(camera=>camera.camera_id===id&&this._scopeSupported(camera,this._pauseStreamType))||![15,30,60].includes(minutes)||!this._withoutSecondTap([id]).length)return false;
      return this._runMutation('pause_camera',{cameras:[id],duration_minutes:minutes,...this._pausePayloadScope(),operation_id:this._newOperationId('quick-pause')});
    }
    _quickAllStrings() {
      return this._lang==='pl'
        ? {label:'Prywatność wszystkich',group:'Prywatność wszystkich widocznych kamer',resume:'Wznów wszystkie',scope:'Zakres: przetwarzanie we Frigate. Kamery już objęte prywatnością zachowują swój czas.'}
        : {label:'Privacy for all',group:'Privacy for all visible cameras',resume:'Resume all',scope:'Scope: Frigate processing. Cameras already in privacy keep their timer.'};
    }
    _quickAllTargets() { return this._visibleCameras().filter(cam=>!this._ownCameraRecord(this._paused,cam.camera_id)||this._ending(cam.camera_id)).map(cam=>cam.camera_id); }
    _quickAllPaused() { return this._visibleCameras().filter(cam=>this._ownCameraRecord(this._paused,cam.camera_id)).map(cam=>cam.camera_id); }
    _quickPauseAll(minutes) {
      // Fixed Frigate processing scope; the Control tab scope draft is not reused.
      const cameras=this._withoutSecondTap(this._quickAllTargets());if(!cameras.length||![15,30,60].includes(minutes))return false;
      return this._runMutation('pause_camera',{cameras,duration_minutes:minutes,stream_type:'all',operation_id:this._newOperationId('quick-pause-all')});
    }
    _buildQuickAll() {
      if(!this._visibleCameras().length)return '';
      const s=this._quickAllStrings(),waits=(ids,pausing)=>!ids.length||this._blocked(ids,pausing)||!this._recoveryReady||this._hardStopBlocks();
      const pauseDisabled=waits(this._quickAllTargets(),true),resumeDisabled=waits(this._quickAllPaused());
      return `<div class="quick-all" role="group" aria-label="${_esc(s.group)}" data-quick-all><span class="quick-all-label">${_esc(s.label)}:</span>${[15,30,60].map(minutes=>`<button class="btn btn-secondary" data-quick-all-minutes="${minutes}" aria-label="${_esc(s.group+' · '+(minutes===60?'1 h':minutes+' min'))}" ${pauseDisabled?'disabled':''}>${minutes===60?'1 h':minutes+' min'}</button>`).join('')}<button class="btn btn-danger" data-action="resume-all" ${resumeDisabled?'disabled':''}>${_esc(s.resume)}</button><p class="helper">${_esc(s.scope)}</p></div>`;
    }
    _parseHardStop(value) {
      if(!value||typeof value!=='object'||Array.isArray(value))return null;
      const phases=['idle','stopping','stopped','starting','stop_failed','start_failed'],phase=phases.includes(value.phase)?value.phase:'idle';
      return {available:value.available===true,allowed:value.allowed===true,phase,active:value.active===true&&phase!=='idle',problem:value.problem===true,
        endsAt:typeof value.ends_at==='string'&&Number.isFinite(Date.parse(value.ends_at))?value.ends_at:null,
        addon:typeof value.addon_name==='string'&&value.addon_name?value.addon_name:typeof value.addon==='string'?value.addon:''};
    }
    _hardStopBlocks() { return !!this._hardStop?.active; }
    _hardStopShown() { const h=this._hardStop;return !!h&&(h.active||h.available&&h.allowed); }
    _hardStopStrings() {
      return this._lang==='pl'?{
        title:'Zatrzymaj Frigate całkowicie',group:'Całkowite zatrzymanie Frigate',
        hint:'Wszystkie kamery. Zatrzymuje też restream go2rtc i dźwięk. Własna aplikacja kamery nie jest objęta.',
        until:'Do uruchomienia',start:'Uruchom Frigate',cancel:'Anuluj',confirm:'Zatrzymaj Frigate',
        confirmTitle:'Zatrzymać Frigate całkowicie?',confirmIntro:'Frigate Privacy zatrzyma dodatek Frigate przez Supervisora. Dla wszystkich kamer:',
        consequences:['Brak nagrywania, zdjęć i detekcji.','Brak powiadomień Frigate.','Brak podglądu na żywo w Home Assistant; interfejs Frigate jest niedostępny.','Restream go2rtc (RTSP/WebRTC) i jego dźwięk stają, także dla połączonych klientów.','Własna aplikacja lub strumień kamery nie są objęte i mogą nadal przesyłać obraz i dźwięk.'],
        after:value=>`Frigate uruchomi się automatycznie po ${value}.`,stays:'Frigate pozostanie zatrzymany, dopóki go nie uruchomisz.',
        stopping:'Zatrzymywanie Frigate…',stopped:'Frigate zatrzymany przez Frigate Privacy',starting:'Uruchamianie Frigate…',
        stop_failed:'Nie potwierdzono zatrzymania Frigate',start_failed:'Nie potwierdzono uruchomienia Frigate',
        stoppedText:'Brak nagrywania, detekcji, powiadomień, podglądu, restreamu go2rtc i dźwięku dla wszystkich kamer. Prywatność kamer można zmieniać po uruchomieniu Frigate.',
        waitText:'Czekam na potwierdzenie stanu dodatku od Supervisora.',
        stopFailedText:'Frigate może nadal działać. Wybierz Uruchom Frigate, aby wrócić do normalnej pracy.',
        startFailedText:'Frigate może nadal być zatrzymany. Integracja ponawia próbę; możesz spróbować ponownie.',
        remaining:value=>`Ponowne uruchomienie za ${value}`,untimed:'Pozostaje zatrzymany do ręcznego uruchomienia',awaiting:'Termin minął — uruchamianie Frigate',
        addon:'Dodatek',stopOk:'Zatrzymanie Frigate potwierdzone przez Supervisora.',stopFail:'Nie potwierdzono zatrzymania Frigate. Sprawdź stan przed ponowieniem.',
        startOk:'Uruchomienie Frigate potwierdzone przez Supervisora.',startFail:'Nie potwierdzono uruchomienia Frigate. Integracja ponawia próbę.'
      }:{
        title:'Stop Frigate completely',group:'Stop Frigate completely',
        hint:'All cameras. Also stops the go2rtc restream and audio. The camera\u2019s own app is not affected.',
        until:'Until started',start:'Start Frigate',cancel:'Cancel',confirm:'Stop Frigate',
        confirmTitle:'Stop Frigate completely?',confirmIntro:'Frigate Privacy will stop the Frigate add-on through the Supervisor. For all cameras:',
        consequences:['No recording, snapshots or detection.','No Frigate notifications.','No live view in Home Assistant; the Frigate UI is unavailable.','The go2rtc restream (RTSP/WebRTC) and its audio stop, also for connected clients.','The camera\u2019s own app or stream is not affected and may still send video and audio.'],
        after:value=>`Frigate starts again automatically after ${value}.`,stays:'Frigate stays stopped until you start it.',
        stopping:'Stopping Frigate…',stopped:'Frigate stopped by Frigate Privacy',starting:'Starting Frigate…',
        stop_failed:'Stopping Frigate was not confirmed',start_failed:'Starting Frigate was not confirmed',
        stoppedText:'No recording, detection, notifications, live view, go2rtc restream or audio for any camera. Camera privacy can be changed after Frigate starts.',
        waitText:'Waiting for the Supervisor to confirm the add-on state.',
        stopFailedText:'Frigate may still be running. Choose Start Frigate to return to normal operation.',
        startFailedText:'Frigate may still be stopped. The integration retries; you can try again.',
        remaining:value=>`Starts again in ${value}`,untimed:'Stays stopped until you start it',awaiting:'Deadline reached — starting Frigate',
        addon:'Add-on',stopOk:'The Supervisor confirmed that Frigate stopped.',stopFail:'Stopping Frigate was not confirmed. Check the status before retrying.',
        startOk:'The Supervisor confirmed that Frigate started.',startFail:'Starting Frigate was not confirmed. The integration retries.'
      };
    }
    _hardStopDuration(minutes) { return minutes===60?'1 h':`${minutes} min`; }
    _hardStopCountdown() {
      const h=this._hardStop,s=this._hardStopStrings();if(!h||!['stopped','stop_failed'].includes(h.phase))return '';
      if(!h.endsAt)return s.untimed;
      const left=Date.parse(h.endsAt)-Date.now();if(left<=0)return s.awaiting;
      const minutes=Math.ceil(left/60000),hours=Math.floor(minutes/60),rest=minutes%60;
      return s.remaining(hours?`${hours} h${rest?` ${rest} min`:''}`:`${minutes} min`);
    }
    _buildHardStop() {
      if(!this._hardStopShown())return '';
      const h=this._hardStop,s=this._hardStopStrings(),wire=!!this._hardStopWire;
      const addon=h.addon?`<span class="helper"> · ${_esc(s.addon)}: ${_esc(h.addon)}</span>`:'';
      if(!h.active){
        const disabled=wire||this._calls.size?'disabled':'';
        return `<div class="hard-stop" role="group" aria-label="${_esc(s.group)}" data-hard-stop="idle"><div class="hard-stop-head"><ha-icon icon="mdi:power-plug-off-outline"></ha-icon><span class="hard-stop-title">${_esc(s.title)}${addon}</span></div><p class="helper hard-stop-text">${_esc(s.hint)}</p><div class="hard-stop-actions">${[15,30,60].map(minutes=>`<button class="btn btn-secondary" data-hard-stop-minutes="${minutes}" aria-label="${_esc(s.title+' · '+this._hardStopDuration(minutes))}" ${disabled}>${this._hardStopDuration(minutes)}</button>`).join('')}<button class="btn btn-secondary" data-hard-stop-minutes="0" aria-label="${_esc(s.title+' · '+s.until)}" ${disabled}>${_esc(s.until)}</button></div></div>`;
      }
      const problem=h.problem,pending=['stopping','starting'].includes(h.phase);
      const text=h.phase==='stopped'?s.stoppedText:h.phase==='stop_failed'?s.stopFailedText:h.phase==='start_failed'?s.startFailedText:s.waitText;
      const startDisabled=wire||pending?'disabled':'';
      return `<div class="hard-stop ${problem?'problem':_esc(h.phase)}" role="group" aria-label="${_esc(s.group)}" data-hard-stop="${_esc(h.phase)}"><div class="hard-stop-head"><ha-icon icon="${problem?'mdi:alert-circle-outline':'mdi:power-plug-off'}"></ha-icon><span class="hard-stop-title" role="status">${_esc(s[h.phase])}${addon}</span></div><p class="helper hard-stop-text">${_esc(text)}<span class="hard-stop-countdown" data-hard-stop-countdown role="timer"></span></p><div class="hard-stop-actions"><button class="btn btn-primary" data-action="start-frigate" ${startDisabled}>${_esc(s.start)}</button></div></div>`;
    }
    _hardStopDialog() {
      const request=this._hardStopRequest;if(!request||!this._hardStop||this._hardStop.active||!this._periodAuthority())return '';
      const s=this._hardStopStrings();
      return `<dialog data-hard-stop-confirm aria-labelledby="hard-stop-title"><h3 id="hard-stop-title">${_esc(s.confirmTitle)}</h3><p>${_esc(s.confirmIntro)}</p><ul>${s.consequences.map(item=>`<li>${_esc(item)}</li>`).join('')}</ul><p data-hard-stop-duration>${_esc(request.minutes?s.after(this._hardStopDuration(request.minutes)):s.stays)}</p><div class="form-actions"><button class="btn btn-secondary" data-hard-stop-cancel>${_esc(s.cancel)}</button><button class="btn btn-danger" data-hard-stop-accept>${_esc(s.confirm)}</button></div></dialog>`;
    }
    _showHardStopDialog() {
      const dialog=this.shadowRoot.querySelector('[data-hard-stop-confirm]');
      if(dialog&&!dialog.open){if(dialog.showModal)dialog.showModal();else dialog.setAttribute('open','');}
    }
    _requestHardStop(minutes) {
      if(![0,15,30,60].includes(minutes)||!this._hardStop?.allowed||this._hardStop.active||this._hardStopWire||!this._periodAuthority())return false;
      this._hardStopRequest={minutes,user:this._userId,connection:this._connection};this._updateUI();
      this._showHardStopDialog();this.shadowRoot.querySelector('[data-hard-stop-cancel]')?.focus({preventScroll:true});return true;
    }
    _cancelHardStop() {
      const minutes=this._hardStopRequest?.minutes;this._hardStopRequest=null;this._updateUI();
      this._focusControl(this.shadowRoot.querySelector(`[data-hard-stop-minutes="${minutes}"]`));
    }
    _acceptHardStop() {
      const request=this._hardStopRequest;this._hardStopRequest=null;this.shadowRoot.querySelector('[data-hard-stop-confirm]')?.remove();
      if(!request||request.user!==this._userId||request.connection!==this._connection||!this._periodAuthority()){this._updateUI();return false;}
      return this._runHardStop('stop_frigate',request.minutes?{duration_minutes:request.minutes}:{});
    }
    async _runHardStop(command,payload={}) {
      if(this._hardStopWire||!this._integrationAvailable)return false;
      // Background state polls keep running (the banner shows "Stopping…"), so
      // staleness is the identity of this request, not the poll epoch.
      const wire={},s=this._hardStopStrings(),user=this._userId,connection=this._connection;this._hardStopWire=wire;this._updateUI();
      const stale=()=>this._hardStopWire!==wire||this._userId!==user||this._connection!==connection;
      let message=null,kind='error',ok=false;
      try {
        const result=await this._callIntegration(command,payload);
        if(stale())return false;
        const next=await this._callIntegration('get_state');
        if(stale())return false;
        if(next&&typeof next==='object'&&!Array.isArray(next)&&Array.isArray(next.cameras))this._applyState(next);
        // Success only when the command and a fresh readback agree.
        ok=result?.ok===true&&(command==='stop_frigate'?this._hardStop?.phase==='stopped':this._hardStop?.phase==='idle');
        message=ok?(command==='stop_frigate'?s.stopOk:s.startOk):(command==='stop_frigate'?s.stopFail:s.startFail);kind=ok?'success':'error';
        return ok;
      } catch(error) {
        if(stale())return false;
        if(error?.code==='unauthorized'){this._denyAccess();return false;}
        message=this._safeError(error);return false;
      } finally {
        const current=this._hardStopWire===wire;
        if(current)this._hardStopWire=null;
        this._updateUI();
        if(message&&current)this._showToast(message,kind);
      }
    }
    _startFrigate() { if(!this._hardStop?.active||this._hardStopWire)return false;return this._runHardStop('start_frigate'); }
    _extendPrivacy(id) {
      if(!this._visibleCameras().some(camera=>camera.camera_id===id)||!this._paused[id]?.active||!this._canExtend(this._paused[id]))return false;
      return this._runMutation('extend_privacy',{cameras:[id],duration_minutes:15,operation_id:this._newOperationId('extend')});
    }
    _resume(cameraIds) {
      if(!this._periodAuthority()||!this._recoveryReady||this._hardStopBlocks())return false;
      const visible=new Set(this._visibleCameras().map(camera=>camera.camera_id));
      const ids=(cameraIds||this._selectedCameraIds()).filter(id=>visible.has(id)&&this._paused[id]);if(!ids.length||this._blocked(ids))return false;
      this._resumeRequest={ids,epoch:this._requestEpoch,user:this._userId,connection:this._connection,origin:this.shadowRoot.activeElement};this._updateUI();
      this._showResumeDialog();this.shadowRoot.querySelector('[data-resume-cancel]')?.focus({preventScroll:true});
    }
    _showResumeDialog() {
      const dialog=this.shadowRoot.querySelector('[data-resume-confirm]');
      if(dialog&&!dialog.open){if(dialog.showModal)dialog.showModal();else dialog.setAttribute('open','');}
    }
    _cancelResume() {
      const origin=this._resumeRequest?.origin;
      const keys=['data-resume-camera','data-retry-camera','data-action'].filter(name=>origin?.hasAttribute(name)).map(name=>[name,origin.getAttribute(name)]);
      this._resumeRequest=null;this._updateUI();
      const replacement=keys.length?[...this.shadowRoot.querySelectorAll('button')].find(button=>keys.every(([name,value])=>button.getAttribute(name)===value)):null;
      this._focusControl(origin?.isConnected?origin:replacement||this.shadowRoot.querySelector('[data-action="resume"]')||this.shadowRoot.querySelector('[data-open-full]'));
    }
    _acceptResume() {
      const request=this._resumeRequest;this._resumeRequest=null;this.shadowRoot.querySelector('[data-resume-confirm]')?.remove();
      if(!request||request.user!==this._userId||request.connection!==this._connection||!this._periodAuthority())return false;
      const visible=new Set(this._visibleCameras().map(camera=>camera.camera_id));const cameras=request.ids.filter(id=>visible.has(id)&&this._paused[id]);if(!cameras.length)return false;
      return this._runMutation('resume_camera',{cameras,operation_id:this._newOperationId('resume')});
    }
    _retryResume(cameraId) { return this._resume([cameraId]); }
    _resumeDialog() {
      if(!this._resumeRequest||!this._periodAuthority())return '';
      const pl=this._lang==='pl',names=this._resumeRequest.ids.map(id=>this._cameras.find(camera=>camera.camera_id===id)?.name||id);
      return `<dialog data-resume-confirm aria-labelledby="resume-title"><h3 id="resume-title">${pl?'Zakończyć prywatność?':'End privacy?'}</h3><p>${pl?'Zakończysz prywatność tych kamer. Integracja spróbuje przywrócić ich stan sprzed pauzy.':'Privacy will end for these cameras. The integration will try to restore their state before the pause.'}</p><ul>${names.map(name=>`<li>${_esc(name)}</li>`).join('')}</ul><div class="form-actions"><button class="btn btn-secondary" data-resume-cancel>${pl?'Anuluj':'Cancel'}</button><button class="btn btn-danger" data-resume-accept>${pl?'Zakończ prywatność':'End privacy'}</button></div></dialog>`;
    }
    async _saveScheduleFromForm() {
      const form = this._scheduleForm; if (this._scheduleFormErrors(form).length) { this._syncScheduleValidity(); return false; } const schedule = { id: form.id || this._newOperationId('schedule'), enabled:form.enabled !== false,days:[...form.days],startHour:Math.max(0,Math.min(23,Number.parseInt(form.startHour,10)||0)),startMin:Math.max(0,Math.min(59,Number.parseInt(form.startMin,10)||0)),endHour:Math.max(0,Math.min(23,Number.parseInt(form.endHour,10)||0)),endMin:Math.max(0,Math.min(59,Number.parseInt(form.endMin,10)||0)),repeat:form.repeat !== false,label:String(form.label||'').slice(0,120),...(form.cameras?.length?{cameras:[...form.cameras]}:{}),...(form.camera_groups?.length?{camera_groups:[...form.camera_groups]}:{}) };
      const saved = await this._runMutation('set_schedule', { action:'upsert', schedule, operation_id:this._newOperationId('schedule-upsert') }); if (!saved) return false; this._editingScheduleIdx = null; this._scheduleForm = this._emptySchedule(); this._updateUI(); return true;
    }
    _scheduleTargetField(form) {
      const pl=this._lang==='pl',cameras=form.cameras||[],groups=form.camera_groups||[];
      // Own class, not the fixed-width day buttons: names keep whole words, wrap by row and end with an ellipsis.
      const cameraButtons=this._cameras.map(cam=>{const label=String(cam.name||cam.camera_id);return `<button class="target-btn ${cameras.includes(cam.camera_id)?'selected':''}" data-schedule-camera="${_esc(cam.camera_id)}" aria-pressed="${cameras.includes(cam.camera_id)}" title="${_esc(label)}" type="button">${_esc(label)}</button>`;}).join('');
      const groupButtons=(this._cameraGroups||[]).map(group=>{const label=(pl?'Grupa ':'Group ')+group.name;return `<button class="target-btn ${groups.includes(group.name)?'selected':''}" data-schedule-group="${_esc(group.name)}" aria-pressed="${groups.includes(group.name)}" title="${_esc(label)}" type="button">${_esc(label)}</button>`;}).join('');
      return `<div class="field field-wide" data-schedule-targets><label>${pl?'Kamery':'Cameras'}</label><div class="targets">${cameraButtons}${groupButtons}</div><p class="helper">${_esc(pl?'Bez wyboru harmonogram obejmuje wszystkie wykryte kamery. Grupy pochodzą z konfiguracji Frigate.':'With nothing selected the schedule covers every discovered camera. Groups come from the Frigate configuration.')}</p></div>`;
    }
    _scheduleFormErrors(form=this._scheduleForm) {
      const minutes=(hour,minute)=>(Number.parseInt(hour,10)||0)*60+(Number.parseInt(minute,10)||0);
      return [...(Array.isArray(form?.days)&&form.days.length?[]:['schedule_no_days']),...(minutes(form?.startHour,form?.startMin)===minutes(form?.endHour,form?.endMin)?['schedule_same_start_end']:[])];
    }
    _scheduleErrorText(errors=this._scheduleFormErrors()) { return errors.map(code=>this._safeError({code})).join(' '); }
    _syncScheduleValidity() {
      const errors=this._scheduleFormErrors(),root=this.shadowRoot,save=root.querySelector('[data-action="save-schedule"]'),alert=root.querySelector('[data-schedule-error]');
      if(save)save.disabled=!!(this._blocked()||errors.length);
      if(alert&&alert.textContent!==this._scheduleErrorText(errors))alert.textContent=this._scheduleErrorText(errors);
      this._lastHtml=this._buildHTML();
    }
    _editSchedule(index) { const source = this._schedules[index]; if (!source) return; this._editingScheduleIdx = index; this._scheduleForm = { ...source, days:[...(source.days||[])], cameras:[...(Array.isArray(source.cameras)?source.cameras:[])], camera_groups:[...(Array.isArray(source.camera_groups)?source.camera_groups:[])] }; this._updateUI(); }
    _deleteSchedule(index) { const schedule = this._schedules[index]; if (!schedule?.id) return; return this._runMutation('set_schedule', { action:'delete', schedule_id:schedule.id, operation_id:this._newOperationId('schedule-delete') }); }
    _toggleSchedule(index) { const schedule = this._schedules[index]; if (!schedule) return; return this._runMutation('set_schedule', { action:'upsert', schedule:{ ...schedule, enabled:!schedule.enabled }, operation_id:this._newOperationId('schedule-toggle') }); }
    _phaseSummary() {
      if(this._permissionDenied&&this._household?.allowed)return this._householdSummary();
      if(this._permissionDenied)return{phase:'error',label:this._t.adminRequired};
      if(!this._integrationChecked)return{phase:'connecting',label:this._t.connecting};
      if(!this._integrationAvailable)return{phase:'error',label:this._t.unavailable};
      if(!this._recoveryReady)return{phase:'recovering',label:this._t.recovering};
      if(this._hardStop?.active)return{phase:this._hardStop.problem?'error':'paused',label:this._hardStopStrings()[this._hardStop.phase]};
      const records=Object.entries(this._visibleRecords(this._paused));
      if(!records.length)return{phase:'active',label:this._t.online};
      const phase=['error','partial','resuming','pausing','paused'].find(candidate=>records.some(([,r])=>(r.phase||'paused')===candidate))||'paused';
      const matching=records.filter(([,r])=>(r.phase||'paused')===phase);
      const camera=matching.find(([id])=>this._cameras.some(c=>c.camera_id===id))?.[0];
      if(phase!=='partial'&&phase!=='error')return{phase,label:this._periodText(phase)};
      const format=this._formatUi(),count=format.count(matching.length,this._lang==='pl'?{one:'kamera',few:'kamery',many:'kamer',other:'kamery'}:{one:'camera',other:'cameras'});
      return{phase,camera,label:`${count}: ${this._lang==='pl'?(phase==='partial'?'wynik częściowy':'błąd'):(phase==='partial'?'partial result':'error')}`};
    }
    _formatUi() { return createFormatUi.forHass(this._hass); }
    _cameraDeadline(record,format=this._formatUi()) {
      const end=typeof record?.ends_at==='string'?Date.parse(record.ends_at):NaN;
      if(!Number.isFinite(end))return record?.ends_at===null?this._cameraStrings().untimed:this._cameraStrings().invalid;
      const label=(format.date(end)===format.date(Date.now())?'':format.date(end,true)+' ')+format.clock(end);
      return `${this._lang==='pl'?'Prywatność do':'Privacy until'} ${label}`;
    }
    _cameraProgress(record) {
      const start=typeof record?.started_at==='string'?Date.parse(record.started_at):NaN;
      const end=typeof record?.ends_at==='string'?Date.parse(record.ends_at):NaN;
      return Number.isFinite(start)&&Number.isFinite(end)&&end>start?Math.max(0,Math.min(100,(Date.now()-start)/(end-start)*100)):null;
    }
    _helpKey() { return ['ha-frigate-help',this._instanceId||'instance',this._userId||'anonymous'].join(':'); }
    _introShouldOpen() {
      if(this._helpOpen!==null)return this._helpOpen;
      return !this._config.compact&&this.getBoundingClientRect().width>=500&&haToolsPersistence.loadSync(this._helpKey())!=='closed';
    }
    _syncIntro() {
      const intro=this.shadowRoot.querySelector('[data-intro]');
      if(!intro)return;
      const open=this._introShouldOpen();
      if(intro.open!==open){intro.open=open;this._lastHtml=this._buildHTML();}
    }
    _buildIntroBanner() {
      if(this._config.show_help===false)return '';
      const t=this._t,open=this._introShouldOpen();
      return `<details class="intro-banner" data-intro="ha-frigate-privacy" ${open?'open':''}><summary>${this._lang==='pl'?'Jak to działa?':'How does it work?'}</summary><ol class="intro-steps"><li>${_esc(t.intro1)}</li><li>${_esc(t.intro2)}</li><li>${_esc(t.intro3)}</li></ol></details>`;
    }
    _dismissIntro() { haToolsPersistence.save('ha-intro-dismissed-ha-frigate-privacy', '1'); this._lastHtml = ''; this._updateUI(); }
    // A non-administrator without the household option (or before it is known).
    _householdDenied() { return this._permissionDenied&&this._declaredAdmin===false&&!this._household?.allowed; }
    _buildHouseholdDenied() {
      if(!this._household&&(this._householdWire||this._hass?.callWS&&this._hass.user&&this._hass.user.is_active!==false))return `<div class="notice" data-household-loading><ha-icon icon="mdi:progress-clock"></ha-icon><div><p>${_esc(this._lang==='pl'?'Wczytywanie…':'Loading…')}</p></div></div>`;
      if(this._household?.failed)return `<div class="notice" data-household-failed><ha-icon icon="mdi:cloud-alert-outline"></ha-icon><div><p>${_esc(this._lang==='pl'?'Nie udało się odczytać stanu kamer. Karta zaraz spróbuje ponownie.':'The camera state could not be read. The card will try again in a moment.')}</p></div></div>`;
      if(this._household?.missing)return `<div class="notice" data-household-missing><ha-icon icon="mdi:lan-disconnect"></ha-icon><div><p>${_esc(this._lang==='pl'?'Prywatność kamer jest teraz niedostępna. Skontaktuj się z administratorem.':'Camera privacy is not available right now. Please ask an administrator.')}</p></div></div>`;
      return `<div class="notice" data-household><ha-icon icon="mdi:shield-lock-outline"></ha-icon><div><p>${_esc(this._lang==='pl'?'Prywatnością kamer zajmuje się administrator. Jeśli chcesz włączać ją samodzielnie, poproś o dostęp.':'An administrator looks after camera privacy. If you would like to turn it on yourself, ask for access.')}</p></div></div>`;
    }
    // A household member cannot subscribe to the integration's events. Its own
    // per-camera privacy_state sensors change with every pause and resume
    // (also from another device, an automation or an administrator), so a
    // change there refreshes the household view at once instead of after
    // the 30 s poll.
    _householdEntitiesChanged(hass) {
      const index=fpEntities(hass);
      const signature=index?[...index.cameras,...index.until].map(item=>{const state=hass.states?.[item.entity_id];return `${item.entity_id}=${state?.state??''}/${state?.attributes?.full_privacy??''}`;}).sort().join('|'):'';
      const changed=this._householdSignature!==undefined&&signature!==this._householdSignature;
      this._householdSignature=signature;
      return changed;
    }
    _loadHousehold(force=false) {
      const hass=this._hass,user=hass?.user;
      if(!hass?.callWS||!user||user.is_admin===true||user.is_active===false)return;
      if(this._householdWire){if(force)this._householdStale=true;return;}
      if(this._householdCalls.length&&force){this._householdStale=true;return;}
      if(!force&&this._householdAt&&Date.now()-this._householdAt<30000)return;
      const userId=user.id||null,epoch=this._householdEpoch;this._householdAt=Date.now();this._householdStale=false;
      this._householdWire=hass.callWS({type:'ha_frigate_privacy/household_state'}).then(result=>{if(this._userId!==userId)return;
        // An answer from before the last action must not undo what that action showed.
        if(this._householdEpoch!==epoch){this._householdStale=true;return;}
        this._household=result&&result.allowed===true&&Array.isArray(result.cameras)?result:{allowed:false};}).catch(error=>{if(this._userId!==userId||this._householdEpoch!==epoch)return;const failed=!['unauthorized','unknown_command'].includes(error?.code);this._household={allowed:false,failed,missing:error?.code==='unknown_command'};if(failed)this._householdAt=Date.now()-20000;}).finally(()=>{this._householdWire=null;this._updateUI();if(this._householdStale&&this.isConnected)this._loadHousehold(true);});
    }
    // Turning privacy on does not wait for an end: the integration breaks it off.
    _householdWaits(cameras,pausing) { return this._householdCalls.some(call=>!(pausing&&call.command==='household_resume')&&call.cameras.some(id=>cameras.includes(id))); }
    // The running call that one of these cameras waits for; the others stay usable.
    _householdCall(cameras) { return this._householdCalls.find(call=>call.cameras.some(id=>cameras.includes(id))); }
    // What the server says about one camera. "on" is complete, confirmed privacy only.
    _householdStatus(cam) {
      const pending=this._householdCall([cam.camera_id]);
      return pending?pending.command==='household_pause'?'starting':'ending':this._householdAnswer(cam);
    }
    _householdAnswer(cam) {
      if(cam.status)return cam.status;
      if(!cam.private)return cam.phase==='resuming'?'ending':'off';
      return cam.phase==='pausing'?'starting':cam.phase!=='paused'?'incomplete':cam.partial_scope?'limited':'on';
    }
    // The cameras this card is set to show; every household text, list and button uses them.
    _householdCameras() { const filter=fpCameraFilter(this._config);return this._household.cameras.filter(cam=>fpInScope(filter,cam.camera_id)); }
    _householdLocked() { const h=this._household;return h.frigate_stopped===true||h.recovery_ready===false; }
    _householdSummary() {
      const pl=this._lang==='pl',h=this._household;
      if(h.frigate_stopped===true)return{phase:'recovering',label:pl?'Teraz niedostępne':'Not available now'};
      if(h.recovery_ready===false)return{phase:'recovering',label:pl?'Sprawdzanie kamer':'Checking cameras'};
      const states=this._householdCameras().map(cam=>this._householdStatus(cam)),count=name=>states.filter(state=>state===name).length;
      if(count('starting')||count('ending'))return{phase:'resuming',label:pl?'Trwa zmiana':'Changing'};
      if(count('incomplete'))return{phase:'partial',label:pl?'Prywatność niepełna':'Privacy not complete'};
      if(count('limited'))return{phase:'resuming',label:pl?'Prywatność częściowa':'Partly private'};
      const on=count('on');
      if(on&&on===states.length)return{phase:'paused',label:pl?'Prywatność włączona':'Privacy on'};
      if(on)return{phase:'active',label:pl?`Prywatne: ${on} z ${states.length}`:`${on} of ${states.length} private`};
      return{phase:'active',label:pl?'Prywatność wyłączona':'Privacy off'};
    }
    _householdUntil(value) {
      if(!fpIsoTime(value))return '';
      const format=createFormatUi.forHass(this._hass),clock=format.clock(value);
      return clock?`${this._lang==='pl'?' do':' until'} ${Date.parse(value)-Date.now()>20*3600000?`${format.date(value,true)} `:''}${clock}`:'';
    }
    // Here the answer to a request replaces the button as well, so it starts the same short wait (also for a held key).
    _householdPress(command,cameras) { return this._householdAction(command,this._withoutSecondTap(cameras)); }
    // One request takes up to 64 cameras. Every group is tried, and one that failed is never hidden by another that worked.
    async _householdSend(command,cameras,userId) {
      let last=null,ok=true,failure=null;const overruled=[];
      for(let start=0;start<cameras.length&&this._userId===userId;start+=64){
        try{const result=await this._hass.callWS({type:`ha_frigate_privacy/${command}`,cameras:cameras.slice(start,start+64)});last=result;ok=ok&&result?.ok!==false;overruled.push(...(result?.overruled||[]));}
        catch(error){failure=error;if(error?.code==='unauthorized')break;}
      }
      if(failure&&(!last||failure.code==='unauthorized'))throw failure;
      if(failure)this._householdStale=true;
      return {...last,overruled,ok:ok&&!failure};
    }
    async _householdAction(command,cameras) {
      const pausing=command==='household_pause';
      if(!this._household?.allowed||!cameras.length||this._householdWaits(cameras,pausing))return;
      if(pausing)fpOverrule(cameras,this._userId);
      const pl=this._lang==='pl',userId=this._userId,active=this.shadowRoot.activeElement,row=active?.closest?.('[data-household-camera]')?.dataset.householdCamera;
      const call={command,user:userId,overruled:[],cameras:[...cameras]};this._householdCalls=[...this._householdCalls,call];
      if(!pausing){fpEnds.add(call);this._markTapped(cameras);}
      this._updateUI();let message='',kind='success';
      try{
        let result=await this._householdSend(command,cameras,userId);
        if(this._userId!==userId)return;
        let ok=result?.ok!==false;
        if(!pausing&&result?.overruled?.length){
          // Someone else asked for privacy again meanwhile: a newer command, not an end that failed.
          const others=result.overruled.filter(id=>call.cameras.includes(id));
          call.cameras=call.cameras.filter(id=>!others.includes(id));
          if(others.length&&Array.isArray(result.cameras)){
            ok=result.cameras.every(cam=>!call.cameras.includes(cam.camera_id)||this._householdAnswer(cam)==='off');
            result={...result,cameras:result.cameras.map(cam=>others.includes(cam.camera_id)&&this._householdAnswer(cam)==='incomplete'?{...cam,status:'starting'}:cam)};
            this._householdStale=true;
          }
        }
        if(result&&result.allowed===true&&Array.isArray(result.cameras)){
          // Cameras made private again meanwhile are no longer part of this end: what is shown for them is newer.
          const newer=new Map(this._household.cameras?.filter(cam=>call.overruled.includes(cam.camera_id)).map(cam=>[cam.camera_id,cam]));
          if(newer.size)ok=result.cameras.every(cam=>!call.cameras.includes(cam.camera_id)||this._householdAnswer(cam)==='off');
          this._household={...result,cameras:result.cameras.map(cam=>newer.get(cam.camera_id)||cam)};
        }else this._householdStale=true;
        if(call.overruled.length)this._householdStale=true;
        if(!ok){kind='error';message=command==='household_pause'?(pl?'Prywatność nie jest pełna. Kamera może nadal nagrywać.':'Privacy is not complete. The camera may still record.'):(pl?'Nie udało się w pełni wyłączyć prywatności.':'Privacy could not be fully turned off.');}else message=pl?'Gotowe':'Done';
      }catch(error){
        if(this._userId!==userId)return;
        const code=error?.code;kind='error';
        message=code==='schedule_active'?(pl?'Tę kamerę trzyma harmonogram. Może go zakończyć administrator.':'A schedule holds this camera. An administrator can end it.'):code==='unauthorized'?(pl?'Administrator wyłączył tę możliwość.':'An administrator turned this option off.'):code==='frigate_hard_stopped'?(pl?'Frigate teraz nie działa. Spróbuj, gdy znów ruszy.':'Frigate is not running now. Try again when it is back.'):code==='recovery_pending'?(pl?'Frigate Privacy jeszcze się uruchamia. Spróbuj za chwilę.':'Frigate Privacy is still starting. Try again in a moment.'):(pl?'Nie udało się. Spróbuj ponownie.':'That did not work. Try again.');
        // Without an answer the real state is not known: read it again.
        if(code==='unauthorized')this._household={allowed:false};else this._householdStale=true;
      }finally{
        fpEnds.delete(call);
        if(this._userId===userId){
          this._householdCalls=this._householdCalls.filter(item=>item!==call);this._householdEpoch+=1;this._householdAt=Date.now();
          const own=call.cameras.length>0;if(own)this._markTapped(call.cameras);
          this._updateUI();if(own)this._showToast(message,kind);
          if(own&&active&&!this.shadowRoot.activeElement&&(!document.activeElement||document.activeElement===document.body)){
            const scope=row===undefined?this.shadowRoot.querySelector('.household .form-actions'):[...this.shadowRoot.querySelectorAll('[data-household-camera]')].find(item=>item.dataset.householdCamera===row);
            scope?.querySelector('button:not([disabled])')?.focus({preventScroll:true});
          }
          if(this._householdStale)this._loadHousehold(true);
        }
      }
    }
    // Cameras each "all" button acts on; one that a schedule holds cannot be turned off here.
    _householdTargets(command) {
      return this._householdCameras().filter(cam=>{
        const status=this._householdStatus(cam);
        return command==='household_pause'?status==='ending'||(cam.can_turn_on??(status==='off'||status==='limited')):!cam.schedule&&['on','limited','incomplete'].includes(status);
      }).map(cam=>cam.camera_id);
    }
    _buildHouseholdControls() {
      const h=this._household,cameras=this._householdCameras(),pl=this._lang==='pl',busy=(ids,pausing)=>this._householdWaits(ids,pausing)?'disabled':'',locked=this._householdLocked();
      const canPause=this._householdTargets('household_pause'),canResume=this._householdTargets('household_resume');
      const rows=cameras.map(cam=>{
        const id=_esc(cam.camera_id),status=this._householdStatus(cam),warn=status==='limited'||status==='incomplete';
        const state=status==='on'?(cam.schedule?(pl?'Prywatna (harmonogram)':'Private (schedule)'):`${pl?'Prywatna':'Private'}${this._householdUntil(cam.ends_at)}`)
          :status==='starting'?(pl?'Włączanie prywatności…':'Turning privacy on…'):status==='ending'?(pl?'Wyłączanie prywatności…':'Turning privacy off…')
          :status==='limited'?(pl?'Administrator wstrzymał tylko część funkcji. Kamera może nadal nagrywać.':'An administrator paused only some functions. The camera may still record.')
          :status==='incomplete'?(pl?'Prywatność nie jest pełna. Kamera może nadal nagrywać.':'Privacy is not complete. The camera may still record.')
          :(pl?'Widoczna':'Visible');
        const live=status==='on'&&cam.live_view_may_work===true?`<div class="state-meta" data-household-live><ha-icon icon="mdi:eye-outline"></ha-icon><span>${pl?'Nie nagrywa, ale podgląd może nadal działać.':'Not recording, but the live view may still work.'}</span></div>`:'';
        const onLabel=status==='limited'?(pl?'Włącz pełną prywatność':'Turn full privacy on'):status==='incomplete'?(pl?'Spróbuj ponownie':'Try again'):(pl?'Włącz prywatność':'Turn privacy on'),offLabel=pl?'Wyłącz prywatność':'Turn privacy off';
        const pause=canPause.includes(cam.camera_id)&&status!=='starting'?`<button class="btn btn-primary" data-household-pause="${id}" aria-label="${_esc(`${onLabel}: ${cam.name}`)}" ${busy([cam.camera_id],true)}>${onLabel}</button>`:'';
        const resume=canResume.includes(cam.camera_id)?`<button class="btn btn-secondary" data-household-resume="${id}" aria-label="${_esc(`${offLabel}: ${cam.name}`)}" ${busy([cam.camera_id])}>${offLabel}</button>`:'';
        return `<div class="state-row" data-household-camera="${id}" data-household-status="${status}"><div><div class="state-name">${_esc(cam.name)}</div><div class="state-meta">${warn?'<ha-icon icon="mdi:alert-outline"></ha-icon>':''}<span>${_esc(state)}</span></div>${live}</div>${pause||resume?`<div class="household-actions">${pause}${resume}</div>`:''}</div>`;
      }).join('');
      const notice=h.frigate_stopped===true?(pl?'Frigate jest zatrzymany albo właśnie się zatrzymuje lub uruchamia. Prywatność kamer zmienisz, gdy znów zacznie działać.':'Frigate is stopped, or is being stopped or started. Camera privacy can be changed when it is running again.'):(pl?'Sprawdzanie stanu kamer po uruchomieniu. To potrwa chwilę.':'Checking the cameras after a start. This takes a moment.');
      const list=locked?`<div class="notice" data-household-locked><ha-icon icon="mdi:progress-clock"></ha-icon><div><p>${_esc(notice)}</p></div></div>`:`<div class="state-grid">${rows||`<div class="empty">${pl?'Brak kamer':'No cameras'}</div>`}</div><div class="form-actions">${canPause.length?`<button class="btn btn-primary" data-household-pause-all ${busy(canPause,true)}>${pl?'Włącz dla wszystkich':'Turn on for all'}</button>`:''}${canResume.length?`<button class="btn btn-secondary" data-household-resume-all ${busy(canResume)}>${pl?'Wyłącz dla wszystkich':'Turn off for all'}</button>`:''}</div>`;
      return `<section class="section household" data-household-controls><div class="section-head"><h3>${pl?'Prywatność kamer':'Camera privacy'}</h3></div><p class="helper" style="margin:0 0 12px">${_esc(pl?'Po włączeniu prywatności kamera przestaje nagrywać i wykrywać ruch, a jej podgląd we Frigate i Home Assistant się wyłącza. Jeśli podgląd może nadal działać, karta mówi o tym przy tej kamerze. Obraz może jeszcze widzieć ktoś, kto już go ogląda, oraz aplikacja połączona wprost z kamerą. Po restarcie Frigate obraz może wrócić najwyżej na około 30 sekund.':'With privacy on, the camera stops recording and detecting, and its live view in Frigate and Home Assistant is turned off. If the live view may still work, the card says so next to that camera. Someone who is already watching, or an app connected directly to the camera, may still see the picture. After Frigate restarts, the picture may return for up to about 30 seconds.')}</p>${list}</section>`;
    }
    _buildDonateFooter() { if (!this._hass?.user?.is_admin || this._config.show_support === false || haToolsPersistence.loadSync("ha-frigate-privacy-support-dismissed") === "1") return ""; const t=this._t; return `<div class="donate-section" data-source="ha-frigate-privacy"><a class="donate-btn" href="https://buymeacoffee.com/macsiem" target="_blank" rel="noopener noreferrer">${_esc(t.support)}</a><button type="button" data-action="dismiss-support" aria-label="${_esc(this._lang === 'pl' ? 'Ukryj link wsparcia' : 'Dismiss support link')}">×</button></div>`; }
    _dismissSupport() { haToolsPersistence.save("ha-frigate-privacy-support-dismissed", "1"); this._lastHtml = ""; this._updateUI(); }
    _buildGate() { const t=this._t; if(!this._integrationChecked)return `<div class="notice"><ha-icon icon="mdi:progress-clock"></ha-icon><div><h3>${_esc(t.connecting)}</h3><p>${_esc(t.subtitle)}</p></div></div>`; if(this._permissionDenied&&this._household?.allowed)return this._buildHouseholdControls(); if(this._householdDenied())return this._buildHouseholdDenied(); if(this._permissionDenied)return `<div class="notice error"><ha-icon icon="mdi:account-lock-outline"></ha-icon><div><h3>${_esc(t.adminRequired)}</h3><p>${_esc(t.adminHint)}</p><button class="btn btn-secondary" data-action="retry">${_esc(t.retry)}</button></div></div>`; if(!this._integrationAvailable)return `<div class="notice error"><ha-icon icon="mdi:lan-disconnect"></ha-icon><div><h3>${_esc(t.unavailable)}</h3><p>${_esc(t.unavailableHint)}</p><ol data-setup-steps>${t.unavailableSteps.map(step=>`<li>${_esc(step)}</li>`).join('')}</ol><button class="btn btn-secondary" data-action="retry" style="margin-top:12px">${_esc(t.retry)}</button></div></div>`; if(!this._recoveryReady)return `<div class="notice"><ha-icon icon="mdi:shield-sync-outline"></ha-icon><div><h3>${_esc(t.recovering)}</h3><p>${_esc(t.recoveringHint)}</p></div></div>`; return ''; }
    _cameraStrings() {
      return this._lang === 'pl'
        ? {remaining:'Pozostało',awaiting:'Termin minął — czekamy na integrację',untimed:'Bez terminu automatycznego wznowienia',invalid:'Termin niepotwierdzony',duration:'Zastosowany czas',scope:'Zastosowany zakres',pending:'Trwa stosowanie — wynik niepotwierdzony',preview:'Podgląd',hide:'Zwiń podgląd',loading:'Ładowanie podglądu HA…',failed:'Podgląd HA jest niedostępny. Zwiń i spróbuj ponownie.',hint:'Podgląd HA na żądanie. Sam obraz nie potwierdza stanu prywatności.',soundOn:'Włącz dźwięk podglądu',soundOff:'Wycisz dźwięk podglądu'}
        : {remaining:'Remaining',awaiting:'Time is up — waiting for the integration',untimed:'No automatic resume deadline',invalid:'Deadline unconfirmed',duration:'Applied duration',scope:'Applied scope',pending:'Applying — result unconfirmed',preview:'Preview',hide:'Close preview',loading:'Loading HA preview…',failed:'HA preview is unavailable. Close and try again.',hint:'HA preview on demand. An image alone does not confirm privacy.',soundOn:'Enable preview sound',soundOff:'Mute preview sound'};
    }
    _countdownText(record) {
      const t=this._cameraStrings();
      // The deadline line already says there is no automatic resume deadline.
      if(record?.ends_at===null)return '';
      const end=typeof record?.ends_at==='string'?Date.parse(record.ends_at):NaN;
      if(!Number.isFinite(end))return t.invalid;
      const minutes=Math.ceil((end-Date.now())/60000);
      if(minutes<=0)return t.awaiting;
      const format=this._formatUi(),hours=Math.floor(minutes/60),rest=minutes%60;
      const value=hours?`${format.number(hours)} ${this._lang==='pl'?'godz.':'h'}${rest?' '+format.number(rest)+' min':''}`:`${format.number(minutes)} min`;
      return `${t.remaining}: ${value}`;
    }
    _tickCountdowns() {
      // Text/progress only: retain controls, their focus and any running preview.
      if(!this.isConnected||!this._periodAuthority())return;
      const format=this._formatUi();
      for(const node of this.shadowRoot.querySelectorAll('[data-camera-countdown]')) {
        const record=this._ownCameraRecord(this._paused,node.dataset.cameraCountdown);
        if(record)node.textContent=this._countdownText(record);
      }
      for(const node of this.shadowRoot.querySelectorAll('[data-camera-deadline]')) {
        const record=this._ownCameraRecord(this._paused,node.dataset.cameraDeadline);
        if(record)node.textContent=this._cameraDeadline(record,format);
      }
      const hardStop=this.shadowRoot.querySelector('[data-hard-stop-countdown]');
      if(hardStop){const text=this._hardStopCountdown();if(hardStop.textContent!==text)hardStop.textContent=text;}
      for(const node of this.shadowRoot.querySelectorAll('[data-camera-progress]')) {
        const record=this._ownCameraRecord(this._paused,node.dataset.cameraProgress),value=this._cameraProgress(record);
        if(value!==null)node.value=value;
      }
    }
    _ownCameraRecord(records, id) {
      if (!records || typeof records !== 'object' || !Object.hasOwn(records, id)) return null;
      const record = records[id];
      return record && typeof record === 'object' && !Array.isArray(record) ? record : null;
    }
    _reapplyNote(cameraId) {
      if (!(this._reapplying||[]).includes(cameraId)) return '';
      const text = this._lang==='pl'
        ? 'Przywracam prywatność po restarcie Home Assistant: funkcje kamery są ponownie wyłączane, czekam na potwierdzenie z Frigate. Prywatność pozostaje włączona, a restart nie kończy jej sam.'
        : 'Restoring privacy after the Home Assistant restart: the camera features are being turned off again, waiting for Frigate to confirm. Privacy stays on; a restart never ends it by itself.';
      return `<div class="helper" data-reapplying="${_esc(cameraId)}">${_esc(text)}</div>`;
    }
    _cameraFeedback(cam) {
      const activeRecord = this._ownCameraRecord(this._paused, cam.camera_id);
      const record = activeRecord || this._ownCameraRecord(this._lastOperations, cam.camera_id);
      const t = this._t, labels = this._cameraStrings();
      const attempt = this._ownCameraRecord(this._cameraActions, cam.camera_id);
      const request = attempt ? `<div class="helper" ${attempt.pending ? 'data-camera-pending' : ''}>${_esc(this._lang==='pl'?'Ostatnie żądanie':'Last request')}: ${attempt.pending ? _esc(labels.pending) : createUiV3({language:this._lang}).statusHtml(attempt.code)}</div>` : '';
      if (!record) return request ? `<div class="camera-feedback" data-camera-feedback="${_esc(cam.camera_id)}">${request}</div>` : '';
      const phase = ['pausing','paused','resuming','partial','error','active'].includes(record.phase) ? record.phase : 'unknown';
      const features = Array.isArray(record.features) ? record.features.filter(item=>typeof item==='string') : [];
      const scope = features.length ? features.map(item=>this._featureLabel(item)).join(', ') : (this._scopeLabels()[record.stream_type] || t.statusUnknown);
      const start = typeof record.started_at === 'string' ? Date.parse(record.started_at) : NaN;
      const end = typeof record.ends_at === 'string' ? Date.parse(record.ends_at) : NaN;
      const minutes = Number.isFinite(start) && Number.isFinite(end) && end > start ? Math.round((end-start)/60000) : null;
      const pauseLabel = this._lang==='pl'?'Pauza':'Pause', resumeLabel = this._lang==='pl'?'Wznowienie':'Resume';
      const evidence = [
        ...(activeRecord ? [`${t.deadline}: ${this._formatCameraTime(record.ends_at)}`, `UTC: ${record.started_at || '—'} → ${record.ends_at || '—'}`] : []),
        ...Object.entries(record.target_outcomes || {}).map(([target,value])=>`${pauseLabel} · ${target}: ${String(value)}`),
        ...Object.entries(record.resume_target_outcomes || {}).map(([target,value])=>`${resumeLabel} · ${target}: ${String(value)}`),
        ...Object.entries(record.last_verified_actual_state || {}).map(([target,value])=>`${t.observed} · ${target}: ${String(value)}`),
      ];
      // HA's entity state is not proof that external streams stopped.
      const videoUnconfirmed = phase==='paused' && record.stream_type==='all';
      const scopeLabel = phase==='paused' && !videoUnconfirmed && record.extension!==true ? labels.scope : (this._lang==='pl'?'Żądany zakres':'Requested scope');
      const scheduleNote = record.extension===true ? `<div class="helper" data-schedule-coverage>${_esc(this._lang==='pl'
        ? 'Rozszerzenie harmonogramem: potwierdzone cele w dowodach poniżej.'
        : 'Schedule extension: see evidence below for confirmed targets.')}</div>` : '';
      const videoNote = videoUnconfirmed ? `<div class="helper" data-video-stop-unconfirmed>${_esc(this._lang==='pl'
        ? 'Stan encji HA nie potwierdza zatrzymania zewnętrznego obrazu.'
        : 'The HA entity state does not confirm that external video stopped.')}</div>` : '';
      return `<div class="camera-feedback" data-camera-feedback="${_esc(cam.camera_id)}">${request}<span class="phase ${phase}" data-camera-phase="${phase}">${_esc(this._periodText(phase))}</span><div class="helper">${_esc(scopeLabel)}: ${_esc(scope)}${minutes !== null ? ` · ${_esc(this._lang==='pl'?'Czas timera':'Timer duration')}: ${minutes} min` : ''}</div>${activeRecord ? this._confirmedStopped(cam, record) : ''}${scheduleNote}${videoNote}${activeRecord ? this._reapplyNote(cam.camera_id)+this._restreamNote(record) : this._restreamNote(record, true)+this._unknownLeftNote(record)}${this._auditNote(record)}${this._streamBoundary(cam)}${activeRecord ? `<div class="camera-deadline-row"><span class="helper" data-camera-deadline="${_esc(cam.camera_id)}">${_esc(this._cameraDeadline(record))}</span><span class="camera-countdown" data-camera-countdown="${_esc(cam.camera_id)}" role="timer"></span></div>${this._cameraProgress(record)!==null?`<progress class="camera-progress" data-camera-progress="${_esc(cam.camera_id)}" max="100" value="0" aria-label="${_esc(this._lang==='pl'?'Upływ zaplanowanego czasu':'Planned time elapsed')}"></progress>`:''}` : ''}${evidence.length ? `<details class="evidence"><summary>${_esc(t.evidence)}</summary><div class="evidence-list">${evidence.map(text=>`<div>${_esc(text)}</div>`).join('')}</div></details>` : ''}</div>`;
    }
    _featureLabel(name) {
      const pl=this._lang==='pl', t=this._t;
      const labels={live_view:pl?'Podgląd w Frigate Privacy':'Live view in Frigate Privacy',recordings:t.recording,snapshots:t.snapshots,detect:t.detection,motion:pl?'Ruch':'Motion',audio_detection:t.soundDetection,review_alerts:pl?'Alerty przeglądu':'Review alerts',review_detections:pl?'Detekcje przeglądu':'Review detections',camera:pl?'Encja kamery HA':'HA camera entity',
        object_descriptions:pl?'Opisy obiektów (GenAI)':'Object descriptions (GenAI)',review_descriptions:pl?'Opisy przeglądu (GenAI)':'Review descriptions (GenAI)',birdseye:'Birdseye',notifications:pl?'Powiadomienia Frigate':'Frigate notifications',audio_transcription:pl?'Transkrypcja dźwięku':'Audio transcription'};
      return Object.hasOwn(labels,name) ? labels[name] : (pl?'Nieznana funkcja':'Unknown function');
    }
    _targetFeature(target) {
      if (typeof target!=='string') return null;
      if (target.startsWith('camera.')) return 'camera';
      const suffixes=[['_review_detections','review_detections'],['_review_alerts','review_alerts'],['_audio_detection','audio_detection'],['_recordings','recordings'],['_snapshots','snapshots'],['_detect','detect'],['_motion','motion'],['_audio','audio_detection']];
      const hit=suffixes.find(([suffix])=>target.endsWith(suffix));return hit?hit[1]:null;
    }
    _confirmedStopped(cam, record) {
      // Only readback-confirmed outcomes are listed; everything else stays unconfirmed.
      const pl=this._lang==='pl', ok=new Set(['paused','preexisting_off']);
      const stopped=[], open=[];
      for (const [target,value] of Object.entries(record.target_outcomes||{})) {
        const feature=this._targetFeature(target); if(!feature)continue;
        (ok.has(value)?stopped:open).push(feature);
      }
      for (const [name,value] of Object.entries(record.channel_outcomes||{})) (ok.has(value)?stopped:open).push(name);
      const unique=list=>[...new Set(list)].map(item=>this._featureLabel(item));
      const confirmed=unique(stopped), unconfirmed=unique(open.filter(item=>!stopped.includes(item)));
      const live=this._liveViewBlocked(cam);
      const verifying=Array.isArray(record.verifying_targets)?record.verifying_targets:[];
      if (verifying.length) {
        // An on target without a Home Assistant user may be an echo: nothing is confirmed until it settles (6.11.0 QA, D8).
        const names=unique(verifying.map(target=>this._targetFeature(target)||String(target).replace(/^channel:/,'')));
        return `<div class="helper not-confirmed" data-not-confirmed data-verifying>${_esc(pl?'Sprawdzam zmianę spoza Frigate Privacy (do 10 s)':'Checking a change made outside Frigate Privacy (up to 10 s)')}: ${_esc(names.join(', '))}</div>${live?`<div class="helper live-view-blocked" data-live-view-blocked>${_esc(pl?'Podgląd zablokowany w panelu Frigate Privacy':'Live view blocked in the Frigate Privacy panel')}</div>`:''}`;
      }
      if ((this._reapplying||[]).includes(cam.camera_id)) {
        // Outcomes stored before the restart are not a readback of this run (6.11.0 QA, D6b).
        const all=unique([...stopped,...open]);
        return `<div class="helper not-confirmed" data-not-confirmed data-reapply-unconfirmed>${_esc(pl?'Nie potwierdzono po restarcie Home Assistant':'Not confirmed since the Home Assistant restart')}: ${_esc(all.length?all.join(', '):(pl?'żadna funkcja':'no function'))}</div>${live?`<div class="helper live-view-blocked" data-live-view-blocked>${_esc(pl?'Podgląd zablokowany w panelu Frigate Privacy':'Live view blocked in the Frigate Privacy panel')}</div>`:''}`;
      }
      // A pause of this panel's live view alone stops no Frigate function to list.
      const previewOnly=live&&!confirmed.length&&!unconfirmed.length&&(record.stream_type==='live_view'||Array.isArray(record.features)&&record.features.length>0&&record.features.every(item=>item==='live_view'));
      return `${previewOnly?'':`<div class="helper confirmed-stopped" data-confirmed-stopped>${_esc(pl?'Potwierdzono zatrzymanie':'Confirmed stopped')}: ${_esc(confirmed.length?confirmed.join(', '):(pl?'brak potwierdzonych funkcji':'no function confirmed yet'))}</div>`}${unconfirmed.length?`<div class="helper not-confirmed" data-not-confirmed>${_esc(pl?'Nie potwierdzono':'Not confirmed')}: ${_esc(unconfirmed.join(', '))}</div>`:''}${live?`<div class="helper live-view-blocked" data-live-view-blocked>${_esc(pl?'Podgląd zablokowany w panelu Frigate Privacy':'Live view blocked in the Frigate Privacy panel')}</div>`:''}`;
    }
    _extraChannelBadges(cam) {
      const pl=this._lang==='pl', record=this._ownCameraRecord(this._paused, cam.camera_id), outcomes=record?.channel_outcomes||{};
      const caps=cam.channels&&typeof cam.channels==='object'?cam.channels:{};
      const names={confirmed:pl?'Zatrzymano (potwierdzone)':'Stopped (confirmed)',on:this._t.statusOn,off:this._t.statusOff,unsupported:pl?'Nieobsługiwane':'Not supported',unknown:pl?'Nieustalone':'Unknown'};
      const icons={object_descriptions:'mdi:text-box-outline',review_descriptions:'mdi:text-box-search-outline',birdseye:'mdi:view-grid-outline',notifications:'mdi:bell-ring-outline',audio_transcription:'mdi:subtitles-outline'};
      return Object.entries(icons).map(([name,icon])=>{
        const cap=Object.hasOwn(caps,name)&&caps[name]&&typeof caps[name]==='object'?caps[name]:{};
        const outcome=Object.hasOwn(outcomes,name)?outcomes[name]:null;
        const state=record&&['paused','preexisting_off'].includes(outcome)?'confirmed':cap.status==='unsupported'?'unsupported':cap.status==='supported'&&['on','off'].includes(cap.state)?cap.state:'unknown';
        return `<span class="channel-badge" data-channel="${name.replace(/_/g,'-')}" data-channel-state="${state}"><ha-icon icon="${icon}"></ha-icon>${_esc(this._featureLabel(name))}: ${_esc(names[state])}</span>`;
      }).join('');
    }
    _liveViewBlocked(cam) {
      const record = cam && this._ownCameraRecord(this._previewRecords, cam.camera_id);
      const active = record && record.phase !== 'active' && (record.active !== false || ['pausing','paused','partial','resuming','error'].includes(record.phase));
      return !!(active && (record.extension === true || ['all','camera','live_view'].includes(record.stream_type) || (Array.isArray(record.features) && record.features.some(item=>['camera','live_view'].includes(item)))));
    }
    _unknownLeftNote(record) {
      // Owner decision 21.12 (6.11.0): targets of unknown earlier state stay off after the pause.
      const left=Array.isArray(record?.unknown_left_off)?record.unknown_left_off:[];
      if(!left.length)return '';
      // Same names and wording as the Home Assistant notification (6.11.0 QA, O4).
      const stored=Array.isArray(record?.unknown_left_off_names)&&record.unknown_left_off_names.length===left.length?record.unknown_left_off_names:null;
      const pl=this._lang==='pl', names=(stored||left.map(target=>this._hass?.states?.[target]?.attributes?.friendly_name||target)).join(', ');
      return `<div class="helper not-confirmed" data-unknown-left-off>${_esc(pl?`Stan sprzed pauzy nieznany. Pozostawiono wyłączone: ${names}. Włącz ręcznie, jeśli trzeba.`:`State before the pause unknown. Left off: ${names}. Turn on manually if needed.`)}</div>`;
    }
    _restreamNote(record, ended=false) {
      const r=record?.restream; if(!r||typeof r!=='object')return '';
      if(ended){
        // The pause ended but its restream cut is still owned (resume while go2rtc did not answer).
        if(r.status!=='restore_failed')return '';
        const pl=this._lang==='pl';
        const text=r.reason==='go2rtc_unreachable'
          ?(pl?'Prywatność wyłączona: kamera jest znów włączona we Frigate (nagrywanie i detekcja). Podglądu na żywo nie przywrócono, bo go2rtc (port 1984) nie odpowiada, a hasło kamery trafiłoby inną drogą do logu Frigate. Podgląd wróci po restarcie Frigate albo sam, gdy go2rtc znów odpowie (sprawdzane co 30 s). Jeśli Frigate bierze obraz kamery z go2rtc, nagrywanie ruszy dopiero wtedy.'
             :'Privacy is off: the camera is on again in Frigate (recording and detection). The live view was not brought back because go2rtc (port 1984) does not respond, and any other way would write the camera password to the Frigate log. It comes back after a Frigate restart, or by itself once go2rtc responds again (checked every 30 s). If Frigate takes the picture from go2rtc, recording starts only then.')
          :(pl?'Prywatność wyłączona, ale podgląd na żywo jeszcze nie wrócił. Kolejna próba co 30 s; restart Frigate także go przywróci.':'Privacy is off, but the live view is not back yet. It is tried again every 30 s; a Frigate restart also brings it back.');
        return `<div class="helper" data-restream-status="restore_failed" data-restream-ended>${_esc(text)}</div>`;
      }
      const pl=this._lang==='pl',count=value=>Number.isSafeInteger(value)&&value>=0?value:0,cut=count(r.cut),open=count(r.open_sessions),uncovered=count(r.uncovered);
      const openText=open?(pl?` Kto oglądał już wcześniej (${open}), może widzieć obraz, dopóki się nie rozłączy.`:` Those who were already watching (${open}) may still see it until they disconnect.`):'';
      const text={
        pending:pl?'Odcinanie obrazu z Frigate…':'Cutting the picture from Frigate…',
        detached:(pl?`Obraz z Frigate odcięty (strumienie: ${cut}). Nikt nowy go nie otworzy.`:`Picture from Frigate cut (streams: ${cut}). Nobody new can open it.`)+openText,
        partial:(r.reason==='literal_credentials'?(pl?`Obraz odcięty tylko częściowo. Nadal działają strumienie z hasłem wpisanym wprost w konfigurację Frigate: ${uncovered}. `+FP_LITERAL.pl:`Picture only partly cut. Streams with a password written in the Frigate config still work: ${uncovered}. `+FP_LITERAL.en):(pl?`Obraz odcięty tylko częściowo. Nadal działają strumienie, których nie da się bezpiecznie przywrócić: ${uncovered}.`:`Picture only partly cut. Streams that cannot be restored safely still work: ${uncovered}.`))+openText,
        unavailable:pl?'Frigate nie odpowiada. Obraz zostanie odcięty, gdy Frigate wróci (sprawdzane co 30 s).':'Frigate does not respond. The picture is cut when Frigate is back (checked every 30 s).',
        failed:pl?'Nie potwierdzono, że obraz jest odcięty. Kolejna próba co 30 s.':'It is not confirmed that the picture is cut. Tried again every 30 s.',
        restore_failed:r.reason==='go2rtc_unreachable'?(pl?'Nie przywrócono obrazu: go2rtc nie odpowiada, a hasło kamery nie może trafić do logu Frigate. Kamera pozostaje prywatna; restart Frigate przywróci obraz.':'The picture was not brought back: go2rtc does not respond and the camera password must not go to the Frigate log. The camera stays private; restarting Frigate brings the picture back.'):(pl?'Nie udało się przywrócić obrazu; kamera pozostaje prywatna.':'The picture could not be brought back; the camera stays private.'),
        unknown:pl?'Nie wiadomo, czy obraz jest odcięty: nie udało się ustalić strumieni tej kamery w ustawieniach Frigate. Inni mogą nadal widzieć obraz.':'It is not known whether the picture is cut: the streams of this camera could not be found in the Frigate settings. Others may still see the picture.',
        unsupported:r.reason==='literal_credentials'?(pl?'Obraz nie jest odcięty: hasło kamery jest wpisane wprost w konfigurację Frigate. '+FP_LITERAL.pl:'The picture is not cut: the camera password is written in the Frigate config. '+FP_LITERAL.en):r.reason==='frigate_admin_required'?(pl?'Obraz nie jest odcięty: integracja Frigate nie ma we Frigate roli administratora.':'The picture is not cut: the Frigate integration has no administrator role in Frigate.'):(pl?'Obraz nie jest odcięty: potrzebny jest Frigate 0.17 lub nowszy, działająca integracja Frigate i źródło obrazu, które da się przywrócić.':'The picture is not cut: this needs Frigate 0.17 or newer, a working Frigate integration and a source that can be restored.'),
      }[r.status];
      return text?`<div class="helper" data-restream-status="${_esc(r.status)}">${_esc(text)}</div>`:'';
    }
    _auditNote(record) {
      const id=typeof record?.request_user_id==='string'?record.request_user_id:null,user=id&&this._users?.[id];
      if(!user||typeof user.name!=='string')return '';
      const pl=this._lang==='pl',role=user.admin?(pl?'administrator':'administrator'):(pl?'domownik':'household member');
      return `<div class="helper" data-audit>${_esc((pl?'Włączył: ':'Turned on by: ')+(user.name||'—')+' ('+role+')')}</div>`;
    }
    _streamBoundary(cam) {
      const coverage=cam?.stream_coverage;
      const count=coverage?.status==='best_effort' && Number.isSafeInteger(coverage.count) && coverage.count>=0 ? coverage.count : null;
      const pl=this._lang==='pl';
      const detail=count===null ? (pl?'Liczba strumieni tej kamery jest nieznana.':'The number of streams of this camera is unknown.') : (pl?`Strumienie tej kamery w ustawieniach Frigate: ${count} (szacunkowo; to nie liczba oglądających).`:`Streams of this camera in the Frigate settings: ${count} (an estimate, not the number of viewers).`);
      const limit=(pl?FP_LIMIT.pl:FP_LIMIT.en)+' '+(pl?'Sama kamera nie jest fizycznie wyłączana.':'The camera itself is not physically switched off.');
      return `<div class="helper" data-stream-boundary>${_esc(detail+' '+limit)}</div>`;
    }
    _formatCameraTime(value) {
      const format=this._formatUi();return (format.pointLabel(value)||this._periodStrings().unknown)+' · '+format.timeZone;
    }
    _channelBadge(channel,label,values,icon) {
      const normalized = {streaming:'on',recording:'on',on:'on',off:'off',idle:'idle',unavailable:'unavailable'};
      const known = value => typeof value==='string' && Object.hasOwn(normalized,value) ? normalized[value] : 'unknown';
      const states = values.length ? [...new Set(values.map(known))] : ['unknown'];
      const state = states.length === 1 ? states[0] : 'mixed';
      const names = {on:this._t.statusOn,off:this._t.statusOff,idle:this._t.statusIdle,unavailable:this._t.statusUnavailable,unknown:this._lang==='pl'?'Nieustalone':'Unknown'};
      return `<span class="channel-badge" data-channel="${channel}" data-channel-state="${state}"><ha-icon icon="${icon}"></ha-icon>${_esc(label)}: ${_esc(states.map(s=>names[s]).join(' / '))}</span>`;
    }
    _quickControls(cam) {
      const pl=this._lang==='pl',record=this._paused[cam.camera_id],ready=this._recoveryReady&&!this._hardStopBlocks(),disabled=this._blocked([cam.camera_id])||!ready, pauseDisabled=this._blocked([cam.camera_id],true)||!ready||!this._scopeSupported(cam,this._pauseStreamType);
      const ending=!!record&&this._ending(cam.camera_id);
      if(record&&!ending)return `<div class="camera-quick-actions">${record.active&&this._canExtend(record)?`<button class="btn btn-secondary" data-extend-camera="${_esc(cam.camera_id)}" ${disabled?'disabled':''}>+15 min</button>`:''}<button class="btn btn-danger" data-resume-camera="${_esc(cam.camera_id)}" ${disabled?'disabled':''}>${pl?'Wznów':'Resume'}</button></div>`;
      return `<div class="camera-quick-actions"><span>${pl?'Prywatność':'Privacy'}:</span>${[15,30,60].map(minutes=>`<button class="btn btn-secondary" data-quick-camera="${_esc(cam.camera_id)}" data-quick-minutes="${minutes}" aria-label="${_esc((pl?'Prywatność':'Privacy')+' · '+cam.name+' · '+minutes+' min')}" ${pauseDisabled?'disabled':''}>${minutes===60?'1 h':minutes+' min'}</button>`).join('')}${ending?`<button class="btn btn-danger" data-resume-camera="${_esc(cam.camera_id)}" disabled>${pl?'Wznów':'Resume'}</button>`:`<button class="btn btn-secondary" data-camera-more="${_esc(cam.camera_id)}" aria-label="${pl?'Więcej opcji':'More options'} · ${_esc(cam.name)}">⋯</button>`}</div>`;
    }
    _cameraTile(cam) {
      const selected = this._selectedCameras.has(cam.camera_id), t = this._t, p = this._cameraStrings();
      const values = suffixes => (cam.switches || []).filter(item=>suffixes.includes(item.suffix)).map(item=>item.state);
      const expanded = this._previewCamera === cam.entity_id;
      const validEntity = typeof cam.entity_id === 'string' && /^camera\.[a-z0-9_]+$/.test(cam.entity_id);
      return `<div class="camera-tile"><div class="camera-card ${selected?'selected':''}" data-camera="${_esc(cam.camera_id)}" role="button" tabindex="0" aria-pressed="${selected}" aria-label="Camera: ${_esc(this._repairMojibake(cam.name))}"><ha-icon icon="mdi:cctv"></ha-icon><span class="camera-name">${_esc(this._repairMojibake(cam.name))}</span>${selected?'<ha-icon class="camera-check" icon="mdi:check-circle"></ha-icon>':''}</div><div class="channel-status">${this._channelBadge('video',this._lang==='pl'?'Encja kamery HA':'HA camera entity',[cam.camera_state],'mdi:video-outline')}${this._channelBadge('recording',t.recording,values(['_recordings']),'mdi:record-rec')}${this._channelBadge('snapshots',t.snapshots,values(['_snapshots']),'mdi:camera-outline')}${this._channelBadge('detection',t.detection,values(['_detect']),'mdi:motion-sensor')}${this._channelBadge('motion',this._lang==='pl'?'Ruch':'Motion',values(['_motion']),'mdi:motion-sensor')}${this._channelBadge('review-alerts',this._lang==='pl'?'Alerty przeglądu':'Review alerts',values(['_review_alerts']),'mdi:bell-outline')}${this._channelBadge('review-detections',this._lang==='pl'?'Detekcje przeglądu':'Review detections',values(['_review_detections']),'mdi:eye-outline')}${this._channelBadge('sound',t.soundDetection,values(['_audio_detection','_audio']),'mdi:microphone-outline')}${this._channelBadge('listening',this._lang==='pl'?'Odsłuch przez go2rtc':'Listening via go2rtc',[],'mdi:headphones')}${this._channelBadge('recording-audio',this._lang==='pl'?'Dźwięk nagrań':'Recording audio',[],'mdi:volume-high')}${this._extraChannelBadges(cam)}</div>${this._cameraFeedback(cam)}${this._ownCameraRecord(this._paused,cam.camera_id)||this._ownCameraRecord(this._lastOperations,cam.camera_id)?'':this._streamBoundary(cam)}${this._quickControls(cam)}${validEntity?`<button class="preview-btn" data-preview-camera="${_esc(cam.entity_id)}" aria-expanded="${expanded}"${expanded?` aria-controls="preview-${_esc(cam.camera_id)}"`:''} ${this._previewAllowed(cam.entity_id)?'':'disabled'}>${_esc(expanded?p.hide:p.preview)}</button>${expanded?this._previewRegion(cam):''}`:''}</div>`;
    }
    // The player itself is a light DOM child of the card, shown through this
    // slot. A refresh replaces the tile and its slot, never the player, so the
    // stream is not disconnected and restarted.
    _previewRegion(cam) {
      const p=this._cameraStrings(),status=this._previewFailed?p.failed:this._previewNode?'':p.loading;
      return `<div id="preview-${_esc(cam.camera_id)}" class="camera-preview"><div data-preview-host="${_esc(cam.entity_id)}" role="region" aria-label="${_esc(p.preview+' · '+this._repairMojibake(cam.name))}">${status?`<p class="helper">${_esc(status)}</p>`:''}<slot name="fp-preview"></slot></div>${this._previewHasSound()?`<button type="button" class="preview-btn" data-preview-audio aria-pressed="${!this._previewNode.muted}">${_esc(this._previewNode.muted?p.soundOn:p.soundOff)}</button>`:''}<p class="helper">${_esc(p.hint)}</p></div>`;
    }
    _previewHasSound() { return this._previewNode?.localName==='ha-camera-stream'; }
    _togglePreviewSound() {
      if (!this._previewHasSound() || !this._previewAllowed(this._previewCamera)) return;
      this._previewNode.muted = !this._previewNode.muted; this._updateUI();
    }
    _mountPreview(node) { node.slot = 'fp-preview'; this._previewNode = node; this.append(node); this._updateUI(); }
    _previewAllowed(entity) {
      const cam = this._cameras.find(camera => camera.entity_id === entity);
      const blocked = cam && (this._previewPending.has(cam.camera_id) || this._liveViewBlocked(cam));
      return this._periodAuthority() && this._integrationAvailable && this._recoveryReady && !this._hardStopBlocks() &&
        typeof entity === 'string' && /^camera\.[a-z0-9_]+$/.test(entity) && !!cam && !blocked && this._previewSourceReady(entity);
    }
    // Home Assistant's stream players take their poster from the camera thumbnail
    // and set <video poster> even when there is none, which requests "/undefined"
    // (404). A camera that is off or unavailable has no thumbnail: no player is
    // mounted for it (6.11.0 QA, D5).
    _previewSourceReady(entity) {
      const state=this._hass?.states?.[entity];
      return !(state&&typeof state==='object'&&['unavailable','unknown','off'].includes(state.state));
    }
    _closePreview() {
      this._previewEpoch += 1; this._previewCamera = null; this._previewLoad = null;
      this._previewFailed = false;
      if(this._previewHasSound())this._previewNode.muted=true;
      this._previewNode?.remove(); this._previewNode = null; this.shadowRoot.querySelector('.camera-preview')?.remove();
    }
    _togglePreview(entity) {
      const same = this._previewCamera === entity;
      this._closePreview();
      if (!same && this._previewAllowed(entity)) this._previewCamera = entity;
      this._updateUI();
    }
    _previewWait(promise) {
      // A stalled frontend import must leave an explicit retryable result.
      let timer;
      return Promise.race([promise, new Promise((_, reject) => {
        timer = setTimeout(() => reject(new Error('preview_unavailable')), 10000);
      })]).finally(() => clearTimeout(timer));
    }
    async _loadPreviewHelpers() {
      if (typeof window.loadCardHelpers !== 'function') {
        if (!this._previewBootstrap) {
          this._previewBootstrap = (async () => {
            await this._previewWait(customElements.whenDefined('partial-panel-resolver'));
            // HA's own route loader imports Lovelace without mounting a dashboard.
            // Feature detection covers current HA and the declared 2024.7 minimum.
            const resolver = document.createElement('partial-panel-resolver');
            const getRoutes = resolver._getRoutes || resolver.getRoutes;
            if (typeof getRoutes !== 'function') throw new Error('preview_unavailable');
            const path = 'ha-frigate-privacy-preview';
            const route = getRoutes.call(resolver, [{component_name:'lovelace',url_path:path}])?.routes?.[path];
            if (typeof route?.load !== 'function') throw new Error('preview_unavailable');
            await this._previewWait(route.load());
            if (typeof window.loadCardHelpers !== 'function') throw new Error('preview_unavailable');
          })().finally(() => { this._previewBootstrap = null; });
        }
        await this._previewBootstrap;
      }
      const helpers = await this._previewWait(window.loadCardHelpers());
      if (typeof helpers?.createCardElement !== 'function') throw new Error('preview_unavailable');
      return helpers;
    }
    async _syncPreview() {
      const entity = this._previewCamera;
      if (!entity || !this._previewAllowed(entity)) return;
      // The tile is not on screen (another camera, tab or filter): no hidden stream.
      if (!this.shadowRoot.querySelector('slot[name="fp-preview"]')) { this._closePreview(); return; }
      if (this._previewFailed) return;
      if (this._previewNode) { this._previewNode.hass = this._hass; if (this._previewHasSound()) this._previewNode.stateObj = this._hass?.states?.[entity]; return; }
      if (this._previewLoad) return;
      const epoch = this._previewEpoch, wire = {}; this._previewLoad = wire;
      const current = () => epoch === this._previewEpoch && this._previewCamera === entity && this._previewAllowed(entity) && !!this.shadowRoot.querySelector('slot[name="fp-preview"]');
      try {
        const helpers = await this._loadPreviewHelpers();
        if (!current()) return;
        // HA's own camera player (auth and stream lifecycle stay in HA; no camera
        // URLs or secrets here). Its module is loaded by the camera more-info
        // control; a picture-entity card is only the fallback for frontends
        // without that helper. A card created and then dropped for the player
        // made HA's image request /undefined (6.11.0 QA, D5).
        if (this._hass?.states?.[entity] && !customElements.get('ha-camera-stream') && typeof helpers.importMoreInfoControl === 'function') {
          try { helpers.importMoreInfoControl('camera'); await this._previewWait(customElements.whenDefined('ha-camera-stream')); } catch (_) { /* fall back to the card */ }
          if (!current()) return;
        }
        const state = this._hass?.states?.[entity];
        if (state && customElements.get('ha-camera-stream')) {
          const stream=document.createElement('ha-camera-stream');
          stream.muted=true; stream.controls=false; stream.hass=this._hass; stream.stateObj=state;
          this._mountPreview(stream);
          return;
        }
        const node = await helpers.createCardElement({type:'picture-entity',entity,camera_view:'live',show_name:false,show_state:false,tap_action:{action:'none'},hold_action:{action:'none'},double_tap_action:{action:'none'}});
        if (!current()) { node?.remove(); return; }
        if (node?.localName !== 'hui-picture-entity-card') throw new Error('preview_unavailable');
        // createCardElement starts the lazy import but can return before upgrade.
        await this._previewWait(customElements.whenDefined(node.localName));
        if (!current()) { node.remove(); return; }
        customElements.upgrade(node);
        if (typeof node.setConfig !== 'function') throw new Error('preview_unavailable');
        node.hass = this._hass; this._mountPreview(node);
      } catch (_) {
        if (current()) { this._previewFailed = true; this._updateUI(); }
      } finally { if (this._previewLoad === wire) this._previewLoad = null; }
    }
    _buildControlTab() {
      const t=this._t;
      const lists=createListUi(this._hass?.language||this._lang);const cameras=[...this._visibleCameras()].sort((a,b)=>lists.compare(a.name,b.name)||lists.compare(a.camera_id,b.camera_id)).map(cam=>this._cameraTile(cam)).join('');
      const allSelected=this._selectedCameras.size===0; const phases=Object.values(this._visibleRecords(this._paused));
      return `<div class="section"><div class="section-head"><h3>${_esc(t.cameras)}</h3><span class="helper">${this._visibleCameras().length}</span></div><div class="camera-card ${allSelected?'selected':''}" data-camera="__all__" role="button" tabindex="0" aria-pressed="${allSelected}"><ha-icon icon="mdi:camera-outline"></ha-icon><span class="camera-name">${_esc(t.all)}</span>${allSelected?'<ha-icon class="camera-check" icon="mdi:check-circle"></ha-icon>':''}</div><div class="camera-grid">${cameras||`<div class="empty">${_esc(t.noCameras)}</div>`}</div><p class="helper channel-hint">${_esc(t.soundHint)}</p></div>
      <div class="section"><div class="section-head"><h3>${_esc(t.scope)}</h3></div><div class="seg" role="radiogroup">${Object.entries(this._scopeLabels()).map(([value,label])=>`<button class="seg-item ${this._pauseStreamType===value?'selected':''}" data-scope="${value}" role="radio" aria-checked="${this._pauseStreamType===value}" ${this._selectedScopeSupported(value)?'':'disabled'}>${_esc(label)}</button>`).join('')}</div><label data-combine-label ${this._combinedFeatures()&&this._combinedFeatures().every(scope=>this._selectedScopeSupported(scope))?'':'hidden'}><input type="checkbox" data-combine-preview ${this._alsoPausePreview?'checked':''}> ${_esc(this._lang==='pl'?'Także wstrzymaj podgląd w Frigate Privacy':'Also pause live view in Frigate Privacy')}</label><p class="helper">${_esc(this._lang==='pl'?'Podgląd w Frigate Privacy blokuje odtwarzacz w tym panelu. „Same nagrania” wstrzymują zapis we Frigate. „Kamera wyłączona we Frigate” zatrzymuje nagrywanie, detekcję i podgląd we Frigate, jeśli kamera obsługuje tę funkcję. Zakres „Przetwarzanie we Frigate” obejmuje także obsługiwane opisy GenAI, Birdseye, powiadomienia i transkrypcję dźwięku. '+FP_LIMIT.pl+' Detekcja dźwięku nie potwierdza odsłuchu ani dźwięku nagrań.':'Live view in Frigate Privacy blocks the player in this panel. Recordings only pauses saving footage in Frigate. Frigate Camera Off stops recording, detection and live view in Frigate where the camera supports it. The Frigate processing scope also covers supported GenAI descriptions, Birdseye, notifications and audio transcription. '+FP_LIMIT.en+' Sound detection does not confirm listening or recording audio.')}</p><p class="helper" data-scope-unavailable role="status" ${this._selectedScopeSupported()?'hidden':''}>${_esc(this._lang==='pl'?'Wybrany zakres jest niedostępny dla co najmniej jednej wybranej kamery. Zmień kamery lub zakres, aby włączyć pauzę.':'The selected scope is unavailable for at least one selected camera. Change the cameras or scope to enable pause.')}</p><div class="duration-row"><label class="duration-label">${this._lang==='pl'?'Czas':'Duration'}<input class="input-minutes" type="number" min="1" max="1440" value="${_esc(this._customMinutes)}" aria-label="${_esc(t.duration)}"><span>min</span></label><div class="duration-presets">${[15,30,60].map(minutes=>`<button class="btn btn-secondary" data-duration="${minutes}">${minutes} min</button>`).join('')}</div><button class="btn btn-primary" data-action="pause-custom" ${this._blocked(this._selectedCameraIds(),true)||this._hardStopBlocks()||!this._selectedScopeSupported()?'disabled':''}>${_esc(t.pause)}</button></div>${phases.length?`<button class="btn btn-danger" data-action="resume" ${this._blocked(this._selectedCameraIds())||this._hardStopBlocks()?'disabled':''}>${_esc(t.resume)}</button>`:''}</div>`;
    }
    _buildScheduleTab() {
      const filterNote=this._config.cameras?.length?`<p class="helper" data-schedule-scope>${_esc(this._lang==='pl'?'Harmonogram bez wybranych kamer obejmuje wszystkie wykryte kamery, również ukryte przez filtr tej karty.':'A schedule without chosen cameras covers all discovered cameras, including cameras hidden by this card’s filter.')}</p>`:'';
      const t=this._t; const list=this._schedules.map((schedule,index)=>{const days=[...(schedule.days||[])].sort().map((day)=>t.days[day-1]).filter(Boolean).join(', ');const time=`${String(schedule.startHour).padStart(2,'0')}:${String(schedule.startMin).padStart(2,'0')} – ${String(schedule.endHour).padStart(2,'0')}:${String(schedule.endMin).padStart(2,'0')}`;return `<div class="schedule-item"><div><div class="schedule-title">${_esc(schedule.label||t.schedule)}</div><div class="schedule-meta">${_esc(days)} · ${_esc(time)} · ${_esc(schedule.enabled?t.enabled:t.cancel)}</div><div class="schedule-meta" data-schedule-target>${_esc(this._scheduleTargetText(schedule))}</div></div><div class="schedule-actions"><button class="icon-btn" ${this._blocked()?'disabled':''} data-schedule-toggle="${index}" data-schedule-id="${_esc(schedule.id)}" aria-label="${_esc(t.enabled)}"><ha-icon icon="mdi:${schedule.enabled?'toggle-switch':'toggle-switch-off-outline'}"></ha-icon></button><button class="icon-btn" data-schedule-edit="${index}" data-schedule-id="${_esc(schedule.id)}" aria-label="${_esc(t.edit)}"><ha-icon icon="mdi:pencil-outline"></ha-icon></button><button class="icon-btn" ${this._blocked()?'disabled':''} data-schedule-delete="${index}" data-schedule-id="${_esc(schedule.id)}" aria-label="${_esc(t.remove)}"><ha-icon icon="mdi:delete-outline"></ha-icon></button></div></div>`;}).join(''); const form=this._scheduleForm;
      return `<p class="helper" data-schedule-boundary>${_esc(this._lang==='pl'?'Harmonogram obejmuje wybrane kamery lub grupy Frigate, a bez wyboru wszystkie wykryte kamery. Blokuje podgląd w tym panelu, wstrzymuje obsługiwane funkcje Frigate, w tym nagrywanie, i używa funkcji wyłączenia kamery we Frigate, jeśli jest dostępna. '+FP_LIMIT.pl:'Schedules apply to the chosen cameras or Frigate groups, or to all discovered cameras when nothing is chosen. They block live view in this panel, pause supported Frigate functions including recording, and use Frigate Camera Off where available. '+FP_LIMIT.en)}</p><p class="helper" data-schedule-zone>${_esc(this._lang==='pl'?'Harmonogram działa w strefie Home Assistant:':'Schedule uses the Home Assistant time zone:')} ${_esc(this._hass?.config?.time_zone||'UTC')}</p>${filterNote}<div class="section"><div class="section-head"><h3>${_esc(t.schedules)}</h3><span class="helper">${this._schedules.length}</span></div><div class="schedule-list">${list||`<div class="empty">${_esc(t.noSchedules)}</div>`}</div></div><div class="section"><div class="section-head"><h3>${_esc(this._editingScheduleIdx==null?t.add:t.edit)}</h3></div><div class="form-grid"><div class="field field-wide"><label>${_esc(t.label)}</label><input class="input-label" aria-label="${_esc(t.label)}" maxlength="120" value="${_esc(form.label)}"></div><div class="field"><label>${_esc(t.start)}</label><input class="input-start" aria-label="${_esc(t.start)}" type="time" value="${_esc(`${String(form.startHour).padStart(2,'0')}:${String(form.startMin).padStart(2,'0')}`)}"></div><div class="field"><label>${_esc(t.end)}</label><input class="input-end" aria-label="${_esc(t.end)}" type="time" value="${_esc(`${String(form.endHour).padStart(2,'0')}:${String(form.endMin).padStart(2,'0')}`)}"></div><div class="field field-wide"><label>${_esc(t.schedule)}</label><div class="days">${t.days.map((label,index)=>`<button class="day-btn ${form.days.includes(index+1)?'selected':''}" data-day="${index+1}" aria-pressed="${form.days.includes(index+1)}" type="button">${_esc(label)}</button>`).join('')}</div></div>${this._scheduleTargetField(form)}</div><p class="helper" role="alert" data-schedule-error>${_esc(this._scheduleErrorText())}</p><div class="form-actions"><button class="btn btn-primary" data-action="save-schedule" ${this._blocked()||this._scheduleFormErrors().length?'disabled':''}>${_esc(t.save)}</button>${this._editingScheduleIdx==null?'':`<button class="btn btn-secondary" data-action="cancel-edit">${_esc(t.cancel)}</button>`}</div></div>`;
    }
    _buildStateTab() { const t=this._t; const plain=value=>{const text=this._periodText(value);return value==='unknown'||text!==this._periodStrings().unknown?text:value;}; const render=(records,terminal=false)=>Object.entries(this._visibleRecords(records)).map(([cameraId,state])=>{const outcomes=state.target_outcomes&&typeof state.target_outcomes==='object'?Object.entries(state.target_outcomes):[];const resumeOutcomes=state.resume_target_outcomes&&typeof state.resume_target_outcomes==='object'?Object.entries(state.resume_target_outcomes):[];const actual=state.last_verified_actual_state&&typeof state.last_verified_actual_state==='object'?Object.entries(state.last_verified_actual_state):[];const evidence=[...outcomes.map(([target,value])=>`${target}: ${value}`),...resumeOutcomes.map(([target,value])=>`${target}: ${value}`),...actual.map(([target,value])=>`${target}: actual=${value??'missing'}`)];const retry=!terminal&&(['error','partial'].includes(state.phase)||state.resume_blocked);return `<div class="state-row"><div><div class="state-name">${_esc(state.name||cameraId)}</div><div class="state-meta">${_esc(t.source)}: ${_esc(plain(state.source||'unknown'))} · ${_esc(t.deadline)}: ${_esc(this._formatCameraTime(state.ends_at))}<br>${_esc(t.operation)}: ${_esc(state.resume_operation_id||state.operation_id||'—')}<br>${_esc(t.observed)}: ${_esc(this._formatCameraTime(state.observed_at))} · ${_esc(t.attempts)}: ${_esc(state.resume_attempt_count||0)}${state.reason?`<br>${_esc(t.reason)}: ${_esc(plain(state.reason))}`:''}</div>${terminal?this._restreamNote(state,true):''}</div><span class="phase ${_esc(state.phase||'paused')}">${_esc(this._periodText(state.phase||'paused'))}</span>${this._streamBoundary(this._cameras.find(cam=>cam.camera_id===cameraId))}${evidence.length?`<details class="evidence"><summary>${_esc(t.evidence)}</summary><div class="evidence-list">${evidence.map((item)=>`<div>${_esc(item)}</div>`).join('')}</div></details>`:''}${retry?`<div class="state-actions"><button class="btn btn-secondary" data-retry-camera="${_esc(cameraId)}" ${this._blocked([cameraId])||this._hardStopBlocks()?'disabled':''}>${_esc(t.retryResume)}</button></div>`:''}</div>`;}).join('');const activeRows=render(this._paused);const terminalRows=render(this._lastOperations,true);return `<div class="section"><div class="section-head"><h3>${_esc(t.currentState)}</h3></div><div class="state-grid">${activeRows||`<div class="empty">${_esc(t.noActive)}</div>`}</div></div><div class="section"><div class="section-head"><h3>${_esc(t.lastVerified)}</h3></div><div class="state-grid">${terminalRows||`<div class="empty">${_esc(t.noHistory)}</div>`}</div></div>`; }
    _periodAuthority() {
      return this.isConnected && this._hass?.user?.is_admin === true && this._hass.user.is_active !== false &&
        !this._permissionDenied && this._historyBrowserOnline && !this._periodConnectionOffline &&
        this._hass.connection?.connected !== false && typeof this._hass.callWS === 'function';
    }
    _periodContext(hass) {
      const user = hass?.user || {};
      const groups = Array.isArray(user.groups) ? user.groups.map(group => String(group?.id || '')).sort() : [];
      return JSON.stringify([hass?.config?.instance_id || null, user.id || null, user.is_admin === true, user.is_active !== false, groups,
        Array.isArray(user.group_ids) ? user.group_ids.map(String).sort() : [],
        hass?.language || 'en', hass?.config?.time_zone || 'UTC', hass?.connection?.connected !== false, this._periodDays, this._config]);
    }
    _invalidatePeriods(state = 'discarded') {
      this._periodEpoch += 1;
      if (this._periodDeadline) clearTimeout(this._periodDeadline);
      this._periodDeadline = null; this._periods = []; this._periodInfo = null;
      this._periodSelected = null; this._periodPage = 0; this._periodState = state;
      // Never release an occupied HA callWS wire before its actual settlement.
      const panel = this.shadowRoot.querySelector('.history-panel');
      if (panel) { panel.replaceChildren(); this._lastHtml = ''; }
    }
    _bindPeriodConnection() {
      const next = this._hass?.connection || null;
      if (this._periodBoundConnection === next) return;
      if (this._periodBoundConnection?.removeEventListener) {
        this._periodBoundConnection.removeEventListener('disconnected', this._periodDisconnected);
        this._periodBoundConnection.removeEventListener('ready', this._periodReady);
      }
      this._periodBoundConnection = next;
      if (this.isConnected && next?.addEventListener) {
        next.addEventListener('disconnected', this._periodDisconnected);
        next.addEventListener('ready', this._periodReady);
      } else this._periodBoundConnection = null;
    }
    _periodDeadlineExpired() {
      this._invalidatePeriods('timeout'); this._updateUI();
    }
    _setPeriodRange(value) {
      const days = Number(value);
      if (![7, 30].includes(days) || days === this._periodDays) return;
      this._periodDays = days; this._invalidatePeriods('discarded');
      this._periodContextKey = this._periodContext(this._hass); this._updateUI();
    }
    async _refreshPeriods() {
      if (this._periodWire || !this._periodAuthority()) return false;
      this._invalidatePeriods('loading');
      const epoch = this._periodEpoch; const hass = this._hass;
      const context = this._periodContext(hass); const connection = hass.connection;
      const callWS = hass.callWS; const wire = {};
      this._periodWire = wire;
      this._periodDeadline = setTimeout(() => this._periodDeadlineExpired(), 15000);
      this._updateUI();
      const current = () => epoch === this._periodEpoch && this._periodAuthority() &&
        this._hass?.connection === connection && this._hass?.callWS === callWS && this._periodContext(this._hass) === context;
      try {
        const payload = await callWS.call(hass, { type:'ha_frigate_privacy/get_periods', days:this._periodDays });
        if (!current()) return false;
        const projection = this._validatePeriods(payload);
        this._periods = projection.rows.filter(row=>this._isVisibleCameraId(row.camera_id)); this._periodInfo = projection.info;
        this._periodSelected = this._periods[0]?.id || null; this._periodState = 'ready';
        return true;
      } catch (error) {
        if (!current()) return false;
        if (error?.code === 'unauthorized') { this._denyAccess(); return false; }
        this._invalidatePeriods('error'); return false;
      } finally {
        if (this._periodWire === wire) this._periodWire = null;
        if (epoch === this._periodEpoch && this._periodDeadline) clearTimeout(this._periodDeadline);
        if (epoch === this._periodEpoch) this._periodDeadline = null;
        this._updateUI();
      }
    }
    _validatePeriods(payload) {
      const phases = ['pausing','paused','resuming','partial','error','active'];
      const reasons = ['pause_incomplete','manual_override','admin_request','schedule_window_ended','manual_deadline_elapsed','restart_recovery','restart_during_pause','recovery_targets_missing','switch_unavailable','resume_failed','resume_cancelled','state_persistence_failed','invalid_persisted_targets','invalid_persisted_state','recovery_pending','unknown'];
      const outcomes = ['pending','missing','unavailable','preexisting_off','paused','active','service_failed','readback_failed','failed','repaused','re_pause_readback_failed','re_pause_cancelled','re_pause_service_failed','unknown'];
      const states = ['on','off','idle','streaming','recording','unavailable','unknown'];
      const knownChannels = ['detection','recording','snapshots','sound_detection','motion','camera_control'];
      const date = value => value === null || (typeof value === 'string' && /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z$/.test(value) && Number.isFinite(Date.parse(value)) && new Date(value).toISOString().slice(0,19) === value.slice(0,19));
      const fail = () => { throw new Error('invalid_history'); };
      if (!payload || payload.schema !== 1 || !['ready','legacy_latest','corrupt','unsupported','unavailable'].includes(payload.status) || !Array.isArray(payload.periods) || payload.periods.length > 200) fail();
      const ids = new Set();
      const rows = payload.periods.map(row => {
        if (!row || typeof row.id !== 'string' || !/^[a-f0-9]{64}$/.test(row.id) || ids.has(row.id) || typeof row.camera_id !== 'string' || !(row.camera_id.length <= 255 && /^[a-z0-9_]+(?::[a-z0-9_]+)?$/.test(row.camera_id))) fail();
        ids.add(row.id);
        if (row.generation !== null && (!Number.isSafeInteger(row.generation) || row.generation < 0)) fail();
        for (const field of ['started_at','ended_at','planned_ends_at','observed_at']) if (!date(row[field])) fail();
        if (!phases.includes(row.phase) || !['manual','schedule','unknown'].includes(row.source) || typeof row.verified_restore !== 'boolean' || row.evidence_scope !== 'transition_intent') fail();
        for (const field of ['reason','end_reason']) if (row[field] !== null && !reasons.includes(row[field])) fail();
        const elapsed = row.started_at && row.ended_at ? (Date.parse(row.ended_at)-Date.parse(row.started_at))/1000 : null;
        if ((elapsed !== null && elapsed < 0) || (elapsed === null ? row.duration_seconds !== null : typeof row.duration_seconds !== 'number' || !Number.isFinite(row.duration_seconds) || Math.abs(row.duration_seconds-elapsed) > .001) || (row.verified_restore && (!row.ended_at || row.phase !== 'active' || row.end_reason === 'manual_override'))) fail();
        const channels = field => {
          if (!Array.isArray(row[field]) || row[field].length > 256) fail();
          return Object.freeze(row[field].map(item => {
            if (!item || typeof item.target !== 'string' || !/^(switch|camera)\.[a-z0-9_]{1,255}$/.test(item.target) || !(field === 'channels' ? knownChannels : ['unknown']).includes(item.channel) || !outcomes.includes(item.pause_outcome) || !outcomes.includes(item.restore_outcome) || !states.includes(item.observed_state)) fail();
            if (item.restore_expected !== undefined && typeof item.restore_expected !== 'boolean') fail();
            const seen = item.outcomes_seen || [];
            if (!Array.isArray(seen) || seen.length > outcomes.length || seen.some(value => !outcomes.includes(value))) fail();
            return Object.freeze({ channel:item.channel, target:item.target, pause_outcome:item.pause_outcome,
              restore_outcome:item.restore_outcome, observed_state:item.observed_state, restore_expected:item.restore_expected === true, outcomes_seen:Object.freeze([...seen]) });
          }));
        };
        const projectedChannels = channels('channels'); const projectedUnknown = channels('unknown_channels');
        if (row.verified_restore) {
          const all = [...projectedChannels,...projectedUnknown];
          if (!all.length || !all.some(item=>item.restore_expected) || new Set(all.map(item => item.target)).size !== all.length) fail();
          const category = target => target.startsWith('camera.') ? 'camera_control' :
            Object.entries({'_audio_detection':'sound_detection','_audio':'sound_detection','_recordings':'recording','_snapshots':'snapshots','_detect':'detection','_motion':'motion','_enabled':'camera_control'}).find(([suffix])=>target.endsWith(suffix))?.[1] || 'unknown';
          for (const item of all) {
            if (item.channel !== category(item.target)) fail();
            if (!item.restore_expected) continue;
            if (item.target.startsWith('switch.')) {
              if (!item.target.startsWith(`switch.${row.camera_id}_`) || !['active','preexisting_off'].includes(item.restore_outcome) || item.observed_state !== (item.restore_outcome==='preexisting_off'?'off':'on')) fail();
            } else if (item.target !== `camera.${row.camera_id}` || item.restore_outcome !== 'active' || !['on','idle','streaming','recording'].includes(item.observed_state)) fail();
          }
        }
        return Object.freeze({ id:row.id,camera_id:row.camera_id,generation:row.generation,started_at:row.started_at,
          ended_at:row.ended_at,planned_ends_at:row.planned_ends_at,observed_at:row.observed_at,
          duration_seconds:row.duration_seconds,phase:row.phase,source:row.source,reason:row.reason,
          end_reason:row.end_reason,verified_restore:row.verified_restore,channels:projectedChannels,
          unknown_channels:projectedUnknown,evidence_scope:row.evidence_scope });
      });
      const durability = ['confirmed','loaded','not_written','not_loaded','save_failed','capture_failed'].includes(payload.durability) ? payload.durability : 'not_loaded';
      if (['corrupt','unsupported','unavailable'].includes(payload.status) && rows.length) fail();
      return { rows:Object.freeze(rows), info:Object.freeze({status:payload.status,durability}) };
    }
    _periodStrings() {
      return this._lang === 'pl' ? {
        expected:'Do przywrócenia', yes:'Tak', no:'Nie', title:'Historia okresów', timeline:'Oś zdarzeń', data:'Dane', refresh:'Odczytaj historię', cancel:'Odrzuć odczyt',
        hint:'Kiedy prywatność się zaczęła i skończyła. Historia pokazuje, co zrobiło narzędzie, a nie czy obraz był niewidoczny przez cały czas.',
        limitation:'Wyłączenie kamery we Frigate nie zawsze wyłącza obraz w innych miejscach. Wyłączenie detekcji dźwięku nie wyłącza mikrofonu.',
        idle:'Naciśnij „Odczytaj historię”, aby zobaczyć zapisane okresy.',loading:'Odczyt historii…',discarded:'Poprzedni wynik jest nieaktualny. Odczytaj historię ponownie.',
        timeout:'Odczyt trwa zbyt długo. Spróbuj ponownie za chwilę.',
        error:'Nie udało się odczytać historii. Spróbuj ponownie.',offline:'Połączenie jest niedostępne.',unknown:'Nieznany',open:'Trwa albo koniec jest nieznany',
        start:'Początek',end:'Koniec',planned:'Planowany koniec',duration:'Czas trwania (s)',
        reason:'Powód zakończenia',source:'Źródło',generation:'Numer pauzy',restore:'Potwierdzono powrót do stanu sprzed prywatności',
        noRestore:'Nie potwierdzono powrotu do stanu sprzed prywatności',previous:'Poprzednie',next:'Następne',page:'Strona',rows:'okresów',empty:'Brak zapisanych okresów w zakresie.',
        selected:'Szczegóły wybranego okresu',channels:'Funkcje kamery',unknownChannels:'Inne funkcje',pause:'Pauza',resume:'Wznowienie',observed:'Odczytany stan',seen:'Zapisane wyniki',
        retained:'Zapisanych jest najwyżej 200 okresów z ostatnich 30 dni.',zone:'Strefa czasowa',legacy:'Dane ze starszej wersji: tylko ostatni okres każdej kamery. Części dat może brakować.',
        storage:'Zapis',status:'Stan historii',ready:'Dostępna',corrupt:'Zapis jest uszkodzony, dane zachowano',unsupported:'Nieobsługiwana wersja zapisu, dane zachowano',unavailable:'Niedostępna',
        confirmed:'Zapisano',loaded:'Odczytano z dysku',not_written:'Nie potwierdzono zapisu',not_loaded:'Nie wczytano',save_failed:'Zapis się nie udał; widać ostatni zapisany stan',capture_failed:'Nie udało się zapisać historii',
        detection:'Detekcja',recording:'Nagrywanie',snapshots:'Zdjęcia',sound_detection:'Detekcja dźwięku',motion:'Ruch',camera_control:'Sterowanie kamerą',
      } : {
        expected:'To be restored', yes:'Yes', no:'No', title:'Period history',timeline:'Event timeline',data:'Data',refresh:'Read history',cancel:'Discard read',
        hint:'When privacy started and ended. The history shows what this tool did, not whether the picture was hidden the whole time.',
        limitation:'Turning a camera off in Frigate does not always turn off its picture elsewhere. Turning sound detection off does not turn off the microphone.',
        idle:'Choose "Read history" to see the recorded periods.',loading:'Reading history…',discarded:'The previous result is out of date. Read the history again.',
        timeout:'Reading takes too long. Try again in a moment.',error:'The history could not be read. Try again.',offline:'Connection unavailable.',
        unknown:'Unknown',open:'Still on, or the end is unknown',start:'Start',end:'End',planned:'Planned end',duration:'Duration (s)',
        reason:'End reason',source:'Source',generation:'Pause number',restore:'Return to the state before privacy confirmed',noRestore:'Return to the state before privacy not confirmed',
        previous:'Previous',next:'Next',page:'Page',rows:'periods',empty:'No recorded periods in this range.',selected:'Selected period details',
        channels:'Camera functions',unknownChannels:'Other functions',pause:'Pause',resume:'Resume',observed:'State read',seen:'Recorded results',
        retained:'At most 200 periods from the last 30 days are kept.',zone:'Time zone',legacy:'Data from an older version: only the latest period of each camera. Some dates may be missing.',
        storage:'Saving',status:'History status',ready:'Available',corrupt:'The saved history is damaged, data kept',unsupported:'Unsupported version of the saved history, data kept',unavailable:'Unavailable',
        confirmed:'Saved',loaded:'Read from disk',not_written:'Saving not confirmed',not_loaded:'Not loaded',save_failed:'Saving failed; the last saved state is shown',capture_failed:'The history could not be saved',
        detection:'Detection',recording:'Recording',snapshots:'Snapshots',sound_detection:'Sound detection',motion:'Motion',camera_control:'Camera control',
      };
    }
    _periodTime(value) { return this._formatUi().pointLabel(value)||this._periodStrings().unknown; }
    _periodText(value) {
      const labels = {
        unknown:['Unknown','Nieznany'], manual:['Manual','Ręczne'], schedule:['Schedule','Harmonogram'],
        pausing:['Pausing','Wstrzymywanie'], resuming:['Resuming','Wznawianie'], partial:['Partial','Częściowo'], error:['Error','Błąd'],
        pending:['Pending','Oczekuje'], missing:['Not present','Brak kanału'], unavailable:['Unavailable','Niedostępny'],
        preexisting_off:['Already off before pause','Wyłączony przed pauzą'], paused:['Paused','Wstrzymany'], active:['Restored','Przywrócony'],
        service_failed:['Command failed','Błąd polecenia'], readback_failed:['Not confirmed','Nie potwierdzono'], failed:['Failed','Niepowodzenie'],
        repaused:['Paused again','Ponownie wstrzymany'], re_pause_readback_failed:['Pausing again not confirmed','Nie potwierdzono ponownej pauzy'],
        re_pause_cancelled:['Pause cancelled','Ponowna pauza anulowana'], re_pause_service_failed:['Pause command failed','Błąd polecenia ponownej pauzy'],
        on:['On','Włączony'], off:['Off','Wyłączony'], idle:['Idle','Gotowy'], streaming:['Streaming','Transmisja obrazu'], recording:['Recording','Nagrywanie'],
        pause_incomplete:['Pause incomplete','Pauza niepełna'], manual_override:['Manual intervention','Ręczna zmiana'], admin_request:['Administrator request','Żądanie administratora'],
        schedule_window_ended:['Schedule ended','Koniec harmonogramu'], manual_deadline_elapsed:['Duration elapsed','Upłynął wybrany czas'],
        restart_recovery:['Restart recovery','Odzyskiwanie po restarcie'], restart_during_pause:['Restart during pause','Restart podczas pauzy'],
        recovery_targets_missing:['Recovery targets missing','Brak celów odzyskiwania'], switch_unavailable:['Switch unavailable','Przełącznik niedostępny'],
        resume_failed:['Restore failed','Przywrócenie nieudane'], resume_cancelled:['Restore cancelled','Przywrócenie anulowane'],
        state_persistence_failed:['State save failed','Błąd zapisu stanu'], invalid_persisted_targets:['Invalid saved targets','Nieprawidłowe zapisane cele'],
        invalid_persisted_state:['Invalid saved state','Nieprawidłowy zapisany stan'], recovery_pending:['Recovery pending','Oczekiwanie na odzyskanie'],
      };
      return labels[value]?.[this._lang === 'pl' ? 1 : 0] || this._periodStrings().unknown;
    }
    _periodCameraLabel(cameraId) {
      const current = this._cameras.find(camera => camera.camera_id === cameraId);
      return typeof current?.name === 'string' && current.name ? current.name : cameraId.replace(/_/g, ' ');
    }
    _periodResult(row) {
      return row.verified_restore ? 'success' : row.end_reason === 'manual_override' ? 'unconfirmed' :
        row.phase === 'error' ? 'error' : row.phase === 'partial' ? 'partial' : row.ended_at ? 'unconfirmed' : 'not_checked';
    }
    _buildHistoryTab() {
      const t = this._periodStrings(); const ui = createUiV3({language:this._lang});
      const count = this._periods.length; const pages = Math.max(1,Math.ceil(count/50));
      this._periodPage = Math.min(this._periodPage,pages-1);
      const rows = this._periods.slice(this._periodPage*50,this._periodPage*50+50);
      const unavailable = !this._periodAuthority();
      const info = this._periodInfo; const zone = this._formatUi().timeZone;
      const end = row => row.ended_at ? this._periodTime(row.ended_at) : t.open;
      const selection = row => `<button type="button" class="period-select ${this._periodSelected===row.id?'selected':''}" data-period-select="${_esc(row.id)}" aria-pressed="${this._periodSelected===row.id}" title="${_esc(row.camera_id)}">${_esc(this._periodCameraLabel(row.camera_id))}</button>`;
      const timeline = `<ol class="period-timeline">${rows.map(row => `<li>${selection(row)}<div class="period-event"><span>${_esc(t.start)}</span><time datetime="${_esc(row.started_at||'')}">${_esc(this._periodTime(row.started_at))}</time><span>${_esc(t.end)}</span><span>${_esc(end(row))}</span></div>${ui.statusHtml(this._periodResult(row))}</li>`).join('')}</ol>`;
      const data = `<div class="period-table-wrap"><table class="period-table"><caption>${_esc(t.data)} · ${_esc(zone)} · UTC</caption><thead><tr><th>${_esc(this._t.cameras)}</th><th>${_esc(t.start)}</th><th>${_esc(t.end)}</th><th>${_esc(t.duration)}</th><th>${_esc(t.reason)}</th></tr></thead><tbody>${rows.map(row => `<tr><td data-label="${_esc(this._t.cameras)}">${selection(row)}</td><td data-label="${_esc(t.start)}">${_esc(this._periodTime(row.started_at))}</td><td data-label="${_esc(t.end)}">${_esc(end(row))}</td><td data-label="${_esc(t.duration)}">${_esc(row.duration_seconds ?? t.unknown)}</td><td data-label="${_esc(t.reason)}">${_esc(this._periodText(row.end_reason))} ${ui.statusHtml(this._periodResult(row))}</td></tr>`).join('')}</tbody></table></div>`;
      const selected = this._periods.find(row => row.id === this._periodSelected);
      const evidence = (items,heading) => items.length ? `<div class="period-evidence"><h4>${_esc(heading)}</h4>${items.map(item => `<div><strong>${_esc(t[item.channel]||t.unknown)}</strong><code>${_esc(item.target)}</code><dl><dt>${_esc(t.expected)}</dt><dd>${_esc(item.restore_expected?t.yes:t.no)}</dd><dt>${_esc(t.pause)}</dt><dd>${_esc(this._periodText(item.pause_outcome))}</dd><dt>${_esc(t.resume)}</dt><dd>${_esc(this._periodText(item.restore_outcome))}</dd><dt>${_esc(t.observed)}</dt><dd>${_esc(this._periodText(item.observed_state))}</dd><dt>${_esc(t.seen)}</dt><dd>${_esc(item.outcomes_seen.map(value=>this._periodText(value)).join(', ')||t.unknown)}</dd></dl></div>`).join('')}</div>` : '';
      const detail = selected ? `<section class="period-detail" aria-label="${_esc(t.selected)}"><h3>${_esc(t.selected)} · ${_esc(selected.camera_id)}</h3>${ui.statusHtml(this._periodResult(selected))}<p>${_esc(selected.verified_restore?t.restore:t.noRestore)}</p><dl>${[[t.start,this._periodTime(selected.started_at)],[t.end,end(selected)],[t.planned,this._periodTime(selected.planned_ends_at)],[t.duration,selected.duration_seconds??t.unknown],[t.reason,this._periodText(selected.end_reason)],[this._t.reason,this._periodText(selected.reason)],[t.source,this._periodText(selected.source)],[t.generation,selected.generation??t.unknown]].map(([key,value])=>`<dt>${_esc(key)}</dt><dd>${_esc(value)}</dd>`).join('')}</dl><p class="helper">UTC: ${_esc(selected.started_at||t.unknown)} → ${_esc(selected.ended_at||t.unknown)}</p>${evidence(selected.channels,t.channels)}${evidence(selected.unknown_channels,t.unknownChannels)}</section>` : '';
      return `<section class="history-panel section"><style>${ui.css}</style><div class="section-head"><h3>${_esc(t.title)}</h3></div><p class="helper">${_esc(t.hint)}</p><div class="period-toolbar"><label>${_esc(this._lang==='pl'?'Zakres czasu':'Time range')}<select data-period-range aria-label="${_esc(t.title)}"><option value="7" ${this._periodDays===7?'selected':''}>7 ${this._lang==='pl'?'dni':'days'}</option><option value="30" ${this._periodDays===30?'selected':''}>30 ${this._lang==='pl'?'dni':'days'}</option></select></label><button type="button" class="btn btn-primary" data-period-refresh ${unavailable||this._periodWire?'disabled':''}>${_esc(t.refresh)}</button>${this._periodWire?`<button type="button" class="btn btn-secondary" data-period-cancel>${_esc(t.cancel)}</button>`:''}</div><p class="helper" role="status">${_esc(unavailable?t.offline:this._periodState==='ready'?'':t[this._periodState]||t.idle)}</p>${info?`<p class="helper">${_esc(t.status)}: ${_esc(t[info.status]||info.status)} · ${_esc(t.storage)}: ${_esc(t[info.durability])}</p>${info.status==='legacy_latest'?`<p class="helper">${_esc(t.legacy)}</p>`:''}`:''}<p class="helper">${_esc(t.retained)} ${_esc(t.zone)}: ${_esc(zone)}.</p>${count?`<div class="period-toolbar" role="group" aria-label="${_esc(t.title)}">${[['timeline',t.timeline],['data',t.data]].map(([value,label])=>`<button type="button" class="btn btn-secondary" data-period-view="${value}" aria-pressed="${this._periodView===value}">${_esc(label)}</button>`).join('')}</div>${this._periodView==='data'?data:timeline}<nav class="period-pagination" aria-label="${_esc(t.page)}"><button type="button" class="btn btn-secondary" data-period-page="previous" ${this._periodPage===0?'disabled':''}>${_esc(t.previous)}</button><span>${_esc(t.page)} ${this._periodPage+1}/${pages} · ${count} ${_esc(t.rows)}</span><button type="button" class="btn btn-secondary" data-period-page="next" ${this._periodPage>=pages-1?'disabled':''}>${_esc(t.next)}</button></nav>${detail}`:info&&['ready','legacy_latest'].includes(info.status)?`<div class="empty">${_esc(t.empty)}</div>`:''}<p class="helper">${_esc(t.limitation)}</p></section>`;
    }
    _attachPeriodEvents() {
      const root = this.shadowRoot;
      root.querySelector('[data-period-refresh]')?.addEventListener('click',()=>this._refreshPeriods());
      root.querySelector('[data-period-cancel]')?.addEventListener('click',()=>{this._invalidatePeriods('discarded');this._updateUI();});
      root.querySelector('[data-period-range]')?.addEventListener('change',event=>this._setPeriodRange(event.target.value));
      root.querySelectorAll('[data-period-view]').forEach(button=>button.addEventListener('click',()=>{this._periodView=button.dataset.periodView;this._updateUI();}));
      root.querySelectorAll('[data-period-select]').forEach(button=>button.addEventListener('click',()=>{this._periodSelected=button.dataset.periodSelect;this._updateUI();}));
      root.querySelectorAll('[data-period-page]').forEach(button=>button.addEventListener('click',()=>{this._periodPage+=button.dataset.periodPage==='next'?1:-1;this._updateUI();}));
    }

    _buildInfoTab() { const t=this._t; return `<div class="section"><div class="section-head"><h3>${_esc(t.architecture)}</h3></div><p class="helper">${_esc(t.architectureText)}</p></div>`; }
    _actionExample() {
      const kind = this._actionKind || 'button_pause'; const resume = kind.includes('resume');
      if (!resume && !this._selectedScopeSupported()) return this._lang==='pl'?'# Wybrany zakres jest niedostępny dla wybranych kamer. Zmień zakres lub kamery.':'# The selected scope is unavailable for the selected cameras. Change the scope or cameras.';
      const action = `ha_frigate_privacy.${resume ? 'resume_camera' : 'pause_camera'}`;
      const cameras = this._selectedCameraIds();
      const lines = [...(cameras?.length ? [`camera: ${JSON.stringify(cameras)}`] : []), ...(resume ? [] : [`stream_type: ${this._pauseStreamType}`, `duration_minutes: ${Math.max(1, Math.min(1440, Number(this._customMinutes) || 30))}`])];
      const data = lines.length ? `\n    data:\n${lines.map((line)=>'      '+line).join('\n')}` : '';
      if (kind.startsWith('button')) return `type: button\nname: Frigate Privacy ${resume?'Resume':'Pause'}\nicon: mdi:shield-lock-outline\ntap_action:\n  action: perform-action\n  perform_action: ${action}${lines.length ? `\n  data:\n${lines.map((line)=>'    '+line).join('\n')}` : ''}`;
      if (kind.startsWith('script')) return `alias: Frigate Privacy ${resume?'Resume':'Pause'}\nsequence:\n  - action: ${action}${data}\nmode: single`;
      if (kind === 'scene') return `# Helper: input_boolean.frigate_privacy\n# Set this helper on/off in your HA scene.\n# Trust this automation in Frigate Privacy options.\nalias: Frigate Privacy scene bridge\ntriggers:\n  - trigger: state\n    entity_id: input_boolean.frigate_privacy\n    to: ["on", "off"]\nactions:\n  - choose:\n      - conditions: "{{ trigger.to_state.state == 'on' }}"\n        sequence:\n          - action: ha_frigate_privacy.pause_camera${lines.length ? `\n            data:\n${lines.map((line)=>'              '+line).join('\n')}` : ''}\n    default:\n      - action: ha_frigate_privacy.resume_camera${cameras?.length ? `\n        data:\n          camera: ${JSON.stringify(cameras)}` : ''}\nmode: single`;
      return `# Add your physical-button or other trigger in the HA editor.\n# Add this automation to Frigate Privacy trusted actions.\n- action: ${action}${lines.length ? `\n  data:\n${lines.map((line)=>'    '+line).join('\n')}` : ''}`;
    }
    _buildHouseholdAdmin() {
      const pl=this._lang==='pl',on=this._householdOption===true;
      return `<div class="section" data-household-admin><div class="section-head"><h3>${pl?'Domownicy':'Household members'}</h3></div><label class="check-row"><input type="checkbox" data-household-toggle ${on?'checked':''} ${this._calls.size?'disabled':''}> ${_esc(pl?'Domownik może włączać i wyłączać prywatność kamer':'Household members can turn camera privacy on and off')}</label><p class="helper">${_esc(pl?'Konta bez uprawnień administratora zobaczą w tej karcie listę kamer z przyciskami prywatności (pełny zakres, bez ustawień). Nie mogą zakończyć okna harmonogramu ani zmienić ustawień. Dziennik pokazuje, kto włączył prywatność.':'Accounts without administrator rights see a camera list with privacy buttons in this card (full scope, no settings). They cannot end a schedule window or change settings. The logbook shows who turned privacy on.')}</p></div>`;
    }
    _buildLiteralAdmin() {
      const pl=this._lang==='pl',on=this._literalOption===true;
      return `<div class="section" data-literal-admin><div class="section-head"><h3>${pl?'Hasła kamer':'Camera passwords'}</h3></div><p class="helper">${_esc(pl?'Zwykle nie trzeba tu nic zmieniać. Obraz jest odcinany i przywracany bezpośrednio w go2rtc (port 1984) i hasło nie trafia do logu. Gdy go2rtc nie odpowiada, obraz kamery z hasłem wpisanym wprost w konfigurację Frigate nie jest odcinany, bo jego przywrócenie zapisałoby hasło w logu Frigate. W instalacji Docker można zamiast hasła użyć zmiennej {FRIGATE_*}; w dodatku Home Assistant to nie działa.':'You usually do not need to change anything here. The picture is cut and brought back directly in go2rtc (port 1984), and no password goes to a log. When go2rtc does not respond, the picture of a camera whose password is written in the Frigate config is not cut, because bringing it back would write the password to the Frigate log. Docker installs can use a {FRIGATE_*} variable instead of the password; this does not work in the Home Assistant add-on.')}</p><label class="check-row"><input type="checkbox" data-literal-toggle ${on?'checked':''} ${this._calls.size?'disabled':''}> ${_esc(pl?'Odcinaj mimo to (hasło trafi do logu Frigate przy każdym wznowieniu)':'Cut anyway (the password goes to the Frigate log at every resume)')}</label></div>`;
    }
    async _setLiteral(enabled) {
      const pl=this._lang==='pl';
      try{await this._callIntegration('set_restream_literal',{enabled});this._literalOption=enabled;this._showToast(pl?'Zapisano':'Saved','success');}
      catch(error){if(error?.code==='unauthorized'){this._denyAccess();return;}this._showToast(this._safeError(error),'error');}
      this._lastStatePollAt=0;this._connectIntegration();
    }
    async _setHousehold(enabled) {
      const pl=this._lang==='pl';
      try{await this._callIntegration('set_household',{enabled});this._householdOption=enabled;this._showToast(pl?'Zapisano':'Saved','success');}
      catch(error){if(error?.code==='unauthorized'){this._denyAccess();return;}this._showToast(this._safeError(error),'error');}
      this._lastStatePollAt=0;this._connectIntegration();
    }
    _buildActionsTab() {
      const t=this._t,kind=this._actionKind||'button_pause';
      return `${this._buildHouseholdAdmin()}${this._buildLiteralAdmin()}${this._buildNotificationSetup()}<div class="section"><div class="section-head"><h3>${_esc(t.actions)}</h3></div><p>${_esc(t.actionHint)}</p><p class="helper" style="margin-top:12px">${_esc(t.trustHint)}</p><div class="action-links"><a href="/config/integrations/integration/ha_frigate_privacy">${_esc(this._lang==='pl'?'Ustaw zaufaną automatyzację':'Set up a trusted automation')}</a></div></div><div class="section"><label for="action-kind">${_esc(t.example)}</label><select id="action-kind" class="action-kind">${[['button_pause',t.buttonPause],['button_resume',t.buttonResume],['script_pause',t.scriptPause],['script_resume',t.scriptResume],['automation_pause',t.automationPause],['scene',t.sceneHelper]].map(([value,label])=>`<option value="${value}" ${kind===value?'selected':''}>${_esc(label)}</option>`).join('')}</select>${kind==='scene'?`<p class="helper">${_esc(t.sceneHint)}</p>`:''}<textarea class="action-example" aria-label="${_esc(t.example)}" readonly>${_esc(this._actionExample())}</textarea><button class="btn btn-secondary" data-action="copy-example" ${!kind.includes('resume')&&!this._selectedScopeSupported()?'disabled':''}>${_esc(t.copy)}</button><div class="action-links"><a href="/config/automation/dashboard">${_esc(t.automationPause)}</a><a href="/config/script/dashboard">${_esc(t.scriptPause)}</a><a href="/config/scene/dashboard">${_esc(t.sceneHelper)}</a></div></div>`;
    }
    _notificationStrings() {
      return this._lang==='pl'?{
        title:'Powiadomienia',homeAssistant:'Powiadomienia w Home Assistant',off:'Wyłączone — nie wybrano odbiorcy',unknown:'Zapisane ustawienia niepotwierdzone. Odśwież je po powrocie z Konfiguruj.',unavailable:'Zapisany odbiorca jest obecnie niedostępny. Wybierz innego w ustawieniach.',destination:'Zapisany odbiorca',events:'Zdarzenia',none:'Żadne — powiadomienia o zdarzeniach nie będą wysyłane',labels:{errors:'Błędy i częściowa prywatność',paused:'Pauza',resumed:'Przywrócenie',scheduled:'Początek i koniec harmonogramu'},
        steps:['Otwórz ustawienia powiadomień. Na stronie integracji wybierz Konfiguruj.','W polu Odbiorca wybierz powiadomienia w Home Assistant albo dostępny kanał lub urządzenie. Jeśli telefonu nie ma na liście, najpierw skonfiguruj jego powiadomienia w Home Assistant.','Wybierz zdarzenia i zapisz formularz. Wróć tutaj i odśwież zapisane ustawienia.','Kliknij Wyślij test, aby sprawdzić zapisany kanał.'],path:'Ustawienia → Urządzenia i usługi → Frigate Privacy → Konfiguruj',setup:'Ustaw powiadomienia',refresh:'Odśwież zapisane ustawienia',test:'Wyślij test',sending:'Wysyłanie…',independent:'Powiadomienia nie wymagają dodawania zaufanych automatyzacji.',ha_accepted:'Home Assistant przyjął test. Sprawdź wybrany kanał. To nie potwierdza doręczenia na telefon.',error:'Nie udało się wysłać testu przez Home Assistant. Sprawdź kanał w ustawieniach i spróbuj ponownie.',no_channel:'Nie ma dostępnego zapisanego kanału. Wybierz odbiorcę i zapisz ustawienia.',unconfirmed:'Wynik testu niepotwierdzony. Nie wysyłamy go ponownie automatycznie.'
      }:{
        title:'Notifications',homeAssistant:'Notifications in Home Assistant',off:'Off — no destination selected',unknown:'Saved settings unconfirmed. Refresh them after returning from Configure.',unavailable:'The saved destination is currently unavailable. Choose another in settings.',destination:'Saved destination',events:'Events',none:'None — event notifications will not be sent',labels:{errors:'Errors and partial privacy',paused:'Pause',resumed:'Restoration',scheduled:'Scheduled start and restoration'},
        steps:['Open notification settings. On the integration page, choose Configure.','Under Destination, choose notifications in Home Assistant or an available channel or device. If your phone is missing, set up its notifications in Home Assistant first.','Choose events and save the form. Return here and refresh the saved settings.','Choose Send test to check the saved destination.'],path:'Settings → Devices & services → Frigate Privacy → Configure',setup:'Set up notifications',refresh:'Refresh saved settings',test:'Send test',sending:'Sending…',independent:'Notifications do not require trusted automations.',ha_accepted:'Home Assistant accepted the test. Check the selected destination. This does not confirm delivery to a phone.',error:'Home Assistant could not send the test. Check the destination in settings and try again.',no_channel:'No saved destination is available. Choose a destination and save the settings.',unconfirmed:'Test result unconfirmed. We do not send it again automatically.'
      };
    }
    _buildNotificationSetup() {
      const t=this._notificationStrings(),n=this._notifications;
      const labels=n?Object.entries(t.labels).filter(([key])=>n.events[key]===true).map(([,label])=>label):[];
      const destinationName=n?.destination==='persistent_notification.create'?t.homeAssistant:n?.label;
      const status=!n?t.unknown:!n.destination?t.off:!n.available?t.unavailable:`${t.destination}: ${destinationName}`;
      const result=this._notificationResult&&Object.hasOwn(t,this._notificationResult)?t[this._notificationResult]:'';
      return `<section class="section" data-notification-setup><div class="section-head"><h3>${_esc(t.title)}</h3></div><p role="status" data-notification-saved>${_esc(status)}</p>${n?.destination?`<p>${_esc(t.events)}: ${_esc(labels.join(', ')||t.none)}</p>`:''}<details class="notification-help"><summary>${this._lang==='pl'?'Jak włączyć powiadomienia?':'How to enable notifications?'}</summary><ol class="notification-steps">${t.steps.map(step=>`<li>${_esc(step)}</li>`).join('')}</ol></details><p class="helper">${_esc(t.path)}</p><div class="notification-actions"><a class="btn btn-primary" href="/config/integrations/integration/ha_frigate_privacy">${_esc(t.setup)}</a><button type="button" class="btn btn-secondary" data-notification-refresh ${this._connectPromise?'disabled':''}>${_esc(t.refresh)}</button><button type="button" class="btn btn-secondary" data-notification-test ${!n?.destination||!n.available||this._notificationWire?'disabled':''}>${_esc(this._notificationWire?t.sending:t.test)}</button></div><p class="helper">${_esc(t.independent)}</p><p role="status" data-notification-result>${_esc(result)}</p></section>`;
    }
    async _testNotification() {
      if(this._notificationWire||!this._periodAuthority()||!this._notifications?.destination||!this._notifications.available)return;
      const epoch=this._notificationEpoch,hass=this._hass,connection=this._connection,user=this._userId,instance=this._instanceId;
      const current=()=>epoch===this._notificationEpoch&&connection===this._connection&&user===this._userId&&instance===this._instanceId&&this._hass?.user?.id===user&&this._hass?.connection===connection&&(this._hass?.config?.instance_id||null)===instance&&this._periodAuthority();
      let expired=false;this._notificationResult=null;
      const wire=Promise.resolve().then(()=>{if(!current())throw new Error('context_changed');return hass.callWS({type:'ha_frigate_privacy/test_notification'});});
      this._notificationWire=wire;
      this._notificationTimer=setTimeout(()=>{expired=true;if(current()){this._notificationResult='unconfirmed';this._updateUI();}},15000);
      this._updateUI();
      try {
        const result=await wire;
        if(current()&&!expired)this._notificationResult=['ha_accepted','error','no_channel'].includes(result?.status)?result.status:'unconfirmed';
      } catch(error) {
        if(current()){
          if(error?.code==='unauthorized'){this._denyAccess();return;}
          this._notificationResult='unconfirmed';
        }
      } finally {
        if(this._notificationWire===wire)this._notificationWire=null;
        if(epoch===this._notificationEpoch){if(this._notificationTimer)clearTimeout(this._notificationTimer);this._notificationTimer=null;}
        if(current())this._updateUI();
      }
    }
    _buildCompactTab() {
      const cameras=this._visibleCameras(),selected=cameras.find(camera=>camera.camera_id===this._compactCameraId)||cameras[0],pl=this._lang==='pl';
      this._compactCameraId=selected?.camera_id||null;
      return `${cameras.length>1?`<label>${pl?'Kamera':'Camera'}<select data-compact-camera>${cameras.map(camera=>`<option value="${_esc(camera.camera_id)}" ${camera===selected?'selected':''}>${_esc(camera.name)}</option>`).join('')}</select></label>`:''}<div class="camera-grid">${selected?this._cameraTile(selected):`<p>${_esc(this._t.noCameras)}</p>`}</div><button class="btn btn-secondary" data-open-full>${pl?'Pełne sterowanie i powiadomienia':'Full controls and notifications'}</button>`;
    }
    _buildHTML() {
      const t=this._t,gate=this._buildGate(),summary=this._phaseSummary(),title=this._config.title||'Frigate Privacy';
      // Without the title block the status pill keeps its place at the end of the header.
      const denied=this._householdDenied(),member=this._permissionDenied&&this._declaredAdmin===false;
      const subtitle=member?(this._lang==='pl'?'Prywatność kamer w domu':'Camera privacy at home'):t.subtitle;
      const showTitle=this._fpShowTitle(),pillStyle=showTitle?'':' style="margin-inline-start:auto"';
      const compact=this._config.compact&&!this._compactExpanded&&this._activeTab==='control';
      const navigation=`<select class="tab-picker" data-tab-picker aria-label="${_esc(this._lang==='pl'?'Sekcje karty':'Card sections')}" hidden>${this._visibleTabs().map(([id,label])=>`<option value="${id}" ${this._activeTab===id?'selected':''}>${_esc(label)}</option>`).join('')}</select><div class="tabs" role="tablist" aria-label="${_esc(this._lang==='pl'?'Sekcje karty':'Card sections')}">${this._visibleTabs().map(([id,label])=>`<button class="tab-btn ${this._activeTab===id?'active':''}" data-tab="${id}" role="tab" tabindex="${this._activeTab===id?0:-1}" aria-selected="${this._activeTab===id}">${_esc(label)}</button>`).join('')}</div>`;
      const content=this._activeTab==='control'?this._buildControlTab():this._activeTab==='schedule'?this._buildScheduleTab():this._activeTab==='state'?this._buildStateTab():this._activeTab==='history'?this._buildHistoryTab():this._activeTab==='actions'?this._buildActionsTab():this._buildInfoTab();
      const main=gate||(compact?this._buildCompactTab():`${this._config.compact?`<button class="btn btn-secondary" data-close-full>${this._lang==='pl'?'Wróć do kafelka':'Back to compact'}</button>`:''}${navigation}${this._buildIntroBanner()}${content}`);
      return `<style>${CSS}${createUiV3({language:this._lang}).css}${createCardUi().css}${FP_TAB_ROWS_CSS}</style><div class="card ${this._config.compact?'compact':''}">${this._layout?.show_header===false||denied&&!showTitle?'':`<div class="header"${showTitle?'':' style="padding-block:12px"'}>${showTitle?`<div class="brand"><div class="brand-mark"><ha-icon icon="mdi:shield-lock-outline"></ha-icon></div><div><h2>${_esc(title)}</h2><p class="subtitle">${_esc(subtitle)}</p></div></div>`:''}${denied?'':summary.camera?`<button type="button" class="status-pill ${_esc(summary.phase)}"${pillStyle} data-camera-summary="${_esc(summary.camera)}"><span class="status-dot" aria-hidden="true"></span>${_esc(summary.label)}</button>`:`<div class="status-pill ${_esc(summary.phase)}"${pillStyle}><span class="status-dot"></span>${_esc(this._integrationChecked?summary.label:t.connecting)}</div>`}</div>`}<div class="body">${gate?'':this._buildQuickAll()+this._buildHardStop()}${this._buildMutationResult()}${this._error&&!this._mutationOutcome?`<div class="notice error" style="margin-bottom:16px"><ha-icon icon="mdi:alert-circle-outline"></ha-icon><div><h3>${_esc(t.failed)}</h3><p>${_esc(this._error)}</p></div></div>`:''}${main}${this._buildDonateFooter()}${this._resumeDialog()}${this._hardStopDialog()}</div><div class="toast"></div></div>`;
    }
    _syncNavigation() {
      if (!this._navigationObserver && this.isConnected && typeof ResizeObserver === 'function') {
        this._navigationObserver = new ResizeObserver(() => this._syncNavigation()); this._navigationObserver.observe(this);
      }
      this._syncIntro();
      const root = this.shadowRoot, group = root.querySelector('.tabs'), picker = root.querySelector('[data-tab-picker]');
      if (!group || !picker) return;
      const width = this.getBoundingClientRect().width, compact = width > 0 && width < 280;
      const active = root.activeElement;
      picker.value = this._activeTab;
      if (compact) {
        picker.hidden = false;
        if (group.contains(active)) picker.focus({preventScroll:true});
        group.hidden = true;
      } else {
        group.hidden = false;
        if (active === picker) group.querySelector('[aria-selected="true"]')?.focus({preventScroll:true});
        picker.hidden = true;
      }
      if(!compact){
        const selected=group.querySelector('[aria-selected="true"]');
        if(selected){const left=selected.offsetLeft-group.offsetLeft,right=left+selected.offsetWidth;if(left<group.scrollLeft)group.scrollLeft=left;else if(right>group.scrollLeft+group.clientWidth)group.scrollLeft=right-group.clientWidth;}
      }
      if (this._pendingControlFocus?.anchor === active && root.activeElement !== active) this._pendingControlFocus.anchor = root.activeElement;
    }
    _focusControl(element) {
      if (element?.matches('[data-tab]') && element.closest('.tabs')?.hidden) element = this.shadowRoot.querySelector('[data-tab-picker]');
      if (element?.matches('[data-tab-picker]') && element.hidden) element = this.shadowRoot.querySelector('[data-tab][aria-selected="true"]');
      if (!element || element.disabled || element.closest('[hidden]')) return null;
      element.focus({preventScroll:true}); return element;
    }
    _syncControlDraft() {
      // Draft selection is presentation only. Keep active media and controls mounted.
      const root = this.shadowRoot;
      for (const tile of root.querySelectorAll('[data-camera]')) {
        const id = tile.dataset.camera;
        const selected = id === '__all__' ? this._selectedCameras.size === 0 : this._selectedCameras.has(id);
        tile.classList.toggle('selected', selected); tile.setAttribute('aria-pressed', String(selected));
        let check = tile.querySelector('.camera-check');
        if (selected && !check) { check = document.createElement('ha-icon'); check.className = 'camera-check'; check.setAttribute('icon','mdi:check-circle'); tile.append(check); }
        if (!selected && check) check.remove();
      }
      for (const button of root.querySelectorAll('[data-scope]')) {
        const selected = button.dataset.scope === this._pauseStreamType;
        button.classList.toggle('selected', selected); button.setAttribute('aria-checked', String(selected)); button.disabled=!this._selectedScopeSupported(button.dataset.scope);
      }
      for (const button of root.querySelectorAll('[data-quick-camera]')) { const cam=this._visibleCameras().find(c=>c.camera_id===button.dataset.quickCamera); button.disabled=!!(this._blocked([button.dataset.quickCamera],true)||!this._recoveryReady||this._hardStopBlocks()||!this._scopeSupported(cam,this._pauseStreamType)); }
      const combine=root.querySelector('[data-combine-label]'); if(combine)combine.hidden=!(this._combinedFeatures()&&this._combinedFeatures().every(scope=>this._selectedScopeSupported(scope)));
      const available=this._selectedScopeSupported(); const warning=root.querySelector('[data-scope-unavailable]'); if(warning)warning.hidden=available;
      const pause=root.querySelector('[data-action="pause-custom"]'); if(pause)pause.disabled=!!(this._blocked(this._selectedCameraIds(),true)||this._hardStopBlocks()||!available);
      const input = root.querySelector('.input-minutes'); if (input) input.value = String(this._customMinutes);
      this._lastHtml = this._buildHTML();
    }
    _updateUI() {
      try { return this._updateCardUI(); } finally { this._syncPanelToolbar(); }
    }
    _updateCardUI() {
      if (this._isSmall()) { if(this._previewCamera)this._closePreview(); this._renderSmall(); return; }
      if (this._renderedMode === 'small') { this._unbindSmall?.(); this._unbindSmall = null; this._lastSmallHtml = null; this._lastHtml = ''; }
      this._renderedMode = 'full';
      if (this._previewCamera && !this._previewAllowed(this._previewCamera)) this._closePreview();
      const html = this._buildHTML();
      if (html === this._lastHtml) { this._tickCountdowns(); this._syncPreview(); this._syncNavigation(); if (!this._busy) this._pendingControlFocus = null; return; }
      const active = this.shadowRoot.activeElement;
      const snapshot = this._pendingControlFocus && active === this._pendingControlFocus.anchor ? this._pendingControlFocus.snapshot : active ? {
        tag:active.tagName, id:active.id, classes:active.className,
        keys:[...active.attributes].filter(attr => attr.name.startsWith('data-')).map(attr => [attr.name,attr.value]),
        selection:['INPUT','TEXTAREA'].includes(active.tagName) ? {value:active.tagName === 'INPUT' ? active.value : null,start:active.selectionStart,end:active.selectionEnd,direction:active.selectionDirection} : null,
      } : null;
      this._pendingControlFocus = null;
      // Fresh ha-icon elements have no height until they render. The surface opts out of
      // scroll anchoring (overflow-anchor), or the page would creep on every refresh.
      this._lastHtml = html; let surface=this.shadowRoot.querySelector('[data-fp-surface]'); if(!surface){this.shadowRoot.innerHTML='<div data-fp-surface></div>';surface=this.shadowRoot.querySelector('[data-fp-surface]');} surface.innerHTML = html; this._attachEvents(); this._syncNavigation(); this._tickCountdowns(); this._syncPreview(); this._showResumeDialog(); this._showHardStopDialog();
      if (!snapshot) return;
      const next = [...this.shadowRoot.querySelectorAll('button,input,select,textarea,[tabindex]')].find(element => element.tagName === snapshot.tag && (snapshot.id ? element.id === snapshot.id : snapshot.keys.length ? snapshot.keys.every(([name,value]) => element.getAttribute(name) === value) : element.className === snapshot.classes));
      const restored = this._focusControl(next);
      if (restored) {
        if (snapshot.selection?.value != null) restored.value = snapshot.selection.value;
        if (snapshot.selection?.start != null) restored.setSelectionRange(snapshot.selection.start,snapshot.selection.end,snapshot.selection.direction);
        return;
      }
      const fallback = this._focusControl(this.shadowRoot.querySelector(snapshot.keys.some(([name]) => name === 'data-period-page') ? '[data-period-select]' : '[data-tab][aria-selected="true"]'));
      // A visible anchor retains keyboard intent through disabled controls. User focus moves cancel it.
      if (this._busy && fallback) this._pendingControlFocus = {snapshot,anchor:fallback};
    }

    _attachEvents() {
      this._attachPeriodEvents();
      const r=this.shadowRoot;
      r.querySelector('[data-open-full]')?.addEventListener('click',()=>{this._compactExpanded=true;this._updateUI();});
      r.querySelector('[data-close-full]')?.addEventListener('click',()=>{this._compactExpanded=false;this._activeTab='control';this._updateUI();});
      r.querySelector('[data-compact-camera]')?.addEventListener('change',event=>{this._compactCameraId=event.target.value;this._closePreview();this._updateUI();});

      r.querySelectorAll('[data-quick-camera]').forEach(button=>button.addEventListener('click',()=>this._quickPause(button.dataset.quickCamera,Number(button.dataset.quickMinutes))));
      r.querySelectorAll('[data-household-pause]').forEach(button=>button.addEventListener('click',()=>this._householdPress('household_pause',[button.dataset.householdPause])));
      r.querySelectorAll('[data-household-resume]').forEach(button=>button.addEventListener('click',()=>this._householdPress('household_resume',[button.dataset.householdResume])));
      r.querySelector('[data-household-pause-all]')?.addEventListener('click',()=>this._householdPress('household_pause',this._householdTargets('household_pause')));
      r.querySelector('[data-household-resume-all]')?.addEventListener('click',()=>this._householdPress('household_resume',this._householdTargets('household_resume')));
      r.querySelectorAll('.household button').forEach(button=>button.addEventListener('keydown',event=>{if(event.repeat&&(event.key==='Enter'||event.key===' '))event.preventDefault();}));
      r.querySelector('[data-household-toggle]')?.addEventListener('change',event=>this._setHousehold(event.target.checked));
      r.querySelector('[data-literal-toggle]')?.addEventListener('change',event=>this._setLiteral(event.target.checked));
      r.querySelectorAll('[data-schedule-camera],[data-schedule-group]').forEach(button=>button.addEventListener('click',()=>{const key=button.dataset.scheduleCamera!==undefined?'cameras':'camera_groups',value=button.dataset.scheduleCamera??button.dataset.scheduleGroup,list=Array.isArray(this._scheduleForm[key])?this._scheduleForm[key]:[];this._scheduleForm[key]=list.includes(value)?list.filter(item=>item!==value):[...list,value];this._updateUI();}));
      r.querySelectorAll('[data-quick-all-minutes]').forEach(button=>button.addEventListener('click',()=>this._quickPauseAll(Number(button.dataset.quickAllMinutes))));
      r.querySelector('[data-action="resume-all"]')?.addEventListener('click',()=>this._resume(this._quickAllPaused()));
      r.querySelectorAll('[data-extend-camera]').forEach(button=>button.addEventListener('click',()=>this._extendPrivacy(button.dataset.extendCamera)));
      r.querySelectorAll('[data-resume-camera]').forEach(button=>button.addEventListener('click',()=>this._resume([button.dataset.resumeCamera])));
      r.querySelectorAll('[data-camera-more]').forEach(button=>button.addEventListener('click',()=>{
        this._selectedCameras=new Set([button.dataset.cameraMore]);
        if(this._config.compact&&!this._compactExpanded){this._compactExpanded=true;this._activeTab='control';this._updateUI();}
        else this._syncControlDraft();
        const input=r.querySelector('.input-minutes');
        this._focusControl(input);
        // Sections needs a layout frame after expanding the card before revealing the field.
        requestAnimationFrame(()=>requestAnimationFrame(()=>{
          if(this.isConnected&&input?.isConnected)input.scrollIntoView?.({block:'center',behavior:'auto'});
        }));
      }));
      r.querySelectorAll('[data-duration]').forEach(button=>button.addEventListener('click',()=>{this._customMinutes=Number(button.dataset.duration);this._syncControlDraft();}));
      r.querySelector('[data-resume-cancel]')?.addEventListener('click',()=>this._cancelResume());
      r.querySelector('[data-resume-accept]')?.addEventListener('click',()=>this._acceptResume());
      r.querySelector('[data-resume-confirm]')?.addEventListener('cancel',event=>{event.preventDefault();this._cancelResume();});
      r.querySelectorAll('[data-hard-stop-minutes]').forEach(button=>button.addEventListener('click',()=>this._requestHardStop(Number(button.dataset.hardStopMinutes))));
      r.querySelector('[data-action="start-frigate"]')?.addEventListener('click',()=>this._startFrigate());
      r.querySelector('[data-hard-stop-cancel]')?.addEventListener('click',()=>this._cancelHardStop());
      r.querySelector('[data-hard-stop-accept]')?.addEventListener('click',()=>this._acceptHardStop());
      r.querySelector('[data-hard-stop-confirm]')?.addEventListener('cancel',event=>{event.preventDefault();this._cancelHardStop();});
      const helpKey=this._helpKey(),intro=r.querySelector('[data-intro]');
      intro?.querySelector('summary')?.addEventListener('click',()=>{
        if(!intro.isConnected||helpKey!==this._helpKey())return;
        this._helpOpen=!intro.open;
        if(!this._helpOpen)haToolsPersistence.save(helpKey,'closed');
        this._lastHtml=this._buildHTML();
      });
      intro?.addEventListener('toggle',event=>{if(!event.currentTarget.isConnected||helpKey!==this._helpKey()||event.currentTarget.open===this._introShouldOpen())return;this._helpOpen=event.currentTarget.open;if(!this._helpOpen)haToolsPersistence.save(helpKey,'closed');this._lastHtml=this._buildHTML();});
      r.querySelector('.tabs')?.addEventListener('keydown',event=>{
        if(!['ArrowLeft','ArrowRight','Home','End'].includes(event.key)||!event.target.matches('[data-tab]'))return;
        const buttons=[...r.querySelectorAll('[data-tab]')],index=buttons.indexOf(event.target),next=event.key==='Home'?0:event.key==='End'?buttons.length-1:(index+(event.key==='ArrowRight'?1:-1)+buttons.length)%buttons.length;
        event.preventDefault();const id=buttons[next].dataset.tab;this.setActiveTab(id);this._focusControl(r.querySelector(`[data-tab="${id}"]`));
      });
      this.shadowRoot.querySelector('[data-camera-summary]')?.addEventListener('click',event=>{
        const id=event.currentTarget.dataset.cameraSummary;this.setActiveTab('control');
        const camera=[...this.shadowRoot.querySelectorAll('[data-camera]')].find(node=>node.dataset.camera===id);
        camera?.scrollIntoView?.({block:'nearest',behavior:'smooth'});this._focusControl(camera);
      });
      this.shadowRoot.querySelector('[data-notification-refresh]')?.addEventListener('click',()=>{if(!this._connectPromise)this._connectIntegration();});
      this.shadowRoot.querySelector('[data-notification-test]')?.addEventListener('click',()=>this._testNotification());
      const root=this.shadowRoot;root.querySelector('[data-action="dismiss-intro"]')?.addEventListener('click',()=>this._dismissIntro());root.querySelector('[data-action="dismiss-support"]')?.addEventListener('click',()=>this._dismissSupport());root.querySelector('[data-action="retry"]')?.addEventListener('click',()=>this._connectIntegration());
      root.querySelector('.action-kind')?.addEventListener('change',(event)=>{this._actionKind=event.target.value;this._updateUI();});
      root.querySelector('[data-action="copy-example"]')?.addEventListener('click',async()=>{const field=root.querySelector('.action-example');try{await navigator.clipboard.writeText(field.value);this._showToast(this._t.copied,'success');}catch(_){field.focus();field.select();}});
      root.querySelectorAll('[data-tab]').forEach(button=>button.addEventListener('click',()=>this.setActiveTab(button.dataset.tab)));
      root.querySelector('[data-tab-picker]')?.addEventListener('change',event=>{this.setActiveTab(event.target.value);this._focusControl(root.querySelector('[data-tab-picker]'));});
      root.querySelectorAll('[data-camera]').forEach((card)=>{const toggle=()=>{const id=card.dataset.camera;if(id==='__all__')this._selectedCameras.clear();else if(this._selectedCameras.has(id))this._selectedCameras.delete(id);else this._selectedCameras.add(id);this._syncControlDraft();};card.addEventListener('click',toggle);card.addEventListener('keydown',(event)=>{if(event.key==='Enter'||event.key===' '){event.preventDefault();toggle();}});});
      root.querySelectorAll('[data-preview-camera]').forEach(button=>button.addEventListener('click',()=>this._togglePreview(button.dataset.previewCamera)));
      root.querySelector('[data-preview-audio]')?.addEventListener('click',()=>this._togglePreviewSound());
      root.querySelectorAll('[data-scope]').forEach((button)=>button.addEventListener('click',()=>{this._pauseStreamType=button.dataset.scope;haToolsPersistence.save('ha-frigate-privacy-pause-stream-type',this._pauseStreamType);this._syncControlDraft();}));
      root.querySelector('[data-combine-preview]')?.addEventListener('change',event=>{this._alsoPausePreview=event.target.checked;});
      root.querySelector('.input-minutes')?.addEventListener('change',(event)=>{this._customMinutes=Math.max(1,Math.min(1440,Number.parseInt(event.target.value,10)||30));this._syncControlDraft();});
      root.querySelector('[data-action="pause-custom"]')?.addEventListener('click',()=>this._pause());root.querySelector('[data-action="resume"]')?.addEventListener('click',()=>this._resume());
      root.querySelectorAll('[data-retry-camera]').forEach((button)=>button.addEventListener('click',()=>this._retryResume(button.dataset.retryCamera)));
      root.querySelectorAll('[data-schedule-edit]').forEach((button)=>button.addEventListener('click',()=>this._editSchedule(Number(button.dataset.scheduleEdit))));root.querySelectorAll('[data-schedule-delete]').forEach((button)=>button.addEventListener('click',()=>this._deleteSchedule(Number(button.dataset.scheduleDelete))));root.querySelectorAll('[data-schedule-toggle]').forEach((button)=>button.addEventListener('click',()=>this._toggleSchedule(Number(button.dataset.scheduleToggle))));
      root.querySelector('.input-label')?.addEventListener('input',(event)=>{this._scheduleForm.label=event.target.value;});root.querySelector('.input-start')?.addEventListener('change',(event)=>{const [hour,minute]=event.target.value.split(':').map(Number);this._scheduleForm.startHour=hour;this._scheduleForm.startMin=minute;this._syncScheduleValidity();});root.querySelector('.input-end')?.addEventListener('change',(event)=>{const [hour,minute]=event.target.value.split(':').map(Number);this._scheduleForm.endHour=hour;this._scheduleForm.endMin=minute;this._syncScheduleValidity();});
      root.querySelectorAll('[data-day]').forEach((button)=>button.addEventListener('click',()=>{const day=Number(button.dataset.day);const days=this._scheduleForm.days;this._scheduleForm.days=days.includes(day)?days.filter((item)=>item!==day):[...days,day].sort();this._updateUI();}));root.querySelector('[data-action="save-schedule"]')?.addEventListener('click',()=>this._saveScheduleFromForm());root.querySelector('[data-action="cancel-edit"]')?.addEventListener('click',()=>{this._editingScheduleIdx=null;this._scheduleForm=this._emptySchedule();this._updateUI();});
    }
    _showToast(message,kind) { const toast=this.shadowRoot.querySelector('.toast');if(!toast)return;toast.textContent=String(message||'');toast.className=`toast show ${kind==='error'?'error':''}`;if(this._toastTimer)clearTimeout(this._toastTimer);this._toastTimer=setTimeout(()=>{if(toast.isConnected)toast.className='toast';},2600); }
    setActiveTab(tabId) { if(this._visibleTabs().some(([id])=>id===tabId)){if(tabId!=='control')this._closePreview();this._activeTab=tabId;this._updateUI();} }
  }

  LAYOUT.registerCardOnce(window, 'ha-frigate-privacy', HaFrigatePrivacy, { type: 'ha-frigate-privacy', name: 'Frigate Privacy', description: 'Admin-only, integration-owned Frigate camera privacy controls', preview: false });
  // Visual editor: Home Assistant's own form with the shared layout schema.
  class HaFrigatePrivacyEditor extends HTMLElement {
    constructor(){super();this.attachShadow({mode:'open'});this._config={};}
    set hass(hass){this._hass=hass;this._render();}
    setConfig(config){this._config={...(config||{})};this._render();}
    connectedCallback(){this._render();}
    _language(){return String(this._hass?.language||navigator.language||'en').startsWith('pl')?'pl':'en';}
    // Defaults are shown as values so toggles and lists start in their real state;
    // mergeEditorValue removes them again, so saved YAML stays minimal.
    _formData(){
      let normalized={};try{normalized=LAYOUT.normalizeCardLayoutConfig(this._config,FP_LAYOUT);}catch(_){}
      const data={...this._config};
      for(const key of ['show_header','show_help','show_support','show_icon','show_name','show_state','appearance','accent','tabs','default_tab','quick_actions'])if(data[key]===undefined&&normalized[key]!==undefined)data[key]=normalized[key];
      for(const key of ['tap_target','hold_action','double_tap_action'])if(data[key]===undefined&&typeof normalized[key]==='string')data[key]=normalized[key];
      return data;
    }
    _render(){
      const language=this._language();
      let form=this.shadowRoot.querySelector('ha-form');
      if(!form){
        this.shadowRoot.innerHTML='<style>:host{display:block}</style>';
        form=document.createElement('ha-form');
        form.addEventListener('value-changed',event=>{
          event.stopPropagation();
          const config=LAYOUT.mergeEditorValue(this._config,event.detail?.value||{},FP_LAYOUT);
          this._config=config;this._render();
          this.dispatchEvent(new CustomEvent('config-changed',{detail:{config:{...config}},bubbles:true,composed:true}));
        });
        this.shadowRoot.append(form);
      }
      const labels={...LAYOUT.editorLabels(language),cameras:language==='pl'?'Kamery (puste = wszystkie)':'Cameras (empty = all)'};
      form.hass=this._hass;form.data=this._formData();form.schema=LAYOUT.editorSchema(FP_LAYOUT,{language,config:this._config});form.computeLabel=item=>labels[item.name]??item.name;
    }
  }
  LAYOUT.registerCardOnce(window, 'ha-frigate-privacy-editor', HaFrigatePrivacyEditor, null);
})();

