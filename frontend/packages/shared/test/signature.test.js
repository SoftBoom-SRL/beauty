// I conti della firma disegnata (src/signature.js): punti, tratti, quando un
// disegno vale come firma, la curva che lo ridisegna.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import {
  addPoint, boundingBox, inkLength, isPngDataUrl, isSignature, relativePoint,
  scaleStrokes, smoothSegments, strokeLength, toSvgPath,
} from '../src/signature.js';

const rect = { left: 100, top: 50, width: 300, height: 120 };

test('il punto del puntatore è relativo al riquadro e resta dentro i bordi', () => {
  assert.deepEqual(relativePoint({ clientX: 150, clientY: 80 }, rect), { x: 50, y: 30 });
  // il dito scivola fuori dal riquadro: il tratto si ferma sul bordo
  assert.deepEqual(relativePoint({ clientX: 50, clientY: 500 }, rect), { x: 0, y: 120 });
  assert.deepEqual(relativePoint({ clientX: 900, clientY: 0 }, rect), { x: 300, y: 0 });
});

test('il dito fermo che trema non riempie il tratto di punti', () => {
  const s1 = addPoint([], { x: 10, y: 10 });
  const s2 = addPoint(s1, { x: 10.5, y: 10.4 });
  assert.equal(s2, s1);
  const s3 = addPoint(s1, { x: 14, y: 10 });
  assert.equal(s3.length, 2);
  assert.notEqual(s3, s1);
  assert.equal(s1.length, 1, 'il tratto di prima non cambia');
});

test('lunghezze e rettangolo', () => {
  const stroke = [{ x: 0, y: 0 }, { x: 3, y: 4 }, { x: 3, y: 10 }];
  assert.equal(strokeLength(stroke), 11);
  assert.equal(inkLength([stroke, [{ x: 0, y: 0 }, { x: 0, y: 5 }]]), 16);
  assert.deepEqual(boundingBox([stroke]), { minX: 0, minY: 0, maxX: 3, maxY: 10 });
  assert.equal(boundingBox([]), null);
});

test('un puntino o un graffio non sono una firma', () => {
  assert.equal(isSignature([]), false);
  assert.equal(isSignature([[{ x: 10, y: 10 }]]), false);
  // corto: poco inchiostro
  assert.equal(isSignature([[{ x: 10, y: 10 }, { x: 30, y: 10 }]]), false);
  // tanto inchiostro ma tutto in verticale, largo 5 px
  const zigzag = Array.from({ length: 20 }, (_, i) => ({ x: (i % 2) * 5, y: i * 10 }));
  assert.equal(isSignature([zigzag]), false);
  const firma = Array.from({ length: 30 }, (_, i) => ({ x: 10 + i * 6, y: 60 + (i % 3) * 8 }));
  assert.equal(isSignature([firma]), true);
});

test('la curva morbida passa per i punti medi con il punto vero come controllo', () => {
  assert.deepEqual(smoothSegments([]), []);
  assert.deepEqual(smoothSegments([{ x: 1, y: 1 }]), [{ dot: { x: 1, y: 1 } }]);
  const segs = smoothSegments([{ x: 0, y: 0 }, { x: 10, y: 0 }, { x: 20, y: 10 }]);
  assert.equal(segs.length, 3);
  assert.deepEqual(segs[1], { from: { x: 5, y: 0 }, ctrl: { x: 10, y: 0 }, to: { x: 15, y: 5 } });
  assert.deepEqual(segs[2].to, { x: 20, y: 10 });
});

test('il percorso SVG del disegno', () => {
  assert.equal(toSvgPath([[{ x: 0, y: 0 }, { x: 10, y: 0 }]]), 'M0 0 L10 0');
  assert.equal(toSvgPath([[{ x: 0, y: 0 }, { x: 10, y: 0 }, { x: 20, y: 10 }]]), 'M0 0 L5 0 Q10 0 15 5 L20 10');
  assert.equal(toSvgPath([[{ x: 2, y: 3 }]]), 'M2 3 l0.1 0');
});

test('i tratti seguono il riquadro ridimensionato', () => {
  const strokes = [[{ x: 10, y: 20 }, { x: 30, y: 40 }]];
  assert.equal(scaleStrokes(strokes, 300, 300), strokes);
  assert.deepEqual(scaleStrokes(strokes, 300, 600), [[{ x: 20, y: 40 }, { x: 60, y: 80 }]]);
});

test('solo una data URL PNG si manda', () => {
  assert.equal(isPngDataUrl('data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAA'), true);
  assert.equal(isPngDataUrl('data:image/jpeg;base64,/9j/4AAQSkZJRgABAQAAAQ'), false);
  assert.equal(isPngDataUrl(null), false);
});
