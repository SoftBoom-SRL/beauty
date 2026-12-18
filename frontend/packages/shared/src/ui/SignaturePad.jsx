// SignaturePad.jsx — il riquadro in cui la cliente firma col dito o con la
// penna: sul tablet del salone (dashboard, «Fai firmare») e sul telefono (web
// app). I conti stanno in ../signature.js (puri, provati con node --test); qui
// il canvas, il puntatore e l'immagine PNG che va al server.
//
// Props:
//   onChange  ({ valid, png }) => void   a ogni tratto finito e dopo «Cancella»;
//                                         png è null finché non è una firma
//   height    number (default 200)       altezza in px CSS
//   ink       string (default '#1c1917') colore dell'inchiostro
//   labels    { clear, hint }            testi già tradotti da chi lo usa
import { useCallback, useEffect, useRef, useState } from 'react';
import { addPoint, isSignature, relativePoint, scaleStrokes, smoothSegments } from '../signature.js';

function drawStrokes(ctx, strokes, ink, width) {
  ctx.strokeStyle = ink;
  ctx.fillStyle = ink;
  ctx.lineWidth = width;
  ctx.lineCap = 'round';
  ctx.lineJoin = 'round';
  for (const stroke of strokes) {
    for (const [i, seg] of smoothSegments(stroke).entries()) {
      if (seg.dot) {
        ctx.beginPath();
        ctx.arc(seg.dot.x, seg.dot.y, width / 2, 0, Math.PI * 2);
        ctx.fill();
        continue;
      }
      if (i === 0) { ctx.beginPath(); ctx.moveTo(seg.from.x, seg.from.y); }
      if (seg.ctrl) ctx.quadraticCurveTo(seg.ctrl.x, seg.ctrl.y, seg.to.x, seg.to.y);
      else ctx.lineTo(seg.to.x, seg.to.y);
    }
    ctx.stroke();
  }
}

/* Il PNG a grandezza CSS su fondo bianco: leggero (poche decine di KB) e
 * leggibile come una firma su carta anche dove lo sfondo è scuro. */
function exportPng(strokes, width, height, ink) {
  const canvas = document.createElement('canvas');
  canvas.width = Math.max(1, Math.round(width));
  canvas.height = Math.max(1, Math.round(height));
  const ctx = canvas.getContext('2d');
  ctx.fillStyle = '#ffffff';
  ctx.fillRect(0, 0, canvas.width, canvas.height);
  drawStrokes(ctx, strokes, ink, 2.4);
  return canvas.toDataURL('image/png');
}

export function SignaturePad({ onChange, height = 200, ink = '#1c1917', labels = {} }) {
  const canvasRef = useRef(null);
  const strokesRef = useRef([]);
  const drawingRef = useRef(false);
  const widthRef = useRef(0);
  const [hasInk, setHasInk] = useState(false);

  const redraw = useCallback(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const rect = canvas.getBoundingClientRect();
    const dpr = window.devicePixelRatio || 1;
    // Riquadro ridimensionato (tablet ruotato): i tratti seguono la larghezza.
    if (widthRef.current && rect.width && widthRef.current !== rect.width) {
      strokesRef.current = scaleStrokes(strokesRef.current, widthRef.current, rect.width);
    }
    widthRef.current = rect.width;
    canvas.width = Math.round(rect.width * dpr);
    canvas.height = Math.round(rect.height * dpr);
    const ctx = canvas.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, rect.width, rect.height);
    drawStrokes(ctx, strokesRef.current, ink, 2.4);
  }, [ink]);

  useEffect(() => {
    redraw();
    if (typeof ResizeObserver === 'undefined' || !canvasRef.current) return undefined;
    const observer = new ResizeObserver(() => redraw());
    observer.observe(canvasRef.current);
    return () => observer.disconnect();
  }, [redraw]);

  const emit = () => {
    const canvas = canvasRef.current;
    const strokes = strokesRef.current;
    const valid = isSignature(strokes);
    setHasInk(strokes.some((s) => s.length));
    if (!onChange) return;
    if (!valid || !canvas) { onChange({ valid: false, png: null }); return; }
    const rect = canvas.getBoundingClientRect();
    onChange({ valid: true, png: exportPng(strokes, rect.width, rect.height, ink) });
  };

  const onDown = (e) => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    e.preventDefault();
    canvas.setPointerCapture?.(e.pointerId);
    drawingRef.current = true;
    strokesRef.current = [...strokesRef.current, [relativePoint(e, canvas.getBoundingClientRect())]];
    redraw();
  };
  const onMove = (e) => {
    if (!drawingRef.current) return;
    const canvas = canvasRef.current;
    const strokes = strokesRef.current;
    const last = strokes[strokes.length - 1];
    const next = addPoint(last, relativePoint(e, canvas.getBoundingClientRect()));
    if (next === last) return;
    strokesRef.current = [...strokes.slice(0, -1), next];
    redraw();
  };
  const onUp = () => {
    if (!drawingRef.current) return;
    drawingRef.current = false;
    emit();
  };
  const clear = () => {
    strokesRef.current = [];
    redraw();
    emit();
  };

  return (
    <div style={{ position: 'relative', width: '100%' }}>
      <canvas
        ref={canvasRef}
        onPointerDown={onDown}
        onPointerMove={onMove}
        onPointerUp={onUp}
        onPointerCancel={onUp}
        onPointerLeave={onUp}
        style={{
          display: 'block', width: '100%', height, touchAction: 'none', cursor: 'crosshair',
          background: '#fff', border: '1.5px dashed var(--hair, #d6d3d1)', borderRadius: 14,
        }}
      />
      {/* la linea su cui firmare, come sul foglio */}
      <div aria-hidden="true" style={{ position: 'absolute', left: 22, right: 22, bottom: 38, borderBottom: '1px solid #e7e5e4', pointerEvents: 'none' }} />
      {!hasInk && labels.hint && (
        <div aria-hidden="true" style={{ position: 'absolute', left: 0, right: 0, bottom: 14, textAlign: 'center', fontSize: 12.5, color: '#a8a29e', pointerEvents: 'none' }}>{labels.hint}</div>
      )}
      {hasInk && (
        <button type="button" onClick={clear}
          style={{ position: 'absolute', top: 8, right: 8, padding: '5px 11px', borderRadius: 99, border: '1px solid #e7e5e4', background: '#fff', fontSize: 12, fontWeight: 700, color: '#57534e', cursor: 'pointer' }}>
          {labels.clear || '×'}
        </button>
      )}
    </div>
  );
}
