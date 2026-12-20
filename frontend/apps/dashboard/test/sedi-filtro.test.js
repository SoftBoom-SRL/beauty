// Il filtro «Tutte le sedi / sede» di Cassa del giorno, Storico e Performance
// (rilievi 33 e 38): con una sede nulla cambia, con più sedi si sceglie.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { chosenLocation, hasLocationChoice, locationFilterParams } from '../src/ui/locationFilter.js';

const two = [{ id: 1, name: 'Nord' }, { id: 2, name: 'Centro' }];

test('con una sede (o nessuna) non c\'è il selettore e le chiamate non cambiano', () => {
  assert.equal(hasLocationChoice([{ id: 1 }]), false);
  assert.equal(hasLocationChoice([]), false);
  assert.equal(hasLocationChoice(undefined), false);
  assert.deepEqual(locationFilterParams([{ id: 1 }], 1), {});
});

test('con più sedi: «Tutte» di serie, la sede scelta se è ancora fra le visibili', () => {
  assert.equal(hasLocationChoice(two), true);
  assert.deepEqual(locationFilterParams(two, null), {});
  assert.deepEqual(locationFilterParams(two, 2), { location_id: 2 });
  assert.equal(chosenLocation(two, 9), null); // sede tolta o non più visibile: si torna a tutte
  assert.deepEqual(locationFilterParams(two, 9), {});
});
