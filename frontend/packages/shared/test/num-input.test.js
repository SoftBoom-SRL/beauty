// NumInput: quando un valore si mostra come campo vuoto. Di serie lo 0 è
// «vuoto» (niente zero da cancellare prima di scrivere); con `zeroIsValue` no:
// il prezzo di una sede a 0 € (gratis) riaperto sembrava vuoto, e passando col
// Tab sul campo diventava «come il listino» al salvataggio successivo.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { loadComponent, mount } from '../../../apps/dashboard/test/grid-harness.mjs';
import { isBlankNum } from '../src/ui/numInputValue.js';

const { NumInput } = await loadComponent('packages/shared/src/ui/NumInput.jsx');

/** Il campo vero, col genitore che tiene il valore: `type` scrive un tasto alla volta. */
function field(value, props = {}) {
  const sent = [];
  const m = mount(NumInput, { value, onChange: (n) => { sent.push(n); m.props.value = n; }, ...props });
  const input = () => m.tree.props;
  return {
    sent,
    text: () => { m.render(); return input().value; },
    focus: () => { input().onFocus({}); m.render(); },
    blur: () => { input().onBlur({}); m.render(); },
    type: (text) => [...text].forEach((ch) => { input().onChange({ target: { value: input().value + ch } }); m.render(); }),
    clear: () => { input().onChange({ target: { value: '' } }); m.render(); },
  };
}

test('di serie lo zero è un campo vuoto, come prima', () => {
  for (const v of [null, undefined, '', 0, '0', '0.00']) assert.equal(isBlankNum(v), true, String(v));
  for (const v of [1, '12.50', 0.5]) assert.equal(isBlankNum(v), false, String(v));
});

test('con zeroIsValue lo zero si vede, e solo il vuoto è vuoto', () => {
  for (const v of [0, '0', '0.00']) assert.equal(isBlankNum(v, true), false, String(v));
  for (const v of [null, undefined, '']) assert.equal(isBlankNum(v, true), true, String(v));
});

test('«1.250» sono milleduecentocinquanta euro, non 1,25 (10-11)', () => {
  const f = field(0);
  f.focus();
  f.type('1.250');
  assert.equal(f.text(), '1.250');
  assert.equal(f.sent.at(-1), 1250);
  f.type(',50');
  assert.equal(f.sent.at(-1), 1250.5);
  f.blur();
  assert.equal(f.text(), '1250,5');
});

test('aggiungere una cifra a un prezzo con i centesimi non ne fa migliaia', () => {
  const f = field('12.50');
  assert.equal(f.text(), '12,50');
  f.focus();
  f.type('0');
  assert.equal(f.text(), '12,50');
  assert.equal(f.sent.at(-1), 12.5);
});

test('un importo mostra tutti e due i centesimi, o nessuno', () => {
  // il prezzo nel carrello si leggeva «14,9»
  const f = field(14.9, { money: true });
  assert.equal(f.text(), '14,90');
  f.focus();
  assert.equal(f.text(), '14,90');
  assert.deepEqual(f.sent, []);
  f.clear();
  f.type('7,5');
  assert.equal(f.text(), '7,5'); // mentre si scrive resta com'è scritto
  f.blur();
  assert.equal(f.text(), '7,50');
  assert.equal(f.sent.at(-1), 7.5);
  assert.equal(field(15, { money: true }).text(), '15');
  assert.equal(field('', { money: true }).text(), '');
  assert.equal(field(2.5).text(), '2,5'); // una quantità
});

test('passare sul campo senza scrivere non manda niente', () => {
  // il prezzo di un «Già pagato» risultava scritto a mano, e non seguiva più le sedute
  for (const value of [35, 0, '', '12.50']) {
    const f = field(value, { min: 1 });
    f.focus();
    f.blur();
    assert.deepEqual(f.sent, [], String(value));
  }
});

test('all’uscita valgono i limiti, su quello che si è scritto', () => {
  const f = field(10, { integer: true, min: 5, max: 60 });
  f.focus();
  f.clear();
  f.type('3');
  assert.deepEqual(f.sent, [0, 3]);
  f.blur();
  assert.deepEqual(f.sent, [0, 3, 5]);
  // dentro i limiti non c'è niente da rimandare; lasciato vuoto resta vuoto
  f.focus();
  f.clear();
  f.type('45');
  f.blur();
  assert.deepEqual(f.sent.slice(3), [0, 4, 45]);
  f.focus();
  f.clear();
  f.blur();
  assert.deepEqual(f.sent.slice(6), [0]);
  assert.equal(f.text(), '');
});

test('un campo di soli interi non mostra i decimali dell’API', () => {
  const f = field('10.00', { integer: true });
  assert.equal(f.text(), '10');
  f.focus();
  f.type('5');
  assert.equal(f.sent.at(-1), 105);
});
