// Editing notes across every track of the song. Loaded last. Other tracks' notes join the same selection as this
// track's, under ids of the form "track/note", so selecting, dragging and the note tools treat them alike.
'use strict';

const togetherOn = () => S.together && !!S.project;
function toggleTogether(on = !S.together) {
  if (on && !S.project) return toast('Add another track first.');
  S.together = on;
  if (on && !S.layers.tracks) $('[data-layer=tracks]').click();
  if (on && !S.hearAll) toggleTracks(true);
  if (!on) S.noteSelection = new Set([...S.noteSelection].filter(i => typeof i !== 'string'));
  if (on && S.tool !== 'notes') setTool('notes');
  setRange();
  showTrackBar();
  updateSel();
  draw();
  toast(on ? 'You can now select and edit notes on every track. Those edits are saved right away.' : 'Editing this track only.', on ? 4200 : 1800);
}
// Another track's notes, as they sound now, in the shape the editor's own notes have.
function foreignNotes() {
  if (!togetherOn()) return [];
  return otherTracks().flatMap(track => {
    const info = S.others.get(track.sid);
    if (!info) return [];
    return info.editable ??= info.notes.filter(n => n.i != null).map(n => ({
      ...n, i: `${track.sid}/${n.i}`, own: n.i, sid: track.sid, centre: n.cents, flags: [], shape: n.shape ?? {}, edited: !!n.shape,
    }));
  });
}
const everyNote = () => [...S.sess.notes, ...foreignNotes()];
const chosenElsewhere = () => S.noteSelection.size ? foreignNotes().filter(n => S.noteSelection.has(n.i)) : [];
function chosenSummary() {
  const away = chosenElsewhere(), tracks = new Set(away.map(n => n.sid)).size + (selectedNotes().length ? 1 : 0);
  return plural(S.noteSelection.size, hasPercussion() && !away.length ? 'hit' : 'note') + (tracks > 1 ? ` on ${tracks} tracks` : '');
}

// Change the other tracks on the server, then this one with its usual tools, as one step to undo.
let elsewhereDone = null;                    // what rememberEdit attaches to the step
let joining = false;                         // a change across tracks takes several requests; nothing may start in between
async function acrossTracks(notes, change, own) {
  if (!notes.length) return own?.();
  if (S.busy || joining) return draw();
  joining = true;
  try { await changeTracks(notes, change, own); } finally { joining = false; }
}
async function changeTracks(notes, change, own) {
  if (S.preview.length) { draw(); return toast('Accept or discard the preview first, then edit several tracks at once.', 4600); }
  const tracks = {}, before = editorSnapshot(), sess = S.sess;
  for (const n of notes) (tracks[n.sid] ??= []).push(n.own);
  ensureAudio();
  stop();
  busy(true, 'Updating the tracks…');
  let done;
  try {
    done = await api(`/api/session/${sess.sid}/together`, { tracks, ...change });
    await refreshTracks();
  } catch (error) {
    if (done) await api(`/api/session/${sess.sid}/together/undo`, done).catch(() => {});
    toast(error.message, 6000);
    draw();
    return;
  } finally {
    busy(false);
  }
  const touched = Object.keys(done.tracks);
  if (own) {
    try {
      await own();
      if (!S.preview.length) throw new Error('Could not apply the change to this track.');
      const accepted = applyPreview(S.edits, S.preview).filter(edit => edit.method !== 'notes' || Object.keys(edit.shapes).length);
      await saveAccepted(accepted);
      Object.assign(S, { edits: accepted, preview: [], exported: false, sel: null, selItem: null, editingId: null });
      endReview();
    } catch (error) {
      let message = error.message;
      if (touched.length) {
        try { await api(`/api/session/${sess.sid}/together/undo`, done); }
        catch (rollback) { message += ' Could not restore the other tracks. ' + rollback.message; }
      }
      if (S.preview.length) await renderEdits(S.edits, []);
      S.manual = before.edits.manual;
      toast(message, 6000);
      refreshTracks();
      refreshAll();
      return;
    }
  }
  for (const sid of touched) shelvedUndo.delete(sid);          // its older steps would drop this change
  if (touched.length) elsewhereDone = done;
  if (!own) hearAround(notes);
  refreshAll();
  const count = Object.values(tracks).flat().length + selectedNotes().length;
  toast(touched.length || own ? `Changed ${plural(touched.length + (own ? 1 : 0), 'track')}${count > 1 ? ` (${chosenSummary()})` : ''}. Undo takes it back everywhere.` : 'Nothing there needed changing.', 3200, touched.length || own ? 'success' : undefined);
}
function hearAround(notes) {
  if (!S.hearAll) return;
  const a = Math.max(0, Math.min(...notes.map(n => n.start)) - 0.3), b = Math.min(S.sess.duration, Math.max(...notes.map(n => n.end)) + 0.3);
  if (b - a > 0.05) play(S.bufs.render && S.edits.length ? 'render' : 'take', a, b);
}
async function undoElsewhere(done) {
  await api(`/api/session/${S.sess.sid}/together/undo`, done);
  for (const sid of Object.keys(done.tracks)) shelvedUndo.delete(sid);
  await refreshTracks();
}
const sameForAll = (notes, by) => {
  const out = {};
  for (const n of notes) (out[n.sid] ??= {})[n.own] = typeof by === 'function' ? by(n) : by;
  return { by: out };
};
function moveTogether(notes, by) {
  const away = notes.filter(n => n.sid), own = notes.filter(n => !n.sid);
  const delta = typeof by === 'function' ? by : () => by;
  const amount = clamp(shapeEdit()?.strength ?? 1, 0, 1);
  if (own.length && !amount) { draw(); return toast('Raise the note shape strength above zero first.'); }
  return acrossTracks(away, sameForAll(away, delta), own.length ? () => {
    return applyShapes(Object.fromEntries(own.map(note => {
      const shape = shapeOf(note);
      const changes = Object.fromEntries(Object.entries(delta(note)).map(([key, value]) => [key, +(shape[key] + value / amount).toFixed(4)]));
      return [note.i, changes];
    })));
  } : null);
}
