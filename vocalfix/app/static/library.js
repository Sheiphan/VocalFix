// Saved sessions and recording. Loaded after app.js and shares its state.
'use strict';

// ------------------------------------------------------------------ sessions
const sessionsDialog = $('#sessionsDialog');
let sessionRows = [];
const mayLeave = () => !S.preview.length || window.confirm('Discard the current preview and open another session?');
async function openSession(sid) {
  if (sid === S.sess?.sid || (!$('#workspace').hidden && S.project?.tracks.some(t => t.sid === sid))) { sessionsDialog.close(); if (!$('#backEditor').hidden) $('#backEditor').click(); return; }
  if (!mayLeave()) return;
  sessionsDialog.close();
  ensureAudio();
  stop();
  busy(true, 'Opening the session…');
  try {
    const d = await api(`/api/sessions/${sid}/open`, {});
    Object.assign(S.backing, { buf: null, name: null, file: null, on: false });        // each session brings its own backing
    await loadSession(d);
  } catch (error) {
    toast('Could not open the session. ' + error.message, 6000);
  } finally {
    busy(false);
  }
}
function renameSession(row, item) {
  const input = el('input');
  input.value = item.title;
  input.maxLength = 120;
  input.setAttribute('aria-label', 'Session name');
  const label = row.firstChild;
  label.replaceWith(input);
  input.select();
  let done = false;
  const finish = async save => {
    if (done) return;
    done = true;
    if (save && input.value.trim() !== item.title) {
      try { item.title = (await api(`/api/sessions/${item.sid}/title`, { title: input.value })).title; } catch (error) { toast('Could not rename it. ' + error.message, 6000); }
    }
    showSessions();
  };
  input.onblur = () => finish(true);
  input.onkeydown = e => {
    if (e.key === 'Enter') { e.preventDefault(); finish(true); }
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); finish(false); }
  };
}
const isOpen = item => item.sid === S.sess?.sid || !!S.project?.tracks.some(t => t.sid === item.sid);
function showSessions() {
  const query = $('#sessionSearch').value.trim().toLowerCase();
  const rows = sessionRows.filter(item => [item.title, item.take_name, item.reference_name].some(text => text?.toLowerCase().includes(query)));
  $('#sessionList').replaceChildren(...rows.map(item => {
    const row = el('div', 'session-row' + (isOpen(item) ? ' current' : '')), text = el('div');
    const when = new Date(item.changed * 1000).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' });
    text.append(el('b', null, item.title), el('span', null, [when, item.duration && fmtClock(item.duration).replace(/\.\d+$/, ''), item.tracks > 1 && plural(item.tracks, 'track'), plural(item.fixes, 'fix', 'fixes'),
      item.reference_name && 'reference', item.backing_name && 'backing'].filter(Boolean).join(' · ')));
    const rename = el('button', 'btn sm ghost', 'Rename'), open = el('button', 'btn sm', isOpen(item) ? 'Current' : 'Open');
    rename.type = open.type = 'button';
    const keep = el('a', 'btn sm ghost', 'Save file');
    keep.href = `/api/sessions/${item.sid}/package`;
    keep.download = `${item.title} (${item.tracks > 1 ? 'song' : 'session'}).zip`;
    keep.title = item.tracks > 1 ? 'The whole song with all its tracks as one file, to back up or open on another computer' : 'Everything in this session as one file, to back up or open on another computer';
    rename.onclick = () => renameSession(row, item);
    open.onclick = () => openSession(item.sid);
    row.append(text, keep, rename, open);
    return row;
  }));
  if (!rows.length) $('#sessionList').append(el('p', 'hint', sessionRows.length ? 'No session matches.' : 'Sessions you analyse are saved here.'));
}
$('#btnSessions').onclick = async () => {
  if (S.busy) return;
  try {
    sessionRows = await api('/api/sessions');
  } catch (error) {
    return toast('Could not list your sessions. ' + error.message, 6000);
  }
  $('#sessionSearch').value = '';
  $('#replaceAudio').hidden = !S.sess || $('#workspace').hidden;
  showSessions();
  sessionsDialog.showModal();
};
$('#sessionSearch').oninput = showSessions;
// Open a saved session file, or swap the open take for a cleaner version of the same recording.
async function sendSession(path, field, file, doing, failed) {
  if (!file || !mayLeave()) return;
  sessionsDialog.close();
  ensureAudio();
  stop();
  busy(true, doing);
  try {
    const form = new FormData();
    form.append(field, file);
    const d = await api(path, form, true);
    Object.assign(S.backing, { buf: null, name: null, file: null, on: false });
    await loadSession(d);
    return true;
  } catch (error) {
    toast(`${failed} ${error.message}`, 7000);
  } finally {
    busy(false);
  }
}
const pickOne = (input, run) => { input.onchange = () => { const file = input.files[0]; input.value = ''; run(file); }; };
$('#importSession').onclick = () => $('#fileSession').click();
$('#replaceAudio').onclick = () => $('#fileReplace').click();
pickOne($('#fileSession'), file => sendSession('/api/sessions/import', 'file', file, 'Opening the session file…', ''));
pickOne($('#fileReplace'), async file => {
  if (await sendSession(`/api/session/${S.sess.sid}/replace-take`, 'take', file, 'Replacing the audio…', 'The audio was not replaced.')) toast('Audio replaced. Your notes and fixes are the same.', 3600, 'success');
});

// ------------------------------------------------------------------ recording
const recordDialog = $('#recordDialog');
const TAP = `registerProcessor('tap', class extends AudioWorkletProcessor {
  process(inputs) { const x = inputs[0][0]; if (x) this.port.postMessage({ frame: currentFrame, data: x.slice() }); return true; }
});`;
let recording = null, recorded = null;

function wavFile(samples, rate, name) {
  const view = new DataView(new ArrayBuffer(44 + samples.length * 4));
  const text = (at, s) => [...s].forEach((c, i) => view.setUint8(at + i, c.charCodeAt(0)));
  text(0, 'RIFF'); view.setUint32(4, 36 + samples.length * 4, true); text(8, 'WAVEfmt ');
  view.setUint32(16, 16, true); view.setUint16(20, 3, true); view.setUint16(22, 1, true);       // 32-bit float, mono
  view.setUint32(24, rate, true); view.setUint32(28, rate * 4, true); view.setUint16(32, 4, true); view.setUint16(34, 32, true);
  text(36, 'data'); view.setUint32(40, samples.length * 4, true);
  new Float32Array(view.buffer, 44).set(samples);
  return new File([view.buffer], name, { type: 'audio/wav' });
}
function clickAt(time, accent, out) {
  const osc = S.ac.createOscillator(), gain = S.ac.createGain();
  osc.frequency.value = accent ? 2000 : 1500;
  gain.gain.setValueAtTime(0.4, time);
  gain.gain.exponentialRampToValueAtTime(0.001, time + 0.04);
  osc.connect(gain).connect(out);
  osc.start(time);
  osc.stop(time + 0.05);
}
async function listInputs() {
  const devices = (await navigator.mediaDevices.enumerateDevices()).filter(d => d.kind === 'audioinput' && d.deviceId && d.deviceId !== 'default');
  const chosen = $('#recordInput').value;
  $('#recordInput').replaceChildren(new Option('System default', ''), ...devices.map((d, i) => new Option(d.label || `Microphone ${i + 1}`, d.deviceId)));
  if (devices.some(d => d.deviceId === chosen)) $('#recordInput').value = chosen;
}
function showRecorder(status) {
  $('#recordStatus').textContent = status;
  $('#recordToggle').classList.toggle('on', !!recording);
  $('#recordToggle span').textContent = recording ? 'Stop' : recorded ? 'Record again' : 'Record';
  $('#recordSettings').disabled = !!recording;
  $('#recordUse').disabled = !!recording || !recorded;
  $('#recordPlayback').hidden = !!recording || !recorded;
  $('#recordBacking').textContent = S.backing.name || 'Add backing track';
  if (!recording) $('#recordLevel').style.width = 0;
}
async function startRecording() {
  if (!navigator.mediaDevices?.getUserMedia) return showRecorder('Recording is not available here. Record in another app and open the file.');
  stop();
  ensureAudio();
  $('#recordToggle').disabled = true;
  let stream;
  try {
    const device = $('#recordInput').value;
    // The browser's call processing would smear pitch and level, so ask for the plain microphone.
    stream = await navigator.mediaDevices.getUserMedia({ audio: {
      echoCancellation: false, noiseSuppression: false, autoGainControl: false, channelCount: 1, ...(device && { deviceId: { exact: device } }),
    } });
    if (!recordDialog.open) return stream.getTracks().forEach(track => track.stop());
    if (!S.ac.vocalfixTap) {
      const url = URL.createObjectURL(new Blob([TAP], { type: 'text/javascript' }));
      await S.ac.audioWorklet.addModule(url);
      S.ac.vocalfixTap = true;
      URL.revokeObjectURL(url);
    }
    listInputs().catch(() => {});
  } catch (error) {
    stream?.getTracks().forEach(track => track.stop());
    return showRecorder(error.name === 'NotAllowedError' ? 'VocalFix needs microphone access. Allow it in your browser or in System Settings → Privacy & Security → Microphone.'
      : 'Could not start the microphone. ' + error.message);
  } finally {
    $('#recordToggle').disabled = false;
  }
  const beat = 60 / clamp(+$('#recordTempo').value || 100, 30, 300), count = +$('#recordCount').value;
  const input = S.ac.createMediaStreamSource(stream), tap = new AudioWorkletNode(S.ac, 'tap', { numberOfOutputs: 0 }), out = S.ac.createGain();
  out.connect(S.ac.destination);
  const from = S.ac.currentTime + 0.15, zero = from + count * beat - (count && trackRecording ? beatPhase(beat) : 0);       // the count-in runs into the song's own beat
  // What you sing arrives late by the time sound takes to reach your ears and come back in through the microphone.
  const latency = (S.ac.outputLatency || S.ac.baseLatency || 0) + (stream.getAudioTracks()[0].getSettings?.().latency || 0);
  recorded = null;
  const mine = recording = { stream, input, tap, out, zero, chunks: [], first: Math.round((zero + latency) * S.ac.sampleRate), beats: 0, peak: 0 };
  tap.port.onmessage = ({ data }) => { mine.chunks.push(data); for (const v of data.data) mine.peak = Math.max(mine.peak, Math.abs(v)); };
  input.connect(tap);
  if (S.backing.buf) {
    const node = S.ac.createBufferSource(), gain = S.ac.createGain();
    node.buffer = S.backing.buf;
    gain.gain.value = S.backing.gain;
    node.connect(gain).connect(out);
    node.start(zero);
  }
  if (trackRecording) playTracksInto(out, zero);
  const keepClick = $('#recordClick').checked;
  let clipped = false;
  mine.timer = setInterval(() => {
    const now = S.ac.currentTime;
    while ((keepClick || mine.beats < count) && from + mine.beats * beat < now + 0.3) {
      clickAt(from + mine.beats * beat, mine.beats % 4 === 0, out);
      mine.beats++;
    }
    clipped ||= mine.peak >= 0.99 && now > zero;
    $('#recordLevel').style.width = Math.min(100, Math.sqrt(mine.peak) * 100) + '%';
    $('#recordLevel').classList.toggle('hot', mine.peak >= 0.99);
    mine.peak = 0;
    $('#recordStatus').textContent = now < zero ? `Starting in ${Math.ceil((zero - now) / beat)}…` : `Recording ${fmtClock(now - zero)}${clipped ? ' · too loud: lower the input level' : ''}`;
  }, 60);
  stream.getAudioTracks()[0].onended = () => { if (recording === mine) stopRecording(); };
  showRecorder(count ? 'Counting in…' : 'Recording…');
}
function stopRecording(keep = true) {
  const r = recording;
  if (!r) return;
  recording = null;
  clearInterval(r.timer);
  r.stream.getTracks().forEach(track => { track.onended = null; track.stop(); });
  r.input.disconnect();
  r.out.disconnect();
  const parts = r.chunks.map(({ frame, data }) => frame + data.length <= r.first ? null : data.subarray(Math.max(0, r.first - frame))).filter(Boolean);
  const length = parts.reduce((n, p) => n + p.length, 0), rate = S.ac.sampleRate;
  if (!keep) return;
  if (length < rate * 0.5) return showRecorder('That was too short. Record at least half a second.');
  const samples = new Float32Array(length);
  let at = 0, peak = 0;
  for (const part of parts) { samples.set(part, at); at += part.length; }
  for (const v of samples) peak = Math.max(peak, Math.abs(v));
  const d = new Date(), two = v => String(v).padStart(2, '0');
  recorded = wavFile(samples, rate, `Recording ${d.getFullYear()}-${two(d.getMonth() + 1)}-${two(d.getDate())} ${two(d.getHours())}.${two(d.getMinutes())}.${two(d.getSeconds())}.wav`);
  const player = $('#recordPlayback');
  if (player.src) URL.revokeObjectURL(player.src);
  player.src = URL.createObjectURL(recorded);
  showRecorder(peak < 0.01 ? 'That recording is almost silent. Check the microphone.' : `${fmtClock(length / rate)} recorded. Listen back, then analyse it or record again.`);
}
let trackRecording = false;                 // recording another track of the open song, not a new session
$('#btnRecord').onclick = () => openRecorder(false);
function openRecorder(asTrack) {
  trackRecording = asTrack;
  if (asTrack && S.beats) $('#recordTempo').value = (60 / beatGap()).toFixed(1);
  $('#recordUse').textContent = asTrack ? 'Add this track' : 'Analyse this take';
  recorded = null;
  showRecorder('');
  if (navigator.mediaDevices?.enumerateDevices) listInputs().catch(() => {});
  recordDialog.showModal();
}
$('#recordToggle').onclick = () => recording ? stopRecording() : startRecording();
$('#recordBacking').onclick = () => $('#fileBacking').click();
$('#fileBacking').addEventListener('change', () => { const timer = setInterval(() => { if (!recordDialog.open || S.backing.name) { clearInterval(timer); if (recordDialog.open && !recording) showRecorder($('#recordStatus').textContent); } }, 200); });
$('#recordUse').onclick = () => {
  const file = recorded;
  recordDialog.close();
  if (trackRecording) return addTrack(file, false);
  setFile('take', file);
  return analyse();
};
recordDialog.addEventListener('close', () => { stopRecording(false); $('#recordPlayback').pause(); });
