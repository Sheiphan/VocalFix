// Several vocal tracks of one song. Loaded after song.js. Each track is a session; one is open for editing at a time.
'use strict';

const TRACK_COLORS = ['#7bdfff', '#ffb86b', '#c79bff', '#b8e07a', '#ff8fd0', '#ffe36b'];
const tracksDialog = $('#tracksDialog');
const trackColor = sid => TRACK_COLORS[Math.max(0, S.project?.tracks.findIndex(t => t.sid === sid) ?? 0) % TRACK_COLORS.length];
const activeTrack = () => S.project?.tracks.find(t => t.sid === S.sess.sid);
const otherTracks = () => S.project?.tracks.filter(t => t.sid !== S.sess.sid) ?? [];
const tracksStatus = (message = '') => { $('#tracksStatus').textContent = message; };

// ------------------------------------------------------------------ playback: every track in sync, through the mixer
const isAudible = track => S.project.tracks.some(t => t.solo) ? track.solo : !track.mute;
const mixing = () => !!S.project && S.hearAll;
function mixNodes(track, destination = S.ac.destination) {
  const input = S.ac.createGain(), pan = S.ac.createStereoPanner();
  const set = (now = 0) => {
    const level = isAudible(track) ? 10 ** (track.gain_db / 20) * Math.SQRT2 : 0;       // equal power, full level in the middle
    if (now) { input.gain.setTargetAtTime(level, now, 0.02); pan.pan.setTargetAtTime(track.pan, now, 0.02); } else { input.gain.value = level; pan.pan.value = track.pan; }
  };
  set();
  input.connect(pan).connect(destination);
  return { input, set, sid: track.sid };
}
const trackOutput = src => mixing() && src !== 'orig' ? mixNodes(activeTrack()) : null;
function startTracks(p, when) {
  if (!mixing() || p.src === 'orig') return [];
  return otherTracks().flatMap(track => {
    const buffer = S.others.get(track.sid)?.buf;
    if (!buffer) return [];
    const end = Math.min(p.tb, buffer.duration), node = S.ac.createBufferSource(), nodes = mixNodes(track);
    if (end - p.ta < 0.01) return [];
    node.buffer = buffer;
    node.connect(nodes.input);
    if (p.loop) { node.loop = true; node.loopStart = p.ta; node.loopEnd = p.tb; node.start(when, p.os); }
    else if (p.os < end) node.start(when, p.os, end - p.os);
    else return [];
    return [{ node, ...nodes }];
  });
}
function stopTracks(p) { for (const { node } of p.tracks ?? []) { try { node.stop(); } catch (e) {} } }
// Short tracks are filled with silence to the length of the open one, so loops stay together.
function padded(buffer) {
  const length = Math.ceil(S.sess.duration * buffer.sampleRate);
  if (buffer.length >= length) return buffer;
  const out = S.ac.createBuffer(buffer.numberOfChannels, length, buffer.sampleRate);
  for (let c = 0; c < buffer.numberOfChannels; c++) out.getChannelData(c).set(buffer.getChannelData(c));
  return out;
}
function toggleTracks(on = !S.hearAll) {
  if (!S.project) return toast('Add another track first.');
  S.hearAll = on;
  localStorage.setItem('vf_hear_tracks', on ? '1' : '0');
  showTrackBar();
  restartPlayback();
}

// ------------------------------------------------------------------ the other tracks' notes and audio
let trackLoad = 0;
async function refreshTracks() {
  const load = ++trackLoad, sess = S.sess;
  for (const track of otherTracks()) {
    try {
      const info = await api(`/api/session/${sess.sid}/tracks/${track.sid}`), known = S.others.get(track.sid);
      if (load !== trackLoad || S.sess !== sess) return;
      const raw = known?.version === info.version ? known.raw : await loadBuf(info.url);
      if (load !== trackLoad || S.sess !== sess) return;
      S.others.set(track.sid, { ...info, raw, buf: padded(raw) });
      if (S.together && !drag) setRange();
      if (raw !== known?.raw && mixing()) restartPlayback();
    } catch (error) {
      if (load === trackLoad && S.sess === sess) toast(`Could not load ${track.name}. ${error.message}`, 6000);
    }
    showTrackBar();
    draw();
  }
}
function drawOtherTracks() {
  const rh = rowH(), top = rollTop(), bot = rollBot();
  const live = togetherOn(), moving = drag?.kind === 'note' ? drag : null;
  for (const track of otherTracks()) {
    const info = S.others.get(track.sid);
    if (!info) continue;
    g.save();
    g.globalAlpha = isAudible(track) ? 1 : 0.4;
    g.fillStyle = trackColor(track.sid) + (live ? '4d' : '26');
    g.strokeStyle = trackColor(track.sid) + '90';
    g.lineWidth = 1;
    for (const n of info.notes) {
      const x0 = tx(n.start), x1 = tx(n.end), y = cy(n.cents);
      if (x1 < GUT || x0 > W || y < top || y > bot) continue;
      noteBlock(x0 + 1, y - rh * 0.3, Math.max(2, x1 - x0 - 2), rh * 0.6); g.fill(); g.stroke();
    }
    for (const n of live ? foreignNotes() : []) {                 // chosen notes, and where a drag is taking them
      const dragged = moving?.notes.has(n);
      if (n.sid !== track.sid || !(dragged || S.noteSelection.has(n.i))) continue;
      const [a, b] = noteSpan(n), x0 = tx(a), x1 = tx(b), y = cy(n.centre + (dragged && moving.pitch != null ? moving.pitch - moving.c0 : 0));
      if (x1 < GUT || x0 > W) continue;
      if (dragged) { g.fillStyle = trackColor(track.sid) + 'b0'; noteBlock(x0 + 1, y - rh * 0.35, Math.max(2, x1 - x0 - 2), rh * 0.7); g.fill(); }
      g.strokeStyle = '#e1edff'; g.lineWidth = 1.5; g.strokeRect(x0 + 1, y - rh * 0.38, Math.max(2, x1 - x0 - 2), rh * 0.76); g.lineWidth = 1; g.strokeStyle = trackColor(track.sid) + '90';
    }
    g.restore();
  }
}

// ------------------------------------------------------------------ opening a track
const shelvedUndo = new Map();              // each track keeps its own undo steps while you work on another
const sharedState = d => JSON.stringify([d.arranged, d.key, { ...d.song, grid: null, found_tempo: null }]);
function tracksLoaded(d) {
  S.project = d.project ?? null;
  if (!S.project) { S.others.clear(); S.together = false; }
  $('#btnTracks').hidden = false;
  showTrackBar();
  refreshTracks();
}
async function openTrack(sid) {
  if (sid === S.sess.sid) return true;
  if (S.busy || (S.preview.length && !window.confirm('Discard the current preview and open the other track?'))) return false;
  const back = keepPlace();
  shelvedUndo.set(S.sess.sid, { steps: [...undoHistory], shared: sharedState(S.sess) });
  tracksDialog.close();
  stop();
  busy(true, 'Opening the track…');
  try {
    const d = await api(`/api/sessions/${sid}/open`, {});
    Object.assign(S.backing, { buf: null, name: null, file: null, on: false });
    await loadSession(d);
    // Steps made before the key, tempo or chords changed on another track would undo that change too, so they go.
    const shelf = shelvedUndo.get(sid);
    if (shelf?.shared === sharedState(d)) undoHistory.push(...shelf.steps.map(step => ({ ...step, before: { ...step.before, session: S.sess } })));
    back();
    return true;
  } catch (error) {
    toast('Could not open the track. ' + error.message, 6000);
    return false;
  } finally {
    busy(false);
  }
}
function showTrackBar() {
  const bar = $('#trackBar'), wasHidden = bar.hidden;
  bar.hidden = !S.project;
  $('#legendTracks').hidden = !S.project;
  $('#btnTracks span').textContent = S.project ? 'Tracks' : 'Add track';
  if (S.project) {
    const chips = S.project.tracks.map(track => {
      const active = track.sid === S.sess.sid, chip = el('button', 'track-chip' + (active ? ' active' : '') + (isAudible(track) ? '' : ' silent'), track.name);
      chip.type = 'button';
      chip.style.setProperty('--track', trackColor(track.sid));
      chip.setAttribute('aria-pressed', active);
      chip.title = active ? 'You are editing this track' : S.others.has(track.sid) ? 'Edit this track' : 'Loading this track…';
      if (!active && !S.others.has(track.sid)) chip.append(' …');
      chip.onclick = () => openTrack(track.sid);
      return chip;
    });
    const hear = el('button', 'btn sm ghost', S.hearAll ? 'Hearing all tracks' : 'Hearing this track only');
    hear.type = 'button';
    hear.title = `Hear all tracks, or only this one (${keyFor('v')})`;
    hear.setAttribute('aria-pressed', S.hearAll);
    hear.onclick = () => toggleTracks();
    const all = el('button', 'btn sm ghost', 'Edit all tracks');
    all.type = 'button';
    all.title = `Select and edit notes on every track at once (${keyFor('Shift+e')})`;
    all.setAttribute('aria-pressed', S.together);
    all.onclick = () => toggleTogether();
    bar.replaceChildren(...chips, all, hear);
  }
  if (wasHidden !== bar.hidden) resize();
}

// ------------------------------------------------------------------ mixer
let mixTimer = 0;
function mixChanged(save = true) {
  const now = S.ac?.currentTime;
  if (S.play) for (const part of [S.play.output, ...S.play.tracks ?? []]) part?.set(now);
  showTrackBar();
  draw();
  clearTimeout(mixTimer);
  if (save) mixTimer = setTimeout(saveMix, 300);
}
async function saveMix(tracks = S.project.tracks) {
  clearTimeout(mixTimer);
  try { return await api(`/api/session/${S.sess.sid}/mix`, { tracks }); } catch (error) { toast('Could not save the mix. ' + error.message, 6000); throw error; }
}
function showMixer() {
  $('#tracksExport').hidden = !S.project;
  $('#tracksBacking').disabled = !S.backing.buf;
  $('#mixer').replaceChildren(...(S.project?.tracks ?? []).map((track, index) => {
    const row = el('div', 'mix-row'), name = el('input'), label = text => `${text} for ${track.name}`;
    row.style.setProperty('--track', trackColor(track.sid));
    Object.assign(name, { value: track.name, maxLength: 60 });
    name.setAttribute('aria-label', label('Name'));
    name.onchange = () => { track.name = name.value.trim() || track.name; name.value = track.name; mixChanged(); };
    const slider = (key, min, max, step, show) => {
      const wrap = el('label', 'mix-slider'), input = el('input'), out = el('output', null, show(track[key]));
      Object.assign(input, { type: 'range', min, max, step, value: track[key] });
      input.setAttribute('aria-label', label(key === 'pan' ? 'Pan' : 'Volume'));
      input.oninput = () => { track[key] = +input.value; out.textContent = show(track[key]); setFill(input); mixChanged(); };
      input.ondblclick = () => { input.value = 0; input.oninput(); };
      setFill(input);
      wrap.append(input, out);
      return wrap;
    };
    const toggle = (key, text, title) => {
      const button = el('button', 'btn sm mix-toggle', text);
      button.type = 'button';
      button.title = title;
      button.setAttribute('aria-label', label(title));
      button.setAttribute('aria-pressed', track[key]);
      button.onclick = () => { track[key] = !track[key]; button.setAttribute('aria-pressed', track[key]); mixChanged(); };
      return button;
    };
    const leave = el('button', 'btn sm ghost', 'Remove');
    leave.type = 'button';
    leave.title = 'Take this track out of the song. It stays in Sessions with its fixes.';
    leave.onclick = () => removeTrack(track);
    leave.disabled = index === 0;
    row.append(name, slider('gain_db', -30, 6, 0.5, v => signed(v, 1) + ' dB'), slider('pan', -1, 1, 0.05, v => !v ? 'Centre' : `${v < 0 ? 'L' : 'R'} ${Math.round(Math.abs(v) * 100)}`),
      toggle('mute', 'M', 'Mute'), toggle('solo', 'S', 'Solo'), leave);
    return row;
  }));
}
async function removeTrack(track) {
  if (!window.confirm(`Take ${track.name} out of this song? It stays in Sessions with its fixes.`)) return;
  const lead = S.project.tracks[0];
  if (track.sid === S.sess.sid && !await openTrack(lead.sid)) return;
  ++trackLoad;                              // stop waiting for the track that is leaving
  try {
    S.project = await saveMix(S.project.tracks.filter(t => t.sid !== track.sid));
    S.others.delete(track.sid);
    stop();
    showTrackBar();
    showMixer();
    draw();
    refreshTracks();
  } catch (error) { /* saveMix has already said why */ }
}

// ------------------------------------------------------------------ adding tracks
for (const option of $('#harmonySteps').options) if (option.value !== '0') $('#trackCopy').append(new Option(option.text, option.value));
$('#btnTracks').onclick = () => { if (!S.sess) return; tracksStatus(); $('#trackName').value = 'Double'; showMixer(); tracksDialog.showModal(); };
$('#trackFile').onclick = () => $('#fileTrack').click();
$('#fileTrack').onchange = event => { const file = event.target.files[0]; event.target.value = ''; if (file) addTrack(file, $('#trackLineUp').checked); };
$('#trackRecord').onclick = () => { tracksDialog.close(); openRecorder(true); };
async function addTrack(file, lineUp, name = $('#trackName').value.trim() || 'Track') {
  if (S.preview.length && !window.confirm('Discard the current preview and add a track?')) return false;
  const form = new FormData();
  form.append('name', name);
  form.append('line_up', lineUp);
  if (file) form.append('take', file);
  tracksDialog.close();
  stop();
  busy(true, file ? 'Analysing the new track…' : 'Copying the track…');
  let added;
  try {
    clearTimeout(mixTimer);
    if (S.project) await saveMix();
    added = await api(`/api/session/${S.sess.sid}/tracks`, form, true);
  } catch (error) {
    toast('Could not add the track. ' + error.message, 7000);
    return false;
  } finally {
    busy(false);
  }
  S.project = added.project;
  S.preview = [];
  if (!await openTrack(added.sid)) return false;
  toast(added.note ?? `${name} added.`, added.note ? 6000 : 2600, 'success');
  return true;
}
$('#trackHarmony').onclick = async () => {
  const lead = S.sess.sid, steps = +$('#trackCopy').value;
  if (!await addTrack(null, false, $('#trackCopy').selectedOptions[0].text.replace(/^An? /, '').replace(/^./, c => c.toUpperCase()))) return;
  const run = editorAction('harmony', async () => {
    const ids = S.sess.notes.filter(n => n.centre != null).map(n => n.i);
    const { shapes } = await api(`/api/session/${S.sess.sid}/macro`, { kind: 'harmony', ids, track: lead, steps, edits: S.edits.map(wire) });
    if (Object.keys(shapes).length) await applyShapes(shapes);
  });
  try { await run(); } catch (error) { toast(error.message, 6000); }
};
// The tracks a note tool can follow.
function offerTracks() {
  const others = otherTracks();
  for (const select of [$('#quantTrack'), $('#harmonyTrack')]) select.replaceChildren(...others.map(t => new Option(t.name, t.sid)));
  $('#quantGrid option[value=track]').disabled = $('#toolKind option[value=harmony]').disabled = !others.length;
  if (!others.length && $('#toolKind').value === 'harmony') $('#toolKind').value = 'level';
}

// ------------------------------------------------------------------ recording along, and export
function beatPhase(beat) { return S.beats ? ((S.beats[songGrid().bar] % beat) + beat) % beat : 0; }
function playTracksInto(out, when) {
  const own = { buf: S.edits.length && S.bufs.render ? S.bufs.render : S.bufs.take };
  const tracks = S.project?.tracks ?? [{ sid: S.sess.sid, gain_db: 0, pan: 0 }];
  for (const track of tracks) {
    const buffer = (track.sid === S.sess.sid ? own : S.others.get(track.sid))?.buf;
    if (!buffer) continue;
    const node = S.ac.createBufferSource();
    node.buffer = buffer;
    node.connect(S.project ? mixNodes(track, out).input : out);
    node.start(when);
  }
}
async function exportSong(parts) {
  if (S.preview.length && !window.confirm('A preview is still waiting for Accept or Discard. Export only the accepted fixes?')) return;
  tracksStatus('Rendering every track…');
  const buttons = [$('#exportMix'), $('#exportTracks')];
  buttons.forEach(b => { b.disabled = true; });
  try {
    await saveMix();
    const { download } = await api(`/api/session/${S.sess.sid}/tracks/export`, { parts, backing: $('#tracksBacking').checked && !!S.backing.buf, backing_gain: S.backing.gain });
    const link = el('a');
    link.href = download;
    link.download = decodeURIComponent(download.split('/').pop());
    link.click();
    tracksStatus(`Exported ${link.download}.`);
  } catch (error) {
    tracksStatus(error.message);
  } finally {
    buttons.forEach(b => { b.disabled = false; });
  }
}
$('#exportMix').onclick = () => exportSong('mix');
$('#exportTracks').onclick = () => exportSong('tracks');
