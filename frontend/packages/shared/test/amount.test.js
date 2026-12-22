// Gli importi scritti a mano: «1.250» sono milleduecentocinquanta euro, non 1,25
// (10-11 e 11-01 della revisione del 22/12/2026).
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { amountText, cleanAmount, numberField } from '../src/amount.js';

test('il punto davanti a tre cifre separa le migliaia, altrimenti i decimali', () => {
  const cases = {
    '1.250': '1250', '1.250,00': '1250.00', '1.250,5': '1250.5', '12.500.000': '12500000', '€ 1.250,50': '1250.50',
    '1250,50': '1250.50', '1250.5': '1250.5', '12,5': '12.5', '12.50': '12.50', 20: '20',
    // scritti all'inglese
    '1,250': '1250', '1,250.50': '1250.50',
    // il punto dei decimali anche dopo le migliaia
    '1.250.50': '1250.50',
    // qui le migliaia non ci sono
    '0,285': '0.285', '0.285': '0.285', '1250.000': '1250.000',
    // a metà della scrittura
    '12,': '12', '1.250,': '1250', ',5': '0.5', '.': '', '': '', abc: '',
  };
  for (const [text, want] of Object.entries(cases)) assert.equal(amountText(text), want, text);
  assert.equal(amountText(null), '');
  assert.equal(amountText(undefined), '');
});

/** Il testo battuto un tasto alla volta, come arriva al campo. */
const typed = (text, lang) => [...text].reduce((field, ch) => cleanAmount(field + ch, lang), '');

test('scrivendo: due decimali al più, e le migliaia si vedono', () => {
  for (const write of [typed, cleanAmount]) {   // battuto o incollato
    assert.equal(write('1.250', 'it'), '1.250');
    assert.equal(write('1.250,50', 'it'), '1.250,50');
    assert.equal(write('1.250.000,5', 'it'), '1.250.000,5');
    assert.equal(write('€ 30,5', 'it'), '30,5');
    assert.equal(write('12.50', 'it'), '12.50');   // il tastierino numerico ha il punto
    assert.equal(write('abc', 'it'), '');
    // una cifra di troppo dopo la virgola non diventa mille
    assert.equal(write('12,505', 'it'), '12,50');
    assert.equal(write('1250.505', 'it'), '1250.50');
    assert.equal(write('0.505', 'it'), '0.50');
    assert.equal(write('1.2505', 'it'), '1.250');
    assert.equal(write('12,5,5', 'it'), '12,55');
    // in inglese i due separatori si scambiano
    assert.equal(write('1,250.50', 'en'), '1,250.50');
    assert.equal(write('12.505', 'en'), '12.50');
  }
});

test('un valore nel campo: la virgola in italiano, il punto in inglese', () => {
  assert.equal(numberField(12.5, 'it'), '12,5');
  assert.equal(numberField('12.50', 'it'), '12,50');
  assert.equal(numberField(12.5, 'en'), '12.5');
  assert.equal(numberField(1250, 'it'), '1250');
  assert.equal(numberField(null, 'it'), '');
  // e chi ci aggiunge una cifra non ne fa dodicimila
  assert.equal(cleanAmount(numberField('12.50', 'it') + '0', 'it'), '12,50');
  assert.equal(cleanAmount(numberField('12.50', 'en') + '0', 'en'), '12.50');
});
