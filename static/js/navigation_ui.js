/* ARIADNE Interactive Mobility UI:
 * Auth, Sidebar Tabs, Theme & High Contrast, Live 30 FPS Camera + 60 FPS Canvas Overlay,
 * Left/Centre/Right Zone Radar, Filterable Priority Guidance Feed, Drag-and-Drop Image & Video Studio,
 * Multi-Agent Voice Assistant, Family GPS & P3 Messages, Lighting Benchmark & Safety Checklist, Settings. */
(function () {
  'use strict';
  const $ = id => document.getElementById(id);
  const esc = v => String(v ?? '').replace(/[&<>"']/g, ch => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]));
  const api = (url, opt = {}) =>
    fetch(url, Object.assign({ credentials: 'same-origin' }, opt))
      .then(async r => ({ ok: r.ok, status: r.status, data: await r.json().catch(() => ({})) }));
  const post = (url, body) =>
    api(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  const put = (url, body) =>
    api(url, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  const del = url => api(url, { method: 'DELETE' });

  const TAB_META = {
    nav:       { title: 'Live Navigation',    sub: 'Real-time camera detection, zone radar & voice route guidance' },
    analyze:   { title: 'Image & Video',      sub: 'Upload photos, grab camera frames & export annotated MP4 video' },
    assistant: { title: 'Voice Assistant',    sub: 'Multi-agent router for scene, route, settings, family & chat' },
    family:    { title: 'Family & Caregivers', sub: 'Live shared GPS coordinates & priority P3 voice messages' },
    eval:      { title: 'Evaluate & Safety',  sub: '6-condition lighting benchmarks, checklist & trial feedback' },
    settings:  { title: 'Settings',           sub: 'Speech synthesis, camera FOV calibration & accessibility' },
  };

  // ---- state & speech ----
  let me = null;
  let rate = 1.0, volume = 1.0, audioAlerts = true;
  let lastSummary = '';
  let logFilter = 'all';

  const scheduler = new GuidanceScheduler({
    speak(text, ev, done) {
      if (!('speechSynthesis' in window)) { done(); return; }
      const u = new SpeechSynthesisUtterance(text);
      u.rate = rate;
      u.volume = volume;
      u.onend = u.onerror = () => {
        done();
        if (ev.id) post('/api/navigation/receipt', { event_id: ev.id, status: 'played' });
      };
      speechSynthesis.speak(u);
    },
    cancel() { if ('speechSynthesis' in window) speechSynthesis.cancel(); },
  });

  // ---- theme (light / dark) persisted ----
  function applyTheme(dark) {
    document.body.classList.toggle('theme-dark', Boolean(dark));
    const btn = $('themeBtn');
    if (btn) {
      btn.textContent = dark ? 'Light Mode' : 'Dark Mode';
      btn.setAttribute('aria-pressed', String(Boolean(dark)));
    }
    localStorage.setItem('ariadne_theme', dark ? 'dark' : 'light');
  }
  applyTheme(localStorage.getItem('ariadne_theme') === 'dark');

  // ---- guidance feed with priority filter ----
  function applyLogFilter() {
    document.querySelectorAll('#log li').forEach(li => {
      li.hidden = !(logFilter === 'all' || li.dataset.prio === logFilter);
    });
  }

  function showLog(ev) {
    const p = ev.priority ?? 5;
    const li = document.createElement('li');
    li.className = `p${p}`;
    li.dataset.prio = String(p);
    li.innerHTML = `<span class="p-tag">P${p}</span><span>${esc(ev.text)}</span>`;
    li.hidden = !(logFilter === 'all' || li.dataset.prio === logFilter);
    $('log').prepend(li);
    while ($('log').children.length > 80) $('log').lastChild.remove();
  }

  document.querySelectorAll('#logFilters .chip').forEach(ch => {
    ch.onclick = () => {
      logFilter = ch.dataset.prio;
      document.querySelectorAll('#logFilters .chip').forEach(x => x.classList.toggle('active', x === ch));
      applyLogFilter();
    };
  });

  function applySettings(s) {
    if (!s) return;
    rate = Number(s.voice_speed || 1.0);
    volume = Number(s.voice_volume || 1.0);
    audioAlerts = s.audio_alerts !== 0;
    const hc = Boolean(s.high_contrast);
    document.body.classList.toggle('high-contrast', hc);
    $('contrastBtn').setAttribute('aria-pressed', String(hc));
    $('setPreferredName').value = s.preferred_name || '';
    $('setMode').value = s.user_mode || 'standard';
    $('setSpeed').value = rate;
    $('setSpeedVal').textContent = rate.toFixed(2);
    $('setVol').value = volume;
    $('setVolVal').textContent = Math.round(volume * 100);
    const conf = Number(s.conf_threshold || 0.35);
    $('setConf').value = conf;
    $('setConfVal').textContent = conf.toFixed(2);
    const hfov = Number(s.camera_hfov || 70);
    $('setHfov').value = hfov;
    $('setHfovVal').textContent = Math.round(hfov);
    $('setEnc').checked = Boolean(s.encouragement);
    $('setAudioAlerts').checked = audioAlerts;
    $('setContrast').checked = hc;
  }

  // ---- tabs ----
  function switchTab(name) {
    document.querySelectorAll('.tab-btn').forEach(btn => {
      const active = btn.dataset.tab === name;
      btn.classList.toggle('active', active);
      btn.setAttribute('aria-selected', String(active));
    });
    document.querySelectorAll('.tabpanel').forEach(panel => {
      panel.hidden = panel.id !== `tab-${name}`;
    });
    const meta = TAB_META[name] || TAB_META.nav;
    $('pageTitle').textContent = meta.title;
    $('pageSub').textContent = meta.sub;
    const colorMap = { nav: 'var(--teal)', analyze: 'var(--cobalt)', assistant: 'var(--emerald)', family: 'var(--violet)', eval: 'var(--amber-bright)', settings: 'var(--rose)' };
    $('pageAccentBar').style.background = colorMap[name] || 'var(--teal)';
    if (name === 'family') loadFamily();
    if (name === 'assistant') loadChatHistory();
    if (name === 'eval') { loadChecklist(); loadEvalHistory(); loadFeedback(); }
  }
  document.querySelectorAll('.tab-btn').forEach(b => {
    b.onclick = () => switchTab(b.dataset.tab);
  });

  // ---- header controls ----
  $('muteBtn').onclick = () => {
    const next = !scheduler.muted;
    scheduler.setMuted(next);
    $('muteBtn').textContent = next ? 'Audio: Muted' : 'Audio: On';
    $('muteBtn').setAttribute('aria-pressed', String(next));
    $('muteBtn').classList.toggle('is-active', next);
  };
  $('themeBtn').onclick = () => applyTheme(!document.body.classList.contains('theme-dark'));
  $('contrastBtn').onclick = async () => {
    const next = !document.body.classList.contains('high-contrast');
    document.body.classList.toggle('high-contrast', next);
    $('contrastBtn').setAttribute('aria-pressed', String(next));
    $('setContrast').checked = next;
    await put('/api/auth/settings', { high_contrast: next });
  };
  $('repeatBtn').onclick = () => {
    if (!scheduler.repeatLast()) alert('Nothing spoken yet.');
  };
  $('logoutBtn').onclick = async () => {
    await stopNav(true);
    await post('/api/auth/logout', {});
    me = null;
    $('workspace').hidden = true;
    $('headerActions').hidden = true;
    $('auth').hidden = false;
  };

  // ---- detector status ----
  async function refreshDetectorStatus() {
    const r = await api('/api/vision/status');
    if (!r.ok) return;
    const d = r.data;
    const label = d.has_yolo ? `${d.object_detector} + ${d.hazard_detector}` : `fallback (${d.hazard_detector})`;
    $('detectorBadge').innerHTML = `<span class="dot"></span>${esc(label)}`;
    $('detectorBadge').className = 'badge ' + (d.has_yolo ? 'ok' : 'warn');
  }

  // ---- auth ----
  async function enterApp(userData) {
    me = userData;
    $('auth').hidden = true;
    $('workspace').hidden = false;
    $('headerActions').hidden = false;
    $('userBadge').textContent = me.username;
    $('userRoleLabel').textContent = me.role === 'family' ? 'Family / Caregiver' : 'Navigation User';
    $('userAvatar').textContent = (me.username || 'A')[0].toUpperCase();
    applySettings(me.settings);
    refreshDetectorStatus();
  }

  async function doAuth(kind) {
    const body = {
      username: $('username').value.trim(),
      password: $('password').value,
      email: $('email').value.trim(),
      role: $('role').value,
    };
    if (kind === 'register') {
      const r = await post('/api/auth/register', body);
      if (!r.ok) return alert(r.data.error || 'Registration failed');
    }
    const r = await post('/api/auth/login', { username: body.username, password: body.password });
    if (!r.ok) return alert(r.data.error || 'Login failed');
    const info = await api('/api/auth/me');
    if (info.ok) enterApp(info.data);
  }
  $('login').onclick = () => doAuth('login');
  $('register').onclick = () => doAuth('register');
  $('password').onkeydown = e => { if (e.key === 'Enter') doAuth('login'); };

  $('forgotToggle').onclick = () => { $('forgotBox').hidden = !$('forgotBox').hidden; };
  $('requestResetBtn').onclick = async () => {
    const r = await post('/api/auth/forgot-password', { username: $('forgotUser').value.trim() });
    if (!r.ok) return ($('resetMsg').textContent = r.data.error || 'Error');
    if (r.data.dev_reset_token) {
      $('resetToken').value = r.data.dev_reset_token;
      $('resetMsg').textContent = `Token ready (prototype preview filled in): ${r.data.note || ''}`;
    } else {
      $('resetMsg').textContent = r.data.message || 'Check your email.';
    }
  };
  $('confirmResetBtn').onclick = async () => {
    const r = await post('/api/auth/reset-password', {
      token: $('resetToken').value.trim(),
      new_password: $('resetNewPassword').value,
    });
    $('resetMsg').textContent = r.ok ? r.data.message : (r.data.error || 'Failed');
  };

  if (document.body.dataset.authenticated === '1') {
    api('/api/auth/me').then(r => { if (r.ok && r.data.id) enterApp(r.data); });
  }

  // ---- navigation session ----
  let since = 0, pollTimer = null, watchId = null;

  async function startNav() {
    let steps;
    try { steps = JSON.parse($('route').value); } catch (e) { return alert('Route JSON is invalid'); }
    const r = await post('/api/navigation/start', { steps });
    if (!r.ok) return alert(r.data.error || 'Could not start navigation');
    since = 0;
    clearInterval(pollTimer);
    scheduler.enqueue({ type: 'test', text: 'Guidance audio enabled.', priority: 5 });
    pollTimer = setInterval(poll, 800);
    if ('geolocation' in navigator) {
      if (watchId !== null) navigator.geolocation.clearWatch(watchId);
      watchId = navigator.geolocation.watchPosition(
        p => post('/api/navigation/position', {
          lat: p.coords.latitude, lng: p.coords.longitude, accuracy: p.coords.accuracy,
        }),
        err => showLog({ priority: 0, text: 'GPS error: ' + err.message }),
        { enableHighAccuracy: true, maximumAge: 1000 });
    }
  }

  async function stopNav(silent = false) {
    clearInterval(pollTimer); pollTimer = null;
    stopCamera();
    if (watchId !== null && 'geolocation' in navigator) {
      navigator.geolocation.clearWatch(watchId);
      watchId = null;
    }
    if (!silent) await post('/api/navigation/stop', {});
    $('status').textContent = 'Idle';
  }

  async function poll() {
    const r = await api('/api/navigation/events?since=' + since);
    if (!r.ok) return;
    for (const ev of r.data.events || []) {
      since = Math.max(since, ev.id);
      showLog(ev);
      if (audioAlerts || ev.priority === 0 || ev.priority === 3) {
        scheduler.enqueue(ev);
      }
    }
    const s = r.data.status || {};
    $('status').textContent = s.active
      ? `Step ${s.step_index + 1}/${s.steps} · ${Math.round(s.distance_to_maneuver || 0)}m`
      : 'Idle';
  }

  async function findRoute() {
    const q = $('dest').value.trim();
    if (!q) return alert('Type a destination first');
    if (!('geolocation' in navigator)) return alert('This browser has no location support');
    $('routeInfo').textContent = 'Getting your location…';
    navigator.geolocation.getCurrentPosition(async p => {
      $('routeInfo').textContent = 'Finding a walking route…';
      const r = await post('/api/navigation/route', {
        origin: { lat: p.coords.latitude, lng: p.coords.longitude }, destination: q,
      });
      if (!r.ok) { $('routeInfo').textContent = 'Could not find a route: ' + (r.data.error || r.status); return; }
      $('route').value = JSON.stringify(r.data.steps, null, 2);
      const km = (r.data.distance_m / 1000).toFixed(2), min = Math.round(r.data.duration_s / 60);
      $('routeInfo').textContent = `${r.data.destination.label} — ${km} km, ~${min} min, ${r.data.steps.length} steps. Press Start navigation.`;
    }, err => { $('routeInfo').textContent = 'Location error: ' + err.message; },
    { enableHighAccuracy: true, timeout: 15000 });
  }

  // ---- live radar + KPI helpers ----
  function updateLiveRadar(dets, latencyMs, fps) {
    const zones = { left: null, centre: null, right: null };
    let closest = null;
    for (const d of dets) {
      if (d.label === 'tactile_paving') continue;
      const z = d.zone || 'centre';
      if (zones[z] === null || (d.distance_m ?? 99) < (zones[z].distance_m ?? 99)) {
        zones[z] = d;
      }
      if (!closest || (d.distance_m ?? 99) < (closest.distance_m ?? 99)) {
        closest = d;
      }
    }
    for (const z of ['left', 'centre', 'right']) {
      const tile = $(`radar-${z}`);
      if (!tile) continue;
      const d = zones[z];
      tile.className = 'zone-tile ' + (d ? `state-${d.proximity || 'medium'}` : 'state-clear');
      tile.querySelector('.z-obj').textContent = d ? d.label.replace(/_/g, ' ') : 'Clear';
      tile.querySelector('.z-dist').textContent = d && d.distance_m != null ? `~${Number(d.distance_m).toFixed(1)} m` : '—';
    }
    $('liveKpiDet').textContent = String(dets.length);
    $('liveKpiClosest').textContent = closest ? `${closest.label.replace(/_/g, ' ')} ~${Number(closest.distance_m).toFixed(1)}m` : 'Clear';
    const card = $('liveClosestCard');
    card.className = 'kpi ' + (closest
      ? (closest.proximity === 'very_close' ? 'k-coral' : closest.proximity === 'near' ? 'k-amber' : 'k-cobalt')
      : 'k-emerald');
    $('liveKpiSpeed').textContent = fps ? `${fps.toFixed(1)} FPS` : `${latencyMs} ms`;
  }

  // ---- live camera: native 30-60 FPS <video> + transparent <canvas> overlay ----
  let stream = null, seq = 0, camTimer = null, inFlight = false, activeAbort = null;
  let lastDetections = [], lastDetSize = { w: 0, h: 0 }, lastQuality = null, overlayRaf = null;
  let smoothedFps = 0, lastFrameDoneAt = 0;
  const captureCanvas = document.createElement('canvas');
  const captureCtx = captureCanvas.getContext('2d');

  const PROX_COLORS = {
    very_close: '#ef4444',
    near: '#f59e0b',
    medium: '#3b82f6',
    far: '#22c55e',
    unknown: '#94a3b8',
  };

  function clearOverlay() {
    const cv = $('liveCanvas');
    if (!cv) return;
    cv.getContext('2d').clearRect(0, 0, cv.width, cv.height);
  }

  function drawOverlay() {
    overlayRaf = null;
    if (!stream) return;
    const v = $('video'), cv = $('liveCanvas'), stage = cv.parentElement;
    if (!$('liveAnnotateToggle').checked || !v.videoWidth || !v.videoHeight) {
      clearOverlay();
      return;
    }
    const dpr = window.devicePixelRatio || 1;
    const sw = Math.max(1, stage.clientWidth);
    const sh = Math.max(1, stage.clientHeight);
    if (cv.width !== Math.round(sw * dpr) || cv.height !== Math.round(sh * dpr)) {
      cv.width = Math.round(sw * dpr);
      cv.height = Math.round(sh * dpr);
    }
    const ctx = cv.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, sw, sh);

    const vw = v.videoWidth, vh = v.videoHeight;
    const scale = Math.min(sw / vw, sh / vh);
    const drawW = vw * scale, drawH = vh * scale;
    const ox = (sw - drawW) / 2, oy = (sh - drawH) / 2;

    const xl = ox + drawW / 3, xr = ox + (2 * drawW) / 3;
    ctx.strokeStyle = 'rgba(250, 204, 21, 0.80)';
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(xl, oy); ctx.lineTo(xl, oy + drawH);
    ctx.moveTo(xr, oy); ctx.lineTo(xr, oy + drawH);
    ctx.stroke();

    ctx.font = '700 11px system-ui, sans-serif';
    for (const [label, zx] of [['LEFT', ox + drawW / 6], ['CENTRE', ox + drawW / 2], ['RIGHT', ox + (5 * drawW) / 6]]) {
      const tw = ctx.measureText(label).width;
      ctx.fillStyle = 'rgba(13, 17, 23, 0.72)';
      ctx.fillRect(zx - tw / 2 - 6, oy + 7, tw + 12, 18);
      ctx.fillStyle = '#facc15';
      ctx.fillText(label, zx - tw / 2, oy + 20);
    }

    const srcW = lastDetSize.w || vw;
    const srcH = lastDetSize.h || vh;
    const sx = drawW / srcW, sy = drawH / srcH;

    ctx.font = '700 12px system-ui, sans-serif';
    for (const det of lastDetections) {
      if (!det.bbox || det.bbox.length < 4) continue;
      const x1 = ox + det.bbox[0] * sx;
      const y1 = oy + det.bbox[1] * sy;
      const x2 = ox + det.bbox[2] * sx;
      const y2 = oy + det.bbox[3] * sy;
      const isPaving = det.label === 'tactile_paving' || det.category === 'paving';
      const color = isPaving ? '#facc15' : (det.category === 'hazard' && (det.proximity === 'very_close' || det.proximity === 'near') ? '#dc2626' : (PROX_COLORS[det.proximity] || '#ef4444'));

      ctx.strokeStyle = color;
      ctx.lineWidth = det.proximity === 'very_close' ? 3.5 : 2.5;
      ctx.strokeRect(x1, y1, Math.max(2, x2 - x1), Math.max(2, y2 - y1));

      const distTxt = det.distance_m != null ? ` ~${Number(det.distance_m).toFixed(1)}m` : '';
      const estTxt = det.source === 'heuristic' ? ' est' : '';
      const text = `${det.label.replace(/_/g, ' ')} ${Number(det.conf || 0).toFixed(2)}${distTxt}${estTxt}`;
      const tw = ctx.measureText(text).width;
      const py = Math.max(oy, y1 - 21);
      ctx.fillStyle = color;
      ctx.fillRect(x1, py, Math.min(ox + drawW - x1, tw + 10), 21);
      ctx.fillStyle = isPaving ? '#0f1115' : '#ffffff';
      ctx.fillText(text, x1 + 5, py + 15);
    }

    if (lastQuality && lastQuality.warning) {
      ctx.fillStyle = 'rgba(13, 17, 23, 0.84)';
      ctx.fillRect(ox, oy + drawH - 25, drawW, 25);
      ctx.fillStyle = '#facc15';
      ctx.font = '600 12px system-ui, sans-serif';
      ctx.fillText(lastQuality.warning.slice(0, 72), ox + 8, oy + drawH - 8);
    }
  }

  function scheduleOverlay() {
    if (!overlayRaf) overlayRaf = requestAnimationFrame(drawOverlay);
  }

  async function startCamera() {
    if (stream) { stopCamera(); return; }
    stream = await navigator.mediaDevices.getUserMedia({
      video: { facingMode: 'environment', width: { ideal: 640 }, height: { ideal: 480 }, frameRate: { ideal: 30 } },
      audio: false,
    });
    const v = $('video');
    v.srcObject = stream;
    await v.play();
    $('cam').textContent = 'Disable camera';
    $('liveMetrics').textContent = 'Camera active';
    lastDetections = []; lastQuality = null; smoothedFps = 0; lastFrameDoneAt = 0;
    scheduleOverlay();
    if (!pollTimer) pollTimer = setInterval(poll, 1000);
    window.addEventListener('resize', scheduleOverlay);
    loop();
  }

  function stopCamera() {
    clearTimeout(camTimer); camTimer = null;
    if (activeAbort) { activeAbort.abort(); activeAbort = null; }
    if (overlayRaf) { cancelAnimationFrame(overlayRaf); overlayRaf = null; }
    window.removeEventListener('resize', scheduleOverlay);
    if (stream) stream.getTracks().forEach(t => t.stop());
    stream = null;
    inFlight = false;
    lastDetections = []; lastQuality = null;
    clearOverlay();
    updateLiveRadar([], 0, 0);
    $('liveKpiSpeed').textContent = '—';
    $('cam').textContent = 'Enable camera';
    $('liveMetrics').textContent = 'Camera off';
  }

  function loop() {
    camTimer = setTimeout(async () => {
      if (!stream) return;
      if (!inFlight) {
        const myStream = stream;
        inFlight = true;
        const v = $('video');
        let nextDelay = 15;
        if (v.videoWidth > 0 && v.videoHeight > 0) {
          const imgsz = Number($('liveImgsz').value || 416);
          const scale = Math.min(1, imgsz / v.videoWidth);
          const cw = Math.max(1, Math.round(v.videoWidth * scale));
          const ch = Math.max(1, Math.round(v.videoHeight * scale));
          if (captureCanvas.width !== cw || captureCanvas.height !== ch) {
            captureCanvas.width = cw; captureCanvas.height = ch;
          }
          captureCtx.drawImage(v, 0, 0, cw, ch);
          const captured = Date.now() / 1000;
          const blob = await new Promise(res => captureCanvas.toBlob(res, 'image/jpeg', 0.62));
          if (blob && stream === myStream) {
            const fd = new FormData();
            const wantObj = $('liveDetectToggle').checked;
            fd.append('frame', blob, 'f.jpg');
            fd.append('seq', ++seq);
            fd.append('width', cw);
            fd.append('height', ch);
            fd.append('captured_at', captured);
            fd.append('detect_objects', wantObj ? '1' : '0');
            fd.append('annotate', '0');
            fd.append('imgsz', String(imgsz));

            const t0 = performance.now();
            const controller = new AbortController();
            activeAbort = controller;
            const killer = setTimeout(() => controller.abort(), 2500);
            try {
              const resp = await fetch('/api/navigation/frame', {
                method: 'POST', body: fd, credentials: 'same-origin', signal: controller.signal,
              });
              const j = await resp.json();
              if (stream !== myStream) return;
              const rtt = Math.round(performance.now() - t0);
              const now = performance.now();
              if (lastFrameDoneAt > 0) {
                const instFps = 1000 / Math.max(1, now - lastFrameDoneAt);
                smoothedFps = smoothedFps ? smoothedFps * 0.7 + instFps * 0.3 : instFps;
              }
              lastFrameDoneAt = now;
              if (j.accepted) {
                lastDetections = j.detections || [];
                lastDetSize = { w: j.width || cw, h: j.height || ch };
                lastQuality = j.quality || null;
                scheduleOverlay();
                updateLiveRadar(lastDetections, j.latency_ms ?? rtt, smoothedFps);
                const fpsTxt = smoothedFps ? ` · ${smoothedFps.toFixed(1)} FPS` : '';
                $('liveMetrics').textContent = `${j.detector || 'ok'} · ${j.latency_ms ?? rtt} ms${fpsTxt}`;
                if (j.quality) {
                  $('liveQuality').textContent = j.quality.warning
                    ? `Warning: ${j.quality.warning}`
                    : `Quality: ${j.quality.status} (luma ${j.quality.brightness}, sharp ${j.quality.sharpness})`;
                }
                if (j.alerts && j.alerts.length) {
                  for (const ev of j.alerts) {
                    if (ev.id !== undefined) since = Math.max(since, ev.id);
                    showLog(ev);
                    if (audioAlerts || ev.priority === 0 || ev.priority === 3) {
                      scheduler.enqueue(ev);
                    }
                  }
                }
              }
            } catch (e) {
              nextDelay = 150;
            } finally {
              clearTimeout(killer);
              if (activeAbort === controller) activeAbort = null;
            }
          }
        }
        if (stream === myStream) {
          inFlight = false;
          camTimer = setTimeout(loop, nextDelay);
        }
        return;
      }
      if (stream) loop();
    }, 10);
  }

  $('liveAnnotateToggle').onchange = scheduleOverlay;
  $('find').onclick = findRoute;
  $('start').onclick = startNav;
  $('stop').onclick = () => stopNav(false);
  $('cam').onclick = () => startCamera().catch(e => alert('Camera: ' + e.message));

  // ---- image upload & drag-and-drop studio ----
  function renderImageResult(d) {
    $('imgPreview').src = d.annotated_image;
    $('imgPreview').classList.remove('hidden');
    $('imgEmpty').classList.add('hidden');
    lastSummary = d.summary || '';
    $('imgSummaryText').textContent = lastSummary;
    $('imgSummaryBox').classList.remove('hidden');
    $('imgKpis').hidden = false;
    $('kpiDetCount').textContent = String((d.detections || []).length);
    $('kpiLatency').textContent = `${d.latency_ms} ms`;
    $('kpiQuality').textContent = d.quality ? d.quality.status : '—';
    $('kpiPaving').textContent = d.paving_observation && d.paving_observation.valid
      ? `${d.paving_observation.state} (${d.paving_observation.offset.toFixed(2)})` : 'none';
    const tbody = $('detTableBody');
    tbody.innerHTML = '';
    if (d.detections && d.detections.length) {
      $('detTable').hidden = false;
      for (const det of d.detections) {
        const pct = Math.round(det.conf * 100);
        const pClass = det.proximity === 'very_close' ? 'danger' : det.proximity === 'near' ? 'warn' : det.proximity === 'medium' ? 'info' : 'ok';
        const tr = document.createElement('tr');
        tr.innerHTML = `
          <td><strong>${esc(det.label.replace(/_/g, ' '))}</strong></td>
          <td><span class="badge teal">${esc(det.zone)}</span></td>
          <td class="mono">~${Number(det.distance_m).toFixed(1)} m</td>
          <td><span class="badge ${pClass}">${esc(det.proximity)}</span></td>
          <td>${pct}%<div class="bar"><span style="width:${pct}%"></span></div></td>
          <td><span class="badge">${esc(det.source)}</span></td>`;
        tbody.appendChild(tr);
      }
    } else {
      $('detTable').hidden = true;
    }
    scheduler.enqueue({ text: lastSummary, priority: 4 });
  }

  async function analyzeBlob(blob, filename) {
    const fd = new FormData();
    fd.append('image', blob, filename || 'upload.jpg');
    fd.append('heuristics', $('imgHeuristics').checked ? '1' : '0');
    fd.append('only_navigation', $('imgOnlyNav').checked ? '1' : '0');
    const r = await api('/api/vision/analyze-image', { method: 'POST', body: fd });
    if (!r.ok) return alert(r.data.error || 'Analysis failed');
    renderImageResult(r.data);
  }

  $('analyzeImgBtn').onclick = () => {
    const f = $('imgFile').files[0];
    if (!f) return alert('Choose an image first');
    analyzeBlob(f, f.name);
  };
  const dz = $('imgDropzone');
  dz.ondragover = e => { e.preventDefault(); dz.classList.add('dragover'); };
  dz.ondragleave = () => dz.classList.remove('dragover');
  dz.ondrop = e => {
    e.preventDefault();
    dz.classList.remove('dragover');
    const f = e.dataTransfer.files && e.dataTransfer.files[0];
    if (f) analyzeBlob(f, f.name);
  };

  $('captureSnapBtn').onclick = async () => {
    const v = $('video');
    if (!stream || !v.videoWidth) return alert('Enable the camera in Live Navigation first.');
    const c = document.createElement('canvas');
    c.width = v.videoWidth; c.height = v.videoHeight;
    c.getContext('2d').drawImage(v, 0, 0);
    const blob = await new Promise(res => c.toBlob(res, 'image/jpeg', 0.9));
    analyzeBlob(blob, 'snapshot.jpg');
  };
  $('speakSummaryBtn').onclick = () => {
    if (lastSummary) scheduler.enqueue({ text: lastSummary, priority: 4 });
  };

  // ---- recorded video analysis ----
  $('analyzeVidBtn').onclick = async () => {
    const f = $('vidFile').files[0];
    if (!f) return alert('Choose a video file first');
    $('vidStatus').textContent = 'Processing video… this may take a moment.';
    $('vidResult').hidden = true;
    const fd = new FormData();
    fd.append('video', f, f.name);
    fd.append('frame_stride', $('vidStride').value || '5');
    fd.append('max_frames', $('vidMaxFrames').value || '60');
    const r = await api('/api/vision/analyze-video', { method: 'POST', body: fd });
    if (!r.ok) { $('vidStatus').textContent = 'Error: ' + (r.data.error || r.status); return; }
    const d = r.data;
    $('vidStatus').textContent = `Processed ${d.processed_frames} sampled frames (${d.resolution}, ${d.video_fps} source FPS) using ${d.detector}.`;
    $('vidResult').hidden = false;
    $('vidKpiFrames').textContent = String(d.processed_frames);
    $('vidKpiFps').textContent = String(d.estimated_processing_fps);
    $('vidKpiPaving').textContent = `${Math.round((d.paving_detected_ratio || 0) * 100)}%`;
    $('vidKpiClosest').textContent = d.closest_obstacle
      ? `${d.closest_obstacle.label} ~${d.closest_obstacle.distance_m}m` : 'none';
    if (d.annotated_video_url) {
      $('vidPlayerWrap').hidden = false;
      $('vidDownload').href = d.annotated_video_url;
    } else {
      $('vidPlayerWrap').hidden = true;
    }
    const tb = $('vidTimelineBody');
    tb.innerHTML = '';
    for (const row of (d.timeline || []).slice(0, 50)) {
      const tr = document.createElement('tr');
      tr.innerHTML = `<td class="mono">${esc(row.timestamp_s)}</td><td>${esc((row.top_objects || []).join(', ') || 'none')}</td><td><span class="badge ${row.quality === 'good' ? 'ok' : 'warn'}">${esc(row.quality)}</span></td><td>${esc(row.paving_state)}</td>`;
      tb.appendChild(tr);
    }
  };

  // ---- speech recognition with pre-flight mic check, toggle, live transcript & inline fallback ----
  let activeRecognition = null;
  let activeRecBtn = null;
  let recTimer = null;

  function setVoiceStatus(msg, isError = false, openBar = true) {
    const bar = $('voiceBar');
    const st = $('voiceStatus');
    if (bar && openBar) bar.hidden = false;
    if (bar) bar.classList.toggle('error', Boolean(isError));
    if (st) st.textContent = msg;
    const chatInput = $('chatInput');
    if (isError && chatInput && !$('tab-assistant').hidden) {
      chatInput.placeholder = msg;
    }
  }

  function stopListening() {
    clearTimeout(recTimer); recTimer = null;
    if (activeRecBtn) {
      activeRecBtn.classList.remove('listening');
      activeRecBtn = null;
    }
    if (activeRecognition) {
      const r = activeRecognition;
      activeRecognition = null;
      try { r.stop(); } catch (e) {}
    }
    scheduler.setListening(false);
  }

  function translateSpeechError(code) {
    switch (code) {
      case 'not-allowed':
      case 'service-not-allowed':
        return 'Microphone permission denied. Allow Microphone in your browser address bar for 127.0.0.1:8123 and try again.';
      case 'audio-capture':
        return 'No working microphone found, or another app is using it. Check Windows Sound → Input.';
      case 'network':
        return 'Browser speech service is unreachable (Chrome/Edge need internet for built-in voice input; Brave/offline blocks it). Type a command below or tap a chip.';
      case 'no-speech':
        return 'No speech heard. Tap Voice cmd again and speak closer to the mic.';
      case 'aborted':
        return '';
      default:
        return `Voice input error (${code || 'unknown'}). You can type a command below instead.`;
    }
  }

  async function listenOnce(onText, btnEl, opts = {}) {
    // Toggle off if the same mic button is already listening
    if (activeRecognition) {
      const wasSame = activeRecBtn === btnEl;
      stopListening();
      if (wasSame) {
        setVoiceStatus('Stopped listening.', false, Boolean(opts.showBar));
        return;
      }
    }

    const showBar = Boolean(opts.showBar);
    const reportError = msg => {
      scheduler.setListening(false);
      if (!msg) return;
      setVoiceStatus(msg, true, showBar);
      showLog({ priority: 4, text: `Voice: ${msg}` });
    };

    if (!window.isSecureContext) {
      reportError('Voice input requires HTTPS or http://127.0.0.1 / localhost.');
      return;
    }

    const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SR) {
      reportError('Built-in voice recognition is not supported in this browser (try Chrome or Edge). Type a command below.');
      if (showBar && $('quickCmdInput')) $('quickCmdInput').focus();
      return;
    }

    // Silence all ARIADNE speech immediately while the user prepares to speak / is speaking
    scheduler.setListening(true);

    // Pre-flight microphone permission & hardware check for crisp errors
    if (navigator.mediaDevices && navigator.mediaDevices.getUserMedia) {
      try {
        const tmpStream = await navigator.mediaDevices.getUserMedia({ audio: true });
        tmpStream.getTracks().forEach(t => t.stop());
      } catch (err) {
        const name = (err && err.name) || '';
        if (name === 'NotAllowedError' || name === 'PermissionDeniedError') {
          reportError('Microphone permission denied. Allow Microphone in your browser settings and retry.');
        } else if (name === 'NotFoundError' || name === 'DevicesNotFoundError') {
          reportError('No microphone detected. Plug in or enable a mic in Windows Sound Settings.');
        } else if (name === 'NotReadableError' || name === 'TrackStartError') {
          reportError('Microphone is busy in another app. Close other mic apps and retry.');
        } else {
          reportError(`Could not access microphone (${name || err.message || 'error'}). Type a command below.`);
        }
        if (showBar && $('quickCmdInput')) $('quickCmdInput').focus();
        return;
      }
    }

    let finalTranscript = '';
    let gotError = false;
    const rec = new SR();
    rec.lang = navigator.language || 'en-IN';
    rec.interimResults = true;
    rec.maxAlternatives = 1;
    rec.continuous = false;

    activeRecognition = rec;
    activeRecBtn = btnEl || null;
    if (btnEl) btnEl.classList.add('listening');
    setVoiceStatus('Listening (audio paused)… speak a command now (tap again to stop).', false, showBar);

    // Safety guard so UI never gets stuck if browser fails to fire onend
    recTimer = setTimeout(() => {
      if (activeRecognition === rec) {
        stopListening();
        if (!finalTranscript && !gotError) reportError('Timed out waiting for speech. Try again or type below.');
      }
    }, 12000);

    rec.onresult = e => {
      let interim = '';
      for (let i = e.resultIndex; i < e.results.length; i++) {
        const txt = e.results[i][0].transcript;
        if (e.results[i].isFinal) finalTranscript += txt;
        else interim += txt;
      }
      const preview = (finalTranscript || interim).trim();
      if (preview) setVoiceStatus(`Heard: "${preview}"`, false, showBar);
    };

    rec.onerror = e => {
      gotError = true;
      const errCode = e && e.error;
      // Retry once with en-US if browser rejects locale
      if (errCode === 'language-not-supported' && rec.lang !== 'en-US') {
        try {
          stopListening();
          const retry = new SR();
          retry.lang = 'en-US';
          retry.interimResults = false;
          retry.maxAlternatives = 1;
          activeRecognition = retry;
          activeRecBtn = btnEl || null;
          if (btnEl) btnEl.classList.add('listening');
          retry.onresult = ev => { stopListening(); onText(ev.results[0][0].transcript); };
          retry.onerror = ev => { stopListening(); reportError(translateSpeechError(ev && ev.error)); };
          retry.onend = () => stopListening();
          retry.start();
          return;
        } catch (ignore) {}
      }
      stopListening();
      const msg = translateSpeechError(errCode);
      if (msg) {
        reportError(msg);
        if (showBar && $('quickCmdInput')) $('quickCmdInput').focus();
      }
    };

    rec.onend = () => {
      const heard = finalTranscript.trim();
      if (activeRecognition === rec) stopListening();
      if (heard && !gotError) {
        setVoiceStatus(`Running: "${heard}"`, false, showBar);
        onText(heard);
      } else if (!gotError && !heard) {
        setVoiceStatus('No speech heard. Tap Voice cmd again or type a command below.', true, showBar);
      }
    };

    try {
      rec.start();
    } catch (e) {
      stopListening();
      reportError(`Could not start voice recognition (${e.message || e.name}). Type a command below instead.`);
    }
  }

  // ---- multi-agent assistant ----
  function appendChat(role, content, agent) {
    const div = document.createElement('div');
    div.className = `chat-msg ${role}`;
    if (role === 'assistant' && agent) {
      div.innerHTML = `<span class="agent-tag ${esc(agent)}">${esc(agent)}</span>${esc(content)}`;
    } else {
      div.textContent = content;
    }
    $('chatLog').appendChild(div);
    $('chatLog').scrollTop = $('chatLog').scrollHeight;
  }

  async function loadChatHistory() {
    const r = await api('/api/assistant/history');
    if (!r.ok) return;
    $('chatLog').innerHTML = '';
    for (const m of r.data.messages || []) appendChat(m.role, m.content, m.agent);
  }

  async function sendAssistantMessage(text, speakOut = true) {
    const msg = (text || '').trim();
    if (!msg) return;
    appendChat('user', msg);
    const r = await post('/api/assistant/chat', { message: msg, speak: false });
    if (!r.ok) {
      const err = r.data.error || 'Error';
      appendChat('assistant', err, 'router');
      showLog({ priority: 4, text: `Assistant error: ${err}` });
      return;
    }
    appendChat('assistant', r.data.reply, r.data.agent);
    // Mirror reply into Live Navigation Guidance Feed so voice commands give immediate feedback
    showLog({ priority: 4, text: `[${r.data.agent}] ${r.data.reply}` });
    setVoiceStatus(`[${r.data.agent}] ${r.data.reply}`, false, false);
    if (speakOut) scheduler.enqueue({ text: r.data.reply, priority: 4 });
    if (r.data.data && r.data.data.settings) applySettings(r.data.data.settings);
    if (r.data.data && r.data.data.action === 'load_route' && r.data.data.route) {
      $('route').value = JSON.stringify(r.data.data.route.steps, null, 2);
      $('routeInfo').textContent = `Loaded route to ${r.data.data.route.destination.label}`;
    }
    if (r.data.data && r.data.data.action === 'stop_navigation') stopNav(false);
  }

  $('chatSendBtn').onclick = () => {
    const txt = $('chatInput').value;
    $('chatInput').value = '';
    sendAssistantMessage(txt, true);
  };
  $('chatInput').onkeydown = e => { if (e.key === 'Enter') $('chatSendBtn').click(); };
  $('chatMicBtn').onclick = () => listenOnce(t => { $('chatInput').value = t; sendAssistantMessage(t, true); }, $('chatMicBtn'), { showBar: false });
  $('voiceCmdBtn').onclick = () => listenOnce(t => sendAssistantMessage(t, true), $('voiceCmdBtn'), { showBar: true });
  $('voiceBarClose').onclick = () => { stopListening(); $('voiceBar').hidden = true; };
  $('quickCmdSend').onclick = () => {
    const txt = $('quickCmdInput').value;
    $('quickCmdInput').value = '';
    sendAssistantMessage(txt, true);
  };
  $('quickCmdInput').onkeydown = e => { if (e.key === 'Enter') $('quickCmdSend').click(); };
  document.querySelectorAll('.chip[data-prompt]').forEach(ch => {
    ch.onclick = () => sendAssistantMessage(ch.dataset.prompt, true);
  });

  // ---- family ----
  async function loadFamily() {
    const [linksRes, msgsRes] = await Promise.all([api('/api/family/links'), api('/api/family/messages')]);
    const box = $('familyLinks'), sel = $('msgRecipient');
    box.innerHTML = ''; sel.innerHTML = '';
    if (linksRes.ok) {
      if (!linksRes.data.links.length) {
        box.innerHTML = '<p class="muted">No linked accounts yet. Add a username above to share GPS and receive P3 messages.</p>';
      }
      for (const l of linksRes.data.links) {
        const opt = document.createElement('option');
        opt.value = l.peer_id;
        opt.textContent = `${l.peer_username} (${l.relation})`;
        sel.appendChild(opt);
        const loc = l.latest_location;
        const locHtml = loc
          ? `<span class="mono">${Number(loc.lat).toFixed(5)}, ${Number(loc.lng).toFixed(5)}</span> ` +
            `<a class="badge info" target="_blank" rel="noopener" href="https://www.openstreetmap.org/?mlat=${loc.lat}&mlon=${loc.lng}#map=17/${loc.lat}/${loc.lng}">Map</a>`
          : 'No GPS shared yet';
        const div = document.createElement('div');
        div.className = 'peer-card';
        const initial = esc((l.peer_username || '?')[0].toUpperCase());
        div.innerHTML = `
          <div style="display:flex;align-items:center;gap:10px;min-width:0">
            <div class="avatar">${initial}</div>
            <div>
              <div><strong>${esc(l.peer_username)}</strong> <span class="badge violet">${esc(l.relation)}</span> <span class="badge ${l.navigation_status.active ? 'ok' : ''}">${l.navigation_status.active ? 'nav active' : 'idle'}</span></div>
              <div class="muted" style="margin-top:3px">${locHtml}</div>
            </div>
          </div>`;
        const actions = document.createElement('div');
        actions.className = 'row tight';
        const msgBtn = document.createElement('button');
        msgBtn.className = 'secondary small';
        msgBtn.textContent = 'Message';
        msgBtn.onclick = () => { sel.value = String(l.peer_id); $('msgText').focus(); };
        const rm = document.createElement('button');
        rm.className = 'secondary small';
        rm.textContent = 'Unlink';
        rm.onclick = async () => { await del(`/api/family/link/${l.peer_id}`); loadFamily(); };
        actions.appendChild(msgBtn);
        actions.appendChild(rm);
        div.appendChild(actions);
        box.appendChild(div);
      }
    }
    const ul = $('familyMessages');
    ul.innerHTML = '';
    if (msgsRes.ok) {
      for (const m of msgsRes.data.messages || []) {
        const li = document.createElement('li');
        li.className = 'p3';
        li.innerHTML = `<span class="p-tag">P3</span><span><strong>${esc(m.sender_username)} → ${esc(m.recipient_username)}:</strong> ${esc(m.text)}</span>`;
        ul.appendChild(li);
      }
    }
  }
  $('linkBtn').onclick = async () => {
    const r = await post('/api/family/link', {
      username: $('linkUsername').value.trim(),
      relation: $('linkRelation').value.trim() || 'family',
    });
    if (!r.ok) return alert(r.data.error || 'Could not link account');
    $('linkUsername').value = '';
    loadFamily();
  };
  $('refreshFamilyBtn').onclick = loadFamily;
  $('sendMsgBtn').onclick = async () => {
    const rec = $('msgRecipient').value, txt = $('msgText').value.trim();
    if (!rec || !txt) return alert('Select a linked recipient and enter a message.');
    const r = await post('/api/family/message', { recipient_id: Number(rec), text: txt });
    if (!r.ok) return alert(r.data.error || 'Could not send message');
    $('msgText').value = '';
    loadFamily();
  };

  // ---- evaluation & safety ----
  function renderEvalResult(run) {
    const m = run.metrics;
    $('evalResult').hidden = false;
    $('evMeanLat').textContent = `${m.overall.mean_latency_ms} ms`;
    $('evP95Lat').textContent = `${m.overall.p95_latency_ms} ms`;
    $('evFps').textContent = String(m.overall.estimated_fps);
    $('evDetector').textContent = m.detector;
    const tb = $('evalTableBody');
    tb.innerHTML = '';
    for (const [cond, stats] of Object.entries(m.conditions || {})) {
      const ret = stats.retention_vs_normal == null ? '—' : `${Math.round(stats.retention_vs_normal * 100)}%`;
      const retW = stats.retention_vs_normal == null ? 0 : Math.round(stats.retention_vs_normal * 100);
      const qStatuses = (stats.quality_statuses || []).join(', ');
      const qClass = qStatuses === 'good' ? 'ok' : 'warn';
      const tr = document.createElement('tr');
      tr.innerHTML = `
        <td><strong>${esc(cond)}</strong></td>
        <td>${esc(stats.avg_detections)}</td>
        <td class="mono">${esc(stats.avg_confidence)}</td>
        <td class="mono">${esc(stats.avg_latency_ms)} ms</td>
        <td><span class="badge ${qClass}">${esc(qStatuses)}</span></td>
        <td>${esc(ret)}<div class="bar ${retW < 60 ? 'amber' : 'emerald'}"><span style="width:${retW}%"></span></div></td>`;
      tb.appendChild(tr);
    }
  }

  $('runEvalBtn').onclick = async () => {
    $('evalStatus').textContent = 'Running 6-condition lighting benchmark…';
    const fd = new FormData();
    const f = $('evalFile').files[0];
    if (f) fd.append('image', f, f.name);
    const r = await api('/api/eval/run', { method: 'POST', body: fd });
    if (!r.ok) { $('evalStatus').textContent = 'Error: ' + (r.data.error || r.status); return; }
    $('evalStatus').textContent = `Benchmark complete (${r.data.name}).`;
    renderEvalResult(r.data);
    loadEvalHistory();
  };

  async function loadEvalHistory() {
    const r = await api('/api/eval/runs');
    if (!r.ok) return;
    if (!r.data.runs.length) { $('evalHistory').textContent = 'No runs saved yet.'; return; }
    $('evalHistory').innerHTML = r.data.runs.map(run =>
      `<div style="display:flex;flex-wrap:wrap;align-items:center;gap:8px;padding:7px 0;border-bottom:1px solid var(--line)">
        <strong>${esc(run.name)}</strong>
        <span class="badge info">${esc(run.detector)}</span>
        <span class="badge amber">${esc(run.metrics.overall.mean_latency_ms)} ms</span>
        <span class="badge ok">${esc(run.metrics.overall.estimated_fps)} FPS</span>
        <span class="muted">${esc(run.created_at)}</span>
      </div>`
    ).join('');
  }
  $('loadEvalHistoryBtn').onclick = loadEvalHistory;

  async function loadChecklist() {
    const r = await api('/api/eval/checklist');
    if (!r.ok) return;
    const saved = JSON.parse(localStorage.getItem('ariadne_checklist') || '{}');
    const box = $('checklistBox');
    box.innerHTML = '';
    const items = r.data.checklist || [];
    const updateProg = () => {
      const done = items.filter(it => saved[it.id]).length;
      $('checkProgress').textContent = `${done} / ${items.length}`;
      const bar = $('checkProgressBar');
      if (bar) bar.style.width = `${items.length ? Math.round((done / items.length) * 100) : 0}%`;
    };
    for (const it of items) {
      const row = document.createElement('label');
      row.className = 'check-item' + (saved[it.id] ? ' checked' : '');
      const cb = document.createElement('input');
      cb.type = 'checkbox';
      cb.checked = Boolean(saved[it.id]);
      cb.onchange = () => {
        saved[it.id] = cb.checked;
        row.classList.toggle('checked', cb.checked);
        localStorage.setItem('ariadne_checklist', JSON.stringify(saved));
        updateProg();
      };
      const span = document.createElement('span');
      span.innerHTML = `<span class="badge ${it.category === 'Safety' ? 'warn' : 'info'}">${esc(it.id)}</span> ${esc(it.item)}`;
      row.appendChild(cb); row.appendChild(span);
      box.appendChild(row);
    }
    updateProg();
  }

  async function loadFeedback() {
    const r = await api('/api/eval/feedback');
    if (!r.ok) return;
    const s = r.data.summary;
    $('fbSummary').textContent = s && s.count
      ? `Trials: ${s.count} · Clarity: ${s.avg_clarity}/5 · Latency: ${s.avg_latency}/5 · Safety: ${s.avg_safety}/5 · False Alerts: ${s.total_false_alerts}`
      : 'No usability trial feedback recorded yet.';
  }
  $('fbSubmitBtn').onclick = async () => {
    const r = await post('/api/eval/feedback', {
      scenario: $('fbScenario').value.trim(),
      lighting: $('fbLighting').value,
      clarity_rating: Number($('fbClarity').value),
      latency_rating: Number($('fbLatency').value),
      safety_rating: Number($('fbSafety').value),
      false_alert_count: Number($('fbFalse').value),
      notes: $('fbNotes').value.trim(),
    });
    if (!r.ok) return alert(r.data.error || 'Could not save feedback');
    $('fbScenario').value = ''; $('fbNotes').value = '';
    loadFeedback();
  };

  // ---- settings ----
  $('setSpeed').oninput = () => { $('setSpeedVal').textContent = Number($('setSpeed').value).toFixed(2); };
  $('setVol').oninput = () => { $('setVolVal').textContent = Math.round(Number($('setVol').value) * 100); };
  $('setConf').oninput = () => { $('setConfVal').textContent = Number($('setConf').value).toFixed(2); };
  $('setHfov').oninput = () => { $('setHfovVal').textContent = Math.round(Number($('setHfov').value)); };

  $('saveSettingsBtn').onclick = async () => {
    const r = await put('/api/auth/settings', {
      preferred_name: $('setPreferredName').value.trim(),
      voice_speed: Number($('setSpeed').value),
      voice_volume: Number($('setVol').value),
      user_mode: $('setMode').value,
      conf_threshold: Number($('setConf').value),
      camera_hfov: Number($('setHfov').value),
      encouragement: $('setEnc').checked,
      audio_alerts: $('setAudioAlerts').checked,
      high_contrast: $('setContrast').checked,
    });
    if (!r.ok) { $('settingsMsg').textContent = r.data.error || 'Failed to save'; return; }
    applySettings(r.data.settings);
    $('settingsMsg').textContent = 'Settings saved.';
  };
  $('testVoiceBtn').onclick = () => {
    rate = Number($('setSpeed').value);
    volume = Number($('setVol').value);
    scheduler.enqueue({ text: 'ARIADNE voice check. Person detected ahead, about two meters.', priority: 4 });
  };
})();
