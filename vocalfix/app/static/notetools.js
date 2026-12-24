// Per-note shaping, note assignment, macros, scale and MIDI. Loaded after app.js and shares its editor state.
'use strict';

const SHAPE_DEFAULT = {
  pitch: 0, vibrato: 1, drift: 1, entry: 1, exit: 1, gain_db: 0, mute: false, fade_in: 0, fade_out: 0, fade_curve: 0,
  sibilant_db: 0, breath_db: 0, formant: 0, dt_start: 0, dt_end: 0, attack: 1,
  ...Object.fromEntries([...Array.from({ length: 8 }, (_, i) => `eq_${i + 1}`), ...Array.from({ length: 9 }, (_, i) => `over_${i + 1}`)].map(key => [key, 0])),
};
const isTone = key => /^(eq|over)_/.test(key);
const signed = (v, digits = 0) => `${v > 0 ? '+' : v < 0 ? '−' : ''}${Math.abs(v).toFixed(digits)}`;
const semitones = cents => `${signed(cents / 100, cents % 100 ? 2 : 0)} st`;
const SHAPE_FORMAT = {
  pitch: v => semitones(v), gain_db: v => signed(v, 1) + ' dB', sibilant_db: v => signed(v, 1) + ' dB', breath_db: v => signed(v, 1) + ' dB',
  fade_in: v => Math.round(v * 1000) + ' ms', fade_out: v => Math.round(v * 1000) + ' ms', fade_curve: v => signed(v, 1),
  formant: v => signed(v) + '¢', dt_start: v => signed(v * 1000) + ' ms', dt_end: v => signed(v * 1000) + ' ms',
};
const formatShape = (key, v) => (SHAPE_FORMAT[key] ?? pct)(v);

// One edit holds every shaped note. Each change starts from its current settings, so nothing accumulates.
const shapeEdit = () => S.preview.find(e => e.method === 'notes') ?? S.edits.find(e => e.method === 'notes');
const focusedShaping = () => S.preview.find(e => e.method === 'notes' && (S.preview.length === 1 || e.id === S.batchFocus));
const shapeOf = note => ({ ...SHAPE_DEFAULT, ...(note.sid ? note.shape : shapeEdit()?.shapes[note.i]) });
const noteShapePitch = note => note.sid ? 0 : clamp(shapeEdit()?.strength ?? 1, 0, 1) * (shapeEdit()?.shapes[note.i]?.pitch ?? 0);
const displayedNotePitch = note => (S.manual[note.i] ?? note.centre) + noteShapePitch(note);
const selectedNotes = () => S.sess.notes.filter(n => S.noteSelection.has(n.i) && isSourceNote(n));
// The selection, or the whole take when nothing is selected. Protected phrases stay out of whole-take passes.
const scopeNotes = () => {
  const chosen = selectedNotes();
  if (!chosen.length && chosenElsewhere().length) return [];
  return chosen.length ? chosen : S.sess.notes.filter(n => isSourceNote(n) && !isProtected(n));
};

async function applyShapes(changes) {
  const existing = shapeEdit(), shapes = structuredClone(existing?.shapes ?? {});
  for (const [id, change] of Object.entries(changes)) {
    const shape = { ...SHAPE_DEFAULT, ...shapes[id], ...change };
    const kept = Object.entries(shape).filter(([key, value]) => value !== SHAPE_DEFAULT[key]);
    if (kept.length) shapes[id] = Object.fromEntries(kept); else delete shapes[id];
  }
  const shaped = S.sess.notes.filter(n => shapes[n.i]);
  const heard = S.sess.notes.filter(n => changes[n.i]);
  if (!shaped.length && !joining) {
    if (existing) await removeEdit(existing);
    return;
  }
  const bounds = shaped.length ? shaped : heard;
  ensureAudio();
  const { rating, skip, ...base } = existing ?? { ...getKnobs(), strength: 1, transition_ms: 60 };
  const edit = {
    ...base, id: existing?.id ?? 'note-shape', method: 'notes', targets: {}, shapes,
    start: Math.max(0, Math.min(...bounds.map(n => n.start)) - 0.05),
    end: Math.min(S.sess.duration, Math.max(...bounds.map(n => n.end)) + 0.05),
  };
  const span = { a: Math.max(0, Math.min(...heard.map(n => n.start)) - 0.3), b: Math.min(S.sess.duration, Math.max(...heard.map(n => n.end)) + 0.3) };
  await showPreview(edit, applyPreview(S.preview, [edit]), span);
}
function shapeSummary(edit) {
  const names = { vibrato: 'vibrato', drift: 'drift', entry: 'entry', exit: 'exit', gain_db: 'gain', mute: 'mute', formant: 'formant',
    fade_in: 'fades', fade_out: 'fades', sibilant_db: 'sibilants', breath_db: 'breaths', dt_start: 'timing', dt_end: 'timing', attack: 'attack', pitch: 'pitch' };
  for (const key of Object.keys(SHAPE_DEFAULT)) if (isTone(key)) names[key] = 'tone';
  const used = new Set(Object.values(edit.shapes).flatMap(shape => Object.entries(shape).filter(([k, v]) => names[k] && v !== SHAPE_DEFAULT[k]).map(([k]) => names[k])));
  return `${plural(Object.keys(edit.shapes).length, hasPercussion() ? 'hit' : 'note')} · ${[...used].join(', ')}`;
}

// ------------------------------------------------------------------ drawing
function noteSpan(note) {
  const edit = shapeEdit(), shape = edit?.shapes[note.i], amount = edit?.strength ?? 1;
  let start = note.start + amount * (shape?.dt_start ?? 0), end = note.end + amount * (shape?.dt_end ?? 0);
  if (drag?.kind === 'note' && drag.dt != null && drag.notes.has(note)) {
    if (drag.edge !== 'end') start += drag.dt;
    if (drag.edge !== 'start') end += drag.dt;
  }
  return [start, Math.max(start + 0.02, end)];
}
function drawNoteShape(note, x0, x1, y, rh) {
  if (note.glide === 0) { g.fillStyle = '#ffffffc0'; g.fillRect(x0 - 0.5, y - rh * 0.6, 1.5, rh * 1.2); }
  const shape = shapeEdit()?.shapes[note.i];
  if (!shape) return;
  const top = y - rh * 0.35, height = rh * 0.7;
  if (shape.mute) { g.fillStyle = '#0b0b12b0'; g.fillRect(x0 + 1, top, Math.max(2, x1 - x0 - 2), height); }
  g.strokeStyle = '#ffffffb0'; g.lineWidth = 1;
  for (const [seconds, at, step] of [[shape.fade_in, x0, 1], [shape.fade_out, x1, -1]]) {
    if (!seconds) continue;
    g.beginPath(); g.moveTo(at, top + height); g.lineTo(at + step * Math.min(x1 - x0, seconds * S.view.pps), top); g.stroke();
  }
  const label = shape.mute ? 'muted' : [hasPercussion() && !note.sid && shape.pitch && semitones(shape.pitch), shape.gain_db && signed(shape.gain_db, 1) + ' dB', shape.formant && 'formant ' + signed(shape.formant), Object.keys(shape).some(key => isTone(key) && shape[key]) && 'tone'].filter(Boolean).join(' · ');
  if (label && x1 - x0 > 34) { g.fillStyle = '#ffe3a8'; g.font = '600 9px system-ui, -apple-system, sans-serif'; g.fillText(label, x0 + 3, top - 3); }
}
function drawEvents() {
  for (const e of S.sess.events ?? []) span(e.start, e.end, e.kind === 'sibilant' ? 'rgba(255,209,102,.3)' : 'rgba(111,168,255,.28)', 0, WAVE_H - 3);
}
function drawBox() {
  const { x0, y0, x, y } = drag;
  g.fillStyle = '#bb92ff22'; g.strokeStyle = '#bb92ff'; g.lineWidth = 1;
  g.fillRect(x0, y0, x - x0, y - y0); g.strokeRect(x0, y0, x - x0, y - y0);
}

// ------------------------------------------------------------------ mouse: timing, length, boundaries, box selection
function noteEdge(note, x) {
  const [start, end] = noteSpan(note), left = tx(start), right = tx(end);
  if (right - left < 16) return null;
  return x - left <= 5 ? 'start' : right - x <= 5 ? 'end' : null;
}
function noteTips(note) {
  if (hasPercussion() && !note.sid) return [...(note.rings != null ? [`Rings at ${noteLabel(note.rings + (shapeEdit()?.strength ?? 1) * shapeOf(note).pitch)}`] : []), 'Drag sideways to move the hit, or drag an edge to change its length', '↑ and ↓ change its pitch'];
  const tips = [S.tool === 'notes' ? 'Drag up or down for pitch, sideways for timing, an edge for length' : 'Drag up or down to change pitch'];
  if (note.sid) return [S.project.tracks.find(t => t.sid === note.sid)?.name ?? 'Another track', ...tips];
  if (S.tool === 'notes') tips.push('Alt-double-click splits it · Alt-drag an edge moves the boundary');
  if (shapeEdit()?.shapes[note.i]) tips.push('Shaped: ' + shapeSummary({ shapes: { [note.i]: shapeEdit().shapes[note.i] } }).split(' · ')[1]);
  return tips;
}
function dragNoteTime(e, x, y) {
  if (S.tool !== 'notes' && !hasPercussion() || drag.pitch != null) return false;
  const dx = x - drag.x0;
  if (drag.dt == null && !(drag.edge ? Math.abs(dx) > 3 : Math.abs(dx) > 3 && Math.abs(dx) > Math.abs(drag.y0 - y))) return !!drag.edge;
  if (drag.dt == null) {
    drag.edge ??= null;
    drag.origin = noteSpan(drag.n)[drag.edge === 'end' ? 1 : 0] + (drag.edge ? 0 : drag.n.onset - drag.n.start);      // the beat belongs to the vowel
  }
  drag.dt = snapBeat(drag.origin + dx / S.view.pps, e.shiftKey) - drag.origin;
  cv.style.cursor = 'ew-resize';
  draw();
  const what = drag.assign && drag.edge ? 'Boundary' : drag.edge === 'start' ? 'Start' : drag.edge === 'end' ? 'End' : 'Note';
  hover(e.clientX, e.clientY, `${what} ${fmtShift(drag.dt)}`);
  return true;
}
function finishNoteTime(d) {
  if (Math.abs(d.dt) < 0.001) { draw(); return; }
  if (d.assign && d.edge) return changeNotes(d.edge, [d.n], { at: d.n[d.edge] + d.dt });
  S.noteFocus = d.n.i;
  S.noteSelection = new Set([...d.notes.keys()].map(n => n.i));
  const by = { ...(d.edge !== 'end' && { dt_start: d.dt }), ...(d.edge !== 'start' && { dt_end: d.dt }) };
  return moveTogether([...d.notes.keys()], by);
}
function chooseNotes(notes, add) {
  S.noteSelection = new Set([...(add ? S.noteSelection : []), ...notes.map(n => n.i)]);
  if (notes.length) S.noteFocus = notes[0].i;
  updateSel();
  draw();
}
function finishBox(d, e) {
  if (e.type !== 'pointerup') { draw(); return; }
  const [left, right] = [d.x0, d.x].sort((a, b) => a - b), [top, bottom] = [d.y0, d.y].sort((a, b) => a - b);
  if (right - left < 4 && bottom - top < 4) {
    S.playhead = clamp(xt(d.x0), 0, S.sess.duration);
    S.sel = S.selItem = S.editingId = null;
    return chooseNotes([], d.add);
  }
  chooseNotes(everyNote().filter(n => {
    if (!editableNote(n)) return false;
    const [a, b] = noteSpan(n), y = noteY(n);
    return tx(b) > left && tx(a) < right && y > top && y < bottom;
  }), d.add);
}
function selectPitchRow(y, add) {
  const row = pitchRowAt(yc(y), S.sess.key);
  chooseNotes(everyNote().filter(n => editableNote(n) && pitchRowAt(displayedNotePitch(n), keyAt(noteMiddle(n))) === row), add);
}
$('#selectBy').onchange = e => {
  const kind = e.target.value;
  e.target.value = '';
  const notes = S.sess ? everyNote().filter(isSourceNote) : [];
  if (!notes.length) return;
  const pitch = displayedNotePitch, chosen = [...selectedNotes(), ...chosenElsewhere()];
  if (kind === 'pitch' && !chosen.length) return toast('Select a note first, then choose Same pitch.');
  const rows = new Set(chosen.map(n => Math.round(pitch(n) / 100)));
  const heard = notes.filter(n => n.level != null), mean = heard.reduce((sum, n) => sum + n.level, 0) / (heard.length || 1);
  const test = {
    all: () => true, pitch: n => rows.has(Math.round(pitch(n) / 100)), off: n => Math.abs(nearestPitchGrid(pitch(n), 'key', noteMiddle(n)) - pitch(n)) > 25,
    quiet: n => n.level < mean, short: n => n.end - n.start < 0.15, shaped: n => n.edited || n.glide != null || !!shapeEdit()?.shapes[n.i],
    invert: n => !S.noteSelection.has(n.i),
  }[kind];
  const found = notes.filter(test);
  chooseNotes(found);
  toast(found.length ? `${chosenSummary()} selected.` : 'No notes match.');
  cv.focus({ preventScroll: true });
};

// ------------------------------------------------------------------ note assignment and key
function takeMusical(result) {
  Object.assign(S.sess, { notes: result.notes, key: result.key, flags: result.flags, pitch: result.pitch, events: result.events, settings: result.settings });
  if (S.sess.cover && result.cover_flags) S.sess.cover.flags = result.cover_flags;
  const ids = new Set(result.notes.map(n => n.i));
  S.noteSelection = new Set([...S.noteSelection].filter(i => typeof i === 'string' || ids.has(i)));
  if (!ids.has(S.noteFocus)) S.noteFocus = null;
  S.cache.clear();                       // the same edits now sound different
  S.heardKey = null;
  renderMeta(S.sess);
}
async function restoreMusical(target) {
  const root = `/api/session/${S.sess.sid}`;
  if (!sameEditState(target.key, S.sess.key)) takeMusical(await api(root + '/key', { restore: target.key }));
  if (!sameEditState(target.settings, S.sess.settings)) takeMusical(await api(root + '/settings', target.settings));
  if (!sameEditState(target.events, S.sess.events)) takeMusical(await api(root + '/events', { restore: target.events }));
  if (!sameEditState(target.song, S.sess.song)) await saveSong(target.song);
  if (!sameEditState(target.notes, S.sess.notes)) takeMusical(await api(root + '/notes', { op: 'restore', edits: [], notes: target.notes }));
}
async function rerender(edits, preview, message) {
  if (edits.length || preview.length) return renderEdits(edits, preview, message, true);
  S.edits = edits;
  S.preview = preview;
  return true;
}
async function changeNotes(op, notes, extra = {}) {
  if (S.busy) return;
  if (notes.some(n => n?.sid)) return toast('Open that track to change how its notes are split.', 4200);
  const before = editorSnapshot(), known = new Set(S.sess.notes.map(n => n.i));
  try {
    const result = await api(`/api/session/${S.sess.sid}/notes`, {
      op, ids: notes.map(n => n.i), edits: S.edits.map(wire), preview: S.preview.map(wire), ...extra,
    });
    const keepLabels = (fresh, old) => fresh.map(edit => ({ ...old.find(e => e.id === edit.id), ...edit }));
    const edits = keepLabels(result.edits, S.edits), preview = keepLabels(result.preview, S.preview);
    takeMusical(result);
    for (const note of S.sess.notes) delete S.manual[note.i];
    for (const edit of [...edits, ...preview].filter(e => e.method === 'manual')) {
      for (const note of S.sess.notes) if (edit.targets[note.i] != null && edit.targets[note.i] !== note.centre) S.manual[note.i] = edit.targets[note.i];
    }
    const fresh = S.sess.notes.filter(n => !known.has(n.i));
    if (fresh.length) S.noteSelection = new Set([...S.noteSelection, ...fresh.map(n => n.i)]);
    await rerender(edits, preview, 'Updating the notes…');
    refreshAll();
  } catch (error) {
    toast(error.message, 4200);
    draw();
  }
  rememberEdit(before, 'note change');
}
$('#btnSplitNote').onclick = () => {
  const notes = selectedNotes();
  if (!notes.length) return;
  const at = playheadT(), inside = notes.find(n => at > n.start + 0.05 && at < n.end - 0.05);
  if (!inside && notes.length > 1) return toast('Put the playhead inside the note you want to split.');
  const note = inside ?? notes[0];
  return changeNotes('split', [note], { at: inside ? at : (note.start + note.end) / 2 });
};
$('#btnMergeNotes').onclick = () => changeNotes('merge', selectedNotes());

// ------------------------------------------------------------------ shape dialog
const shapeDialog = $('#shapeDialog');
let shapedNotes = [], shapeTouched = new Set();
function showShapeRow(input) {
  const key = input.dataset.shape;
  const mixed = !shapeTouched.has(key) && shapedNotes.some(n => shapeOf(n)[key] !== shapeOf(shapedNotes[0])[key]);
  input.nextElementSibling.textContent = mixed ? 'Mixed' : formatShape(key, +input.value);
  setFill(input);
  $(`[data-reset=${key}]`).disabled = !mixed && +input.value === SHAPE_DEFAULT[key];
}
function openShape() {
  shapedNotes = [...selectedNotes(), ...chosenElsewhere()];
  if (!shapedNotes.length) return toast('Select a note first.');
  shapeTouched = new Set();
  const first = shapeOf(shapedNotes[0]), one = shapedNotes.length === 1;
  $('#shapeTitle').textContent = hasPercussion() ? 'Shape hits' : 'Shape notes';
  $('#shapeInfo').textContent = one
    ? `${hasPercussion() ? 'Hit' : noteLabel(displayedNotePitch(shapedNotes[0]))} at ${fmt(shapedNotes[0].start)}${shapedNotes[0].level != null ? ` · ${shapedNotes[0].level.toFixed(1)} dB` : ''}${shapedNotes[0].rings != null ? ` · rings at ${noteLabel(shapedNotes[0].rings)}` : ''}`
    : `${plural(shapedNotes.length, 'note')}. Only the settings you change apply to all of them.`;
  for (const input of $$('[data-shape]')) { input.value = first[input.dataset.shape]; showShapeRow(input); }
  $('#shapeMute').checked = first.mute;
  $('#onsetInfo').textContent = one ? `Musical start: ${fmt(shapedNotes[0].onset)}${shapedNotes[0].onset_set ? ', set by you' : ''}` : 'Musical start';
  const glide = shapedNotes[0].glide;
  $('#shapeGlide').value = glide == null ? '' : String(glide);
  shapeDialog.showModal();
}
$('#btnShapeNotes').onclick = openShape;
$$('[data-shape]').forEach(input => input.oninput = () => { shapeTouched.add(input.dataset.shape); showShapeRow(input); });
$$('[data-reset]').forEach(button => button.onclick = () => {
  const input = $(`[data-shape=${button.dataset.reset}]`);
  input.value = SHAPE_DEFAULT[button.dataset.reset];
  input.oninput();
});
$('#shapeMute').onchange = () => shapeTouched.add('mute');
$('#shapeForm').onsubmit = editorAction('note shaping', e => {
  e.preventDefault();
  shapeDialog.close();
  if (!shapeTouched.size) return;
  const change = Object.fromEntries([...shapeTouched].map(key => [key, key === 'mute' ? $('#shapeMute').checked : +$(`[data-shape=${key}]`).value]));
  return shapeAll(shapedNotes, change);
});
// The same settings for chosen notes, wherever they are.
function shapeAll(notes, change) {
  const own = notes.filter(n => !n.sid);
  return acrossTracks(notes.filter(n => n.sid), { set: change }, own.length ? () => applyShapes(Object.fromEntries(own.map(n => [n.i, change]))) : null);
}
$('#shapeReset').onclick = editorAction('reset note shape', () => {
  shapeDialog.close();
  return shapeAll(shapedNotes.filter(n => n.sid || shapeEdit()?.shapes[n.i]), SHAPE_DEFAULT);
});
$('#shapeGlide').onchange = () => {
  const value = $('#shapeGlide').value;
  shapeDialog.close();
  return changeNotes('glide', shapedNotes, { value: value === '' ? null : +value });
};
$('#onsetHere').onclick = () => { shapeDialog.close(); return changeNotes('onset', [shapedNotes.find(n => playheadT() >= n.start && playheadT() < n.end) ?? shapedNotes[0]], { at: playheadT() }); };
$('#onsetAuto').onclick = () => { shapeDialog.close(); return changeNotes('onset', [shapedNotes.find(n => n.onset_set) ?? shapedNotes[0]]); };
$$('[data-note-op]').forEach(button => button.onclick = () => {
  shapeDialog.close();
  return changeNotes(button.dataset.noteOp, shapedNotes, button.dataset.value ? { value: +button.dataset.value } : {});
});

// ------------------------------------------------------------------ macros, scale and tuning
const toolsDialog = $('#toolsDialog');
NAMES.forEach((name, i) => {
  $('#keyTonic').append(new Option(name, i));
  const chip = el('button', 'chip', name);
  chip.type = 'button';
  chip.dataset.pc = i;
  chip.onclick = () => {
    chip.setAttribute('aria-pressed', chip.getAttribute('aria-pressed') !== 'true');
    $('#keyScale').value = 'custom';
  };
  $('#keySteps').append(chip);
});
const SCALE_STEPS = { major: [0, 2, 4, 5, 7, 9, 11], minor: [0, 2, 3, 5, 7, 8, 10], 'harmonic minor': [0, 2, 3, 5, 7, 8, 11],
  dorian: [0, 2, 3, 5, 7, 9, 10], mixolydian: [0, 2, 4, 5, 7, 9, 10], 'major pentatonic': [0, 2, 4, 7, 9],
  'minor pentatonic': [0, 3, 5, 7, 10], blues: [0, 3, 5, 6, 7, 10], chromatic: [...NAMES.keys()] };
function showScale(pcs) { for (const chip of $$('#keySteps .chip')) chip.setAttribute('aria-pressed', pcs.includes(+chip.dataset.pc)); }
$('#keyTonic').onchange = $('#keyScale').onchange = () => {
  const steps = SCALE_STEPS[$('#keyScale').value];
  if (steps) showScale(steps.map(step => (step + +$('#keyTonic').value) % 12));
};
function updateTools() {
  const kind = $('#toolKind').value, key = kind === 'key', arranging = kind === 'arrange', direct = key || arranging || kind === 'detect', grid = $('#quantGrid').value;
  for (const panel of $$('[data-tool-panel]')) panel.hidden = panel.dataset.toolPanel !== kind;
  for (const button of $$('[data-mark]')) button.disabled = !hasSelection();
  $('#markHint').textContent = hasSelection() ? `Mark ${rangeLabel(S.sel.a, S.sel.b)} as:` : 'To correct the detection, select the sound in the editor first, then mark it here.';
  $('#quantTrackRow').hidden = grid !== 'track';
  $('#quantTempoRow').hidden = $('#quantFirstRow').hidden = grid !== 'tempo';
  $('#quantDivisionRow').hidden = grid === 'reference' || grid === 'track';
  for (const input of $$('#toolsForm [data-unit]')) {
    const unit = input.dataset.unit;
    input.nextElementSibling.textContent = unit === '%' || unit === 'sense' ? pct(+input.value) : `${unit === 'dB' ? signed(+input.value, 1) : input.value} ${unit}`;
    setFill(input);
  }
  const chosen = selectedNotes().length + chosenElsewhere().length, transposing = kind === 'transpose', unit = hasPercussion() ? 'hit' : 'note';
  if (kind === 'tune') {
    const hits = scopeNotes(), clear = hits.filter(n => n.rings != null).length;
    $('#tuneHint').textContent = clear === hits.length ? 'Every hit here has a clear note.' : clear ? `${plural(clear, 'hit')} of ${hits.length} ${clear === 1 ? 'has' : 'have'} a clear note. The rest stay as they are.` : 'None of these hits has a clear note to tune.';
  }
  $('#toolsInfo').textContent = key ? 'Sets the scale and tuning for issues, snapping and Song key fixes.'
    : arranging ? 'Makes the take longer or shorter. Notes, fixes and chords move with it.'
    : direct ? 'Decides what counts as an issue in this session. Your audio and fixes stay the same.'
    : transposing ? `Moves everything in ${transposeRange().whole ? 'the whole recording' : rangeLabel(S.sel.a, S.sel.b)}. ${transposeRange().whole ? 'To move only a part, select it first.' : 'To move the whole recording, clear the selection first.'}`
    : `Applies to ${chosen ? chosenSummary() : `the whole take (${plural(scopeNotes().length, unit)})`}. ${chosenElsewhere().length ? 'It is saved on every track at once, and Undo takes it back.' : 'The result is a preview you can compare and undo.'}`;
  $('#toolsReset').textContent = key ? 'Use detected' : direct ? 'Use defaults' : 'Reset these settings';
  $('#toolsReset').hidden = arranging || transposing;
  $('#toolsApply').disabled = kind === 'tune' && !scopeNotes().some(n => n.rings != null);
  $('#keyCentsRow').hidden = $('#keyTemperament').value !== 'custom';
  if (arranging) showArrange();
  $('#toolsApply').textContent = direct ? 'Apply' : 'Preview';
}
$('#btnNoteTools').onclick = () => {
  if (!S.sess) return;
  const kind = $('#toolKind');
  const allowed = hasPitchAnalysis() ? [...kind.options].map(option => option.value).filter(value => !['tune', 'transpose'].includes(value)) : hasPercussion() ? ['level', 'quantize', 'tune', 'transpose', 'arrange'] : ['transpose', 'arrange'];
  for (const option of kind.options) option.hidden = option.disabled = !allowed.includes(option.value);
  if (!allowed.includes(kind.value)) kind.value = allowed[0];
  const { key } = S.sess;
  showKeyTools();
  for (const input of $$('[data-setting]')) input.value = S.sess.settings[input.dataset.setting];
  $('#quantGrid option[value=beats]').disabled = !S.beats;
  $('#quantGrid option[value=reference]').disabled = !S.sess.cover;
  offerTracks();
  if ($('#quantGrid').selectedOptions[0].disabled) $('#quantGrid').value = 'tempo';
  $('#keyTonic').value = key.tonic ?? 0;
  const steps = key.scale_pcs.map(pc => (pc - (key.tonic ?? 0) + 12) % 12).sort((a, b) => a - b);
  $('#keyScale').value = Object.keys(SCALE_STEPS).find(name => sameEditState(SCALE_STEPS[name], steps)) ?? 'custom';
  showScale(key.scale_pcs);
  $('#keyReference').value = (440 * 2 ** ((key.offset || 0) / 1200)).toFixed(1);
  showTranspose();
  updateTools();
  toolsDialog.showModal();
};
$('#toolsForm').oninput = $('#toolsForm').onchange = updateTools;
// Percussion and mixed recordings: one transpose fix per range, so opening it again starts from what it has.
function transposeRange() {
  const { sel, sess } = S, whole = !hasSelection() || S.noteSelection.size > 0 || sel.a <= 0.01 && sel.b >= sess.duration - 0.01;
  const [start, end] = whole ? [0, sess.duration] : [sel.a, sel.b];
  const now = applyPreview(S.edits, S.preview).find(e => e.method === 'transpose' && Math.abs(e.start - start) < 0.005 && Math.abs(e.end - end) < 0.005);
  return { whole, start, end, now };
}
function showTranspose() {
  const cents = transposeRange().now?.transpose ?? 0, steps = Math.round(cents / 100);
  $('#transposeSteps').value = steps;
  $('#transposeCents').value = Math.round(cents - 100 * steps);
}
async function applyTranspose() {
  const { start, end, now } = transposeRange(), transpose = clamp(100 * +$('#transposeSteps').value + +$('#transposeCents').value, -2400, 2400);
  if (transpose === (now?.transpose ?? 0)) return toast(transpose ? 'It is already moved that far.' : 'Choose how far to move it first.');
  if (!transpose) return removeEdit(now);
  ensureAudio();
  const { rating, skip, ...base } = now ?? { ...getKnobs(), strength: 1 };
  const edit = { ...base, id: now?.id ?? `transpose-${Math.round(start * 1000)}-${Math.round(end * 1000)}`, method: 'transpose', targets: {}, transpose, start, end };
  return showPreview(edit, applyPreview(S.preview, [edit]), { a: start, b: end });
}
const MACRO_KEYS = { level: ['gain_db'], quantize: ['dt_start', 'dt_end'], events: ['sibilant_db', 'breath_db'], vary: ['pitch', 'dt_start', 'dt_end'], harmony: ['pitch'], tune: ['pitch'] };
NAMES.forEach((name, i) => $('#tuneNote').append(new Option(`Its nearest ${name}`, i)));
async function setKey(body) {
  try {
    takeMusical(await api(`/api/session/${S.sess.sid}/key`, body));
    await rerender(S.edits, S.preview, 'Updating the fixes…');
    refreshAll();
    toast(`Working in ${S.sess.key.name}.`);
    refreshTracks();
  } catch (error) {
    toast('Could not change the scale. ' + error.message, 6000);
  }
}
$('#toolsForm').onsubmit = editorAction('note tool', async e => {
  e.preventDefault();
  const kind = $('#toolKind').value, notes = scopeNotes();
  if (kind === 'key') {
    const tonic = +$('#keyTonic').value, scale = $('#keyScale').value, hz = +$('#keyReference').value;
    const steps = $$('#keySteps .chip[aria-pressed=true]').map(chip => (+chip.dataset.pc - tonic + 12) % 12);
    if (!steps.length) return toast('Choose at least one note for the scale.');
    const temperament = $('#keyTemperament').value, cents = temperament === 'custom' ? readCents() : null;
    if (temperament === 'custom' && !cents) return toast('Write 12 numbers from -100 to 100, one for each step above the tonic.', 5000);
    const same = Math.abs(hz - 440 * 2 ** ((S.sess.key.offset || 0) / 1200)) < 0.06;
    toolsDialog.close();
    return setKey({ tonic, scale, steps: scale === 'custom' ? steps : null, reference_hz: same ? null : hz, temperament, cents, stretch: readOctaves(),
      at: $('#keyWhere').value === 'here' ? playheadT() : null });
  }
  if (kind === 'arrange') {
    toolsDialog.close();
    return applyArrange();
  }
  if (kind === 'transpose') {
    toolsDialog.close();
    return applyTranspose();
  }
  if (kind === 'detect') {
    toolsDialog.close();
    return saveSettings(Object.fromEntries($$('[data-setting]').map(input => [input.dataset.setting, +input.value])));
  }
  toolsDialog.close();
  const away = chosenElsewhere();
  if (!notes.length && !away.length) return toast('There are no notes to change.');
  if (kind === 'events') {
    const change = { sibilant_db: +$('#eventSibilant').value, breath_db: +$('#eventBreath').value };
    return shapeAll([...notes, ...away], change);
  }
  try {
    const macro = {
      kind, ids: notes.map(n => n.i), note: $('#tuneNote').value === '' ? null : +$('#tuneNote').value, quiet: +$('#levelQuiet').value, loud: +$('#levelLoud').value,
      strength: +$('#quantStrength').value, grid: $('#quantGrid').value, division: +$('#quantDivision').value,
      tempo: +$('#quantTempo').value || 120, first_beat: +$('#quantFirst').value || 0, cents: +$('#varyCents').value, ms: +$('#varyMs').value,
      track: kind === 'harmony' ? $('#harmonyTrack').value : kind === 'quantize' && $('#quantGrid').value === 'track' ? $('#quantTrack').value : null, steps: +$('#harmonySteps').value,
      edits: ['harmony', 'vary'].includes(kind) ? applyPreview(S.edits, kept(S.preview)).map(wire) : [],
    };
    if (S.busy || joining) return;
    if (away.length) busy(true, 'Updating the tracks…');              // no gap before the other tracks change
    let shapes = {};
    try {
      if (notes.length && macro.track !== S.sess.sid) ({ shapes } = await api(`/api/session/${S.sess.sid}/macro`, macro));
    } finally {
      if (away.length) busy(false);
    }
    if (away.length) return await acrossTracks(away, { macro: { ...macro, edits: [] } }, Object.keys(shapes).length ? () => applyShapes(shapes) : null);
    if (!Object.keys(shapes).length) return toast(kind === 'level' ? 'Select at least two notes to level them.' : kind === 'harmony' ? 'No notes sound together with that track.' : kind === 'tune' ? 'None of these hits has a clear note to tune.' : 'No notes are close enough to the grid.');
    return await applyShapes(shapes);
  } catch (error) {
    toast(error.message, 6000);
  }
});
$('#toolsReset').onclick = editorAction('reset note tool', () => {
  const kind = $('#toolKind').value;
  toolsDialog.close();
  if (kind === 'key') return setKey({ reset: true });
  if (kind === 'detect') return saveSettings({});
  if (!shapeEdit() && !chosenElsewhere().length) return;
  const change = Object.fromEntries(MACRO_KEYS[kind].map(key => [key, SHAPE_DEFAULT[key]]));
  return shapeAll([...(shapeEdit() ? scopeNotes() : []), ...chosenElsewhere()], change);
});

// ------------------------------------------------------------------ MIDI
async function exportMidi(tempoOnly = false) {
  if (!S.sess) return;
  try {
    const { download } = await api(`/api/session/${S.sess.sid}/midi`, { edits: S.edits.map(wire), tempo_only: tempoOnly });
    const link = el('a');
    link.href = download;
    link.download = decodeURIComponent(download.split('/').pop());
    link.click();
    toast(tempoOnly ? 'Tempo map exported.' : 'Notes exported as MIDI.', 3200, 'success');
  } catch (error) {
    toast('Could not export the MIDI file. ' + error.message, 6000);
  }
}
$('#btnMidi').onclick = () => exportMidi();

// ------------------------------------------------------------------ scale-aware roll and scrubbing
const scaleRows = () => S.layers.scale && S.sess.key.scale_pcs?.length < 12 ? S.sess.key.scale_pcs : null;
const rollOffset = () => S.layers.scale ? S.sess.key.offset || 0 : 0;        // rows follow the session tuning
const pitchRow = (midi, key) => midi * 100 + rollOffset() + (S.layers.scale ? pitchStretch(midi, key.stretch) : 0);
const pitchRowBounds = (midi, key) => {
  const centre = pitchRow(midi, key);
  return [cy((pitchRow(midi + 1, key) + centre) / 2), cy((pitchRow(midi - 1, key) + centre) / 2)];
};
function pitchRowAt(cents, key) {
  const midi = Math.round((cents - rollOffset()) / 100);
  return [midi - 1, midi, midi + 1].reduce((a, b) => Math.abs(pitchRow(a, key) - cents) <= Math.abs(pitchRow(b, key) - cents) ? a : b, midi);
}
let scrubbedAt = 0;
function scrubTo(t) {
  S.playhead = clamp(t, 0, S.sess.duration);
  draw();
  ensureAudio();
  const now = S.ac.currentTime, src = sourceReady(S.lastSource) ? S.lastSource : 'take', buf = S.bufs[src];
  if (now - scrubbedAt < 0.045 || !buf) return;
  scrubbedAt = now;
  const node = S.ac.createBufferSource(), gain = S.ac.createGain(), length = 0.09;
  node.buffer = buf;
  gain.gain.setValueAtTime(0, now);
  gain.gain.linearRampToValueAtTime(0.9, now + 0.015);
  gain.gain.setValueAtTime(0.9, now + length - 0.02);
  gain.gain.linearRampToValueAtTime(0, now + length);
  node.connect(gain).connect(S.ac.destination);
  node.start(now, clamp(src === 'orig' ? mapT(S.playhead) : S.playhead, 0, Math.max(0, buf.duration - length)), length);
}

// ------------------------------------------------------------------ copy, paste, duplicate
// Pasted parts live in one edit. Each points at the stretch it was copied from, so later fixes there carry over.
const pasteEdit = () => S.preview.find(e => e.method === 'paste') ?? S.edits.find(e => e.method === 'paste');
const clipNotes = clip => S.sess.notes.filter(n => isSourceNote(n) && (n.start + n.end) / 2 >= clip.start && (n.start + n.end) / 2 < clip.end);
function copyNotes() {
  const all = S.sess.notes, runs = [];
  all.forEach((n, k) => {
    if (!S.noteSelection.has(n.i)) return;
    if (runs.at(-1)?.at(-1) === k - 1) runs.at(-1).push(k); else runs.push([k]);
  });
  if (!runs.length) return null;
  const parts = runs.map(run => {
    const first = all[run[0]], last = all[run.at(-1)], before = all[run[0] - 1], after = all[run.at(-1) + 1];
    return {
      start: Math.max(0, before?.end ?? 0, first.start - 0.08), onset: first.start, stop: last.end,       // take the lead-in consonant along
      end: Math.min(S.sess.duration, after?.start ?? S.sess.duration, last.end + 0.06),
    };
  });
  return { onset: parts[0].onset, stop: parts.at(-1).stop, parts: parts.map(p => ({ start: Math.min(p.start, p.onset), end: Math.max(p.end, p.stop) })) };
}
async function applyClips(clips, focus) {
  const existing = pasteEdit();
  S.clipFocus = focus ?? null;
  if (!clips.length) { if (existing) await removeEdit(existing); return; }
  ensureAudio();
  const { rating, skip, ...base } = existing ?? { ...getKnobs(), strength: 1 };
  const spans = clips.map(c => [c.at, Math.min(S.sess.duration, c.at + c.end - c.start)]);
  const edit = { ...base, id: 'note-paste', method: 'paste', targets: {}, clips, start: Math.min(...spans.map(s => s[0])), end: Math.max(...spans.map(s => s[1])) };
  const heard = clips.findIndex(c => c.id === focus), [a, b] = spans[heard] ?? [edit.start, edit.end];
  await showPreview(edit, applyPreview(S.preview, [edit]), { a: Math.max(0, a - 0.4), b: Math.min(S.sess.duration, b + 0.4) });
}
function pasteAt(copied, onset) {
  const shift = onset - copied.onset;
  const clips = copied.parts.map(p => ({ id: 'c' + crypto.randomUUID().slice(0, 8), start: +p.start.toFixed(4), end: +p.end.toFixed(4), at: +(p.start + shift).toFixed(4), pitch: 0 }))
    .map(c => c.at < 0 ? { ...c, start: +(c.start - c.at).toFixed(4), at: 0 } : c)
    .filter(c => c.end - c.start > 0.03 && c.at < S.sess.duration - 0.03);
  if (!clips.length) return toast('There is no room after this point in the take.');
  return applyClips([...(pasteEdit()?.clips ?? []), ...clips], clips.at(-1).id);
}
const copySelected = () => {
  const copied = copyNotes();
  if (!copied) return toast('Select a note to copy first.');
  S.clipboard = copied;
  updateGuide();
  toast(chosenElsewhere().length ? `Copied the notes on ${activeTrack().name}. Open another track to copy its notes.` : 'Copied. Move the playhead and paste.', 3600);
};
const pasteNotes = editorAction('paste notes', () => {
  if (!S.clipboard) return toast('Copy some notes first.');
  return pasteAt(S.clipboard, snapBeat(playheadT(), false));
});
const duplicateNotes = editorAction('duplicate notes', () => {
  const copied = copyNotes();
  return copied ? pasteAt(copied, copied.stop) : toast('Select a note to duplicate first.');
});
const removeClip = id => applyClips((pasteEdit()?.clips ?? []).filter(c => c.id !== id));
$('#btnCopyNotes').onclick = copySelected;
$('#btnPasteNotes').onclick = pasteNotes;
$('#btnDuplicateNotes').onclick = duplicateNotes;
function noteClipboardKey(event) {
  const run = { c: copySelected, v: pasteNotes, d: duplicateNotes }[event.key.toLowerCase()];
  if (!run || !isNoteTool() || (event.key.toLowerCase() === 'c' && (!S.noteSelection.size || String(getSelection())))) return false;
  event.preventDefault();
  if (!event.repeat) run();
  return true;
}
function clipBlocks(clip) {
  return clipNotes(clip).map(n => ({ x0: tx(clip.at + n.start - clip.start), x1: tx(clip.at + n.end - clip.start), y: hasPercussion() ? noteY(n) : cy(displayedNotePitch(n) + clip.pitch) }));
}
function drawClips() {
  const rh = hasPercussion() ? 23 : rowH();
  for (const clip of pasteEdit()?.clips ?? []) {
    span(clip.at, clip.at + clip.end - clip.start, 'rgba(94,224,214,.08)');
    for (const { x0, x1, y } of clipBlocks(clip)) {
      if (x1 < GUT || x0 > W) continue;
      g.fillStyle = 'rgba(94,224,214,.6)';
      noteBlock(x0 + 1, y - rh * 0.35, Math.max(2, x1 - x0 - 2), rh * 0.7); g.fill();
      if (clip.id === S.clipFocus) { g.strokeStyle = '#e1edff'; g.lineWidth = 1.5; g.strokeRect(x0 + 1, y - rh * 0.38, Math.max(2, x1 - x0 - 2), rh * 0.76); }
    }
  }
}
function clipAt(x, y) {
  if (!isNoteTool() || !inRoll(y) || x < GUT) return null;
  const reach = hasPercussion() ? 9 : Math.max(5, rowH() * 0.4);
  return (pasteEdit()?.clips ?? []).findLast(clip => clipBlocks(clip).some(b => x >= b.x0 - 2 && x <= b.x1 + 2 && Math.abs(y - b.y) <= reach)) ?? null;
}
// The first few pixels decide between moving in time and transposing.
function dragClip(e, x, y) {
  const dx = x - drag.x0, dy = drag.y0 - y;
  if (!drag.axis && Math.max(Math.abs(dx), Math.abs(dy)) <= 3) return;
  drag.axis ??= !hasPitchAnalysis() || Math.abs(dx) >= Math.abs(dy) ? 'time' : 'pitch';
  if (drag.axis === 'time') drag.clip.at = clamp(snapBeat(drag.at + dx / S.view.pps, e.shiftKey), 0, S.sess.duration - 0.05);
  else {
    const cents = dy / rowH() * 100;
    drag.clip.pitch = clamp(drag.pitch + (e.shiftKey ? Math.round(cents) : Math.round(cents / 100) * 100), -2400, 2400);
  }
  draw();
  hover(e.clientX, e.clientY, drag.axis === 'time' ? `Starts at ${fmt(drag.clip.at)}` : `${signed(drag.clip.pitch)}¢`);
}
function finishClip(d, e) {
  const { at, pitch } = d.clip;
  Object.assign(d.clip, { at: d.at, pitch: d.pitch });              // the stored edit changes only through a render
  if (e.type !== 'pointerup' || (at === d.at && pitch === d.pitch)) { draw(); return; }
  return applyClips(pasteEdit().clips.map(c => c.id === d.clip.id ? { ...c, at, pitch } : c), d.clip.id);
}
