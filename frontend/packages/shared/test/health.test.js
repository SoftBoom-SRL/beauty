// La dichiarazione di salute mentre la si scrive (src/health.js): le modifiche si
// contano sulla copia da cui si è partiti, e quello che arriva da altrove non si
// perde. 11-02 della revisione del 22/12/2026.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { healthBody, healthDraft, healthForm, rebaseHealth, writeHealth } from '../src/health.js';

const EMPTY = healthForm(null);
const saved = { allergies: 'Nichel', medications: 'Eutirox', pregnancy: 'no', updated_at: '2026-12-01T10:00:00.000Z' };

test('si mandano solo i campi cambiati, con la data della copia', () => {
  assert.equal(healthBody(healthDraft(saved)), null);
  assert.deepEqual(healthBody(writeHealth(healthDraft(saved), 'allergies', ' Nichel, lattice ')),
    { allergies: 'Nichel, lattice', expected_updated_at: saved.updated_at });
  // gli spazi non sono una modifica; svuotare un campo sì
  assert.equal(healthBody(writeHealth(healthDraft(saved), 'allergies', ' Nichel ')), null);
  assert.deepEqual(healthBody(writeHealth(healthDraft(saved), 'pregnancy', '')), { pregnancy: '', expected_updated_at: saved.updated_at });
  // nessuna dichiarazione: lo si dice, così il server si accorge se nel frattempo ne è nata una
  assert.deepEqual(healthBody(writeHealth(healthDraft(null), 'notes', 'Ok')), { notes: 'Ok', expected_updated_at: null });
});

test('chi firma manda la data anche senza cambiare niente', () => {
  assert.deepEqual(healthBody(healthDraft(saved), { always: true }), { expected_updated_at: saved.updated_at });
  assert.deepEqual(healthBody(healthDraft(null), { always: true }), { expected_updated_at: null });
});

test('11-02: l’allergia dichiarata altrove entra nella bozza aperta, e non si cancella salvando', () => {
  const mine = writeHealth(healthDraft({ ...EMPTY, updated_at: null }), 'medications', 'Eutirox');
  const latex = { ...EMPTY, allergies: 'Lattice', updated_at: '2026-12-22T09:00:00.000Z' };
  const draft = rebaseHealth(mine, latex);
  assert.deepEqual([draft.form.allergies, draft.form.medications, draft.theirs, draft.news], ['Lattice', 'Eutirox', {}, ['allergies']]);
  assert.deepEqual(healthBody(draft), { medications: 'Eutirox', expected_updated_at: latex.updated_at });
});

test('lo stesso campo scritto da tutti e due: resta il proprio, e si legge anche l’altro', () => {
  const mine = writeHealth(healthDraft(saved), 'allergies', 'Nichel e acetone');
  const first = rebaseHealth(mine, { ...saved, allergies: 'Nichel, lattice', updated_at: '2026-12-22T09:00:00.000Z' });
  assert.equal(first.form.allergies, 'Nichel e acetone');
  assert.deepEqual(first.theirs, { allergies: 'Nichel, lattice' });
  // un altro cambiamento, di un altro campo: l'avviso di prima resta
  const second = rebaseHealth(first, { ...first.base, notes: 'Pelle secca', updated_at: '2026-12-22T09:05:00.000Z' });
  assert.deepEqual([second.theirs, second.form.notes, second.news], [{ allergies: 'Nichel, lattice' }, 'Pelle secca', ['allergies', 'notes']]);
  // chi scrive la stessa cosa non ha un conflitto
  assert.deepEqual(rebaseHealth(mine, { ...saved, allergies: 'Nichel e acetone', updated_at: 'x' }).theirs, {});
  // svuotato altrove: anche questo si dice
  assert.deepEqual(rebaseHealth(mine, { ...saved, allergies: '', updated_at: 'x' }).theirs, { allergies: '' });
});

test('la stessa copia non cambia niente', () => {
  const draft = writeHealth(healthDraft(saved), 'notes', 'Ok');
  assert.equal(rebaseHealth(draft, { ...saved }), draft);
  assert.deepEqual(rebaseHealth(healthDraft(null), null).news, []);
});
