// The Home page: carry on with the last song, start something new, or find earlier work. Loaded after chain.js.
'use strict';
(() => {
const SHOWN = 8;
const H = { work: [], last: null, all: false, waves: new Map(), hearing: null, drawn: new Map() };
const player = new Audio();
player.preload = 'none';
const homeOpen = () => !$('#home').hidden;
const isOpen = item => item.kind === 'session' && item.sid === S.sess?.sid;

// ------------------------------------------------------------------ opening and closing the page
async function showHome() {
  if (S.busy) return;
  stop();
  goPage('home');
  try {
    if (S.sess) await saveAccepted(S.edits);              // so the counts here are the ones in the editor
    H.work = await api('/api/home');
  } catch (error) {
    toast('Could not list your work. ' + error.message, 6000);
  }
  if (!homeOpen()) return;                                // something else was opened meanwhile
  if (!H.work.length) return firstTime();
  show();
}
// Nothing here yet: the start page is the home page.
function firstTime() {
  setView(false);
  $('#backEditor').disabled = true;
  $('#newSession').removeAttribute('aria-current');
  $('#btnHome').setAttribute('aria-current', 'page');
}
function leaveHome() { hush(); }
async function openLatest() {
  const last = (H.work.length ? H.work : await api('/api/home')).find(item => item.kind === 'session');
  if (last) await openSession(last.sid); else $('#newSession').click();
}
async function openItem(item, page) {
  if (item.kind === 'takes') return showTakes(item.id);
  await openSession(item.sid);
  if (page === 'chain' && S.sess?.sid === item.sid) await showChain();
}

// ------------------------------------------------------------------ what there is
function when(seconds) {
  const then = new Date(seconds * 1000), day = d => new Date(d.getFullYear(), d.getMonth(), d.getDate());
  const days = Math.round((day(new Date()) - day(then)) / 864e5);
  if (days < 2) return (days < 1 ? 'Today ' : 'Yesterday ') + then.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  return then.toLocaleDateString([], { day: 'numeric', month: 'short', ...(then.getFullYear() === new Date().getFullYear() ? {} : { year: 'numeric' }) });
}
const called = item => item.title.replace(/\.(wav|mp3|flac|aiff?|m4a)$/i, '');     // a song reads better without its file ending
const long = item => item.duration && fmtClock(item.duration).replace(/\.\d+$/, '');
const fixes = item => item.fixes ? plural(item.fixes, 'fix', 'fixes') : 'Not tuned';
const versions = item => item.versions ? plural(item.versions, 'version') : 'Not started';
function show() {
  $('#backEditor').disabled = false;
  const last = H.work.find(isOpen) ?? H.work.find(item => item.kind === 'session');
  $('#homeLast').hidden = !last;
  H.last = last;
  H.drawn.clear();
  if (last) {
    $('#lastTitle').textContent = called(last);
    $('#lastAbout').textContent = [when(last.changed), long(last), fixes(last), last.versions && `${versions(last)} in the vocal chain`].filter(Boolean).join('  ·  ');
    $('#lastEditor').onclick = () => openItem(last);
    $('#lastChain').onclick = () => openItem(last, 'chain');
    hearButton($('#lastHear'), last);
    wave($('#lastWave'), last, true);
    $('#lastMore').replaceChildren(menu(last, $('#lastTitle')));
  }
  list();
}
function list() {
  const query = $('#sessionSearch').value.trim().toLowerCase();
  const found = H.work.filter(item => (query || item !== H.last) && [item.title, item.take_name, item.reference_name].some(text => text?.toLowerCase().includes(query)));
  const shown = H.all || query ? found : found.slice(0, SHOWN);
  $('#workList').replaceChildren(...shown.map(item => workRow(item)));
  if (!found.length) $('#workList').append(el('p', 'hint', query ? 'Nothing with that name.' : 'Other songs you work on are listed here.'));
  $('#sessionSearch').hidden = H.work.length <= 4;
  $('#workMore').hidden = shown.length === found.length;
  $('#workMore').textContent = `Show all ${found.length}`;
}
// One song or one set of takes. The Vocal chain page uses the same row to choose a vocal.
function workRow(item, page) {
  const row = el('div', 'work-row' + (isOpen(item) ? ' current' : '')), takes = item.kind === 'takes';
  const hear = el('button', 'hear'), canvas = el('canvas');
  hear.type = 'button';
  hearButton(hear, item);
  const name = el('button', 'work-name');
  name.type = 'button';
  name.append(el('b', null, called(item)), el('small', null, takes ? 'Several takes of one part' : [long(item), item.tracks > 1 && plural(item.tracks, 'track'),
    item.reference_name && 'reference', item.backing_name && 'backing'].filter(Boolean).join(' · ')));
  name.onclick = () => openItem(item, page);
  const go = (title, detail, to, on) => {
    const b = el('button', 'work-go' + (on ? ' on' : ''));
    b.type = 'button';
    b.append(el('b', null, title), el('small', null, detail));
    b.onclick = () => openItem(item, to);
    return b;
  };
  row.append(hear, canvas, name);
  if (takes) row.append(go('Takes', plural(item.takes, 'take') + (item.kept ? ', one kept' : ''), 'takes', true), el('span'));
  else row.append(go('Editor', fixes(item), 'session', item.fixes), go('Vocal chain', versions(item), 'chain', item.versions));
  row.append(el('time', null, when(item.changed)), takes || page ? el('span') : menu(item, name));
  wave(canvas, item, false);
  return row;
}
function menu(item, name) {
  const box = el('details', 'work-more'), open = el('summary'), acts = el('div');
  open.append(icon('more'));
  open.setAttribute('aria-label', `More for ${item.title}`);
  const act = (text, run) => { const b = el('button', null, text); b.type = 'button'; b.onclick = () => { box.open = false; run(); }; return b; };
  const keep = el('a', null, 'Save a copy');
  keep.href = `/api/sessions/${item.sid}/package`;
  keep.download = `${item.title} (${item.tracks > 1 ? 'song' : 'session'}).zip`;
  keep.title = 'Everything in one file, to back up or open on another computer';
  keep.onclick = () => { box.open = false; };
  acts.append(act('Rename', () => rename(item, name)), keep);
  if (isOpen(item)) {
    const swap = act('Replace the audio…', () => $('#fileReplace').click());
    swap.title = 'Swap this take for another version of the same recording, such as a cleaned one, and keep every fix';
    acts.append(swap);
  }
  box.append(open, acts);
  return box;
}
function rename(item, name) {
  const input = el('input');
  Object.assign(input, { value: item.title, maxLength: 120, className: 'work-rename' });
  input.setAttribute('aria-label', 'Name');
  name.replaceWith(input);
  input.select();
  let done = false;
  const finish = async save => {
    if (done) return;
    done = true;
    if (save && input.value.trim() !== item.title) {
      try { item.title = (await api(`/api/sessions/${item.sid}/title`, { title: input.value })).title; } catch (error) { toast('Could not rename it. ' + error.message, 6000); }
    }
    input.replaceWith(name);
    show();
  };
  input.onblur = () => finish(true);
  input.onkeydown = event => {
    if (event.key !== 'Enter' && event.key !== 'Escape') return;
    event.preventDefault();
    event.stopPropagation();
    finish(event.key === 'Enter');
  };
}

// ------------------------------------------------------------------ the pictures, and hearing which song it was
async function wave(canvas, item, big) {
  const key = item.sid + item.changed;
  H.drawn.set(canvas, { item, big });
  try {
    if (!H.waves.has(key)) H.waves.set(key, api(`/api/home/${item.sid}/wave`));
    const d = await H.waves.get(key);
    if (H.drawn.has(canvas)) { H.drawn.get(canvas).d = d; draw(canvas); }
  } catch (error) { H.waves.delete(key); }                 // a row without its picture still opens
}
function draw(canvas) {
  const { d, big, item } = H.drawn.get(canvas) ?? {}, w = canvas.clientWidth, h = canvas.clientHeight;
  if (!d || !w) return;
  const ratio = devicePixelRatio, g = canvas.getContext('2d'), step = big ? 4 : 3, bar = 2, count = Math.floor(w / step);
  canvas.width = w * ratio; canvas.height = h * ratio;
  g.scale(ratio, ratio);
  const hearing = H.hearing === item.sid, played = hearing ? player.currentTime / d.seconds : 0;
  const colours = g.createLinearGradient(0, 0, w, 0);
  for (const [at, colour] of [[0, '#5bc9ff'], [.48, '#9573ff'], [1, '#e784ff']]) colours.addColorStop(at, colour);
  for (let i = 0; i < count; i++) {
    const from = Math.floor(i / count * d.bars.length), to = Math.max(from + 1, Math.floor((i + 1) / count * d.bars.length));
    const tall = Math.max(1.5, Math.max(...d.bars.slice(from, to)) * h);
    g.fillStyle = big || hearing ? colours : '#6b6985';
    g.globalAlpha = hearing && i / count > played ? .35 : 1;
    g.fillRect(i * step, (h - tall) / 2, bar, tall);
  }
}
const redraw = () => { for (const canvas of H.drawn.keys()) if (canvas.isConnected) draw(canvas); else H.drawn.delete(canvas); };
function hearButton(button, item) {
  button.dataset.hear = item.sid;
  button.dataset.title = item.title;
  button.onclick = () => H.hearing === item.sid ? hush() : hear(item.sid);
  mark(button);
}
function mark(button) {
  const on = H.hearing === button.dataset.hear;
  button.replaceChildren(icon(on ? 'stop' : 'play'));
  button.setAttribute('aria-label', `${on ? 'Stop' : 'Hear'} ${button.dataset.title}`);
  button.title = on ? 'Stop' : 'Hear it as you sang it';
}
function hear(sid) {
  H.hearing = sid;
  player.src = `/api/home/${sid}/listen`;
  player.play().catch(error => { if (error.name !== 'AbortError') { hush(); toast('Could not play it. ' + error.message, 5000); } });
  $$('[data-hear]').forEach(mark);
  tick();
}
function hush() {
  if (!H.hearing) return;
  H.hearing = null;
  player.pause();
  $$('[data-hear]').forEach(mark);
  redraw();
}
function tick() { if (H.hearing) { redraw(); requestAnimationFrame(tick); } }
player.onended = hush;

// ------------------------------------------------------------------ buttons
$('#btnHome').onclick = $('#brand').onclick = () => { if (!homeOpen()) showHome(); };
$('#startTune').onclick = () => { $('#newSession').click(); $('#fileTake').click(); };
$('#startRecord').onclick = () => { $('#newSession').click(); $('#btnRecord').click(); };
$('#startTakes').onclick = () => showTakes(null, true);
$('#toChain').onclick = () => showChain();
$('#sessionSearch').oninput = list;
$('#workMore').onclick = () => { H.all = true; list(); };
new ResizeObserver(redraw).observe($('#home'));
window.addEventListener('pointerdown', event => $$('.work-more[open]').forEach(box => { if (!box.contains(event.target)) box.open = false; }));
window.addEventListener('keydown', event => { if (event.key === 'Escape') $$('.work-more[open]').forEach(box => { box.open = false; box.firstChild.focus(); }); });
Object.assign(window, { showHome, leaveHome, openLatest, workRow });
window.addEventListener('load', () => setTimeout(() => document.documentElement.classList.remove('loading'), 50));
window.addEventListener('DOMContentLoaded', () => { if (window.openFirst) openFirst(); else if (!S.sess) showHome(); });
})();
