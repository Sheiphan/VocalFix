// VocalFix editor. Talks to the local server (vocalfix/app/server.py). No external libraries.
'use strict';
const $ = s => document.querySelector(s);
const $$ = s => [...document.querySelectorAll(s)];
const NAMES = ['C','C#','D','D#','E','F','F#','G','G#','A','A#','B'];
const noteName = c => { const k = Math.round(c / 100); return NAMES[((k % 12) + 12) % 12] + (Math.floor(k / 12) - 1); };
const fmt = t => t.toFixed(2) + 's';
const fmtClock = t => { const m = Math.floor(t / 60), s = t - m * 60; return `${m}:${s.toFixed(2).padStart(5, '0')}`; };
const clamp = (x, a, b) => Math.max(a, Math.min(b, x));
const plural = (n, one, many = one + 's') => `${n} ${n === 1 ? one : many}`;
const desktop = window.vocalfixDesktop === true;

const FLAG_LABEL = {
  off_original: 'Off the reference', off_pitch: 'Off key', shaky: 'Shaky pitch', drift: 'Pitch drift',
  late_landing: 'Slow to land', uncertain: 'Unclear pitch', large_correction: 'Large correction',
  flattened: 'Flattened expression', step_transition: 'Abrupt transition',
};
const kindLabel = kind => FLAG_LABEL[kind] || kind.replaceAll('_', ' ');
const MARK_LABEL = { off_pitch: 'Off pitch', shaky: 'Shaky', robotic: 'Sounds robotic', timing: 'Timing', missing: 'Something missing', other: 'Other' };
const SEV_RGB = { likely: '255,125,110', check: '242,181,79' };

const LAYERS_KEY = 'vf_layers';
const S = {
  files: { take: null, orig: null }, loaded: { take: null, orig: null }, sess: null, view: { t0: 0, pps: 100 }, range: { lo: 48, hi: 72 },
  sel: null, selectionAnchor: null, noteFocus: null, tool: 'select', edits: [], preview: [], editingId: null,
  plan: null, planRegions: [], manual: {}, marks: [], exported: false, adjusting: false,
  hiddenFlags: new Set(), selItem: null, play: null, playhead: 0, bufs: {}, ac: null, rating: 0,
  lastSource: 'take', busy: false, peakScale: 1,
  layers: { notes: true, reference: true, flags: true, marks: true, ...JSON.parse(localStorage.getItem(LAYERS_KEY) || '{}') },
};

// ------------------------------------------------------------------ layout
const cv = $('#cv'), g = cv.getContext('2d');
const GUT = 52, WAVE_H = 64, LANE = 18, RULER = 20;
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
const rollTop = () => WAVE_H + LANE, rollBot = () => H - RULER;
const rowH = () => (rollBot() - rollTop()) / (S.range.hi - S.range.lo + 1);
const cy = c => rollTop() + (S.range.hi + 0.5 - c / 100) * rowH();       // cents -> y (row centre)
const yc = y => (S.range.hi + 0.5 - (y - rollTop()) / rowH()) * 100;     // y -> cents

// ------------------------------------------------------------------ helpers
function toast(msg, ms = 2600, type) {
  const t = $('#toast');
  t.textContent = msg;
  t.className = 'show ' + (type || (ms >= 6000 ? 'error' : ''));
  clearTimeout(t._h); t._h = setTimeout(() => t.classList.remove('show'), ms);
}
function busy(on, text) {
  S.busy = on;
  $('header').inert = $('#welcome').inert = $('main').inert = on;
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
const allFlags = () => [...(S.sess?.cover?.flags || []).map(f => ({ ...f, src: 'cover' })), ...(S.sess?.flags || []).filter(f => !(S.sess.cover && f.kind === 'off_pitch')).map(f => ({ ...f, src: 'auto' }))];   // in a cover, 'off pitch vs key' repeats 'off original'; cover flags first: the original is the reference
function mapT(time) {
  const mapping = S.sess.cover.mapping;
  const frame = clamp(time * 100, 0, mapping.length - 1);
  const before = Math.floor(frame), after = Math.ceil(frame);
  return (mapping[before] + (mapping[after] - mapping[before]) * (frame - before)) / 100;
}
function el(tag, cls, text) { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; }
function icon(name, cls = 'ico') {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('class', cls); svg.setAttribute('aria-hidden', 'true');
  const use = document.createElementNS('http://www.w3.org/2000/svg', 'use'); use.setAttribute('href', '#i-' + name);
  svg.append(use); return svg;
}
function setFill(input) { const min = +input.min || 0, max = +input.max || 1; input.style.setProperty('--fill', ((input.value - min) / (max - min)) * 100 + '%'); }

// ------------------------------------------------------------------ files: pick, drop, analyse
const AUDIO_EXT = /\.(wav|mp3|flac|aiff?|m4a|ogg|aac)$/i;
const isAudio = file => file && (file.type.startsWith('audio/') || AUDIO_EXT.test(file.name));
const filesDirty = () => !!S.sess && (S.files.take !== S.loaded.take || S.files.orig !== S.loaded.orig);
function setFile(kind, file) {
  if (!isAudio(file)) return toast(`${file?.name || 'That file'} is not an audio file VocalFix can open.`, 6000);
  S.files[kind] = file;
  updateFiles();
}
function updateFiles() {
  const take = S.files.take, orig = S.files.orig;
  const sameTake = take === S.loaded.take;
  const takeName = take?.name || S.sess?.take_name;
  const origName = orig?.name || (sameTake && !orig && S.loaded.orig === null ? S.sess?.cover?.name : null);
  $('#nameTake').textContent = takeName || 'Choose audio file';
  $('#nameOrig').textContent = origName || 'Add reference';
  $('[data-pick=orig].file-pill').classList.toggle('empty', !origName);
  $('[data-pick=take].file-pill').classList.toggle('dirty', !!S.sess && take !== S.loaded.take);
  $('[data-pick=orig].file-pill').classList.toggle('dirty', !!S.sess && orig !== S.loaded.orig);
  $$('.clear-orig').forEach(b => b.hidden = !orig);
  // welcome drop zones
  $('#dropTake').classList.toggle('filled', !!take);
  $('#dropTakeName').textContent = take?.name || 'Drop an isolated vocal here, or click to browse';
  $('#dropOrig').classList.toggle('filled', !!orig);
  $('#dropOrigName').textContent = orig?.name || "For covers: the original singer's isolated vocal";
  $('#btnAnalyze').disabled = !take;
  $('#btnAnalyze .lbl').textContent = orig ? 'Analyse take and reference' : 'Analyse take';
  $('#btnReanalyze').hidden = !filesDirty();
}
$('#fileTake').onchange = e => { if (e.target.files[0]) setFile('take', e.target.files[0]); e.target.value = ''; };
$('#fileOrig').onchange = e => { if (e.target.files[0]) setFile('orig', e.target.files[0]); e.target.value = ''; };
$$('[data-pick]').forEach(b => b.onclick = () => $(b.dataset.pick === 'take' ? '#fileTake' : '#fileOrig').click());
$$('.clear-orig').forEach(b => b.onclick = event => { event.stopPropagation(); S.files.orig = null; updateFiles(); });
$('#btnAnalyze').onclick = analyse;
$('#btnReanalyze').onclick = analyse;

// Drag and drop: onto a zone or pill sets that slot; anywhere else opens the take (and a second file as the reference).
let dragDepth = 0;
const hasFiles = e => [...(e.dataTransfer?.types || [])].includes('Files');
const zoneOf = e => e.target instanceof Element ? e.target.closest('[data-pick]') : null;
window.addEventListener('dragenter', e => { if (!hasFiles(e)) return; e.preventDefault(); dragDepth++; if (S.sess) $('#dropOverlay').hidden = false; });
window.addEventListener('dragleave', e => { if (!hasFiles(e)) return; if (--dragDepth <= 0) { dragDepth = 0; $('#dropOverlay').hidden = true; } });
window.addEventListener('dragover', e => {
  if (!hasFiles(e)) return;
  e.preventDefault();
  $$('.drop.over').forEach(z => z.classList.remove('over'));
  zoneOf(e)?.classList.add('over');
});
window.addEventListener('drop', e => {
  if (!hasFiles(e)) return;
  e.preventDefault();                                   // never let the browser navigate away to the dropped file
  dragDepth = 0; $('#dropOverlay').hidden = true; $$('.drop.over').forEach(z => z.classList.remove('over'));
  if (S.busy) return;
  const files = [...e.dataTransfer.files];
  if (!files.length) return;
  const zone = zoneOf(e)?.dataset.pick;
  if (zone) { setFile(zone, files[0]); if (zone === 'take' && files[1]) setFile('orig', files[1]); return; }
  setFile('take', files[0]);
  if (files[1]) setFile('orig', files[1]);
  if (S.sess) toast(`Ready to analyse ${files[0].name}. Press “Analyse new files”.`, 4000);
});

async function analyse() {
  if (!S.files.take) {
    toast(S.sess ? 'Choose your take again to analyse it with the new reference.' : 'Choose your take first.');
    return $('#fileTake').click();
  }
  const lose = S.edits.length && !S.exported;
  if ((S.preview.length || lose) && !window.confirm(lose
    ? `Start a new analysis? This closes the current session, and its ${plural(S.edits.length, 'accepted fix', 'accepted fixes')} ${S.edits.length === 1 ? 'has' : 'have'} not been exported yet.`
    : 'Discard the current preview and analyse a new take?')) return;
  ensureAudio(); stop();
  const fd = new FormData(); fd.append('take', S.files.take); if (S.files.orig) fd.append('original', S.files.orig);
  busy(true, S.files.orig ? 'Analysing your take and lining it up with the reference…' : 'Analysing pitch, notes, key and issues…');
  try {
    await loadSession(await api('/api/session', fd, true), { ...S.files });
  } catch (e) {
    toast('Could not analyse the audio. ' + e.message, 6000);
  } finally {
    busy(false);
  }
}

function setView(hasSession) {
  document.body.dataset.state = hasSession ? 'session' : 'empty';
  $('#welcome').hidden = hasSession;
  $('#workspace').hidden = !hasSession;
  $('#sessionFiles').hidden = !hasSession;
}

async function loadSession(d, files = { take: null, orig: null }) {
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
    files: { ...files }, loaded: { ...files }, exported: false, adjusting: false,
  });
  setView(true);
  resize();                                  // the canvas was hidden until now: measure it before fitting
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
  $('#resumeBar').hidden = true;
  $('#legendReference').hidden = !d.cover;
  $('#mOrig').disabled = !d.cover;
  $('#mOrigLabel').title = d.cover ? "Match the reference vocal's pitch" : 'Add a reference vocal to use this target';
  $('#playOrig').disabled = $('#playOrig').hidden = !d.cover;
  $$('#playMine, #playToggle, #loop, #zoomOut, #zoomFit, #zoomIn, #scroll, .tool').forEach(e => e.disabled = false);
  $('#clockDur').textContent = '/ ' + fmtClock(d.duration);
  renderMeta(d);
  updateFiles();
  refreshAll();
  cv.focus({ preventScroll: true });
}

function renderMeta(d) {
  const k = d.key, c = d.cover, chips = [];
  const chip = (cls, html, title) => { const e = el('span', 'meta-chip ' + cls); e.title = title; e.append(...html); chips.push(e); };
  const b = text => el('b', null, text);
  chip('key', [b(k.name)], 'Detected key. "Song key" fixes pull notes toward this scale.');
  chip('', [b(`${k.offset >= 0 ? '+' : '−'}${Math.abs(k.offset).toFixed(0)}¢`), ' tuning'], 'Your overall tuning offset from A440 in cents. Note snapping follows it so fixes still fit your track.');
  chip('', [b(String(d.notes.length)), ' notes'], 'Notes detected in the take');
  chip('', [b(d.duration.toFixed(1) + ' s')], 'Length of the take');
  if (c) {
    const oct = c.octave_shift_c ? `, ${c.octave_shift_c > 0 ? '+' : ''}${c.octave_shift_c / 1200} octave` : '';
    chip('ref', [el('i'), 'Reference lined up ', b(`${c.lag_ms} ms${oct}`)], `The reference vocal${c.name ? ` (${c.name})` : ''} is time-aligned to your take. Offset ${c.lag_ms} ms${oct}.`);
  }
  $('#info').replaceChildren(...chips);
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
} else {
  window.addEventListener('beforeunload', e => { if ((S.edits.length && !S.exported) || S.preview.length) { e.preventDefault(); e.returnValue = ''; } });
}
function setRange() {
  const v = [...S.sess.pitch, ...(S.sess.cover?.pitch_warped || [])].filter(x => x != null).sort((a, b) => a - b);
  if (!v.length) { S.range = { lo: 48, hi: 72 }; return; }
  const lo = v[Math.floor(v.length * 0.01)] / 100, hi = v[Math.floor(v.length * 0.99)] / 100;
  S.range = { lo: Math.floor(lo - 2), hi: Math.ceil(hi + 2) };
}
function fit() { if (!S.sess) return; S.view.t0 = 0; S.view.pps = Math.max(1, W - GUT - 8) / S.sess.duration; syncScroll(); draw(); }

// ------------------------------------------------------------------ drawing
function line(arr, color, width, alpha, onlyIn) {
  const i0 = Math.max(0, Math.floor(S.view.t0 * 100) - 1), i1 = Math.min(arr.length, Math.ceil(xt(W) * 100) + 1);
  g.strokeStyle = color; g.lineWidth = width; g.globalAlpha = alpha; g.lineJoin = 'round'; g.lineCap = 'round'; g.beginPath(); let pen = false;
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
function vline(t, color, top, bot, w = 1) { const x = tx(t); if (x < GUT || x > W) return; g.fillStyle = color; g.fillRect(x - w / 2, top, w, bot - top); }
const fixedIds = () => new Set(S.edits.map(e => e.id));
const previewIds = () => new Set(S.preview.map(e => e.id));
function draw() {
  updateClock();
  g.clearRect(0, 0, W, H);
  if (!S.sess) return;
  const d = S.sess, rh = rowH(), top = rollTop(), bot = rollBot();
  // piano-roll rows
  g.font = '10px system-ui, -apple-system, sans-serif';
  for (let m = S.range.lo; m <= S.range.hi; m++) {
    const y = cy(m * 100) - rh / 2, pc = ((m % 12) + 12) % 12, black = [1, 3, 6, 8, 10].includes(pc);
    g.fillStyle = black ? '#0c1118' : '#111721'; g.fillRect(GUT, y, W - GUT, rh);
    g.fillStyle = black ? '#121823' : '#19212d'; g.fillRect(0, y, GUT - 1, rh);
    if (rh >= 10 || pc === 0) { g.fillStyle = pc === 0 ? '#dfe6f0' : '#7b889b'; g.fillText(noteName(m * 100), 8, y + rh / 2 + 3.5); }
    g.fillStyle = pc === 0 ? '#ffffff14' : '#ffffff06'; g.fillRect(GUT, y + rh - 1, W - GUT, 1);
  }
  // time grid
  const steps = [0.1, 0.25, 0.5, 1, 2, 5, 10, 15, 30, 60]; const st = steps.find(s => s * S.view.pps >= 70) || 60;
  g.fillStyle = '#ffffff07';
  for (let t = Math.ceil(S.view.t0 / st) * st; t < xt(W); t += st) g.fillRect(tx(t), top, 1, bot - top);
  // region spans
  const fixed = fixedIds(), pending = previewIds();
  const flags = S.layers.flags ? allFlags().filter(f => !S.hiddenFlags.has(f.id)) : [];
  for (const f of flags) {
    const on = S.selItem === f.id || S.editingId === 'f' + f.id;
    const rgb = fixed.has('f' + f.id) ? '79,214,156' : SEV_RGB[f.severity] || SEV_RGB.check;
    span(f.start, f.end, `rgba(${rgb},${on ? 0.16 : 0.045})`);
  }
  if (S.layers.marks) for (const m of S.marks) span(m.start, m.end, 'rgba(184,146,240,.13)');
  for (const e of S.edits) span(e.start, e.end, 'rgba(79,214,156,.07)');
  for (const e of S.preview) span(e.start, e.end, 'rgba(126,170,255,.12)');
  if (S.sel) span(S.sel.a, S.sel.b, 'rgba(126,170,255,.13)', 0, bot);
  // waveform lane
  g.fillStyle = '#0b1017'; g.fillRect(GUT, 0, W - GUT, WAVE_H);
  g.fillStyle = '#121823'; g.fillRect(0, 0, GUT - 1, WAVE_H);
  const P = d.peaks, mid = WAVE_H / 2, sc = (WAVE_H / 2 - 5) * S.peakScale;
  const grad = g.createLinearGradient(0, 4, 0, WAVE_H - 4); grad.addColorStop(0, '#79b3ff'); grad.addColorStop(0.5, '#4f86d6'); grad.addColorStop(1, '#79b3ff');
  g.fillStyle = grad;
  for (let x = GUT; x < W; x++) {
    const i0 = Math.floor(xt(x) * 100), i1 = Math.max(i0 + 1, Math.floor(xt(x + 1) * 100));
    if (i0 >= P.max.length || i1 < 0) continue;
    let lo = 0, hi = 0; for (let i = Math.max(0, i0); i < Math.min(P.max.length, i1); i++) { lo = Math.min(lo, P.min[i]); hi = Math.max(hi, P.max[i]); }
    g.fillRect(x, mid - hi * sc, 1, Math.max(1, (hi - lo) * sc));
  }
  for (const e of S.edits) span(e.start, e.end, 'rgba(79,214,156,.55)', WAVE_H - 3, WAVE_H);
  for (const e of S.preview) span(e.start, e.end, 'rgba(126,170,255,.8)', WAVE_H - 3, WAVE_H);
  if (S.sel) span(S.sel.a, S.sel.b, 'rgba(126,170,255,.18)', 0, WAVE_H);
  g.fillStyle = '#6c7b91'; g.font = '600 9px system-ui, -apple-system, sans-serif'; g.fillText('WAVE', 8, 14);
  // issues lane
  g.fillStyle = '#0e131b'; g.fillRect(0, WAVE_H, W, LANE);
  g.fillStyle = '#ffffff0d'; g.fillRect(0, WAVE_H, W, 1); g.fillRect(0, top - 1, W, 1);
  g.fillStyle = '#6c7b91'; g.fillText('ISSUES', 8, WAVE_H + 12);
  for (const f of flags) {
    const x0 = Math.max(GUT, tx(f.start)), x1 = Math.min(W, tx(f.end)); if (x1 <= x0) continue;
    const on = S.selItem === f.id || S.editingId === 'f' + f.id, done = fixed.has('f' + f.id);
    const rgb = done ? '79,214,156' : SEV_RGB[f.severity] || SEV_RGB.check;
    g.fillStyle = `rgba(${rgb},${on ? 1 : done ? 0.55 : 0.8})`;
    roundRect(x0, WAVE_H + 5, Math.max(3, x1 - x0 - 1), LANE - 10, 3); g.fill();
    if (pending.has('f' + f.id)) { g.strokeStyle = '#7eaaff'; g.lineWidth = 1.5; g.stroke(); }
    if (on) { g.strokeStyle = '#fff'; g.lineWidth = 1.5; g.stroke(); }
  }
  if (S.layers.marks) for (const m of S.marks) span(m.start, m.end, 'rgba(184,146,240,.9)', top - 3, top - 1);
  // reference (cover)
  if (d.cover && S.layers.reference) {
    for (const n of d.cover.notes) { const x0 = tx(n.start), x1 = tx(n.end); if (x1 < GUT || x0 > W) continue; g.strokeStyle = 'rgba(255,127,138,.5)'; g.lineWidth = 1; roundRect(x0, cy(n.centre) - rh * 0.42, x1 - x0, rh * 0.84, 3); g.stroke(); }
    line(d.cover.pitch_warped, '#ff7f8a', 3, 0.33);
  }
  // my notes (+ moved notes, auto targets of flagged notes)
  for (const n of d.notes) {
    if (n.centre == null) continue;
    const x0 = tx(n.start), x1 = tx(n.end); if (x1 < GUT || x0 > W) continue;
    const moved = S.manual[n.i], showNote = S.layers.notes || moved != null || S.tool === 'notes';
    if (showNote) {
      g.fillStyle = moved != null ? 'rgba(120,138,165,.2)' : 'rgba(120,138,165,.42)';
      roundRect(x0 + 1, cy(n.centre) - rh * 0.35, Math.max(2, x1 - x0 - 2), rh * 0.7, 3); g.fill();
    }
    if (moved != null) {
      g.fillStyle = 'rgba(255,159,67,.88)'; roundRect(x0 + 1, cy(moved) - rh * 0.35, Math.max(2, x1 - x0 - 2), rh * 0.7, 3); g.fill();
      g.strokeStyle = '#ff9f43'; g.lineWidth = 1; g.setLineDash([3, 3]); g.beginPath(); g.moveTo((x0 + x1) / 2, cy(n.centre)); g.lineTo((x0 + x1) / 2, cy(moved)); g.stroke(); g.setLineDash([]);
      if (x1 - x0 > 30) { g.fillStyle = '#1a1206'; g.font = '600 10px system-ui, -apple-system, sans-serif'; g.fillText(noteName(moved) + fmtC(moved), x0 + 5, cy(moved) + 3.5); }
    } else if (S.layers.notes && n.flags.length && n.target != null) {
      g.strokeStyle = 'rgba(255,255,255,.45)'; g.lineWidth = 1; g.setLineDash([2, 3]); g.beginPath(); g.moveTo(x0, cy(n.target)); g.lineTo(x1, cy(n.target)); g.stroke(); g.setLineDash([]);
    }
    if (S.tool === 'notes' && S.noteFocus === n.i) {
      g.strokeStyle = '#e1edff';
      g.lineWidth = 1.5;
      g.strokeRect(x0 + 1, cy(moved ?? n.centre) - rh * 0.38, Math.max(2, x1 - x0 - 2), rh * 0.76);
    }
  }
  line(d.pitch, '#5aa9ff', 1.7, 0.95);
  if (S.plan) line(S.plan, '#4fd69c', 2, 0.95, S.planRegions);
  // selection edges + length label
  if (S.sel) {
    vline(S.sel.a, '#7eaaff', 0, bot); vline(S.sel.b, '#7eaaff', 0, bot);
    const label = (S.sel.b - S.sel.a).toFixed(2) + ' s', x = (Math.max(GUT, tx(S.sel.a)) + Math.min(W, tx(S.sel.b))) / 2;
    g.font = '600 10px system-ui, -apple-system, sans-serif';
    const w = g.measureText(label).width + 12;
    if (tx(S.sel.b) - tx(S.sel.a) > w + 4) { g.fillStyle = '#7eaaff'; roundRect(x - w / 2, 4, w, 15, 7); g.fill(); g.fillStyle = '#0b1020'; g.fillText(label, x - w / 2 + 6, 15); }
  }
  // ruler
  g.fillStyle = '#0e131b'; g.fillRect(0, bot, W, RULER);
  g.fillStyle = '#ffffff10'; g.fillRect(0, bot, W, 1);
  g.fillStyle = '#7b889b'; g.font = '10px system-ui, -apple-system, sans-serif';
  for (let t = Math.ceil(S.view.t0 / st) * st; t < xt(W); t += st) { const x = tx(t); if (x < GUT) continue; g.fillRect(x, bot, 1, 5); g.fillText(t.toFixed(st < 1 ? 2 : 0) + 's', x + 4, bot + 14); }
  // playhead
  const ph = playheadT(), px = tx(ph);
  if (px >= GUT && px <= W) {
    g.fillStyle = S.play ? '#ffffff' : '#ffffffa0'; g.fillRect(px - 0.75, 0, 1.5, bot);
    g.beginPath(); g.moveTo(px - 5, 0); g.lineTo(px + 5, 0); g.lineTo(px, 6); g.closePath(); g.fill();
  }
}
function fmtC(c) { const d = Math.round(c - Math.round(c / 100) * 100); return d ? (d > 0 ? ' +' : ' ') + d + 'c' : ''; }
function roundRect(x, y, w, h, r) { r = Math.min(r, w / 2, h / 2); g.beginPath(); g.moveTo(x + r, y); g.arcTo(x + w, y, x + w, y + h, r); g.arcTo(x + w, y + h, x, y + h, r); g.arcTo(x, y + h, x, y, r); g.arcTo(x, y, x + w, y, r); g.closePath(); }
function updateClock() { if (S.sess) $('#clockNow').textContent = fmtClock(playheadT()); }

// layer toggles
function applyLayers() {
  for (const b of $$('[data-layer]')) b.setAttribute('aria-pressed', S.layers[b.dataset.layer]);
}
$$('[data-layer]').forEach(b => b.onclick = () => {
  S.layers[b.dataset.layer] = !S.layers[b.dataset.layer];
  localStorage.setItem(LAYERS_KEY, JSON.stringify(S.layers));
  applyLayers(); draw();
});
applyLayers();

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

// ------------------------------------------------------------------ mouse: select, seek, move notes, pick issues
let drag = null;
function noteAt(x, y) {
  const t = xt(x), c = yc(y);
  return S.sess.notes.find(n => n.centre != null && t >= n.start && t <= n.end && Math.abs((S.manual[n.i] ?? n.centre) - c) <= 60);
}
const inLane = y => y >= WAVE_H && y < rollTop();
function flagAt(x) {
  if (!S.layers.flags) return null;
  const t = xt(x), slop = 3 / S.view.pps;
  return allFlags().find(f => !S.hiddenFlags.has(f.id) && t >= f.start - slop && t <= f.end + slop);
}
cv.addEventListener('pointerdown', e => {
  if (!S.sess || e.button !== 0 || !e.isPrimary || e.offsetX < GUT) return;
  cv.focus({ preventScroll: true });
  S.selectionAnchor = null;
  const x = e.offsetX, y = e.offsetY;
  if (inLane(y)) { const f = flagAt(x); if (f) { pickFlag(f); return; } }
  cv.setPointerCapture(e.pointerId);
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
    S.manual[drag.n.i] = c; drag.moved = true; draw(); hover(e.clientX, e.clientY, `${noteName(c)}${fmtC(c)}  (sung ${noteName(drag.n.centre)}${fmtC(drag.n.centre)})`);
    return;
  }
  if (S.sess && x >= GUT && x <= W && y >= 0 && y <= H && !drag) {
    const t = xt(x), lines = [fmt(t) + (y > rollTop() && y < rollBot() ? ' · ' + noteName(yc(y)) : '')];
    const f = S.layers.flags && allFlags().find(f => !S.hiddenFlags.has(f.id) && t >= f.start && t <= f.end);
    if (f) lines.push(`${kindLabel(f.kind)}: ${f.reason}` + (inLane(y) ? ' — click to select' : ''));
    const m = S.layers.marks && S.marks.find(m => t >= m.start && t <= m.end); if (m) lines.push('Your mark: ' + (MARK_LABEL[m.tag] || m.tag) + (m.comment ? ` (${m.comment})` : ''));
    hover(e.clientX, e.clientY, lines.join('\n'));
    cv.style.cursor = inLane(y) ? (flagAt(x) ? 'pointer' : 'default') : S.tool === 'notes' && y > rollTop() && noteAt(x, y) ? 'ns-resize' : 'crosshair';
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
function hover(x, y, txt) {
  const h = $('#hover'); h.textContent = txt; h.style.display = 'block';
  const r = h.getBoundingClientRect();
  h.style.left = Math.min(x + 14, innerWidth - r.width - 8) + 'px'; h.style.top = Math.min(y + 14, innerHeight - r.height - 8) + 'px';
}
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
  if (t === 'notes') focusNote();
  updateGuide();
  draw();
}

// ------------------------------------------------------------------ playback
const sourceReady = src => !!S.bufs[src];
function playSrc(src) {
  if (!S.sess) return;
  if (src === 'orig' && !S.bufs.orig) return toast('Add a reference vocal to hear it here.');
  if (src === 'render' && !S.bufs.render) return toast('Preview a fix first.');
  if (S.play && S.play.src !== src) return play(src, S.play.ta, S.play.tb, playheadT());   // A/B: switch sources without losing your place
  const a = S.sel ? S.sel.a : (S.playhead < S.sess.duration ? S.playhead : 0), b = S.sel ? S.sel.b : S.sess.duration;
  play(src, a, b);
}
function togglePlay() { if (!S.sess) return; S.play ? stop() : playSrc(sourceReady(S.lastSource) ? S.lastSource : 'take'); }
function play(src, ta, tb, from = ta) {
  ensureAudio(); stop();
  const buf = S.bufs[src]; if (!buf) return;
  const toBuf = t => clamp(src === 'orig' ? mapT(t) : t, 0, buf.duration);
  const oa = toBuf(ta), ob = toBuf(tb);
  if (ob - oa < 1 / buf.sampleRate) return toast(src === 'orig' ? 'No reference audio in this range.' : 'Select a longer range to play.');
  const os = from > ta && from < tb - 0.02 ? clamp(toBuf(from), oa, ob) : oa;
  const node = S.ac.createBufferSource(); node.buffer = buf; node.connect(S.ac.destination);
  const loop = $('#loop').checked;
  if (loop) { node.loop = true; node.loopStart = oa; node.loopEnd = ob; node.start(0, os); } else node.start(0, os, ob - os);
  S.play = { node, src, ta, tb, oa, ob, os, t: S.ac.currentTime, loop };
  node.onended = () => { if (S.play?.node === node) { S.play = null; S.playhead = tb; highlightPlay(); draw(); } };
  S.lastSource = src; highlightPlay(); tick(node);
}
function stop() { if (S.play) { const p = S.play; S.play = null; S.playhead = playheadT(p); try { p.node.stop(); } catch (e) {} } highlightPlay(); draw(); }
function playheadT(p = S.play) {
  if (!p) return S.playhead;
  const dur = p.ob - p.oa;
  let pos = p.os + (S.ac.currentTime - p.t);
  if (p.loop) pos = p.oa + ((pos - p.oa) % dur);
  return p.ta + clamp((pos - p.oa) / dur, 0, 1) * (p.tb - p.ta);
}
function tick(node) { if (S.play?.node !== node) return; draw(); requestAnimationFrame(() => tick(node)); }
function highlightPlay() {
  const controls = { take: '#playMine', orig: '#playOrig', render: '#playFixed' };
  for (const [source, selector] of Object.entries(controls)) {
    $(selector).classList.toggle('active', S.play?.src === source);
    $(selector).classList.toggle('source-current', !S.play && S.lastSource === source);
  }
  const playing = !!S.play;
  $('#playToggle').classList.toggle('playing', playing);
  $('#playToggle').setAttribute('aria-label', playing ? 'Stop' : 'Play');
  $('#abBefore').classList.toggle('active', S.play?.src === 'take');
  $('#abAfter').classList.toggle('active', S.play?.src === 'render');
}
$('#playMine').onclick = () => playSrc('take'); $('#playOrig').onclick = () => playSrc('orig'); $('#playFixed').onclick = () => playSrc('render');
$('#playToggle').onclick = togglePlay;
$('#loop').onchange = () => { if (S.play) play(S.play.src, S.play.ta, S.play.tb, playheadT()); };

// ------------------------------------------------------------------ repair controls
const knobs = { strength: '#kStrength', humanize: '#kHumanize', transition_ms: '#kTransition' };
const rangeLabel = (a, b) => `${fmt(a)} – ${fmt(b)}`;
const methodLabel = { auto: 'Song key', original: 'Reference', manual: 'My notes' };
const rendererLabel = { hifigan: 'HiFiGAN', 'td-psola': 'TD-PSOLA', soulx: 'SoulX-Singer' };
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
  const e = $(selector);
  e.nextElementSibling.textContent = selector === '#kTransition' ? e.value + ' ms' : Math.round(e.value * 100) + '%';
  setFill(e);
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
$('#kCoverMode').onchange = updateSel;
const hasSelection = () => !!S.sel && S.sel.b - S.sel.a > 0.03;
const selectedFlag = () => S.selItem ? allFlags().find(f => f.id === S.selItem) : S.editingId?.startsWith('f') ? allFlags().find(f => 'f' + f.id === S.editingId) : null;
function movedInSelection() {
  if (!S.sel) return 0;
  return S.sess.notes.filter(n => n.centre != null && n.end > S.sel.a && n.start < S.sel.b && S.manual[n.i] != null).length;
}
function methodHelp() {
  const help = $('#methodHelp');
  help.classList.remove('warn');
  const method = getMethod();
  if (method === 'auto') {
    help.replaceChildren('Pulls each note toward the nearest note in ', el('b', null, S.sess?.key.name || 'the song key'), '.');
  } else if (method === 'original') {
    help.textContent = $('#kCoverMode').value === 'curve'
      ? "Copies the reference's full pitch curve, including its slides and vibrato."
      : "Moves your notes onto the reference singer's notes, keeping some of your own movement.";
  } else {
    const n = movedInSelection();
    if (n) { help.replaceChildren('Uses the ', el('b', null, plural(n, 'note')), ' you moved in this range.'); return; }
    help.classList.add('warn');
    const link = el('button', 'inline-link', 'Move notes');
    link.type = 'button'; link.onclick = () => setTool('notes');
    help.replaceChildren('No moved notes here yet. Switch to ', link, ' (N) and drag a note up or down.');
  }
}
function updateSel() {
  const selected = hasSelection(), flag = selectedFlag(), panel = $('#pSel');
  panel.classList.toggle('has-sel', selected);
  panel.classList.toggle('reviewing', S.preview.length > 0);
  panel.classList.toggle('adjusting', S.adjusting);
  $('#btnAdjust').setAttribute('aria-expanded', S.adjusting);
  $('#selTitle').textContent = S.editingId ? 'Edit accepted fix' : 'Fix selection';
  $('#selRange').textContent = selected ? `${rangeLabel(S.sel.a, S.sel.b)} · ${(S.sel.b - S.sel.a).toFixed(2)} s` : 'No selection';
  const hint = $('#selectionHint');
  if (selected && flag) {
    const box = el('div', 'sel-context');
    const body = el('div');
    body.append(el('b', null, kindLabel(flag.kind)), el('span', null, flag.reason));
    box.append(el('i', 'sev ' + (fixedIds().has('f' + flag.id) ? 'fix' : flag.severity)), body);
    hint.replaceChildren(box);
  } else if (S.editingId) {
    hint.textContent = 'Change the settings and preview again to update this fix.';
  } else if (selected) {
    hint.textContent = 'Choose what pitch to aim for, then preview the fix.';
  } else if (!S.preview.length) {
    const next = S.sess && nextOpenFlag();
    hint.replaceChildren(S.edits.length ? 'Pick another issue below, or drag across the editor to select any region.' : 'Pick an issue from the list below, or drag across the editor to select any region.');
    if (next) {
      const go = el('button', 'btn sm next-issue');
      go.type = 'button';
      go.append(el('span', null, `Go to ${S.edits.length ? 'next' : 'first'} issue: ${kindLabel(next.kind)} at ${fmt(next.start)}`), el('kbd', null, ']'));
      go.onclick = () => { const card = pickFlag(next); card?.querySelector('.item-main').focus({ preventScroll: true }); };
      hint.append(go);
    }
  } else {
    hint.textContent = '';
  }
  $('#repairControls').disabled = !S.sess;
  $('#coverModeWrap').hidden = getMethod() !== 'original';
  $('#rendererWrap').hidden = sessionRenderers().length < 2;
  for (const option of $$('#kRenderer option')) option.hidden = option.disabled = !sessionRenderers().includes(option.value);
  $('#btnPreview').disabled = !selected;
  $('#btnPreview .lbl').textContent = S.editingId ? 'Preview changes' : S.preview.length ? 'Preview again' : 'Preview fix';
  $('#btnMark').disabled = !selected;
  if (S.sess) methodHelp();
  for (const item of $$('.item[data-region]')) {
    const id = item.dataset.region;
    const active = id === S.editingId || id === S.selItem || (!!S.editingId && 'f' + id === S.editingId && item.closest('#listFlags'));
    item.classList.toggle('sel', !!active);
    item.querySelector('.item-main').setAttribute('aria-pressed', !!active);
  }
  updateGuide();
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
    $('#reviewTitle').textContent = count === 1 ? 'Fix ready — have a listen' : `${count} fixes ready — have a listen`;
    $('#reviewDetail').textContent = count === 1
      ? `${rangeLabel(first.start, first.end)} · ${methodLabel[first.method]} · ${rendererLabel[activeEngine]}`
      : `${rendererLabel[activeEngine]} · plays the whole take so you can hear every fix in context.`;
    $('#btnAccept .lbl').textContent = count === 1 ? 'Accept fix' : `Accept all ${count}`;
  }
  $('#fixedLabel').textContent = count ? 'Preview' : 'Fixed';
  $('#playFixed').disabled = !S.bufs.render;
  $('#playFixed').title = count ? 'Listen to the preview (3)' : 'Listen to the fixed take (3)';
  const n = S.edits.length;
  $('#btnExport').disabled = !n;
  $('#pExport').classList.toggle('ready', n > 0 && !count);
  $('#exportStatus').textContent = n
    ? `${plural(n, 'fix', 'fixes')} ready${count ? ' · finish reviewing the preview first' : ''}`
    : 'Accept a fix to enable export.';
  const eligible = eligibleFlags().length;
  $('#btnFixAll').disabled = !eligible;
  $('#btnFixAll').textContent = eligible ? `Preview fixes for ${plural(eligible, 'remaining issue')}` : visibleFlags().length ? 'All issues handled' : 'No issues to fix';
  updateSteps();
}
function updateSteps() {
  const has = !!S.sess, edits = S.edits.length > 0, reviewing = S.preview.length > 0;
  const state = { load: has ? 'done' : 'current', fix: !has ? '' : edits && !reviewing ? 'done' : 'current', export: S.exported ? 'done' : edits && !reviewing ? 'current' : '' };
  for (const step of $$('.step')) {
    step.classList.toggle('done', state[step.dataset.step] === 'done');
    step.classList.toggle('current', state[step.dataset.step] === 'current');
    step.disabled = !has;
    if (state[step.dataset.step] === 'current') step.setAttribute('aria-current', 'step'); else step.removeAttribute('aria-current');
  }
}
$$('.step').forEach(step => step.onclick = () => {
  if (step.dataset.step === 'load') return $('#fileTake').click();
  if (step.dataset.step === 'fix') return focusList('flags');
  $('#pExport').scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  $('#btnExport').disabled ? toast('Accept at least one fix first.') : $('#btnExport').focus();
});
function updateGuide() {
  const guide = $('#guide'), text = $('#guideText');
  if (!S.sess) return;
  const kbd = k => el('kbd', null, k), b = t => el('b', null, t);
  guide.classList.toggle('is-review', S.preview.length > 0);
  if (S.preview.length) {
    text.replaceChildren('Listen with ', b('Before'), ' / ', b('After'), ' (', kbd('C'), ' switches without losing your place), then ', b('Accept'), ' or ', b('Discard'), '.');
  } else if (S.tool === 'notes') {
    text.replaceChildren('Drag a note up or down (', kbd('Shift'), ' for fine steps). Double-click resets it. Then press ', b('Preview fix'), '.');
  } else if (hasSelection()) {
    text.replaceChildren('Press ', kbd('Space'), ' to hear the selection, choose a target pitch, then ', b('Preview fix'), ' ', kbd('P'), '.');
  } else if (S.exported) {
    text.replaceChildren('Exported. Keep fixing if you like, then ', b('Export WAV'), ' again: each export includes every accepted fix.');
  } else if (S.edits.length && !eligibleFlags().length) {
    text.replaceChildren(`${plural(S.edits.length, 'fix', 'fixes')} accepted and no issues left. When you're happy, `, b('Export WAV'), ' ', kbd('E'), '.');
  } else if (S.edits.length) {
    text.replaceChildren(`${plural(S.edits.length, 'fix', 'fixes')} accepted. Pick the next issue with `, kbd(']'), ', or ', b('Export WAV'), ' when you are done.');
  } else {
    const n = visibleFlags().length;
    text.replaceChildren(n ? `Found ${plural(n, 'issue')} worth checking. Click one in the list or the ISSUES lane, or drag across the editor. ` : 'No issues found. Drag across the editor to select any region. ',
      kbd('Space'), ' plays.');
  }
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
      toast('Move a note in this range first: press N, then drag a note up or down.', 4200);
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
async function renderEdits(accepted, preview, message = 'Rendering the fix…', persist = false) {
  const edits = applyPreview(accepted, preview);
  stop();
  busy(true, edits.some(edit => edit.engine === 'soulx') ? 'Rendering with SoulX-Singer. This can take a while…' : message);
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
    if (!preview.length) S.adjusting = false;
    return true;
  } catch (error) {
    toast('Could not render the fix. ' + error.message, 6000);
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
function previewSpan() {
  const first = S.preview[0], single = S.preview.length === 1;
  return single ? [first.start, first.end] : [0, S.sess.duration];
}
function playPreview(src) {
  if (!S.preview.length) return;
  const [start, end] = previewSpan();
  const same = S.play && Math.abs(S.play.ta - start) < 1e-6 && Math.abs(S.play.tb - end) < 1e-6;
  play(src, start, end, same ? playheadT() : start);
}
function compare() {
  if (!S.preview.length) return;
  const current = S.play ? S.play.src : S.lastSource;
  playPreview(current === 'render' ? 'take' : 'render');
}
$('#abBefore').onclick = () => playPreview('take');
$('#abAfter').onclick = () => playPreview('render');
$('#btnAdjust').onclick = () => { S.adjusting = !S.adjusting; updateSel(); };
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
  S.adjusting = false;
  showRate(edit);
  refreshAll();
  playPreview('render');
};
$('#btnAccept').onclick = async () => {
  if (!S.preview.length) return;
  const count = S.preview.length;
  const accepted = applyPreview(S.edits, S.preview);
  if (desktop) {
    busy(true, 'Saving accepted fixes…');
    try {
      await saveAccepted(accepted);
    } catch (error) {
      toast('Could not save the accepted fixes. ' + error.message, 6000);
      return;
    } finally {
      busy(false);
    }
  }
  S.edits = accepted;
  S.preview = [];
  S.adjusting = false;
  S.exported = false;
  if (S.sel) S.playhead = S.sel.a;              // close the selection so the next issue is one click away
  S.sel = S.selItem = S.editingId = S.selectionAnchor = null;
  $('#expResult').replaceChildren();
  refreshAll();
  const left = eligibleFlags().length;
  toast((count === 1 ? 'Fix accepted.' : `${count} fixes accepted.`) + (left ? ` ${plural(left, 'issue')} left — press ] for the next.` : ' Ready to export.'), 3600, 'success');
};
$('#btnDiscard').onclick = async () => {
  const discarded = S.preview;
  if (!discarded.length || !await renderEdits(S.edits, [], 'Restoring accepted fixes…')) return;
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
  if (!batch.length || !await renderEdits(S.edits, batch, `Rendering fixes for ${plural(batch.length, 'issue')}…`)) return;
  showRate(null);
  refreshAll();
  $('#review').scrollIntoView({ block: 'nearest', behavior: 'smooth' });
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
$$('[data-rate]').forEach(button => button.onclick = () => setRating(S.rating === +button.dataset.rate ? 0 : +button.dataset.rate));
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
  if (!S.rating && !comment) return toast('Choose thumbs up or down, or write a comment.');
  const edit = ratedEdit, rating = S.rating;
  if (!await saveFeedback({ kind: 'fix_rating', rating: rating || null, comment, start: edit.start, end: edit.end, edit })) return;
  edit.rating = rating;
  if (ratedEdit === edit) showRate(null);
  refreshAll();
  toast('Thanks — feedback saved.', 2600, 'success');
};
$('#btnMark').onclick = async () => {
  if (!S.sel) return;
  const mark = { start: +S.sel.a.toFixed(3), end: +S.sel.b.toFixed(3), tag: $('#markTag').value, comment: $('#markComment').value };
  if (!await saveFeedback({ kind: 'problem_mark', ...mark })) return;
  S.marks.push(mark);
  $('#markComment').value = '';
  refreshAll();
  toast('Problem marked. Find it under My marks.', 2600, 'success');
};
async function flagWrong(flag) {
  if (!await saveFeedback({ kind: 'flag_wrong', start: flag.start, end: flag.end, flag })) return;
  S.hiddenFlags.add(flag.id);
  if (S.selItem === flag.id) { S.selItem = null; }
  refreshAll();
  toast('Issue dismissed. Thanks — this helps tune detection.', 2600, 'success');
}

// ------------------------------------------------------------------ region lists
function activateTab(name) {
  for (const tab of $$('.tab')) {
    const active = tab.dataset.tab === name;
    tab.classList.toggle('active', active);
    tab.setAttribute('aria-selected', active);
    tab.tabIndex = active ? 0 : -1;
    $(`#list${tab.dataset.tab[0].toUpperCase() + tab.dataset.tab.slice(1)}`).hidden = !active;
  }
  $('#flagActions').hidden = name !== 'flags';
  updateProgress();
}
$$('.tab').forEach(tab => {
  tab.onclick = () => activateTab(tab.dataset.tab);
  tab.onkeydown = e => {
    if (!['ArrowLeft', 'ArrowRight'].includes(e.key)) return;
    e.preventDefault(); e.stopPropagation();
    const tabs = $$('.tab'), next = tabs[(tabs.indexOf(tab) + (e.key === 'ArrowRight' ? 1 : -1) + tabs.length) % tabs.length];
    activateTab(next.dataset.tab); next.focus();
  };
});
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
function editSelect(edit) {
  setKnobs(edit);
  if (edit.method === 'manual') {
    for (const [key, value] of Object.entries(edit.targets)) {
      if (value !== S.sess.notes.find(note => note.i === +key)?.centre) S.manual[key] = value;
    }
  }
  selectRange(edit.start, edit.end, null, edit.method, 0);
  S.editingId = edit.id;
  updateSel();
  draw();
}
function pickFlag(f) {
  const edit = S.edits.find(e => e.id === 'f' + f.id);
  if (edit) editSelect(edit); else selectRange(f.start, f.end, f.id, f.src === 'cover' ? 'original' : 'auto');
  activateTab('flags');
  const card = $(`#listFlags .item[data-region="${f.id}"]`);
  card?.scrollIntoView({ block: 'nearest' });
  return card;
}
function item({ start, end, title, detail, id, select, actions, sev, badges = [], cls }) {
  const card = el('div', 'item' + (cls ? ' ' + cls : ''));
  if (id) card.dataset.region = id;
  const main = el('button', 'item-main');
  main.type = 'button';
  main.onclick = select;
  main.setAttribute('aria-pressed', 'false');
  if (sev) main.append(el('i', 'sev ' + sev));
  const head = el('span', 'k');
  head.append(el('span', 'k-text', title));
  for (const [kind, text] of badges) head.append(el('span', 'badge ' + kind, text));
  main.append(head);
  const sub = el('span', 'r');
  sub.append(el('span', 't', `${start.toFixed(2)}–${end.toFixed(2)}s`));
  if (detail) sub.append(' · ' + detail);
  main.append(sub);
  const buttons = el('div', 'acts');
  for (const [label, content, callback] of actions) {
    const button = el('button', content.startsWith('i:') ? 'icon-btn' : 'text-btn');
    button.type = 'button';
    button.title = label;
    button.setAttribute('aria-label', label);
    if (content.startsWith('i:')) button.append(icon(content.slice(2), '')); else button.textContent = content;
    button.onclick = callback;
    buttons.append(button);
  }
  card.append(main, buttons);
  return card;
}
function fillList(selector, elements, emptyIcon, emptyText) {
  const list = $(selector);
  if (elements.length) {
    list.replaceChildren(...elements);
  } else {
    const empty = el('div', 'list-empty');
    empty.append(icon(emptyIcon, ''), el('span', null, emptyText));
    list.replaceChildren(empty);
  }
}
async function removeEdit(edit) {
  const accepted = S.edits.filter(e => e.id !== edit.id);
  const preview = S.preview.filter(e => e.id !== edit.id);
  if (!await renderEdits(accepted, preview, 'Updating accepted fixes…', true)) return;
  if (S.editingId === edit.id) S.editingId = null;
  clearManualTargets([edit]);
  if (ratedEdit?.id === edit.id) showRate(null);
  S.exported = false;
  $('#expResult').replaceChildren();
  refreshAll();
  toast('Fix removed.');
}
function updateProgress() {
  const box = $('#listProgress');
  if (!S.sess || $('#listFlags').hidden) { box.hidden = true; return; }
  const flags = visibleFlags(), fixed = fixedIds(), done = flags.filter(f => fixed.has('f' + f.id)).length, dismissed = S.hiddenFlags.size;
  box.hidden = !flags.length && !dismissed;
  if (box.hidden) return;
  const text = $('#progressText');
  const summary = el('span');
  summary.append(el('b', null, `${done} of ${flags.length}`), ' fixed');
  text.replaceChildren(summary, el('span', null, dismissed ? `${dismissed} dismissed` : ''));
  $('#progressFill').style.width = (flags.length ? (done / flags.length) * 100 : 100) + '%';
}
function refreshLists() {
  if (!S.sess) return;
  const flags = visibleFlags(), fixed = fixedIds(), pending = previewIds();
  fillList('#listFlags', flags.map(f => {
    const isFixed = fixed.has('f' + f.id), isPending = pending.has('f' + f.id);
    const select = () => pickFlag(f);
    const badges = isPending ? [['pending', 'Previewing']] : isFixed ? [['fixed', 'Fixed']] : [[f.severity, f.severity === 'likely' ? 'Likely' : 'Check']];
    return item({ ...f, title: kindLabel(f.kind), detail: f.reason, select, sev: isFixed ? 'fix' : f.severity, badges, cls: isFixed ? 'is-fixed' : '', actions: [
      ['Play this region', 'i:play', () => { select(); playSrc(isFixed && S.bufs.render ? 'render' : 'take'); }],
      ...(isFixed ? [] : [['Not a problem: hide this issue and send feedback', 'Dismiss', () => flagWrong(f)]]),
    ] });
  }), 'check', 'No issues to review. Drag across the editor to select any region you want to fix.');
  fillList('#listMarks', S.marks.map(mark => item({
    ...mark, title: MARK_LABEL[mark.tag] || mark.tag.replaceAll('_', ' '), detail: mark.comment, sev: 'mark',
    select: () => selectRange(mark.start, mark.end, null),
    actions: [['Remove this mark', 'i:x', () => { S.marks = S.marks.filter(m => m !== mark); refreshAll(); }]],
  })), 'flag', 'Select a region and use “Report a problem” to leave yourself a note.');
  fillList('#listEdits', S.edits.map(edit => item({
    ...edit, id: edit.id, sev: 'fix',
    title: methodLabel[edit.method],
    badges: edit.rating ? [[edit.rating > 0 ? 'fixed' : 'likely', edit.rating > 0 ? 'Good' : 'Needs work']] : [],
    detail: `${rendererLabel[engineOf(edit)]} · ${Math.round(edit.strength * 100)}% strength` +
      (edit.method === 'original' ? (edit.cover_mode === 'notes' ? ' · notes' : ' · full curve') : ''),
    select: () => editSelect(edit),
    actions: [
      ['Play this fix', 'i:play', () => play('render', edit.start, edit.end)],
      ['Remove this fix', 'i:x', () => removeEdit(edit)],
    ],
  })), 'wand', 'Fixes you accept appear here. Click one to adjust it later.');
  $('#nFlags').textContent = flags.length;
  $('#nMarks').textContent = S.marks.length;
  $('#nEdits').textContent = S.edits.length;
  updateProgress();
}
function refreshAll() {
  refreshLists();
  updateSel();
  updateReview();
  highlightPlay();
  draw();
}

// ------------------------------------------------------------------ export
$('#expFolder').value = localStorage.getItem('vf_folder') || '';
$('#btnExport').onclick = async () => {
  if (!S.edits.length) return;
  if (S.preview.length && !window.confirm('A preview is still waiting for Accept or Discard. Export only the accepted fixes?')) return;
  const folder = $('#expFolder').value.trim();
  localStorage.setItem('vf_folder', folder);
  busy(true, S.edits.some(edit => edit.engine === 'soulx') ? 'Exporting with SoulX-Singer…' : 'Exporting your fixed take…');
  try {
    const response = await api(`/api/session/${S.sess.sid}/export`, {
      edits: S.edits, folder: folder || null, name: $('#expName').value.trim() || null,
    });
    const link = el('a', 'btn sm success');
    link.href = response.download;
    link.download = decodeURIComponent(response.download.split('/').pop());
    link.append(icon('download'), desktop ? 'Save WAV…' : 'Download again');
    const result = $('#expResult');
    const name = decodeURIComponent(response.download.split('/').pop());
    result.replaceChildren(el('strong', null, `Exported ${name}`));
    if (response.saved_to) result.append(el('div', null, `Copy saved to ${response.saved_to}`));
    result.append(link);
    S.exported = true;
    updateSteps(); updateGuide();
    link.click();
    toast(desktop ? 'WAV exported. Choose where to save it.' : 'WAV exported and downloading.', 3200, 'success');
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

function nextOpenFlag() {
  const open = eligibleFlags().filter(f => !previewIds().has('f' + f.id));
  return open.find(f => f.start >= S.playhead - 0.01) || open[0] || null;
}
function browseFlag(direction) {
  const flags = visibleFlags();
  if (!flags.length) return;
  const index = flags.findIndex(flag => flag.id === S.selItem || 'f' + flag.id === S.editingId);
  if (index === -1 && direction > 0 && nextOpenFlag()) { pickFlag(nextOpenFlag())?.querySelector('.item-main').focus({ preventScroll: true }); return; }
  const selection = index === -1 ? (direction > 0 ? 0 : flags.length - 1) : clamp(index + direction, 0, flags.length - 1);
  const card = pickFlag(flags[selection]);
  card?.querySelector('.item-main').focus({ preventScroll: true });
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
    ['Space', 'Play or stop', togglePlay],
    ['1', 'Listen to mine', '#playMine'], ['2', 'Listen to the reference', '#playOrig'], ['3', 'Listen to the preview or fixed take', '#playFixed'],
    ['l', 'Toggle loop', '#loop'], ['Escape', 'Stop, or clear the selection', escapeEditor],
  ]],
  ['Files and export', [
    ['o', 'Open a take', '#fileTake'], ['Shift+o', 'Open a reference', '#fileOrig'], ['a', 'Analyse', analyse],
    ['e', 'Go to Export WAV', () => { $('#pExport').scrollIntoView({ block: 'nearest' }); $('#btnExport').focus(); }],
  ]],
  ['Timeline and issues', [
    ['s', 'Select tool', '[data-tool=select]'], ['n', 'Move notes tool', '[data-tool=notes]'],
    ['ArrowLeft', 'Move cursor or focus previous note', () => moveCursor(-1, false), true],
    ['ArrowRight', 'Move cursor or focus next note', () => moveCursor(1, false), true],
    ['Shift+ArrowLeft', 'Extend selection left', () => moveCursor(-1, true), true],
    ['Shift+ArrowRight', 'Extend selection right', () => moveCursor(1, true), true],
    ['ArrowUp', 'Raise focused note a semitone', () => nudgeNote(100), true],
    ['ArrowDown', 'Lower focused note a semitone', () => nudgeNote(-100), true],
    ['Shift+ArrowUp', 'Raise note by one cent', () => nudgeNote(1), true],
    ['Shift+ArrowDown', 'Lower note by one cent', () => nudgeNote(-1), true],
    ['[', 'Previous issue', () => browseFlag(-1), true], [']', 'Next issue', () => browseFlag(1), true],
    ['-', 'Zoom out', '#zoomOut', true], ['+', 'Zoom in', '#zoomIn', true], ['f', 'Fit the whole take', '#zoomFit'],
  ]],
  ['Review', [
    ['p', 'Preview a fix for the selection', '#btnPreview'], ['Shift+p', 'Preview fixes for all issues', '#btnFixAll'],
    ['c', 'Switch between before and after', () => compare()],
    ['r', 'Try the next renderer', () => {
      if (!S.preview.length) return;
      const engines = sessionRenderers();
      const current = engines.indexOf(engineOf(S.preview[0]));
      auditionRenderer(engines[(current + 1) % engines.length]);
    }],
    ['Enter', 'Accept the preview', '#btnAccept'], ['d', 'Discard the preview', '#btnDiscard'],
    ['m', 'Report a problem', () => { if (!$('#btnMark').disabled) { $('#markOptions').open = true; $('#markTag').focus(); } }],
    ['Shift+1', 'Show issues', () => focusList('flags')], ['Shift+2', 'Show my marks', () => focusList('marks')],
    ['Shift+3', 'Show fixes', () => focusList('edits')], ['?', 'Show shortcuts', '#btnShortcuts'],
  ]],
];
const shortcuts = new Map(shortcutGroups.flatMap(([, commands]) => commands.map(command => [command[0], command])));
const displayKey = key => key.replace('ArrowLeft', '←').replace('ArrowRight', '→').replace('ArrowUp', '↑').replace('ArrowDown', '↓').replace('Escape', 'Esc')
  .replace(/(^|\+)([a-z])$/i, (_, prefix, letter) => prefix + letter.toUpperCase());
for (const [name, commands] of shortcutGroups) {
  const section = el('section');
  const list = el('dl');
  for (const [key, description, action] of commands) {
    const row = el('div', 'shortcut-row');
    const keys = el('dd');
    for (const [i, part] of displayKey(key).split('+').entries()) { if (i) keys.append(' '); keys.append(el('kbd', null, part)); }
    if (typeof action === 'string') {
      const control = $(action);
      if (control) control.setAttribute('aria-keyshortcuts', displayKey(key));
    }
    row.append(el('dt', null, description), keys);
    list.append(row);
  }
  section.append(el('h3', null, name), list);
  $('#shortcutList').append(section);
}

window.addEventListener('keydown', event => {
  const target = event.target;
  if (S.busy || shortcutDialog.open || event.isComposing || event.ctrlKey || event.metaKey || event.altKey ||
      !(target instanceof Element) || target.closest('input:not([type=checkbox]):not([type=radio]):not([type=range]), select, textarea, [contenteditable]')) return;
  if (target.closest('input[type=range], input[type=radio]') && event.key.startsWith('Arrow')) return;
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
updateFiles();
updateSel();
updateSteps();
