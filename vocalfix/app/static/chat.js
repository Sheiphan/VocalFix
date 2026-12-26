// The chat beside every page. The agent runs on this computer (chat.py); the page asks for its answer while it grows.
'use strict';
(() => {
const C = { place: null, running: false, seen: '', timer: null, account: null, draft: new Map(), versions: [], chains: [] };
const OPEN = 'vf_chat_', MODEL = 'vf_chat_model';
const IDEAS = {
  stage: ['Tune all takes, keep them natural', 'Make this one warmer and airier', 'Where are the problems in this take?', 'Only fix the notes in the part I am looping'],
  session: ['What needs fixing here?', 'Fix the pitch in my selection, but keep it natural', 'Make this take warmer and airier', 'Even out the loud and quiet words'],
  chain: ['Make it airy but close', 'Two versions that really differ: one dry, one wide and dark', 'Same as this one, but less reverb', 'Put an echo where a line ends'],
  home: ['How do I compare several takes?', 'How do I match a reference singer?', 'Which session did I work on last?'],
};
const HELLO = {
  stage: 'Say what you want in your own words. New versions appear beside your takes, and you keep the one you like.',
  session: 'Say what you want in your own words, about the whole take or the part you select. You hear each suggestion against your own version before anything changes.',
  chain: 'Say how it should feel, in your own words. New versions appear next to yours, and yours stay as they are.',
  home: 'Ask how something works, or for one of your sessions. Open a recording or some takes, and the chat can work on them with you.',
};
const EXAMPLE = { stage: 'Take 2, but softer at the end', session: 'Make this line softer', chain: 'Warm and sad, but keep the words clear', home: 'How do I move a word onto the beat?' };
const panel = $('#chatPanel'), log = $('#chatLog'), box = $('#chatText');
const kindOf = place => place?.split('-')[0];
const topic = place => kindOf(place) === 'session' && chainOpen() ? 'chain' : kindOf(place);          // the same conversation, on another page
const at = path => `/api/chat/at/${C.place}${path ?? ''}`;

// ------------------------------------------------------------------ showing
// Enough Markdown for short answers, built as nodes so nothing the agent writes is treated as HTML.
function inline(text) {
  return text.split(/(\*\*[^*]+\*\*|`[^`]+`)/).filter(Boolean).map(part => part.startsWith('**') && part.length > 4 ? el('b', null, part.slice(2, -2))
    : part.startsWith('`') && part.length > 2 ? el('code', null, part.slice(1, -1)) : document.createTextNode(part));
}
function written(text) {
  const out = [];
  let list = null;
  for (const line of text.split('\n')) {
    const item = line.match(/^\s*(?:[-*•]|(\d+)[.)])\s+(.*)/);
    if (item) {
      const kind = item[1] ? 'ol' : 'ul';
      if (list?.localName !== kind) { list = el(kind); out.push(list); }
      const row = el('li');
      row.append(...inline(item[2]));
      list.append(row);
      continue;
    }
    list = null;
    if (!line.trim()) continue;
    const p = el('p');
    p.append(...inline(line.replace(/^#+\s*/, '')));
    out.push(p);
  }
  return out;
}
function bubble(message, busyNow) {
  const node = el('div', 'chat-' + message.role);
  if (message.role === 'singer') { node.textContent = message.text; return node; }
  if (message.steps.length && (busyNow || !message.text)) node.append(el('p', 'chat-steps', message.steps.at(-1) + (busyNow ? '…' : '')));
  node.append(...written(message.text));
  if (busyNow && !message.steps.length && !message.text) node.append(el('p', 'chat-steps', 'Thinking…'));
  if (kindOf(C.place) === 'stage') for (const v of takesVersions().filter(v => message.made.includes(v.sid))) node.append(button(`Take ${v.take}, ${v.label}`, () => chooseVersion(v.sid), 'btn sm', 'play'));
  else if (!busyNow) for (const v of C.versions.filter(v => message.made.includes(v.sid))) node.append(suggestion(v));
  if (!busyNow) for (const v of C.chains.filter(v => message.chains?.includes(v.id))) node.append(button(v.label, () => chooseChain(v.id), 'btn sm', 'play'));
  for (const o of message.open ?? []) node.append(button(o.title ? `Open ${o.title}` : o.page === 'takes' ? 'Go to Takes' : 'Start a new session',
    () => o.sid ? openSession(o.sid) : o.page === 'takes' ? showTakes() : $('#newSession').click(), 'btn sm', 'arrow'));
  if (message.problem) node.append(el('p', 'chat-problem', message.problem));
  return node;
}
function button(text, run, cls = 'btn sm', picture) {
  const b = el('button', cls);
  b.type = 'button';
  if (picture) b.append(icon(picture));
  b.append(text);
  b.onclick = run;
  return b;
}
// A suggestion for the open recording: hear it against your own, then use it or not.
function suggestion(v) {
  const card = el('div', 'chat-offer' + (v.used ? ' used' : '')), listen = el('div'), decide = el('div');
  card.dataset.sid = v.sid;
  card.append(el('b', null, v.label));
  if (v.note) card.append(el('small', null, v.note));
  const mine = button('Mine', () => playSrc(S.bufs.render ? 'render' : 'take'), 'btn sm', 'play');
  mine.dataset.hear = 'mine';
  const theirs = button('This', () => hearOffer(v), 'btn sm', 'play');
  theirs.dataset.hear = 'offer';
  if (chainOpen()) { card.append(button('Hear it in the editor', () => $('#backEditor').click(), 'btn sm', 'arrow')); return card; }
  if (!v.used) { listen.append(theirs, mine); card.append(listen); }
  if (v.used) decide.append(el('span', 'badge-kept', 'In use'), button('Go back', () => useOffer(v, 'back'), 'text-btn'));
  else decide.append(button('Use it', () => useOffer(v, 'use'), 'btn sm success'), button('Discard', () => dropOffer(v), 'text-btn'));
  card.append(decide);
  return card;
}
const offerAt = v => `/api/session/${S.sess.sid}/proposals/${v.sid}`;
async function hearOffer(v) {
  ensureAudio();
  const sess = S.sess;
  try {
    if (S.offer?.sid !== v.sid || S.offer.sig !== v.sig) {
      const [d, buf] = await Promise.all([api(offerAt(v)), loadBuf(offerAt(v) + '/audio')]);
      if (S.sess !== sess) return;
      const where = S.play && { ...S.play, at: playheadT() };
      if (S.play?.src === 'offer') stop();
      S.bufs.offer = buf;
      S.offer = { sid: v.sid, sig: v.sig, pitch: d.pitch.flatMap(p => [p == null ? null : p * 100, p == null ? null : p * 100]) };
      if (where?.src === 'offer') return play('offer', where.ta, where.tb, where.at);
    }
    playSrc('offer');
  } catch (error) { toast('Could not play that. ' + error.message, 6000); }
}
window.chatPlaying = () => {
  for (const b of log.querySelectorAll('[data-hear]')) {
    const own = b.closest('.chat-offer').dataset.sid === S.offer?.sid;
    b.classList.toggle('active', b.dataset.hear === 'offer' ? own && S.play?.src === 'offer' : own && ['take', 'render'].includes(S.play?.src));
  }
};
async function useOffer(v, what) {
  if (S.busy) return;
  if (S.preview.length && !window.confirm('Discard the preview you have not accepted?')) return;
  const path = `${offerAt(v)}/${what}`, view = { ...S.view }, sel = S.sel, playhead = S.playhead;
  stop();
  busy(true, what === 'use' ? 'Putting it in your session…' : 'Going back…');
  try {
    await saveAccepted(S.edits);
    let d;
    try { d = await api(path, { force: false }); } catch (error) {
      if (what !== 'use' || !error.message.startsWith('You changed') || !window.confirm(error.message + ' Use it anyway?')) throw error;
      d = await api(path, { force: true });
    }
    Object.assign(S.backing, { buf: null, name: null, file: null });
    await loadSession(d);
    Object.assign(S, { view, sel, playhead });                 // stay where you were
    syncScroll(); updateSel(); draw();
    toast(what === 'use' ? `“${v.label}” is in your session now.` : 'Back to how it was.', 3500, 'success');
  } catch (error) { toast(error.message, 6000); } finally { busy(false); }
  look(true);
}
async function dropOffer(v) {
  if (S.offer?.sid === v.sid) { if (S.play?.src === 'offer') stop(); S.offer = null; delete S.bufs.offer; draw(); }
  try { await api(offerAt(v) + '/discard', {}); } catch (error) { /* it is gone already */ }
  look(true);
}
function show(d, force) {
  C.versions = d.versions ?? [];
  C.chains = d.chains ?? [];
  const seen = JSON.stringify(d) + topic(C.place) + (kindOf(C.place) === 'stage' ? takesVersions().map(v => v.sid + v.label).join() : '');
  C.running = d.running;
  $('#chatStop').hidden = !d.running;
  $('#chatSend').hidden = d.running;
  $('#chatClear').hidden = d.running || !d.messages.length;
  if (seen === C.seen && !force) return;
  C.last = d;
  C.seen = seen;
  const low = log.scrollHeight - log.scrollTop - log.clientHeight < 60;
  log.setAttribute('aria-busy', d.running);
  if (d.messages.length && ready()) log.replaceChildren(...d.messages.map((m, i) => bubble(m, d.running && i === d.messages.length - 1)));
  else log.replaceChildren(...welcome());
  chatPlaying();
  if (low || force) log.scrollTop = log.scrollHeight;
}
function welcome() {
  const a = C.account;
  if (a && !a.installed) return [note('The chat runs Claude Code or Codex on this computer, with your own account. Install one of them, sign in, then come back here. The user guide shows how, under “Set up the chat”.')];
  if (a && !a.accounts.length) return [note('Nothing is signed in yet. Open a terminal, run claude or codex, sign in there, then come back here.')];
  if (a && !a.chosen) return [note('Which account should the chat use? You can change it below at any time.'), ...a.accounts.map(x => {
    const b = el('button', 'chat-idea', x.label);
    b.type = 'button';
    b.onclick = () => useAccount(x.id);
    return b;
  })];
  return [note(HELLO[topic(C.place)]), ...IDEAS[topic(C.place)].map(text => {
    const b = el('button', 'chat-idea', text);
    b.type = 'button';
    b.onclick = () => { box.value = text; grow(); box.focus(); };
    return b;
  })];
}
const note = text => el('p', 'hint', text);

// ------------------------------------------------------------------ asking
async function look(force) {
  clearTimeout(C.timer);
  const place = C.place;
  if (panel.hidden || !place) return;
  try {
    const d = await api(at());
    if (place === C.place) show(d, force);
  } catch (error) { /* the server may be restarting: look again */ }
  clearTimeout(C.timer);
  if (place === C.place) C.timer = setTimeout(look, C.running ? 400 : 3000);
}
const ready = () => !!C.account?.chosen;
async function signedIn() {
  try { takeAccount(await api('/api/chat')); } catch (error) { return; }
  if (!C.account.accounts.length) setTimeout(() => { if (!panel.hidden) signedIn(); }, 6000);
}
async function useAccount(id) {
  try { takeAccount(await api('/api/chat/account', { id })); } catch (error) { toast(error.message, 5000); signedIn(); }
}
function takeAccount(a) {
  C.account = a;
  const now = a.accounts.find(x => x.id === a.chosen), pick = $('#chatAccount');
  pick.replaceChildren(...a.accounts.map(x => { const o = el('option', null, x.label); o.value = x.id; return o; }));
  if (!now) { const o = el('option', null, 'Choose an account'); o.value = ''; pick.prepend(o); }
  pick.value = a.chosen ?? '';
  $('#chatAccountRow').hidden = !a.accounts.length;
  $('#chatPrivacy').textContent = `Your audio stays here. Messages, file names, measurements and pitch pictures are sent to ${now?.to ?? 'the account you choose'}.`;
  $('#chatModel').hidden = now?.kind === 'codex';             // Codex picks its own model
  usable();
  look(true);
}
function usable() { box.disabled = $('#chatSend').disabled = !ready(); }
const playing = () => kindOf(C.place) === 'stage' ? takesPlaying() : chainOpen() && S.sess ? chainPlaying()
  : kindOf(C.place) === 'session' ? { sid: S.sess.sid, at: Math.max(0, playheadT()), loop: S.sel ? [S.sel.a, S.sel.b] : null, previewing: S.preview.length > 0 } : {};
async function send() {
  const text = box.value.trim(), place = C.place;
  if (!text || C.running || !place) return;
  box.value = '';
  grow();
  C.running = true;
  try {
    if (kindOf(place) === 'session') await saveAccepted(S.edits);         // it works from what is saved
    show(await api(at(), { text, model: $('#chatModel').value, playing: playing() }), true);
  } catch (error) {
    C.running = false;
    box.value = text;
    grow();
    toast('Could not send that. ' + error.message, 6000);
  }
  look();
}
async function act(what) {
  try { show(await api(at('/' + what), {}), true); } catch (error) { toast(error.message, 5000); }
  look();
}
function grow() { box.style.height = 'auto'; box.style.height = Math.min(150, box.scrollHeight + 2) + 'px'; }

// ------------------------------------------------------------------ the panel
// It opens by itself on the Takes page. Elsewhere it waits to be asked, and each page remembers what you chose.
const page = () => document.body.dataset.state;
const wanted = () => (localStorage.getItem(OPEN + page()) ?? (page() === 'takes' ? '1' : '0')) === '1';
function open(on) {
  localStorage.setItem(OPEN + page(), on ? '1' : '0');
  place();
  if (on) box.focus({ preventScroll: true });
}
window.openChat = () => open(true);
function place() {
  const on = wanted(), was = !panel.hidden;
  document.documentElement.style.setProperty('--top', $('header').offsetHeight + 'px');
  panel.hidden = !on;
  document.body.classList.toggle('chat-open', on);
  $('#btnChat').setAttribute('aria-pressed', on);
  if (on && !was) signedIn();
  window.dispatchEvent(new Event('resize'));              // the pictures may have a new width
}
// Called whenever another page, recording or set of takes is opened.
window.chatMoved = () => {
  const stage = takesStage(), next = stage ? 'stage-' + stage : stage === null && (!$('#workspace').hidden || chainOpen()) && S.sess ? 'session-' + S.sess.sid : 'home';
  if (next !== C.place) {
    if (C.place) C.draft.set(C.place, box.value);
    Object.assign(C, { place: next, seen: '', running: false, versions: [], chains: [] });
    box.value = C.draft.get(next) ?? '';
    log.replaceChildren();
  }
  box.placeholder = EXAMPLE[topic(next)];
  place();
  if (!panel.hidden) { grow(); look(true); }
};
new ResizeObserver(() => document.documentElement.style.setProperty('--top', $('header').offsetHeight + 'px')).observe($('header'));
$('#btnChat').onclick = () => open(panel.hidden);
$('#chatClose').onclick = () => open(false);
$('#chatForm').onsubmit = event => { event.preventDefault(); send(); };
$('#chatStop').onclick = () => act('stop');
$('#chatClear').onclick = () => { if (window.confirm(kindOf(C.place) === 'session' ? 'Start a new conversation? Suggestions you have not used are discarded.' : 'Start a new conversation?')) act('clear'); };
$('#chatAccount').onchange = event => { if (event.target.value) useAccount(event.target.value); };
$('#chatModel').value = localStorage.getItem(MODEL) || 'sonnet';
$('#chatModel').onchange = event => localStorage.setItem(MODEL, event.target.value);
box.oninput = grow;
box.onkeydown = event => { if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) { event.preventDefault(); send(); } if (event.key === 'Escape') box.blur(); };
chatMoved();
})();
