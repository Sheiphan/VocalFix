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
  off_original: 'Pitch mismatch', off_pitch: 'Off key', shaky: 'Shaky pitch', drift: 'Pitch drift',
  late_landing: 'Slow to land', uncertain: 'Unclear pitch', large_correction: 'Large correction',
  flattened: 'Flattened expression', step_transition: 'Abrupt transition',
};
const kindLabel = kind => FLAG_LABEL[kind] || kind.replaceAll('_', ' ');
const MARK_LABEL = { off_pitch: 'Off pitch', shaky: 'Shaky', robotic: 'Sounds robotic', timing: 'Timing', missing: 'Something missing', other: 'Other' };
const SEV_RGB = { likely: '255,125,110', check: '242,181,79' };
const CHECK_LABEL = { abrupt: 'Abrupt pitch change', stray: 'Rendered pitch strays', clip: 'Clipping', peak: 'Louder peak' };
const SPOT_CONTEXT = 0.35, PHRASE_CONTEXT = 0.4;      // seconds of surrounding audio when looping a spot or a batch phrase
const pct = v => Math.round(v * 100) + '%';

const LAYERS_KEY = 'vf_layers';
const S = {
  files: { take: null, orig: null }, loaded: { take: null, orig: null }, sess: null, view: { t0: 0, pps: 100 }, range: { lo: 48, hi: 72 },
  sel: null, selectionAnchor: null, noteFocus: null, noteSelection: new Set(), tool: 'select', edits: [], preview: [], editingId: null,
  plan: null, planRegions: [], manual: {}, marks: [], exported: false, adjusting: false,
  hiddenFlags: new Set(), selItem: null, play: null, playhead: 0, bufs: {}, ac: null, rating: 0,
  lastSource: 'take', busy: false, peakScale: 1,
  // live review: what the current render was made from, advisory checks, the focused batch phrase and looped spot
  cache: new Map(), heard: [], heardKey: null, pending: false, checks: [], measured: null, dismissedChecks: new Set(),
  batchFocus: null, spot: null, protected: [],
  clipFocus: null, clipboard: null, curves: [], curveFocus: null, snap: localStorage.getItem('vf_snap') === '1',     // drawn pitch lines
  timings: [], timingFocus: null, lyricSuggestions: [], beats: null, click: { on: false, buf: null }, sung: null, timed: [],   // timing pins
  backing: { buf: null, name: null, on: false, gain: +(localStorage.getItem('vf_backing_gain') ?? 0.6) },
  song: { audition: localStorage.getItem('vf_audition') !== '0', guide: false, buf: null },     // hear dragged notes; play the chords
  project: null, together: false, others: new Map(), hearAll: localStorage.getItem('vf_hear_tracks') !== '0',      // the song's other tracks
  layers: { beats: true, tracks: true, details: false, events: false, scale: true, notes: true, reference: true, flags: true, marks: true, measured: false, ...JSON.parse(localStorage.getItem(LAYERS_KEY) || '{}') },
};

// History stores editable state, while rendered audio stays in the render cache.
const undoHistory = [];
const EDIT_STATE = ['edits', 'preview', 'manual', 'curves', 'timings', 'marks', 'protected'];
const EDIT_CONTEXT = ['sel', 'selItem', 'editingId', 'selectionAnchor', 'noteFocus', 'noteSelection', 'curveFocus', 'clipFocus',
  'timingFocus', 'batchFocus', 'spot', 'adjusting', 'tool'];
const MUSICAL = ['notes', 'key', 'events', 'song', 'settings'];        // what the server keeps about the take and the song
let controlUndo = null;
function editorSnapshot() {
  if (!S.sess) return null;
  return {
    session: S.sess,
    edits: structuredClone(Object.fromEntries(EDIT_STATE.map(key => [key, S[key]]))),
    hiddenFlags: [...S.hiddenFlags],
    dismissedChecks: [...S.dismissedChecks],
    settings: getKnobs(),
    method: getMethod(),
    context: structuredClone(Object.fromEntries(EDIT_CONTEXT.map(key => [key, S[key]]))),
    ratedId: ratedEdit?.id,
    arranged: S.sess.arranged,                                              // the newest change to the take's length
    ...Object.fromEntries(MUSICAL.map(key => [key, S.sess[key]])),         // replaced as a whole when they change
  };
}
function updateUndoButton() {
  const button = $('#btnUndo');
  const available = undoHistory.at(-1);
  button.hidden = $('#workspace').hidden;
  button.disabled = !available || S.busy || !!drag;
  button.title = available ? `Undo ${available.label} (⌘Z / Ctrl+Z)` : 'Undo (⌘Z / Ctrl+Z)';
}
const sameEditState = (a, b) => JSON.stringify(a) === JSON.stringify(b);
function rememberEdit(before, label) {
  const elsewhere = elsewhereDone;                      // other tracks changed in the same step
  elsewhereDone = null;
  if (!before || before.session !== S.sess) return;
  const after = editorSnapshot();
  if (!elsewhere && MUSICAL.every(key => before[key] === after[key]) && ['edits', 'hiddenFlags', 'dismissedChecks', 'settings', 'method'].every(key => sameEditState(before[key], after[key]))) return;
  undoHistory.push({ before, label, elsewhere });
  if (undoHistory.length > 50) undoHistory.shift();
  updateUndoButton();
}
function editorAction(label, run) {
  return (...args) => {
    const before = editorSnapshot();
    const done = run(...args);
    if (done instanceof Promise) return done.then(result => { rememberEdit(before, label); return result; });
    rememberEdit(before, label);
    return done;
  };
}
let undoing = false;              // an undo can take several requests; a second one waits its turn
async function undoEdit() {
  if (undoing || joining) return;
  undoing = true;
  try { await undoStep(); } finally { undoing = false; }
}
async function undoStep() {
  const action = undoHistory.at(-1);
  if (!action || S.busy || drag || $('#workspace').hidden || action.before.session !== S.sess) return;
  const target = action.before;
  const { edits, preview, protected: protectedRanges } = target.edits;
  if (action.elsewhere) {
    try { await undoElsewhere(action.elsewhere); action.elsewhere = null; } catch (error) { toast('Could not undo. ' + error.message, 6000); return; }
  }
  if (target.arranged !== S.sess.arranged) {
    try { await undoArrange(); } catch (error) { toast('Could not undo. ' + error.message, 6000); return; }
  }
  if (MUSICAL.some(key => target[key] !== S.sess[key])) {
    try { await restoreMusical(target); } catch (error) { toast('Could not undo. ' + error.message, 6000); return; }
  }
  const changedAccepted = !sameEditState(S.edits, edits);
  const persist = (changedAccepted || !sameEditState(S.protected, protectedRanges));
  const key = renderKey(applyPreview(edits, kept(preview)).map(wire), preview.length > 0);
  if (key !== S.heardKey || persist) {
    if (!await renderEdits(edits, preview, 'Undoing edit…', persist, protectedRanges)) return;
  } else {
    clearTimeout(liveTimer);
    ++renderSeq;
  }

  undoHistory.pop();
  Object.assign(S, target.edits, target.context, {
    hiddenFlags: new Set(target.hiddenFlags), dismissedChecks: new Set(target.dismissedChecks), pending: false,
  });
  if (changedAccepted) {
    S.exported = false;
    $('#expResult').replaceChildren();
  }
  setKnobs(target.settings);
  setMethod(target.method);
  setTool(target.context.tool);
  if (S.sel) revealRange(S.sel.a, S.sel.b);
  showRate([...S.preview, ...S.edits].find(edit => edit.id === target.ratedId));
  refreshAll();
  updateUndoButton();
  toast(`Undid ${action.label}.`);
}
$('#btnUndo').onclick = undoEdit;

// ------------------------------------------------------------------ layout
const cv = $('#cv'), g = cv.getContext('2d');
const GUT = 52, LANE = 22, RULER = 23;
let WAVE_H = 72;                         // slimmer when the window is short, so the piano roll keeps its room
let W = 0, H = 0;
function resize() {
  const r = cv.getBoundingClientRect(), d = devicePixelRatio || 1;
  if (!r.width || !r.height) return;
  const wasFit = S.sess && (W <= GUT + 8 || Math.abs(S.view.pps * S.sess.duration - (W - GUT - 8)) < 1);     // or it was loaded before there was a width to fit
  W = r.width; H = r.height; WAVE_H = H < 300 ? 42 : 72; cv.width = W * d; cv.height = H * d; g.setTransform(d, 0, 0, d, 0, 0); draw();
  if (wasFit) fit(); else syncScroll();
}
new ResizeObserver(resize).observe($('#canvasWrap'));
const tx = t => GUT + (t - S.view.t0) * S.view.pps;
const xt = x => S.view.t0 + (x - GUT) / S.view.pps;
const chordLane = () => S.sess?.song.chords.length ? 18 : 0;
const rollTop = () => WAVE_H + LANE + chordLane(), rollBot = () => H - RULER;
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
  $('header').inert = $('#home').inert = $('#welcome').inert = $('#takes').inert = $('#chain').inert = $('main').inert = on;
  if (text) $('#busyText').textContent = text;
  $('#busy').hidden = !on;
  updateUndoButton();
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
// A pair of mirrored waveforms frames the microphone on the import screen.
const wave = el('i');
for (const [index, height] of [3, 5, 8, 4, 14, 8, 22, 13, 7, 26, 39, 16, 9, 22, 12, 5].entries()) {
  const bar = el('b');
  bar.style.height = height + 'px';
  bar.style.opacity = (index + 3) / 18;
  bar.style.setProperty('--delay', -index * .17 + 's');
  wave.append(bar);
}
$('.signal').prepend(wave);
$('.signal').append(wave.cloneNode(true));

function setFile(kind, file) {
  if (!isAudio(file)) return toast(`${file?.name || 'That file'} is not an audio file VocalFix can open.`, 6000);
  S.files[kind] = file;
  updateFiles();
}
function updateFiles() {
  const take = S.files.take, orig = S.files.orig;
  const vocal = $('#takeSource').value === 'vocal';
  const sameTake = take === S.loaded.take;
  const takeName = take?.name || S.sess?.take_name;
  const origName = orig?.name || (sameTake && !orig && S.loaded.orig === null ? S.sess?.cover?.name : null);
  $('#nameTake').textContent = takeName || 'Choose audio file';
  $('#nameOrig').textContent = origName || 'Reference';
  $('[data-pick=orig].file-pill').classList.toggle('empty', !origName);
  $('[data-pick=orig].file-pill use').setAttribute('href', origName ? '#i-ref' : '#i-plus');
  $('[data-pick=take].file-pill').classList.toggle('dirty', !!S.sess && take !== S.loaded.take);
  $('[data-pick=orig].file-pill').classList.toggle('dirty', !!S.sess && orig !== S.loaded.orig);
  $$('.clear-orig').forEach(b => b.hidden = !orig);
  // welcome drop zones
  $('#dropTake').classList.toggle('filled', !!take);
  $('#dropTakeName').textContent = take?.name || (vocal ? 'Drop your vocal here' : 'Drop your audio here');
  $('#btnRecord').hidden = $('.reference-wrap').hidden = !vocal;
  $('#dropOrig').classList.toggle('filled', !!orig);
  $('#dropOrigName').textContent = orig?.name || 'Add reference vocal';
  $('#separateReferenceWrap').hidden = !orig || !vocal;
  if (!orig) $('#separateReference').checked = false;
  $('.drop-hint').textContent = take ? 'Click to replace this vocal' : 'WAV, MP3, FLAC, AIFF or M4A';
  $('.ref-copy small').textContent = orig ? 'Click to replace this reference' : 'Match the pitch of another recording';
  $('#clearTake').hidden = !take;
  $('#btnAnalyze').hidden = $('#btnAnalyze').disabled = !take;
  $('#btnAnalyze .lbl').textContent = orig && vocal ? 'Analyse take and reference' : 'Analyse take';
  $('#btnReanalyze').hidden = !filesDirty();
}
$('#takeSource').onchange = updateFiles;
$('#fileTake').onchange = e => { if (e.target.files[0]) setFile('take', e.target.files[0]); e.target.value = ''; };
$('#fileOrig').onchange = e => { if (e.target.files[0]) setFile('orig', e.target.files[0]); e.target.value = ''; };
$('#fileBacking').onchange = e => { if (e.target.files[0]) setBacking(e.target.files[0]); e.target.value = ''; };
const PICKERS = { take: '#fileTake', orig: '#fileOrig', backing: '#fileBacking' };
$$('[data-pick]').forEach(b => b.onclick = () => $(PICKERS[b.dataset.pick]).click());

// A backing track stays in the browser: it is only mixed under Mine and Fixed so a fix can be judged in context.
async function setBacking(file) {
  if (!isAudio(file)) return toast(`${file?.name || 'That file'} is not an audio file VocalFix can open.`, 6000);
  ensureAudio();
  try {
    S.backing.buf = await S.ac.decodeAudioData(await file.arrayBuffer());
  } catch (error) {
    return toast('Could not read that backing track. ' + error.message, 6000);
  }
  Object.assign(S.backing, { name: file.name, on: true, file });
  updateBacking();
  restartPlayback();
  keepBacking();
  toast(`Backing track added. Press ${keyFor('b')} to hear the vocal with or without it.`, 3600, 'success');
}
function updateBacking() {
  const has = !!S.backing.buf;
  $('#nameBacking').textContent = S.backing.name || 'Backing';
  $('[data-pick=backing] use').setAttribute('href', has ? '#i-wave' : '#i-plus');
  $('[data-pick=backing]').classList.toggle('empty', !has);
  $('#clearBacking').hidden = $('#mixWrap').hidden = !has;
  $('#mix').checked = has && S.backing.on;
  $('#clickWrap').hidden = !S.beats;
  $('#click').checked = !!S.beats && S.click.on;
  $('#mixGain').value = S.backing.gain;
  setFill($('#mixGain'));
}
$('#clearBacking').onclick = event => {
  event.stopPropagation();
  Object.assign(S.backing, { buf: null, name: null, on: false, file: null });
  if (S.sess?.song.source !== 'tempo') { S.beats = S.click.buf = null; S.click.on = false; }
  updateBacking();
  restartPlayback();
  keepBacking();
  draw();
};
// The server keeps a copy with the session (so the Mac app's Reopen last session brings it back) and finds its
// beats, which drive the click track and the timing grid.
function keepBacking() {
  if (!S.sess || $('#workspace').hidden) return;       // on the start screen it belongs to the next session
  const form = new FormData(), sid = S.sess.sid;
  if (S.backing.file) form.append('backing', S.backing.file);
  api(`/api/session/${sid}/backing`, form, true).then(result => {
    if (S.sess?.sid !== sid) return;
    takeSong(result.song);
  }).catch(error => toast('Could not save the backing track with this session. ' + error.message, 6000));
}
// One short tick per beat, as long as the take, played like the backing so it loops and switches with it.
function clickBuffer() {
  const rate = S.ac.sampleRate, buf = S.ac.createBuffer(1, Math.ceil((S.sess.duration + 1) * rate), rate), data = buf.getChannelData(0);
  const len = Math.round(0.03 * rate);
  for (const [k, beat] of S.beats.entries()) {
    const at = Math.round(beat * rate), hz = isDownbeat(k) ? 2300 : 1700;
    for (let i = 0; i < len && at + i < data.length; i++) data[at + i] += 0.6 * Math.sin(2 * Math.PI * hz * i / rate) * Math.exp(-i / (0.006 * rate));
  }
  return buf;
}
$('#click').onchange = () => { S.click.on = $('#click').checked; restartPlayback(); draw(); };
function toggleClick() {
  if (!S.beats) return toast(S.backing.buf ? 'No steady beat found in the backing track. Set the tempo in Song setup.' : 'Set the tempo in Song setup, or add a backing track.');
  $('#click').checked = !$('#click').checked;
  $('#click').onchange();
  toast(S.click.on ? `Click on · ${Math.round(S.beats.length > 1 ? 60 / ((S.beats.at(-1) - S.beats[0]) / (S.beats.length - 1)) : 0)} BPM` : 'Click off', 1400);
}
$('#mix').onchange = () => { S.backing.on = $('#mix').checked; restartPlayback(); };
$('#mixGain').oninput = () => {
  S.backing.gain = +$('#mixGain').value;
  localStorage.setItem('vf_backing_gain', S.backing.gain);
  setFill($('#mixGain'));
  S.play?.backing?.gain.gain.setTargetAtTime(S.backing.gain, S.ac.currentTime, 0.02);
};
function toggleBacking() {
  if (!S.backing.buf) return toast('Add a backing track from the Backing button at the top first.');
  $('#mix').checked = !$('#mix').checked;
  $('#mix').onchange();
  toast(S.backing.on ? 'Backing track on' : 'Backing track off', 1400);
}
$$('.clear-orig').forEach(b => b.onclick = event => { event.stopPropagation(); S.files.orig = null; updateFiles(); });
$('#clearTake').onclick = () => { S.files.take = null; updateFiles(); };
$('#btnAnalyze').onclick = analyse;
$('#btnReanalyze').onclick = analyse;

// Drag and drop: onto a zone or pill sets that slot; anywhere else opens the take (and a second file as the reference).
let dragDepth = 0;
const hasFiles = e => [...(e.dataTransfer?.types || [])].includes('Files');
const zoneOf = e => e.target instanceof Element ? e.target.closest('[data-pick]') : null;
window.addEventListener('dragenter', e => { if (!hasFiles(e)) return; e.preventDefault(); dragDepth++; if (!$('#workspace').hidden) $('#dropOverlay').hidden = false; });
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
  if (!$('#takes').hidden) return dropOnTakes(files, e.target);
  if (chainOpen() || !$('#home').hidden) $('#newSession').click();              // a file dropped on Home or Vocal chain is a new vocal
  if (files.length > 2) return takesFrom(files);          // more than a take and its reference: takes to compare
  const zone = zoneOf(e)?.dataset.pick;
  if (zone === 'backing') return setBacking(files[0]);
  if (zone) { setFile(zone, files[0]); if (zone === 'take' && files[1]) setFile('orig', files[1]); return; }
  setFile('take', files[0]);
  if (files[1]) setFile('orig', files[1]);
  if (!$('#workspace').hidden) toast(`Ready to analyse ${files[0].name}. Press “Analyse new files”.`, 4000);
});

async function analyse() {
  if (!S.files.take) {
    toast(S.sess ? 'Choose your take again to analyse it with the new reference.' : 'Choose your take first.');
    return $('#fileTake').click();
  }
  if (S.preview.length && !window.confirm('Discard the current preview and analyse a new take?')) return;
  ensureAudio(); stop();
  const source = $('#takeSource').value, orig = source === 'vocal' ? S.files.orig : null;
  const fd = new FormData(); fd.append('take', S.files.take); fd.append('source', source);
  if (orig) fd.append('original', orig);
  const separateReference = !!orig && $('#separateReference').checked;
  if (separateReference) fd.append('separate_reference', 'true');
  busy(true, separateReference ? 'Extracting the reference vocal and analysing… This can take a few minutes.' : orig ? 'Analysing your take and lining it up with the reference…' : source === 'vocal' ? 'Analysing pitch, notes, key and issues…' : 'Finding attacks and timing…');
  try {
    await loadSession(await api('/api/session', fd, true), { ...S.files, orig });
  } catch (e) {
    toast('Could not analyse the audio. ' + e.message, 6000);
  } finally {
    busy(false);
  }
}

// Every page change goes through here, so the pages and the marked name in the top bar always agree.
const PAGES = { home: ['#home', '#btnHome'], empty: ['#welcome', '#newSession'], takes: ['#takes', '#btnTakes'], session: ['#workspace', '#backEditor'], chain: ['#chain', '#btnChain'] };
function goPage(page) {
  if (page !== 'takes') leaveTakes();
  if (page !== 'chain') leaveChain();
  if (page !== 'home') leaveHome();
  document.body.dataset.state = page;
  for (const [name, [section, button]] of Object.entries(PAGES)) {
    $(section).hidden = name !== page;
    if (name === page) $(button).setAttribute('aria-current', 'page'); else $(button).removeAttribute('aria-current');
  }
  updateUndoButton();
  chatMoved();
}
function setView(hasSession) {
  goPage(hasSession ? 'session' : 'empty');
}

$('#newSession').onclick = () => {
  stop();
  $('#takeSource').value = 'vocal';
  S.files = { take: null, orig: null };
  updateFiles();
  setView(false);
  $('#dropTake').focus({ preventScroll: true });
};
$('#backEditor').onclick = () => {
  if (!S.sess) return openLatest();
  if (!$('#workspace').hidden) return;
  $('#takeSource').value = S.sess.source ?? 'vocal';
  S.files = { ...S.loaded };
  setView(true);
  updateFiles();
  resize();
  cv.focus({ preventScroll: true });
};

async function loadSession(d, files = { take: null, orig: null }) {
  const root = `/api/session/${d.sid}`;
  const bufs = { take: await loadBuf(root + '/audio/take.wav') };
  if (d.cover) bufs.orig = await loadBuf(root + '/audio/original.wav');
  const edits = d.edits || [];
  if (d.backing) {
    try {
      const response = await fetch(d.backing.url, { cache: 'no-store' });
      if (!response.ok) throw new Error(response.statusText);
      const file = new File([await response.blob()], d.backing.name);
      Object.assign(S.backing, { buf: await S.ac.decodeAudioData(await file.arrayBuffer()), name: d.backing.name, on: true, file });
    } catch (error) {
      toast('Could not reopen the backing track. Add it again from Backing.', 6000);
    }
  }
  const rendered = edits.length ? await api(root + '/render', { edits }) : null;
  if (rendered) bufs.render = await loadBuf(rendered.url);
  S.click.buf = S.song.buf = null;
  S.song.guide = false;
  Object.assign(S, {
    sess: d, offer: null, edits, preview: [], editingId: null, plan: rendered?.plan ?? null,
    cache: new Map(), heard: edits, heardKey: null, pending: false, checks: [], measured: null, dismissedChecks: new Set(),
    batchFocus: null, spot: null, clipFocus: null, clipboard: null, protected: d.protected || [], curves: [], curveFocus: null,
    timings: [], timingFocus: null, lyricSuggestions: [], beats: d.song.grid?.beats ?? null, sung: rendered?.sung ?? null, timed: rendered?.timed ?? [],
    planRegions: rendered?.regions ?? [], manual: {}, marks: [], hiddenFlags: new Set(),
    sel: null, selItem: null, selectionAnchor: null, noteFocus: null, noteSelection: new Set(), playhead: 0, lastSource: 'take', bufs,
    files: { ...files }, loaded: { ...files }, exported: false, adjusting: false,
  });
  undoHistory.length = 0;
  controlUndo = null;
  renderLyricSuggestions();
  setView(true);
  resize();                                  // the canvas was hidden until now: measure it before fitting
  const p = d.peaks;
  S.peakScale = 1 / p.max.reduce((max, peak, i) => Math.max(max, Math.abs(peak), Math.abs(p.min[i])), 1e-3);
  setRange();
  fit();
  setKnobs({ ...d.defaults, fix_landing: false, cover_mode: 'notes' });
  S.tool = 'select';
  takeSong(d.song);
  setMethod(hasPitchAnalysis() ? 'auto' : 'timing');
  showRate(false);
  activateTab(edits.length ? 'edits' : 'flags');
  $('#lyricsForm').reset();
  for (const field of $('#lyricsForm').elements) field.disabled = false;
  $('#lyricsStatus').textContent = '';
  $('#lyricsResults').replaceChildren();
  $('#expResult').replaceChildren();
  $('#expName').value = '';
  $('#exportOptions').open = false;
  $('#sendBack').hidden = !d.from_file && !desktop;        // in the Mac app, any take can be dragged into a DAW
  $('#btnSendBack .lbl').textContent = d.from_file ? 'Send back' : 'Get file to drag';
  $('#sendBackHint').textContent = d.from_file ? `Saves next to ${d.from_file.split('/').pop()}` : 'Then drag it into your DAW';
  $('#sendBackHint').title = d.from_file || 'Saved in the VocalFix folder in Music';
  $('#legendReference').hidden = !d.cover;
  $('#mOrig').disabled = !d.cover;
  $('#mOrigLabel').title = d.cover ? "Match the reference vocal's pitch" : 'Add a reference vocal to use this target';
  $('#playOrig').disabled = $('#playOrig').hidden = !d.cover;
  $$('#playMine, #playToggle, #loop, #zoomOut, #zoomFit, #zoomIn, #scroll, .tool').forEach(e => e.disabled = false);
  showSourceTools();
  setTool(hasPitchAnalysis() ? 'select' : hasPercussion() && d.notes.length ? 'notes' : 'timing');
  $('#pitchOptions').open = $('#markOptions').open = false;
  $('#clockDur').textContent = '/ ' + fmtClock(d.duration);
  updateBacking();
  if (!d.backing && S.backing.file) keepBacking();         // a backing added earlier follows you into the new session
  renderMeta(d);
  updateFiles();
  tracksLoaded(d);
  refreshAll();
  cv.focus({ preventScroll: true });
}

const hasPitchAnalysis = () => !S.sess?.source || S.sess.source === 'vocal';
const hasPercussion = () => S.sess?.source === 'percussive';
function showSourceTools() {
  const vocal = hasPitchAnalysis(), hits = hasPercussion();
  $('#takeSource').value = S.sess.source ?? 'vocal';
  $$('[data-vocal-only], [data-tool=draw], [data-layer=scale], [data-layer=measured], [data-layer=events], #btnCenterPitch, #btnMidi, #tabLyrics, #pitchOptions, .target-group, [data-pick="orig"].file-pill').forEach(element => { element.hidden = !vocal; });
  for (const row of $$('[data-hits-only]')) row.hidden = !hits;
  for (const name of ['vibrato', 'drift', 'entry', 'exit', 'formant', 'sibilant_db', 'breath_db']) {
    $(`[data-shape=${name}]`).closest('.shape-row').hidden = !vocal;
  }
  $('#shapeGlide').closest('.field-row').hidden = !vocal;
  $('#kStrength').closest('.knob').hidden = !vocal;
  $('[data-note-op=octave]').closest('.shape-actions').hidden = !vocal;
  for (const selector of ['[data-layer=notes]', '[data-layer=details]', '[data-tool=notes]']) $(selector).hidden = !vocal && !hits;
  for (const option of $$('#selectBy option')) option.disabled = !vocal && ['pitch', 'off'].includes(option.value);
  showFormat();
  $('#moveNotesLabel').textContent = hits ? 'Move hits' : 'Move notes';
  $('#notesLayerLabel').textContent = hits ? 'Hits' : 'Notes';
  $('#editorTitle').textContent = vocal ? 'Pitch editor' : 'Timing editor';
  $('#editor').setAttribute('aria-label', $('#editorTitle').textContent);
  $('[data-tool=notes]').title = hits ? 'Drag a hit sideways, or drag its edge to resize' : 'Move notes by pitch or time';
  cv.setAttribute('aria-label', vocal ? 'Vocal waveform and piano roll' : hits ? 'Waveform and detected hits' : 'Waveform and timing pins');
}

function renderMeta(d) {
  const k = d.key, c = d.cover, chips = [];
  const chip = (cls, html, title) => { const e = el('span', 'meta-chip ' + cls); e.title = title; e.append(...html); chips.push(e); };
  const b = text => el('b', null, text);
  if (hasPitchAnalysis()) {
    chip('key', [b(k.name), k.changes?.length ? ` + ${plural(k.changes.length, 'key change')}` : ''], '"Song key" fixes pull notes toward this scale. Change it in Note tools.');
    chip('', [b(`${k.offset >= 0 ? '+' : '−'}${Math.abs(k.offset).toFixed(0)}¢`), ' tuning'], 'Your overall tuning offset from A440 in cents. Note snapping follows it so fixes still fit your track.');
    chip('', [b(String(d.notes.length)), ' notes'], 'Notes detected in the take');
  } else if (hasPercussion()) {
    chip('', [b(plural(d.notes.length, 'hit'))], 'Hits detected in the audio');
  } else {
    chip('', [b('Mixed audio')], 'Edit timing and pitch on the whole recording');
  }
  if (d.channels === 2) chip('', [b('Stereo')], 'Both channels are edited together and exported in stereo');
  chip('length', [b(d.duration.toFixed(1) + ' s')], 'Length of the take');
  if (c) {
    const oct = c.octave_shift_c ? `, ${c.octave_shift_c > 0 ? '+' : ''}${c.octave_shift_c / 1200} octave` : c.octave_changes ? ', an octave apart in places' : '';
    chip('ref', [el('i'), el('span', 'wide', 'Lined up'), b(`${c.lag_ms} ms${oct}`)], `The reference vocal${c.name ? ` (${c.name})` : ''} is time-aligned to your take. Offset ${c.lag_ms} ms${oct}.`);
  }
  $('#info').replaceChildren(...chips);
}

if (!desktop) {
  window.addEventListener('beforeunload', e => { if (S.preview.length) { e.preventDefault(); e.returnValue = ''; } });
}
function setRange() {
  const v = [...S.sess.pitch, ...(S.sess.cover?.pitch_warped || [])].filter(x => x != null).sort((a, b) => a - b);
  if (!v.length) { S.range = { lo: 48, hi: 72 }; return; }
  const lo = v[Math.floor(v.length * 0.01)] / 100, hi = v[Math.floor(v.length * 0.99)] / 100;
  const others = foreignNotes().map(n => n.centre / 100);           // every row you can edit has to be on screen
  S.range = { lo: Math.floor(Math.min(lo, ...others) - 2), hi: Math.ceil(Math.max(hi, ...others) + 2) };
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
// A batch fix can cover several issues on the same phrase (say shaky and slow to land on one note).
const coveredIds = edit => [edit.id, ...(edit.covers || [])];
const fixedIds = () => new Set(S.edits.flatMap(coveredIds));
const previewIds = () => new Set(S.preview.flatMap(coveredIds));
// Cache the displayed waveform so playback only repaints columns. At close zoom
// the 10 ms analysis peaks would otherwise turn the waveform into large steps.
let waveform;
function visiblePeaks() {
  const { t0, pps } = S.view;
  const take = S.bufs.take;
  const width = Math.max(0, Math.ceil(W - GUT));
  if (waveform?.take === take && waveform.t0 === t0 && waveform.pps === pps && waveform.width === width) {
    return waveform;
  }
  const detail = pps > 100;
  const samples = detail ? take.getChannelData(0) : null;
  const { min, max } = S.sess.peaks;
  const rate = detail ? take.sampleRate : 100;
  const high = samples || max, low = samples || min;
  const upper = new Float32Array(width), lower = new Float32Array(width);
  for (let i = 0; i < width; i++) {
    const first = Math.floor((t0 + i / pps) * rate);
    const end = Math.min(high.length, Math.floor((t0 + (i + 1) / pps) * rate));
    let lo = 0, hi = 0;
    for (let j = first; j < end; j++) {
      lo = Math.min(lo, low[j]);
      hi = Math.max(hi, high[j]);
    }
    upper[i] = hi;
    lower[i] = lo;
  }
  waveform = { take, t0, pps, width, upper, lower };
  return waveform;
}

function draw() {
  updateClock();
  g.clearRect(0, 0, W, H);
  if (!S.sess) return;
  const d = S.sess, rh = rowH(), top = rollTop(), bot = rollBot();
  // piano-roll rows
  g.font = '10px system-ui, -apple-system, sans-serif';
  const scale = scaleRows();
  if (!hasPitchAnalysis()) {
    g.fillStyle = '#171723'; g.fillRect(0, top, W, bot - top);
    if (hasPercussion()) {
      g.fillStyle = '#262637'; g.fillRect(0, noteY() - 14, W, 28);
      g.fillStyle = '#a09eb6'; g.fillText('HITS', 8, noteY() + 3.5);
    }
  }
  for (let m = S.range.lo - 1; hasPitchAnalysis() && m <= S.range.hi + 1; m++) {
    const [y, end] = pitchRowBounds(m, d.key), height = end - y;
    const pc = ((m % 12) + 12) % 12, black = scale ? !scale.includes(pc) : [1, 3, 6, 8, 10].includes(pc);
    g.fillStyle = black ? '#101019' : '#171723'; g.fillRect(GUT, y, W - GUT, height);
    g.fillStyle = black ? '#1b1b28' : '#262637'; g.fillRect(0, y, GUT - 1, height);
    const root = scale ? pc === d.key.tonic : pc === 0;
    if (scale && root) { g.fillStyle = '#ab7aff1c'; g.fillRect(GUT, y, W - GUT, height); g.fillStyle = '#ab7aff'; g.fillRect(0, y + 1, 3, height - 2); }
    if (height >= 10 || root) { g.fillStyle = root ? '#dfe6f0' : scale && black ? '#62607a' : '#a09eb6'; g.fillText(noteName(m * 100), 8, cy(pitchRow(m, d.key)) + 3.5); }
    g.fillStyle = pc === 0 ? '#ffffff14' : '#ffffff06'; g.fillRect(GUT, end - 1, W - GUT, 1);
  }
  if (hasPitchAnalysis() && S.layers.scale) drawKeyChanges(top, bot);
  // time grid
  const steps = [0.1, 0.25, 0.5, 1, 2, 5, 10, 15, 30, 60]; const st = steps.find(s => s * S.view.pps >= 70) || 60;
  if (beatsShown()) drawBeats(top, bot);
  else g.fillStyle = '#ffffff07';
  if (!beatsShown()) for (let t = Math.ceil(S.view.t0 / st) * st; t < xt(W); t += st) g.fillRect(tx(t), top, 1, bot - top);
  // region spans
  const fixed = fixedIds(), pending = previewIds();
  const flags = S.layers.flags ? allFlags().filter(f => !S.hiddenFlags.has(f.id)) : [];
  for (const f of flags) {
    const on = S.selItem === f.id || S.editingId === 'f' + f.id;
    const rgb = fixed.has('f' + f.id) ? '85,243,188' : SEV_RGB[f.severity] || SEV_RGB.check;
    span(f.start, f.end, `rgba(${rgb},${on ? 0.16 : 0.045})`);
  }
  if (S.layers.marks) for (const m of S.marks) span(m.start, m.end, 'rgba(184,146,240,.13)');
  if (S.layers.marks) for (const p of S.protected) span(p.start, p.end, hatch());
  for (const e of S.edits) span(e.start, e.end, 'rgba(85,243,188,.07)');
  for (const e of S.preview) span(e.start, e.end, 'rgba(171,122,255,.12)');
  if (S.sel) span(S.sel.a, S.sel.b, 'rgba(171,122,255,.13)', 0, bot);
  // waveform lane
  g.fillStyle = '#0c0c15'; g.fillRect(GUT, 0, W - GUT, WAVE_H);
  g.fillStyle = '#1b1b28'; g.fillRect(0, 0, GUT - 1, WAVE_H);
  const peaks = visiblePeaks(), mid = WAVE_H / 2, sc = (WAVE_H / 2 - 5) * S.peakScale;
  const grad = g.createLinearGradient(GUT, 0, W, 0);
  grad.addColorStop(0, '#5bc9ff');
  grad.addColorStop(0.48, '#9573ff');
  grad.addColorStop(1, '#e784ff');
  g.fillStyle = grad;
  const playedFrom = S.play ? tx(S.play.ta) : W;
  const playedTo = S.play ? tx(playheadT()) : 0;
  for (let x = GUT; x < W; x++) {
    if (xt(x) >= d.duration) break;
    const lo = peaks.lower[x - GUT], hi = peaks.upper[x - GUT];
    if (x === Math.max(GUT, Math.ceil(playedFrom)) && x < playedTo) g.fillStyle = sourceColors[S.play.src];
    if (x === Math.ceil(playedTo)) g.fillStyle = grad;
    g.fillRect(x, mid - hi * sc, 1, Math.max(1, (hi - lo) * sc));
  }
  for (const e of S.edits) span(e.start, e.end, 'rgba(85,243,188,.55)', WAVE_H - 3, WAVE_H);
  for (const e of S.preview) span(e.start, e.end, 'rgba(171,122,255,.8)', WAVE_H - 3, WAVE_H);
  if (S.sel) span(S.sel.a, S.sel.b, 'rgba(171,122,255,.18)', 0, WAVE_H);
  g.fillStyle = '#a09db8'; g.font = '600 9px system-ui, -apple-system, sans-serif'; g.fillText('WAVE', 8, mid + 3);
  if (S.layers.events) drawEvents();
  // issues lane
  g.fillStyle = '#171722'; g.fillRect(0, WAVE_H, W, LANE);
  g.fillStyle = '#ffffff0d'; g.fillRect(0, WAVE_H, W, 1); g.fillRect(0, top - 1, W, 1);
  g.fillStyle = '#a09db8'; g.fillText('ISSUES', 8, WAVE_H + 14);
  for (const f of flags) {
    const x0 = Math.max(GUT, tx(f.start)), x1 = Math.min(W, tx(f.end)); if (x1 <= x0) continue;
    const on = S.selItem === f.id || S.editingId === 'f' + f.id, done = fixed.has('f' + f.id);
    const rgb = done ? '85,243,188' : SEV_RGB[f.severity] || SEV_RGB.check;
    g.fillStyle = `rgba(${rgb},${on ? 1 : done ? 0.55 : 0.8})`;
    noteBlock(x0, WAVE_H + 5, Math.max(3, x1 - x0 - 1), LANE - 10); g.fill();
    if (pending.has('f' + f.id)) { g.strokeStyle = '#bb92ff'; g.lineWidth = 1.5; g.stroke(); }
    if (on) { g.strokeStyle = '#fff'; g.lineWidth = 1.5; g.stroke(); }
  }
  drawChords(top, bot);
  if (S.layers.marks) for (const m of S.marks) span(m.start, m.end, 'rgba(184,146,240,.9)', top - 3, top - 1);
  if (S.layers.marks) for (const p of S.protected) span(p.start, p.end, 'rgba(123,223,255,.75)', top - 3, top - 1);
  for (const c of visibleChecks()) {
    const on = S.spot && c.start >= S.spot[0] && c.end <= S.spot[1];
    span(c.start, c.end, `rgba(${SEV_RGB[c.severity] || SEV_RGB.check},${on ? 0.2 : 0.09})`);
    span(c.start, c.end, `rgba(${SEV_RGB[c.severity] || SEV_RGB.check},.95)`, top, top + 3);
  }
  // reference (cover)
  if (d.cover && S.layers.reference) {
    for (const n of d.cover.notes) { const x0 = tx(n.start), x1 = tx(n.end); if (x1 < GUT || x0 > W) continue; g.strokeStyle = 'rgba(255,129,189,.5)'; g.lineWidth = 1; noteBlock(x0, cy(n.centre) - rh * 0.42, x1 - x0, rh * 0.84); g.stroke(); }
    line(d.cover.pitch_warped, '#ff81bd', 3, 0.33);
  }
  if (S.layers.tracks) drawOtherTracks();
  // my notes (+ moved notes, auto targets of flagged notes)
  for (const n of d.notes) {
    if (hasPercussion()) {
      if (!S.layers.notes && S.tool !== 'notes') continue;
      const [a, b] = noteSpan(n), x0 = tx(a), x1 = tx(b), y = noteY();
      if (x1 < GUT || x0 > W) continue;
      g.fillStyle = '#87c5dc';
      noteBlock(x0 + 1, y - 8, Math.max(2, x1 - x0 - 2), 16); g.fill();
      drawNoteShape(n, x0, x1, y, 20);
      if (S.noteSelection.has(n.i) || drag?.kind === 'note' && drag.notes.has(n)) {
        g.strokeStyle = '#e1edff'; g.lineWidth = 1.5;
        g.strokeRect(x0 + 1, y - 9, Math.max(2, x1 - x0 - 2), 18);
      }
      continue;
    }
    if (n.centre == null) continue;
    const [start, end] = noteSpan(n), x0 = tx(start), x1 = tx(end); if (x1 < GUT || x0 > W) continue;
    const moving = drag?.kind === 'note' && drag.notes.has(n);
    const draftShift = moving && drag.pitch != null ? drag.pitch - drag.c0 : 0;
    const hasPitchEdit = S.manual[n.i] != null || noteShapePitch(n) !== 0;
    const moved = draftShift ? drag.notes.get(n) + draftShift : hasPitchEdit ? displayedNotePitch(n) : null;
    const showNote = S.layers.notes || moved != null || S.tool === 'notes';
    if (showNote) {
      g.fillStyle = moved != null ? 'rgba(139,129,199,.2)' : 'rgba(139,129,199,.42)';
      noteBlock(x0 + 1, cy(n.centre) - rh * 0.35, Math.max(2, x1 - x0 - 2), rh * 0.7); g.fill();
      drawNoteShape(n, x0, x1, cy(moved ?? n.centre), rh);
    }
    if (moved != null) {
      g.fillStyle = 'rgba(255,159,67,.88)'; noteBlock(x0 + 1, cy(moved) - rh * 0.35, Math.max(2, x1 - x0 - 2), rh * 0.7); g.fill();
      g.strokeStyle = '#ff9f43'; g.lineWidth = 1; g.setLineDash([3, 3]); g.beginPath(); g.moveTo((x0 + x1) / 2, cy(n.centre)); g.lineTo((x0 + x1) / 2, cy(moved)); g.stroke(); g.setLineDash([]);
      if (x1 - x0 > 30) { g.fillStyle = '#1a1206'; g.font = '600 10px system-ui, -apple-system, sans-serif'; g.fillText(noteName(moved) + fmtC(moved), x0 + 5, cy(moved) + 3.5); }
    } else if (S.layers.notes && n.flags.length && n.target != null) {
      g.strokeStyle = 'rgba(255,255,255,.45)'; g.lineWidth = 1; g.setLineDash([2, 3]); g.beginPath(); g.moveTo(x0, cy(n.target)); g.lineTo(x1, cy(n.target)); g.stroke(); g.setLineDash([]);
    }
    const selectedNote = showNote && isNoteTool() && S.noteSelection.has(n.i);
    if (moving || selectedNote || (S.noteFocus === n.i && S.tool === 'notes')) {
      g.strokeStyle = '#e1edff';
      g.lineWidth = 1.5;
      g.strokeRect(x0 + 1, cy(moved ?? n.centre) - rh * 0.38, Math.max(2, x1 - x0 - 2), rh * 0.76);
    }
  }
  if (S.layers.details) drawNoteDetails();
  drawClips();
  line(d.pitch, '#7bdfff', 1.7, 0.95);
  if (S.layers.measured && S.measured) { g.setLineDash([2, 3]); line(S.measured, '#f4fff9', 1.4, 0.85); g.setLineDash([]); }
  if (S.offer && S.lastSource === 'offer') line(S.offer.pitch, sourceColors.offer, 2, 0.95);       // the chat's version, while you listen to it
  if (S.plan) line(S.plan, '#55f3bc', 2, S.pending ? 0.35 : 0.95, S.planRegions);
  drawDraft();
  drawCurves();
  drawTimings();
  if (drag?.kind === 'box') drawBox();
  // selection edges + length label
  if (S.sel) {
    vline(S.sel.a, '#bb92ff', 0, bot); vline(S.sel.b, '#bb92ff', 0, bot);
    const label = (S.sel.b - S.sel.a).toFixed(2) + ' s', x = (Math.max(GUT, tx(S.sel.a)) + Math.min(W, tx(S.sel.b))) / 2;
    g.font = '600 10px system-ui, -apple-system, sans-serif';
    const w = g.measureText(label).width + 12;
    if (tx(S.sel.b) - tx(S.sel.a) > w + 4) { g.fillStyle = '#bb92ff'; noteBlock(x - w / 2, 4, w, 15); g.fill(); g.fillStyle = '#0b1020'; g.fillText(label, x - w / 2 + 6, 15); }
  }
  // ruler
  g.fillStyle = '#171722'; g.fillRect(0, bot, W, RULER);
  g.fillStyle = '#ffffff10'; g.fillRect(0, bot, W, 1);
  g.fillStyle = '#a09eb6'; g.font = '10px system-ui, -apple-system, sans-serif';
  if (beatsShown()) drawBars(bot);
  else for (let t = Math.ceil(S.view.t0 / st) * st; t < xt(W); t += st) { const x = tx(t); if (x < GUT) continue; g.fillRect(x, bot, 1, 5); g.fillText(t.toFixed(st < 1 ? 2 : 0) + 's', x + 4, bot + 14); }
  // playhead
  const ph = playheadT(), px = tx(ph);
  if (S.play) drawPlayback(px, bot, ph);
  drawSpectrum();
  if (px >= GUT && px <= W) {
    g.fillStyle = S.play ? '#ffffff' : '#ffffffa0'; g.fillRect(px - 0.75, 0, 1.5, bot);
    g.beginPath(); g.moveTo(px - 5, 0); g.lineTo(px + 5, 0); g.lineTo(px, 6); g.closePath(); g.fill();
  }
}
// While Strength moves, scale the rendered target toward or away from the sung pitch for each changed phrase.
// The target is a straight blend between the take (0%) and the full correction (100%), so this is the curve the
// next render will use (exact at 100% Humanize, close otherwise) and it shows before the audio catches up.
function drawDraft() {
  if (!S.plan || !S.preview.length) return;
  const heard = new Map(S.heard.map(edit => [edit.id, edit]));
  const pitch = S.sung || S.sess.pitch;          // after a timing edit, the take's pitch where it now lands
  g.save();
  g.strokeStyle = '#55f3bc'; g.lineWidth = 2; g.setLineDash([5, 4]); g.lineJoin = 'round';
  for (const edit of kept(S.preview)) {
    const was = heard.get(edit.id);
    if (!was || !(was.strength > 0) || Math.abs(was.strength - edit.strength) < 1e-6) continue;
    const ratio = edit.strength / was.strength;
    const i0 = Math.max(Math.floor(edit.start * 100), Math.floor(S.view.t0 * 100));
    const i1 = Math.min(Math.ceil(edit.end * 100), Math.ceil(xt(W) * 100), S.plan.length - 1);
    g.beginPath();
    let pen = false;
    for (let i = i0; i <= i1; i++) {
      const target = S.plan[i], sung = pitch[i];
      if (target == null || sung == null) { pen = false; continue; }
      const x = tx(i / 100), y = cy(sung + ratio * (target - sung));
      pen ? g.lineTo(x, y) : g.moveTo(x, y); pen = true;
    }
    g.stroke();
  }
  g.restore();
}
// ------------------------------------------------------------------ drawn pitch lines
const DRAWN = '#ff9f43';
// Monotone cubic through the points (Fritsch–Carlson, the same as scipy's PchipInterpolator on the server),
// so the line on screen is the line the fix follows and it never overshoots a point.
function pchip(points, ts) {
  const n = points.length, x = points.map(p => p[0]), y = points.map(p => p[1]);
  if (n < 2) return ts.map(() => y[0]);
  const h = [], d = [], m = new Array(n).fill(0);
  for (let i = 0; i < n - 1; i++) { h[i] = x[i + 1] - x[i]; d[i] = (y[i + 1] - y[i]) / h[i]; }
  if (n === 2) m[0] = m[1] = d[0];
  else {
    for (let i = 1; i < n - 1; i++) {
      if (d[i - 1] * d[i] > 0) {
        const w1 = 2 * h[i] + h[i - 1], w2 = h[i] + 2 * h[i - 1];
        m[i] = (w1 + w2) / (w1 / d[i - 1] + w2 / d[i]);
      }
    }
    const edge = (h0, h1, d0, d1) => {
      const s = ((2 * h0 + h1) * d0 - h0 * d1) / (h0 + h1);
      if (Math.sign(s) !== Math.sign(d0)) return 0;
      return Math.sign(d0) !== Math.sign(d1) && Math.abs(s) > Math.abs(3 * d0) ? 3 * d0 : s;
    };
    m[0] = edge(h[0], h[1], d[0], d[1]);
    m[n - 1] = edge(h[n - 2], h[n - 3], d[n - 2], d[n - 3]);
  }
  let k = 0;
  return ts.map(t => {
    while (k < n - 2 && t > x[k + 1]) k++;
    const hk = h[k], s = clamp((t - x[k]) / hk, 0, 1), s2 = s * s, s3 = s2 * s;
    return (2 * s3 - 3 * s2 + 1) * y[k] + (s3 - 2 * s2 + s) * hk * m[k] + (3 * s2 - 2 * s3) * y[k + 1] + (s3 - s2) * hk * m[k + 1];
  });
}
const curveStart = curve => curve.points[0][0], curveEnd = curve => curve.points.at(-1)[0];
const curvesIn = (a, b) => S.curves.filter(c => curveStart(c) < b && curveEnd(c) > a);
const sameCurveBounds = (a, b) => a && b ? Math.abs(a[0] - b[0]) < 0.001 && Math.abs(a[1] - b[1]) < 0.001 : !a && !b;
const curveInEdit = (curve, edit) => curveStart(curve) < edit.end && curveEnd(curve) > edit.start
  && (edit.curve_bounds ?? [null]).some(bounds => sameCurveBounds(curve.bounds, bounds));
const curvePad = curve => curve.bounds ? 0 : 0.03;
const wireCurveEdit = curves => ({
  curves: curves.map(c => c.points.map(([t, v]) => [+t.toFixed(3), +v.toFixed(1)])),
  curve_bounds: curves.some(c => c.bounds) ? curves.map(c => c.bounds ?? null) : null,
});
function curveValues(curve) {
  const ts = [];
  for (let i = Math.ceil(curveStart(curve) * 100); i <= Math.floor(curveEnd(curve) * 100); i++) ts.push(i / 100);
  return [ts, pchip(curve.points, ts)];
}
function drawCurves() {
  g.save();
  for (const curve of S.curves) {
    if (tx(curveEnd(curve)) < GUT || tx(curveStart(curve)) > W) continue;
    const focus = curve.id === S.curveFocus, [ts, vs] = curveValues(curve);
    g.strokeStyle = DRAWN; g.lineWidth = focus ? 2.6 : 2; g.lineJoin = g.lineCap = 'round';
    g.beginPath();
    ts.forEach((t, i) => i ? g.lineTo(tx(t), cy(vs[i])) : g.moveTo(tx(t), cy(vs[i])));
    g.stroke();
    if (S.tool !== 'draw' && !focus) continue;
    for (const [t, c] of curve.points) {
      const x = tx(t), y = cy(c);
      g.fillStyle = focus ? '#fff4e6' : DRAWN; g.strokeStyle = '#1a1206'; g.lineWidth = 1.5;
      g.fillRect(x - 3.5, y - 3.5, 7, 7); g.strokeRect(x - 3.5, y - 3.5, 7, 7);
    }
  }
  if (drag?.kind === 'stroke' && drag.samples.length > 1) {
    g.strokeStyle = DRAWN; g.globalAlpha = .8; g.lineWidth = 2; g.setLineDash([4, 3]);
    g.beginPath();
    const samples = drag.samples;
    g.moveTo(tx(samples[0][0]), cy(samples[0][1]));
    for (let i = 1; i < samples.length - 1; i++) {
      const [t, c] = samples[i], [nextT, nextC] = samples[i + 1];
      g.quadraticCurveTo(tx(t), cy(c), tx((t + nextT) / 2), cy((c + nextC) / 2));
    }
    const [t, c] = samples.at(-1);
    g.lineTo(tx(t), cy(c));
    g.stroke();
  }
  g.restore();
}
function snapCents(c, free) {
  if (!S.snap || free) return Math.round(c);
  const off = S.sess.key.offset || 0;
  return Math.round((c - off) / 100) * 100 + off;
}
// Keep enough points to describe the stroke within a pitch tolerance, independent of zoom.
function simplify(points, tolerance = 7) {
  const keep = new Uint8Array(points.length);
  keep[0] = keep[points.length - 1] = 1;
  const stack = [[0, points.length - 1]];
  while (stack.length) {
    const [a, b] = stack.pop(), [t0, c0] = points[a], [t1, c1] = points[b];
    let far = -1, best = tolerance;
    for (let i = a + 1; i < b; i++) {
      const [t, c] = points[i];
      const dist = Math.abs(c - (c0 + (c1 - c0) * (t - t0) / (t1 - t0)));
      if (dist > best) { best = dist; far = i; }
    }
    if (far > 0) { keep[far] = 1; stack.push([a, far], [far, b]); }
  }
  return points.filter((_, i) => keep[i]);
}
function pointAt(x, y) {
  const order = [...S.curves].sort((a, b) => (b.id === S.curveFocus) - (a.id === S.curveFocus));
  for (const curve of order) {
    const index = curve.points.findIndex(([t, c]) => Math.abs(tx(t) - x) <= 7 && Math.abs(cy(c) - y) <= 7);
    if (index >= 0) return { curve, index };
  }
  return null;
}
function lineAt(x, y) {
  const t = xt(x);
  for (const curve of S.curves) {
    if (t < curveStart(curve) || t > curveEnd(curve)) continue;
    const value = pchip(curve.points, [t])[0];
    if (Math.abs(cy(value) - y) <= 7) return { curve, t, value };
  }
  return null;
}
function strokePoints(samples) {
  // Resample by audio time so fast and slow mouse gestures get the same light smoothing.
  const bins = new Map();
  for (const [t, c] of samples) {
    const k = Math.round(clamp(t, 0, S.sess.duration) * 100);
    if (!bins.has(k)) bins.set(k, []);
    bins.get(k).push(c);
  }
  const median = list => {
    list.sort((a, b) => a - b);
    return (list[(list.length - 1) >> 1] + list[list.length >> 1]) / 2;
  };
  const knots = [...bins].sort((a, b) => a[0] - b[0]).map(([k, values]) => [k, median(values)]);
  if (knots.length < 2) return [];
  const dense = [];
  for (let i = 1; i < knots.length; i++) {
    const [a, ca] = knots[i - 1], [b, cb] = knots[i];
    for (let k = a; k < b; k++) dense.push((k - a) / (b - a) * (cb - ca) + ca);
  }
  dense.push(knots.at(-1)[1]);
  const first = knots[0][0], last = dense.length - 1;
  return dense.map((c, i) => {
    if (i >= 2 && i <= last - 2) {
      c = (dense[i - 2] + 4 * dense[i - 1] + 6 * c + 4 * dense[i + 1] + dense[i + 2]) / 16;
    } else if (i > 0 && i < last) {
      c = (dense[i - 1] + 2 * c + dense[i + 1]) / 4;
    }
    return [(first + i) / 100, c];
  });
}
function mergeStroke(samples, free, bounds) {
  const filtered = strokePoints(samples);
  if (!filtered.length) return null;
  const points = simplify(filtered).map(([t, c]) => [bounds ? clamp(t, ...bounds) : t, snapCents(c, free)]);
  const t0 = points[0][0], t1 = points.at(-1)[0];
  if (t1 <= t0) return null;
  const touching = S.curves.filter(c => curveStart(c) <= t1 && curveEnd(c) >= t0 && sameCurveBounds(c.bounds, bounds));
  const kept = touching.flatMap(curve => {
    const outer = [];
    // Sample the old line near each edge so a redraw joins it locally, even when the old knots are far apart.
    if (curveStart(curve) < t0) {
      const before = Math.max(curveStart(curve), t0 - 0.06);
      outer.push(...curve.points.filter(([t]) => t < before - 0.001), [before, pchip(curve.points, [before])[0]]);
    }
    if (curveEnd(curve) > t1) {
      const after = Math.min(curveEnd(curve), t1 + 0.06);
      outer.push([after, pchip(curve.points, [after])[0]], ...curve.points.filter(([t]) => t > after + 0.001));
    }
    return outer;
  });
  const curve = { id: touching[0]?.id || 'c' + crypto.randomUUID().slice(0, 8), bounds, points: [...kept, ...points].sort((a, b) => a[0] - b[0]) };
  S.curves = [...S.curves.filter(c => !touching.includes(c)), curve].sort((a, b) => curveStart(a) - curveStart(b));
  return curve;
}
function smoothStroke(stroke, t) {
  stroke.start = Math.min(stroke.start, t);
  stroke.end = Math.max(stroke.end, t);
  const { original, curve } = stroke, radius = 0.12;
  for (let i = 1; i < original.length - 1; i++) {
    const [at, c] = original[i];
    const distance = Math.max(stroke.start - at, at - stroke.end, 0);
    if (distance >= radius) continue;
    const [ta, ca] = original[i - 1], [tb, cb] = original[i + 1];
    const between = ca + (cb - ca) * (at - ta) / (tb - ta);
    const softened = c + 0.6 * (1 - distance / radius) ** 2 * (between - c);
    if (softened !== c) stroke.changed = true;
    curve.points[i][1] = softened;
  }
}
function sampleStroke(stroke, event, rect) {
  const samples = event.getCoalescedEvents?.();
  for (const point of samples?.length ? samples : [event]) {
    const t = xt(point.clientX - rect.left), y = clamp(point.clientY - rect.top, rollTop(), rollBot());
    stroke.samples.push([stroke.bounds ? clamp(t, ...stroke.bounds) : t, yc(y)]);
  }
}
// After any change to a drawn line: select its range for Preview, or, if that line is being previewed, re-render
// it in place so the loop keeps playing while you shape it.
function curveChanged(curve) {
  S.curveFocus = curve?.id ?? null;
  const live = S.preview.length === 1 && S.preview[0].method === 'curve' ? S.preview[0] : null;
  const a0 = curve ? curveStart(curve) - curvePad(curve) : null, b0 = curve ? curveEnd(curve) + curvePad(curve) : null;
  if (live && (!curve || curveInEdit(curve, live))) {
    const a = Math.max(0, Math.min(live.start, a0 ?? live.start)), b = Math.min(S.sess.duration, Math.max(live.end, b0 ?? live.end));
    const curves = curvesIn(a, b).filter(c => (live.curve_bounds ?? [null]).some(bounds => sameCurveBounds(c.bounds, bounds)));
    if (curves.length) {
      S.preview = [{ ...live, start: +a.toFixed(3), end: +b.toFixed(3), ...wireCurveEdit(curves) }];
      if (ratedEdit) ratedEdit = S.preview[0];
      S.sel = { a, b };
      scheduleLive(250);
    } else closeInvalidPreview('No drawn line left. Preview closed.');
  } else if (curve) {
    const editing = S.edits.find(e => e.id === S.editingId);
    if (!editing || !(a0 < editing.end && b0 > editing.start)) S.editingId = null;
    S.sel = { a: Math.max(0, a0), b: Math.min(S.sess.duration, b0) };
    S.selItem = S.selectionAnchor = null;
    // a line you drew is what you asked for: follow it fully unless you ease it down
    if (getMethod() !== 'curve' && !S.editingId) { $('#kStrength').value = 1; showKnob('#kStrength'); }
    setMethod('curve');
  }
  updateSel();
  draw();
}
function deleteFocusedCurve() {
  const curve = S.curves.find(c => c.id === S.curveFocus);
  if (!curve) return toast('Click a drawn line to select it first.');
  S.curves = S.curves.filter(c => c !== curve);
  curveChanged(null);
  toast('Drawn line deleted.');
}
// ------------------------------------------------------------------ timing pins
// A timing group is one phrase: its two ends hold still, and every pin inside it is a point you either keep in
// time (unmoved) or drag to where the syllable should land. The server stretches vowels and pauses between pins.
const TIMING = '#ffd166';
const timingsIn = (a, b) => S.timings.filter(g => g.start < b && g.end > a);
const movedPins = g => g.anchors.filter(p => Math.abs(p.dst - p.src) >= 0.0005).length;
// The pins of every group in a range, plus each group's ends, so a fix covering two phrases still holds between them.
const wireAnchors = groups => groups.flatMap(g => [[g.start, g.start], ...g.anchors.map(p => [p.src, p.dst]), [g.end, g.end]])
  .map(([a, b]) => [+a.toFixed(3), +b.toFixed(3)]);
const fmtShift = d => `${d >= 0 ? '+' : '−'}${Math.round(Math.abs(d) * 1000)} ms`;
function snapOnset(t) {
  let best = t, gap = 0.04;
  for (const onset of S.sess.onsets || []) if (Math.abs(onset - t) < gap) { gap = Math.abs(onset - t); best = onset; }
  return best;
}
function beatGrid() {
  if (!S.beats) return [];
  const grid = [];
  S.beats.forEach((b, i) => { grid.push(b); if (i + 1 < S.beats.length) grid.push((b + S.beats[i + 1]) / 2); });
  return grid;
}
function snapBeat(t, free) {
  if (free || !S.snap || !S.beats) return Math.round(t * 1000) / 1000;
  let best = t, gap = 10 / S.view.pps;                    // within 10 px of a beat or half-beat
  for (const g of beatGrid()) if (Math.abs(g - t) < gap) { gap = Math.abs(g - t); best = g; }
  return Math.round(best * 1000) / 1000;
}
// Where a new group's ends go: the middle of the pauses (150 ms or more) either side of the pin, or the selection
// if the pin is inside it. Never across a protected phrase or another group.
function edgesAround(t) {
  const { pitch, peaks, duration } = S.sess, vocal = hasPitchAnalysis(), need = 15;
  const start = Math.round(t * 100);
  const scan = step => {
    let run = 0;
    const from = clamp(start + (vocal ? 0 : step * 4), 0, pitch.length - 1);
    for (let k = from; k >= 0 && k < pitch.length && (vocal || Math.abs(k - start) <= 75); k += step) {
      const quiet = vocal ? pitch[k] == null : Math.max(Math.abs(peaks.min[k] ?? 0), peaks.max[k] ?? 0) * S.peakScale < 0.02;
      run = quiet ? run + 1 : 0;
      if (run >= need) return (k - step * Math.floor(need / 2)) / 100;
    }
    return vocal ? (step < 0 ? 0 : duration) : clamp(t + step * 0.75, 0, duration);
  };
  let [a, b] = S.sel && t > S.sel.a && t < S.sel.b ? [S.sel.a, S.sel.b] : [scan(-1), scan(1)];
  for (const r of [...S.protected, ...S.timings]) {
    if (r.end <= t) a = Math.max(a, r.end);
    if (r.start >= t) b = Math.min(b, r.start);
  }
  return [a, b];
}
function pinAt(t, free) {
  if (S.protected.some(p => t >= p.start && t <= p.end)) { toast('This phrase is protected, so its timing stays as sung.'); return null; }
  t = free ? t : snapOnset(t);
  let group = S.timings.find(g => t > g.start + 0.03 && t < g.end - 0.03);
  if (!group) {
    const [a, b] = edgesAround(t);
    if (b - a < 0.15 || t - a < 0.03 || b - t < 0.03) { toast('Not enough room here for a timing pin.'); return null; }
    group = { id: 't' + crypto.randomUUID().slice(0, 8), start: a, end: b, anchors: [] };
    S.timings = [...S.timings, group].sort((x, y) => x.start - y.start);
  }
  const near = group.anchors.findIndex(p => Math.abs(p.dst - t) < 0.03);
  if (near >= 0) return { group, index: near, created: false };
  group.anchors.push({ src: +t.toFixed(3), dst: +t.toFixed(3) });
  group.anchors.sort((x, y) => x.src - y.src);
  return { group, index: group.anchors.findIndex(p => p.src === +t.toFixed(3)), created: true };
}
function anchorAt(x) {
  const order = [...S.timings].sort((a, b) => (b.id === S.timingFocus?.id) - (a.id === S.timingFocus?.id));
  for (const group of order) {
    const index = group.anchors.findIndex(p => Math.abs(tx(p.dst) - x) <= 6);
    if (index >= 0) return { group, index };
  }
  return null;
}
function dragAnchor(group, index, t, free) {
  const pins = group.anchors;
  const lo = (index > 0 ? pins[index - 1].dst : group.start) + 0.03, hi = (index < pins.length - 1 ? pins[index + 1].dst : group.end) - 0.03;
  pins[index].dst = clamp(snapBeat(t, free), lo, hi);
}
function removeAnchor(group, index) {
  group.anchors.splice(index, 1);
  if (!group.anchors.length) S.timings = S.timings.filter(g => g !== group);
  S.timingFocus = null;
  timingChanged(S.timings.includes(group) ? group : null, group);
}
function deleteFocusedPin() {
  const group = S.timings.find(g => g.id === S.timingFocus?.id);
  if (!group) return;
  const index = S.timingFocus.index;
  const accepted = S.edits.find(edit => group.id === edit.id + '-t');
  removeAnchor(group, index);
  if (!S.busy) toast(accepted && !movedPins(group)
    ? 'To remove the accepted timing change, remove its fix under Review → Fixes.'
    : 'Timing pin removed.');
}
$('#btnRemovePin').onclick = editorAction('delete timing pin', deleteFocusedPin);

function deleteFocused() {
  if (S.clipFocus) return removeClip(S.clipFocus);
  if (S.tool === 'timing' && S.timingFocus) return deleteFocusedPin();
  if (S.curveFocus) return deleteFocusedCurve();
  toast(S.tool === 'timing' ? 'Click a timing pin to select it first.' : 'Click a drawn line or a timing pin to select it first.');
}
// After any change to the pins: select the phrase for Preview, or re-render the preview in place if it covers it.
function timingChanged(group, removed = group, fresh = false) {
  const span = group || removed;
  const live = S.preview.length === 1 ? S.preview[0] : null;
  if (live && span && span.start < live.end && span.end > live.start) {
    const a = Math.min(live.start, group?.start ?? live.start), b = Math.max(live.end, group?.end ?? live.end);
    const groups = timingsIn(a, b);
    if (!groups.some(movedPins) && live.method === 'timing') {
      S.editingId = S.edits.some(edit => edit.id === live.id) ? live.id : null;
      closeInvalidPreview('No moved timing pins left. Preview closed.');
    }
    else {
      S.preview = [{ ...live, start: +a.toFixed(3), end: +b.toFixed(3), anchors: wireAnchors(groups), timing: live.timing ?? 1 }];
      if (ratedEdit) ratedEdit = S.preview[0];
      S.sel = { a, b };
      scheduleLive(250);
    }
  } else if (group) {
    const editing = S.edits.find(e => e.id === S.editingId);
    if (!editing || !(group.start < editing.end && group.end > editing.start)) S.editingId = null;
    const covered = hasSelection() && S.sel.a <= group.start + 0.001 && S.sel.b >= group.end - 0.001;
    if (!covered) S.sel = { a: group.start, b: group.end };
    S.selItem = S.selectionAnchor = null;
    // a new phrase of pins starts as timing only; once you pick a pitch target as well, later pins keep it
    if (!S.editingId && (fresh || !covered)) setMethod('timing');
  }
  updateSel();
  draw();
}
function drawTimings() {
  const top = rollTop(), bot = rollBot();
  const active = S.tool === 'timing';
  g.save();
  g.font = '600 10px system-ui, -apple-system, sans-serif';
  for (const group of S.timings) {
    if (tx(group.end) < GUT || tx(group.start) > W) continue;
    span(group.start, group.end, `rgba(255,209,102,${active ? 0.7 : 0.35})`, 0, 2);
    for (const t of [group.start, group.end]) vline(t, `rgba(255,209,102,${active ? 0.6 : 0.3})`, 0, 9, 2);
    group.anchors.forEach((pin, index) => {
      const focus = S.timingFocus?.id === group.id && S.timingFocus.index === index, moved = Math.abs(pin.dst - pin.src) >= 0.0005;
      if (moved) {
        const heard = S.preview.find(edit => edit.anchors?.some(([a]) => Math.abs(a - pin.src) < 0.0005));
        const amount = heard ? heard.timing ?? 1 : 1;
        g.setLineDash([3, 3]);
        g.strokeStyle = 'rgba(255,209,102,.45)'; g.lineWidth = 1;
        g.beginPath(); g.moveTo(tx(pin.src), 0); g.lineTo(tx(pin.src), bot); g.stroke();
        g.setLineDash([]);
        const y = 22, x0 = tx(pin.src), x1 = tx(pin.dst), dir = Math.sign(x1 - x0);
        g.strokeStyle = TIMING; g.lineWidth = 1.5;
        g.beginPath(); g.moveTo(x0, y); g.lineTo(x1, y); g.lineTo(x1 - dir * 4, y - 3); g.moveTo(x1, y); g.lineTo(x1 - dir * 4, y + 3); g.stroke();
        const label = fmtShift(amount * (pin.dst - pin.src)) + (amount < 1 ? ` (${pct(amount)})` : ''), wl = g.measureText(label).width;
        g.fillStyle = '#0c0c15'; g.fillRect(x1 + (dir > 0 ? 5 : -wl - 9), y - 7, wl + 4, 13);
        g.fillStyle = TIMING; g.fillText(label, x1 + (dir > 0 ? 7 : -wl - 7), y + 3.5);
      }
      if (!active && !moved && !focus) { vline(pin.dst, 'rgba(255,209,102,.35)', 0, WAVE_H); return; }
      vline(pin.dst, focus ? '#fff2cc' : `rgba(255,209,102,${active ? 0.85 : 0.55})`, 0, bot, focus ? 2 : 1.5);
      const x = tx(pin.dst);
      if (x < GUT || x > W) return;
      g.fillStyle = focus ? '#fff2cc' : TIMING; g.strokeStyle = '#1a1206'; g.lineWidth = 1.5;
      g.beginPath(); g.moveTo(x, 1); g.lineTo(x + 5, 6); g.lineTo(x, 11); g.lineTo(x - 5, 6); g.closePath(); g.fill(); g.stroke();
    });
  }
  g.restore();
}
let hatchPattern;
function hatch() {
  if (hatchPattern) return hatchPattern;
  const tile = document.createElement('canvas');
  tile.width = tile.height = 8;
  const t = tile.getContext('2d');
  t.strokeStyle = 'rgba(123,223,255,.16)'; t.lineWidth = 2;
  t.beginPath(); t.moveTo(-2, 10); t.lineTo(10, -2); t.stroke();
  return (hatchPattern = g.createPattern(tile, 'repeat'));
}
function fmtC(c) { const d = Math.round(c - Math.round(c / 100) * 100); return d ? (d > 0 ? ' +' : ' ') + d + 'c' : ''; }
function noteBlock(x, y, width, height) {
  const cut = Math.min(3, width / 3, height / 3);
  g.beginPath();
  g.moveTo(x + cut, y);
  g.lineTo(x + width, y);
  g.lineTo(x + width, y + height - cut);
  g.lineTo(x + width - cut, y + height);
  g.lineTo(x, y + height);
  g.lineTo(x, y + cut);
  g.closePath();
}
function updateClock() {
  if (!S.sess) return;
  $('#clockNow').textContent = fmtClock(playheadT());
  const p = S.play;
  const count = $('#loopCount');
  const looping = !!p?.loop;
  if (looping) {
    const pass = 1 + Math.floor((p.os - p.oa + Math.max(0, S.ac.currentTime - p.t)) / (p.ob - p.oa));
    if (count.textContent !== String(pass)) count.textContent = pass;
  }
}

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
$('#zoomPhrase').onclick = () => {
  if (!hasSelection()) return;
  const width = W - GUT - 8;
  const seconds = Math.min(S.sess.duration, (S.sel.b - S.sel.a) * 1.45);
  S.view.pps = Math.min(2000, width / seconds);
  S.view.t0 = clamp((S.sel.a + S.sel.b - width / S.view.pps) / 2, 0, Math.max(0, S.sess.duration - width / S.view.pps));
  syncScroll();
  draw();
};
$('#zoomIn').onclick = () => zoom(1.5); $('#zoomOut').onclick = () => zoom(1 / 1.5); $('#zoomFit').onclick = fit;
cv.addEventListener('wheel', e => {
  if (!S.sess) return; e.preventDefault();
  if (e.ctrlKey || e.metaKey) zoom(Math.exp(-e.deltaY * 0.01), e.offsetX);
  else { S.view.t0 += (Math.abs(e.deltaX) > Math.abs(e.deltaY) ? e.deltaX : e.deltaY) / S.view.pps; syncScroll(); draw(); }
}, { passive: false });

// ------------------------------------------------------------------ mouse: select, seek, move notes, pick issues
let drag = null, gestureUndo = null;
const inRoll = y => y >= rollTop() && y < rollBot();
const isNoteTool = () => S.tool === 'select' || S.tool === 'notes';
const noteY = note => hasPercussion() && !note?.sid ? (rollTop() + rollBot()) / 2 : cy(displayedNotePitch(note));
const isSourceNote = note => note.centre != null || hasPercussion() && !note.sid;
const editableNote = note => isSourceNote(note) && (S.layers.notes || S.manual[note.i] != null || noteShapePitch(note) || S.tool === 'notes');
const noteSnap = $('#noteSnap');
const savedNoteSnap = localStorage.getItem('vf_note_snap');
if ([...noteSnap.options].some(option => option.value === savedNoteSnap)) noteSnap.value = savedNoteSnap;
noteSnap.onchange = () => localStorage.setItem('vf_note_snap', noteSnap.value);
function nearestPitchGrid(cents, mode = noteSnap.value, t = null) {
  if (mode === 'free') return Math.round(cents);
  const offset = S.sess.key.offset || 0;
  const midi = Math.round((cents - offset) / 100), key = keyAt(t);
  const pcs = (mode === 'chord' && chordAt(t)?.pcs) || key.scale_pcs;       // between chords, the scale
  if (mode === 'chromatic' || !pcs?.length) return midi * 100 + offset;
  let best, distance = Infinity;
  for (let k = midi - 8; k <= midi + 8; k++) {
    const candidate = k * 100 + offset + (key.bend?.[((k % 12) + 12) % 12] ?? 0) + pitchStretch(k, key.stretch);
    if (!pcs.includes(((k % 12) + 12) % 12) || Math.abs(candidate - cents) >= distance) continue;
    best = candidate;
    distance = Math.abs(candidate - cents);
  }
  return best;
}
function noteAt(x, y, inDraw = false) {
  if (!inRoll(y) || x < GUT || (!isNoteTool() && !inDraw)) return null;
  let best = null, nearest = hasPercussion() ? 10 : Math.max(4, rowH() * 0.35 + 2);
  for (const note of inDraw ? S.sess.notes : everyNote()) {
    if (!editableNote(note)) continue;
    const [start, end] = noteSpan(note), left = tx(start) + 1, right = Math.max(left + 2, tx(end) - 1);
    if (x < left - 2 || x > right + 2) continue;
    const distance = Math.abs(y - noteY(note));
    if (distance > nearest) continue;
    best = note;
    nearest = distance;
  }
  return best;
}
$('#btnSelectNotes').onclick = () => {
  if (!hasSelection() || !isNoteTool()) return;
  const notes = everyNote().filter(n => editableNote(n) && n.start < S.sel.b && n.end > S.sel.a);
  if (!notes.length) return toast('There are no visible notes in this range.');
  S.noteSelection = new Set(notes.map(n => n.i));
  S.noteFocus = notes[0].i;
  updateGuide();
  draw();
};
const inLane = y => y >= WAVE_H && y < WAVE_H + LANE;
function flagAt(x) {
  if (!S.layers.flags) return null;
  const t = xt(x), slop = 3 / S.view.pps;
  return allFlags().find(f => !S.hiddenFlags.has(f.id) && t >= f.start - slop && t <= f.end + slop);
}
cv.addEventListener('pointerdown', e => {
  if (!S.sess || e.button !== 0 || !e.isPrimary) return;
  if (e.offsetX < GUT) { if (hasPitchAnalysis() && isNoteTool() && inRoll(e.offsetY)) selectPitchRow(e.offsetY, e.shiftKey); return; }
  cv.focus({ preventScroll: true });
  S.selectionAnchor = null;
  const x = e.offsetX, y = e.offsetY;
  if (inLane(y)) { const f = flagAt(x); if (f) { pickFlag(f); return; } }
  if (y >= WAVE_H + LANE && y < rollTop()) { pickChord(chordAt(xt(x))); return; }
  cv.setPointerCapture(e.pointerId);
  if (y >= rollBot()) { stop(); drag = { kind: 'scrub' }; scrubTo(xt(x)); return; }
  const clip = clipAt(x, y);
  S.clipFocus = clip?.id ?? null;
  if (clip) { gestureUndo = editorSnapshot(); drag = { kind: 'clip', clip, x0: x, y0: y, at: clip.at, pitch: clip.pitch }; draw(); return; }
  const note = noteAt(x, y);
  gestureUndo = note || S.tool !== 'select' ? editorSnapshot() : null;
  if (note) {
    const group = S.noteSelection.has(note.i) ? everyNote().filter(n => S.noteSelection.has(n.i) && editableNote(n)) : [note];
    const notes = new Map(group.map(n => [n, displayedNotePitch(n)]));
    drag = { kind: 'note', n: note, notes, x0: x, y0: y, t0: xt(x), c0: notes.get(note), allowRange: S.tool === 'select',
      edge: S.tool === 'notes' || hasPercussion() ? noteEdge(note, x) : null, assign: (S.tool === 'notes' || hasPercussion()) && e.altKey && !note.sid };
    cv.style.cursor = 'ns-resize';
    draw();
    return;
  }
  if (S.tool === 'timing' && y < rollBot()) {
    const hit = anchorAt(x);
    if (hit && e.altKey) { removeAnchor(hit.group, hit.index); return; }
    const pin = hit ? { ...hit, created: false } : pinAt(xt(x), e.shiftKey);
    if (pin) { S.timingFocus = { id: pin.group.id, index: pin.index }; drag = { kind: 'anchor', ...pin, x0: x }; S.curveFocus = null; draw(); }
    return;
  }
  if (S.tool === 'draw' && y > rollTop() && y < rollBot()) {
    const hit = pointAt(x, y);
    if (hit && e.altKey) {
      if (hit.curve.points.length <= 2) S.curves = S.curves.filter(c => c !== hit.curve);
      else hit.curve.points.splice(hit.index, 1);
      curveChanged(S.curves.includes(hit.curve) ? hit.curve : null);
      return;
    }
    if (hit) { S.curveFocus = hit.curve.id; drag = { kind: 'point', ...hit }; draw(); return; }
    if (e.altKey) {
      const t = xt(x);
      const curve = lineAt(x, y)?.curve ?? S.curves.find(c => c.id === S.curveFocus && curveStart(c) <= t && t <= curveEnd(c));
      if (curve) {
        drag = { kind: 'smooth', curve, original: curve.points.map(p => [...p]), start: t, end: t };
        smoothStroke(drag, t);
        draw();
      }
      return;
    }
    const withinNote = $('#drawNote').checked;
    const note = withinNote ? noteAt(x, y, true) : null;
    if (withinNote && !note) { toast('Start the stroke on a visible note.'); return; }
    const bounds = note ? [note.start, note.end] : null;
    drag = { kind: 'stroke', x0: x, line: lineAt(x, y), bounds, samples: [[bounds ? clamp(xt(x), ...bounds) : xt(x), yc(y)]] };
    return;
  }
  if (S.tool === 'notes' && inRoll(y) && e.altKey) { startPaint(x, y, e.shiftKey); return; }
  if (S.tool === 'notes' && inRoll(y)) { drag = { kind: 'box', x0: x, y0: y, x, y, add: e.shiftKey }; return; }
  drag = { kind: 'sel', x0: x, t0: xt(x) };
});
cv.addEventListener('pointermove', e => {
  const r = cv.getBoundingClientRect(), x = e.clientX - r.left, y = e.clientY - r.top;
  if (drag?.kind === 'stroke') {
    const stroke = drag;
    sampleStroke(stroke, e, r);
    if (!stroke.frame) stroke.frame = requestAnimationFrame(() => {
      stroke.frame = 0;
      if (drag === stroke) draw();
    });
    return;
  }
  if (drag?.kind === 'anchor') {
    if (!drag.moved && Math.abs(x - drag.x0) <= 3) return;
    drag.moved = true;
    const pins = drag.group.anchors;
    const pin = pins[drag.index];
    dragAnchor(drag.group, drag.index, xt(x), e.shiftKey);
    S.timingFocus = { id: drag.group.id, index: pins.indexOf(pin) };
    draw();
    const d = pin.dst - pin.src;
    hover(e.clientX, e.clientY, Math.abs(d) < 0.0005 ? 'In time: this pin holds' : `${fmtShift(d)} · lands ${d > 0 ? 'later' : 'earlier'} (sung at ${fmt(pin.src)})`);
    return;
  }
  if (drag?.kind === 'smooth') { smoothStroke(drag, xt(x)); draw(); return; }
  if (drag?.kind === 'point') {
    const p = drag.curve.points, i = drag.index;
    const lo = i > 0 ? p[i - 1][0] + 0.01 : drag.curve.bounds?.[0] ?? 0;
    const hi = i < p.length - 1 ? p[i + 1][0] - 0.01 : drag.curve.bounds?.[1] ?? S.sess.duration;
    const c = snapCents(yc(y), e.shiftKey);
    p[i] = [clamp(xt(x), lo, hi), c];
    drag.moved = true;
    draw();
    hover(e.clientX, e.clientY, `${noteName(c)}${fmtC(c)} at ${fmt(p[i][0])}`);
    return;
  }
  if (drag?.kind === 'scrub') { scrubTo(xt(x)); return; }
  if (drag?.kind === 'clip') { dragClip(e, x, y); return; }
  if (drag?.kind === 'paint') { paintTo(x, y); return; }
  if (drag?.kind === 'box') { Object.assign(drag, { x, y }); draw(); return; }
  if (drag?.kind === 'note' && dragNoteTime(e, x, y)) return;
  if (drag?.kind === 'note') {
    if (!hasPitchAnalysis()) return;
    const dx = Math.abs(x - drag.x0), dy = drag.y0 - y;
    if (drag.pitch == null && drag.allowRange && dx > 3 && dx > Math.abs(dy)) {
      drag = { kind: 'sel', x0: drag.x0, t0: drag.t0 };
      gestureUndo = null;
      cv.style.cursor = 'crosshair';
    } else {
      if (drag.pitch == null && Math.abs(dy) <= 3) return;
      const shift = dy / rowH() * 100, free = e.shiftKey || noteSnap.value === 'free';
      if (Math.abs(dy) < 0.5) drag.pitch = drag.c0;
      else if (drag.notes.size > 1 && (free || noteSnap.value === 'chromatic')) {
        drag.pitch = drag.c0 + (free ? Math.round(shift) : Math.round(shift / 100) * 100);
      } else drag.pitch = nearestPitchGrid(drag.c0 + shift, free ? 'free' : noteSnap.value, noteMiddle(drag.n));
      holdTone(drag.pitch);
      draw();
      const detail = drag.notes.size > 1 ? `${plural(drag.notes.size, 'note')} · ${Math.round(drag.pitch - drag.c0)}¢ shift`
        : `${noteName(drag.pitch)}${fmtC(drag.pitch)}  (sung ${noteName(drag.n.centre)}${fmtC(drag.n.centre)})`;
      hover(e.clientX, e.clientY, detail);
      return;
    }
  }
  if (drag?.kind === 'sel') { const t = xt(x); if (Math.abs(x - drag.x0) > 3) { S.noteSelection.clear(); S.sel = { a: clamp(Math.min(drag.t0, t), 0, S.sess.duration), b: clamp(Math.max(drag.t0, t), 0, S.sess.duration) }; S.selItem = S.editingId = null; updateSel(); draw(); } }
  if (S.sess && x >= GUT && x <= W && y >= 0 && y <= H && !drag) {
    const note = noteAt(x, y), t = xt(x), lines = [fmt(t) + (hasPitchAnalysis() && inRoll(y) ? ' · ' + noteName(yc(y)) : '') + barLabel(t)];
    const clip = clipAt(x, y);
    if (y >= rollBot()) lines.push('Drag to scrub');
    if (clip) lines.push('Pasted: drag to move or transpose, Backspace removes it');
    else if (note) lines.push(...noteTips(note));
    const f = S.layers.flags && allFlags().find(f => !S.hiddenFlags.has(f.id) && t >= f.start && t <= f.end);
    if (f) lines.push(`${kindLabel(f.kind)}: ${f.reason}` + (inLane(y) ? ' — click to select' : ''));
    const m = S.layers.marks && S.marks.find(m => t >= m.start && t <= m.end); if (m) lines.push('Your mark: ' + (MARK_LABEL[m.tag] || m.tag) + (m.comment ? ` (${m.comment})` : ''));
    if (S.protected.some(p => t >= p.start && t <= p.end)) lines.push('Protected: batch passes leave this phrase alone');
    const c = visibleChecks().find(c => t >= c.start && t <= c.end); if (c) lines.push(`Worth a listen · ${CHECK_LABEL[c.kind] || c.kind}: ${c.reason}`);
    const pin = anchorAt(x);
    if (pin) {
      const { src, dst } = pin.group.anchors[pin.index];
      lines.push(Math.abs(dst - src) < 0.0005 ? 'Timing pin: holds this syllable in time' : `Timing pin: ${fmtShift(dst - src)}, sung at ${fmt(src)}`);
      if (S.tool === 'timing') lines.push('Drag to move it · Alt-click removes it');
    }
    hover(e.clientX, e.clientY, lines.join('\n'));
    cv.style.cursor = y >= rollBot() ? 'ew-resize' : clip ? 'move' : inLane(y) ? (flagAt(x) ? 'pointer' : 'default')
    : note ? (S.tool === 'notes' || hasPercussion() ? (noteEdge(note, x) ? 'ew-resize' : 'move') : 'ns-resize')
      : S.tool === 'draw' && inRoll(y) ? (pointAt(x, y) ? (e.altKey ? 'not-allowed' : 'grab') : e.altKey ? 'cell' : 'crosshair')
      : S.tool === 'timing' && y < rollBot() ? (anchorAt(x) ? (e.altKey ? 'not-allowed' : 'ew-resize') : 'cell') : 'crosshair';
  } else if (!drag) $('#hover').style.display = 'none';
});
async function finishCanvasEdit(e) {
  const before = gestureUndo;
  gestureUndo = null;
  const label = S.tool === 'timing' ? 'timing pin change' : S.tool === 'draw' ? 'pitch curve change' : 'note move';
  try {
    await finishCanvasGesture(e);
  } finally {
    rememberEdit(before, label);
    updateUndoButton();
  }
}
function finishCanvasGesture(e) {
  releaseTone();
  if (!drag) return;
  const d = drag; drag = null;
  if (d.kind === 'scrub') { updateSel(); draw(); return; }
  if (d.kind === 'clip') return finishClip(d, e);
  if (d.kind === 'paint') { updateSel(); draw(); return; }
  if (d.kind === 'box') return finishBox(d, e);
  if (d.kind === 'note') {
    if (e.type !== 'pointerup') { draw(); return; }
    if (d.dt != null) return finishNoteTime(d);
    if (d.pitch != null && d.pitch !== d.c0) {
      S.noteFocus = d.n.i;
      S.noteSelection = new Set([...d.notes.keys()].map(n => n.i));
      const shift = d.pitch - d.c0;
      const notes = [...d.notes.keys()];
      if (notes.some(note => note.sid)) return moveTogether(notes, { pitch: shift });
      for (const [note, cents] of d.notes) S.manual[note.i] = cents + shift - noteShapePitch(note);
      return previewMovedNotes(notes);
    }
    if (d.pitch != null) { draw(); return; }
    S.noteFocus = d.n.i;
    const add = e.shiftKey || e.metaKey || e.ctrlKey;
    if (!add) S.noteSelection = new Set([d.n.i]);
    else if (S.noteSelection.has(d.n.i)) S.noteSelection.delete(d.n.i);
    else S.noteSelection.add(d.n.i);
    if (d.allowRange && !add) {
      S.playhead = clamp(d.t0, 0, S.sess.duration);
      S.sel = S.selItem = S.editingId = null;
    }
    updateSel();
    draw();
    return;
  }
  if (e.type === 'pointercancel' && ['sel', 'stroke'].includes(d.kind)) { draw(); return; }
  if (d.kind === 'point') { if (d.moved) curveChanged(d.curve); return; }
  if (d.kind === 'anchor') {
    if (d.moved || d.created) timingChanged(d.group, d.group, d.created && d.group.anchors.length === 1);
    else { const { group } = d; S.sel = S.preview.length ? S.sel : { a: group.start, b: group.end }; updateSel(); draw(); }
    return;
  }
  if (d.kind === 'smooth') { if (d.changed) curveChanged(d.curve); else draw(); return; }
  if (d.kind === 'stroke') {
    if (e.type !== 'pointerup') { draw(); return; }
    const r = cv.getBoundingClientRect(), x = e.clientX - r.left;
    sampleStroke(d, e, r);
    const drew = d.samples.some(([t]) => Math.abs(tx(t) - d.x0) > 3);
    const curve = drew ? mergeStroke(d.samples, e.shiftKey, d.bounds) : null;
    if (curve) return curveChanged(curve);
    if (d.line) return curveChanged(d.line.curve);           // a click on a line selects it
    S.playhead = clamp(xt(x), 0, S.sess.duration);
    S.curveFocus = null;
    if (!S.preview.length) S.sel = S.selItem = S.editingId = null;
    updateSel(); draw();
    return;
  }
  if (d.kind === 'sel') {
    const r = cv.getBoundingClientRect(), x = e.clientX - r.left;
    if (Math.abs(x - d.x0) <= 3) { S.noteSelection.clear(); S.playhead = clamp(xt(x), 0, S.sess.duration); S.sel = S.selItem = S.editingId = null; updateSel(); draw(); }
  }
  if (d.kind === 'sel' && S.play?.loop && hasSelection()) play(S.play.src, S.sel.a, S.sel.b);
}
cv.addEventListener('pointerup', finishCanvasEdit);
cv.addEventListener('pointercancel', finishCanvasEdit);
cv.addEventListener('lostpointercapture', e => { if (drag?.kind === 'note' || drag?.kind === 'stroke') finishCanvasEdit(e); });
cv.addEventListener('dblclick', editorAction('edit note or curve', e => {
  if (!S.sess) return;
  if (S.tool === 'draw') {
    const hit = !pointAt(e.offsetX, e.offsetY) && lineAt(e.offsetX, e.offsetY);
    if (!hit) return;
    hit.curve.points.push([hit.t, Math.round(hit.value)]);
    hit.curve.points.sort((a, b) => a[0] - b[0]);
    curveChanged(hit.curve);
    return;
  }
  const n = noteAt(e.offsetX, e.offsetY);
  if (n?.sid) return;
  if (n && e.altKey && S.tool === 'notes') return changeNotes('split', [n], { at: xt(e.offsetX) });
  if (n && S.manual[n.i] != null) { delete S.manual[n.i]; manualCandidate(); draw(); toast('Note reset to what you sang.'); }
}));
function hover(x, y, txt) {
  const h = $('#hover'); h.textContent = txt; h.style.display = 'block';
  const r = h.getBoundingClientRect();
  h.style.left = Math.min(x + 14, innerWidth - r.width - 8) + 'px'; h.style.top = Math.min(y + 14, innerHeight - r.height - 8) + 'px';
}
cv.addEventListener('mouseleave', () => { if (!drag) $('#hover').style.display = 'none'; });

function manualCandidate(notes = S.sess.notes.filter(n => S.manual[n.i] != null)) {
  if (!notes.length) { updateSel(); draw(); return; }
  const a = Math.max(0, Math.min(...notes.map(n => n.start)) - 0.05), b = Math.min(S.sess.duration, Math.max(...notes.map(n => n.end)) + 0.05);
  S.sel = { a, b }; S.selectionAnchor = S.selItem = S.editingId = null; setMethod('manual'); draw();
}

// ------------------------------------------------------------------ tools + keys
$$('.tool').forEach(b => b.onclick = () => setTool(b.dataset.tool));
$('#snap').checked = S.snap;
$('#snap').onchange = () => { S.snap = $('#snap').checked; localStorage.setItem('vf_snap', S.snap ? '1' : '0'); };
function setTool(t) {
  if (!hasPitchAnalysis() && (t === 'draw' || t === 'notes' && !hasPercussion())) t = 'timing';
  S.tool = t;
  $$('.tool').forEach(b => {
    const active = b.dataset.tool === t;
    b.classList.toggle('active', active);
    b.setAttribute('aria-pressed', active);
  });
  if (t === 'notes') focusNote();
  $('#noteSnapWrap').hidden = $('#auditionWrap').hidden = !hasPitchAnalysis() || !isNoteTool();
  $('#selectBy').hidden = !isNoteTool() || !hasPitchAnalysis() && !hasPercussion();
  $('#drawNoteWrap').hidden = t !== 'draw';
  $('#snapWrap').hidden = t !== 'draw' && t !== 'timing' && !(t === 'notes' && S.beats);
  $('#snapWrap').title = t === 'timing' || t === 'notes'
    ? 'Snap timing to beats and half-beats. Hold Shift to move freely.'
    : "Pull drawn points to semitones in your take's tuning. Hold Shift to place a point freely.";
  $('#snap').setAttribute('aria-label', t === 'draw' ? 'Snap drawn points to notes' : 'Snap timing to the beat');
  updateGuide();
  draw();
}

// The analyser taps the active source without changing the audio output.
const spectrum = $('#spectrum').getContext('2d');
const motionToggle = $('#motion');
const reduceMotion = matchMedia('(prefers-reduced-motion: reduce)');
const sourceColors = { take: '#7bdfff', orig: '#ff81bd', render: '#55f3bc', offer: '#ffa06b' };
let motion = localStorage.getItem('vf_motion') ?? (reduceMotion.matches ? 'off' : 'on');
let analyser, bins, bands;

function connectSpectrum(node) {
  if (!analyser) {
    analyser = S.ac.createAnalyser();
    analyser.fftSize = 2048;
    analyser.smoothingTimeConstant = .72;
    analyser.minDecibels = -86;
    analyser.maxDecibels = -18;
    bins = new Uint8Array(analyser.frequencyBinCount);
    // Give more room to the lower octaves where most vocal energy sits.
    const binHz = S.ac.sampleRate / analyser.fftSize;
    bands = Array.from({ length: 37 }, (_, i) => Math.floor(65 * 180 ** (i / 36) / binHz));
  }
  node.connect(analyser);
}

function drawSpectrum() {
  const active = S.play && motion === 'on';
  const { width, height } = spectrum.canvas;
  spectrum.clearRect(0, 0, width, height);
  if (active) analyser.getByteFrequencyData(bins);
  const gradient = spectrum.createLinearGradient(0, 0, width, 0);
  gradient.addColorStop(0, sourceColors[S.play?.src || S.lastSource]);
  gradient.addColorStop(.6, '#a485ff');
  gradient.addColorStop(1, '#fa76d7');
  spectrum.fillStyle = gradient;
  for (let i = 0; i < 36; i++) {
    let peak = 0;
    if (active) {
      const end = Math.max(bands[i] + 1, bands[i + 1]);
      for (let j = bands[i]; j < end; j++) peak = Math.max(peak, bins[j]);
    }
    const idle = 5 + 22 * Math.abs(Math.sin(i * .4) * Math.sin(i * 1.2));
    const size = active ? 4 + peak / 255 * (height - 4) : idle;
    spectrum.fillRect(i * 6 + 6, (height - size) / 2, 3.5, size);
  }
}

function updateMotion() {
  const enabled = motion === 'on';
  motionToggle.setAttribute('aria-pressed', String(enabled));
  motionToggle.title = enabled ? 'Reduce playback motion' : 'Enable playback animations';
  document.body.classList.toggle('reduce-motion', !enabled);
  drawSpectrum();
}
motionToggle.onclick = () => {
  motion = motion === 'on' ? 'off' : 'on';
  localStorage.setItem('vf_motion', motion);
  updateMotion();
  draw();
  toast(motion === 'on' ? 'Playback animations on' : 'Reduced motion on');
};
reduceMotion.onchange = () => {
  if (localStorage.getItem('vf_motion') === null) {
    motion = reduceMotion.matches ? 'off' : 'on';
    updateMotion();
  }
};
updateMotion();

function drawPlayback(px, bottom, time) {
  const p = S.play;
  const color = sourceColors[p.src];
  const start = tx(p.ta), end = tx(p.tb);
  if (end <= GUT || start >= W) return;
  g.save();
  g.beginPath();
  g.rect(Math.max(GUT, start), 0, Math.min(end, W) - Math.max(GUT, start), bottom);
  g.clip();
  if (motion === 'on') {
    const tail = g.createLinearGradient(px - 78, 0, px, 0);
    tail.addColorStop(0, color + '00');
    tail.addColorStop(1, color + '40');
    g.fillStyle = tail;
    g.fillRect(px - 78, 0, 78, bottom);
    if (p.loop) {
      // Time the flash from the audio clock, even after a backgrounded window resumes.
      const duration = p.ob - p.oa;
      const elapsed = p.os - p.oa + Math.max(0, S.ac.currentTime - p.t);
      const flash = 1 - (elapsed % duration) / Math.min(.26, duration * .45);
      if (duration > .35 && elapsed >= duration && flash > 0) {
        g.fillStyle = color;
        g.globalAlpha = flash * .24;
        g.fillRect(start, 0, 5 + 24 * (1 - flash), bottom);
        g.fillRect(end - 5 - 24 * (1 - flash), 0, 5 + 24 * (1 - flash), bottom);
        g.globalAlpha = 1;
      }
    }
    g.shadowColor = color;
    g.shadowBlur = 10;
  }
  g.fillStyle = color;
  g.fillRect(start, WAVE_H - 3, px - start, 3);
  if (p.loop) {
    g.fillRect(start, 0, 2, bottom);
    g.fillRect(end - 2, 0, 2, bottom);
    g.fillRect(start, 0, end - start, 2);
  }
  g.fillRect(px - 1, 0, 2, bottom);
  if (motion === 'on' && px >= GUT && px <= W) {
    const frame = Math.round(time * 100);
    let cents = S.sess.pitch[frame];
    if (p.src === 'orig') cents = S.sess.cover.pitch_warped[frame];
    if (p.src === 'offer') cents = S.offer?.pitch[frame];
    if (p.src === 'render') cents = (S.layers.measured && S.measured?.[frame]) ?? S.plan?.[frame] ?? cents;
    if (cents != null) {
      const y = cy(cents);
      g.beginPath();
      g.arc(px, y, 5, 0, Math.PI * 2);
      g.fill();
      g.fillStyle = '#fff';
      g.beginPath();
      g.arc(px, y, 2.5, 0, Math.PI * 2);
      g.fill();
    }
  }
  g.restore();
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
  const node = S.ac.createBufferSource(); node.buffer = buf; const output = trackOutput(src); node.connect(output?.input ?? S.ac.destination);
  connectSpectrum(node);
  const loop = $('#loop').checked;
  const when = S.ac.currentTime + 0.02;          // a shared start time keeps the vocal and the backing track together
  if (loop) { node.loop = true; node.loopStart = oa; node.loopEnd = ob; node.start(when, os); } else node.start(when, os, ob - os);
  S.play = { node, src, ta, tb, oa, ob, os, t: when, loop, output };
  S.play.backing = startBacking(S.play, when);
  S.play.click = startClick(S.play, when);
  S.play.chords = startChords(S.play, when);
  S.play.tracks = startTracks(S.play, when);
  node.onended = () => { node.disconnect(); if (S.play?.node === node) { S.play.backing?.node.stop(); S.play.click?.node.stop(); S.play.chords?.node.stop(); stopTracks(S.play); S.play = null; S.playhead = tb; highlightPlay(); draw(); } };
  S.lastSource = src; highlightPlay(); tick(node);
}
function stop() { if (S.play) { const p = S.play; S.play = null; S.playhead = playheadT(p); try { p.node.stop(); p.backing?.node.stop(); p.click?.node.stop(); p.chords?.node.stop(); stopTracks(p); } catch (e) {} } highlightPlay(); draw(); }
// The backing track shares the take's timeline, so it follows Mine and Fixed. The reference runs on its own
// time-warped clock and would drift against it, so it plays alone.
function startBacking(p, when) {
  const backing = S.backing;
  if (!backing.on || !backing.buf || p.src === 'orig') return null;
  return startLayer(backing.buf, backing.gain, p, when);
}
function startClick(p, when) {
  if (!S.click.on || !S.beats || p.src === 'orig') return null;
  S.click.buf ||= clickBuffer();
  return startLayer(S.click.buf, 0.7, p, when);
}
function startLayer(buffer, level, p, when) {
  const end = Math.min(p.tb, buffer.duration), start = Math.min(p.ta, end);
  if (end - start < 0.01) return null;
  const node = S.ac.createBufferSource(), gain = S.ac.createGain();
  node.buffer = buffer;
  gain.gain.value = level;
  node.connect(gain).connect(S.ac.destination);
  const from = clamp(p.os, start, end);
  if (p.loop) { node.loop = true; node.loopStart = start; node.loopEnd = end; node.start(when, from); }
  else node.start(when, from, end - from);
  return { node, gain };
}
function restartPlayback() { if (S.play) play(S.play.src, S.play.ta, S.play.tb, playheadT()); }
function playheadT(p = S.play) {
  if (!p) return S.playhead;
  const dur = p.ob - p.oa;
  let pos = p.os + Math.max(0, S.ac.currentTime - p.t);
  if (p.loop) pos = p.oa + ((pos - p.oa) % dur);
  return p.ta + clamp((pos - p.oa) / dur, 0, 1) * (p.tb - p.ta);
}
function tick(node) {
  if (S.play?.node !== node) return;
  const time = playheadT();
  if (tx(time) > W || tx(time) < GUT) {
    S.view.t0 = Math.max(0, time - (W - GUT) * .12 / S.view.pps);
    syncScroll();
  }
  draw();
  requestAnimationFrame(() => tick(node));
}
function highlightPlay() {
  const controls = { take: '#playMine', orig: '#playOrig', render: '#playFixed' };
  for (const [source, selector] of Object.entries(controls)) {
    $(selector).classList.toggle('active', S.play?.src === source);
    $(selector).classList.toggle('source-current', !S.play && S.lastSource === source);
  }
  const playing = !!S.play;
  $('#loopCount').hidden = !S.play?.loop;
  $('#playToggle').classList.toggle('playing', playing);
  $('#playToggle').setAttribute('aria-label', playing ? 'Stop' : 'Play');
  $('#abBefore').classList.toggle('active', S.play?.src === 'take');
  $('#abAfter').classList.toggle('active', S.play?.src === 'render');
  window.chatPlaying?.();
}
$('#playMine').onclick = () => playSrc('take'); $('#playOrig').onclick = () => playSrc('orig'); $('#playFixed').onclick = () => playSrc('render');
$('#playToggle').onclick = togglePlay;
$('#loop').onchange = restartPlayback;

// ------------------------------------------------------------------ repair controls
const knobs = { strength: '#kStrength', timing: '#kTiming', humanize: '#kHumanize', transition_ms: '#kTransition', vibrato: '#kVibrato', drift: '#kDrift', entry: '#kEntry', exit: '#kExit' };
const EXPRESSION = ['vibrato', 'drift', 'entry', 'exit'];
const rangeLabel = (a, b) => `${fmt(a)} – ${fmt(b)}`;
const methodLabel = { auto: 'Song key', original: 'Reference', manual: 'My notes', curve: 'Drawn line', center: 'Correct Pitch', timing: 'Timing', notes: 'Note shaping', paste: 'Pasted notes', transpose: 'Transpose' };
const hasTiming = edit => !!edit?.anchors?.some(([a, b]) => Math.abs(a - b) >= 0.0005);
const fixTitle = edit => edit.method === 'timing' ? 'Timing' : edit.method === 'notes' && hasPercussion() ? 'Hit shaping' : methodLabel[edit.method] + (hasTiming(edit) ? ' + timing' : '');
const rendererLabel = { hifigan: 'HiFiGAN', 'td-psola': 'TD-PSOLA' };
const sessionRenderers = () => S.sess?.renderers || ['hifigan'];
const engineOf = edit => edit?.engine || 'hifigan';
const visibleFlags = () => allFlags().filter(f => !S.hiddenFlags.has(f.id));
const isProtected = range => S.protected.some(p => range.start < p.end && range.end > p.start);
const eligibleFlags = () => {
  const used = fixedIds();
  return visibleFlags().filter(f => f.kind !== 'uncertain' && !used.has('f' + f.id) && !isProtected(f));
};
// Preview edits carry a few client-only fields (skip, label, rating). The server only gets the edit itself.
const wire = ({ rating, skip, label, ...edit }) => edit;
const kept = preview => preview.filter(edit => !edit.skip);
const renderSet = () => applyPreview(S.edits, kept(S.preview)).map(wire);
const renderKey = (edits, review) => `${S.sess.sid}|${review ? 'r' : ''}|${JSON.stringify(edits)}`;
const checkKey = c => `${c.kind}@${c.start.toFixed(1)}:${c.edit_id}`;
function visibleChecks() {
  if (!S.preview.length) return [];
  const ids = new Set(kept(S.preview).map(edit => edit.id));
  return S.checks.filter(c => ids.has(c.edit_id) && !S.dismissedChecks.has(checkKey(c)));
}
function setKnobs(v) {
  for (const [key, selector] of Object.entries(knobs)) {
    $(selector).value = v[key] ?? 1;          // older fixes have no expression settings: as sung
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
// While a preview is open, settings apply to what you are hearing (the focused phrase, or every kept phrase)
// and the audio updates in place. Changing the target itself still needs Preview again.
for (const [key, selector] of Object.entries(knobs)) {
  $(selector).addEventListener('change', () => key === 'strength'
    ? S.preview.length && setLiveStrength(+$(selector).value, 200)
    : applyLive({ [key]: +$(selector).value }));
}
$('#kLanding').addEventListener('change', () => applyLive({ fix_landing: $('#kLanding').checked }));
function applyLive(change) {
  if (!S.preview.length) return;
  const ids = new Set(scopeEdits().map(edit => edit.id));
  S.preview = S.preview.map(edit => ids.has(edit.id) ? { ...edit, ...change } : edit);
  if (ratedEdit && S.preview.length === 1) ratedEdit = S.preview[0];
  scheduleLive(200);
}
// Drift, entry and exit reshape your own notes, so they apply to Song key and My notes. Vibrato also scales the
// movement kept on a drawn line or reference notes; the reference's full curve brings its own vibrato.
const editControls = '#repairControls input, #repairControls select, #kLive, #kLiveTiming';
function beginControlUndo(event) {
  const control = event.target.closest(editControls) || event.target.closest('label')?.control;
  if (control?.matches(editControls) && !control.disabled) controlUndo = { control, before: editorSnapshot() };
}
document.addEventListener('pointerdown', beginControlUndo, true);
document.addEventListener('keydown', event => {
  if (!event.metaKey && !event.ctrlKey && !event.altKey) beginControlUndo(event);
}, true);
document.addEventListener('change', event => {
  if (controlUndo?.control !== event.target) return;
  rememberEdit(controlUndo.before, 'settings change');
  controlUndo = null;
});
function updateExpressionControls() {
  const method = getMethod(), ownNotes = method === 'auto' || method === 'manual';
  for (const selector of ['#kDrift', '#kEntry', '#kExit', '#kLanding']) $(selector).disabled = !ownNotes;
  $('#kVibrato').disabled = (method === 'original' && $('#kCoverMode').value === 'curve') || method === 'timing';
  for (const selector of ['#kStrength', '#kHumanize', '#kTransition']) $(selector).disabled = method === 'timing';
}
const getKnobs = () => ({
  strength: +$('#kStrength').value, timing: +$('#kTiming').value, humanize: +$('#kHumanize').value,
  transition_ms: +$('#kTransition').value, fix_landing: $('#kLanding').checked,
  vibrato: +$('#kVibrato').value, drift: +$('#kDrift').value, entry: +$('#kEntry').value, exit: +$('#kExit').value,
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
      : "Moves the centres of your notes toward the reference and keeps the shape of your slides.";
  } else if (method === 'timing') {
    const groups = S.sel ? timingsIn(S.sel.a, S.sel.b) : [], moved = groups.reduce((n, g) => n + movedPins(g), 0);
    if (!hasPitchAnalysis()) {
      help.textContent = moved ? `${plural(moved, 'moved timing pin')}. Preview to hear where the sounds land.` : 'Set a pin in Timing and drag it to move a sound.';
      return;
    }
    if (moved) { help.replaceChildren('Keeps the pitch you sang and moves ', el('b', null, plural(moved, 'syllable')), '. Vowels and pauses stretch; consonants keep their speed.'); return; }
    help.classList.add('warn');
    const link = el('button', 'inline-link', 'Timing');
    link.type = 'button'; link.onclick = () => setTool('timing');
    help.replaceChildren(groups.length ? 'Your pins hold, but none has moved yet. Drag a pin left or right with ' : 'No timing pins here yet. Switch to ', link, groups.length ? ' (T).' : ' (T), click to pin the syllables that are in time, then drag the late one.');
  } else if (method === 'curve') {
    const n = S.sel ? curvesIn(S.sel.a, S.sel.b).length : 0;
    if (n) { help.replaceChildren('Follows the ', el('b', null, plural(n, 'line')), ' you drew. Humanize keeps your own vibrato on top of it; at 0% the fix follows the line exactly.'); return; }
    help.classList.add('warn');
    const link = el('button', 'inline-link', 'Draw');
    link.type = 'button'; link.onclick = () => setTool('draw');
    help.replaceChildren('Nothing drawn here yet. Switch to ', link, ' (G) and drag across the roll.');
  } else {
    const n = movedInSelection();
    if (n) { help.replaceChildren('Uses the ', el('b', null, plural(n, 'note')), ' you moved in this range.'); return; }
    help.classList.add('warn');
    if (S.tool === 'select' || S.tool === 'notes') {
      help.textContent = 'Drag a note up or down to set its pitch.';
    } else {
      const link = el('button', 'inline-link', 'Select');
      link.type = 'button'; link.onclick = () => setTool('select');
      help.replaceChildren('Choose ', link, ' and drag a note up or down.');
    }
  }
}
function updateSel() {
  const selected = hasSelection(), flag = selectedFlag(), panel = $('#pSel'), center = focusedCentering();
  panel.classList.toggle('has-sel', selected);
  panel.classList.toggle('reviewing', S.preview.length > 0);
  panel.classList.toggle('adjusting', S.adjusting);
  $('#btnAdjust').setAttribute('aria-expanded', !center && S.adjusting);
  if (center) $('#btnAdjust').setAttribute('aria-haspopup', 'dialog');
  else $('#btnAdjust').removeAttribute('aria-haspopup');
  $('#btnAdjust').hidden = !selected && !center;
  $('#btnAdjust').textContent = center ? 'Correct Pitch settings' : S.adjusting ? 'Hide settings' : 'Adjust settings';
  $('#btnCenterPitch').disabled = !S.sess?.notes.some(note => note.centre != null && !note.flags.includes('uncertain'));
  $('#selTitle').textContent = S.preview.length ? 'Compare' : S.editingId ? 'Edit accepted fix' : selected ? (hasPitchAnalysis() ? 'Pitch correction' : 'Timing edit') : 'Choose a phrase';
  $('#zoomPhrase').hidden = $('#selRange').hidden = !selected;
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
    hint.textContent = hasPitchAnalysis() ? 'Choose what pitch to aim for, then preview the fix.' : 'Move a timing pin to preview a change.';
  } else if (!S.preview.length) {
    const next = S.sess && nextOpenFlag();
    hint.replaceChildren(hasPitchAnalysis() ? 'Drag a note to change its pitch, or drag across the timeline to select a phrase.'
      : hasPercussion() ? 'Drag a hit to move it in time, or press ↑ and ↓ to change its pitch.' : 'Use Timing to move sounds, or Note tools to transpose.');
    if (next) {
      const go = el('button', 'btn sm next-issue');
      go.type = 'button';
      go.append(el('span', null, `Review ${S.edits.length ? 'next' : 'first'} issue · ${kindLabel(next.kind)} at ${fmt(next.start)}`), el('kbd', null, keyFor(']')));
      go.onclick = () => { const card = pickFlag(next); card?.querySelector('.item-main').focus({ preventScroll: true }); };
      hint.append(go);
    }
  } else {
    hint.textContent = '';
  }
  $('#repairControls').disabled = !S.sess;
  $('#repairControls').hidden = !!center;
  $('#coverModeWrap').hidden = getMethod() !== 'original';
  $('#rendererWrap').hidden = !hasPitchAnalysis() || sessionRenderers().length < 2;
  for (const option of $$('#kRenderer option')) option.hidden = option.disabled = !sessionRenderers().includes(option.value);
  $('#btnPreview').disabled = !selected;
  $('#btnPreview .lbl').textContent = S.editingId ? 'Preview changes' : S.preview.length ? 'Preview again' : 'Preview fix';
  $('#btnMark').disabled = !selected;
  $('#btnProtect').hidden = !selected || S.preview.length > 0;
  $('#timingKnob').hidden = !(selected && timingsIn(S.sel.a, S.sel.b).some(movedPins));
  if (S.sess) methodHelp();
  updateExpressionControls();
  for (const item of $$('.item[data-region]')) {
    const id = item.dataset.region;
    const active = id === S.editingId || id === S.selItem || (!!S.editingId && 'f' + id === S.editingId && item.closest('#listFlags'));
    item.classList.toggle('sel', !!active);
    item.querySelector('.item-main').setAttribute('aria-pressed', !!active);
  }
  updateLyricSuggestionButtons();
  updateGuide();
}
function updateReview() {
  const count = S.preview.length, keep = kept(S.preview).length;
  const activeEngine = engineOf(S.preview[0]);
  $('#review').hidden = !count;
  $('#btnDiscard').disabled = !count;
  $('#btnAccept').disabled = !keep || S.pending;
  updateLive();
  renderBatch();
  renderChecks();
  $('#reviewRenderers').hidden = !count || !hasPitchAnalysis() || sessionRenderers().length < 2 || S.preview.every(edit => ['timing', 'paste', 'transpose'].includes(edit.method));
  for (const button of $$('[data-preview-renderer]')) {
    const active = button.dataset.previewRenderer === activeEngine;
    button.hidden = !sessionRenderers().includes(button.dataset.previewRenderer);
    button.setAttribute('aria-pressed', active);
    button.disabled = !count || active || button.hidden;
  }
  if (count) {
    const first = S.preview[0];
    $('#reviewTitle').textContent = count === 1 ? 'Preview ready' : `${count} fixes ready`;
    $('#reviewDetail').textContent = count === 1
      ? `${fixTitle(first)} · ${rangeLabel(first.start, first.end)}${first.centering ? ` · ${plural(first.centering.notes.length, 'eligible note')}` : !hasPitchAnalysis() || first.method === 'timing' || first.method === 'paste' ? '' : ' · ' + rendererLabel[activeEngine]}`
      : `${hasPitchAnalysis() ? rendererLabel[activeEngine] + ' · c' : 'C'}lick a phrase to loop it, or play the whole take to hear every fix in context.`;
    $('#btnAccept .lbl').textContent = S.pending ? 'Updating…' : count === 1 ? 'Accept fix'
      : keep === count ? `Accept all ${count}` : keep ? `Accept ${keep} kept` : 'Nothing kept';
    $('#btnDiscard').firstChild.textContent = count === 1 ? 'Discard' : 'Discard all';
  }
  $('#fixedLabel').textContent = count ? 'Preview' : 'Fixed';
  $('#playFixed').disabled = !S.bufs.render;
  $('#playFixed').title = count ? 'Listen to the preview (3)' : 'Listen to the fixed take (3)';
  const n = S.edits.length;
  $('#btnExport').disabled = !n;
  $('#pExport').classList.toggle('ready', n > 0 && !count);
  $('#btnSendBack').disabled = !n;
  $('#toChain').hidden = !n || !hasPitchAnalysis();
  $('#exportStatus').textContent = n
    ? `${plural(n, 'fix', 'fixes')} ready${count ? ' · finish reviewing the preview first' : ''}`
    : 'Accept a fix to enable export.';
  const eligible = eligibleFlags().length;
  $('#btnFixAll').disabled = !eligible;
  $('#btnFixAll').textContent = eligible ? `Preview fixes for ${plural(eligible, 'remaining issue')}` : visibleFlags().length ? 'All issues handled' : 'No issues to fix';
  $('#prevIssue').disabled = $('#nextIssue').disabled = !visibleFlags().length;
}
$('#prevIssue').onclick = () => browseFlag(-1);
$('#nextIssue').onclick = () => browseFlag(1);
function updateGuide() {
  const guide = $('#guide'), text = $('#guideText');
  $('#btnRemovePin').hidden = S.tool !== 'timing' || !S.timings.some(group => group.id === S.timingFocus?.id);
  const group = isNoteTool() && S.noteSelection.size > 1;
  $('#btnSelectNotes').hidden = !isNoteTool() || !hasSelection() || group;
  $('#btnNoteInspector').hidden = $('#btnShapeNotes').hidden = $('#btnTone').hidden = $('#btnSplitNote').hidden = !isNoteTool() || !S.noteSelection.size;
  $('#btnNoteInspector').hidden ||= !hasPitchAnalysis();
  $('#btnMergeNotes').hidden = !group;
  if (S.noteSelection.size && selectedNotes().length < S.noteSelection.size) $('#btnSplitNote').hidden = $('#btnMergeNotes').hidden = true;
  $('#btnCopyNotes').hidden = $('#btnDuplicateNotes').hidden = !isNoteTool() || !S.noteSelection.size;
  $('#btnPasteNotes').hidden = !isNoteTool() || !S.clipboard;
  if (!S.sess) return;
  const kbd = k => el('kbd', null, defaultShown.has(k) ? keyFor(defaultShown.get(k)) : k), b = t => el('b', null, t);
  guide.classList.toggle('is-review', S.preview.length > 0);
  if (group) {
    text.replaceChildren(`${chosenSummary()} selected. Drag one to move all.`);
  } else if (!hasPitchAnalysis() && !S.preview.length) {
    text.textContent = S.tool === 'notes' ? 'Drag a hit sideways to move it, or drag an edge to change its length.'
      : 'Use Timing to place pins on sounds, then drag a pin to move it.';
  } else if (S.preview.length > 1) {
    text.replaceChildren('Click a phrase to loop it (', kbd('['), ' ', kbd(']'), '). ', b('Keep'), ', ', b('Skip'), ' (', kbd('X'), ') or ', b('Adjust'), ' the exceptions, then accept the kept fixes.');
  } else if (focusedCentering()) {
    text.replaceChildren('Compare before and after. Adjust ', b('Pitch center'), ' or reopen ', b('Correct Pitch settings'), ' to change drift or tuning.');
  } else if (S.preview.length && S.tool === 'timing' && hasTiming(S.preview[0])) {
    text.replaceChildren('Drag a pin while it loops: the audio follows. Ease ', b('Timing'), ' if it lands too hard, turn on the click (', kbd('K'), ') to check the beat, then ', b('Accept'), '.');
  } else if (S.preview.length && S.tool === 'draw' && S.preview[0].method === 'curve') {
    text.replaceChildren('Shape the line while it loops: drag a point and the audio follows. Compare with ', kbd('C'), ', then ', b('Accept'), '.');
  } else if (S.preview.length) {
    text.replaceChildren('Compare with ', kbd('C'), '. Ease ', b('Strength'), ' (', kbd(','), ' ', kbd('.'), ') until it sounds like you: the audio updates in place. Then ', b('Accept'), ' or ', b('Discard'), '.');
  } else if (S.tool === 'draw') {
    text.replaceChildren('Drag across the roll to draw the pitch you want. Drag a point to refine it, double-click the line to add one, ', kbd('Alt'), '-click a point to delete it, ', kbd('Alt'), '-drag to smooth. Then ', b('Preview fix'), ' ', kbd('P'), '.');
  } else if (S.tool === 'timing') {
    text.replaceChildren('Click to pin the syllables that are in time, then drag a late or early one onto the beat. Pins either side hold. ', kbd('Alt'), '-click removes a pin, ', kbd('Shift'), ' ignores snapping. Then ', b('Preview fix'), ' ', kbd('P'), '.');
  } else if (S.tool === 'notes' && S.noteSelection.size) {
    text.replaceChildren('Drag for pitch or timing, or an edge for length.');
  } else if (S.tool === 'notes') {
    text.replaceChildren('Drag a note for pitch or timing, an edge for length. Drag empty space to select, ', kbd('Alt'), '-drag to paint over notes.');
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
    text.replaceChildren(n ? `${plural(n, 'issue')} to review. ` : 'No issues detected. ', 'Drag a note to hear it, or ', kbd('Shift'), '-click to select several.');
  }
}

// ------------------------------------------------------------------ preview and accepted edits
function buildCandidate() {
  if (!S.sel) return null;
  const method = getMethod();
  const manualPreview = method === 'manual' && S.preview.find(edit => edit.method === method
    && Math.abs(edit.start - S.sel.a) < 0.001 && Math.abs(edit.end - S.sel.b) < 0.001);
  const edit = {
    id: S.editingId || manualPreview?.id || (S.selItem ? 'f' + S.selItem : 'e' + crypto.randomUUID()),
    start: +S.sel.a.toFixed(3), end: +S.sel.b.toFixed(3),
    method, ...getKnobs(), targets: {},
  };
  const existing = S.preview.find(e => e.id === edit.id) ?? S.edits.find(e => e.id === edit.id);
  if (existing?.covers?.length) edit.covers = existing.covers;
  if (method === 'manual') {
    const scope = existing?.note_scope;
    const notes = S.sess.notes.filter(n => n.centre != null && n.end > edit.start && n.start < edit.end && (!scope || scope.includes(n.i)));
    if (!notes.some(n => S.manual[n.i] != null)) {
      toast('Drag a note up or down in this range first.', 4200);
      return null;
    }
    for (const n of notes) edit.targets[n.i] = S.manual[n.i] ?? n.centre;
    if (scope) edit.note_scope = scope;
  }
  const groups = timingsIn(edit.start, edit.end);
  if (method === 'timing' && !groups.some(movedPins)) {
    toast(`Move a syllable first: press ${keyFor('t')}, click to pin the syllables that are in time, then drag the late one.`, 4800);
    return null;
  }
  if (groups.length) {
    edit.start = +Math.max(0, Math.min(edit.start, groups[0].start)).toFixed(3);       // cover whole phrases
    edit.end = +Math.min(S.sess.duration, Math.max(edit.end, ...groups.map(g => g.end))).toFixed(3);
    edit.anchors = wireAnchors(groups);
  }
  if (method === 'curve') {
    const focus = S.curves.find(c => c.id === S.curveFocus);
    const curves = curvesIn(edit.start, edit.end).filter(c => !focus || sameCurveBounds(c.bounds, focus.bounds));
    if (!curves.length) {
      toast(`Draw a pitch line in this range first: press ${keyFor('g')}, then drag across the roll.`, 4200);
      return null;
    }
    edit.start = +Math.max(0, Math.min(edit.start, ...curves.map(c => curveStart(c) - curvePad(c)))).toFixed(3);
    edit.end = +Math.min(S.sess.duration, Math.max(edit.end, ...curves.map(c => curveEnd(c) + curvePad(c)))).toFixed(3);
    Object.assign(edit, wireCurveEdit(curves));
  }
  return edit;
}
function applyPreview(accepted, preview) {
  const byId = new Map([...accepted, ...preview].map(edit => [edit.id, edit]));
  return [...byId.values()];
}
function saveAccepted(edits, protectedRanges = S.protected) {
  return api(`/api/desktop/session/${S.sess.sid}/save`, { edits: edits.map(wire), protected: protectedRanges });
}
// Every render goes through here. Results are cached by their edits, so going back to a strength you already
// heard (say 80% after trying 100%) swaps instantly. A newer request makes older ones moot, here and on the server.
let renderSeq = 0;
const CACHE_SIZE = 4;
async function fetchRender(edits, review) {
  const key = renderKey(edits, review);
  const hit = S.cache.get(key);
  if (hit) { S.cache.delete(key); S.cache.set(key, hit); return hit; }
  if (!edits.length) return { key, edits, buffer: null, plan: null, regions: [], checks: [], measured: null, sung: null, timed: [] };
  const session = S.sess, seq = ++renderSeq;
  const rendered = await api(`/api/session/${session.sid}/render`, { edits, review, seq });
  if (rendered.superseded || session !== S.sess) return null;
  const result = { ...rendered, key, edits, buffer: await loadBuf(rendered.url) };
  if (session !== S.sess) return null;
  S.cache.set(key, result);
  while (S.cache.size > CACHE_SIZE) S.cache.delete(S.cache.keys().next().value);
  return seq === renderSeq ? result : null;
}
// Swap in a render without losing your place: if the fix is playing, it carries on from the same spot and loop.
function applyRender(result) {
  const was = S.play && { src: S.play.src, ta: S.play.ta, tb: S.play.tb, at: playheadT() };
  if (result.buffer) {
    S.bufs.render = result.buffer;
    S.plan = result.plan;
    S.planRegions = result.regions;
  } else {
    delete S.bufs.render;
    S.plan = null;
    S.planRegions = [];
    if (S.lastSource === 'render') S.lastSource = 'take';
  }
  S.heard = result.edits;
  S.heardKey = result.key;
  S.checks = result.checks || [];
  S.measured = result.measured || null;
  S.sung = result.sung || null;
  S.timed = result.timed || [];
  if (was?.src === 'render') S.bufs.render ? play('render', was.ta, was.tb, was.at) : stop();
}
async function renderEdits(accepted, preview, message = 'Rendering the fix…', persist = false, protectedRanges = S.protected) {
  const edits = applyPreview(accepted, kept(preview)).map(wire);
  stop();
  clearTimeout(liveTimer);
  ++renderSeq; // Invalidate in-flight live renders even when this result is cached.
  busy(true, message);
  try {
    const result = await fetchRender(edits, preview.length > 0);
    if (!result) return false;
    if (persist) await saveAccepted(accepted, protectedRanges);
    applyRender(result);
    S.edits = accepted;
    S.preview = preview;
    S.pending = false;
    if (!preview.length) endReview();
    return true;
  } catch (error) {
    toast('Could not render the fix. ' + error.message, 6000);
    return false;
  } finally {
    busy(false);
  }
}
function endReview() {
  Object.assign(S, { adjusting: false, batchFocus: null, spot: null, checks: [], measured: null, pending: false });
  S.dismissedChecks.clear();
}

async function closeInvalidPreview(message) {
  S.preview = [];
  endReview();
  showRate(null);
  const restoring = renderEdits(S.edits, [], 'Restoring accepted fixes…');
  refreshAll();
  if (await restoring) toast(message);
  else {
    // The old render contains the deleted target. Never leave it available as Fixed.
    delete S.bufs.render;
    S.lastSource = 'take';
    Object.assign(S, { plan: null, planRegions: [], heard: [], heardKey: null, sung: null, timed: [] });
  }
  refreshAll();
}

// ------------------------------------------------------------------ live strength while reviewing
let liveTimer;
function scheduleLive(delay) {
  clearTimeout(liveTimer);
  S.pending = renderKey(renderSet(), true) !== S.heardKey;
  if (S.pending) liveTimer = setTimeout(renderLive, delay);
  updateReview();
  draw();
}
async function renderLive() {
  if (!S.preview.length || S.busy) return;
  const session = S.sess;
  const edits = renderSet();
  try {
    const result = await fetchRender(edits, true);
    if (result && S.sess === session && !S.busy && S.preview.length && result.key === renderKey(renderSet(), true)) applyRender(result);
  } catch (error) {
    toast('Could not update the preview. ' + error.message, 6000);
  } finally {
    if (S.sess === session && !S.busy && S.preview.length) {
      S.pending = renderKey(renderSet(), true) !== S.heardKey;
      refreshLists(); updateReview(); highlightPlay(); draw();
    }
  }
}
const scopeEdits = () => S.batchFocus ? S.preview.filter(edit => edit.id === S.batchFocus) : kept(S.preview);
function focusedCentering() {
  return S.preview.find(edit => edit.method === 'center' && (S.preview.length === 1 || edit.id === S.batchFocus));
}
function commonStrength(edits) {
  if (!edits.length) return null;
  return edits.every(edit => Math.abs(edit.strength - edits[0].strength) < 1e-6) ? edits[0].strength : null;
}
function setLiveStrength(value, delay = 0) {
  value = clamp(Math.round(value * 20) / 20, 0, 1);
  const ids = new Set(scopeEdits().map(edit => edit.id));
  if (!ids.size) return;
  S.preview = S.preview.map(edit => ids.has(edit.id) ? { ...edit, strength: value } : edit);
  if (ratedEdit && S.preview.length === 1) ratedEdit = S.preview[0];
  if (!focusedCentering()) {
    $('#kStrength').value = value;
    showKnob('#kStrength');
  }
  scheduleLive(delay);
}
function updateEdit(id, change) {
  const before = editorSnapshot();
  S.preview = S.preview.map(edit => edit.id === id ? { ...edit, ...change } : edit);
  if (ratedEdit && S.preview.length === 1) ratedEdit = S.preview[0];
  const edited = S.preview.find(edit => edit.id === id);
  if (edited && edited.method !== 'center' && (S.preview.length === 1 || id === S.batchFocus)) setKnobs(edited);
  scheduleLive(0);
  rememberEdit(before, 'preview adjustment');
}
function updateLive() {
  if (!S.preview.length) return;
  const scope = scopeEdits(), value = commonStrength(scope), slider = $('#kLive');
  $('#liveStrengthLabel').textContent = focusedCentering() ? 'Pitch center' : 'Strength';
  if (document.activeElement !== slider || value != null) slider.value = value ?? scope[0]?.strength ?? 0.8;
  slider.disabled = !scope.length;
  setFill(slider);
  $('#kLiveOut').textContent = value == null ? 'Mixed' : pct(value);
  const focus = S.preview.find(edit => edit.id === S.batchFocus);
  $('#liveScope').textContent = S.preview.length === 1 ? '' : focus ? `${focus.label || methodLabel[focus.method]} at ${fmt(focus.start)}` : `All ${plural(scope.length, 'kept phrase')}`;
  for (const chip of $$('[data-strength]')) chip.setAttribute('aria-pressed', value != null && Math.abs(+chip.dataset.strength - value) < 1e-6);
  const timed = scope.filter(hasTiming), timing = timed.length && timed.every(edit => (edit.timing ?? 1) === (timed[0].timing ?? 1)) ? timed[0].timing ?? 1 : null;
  $('#liveTiming').hidden = !timed.length;
  if (timed.length) {
    const tslider = $('#kLiveTiming');
    if (document.activeElement !== tslider || timing != null) tslider.value = timing ?? 1;
    setFill(tslider);
    $('#kLiveTimingOut').textContent = timing == null ? 'Mixed' : pct(timing);
    $('#liveTimingScope').textContent = timed.length < scope.length ? `${plural(timed.length, 'phrase')} with pins` : '';
    const heardT = new Map(S.heard.map(edit => [edit.id, edit.timing ?? 1]));
    const was = timed.map(edit => heardT.get(edit.id)), same = was.every(v => v === was[0]) && was[0] != null;
    const changing = S.pending && timed.some(edit => heardT.get(edit.id) !== (edit.timing ?? 1));
    const status = $('#heardTiming');
    status.classList.toggle('pending', changing);
    status.replaceChildren(changing ? el('span', 'spin') : el('i', 'dot fixed'),
      (changing ? `Updating to ${timing == null ? 'new timing' : pct(timing)} · hearing ` : 'Hearing ') + (same ? pct(was[0]) : 'mixed timing'));
  }
  // a timing-only preview has no pitch to ease, so its Strength slider has nothing to do
  const pitchless = scope.length && scope.every(edit => ['timing', 'paste', 'transpose'].includes(edit.method));
  $('#live').hidden = !!pitchless;
  $('#review').classList.toggle('pitchless', !!pitchless);
  const heard = new Map(S.heard.map(edit => [edit.id, edit.strength]));
  const heardValue = commonStrength(scope.map(edit => ({ strength: heard.get(edit.id) ?? NaN })));
  const heardText = heardValue == null || Number.isNaN(heardValue) ? 'mixed strengths' : pct(heardValue);
  const status = $('#heardStatus');
  status.classList.toggle('pending', S.pending);
  status.replaceChildren(S.pending ? el('span', 'spin') : el('i', 'dot fixed'),
    S.pending ? `Updating to ${value == null ? 'new settings' : pct(value)} · hearing ${heardText}` : `Hearing ${heardText}`);
}
// Timing strength in the preview card: how far each moved syllable goes, for the phrases with pins.
function setLiveTiming(value, delay = 0) {
  value = clamp(Math.round(value * 20) / 20, 0, 1);
  const ids = new Set(scopeEdits().filter(hasTiming).map(edit => edit.id));
  if (!ids.size) return;
  S.preview = S.preview.map(edit => ids.has(edit.id) ? { ...edit, timing: value } : edit);
  if (ratedEdit && S.preview.length === 1) ratedEdit = S.preview[0];
  $('#kTiming').value = value;
  showKnob('#kTiming');
  scheduleLive(delay);
}
$('#kLiveTiming').oninput = () => { $('#kLiveTimingOut').textContent = pct(+$('#kLiveTiming').value); setFill($('#kLiveTiming')); setLiveTiming(+$('#kLiveTiming').value, 650); };
$('#kLiveTiming').onchange = () => setLiveTiming(+$('#kLiveTiming').value, 200);
$('#kLive').oninput = () => { $('#kLiveOut').textContent = pct(+$('#kLive').value); setLiveStrength(+$('#kLive').value, 650); };
$('#kLive').onchange = () => setLiveStrength(+$('#kLive').value, 200);
$$('[data-strength]').forEach(chip => chip.onclick = editorAction('preview strength change', () => setLiveStrength(+chip.dataset.strength)));
function nudgeStrength(step) {
  if (!S.preview.length) return;
  const before = editorSnapshot();
  setLiveStrength((+$('#kLive').value || 0) + step, 350);
  rememberEdit(before, 'preview strength change');
  toast(`Strength ${pct(+$('#kLive').value)}`, 1000);
}

// ------------------------------------------------------------------ batch: keep most fixes, adjust the exceptions
function renderBatch() {
  const batch = S.preview.length > 1;
  $('#batch').hidden = !batch;
  $('#review').classList.toggle('is-batch', batch);
  $('#pSel').classList.toggle('has-batch', batch);
  if (!batch) return;
  const keep = kept(S.preview).length, skipped = S.preview.length - keep;
  $('#batchSummary').replaceChildren(el('b', null, `${keep} of ${S.preview.length}`), ' kept', skipped ? ` · ${skipped} skipped` : '');
  $('#batchAll').hidden = !S.batchFocus;
  const counts = {};
  for (const c of visibleChecks()) counts[c.edit_id] = (counts[c.edit_id] || 0) + 1;
  const flags = new Map(allFlags().map(f => ['f' + f.id, f]));
  $('#batchList').replaceChildren(...S.preview.map(edit => {
    const focus = edit.id === S.batchFocus;
    const row = el('div', 'batch-row' + (edit.skip ? ' skipped' : '') + (focus ? ' focus' : ''));
    row.setAttribute('role', 'listitem');
    row.dataset.edit = edit.id;
    const main = el('button', 'batch-main');
    main.type = 'button';
    main.title = 'Loop this phrase with a little context';
    main.setAttribute('aria-pressed', focus);
    main.onclick = () => { if (!S.play) $('#loop').checked = true; focusBatch(edit.id, { listen: !S.play }); };
    main.append(el('i', 'sev ' + (flags.get(edit.id)?.severity || 'check')), el('span', 'batch-name', edit.label || methodLabel[edit.method]), el('span', 't', fmt(edit.start)));
    if (counts[edit.id]) main.append(el('span', 'badge check', plural(counts[edit.id], 'check')));
    const strength = el('span', 'batch-strength', pct(edit.strength) + (edit.spots?.length ? '*' : ''));
    strength.title = 'Strength for this phrase' + (edit.spots?.length ? ` (${plural(edit.spots.length, 'spot')} eased separately)` : '');
    const keepSkip = el('div', 'seg keep-skip');
    keepSkip.setAttribute('role', 'group');
    keepSkip.setAttribute('aria-label', 'Keep or skip this fix');
    for (const [label, skip] of [['Keep', false], ['Skip', true]]) {
      const button = el('button', 'seg-btn', label);
      button.type = 'button';
      button.setAttribute('aria-pressed', !!edit.skip === skip);
      button.onclick = () => setSkip(edit.id, skip);
      keepSkip.append(button);
    }
    const adjust = el('button', 'text-btn', 'Adjust');
    adjust.type = 'button';
    adjust.title = 'Change this phrase only: strength here, everything else under Adjust settings';
    adjust.onclick = () => { focusBatch(edit.id); S.adjusting = true; updateSel(); };
    row.append(main, strength, keepSkip, adjust);
    return row;
  }));
}
function focusBatch(id, { listen = false } = {}) {
  const edit = S.preview.find(e => e.id === id);
  if (!edit) return;
  S.batchFocus = id;
  S.spot = null;
  if (edit.method !== 'center') setKnobs(edit);
  S.sel = { a: edit.start, b: edit.end };
  S.selItem = id.startsWith('f') ? id.slice(1) : null;
  S.editingId = S.selectionAnchor = null;
  if (edit.method !== 'center') setMethod(edit.method);
  revealRange(edit.start, edit.end);
  if (listen || S.play) playPreview(S.play?.src || 'render');
  refreshAll();
  $(`#batchList [data-edit="${id}"]`)?.scrollIntoView({ block: 'nearest' });
}
function unfocusBatch() {
  S.batchFocus = S.spot = null;
  S.sel = S.selItem = null;
  S.adjusting = false;
  if (S.play) playPreview(S.play.src);
  refreshAll();
}
$('#batchAll').onclick = unfocusBatch;
function setSkip(id, skip) {
  const before = editorSnapshot();
  S.preview = S.preview.map(edit => edit.id === id ? { ...edit, skip } : edit);
  scheduleLive(150);
  refreshLists();
  rememberEdit(before, skip ? 'skip fix' : 'keep fix');
}
function browseBatch(direction) {
  const index = S.preview.findIndex(edit => edit.id === S.batchFocus);
  const next = S.preview[index === -1 ? (direction > 0 ? 0 : S.preview.length - 1) : clamp(index + direction, 0, S.preview.length - 1)];
  focusBatch(next.id);
  $(`#batchList [data-edit="${next.id}"] .batch-main`)?.focus({ preventScroll: true });
}

// ------------------------------------------------------------------ checks after a render (advisory)
function renderChecks() {
  const checks = visibleChecks();
  $('#reviewChecks').hidden = !checks.length;
  $('#reviewChecks').classList.toggle('stale', S.pending);
  if (!checks.length) return;
  $('#checksTitle').textContent = `Worth a listen · ${checks.length}`;
  const batch = S.preview.length > 1;
  $('#checkList').replaceChildren(...checks.map(c => {
    const row = el('div', 'check-row');
    row.setAttribute('role', 'listitem');
    const on = S.spot && Math.abs(S.spot[0] - Math.max(0, c.start - SPOT_CONTEXT)) < 1e-6;
    row.classList.toggle('active', !!on);
    const main = el('button', 'check-main');
    main.type = 'button';
    main.title = 'Loop this spot with a little context';
    main.append(el('i', 'sev ' + c.severity), el('b', null, CHECK_LABEL[c.kind] || c.kind), el('span', 't', fmt(c.start)), el('span', 'reason', c.reason));
    main.onclick = () => loopSpot(c);
    const acts = el('div', 'check-acts');
    const action = (label, title, run) => {
      const button = el('button', 'chip', label);
      button.type = 'button'; button.title = title; button.onclick = run;
      acts.append(button);
    };
    const edit = S.preview.find(e => e.id === c.edit_id);
    if (edit && !['notes', 'paste', 'transpose'].includes(edit.method) && c.kind === 'abrupt') action('Smooth this join', 'Glide more slowly between notes and keep your own scoop into the note', () => smoothJoin(c, edit));
    const here = edit && edit.method !== 'center' && spotStrength(edit, c);
    if (edit && !['notes', 'paste', 'transpose'].includes(edit.method) && here > 0) action('Lower strength here', `Ease just this spot from ${pct(here)} to ${pct(Math.max(0, here - 0.2))}; the rest of the phrase stays at ${pct(edit.strength)}`, () => lowerHere(c, edit));
    if (edit && batch) action('Keep original here', 'Skip the fix for this phrase so it plays as you sang it', () => { loopSpot(c); setSkip(edit.id, true); });
    const dismiss = el('button', 'icon-btn');
    dismiss.type = 'button'; dismiss.title = dismiss.ariaLabel = 'It sounds right: hide this';
    dismiss.append(icon('x', ''));
    dismiss.onclick = editorAction('dismiss advisory check', () => {
      S.dismissedChecks.add(checkKey(c));
      refreshAll();
      saveFeedback({ kind: 'check_dismissed', start: c.start, end: c.end, check: c, edit: edit ? wire(edit) : null });   // tunes the thresholds
    });
    acts.append(dismiss);
    row.append(main, acts);
    return row;
  }));
}
function loopSpot(c) {
  S.spot = [Math.max(0, c.start - SPOT_CONTEXT), Math.min(S.sess.duration, c.end + SPOT_CONTEXT)];
  S.sel = { a: S.spot[0], b: S.spot[1] };
  S.selItem = S.editingId = null;
  $('#loop').checked = true;
  revealRange(...S.spot);
  playPreview(S.play?.src || 'render');
  refreshAll();
}
function smoothJoin(c, edit) {
  const glide = Math.min(250, Math.max(120, edit.transition_ms * 2));
  if (!S.spot) loopSpot(c);
  updateEdit(edit.id, { transition_ms: glide, fix_landing: false });
  toast(`Smoothing the join: ${glide} ms glide, natural scoop kept.`, 2600);
}
// A spot keeps its own strength inside the fix (the server eases it in and out), so easing one sharp join
// leaves the rest of the phrase as it was.
const spotRange = (edit, c) => [Math.max(edit.start, c.start - 0.08), Math.min(edit.end, c.end + 0.08)];
function spotStrength(edit, c) {
  const [a, b] = spotRange(edit, c);
  return (edit.spots || []).find(s => s.start < b && s.end > a)?.strength ?? edit.strength;
}
function lowerHere(c, edit) {
  const [a, b] = spotRange(edit, c);
  const strength = Math.max(0, Math.round((spotStrength(edit, c) - 0.2) * 20) / 20);
  const others = (edit.spots || []).filter(s => s.end <= a || s.start >= b);
  if (!S.spot) loopSpot(c);
  updateEdit(edit.id, { spots: [...others, { start: +a.toFixed(3), end: +b.toFixed(3), strength }].sort((x, y) => x.start - y.start) });
  toast(`Strength ${pct(strength)} at this spot only.`, 2000);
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
  if (S.spot) return S.spot;
  const focus = S.preview.find(edit => edit.id === S.batchFocus);
  if (focus) return [Math.max(0, focus.start - PHRASE_CONTEXT), Math.min(S.sess.duration, focus.end + PHRASE_CONTEXT)];
  const first = S.preview[0];
  return S.preview.length === 1 ? [first.start, first.end] : [0, S.sess.duration];
}
function playPreview(src, span) {
  if (!S.preview.length) return;
  const [start, end] = span ?? previewSpan();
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
$('#btnAdjust').onclick = () => {
  const center = focusedCentering();
  if (center) return openCenterPitch(center, true);
  if (S.preview.length === 1 && S.preview[0].method === 'paste') return editSelect(S.preview[0]);
  if (focusedShaping()) return editSelect(focusedShaping());
  S.adjusting = !S.adjusting;
  updateSel();
  $('#pSel').scrollTop = 0;
};
async function auditionRenderer(engine) {
  if (!S.preview.length || engine === engineOf(S.preview[0]) || !sessionRenderers().includes(engine)) return;
  const preview = S.preview.map(({ rating, ...edit }) => ({ ...edit, engine }));
  const resume = S.play && { src: S.play.src, ta: S.play.ta, tb: S.play.tb, at: playheadT() };
  if (!await renderEdits(S.edits, preview, `Rendering with ${rendererLabel[engine]}…`)) return;
  $('#kRenderer').value = engine;
  showRate(preview.length === 1 ? preview[0] : null);
  refreshAll();
  if (resume) play('render', resume.ta, resume.tb, resume.at); else playPreview('render');
}
$$('[data-preview-renderer]').forEach(button => button.onclick = editorAction('renderer change', () => auditionRenderer(button.dataset.previewRenderer)));
async function showPreview(edit, preview, audition) {
  if (!await renderEdits(S.edits, preview)) return;
  S.adjusting = false;
  S.batchFocus = preview.length > 1 ? edit.id : null;
  $('#pSel').scrollTop = 0;
  showRate(S.batchFocus ? null : edit);
  if (audition) {
    S.spot = null;
    S.sel = { a: edit.start, b: edit.end };
    if (['center', 'notes', 'paste', 'transpose'].includes(edit.method)) S.selItem = S.editingId = S.selectionAnchor = null;
    else setKnobs(edit);
  }
  refreshAll();
  if (!audition) { playPreview('render'); return; }
  // A timing warp can move the syllable within its phrase. Include that phrase in the audition.
  const timed = S.timed.filter(([a, b]) => a < audition.b && b > audition.a);
  const span = [Math.min(audition.a, ...timed.map(([a]) => a)), Math.max(audition.b, ...timed.map(([, b]) => b))];
  playPreview('render', span);
}
function previewMovedNotes(notes, scoped = notes.length > 1) {
  ensureAudio();
  manualCandidate(notes);
  const existing = applyPreview(S.edits, S.preview).filter(edit => edit.method === 'manual');
  const updates = new Map(), fresh = [];
  for (const note of notes) {
    const matches = existing.filter(edit => edit.start <= note.start + 0.001 && edit.end >= note.end - 0.001
      && edit.targets[note.i] != null && (!edit.note_scope || edit.note_scope.includes(note.i)));
    const previous = matches.findLast(edit => edit.note_scope != null) ?? matches.at(-1);
    if (!previous) { fresh.push(note); continue; }
    const edit = updates.get(previous.id) ?? { ...previous, skip: false, targets: { ...previous.targets } };
    edit.targets[note.i] = S.manual[note.i];
    updates.set(edit.id, edit);
  }
  const changed = [...updates.values()];
  if (fresh.length) {
    const edit = !scoped ? buildCandidate() : {
      ...getKnobs(), id: 'e' + crypto.randomUUID(), method: 'manual', start: S.sel.a, end: S.sel.b,
      note_scope: fresh.map(n => n.i), targets: Object.fromEntries(fresh.map(n => [n.i, S.manual[n.i]])),
    };
    if (edit) changed.push(edit);
  }
  if (changed.length) return showPreview(changed.at(-1), applyPreview(S.preview, changed), S.sel);
}

const noteDialog = $('#noteDialog');
const noteNumber = c => Math.round(c * 100) / 100;
const noteHz = c => 440 * 2 ** ((c - 6900) / 1200);
const noteOffset = c => noteNumber(c - Math.round(c / 100) * 100);
const noteLabel = c => `${noteName(c)}${noteOffset(c) ? ` ${noteOffset(c) > 0 ? '+' : ''}${noteOffset(c)}c` : ''}`;
let inspectedNotes = [];

function parseNoteValue(text, relative) {
  const value = text.trim().replaceAll('♯', '#').replaceAll('♭', 'b').replaceAll('−', '-');
  if (relative) {
    const match = value.match(/^([+-]?(?:\d+(?:\.\d*)?|\.\d+))\s*(?:c|¢)?$/i);
    return match ? +match[1] : NaN;
  }
  const hz = value.match(/^(\d+(?:\.\d+)?)\s*hz$/i);
  if (hz) return 6900 + 1200 * Math.log2(+hz[1] / 440);
  const note = value.match(/^([A-Ga-g])([#b]?)(-?\d{1,2})(?:\s*([+-]\s*\d+(?:\.\d+)?)\s*(?:c|¢)?)?$/);
  if (!note) return NaN;
  const [, letter, accidental, octave, cents] = note;
  const midi = (+octave + 1) * 12 + NAMES.indexOf(letter.toUpperCase()) + (accidental === '#' ? 1 : accidental === 'b' ? -1 : 0);
  return 100 * midi + (cents ? +cents.replace(/\s+/g, '') : 0);
}
function noteInspectorTargets() {
  const relative = $('#noteInspectorMode').value === 'shift';
  const value = parseNoteValue($('#noteInspectorValue').value, relative);
  return inspectedNotes.map(note => noteNumber(relative ? displayedNotePitch(note) + value : value));
}
function updateNoteInspector() {
  const targets = noteInspectorTargets();
  $('#noteInspectorValue').setCustomValidity('');
  $('#noteInspectorResult').textContent = targets.length === 1 && Number.isFinite(targets[0])
    ? `${noteLabel(targets[0])} · ${noteHz(targets[0]).toFixed(2)} Hz` : '';
}
function setInspectorMode() {
  const relative = $('#noteInspectorMode').value === 'shift', note = inspectedNotes[0];
  $('#noteValueLabel').textContent = relative ? 'Pitch shift' : 'Target pitch';
  $('#noteInspectorHelp').textContent = relative ? 'Enter a shift in cents, such as +25 or -100.' : 'Enter a note with optional cents, such as A3 +25c, or a frequency like 220 Hz.';
  $('#noteInspectorValue').value = relative ? '0' : noteLabel(displayedNotePitch(note));
  $('#noteInspectorValue').select();
  updateNoteInspector();
}
$('#btnNoteInspector').onclick = () => {
  inspectedNotes = everyNote().filter(note => S.noteSelection.has(note.i) && editableNote(note));
  if (!inspectedNotes.length) return;
  const group = inspectedNotes.length > 1, note = inspectedNotes[0];
  $('#noteInspectorInfo').textContent = group ? `${plural(inspectedNotes.length, 'note')} selected. Each note moves by the same number of cents.`
    : `Sung ${noteLabel(note.centre)} · ${noteHz(note.centre).toFixed(2)} Hz`;
  $('#noteInspectorMode option[value=pitch]').disabled = group;
  $('#noteInspectorMode').value = group ? 'shift' : 'pitch';
  noteDialog.showModal();
  setInspectorMode();
};
$('#noteInspectorMode').onchange = setInspectorMode;
$('#noteInspectorValue').oninput = updateNoteInspector;
async function applyInspectorPitch(targets) {
  noteDialog.close();
  const target = new Map(inspectedNotes.map((note, i) => [note, targets[i]]));
  const changed = inspectedNotes.filter(note => noteNumber(displayedNotePitch(note)) !== target.get(note));
  if (changed.some(note => note.sid)) return moveTogether(changed, note => ({ pitch: target.get(note) - displayedNotePitch(note) }));
  if (!changed.length) return;
  for (const note of changed) S.manual[note.i] = target.get(note) - noteShapePitch(note);
  return previewMovedNotes(changed, true);
}
$('#noteInspectorForm').onsubmit = editorAction('numeric pitch change', e => {
  e.preventDefault();
  const targets = noteInspectorTargets();
  const input = $('#noteInspectorValue');
  if (targets.some(c => !Number.isFinite(c) || c < 0 || c > 12700)) {
    input.setCustomValidity('Enter a valid pitch between C−1 and G9, or a shift within that range.');
    input.reportValidity();
    return;
  }
  return applyInspectorPitch(targets);
});
$('#btnCenterNotes').onclick = editorAction('center selected notes', () => {
  const mode = noteSnap.value === 'free' ? 'chromatic' : noteSnap.value;
  return applyInspectorPitch(inspectedNotes.map(note => noteNumber(nearestPitchGrid(displayedNotePitch(note), mode, noteMiddle(note)))));
});

$('#btnPreview').onclick = editorAction('preview', async () => {
  const edit = buildCandidate();
  if (!edit) return;
  // Adjusting one phrase of a batch re-renders that phrase and keeps the rest of the batch as it was.
  const inBatch = S.preview.length > 1 && S.preview.find(e => e.id === edit.id);
  const preview = inBatch ? S.preview.map(e => e.id === edit.id ? { ...edit, label: e.label, covers: e.covers } : e) : [edit];
  await showPreview(edit, preview);
});

const centerDialog = $('#centerDialog');
let centerSelection;
let centerChosen = [];
const latestCentering = () => S.preview.find(e => e.method === 'center') ?? S.edits.find(e => e.method === 'center');
function centerRange() {
  const scope = $('#centerScope').value;
  if (scope === 'notes' && centerChosen.length) {
    return {
      a: Math.max(0, Math.min(...centerChosen.map(note => note.start))),
      b: Math.min(S.sess.duration, Math.max(...centerChosen.map(note => note.end))),
    };
  }
  if (scope === 'selection' && centerSelection) return centerSelection;
  return { a: 0, b: S.sess.duration };
}

function centeringNotes(range) {
  const scoped = $('#centerScope').value === 'notes'
    ? centerChosen : S.sess.notes.filter(note => note.centre != null && note.start < range.b && note.end > range.a);
  const fixed = applyPreview(S.edits, kept(S.preview)).filter(e => !['center', 'timing', 'notes', 'paste'].includes(e.method));
  const fixedNotes = new Set(fixed.flatMap(e => e.note_scope ?? []));
  const fixedRanges = fixed.filter(e => e.note_scope == null);
  const draftCurves = S.curves.map(curve => ({ start: curveStart(curve), end: curveEnd(curve) }));
  const reserved = [...S.protected, ...fixedRanges, ...draftCurves];
  if ($('#centerEdited').checked) {
    const notes = scoped.filter(note => !note.flags.includes('uncertain') && !isProtected(note));
    return { notes, skipped: scoped.length - notes.length };
  }
  const notes = scoped.filter(note => !note.flags.includes('uncertain') && S.manual[note.i] == null && !fixedNotes.has(note.i)
    && !reserved.some(r => note.start < r.end && note.end > r.start));
  return { notes, skipped: scoped.length - notes.length };
}
function updateCenteringForm() {
  const { notes, skipped } = centeringNotes(centerRange());
  const away = $('#centerScope').value === 'notes' ? chosenElsewhere().length : 0;
  $('#centerCount').textContent = `${plural(notes.length, 'eligible note')}${away ? ` + ${away} on other tracks` : ''}${skipped ? ` · ${skipped} skipped` : ''}`;
  $('#btnCenterPreview').disabled = !notes.length && !away;
  for (const input of [$('#centerAmount'), $('#centerDrift')]) {
    input.nextElementSibling.value = pct(+input.value);
    setFill(input);
  }
}
function openCenterPitch(edit = latestCentering(), useSavedNotes = false) {
  const duration = S.sess.duration;
  const scoped = edit && (edit.start > 0 || edit.end < duration - 0.001);
  const selection = hasSelection() && (S.sel.a > 0 || S.sel.b < duration - 0.001);
  centerSelection = selection ? { ...S.sel } : scoped ? { a: edit.start, b: edit.end } : null;
  const savedNotes = edit?.centering?.selection;
  const chosen = S.noteSelection.size && !useSavedNotes ? S.noteSelection : new Set(savedNotes ?? []);
  centerChosen = S.sess.notes.filter(note => note.centre != null && chosen.has(note.i));
  $('#centerSelectionOption').disabled = !centerSelection;
  $('#centerSelectionOption').textContent = centerSelection ? `Selected range (${rangeLabel(centerSelection.a, centerSelection.b)})` : 'Selected range';
  const elsewhere = useSavedNotes ? 0 : chosenElsewhere().length, picked = centerChosen.length + elsewhere;
  $('#centerNotesOption').disabled = !picked;
  $('#centerNotesOption').textContent = picked ? `Selected notes (${picked})` : 'Selected notes';
  $('#centerScope').value = elsewhere ? 'notes' : savedNotes?.length || (!edit && centerChosen.length > 1) ? 'notes' : scoped ? 'selection' : 'take';
  $('#centerKeyOption').textContent = `Song key (${S.sess.key.name})`;
  const offset = Math.round(S.sess.key.offset || 0);
  $('#centerTakeTuning').textContent = `Detected take tuning (${offset > 0 ? '+' : ''}${offset}¢)`;
  $('#centerGrid option[value=chord]').disabled = !S.sess.song.chords.length;
  $('#centerGrid').value = edit?.centering?.grid ?? 'chromatic';
  $('#centerTuning').value = edit?.centering?.tuning ?? 'a440';
  $('#centerAmount').value = edit?.strength ?? S.sess.defaults.strength;
  $('#centerDrift').value = 1 - (edit?.drift ?? 1);
  $('#centerEdited').checked = !!edit?.centering?.include_edited;
  $('#centerPrioritize').checked = !!edit?.centering?.prioritize;
  updateCenteringForm();
  centerDialog.showModal();
}
$('#btnCenterPitch').onclick = () => openCenterPitch();
$('#centerForm').oninput = updateCenteringForm;
$('#centerForm').onsubmit = editorAction('pitch centering preview', async e => {
  e.preventDefault();
  const range = centerRange(), { notes } = centeringNotes(range), away = $('#centerScope').value === 'notes' ? chosenElsewhere() : [];
  if (!notes.length && !away.length) return;
  const previous = latestCentering(), knobs = getKnobs();
  const edit = {
    ...knobs, id: previous?.id ?? 'pitch-center', method: 'center', start: range.a, end: range.b,
    strength: +$('#centerAmount').value, drift: 1 - +$('#centerDrift').value,
    humanize: 1, entry: 1, exit: 1, vibrato: 1, fix_landing: false,
    transition_ms: previous?.transition_ms ?? knobs.transition_ms,
    engine: previous?.engine ?? knobs.engine,
    centering: {
      notes: notes.map(note => note.i), selection: $('#centerScope').value === 'notes' ? centerChosen.map(note => note.i) : null,
      grid: $('#centerGrid').value, tuning: $('#centerTuning').value,
      include_edited: $('#centerEdited').checked, prioritize: $('#centerPrioritize').checked,
    },
  };
  centerDialog.close();
  ensureAudio();
  await acrossTracks(away, { center: { ...edit, start: 0, end: S.sess.duration } }, notes.length ? () => showPreview(edit, applyPreview(S.preview, [edit]), range) : null);
});

$('#btnAccept').onclick = editorAction('accept fix', async () => {
  if (!S.preview.length || S.pending || joining) return;
  const keep = kept(S.preview).map(({ skip, ...edit }) => edit), skipped = S.preview.length - keep.length;
  if (!keep.length) return toast('Every fix in this batch is skipped. Keep one, or Discard all.');
  const count = keep.length;
  const accepted = applyPreview(S.edits, keep);
  {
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
  const drawn = keep.filter(edit => edit.method === 'curve');      // accepted lines live in their fix now
  S.curves = S.curves.filter(c => !drawn.some(edit => curveInEdit(c, edit)));
  S.curveFocus = null;
  const timed = keep.filter(edit => edit.anchors?.length);       // accepted pins live in their fix now too
  S.timings = S.timings.filter(g => !timed.some(edit => g.start < edit.end && g.end > edit.start));
  S.timingFocus = null;
  endReview();
  S.exported = false;
  if (S.sel) S.playhead = S.sel.a;              // close the selection so the next issue is one click away
  S.sel = S.selItem = S.editingId = S.selectionAnchor = null;
  $('#expResult').replaceChildren();
  refreshAll();
  const left = eligibleFlags().length;
  toast((count === 1 ? 'Fix accepted.' : `${count} fixes accepted.`) + (skipped ? ` ${skipped} skipped.` : '') + (left ? ` ${plural(left, 'issue')} left — press ] for the next.` : ' Ready to export.'), 3600, 'success');
});

$('#btnDiscard').onclick = editorAction('discard preview', async () => {
  const discarded = S.preview;
  if (joining || !discarded.length || !await renderEdits(S.edits, [], 'Restoring accepted fixes…')) return;
  clearManualTargets(discarded);
  // Suggested pins are staged with the preview. Discard returns them to Review.
  const suggested = discarded.filter(edit => edit.id.startsWith('lyric-') && !S.edits.some(e => e.id === edit.id));
  S.timings = S.timings.filter(group => !suggested.some(edit => edit.id === group.id));
  if (suggested.some(edit => edit.id === S.timingFocus?.id)) S.timingFocus = null;
  if (suggested.some(edit => edit.id === S.editingId)) S.editingId = null;
  showRate(null);
  refreshAll();
  toast(discarded.some(edit => edit.method === 'curve') && S.curves.length ? 'Preview discarded. Your drawn line is still there: Backspace deletes it.'
    : discarded.some(hasTiming) && S.timings.length ? 'Preview discarded. Your timing pins are still there: Alt-click removes one.' : 'Preview discarded.');
});

$('#btnFixAll').onclick = editorAction('batch preview', async () => {
  const settings = getKnobs();
  // Issues that overlap become one phrase: separate fixes stacked on the same note would sound identical,
  // so keeping or skipping one of them would change nothing you can hear.
  const batch = [];
  for (const f of [...eligibleFlags()].sort((a, b) => a.start - b.start)) {
    const start = Math.max(0, f.start - 0.05), end = Math.min(S.sess.duration, f.end + 0.05);
    const method = f.src === 'cover' ? 'original' : 'auto', last = batch.at(-1);
    if (last && last.method === method && start < last.end - 0.02) {
      last.end = Math.max(last.end, end);
      last.covers.push('f' + f.id);
      if (!last.label.includes(kindLabel(f.kind))) last.label += ' · ' + kindLabel(f.kind);
      continue;
    }
    batch.push({ id: 'f' + f.id, start, end, method, ...settings, targets: {}, label: kindLabel(f.kind), covers: [] });
  }
  if (!batch.length || !await renderEdits(S.edits, batch, `Rendering fixes for ${plural(batch.length, 'issue')}…`)) return;
  S.batchFocus = S.spot = null;
  S.sel = S.selItem = S.editingId = null;
  showRate(null);
  refreshAll();
  const protectedCount = visibleFlags().filter(f => isProtected(f) && !fixedIds().has('f' + f.id)).length;
  if (protectedCount) toast(`${plural(protectedCount, 'protected phrase')} left as sung.`, 2600);
  $('#review').scrollIntoView({ block: 'nearest', behavior: 'smooth' });
});

// ------------------------------------------------------------------ feedback
let ratedEdit = null;
function setRating(rating) {
  S.rating = rating;
  $$('[data-rate]').forEach(button => button.setAttribute('aria-pressed', +button.dataset.rate === rating));
}
function showRate(edit) {
  ratedEdit = edit || null;
  $('#rateBox').hidden = !ratedEdit;
  $('#rateBox').open = false;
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
  const before = editorSnapshot();
  edit.rating = rating;
  rememberEdit(before, 'fix rating');
  if (ratedEdit === edit) showRate(null);
  refreshAll();
  toast('Thanks — feedback saved.', 2600, 'success');
};
$('#btnMark').onclick = async () => {
  if (!S.sel) return;
  const mark = { start: +S.sel.a.toFixed(3), end: +S.sel.b.toFixed(3), tag: $('#markTag').value, comment: $('#markComment').value };
  if (!await saveFeedback({ kind: 'problem_mark', ...mark })) return;
  const before = editorSnapshot();
  S.marks.push(mark);
  rememberEdit(before, 'add mark');
  $('#markComment').value = '';
  refreshAll();
  toast('Problem marked. Find it under My marks.', 2600, 'success');
};
$('#btnProtect').onclick = editorAction('protect phrase', async () => {
  if (!hasSelection()) return;
  S.protected.push({ start: +S.sel.a.toFixed(3), end: +S.sel.b.toFixed(3) });
  await persistProtected();
  refreshAll();
  toast('Phrase protected. Preview All and batch passes will leave it as you sang it.', 3200, 'success');
});

async function persistProtected() {
  try { await saveAccepted(S.edits); } catch (error) { toast('Could not save the protected phrases. ' + error.message, 6000); }
}
async function flagWrong(flag) {
  if (!await saveFeedback({ kind: 'flag_wrong', start: flag.start, end: flag.end, flag })) return;
  const before = editorSnapshot();
  S.hiddenFlags.add(flag.id);
  rememberEdit(before, 'dismiss issue');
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
const lyricStatus = {
  unmatched: 'Unmatched',
  ambiguous: 'Ambiguous repeat',
  low_confidence: 'Check match',
};

function lyricTiming(timing, source) {
  const cell = el('td');
  if (timing.start == null) {
    cell.textContent = lyricStatus[timing.status];
    return cell;
  }
  const range = rangeLabel(timing.start, timing.end);
  if (source === 'take') {
    const listen = el('button', 'text-btn', range);
    listen.type = 'button';
    listen.setAttribute('aria-label', `Listen to ${timing.heard} at ${range}`);
    listen.onclick = () => {
      revealRange(timing.start, timing.end);
      play('take', Math.max(0, timing.start - 0.12), Math.min(S.sess.duration, timing.end + 0.12));
    };
    cell.append(listen);
  } else {
    cell.append(range);
  }
  if (timing.status === 'low_confidence') cell.append(el('small', 'hint', lyricStatus[timing.status]));
  cell.title = timing.forced ? `Aligned “${timing.heard}”` : `Heard “${timing.heard}”`;
  return cell;
}

function lyricSuggestionState(suggestion) {
  const { id, start, end } = suggestion;
  if (S.edits.some(edit => edit.id === id)) return 'Accepted';
  if (S.preview.some(edit => edit.id === id)) return 'Previewing';
  // The timing renderer crossfades 60 ms beyond the held ends.
  if (isProtected({ start: start - 0.06, end: end + 0.06 })) return 'Protected';
  if (timingsIn(start, end).length || S.edits.some(edit => edit.anchors?.length && edit.start < end && edit.end > start)) {
    return 'Overlaps timing pins';
  }
  return S.preview.length ? 'Finish current preview' : '';
}

function updateLyricSuggestionButtons() {
  for (const [index, button] of $$('#lyricSuggestions button').entries()) {
    const suggestion = S.lyricSuggestions[index];
    const state = lyricSuggestionState(suggestion);
    button.textContent = state || 'Preview';
    button.setAttribute('aria-label', state
      ? `Timing for ${suggestion.word} at ${fmt(suggestion.source)} · ${state}`
      : `Preview timing for ${suggestion.word} at ${fmt(suggestion.source)}`);
    button.disabled = !!state;
  }
}

async function previewLyricSuggestion(suggestion) {
  if (S.busy || lyricSuggestionState(suggestion)) return;
  const { id, start, end, source, target } = suggestion;
  const group = { id, start, end, anchors: [{ src: source, dst: target }] };
  const edit = { ...getKnobs(), id, start, end, method: 'timing', targets: {}, timing: 1, anchors: wireAnchors([group]) };
  if (!await renderEdits(S.edits, [edit], 'Rendering word timing…')) return;
  S.timings = [...S.timings, group].sort((a, b) => a.start - b.start);
  S.timingFocus = { id, index: 0 };
  $('#kTiming').value = 1;
  showKnob('#kTiming');
  setTool('timing');
  selectRange(start, end, null, 'timing', 0);
  S.editingId = id;
  S.adjusting = false;
  $('#pSel').scrollTop = 0;
  showRate(edit);
  refreshAll();
  playPreview('render');
  $('#abAfter').focus({ preventScroll: true });
}

function renderLyricSuggestions(hasResults = false) {
  const section = $('#lyricSuggestions');
  section.hidden = !hasResults;
  section.replaceChildren();
  if (!hasResults) return;

  section.append(el('h3', null, 'Timing suggestions'));
  if (!S.lyricSuggestions.length) {
    section.append(el('p', 'hint', S.sess.cover
      ? 'No clear word timing differences to preview.'
      : 'Add a reference vocal to compare word timing.'));
    return;
  }
  for (const suggestion of S.lyricSuggestions) {
    const { word, source, target, delta_ms } = suggestion;
    const row = el('div', 'lyric-suggestion');
    const info = el('div');
    info.append(el('b', null, `“${word}” · ${Math.abs(delta_ms)} ms ${delta_ms < 0 ? 'late' : 'early'}`),
      el('small', 'hint', `${fmt(source)} → ${fmt(target)}`));
    const button = el('button', 'btn sm', 'Preview');
    button.type = 'button';
    button.onclick = editorAction('preview word timing', () => previewLyricSuggestion(suggestion));
    row.append(info, button);
    section.append(row);
  }
  updateLyricSuggestionButtons();
}

function showLyrics(result) {
  S.lyricSuggestions = (result.suggestions || []).map(suggestion => ({
    ...suggestion,
    id: `lyric-${suggestion.index}-${Math.round(suggestion.source * 1000)}-${Math.round(suggestion.target * 1000)}`,
  }));
  renderLyricSuggestions(true);
  const hasReference = !!S.sess.cover;
  const table = el('table', 'lyrics-table');
  table.setAttribute('aria-label', 'Aligned lyric word timings');
  const header = table.createTHead().insertRow();
  for (const label of hasReference ? ['Word', 'Take', 'Reference'] : ['Word', 'Take']) {
    const th = el('th', null, label);
    th.scope = 'col';
    header.append(th);
  }
  const rows = table.createTBody();
  for (const word of result.words) {
    const row = rows.insertRow();
    const spelling = el('th', null, word.word);
    spelling.scope = 'row';
    row.append(spelling, lyricTiming(word.take, 'take'));
    if (hasReference) row.append(lyricTiming(word.reference, 'reference'));
  }
  const results = $('#lyricsResults');
  results.replaceChildren(table);
  for (const [label, extras, source] of [
    ['Take', result.extra_take, 'take'], ['Reference', result.extra_reference, 'reference'],
  ]) {
    if (!extras?.length) continue;
    const details = el('details', 'subpanel');
    details.append(el('summary', null, `${label} · ${plural(extras.length, 'extra word')}`));
    const extraTable = el('table', 'lyrics-table');
    extraTable.setAttribute('aria-label', `${label} words outside the pasted lyrics`);
    const body = extraTable.createTBody();
    for (const word of extras) body.insertRow().append(el('td', null, word.heard), lyricTiming(word, source));
    details.append(extraTable);
    results.append(details);
  }
}

$('#lyricsForm').onsubmit = async event => {
  event.preventDefault();
  const session = S.sess;
  const text = $('#lyricsText').value.trim();
  const status = $('#lyricsStatus');
  if (!session || $('#alignLyrics').disabled) return;
  if (!text) { status.textContent = 'Paste some lyrics to align.'; return; }
  const language = $('#lyricsLanguage').value;
  for (const field of $('#lyricsForm').elements) field.disabled = true;
  status.textContent = 'Aligning words locally…';
  S.lyricSuggestions = [];
  renderLyricSuggestions();
  $('#lyricsResults').replaceChildren();
  try {
    const result = await api(`/api/session/${session.sid}/lyrics`, { text, language });
    if (S.sess !== session) return;
    showLyrics(result);
    const matched = result.words.filter(word => word.take.status === 'matched').length;
    status.textContent = `${matched} of ${result.words.length} take words matched.`;
  } catch (error) {
    if (S.sess === session) status.textContent = error.message;
  } finally {
    if (S.sess === session) for (const field of $('#lyricsForm').elements) field.disabled = false;
  }
};

function selectRange(start, end, id, method, pad = 0.05) {
  S.noteSelection.clear();
  S.sel = { a: Math.max(0, start - pad), b: Math.min(S.sess.duration, end + pad) };
  S.selItem = id;
  S.selectionAnchor = S.editingId = null;
  if (method) setMethod(method);
  revealRange(start, end);
  if (S.play?.loop) play(S.play.src, S.sel.a, S.sel.b);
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
  if (edit.method === 'center') {
    selectRange(edit.start, edit.end, null, null, 0);
    openCenterPitch(edit, true);
    return;
  }
  if (edit.method === 'paste') {
    selectRange(edit.start, edit.end, null, null, 0);
    setTool('notes');
    S.clipFocus = edit.clips.at(-1).id;
    return draw();
  }
  if (edit.method === 'transpose') {
    chooseNotes([]);
    selectRange(edit.start, edit.end, null, null, 0);
    $('#toolKind').value = 'transpose';
    $('#btnNoteTools').click();
    return;
  }
  if (edit.method === 'notes') {
    selectRange(edit.start, edit.end, null, null, 0);
    S.noteSelection = new Set(Object.keys(edit.shapes).map(Number));
    openShape();
    return;
  }
  setKnobs(edit);
  if (edit.method === 'curve') {
    S.curves = [...S.curves.filter(c => !curveInEdit(c, edit)),
      ...edit.curves.map((points, k) => ({ id: `${edit.id}-${k}`, bounds: edit.curve_bounds?.[k] ?? null, points: points.map(p => [...p]) }))].sort((a, b) => curveStart(a) - curveStart(b));
  }
  if (edit.anchors?.length) {
    if (edit.method === 'timing') setTool('timing');
    // the edit's own ends hold, so they become the group's ends; the pins in between come back as they were
    const pins = edit.anchors.filter(([a]) => a > edit.start + 0.005 && a < edit.end - 0.005).map(([src, dst]) => ({ src, dst }));
    S.timings = [...S.timings.filter(g => !(g.start < edit.end && g.end > edit.start)),
      ...(pins.length ? [{ id: edit.id + '-t', start: edit.start, end: edit.end, anchors: pins }] : [])].sort((a, b) => a.start - b.start);
  }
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
  const edit = S.edits.find(e => coveredIds(e).includes('f' + f.id));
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
  if (edit.anchors?.length) {
    const restoredGroup = edit.id + '-t';
    S.timings = S.timings.filter(group => group.id !== restoredGroup);
    if (S.timingFocus?.id === restoredGroup) S.timingFocus = null;
  }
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
    const badges = isPending ? [['pending', 'Preview']] : isFixed ? [['fixed', 'Fixed']] : [[f.severity, f.severity === 'likely' ? 'Likely' : 'Check']];
    if (!isFixed && !isPending && isProtected(f)) badges.push(['protect', 'Protected']);
    return item({ ...f, title: kindLabel(f.kind), detail: f.reason, select, sev: isFixed ? 'fix' : f.severity, badges, cls: isFixed ? 'is-fixed' : '', actions: [
      ['Play this region', 'i:play', () => { select(); playSrc(isFixed && S.bufs.render ? 'render' : 'take'); }],
      ...(isFixed ? [] : [['Not a problem: hide this issue and send feedback', 'Dismiss', () => flagWrong(f)]]),
    ] });
  }), 'check', 'No issues to review. Drag across the editor to select any region you want to fix.');
  fillList('#listMarks', [...S.protected.map(range => item({
    ...range, title: 'Protected phrase', detail: 'batch passes leave it as sung', sev: 'protect',
    select: () => selectRange(range.start, range.end, null, null, 0),
    actions: [['Stop protecting this phrase', 'i:x', editorAction('unprotect phrase', async () => { S.protected = S.protected.filter(p => p !== range); await persistProtected(); refreshAll(); })]],
  })), ...S.marks.map(mark => item({
    ...mark, title: MARK_LABEL[mark.tag] || mark.tag.replaceAll('_', ' '), detail: mark.comment, sev: 'mark',
    select: () => selectRange(mark.start, mark.end, null),
    actions: [['Remove this mark', 'i:x', editorAction('remove mark', () => { S.marks = S.marks.filter(m => m !== mark); refreshAll(); })]],
  }))], 'flag', 'Select a region to mark a problem, or protect a slide or ad-lib so batch passes skip it.');
  fillList('#listEdits', S.edits.map(edit => item({
    ...edit, id: edit.id, sev: 'fix',
    title: fixTitle(edit),
    badges: edit.rating ? [[edit.rating > 0 ? 'fixed' : 'likely', edit.rating > 0 ? 'Good' : 'Needs work']] : [],
    detail: edit.method === 'transpose' ? `${semitones(edit.transpose)}${edit.end - edit.start > S.sess.duration - 0.02 ? ' · whole recording' : ''}` : edit.method === 'paste' ? plural(edit.clips.length, 'pasted part') : edit.method === 'notes' ? shapeSummary(edit) : edit.centering ? `${plural(edit.centering.notes.length, 'eligible note')} · ${pct(edit.strength)} center · ${pct(1 - edit.drift)} drift reduction`
      : (edit.method === 'timing' ? `${plural(edit.anchors.filter(([a, b]) => Math.abs(a - b) >= 0.0005).length, 'syllable')} moved · ${pct(edit.timing ?? 1)} timing`
      : `${engineOf(edit) === 'hifigan' ? '' : rendererLabel[engineOf(edit)] + ' · '}${Math.round(edit.strength * 100)}% strength` + (hasTiming(edit) ? ` · ${pct(edit.timing ?? 1)} timing` : '')) +
      (edit.method === 'original' ? (edit.cover_mode === 'notes' ? ' · notes' : ' · full curve') : '') +
      (edit.method === 'timing' ? '' : EXPRESSION.filter(key => (edit[key] ?? 1) !== 1).map(key => ` · ${key} ${pct(edit[key])}`).join('')) +
      (edit.spots?.length ? ` · ${plural(edit.spots.length, 'eased spot')}` : ''),
    select: () => editSelect(edit),
    actions: [
      ['Play this fix', 'i:play', () => play('render', edit.start, edit.end)],
      ['Remove this fix', 'i:x', editorAction('remove fix', () => removeEdit(edit))],
    ],
  })), 'wand', 'Fixes you accept appear here. Click one to adjust it later.');
  $('#nFlags').textContent = flags.length;
  $('#nMarks').textContent = S.marks.length + S.protected.length;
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
  const parts = $('#expParts').value;
  if (S.preview.length && !window.confirm('A preview is still waiting for Accept or Discard. Export only the accepted fixes?')) return;
  const folder = $('#expFolder').value.trim();
  localStorage.setItem('vf_folder', folder);
  busy(true, 'Exporting your fixed take…');
  try {
    const response = await api(`/api/session/${S.sess.sid}/export`, {
      edits: S.edits, parts, backing_gain: S.backing.gain, folder: folder || null, name: $('#expName').value.trim() || null,
      ...($('#expRange').checked && hasSelection() ? { start: S.sel.a, end: S.sel.b } : {}),
    });
    const link = el('a', 'btn sm success');
    link.href = response.download;
    link.download = decodeURIComponent(response.download.split('/').pop());
    link.append(icon('download'), desktop ? 'Save file…' : 'Download again');
    const result = $('#expResult');
    const name = decodeURIComponent(response.download.split('/').pop());
    result.replaceChildren(el('strong', null, `Exported ${name}`));
    if (response.saved_to) result.append(el('div', null, `Copy saved to ${response.saved_to}`));
    result.append(link);
    S.exported = true;
    updateGuide();
    link.click();
    toast(desktop ? 'Exported. Choose where to save it.' : 'Exported and downloading.', 3200, 'success');
  } catch (error) {
    toast('Could not export. ' + error.message, 6000);
    $('#exportOptions').open = true;
  } finally {
    busy(false);
  }
};

// A clip from another program, such as a DAW. The Mac window calls vocalfixOpenFile with its path.
const native = message => window.webkit?.messageHandlers?.vocalfix?.postMessage(message);
const waiting = [];
async function openHanded() {
  if (S.busy || !waiting.length) return;
  const path = waiting.pop();                           // the clip asked for last is the one you want to see
  waiting.length = 0;
  const name = path.split('/').pop();
  if (S.preview.length && !window.confirm(`Discard the current preview and open ${name}?`)) return;
  ensureAudio(); stop();
  busy(true, `Opening ${name}…`);
  try {
    const d = await api('/api/desktop/open-file', { path });
    if (d.sid === S.sess?.sid) return toast(`${name} is already open.`);
    await loadSession(d);
    if (d.edits?.length) toast(`Opened ${name} with your ${plural(d.edits.length, 'saved fix', 'saved fixes')}.`, 4000);
  } catch (error) {
    toast(`Could not open ${name}. ${error.message}`, 6000);
  } finally {
    busy(false);
  }
}
window.vocalfixOpenFile = path => { waiting.push(path); openHanded(); };
setInterval(openHanded, 500);                           // a clip that arrived while something else was running

$('#btnSendBack').onclick = async () => {
  if (!S.edits.length || S.busy) return;
  if (S.preview.length && !window.confirm('A preview is still waiting for Accept or Discard. Send back only the accepted fixes?')) return;
  busy(true, 'Making your tuned file…');
  try {
    const d = await api(`/api/session/${S.sess.sid}/send-back`, { edits: S.edits, loose: desktop });
    const name = d.saved_to.split('/').pop(), result = $('#expResult');
    result.replaceChildren(el('strong', null, d.updated ? `Updated ${name}` : `Saved ${name}`),
      el('div', null, d.updated ? 'Reload the clip in your DAW to hear the new version.' : `Put it in place of the clip in your DAW. Next time, ${$('#btnSendBack .lbl').textContent} updates this same file.`));
    if (d.made_mono) result.append(el('div', null, 'Your clip was stereo with different sides. VocalFix works on one voice, so both sides are now the same.'));
    if (desktop) {
      const drag = el('button', 'btn sm success drag-out'), show = el('button', 'btn sm');
      drag.type = show.type = 'button';
      drag.append(icon('wave'), 'Drag into your DAW');
      drag.title = d.saved_to;
      let from = null;
      drag.onpointerdown = event => { from = [event.clientX, event.clientY]; };
      drag.onpointermove = event => {
        if (!from || !(event.buttons & 1) || Math.hypot(event.clientX - from[0], event.clientY - from[1]) < 4) return;
        from = null;
        native({ action: 'drag', path: d.saved_to });
      };
      drag.onclick = () => { from = null; toast('Hold the button and drag it onto the clip in your DAW.'); };
      show.append(icon('folder'), 'Show in Finder');
      show.onclick = () => native({ action: 'show', path: d.saved_to });
      const row = el('div', 'send-back');
      row.append(drag, show);
      result.append(row);
    }
    S.exported = true;
    updateGuide();
    toast(`${d.updated ? 'Updated' : 'Saved'} ${name}`, 3200, 'success');
  } catch (error) {
    toast('Could not make the file. ' + error.message, 6000);
  } finally {
    busy(false);
  }
};

// ------------------------------------------------------------------ keyboard
function focusNote(direction = 0) {
  const notes = (S.sess?.notes || []).filter(isSourceNote);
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
  if (hasPercussion() && isNoteTool()) {
    const hits = selectedNotes().length ? selectedNotes() : [focusNote()].filter(Boolean);
    if (!hits.length) return;
    chooseNotes(hits);
    return editorAction('hit pitch', () => moveTogether(hits, { pitch: cents }))();
  }
  if (!hasPitchAnalysis() || S.tool !== 'notes') return;
  const away = chosenElsewhere();
  if (away.length) {
    return editorAction('note move', () => moveTogether([...selectedNotes(), ...away], { pitch: cents }))();
  }
  const note = focusNote();
  if (!note) return;
  const before = editorSnapshot();
  S.manual[note.i] = (S.manual[note.i] ?? note.centre) + cents;
  S.noteSelection = new Set([note.i]);
  manualCandidate([note]);
  rememberEdit(before, 'note move');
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
  if (S.preview.length > 1) return browseBatch(direction);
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
  if (S.spot || S.batchFocus) return unfocusBatch();
  if (S.curveFocus || S.timingFocus) { S.curveFocus = S.timingFocus = null; updateGuide(); return draw(); }
  S.noteSelection.clear();
  S.sel = S.selectionAnchor = S.selItem = S.editingId = null;
  updateSel();
  draw();
}

const shortcutDialog = $('#shortcutDialog');
$('#helpButton').onclick = () => $('#helpDialog').showModal();
$('#btnShortcuts').onclick = () => { $('#helpDialog').close(); shortcutDialog.showModal(); };
const shortcutGroups = [
  ['Playback', [
    ['Space', 'Play or stop', togglePlay],
    ['1', 'Listen to mine', '#playMine'], ['2', 'Listen to the reference', '#playOrig'], ['3', 'Listen to the preview or fixed take', '#playFixed'],
    ['l', 'Toggle loop', '#loop'], ['b', 'Play with or without the backing track', toggleBacking], ['k', 'Click track on the beats', toggleClick],
    ['j', 'Play the chords under the take', () => toggleChords()],
    ['Escape', 'Stop, or clear the selection', escapeEditor],
  ]],
  ['Files and export', [
    ['o', 'Open a take', '#fileTake'], ['Shift+o', 'Open a reference', '#fileOrig'], ['a', 'Analyse', analyse],
    ['e', 'Go to Export WAV', () => { $('#pExport').scrollIntoView({ block: 'nearest' }); $('#btnExport').focus(); }],
  ]],
  ['Timeline and issues', [
    ['⌘Z / Ctrl+Z', 'Undo the last editor change'],
    ['⌘C / Ctrl+C', 'Copy the selected notes'], ['⌘V / Ctrl+V', 'Paste at the playhead'], ['⌘D / Ctrl+D', 'Duplicate right after the selection'],
    ['v', 'Hear all tracks, or only this one', () => toggleTracks()], ['Shift+v', 'Tracks and mixer', '#btnTracks'], ['Shift+e', 'Edit notes on every track, or only this one', () => toggleTogether()],
    ['Shift+t', 'Song setup: tempo, bars and chords', '#btnSong'],
    ['s', 'Select tool', '[data-tool=select]'], ['n', 'Move notes tool', '[data-tool=notes]'], ['g', 'Draw pitch tool', '[data-tool=draw]'], ['t', 'Timing tool', '[data-tool=timing]'],
    ['Backspace', 'Delete the selected drawn line, timing pin or pasted notes', editorAction('delete line or pin', deleteFocused)],
    ['ArrowLeft', 'Move cursor or focus previous note', () => moveCursor(-1, false), true],
    ['ArrowRight', 'Move cursor or focus next note', () => moveCursor(1, false), true],
    ['Shift+ArrowLeft', 'Extend selection left', () => moveCursor(-1, true), true],
    ['Shift+ArrowRight', 'Extend selection right', () => moveCursor(1, true), true],
    ['ArrowUp', 'Raise focused note a semitone', () => nudgeNote(100), true],
    ['ArrowDown', 'Lower focused note a semitone', () => nudgeNote(-100), true],
    ['Shift+ArrowUp', 'Raise note by one cent', () => nudgeNote(1), true],
    ['Shift+ArrowDown', 'Lower note by one cent', () => nudgeNote(-1), true],
    ['[', 'Previous issue, or previous phrase in a batch', () => browseFlag(-1), true], [']', 'Next issue, or next phrase in a batch', () => browseFlag(1), true],
    ['-', 'Zoom out', '#zoomOut', true], ['+', 'Zoom in', '#zoomIn', true], ['z', 'Zoom to selected phrase', '#zoomPhrase'], ['f', 'Fit the whole take', '#zoomFit'],
  ]],
  ['Review', [
    ['p', 'Preview a fix for the selection', '#btnPreview'], ['Shift+p', 'Preview fixes for all issues', '#btnFixAll'],
    ['c', 'Switch between before and after', () => compare()],
    [',', 'Lower the preview strength by 5%', () => nudgeStrength(-0.05), true],
    ['.', 'Raise the preview strength by 5%', () => nudgeStrength(0.05), true],
    ['x', 'Keep or skip the focused phrase in a batch', () => {
      const edit = S.preview.length > 1 && S.preview.find(e => e.id === S.batchFocus);
      if (edit) setSkip(edit.id, !edit.skip); else if (S.preview.length > 1) toast('Pick a phrase in the batch first ([ or ]).');
    }],
    ['r', 'Try the next renderer', () => {
      if (!S.preview.length) return;
      const engines = sessionRenderers();
      const current = engines.indexOf(engineOf(S.preview[0]));
      auditionRenderer(engines[(current + 1) % engines.length]);
    }],
    ['Enter', 'Accept the preview', '#btnAccept'], ['d', 'Discard the preview', '#btnDiscard'],
    ['m', 'Mark a problem', () => { if (!$('#btnMark').disabled) { $('#markOptions').open = true; $('#markTag').focus(); } }],
    ['Shift+1', 'Show issues', () => focusList('flags')], ['Shift+2', 'Show my marks', () => focusList('marks')],
    ['Shift+3', 'Show fixes', () => focusList('edits')], ['/', 'Ask in the chat', () => openChat()], ['?', 'Show shortcuts', '#btnShortcuts'],
  ]],
];
// A command is known by its default key. Only keys that differ from the default are stored.
const KEYS_STORE = 'vf_keys', customKeys = JSON.parse(localStorage.getItem(KEYS_STORE) || '{}');
const commands = shortcutGroups.flatMap(([, list]) => list).filter(command => command[2]);
const canRebind = key => !/^(Space|Enter|Escape|Tab|(Shift\+)?Arrow.*)$/.test(key);
const boundKey = id => customKeys[id] ?? id;
const displayKey = key => key.replace('ArrowLeft', '←').replace('ArrowRight', '→').replace('ArrowUp', '↑').replace('ArrowDown', '↓').replace('Escape', 'Esc')
  .replace(/(^|\+)([a-z])$/i, (_, prefix, letter) => prefix + letter.toUpperCase());
const keyFor = id => displayKey(boundKey(id));
const defaultShown = new Map(commands.filter(c => canRebind(c[0])).map(c => [displayKey(c[0]), c[0]]));
const keyTips = $$('[title]').filter(node => [...node.title.matchAll(/\(([^()]{1,9})\)/g)].some(m => defaultShown.has(m[1])))
  .map(node => ({ node, title: node.title }));
const keyBadges = $$('button kbd').filter(node => defaultShown.has(node.textContent)).map(node => ({ node, id: defaultShown.get(node.textContent) }));
let shortcuts = new Map(), capturing = null;
function keyCombo(event) {
  const key = event.key === ' ' ? 'Space' : event.key.length === 1 ? event.key.toLowerCase() : event.key;
  const digit = event.code.match(/^Digit([1-3])$/)?.[1];
  return event.shiftKey && (digit || /^[a-z]$|^Arrow/.test(key)) ? 'Shift+' + (digit || key) : key;
}
function applyKeys() {
  shortcuts = new Map(commands.map(command => [boundKey(command[0]), command]));
  for (const [id, , action] of commands) if (typeof action === 'string') $(action)?.setAttribute('aria-keyshortcuts', keyFor(id));
  for (const { node, title } of keyTips) node.title = title.replace(/\(([^()]{1,9})\)/g, (all, key) => defaultShown.has(key) ? `(${keyFor(defaultShown.get(key))})` : all);
  for (const { node, id } of keyBadges) node.textContent = keyFor(id);
  $('#resetKeys').hidden = !Object.keys(customKeys).length;
  $('#shortcutList').replaceChildren(...shortcutGroups.map(([name, list]) => {
    const section = el('section'), rows = el('dl');
    for (const [id, description, action] of list) {
      const row = el('div', 'shortcut-row'), keys = el('dd'), shown = capturing === id ? ['Press a key…'] : keyFor(id).split('+');
      let holder = keys;
      if (action && canRebind(id)) {
        holder = el('button', 'key-button');
        holder.type = 'button';
        holder.title = 'Change this shortcut';
        holder.dataset.key = id;
        holder.onclick = () => { capturing = id; applyKeys(); $(`[data-key="${CSS.escape(id)}"]`).focus(); };
        keys.append(holder);
      }
      if (customKeys[id] || capturing === id) row.classList.add('custom');
      for (const [i, part] of (shown.length === 2 && !shown[1] ? ['+'] : shown).entries()) { if (i) holder.append(' '); holder.append(el('kbd', null, part)); }
      row.append(el('dt', null, description), keys);
      rows.append(row);
    }
    section.append(el('h3', null, name), rows);
    return section;
  }));
}
// Taking a key another command uses swaps the two, so nothing is left without a key.
function captureKey(event) {
  if (!capturing || ['Shift', 'Meta', 'Control', 'Alt'].includes(event.key)) return;
  event.preventDefault();
  event.stopPropagation();
  const id = capturing, key = keyCombo(event), status = $('#shortcutStatus');
  const other = shortcuts.get(key);
  if (event.key !== 'Escape') {
    if (event.metaKey || event.ctrlKey || event.altKey || !canRebind(key)) { status.textContent = 'Use a letter, number or symbol, with or without Shift.'; return; }
    const set = (command, value) => { if (value === command) delete customKeys[command]; else customKeys[command] = value; };
    if (other && other[0] !== id) set(other[0], boundKey(id));
    set(id, key);
    localStorage.setItem(KEYS_STORE, JSON.stringify(customKeys));
    status.textContent = other && other[0] !== id ? `${displayKey(key)} is now set. “${other[1]}” moved to ${keyFor(other[0])}.` : '';
  }
  capturing = null;
  applyKeys();
  $(`[data-key="${CSS.escape(id)}"]`).focus();
}
shortcutDialog.addEventListener('keydown', captureKey, true);
shortcutDialog.addEventListener('cancel', event => { if (capturing) event.preventDefault(); });
shortcutDialog.addEventListener('close', () => { capturing = null; $('#shortcutStatus').textContent = ''; applyKeys(); });
$('#resetKeys').onclick = () => {
  for (const id of Object.keys(customKeys)) delete customKeys[id];
  localStorage.removeItem(KEYS_STORE);
  $('#shortcutStatus').textContent = 'All shortcuts are back to their defaults.';
  applyKeys();
};
applyKeys();

window.addEventListener('keydown', event => {
  const target = event.target;
  if (S.busy || $('dialog[open]') || event.isComposing || event.altKey ||
      !(target instanceof Element) || target.closest('input:not([type=checkbox]):not([type=radio]):not([type=range]), select, textarea, [contenteditable]')) return;
  if ((event.metaKey || event.ctrlKey) && !event.shiftKey && event.key.toLowerCase() === 'z' && !$('#workspace').hidden) {
    event.preventDefault();
    if (!event.repeat) undoEdit();
    return;
  }
  if ((event.metaKey || event.ctrlKey) && !event.shiftKey && !$('#workspace').hidden && noteClipboardKey(event)) return;
  if (event.ctrlKey || event.metaKey) return;
  if (target.closest('input[type=range], input[type=radio]') && event.key.startsWith('Arrow')) return;
  const key = event.key === ' ' ? 'Space' : event.key;
  const command = shortcuts.get(keyCombo(event));
  if (!command || ($('#workspace').hidden && !['o', 'Shift+o', 'a', '?', '/'].includes(command[0]))) return;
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
