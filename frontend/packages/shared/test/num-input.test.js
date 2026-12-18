// NumInput: quando un valore si mostra come campo vuoto. Di serie lo 0 è
// «vuoto» (niente zero da cancellare prima di scrivere); con `zeroIsValue` no:
// il prezzo di una sede a 0 € (gratis) riaperto sembrava vuoto, e passando col
// Tab sul campo diventava «come il listino» al salvataggio successivo.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { isBlankNum } from '../src/ui/numInputValue.js';

test('di serie lo zero è un campo vuoto, come prima', () => {
  for (const v of [null, undefined, '', 0, '0', '0.00']) assert.equal(isBlankNum(v), true, String(v));
  for (const v of [1, '12.50', 0.5]) assert.equal(isBlankNum(v), false, String(v));
});

test('con zeroIsValue lo zero si vede, e solo il vuoto è vuoto', () => {
  for (const v of [0, '0', '0.00']) assert.equal(isBlankNum(v, true), false, String(v));
  for (const v of [null, undefined, '']) assert.equal(isBlankNum(v, true), true, String(v));
});
