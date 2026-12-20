// signature.js — i conti della firma disegnata (logica pura, senza DOM): i
// punti dal puntatore, i tratti, quando un disegno è abbastanza per essere
// una firma, la curva morbida che lo ridisegna. Lo usano il riquadro
// ui/SignaturePad.jsx della dashboard (tablet in salone) e della web app
// (firma col dito). Il PNG lo fa il canvas; qui niente canvas.

/** Il punto del puntatore nel riquadro, in pixel CSS, tenuto dentro i bordi. */
export function relativePoint(evt, rect) {
  const w = Math.max(0, rect.width || 0);
  const h = Math.max(0, rect.height || 0);
  const x = Math.min(w, Math.max(0, (evt.clientX || 0) - (rect.left || 0)));
  const y = Math.min(h, Math.max(0, (evt.clientY || 0) - (rect.top || 0)));
  return { x, y };
}

const dist = (a, b) => Math.hypot(a.x - b.x, a.y - b.y);

/**
 * Il tratto con il punto nuovo: un punto a meno di `minStep` px dall'ultimo
 * non si aggiunge (il dito fermo trema e riempirebbe il tratto di punti
 * inutili). Ritorna un array nuovo, o lo stesso se il punto è scartato.
 */
export function addPoint(stroke, pt, minStep = 1.5) {
  const last = stroke[stroke.length - 1];
  if (last && dist(last, pt) < minStep) return stroke;
  return [...stroke, { x: pt.x, y: pt.y }];
}

/** Lunghezza del tratto in pixel. */
export function strokeLength(stroke) {
  let total = 0;
  for (let i = 1; i < stroke.length; i += 1) total += dist(stroke[i - 1], stroke[i]);
  return total;
}

/** Inchiostro totale di tutti i tratti. */
export function inkLength(strokes) {
  return (strokes || []).reduce((sum, s) => sum + strokeLength(s), 0);
}

/** Il rettangolo che contiene tutti i punti; null senza punti. */
export function boundingBox(strokes) {
  let box = null;
  for (const stroke of strokes || []) {
    for (const p of stroke) {
      if (!box) box = { minX: p.x, minY: p.y, maxX: p.x, maxY: p.y };
      else {
        box.minX = Math.min(box.minX, p.x);
        box.minY = Math.min(box.minY, p.y);
        box.maxX = Math.max(box.maxX, p.x);
        box.maxY = Math.max(box.maxY, p.y);
      }
    }
  }
  return box;
}

/**
 * È una firma? Un puntino o un graffio non valgono: serve un po' d'inchiostro
 * (`minInk` px) e un disegno largo almeno `minWidth` px. Il server non può
 * saperlo (riceve un'immagine): lo si dice prima, con il pulsante che spiega
 * cosa manca.
 */
export function isSignature(strokes, { minInk = 60, minWidth = 40 } = {}) {
  const box = boundingBox(strokes);
  if (!box) return false;
  return inkLength(strokes) >= minInk && box.maxX - box.minX >= minWidth;
}

/**
 * I pezzi di curva per ridisegnare il tratto morbido: da un punto medio al
 * successivo, con il punto vero come controllo (curva quadratica). Un tratto
 * di un punto solo è un puntino: `dot`.
 */
export function smoothSegments(stroke) {
  if (!stroke.length) return [];
  if (stroke.length === 1) return [{ dot: stroke[0] }];
  if (stroke.length === 2) return [{ from: stroke[0], to: stroke[1] }];
  const mid = (a, b) => ({ x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 });
  const segments = [{ from: stroke[0], to: mid(stroke[0], stroke[1]) }];
  for (let i = 1; i < stroke.length - 1; i += 1) {
    segments.push({ from: mid(stroke[i - 1], stroke[i]), ctrl: stroke[i], to: mid(stroke[i], stroke[i + 1]) });
  }
  segments.push({ from: mid(stroke[stroke.length - 2], stroke[stroke.length - 1]), to: stroke[stroke.length - 1] });
  return segments;
}

const r1 = (n) => Math.round(n * 10) / 10;

/** Il disegno come percorso SVG (anteprima e test): «M x y Q cx cy x y L x y …». */
export function toSvgPath(strokes) {
  const parts = [];
  for (const stroke of strokes || []) {
    for (const [i, seg] of smoothSegments(stroke).entries()) {
      if (seg.dot) {
        parts.push(`M${r1(seg.dot.x)} ${r1(seg.dot.y)} l0.1 0`);
        continue;
      }
      if (i === 0) parts.push(`M${r1(seg.from.x)} ${r1(seg.from.y)}`);
      parts.push(seg.ctrl
        ? `Q${r1(seg.ctrl.x)} ${r1(seg.ctrl.y)} ${r1(seg.to.x)} ${r1(seg.to.y)}`
        : `L${r1(seg.to.x)} ${r1(seg.to.y)}`);
    }
  }
  return parts.join(' ');
}

/** I tratti riportati a una larghezza diversa (il riquadro ruotato o ridimensionato). */
export function scaleStrokes(strokes, fromWidth, toWidth) {
  if (!fromWidth || !toWidth || fromWidth === toWidth) return strokes;
  const k = toWidth / fromWidth;
  return (strokes || []).map((s) => s.map((p) => ({ x: p.x * k, y: p.y * k })));
}

/** La data URL è un PNG? (prima di mandarla: il server la ricontrolla comunque) */
export function isPngDataUrl(value) {
  return typeof value === 'string' && value.startsWith('data:image/png;base64,') && value.length > 30;
}
