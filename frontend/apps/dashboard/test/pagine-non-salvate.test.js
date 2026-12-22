// Le pagine con modifiche non salvate: la scheda di un'operatrice, un'automazione,
// le impostazioni delle prenotazioni, l'abbinamento del collegamento esterno. Chi
// se ne va (freccia «indietro», un'altra riga, la barra laterale) prima perdeva
// tutto senza una domanda (11-08 della revisione del 22/12/2026). Le pagine sono
// quelle vere, e veri sono `setTab` e la guardia di ctx.jsx: la dashboard si monta
// accanto, e le pagine ne leggono il contesto. Il pannello della visita ha la sua
// prova in modali-non-salvato.test.js.
import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';

import { find, installDom, loadComponent, mount, spy, textOf } from './grid-harness.mjs';

const { DashboardProvider } = await loadComponent('apps/dashboard/src/ctx.jsx', { realCtx: true });
const page = (path, expand = []) => loadComponent(`apps/dashboard/src/sections/${path}`, { expand: ['UnsavedDialog', ...expand] }).then((m) => m.default);
const StaffPage = await page('staff/StaffPage.jsx');
const HrTab = await page('staff/HrTab.jsx');
const Builder = await page('automazioni/Builder.jsx');
const Automazioni = await page('automazioni/index.jsx');
const BookingsOptimPage = await page('impostazioni/BookingsOptimPage.jsx');
const TreatwellDrawer = await page('impostazioni/TreatwellDrawer.jsx');

const flush = async () => { for (let i = 0; i < 12; i++) await new Promise((r) => setImmediate(r)); };
const mounted = [];
afterEach(() => { while (mounted.length) mounted.pop().unmount(); globalThis.__session = null; });

/** La dashboard vera sulla sezione `tab`; `api` risponde prima dei valori di serie. */
async function dashboard(tab, api = {}, extra = {}) {
  installDom();
  document.visibilityState = 'hidden';      // niente stream né polling
  globalThis.__session = { user: { id: 1 }, is_owner: true };
  const calls = [];
  const answer = (method) => (url, body) => {
    if (method !== 'get') calls.push([method, url, body]);
    const own = api[`${method} ${url}`];
    if (own !== undefined) return typeof own === 'function' ? own(body) : Promise.resolve(own);
    if (url === '/api/core/salon') return Promise.resolve({ id: 1, name: 'Beauty', settings: { timezone: 'Europe/Rome' }, locations: [], closed_locations: [] });
    return Promise.resolve(method === 'get' ? [] : { ...body });
  };
  globalThis.__api = Object.fromEntries(['get', 'post', 'put', 'patch', 'del'].map((m) => [m, answer(m)]));
  const board = mount(DashboardProvider, { children: null });
  mounted.push(board);
  await flush();
  const ctx = () => board.render().props.value;
  ctx().setTab(tab);
  const fireToast = spy();
  globalThis.__dash = { ...ctx(), fireToast, session: { is_owner: true }, hasScope: () => true, ...extra };
  return { ctx, calls, fireToast };
}

/** Monta la pagina e dà i gesti che servono alle prove. */
async function open(Comp, props) {
  const m = mount(Comp, props);
  mounted.push(m);
  await flush();
  m.render();
  return {
    m,
    settle: async () => { await flush(); m.render(); await flush(); m.render(); },
    question: () => { m.render(); return find(m.tree, (el) => el.type?.name === 'DkConfirm' && el.props.open && el.props.title === 'Modifiche non salvate')?.props || null; },
    named: (name) => find(m.tree, (el) => el.type?.name === name),
    button: (text) => find(m.tree, (el) => el.type === 'button' && (el.props['aria-label'] === text || textOf(el) === text)),
  };
}

/* ---------------------------------------------------------------- operatrice */

const ANNA = {
  id: 8, first_name: 'Anna', last_name: 'Rossi', initials: 'AR', color: '#1A237E', role_title: '', location_id: null, user_id: null,
  service_ids: [], hourly_cost: null, cycle_weeks: 1, active: true, order: 1, shifts: [],
};
const TEAM = [{ id: 7, first_name: 'Vera', last_name: 'Tosi' }, { id: 8, first_name: 'Anna', last_name: 'Rossi' }];

async function staff(api = {}) {
  const env = await dashboard('staff', { 'get /api/staff/8': ANNA, 'put /api/staff/8': (body) => Promise.resolve(body), ...api }, { operators: TEAM });
  const onBack = spy(), onSwitch = spy();
  const p = await open(StaffPage, { id: 8, onBack, onSwitch });
  return {
    ...env, ...p, onBack, onSwitch,
    rename: (role) => { p.named('ProfileTab').props.setForm((f) => ({ ...f, role_title: role })); p.m.render(); },
    shifts: () => {
      p.named('SubTabs').props.onChange('turni');
      p.m.render();
      const pattern = p.named('ShiftPattern').props;
      pattern.setWeeks(pattern.weeks.map((w) => ({ days: w.days.map((d, i) => (i === 0 ? { hours: '9–19', brk: '' } : d)) })));
      p.m.render();
    },
    back: () => p.button('Torna all’elenco').props.onClick(),
  };
}

test('scheda dell’operatrice: senza modifiche si esce e basta', async () => {
  const s = await staff();
  s.back();
  assert.deepEqual([s.question(), s.onBack.calls.length], [null, 1]);
});

test('scheda dell’operatrice: la freccia «indietro» chiede dei turni e dell’anagrafica non salvati', async () => {
  const s = await staff();
  s.rename('Colorista');
  s.shifts();
  s.back();
  assert.equal(s.question().message, 'Nella scheda di Anna Rossi ci sono modifiche non salvate: anagrafica, turni.');
  assert.equal(s.onBack.calls.length, 0);
  s.question().onClose();                   // Esc: si resta, con le modifiche com'erano
  assert.equal(s.question(), null);
  s.back();
  s.question().onCancel();                  // «Esci senza salvare»
  assert.equal(s.onBack.calls.length, 1);
  assert.deepEqual(s.calls, []);
});

test('scheda dell’operatrice: «Salva» salva tutto e poi si va dove si stava andando', async () => {
  const s = await staff();
  s.rename('Colorista');
  s.button('Operatrice successiva').props.onClick();
  s.question().onConfirm();
  await s.settle();
  assert.deepEqual(s.calls, [['put', '/api/staff/8', { role_title: 'Colorista' }]]);
  assert.deepEqual(s.onSwitch.calls, [[7]]);
  assert.equal(s.question(), null);
});

test('scheda dell’operatrice: se non si riesce a salvare si resta, col perché', async () => {
  const s = await staff({ 'put /api/staff/8': () => Promise.reject(new globalThis.__ApiError(422, 'Ruolo non valido')) });
  s.rename('Colorista');
  s.back();
  s.question().onConfirm();
  await s.settle();
  assert.deepEqual([s.question(), s.onBack.calls.length], [null, 0]);
  assert.match(s.fireToast.calls.at(-1)[0].msg, /Ruolo non valido/);
});

test('scheda dell’operatrice: i turni che lasciano fuori una visita chiedono la loro conferma, poi si esce', async () => {
  const outside = '1 visita resta fuori dal nuovo orario';
  const s = await staff({
    'put /api/staff/8/shifts': (body) => (body.force ? Promise.resolve([]) : Promise.reject(new globalThis.__ApiError(409, outside))),
  });
  const conflict = () => find(s.m.tree, (el) => el.type?.name === 'DkConfirm' && el.props.title === 'Visite fuori dai turni nuovi').props;
  s.shifts();
  s.back();
  s.question().onConfirm();
  await s.settle();
  assert.deepEqual([s.question(), conflict().open, conflict().message], [null, true, outside], 'una domanda alla volta');
  conflict().onClose();                     // «Annulla»: si resta, coi turni da sistemare
  assert.deepEqual([s.question(), conflict().open, s.onBack.calls.length], [null, false, 0]);
  s.back();
  s.question().onConfirm();
  await s.settle();
  conflict().onConfirm();                   // «Salva comunque»
  await s.settle();
  assert.equal(s.calls.at(-1)[2].force, true);
  assert.equal(s.onBack.calls.length, 1);
});

test('dalla scheda alla barra laterale o a una cliente: si passa dalla stessa domanda', async () => {
  const s = await staff();
  s.rename('Colorista');
  s.ctx().setTab('agenda');
  assert.equal(s.ctx().tab, 'staff', 'prima si risponde');
  s.question().onClose();
  s.ctx().setTab('staff');                  // la sezione dov'è già: niente da chiedere
  assert.equal(s.question(), null);
  s.named('SubTabs').props.onChange('clienti');
  s.m.render();
  s.named('ServedClients').props.onOpen(5);
  assert.ok(s.question());
  assert.equal(s.ctx().selClient, null, 'la cliente non resta scelta per la prossima volta');
  s.question().onCancel();
  assert.deepEqual([s.ctx().tab, s.ctx().selClient], ['clienti', 5]);
});

test('scheda dell’operatrice: il contratto a metà resta cambiando linguetta, e «Salva» lo comprende', async () => {
  const s = await staff();
  s.named('SubTabs').props.onChange('hr');
  s.m.render();
  s.named('HrTab').props.onDraft(true);
  const save = spy(() => Promise.resolve(true));
  s.named('HrTab').props.saveRef.current = save;
  s.m.render();
  s.named('SubTabs').props.onChange('anagrafica');
  s.m.render();
  assert.ok(s.named('HrTab'), 'la linguetta HR resta montata, nascosta');
  assert.equal(find(s.m.tree, (el) => el.props?.hidden === true && find(el, (x) => x.type?.name === 'HrTab')) != null, true);
  s.back();
  assert.equal(s.question().message, 'Nella scheda di Anna Rossi ci sono modifiche non salvate: HR.');
  s.question().onConfirm();
  await flush();
  s.named('HrTab').props.onDraft(false);    // salvato, il modulo si chiude
  await s.settle();
  assert.deepEqual([save.calls.length, s.onBack.calls.length], [1, 1]);
});

test('HR: il contratto e il monte si dicono in scrittura solo se ci si è scritto, e si salvano da fuori', async () => {
  const summary = {
    allowance: { year: 2026, vacation_days: '26', permit_hours: '32', inherited: false }, vacation: { used_days: '0', residual_days: '26' },
    permits: { used_hours: '0', residual_hours: '32' }, sick: { days: 0, episodes: 0, work_days: 0 }, by_type: [], history: [], counted_on_shifts: true,
  };
  const contract = { id: 4, kind: 'permanent', start_date: '2026-01-01', end_date: null, weekly_hours: '40.00', level: '3', ccnl: '', gross_monthly_salary: null, note: '' };
  const env = await dashboard('staff', { 'get /api/staff/8/hr-summary': summary, 'get /api/staff/8/contracts': [contract] });
  const onDraft = spy(), saveRef = { current: null };
  const h = await open(HrTab, { operatorId: 8, onDraft, saveRef, t: (it) => it, lang: 'it', fireToast: env.fireToast });
  const writing = () => { h.m.render(); return onDraft.calls.at(-1)[0]; };
  assert.equal(writing(), false);
  const pencil = () => find(h.m.tree, (el) => el.props?.['aria-label'] === 'Modifica').props;
  pencil().onClick();
  assert.equal(writing(), false, 'aperto e basta');
  const level = () => find(find(h.m.tree, (el) => el.type === 'label' && textOf(el) === 'Livello'), (el) => el.type === 'input').props;
  level().onChange({ target: { value: '4' } });
  assert.equal(writing(), true);
  assert.equal(pencil().disabled, true, 'un altro contratto non prende il posto di questo');
  const saved = saveRef.current();
  await h.settle();
  assert.equal(await saved, true);
  assert.deepEqual(env.calls.map(([m, url, body]) => [m, url, body.level]), [['put', '/api/staff/8/contracts/4', '4']]);
  assert.equal(writing(), false);
});

/* --------------------------------------------------------------- automazioni */

const CATALOG = { events: [{ value: 'appointment_upcoming', label_it: 'Appuntamento in arrivo', label_en: 'Upcoming appointment' }], operators: [], fields: [] };
const rule = (id, name, extra = {}) => ({
  id, name, event: 'appointment_upcoming', offset_direction: 'before', offset_value: 1, offset_unit: 'days', send_time: '10:00:00',
  conditions: { op: 'and', rules: [{ cmp: 'gte', field: 'visits', value: 2 }] }, trigger_origin: 'yourang', active: true,
  template_name: '', template_language: '', template_parameters: [], ...extra,
});

async function builder(props, api = {}) {
  const env = await dashboard('automazioni', { 'get /api/automations/whatsapp-templates': { state: 'ok', templates: [], events: [], fields: [] }, ...api });
  const b = await open(Builder, { catalog: CATALOG, canWrite: true, onSaved: spy(), ...props });
  const name = () => find(b.m.tree, (el) => el.type === 'input' && el.props.placeholder === 'Nome automazione…').props;
  return { ...env, ...b, name, write: (value) => { name().onChange({ target: { value } }); b.m.render(); } };
}

test('automazione: passando altrove con la bozza cambiata si chiede; com’era all’inizio, no', async () => {
  const b = await builder({ rule: rule(1, 'Promemoria') });
  const go = spy();
  b.ctx().leavePage(go);
  assert.equal(go.calls.length, 1, 'niente da salvare');
  b.write('Promemoria del giorno prima');
  b.write('Promemoria');
  b.ctx().leavePage(go);
  assert.equal(go.calls.length, 2, 'rimessa com’era');
  b.write('Promemoria del giorno prima');
  b.ctx().leavePage(go);
  assert.equal(go.calls.length, 2);
  assert.equal(b.question().message, 'Le modifiche a «Promemoria» non sono ancora salvate.');
  b.question().onCancel();
  assert.deepEqual([go.calls.length, b.calls.length], [3, 0]);
});

test('automazione nuova: «Salva» nella domanda la crea e va; senza nome si resta', async () => {
  const created = rule(9, 'Benvenuta');
  const b = await builder({ rule: null }, { 'post /api/automations/': created });
  const go = spy();
  find(b.m.tree, (el) => el.type?.name === 'Toggle').props.onChange(false);
  b.m.render();
  b.ctx().leavePage(go);
  assert.equal(b.question().message, 'La nuova automazione non è ancora salvata.');
  b.question().onConfirm();
  await b.settle();
  assert.deepEqual([b.question(), go.calls.length], [null, 0]);
  assert.match(b.fireToast.calls.at(-1)[0].msg, /Dai un nome/);
  b.write('Benvenuta');
  b.ctx().leavePage(go);
  b.question().onConfirm();
  await b.settle();
  assert.deepEqual([b.m.props.onSaved.calls, go.calls.length], [[[created]], 1]);
});

test('automazione: salvata, la bozza riparte da lì; quello scritto durante il salvataggio resta da salvare', async () => {
  let answer;
  const b = await builder({ rule: rule(1, 'Promemoria') }, { 'put /api/automations/1': () => new Promise((r) => { answer = r; }) });
  b.write('Promemoria ');                   // il server toglie lo spazio in fondo
  b.button('Salva').props.onClick();
  await flush();
  answer(rule(1, 'Promemoria', { conditions: { op: 'and', rules: [{ field: 'visits', cmp: 'gte', value: 2 }] } }));
  await b.settle();
  const go = spy();
  b.ctx().leavePage(go);
  assert.deepEqual([b.name().value, go.calls.length], ['Promemoria', 1]);
  b.write('Promemoria 24h');
  b.button('Salva').props.onClick();
  await flush();
  b.m.render();
  b.write('Promemoria 48h');                // mentre la richiesta è in volo
  answer(rule(1, 'Promemoria 24h'));
  await b.settle();
  assert.equal(b.name().value, 'Promemoria 48h');
  b.ctx().leavePage(go);
  assert.equal(go.calls.length, 1, 'c’è ancora da salvare');
});

test('elenco delle automazioni: un’altra regola e «Nuova» passano dalla domanda', async () => {
  const env = await dashboard('automazioni', { 'get /api/automations/': [rule(1, 'Promemoria'), rule(2, 'Grazie')], 'get /api/automations/events-catalog': CATALOG });
  const s = await open(Automazioni, {});
  const shown = () => { s.m.render(); return s.named('Builder').props.rule?.id ?? 'new'; };
  const row = (name) => find(s.m.tree, (el) => el.props?.className === 'dk-row' && textOf(el).startsWith(name)).props;
  assert.equal(shown(), 1);
  let go = null;
  const free = env.ctx().guardPage((next) => { go = next; });       // la bozza aperta non è salvata
  row('Grazie').onClick();
  assert.equal(shown(), 1, 'prima si risponde');
  go();
  assert.equal(shown(), 2);
  go = null;
  row('Grazie').onClick();
  assert.equal(go, null, 'la regola già aperta non chiede');
  s.button('Nuova').props.onClick();
  assert.equal(shown(), 2);
  go();
  assert.equal(shown(), 'new');
  free();
  row('Promemoria').onClick();
  assert.equal(shown(), 1);
});

test('automazione nuova: se la rilettura cade, resta salvata e aperta: un secondo «Salva» non ne crea un’altra (11-10)', async () => {
  let down = false;
  const env = await dashboard('automazioni', {
    'get /api/automations/': () => (down ? Promise.reject(new globalThis.__ApiError(0, 'Errore di rete')) : Promise.resolve([rule(1, 'Promemoria')])),
    'get /api/automations/events-catalog': CATALOG,
  });
  const s = await open(Automazioni, {});
  s.button('Nuova').props.onClick();
  s.m.render();
  assert.equal(s.named('Builder').props.rule, null);
  down = true;
  s.named('Builder').props.onSaved(rule(9, 'Benvenuta'));
  await s.settle();
  assert.equal(s.named('Builder').props.rule?.id, 9);
  assert.ok(textOf(s.m.tree).includes('2 attive · 2 totali'));
  assert.match(env.fireToast.calls.at(-1)[0].msg, /Errore di rete/);
  // lo stesso per una rilettura dal feed live: l'elenco e la bozza restano
  globalThis.__useLive([]);
  await s.settle();
  assert.equal(s.named('Builder').props.rule?.id, 9);
});

/* -------------------------------------------------------------- impostazioni */

test('prenotazioni e ottimizzazione: la freccia chiede; «Salva» manda le impostazioni e poi esce', async () => {
  const env = await dashboard('impostazioni', { 'put /api/core/settings': {} }, { settings: { agenda_fill: 'free', slot_interval_min: 15 } });
  const onBack = spy();
  const p = await open(BookingsOptimPage, { onBack });
  const back = () => p.button('Torna alle impostazioni').props.onClick();
  back();
  assert.equal(onBack.calls.length, 1, 'niente di cambiato');
  find(p.m.tree, (el) => el.type?.name === 'DkSeg' && el.props.value === 'free').props.onChange('max_revenue');
  p.m.render();
  back();
  assert.ok(p.question());
  assert.equal(onBack.calls.length, 1);
  p.question().onConfirm();
  await p.settle();
  assert.deepEqual(env.calls.map(([m, url, body]) => [m, url, body.agenda_fill]), [['put', '/api/core/settings', 'max_revenue']]);
  assert.equal(onBack.calls.length, 2);
});

test('prenotazioni e ottimizzazione: anche la bozza di una regola deposito; se non passa si resta', async () => {
  await dashboard('impostazioni', { 'put /api/core/settings': {} }, { settings: {} });
  const onBack = spy();
  const p = await open(BookingsOptimPage, { onBack });
  let ok = false;
  const drafts = p.named('DepositRules').props.drafts.current;
  drafts.set(3, { dirty: true, save: async () => ok });
  p.button('Torna alle impostazioni').props.onClick();
  p.question().onConfirm();
  await p.settle();
  assert.deepEqual([p.question(), onBack.calls.length], [null, 0]);
  ok = true;
  p.button('Torna alle impostazioni').props.onClick();
  p.question().onConfirm();
  await p.settle();
  assert.equal(onBack.calls.length, 1);
});

test('collegamento esterno: cambiando sede con l’abbinamento non salvato si chiede, e «Salva» salva quello di prima', async () => {
  const status = (id) => ({
    connection_id: id, paired: true, catalog_received: true, writes_enabled: false, location_id: id, ops: { pending: 0, blocked: 0, failed: 0 },
    connections: [{ id: 1, location_id: 1, paired: true, primary: true }, { id: 2, location_id: 2, paired: true, primary: false }],
  });
  const mapping = { staff: [{ treatwell_id: 'a', name: 'Anna', operator_id: null }], services: [], operators: [{ id: 8, name: 'Anna Rossi' }], local_services: [] };
  const LOCATIONS = [{ id: 1, name: 'Prati' }, { id: 2, name: 'Africano' }];
  globalThis.fetch = () => Promise.reject(new Error('senza rete'));
  const env = await dashboard('impostazioni', {}, { locations: LOCATIONS });
  const asked = [];
  globalThis.__api.get = (url, opts) => {
    const id = opts?.params?.connection_id ?? 1;
    asked.push([url, id]);
    return Promise.resolve(/mapping/.test(url) ? mapping : /status/.test(url) ? status(id) : []);
  };
  globalThis.__api.put = (url, body) => { env.calls.push(['put', url, body]); return Promise.resolve({ ...mapping, staff: [{ ...mapping.staff[0], operator_id: 8 }] }); };
  const onClose = spy();
  const p = await open(TreatwellDrawer, { onClose });
  await p.settle();
  const location = (name) => find(p.m.tree, (el) => el.type === 'button' && textOf(el).startsWith(name) && el.props.className?.includes('dk-btn')).props;
  const pick = () => { find(p.m.tree, (el) => el.type?.name === 'DkDrop' && el.props.options.some((o) => o.label === 'Anna Rossi')).props.onChange(8); p.m.render(); };
  pick();
  p.named('DkDrawer').props.onClose();
  assert.ok(p.question(), 'anche chiudendo il pannello');
  p.question().onClose();
  assert.equal(onClose.calls.length, 0);
  location('Africano').onClick();
  assert.ok(p.question());
  asked.length = 0;
  p.question().onConfirm();
  await p.settle();
  assert.deepEqual(env.calls.map(([, , body]) => body.staff), [[{ treatwell_id: 'a', operator_id: 8 }]]);
  assert.ok(asked.some(([url, id]) => /status/.test(url) && id === 2), 'poi si passa all’altra sede');
});
