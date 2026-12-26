// The takes stage: several takes of one part, versions of each, and the one you keep. Loaded after library.js.
// Versions come from this page or from an agent on the command line; the page looks for new ones while it is open.
'use strict';
(() => {
const T = {
  stage: null, seen: '', stages: [], known: null, setup: { takes: [], reference: null, backing: null },
  sel: null, bufs: new Map(), data: new Map(), range: null, pos: 0, play: null, timer: null, asked: 0,
};
const STYLE_HINT = {
  natural: 'Keeps most of your performance.', polished: 'Clean. With a reference, follows its whole pitch line.',
  tight: 'A modern pop sound.', robotic: 'Audible auto-tune.',
};
const REFERENCE = 'reference';
const ALL_KEYS = NAMES.flatMap(n => [n + ' major', n + ' minor']);
const FLATS = { 'C#': 'Db', 'D#': 'Eb', 'F#': 'Gb', 'G#': 'Ab', 'A#': 'Bb' };
const keyLabel = name => { const [tonic, scale] = name.split(' '); return FLATS[tonic] ? `${tonic} / ${FLATS[tonic]} ${scale}` : name; };       // both spellings, so yours is there
const takesOpen = () => !$('#takes').hidden;
const versionsOf = stage => stage ? stage.takes.flatMap(t => t.versions.map(v => ({ ...v, take: t.take, first: t.versions[0] }))) : [];
const selected = () => versionsOf(T.stage).find(v => v.sid === T.sel);
const keyOf = v => `${v.sid}:${v.sig}`;
const span = () => Math.max(0.1, ...versionsOf(T.stage).map(v => T.data.get(keyOf(v))?.seconds ?? v.seconds ?? 0));

// ------------------------------------------------------------------ opening and closing the page
async function showTakes(stage) {
  if (S.busy) return;
  stop();
  window.leaveChain?.();
  $('#welcome').hidden = $('#workspace').hidden = $('#sessionFiles').hidden = true;
  $('#takes').hidden = false;
  document.body.dataset.state = 'takes';
  $('#newSession').hidden = false;
  $('#backEditor').hidden = !S.sess;
  updateUndoButton();
  try { T.stages = await api('/api/stages'); } catch (error) { T.stages = []; }
  T.known = new Set(T.stages.map(s => s.id));
  const wanted = stage || T.stage?.id || !T.setup.takes.length && T.stages[0]?.id;           // the latest takes, unless new ones are being chosen
  if (wanted) await openStage(wanted); else newStage();
  look();
}
function leaveTakes() {
  if (!takesOpen()) return;
  stopTake();
  clearTimeout(T.timer);
  $('#takes').hidden = true;
}
function newStage() {
  stopTake();
  T.stage = null; T.seen = ''; T.sel = null; T.range = null;
  $('#takesStage').hidden = true;
  $('#takesSetup').hidden = false;
  window.chatMoved?.();
  showSetup();
  showStages();
}
async function openStage(id) {
  stopTake();
  if (T.stage?.id !== id) { T.sel = null; T.range = null; T.pos = 0; T.bufs.clear(); T.data.clear(); }
  try {
    const stage = await api('/api/stages/' + id);
    T.stage = null;
    $('#takesSetup').hidden = true;
    $('#takesStage').hidden = false;
    takeStage(stage);
    window.chatMoved?.();
  } catch (error) {
    toast('Could not open those takes. ' + error.message, 6000);
    newStage();
  }
}
function showStages() {
  const pick = $('#stagePick');
  pick.replaceChildren(...T.stages.map(s => { const o = el('option', null, s.title); o.value = s.id; return o; }));
  if (!T.stage) { const o = el('option', null, T.stages.length ? 'Open earlier takes…' : 'No earlier takes'); o.value = ''; pick.prepend(o); }
  pick.value = T.stage?.id ?? '';
  pick.disabled = !T.stages.length;
  $('#stageNew').hidden = !T.stage;
}

// ------------------------------------------------------------------ choosing the files
function addFiles(files, kind = 'takes') {
  const good = [...files].filter(isAudio);
  if (good.length < files.length) toast('Some of those files are not audio VocalFix can open.', 6000);
  if (!good.length) return;
  if (T.stage) return kind === 'takes' ? sendTakes(good) : toast('The reference and backing are chosen when you start. Click New takes to use others.', 6000);
  if (kind === 'takes') T.setup.takes.push(...good); else T.setup[kind] = good[0];
  showSetup();
}
function showSetup() {
  const { takes, reference, backing } = T.setup;
  $('#setupTakes').replaceChildren(...takes.map((file, i) => {
    const row = el('li', null, file.name), drop = el('button', 'icon-btn');
    drop.type = 'button';
    drop.setAttribute('aria-label', 'Remove ' + file.name);
    drop.append(icon('x'));
    drop.onclick = () => { takes.splice(i, 1); showSetup(); };
    row.append(drop);
    return row;
  }));
  $('#setupReference').textContent = reference?.name || 'Add reference vocal';
  $('#setupBacking').textContent = backing?.name || 'Add backing track';
  $('#setupStart').disabled = !takes.length;
  $('#setupStart').textContent = takes.length === 1 ? 'Open this take' : takes.length ? `Compare ${takes.length} takes` : 'Compare takes';
}
async function startStage() {
  const { takes, reference, backing } = T.setup, form = new FormData();
  takes.forEach(file => form.append('takes', file));
  if (reference) form.append('reference', reference);
  if (backing) form.append('backing', backing);
  form.append('title', $('#setupTitle').value.trim());
  ensureAudio();
  busy(true, `Opening ${plural(takes.length, 'take')} and lining them up…`);
  try {
    const stage = await api('/api/stages', form, true);
    T.setup = { takes: [], reference: null, backing: null };
    $('#setupTitle').value = '';
    T.stages = await api('/api/stages');
    T.stages.forEach(s => T.known.add(s.id));
    await openStage(stage.id);
  } catch (error) {
    toast('Could not open the takes. ' + error.message, 7000);
  } finally {
    busy(false);
  }
}
async function sendTakes(files) {
  const form = new FormData();
  files.forEach(file => form.append('takes', file));
  busy(true, `Adding ${plural(files.length, 'take')}…`);
  try { takeStage(await api(`/api/stages/${T.stage.id}/takes`, form, true)); } catch (error) { toast('Could not add that. ' + error.message, 7000); } finally { busy(false); }
}

// ------------------------------------------------------------------ keeping up with what is on the stage
async function look() {
  clearTimeout(T.timer);
  if (!takesOpen()) return;
  if (!document.hidden && !S.busy) {
    try {
      const id = T.stage?.id;
      if (id) {
        const stage = await api('/api/stages/' + id);
        if (T.stage?.id === id) takeStage(stage);
      }
      T.stages = await api('/api/stages');
      const fresh = T.stages.filter(s => !T.known.has(s.id));
      T.stages.forEach(s => T.known.add(s.id));
      if (fresh.length && !T.stage && !T.setup.takes.length) await openStage(fresh[0].id);       // an agent put takes up while nothing else was open
      else if (fresh.length) toast(`New takes: ${fresh[0].title}. Choose them from the list at the top.`, 5000);
      showStages();
    } catch (error) { /* the server may be restarting: look again */ }
  }
  clearTimeout(T.timer);
  T.timer = setTimeout(look, 1500);
}
function takeStage(stage) {
  const text = JSON.stringify(stage);
  if (T.stage && text === T.seen) return;
  const before = new Map(versionsOf(T.stage).map(v => [v.sid, v])), first = !T.stage;
  T.stage = stage; T.seen = text;
  const all = versionsOf(stage);
  if (!first) {
    const fresh = all.filter(v => !before.has(v.sid) && !v.original);
    if (fresh.length) toast(`Ready to hear: take ${fresh.map(v => `${v.take}, ${v.label}`).join('; take ')}.`, 4000, 'success');
  }
  if (T.sel !== REFERENCE && !all.some(v => v.sid === T.sel)) { if (T.play) stopTake(); T.sel = (all.find(v => v.kept) || all[0])?.sid ?? null; }
  const now = selected(), was = before.get(T.sel);
  showStage();
  showStages();
  gather();
  if (T.play && now && was && was.sig !== now.sig) hear(T.sel);           // it was changed while it plays
}
// Fetch the audio and pitch of every version, one after another, the chosen one first.
async function gather() {
  const ask = ++T.asked, all = versionsOf(T.stage);
  ensureAudio();
  for (const v of all.sort((a, b) => (b.sid === T.sel) - (a.sid === T.sel))) {
    if (ask !== T.asked || !takesOpen()) return;
    try { await fetchVersion(v); } catch (error) { continue; }
    if (ask === T.asked) { showNumbers(); drawWaves(); drawLines(); }
  }
}
const underway = new Map();
function fetchVersion(v) {
  const key = keyOf(v), root = `/api/stages/${T.stage.id}/versions/${v.sid}`;
  if (T.bufs.has(key)) return T.bufs.get(key);
  if (!underway.has(key)) {
    underway.set(key, (async () => {
      const d = await api(root);
      const buf = await loadBuf(root + '/audio');
      for (const old of [...T.bufs.keys()]) if (old.startsWith(v.sid + ':')) { T.bufs.delete(old); T.data.delete(old); }
      T.data.set(key, d); T.bufs.set(key, buf);
      return buf;
    })().finally(() => underway.delete(key)));
  }
  return underway.get(key);
}
async function fetchSong(kind) {
  const key = `${T.stage.id}:${kind}`;
  if (!T.bufs.has(key)) T.bufs.set(key, await loadBuf(`/api/stages/${T.stage.id}/audio/${kind}`));
  return T.bufs.get(key);
}

// ------------------------------------------------------------------ the list
function showStage() {
  const stage = T.stage, all = versionsOf(stage);
  $('#takesList').replaceChildren(...stage.takes.map(take => {
    const box = el('section', 'take'), head = el('div', 'take-head'), title = el('h3', null, `Take ${take.take}`);
    head.append(title, el('span', 'take-file', take.name));
    if (take.note) head.append(el('span', 'hint', take.note));
    if (!take.versions.some(v => v.kept)) head.append(action('Remove take', () => discard(take.versions[0], `take ${take.take} and all its versions`)));
    box.append(head, ...take.versions.map(v => versionRow(v, all.findIndex(x => x.sid === v.sid) + 1)));
    return box;
  }));
  const busyNow = stage.working.length > 0;
  $('#takesWorking').hidden = !busyNow;
  $('#takesWorking span').textContent = stage.working.join(' · ');
  $('#takesProblem').hidden = !stage.problem || busyNow;
  $('#takesProblem').textContent = stage.problem ? `Tuning stopped: ${stage.problem}` : '';
  $('#tuneAll').disabled = busyNow;
  $('#tuneAll').textContent = stage.takes.length > 1 ? `Tune all ${stage.takes.length} takes` : 'Tune this take';
  showKey();
  $('#hearReference').hidden = !stage.reference_name;
  $('#hearReference').setAttribute('aria-pressed', T.sel === REFERENCE);
  $('#hearBackingRow').hidden = !stage.backing_name;
  showNumbers();
  drawWaves();
  drawLines();
}
// The notes sung often fit several keys, so the best fits come first and the page says how sure it is.
function showKey() {
  const key = T.stage.key, pick = $('#tuneKey'), hint = $('#keyHint');
  $('#tuneKeyRow').hidden = hint.hidden = !key;
  if (!key) return;
  if (document.activeElement !== pick || pick.dataset.stage !== T.stage.id) {
    const option = (value, text) => { const o = el('option', null, text); o.value = value; return o; };
    const group = (label, options) => { const g = el('optgroup'); g.label = label; g.append(...options); return g; };
    const fit = key.fit.flat();
    pick.replaceChildren(option('', `Best guess: ${key.chosen ? key.fit[0][0] : key.use}`), group(key.sure ? 'Fits your takes best' : 'Fit your takes equally well', fit.map(n => option(n, keyLabel(n)))),
      group('Other keys', [...ALL_KEYS.filter(n => !fit.includes(n)).map(n => option(n, keyLabel(n))), option('chromatic', 'No key: nearest semitone')]));
    if (key.chosen && ![...pick.options].some(o => o.value === key.chosen)) pick.prepend(option(key.chosen, key.chosen));       // such as a dorian set by an agent
    pick.value = key.chosen ?? '';
    pick.dataset.stage = T.stage.id;
  }
  const pairs = key.fit.map(names => names.join(' or ')).join(', ');
  hint.classList.toggle('warn', key.poor || !key.chosen);
  hint.textContent = key.chosen
    ? key.poor ? `${key.chosen} fits what you sang less well than ${pairs}. Check that it is the song's key.` : ''
    : key.sure ? `The key is a guess from the notes you sang. If you know the song's key, choose it.`
      : `What you sang fits several keys equally well: ${pairs}. Choose the song's key if you know it.`;
  hint.hidden = !hint.textContent;
}
async function chooseKey() {
  try { takeStage(await api(`/api/stages/${T.stage.id}/key`, { key: $('#tuneKey').value })); } catch (error) { toast('Could not set the key. ' + error.message, 6000); }
}
function action(text, run, cls = 'text-btn') {
  const b = el('button', cls, text);
  b.type = 'button';
  b.onclick = event => { event.stopPropagation(); run(); };
  return b;
}
function versionRow(v, number) {
  const row = el('div', 'version' + (v.kept ? ' kept' : '') + (v.sid === T.sel ? ' sel' : '')), pick = el('button', 'version-pick'), name = el('span', 'version-name');
  row.dataset.sid = v.sid;
  pick.type = 'button';
  pick.setAttribute('aria-pressed', v.sid === T.sel);
  name.append(el('b', null, v.label));
  if (v.kept) name.append(el('span', 'badge-kept', 'Kept'));
  if (v.note) name.append(el('small', null, v.note));
  pick.append(el('kbd', null, number < 10 ? String(number) : ''), name);
  pick.onclick = () => choose(v.sid);
  const wave = el('canvas', 'version-wave');
  wave.onpointerdown = event => dragWave(event, wave, v.sid);
  const acts = el('div', 'version-acts');
  if (v.kept) acts.append(action('Open in editor', () => openKept(v.sid), 'btn sm primary'));
  else {
    if (!v.original) acts.append(action('Discard', () => discard(v, `take ${T.stage.takes.find(t => t.versions.some(x => x.sid === v.sid)).take}, ${v.label}`)));
    acts.append(action('Keep', () => keepVersion(v.sid), 'btn sm success'));
  }
  row.append(pick, el('div', 'version-numbers'), wave, acts);
  return row;
}
// Before and after, so a number means something. They measure closeness, not how good it sounds.
function showNumbers() {
  for (const v of versionsOf(T.stage)) {
    const box = $(`.version[data-sid="${v.sid}"] .version-numbers`);
    if (!box) continue;
    const now = v.numbers ?? T.data.get(keyOf(v))?.numbers, was = v.first.numbers ?? T.data.get(keyOf(v.first))?.numbers;
    if (!now) { box.replaceChildren(el('span', 'hint', 'Measuring…')); continue; }
    const change = (field, unit) => {
      if (now[field] == null) return null;
      const before = now.against === 'key' ? now.was_cents : was?.[field];
      const from = !v.original && before != null && Math.round(before) !== Math.round(now[field]) ? Math.round(before) + ' → ' : '';
      return `${from}${Math.round(now[field])} ${unit}`;
    };
    const parts = [['Pitch', change('pitch_cents', 'cents off')], ['Timing', change('timing_ms', 'ms off')]].filter(p => p[1]);
    box.replaceChildren(...parts.map(([label, text]) => { const s = el('span'); s.append(el('i', null, label), text); return s; }));
    if (now.against === 'key') {
      const line = el('span', now.poor_key ? 'warn' : null);
      line.append(el('i', null, 'Key'), now.key + (now.poor_key ? ': may be wrong' : ''));
      box.append(line);
    }
    if (now.new_clicks?.length) box.append(el('span', 'warn', `Listen for a click at ${now.new_clicks.slice(0, 3).map(fmt).join(', ')}`));
    box.title = now.against === 'key' ? `Measured against ${now.key}` : 'Measured against the reference';
  }
}

// ------------------------------------------------------------------ pictures
function canvasFor(cv2) {
  const { width, height } = cv2.getBoundingClientRect(), dpr = window.devicePixelRatio || 1;
  if (!width) return null;
  if (cv2.width !== Math.round(width * dpr)) cv2.width = Math.round(width * dpr);
  if (cv2.height !== Math.round(height * dpr)) cv2.height = Math.round(height * dpr);
  const c = cv2.getContext('2d');
  c.setTransform(dpr, 0, 0, dpr, 0, 0);
  c.clearRect(0, 0, width, height);
  return { c, w: width, h: height };
}
function marks(c, w, h, at, total) {
  if (T.range) {
    c.fillStyle = '#ba9aff26';
    c.fillRect(T.range[0] / total * w, 0, (T.range[1] - T.range[0]) / total * w, h);
  }
  c.fillStyle = '#fff';
  c.fillRect(at / total * w - .5, 0, 1.5, h);
}
function drawWaves() {
  if (!takesOpen() || !T.stage) return;
  const total = span(), at = position();
  for (const v of versionsOf(T.stage)) {
    const node = $(`.version[data-sid="${v.sid}"] canvas`), d = T.data.get(keyOf(v)), size = node && canvasFor(node);
    if (!size) continue;
    const { c, w, h } = size;
    if (d) {
      const wide = d.seconds / total * w, top = Math.max(1e-3, ...d.max, ...d.min.map(x => -x));
      c.fillStyle = v.sid === T.sel ? (v.original ? '#7bdfff' : '#55f3bc') : '#66647c';
      d.max.forEach((m, i) => { const y0 = h / 2 * (1 - m / top), y1 = h / 2 * (1 - d.min[i] / top); c.fillRect(i / d.max.length * wide, y0, Math.max(.8, wide / d.max.length * .8), Math.max(1, y1 - y0)); });
    }
    marks(c, w, h, at, total);
  }
}
function drawLines() {
  if (!takesOpen() || !T.stage) return;
  const size = canvasFor($('#takesPitch'));
  if (!size) return;
  const { c, w, h } = size, total = span(), now = selected() ?? versionsOf(T.stage)[0], d = now && T.data.get(keyOf(now)), sung = now && T.data.get(keyOf(now.first));
  $('#takesPitchLabel').textContent = T.sel === REFERENCE ? 'Reference' : now ? `Take ${now.take}, ${now.label}` : '';
  if (!d) return;
  const lines = [[d.reference, '#ff81bd', 3], [now.original ? null : sung?.pitch, '#7bdfff88', 1.2], [d.pitch, now.original ? '#7bdfff' : '#55f3bc', 1.7]].filter(l => l[0]);
  const heard = lines.flatMap(l => l[0].filter(x => x != null)).sort((a, b) => a - b);
  if (!heard.length) return;
  const low = heard[Math.floor(heard.length * .01)] - 1.5, high = heard[Math.floor(heard.length * .99)] + 1.5, y = v => h - (v - low) / (high - low) * h;
  c.font = '10px ui-monospace, Menlo, monospace';
  for (let k = Math.ceil(low); k <= high; k++) {
    const natural = !NAMES[((k % 12) + 12) % 12].includes('#');
    c.fillStyle = natural ? '#ffffff12' : '#ffffff08';
    c.fillRect(0, y(k), w, 1);
    if (natural) { c.fillStyle = '#9291a9'; c.fillText(noteName(k * 100), 4, y(k) - 2); }
  }
  for (const [line, colour, width] of lines) {
    c.strokeStyle = colour; c.lineWidth = width; c.lineJoin = 'round';
    c.beginPath();
    let pen = false;
    line.forEach((v, i) => { if (v == null) { pen = false; return; } const x = i * .02 / total * w; if (pen) c.lineTo(x, y(v)); else c.moveTo(x, y(v)); pen = true; });
    c.stroke();
  }
  marks(c, w, h, position(), total);
}
window.addEventListener('resize', () => { drawWaves(); drawLines(); });

// ------------------------------------------------------------------ listening: every version plays at the same place and loudness
function position() {
  if (!T.play) return T.pos;
  const at = T.play.from + Math.max(0, S.ac.currentTime - T.play.at), [a, b] = T.play.range;
  return at < b ? at : a + (at - a) % (b - a);
}
// The loudest level at which none of the versions would clip, so a louder version doesn't win by being louder.
function level(v) {
  const all = versionsOf(T.stage).map(x => T.data.get(keyOf(x))).filter(d => d?.lufs != null), d = T.data.get(keyOf(v));
  if (d?.lufs == null) return 1;
  return 10 ** ((Math.min(-14, ...all.map(x => x.lufs - 1 - x.peak_db)) - d.lufs) / 20);
}
function rms(buf) { const x = buf.getChannelData(0); let sum = 0, n = 0; for (let i = 0; i < x.length; i += 7) if (Math.abs(x[i]) > .005) { sum += x[i] * x[i]; n++; } return Math.sqrt(sum / Math.max(1, n)) || 1e-3; }
function start(buf, volume, late = 0) {
  const { range } = T.play, node = S.ac.createBufferSource(), gain = S.ac.createGain(), now = S.ac.currentTime + .01;
  let from = position() - late;
  // looping is done on a copy the length of the range, so audio of any length stays in step
  const [a, b] = range, length = Math.max(1, Math.round((b - a) * buf.sampleRate)), part = S.ac.createBuffer(buf.numberOfChannels, length, buf.sampleRate);
  for (let ch = 0; ch < buf.numberOfChannels; ch++) {
    const skip = Math.round((a - late) * buf.sampleRate), source = buf.getChannelData(ch);
    part.copyToChannel(source.subarray(Math.max(0, skip), Math.max(0, skip + length)), ch, Math.max(0, -skip));
  }
  from += late;
  node.buffer = part;
  node.loop = true;
  gain.gain.setValueAtTime(0, now);
  gain.gain.linearRampToValueAtTime(volume, now + .015);
  node.connect(gain).connect(S.ac.destination);
  node.start(now, Math.max(0, from + .01 - a) % (b - a));
  return { node, gain };
}
function hush(sound) {
  if (!sound) return;
  const now = S.ac.currentTime;
  sound.gain.gain.cancelScheduledValues(now);
  sound.gain.gain.setTargetAtTime(0, now, .006);
  sound.node.stop(now + .05);
}
async function hear(sid) {
  const v = versionsOf(T.stage).find(x => x.sid === sid), ask = T.wanted = {};
  ensureAudio();
  let buf, base;
  try {
    buf = v ? await fetchVersion(v) : await fetchSong(REFERENCE);
    base = versionsOf(T.stage)[0];
    if (!v) await fetchVersion(base);
    if (T.stage.backing_name && $('#hearBacking').checked) await fetchSong('backing');
  } catch (error) { return toast('Could not play that. ' + error.message, 6000); }
  if (ask !== T.wanted || !takesOpen()) return;
  const volume = v ? level(v) : Math.min(1, level(base) * rms(T.bufs.get(keyOf(base))) / rms(buf));
  if (!T.play) {
    const range = T.range ?? [0, span()], from = T.pos >= range[0] && T.pos < range[1] - .05 ? T.pos : range[0];
    T.play = { range, from, at: S.ac.currentTime, voice: null, backing: null };
    requestAnimationFrame(follow);
  }
  hush(T.play.voice);
  T.play.voice = start(buf, volume, v ? 0 : T.data.get(keyOf(base))?.numbers?.reference_late_s ?? 0);
  setBackingSound();
  $('#takesPlay').setAttribute('aria-pressed', 'true');
  $('#takesPlay span').textContent = 'Stop';
}
function setBackingSound() {
  if (!T.play) return;
  const buf = T.bufs.get(`${T.stage.id}:backing`), on = T.stage.backing_name && $('#hearBacking').checked;
  if (on && buf && !T.play.backing) T.play.backing = start(buf, +$('#takesBackingGain').value);
  if (!on) { hush(T.play.backing); T.play.backing = null; }
}
function stopTake() {
  T.wanted = null;
  if (!T.play) return;
  T.pos = position();
  hush(T.play.voice); hush(T.play.backing);
  T.play = null;
  $('#takesPlay').setAttribute('aria-pressed', 'false');
  $('#takesPlay span').textContent = 'Play';
  drawWaves(); drawLines(); clockTake();
}
const clockTake = () => { $('#takesClock').textContent = fmtClock(position()); };
function follow() {
  if (!T.play || !takesOpen()) return;
  drawWaves(); drawLines(); clockTake();
  requestAnimationFrame(follow);
}
const toggleTake = () => T.play ? stopTake() : T.sel && hear(T.sel);
function choose(sid) {
  if (T.sel === sid && !T.play) return hear(sid);
  T.sel = sid;
  $$('.version').forEach(row => { row.classList.toggle('sel', row.dataset.sid === sid); row.firstChild.setAttribute('aria-pressed', row.dataset.sid === sid); });
  $('#hearReference').setAttribute('aria-pressed', sid === REFERENCE);
  drawWaves(); drawLines();
  hear(sid);
}
function restartTake() {
  if (!T.play) { drawWaves(); drawLines(); clockTake(); return; }
  stopTake();
  if (T.range) T.pos = T.range[0];
  hear(T.sel);
}
function setLoop(range) {
  T.range = range;
  $('#takesLoop').hidden = !range;
  $('#takesLoopText').textContent = range ? `Looping ${rangeLabel(...range)}` : '';
  if (range) T.pos = range[0];
  restartTake();
}
// Drag across a wave to loop that part, or click to go there.
function dragWave(event, node, sid) {
  event.preventDefault();
  const box = node.getBoundingClientRect(), at = e => clamp((e.clientX - box.left) / box.width, 0, 1) * span(), from = at(event);
  try { node.setPointerCapture(event.pointerId); } catch (error) { /* a made-up pointer */ }
  let moved = false;
  const before = T.range;
  node.onpointermove = e => { const to = at(e); if (moved || Math.abs(to - from) > span() * .01) { moved = true; T.range = [Math.min(from, to), Math.max(from, to)]; drawWaves(); drawLines(); } };
  node.onpointerup = node.onpointercancel = () => {
    node.onpointermove = node.onpointerup = node.onpointercancel = null;
    if (moved && T.range[1] - T.range[0] >= .2) setLoop(T.range);
    else {
      T.range = before;
      if (before && (from < before[0] || from > before[1])) setLoop(null);
      const playing = !!T.play;
      stopTake();
      T.pos = from;
      if (playing) hear(sid); else { drawWaves(); drawLines(); clockTake(); }
    }
    if (T.sel !== sid) choose(sid);
  };
}

// ------------------------------------------------------------------ tuning and choosing
async function tuneAll() {
  try {
    takeStage(await api(`/api/stages/${T.stage.id}/tune`, { style: $('#tuneStyle').value, key: T.stage.key ? $('#tuneKey').value : null }));
    look();
  } catch (error) { toast('Could not start tuning. ' + error.message, 6000); }
}
async function keepVersion(sid) {
  try {
    const kept = await api(`/api/stages/${T.stage.id}/keep`, { sid });
    toast(`Kept as “${kept.title}”. Open it in the editor to go on or export it.`, 5000, 'success');
    takeStage(await api('/api/stages/' + T.stage.id));
  } catch (error) { toast('Could not keep it. ' + error.message, 6000); }
}
async function discard(v, what) {
  if (!window.confirm(`Discard ${what}? Your original files are not touched.`)) return;
  try { takeStage(await api(`/api/stages/${T.stage.id}/discard`, { sid: v.sid })); } catch (error) { toast('Could not discard it. ' + error.message, 6000); }
}
async function openKept(sid) {
  if (sid === S.sess?.sid) { $('#backEditor').click(); return; }
  await openSession(sid);
}

// ------------------------------------------------------------------ buttons, keys and dropped files
$('#btnTakes').onclick = () => { if (!takesOpen()) showTakes(); };
$('#stagePick').onchange = event => { if (event.target.value) openStage(event.target.value); };
$('#stageNew').onclick = newStage;
$('#setupStart').onclick = startStage;
$('#tuneAll').onclick = tuneAll;
$('#tuneStyle').onchange = event => { $('#tuneHint').textContent = STYLE_HINT[event.target.value]; };
$('#tuneHint').textContent = STYLE_HINT[$('#tuneStyle').value];
$('#tuneKey').onchange = chooseKey;
$('#takesPlay').onclick = toggleTake;
$('#hearReference').onclick = () => choose(REFERENCE);
$('#takesLoop').onclick = () => setLoop(null);
$('#hearBacking').onchange = async () => { if ($('#hearBacking').checked) { try { ensureAudio(); await fetchSong('backing'); } catch (error) { toast('Could not load the backing.', 6000); } } setBackingSound(); };
$('#takesBackingGain').value = S.backing.gain;
$('#takesBackingGain').oninput = event => { T.play?.backing?.gain.gain.setTargetAtTime(+event.target.value, S.ac.currentTime, .02); };
for (const [button, input, kind] of [['#dropTakes', '#fileTakes', 'takes'], ['#addTakes', '#fileTakes', 'takes'], ['#pickReference', '#fileTakesReference', 'reference'], ['#pickBacking', '#fileTakesBacking', 'backing']]) {
  $(button).onclick = () => $(input).click();
  $(input).onchange = () => { const files = [...$(input).files]; $(input).value = ''; addFiles(files, kind); };
}
function dropOnTakes(files, target) {
  addFiles(files, target instanceof Element && target.closest('[data-song]')?.dataset.song || 'takes');
}
window.addEventListener('keydown', event => {
  if (!takesOpen() || S.busy || $('dialog[open]') || event.metaKey || event.ctrlKey || event.altKey) return;
  if (event.target instanceof Element && event.target.closest('input:not([type=checkbox]), select, textarea')) return;
  if (['?', '/', 'Tab', 'Enter'].includes(event.key)) return;
  event.stopImmediatePropagation();                     // the editor's keys mean nothing here
  const all = versionsOf(T.stage), at = all.findIndex(v => v.sid === T.sel);
  const go = v => { event.preventDefault(); if (v) choose(v.sid); };
  if (event.key === ' ') { event.preventDefault(); if (!event.repeat) toggleTake(); }
  else if (/^[1-9]$/.test(event.key)) go(all[+event.key - 1]);
  else if (event.key === 'ArrowDown') go(all[Math.min(all.length - 1, at + 1)]);
  else if (event.key === 'ArrowUp') go(all[Math.max(0, at - 1)]);
  else if (event.key === 'Escape' && T.range) setLoop(null);
}, true);
// More files dropped than a take and its reference: takes to compare.
async function takesFrom(files) {
  await showTakes();
  if (T.stage) newStage();
  addFiles(files);
}
// What the chat needs from the page.
const takesVersions = () => versionsOf(T.stage);
const takesPlaying = () => ({ sid: T.sel, at: Math.max(0, position()), loop: T.range });
const takesStage = () => takesOpen() ? T.stage?.id ?? '' : null;                    // null when another page is open
Object.assign(window, { takesStage, takesVersions, takesPlaying, chooseVersion: choose, showTakes, leaveTakes, dropOnTakes, takesFrom });          // what the rest of the page uses
const linked = new URLSearchParams(location.search).get('stage');
if (linked) showTakes(linked);
})();
