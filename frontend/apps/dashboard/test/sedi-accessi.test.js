// Profili sede, profilo Master e analisi per sede (wip/sedi-accessi).
// Chi ha sedi assegnate vede solo le sue nei selettori; chi entra in più saloni
// ha il selettore del salone; Analisi dati ha il filtro della sede e il
// confronto. Senza sedi assegnate e con un salone solo, tutto com'era.
import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';

import {
  canEditOperator, dashboardKey, defaultInviteLocations, hasManySalons, inviteLocationBody, isLocationLimited, locationParams,
  lostLocations, memberLocationsLabel, posLocationParams, siteCount, switchSalonBody, toggleMemberLocation, visibleLocations,
  withClosedLocations, withinMyLocations,
} from '../src/app/locationAccess.js';
import { compareRows, unassignedNote } from '../src/sections/insight/locationCompare.js';
import { find, findAll, installDom, loadComponent, mount, spy, textOf, tick } from './grid-harness.mjs';

const t = (it) => it;
const LOCS = [{ id: 1, name: 'Centro', is_default: true }, { id: 2, name: 'Nord' }, { id: 3, name: 'Sud' }];

test('le sedi visibili: tutte senza limiti (stesso array), le sue con le sedi assegnate', () => {
  assert.equal(visibleLocations(LOCS, null), LOCS);
  assert.equal(visibleLocations(LOCS, { location_ids: null }), LOCS);
  assert.equal(visibleLocations(LOCS, {}), LOCS, 'una sessione salvata prima delle sedi vale «tutte»');
  assert.deepEqual(visibleLocations(LOCS, { location_ids: [2] }).map((l) => l.id), [2]);
  assert.equal(visibleLocations(LOCS, { location_ids: [2], is_owner: true }), LOCS, 'il titolare vede sempre tutto');
});

test('il selettore del salone solo con più saloni, e il cambio chiude la sessione di partenza', () => {
  assert.equal(hasManySalons(null), false);
  assert.equal(hasManySalons({}), false, 'una sessione di prima: un salone');
  assert.equal(hasManySalons({ salons_count: 1 }), false);
  assert.equal(hasManySalons({ salons_count: 2 }), true);
  assert.deepEqual(switchSalonBody({ refresh: 'r1' }, 7), { salon_id: 7, refresh: 'r1' });
  assert.deepEqual(switchSalonBody({}, 7), { salon_id: 7 });
});

test('la dashboard riparte quando la sessione cambia salone, non a ogni rinnovo (rilievo 31)', () => {
  const centro = { user: { id: 7 }, salon: { id: 1 }, access: 'a1' };
  const renewed = { ...centro, access: 'a2', refresh: 'r2' };
  const mare = { user: { id: 7 }, salon: { id: 2 }, access: 'a3' };
  assert.equal(dashboardKey(centro), dashboardKey(renewed), 'un rinnovo dei token non la rimonta');
  assert.notEqual(dashboardKey(centro), dashboardKey(mare), 'lo stesso utente in un altro salone sì');
  assert.notEqual(dashboardKey(centro), dashboardKey({ user: { id: 8 }, salon: { id: 1 } }));
  assert.equal(dashboardKey({ user: { id: 7 } }), '7:', 'una sessione senza salone non rompe niente');
});

test('le sedi del membro: vuoto = tutte, l\'ultima non si toglie con un clic', () => {
  assert.deepEqual(toggleMemberLocation([], 2), [2]);
  assert.deepEqual(toggleMemberLocation(null, 2), [2]);
  assert.deepEqual(toggleMemberLocation([2], 1), [1, 2]);
  assert.deepEqual(toggleMemberLocation([1, 2], 1), [2]);
  const only = [2];
  assert.equal(toggleMemberLocation(only, 2), only, 'stessa lista: niente richiesta');
  assert.equal(memberLocationsLabel([], LOCS, t), 'Tutte le sedi');
  assert.equal(memberLocationsLabel([2, 3, 99], LOCS, t), 'Nord, Sud');
});

test('le sedi che chi guarda non vede si leggono «altra sede», non «Nessuna sede aperta»', () => {
  // la manager di Nord e Sud: Centro non è fra le sue, Mare (9) è sua ma chiusa
  const [, nord, sud] = LOCS;
  const label = (ids) => memberLocationsLabel(ids, [nord, sud], t, { location_ids: [2, 3, 9] });
  assert.equal(label([1]), 'Altra sede');
  assert.equal(label([1, 5]), 'Altre sedi');
  assert.equal(label([1, 2]), 'Nord, altra sede');
  assert.equal(label([9]), 'Nessuna sede aperta', 'la sua, chiusa');
  assert.equal(label([]), 'Tutte le sedi');
  assert.equal(memberLocationsLabel([7], LOCS, t, { is_owner: true, location_ids: null }), 'Nessuna sede aperta', 'il titolare le vede tutte');
});

test('chi è limitato tocca solo ciò che sta nelle sue sedi, mai «tutte» (rilievi 16 e 17)', () => {
  const limited = { location_ids: [2] };
  assert.equal(isLocationLimited(null), false);
  assert.equal(isLocationLimited({ location_ids: null }), false);
  assert.equal(isLocationLimited({ location_ids: [2], is_owner: true }), false, 'il titolare non è mai limitato');
  assert.equal(isLocationLimited(limited), true);
  // senza limiti, tutto come prima
  assert.equal(withinMyLocations({}, []), true);
  assert.equal(withinMyLocations({ location_ids: null }, [3]), true);
  assert.equal(canEditOperator({}, { location_id: null }), true);
  // limitata a Nord
  assert.equal(withinMyLocations(limited, [2]), true);
  assert.equal(withinMyLocations(limited, []), false, 'un membro con tutte le sedi non è suo');
  assert.equal(withinMyLocations(limited, null), false);
  assert.equal(withinMyLocations(limited, [2, 3]), false, 'Sud non è sua');
  assert.equal(canEditOperator(limited, { location_id: 2 }), true);
  assert.equal(canEditOperator(limited, { location_id: null }), false, 'chi gira su tutte le sedi');
  assert.equal(canEditOperator(limited, { location_id: 3 }), false);
});

test('le sedi di un invito: tutte come prima, quella dell\'operatrice, le sue per chi è limitata (rilievo 4)', () => {
  // senza scelta: tutte, e il corpo dell'invito è quello di prima
  assert.deepEqual(defaultInviteLocations({}, null, LOCS), []);
  assert.deepEqual(inviteLocationBody([]), {});
  assert.deepEqual(inviteLocationBody(null), {});
  assert.deepEqual(inviteLocationBody([2]), { location_ids: [2] });
  // l'operatrice di Nord: si propone Nord
  assert.deepEqual(defaultInviteLocations({}, { location_id: 2 }, LOCS), [2]);
  assert.deepEqual(defaultInviteLocations({}, { location_id: null }, LOCS), [], 'chi gira su tutte le sedi');
  assert.deepEqual(defaultInviteLocations({}, { location_id: 99 }, LOCS), [], 'una sede che non c\'è più');
  // chi è limitata: le sue, o quella dell'operatrice se è sua
  const limited = { location_ids: [3, 2] };
  assert.deepEqual(defaultInviteLocations(limited, null, LOCS), [2, 3]);
  assert.deepEqual(defaultInviteLocations(limited, { location_id: 3 }, LOCS), [3]);
  assert.deepEqual(defaultInviteLocations(limited, { location_id: 1 }, LOCS), [2, 3]);
});

test('i parametri della sede: niente con «tutte», e la vendita al banco solo con più sedi', () => {
  assert.deepEqual(locationParams(null), {});
  assert.deepEqual(locationParams(2), { location_id: 2 });
  assert.deepEqual(posLocationParams({ locations: [LOCS[0]] }, 1), {}, 'una sede sola: come prima');
  assert.deepEqual(posLocationParams({ locations: LOCS }, 2), { location_id: 2 });
  assert.deepEqual(posLocationParams({ locations: LOCS }, null), {});
  assert.deepEqual(posLocationParams(null, 2), {});
});

test('una sede chiusa si guarda nello storico e basta (08-01 della revisione del 22/12/2026)', () => {
  const mare = { id: 9, name: 'Mare', closed_at: '2026-12-22T10:00:00Z' };
  assert.equal(withClosedLocations(LOCS, [], t), LOCS, 'senza sedi chiuse, lo stesso array');
  assert.deepEqual(withClosedLocations(LOCS, [mare], t).map((l) => l.name), ['Centro', 'Nord', 'Sud', 'Mare (chiusa)']);
  // rimasta aperta solo Centro, i suoi incassi devono dire la sede: senza, comparirebbero anche nello storico di Mare
  const salon = { locations: [LOCS[0]], closed_locations: [mare] };
  assert.equal(siteCount(salon), 2);
  assert.deepEqual(posLocationParams(salon, 1), { location_id: 1 });
  // chi aveva Nord e Mare non si lascia con la sola Mare
  const both = [2, 9];
  assert.equal(toggleMemberLocation(both, 2, LOCS), both);
  assert.deepEqual(toggleMemberLocation([2, 3, 9], 2, LOCS), [3, 9]);
  assert.equal(memberLocationsLabel([2, 9], LOCS, t), 'Nord');
  assert.equal(memberLocationsLabel([9], LOCS, t), 'Nessuna sede aperta', 'mai «Tutte le sedi»');
  assert.deepEqual(compareRows({ locations: [{ location_id: 9, name: 'Mare', revenue: '5', closed: true }] })[0].closed, true);
});

test('confronto sedi: quota sul venduto della prima, e la nota sui dati senza sede', () => {
  const rows = compareRows({
    locations: [
      { location_id: 1, name: 'Centro', revenue: '200.00', cash_in: '180.00', sales_count: 4, avg_ticket: '50.00', appointments_count: 3, noshow_rate: 0.125, occupancy_pct: 40, new_clients: 2 },
      { location_id: 2, name: 'Nord', revenue: '50.00', cash_in: '50.00', sales_count: 1, avg_ticket: '50.00', appointments_count: 1, noshow_rate: 0, occupancy_pct: 10, new_clients: 0 },
    ],
  });
  assert.deepEqual(rows.map((r) => [r.name, r.share, r.best, r.noShowPct]), [['Centro', 100, true, 12.5], ['Nord', 25, false, 0]]);
  assert.deepEqual(compareRows({ locations: [{ location_id: 1, name: 'Vuota', revenue: '0' }] }).map((r) => [r.share, r.best]), [[0, false]]);
  const eur = (n) => '€' + Number(n).toFixed(2);
  assert.equal(unassignedNote({ revenue: '0', appointments_count: 0 }, eur, t), null);
  assert.equal(unassignedNote({ revenue: '10', appointments_count: 1 }, eur, t), 'Senza sede (contate in ogni riga): €10.00 di vendite e 1 visita.');
});

/* ---- le sedi nel pannello del team ---- */

const { default: TeamDrawer } = await loadComponent('apps/dashboard/src/sections/impostazioni/TeamDrawer.jsx', {
  stubs: ['DkDrawer.jsx', 'DrawerHead.jsx', 'DkConfirm.jsx'], expand: ['ShareLink', 'CopyField', 'InviteLocations'],
});
const mounted = [];
afterEach(() => { while (mounted.length) mounted.pop().unmount(); });

function drawer({ locations, session, linaLocations = [], operators = [], roles = [] }) {
  installDom();
  const calls = [];
  const members = [
    { id: 1, user: { id: 20, name: 'Sole', email: 'sole@x.it' }, role: null, is_owner: true, operator: null, location_ids: [] },
    { id: 2, user: { id: 21, name: 'Lina', email: 'lina@x.it' }, role: { id: 3, name: 'Front desk', scopes: ['agenda'] }, is_owner: false, operator: null, location_ids: linaLocations },
  ];
  globalThis.__api = {
    get: (url) => Promise.resolve(url.endsWith('/members') ? members : url.endsWith('/roles') ? roles : []),
    post: (url, body) => { calls.push(['POST', url, body]); return Promise.resolve({ ...members[1], location_ids: body.location_ids }); },
    put: spy(), del: spy(), patch: spy(),
  };
  globalThis.__dash = {
    t, lang: 'it', hasScope: () => true, fireToast: spy(), operators, reload: {}, locations,
    session: session || { is_owner: true, user: { id: 20 }, salon: { name: 'The Parlour' }, scopes: [] },
  };
  const m = mount(TeamDrawer, { onClose: spy(), onRoles: spy() });
  mounted.push(m);
  return { m, calls };
}

test('team: con una sede sola il selettore delle sedi non c\'è', async () => {
  const { m } = drawer({ locations: [LOCS[0]] });
  await tick(); await tick(); m.render();
  assert.equal(find(m.tree, (el) => el.props?.['data-member-locations'] !== undefined), null);
});

test('team: con più sedi il titolare limita un membro e lo riporta a tutte', async () => {
  const { m, calls } = drawer({ locations: LOCS });
  await tick(); await tick(); m.render();
  const rows = findAll(m.tree, (el) => el.props?.['data-member-locations'] !== undefined);
  assert.equal(rows.length, 1, 'il titolare non ha il selettore');
  assert.ok(textOf(rows[0]).includes('Tutte le sedi'));
  // Da «Tutte le sedi» un clic su una sede limita il membro a quella: si chiede prima.
  await find(rows[0], (el) => el.props?.['data-location'] === 2).props.onClick();
  m.render();
  assert.equal(calls.length, 0, 'niente salvato prima della conferma');
  const confirm = find(m.tree, (el) => el.props?.title === 'Limitare le sedi?');
  assert.equal(confirm.props.open, true);
  assert.equal(confirm.props.message, 'Lina vedrà solo Nord.');
  assert.match(confirm.props.detail, /Non vedrà più agenda, cassa e analisi di Centro, Sud\./);
  await confirm.props.onConfirm();
  assert.deepEqual(calls.at(-1), ['POST', '/api/auth/members/2/locations', { location_ids: [2] }]);
  m.render();
  const row = find(m.tree, (el) => el.props?.['data-member-locations'] !== undefined);
  await find(row, (el) => el.props?.['data-all-locations'] !== undefined).props.onClick();
  assert.deepEqual(calls.at(-1), ['POST', '/api/auth/members/2/locations', { location_ids: [] }]);
});

test('le sedi che un membro perde cambiando le sue', () => {
  const ids = (list) => list.map((l) => l.id);
  assert.deepEqual(ids(lostLocations([], [2], LOCS)), [1, 3]);       // da tutte a una
  assert.deepEqual(ids(lostLocations([1, 2], [2], LOCS)), [1]);      // ne toglie una
  assert.deepEqual(lostLocations([2], [2, 3], LOCS), []);            // ne aggiunge: nessuna conferma
  assert.deepEqual(lostLocations([2], [], LOCS), []);                // di nuovo tutte
  assert.deepEqual(lostLocations(null, [], LOCS), []);
});

const LIMITED = { is_owner: false, user: { id: 99 }, salon: { name: 'The Parlour' }, scopes: ['team', 'agenda'], location_ids: [2, 3] };

test('team: chi è limitato ad alcune sedi non dà «tutte le sedi» e non tocca chi le vede tutte (rilievo 16)', async () => {
  const { m } = drawer({ locations: [LOCS[1], LOCS[2]], session: LIMITED });
  await tick(); await tick(); m.render();
  const member = find(m.tree, (el) => el.props?.['data-member'] === 2);
  const row = find(member, (el) => el.props?.['data-member-locations'] !== undefined);
  // Lina vede tutte le sedi: la voce resta, per dirlo, ma spenta, come le altre
  assert.equal(find(row, (el) => el.props?.['data-all-locations'] !== undefined).props.disabled, true);
  assert.ok(findAll(row, (el) => el.props?.['data-location'] !== undefined).every((b) => b.props.disabled));
  assert.equal(find(member, (el) => el.type === 'select').props.disabled, true, 'nemmeno il ruolo');
});

test('team: chi è limitato gestisce chi sta nelle sue sedi, senza la voce «Tutte le sedi»', async () => {
  const { m } = drawer({ locations: [LOCS[1], LOCS[2]], session: LIMITED, linaLocations: [2] });
  await tick(); await tick(); m.render();
  const member = find(m.tree, (el) => el.props?.['data-member'] === 2);
  const row = find(member, (el) => el.props?.['data-member-locations'] !== undefined);
  assert.equal(find(row, (el) => el.props?.['data-all-locations'] !== undefined), null);
  assert.equal(find(row, (el) => el.props?.['data-location'] === 3).props.disabled, false);
  assert.equal(find(member, (el) => el.type === 'select').props.disabled, false);
});

/* ---- le sedi nell'invito (rilievo 4) ---- */

const ROLE = { id: 3, name: 'Front desk', scopes: ['agenda'] };

async function inviteWith(m, email, pickOperator) {
  await tick(); await tick(); m.render();
  find(m.tree, (el) => el.props?.['data-invite'] !== undefined).props.onClick();
  m.render();
  const form = () => find(m.tree, (el) => el.props?.['data-invite-form'] !== undefined);
  find(form(), (el) => el.type === 'input').props.onChange({ target: { value: email } });
  if (pickOperator) findAll(form(), (el) => el.type === 'select')[1].props.onChange({ target: { value: String(pickOperator) } });
  m.render();
  return form;
}

test('invito: con una sede sola niente scelta e il corpo di prima', async () => {
  const { m, calls } = drawer({ locations: [LOCS[0]], roles: [ROLE] });
  const form = await inviteWith(m, 'a@x.it');
  assert.equal(find(form(), (el) => el.props?.['data-invite-locations'] !== undefined), null);
  await find(form(), (el) => el.type === 'button' && textOf(el).includes('Invia invito')).props.onClick();
  assert.deepEqual(calls.at(-1), ['POST', '/api/auth/invitations', { email: 'a@x.it', role_id: 3, operator_id: null }]);
});

test('invito: il titolare sceglie le sedi, e con l\'operatrice di Nord si propone Nord', async () => {
  const operators = [{ id: 11, first_name: 'Mara', last_name: 'R', user_id: null, location_id: 2 }];
  const { m, calls } = drawer({ locations: LOCS, roles: [ROLE], operators });
  const form = await inviteWith(m, 'mara@x.it', 11);
  const pills = find(form(), (el) => el.props?.['data-invite-locations'] !== undefined);
  assert.ok(find(pills, (el) => el.props?.['data-invite-all-locations'] !== undefined), 'il titolare può dare tutte le sedi');
  await find(form(), (el) => el.type === 'button' && textOf(el).includes('Invia invito')).props.onClick();
  assert.deepEqual(calls.at(-1), ['POST', '/api/auth/invitations', { email: 'mara@x.it', role_id: 3, operator_id: 11, location_ids: [2] }]);
});

test('invito: chi è limitata invita nelle sue sedi, senza «Tutte le sedi»', async () => {
  const operators = [
    { id: 11, first_name: 'Mara', last_name: 'R', user_id: null, location_id: 2 },
    { id: 12, first_name: 'Lia', last_name: 'G', user_id: null, location_id: null },
  ];
  const { m, calls } = drawer({ locations: [LOCS[1], LOCS[2]], session: LIMITED, roles: [ROLE], operators });
  const form = await inviteWith(m, 'b@x.it');
  const choices = findAll(findAll(form(), (el) => el.type === 'select')[1], (el) => el.type === 'option').map((o) => o.props.value);
  assert.deepEqual(choices, ['', 11], 'chi gira su tutte le sedi la collega chi le vede tutte');
  const pills = find(form(), (el) => el.props?.['data-invite-locations'] !== undefined);
  assert.equal(find(pills, (el) => el.props?.['data-invite-all-locations'] !== undefined), null);
  find(pills, (el) => el.props?.['data-invite-location'] === 3).props.onClick();
  m.render();
  await find(form(), (el) => el.type === 'button' && textOf(el).includes('Invia invito')).props.onClick();
  assert.deepEqual(calls.at(-1), ['POST', '/api/auth/invitations', { email: 'b@x.it', role_id: 3, operator_id: null, location_ids: [2] }]);
});

const { default: LocationCompare } = await loadComponent('apps/dashboard/src/sections/insight/LocationCompare.jsx');

test('confronto sedi: le vendite senza sede si dicono prima della tabella', () => {
  // In fondo alla tabella la nota passava inosservata, e due sedi diverse
  // sembravano vendere uguale (le vendite al banco storiche sono in ogni riga).
  installDom();
  const data = {
    locations: [{ location_id: 1, name: 'Centro', revenue: '900' }, { location_id: 2, name: 'Nord', revenue: '850' }],
    unassigned: { revenue: '800', sales_count: 40, appointments_count: 0 },
  };
  const m = mount(LocationCompare, { data, loading: false, eur: (n) => '€' + n, t, onPick: spy() });
  mounted.push(m);
  const card = find(m.tree, (el) => el.props?.['data-location-compare'] != null);
  const kids = [].concat(card.props.children).filter(Boolean);
  const noteAt = kids.findIndex((el) => el.props?.['data-unassigned-note'] != null);
  const tableAt = kids.findIndex((el) => find(el, (x) => x.type === 'table'));
  assert.ok(noteAt >= 0 && noteAt < tableAt, 'la nota sta sopra la tabella');
  assert.match(textOf(kids[noteAt]), /Senza sede \(contate in ogni riga\): €800 di vendite\./);
});
