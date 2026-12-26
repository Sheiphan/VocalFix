// The Vocal chain page: finished versions of the tuned vocal, side by side, with every step open to change.
// The sound is made on the server (chains.py), so what plays here is what gets exported. Loaded after takes.js.
'use strict';
(() => {
const TUNED = 'tuned';
const V = {
  about: null, d: null, seen: '', sel: null, sid: null, made: new Map(), bufs: new Map(), range: null, pos: 0, play: null, timer: null, ask: 0,
  blind: null, waiting: new Set(), problem: new Map(), sent: 0, wanted: null,
};
const chainOpen = () => !$('#chain').hidden;
const root = path => `/api/session/${V.sid}/chain${path ?? ''}`;
const all = () => V.d?.versions ?? [];
const now = () => all().find(v => v.id === V.sel);
const keyOf = v => `${v.id}:${v.sig}`;
const dataOf = v => v && V.made.get(keyOf(v));
const latest = v => dataOf(v) ?? [...V.made].filter(([k]) => k.startsWith(v.id + ':')).pop()?.[1];         // while a change is being made, the one before it
const span = () => Math.max(.1, V.d?.seconds ?? 0);
const clock = t => { const x = Math.round(t * 10); return `${Math.floor(x / 600)}:${String(Math.floor(x / 10) % 60).padStart(2, '0')}.${x % 10}`; };
const sign = x => (x > 0 ? '+' : '') + x;
function button(text, run, cls = 'text-btn', picture) {
  const b = el('button', cls);
  b.type = 'button';
  if (picture) b.append(icon(picture));
  b.append(text);
  b.onclick = event => { event.stopPropagation(); run(event); };
  return b;
}

// ------------------------------------------------------------------ opening and closing the page
async function showChain(select) {
  if (S.busy) return;
  stop();
  leaveTakes();
  $('#welcome').hidden = $('#workspace').hidden = $('#sessionFiles').hidden = true;
  $('#chain').hidden = false;
  document.body.dataset.state = 'chain';
  $('#newSession').hidden = false;
  $('#backEditor').hidden = !S.sess;
  updateUndoButton();
  chatMoved();
  if (!S.sess) return showEmpty('Open a tuned vocal, and this page helps you finish its sound.');
  if ((S.sess.source ?? 'vocal') !== 'vocal') return showEmpty('This page works on vocals. The recording that is open was analysed as percussion or a mix.');
  if (V.sid !== S.sess.sid) { V.made.clear(); V.bufs.clear(); Object.assign(V, { d: null, seen: '', sel: null, range: null, pos: 0, blind: null }); }
  V.sid = S.sess.sid;
  busy(true, 'Listening to your vocal and measuring it…');
  try {
    V.about ??= await api('/api/chain');
    await saveAccepted(S.edits);                        // the chain starts from what is saved
    take(await api(root()), select);
    $('#chainEmpty').hidden = true;
    $('#chainStage').hidden = false;
    if (S.preview.length) toast('Your preview in the editor is not accepted yet, so it is not in here.', 5000);
  } catch (error) {
    showEmpty(error.message);
  } finally {
    busy(false);
  }
  chatMoved();
  look();
}
function leaveChain() {
  if (!chainOpen()) return;
  halt();
  clearTimeout(V.timer);
  $('#chain').hidden = true;
}
async function showEmpty(text) {
  $('#chainStage').hidden = true;
  $('#chainEmpty').hidden = false;
  $('#chainEmptyText').textContent = text;
  const list = $('#chainSessions');
  list.replaceChildren();
  let sessions = [];
  try { sessions = await api('/api/sessions'); } catch (error) { return; }
  list.replaceChildren(...sessions.slice(0, 6).map(s => {
    const b = button(s.title, async () => { await openSession(s.sid); if (S.sess?.sid === s.sid) showChain(); }, 'btn', 'wave');
    b.append(el('small', null, s.fixes ? plural(s.fixes, 'fix', 'fixes') : 'not tuned'));
    return b;
  }));
}
// Versions an agent makes show up by themselves.
async function look() {
  clearTimeout(V.timer);
  if (!chainOpen() || !V.d) return;
  if (!document.hidden && !S.busy && !V.sent) {
    const sid = V.sid, before = V.sent;
    try {
      const d = await api(root());
      if (sid === V.sid && chainOpen() && before === V.sent && !V.sent) take(d);
    } catch (error) { /* the server may be restarting: look again */ }
  }
  clearTimeout(V.timer);
  V.timer = setTimeout(look, 2500);
}

// ------------------------------------------------------------------ what there is
function take(d, select) {
  const text = JSON.stringify(d), first = !V.d;
  if (V.d && text === V.seen && !select) return;
  const known = new Set(all().map(v => v.id));
  V.d = d; V.seen = text;
  if (!first) {
    const fresh = d.versions.filter(v => !known.has(v.id) && v.by === 'agent');
    if (fresh.length) toast(`Ready to hear: ${fresh.map(v => v.label).join(', ')}.`, 4000, 'success');
  }
  if (select && all().some(v => v.id === select)) V.sel = select;
  if (!now()) { halt(); V.sel = all().at(-1).id; }
  if (V.blind && V.blind.length !== all().length) V.blind = null;
  show();
  gather();
}
function show() {
  const d = V.d;
  $('#chainTitle').textContent = d.title;
  $('#chainFrom').textContent = d.fixes ? `with ${plural(d.fixes, 'accepted fix', 'accepted fixes')}` : 'as sung: nothing is tuned yet';
  showVibes();
  showFound();
  showVersions();
  showSteps();
  showMoments();
  showExport();
  $('#chainTip').hidden = !!V.blind;
  for (const node of ['#chainFeel', '#chainFound']) $(node).classList.toggle('waiting', !!V.blind);
  $('#chainBackingRow').hidden = $('#chainBalanceRow').hidden = d.backing_db == null;
  if (document.activeElement !== $('#chainBalance')) $('#chainBalance').value = d.balance;
  $('#chainBalanceText').textContent = `${sign(+$('#chainBalance').value)} dB`;
  $('#chainBlind').hidden = d.versions.length < 2;
  $('#chainBlind').textContent = V.blind ? 'Stop the blind test' : 'Compare blind';
}
function showVibes() {
  $('#chainVibes').replaceChildren(...V.about.vibes.map(v => {
    const b = button(v.title, () => addVersion(v.id), 'vibe');
    b.append(el('small', null, v.says));
    b.classList.toggle('active', !V.blind && now()?.chain?.vibe === v.id);
    return b;
  }));
}
function showFound() {
  const { found, fine } = V.d;
  $('#chainFoundList').replaceChildren(...found.map(x => {
    const row = el('li'), head = el('b', null, x.what);
    row.append(head, el('span', `matters m-${x.matters.replaceAll(' ', '-')}`, x.matters === 'a lot' ? 'Matters a lot' : x.matters === 'some' ? 'Matters some' : 'Small'), el('small', null, x.measured));
    if (x.at.length) {
      const at = el('div', 'at');
      at.append(...x.at.map(t => button(clock(t), () => { setLoop([Math.max(0, t - .8), Math.min(span(), t + 1.2)]); if (!V.play) hear(V.sel); }, 'time')));
      row.append(at);
    }
    return row;
  }));
  $('#chainFine').textContent = (found.length ? 'Fine: ' : 'Nothing stands out. Fine: ') + fine.join('; ') + '.';
}

// ------------------------------------------------------------------ the versions
const rows = () => V.blind ? V.blind.map(id => all().find(v => v.id === id)) : all();
function showVersions() {
  $('#chainList').replaceChildren(...rows().map((v, i) => V.blind ? blindRow(v, i) : row(v, i + 1)));
  showNumbers();
  drawWaves();
}
function row(v, number) {
  const box = el('div', 'version' + (v.id === V.sel ? ' sel' : '')), pick = el('button', 'version-pick'), name = el('span', 'version-name');
  box.dataset.id = v.id;
  pick.type = 'button';
  pick.setAttribute('aria-pressed', v.id === V.sel);
  name.append(el('b', null, v.label));
  if (v.by === 'agent') name.append(el('span', 'badge-kept agent', 'Chat'));
  name.append(el('small', null, v.id === TUNED ? 'Before any chain' : v.note || (v.chain.vibe ? `${V.about.vibes.find(x => x.id === v.chain.vibe).title}, ${pct(v.chain.amount)}` : '')));
  pick.append(el('kbd', null, number < 10 ? String(number) : ''), name);
  pick.onclick = () => choose(v.id);
  const wave = el('canvas', 'version-wave');
  wave.onpointerdown = event => dragWave(event, wave, v.id);
  const acts = el('div', 'version-acts');
  if (v.id !== TUNED) acts.append(button('Copy', () => addVersion(null, v.id)), button('Discard', () => dropVersion(v)));
  box.append(pick, el('div', 'version-numbers'), wave, acts);
  return box;
}
function blindRow(v, i) {
  const box = el('div', 'version blind' + (v.id === V.sel ? ' sel' : '')), pick = el('button', 'version-pick'), name = el('span', 'version-name');
  box.dataset.id = v.id;
  pick.type = 'button';
  name.append(el('b', null, 'Version ' + String.fromCharCode(65 + i)));
  pick.append(el('kbd', null, String(i + 1)), name);
  pick.onclick = () => choose(v.id);
  const acts = el('div', 'version-acts');
  acts.append(button('I like this one', () => {
    V.blind = null; V.sel = v.id;
    show();
    toast(`You chose ${v.label}.`, 5000, 'success');
  }, 'btn sm success'));
  box.append(pick, acts);
  return box;
}
function showNumbers() {
  if (V.blind) return;
  for (const v of all()) {
    const box = $(`#chainList .version[data-id="${v.id}"] .version-numbers`), d = dataOf(v);
    if (!box) continue;
    if (V.problem.has(keyOf(v))) { box.replaceChildren(el('span', 'warn', V.problem.get(keyOf(v)))); continue; }
    if (!d) { box.replaceChildren(el('span', 'hint', latest(v) ? 'Updating…' : 'Making it…')); continue; }
    const c = d.check;
    if (!c?.after) { box.replaceChildren(el('span', 'hint', v.id === TUNED ? 'What you compare with' : '')); continue; }
    const line = (label, text) => { const s = el('span'); s.append(el('i', null, label), text); return s; };
    const moved = c.before.s_usual_db != null && c.after.s_usual_db != null ? Math.round(c.after.s_usual_db - c.before.s_usual_db) : null;
    box.replaceChildren(...[moved != null && line('S sounds', `${sign(moved)} dB`), line('Space', c.space_db < -50 ? 'none' : `${Math.round(-c.space_db)} dB under`)].filter(Boolean));
    if (c.warnings.length) {
      const w = el('span', 'warn', c.warnings.length === 1 ? 'One thing to check' : `${c.warnings.length} things to check`);
      w.title = c.warnings.join('\n');
      box.append(w);
    }
  }
}
// Fetch every version's sound, the chosen one first.
async function gather() {
  const ask = ++V.ask;
  ensureAudio();
  for (const v of [...all()].sort((a, b) => (b.id === V.sel) - (a.id === V.sel))) {
    if (ask !== V.ask || !chainOpen()) return;
    const had = V.bufs.has(keyOf(v));
    try { await fetchVersion(v); V.problem.delete(keyOf(v)); } catch (error) { V.problem.set(keyOf(v), error.message); }
    if (ask !== V.ask) return;
    showNumbers(); drawWaves(); showWarnings();
    if (!had && v.id === V.sel && V.play && V.play.key !== keyOf(v)) hear(v.id);            // it was changed while it plays
  }
}
const underway = new Map();
function fetchVersion(v) {
  const key = keyOf(v);
  if (V.bufs.has(key)) return Promise.resolve(V.bufs.get(key));
  if (!underway.has(key)) underway.set(key, (async () => {
    const d = await api(root(`/versions/${v.id}`));
    const buf = await loadBuf(root(`/versions/${v.id}/audio/${d.sig}`));
    const real = `${v.id}:${d.sig}`;
    const older = [...V.bufs.keys()].filter(k => k.startsWith(v.id + ':') && k !== real);
    for (const old of older.slice(0, Math.max(0, older.length - 1))) { V.bufs.delete(old); V.made.delete(old); }       // one step back is instant
    V.made.delete(real);                                // the newest goes last
    V.made.set(real, d); V.bufs.set(real, buf);
    return buf;
  })().finally(() => underway.delete(key)));
  return underway.get(key);
}

// ------------------------------------------------------------------ changing
// Changes go out one after another, so the last one always wins.
let queue = Promise.resolve();
function send(path, body, what = 'change that') {
  V.sent++;
  const run = queue.then(async () => {
    const d = await api(root(path), body ?? {});
    V.sent--;
    if (!V.sent || d.made) take(d, d.made);
    return d;
  }).catch(error => { V.sent = Math.max(0, V.sent - 1); toast(`Could not ${what}. ${error.message}`, 6000); });
  queue = run;
  return run;
}
async function addVersion(vibe, source) {
  if (V.blind) return;
  const there = vibe && all().find(v => v.chain?.vibe === vibe && v.by === 'singer' && !Object.keys(v.own).length && !v.chain.moments.length);
  if (there) return choose(there.id);                   // the same again would sound the same
  const playing = !!V.play;
  const d = await send('/versions', source ? { source } : { vibe }, 'make that');
  if (d?.made && playing) hear(d.made);
}
async function dropVersion(v) {
  if (!window.confirm(`Discard ${v.label}?`)) return;
  if (V.sel === v.id) halt();
  await send(`/versions/${v.id}/discard`, null, 'discard it');
}
const change = body => send(`/versions/${V.sel}`, body);

// ------------------------------------------------------------------ the steps of the chosen version
const shown = (value, unit) => unit === '%' ? pct(value) : unit === 'Hz' && value >= 1000 ? `${+(value / 1000).toFixed(2)} kHz` : unit === 'dB down' ? `${value} dB` : unit === 'dB' ? `${sign(value)} dB` : `${value}${unit ? ' ' + unit : ''}`;
function slider(label, value, spec, run, id) {
  const wrap = el('label', 'dial'), text = el('span', null, label), out = el('output', null, shown(value, spec.unit)), input = el('input');
  Object.assign(input, { type: 'range', min: spec.low, max: spec.high, step: spec.unit === '%' ? .05 : spec.unit === 'Hz' ? (spec.high > 6000 ? 100 : spec.high > 1000 ? 50 : 5) : spec.unit === 'ms' ? 5 : spec.unit === 's' ? .1 : spec.unit.startsWith('dB') ? .5 : 1 });
  input.value = value;
  input.dataset.id = id;
  input.oninput = () => { out.textContent = shown(+input.value, spec.unit); };
  input.onchange = () => run(+input.value);
  input.ondblclick = () => input.blur();
  wrap.append(text, out, input);
  return wrap;
}
function showSteps() {
  const v = now(), box = $('#chainEdit');
  box.hidden = !v?.chain || !!V.blind;                  // the settings would give a hidden name away
  if (box.hidden) return;
  if (box.contains(document.activeElement) && document.activeElement.matches('input[type=range]:active, #chainLabel')) return;       // don't pull a control out from under the hand
  const focused = box.contains(document.activeElement) ? document.activeElement.dataset.id : null;
  $('#chainLabel').value = v.label;
  $('#chainAmount').value = v.chain.amount;
  $('#chainAmountText').textContent = pct(v.chain.amount);
  $('#chainAmount').disabled = !v.chain.vibe;
  $('#chainReset').hidden = !Object.keys(v.own).length;
  $('#chainSteps').replaceChildren(...Object.entries(V.about.steps).map(([name, about]) => {
    const step = v.chain.steps[name], card = el('section', 'step' + (step.on ? '' : ' off')), head = el('label', 'step-head'), toggle = el('input');
    toggle.type = 'checkbox';
    toggle.checked = step.on;
    toggle.dataset.id = name;
    toggle.onchange = () => change({ settings: { [name + '.on']: toggle.checked } });
    head.append(toggle, el('b', null, about.title));
    if (Object.keys(v.own).some(k => k.startsWith(name + '.'))) head.append(el('span', 'own', 'Set by you'));
    card.append(head);
    if (step.why) card.append(el('p', 'hint', step.why));
    for (const [key, spec] of Object.entries(about.settings)) {
      if (key === 'ms' && step.note !== 'free' && V.d.tempo) continue;           // the beat decides
      if (key === 'note') {
        const wrap = el('label', 'dial'), pick = el('select');
        pick.append(...spec.choices.map(c => { const o = el('option', null, c === 'free' ? 'Free' : c); o.value = c; return o; }));
        pick.value = step.note;
        pick.dataset.id = `${name}.${key}`;
        pick.onchange = () => change({ settings: { 'echo.note': pick.value } });
        wrap.append(el('span', null, 'Time'), pick);
        if (!V.d.tempo) wrap.append(el('small', 'hint', 'No tempo yet: set one under Song setup in the editor, and echoes follow the beat.'));
        card.append(wrap);
        continue;
      }
      card.append(slider(spec.says, step[key], spec, value => change({ settings: { [`${name}.${key}`]: value } }), `${name}.${key}`));
    }
    return card;
  }));
  if (focused) box.querySelector(`[data-id="${focused}"]`)?.focus({ preventScroll: true });
  showWarnings();
}
function showWarnings() {
  const v = now(), list = V.blind || !v?.chain ? [] : dataOf(v)?.check?.warnings ?? [];
  $('#chainWarnings').hidden = !list.length;
  $('#chainWarnings').replaceChildren(...list.map(text => el('li', null, text)));
}

// ------------------------------------------------------------------ moments: effects on one line or word
function showMoments() {
  const v = now(), box = $('#chainMoments');
  box.hidden = !v?.chain || !!V.blind;                  // the settings would give a hidden name away
  if (box.hidden) return;
  const kinds = V.about.moments, list = v.chain.moments, line = m => V.d.phrases.findIndex(([a, b]) => Math.abs(a - m.start) < .06 && Math.abs(b - m.end) < .06) + 1;
  const put = moments => change({ moments });
  const spotOf = m => kinds[m.kind].at === 'end' ? m.end : m.start;
  $('#momentList').replaceChildren(...list.map((m, i) => [m, i]).sort((a, b) => spotOf(a[0]) - spotOf(b[0])).map(([m, i]) => {
    const r = el('li', m.on ? '' : 'off'), on = el('input'), kind = kinds[m.kind], spot = spotOf(m);
    on.type = 'checkbox';
    on.checked = m.on;
    on.setAttribute('aria-label', `${kind.title} at ${clock(spot)}`);
    on.onchange = () => put(list.map((x, k) => k === i ? { ...x, on: on.checked } : x));
    const words = el('span', 'moment-text');
    words.append(el('b', null, kind.title), el('small', null, `${line(m) ? `Line ${line(m)}. ` : ''}${m.why || kind.does + '.'}`));
    r.append(on, button(clock(spot), () => {
      const from = kind.at === 'start' ? m.start - 2.5 : kind.at === 'end' ? m.end - 1.5 : m.start - 1;
      setLoop([Math.max(0, from), Math.min(span(), kind.at === 'start' ? m.start + 1.5 : m.end + (kind.at === 'end' ? 3.5 : 1.5))]);
      if (!V.play) hear(V.sel);
    }, 'btn sm', 'play'), words);
    if (['echo', 'bloom', 'reverse'].includes(m.kind)) r.append(slider('Loudness', m.db, { low: -24, high: 0, unit: 'dB' }, db => put(list.map((x, k) => k === i ? { ...x, db } : x)), 'moment' + i));
    else r.append(el('span'));
    r.append(button('Remove', () => put(list.filter((_, k) => k !== i))));
    return r;
  }));
  $('#momentNone').hidden = list.length > 0;
  const kind = $('#momentKind'), where = $('#momentWhere'), was = where.value;
  if (!kind.options.length) kind.append(...Object.entries(kinds).map(([id, k]) => { const o = el('option', null, `${k.title}: ${k.does.toLowerCase()}`); o.value = id; return o; }));
  const option = (value, text) => { const o = el('option', null, text); o.value = value; return o; };
  where.replaceChildren(...(V.range ? [option('loop', `The looped part, ${clock(V.range[0])} to ${clock(V.range[1])}`)] : []), ...V.d.phrases.map(([a, b], i) => option(i, `Line ${i + 1}, ${clock(a)} to ${clock(b)}`)));
  if ([...where.options].some(o => o.value === was)) where.value = was;
}
$('#momentAdd').onclick = () => {
  const v = now(), at = $('#momentWhere').value, kind = $('#momentKind').value;
  if (!v?.chain) return;
  const [start, end] = at === 'loop' && V.range ? V.range : V.d.phrases[+at];
  change({ moments: [...v.chain.moments, { kind, start, end, on: true, db: V.about.moments[kind].db }] });
};
$('#momentIdeas').onclick = async () => {
  const d = await send(`/versions/${V.sel}/ideas`, null, 'suggest moments');
  if (d) toast(d.added ? `Added ${plural(d.added, 'moment')}. Listen to each, and turn off what you don't need.` : 'Nothing to add: the gaps between your lines are too short, or already have one.', 4500);
};

// ------------------------------------------------------------------ pictures
function canvasFor(node) {
  const { width, height } = node.getBoundingClientRect(), dpr = window.devicePixelRatio || 1;
  if (!width) return null;
  if (node.width !== Math.round(width * dpr)) node.width = Math.round(width * dpr);
  if (node.height !== Math.round(height * dpr)) node.height = Math.round(height * dpr);
  const c = node.getContext('2d');
  c.setTransform(dpr, 0, 0, dpr, 0, 0);
  c.clearRect(0, 0, width, height);
  return { c, w: width, h: height };
}
const MOMENT_COLOUR = { echo: '#7bdfff', bloom: '#c394ff', reverse: '#ffd166', telephone: '#ffa06b', dry: '#9291a9' };
function drawWaves() {
  if (!chainOpen() || !V.d || V.blind) return;
  const total = span(), at = position();
  for (const v of all()) {
    const node = $(`#chainList .version[data-id="${v.id}"] canvas`), d = latest(v), size = node && canvasFor(node);
    if (!size) continue;
    const { c, w, h } = size;
    if (d) {
      const bars = d.max.length, wide = d.seconds / total * w, top = Math.max(1e-3, ...d.max, ...d.min.map(x => -x));
      c.fillStyle = v.id !== V.sel ? '#66647c' : v.id === TUNED ? '#7bdfff' : '#55f3bc';
      d.max.forEach((m, i) => { const y0 = h / 2 * (1 - m / top), y1 = h / 2 * (1 - d.min[i] / top); c.fillRect(i / bars * wide, y0, Math.max(.8, wide / bars * .8), Math.max(1, y1 - y0)); });
    }
    for (const m of v.chain?.moments ?? []) if (m.on) {
      const kind = V.about.moments[m.kind].at, a = (kind === 'end' ? m.end : m.start) / total * w;
      c.fillStyle = MOMENT_COLOUR[m.kind];
      if (kind === 'line') c.fillRect(a, h - 3, Math.max(3, (m.end - m.start) / total * w), 3);
      else { c.beginPath(); c.arc(a, h - 5, 3.5, 0, 7); c.fill(); }
    }
    if (V.range) { c.fillStyle = '#ba9aff26'; c.fillRect(V.range[0] / total * w, 0, (V.range[1] - V.range[0]) / total * w, h); }
    c.fillStyle = '#fff';
    c.fillRect(at / total * w - .5, 0, 1.5, h);
  }
}
window.addEventListener('resize', drawWaves);

// ------------------------------------------------------------------ listening
function position() {
  if (!V.play) return V.pos;
  const at = V.play.from + Math.max(0, S.ac.currentTime - V.play.at), [a, b] = V.play.range;
  return at < b ? at : a + (at - a) % (b - a);
}
// Every version at the same loudness, and quiet enough that none clips, so a louder one doesn't win by being louder.
// Without that, each one plays at the level it would have in the song.
function level(v) {
  const heard = all().map(latest).filter(d => d?.lufs != null), d = dataOf(v) ?? latest(v), base = latest(all()[0]) ?? d;
  if (d?.lufs == null) return .5;
  const aim = Math.min(-17, ...heard.map(x => x.lufs - 1 - x.peak_db));
  return 10 ** ((aim - ($('#chainMatched').checked || V.blind ? d : base).lufs) / 20);
}
function backingLevel() {
  const base = latest(all()[0]);
  return base ? 10 ** ((base.sung_db - +$('#chainBalance').value - V.d.backing_db) / 20) * level(all()[0]) : 0;
}
function start(buf, volume) {
  const { range: [a, b] } = V.play, node = S.ac.createBufferSource(), gain = S.ac.createGain(), when = S.ac.currentTime + .01, from = position();
  const length = Math.max(1, Math.round((b - a) * buf.sampleRate)), part = S.ac.createBuffer(buf.numberOfChannels, length, buf.sampleRate), skip = Math.round(a * buf.sampleRate);
  for (let ch = 0; ch < buf.numberOfChannels; ch++) part.copyToChannel(buf.getChannelData(ch).subarray(skip, skip + length), ch);
  node.buffer = part;
  node.loop = true;
  gain.gain.setValueAtTime(0, when);
  gain.gain.linearRampToValueAtTime(volume, when + .02);
  node.connect(gain).connect(S.ac.destination);
  node.start(when, Math.max(0, from + .01 - a) % (b - a));
  return { node, gain };
}
function hush(sound) {
  if (!sound) return;
  const t = S.ac.currentTime;
  sound.gain.gain.cancelScheduledValues(t);
  sound.gain.gain.setTargetAtTime(0, t, .008);
  sound.node.stop(t + .06);
}
async function hear(id) {
  const v = all().find(x => x.id === id), ask = V.wanted = {};
  if (!v) return;
  ensureAudio();
  let buf;
  try {
    await fetchVersion(all()[0]);                       // the others are measured against it
    buf = await fetchVersion(v);
    if (V.d.backing && $('#chainBacking').checked) await fetchBacking();
  } catch (error) { return toast('Could not play that. ' + error.message, 6000); }
  if (ask !== V.wanted || !chainOpen()) return;
  if (!V.play) {
    const range = V.range ?? [0, span()], from = V.pos >= range[0] && V.pos < range[1] - .05 ? V.pos : range[0];
    V.play = { range, from, at: S.ac.currentTime, voice: null, backing: null };
    requestAnimationFrame(follow);
  }
  hush(V.play.voice);
  V.play.key = keyOf(v);
  V.play.voice = start(buf, level(v));
  setBacking();
  $('#chainPlay').setAttribute('aria-pressed', 'true');
  $('#chainPlay span').textContent = 'Stop';
}
async function fetchBacking() {
  const key = `${V.sid}:backing`;
  if (!V.bufs.has(key)) V.bufs.set(key, S.sess?.sid === V.sid && S.backing.buf ? S.backing.buf : await loadBuf((await api(`/api/sessions/${V.sid}/open`, {})).backing.url));
  return V.bufs.get(key);
}
function setBacking() {
  if (!V.play) return;
  const buf = V.bufs.get(`${V.sid}:backing`), on = V.d.backing_db != null && $('#chainBacking').checked && buf;
  if (on && !V.play.backing) V.play.backing = start(buf, backingLevel());
  else if (on) V.play.backing.gain.gain.setTargetAtTime(backingLevel(), S.ac.currentTime, .03);
  else { hush(V.play.backing); V.play.backing = null; }
}
function halt() {
  V.wanted = null;
  if (!V.play) return;
  V.pos = position();
  hush(V.play.voice); hush(V.play.backing);
  V.play = null;
  $('#chainPlay').setAttribute('aria-pressed', 'false');
  $('#chainPlay span').textContent = 'Play';
  drawWaves(); tick();
}
const tick = () => { $('#chainClock').textContent = fmtClock(position()); };
function follow() {
  if (!V.play || !chainOpen()) return;
  drawWaves(); tick();
  requestAnimationFrame(follow);
}
const toggle = () => V.play ? halt() : V.sel && hear(V.sel);
function choose(id) {
  if (V.sel === id && !V.play) return hear(id);
  V.sel = id;
  show();
  hear(id);
}
function restart() {
  if (!V.play) { drawWaves(); tick(); return; }
  halt();
  if (V.range) V.pos = V.range[0];
  hear(V.sel);
}
function setLoop(range) {
  V.range = range;
  $('#chainLoop').hidden = !range;
  $('#chainLoopText').textContent = range ? `Looping ${clock(range[0])} to ${clock(range[1])}` : '';
  if (range) V.pos = range[0];
  showMoments();
  restart();
}
// Drag across a wave to loop that part, or click to go there.
function dragWave(event, node, id) {
  event.preventDefault();
  const box = node.getBoundingClientRect(), at = e => clamp((e.clientX - box.left) / box.width, 0, 1) * span(), from = at(event), before = V.range;
  try { node.setPointerCapture(event.pointerId); } catch (error) { /* a made-up pointer */ }
  let moved = false;
  node.onpointermove = e => { const to = at(e); if (moved || Math.abs(to - from) > span() * .01) { moved = true; V.range = [Math.min(from, to), Math.max(from, to)]; drawWaves(); } };
  node.onpointerup = node.onpointercancel = () => {
    node.onpointermove = node.onpointerup = node.onpointercancel = null;
    const playing = !!V.play;
    if (moved && V.range[1] - V.range[0] >= .2) setLoop(V.range);
    else {
      V.range = before;
      if (before && (from < before[0] || from > before[1])) setLoop(null);
      halt();
      V.pos = from;
      drawWaves(); tick();
    }
    if (V.sel !== id) choose(id); else if (playing && !V.play) hear(id);
  };
}
function toggleBlind() {
  halt();
  if (V.blind) V.blind = null;
  else {
    const ids = all().map(v => v.id);
    for (let i = ids.length - 1; i > 0; i--) { const k = Math.floor(Math.random() * (i + 1)); [ids[i], ids[k]] = [ids[k], ids[i]]; }
    V.blind = ids;
    V.sel = ids[0];
  }
  show();
}

// ------------------------------------------------------------------ files for a DAW
function showExport() {
  const v = now();
  $('#chainExport').hidden = !v?.chain || !!V.blind;
  if ($('#chainExport').hidden) return;
  $('#chainExportName').textContent = v.label;
  $('#partMix').disabled = V.d.backing_db == null;
  $('#partMix').closest('label').hidden = V.d.backing_db == null;
}
$('#chainFolder').value = localStorage.getItem('vf_folder') || '';
$('#btnChainExport').onclick = async () => {
  const parts = $$('#chainParts input:checked').filter(i => !i.closest('label').hidden).map(i => i.value), folder = $('#chainFolder').value.trim();
  if (!parts.length) return toast('Choose at least one file.');
  localStorage.setItem('vf_folder', folder);
  await queue;
  busy(true, 'Making your files…');
  try {
    const d = await api(root('/export'), { version: V.sel, parts, folder: folder || null, loose: desktop && !folder });
    const result = $('#chainExportResult'), list = el('ul');
    result.replaceChildren(el('strong', null, `Exported ${plural(d.files.length, 'file')}`), list);
    if (d.saved_to.length) {
      list.append(...d.saved_to.map(path => {
        const li = el('li'), name = path.split('/').pop();
        if (desktop && name.endsWith('.wav')) li.append(dragButton(path, name)); else li.textContent = name;
        return li;
      }));
      result.append(el('div', 'hint', `Saved in ${d.saved_to[0].split('/').slice(0, -1).join('/')}`));
      if (desktop) result.append(button('Show in Finder', () => native({ action: 'show', path: d.saved_to[0] }), 'btn sm', 'folder'));
    } else list.append(...d.files.map(name => el('li', null, name)));
    if (!desktop) {
      const link = el('a', 'btn sm success');
      link.href = d.download;
      link.download = d.name;
      link.append(icon('download'), 'Download again');
      result.append(link);
      link.click();
    }
    toast('Exported. All files start together, so drop them in at the start of your project.', 4500, 'success');
  } catch (error) { toast('Could not export. ' + error.message, 6000); } finally { busy(false); }
};
function dragButton(path, name) {
  const drag = button(name, () => toast('Hold the button and drag it into your DAW.'), 'btn sm drag-out', 'wave');
  let from = null;
  drag.onpointerdown = event => { from = [event.clientX, event.clientY]; };
  drag.onpointermove = event => {
    if (!from || !(event.buttons & 1) || Math.hypot(event.clientX - from[0], event.clientY - from[1]) < 4) return;
    from = null;
    native({ action: 'drag', path });
  };
  return drag;
}

// ------------------------------------------------------------------ buttons and keys
$('#btnChain').onclick = () => { if (!chainOpen()) showChain(); };
$('#chainNew').onclick = () => $('#newSession').click();
$('#chainPlay').onclick = toggle;
$('#chainLoop').onclick = () => setLoop(null);
$('#chainBlind').onclick = toggleBlind;
$('#chainMatched').onchange = () => { if (V.play) hear(V.sel); };
$('#chainBacking').onchange = async () => { if ($('#chainBacking').checked && V.play) { try { await fetchBacking(); } catch (error) { toast('Could not load the backing.', 6000); } } setBacking(); };
$('#chainBalance').oninput = () => { $('#chainBalanceText').textContent = `${sign(+$('#chainBalance').value)} dB`; setBacking(); };
$('#chainBalance').onchange = async () => { try { V.d.balance = (await api(root('/balance'), { db: +$('#chainBalance').value })).balance; } catch (error) { toast(error.message, 5000); } };
$('#chainAmount').oninput = () => { $('#chainAmountText').textContent = pct(+$('#chainAmount').value); };
$('#chainAmount').onchange = () => change({ amount: +$('#chainAmount').value });
$('#chainReset').onclick = () => change({ reset: true });
$('#chainLabel').onchange = () => { const label = $('#chainLabel').value.trim(); if (label) change({ label }); else $('#chainLabel').value = now().label; };
$('#chainLabel').onkeydown = event => { if (event.key === 'Enter') event.target.blur(); };
window.addEventListener('keydown', event => {
  if (!chainOpen() || S.busy || $('dialog[open]') || event.metaKey || event.ctrlKey || event.altKey) return;
  if (event.target instanceof Element && event.target.closest('input:not([type=checkbox]):not([type=range]), select, textarea')) return;
  if (['?', '/', 'Tab', 'Enter'].includes(event.key)) return;
  const ranged = event.target instanceof Element && event.target.closest('input[type=range]');
  if (ranged && event.key.startsWith('Arrow')) return;
  event.stopImmediatePropagation();                     // the editor's keys mean nothing here
  if (!V.d || $('#chainStage').hidden) return;
  const list = rows(), at = list.findIndex(v => v.id === V.sel), go = v => { event.preventDefault(); if (v) choose(v.id); };
  if (event.key === ' ') { event.preventDefault(); if (!event.repeat) toggle(); }
  else if (/^[1-9]$/.test(event.key)) go(list[+event.key - 1]);
  else if (event.key === 'ArrowDown') go(list[Math.min(list.length - 1, at + 1)]);
  else if (event.key === 'ArrowUp') go(list[Math.max(0, at - 1)]);
  else if (event.key === 'Escape' && V.range) setLoop(null);
}, true);
// What the rest of the page uses.
Object.assign(window, { showChain, leaveChain, chainOpen, chooseChain: id => { if (chainOpen() && V.d) { if (all().some(v => v.id === id)) choose(id); else send_look(id); } else showChain(id); },
  chainPlaying: () => ({ sid: V.sel, at: Math.max(0, position()), loop: V.range, page: 'chain' }) });
async function send_look(id) { try { take(await api(root()), id); hear(id); } catch (error) { toast(error.message, 5000); } }
})();
