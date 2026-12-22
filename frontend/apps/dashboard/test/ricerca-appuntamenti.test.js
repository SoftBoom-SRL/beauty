// Ricerca degli appuntamenti dalla barra in alto (richiesta Discord
// 1571903891501744218, punto 20): scrivendo nome o telefono si vedono anche
// le visite delle clienti trovate, e un clic apre l'appuntamento in agenda.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { setSalonTz } from '@youty/shared';

import { apptIdOf, apptLink, hitDetail, hitWhen, shouldSearch } from '../src/shell/apptSearch.js';
import { installDom, loadComponent, mount, textOf, tick } from './grid-harness.mjs';

const { default: ApptSearchResults } = await loadComponent('apps/dashboard/src/shell/ApptSearchResults.jsx');

test('si cerca da 2 caratteri, spazi esclusi', () => {
  assert.equal(shouldSearch(''), false);
  assert.equal(shouldSearch(' a '), false);
  assert.equal(shouldSearch('an'), true);
  assert.equal(shouldSearch(null), false);
});

test("il deepLink porta l'id dell'appuntamento, e solo quello", () => {
  assert.equal(apptLink(42), 'appt:42');
  assert.equal(apptIdOf(apptLink(42)), 42);
  assert.equal(apptIdOf('group-booking'), null);
  assert.equal(apptIdOf(null), null);
  assert.equal(apptIdOf('appt:'), null);
});

test("giorno e ora sono quelli del salone, non del dispositivo", () => {
  setSalonTz('Europe/Rome');
  try {
    // 23:30 UTC del 18 novembre = 00:30 del 19 a Roma
    const when = hitWhen({ start: '2026-11-18T23:30:00Z' }, 'it');
    assert.match(when, /19 nov/);
    assert.match(when, /00:30$/);
  } finally {
    setSalonTz('Europe/Rome');
  }
});

test('il dettaglio dice la sede, nei saloni con più d’una (09-03 della revisione del 22/12/2026)', async () => {
  const salon = { locations: [{ id: 1, name: 'Prati' }, { id: 2, name: 'Africano' }], closed_locations: [] };
  const hit = { id: 7, start: '2026-11-18T09:30:00Z', client: { full_name: 'Sonia Ruggiero' }, services: ['Manicure'], operator_name: 'Sara Neri', location_id: 2 };
  installDom();
  globalThis.__api = { get: () => Promise.resolve([hit]) };
  const real = globalThis.setTimeout;
  globalThis.setTimeout = (fn) => { fn(); return 0; };       // l'attesa fra una lettera e l'altra
  const texts = [];
  try {
    for (const s of [salon, { locations: [salon.locations[1]] }]) {
      const m = mount(ApptSearchResults, { q: 'Sonia', onPick: () => {}, salon: s, t: (it) => it, lang: 'it' });
      await tick();
      texts.push(textOf(m.render()));
      m.unmount();
    }
  } finally { globalThis.setTimeout = real; }
  assert.match(texts[0], /Manicure · Sara Neri · Africano$/);
  assert.match(texts[1], /Manicure · Sara Neri$/);
});

test('il dettaglio elenca i servizi e poi l’operatrice', () => {
  assert.equal(hitDetail({ services: ['Manicure', 'Pedicure'], operator_name: 'Giulia Bianchi' }), 'Manicure · Pedicure · Giulia Bianchi');
  assert.equal(hitDetail({ services: [], operator_name: '' }), '');
});
