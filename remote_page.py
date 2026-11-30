"""The browser remote served from the Windows PC."""

import secrets


NONCE = secrets.token_urlsafe(16)
PAGE = """<!doctype html>
<html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>MediaRemote</title>
<style nonce="@nonce@">
  :root { color-scheme:dark; background:#14171e; color:#f1f4ff; font:16px system-ui,sans-serif }
  main { max-width:420px; margin:24px auto; padding:0 16px }
  h1 { margin:0 0 16px; font-size:20px }
  [hidden] { display:none !important }
  .media { display:grid; grid-template-columns:80px minmax(0,1fr); align-items:center; gap:14px }
  .cover { position:relative; display:grid; place-items:center; width:80px; height:80px;
    overflow:hidden; border-radius:12px; background:#272f42; color:#aeccff; font-size:28px }
  .cover img { position:absolute; inset:0; width:100%; height:100%; object-fit:cover }
  #title, #details { margin:0; overflow-wrap:anywhere }
  #title { font-size:22px; line-height:1.15 }
  #details { margin-top:5px; color:#c3cbe0 }
  .row { display:grid; grid-template-columns:1fr 1.2fr 1fr; gap:8px; margin:12px 0 }
  button { min-height:48px; padding:6px; background:#272f42; color:inherit; font:inherit;
    border:1px solid #58617a; border-radius:10px; touch-action:manipulation }
  button:active { background:#3c4863 }
  .play { background:#adbeff; color:#111c39 }
  button:disabled, input:disabled { opacity:.55 }
  .times, .volume-title { display:flex; justify-content:space-between; align-items:center; gap:8px }
  .times, output { color:#c3cbe0; font-variant-numeric:tabular-nums }
  #timeline, .volume { margin-top:16px }
  .volume { padding-top:12px; border-top:1px solid #373f51 }
  progress, input[type=range] { width:100%; margin:4px 0; accent-color:#adbeff }
  input[type=range] { height:32px }
  #message { color:#ffbdad; overflow-wrap:anywhere }
</style>
<main>
  <h1>MediaRemote</h1>
  <section class="media" aria-label="Now playing">
    <div class="cover" aria-hidden="true"><span>&#9835;</span><img id="artwork" alt="" hidden></div>
    <div><h2 id="title">No track information</h2><p id="details" hidden></p></div>
  </section>
  <div id="timeline" hidden>
    <input id="seek" type="range" step="1" aria-label="Playback position">
    <progress id="progress" aria-label="Playback position"></progress>
    <div class="times"><span id="elapsed"></span><span id="duration"></span></div>
  </div>
  <div class="row">
    <button data-action="/previous">Previous</button>
    <button class="play" id="play" data-action="/play">Play / Pause</button>
    <button data-action="/next">Next</button>
  </div>
  <button id="follow-windows" data-action="/follow-windows" hidden>Follow Windows</button>
  <section class="volume" aria-label="Windows volume">
    <div class="volume-title"><label for="volume">Windows volume</label><output id="level">&mdash;</output></div>
    <input id="volume" type="range" min="0" max="100" value="0" disabled>
    <div class="row">
      <button data-action="/down" aria-label="Decrease volume by 2 percentage points">&minus;2</button>
      <button id="mute" data-action="/mute" aria-pressed="false" disabled>Mute</button>
      <button data-action="/up" aria-label="Increase volume by 2 percentage points">+2</button>
    </div>
  </section>
  <p id="message" role="status"></p>
</main>
<script nonce="@nonce@">
  const byId = id => document.getElementById(id);
  const play = byId('play');
  const followWindows = byId('follow-windows');
  const seek = byId('seek');
  const volume = byId('volume');
  const mute = byId('mute');
  const artwork = byId('artwork');
  const timeline = byId('timeline');
  const progress = byId('progress');
  const elapsedTime = byId('elapsed');
  const durationTime = byId('duration');
  const errors = { playback: '', volume: '', audio: '', track: '' };
  const queues = { playback: Promise.resolve(), volume: Promise.resolve() };
  const pending = { playback: 0, volume: 0 };
  const editing = { seek: false, volume: false };
  let state = {};
  let observed = 0;
  let trackRequest = 0;
  let audioRevision = 0;
  let artPath = '';
  let artworkRetryAt = 0;
  let positionTimer;
  let savedPlayback = {};
  try { savedPlayback = JSON.parse(sessionStorage.getItem('mediaRemotePlayback')) || {}; } catch {}
  const clientId = savedPlayback.clientId || Array.from(
    crypto.getRandomValues(new Uint8Array(16)), byte => byte.toString(16).padStart(2, '0')
  ).join('');
  let resumePending = savedPlayback.resumePending === true;

  function setResumePending(value) {
    resumePending = value;
    followWindows.hidden = !value;
    try { sessionStorage.setItem('mediaRemotePlayback', JSON.stringify({ clientId, resumePending })); } catch {}
  }
  setResumePending(resumePending);

  function showError(source, error) {
    errors[source] = error;
    byId('message').textContent = Object.values(errors).find(Boolean) || '';
  }

  async function request(path, command = false, limit = 4000) {
    if (limit <= 0) throw new Error('Request timed out.');
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), limit);
    try {
      const headers = { 'X-Media-Client': clientId };
      if (command) headers['X-Media-Remote'] = '1';
      if (resumePending) headers['X-Media-Resume'] = '1';
      const response = await fetch(path, {
        method: command ? 'POST' : 'GET',
        headers,
        signal: controller.signal
      });
      if (!response.ok) throw new Error(await response.text() || 'Request failed.');
      if (response.status === 204) return;
      if (response.headers.get('content-type')?.includes('application/json')) return await response.json();
      return await response.text();
    } catch (error) {
      if (controller.signal.aborted) throw new Error('Request timed out.');
      if (error instanceof TypeError) throw new Error('Cannot reach the PC.');
      throw error;
    } finally {
      clearTimeout(timeout);
    }
  }

  function showVolume(level) {
    if (!editing.volume) {
      volume.value = level;
      byId('level').textContent = level + '%';
    }
  }

  function audioDetails(data) {
    showVolume(data.volume);
    volume.disabled = mute.disabled = false;
    mute.setAttribute('aria-pressed', String(data.muted));
    mute.textContent = data.muted ? 'Unmute' : 'Mute';
  }

  function queue(key, path) {
    const deadline = performance.now() + 4000;
    pending[key]++;
    if (key === 'playback') trackRequest++;
    else audioRevision++;
    queues[key] = queues[key].then(async () => {
      const wasPlaying = path === '/play' ? state.playing : undefined;
      let succeeded = false;
      try {
        const data = await request(path, true, deadline - performance.now());
        if (key === 'volume') {
          if (typeof data === 'string') showVolume(Number(data));
          else audioDetails(data);
          showError('audio', '');
        }
        if (path === '/follow-windows') setResumePending(false);
        if (path === '/play' && typeof data?.resumePending === 'boolean') setResumePending(data.resumePending);
        showError(key, '');
        succeeded = true;
      } catch (error) {
        showError(key, error.message);
      } finally {
        pending[key]--;
        if (!pending[key]) {
          if (key === 'playback') void refreshTrack(succeeded ? wasPlaying : undefined);
          if (key === 'volume' && errors[key]) void refreshAudio();
        }
      }
    });
  }

  for (const button of document.querySelectorAll('[data-action]')) {
    button.addEventListener('click', () => {
      const path = button.dataset.action;
      queue(['/up', '/down', '/mute'].includes(path) ? 'volume' : 'playback', path);
    });
  }

  volume.addEventListener('input', () => {
    editing.volume = true;
    byId('level').textContent = volume.value + '%';
  });
  volume.addEventListener('change', () => {
    editing.volume = false;
    queue('volume', '/volume/' + volume.value);
  });
  volume.addEventListener('pointercancel', () => { editing.volume = false; void refreshAudio(); });
  seek.addEventListener('input', () => { editing.seek = true; drawPosition(); });
  seek.addEventListener('change', () => {
    if (editing.seek && !seek.hidden) queue('playback', '/seek/' + state.track + '/' + Number(seek.value) * 1000);
    editing.seek = false;
  });
  seek.addEventListener('pointercancel', () => { editing.seek = false; drawPosition(); });
  artwork.addEventListener('load', () => { artwork.hidden = false; });
  artwork.addEventListener('error', () => {
    artwork.hidden = true;
    if (artPath) artworkRetryAt = performance.now() + 15000;
  });

  function secondsLabel(value) {
    const total = Math.max(0, Math.floor(value));
    const minutes = Math.floor(total / 60);
    const seconds = String(total % 60).padStart(2, '0');
    return minutes + ':' + seconds;
  }

  function drawPosition() {
    if (timeline.hidden) return;
    const duration = state.end - state.start;
    const position = editing.seek ? Number(seek.value) :
      state.position + (performance.now() - observed) / 1000 * state.rate;
    const elapsed = Math.max(0, Math.min(duration, position - state.start));
    if (seek.hidden) {
      progress.value = elapsed;
    } else {
      if (!editing.seek && !pending.playback) seek.value = Math.round(elapsed + state.start);
      seek.setAttribute('aria-valuetext', secondsLabel(Number(seek.value) - state.start));
    }
    elapsedTime.textContent = secondsLabel(elapsed);
  }

  function updatePositionTimer() {
    clearInterval(positionTimer);
    if (!document.hidden && !timeline.hidden && state.rate) {
      positionTimer = setInterval(drawPosition, 1000);
    }
  }

  function showTrack(data) {
    if (state.track !== data.track) editing.seek = false;
    state = data;
    observed = performance.now();
    byId('title').textContent = data.title || 'No track information';
    const details = [data.artist, data.album].filter(Boolean).join(' · ');
    byId('details').textContent = details;
    byId('details').hidden = !details;
    if (data.resumePending && !resumePending) setResumePending(true);
    play.textContent = resumePending ? 'Resume' : data.playing == null ? 'Play / Pause' : data.playing ? 'Pause' : 'Play';

    const path = data.artwork && data.track ? '/art/' + data.track + '/' + clientId : '';
    if (artPath !== path || (path && artworkRetryAt && performance.now() >= artworkRetryAt)) {
      artPath = path;
      artworkRetryAt = 0;
      artwork.hidden = true;
      artwork.removeAttribute('src');
      if (path) artwork.src = path;
    }

    const hasTimeline = Number.isFinite(data.position) && data.end > data.start;
    timeline.hidden = !hasTimeline;
    if (hasTimeline) {
      const firstSecond = Math.ceil(data.seekStart / 1000);
      const lastSecond = Math.floor(data.seekEnd / 1000);
      seek.hidden = !(data.seekable && data.track && lastSecond > firstSecond);
      if (seek.hidden) editing.seek = false;
      if (!seek.hidden) {
        seek.min = firstSecond;
        seek.max = lastSecond;
      }
      progress.hidden = !seek.hidden;
      progress.max = data.end - data.start;
      durationTime.textContent = secondsLabel(data.end - data.start);
      drawPosition();
    }
    updatePositionTimer();
  }

  async function refreshTrack(wasPlaying) {
    if (pending.playback) return;
    const id = ++trackRequest;
    try {
      const data = await request('/now-playing');
      if (id !== trackRequest) return;
      showTrack(data);
      showError('track', '');
      // Some players acknowledge Play/Pause before publishing the new state.
      if (typeof wasPlaying === 'boolean' && data.playing !== !wasPlaying) {
        setTimeout(() => {
          if (id === trackRequest && !document.hidden) void refreshTrack();
        }, 500);
      }
    } catch (error) {
      if (id !== trackRequest) return;
      showTrack({});
      showError('track', error.message);
    }
  }

  let readingAudio = false;
  async function refreshAudio() {
    if (pending.volume || readingAudio) return;
    readingAudio = true;
    const revision = audioRevision;
    try {
      const data = await request('/audio');
      if (revision !== audioRevision) return;
      audioDetails(data);
      showError('audio', '');
    } catch (error) {
      if (revision === audioRevision) showError('audio', error.message);
    } finally {
      readingAudio = false;
    }
  }

  function refresh() { void refreshAudio(); void refreshTrack(); }
  document.addEventListener('visibilitychange', () => {
    updatePositionTimer();
    if (!document.hidden) refresh();
  });
  setInterval(() => { if (!document.hidden) refresh(); }, 5000);
  refresh();
</script></html>
""".replace("@nonce@", NONCE).encode("utf-8")
