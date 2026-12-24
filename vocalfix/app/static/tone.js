// Tone: EQ and overtone levels for the selected notes, drawn over how they were sung. Loaded last.
'use strict';

const TONE = {
  eq: { keys: Array.from({ length: 8 }, (_, i) => `eq_${i + 1}`), names: ['80', '160', '320', '640', '1.25k', '2.5k', '5k', '10k'], profile: 'bands' },
  over: { keys: Array.from({ length: 9 }, (_, i) => `over_${i + 1}`), names: ['1', '2', '3', '4', '5', '6', '7', '8', '9+'], profile: 'overtones' },
};
const TONE_HZ = [80, 160, 320, 640, 1250, 2500, 5000, 10000], TONE_MAX = 24, TONE_VIEW = 18;
const TONE_PRESETS = {
  eq: { Warmer: [0, 2, 3, 1, 0, -1.5, -2.5, -2], Brighter: [0, 0, -1, 0, 1, 2.5, 3.5, 3], Clearer: [-4, -1.5, -3, -1, 1, 3, 1.5, 0], 'Less nasal': [0, 0, 0, -1.5, -4, -1, 0, 0], 'More air': [0, 0, 0, 0, 0, 0, 2, 5] },
  over: { Fuller: [4, 3, 0, 0, 0, 0, 0, 0, 0], Softer: [2, 0, -1, -2, -3, -4, -5, -6, -7], Edgier: [-2, 0, 1, 2, 3, 3, 3, 3, 2], Hollow: [0, -9, 0, -9, 0, -9, 0, -9, 0] },
};
const toneDialog = $('#toneDialog'), toneCanvas = $('#toneGraph');
let toned = { mode: 'eq', notes: [], values: {}, touched: new Set(), profile: null, focus: 0, drag: false };
const toneSet = () => TONE[toned.mode];
const toneMixed = key => !toned.touched.has(key) && toned.notes.some(n => shapeOf(n)[key] !== shapeOf(toned.notes[0])[key]);

async function openTone() {
  const notes = [...selectedNotes(), ...chosenElsewhere()];
  if (!notes.length) return toast('Select a note first.');
  const first = shapeOf(notes[0]);
  const mine = toned = { mode: hasPitchAnalysis() ? toned.mode : 'eq', notes, touched: new Set(), profile: null, focus: 0, drag: false,
    values: Object.fromEntries([...TONE.eq.keys, ...TONE.over.keys].map(key => [key, first[key]])) };
  $('#toneModes').hidden = !hasPitchAnalysis();
  $('#toneInfo').textContent = notes.length === 1
    ? `${hasPercussion() ? 'Hit' : noteLabel(displayedNotePitch(notes[0]))} at ${fmt(notes[0].start)}`
    : `${plural(notes.length, hasPercussion() ? 'hit' : 'note')}. Only the points you change apply to all of them.`;
  showTone();
  toneDialog.showModal();
  drawTone();
  const tracks = {};
  for (const n of notes) (tracks[n.sid ?? S.sess.sid] ??= []).push(n.own ?? n.i);
  try {
    const profile = await api(`/api/session/${S.sess.sid}/tone`, { tracks });
    if (toned !== mine) return;
    toned.profile = profile;
    showTone();
  } catch (error) {
    if (toned === mine) $('#toneInfo').textContent = error.message;
  }
}
function setTone(i, value) {
  const key = toneSet().keys[i];
  toned.focus = i;
  toned.values[key] = Math.round(clamp(value, -TONE_MAX, TONE_MAX) * 2) / 2;
  toned.touched.add(key);
}
function showTone() {
  const { keys, names } = toneSet(), eq = toned.mode === 'eq';
  for (const button of $$('[data-tone-mode]')) button.setAttribute('aria-pressed', button.dataset.toneMode === toned.mode);
  if ($('#toneValues').dataset.mode !== toned.mode) {
    $('#toneValues').dataset.mode = toned.mode;
    $('#toneValues').replaceChildren(...keys.map((key, i) => {
      const label = el('label', null, names[i]), input = el('input');
      Object.assign(input, { type: 'number', min: -TONE_MAX, max: TONE_MAX, step: 0.5 });
      input.setAttribute('aria-label', eq ? `${names[i]} Hz, dB` : i ? `Overtone ${names[i]}, dB` : 'Fundamental, dB');
      input.oninput = () => { if (input.value !== '' && Number.isFinite(+input.value)) { setTone(i, +input.value); drawTone(); showToneButtons(); } };
      input.onchange = showTone;
      input.onfocus = () => { toned.focus = i; drawTone(); };
      label.append(input);
      return label;
    }));
    $('#tonePresets').replaceChildren(...Object.entries(TONE_PRESETS[toned.mode]).map(([name, values]) => {
      const chip = el('button', 'chip', name);
      chip.type = 'button';
      chip.onclick = () => { values.forEach((v, i) => setTone(i, v)); showTone(); };
      return chip;
    }));
  }
  $$('#toneValues input').forEach((input, i) => {
    const mixed = toneMixed(keys[i]);
    input.value = mixed ? '' : toned.values[keys[i]];
    input.placeholder = mixed ? 'Mixed' : '0';
  });
  $('#toneHint').textContent = eq
    ? 'Drag a point up to boost or down to cut. Double-click to reset it. Frequencies are in Hz.'
    : 'Each bar is one overtone of the sung pitch, and 1 is the pitch itself. Drag up or down, double-click to reset.';
  $('#toneMatch').hidden = !eq;
  showToneButtons();
  drawTone();
}
function showToneButtons() {
  $('#toneMatch').disabled = !toned.profile?.chosen || !toned.profile.rest;
  $('#toneApply').disabled = !toned.touched.size;
  $('#toneReset').disabled = ![...TONE.eq.keys, ...TONE.over.keys].some(key => toned.values[key] || toneMixed(key));
}

// ------------------------------------------------------------------ the graph
const toneBox = () => ({ w: toneCanvas.clientWidth, h: toneCanvas.clientHeight, left: 30, right: 10, top: 10, bottom: 20 });
function toneX(i) {
  const { w, left, right } = toneBox(), wide = w - left - right;
  return toned.mode === 'eq' ? toneHzX(TONE_HZ[i]) : left + wide * (i + 0.5) / 9;
}
function toneHzX(hz) {
  const { w, left, right } = toneBox();
  return left + (w - left - right) * Math.log(hz / 50) / Math.log(16000 / 50);
}
const toneY = db => { const { h, top, bottom } = toneBox(), v = clamp(db, -TONE_MAX, TONE_MAX); return top + (h - top - bottom) * (0.5 - v / (2 * TONE_MAX)); };
const toneDb = y => { const { h, top, bottom } = toneBox(); return (0.5 - (y - top) / (h - top - bottom)) * 2 * TONE_MAX; };
// What the filter does between the points: straight lines over octaves, flat past the ends.
function toneCurve(hz) {
  const values = TONE.eq.keys.map(key => toned.values[key]), i = TONE_HZ.findLastIndex(f => f <= hz);
  if (i < 0) return values[0];
  if (i >= 7) return values[7];
  return values[i] + (values[i + 1] - values[i]) * Math.log(hz / TONE_HZ[i]) / Math.log(TONE_HZ[i + 1] / TONE_HZ[i]);
}
function drawTone() {
  if (!toneDialog.open) return;
  const { w, h, left, right, top, bottom } = toneBox(), dpr = devicePixelRatio || 1, c = toneCanvas.getContext('2d');
  toneCanvas.width = w * dpr; toneCanvas.height = h * dpr;
  c.scale(dpr, dpr);
  c.fillStyle = '#0b0b13'; c.fillRect(0, 0, w, h);
  c.font = '10px ui-monospace, Menlo, monospace';
  for (let db = -TONE_VIEW; db <= TONE_VIEW; db += 6) {
    c.fillStyle = db ? '#ffffff0d' : '#ffffff30'; c.fillRect(left, Math.round(toneY(db)), w - left - right, 1);
    c.fillStyle = '#9291a9'; c.textAlign = 'right'; if (db % 12 === 0 || !db) c.fillText(signed(db), left - 5, toneY(db) + 3);
  }
  const { keys, names, profile } = toneSet(), eq = toned.mode === 'eq', sound = toned.profile?.chosen, floor = h - bottom;
  const rise = (db, peak) => floor - clamp((db - peak + 60) / 60, 0, 1) * (h - top - bottom) * 0.9;     // the top 60 dB of the sound
  if (sound && eq) {
    const peak = Math.max(...sound.db), xs = sound.hz.map(toneHzX);
    const trace = add => { c.beginPath(); xs.forEach((x, i) => c[i ? 'lineTo' : 'moveTo'](x, rise(sound.db[i] + (add ? toneCurve(sound.hz[i]) : 0), peak))); };
    trace(false); c.lineTo(xs.at(-1), floor); c.lineTo(xs[0], floor); c.closePath(); c.fillStyle = '#7bdfff24'; c.fill();
    trace(true); c.strokeStyle = '#55f3bc90'; c.lineWidth = 1; c.stroke();
  } else if (sound?.[profile]) {
    const peak = Math.max(...sound[profile]), wide = (w - left - right) / 9 * 0.6;
    sound[profile].forEach((db, i) => {
      c.fillStyle = '#7bdfff24'; c.fillRect(toneX(i) - wide / 2, rise(db, peak), wide, floor - rise(db, peak));
      c.fillStyle = '#55f3bc90'; c.fillRect(toneX(i) - wide / 2, rise(db + toned.values[keys[i]], peak), wide, 1.5);
    });
  }
  c.strokeStyle = '#ba9aff'; c.lineWidth = 2; c.beginPath();
  if (eq) keys.forEach((key, i) => { if (!i) c.moveTo(left, toneY(toned.values[key])); c.lineTo(toneX(i), toneY(toned.values[key])); if (i === 7) c.lineTo(w - right, toneY(toned.values[key])); });
  else keys.forEach((key, i) => { c.moveTo(toneX(i), toneY(0)); c.lineTo(toneX(i), toneY(toned.values[key])); });
  c.stroke();
  keys.forEach((key, i) => {
    const x = toneX(i), y = toneY(toned.values[key]);
    c.beginPath(); c.arc(x, y, i === toned.focus ? 6 : 4.5, 0, 7);
    c.fillStyle = toneMixed(key) ? '#0b0b13' : toned.values[key] ? '#ba9aff' : '#faf9ff'; c.fill();
    c.strokeStyle = '#ba9aff'; c.lineWidth = 1.5; c.stroke();
    c.fillStyle = '#9291a9'; c.textAlign = 'center'; c.fillText(names[i], x, h - 6);
  });
}
function tonePoint(e) {
  const r = toneCanvas.getBoundingClientRect(), x = e.clientX - r.left;
  const i = toneSet().keys.reduce((best, _, k) => Math.abs(toneX(k) - x) < Math.abs(toneX(best) - x) ? k : best, 0);
  return { i, y: e.clientY - r.top };
}
toneCanvas.onpointerdown = e => {
  if (e.button) return;
  const { i, y } = tonePoint(e), from = toned.values[toneSet().keys[i]];
  toned.focus = i;
  toned.drag = { y, from, on: Math.abs(toneY(from) - y) < 12 };          // grabbing the point never makes it jump
  toneCanvas.setPointerCapture(e.pointerId);
  if (!toned.drag.on) { setTone(i, toneDb(y)); toned.drag = { y, from: toneDb(y), on: true }; }
  showTone();
};
toneCanvas.onpointermove = e => {
  if (!toned.drag) return;
  const { y } = tonePoint(e);
  if (y === toned.drag.y) return;
  setTone(toned.focus, toned.drag.from + toneDb(y) - toneDb(toned.drag.y));
  showTone();
};
toneCanvas.onpointerup = toneCanvas.onpointercancel = () => { toned.drag = false; };
toneCanvas.ondblclick = e => { setTone(tonePoint(e).i, 0); showTone(); };

// ------------------------------------------------------------------ buttons
$('#btnTone').onclick = openTone;
$$('[data-tone-mode]').forEach(button => button.onclick = () => { toned.mode = button.dataset.toneMode; toned.focus = 0; showTone(); });
// Bring the average EQ of these notes toward the rest of the take. Overall level is left to Gain.
$('#toneMatch').onclick = () => {
  const { chosen, rest } = toned.profile, loud = Math.max(...rest.bands);
  const gap = rest.bands.map((db, i) => db - chosen.bands[i]), used = rest.bands.map((db, i) => db > loud - 50 && chosen.bands[i] > -100);
  const weight = rest.bands.map((db, i) => used[i] ? 1 : 0), total = weight.reduce((a, b) => a + b, 0);
  if (!total) return toast('There is too little sound here to compare.');
  const mean = gap.reduce((sum, g, i) => sum + g * weight[i], 0) / total;
  gap.forEach((g, i) => setTone(i, used[i] ? clamp(g - mean, -9, i ? 9 : 0) : 0));       // boosting 80 Hz mostly raises rumble
  showTone();
};
$('#toneReset').onclick = () => {
  for (const key of [...TONE.eq.keys, ...TONE.over.keys]) if (toned.values[key] || toneMixed(key)) { toned.values[key] = 0; toned.touched.add(key); }
  showTone();
};
$('#toneForm').onsubmit = editorAction('tone', e => {
  e.preventDefault();
  toneDialog.close();
  if (!toned.touched.size) return;
  return shapeAll(toned.notes, Object.fromEntries([...toned.touched].map(key => [key, toned.values[key]])));
});
addEventListener('resize', drawTone);
