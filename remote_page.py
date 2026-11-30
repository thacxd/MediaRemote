"""The browser remote served from the Windows PC."""

import secrets


NONCE = secrets.token_urlsafe(16)
PAGE = """<!doctype html>
<html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" content="#171419">
<title>MediaRemote</title>
<style nonce="@nonce@">
  :root {
    color-scheme:dark; background:#171419; color:#fcf9fb;
    font:16px -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;
    --muted:#c1b7c0; --accent:#ff5877; --surface:#272127; --line:#51424e;
    --safe-top:env(safe-area-inset-top, 0px); --safe-bottom:env(safe-area-inset-bottom, 0px);
  }
  * { box-sizing:border-box }
  :root, .remote-viewport { scrollbar-width:none }
  :root::-webkit-scrollbar, .remote-viewport::-webkit-scrollbar { display:none; width:0; height:0 }
  body {
    margin:0; min-height:100svh;
    background:radial-gradient(140% 80% at 20% 0%,#392530,#211a22 56%,#171419 100%);
  }
  .standalone, .standalone body { height:100%; overflow:hidden }
  .standalone .remote-viewport {
    position:fixed; inset:0; overflow:auto; overscroll-behavior:contain;
  }
  main {
    max-width:458px; margin:auto;
    padding:calc(14px + var(--safe-top)) 22px calc(12px + var(--safe-bottom));
  }
  h1 { margin:0; font-size:17px; font-weight:700; letter-spacing:-.025em }
  [hidden] { display:none !important }
  .top { margin-bottom:12px }
  .source {
    position:relative; display:grid; grid-template-columns:auto minmax(0, 1fr) 8px;
    align-items:center; gap:11px; min-height:44px; padding:0 14px; margin-bottom:5px;
    border:1px solid var(--line); border-radius:99px; background:var(--surface);
    color:var(--muted); font-size:14px; touch-action:manipulation;
  }
  .source::after {
    content:""; width:7px; height:7px; border:solid currentColor; border-width:0 1.5px 1.5px 0;
    transform:translateY(-2px) rotate(45deg);
  }
  .source-value { color:#fcf9fb; text-align:right; overflow:hidden; text-overflow:ellipsis; white-space:nowrap }
  .source select { position:absolute; inset:0; width:100%; height:100%; opacity:0; font-size:16px; cursor:pointer }
  .cover {
    position:relative; display:grid; place-items:center; margin:0 auto 14px;
    width:min(100%, 380px, max(92px, calc(100svh - 405px - var(--safe-top) - var(--safe-bottom))));
    aspect-ratio:1; overflow:hidden;
    background:linear-gradient(145deg,#694651,#402c3c 64%,#302431);
    border-radius:12px; color:#e2b3c5; box-shadow:0 16px 38px #0e0913a3;
    font-size:clamp(42px,13vw,84px);
  }
  .cover img { position:absolute; inset:0; width:100%; height:100%; object-fit:cover }
  #title, #details { margin:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap }
  #title { font-size:clamp(23px,6.3vw,30px); line-height:1.1; letter-spacing:-.04em }
  #details { margin-top:4px; color:var(--muted); font-size:15px; line-height:1.25 }
  button {
    min-height:44px; padding:0 14px; border:1px solid var(--line); border-radius:99px;
    background:var(--surface); color:inherit; font:inherit; touch-action:manipulation;
  }
  button:active { filter:brightness(1.25) }
  button:disabled, input:disabled { opacity:.55 }
  :focus-visible { outline:2px solid var(--accent); outline-offset:3px }
  .source:focus-within { outline:2px solid var(--accent); outline-offset:3px }
  .transport { display:flex; justify-content:center; align-items:center; gap:24px; margin:8px 0 12px }
  .transport button { display:grid; place-items:center; width:50px; height:50px; padding:0; background:transparent; border-color:transparent }
  .transport .play { width:58px; height:58px; border:0; background:#faeef3; color:#271923 }
  .glyph { display:block; width:24px; height:24px; position:relative }
  .glyph::before { content:""; position:absolute; inset:2px; background:currentColor }
  .glyph-play::before { clip-path:polygon(25% 0,100% 50%,25% 100%) }
  .glyph-pause::before { clip-path:polygon(12% 0,38% 0,38% 100%,12% 100%,12% 0,62% 0,88% 0,88% 100%,62% 100%,62% 0) }
  .glyph-next::before { clip-path:polygon(0 0,70% 50%,0 100%,0 0,78% 0,100% 0,100% 100%,78% 100%,78% 0) }
  .glyph-prev { transform:scaleX(-1) }
  .times, .volume-title { display:flex; justify-content:space-between; align-items:center; gap:8px }
  .times, output { color:var(--muted); font-size:13px; font-variant-numeric:tabular-nums }
  #timeline { margin-top:8px }
  .volume { padding:9px 0 8px }
  .volume-title { font-size:14px; font-weight:600 }
  .volume-buttons { display:flex; gap:7px }
  .volume-buttons button { flex:1; font-size:14px; background:#372d37; border-color:transparent }
  progress, input[type=range] { width:100%; margin:0; accent-color:var(--accent) }
  input[type=range] { height:32px; display:block }
  #seek { touch-action:pan-y }
  #seek:active { cursor:grabbing }
  progress { height:8px; margin:15px 0 12px; display:block }
  #message { color:#ffbdad; margin:12px 0 0; font-size:14px; overflow-wrap:anywhere }
  #message:empty { display:none }
</style>
<div class="remote-viewport">
<main>
  <header class="top">
    <h1>MediaRemote</h1>
  </header>
  <section class="media" aria-label="Now playing">
    <div class="cover" aria-hidden="true"><span>&#9835;</span><img id="artwork" alt="" hidden></div>
    <div><h2 id="title">No track information</h2><p id="details" hidden></p></div>
  </section>
  <div id="timeline" hidden>
    <input id="seek" type="range" step="1" aria-label="Playback position">
    <progress id="progress" aria-label="Playback position"></progress>
    <div class="times"><span id="elapsed"></span><span id="duration"></span></div>
  </div>
  <div class="transport">
    <button data-action="/previous" aria-label="Previous"><span class="glyph glyph-next glyph-prev" aria-hidden="true"></span></button>
    <button class="play" id="play" data-action="/play" aria-label="Play / Pause"><span id="play-glyph" class="glyph glyph-play" aria-hidden="true"></span></button>
    <button data-action="/next" aria-label="Next"><span class="glyph glyph-next" aria-hidden="true"></span></button>
  </div>
  <label class="source" for="source">
    Media source<span class="source-value" id="source-value" aria-hidden="true">Automatic</span>
    <select id="source"><option value="">Automatic</option></select>
  </label>
  <section class="volume" aria-label="Windows volume">
    <div class="volume-title"><label for="volume">Windows volume</label><output id="level">&mdash;</output></div>
    <input id="volume" type="range" min="0" max="100" value="0" disabled>
    <div class="volume-buttons">
      <button data-action="/down" aria-label="Decrease volume by 2 percentage points">&minus;2</button>
      <button id="mute" data-action="/mute" aria-pressed="false" disabled>Mute</button>
      <button data-action="/up" aria-label="Increase volume by 2 percentage points">+2</button>
    </div>
  </section>
  <p id="message" role="status"></p>
</main>
</div>
<script nonce="@nonce@">
  if (navigator.standalone || matchMedia('(display-mode: standalone)').matches) {
    document.documentElement.classList.add('standalone');
  }
  const byId = id => document.getElementById(id);
  const play = byId('play');
  const playGlyph = byId('play-glyph');
  const sourcePicker = byId('source');
  const sourceValue = byId('source-value');
  const transportButtons = document.querySelectorAll('.transport button');
  const seek = byId('seek');
  const volume = byId('volume');
  const mute = byId('mute');
  const artwork = byId('artwork');
  const timeline = byId('timeline');
  const progress = byId('progress');
  const elapsedTime = byId('elapsed');
  const durationTime = byId('duration');
  const errors = { playback: '', volume: '', audio: '', track: '', sources: '' };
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
  let seekTrack;
  let seekPreview;
  let savedPlayback = {};
  try { savedPlayback = JSON.parse(sessionStorage.getItem('mediaRemotePlayback')) || {}; } catch {}
  const clientId = savedPlayback.clientId || Array.from(
    crypto.getRandomValues(new Uint8Array(16)), byte => byte.toString(16).padStart(2, '0')
  ).join('');
  let resumePending = savedPlayback.resumePending === true;
  let selectedSource = /^[0-9a-f]{32}$/.test(savedPlayback.selectedSource) ? savedPlayback.selectedSource : '';
  let sources = [];
  let renderedSources = '';
  let readingSources = false;
  let sourceChanging = false;
  let selectingSource = false;

  function showSources() {
    const value = !selectedSource && resumePending ? 'paused' : selectedSource;
    const signature = JSON.stringify([sources, value, sourceChanging]);
    if (signature !== renderedSources) {
      renderedSources = signature;
      const options = [new Option('Automatic', '')];
      if (value === 'paused') {
        const paused = new Option('Paused session', 'paused');
        paused.disabled = true;
        options.push(paused);
      }
      for (const { id, app, title } of sources) {
        options.push(new Option(title ? app + ' · ' + title : app, id));
      }
      if (selectedSource && !sources.some(({ id }) => id === selectedSource)) {
        const missing = new Option(sourceChanging ? 'Changing track…' : 'Unavailable session', selectedSource);
        missing.disabled = true;
        options.push(missing);
      }
      sourcePicker.replaceChildren(...options);
    }
    if (sourcePicker.value !== value) sourcePicker.value = value;
    const label = sourcePicker.selectedOptions[0]?.textContent || 'Automatic';
    if (sourceValue.textContent !== label) sourceValue.textContent = label;
  }

  function setResumePending(value) {
    resumePending = value;
    try {
      sessionStorage.setItem('mediaRemotePlayback', JSON.stringify({ clientId, resumePending, selectedSource }));
    } catch {}
    showSources();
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
      if (selectedSource) headers['X-Media-Source'] = selectedSource;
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

  function queue(key, path, { nextSource, seekIntent } = {}) {
    const deadline = performance.now() + 4000;
    pending[key]++;
    if (key === 'playback') {
      trackRequest++;
      sourcePicker.disabled = true;
    } else audioRevision++;
    queues[key] = queues[key].then(async () => {
      const wasPlaying = path === '/play' ? state.playing : undefined;
      const previousTrack = state.track;
      let changeUntil = 0;
      let succeeded = false;
      try {
        const data = await request(path, true, deadline - performance.now());
        if (seekIntent && seekPreview === seekIntent) {
          seekIntent.confirmUntil = performance.now() + 1400;
        }
        if (key === 'volume') {
          if (typeof data === 'string') showVolume(Number(data));
          else audioDetails(data);
          showError('audio', '');
        }
        if (path === '/select-source') {
          selectedSource = nextSource;
          sourceChanging = false;
          setResumePending(false);
          showTrack({});
        }
        if (data?.changingTrack) {
          sourceChanging = true;
          changeUntil = performance.now() + 6000;
        }
        if (typeof data?.resumePending === 'boolean') setResumePending(data.resumePending);
        showError(key, '');
        succeeded = true;
      } catch (error) {
        if (seekIntent && seekPreview === seekIntent) {
          seekPreview = undefined;
          drawPosition();
        }
        showError(key, error.message);
      } finally {
        if (path === '/select-source') {
          selectingSource = false;
          for (const button of transportButtons) button.disabled = false;
          seek.disabled = false;
        }
        pending[key]--;
        if (!pending[key]) {
          if (key === 'playback') {
            showSources();
            sourcePicker.disabled = false;
            void refreshTrack(succeeded ? wasPlaying : undefined, previousTrack, changeUntil);
          }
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

  sourcePicker.addEventListener('change', () => {
    if (selectingSource) return;
    selectingSource = true;
    for (const button of transportButtons) button.disabled = true;
    seek.disabled = true;
    editing.seek = false;
    seekPreview = undefined;
    queue('playback', '/select-source', { nextSource: sourcePicker.value });
  });
  sourcePicker.addEventListener('pointerdown', () => { void refreshSources(); });
  sourcePicker.addEventListener('focus', () => { void refreshSources(); });

  volume.addEventListener('input', () => {
    editing.volume = true;
    byId('level').textContent = volume.value + '%';
  });
  volume.addEventListener('change', () => {
    editing.volume = false;
    queue('volume', '/volume/' + volume.value);
  });
  volume.addEventListener('pointercancel', () => { editing.volume = false; void refreshAudio(); });
  function beginSeek() {
    if (!editing.seek) seekTrack = state.track;
    editing.seek = true;
    drawPosition();
  }
  seek.addEventListener('pointerdown', beginSeek);
  seek.addEventListener('input', beginSeek);
  seek.addEventListener('change', () => {
    if (editing.seek && !seek.hidden && seekTrack === state.track) {
      const position = Number(seek.value);
      seekPreview = { track: seekTrack, position, startedAt: performance.now(), confirmUntil: 0 };
      queue('playback', '/seek/' + seekTrack + '/' + position * 1000, { seekIntent: seekPreview });
    }
    editing.seek = false;
    drawPosition();
  });
  seek.addEventListener('pointercancel', () => { editing.seek = false; drawPosition(); });
  seek.addEventListener('pointerup', () => {
    requestAnimationFrame(() => {
      editing.seek = false;
      drawPosition();
    });
  });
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
    const now = performance.now();
    const position = editing.seek && seekTrack === state.track ? Number(seek.value) : seekPreview ?
      seekPreview.position + (now - seekPreview.startedAt) / 1000 * state.rate :
      state.position + (now - observed) / 1000 * state.rate;
    const elapsed = Math.max(0, Math.min(duration, position - state.start));
    if (seek.hidden) {
      progress.value = elapsed;
    } else {
      if (!editing.seek && (!pending.playback || seekPreview)) seek.value = Math.round(elapsed + state.start);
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
    if (editing.seek && state.track !== data.track) seekTrack = undefined;
    const now = performance.now();
    if (seekPreview) {
      const predicted = seekPreview.position + (now - seekPreview.startedAt) / 1000 * data.rate;
      if (seekPreview.track !== data.track || !Number.isFinite(data.position) ||
          (seekPreview.confirmUntil && (now >= seekPreview.confirmUntil || Math.abs(data.position - predicted) <= 1.5))) {
        seekPreview = undefined;
      }
    }
    state = data;
    observed = now;
    byId('title').textContent = data.title || 'No track information';
    const details = [data.artist, data.album].filter(Boolean).join(' · ');
    byId('details').textContent = details;
    byId('details').hidden = !details;
    if (data.resumePending && !resumePending) setResumePending(true);
    const action = resumePending ? 'Resume' : data.playing == null ? 'Play / Pause' : data.playing ? 'Pause' : 'Play';
    play.setAttribute('aria-label', action);
    playGlyph.className = 'glyph ' + (action === 'Pause' ? 'glyph-pause' : 'glyph-play');

    const sourceSuffix = selectedSource ? '/' + selectedSource : '';
    const path = data.artwork && data.track ? '/art/' + data.track + '/' + clientId + sourceSuffix : '';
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

  async function refreshTrack(wasPlaying, previousTrack, changeUntil = 0) {
    if (pending.playback) return;
    const id = ++trackRequest;
    try {
      const data = await request('/now-playing');
      if (id !== trackRequest) return;
      const wasChanging = sourceChanging;
      sourceChanging = data.changingTrack === true ||
        (changeUntil > performance.now() && (!data.track || data.track === previousTrack));
      showSources();
      if (!data.changingTrack) showTrack(data);
      if (wasChanging && !sourceChanging) void refreshSources();
      showError('track', '');
      // Some players acknowledge Play/Pause before publishing the new state.
      if (sourceChanging || seekPreview?.confirmUntil ||
          (typeof wasPlaying === 'boolean' && data.playing !== !wasPlaying)) {
        setTimeout(() => {
          if (id === trackRequest && !document.hidden) void refreshTrack(undefined, previousTrack, changeUntil);
        }, sourceChanging || seekPreview ? 300 : 500);
      }
    } catch (error) {
      if (id !== trackRequest) return;
      sourceChanging = false;
      showSources();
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

  async function refreshSources() {
    if (readingSources) return;
    readingSources = true;
    try {
      sources = await request('/sessions');
      if (!pending.playback) showSources();
      showError('sources', '');
    } catch (error) {
      showError('sources', error.message);
    } finally {
      readingSources = false;
    }
  }

  function refresh() { void refreshAudio(); void refreshTrack(); }
  document.addEventListener('visibilitychange', () => {
    updatePositionTimer();
    if (!document.hidden) {
      refresh();
      void refreshSources();
    }
  });
  setInterval(() => { if (!document.hidden) refresh(); }, 5000);
  setInterval(() => { if (!document.hidden) void refreshSources(); }, 15000);
  refresh();
  void refreshSources();
</script></html>
""".replace("@nonce@", NONCE).encode("utf-8")
