// Bars and beats, chords, marked breaths, paint selection and the drag tone. Loaded after notetools.js.
'use strict';

// ------------------------------------------------------------------ bars and beats
const songGrid = () => S.sess?.song.grid;
const beatsShown = () => !!S.beats && (S.layers.beats || S.tool === 'timing' || S.click.on);
const isDownbeat = k => { const { grid, meter } = S.sess.song; return !!grid && (((k - grid.bar) % meter) + meter) % meter === 0; };
const barOf = k => Math.floor((k - songGrid().bar) / S.sess.song.meter) + 1;
const beatGap = () => S.beats.length > 1 ? (S.beats.at(-1) - S.beats[0]) / (S.beats.length - 1) : 1;
function takeSong(song) {
  if (!sameEditState(S.sess.song, song)) S.sess.song = song;        // the same song is not a change to undo
  S.beats = song.grid?.beats ?? null;
  S.click.buf = S.song.buf = null;
  if (!S.beats) S.click.on = false;
  if (!song.chords.length) S.song.guide = false;
  if (noteSnap.value === 'chord' && !song.chords.length) noteSnap.value = 'key';
  $('#noteSnap option[value=chord]').disabled = !song.chords.length;
  updateBacking();
  setTool(S.tool);
  restartPlayback();
}
// Fixes that follow the chords sound different once the song changes; the rest stay as rendered.
async function saveSong({ source, tempo, first, meter, downbeat, chords }) {
  const song = await api(`/api/session/${S.sess.sid}/song`, { source, tempo, first, meter, downbeat, chords });
  takeSong(song);
  if (![...S.edits, ...S.preview].some(e => e.centering?.grid === 'chord')) return false;
  S.cache.clear();
  S.heardKey = null;
  return true;
}
function drawBeats(top, bot) {
  const px = beatGap() * S.view.pps;
  S.beats.forEach((b, k) => {
    const bar = isDownbeat(k);
    if (bar ? px * S.sess.song.meter > 6 : px > 9) vline(b, bar ? 'rgba(255,209,102,.24)' : 'rgba(255,209,102,.09)', top, bot);
    if (S.tool === 'timing' && px > 36 && k + 1 < S.beats.length) vline((b + S.beats[k + 1]) / 2, 'rgba(255,209,102,.05)', top, bot);
  });
}
function drawBars(bot) {
  const barPx = beatGap() * S.sess.song.meter * S.view.pps, every = [1, 2, 4, 8, 16, 32, 64].find(n => n * barPx >= 34) ?? 128;
  S.beats.forEach((b, k) => {
    const x = tx(b);
    if (x < GUT || x > W) return;
    const bar = isDownbeat(k) && (barOf(k) - 1) % every === 0;
    if (!bar && barPx / S.sess.song.meter < 9) return;
    g.fillStyle = bar ? '#ffd166' : '#ffd16660';
    g.fillRect(x, bot, 1, bar ? 7 : 4);
    if (bar) { g.fillStyle = '#c9c4dc'; g.fillText(barOf(k), x + 4, bot + 14); }
  });
  g.fillStyle = '#a09eb6';
  g.fillText('BARS', 8, bot + 14);
}
function barLabel(t) {
  if (!beatsShown()) return '';
  const k = S.beats.findLastIndex(b => b <= t + 1e-6);
  if (k < 0) return '';
  const { grid, meter } = S.sess.song;
  return ` · bar ${barOf(k)}, beat ${(((k - grid.bar) % meter) + meter) % meter + 1}`;
}

// ------------------------------------------------------------------ chords
const chordAt = t => t == null ? null : S.sess?.song.chords.find(c => c.start <= t && t < c.end) ?? null;
const noteMiddle = note => { const [a, b] = noteSpan(note); return (a + b) / 2; };
function drawChords(top, bot) {
  const { chords } = S.sess.song;
  if (!chords.length) return;
  const y = top - chordLane(), rh = rowH(), rows = noteSnap.value === 'chord' && isNoteTool();
  g.fillStyle = '#141420'; g.fillRect(0, y, W, chordLane() - 1);
  g.font = '600 9px system-ui, -apple-system, sans-serif';
  g.fillStyle = '#a09db8'; g.fillText('CHORDS', 8, y + 12);
  g.font = '600 11px system-ui, -apple-system, sans-serif';
  for (const c of chords) {
    const x0 = Math.max(GUT, tx(c.start)), x1 = Math.min(W, tx(c.end));
    if (x1 <= x0) continue;
    g.fillStyle = S.sel && S.sel.a === c.start && S.sel.b === c.end ? '#5ee0d666' : '#5ee0d626';
    noteBlock(x0 + 1, y + 1, Math.max(2, x1 - x0 - 2), chordLane() - 3); g.fill();
    if (x1 - x0 > g.measureText(c.name).width + 8) { g.fillStyle = '#c9fffa'; g.fillText(c.name, x0 + 5, y + 12.5); }
    if (rows) for (let m = S.range.lo - 1; m <= S.range.hi + 1; m++) {
      if (!c.pcs.includes(((m % 12) + 12) % 12)) continue;
      const y0 = cy(m * 100 + rollOffset()) - rh / 2;
      g.fillStyle = '#5ee0d612';
      g.fillRect(x0, Math.max(top, y0), x1 - x0, Math.min(bot, y0 + rh) - Math.max(top, y0));
    }
  }
}
// Root in the bass, the rest around middle C, in the take's tuning.
const chordTones = c => [36 + c.bass, ...c.pcs.map(pc => 60 + pc - (pc > 7 ? 12 : 0))].map(m => 440 * 2 ** ((m - 69) / 12 + (S.sess.key.offset || 0) / 1200));
function pickChord(chord) {
  if (!chord) return;
  S.sel = { a: chord.start, b: chord.end };
  S.selItem = S.editingId = null;
  updateSel();
  draw();
  if (S.play) return;
  ensureAudio();
  const now = S.ac.currentTime + 0.01, gain = S.ac.createGain();
  gain.gain.setValueAtTime(0, now);
  gain.gain.linearRampToValueAtTime(0.09, now + 0.02);
  gain.gain.exponentialRampToValueAtTime(0.001, now + 1.3);
  gain.connect(S.ac.destination);
  for (const hz of chordTones(chord)) {
    const osc = S.ac.createOscillator();
    osc.type = 'triangle';
    osc.frequency.value = hz;
    osc.connect(gain);
    osc.start(now);
    osc.stop(now + 1.35);
  }
}
function chordBuffer() {
  const rate = 22050, buf = S.ac.createBuffer(1, Math.ceil((S.sess.duration + 0.5) * rate), rate), data = buf.getChannelData(0);
  for (const c of S.sess.song.chords) {
    const from = Math.round(c.start * rate), n = Math.min(data.length - from, Math.round((c.end - c.start) * rate)), edge = 0.012 * rate;
    for (const hz of chordTones(c)) {
      const w = 2 * Math.PI * hz / rate;
      for (let i = 0; i < n; i++) data[from + i] += 0.09 * (Math.sin(w * i) + 0.25 * Math.sin(2 * w * i)) * Math.min(1, i / edge, (n - i) / edge) * (0.45 + 0.55 * Math.exp(-i / rate));
    }
  }
  return buf;
}
function startChords(p, when) {
  if (!S.song.guide || !S.sess.song.chords.length || p.src === 'orig') return null;
  S.song.buf ||= chordBuffer();
  return startLayer(S.song.buf, 0.7, p, when);
}
function toggleChords(on = !S.song.guide) {
  if (on && !S.sess?.song.chords.length) return toast('Add the chords in Song setup first.');
  S.song.guide = on;
  restartPlayback();
  toast(on ? 'Chords play under Mine and Fixed' : 'Chords off', 1400);
}

// ------------------------------------------------------------------ the chord chart: one bar per cell, from bar 1
const isNone = name => /^(n|n\.?c\.?|-)$/i.test(name);
function beatTime(beats, k) {
  const i = clamp(Math.floor(k), 0, beats.length - 2);
  return beats[i] + (k - i) * (beats[i + 1] - beats[i]);
}
function chartOf({ grid, meter }, chords) {
  if (!grid || !chords.length) return '';
  const bars = [], named = t => chords.find(c => c.start <= t && t < c.end)?.name ?? 'N';
  for (let k = grid.bar; k < grid.beats.length && grid.beats[k] < S.sess.duration - 0.05; k += meter) {
    const names = Array.from({ length: meter }, (_, j) => beatTime(grid.beats, k + j) + 0.03).map((t, j) => j && t > S.sess.duration - 0.05 ? null : named(t));      // null: past the end of the take
    const cell = names.map((name, j) => j && (!name || name === names[j - 1]) ? '.' : name), half = meter / 2;
    bars.push(cell.slice(1).every(x => x === '.') ? cell[0]
      : meter % 2 === 0 && cell.every((x, j) => j % half === 0 || x === '.') ? `${cell[0]} ${cell[half]}` : cell.join(' '));
  }
  while (bars.at(-1) === 'N') bars.pop();
  return Array.from({ length: Math.ceil(bars.length / 4) }, (_, i) => bars.slice(4 * i, 4 * i + 4).join(' | ')).join('\n');
}
function readChart(text, { grid, meter }, before) {
  if (!grid) throw new Error('Set a tempo first: the chart needs bars.');
  const cells = text.trim().split('\n').flatMap(row => row.trim().replace(/^\||\|$/g, '').split('|'));
  const start = beatTime(grid.beats, grid.bar), out = [];
  if (!text.trim()) return [];
  cells.forEach((cell, bar) => {
    const names = cell.trim().split(/\s+/).filter(Boolean);
    (names.length ? names : ['.']).forEach((name, i, all) => {
      const a = beatTime(grid.beats, grid.bar + (bar + i / all.length) * meter), b = beatTime(grid.beats, grid.bar + (bar + (i + 1) / all.length) * meter), last = out.at(-1);
      if (name === '.' || (last && name === last.name)) { if (last) last.end = b; } else out.push({ start: a, end: b, name });
    });
  });
  const kept = before.filter(c => c.start < start - 0.02).map(c => ({ ...c, end: Math.min(c.end, start) }));       // a pickup before bar 1
  return [...kept, ...out.filter(c => !isNone(c.name) && c.start < S.sess.duration)];
}

// ------------------------------------------------------------------ song dialog
const songDialog = $('#songDialog');
let songDraft = null, songBefore = null, songTaps = [];
const songStatus = (message = '') => { $('#songStatus').textContent = message; };
const songFields = () => ({
  source: $('#songSource').value, tempo: +$('#songTempo').value, first: +$('#songFirst').value,
  meter: +$('#songMeter').value, downbeat: Math.max(0, +$('#songDownbeat').value - 1),
});
function showSongRows() { for (const row of $$('[data-song]')) row.hidden = row.dataset.song !== $('#songSource').value; }
$('#btnSong').onclick = () => {
  if (!S.sess) return;
  const { song } = S.sess;
  songDraft = { chords: song.chords, touched: false };
  songTaps = [];
  songBefore = editorSnapshot();
  $('#songSource option[value=backing]').textContent = song.found_tempo ? `Backing track (${song.found_tempo} BPM)` : S.backing.buf ? 'Backing track (no steady beat found)' : 'Backing track (none added)';
  $('#songSource').value = song.source;
  $('#songTempo').value = song.source === 'tempo' ? song.tempo : song.found_tempo ?? song.tempo;
  $('#songFirst').value = song.first;
  $('#songMeter').value = song.meter;
  $('#songDownbeat').value = song.downbeat + 1;
  $('#songChart').value = chartOf(song, song.chords);
  $('#songRangeRow').hidden = !hasSelection();
  if (hasSelection()) $('#songRangeLabel').textContent = `Chord for ${rangeLabel(S.sel.a, S.sel.b)}`;
  $('#songRange').value = '';
  $('#songGuide').checked = S.song.guide;
  $('#songDetect').disabled = !S.backing.buf;
  $('#songDetect').title = S.backing.buf ? '' : 'Add a backing track first';
  songStatus();
  showSongRows();
  songDialog.showModal();
};
$('#songSource').onchange = showSongRows;
$('#songChart').oninput = () => { songDraft.touched = true; };
$('#songHere').onclick = () => { $('#songFirst').value = playheadT().toFixed(3); };
$('#songTap').onclick = event => {
  if (songTaps.length && event.timeStamp - songTaps.at(-1) > 2500) songTaps = [];
  songTaps.push(event.timeStamp);
  if (songTaps.length > 12) songTaps.shift();
  if (songTaps.length < 3) return songStatus('Keep tapping…');
  $('#songTempo').value = clamp(60000 * (songTaps.length - 1) / (songTaps.at(-1) - songTaps[0]), 30, 300).toFixed(1);
  songStatus();
};
$('#songDetect').onclick = async () => {
  songStatus('Listening for chords…');
  $('#songDetect').disabled = true;
  try {
    if (!$('#songForm').reportValidity()) return songStatus();
    if (!sameEditState(songFields(), pickSong(S.sess.song))) await saveSong({ ...songFields(), chords: S.sess.song.chords });      // chords change on these beats
    const { chords } = await api(`/api/session/${S.sess.sid}/chords/detect`, {});
    songDraft = { chords, touched: false };
    $('#songChart').value = chartOf(S.sess.song, chords);
    songStatus(chords.length ? `Found ${plural(chords.length, 'chord')}. Check them by ear, then Save.` : 'No clear chords found.');
  } catch (error) {
    songStatus(error.message);
  } finally {
    $('#songDetect').disabled = false;
  }
};
const pickSong = ({ source, tempo, first, meter, downbeat }) => ({ source, tempo, first, meter, downbeat });
songDialog.addEventListener('close', () => rememberEdit(songBefore, 'song setup'));
$('#songForm').onsubmit = async event => {
  event.preventDefault();
  const ranged = !$('#songRangeRow').hidden && $('#songRange').value.trim();
  try {
    let stale = await saveSong({ ...songFields(), chords: songDraft.touched ? S.sess.song.chords : songDraft.chords });
    let { chords } = S.sess.song;
    if (songDraft.touched) chords = readChart($('#songChart').value, S.sess.song, chords);
    if (ranged) {
      const { a, b } = S.sel;
      chords = chords.flatMap(c => [{ ...c, end: Math.min(c.end, a) }, { ...c, start: Math.max(c.start, b) }].filter(part => part.end - part.start > 0.02));
      if (!isNone(ranged)) chords.push({ start: a, end: b, name: ranged });
    }
    if (songDraft.touched || ranged) stale = await saveSong({ ...S.sess.song, chords }) || stale;
    songDialog.close();
    if ($('#songGuide').checked !== S.song.guide) toggleChords($('#songGuide').checked);
    if (stale) await rerender(S.edits, S.preview, 'Updating the fixes…');
    refreshAll();
  } catch (error) {
    songStatus(error.message);
  }
};

// ------------------------------------------------------------------ sibilants and breaths
$$('[data-mark]').forEach(button => button.onclick = editorAction('sound marking', async () => {
  toolsDialog.close();
  try {
    takeMusical(await api(`/api/session/${S.sess.sid}/events`, { kind: button.dataset.mark, start: S.sel.a, end: S.sel.b }));
    if (!S.layers.events) $('[data-layer=events]').click();
    await rerender(S.edits, S.preview, 'Updating the fixes…');
    refreshAll();
  } catch (error) {
    toast(error.message, 6000);
  }
}));

// ------------------------------------------------------------------ paint selection: every note the pointer crosses
function startPaint(x, y, add) {
  if (!add) S.noteSelection = new Set();
  drag = { kind: 'paint', x, y };
  cv.style.cursor = 'cell';
  paintTo(x, y);
}
function paintTo(x, y) {
  const steps = Math.max(1, Math.ceil(Math.hypot(x - drag.x, y - drag.y) / 3));
  for (let i = 1; i <= steps; i++) {
    const note = noteAt(drag.x + (x - drag.x) * i / steps, drag.y + (y - drag.y) * i / steps);
    if (!note) continue;
    if (!S.noteSelection.size) S.noteFocus = note.i;
    S.noteSelection.add(note.i);
  }
  Object.assign(drag, { x, y });
  draw();
}

// ------------------------------------------------------------------ hear the pitch while dragging a note
let tone = null;
$('#audition').checked = S.song.audition;
$('#audition').onchange = () => { S.song.audition = $('#audition').checked; localStorage.setItem('vf_audition', S.song.audition ? '1' : '0'); };
function holdTone(cents) {
  if (!S.song.audition || S.play) return;
  ensureAudio();
  const now = S.ac.currentTime, hz = 440 * 2 ** ((cents - 6900) / 1200);
  if (tone) { tone.osc.frequency.setTargetAtTime(hz, now, 0.008); return; }
  const osc = S.ac.createOscillator(), gain = S.ac.createGain();
  osc.type = 'triangle';
  osc.frequency.value = hz;
  gain.gain.setValueAtTime(0, now);
  gain.gain.linearRampToValueAtTime(0.16, now + 0.02);
  osc.connect(gain).connect(S.ac.destination);
  osc.start(now);
  tone = { osc, gain };
}
function releaseTone() {
  if (!tone) return;
  const now = S.ac.currentTime;
  tone.gain.gain.cancelScheduledValues(now);
  tone.gain.gain.setTargetAtTime(0, now, 0.03);
  tone.osc.stop(now + 0.25);
  tone = null;
}

// ------------------------------------------------------------------ export choices
$('#exportOptions').addEventListener('toggle', () => {
  $('#expParts option[value=mix]').disabled = !S.backing.buf;
  if (!S.backing.buf && $('#expParts').value === 'mix') $('#expParts').value = 'take';
});
$('#expParts').onchange = () => {
  $('.format').textContent = { take: 'Full take · WAV · 44.1 kHz · 24-bit', mix: 'Mix at the backing volume you set · stereo WAV · 24-bit', stems: 'Two lined-up WAVs in a ZIP · 24-bit' }[$('#expParts').value];
};
