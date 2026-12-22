// Automazioni: una modifica arrivata mentre si lavora nel costruttore non butta
// via la bozza. Caccia ai bug del 22/09/2026: 15-13 (e 15-07 per il rinomina).
// In fondo il campo «Copia» dell'URL del webhook (controls.jsx vero, montato
// con test/grid-harness.mjs).
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { canPrecede, impossibleTiming, timingPhrase } from '../src/sections/automazioni/catalog.js';
import { mergeRuleDraft } from '../src/sections/automazioni/draft.js';
import { find, findAll, installDom, loadComponent, mount, spy, textOf } from './grid-harness.mjs';

const { DkCopyField } = await loadComponent('apps/dashboard/src/sections/automazioni/controls.jsx');
const { default: Builder } = await loadComponent('apps/dashboard/src/sections/automazioni/Builder.jsx');
const { default: MessageCard } = await loadComponent('apps/dashboard/src/sections/automazioni/MessageCard.jsx');
const { default: Automazioni } = await loadComponent('apps/dashboard/src/sections/automazioni/index.jsx');

/** Il costruttore, o la sezione, con le risposte finte dell'API. */
async function section(t, Component, props, api = {}) {
  installDom();
  globalThis.__dash = {
    t: (it) => it, lang: 'it', fireToast: spy(), hasScope: () => true, clientCategories: [], settings: {},
    session: { is_owner: true }, reload: spy(), leavePage: (go) => go(),
  };
  globalThis.__api = { get: async (url) => api[url] ?? { state: 'not_connected', templates: [], events: [], fields: [] } };
  const m = mount(Component, props);
  t.after(() => m.unmount());
  for (let i = 0; i < 8; i++) await new Promise((r) => setImmediate(r));
  m.render();
  return m;
}

const base = {
  name: 'Promemoria 24h', event: 'appointment_upcoming', offset_direction: 'before', offset_value: 24,
  offset_unit: 'hours', send_time: null, join: 'and',
  conds: [{ id: 'c1', field: 'reliability', cmp: 'gte', value: 60 }],
  trigger_origin: 'yourang', active: true,
};

test('la frase dice anche l’orario fisso (05-02 della revisione del 22/12/2026)', () => {
  const before = { offset_direction: 'before', offset_value: 1, offset_unit: 'days', send_time: '10:00:00' };
  assert.equal(timingPhrase(before, 'it'), '1 giorno prima, alle 10:00');
  assert.equal(timingPhrase(before, 'en'), '1 day before, at 10:00');
  assert.equal(timingPhrase({ ...before, send_time: null }, 'it'), '1 giorno prima');
  assert.equal(timingPhrase({ ...before, offset_value: 0 }, 'it'), 'Alle 10:00');
  assert.equal(timingPhrase({ ...before, offset_value: 0, send_time: null }, 'it'), 'Subito');
});

test('«prima» solo di un evento con una data già nota (11-16 della revisione del 22/12/2026)', () => {
  const catalog = { dated_events: ['appointment_upcoming', 'birthday'] };
  const rule = { event: 'appointment_created', offset_direction: 'before', offset_value: 1, offset_unit: 'days' };
  assert.deepEqual(['appointment_upcoming', 'birthday', 'appointment_created', 'visit_completed'].map((e) => canPrecede(catalog, e)), [true, true, false, false]);
  assert.equal(impossibleTiming(catalog, rule), true);
  assert.equal(impossibleTiming(catalog, { ...rule, event: 'birthday' }), false);
  assert.equal(impossibleTiming(catalog, { ...rule, offset_direction: 'after' }), false);
  assert.equal(impossibleTiming(catalog, { ...rule, offset_value: 0 }), false);
  // un server che ancora non manda l'elenco: come prima, si sceglie liberamente
  assert.equal(canPrecede({}, 'appointment_created'), true);
});

const item = (value, label) => ({ value, label_it: label, label_en: label });
const CATALOG = {
  events: [item('appointment_upcoming', 'Appuntamento in arrivo'), item('appointment_created', 'Appuntamento creato')],
  operators: [], fields: [], dated_events: ['appointment_upcoming'],
};
const saved = (id, name, event) => ({
  id, name, event, offset_direction: 'before', offset_value: 1, offset_unit: 'days', send_time: '10:00:00',
  conditions: {}, trigger_origin: 'yourang', active: true,
});

test('costruttore: la direzione segue l’evento, e una regola salvata prima si segnala (11-16)', async (t) => {
  const open = async (rule) => {
    const m = await section(t, Builder, { rule, catalog: CATALOG, canWrite: true, onSaved: spy() });
    const named = (name, ok = () => true) => find(m.tree, (el) => el.type?.name === name && ok(el.props)).props;
    const direction = () => named('DkSeg', (p) => p.options[0].value === 'before');
    const state = () => [direction().value, !!direction().options[0].disabled, textOf(m.tree).includes('Così non parte')];
    return { m, state, direction, pick: (event) => { named('DkEventMenu').onChange(event); m.render(); } };
  };
  const b = await open(saved(1, 'Promemoria', 'appointment_upcoming'));
  assert.deepEqual(b.state(), ['before', false, false]);
  b.pick('appointment_created');
  assert.deepEqual(b.state(), ['after', true, false]);
  assert.ok(textOf(b.m.tree).includes('1 giorno dopo, alle 10:00'));
  b.pick('appointment_upcoming');
  assert.deepEqual(b.state(), ['before', false, false]);
  b.direction().onChange('after');
  b.pick('appointment_upcoming');       // lo stesso evento: la direzione scelta resta
  assert.deepEqual(b.state(), ['after', false, false]);
  // salvata prima della correzione: si vede com'è, e che così non va
  const old = await open(saved(2, 'Conferma', 'appointment_created'));
  assert.deepEqual(old.state(), ['before', true, true]);
  old.direction().onChange('after');
  old.m.render();
  assert.deepEqual(old.state(), ['after', true, false]);
});

test('elenco: la regola che non può partire lo dice (11-16)', async (t) => {
  const m = await section(t, Automazioni, {}, {
    '/api/automations/': [saved(1, 'Promemoria', 'appointment_upcoming'), saved(2, 'Conferma', 'appointment_created')],
    '/api/automations/events-catalog': CATALOG,
  });
  const rows = findAll(m.tree, (el) => el.props?.className === 'dk-row').map(textOf);
  assert.deepEqual(rows.map((r) => r.includes('da correggere')), [false, true]);
});

test('15-13: mettere in pausa dalla lista non cancella filtri e anticipo non salvati', () => {
  // nel costruttore: anticipo portato a 48 h e un filtro in più (non salvati)
  const cur = { ...base, offset_value: 48, conds: [...base.conds, { id: 'c2', field: 'visits', cmp: 'gte', value: 2 }] };
  // intanto l'interruttore della lista mette in pausa la stessa regola
  const fresh = { ...base, active: false, conds: [{ id: 'r9', field: 'reliability', cmp: 'gte', value: 60 }] };
  const { draft, conflicts } = mergeRuleDraft(cur, base, fresh);
  assert.deepEqual(conflicts, []);
  assert.equal(draft.active, false);          // il gesto della lista vale
  assert.equal(draft.offset_value, 48);       // le mie modifiche restano
  assert.equal(draft.conds.length, 2);
});

test('15-07: il rinomina dell’etichetta riscritto dal server arriva nelle condizioni non toccate', () => {
  const b = { ...base, conds: [{ id: 'c1', field: 'categories', cmp: 'contains', value: 'A rischio' }] };
  const fresh = { ...b, conds: [{ id: 'r1', field: 'categories', cmp: 'contains', value: 'Da seguire' }] };
  const { draft, conflicts } = mergeRuleDraft({ ...b, name: 'Richiamo' }, b, fresh);
  assert.deepEqual(conflicts, []);
  assert.equal(draft.conds[0].value, 'Da seguire');
  assert.equal(draft.name, 'Richiamo');
});

test('lo stesso campo cambiato qui e altrove resta il mio ed è segnalato', () => {
  const { draft, conflicts } = mergeRuleDraft({ ...base, offset_value: 48 }, base, { ...base, offset_value: 12 });
  assert.equal(draft.offset_value, 48);
  assert.deepEqual(conflicts, ['offset_value']);
});

test('condizioni uguali: si tengono le righe della bozza (key stabili)', () => {
  const fresh = { ...base, conds: [{ id: 'r5', field: 'reliability', cmp: 'gte', value: 60 }] };
  const { draft } = mergeRuleDraft(base, base, fresh);
  assert.equal(draft.conds, base.conds);
});

test('«Copia» dell\'URL del webhook: «URL copiato» solo se la copia riesce, altrimenti lo si dice (voce 47)', async () => {
  installDom();
  const clipboard = (writeText) => Object.defineProperty(globalThis, 'navigator', { value: { clipboard: { writeText } }, configurable: true, writable: true });
  const URL = 'https://api.youty.it/api/automations/hooks/abc';
  const written = [];
  for (const [t, ko] of [
    [(it) => it, 'Copia non riuscita: seleziona l’URL e copialo a mano'],
    [(it, en) => en, 'Copy failed: select the URL and copy it by hand'],
  ]) {
    const fireToast = spy();
    globalThis.__dash = { fireToast };
    // il toast di successo lo dà il costruttore (Builder.jsx) con onCopy
    const onCopy = spy();
    const m = mount(DkCopyField, { value: URL, onCopy, t });
    try {
      const copy = () => findAll(m.tree, (el) => el.type === 'button')[0].props.onClick();
      clipboard(async (text) => { written.push(text); });
      await copy();
      assert.equal(onCopy.calls.length, 1);
      assert.deepEqual(fireToast.calls, []);
      // permesso negato: niente «URL copiato», ma l'errore
      clipboard(async () => { throw new Error('NotAllowedError'); });
      await copy();
      assert.equal(onCopy.calls.length, 1);
      assert.deepEqual(fireToast.calls, [[{ msg: ko, icon: 'alert' }]]);
    } finally { m.unmount(); }
  }
  assert.deepEqual(written, [URL, URL]);
});

// YR-1391: il messaggio è un modello approvato su Yourang; l'anteprima mette i
// valori d'esempio dei campi scelti al posto di {{1}}, {{2}}…
test('YR-1391: anteprima del modello WhatsApp con i campi scelti', async () => {
  const { renderTemplate, defaultTemplateFields } = await import('../src/sections/automazioni/catalog.js');
  const tpl = {
    body: 'Ciao {{1}}, ti aspettiamo il {{2}} alle {{ 3 }}.',
    parameters: [{ key: 'body:1' }, { key: 'body:2' }, { key: 'body:3' }, { key: 'button:0' }],
  };
  assert.deepEqual(defaultTemplateFields([{}, {}, {}]), ['first_name', 'date', 'time']);
  // il nome dato su Yourang vince sulla posizione: {{2}} «ora» è l'ora, non la data
  assert.deepEqual(defaultTemplateFields([{ label: 'nome' }, { label: 'ora' }]), ['first_name', 'time']);
  assert.equal(renderTemplate(tpl, ['first_name', 'date', 'time', 'salon']), 'Ciao Sofia, ti aspettiamo il 14/11/2026 alle 15:30.');
  assert.equal(renderTemplate(null, []), '');
});

test('anteprima e valori proposti anche per la sede e l’indirizzo (11-17 della revisione del 22/12/2026)', async () => {
  const { renderTemplate, defaultTemplateFields } = await import('../src/sections/automazioni/catalog.js');
  const parameters = ['nome', 'nome della sede', 'indirizzo'].map((label, i) => ({ key: `body:${i + 1}`, label }));
  const tpl = { body: 'Ciao {{1}}, ti aspettiamo in {{2}}, {{3}}.', parameters };
  const fields = defaultTemplateFields(parameters);
  assert.deepEqual(fields, ['first_name', 'location_name', 'location_address']);
  assert.equal(renderTemplate(tpl, fields), 'Ciao Sofia, ti aspettiamo in Centro, Via Roma 12, Milano.');
  // con una sede sola il server non li offre: si propone come prima
  assert.deepEqual(defaultTemplateFields(parameters, ['first_name', 'date', 'time', 'services', 'operator', 'salon', 'full_name']), ['first_name', 'first_name', 'time']);
  // un campo nuovo del server si vede col suo nome, un valore senza campo con «…»
  assert.equal(renderTemplate(tpl, ['first_name', 'cabin'], (f) => `[${f}]`), 'Ciao Sofia, ti aspettiamo in [cabin], ….');
});

test('il modello cambiato su Yourang: i valori che mancano si vedono e si aggiornano (nota dell’area 11)', () => {
  installDom();
  const fields = ['first_name', 'date', 'time', 'salon'].map((value) => ({ value, label_it: value, label_en: value }));
  const parameters = ['nome', 'data', 'ora'].map((label, i) => ({ key: `body:${i + 1}`, label }));
  const wa = { state: 'ok', events: ['appointment_upcoming'], fields, templates: [{ name: 'promemoria', language: 'it', body: 'Ciao {{1}}, {{2}} alle {{3}}', parameters }] };
  const onChange = spy();
  const card = (template_parameters) => mount(MessageCard, {
    wa, event: 'appointment_upcoming', canWrite: true, t: (it) => it, lang: 'it', onChange,
    value: { template_name: 'promemoria', template_language: 'it', template_parameters },
  });
  const menu = (m, i) => find(m.tree, (el) => el.type === 'select' && el.props['aria-label'] === `Valore ${i + 1}`);
  // salvato con due valori, quando il modello ne aveva due: il terzo menu mostrava «first_name»
  const m = card(['first_name', 'date']);
  assert.ok(textOf(m.tree).includes('Il modello è cambiato su Yourang'));
  assert.deepEqual([menu(m, 2).props.value, textOf(menu(m, 2)).startsWith('Scegli il valore…')], ['', true]);
  assert.equal(textOf(menu(m, 1)).includes('Scegli il valore…'), false);
  menu(m, 2).props.onChange({ target: { value: 'salon' } });
  assert.deepEqual(onChange.calls.at(-1)[0].template_parameters, ['first_name', 'date', 'salon']);
  find(m.tree, (el) => el.type === 'button' && textOf(el) === 'Aggiorna i valori').props.onClick();
  assert.deepEqual(onChange.calls.at(-1)[0].template_parameters, ['first_name', 'date', 'time']);
  // con meno valori di prima quelli in più si tolgono
  const longer = card(['first_name', 'date', 'time', 'salon']);
  find(longer.tree, (el) => el.type === 'button' && textOf(el) === 'Aggiorna i valori').props.onClick();
  assert.deepEqual(onChange.calls.at(-1)[0].template_parameters, ['first_name', 'date', 'time']);
  const right = card(['first_name', 'date', 'time']);
  assert.equal(textOf(right.tree).includes('Il modello è cambiato'), false);
  for (const x of [m, longer, right]) x.unmount();
});
