// Longer, shorter and re-timed takes. Loaded last. The server moves the notes and fixes; the editor reloads the take.
'use strict';

// Reloading a session puts the editor back to its defaults. This remembers what you were looking at.
function keepPlace() {
  const view = { ...S.view }, playhead = playheadT(), { tool } = S, backing = S.backing.on, click = S.click.on, chords = S.song.guide;
  return () => {
    S.view = view;
    S.playhead = clamp(playhead, 0, S.sess.duration);
    S.backing.on = backing && !!S.backing.buf;
    S.click.on = click && !!S.beats;
    S.song.guide = chords && !!S.sess.song.chords.length;
    setTool(tool);
    updateBacking();
    syncScroll();
    updateUndoButton();
    draw();
  };
}
async function reloadArranged(d) {
  const back = keepPlace(), steps = [...undoHistory], hidden = S.hiddenFlags, knobs = getKnobs(), method = getMethod(), files = S.loaded;
  Object.assign(S.backing, { buf: null, name: null, file: null });
  await loadSession(d, files);
  S.hiddenFlags = hidden;
  setKnobs(knobs);
  setMethod(method);
  undoHistory.push(...steps.map(step => ({ ...step, before: { ...step.before, session: S.sess } })));
  back();
  refreshAll();
}
async function arrangeTake(body, label, message) {
  if (S.busy) return false;
  if (S.preview.length) { toast('Keep or discard the preview first, then change the length.', 4200); return false; }
  if (S.curves.length || S.timings.length) { toast('Preview or clear the lines and timing pins you are placing first.', 4200); return false; }
  const before = editorSnapshot(), was = S.sess.duration, marks = S.marks;
  ensureAudio();
  stop();
  busy(true, message);
  try {
    const d = await api(`/api/session/${S.sess.sid}/arrange`, { ...body, edits: S.edits.map(wire), protected: S.protected });
    await reloadArranged(d);
    const grown = d.duration - was, moved = t => clamp(body.kind === 'fit' ? t * d.duration / was : body.kind !== 'room' && t >= body.at ? Math.max(body.at, t + grown) : t, 0, d.duration);
    S.marks = marks.map(m => ({ ...m, start: moved(m.start), end: moved(m.end) }));
    undoHistory.push({ before: { ...before, session: S.sess }, label });
    if (undoHistory.length > 50) undoHistory.shift();
    refreshAll();
    updateUndoButton();
    return true;
  } catch (error) {
    toast(error.message, 6000);
    return false;
  } finally {
    busy(false);
  }
}
async function undoArrange() {
  busy(true, 'Undoing…');
  try {
    stop();
    await reloadArranged(await api(`/api/session/${S.sess.sid}/arrange/undo`, {}));
  } finally {
    busy(false);
  }
}

// ------------------------------------------------------------------ Note tools: Length and arrangement
const arrangeAmount = () => ({ [$('#arrangeUnit').value === 'seconds' ? 'seconds' : 'beats']: +$('#arrangeAmount').value * ($('#arrangeUnit').value === 'bars' ? S.sess.song.meter : 1) });
function showArrange() {
  const kind = $('#arrangeKind').value, timed = !!S.sess.song.grid;
  for (const unit of ['bars', 'beats']) $(`#arrangeUnit option[value=${unit}]`).disabled = !timed;
  if (!timed) $('#arrangeUnit').value = 'seconds';
  $('#arrangeAmountRow').hidden = kind === 'remove';
  $('#arrangeAmount').disabled = kind === 'remove';
  $('#arrangeScopeRow').hidden = !S.project;
  $('#arrangeHint').textContent = {
    insert: `Silence goes in at ${fmt(playheadT())} and everything after it moves later. A note under the playhead is kept whole.`,
    remove: hasSelection() ? `${rangeLabel(S.sel.a, S.sel.b)} is taken out and everything after it moves earlier.` : 'Select the part to take out in the editor first.',
    room: 'Silence after the last note, so there is somewhere to paste or move notes to.',
  }[kind] + (S.backing.buf && kind !== 'room' ? ' The backing track stays as it is.' : '');
}
function applyArrange() {
  const kind = $('#arrangeKind').value, track_only = !!S.project && $('#arrangeScope').value === 'track';
  if (kind === 'remove' && !hasSelection()) return toast('Select the part to take out first.');
  const body = kind === 'remove' ? { kind, at: S.sel.a, end: S.sel.b, track_only } : { kind, ...(kind === 'insert' && { at: playheadT() }), ...arrangeAmount(), track_only };
  const was = S.sess.duration;
  return arrangeTake(body, { insert: 'added time', remove: 'removed time', room: 'added room' }[kind], 'Moving everything along…')
    .then(done => done && toast(`The take is now ${fmtClock(S.sess.duration)}, ${Math.abs(S.sess.duration - was).toFixed(2)} s ${S.sess.duration > was ? 'longer' : 'shorter'}.`, 3600, 'success'));
}
$('#arrangeKind').onchange = $('#arrangeUnit').onchange = showArrange;

// ------------------------------------------------------------------ Song setup: stretch the vocals to a new tempo
const tempoPlan = song => JSON.stringify([+song.tempo, song.changes]);
function showStretch() {
  let changed = false;
  try { changed = $('#songSource').value === 'tempo' && !!S.sess.song.grid && (S.sess.song.source !== 'tempo' || tempoPlan(songFields()) !== tempoPlan(S.sess.song)); } catch (e) { /* half-typed */ }
  $('#songStretchRow').hidden = !changed;
  if (!changed) $('#songStretch').checked = false;
}
$('#songForm').addEventListener('input', showStretch);
$('#songSource').addEventListener('change', showStretch);
$('#btnSong').addEventListener('click', () => { $('#songStretch').checked = false; showStretch(); });
