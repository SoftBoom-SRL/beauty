// I segni della cliente e dell'operatrice in agenda: lista nera, «Nuova»,
// operatrice «Richiesta» o «Assegnata», la nota della cliente accanto a quella
// interna. Senza i campi nuovi (visite di prima, server non ancora
// aggiornato) il blocco resta quello di sempre: nessun segno in più.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import {
  clientBlacklisted, clientNoteOf, groupOperatorMark, hasNote, historyRows, isBlacklisted, isNewClient, itemBlocks, noteTitle,
  operatorMark, operatorMarkMeta,
} from '../src/sections/agenda/lib.js';
import { find, installDom, loadComponent } from './grid-harness.mjs';

const { default: ItemBlock } = await loadComponent('apps/dashboard/src/sections/agenda/grid/ItemBlock.jsx');
const { default: WeekBlock } = await loadComponent('apps/dashboard/src/sections/agenda/grid/WeekBlock.jsx');

const t = (it) => it;
const items = [
  { id: 91, service_id: 1, service_name: 'Colore', operator_id: 1, duration_min: 60, soak_min: 0, order: 0, operator_requested: true },
  { id: 92, service_id: 2, service_name: 'Piega', operator_id: 1, duration_min: 30, soak_min: 0, order: 1, operator_requested: false },
];
const visit = (extra = {}) => ({ id: 9, status: 'confirmed', operator_id: 1, start: '2026-10-15T10:00:00+02:00', client: { id: 7, full_name: 'Maria Russo' }, note: '', items, ...extra });
const mark = (el, name) => find(el, (x) => x.props?.[name] !== undefined);
const draw = (appt, i = 0) => {
  const block = itemBlocks(appt)[i];
  return ItemBlock({ block, startMin: block.startMin, activeMin: block.activeMin, soakMin: 0, color: '#C9B8F2', t, lang: 'it', canWrite: true, onDown() {}, onResizeDown() {} });
};

test('lista nera e «Nuova» dalla forma del giorno e da quella della settimana', () => {
  assert.equal(isBlacklisted({ client: { blacklisted: true } }), true);
  assert.equal(isBlacklisted({ client_blacklisted: true }), true);
  assert.equal(isBlacklisted({ client: { full_name: 'X' } }), false);
  assert.equal(isBlacklisted(null), false);
  assert.equal(clientBlacklisted({ blacklisted: true }), true);
  assert.equal(clientBlacklisted({ blacklisted_at: '2026-11-02T10:00:00Z' }), true);
  assert.equal(clientBlacklisted({}), false);
  assert.equal(isNewClient({ client_is_new: true }), true);
  assert.equal(isNewClient({}), false, 'senza il campo nessun segno');
});

test('operatrice richiesta, assegnata o non si sa', () => {
  assert.equal(operatorMark({ operator_requested: true }), 'requested');
  assert.equal(operatorMark({ operator_requested: false }), 'assigned');
  assert.equal(operatorMark({ operator_requested: null }), null);
  assert.equal(operatorMark({}), null);
  assert.equal(operatorMarkMeta('requested', t).label, 'Richiesta');
  assert.equal(operatorMarkMeta('assigned', t).label, 'Assegnata');
  assert.equal(operatorMarkMeta(null, t), null);
  assert.equal(groupOperatorMark(items), 'requested');
  assert.equal(groupOperatorMark([items[1]]), 'assigned');
  assert.equal(groupOperatorMark([{}, { operator_requested: null }]), null);
});

test('la nota della cliente conta per il segno e si legge nel titolo', () => {
  assert.equal(hasNote({ client_note: 'Arrivo tardi' }), true);
  assert.equal(hasNote({ note: '', client_note: '  ' }), false);
  assert.equal(clientNoteOf({ client_note: '  Arrivo tardi ' }), 'Arrivo tardi');
  assert.equal(noteTitle({ note: 'Allergica' }, t), 'Allergica');
  assert.equal(noteTitle({ client_note: 'Arrivo tardi' }, t), 'Nota della cliente: Arrivo tardi');
  assert.equal(noteTitle({ note: 'Allergica', client_note: 'Arrivo tardi' }, t), 'Allergica\nNota della cliente: Arrivo tardi');
});

test('in giornata: i segni sul blocco, una volta per visita quelli della cliente', () => {
  installDom();
  const marked = visit({ client: { id: 7, full_name: 'Maria Russo', blacklisted: true }, client_is_new: true });
  const first = draw(marked, 0);
  assert.ok(mark(first, 'data-blacklist'));
  assert.ok(mark(first, 'data-new'));
  assert.equal(mark(first, 'data-op-mark').props['data-op-mark'], 'requested');
  const second = draw(marked, 1);
  assert.equal(mark(second, 'data-blacklist'), null, 'il secondo servizio no');
  assert.equal(mark(second, 'data-new'), null);
  assert.equal(mark(second, 'data-op-mark').props['data-op-mark'], 'assigned', 'l’operatrice è di ogni servizio');
});

test('in giornata: una visita di prima non ha segni nuovi', () => {
  installDom();
  const old = visit({ items: items.map(({ operator_requested, ...it }) => it) });
  const el = draw(old, 0);
  assert.equal(mark(el, 'data-blacklist'), null);
  assert.equal(mark(el, 'data-new'), null);
  assert.equal(mark(el, 'data-op-mark'), null);
});

test('in settimana: lista nera e «Nuova» sul primo pezzo', () => {
  installDom();
  const a = { id: 9, status: 'confirmed', client_name: 'Maria Russo', operator_id: 1, startMin: 600, endMin: 690, items, client_blacklisted: true, client_is_new: true };
  const drawW = (extra = {}) => WeekBlock({ a: { ...a, ...extra }, colorOf: () => '#C9B8F2', t, canWrite: true, left: 0, width: '100%' });
  assert.ok(mark(drawW(), 'data-blacklist'));
  assert.ok(mark(drawW(), 'data-new'));
  assert.equal(mark(drawW({ part: 2, parts: 2 }), 'data-blacklist'), null);
  assert.equal(mark(drawW({ client_blacklisted: undefined, client_is_new: undefined }), 'data-blacklist'), null);
});

test('storico: icona per tipo, chi o da dove', () => {
  const rows = historyRows([
    { id: 1, type: 'appointment.created', summary: 'Nuovo', actor_name: 'Sole', created_at: '2026-10-15T08:00:00Z', source: '' },
    { id: 2, type: 'appointment.moved', summary: 'Spostato', actor_name: '', created_at: '2026-10-15T09:00:00Z', source: 'treatwell' },
    { id: 3, type: 'deposit.paid', summary: 'Caparra', actor_name: '', created_at: '2026-10-15T09:30:00Z', source: '' },
    { id: 4, type: 'qualcosa.nuovo', summary: 'Altro', actor_name: '', created_at: '2026-10-15T10:00:00Z', source: 'yourang' },
  ], t);
  assert.deepEqual(rows.map((r) => [r.icon, r.who]), [
    ['plus', 'Sole'], ['drag', 'Gestionale esterno'], ['wallet', 'Automatico o cliente'], ['clock', 'Yourang'],
  ]);
  assert.deepEqual(historyRows(null, t), []);
});
