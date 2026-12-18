// VocalFix editor. Talks to the local server (vocalfix/app/server.py). No external libraries.
'use strict';
const $ = s => document.querySelector(s);
const $$ = s => [...document.querySelectorAll(s)];
const NAMES = ['C','C#','D','D#','E','F','F#','G','G#','A','A#','B'];
const noteName = c => { const k = Math.round(c / 100); return NAMES[((k % 12) + 12) % 12] + (Math.floor(k / 12) - 1); };
const fmt = t => t.toFixed(2) + 's';
const clamp = (x, a, b) => Math.max(a, Math.min(b, x));
const desktop = window.vocalfixDesktop === true;

const S = {
  files: { take: null, orig: null }, sess: null, view: { t0: 0, pps: 100 }, range: { lo: 48, hi: 72 },
  sel: null, selectionAnchor: null, noteFocus: null, tool: 'select', edits: [], preview: [], editingId: null,
  plan: null, planRegions: [], manual: {}, marks: [],
  hiddenFlags: new Set(), selItem: null, play: null, playhead: 0, bufs: {}, ac: null, rating: 0,
  lastSource: 'take', busy: false, peakScale: 1,
};

// ------------------------------------------------------------------ layout
const cv = $('#cv'), g = cv.getContext('2d');
const GUT = 52, WAVE_H = 72, RULER = 18;
let W = 0, H = 0;
function resize() {
  const r = cv.getBoundingClientRect(), d = devicePixelRatio || 1;
  const wasFit = S.sess && Math.abs(S.view.pps * S.sess.duration - (W - GUT - 8)) < 1;
  W = r.width; H = r.height; cv.width = W * d; cv.height = H * d; g.setTransform(d, 0, 0, d, 0, 0); draw();
  if (wasFit) fit(); else syncScroll();
}
new ResizeObserver(resize).observe($('#canvasWrap'));
const tx = t => GUT + (t - S.view.t0) * S.view.pps;
const xt = x => S.view.t0 + (x - GUT) / S.view.pps;
const rollTop = () => WAVE_H + 6, rollBot = () => H - RULER;
const rowH = () => (rollBot() - rollTop()) / (S.range.hi - S.range.lo + 1);
const cy = c => rollTop() + (S.range.hi + 0.5 - c / 100) * rowH();       // cents -> y (row centre)
const yc = y => (S.range.hi + 0.5 - (y - rollTop()) / rowH()) * 100;     // y -> cents

// ------------------------------------------------------------------ helpers
function toast(msg, ms = 2600) { const t = $('#toast'); t.textContent = msg; t.classList.add('show'); clearTimeout(t._h); t._h = setTimeout(() => t.classList.remove('show'), ms); }
function busy(on, text) {
  S.busy = on;
  $('header').inert = $('#resumeBar').inert = $('main').inert = on;
  if (text) $('#busyText').textContent = text;
  $('#busy').hidden = !on;
}
async function api(path, body, isForm) {
  const r = await fetch(path, body ? { method: 'POST', body: isForm ? body : JSON.stringify(body), headers: isForm ? {} : { 'Content-Type': 'application/json' } } : {});
  if (!r.ok) { let m = r.statusText; try { m = (await r.json()).detail || m; } catch (e) {} throw new Error(m); }
  return r.json();
}
function ensureAudio() { if (!S.ac) S.ac = new AudioContext(); if (S.ac.state === 'suspended') S.ac.resume(); }
async function loadBuf(url) {
  const response = await fetch(url, { cache: 'no-store' });
  if (!response.ok) throw new Error('Could not load the session audio.');
  return S.ac.decodeAudioData(await response.arrayBuffer());
}
const allFlags = () => [...(S.sess?.cover?.flags || []).map(f => ({ ...f, src: 'cover' })), ...(S.sess?.flags || []).filter(f => !(S.sess.cover && f.kind === 'off_pitch')).map(f => ({ ...f, src: 'auto' }))];   // in a cover, 'off pitch vs key' repeats 'off original'   // cover flags first: in a cover, the original is the reference
function mapT(time) {
  const mapping = S.sess.cover.mapping;
  const frame = clamp(time * 100, 0, mapping.length - 1);
  const before = Math.floor(frame), after = Math.ceil(frame);
  return (mapping[before] + (mapping[after] - mapping[before]) * (frame - before)) / 100;
}

// ------------------------------------------------------------------ open + analyse
const noReference = $('#nameOrig').textContent;
function updateFiles() {
  $('#nameTake').textContent = S.files.take?.name || 'Choose audio file';
  $('#nameOrig').textContent = S.files.orig?.name || noReference;
  $('#clearOrig').hidden = !S.files.orig;
  $('#btnAnalyze').disabled = !S.files.take;
}
$('#fileTake').onchange = e => { S.files.take = e.target.files[0]; updateFiles(); };
$('#fileOrig').onchange = e => { S.files.orig = e.target.files[0]; updateFiles(); };
$('#clearOrig').onclick = () => { $('#fileOrig').value = ''; S.files.orig = null; updateFiles(); };
$('#btnAnalyze').onclick = analyse;
async function analyse() {
  if (S.preview.length && !window.confirm('Discard the current preview and analyse a new take?')) return;
  ensureAudio(); stop();
  const fd = new FormData(); fd.append('take', S.files.take); if (S.files.orig) fd.append('original', S.files.orig);
  busy(true, S.files.orig ? 'Analysing your take and the original, lining them up…' : 'Analysing: pitch, notes, key, flags…');
  try {
    await loadSession(await api('/api/session', fd, true));
  } catch (e) {
    toast('Could not analyse the audio. ' + e.message, 6000);
  } finally {
    busy(false);
  }
}

async function loadSession(d) {
  const root = `/api/session/${d.sid}`;
  const bufs = { take: await loadBuf(root + '/audio/take.wav') };
  if (d.cover) bufs.orig = await loadBuf(root + '/audio/original.wav');
  const edits = d.edits || [];
  const rendered = edits.length ? await api(root + '/render', { edits }) : null;
  if (rendered) bufs.render = await loadBuf(rendered.url);
  Object.assign(S, {
    sess: d, edits, preview: [], editingId: null, plan: rendered?.plan ?? null,
    planRegions: rendered?.regions ?? [], manual: {}, marks: [], hiddenFlags: new Set(),
    sel: null, selItem: null, selectionAnchor: null, noteFocus: null, playhead: 0, lastSource: 'take', bufs,
  });
  const p = d.peaks;
  S.peakScale = 1 / p.max.reduce((max, peak, i) => Math.max(max, Math.abs(peak), Math.abs(p.min[i])), 1e-3);
  setRange();
  fit();
  setKnobs({ ...d.defaults, fix_landing: true, cover_mode: 'notes' });
  setTool('select');
  setMethod('auto');
  showRate(false);
  activateTab(edits.length ? 'edits' : 'flags');
  $('#expResult').replaceChildren();
  $('#resumeBar').hidden = $('#empty').hidden = true;
  $('#legendReference').hidden = !d.cover;
  $('#mOrig').disabled = !d.cover;
  $('#playOrig').disabled = !d.cover;
  $$('#playMine, #stop, #loop, #zoomOut, #zoomFit, #zoomIn, #scroll, .tool').forEach(el => el.disabled = false);
  $('#activeTake').textContent = d.take_name;
  const k = d.key, c = d.cover;
  $('#info').textContent = `${k.name} · ${k.offset >= 0 ? '+' : ''}${k.offset.toFixed(0)}¢ tuning · ${d.notes.length} notes · ${fmt(d.duration)}` +
    (c ? ` · Reference aligned (${c.lag_ms} ms${c.octave_shift_c ? ', octave ' + (c.octave_shift_c > 0 ? '+' : '') + c.octave_shift_c / 1200 : ''})` : '');
  refreshAll();
}

if (desktop) {
  api('/api/desktop/latest').then(previous => {
    if (!previous || S.sess) return;
    $('#resumeTake').textContent = previous.take_name;
    $('#resumeBar').hidden = false;
  }).catch(error => toast('Could not read the last session. ' + error.message, 6000));
  $('#resumeSession').onclick = async () => {
    ensureAudio();
    busy(true, 'Reopening your last session…');
    try {
      await loadSession(await api('/api/desktop/resume', {}));
    } catch (error) {
      toast('Could not reopen the session. ' + error.message, 6000);
    } finally {
      busy(false);
    }
  };
}
function setRange() {
  const v = [...S.sess.pitch, ...(S.sess.cover?.pitch_warped || [])].filter(x => x != null).sort((a, b) => a - b);
  if (!v.length) { S.range = { lo: 48, hi: 72 }; return; }
  const lo = v[Math.floor(v.length * 0.01)] / 100, hi = v[Math.floor(v.length * 0.99)] / 100;
  S.range = { lo: Math.floor(lo - 2), hi: Math.ceil(hi + 2) };
}
function fit() { if (!S.sess) return; S.view.t0 = 0; S.view.pps = (W - GUT - 8) / S.sess.duration; syncScroll(); draw(); }

// ------------------------------------------------------------------ drawing
function line(arr, color, width, alpha, onlyIn) {
  const i0 = Math.max(0, Math.floor(S.view.t0 * 100) - 1), i1 = Math.min(arr.length, Math.ceil(xt(W) * 100) + 1);
  g.strokeStyle = color; g.lineWidth = width; g.globalAlpha = alpha; g.beginPath(); let pen = false;
  for (let i = i0; i < i1; i++) {
    const v = arr[i], t = i / 100;
    const ok = v != null && (!onlyIn || onlyIn.some(([a, b]) => t >= a && t <= b));
    if (!ok) { pen = false; continue; }
    const x = tx(t), y = cy(v);
    pen ? g.lineTo(x, y) : g.moveTo(x, y); pen = true;
  }
  g.stroke(); g.globalAlpha = 1;
}
function span(a, b, fill, top = rollTop(), bot = rollBot()) { const x0 = Math.max(GUT, tx(a)), x1 = Math.min(W, tx(b)); if (x1 > x0) { g.fillStyle = fill; g.fillRect(x0, top, x1 - x0, bot - top); } }
function draw() {
  g.clearRect(0, 0, W, H);
  if (!S.sess) return;
  const d = S.sess, rh = rowH();
  // piano-roll rows
  for (let m = S.range.lo; m <= S.range.hi; m++) {
    const y = cy(m * 100) - rh / 2, black = [1, 3, 6, 8, 10].includes(((m % 12) + 12) % 12);
    g.fillStyle = black ? '#0d1014' : '#13171d'; g.fillRect(GUT, y, W - GUT, rh);
    g.fillStyle = black ? '#11151a' : '#1b2129'; g.fillRect(0, y, GUT - 2, rh);
    if (rh >= 10 || m % 12 === 0) { g.fillStyle = m % 12 === 0 ? '#cfd7e2' : '#7d8897'; g.font = '10px system-ui'; g.fillText(noteName(m * 100), 6, y + rh / 2 + 3.5); }
    g.fillStyle = '#ffffff08'; g.fillRect(GUT, y, W - GUT, 1);
  }
  // spans
  for (const f of allFlags()) if (!S.hiddenFlags.has(f.id)) span(f.start, f.end, S.selItem === f.id ? 'rgba(255,196,0,.22)' : 'rgba(255,196,0,.09)');
  for (const m of S.marks) span(m.start, m.end, 'rgba(190,120,255,.16)');
  for (const e of S.edits) span(e.start, e.end, 'rgba(61,220,132,.11)');
  for (const e of S.preview) span(e.start, e.end, 'rgba(131,178,255,.18)');
  if (S.sel) { span(S.sel.a, S.sel.b, 'rgba(78,161,255,.16)', 0, rollBot()); g.fillStyle = '#4ea1ff'; g.fillRect(tx(S.sel.a), 0, 1, rollBot()); g.fillRect(tx(S.sel.b), 0, 1, rollBot()); }
  // waveform lane
  g.fillStyle = '#0f1216'; g.fillRect(GUT, 0, W - GUT, WAVE_H);
  const P = d.peaks, mid = WAVE_H / 2, sc = (WAVE_H / 2 - 4) * S.peakScale;
  g.fillStyle = '#548ac1';
  for (let x = GUT; x < W; x++) {
    const i0 = Math.floor(xt(x) * 100), i1 = Math.max(i0 + 1, Math.floor(xt(x + 1) * 100));
    if (i0 >= P.max.length || i1 < 0) continue;
    let lo = 0, hi = 0; for (let i = Math.max(0, i0); i < Math.min(P.max.length, i1); i++) { lo = Math.min(lo, P.min[i]); hi = Math.max(hi, P.max[i]); }
    g.fillRect(x, mid - hi * sc, 1, Math.max(1, (hi - lo) * sc));
  }
  for (const e of S.edits) span(e.start, e.end, 'rgba(61,220,132,.25)', WAVE_H - 4, WAVE_H);
  for (const e of S.preview) span(e.start, e.end, 'rgba(131,178,255,.65)', WAVE_H - 4, WAVE_H);
  if (S.sel) span(S.sel.a, S.sel.b, 'rgba(78,161,255,.19)', 0, WAVE_H);
  g.fillStyle = '#7d8897'; g.font = '10px system-ui'; g.fillText('wave', 8, 14);
  // original (cover)
  if (d.cover) {
    for (const n of d.cover.notes) { const x0 = tx(n.start), x1 = tx(n.end); if (x1 < GUT || x0 > W) continue; g.strokeStyle = 'rgba(255,92,92,.55)'; g.lineWidth = 1; g.strokeRect(x0, cy(n.centre) - rh * 0.42, x1 - x0, rh * 0.84); }
    line(d.cover.pitch_warped, '#ff5c5c', 3, 0.35);
  }
  // my notes (+ moved notes, auto targets of flagged notes)
  for (const n of d.notes) {
    if (n.centre == null) continue;
    const x0 = tx(n.start), x1 = tx(n.end); if (x1 < GUT || x0 > W) continue;
    const moved = S.manual[n.i];
    g.fillStyle = moved != null ? 'rgba(107,124,147,.25)' : 'rgba(107,124,147,.55)';
    roundRect(x0 + 1, cy(n.centre) - rh * 0.35, Math.max(2, x1 - x0 - 2), rh * 0.7, 3); g.fill();
    if (moved != null) {
      g.fillStyle = 'rgba(255,159,67,.8)'; roundRect(x0 + 1, cy(moved) - rh * 0.35, Math.max(2, x1 - x0 - 2), rh * 0.7, 3); g.fill();
      g.strokeStyle = '#ff9f43'; g.setLineDash([3, 3]); g.beginPath(); g.moveTo((x0 + x1) / 2, cy(n.centre)); g.lineTo((x0 + x1) / 2, cy(moved)); g.stroke(); g.setLineDash([]);
      if (x1 - x0 > 30) { g.fillStyle = '#111'; g.font = '10px system-ui'; g.fillText(noteName(moved) + fmtC(moved), x0 + 4, cy(moved) + 3.5); }
    } else if (n.flags.length && n.target != null) {
      g.strokeStyle = 'rgba(255,255,255,.5)'; g.setLineDash([2, 3]); g.beginPath(); g.moveTo(x0, cy(n.target)); g.lineTo(x1, cy(n.target)); g.stroke(); g.setLineDash([]);
    }
    if (S.tool === 'notes' && S.noteFocus === n.i) {
      g.strokeStyle = '#e1edff';
      g.lineWidth = 1.5;
      g.strokeRect(x0 + 1, cy(moved ?? n.centre) - rh * 0.38, Math.max(2, x1 - x0 - 2), rh * 0.76);
    }
  }
  line(d.pitch, '#4ea1ff', 1.6, 0.95);
  if (S.plan) line(S.plan, '#3ddc84', 1.6, 0.95, S.planRegions);
  // ruler
  g.fillStyle = '#181c22'; g.fillRect(0, rollBot(), W, RULER);
  const steps = [0.1, 0.25, 0.5, 1, 2, 5, 10, 15, 30, 60]; const st = steps.find(s => s * S.view.pps >= 60) || 60;
  g.fillStyle = '#8a96a6'; g.font = '10px system-ui';
  for (let t = Math.ceil(S.view.t0 / st) * st; t < xt(W); t += st) { const x = tx(t); g.fillRect(x, rollBot(), 1, 5); g.fillText(t.toFixed(st < 1 ? 2 : 0) + 's', x + 3, rollBot() + 13); }
  // playhead
  const ph = playheadT(); g.fillStyle = S.play ? '#fff' : '#ffffff80'; g.fillRect(tx(ph), 0, 1.5, rollBot());
}
function fmtC(c) { const d = Math.round(c - Math.round(c / 100) * 100); return d ? (d > 0 ? ' +' : ' ') + d + 'c' : ''; }
function roundRect(x, y, w, h, r) { g.beginPath(); g.moveTo(x + r, y); g.arcTo(x + w, y, x + w, y + h, r); g.arcTo(x + w, y + h, x, y + h, r); g.arcTo(x, y + h, x, y, r); g.arcTo(x, y, x + w, y, r); g.closePath(); }

// ------------------------------------------------------------------ view: scroll + zoom
function syncScroll() { if (!S.sess) return; const vis = (W - GUT) / S.view.pps, maxT0 = Math.max(0, S.sess.duration - vis * 0.9); S.view.t0 = clamp(S.view.t0, 0, maxT0); $('#scroll').value = maxT0 ? (S.view.t0 / maxT0) * 1000 : 0; }
$('#scroll').oninput = e => { if (!S.sess) return; const vis = (W - GUT) / S.view.pps, maxT0 = Math.max(0, S.sess.duration - vis * 0.9); S.view.t0 = (e.target.value / 1000) * maxT0; draw(); };
function zoom(f, atX = (W + GUT) / 2) { if (!S.sess) return; const t = xt(atX); S.view.pps = clamp(S.view.pps * f, (W - GUT - 8) / S.sess.duration, 2000); S.view.t0 = t - (atX - GUT) / S.view.pps; syncScroll(); draw(); }
$('#zoomIn').onclick = () => zoom(1.5); $('#zoomOut').onclick = () => zoom(1 / 1.5); $('#zoomFit').onclick = fit;
cv.addEventListener('wheel', e => {
  if (!S.sess) return; e.preventDefault();
  if (e.ctrlKey || e.metaKey) zoom(Math.exp(-e.deltaY * 0.01), e.offsetX);
  else { S.view.t0 += (Math.abs(e.deltaX) > Math.abs(e.deltaY) ? e.deltaX : e.deltaY) / S.view.pps; syncScroll(); draw(); }
}, { passive: false });

// ------------------------------------------------------------------ mouse: select, seek, move notes
let drag = null;
function noteAt(x, y) {
  const t = xt(x), c = yc(y);
  return S.sess.notes.find(n => n.centre != null && t >= n.start && t <= n.end && Math.abs((S.manual[n.i] ?? n.centre) - c) <= 60);
}
cv.addEventListener('pointerdown', e => {
  if (!S.sess || e.button !== 0 || !e.isPrimary || e.offsetX < GUT) return;
  cv.focus({ preventScroll: true });
  S.selectionAnchor = null;
  cv.setPointerCapture(e.pointerId);
  const x = e.offsetX, y = e.offsetY;
  if (S.tool === 'notes' && y > rollTop()) {
    const n = noteAt(x, y);
    if (n) { S.noteFocus = n.i; drag = { kind: 'note', n, y0: y, c0: S.manual[n.i] ?? n.centre }; draw(); return; }
  }
  drag = { kind: 'sel', x0: x, t0: xt(x) };
});
cv.addEventListener('pointermove', e => {
  const r = cv.getBoundingClientRect(), x = e.clientX - r.left, y = e.clientY - r.top;
  if (drag?.kind === 'sel') { const t = xt(x); if (Math.abs(x - drag.x0) > 3) { S.sel = { a: clamp(Math.min(drag.t0, t), 0, S.sess.duration), b: clamp(Math.max(drag.t0, t), 0, S.sess.duration) }; S.selItem = S.editingId = null; updateSel(); draw(); } }
  else if (drag?.kind === 'note') {
    let c = drag.c0 + (drag.y0 - y) / rowH() * 100;
    const off = S.sess.key.offset || 0;
    c = e.shiftKey ? Math.round(c) : Math.round((c - off) / 100) * 100 + off;     // snap to semitones of the take's own tuning
    S.manual[drag.n.i] = c; drag.moved = true; draw(); hover(e.clientX, e.clientY, `${noteName(c)}${fmtC(c)} (was ${noteName(drag.n.centre)}${fmtC(drag.n.centre)})`);
    return;
  }
  if (S.sess && x >= GUT && x <= W && y >= 0 && y <= H && !drag) {
    const t = xt(x); let txt = fmt(t);
    if (y > rollTop() && y < rollBot()) txt += ' · ' + noteName(yc(y));
    const f = allFlags().find(f => !S.hiddenFlags.has(f.id) && t >= f.start && t <= f.end); if (f) txt += ' · ' + f.kind.replace('_', ' ') + ': ' + f.reason;
    const m = S.marks.find(m => t >= m.start && t <= m.end); if (m) txt += ' · your mark: ' + m.tag + (m.comment ? ' (' + m.comment + ')' : '');
    hover(e.clientX, e.clientY, txt); cv.style.cursor = S.tool === 'notes' && y > rollTop() && noteAt(x, y) ? 'ns-resize' : 'crosshair';
  } else if (!drag) $('#hover').style.display = 'none';
});
cv.addEventListener('pointerup', e => {
  if (!drag) return;
  const d = drag; drag = null;
  if (d.kind === 'sel') {
    const r = cv.getBoundingClientRect(), x = e.clientX - r.left;
    if (Math.abs(x - d.x0) <= 3) { S.playhead = clamp(xt(x), 0, S.sess.duration); S.sel = S.selItem = S.editingId = null; updateSel(); draw(); }
  }
  if (d.kind === 'note' && d.moved) manualCandidate();
});
cv.addEventListener('pointercancel', () => { drag = null; });
cv.addEventListener('dblclick', e => {
  if (S.tool !== 'notes' || !S.sess) return;
  const n = noteAt(e.offsetX, e.offsetY); if (n && S.manual[n.i] != null) { delete S.manual[n.i]; manualCandidate(); draw(); toast('Note reset to what you sang.'); }
});
function hover(x, y, txt) { const h = $('#hover'); h.textContent = txt; h.style.display = 'block'; h.style.left = (x + 14) + 'px'; h.style.top = (y + 14) + 'px'; }
cv.addEventListener('mouseleave', () => { if (!drag) $('#hover').style.display = 'none'; });

function manualCandidate(note = null) {
  const moved = note ? [note.i] : Object.keys(S.manual).map(Number);
  if (!moved.length) { updateSel(); draw(); return; }
  const ns = S.sess.notes.filter(n => moved.includes(n.i));
  const a = Math.max(0, Math.min(...ns.map(n => n.start)) - 0.05), b = Math.min(S.sess.duration, Math.max(...ns.map(n => n.end)) + 0.05);
  S.sel = { a, b }; S.selectionAnchor = S.selItem = S.editingId = null; setMethod('manual'); draw();
}

// ------------------------------------------------------------------ tools + keys
$$('.tool').forEach(b => b.onclick = () => setTool(b.dataset.tool));
function setTool(t) {
  S.tool = t;
  $$('.tool').forEach(b => {
    const active = b.dataset.tool === t;
    b.classList.toggle('active', active);
    b.setAttribute('aria-pressed', active);
  });
  if (t === 'notes') {
    focusNote();
    toast('Drag a note or use arrow keys. Hold Shift for fine adjustment. Double-click to reset.');
  }
  draw();
}

// ------------------------------------------------------------------ playback
function playSrc(src) {
  if (!S.sess) return;
  if (src === 'orig' && !S.bufs.orig) return toast('Open the original vocal for this.');
  if (src === 'render' && !S.bufs.render) return toast('Preview a repair first.');
  const a = S.sel ? S.sel.a : (S.playhead < S.sess.duration ? S.playhead : 0), b = S.sel ? S.sel.b : S.sess.duration;
  play(src, a, b);
}
function play(src, ta, tb) {
  ensureAudio(); stop();
  const buf = S.bufs[src]; if (!buf) return;
  const oa = clamp(src === 'orig' ? mapT(ta) : ta, 0, buf.duration);
  const ob = clamp(src === 'orig' ? mapT(tb) : tb, 0, buf.duration);
  if (ob - oa < 1 / buf.sampleRate) return toast(src === 'orig' ? 'No reference audio in this range.' : 'Select a longer range to play.');
  const node = S.ac.createBufferSource(); node.buffer = buf; node.connect(S.ac.destination);
  const loop = $('#loop').checked;
  if (loop) { node.loop = true; node.loopStart = oa; node.loopEnd = ob; node.start(0, oa); } else node.start(0, oa, ob - oa);
  S.play = { node, src, ta, tb, oa, ob, t: S.ac.currentTime, loop };
  node.onended = () => { if (S.play?.node === node) { S.play = null; S.playhead = tb; highlightPlay(); draw(); } };
  S.lastSource = src; highlightPlay(); tick(node);
}
function stop() { if (S.play) { const p = S.play; S.play = null; S.playhead = playheadT(p); try { p.node.stop(); } catch (e) {} } highlightPlay(); draw(); }
function playheadT(p = S.play) { if (!p) return S.playhead; let el = S.ac.currentTime - p.t; const dur = p.ob - p.oa; if (p.loop) el %= dur; return p.ta + clamp(el / dur, 0, 1) * (p.tb - p.ta); }
function tick(node) { if (S.play?.node !== node) return; draw(); requestAnimationFrame(() => tick(node)); }
function highlightPlay() {
  const controls = { take: '#playMine', orig: '#playOrig', render: '#playFixed' };
  for (const [source, selector] of Object.entries(controls)) $(selector).classList.toggle('active', S.play?.src === source);
  $('#btnCompare').textContent = S.lastSource === 'render' ? 'Play mine' : 'Play preview';
}
$('#playMine').onclick = () => playSrc('take'); $('#playOrig').onclick = () => playSrc('orig'); $('#playFixed').onclick = () => playSrc('render'); $('#stop').onclick = stop;

// ------------------------------------------------------------------ repair controls
const knobs = { strength: '#kStrength', humanize: '#kHumanize', transition_ms: '#kTransition' };
const rangeLabel = (a, b) => `${fmt(a)} – ${fmt(b)}`;
const methodLabel = { auto: 'Song key', original: 'Reference', manual: 'Moved notes' };
const rendererLabel = { hifigan: 'PC-NSF-HiFiGAN', 'td-psola': 'TD-PSOLA', soulx: 'SoulX-Singer' };
const sessionRenderers = () => S.sess?.renderers || ['hifigan'];
const engineOf = edit => edit?.engine || 'hifigan';
const visibleFlags = () => allFlags().filter(f => !S.hiddenFlags.has(f.id));
const eligibleFlags = () => {
  const used = new Set(S.edits.map(e => e.id));
  return visibleFlags().filter(f => f.kind !== 'uncertain' && !used.has('f' + f.id));
};
function setKnobs(v) {
  for (const [key, selector] of Object.entries(knobs)) {
    $(selector).value = v[key];
    showKnob(selector);
  }
  $('#kLanding').checked = v.fix_landing;
  $('#kCoverMode').value = v.cover_mode;
  $('#kRenderer').value = engineOf(v);
}
function showKnob(selector) {
  const el = $(selector);
  el.nextElementSibling.textContent = selector === '#kTransition' ? el.value + ' ms' : Math.round(el.value * 100) + '%';
}
Object.values(knobs).forEach(selector => $(selector).oninput = () => showKnob(selector));
const getKnobs = () => ({
  strength: +$('#kStrength').value, humanize: +$('#kHumanize').value,
  transition_ms: +$('#kTransition').value, fix_landing: $('#kLanding').checked,
  cover_mode: $('#kCoverMode').value, engine: $('#kRenderer').value,
});
const getMethod = () => $('input[name=method]:checked').value;
function setMethod(method) {
  $(`input[name=method][value=${method}]`).checked = true;
  updateSel();
}
$$('input[name=method]').forEach(radio => radio.onchange = updateSel);
function updateSel() {
  const hasSelection = !!S.sel && S.sel.b - S.sel.a > 0.03;
  $('#selRange').textContent = hasSelection ? rangeLabel(S.sel.a, S.sel.b) : 'No selection';
  $('#selectionHint').textContent = S.editingId
    ? 'Preview changes to this accepted repair.'
    : hasSelection ? 'Choose a pitch target and preview the repair.' : 'Select a range in the editor or choose a flag.';
  $('#repairControls').disabled = !S.sess;
  $('#coverModeWrap').hidden = getMethod() !== 'original';
  $('#rendererWrap').hidden = sessionRenderers().length < 2;
  for (const option of $$('#kRenderer option')) option.hidden = option.disabled = !sessionRenderers().includes(option.value);
  $('#btnPreview').disabled = !hasSelection;
  $('#btnMark').disabled = !hasSelection;
  for (const item of $$('.item[data-region]')) {
    const active = item.dataset.region === (S.editingId || S.selItem);
    item.classList.toggle('sel', active);
    item.querySelector('.item-main').setAttribute('aria-pressed', active);
  }
}
function updateReview() {
  const count = S.preview.length;
  const activeEngine = engineOf(S.preview[0]);
  $('#review').hidden = !count;
  $('#btnAccept').disabled = $('#btnDiscard').disabled = !count;
  $('#reviewRenderers').hidden = !count || sessionRenderers().length < 2;
  for (const button of $$('[data-preview-renderer]')) {
    const active = button.dataset.previewRenderer === activeEngine;
    button.hidden = !sessionRenderers().includes(button.dataset.previewRenderer);
    button.setAttribute('aria-pressed', active);
    button.disabled = !count || active || button.hidden;
  }
  if (count) {
    const first = S.preview[0];
    $('#reviewTitle').textContent = count === 1 ? 'Repair ready to review' : `${count} repairs ready to review`;
    $('#reviewDetail').textContent = count === 1
      ? `${rangeLabel(first.start, first.end)} · ${methodLabel[first.method]} · ${rendererLabel[activeEngine]}`
      : `${rendererLabel[activeEngine]} · compare the full take before accepting.`;
    $('#btnAccept').textContent = count === 1 ? 'Accept' : `Accept ${count}`;
  }
  $('#fixedLabel').textContent = count ? 'Preview' : 'Fixed';
  $('#playFixed').disabled = !S.bufs.render;
  $('#playFixed').title = count ? 'Play the preview (3)' : 'Play the fixed take (3)';
  $('#btnExport').disabled = !S.edits.length;
  $('#exportStatus').textContent = S.edits.length
    ? `${S.edits.length} accepted ${S.edits.length === 1 ? 'repair' : 'repairs'}`
    : 'Accept a repair to export.';
  const eligible = eligibleFlags().length;
  $('#btnFixAll').disabled = !eligible;
  $('#btnFixAll').textContent = eligible ? `Preview ${eligible} eligible ${eligible === 1 ? 'flag' : 'flags'}` : 'Preview eligible flags';
}

// ------------------------------------------------------------------ preview and accepted edits
function buildCandidate() {
  if (!S.sel) return null;
  const method = getMethod();
  const edit = {
    id: S.editingId || (S.selItem ? 'f' + S.selItem : 'e' + crypto.randomUUID()),
    start: +S.sel.a.toFixed(3), end: +S.sel.b.toFixed(3),
    method, ...getKnobs(), targets: {},
  };
  if (method === 'manual') {
    const notes = S.sess.notes.filter(n => n.centre != null && n.end > edit.start && n.start < edit.end);
    if (!notes.some(n => S.manual[n.i] != null)) {
      toast('Use Move notes (N) to move a note in this range first.');
      return null;
    }
    for (const n of notes) edit.targets[n.i] = S.manual[n.i] ?? n.centre;
  }
  return edit;
}
function applyPreview(accepted, preview) {
  const byId = new Map([...accepted, ...preview].map(edit => [edit.id, edit]));
  return [...byId.values()];
}
function saveAccepted(edits) {
  if (!desktop) return Promise.resolve();
  return api(`/api/desktop/session/${S.sess.sid}/save`, { edits });
}
async function renderEdits(accepted, preview, message = 'Rendering repair…', persist = false) {
  const edits = applyPreview(accepted, preview);
  stop();
  busy(true, edits.some(edit => edit.engine === 'soulx') ? 'Rendering with SoulX-Singer. This can take longer…' : message);
  try {
    const rendered = edits.length ? await api(`/api/session/${S.sess.sid}/render`, { edits }) : null;
    const buffer = rendered ? await loadBuf(rendered.url) : null;
    if (persist) await saveAccepted(accepted);
    if (buffer) {
      S.bufs.render = buffer;
      S.plan = rendered.plan;
      S.planRegions = rendered.regions;
    } else {
      delete S.bufs.render;
      S.plan = null;
      S.planRegions = [];
      S.lastSource = 'take';
    }
    S.edits = accepted;
    S.preview = preview;
    return true;
  } catch (error) {
    toast('Could not render the repair. ' + error.message, 6000);
    return false;
  } finally {
    busy(false);
  }
}
function clearManualTargets(removed) {
  const retained = Object.assign({}, ...S.edits.filter(edit => edit.method === 'manual').map(edit => edit.targets));
  for (const edit of removed.filter(edit => edit.method === 'manual')) {
    for (const [key, target] of Object.entries(edit.targets)) {
      if (S.manual[key] !== target) continue;
      const original = S.sess.notes.find(note => note.i === +key)?.centre;
      if (retained[key] == null || retained[key] === original) delete S.manual[key];
      else S.manual[key] = retained[key];
    }
  }
}
function playPreview(src) {
  const first = S.preview[0];
  const single = S.preview.length === 1;
  const start = single ? first.start : 0;
  const end = single ? first.end : S.sess.duration;
  play(src, start, end);
}
$('#btnCompare').onclick = () => playPreview(S.lastSource === 'render' ? 'take' : 'render');
async function auditionRenderer(engine) {
  if (!S.preview.length || engine === engineOf(S.preview[0]) || !sessionRenderers().includes(engine)) return;
  const preview = S.preview.map(({ rating, ...edit }) => ({ ...edit, engine }));
  if (!await renderEdits(S.edits, preview, `Rendering with ${rendererLabel[engine]}…`)) return;
  $('#kRenderer').value = engine;
  showRate(preview.length === 1 ? preview[0] : null);
  refreshAll();
  playPreview('render');
}
$$('[data-preview-renderer]').forEach(button => button.onclick = () => auditionRenderer(button.dataset.previewRenderer));
$('#btnPreview').onclick = async () => {
  const edit = buildCandidate();
  if (!edit || !await renderEdits(S.edits, [edit])) return;
  showRate(edit);
  refreshAll();
  playPreview('render');
};
$('#btnAccept').onclick = async () => {
  if (!S.preview.length) return;
  const count = S.preview.length;
  const accepted = applyPreview(S.edits, S.preview);
  if (desktop) {
    busy(true, 'Saving accepted repairs…');
    try {
      await saveAccepted(accepted);
    } catch (error) {
      toast('Could not save the accepted repairs. ' + error.message, 6000);
      return;
    } finally {
      busy(false);
    }
  }
  S.edits = accepted;
  S.preview = [];
  $('#expResult').replaceChildren();
  refreshAll();
  toast(count === 1 ? 'Repair accepted.' : `${count} repairs accepted.`);
};
$('#btnDiscard').onclick = async () => {
  const discarded = S.preview;
  if (!discarded.length || !await renderEdits(S.edits, [], 'Restoring accepted repairs…')) return;
  clearManualTargets(discarded);
  showRate(null);
  refreshAll();
  toast('Preview discarded.');
};
$('#btnFixAll').onclick = async () => {
  const settings = getKnobs();
  const batch = eligibleFlags().map(f => ({
    id: 'f' + f.id, start: Math.max(0, f.start - 0.05), end: Math.min(S.sess.duration, f.end + 0.05),
    method: f.src === 'cover' ? 'original' : 'auto', ...settings, targets: {},
  }));
  if (!batch.length || !await renderEdits(S.edits, batch, `Rendering ${batch.length} flagged regions…`)) return;
  showRate(null);
  refreshAll();
  $('#review').scrollIntoView({ block: 'nearest' });
};

// ------------------------------------------------------------------ feedback
let ratedEdit = null;
function setRating(rating) {
  S.rating = rating;
  $$('[data-rate]').forEach(button => button.setAttribute('aria-pressed', +button.dataset.rate === rating));
}
function showRate(edit) {
  ratedEdit = edit || null;
  $('#rateBox').hidden = !ratedEdit;
  $('#rateComment').value = '';
  setRating(0);
}
$$('[data-rate]').forEach(button => button.onclick = () => setRating(+button.dataset.rate));
async function saveFeedback(entry) {
  try {
    await api(`/api/session/${S.sess.sid}/feedback`, entry);
    return true;
  } catch (error) {
    toast('Could not save feedback. ' + error.message, 6000);
    return false;
  }
}
$('#rateSend').onclick = async () => {
  if (!ratedEdit) return;
  const comment = $('#rateComment').value.trim();
  if (!S.rating && !comment) return toast('Choose a rating or write a comment.');
  const edit = ratedEdit, rating = S.rating;
  if (!await saveFeedback({ kind: 'fix_rating', rating: rating || null, comment, start: edit.start, end: edit.end, edit })) return;
  edit.rating = rating;
  if (ratedEdit === edit) showRate(null);
  refreshAll();
  toast('Feedback saved.');
};
$('#btnMark').onclick = async () => {
  if (!S.sel) return;
  const mark = { start: +S.sel.a.toFixed(3), end: +S.sel.b.toFixed(3), tag: $('#markTag').value, comment: $('#markComment').value };
  if (!await saveFeedback({ kind: 'problem_mark', ...mark })) return;
  S.marks.push(mark);
  $('#markComment').value = '';
  refreshAll();
  toast('Problem marked.');
};
async function flagWrong(flag) {
  if (!await saveFeedback({ kind: 'flag_wrong', start: flag.start, end: flag.end, flag })) return;
  S.hiddenFlags.add(flag.id);
  refreshAll();
  toast('Flag dismissed and feedback saved.');
}

// ------------------------------------------------------------------ region lists
function activateTab(name) {
  for (const tab of $$('.tab')) {
    const active = tab.dataset.tab === name;
    tab.classList.toggle('active', active);
    tab.setAttribute('aria-pressed', active);
    $(`#list${tab.dataset.tab[0].toUpperCase() + tab.dataset.tab.slice(1)}`).hidden = !active;
  }
  $('#flagActions').hidden = name !== 'flags';
}
$$('.tab').forEach(tab => tab.onclick = () => activateTab(tab.dataset.tab));
function selectRange(start, end, id, method, pad = 0.05) {
  S.sel = { a: Math.max(0, start - pad), b: Math.min(S.sess.duration, end + pad) };
  S.selItem = id;
  S.selectionAnchor = S.editingId = null;
  if (method) setMethod(method);
  revealRange(start, end);
  updateSel();
  draw();
}
function revealRange(start, end) {
  if (tx(start) < GUT || tx(end) > W) {
    S.view.t0 = Math.max(0, start - ((W - GUT) / S.view.pps) * 0.3);
    syncScroll();
  }
}
function item({ start, end, title, detail, id, select, actions }) {
  const card = document.createElement('div');
  card.className = 'item';
  if (id) card.dataset.region = id;
  const main = document.createElement('button');
  main.className = 'item-main';
  main.onclick = select;
  for (const [style, value] of [['k', title], ['t', rangeLabel(start, end)], ['r', detail]]) {
    if (!value) continue;
    const span = document.createElement('span');
    span.className = style;
    span.textContent = value;
    main.append(span);
  }
  const buttons = document.createElement('div');
  buttons.className = 'acts';
  for (const [label, text, callback] of actions) {
    const button = document.createElement('button');
    button.className = 'btn ghost';
    button.title = label;
    button.setAttribute('aria-label', label);
    button.textContent = text;
    button.onclick = callback;
    buttons.append(button);
  }
  card.append(main, buttons);
  return card;
}
function fillList(selector, elements, emptyText) {
  const list = $(selector);
  if (elements.length) {
    list.replaceChildren(...elements);
  } else {
    const hint = document.createElement('p');
    hint.className = 'hint';
    hint.textContent = emptyText;
    list.replaceChildren(hint);
  }
}
async function removeEdit(edit) {
  const accepted = S.edits.filter(e => e.id !== edit.id);
  const preview = S.preview.filter(e => e.id !== edit.id);
  if (!await renderEdits(accepted, preview, 'Updating accepted repairs…', true)) return;
  if (S.editingId === edit.id) S.editingId = null;
  clearManualTargets([edit]);
  if (ratedEdit?.id === edit.id) showRate(null);
  $('#expResult').replaceChildren();
  refreshAll();
}
function refreshLists() {
  if (!S.sess) return;
  const flags = visibleFlags();
  fillList('#listFlags', flags.map(f => {
    const select = () => selectRange(f.start, f.end, f.id, f.src === 'cover' ? 'original' : 'auto');
    const card = item({ ...f, title: f.kind.replaceAll('_', ' '), detail: f.reason, select, actions: [
      ['Play flagged region', '▶', () => { select(); playSrc('take'); }], ['Dismiss flag as wrong', 'Wrong', () => flagWrong(f)],
    ] });
    card.classList.add('sev-' + f.severity);
    return card;
  }), 'No flags to review. You can select any region in the editor.');
  fillList('#listMarks', S.marks.map(mark => item({
    ...mark, title: mark.tag.replaceAll('_', ' '), detail: mark.comment,
    select: () => selectRange(mark.start, mark.end, null),
    actions: [['Remove problem mark', '×', () => { S.marks = S.marks.filter(m => m !== mark); refreshAll(); }]],
  })), 'Select a range and use Mark a problem to add a note.');
  fillList('#listEdits', S.edits.map(edit => item({
    ...edit, title: methodLabel[edit.method] + (edit.rating ? (edit.rating > 0 ? ' 👍' : ' 👎') : ''),
    detail: `${rendererLabel[engineOf(edit)]} · ${Math.round(edit.strength * 100)}% strength · ${edit.transition_ms} ms` +
      (edit.method === 'original' ? (edit.cover_mode === 'notes' ? ' · Notes' : ' · Full curve') : ''),
    select: () => {
      setKnobs(edit);
      if (edit.method === 'manual') {
        for (const [key, value] of Object.entries(edit.targets)) {
          if (value !== S.sess.notes.find(note => note.i === +key)?.centre) S.manual[key] = value;
        }
      }
      selectRange(edit.start, edit.end, null, edit.method, 0);
      S.editingId = edit.id;
      updateSel();
    },
    actions: [
      ['Play repair', '▶', () => play('render', edit.start, edit.end)],
      ['Remove accepted repair', '×', () => removeEdit(edit)],
    ],
  })), 'Preview and accept a repair to add it here.');
  $('#nFlags').textContent = flags.length;
  $('#nMarks').textContent = S.marks.length;
  $('#nEdits').textContent = S.edits.length;
}
function refreshAll() {
  refreshLists();
  updateSel();
  updateReview();
  draw();
}

// ------------------------------------------------------------------ export
$('#expFolder').value = localStorage.getItem('vf_folder') || '';
$('#btnExport').onclick = async () => {
  if (!S.edits.length) return;
  const folder = $('#expFolder').value.trim();
  localStorage.setItem('vf_folder', folder);
  busy(true, S.edits.some(edit => edit.engine === 'soulx') ? 'Exporting repairs with SoulX-Singer…' : 'Exporting accepted repairs…');
  try {
    const response = await api(`/api/session/${S.sess.sid}/export`, {
      edits: S.edits, folder: folder || null, name: $('#expName').value.trim() || null,
    });
    const link = document.createElement('a');
    link.href = response.download;
    link.textContent = 'Download WAV';
    const result = $('#expResult');
    result.replaceChildren(link);
    if (response.saved_to) {
      const saved = document.createElement('div');
      saved.textContent = `Saved to ${response.saved_to}`;
      result.append(saved);
    }
    toast('WAV exported.');
  } catch (error) {
    toast('Could not export the WAV. ' + error.message, 6000);
    $('#exportOptions').open = true;
  } finally {
    busy(false);
  }
};

// ------------------------------------------------------------------ keyboard
function focusNote(direction = 0) {
  const notes = (S.sess?.notes || []).filter(note => note.centre != null);
  if (!notes.length) return null;
  const index = notes.findIndex(note => note.i === S.noteFocus);
  const time = S.sel?.a ?? S.playhead;
  const note = index >= 0
    ? notes[clamp(index + direction, 0, notes.length - 1)]
    : notes.find(note => note.end > time) || notes.at(-1);
  S.noteFocus = note.i;
  revealRange(note.start, note.end);
  draw();
  return note;
}

function nudgeNote(cents) {
  if (S.tool !== 'notes') return;
  const note = focusNote();
  if (!note) return;
  S.manual[note.i] = (S.manual[note.i] ?? note.centre) + cents;
  manualCandidate(note);
}

function moveCursor(direction, extend) {
  if (S.tool === 'notes' && !extend) return focusNote(direction);
  stop();
  if (extend) {
    S.selectionAnchor ??= S.sel?.a ?? S.playhead;
    const anchor = S.selectionAnchor;
    const edge = S.sel ? (S.sel.a === anchor ? S.sel.b : S.sel.a) : anchor;
    S.playhead = clamp(edge + direction * 0.1, 0, S.sess.duration);
    S.sel = Math.abs(anchor - S.playhead) < 0.001 ? null : {
      a: Math.min(anchor, S.playhead), b: Math.max(anchor, S.playhead),
    };
  } else {
    S.playhead = clamp(S.playhead + direction * 0.1, 0, S.sess.duration);
    S.selectionAnchor = S.sel = null;
  }
  S.selItem = S.editingId = null;
  revealRange(S.playhead, S.playhead);
  updateSel();
  draw();
}

function browseFlag(direction) {
  const flags = visibleFlags();
  if (!flags.length) return;
  const index = flags.findIndex(flag => flag.id === S.selItem);
  const selection = index === -1 ? (direction > 0 ? 0 : flags.length - 1) : clamp(index + direction, 0, flags.length - 1);
  const flag = flags[selection];
  activateTab('flags');
  selectRange(flag.start, flag.end, flag.id, flag.src === 'cover' ? 'original' : 'auto');
  const button = $('#listFlags').children[selection].querySelector('.item-main');
  button.focus({ preventScroll: true });
  button.scrollIntoView({ block: 'nearest' });
}

function focusList(name) {
  activateTab(name);
  ($(`#list${name[0].toUpperCase() + name.slice(1)} .item-main`) || $(`[data-tab=${name}]`)).focus();
}

function escapeEditor() {
  if (S.play) return stop();
  S.sel = S.selectionAnchor = S.selItem = S.editingId = null;
  updateSel();
  draw();
}

const shortcutDialog = $('#shortcutDialog');
$('#btnShortcuts').onclick = () => shortcutDialog.showModal();
const shortcutGroups = [
  ['Playback', [
    ['Space', 'Play or stop', () => S.play ? stop() : playSrc(S.bufs[S.lastSource] ? S.lastSource : 'take')],
    ['1', 'Play mine', '#playMine'], ['2', 'Play reference', '#playOrig'], ['3', 'Play preview or fixed', '#playFixed'],
    ['l', 'Toggle loop', '#loop'], ['Escape', 'Stop or clear selection', escapeEditor],
  ]],
  ['Files and export', [
    ['o', 'Open a take', '#fileTake'], ['Shift+o', 'Open a reference', '#fileOrig'], ['a', 'Analyse', '#btnAnalyze'],
    ['e', 'Go to export', () => $('#btnExport').focus()],
  ]],
  ['Timeline and flags', [
    ['s', 'Select tool', '[data-tool=select]'], ['n', 'Move notes tool', '[data-tool=notes]'],
    ['ArrowLeft', 'Seek or focus previous note', () => moveCursor(-1, false), true],
    ['ArrowRight', 'Seek or focus next note', () => moveCursor(1, false), true],
    ['Shift+ArrowLeft', 'Extend range left', () => moveCursor(-1, true), true],
    ['Shift+ArrowRight', 'Extend range right', () => moveCursor(1, true), true],
    ['ArrowUp', 'Raise focused note', () => nudgeNote(100), true],
    ['ArrowDown', 'Lower focused note', () => nudgeNote(-100), true],
    ['Shift+ArrowUp', 'Raise note by one cent', () => nudgeNote(1), true],
    ['Shift+ArrowDown', 'Lower note by one cent', () => nudgeNote(-1), true],
    ['[', 'Previous flag', () => browseFlag(-1), true], [']', 'Next flag', () => browseFlag(1), true],
    ['-', 'Zoom out', '#zoomOut', true], ['+', 'Zoom in', '#zoomIn', true], ['f', 'Fit timeline', '#zoomFit'],
  ]],
  ['Review', [
    ['p', 'Preview selection', '#btnPreview'], ['Shift+p', 'Preview eligible flags', '#btnFixAll'],
    ['c', 'Compare preview with mine', '#review:not([hidden]) #btnCompare'],
    ['r', 'Cycle through preview renderers', () => {
      if (!S.preview.length) return;
      const engines = sessionRenderers();
      const current = engines.indexOf(engineOf(S.preview[0]));
      auditionRenderer(engines[(current + 1) % engines.length]);
    }],
    ['Enter', 'Accept preview from editor', '#btnAccept'], ['d', 'Discard preview', '#btnDiscard'],
    ['m', 'Mark a problem', () => { if (!$('#btnMark').disabled) { $('#markOptions').open = true; $('#markTag').focus(); } }],
    ['Shift+1', 'Show flags', () => focusList('flags')], ['Shift+2', 'Show marks', () => focusList('marks')],
    ['Shift+3', 'Show fixes', () => focusList('edits')], ['?', 'Show shortcuts', '#btnShortcuts'],
  ]],
];
const shortcuts = new Map(shortcutGroups.flatMap(([, commands]) => commands.map(command => [command[0], command])));
const displayKey = key => key.replace('ArrowLeft', '←').replace('ArrowRight', '→').replace('ArrowUp', '↑').replace('ArrowDown', '↓')
  .replace(/(^|\+)([a-z])$/i, (_, prefix, letter) => prefix + letter.toUpperCase());
for (const [name, commands] of shortcutGroups) {
  const section = document.createElement('section');
  const heading = document.createElement('h3');
  heading.textContent = name;
  const list = document.createElement('dl');
  for (const [key, description, action] of commands) {
    const row = document.createElement('div');
    row.className = 'shortcut-row';
    const label = document.createElement('dt');
    label.textContent = description;
    const keys = document.createElement('dd');
    const keycap = document.createElement('kbd');
    keycap.textContent = displayKey(key);
    if (typeof action === 'string') {
      const control = $(action.replace('#review:not([hidden]) ', ''));
      if (control) control.setAttribute('aria-keyshortcuts', displayKey(key));
    }
    keys.append(keycap);
    row.append(label, keys);
    list.append(row);
  }
  section.append(heading, list);
  $('#shortcutList').append(section);
}

window.addEventListener('keydown', event => {
  const target = event.target;
  if (S.busy || shortcutDialog.open || event.isComposing || event.ctrlKey || event.metaKey || event.altKey ||
      !(target instanceof Element) || target.closest('input, select, textarea, [contenteditable]')) return;
  const key = event.key === ' ' ? 'Space' : event.key.length === 1 ? event.key.toLowerCase() : event.key;
  const digit = event.code.match(/^Digit([1-3])$/)?.[1];
  const shifted = event.shiftKey && (digit || /^[a-z]$|^Arrow/.test(key));
  const command = shortcuts.get(shifted ? 'Shift+' + (digit || key) : key);
  if (!command || (!S.sess && !['o', 'Shift+o', 'a', '?'].includes(command[0]))) return;
  if (key === 'Enter' && target.closest('button, a, summary')) return;
  if (key === 'Space' && target.closest('a, summary')) return;
  if (['ArrowUp', 'ArrowDown'].includes(key) && S.tool !== 'notes') return;
  const [, , action, repeat] = command;
  const button = typeof action === 'string' ? $(action) : null;
  if (typeof action === 'string' && (!button || button.disabled)) return;
  event.preventDefault();
  if (event.repeat && !repeat) return;
  if (button) button.click(); else action();
});
if (desktop) window.vocalfixCloseState = () => ({ busy: S.busy, pending: S.preview.length > 0 });
updateSel();
