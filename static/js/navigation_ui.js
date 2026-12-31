/* ARIADNE full web UI: Auth, Live Navigation + YOLO26 Overlay, Image/Video Analysis,
 * Multi-Agent Voice Assistant, Family Sharing, Evaluation & Safety Testing, and Settings. */
(function () {
  'use strict';
  const $ = id => document.getElementById(id);
  const esc = v => String(v ?? '').replace(/[&<>"']/g, ch => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]));
  const api = (url, opt = {}) =>
    fetch(url, Object.assign({ credentials: 'same-origin' }, opt))
      .then(async r => ({ ok: r.ok, status: r.status, data: await r.json().catch(() => ({})) }))
      .catch(() => ({ ok: false, status: 0, data: { error: 'Server unreachable. Please try again.' } }));
  const post = (url, body) =>
    api(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  const put = (url, body) =>
    api(url, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  const del = url => api(url, { method: 'DELETE' });

  // ---- state & speech ----
  let me = null;
  let rate = 1.0, volume = 1.0, audioAlerts = true;
  let lastSummary = '';

  const scheduler = new GuidanceScheduler({
    speak(text, ev, done) {
      if (!('speechSynthesis' in window)) { done(); return; }
      const u = new SpeechSynthesisUtterance(text);
      u.rate = ev.rate ?? rate;
      u.volume = ev.volume ?? volume;
      u.onend = () => {
        done();
        if (ev.id) post('/api/navigation/receipt', { event_id: ev.id, status: 'played' });
      };
      u.onerror = done;
      speechSynthesis.speak(u);
    },
    cancel() { if ('speechSynthesis' in window) speechSynthesis.cancel(); },
  });

  function showLog(ev) {
    const li = document.createElement('li');
    li.className = `p${ev.priority ?? 5}`;
    li.textContent = `[P${ev.priority ?? 5}] ${ev.text}`;
    $('log').prepend(li);
    while ($('log').children.length > 80) $('log').lastChild.remove();
  }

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
  const tabs = Array.from(document.querySelectorAll('.tab-btn'));
  function switchTab(name) {
    tabs.forEach(btn => {
      const active = btn.dataset.tab === name;
      btn.classList.toggle('active', active);
      btn.setAttribute('aria-selected', String(active));
      btn.tabIndex = active ? 0 : -1;
    });
    document.querySelectorAll('.tabpanel').forEach(panel => {
      panel.hidden = panel.id !== `tab-${name}`;
    });
    if (name === 'family') loadFamily();
    if (name === 'assistant') loadChatHistory();
    if (name === 'eval') { loadChecklist(); loadEvalHistory(); loadFeedback(); }
  }
  tabs.forEach((b, index) => {
    b.id = `button-${b.dataset.tab}`;
    b.setAttribute('aria-controls', `tab-${b.dataset.tab}`);
    $(`tab-${b.dataset.tab}`).setAttribute('aria-labelledby', b.id);
    b.tabIndex = index === 0 ? 0 : -1;
    b.onclick = () => switchTab(b.dataset.tab);
    b.onkeydown = e => {
      const target = {
        ArrowLeft: (index + tabs.length - 1) % tabs.length,
        ArrowRight: (index + 1) % tabs.length,
        Home: 0,
        End: tabs.length - 1,
      }[e.key];
      if (target === undefined) return;
      e.preventDefault();
      tabs[target].focus();
      switchTab(tabs[target].dataset.tab);
    };
  });

  // ---- header controls ----
  $('muteBtn').onclick = () => {
    const next = !scheduler.muted;
    scheduler.setMuted(next);
    $('muteBtn').textContent = next ? 'Audio: Muted' : 'Audio: On';
    $('muteBtn').setAttribute('aria-pressed', String(next));
  };
  $('contrastBtn').onclick = async () => {
    const next = !document.body.classList.contains('high-contrast');
    const owner = me;
    $('contrastBtn').disabled = true;
    const r = await put('/api/auth/settings', { high_contrast: next });
    $('contrastBtn').disabled = false;
    if (me !== owner) return;
    if (!r.ok) return alert(r.data.error || 'Could not change contrast');
    document.body.classList.toggle('high-contrast', next);
    $('contrastBtn').setAttribute('aria-pressed', String(next));
    $('setContrast').checked = next;
  };
  $('repeatBtn').onclick = () => {
    if (!scheduler.repeatLast()) alert(scheduler.muted ? 'Audio is muted.' : 'Nothing spoken yet.');
  };
  $('logoutBtn').onclick = async () => {
    await stopInputs();
    cancelListening();
    const r = await post('/api/auth/logout', {});
    if (!r.ok) return alert(r.data.error || 'Sign out failed');
    me = null;
    clearInterval(pollTimer);
    pollTimer = null;
    scheduler.reset();
    $('muteBtn').textContent = 'Audio: On';
    $('muteBtn').setAttribute('aria-pressed', 'false');
    lastSummary = '';
    $('imgPreview').removeAttribute('src');
    $('imgPreview').classList.add('hidden');
    $('imgEmpty').classList.remove('hidden');
    $('imgSummaryBox').classList.add('hidden');
    $('imgSummaryText').textContent = '';
    $('imgKpis').hidden = $('detTable').hidden = $('vidResult').hidden = true;
    $('detTableBody').replaceChildren();
    $('vidTimelineBody').replaceChildren();
    $('vidDownload').removeAttribute('href');
    for (const id of ['chatLog', 'familyLinks', 'familyMessages', 'msgRecipient', 'log']) $(id).replaceChildren();
    for (const id of ['dest', 'password', 'resetToken', 'resetNewPassword', 'chatInput', 'msgText', 'imgFile', 'vidFile']) $(id).value = '';
    $('route').value = defaultRoute;
    for (const id of ['resetMsg', 'routeInfo', 'vidStatus', 'status', 'settingsMsg', 'navMicStatus', 'chatMicStatus']) $(id).textContent = '';
    $('forgotBox').hidden = true;
    switchTab('nav');
    $('workspace').hidden = true;
    $('headerActions').hidden = true;
    $('auth').hidden = false;
    $('username').focus();
  };

  // ---- detector status ----
  async function refreshDetectorStatus() {
    const r = await api('/api/vision/status');
    if (!r.ok) return;
    const d = r.data;
    const label = d.has_yolo ? `${d.object_detector} + ${d.hazard_detector}` : `fallback (${d.hazard_detector})`;
    $('detectorBadge').textContent = `Detector: ${label}`;
    $('detectorBadge').className = 'badge ' + (d.has_yolo ? 'ok' : 'warn');
  }

  // ---- auth ----
  async function enterApp(userData) {
    me = userData;
    since = 0;
    immediateIds.clear();
    $('auth').hidden = true;
    $('workspace').hidden = false;
    $('headerActions').hidden = false;
    $('userBadge').textContent = `${me.username} (${me.role})`;
    applySettings(me.settings);
    refreshDetectorStatus();
    clearInterval(pollTimer);
    pollTimer = setInterval(poll, 800);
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

  $('forgotToggle').onclick = () => { $('forgotBox').hidden = !$('forgotBox').hidden; };
  $('requestResetBtn').onclick = async () => {
    $('resetToken').value = '';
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
    if (r.ok) $('resetToken').value = $('resetNewPassword').value = '';
  };

  // Auto-resume session if already logged in (avoids unnecessary 401 on fresh landing page)
  if (document.body.dataset.authenticated === '1') {
    api('/api/auth/me').then(r => { if (r.ok && r.data.id) enterApp(r.data); });
  }

  // ---- navigation session ----
  const defaultRoute = $('route').value;
  let since = 0, pollTimer = null, watchId = null, polling = false, routeRevision = 0;
  let pendingStart = null;
  const immediateIds = new Set();
  const gpsOptions = { enableHighAccuracy: true, maximumAge: 1000, timeout: 15000 };
  const maxGpsAccuracy = Number(document.body.dataset.maxGpsAccuracy);

  function gpsError(error) {
    if (error.code === 1) return 'Location access is blocked. Allow location for this site and check Windows or phone location settings.';
    if (error.code === 2) return 'This device could not determine its location. Check that location services are on, then try again.';
    if (error.code === 3) return 'No location fix arrived in time. Try again where the device can get a better signal.';
    return error.message || 'This browser cannot access location.';
  }

  function reportPosition(position) {
    const { latitude: lat, longitude: lng, accuracy } = position.coords;
    $('gpsStatus').textContent = accuracy > maxGpsAccuracy
      ? `Location is too imprecise for guidance (${Math.round(accuracy)} m reported).`
      : `Location available (reported accuracy ${Math.round(accuracy)} m).`;
    return post('/api/navigation/position', { lat, lng, accuracy });
  }

  function startNav() {
    let steps;
    try { steps = JSON.parse($('route').value); } catch (e) { return alert('Route JSON is invalid'); }
    if (!Array.isArray(steps) || !steps.length) return alert('Find a walking route or enter route steps first.');
    if (!navigator.geolocation) {
      $('gpsStatus').textContent = 'This browser cannot access location.';
      return;
    }
    const attempt = {};
    pendingStart = attempt;
    $('start').disabled = true;
    $('gpsStatus').textContent = 'Getting a location fix before starting navigation…';
    navigator.geolocation.getCurrentPosition(async position => {
      if (pendingStart !== attempt) return;
      const accuracy = position.coords.accuracy;
      if (!Number.isFinite(accuracy) || accuracy > maxGpsAccuracy) {
        pendingStart = null;
        $('start').disabled = false;
        $('gpsStatus').textContent = Number.isFinite(accuracy)
          ? `Location is too imprecise to start navigation (${Math.round(accuracy)} m reported, ${maxGpsAccuracy} m required). Try again with a better signal.`
          : 'The device did not report location accuracy. Try again with a better signal.';
        return;
      }
      attempt.request = post('/api/navigation/start', { steps });
      const r = await attempt.request;
      if (pendingStart !== attempt) return;
      pendingStart = null;
      $('start').disabled = false;
      if (!r.ok) {
        $('gpsStatus').textContent = r.data.error || 'Could not start navigation.';
        return;
      }
      routeRevision++;
      scheduler.resetRoute();
      if (watchId !== null) navigator.geolocation.clearWatch(watchId);
      let lastFix = position.timestamp;
      reportPosition(position);
      watchId = navigator.geolocation.watchPosition(fix => {
        if (fix.timestamp <= lastFix) return;
        lastFix = fix.timestamp;
        reportPosition(fix);
      }, error => {
        const message = gpsError(error);
        if ($('gpsStatus').textContent !== message) showLog({ priority: 0, text: message });
        $('gpsStatus').textContent = message;
      }, gpsOptions);
    }, error => {
      if (pendingStart !== attempt) return;
      pendingStart = null;
      $('start').disabled = false;
      $('gpsStatus').textContent = gpsError(error);
    }, gpsOptions);
  }

  async function stopInputs() {
    const starting = pendingStart;
    pendingStart = null;
    $('start').disabled = false;
    $('gpsStatus').textContent = '';
    stopCamera();
    if (watchId !== null && 'geolocation' in navigator) {
      navigator.geolocation.clearWatch(watchId);
      watchId = null;
    }
    if (starting?.request) await starting.request;
  }

  async function stopNav() {
    await stopInputs();
    const r = await post('/api/navigation/stop', {});
    if (!r.ok) return alert(r.data.error || 'Could not stop navigation');
    routeRevision++;
    scheduler.resetRoute();
    $('status').textContent = 'Idle';
  }

  async function poll() {
    if (polling || !me) return;
    const owner = me, revision = routeRevision;
    polling = true;
    const r = await api('/api/navigation/events?since=' + since);
    polling = false;
    if (!r.ok || me !== owner || revision !== routeRevision) return;
    for (const ev of r.data.events || []) {
      since = Math.max(since, ev.id);
      if (immediateIds.delete(ev.id)) continue;
      showLog(ev);
      if (audioAlerts || ev.priority === 0 || ev.priority === 3) {
        ev.age_ms = (r.data.server_time - ev.created_at) * 1000;
        scheduler.enqueue(ev);
      }
    }
    const s = r.data.status || {};
    $('status').textContent = s.active
      ? `Step ${s.step_index + 1}/${s.steps} · ${Math.round(s.distance_to_maneuver || 0)} m`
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
      $('routeInfo').textContent = `${r.data.destination.label} — ${km} km, about ${min} min, ${r.data.steps.length} steps. Press Start navigation.`;
    }, error => { $('routeInfo').textContent = gpsError(error); }, gpsOptions);
  }

  // ---- live camera: native 30-60 FPS <video> + transparent <canvas> overlay + low-latency JSON detection ----
  let stream = null, seq = 0, camTimer = null, inFlight = false, activeAbort = null;
  let cameraRequest = null;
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
    const ctx = cv.getContext('2d');
    ctx.clearRect(0, 0, cv.width, cv.height);
  }

  function drawOverlay() {
    overlayRaf = null;
    if (!stream) return;
    const v = $('video');
    const cv = $('liveCanvas');
    const stage = cv.parentElement;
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

    // Match <video> object-fit: contain box inside the stage
    const vw = v.videoWidth, vh = v.videoHeight;
    const scale = Math.min(sw / vw, sh / vh);
    const drawW = vw * scale, drawH = vh * scale;
    const ox = (sw - drawW) / 2, oy = (sh - drawH) / 2;

    // Yellow Left | Centre | Right guide lines
    const xl = ox + drawW / 3, xr = ox + (2 * drawW) / 3;
    ctx.strokeStyle = 'rgba(250, 204, 21, 0.78)';
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(xl, oy); ctx.lineTo(xl, oy + drawH);
    ctx.moveTo(xr, oy); ctx.lineTo(xr, oy + drawH);
    ctx.stroke();

    ctx.font = '600 11px system-ui, sans-serif';
    for (const [label, zx] of [['LEFT', ox + drawW / 6], ['CENTRE', ox + drawW / 2], ['RIGHT', ox + (5 * drawW) / 6]]) {
      const tw = ctx.measureText(label).width;
      ctx.fillStyle = 'rgba(15, 17, 21, 0.65)';
      ctx.fillRect(zx - tw / 2 - 5, oy + 6, tw + 10, 18);
      ctx.fillStyle = '#facc15';
      ctx.fillText(label, zx - tw / 2, oy + 19);
    }

    // Bounding boxes mapped from capture coordinates to rendered video rect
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
      const py = Math.max(oy, y1 - 20);
      ctx.fillStyle = color;
      ctx.fillRect(x1, py, Math.min(ox + drawW - x1, tw + 10), 20);
      ctx.fillStyle = isPaving ? '#0f1115' : '#ffffff';
      ctx.fillText(text, x1 + 5, py + 14);
    }

    if (lastQuality && lastQuality.warning) {
      ctx.fillStyle = 'rgba(15, 17, 21, 0.80)';
      ctx.fillRect(ox, oy + drawH - 24, drawW, 24);
      ctx.fillStyle = '#facc15';
      ctx.font = '600 12px system-ui, sans-serif';
      ctx.fillText(lastQuality.warning.slice(0, 72), ox + 8, oy + drawH - 8);
    }
  }

  function scheduleOverlay() {
    if (!overlayRaf) overlayRaf = requestAnimationFrame(drawOverlay);
  }

  async function startCamera() {
    if (stream || cameraRequest) { stopCamera(); return; }
    if (!navigator.mediaDevices?.getUserMedia) throw new Error('Camera access requires a supported browser and HTTPS or localhost.');
    const request = navigator.mediaDevices.getUserMedia({
      video: {
        facingMode: 'environment',
        width: { ideal: 640 },
        height: { ideal: 480 },
        frameRate: { ideal: 30 },
      },
      audio: false,
    });
    cameraRequest = request;
    $('cam').textContent = 'Cancel camera';
    $('cameraStatus').textContent = 'Waiting for camera. Allow access in the browser if prompted.';
    try {
      const acquired = await request;
      if (cameraRequest !== request) {
        acquired.getTracks().forEach(track => track.stop());
        return;
      }
      stream = acquired;
      const v = $('video');
      v.srcObject = stream;
      await v.play();
    } catch (error) {
      if (cameraRequest !== request) return;
      stopCamera();
      throw error;
    }
    if (cameraRequest !== request) return;
    cameraRequest = null;
    $('cam').textContent = 'Disable camera';
    $('liveMetrics').textContent = 'Camera active';
    $('cameraStatus').textContent = 'Camera active.';
    lastDetections = []; lastQuality = null; smoothedFps = 0; lastFrameDoneAt = 0;
    scheduleOverlay();
    window.addEventListener('resize', scheduleOverlay);
    loop();
  }

  function stopCamera() {
    cameraRequest = null;
    clearTimeout(camTimer); camTimer = null;
    if (activeAbort) { activeAbort.abort(); activeAbort = null; }
    if (overlayRaf) { cancelAnimationFrame(overlayRaf); overlayRaf = null; }
    window.removeEventListener('resize', scheduleOverlay);
    if (stream) stream.getTracks().forEach(t => t.stop());
    stream = null;
    $('video').srcObject = null;
    inFlight = false;
    lastDetections = []; lastQuality = null;
    clearOverlay();
    $('cam').textContent = 'Enable camera';
    $('liveMetrics').textContent = 'Camera off';
    $('cameraStatus').textContent = '';
    $('liveQuality').textContent = '';
  }

  function loop() {
    // Minimal yield between frames so UI stays responsive while keeping latency minimal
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
            captureCanvas.width = cw;
            captureCanvas.height = ch;
          }
          captureCtx.drawImage(v, 0, 0, cw, ch);
          const captured = Date.now() / 1000;
          const blob = await new Promise(res => captureCanvas.toBlob(res, 'image/jpeg', 0.62));
          if (blob && stream === myStream) {
            const fd = new FormData();
            const wantObj = $('liveDetectToggle').checked;
            fd.append('frame', blob, 'f.jpg');
            seq = Math.max(seq + 1, Date.now());
            fd.append('seq', seq);
            fd.append('width', cw);
            fd.append('height', ch);
            fd.append('captured_at', captured);
            fd.append('detect_objects', wantObj ? '1' : '0');
            fd.append('annotate', '0'); // overlay drawn locally at 60 FPS on <canvas>
            fd.append('imgsz', String(imgsz));

            const t0 = performance.now();
            const controller = new AbortController();
            activeAbort = controller;
            const killer = setTimeout(() => controller.abort(), 2500);
            try {
              const resp = await fetch('/api/navigation/frame', {
                method: 'POST',
                body: fd,
                credentials: 'same-origin',
                signal: controller.signal,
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
                const fpsTxt = smoothedFps ? ` · ${smoothedFps.toFixed(1)} FPS` : '';
                $('liveMetrics').textContent = `${j.detector || 'ok'} · ${j.latency_ms ?? rtt} ms (RTT ${rtt})${fpsTxt} · ${lastDetections.length} det`;
                if (j.quality) {
                  $('liveQuality').textContent = j.quality.warning
                    ? `⚠ ${j.quality.warning}`
                    : `Quality: ${j.quality.status} (brightness ${j.quality.brightness}, sharpness ${j.quality.sharpness})`;
                }
                // Play ID-stamped alerts immediately instead of waiting for /events poll
                if (j.alerts && j.alerts.length) {
                  for (const ev of j.alerts) {
                    if (ev.id <= since || immediateIds.has(ev.id)) continue;
                    immediateIds.add(ev.id);
                    showLog(ev);
                    if (audioAlerts || ev.priority === 0 || ev.priority === 3) {
                      scheduler.enqueue(ev);
                    }
                  }
                }
              }
            } catch (e) {
              nextDelay = 150; // brief backoff on aborted/failed request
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
  $('stop').onclick = stopNav;
  $('cam').onclick = () => startCamera().catch(error => {
    $('cameraStatus').textContent = error.name === 'NotAllowedError'
      ? 'Camera access is blocked. Allow camera access for this site and check device privacy settings.'
      : error.name === 'NotReadableError'
        ? 'The camera could not start. Close other apps using it, then try again.'
        : `Camera: ${error.message}`;
  });

  // ---- image upload & snapshot analysis ----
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
    $('kpiQuality').textContent = d.quality ? d.quality.status : '-';
    $('kpiPaving').textContent = d.paving_observation && d.paving_observation.valid
      ? `${d.paving_observation.state} (${d.paving_observation.offset.toFixed(2)})` : 'none';
    const tbody = $('detTableBody');
    tbody.innerHTML = '';
    if (d.detections && d.detections.length) {
      $('detTable').hidden = false;
      for (const det of d.detections) {
        const tr = document.createElement('tr');
        tr.innerHTML = `
          <td><strong>${esc(det.label.replace(/_/g, ' '))}</strong></td>
          <td>${esc(det.zone)}</td>
          <td>~${Number(det.distance_m).toFixed(1)} m</td>
          <td><span class="badge ${det.proximity === 'very_close' ? 'danger' : det.proximity === 'near' ? 'warn' : 'info'}">${esc(det.proximity)}</span></td>
          <td>${Math.round(det.conf * 100)}%</td>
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
  $('captureSnapBtn').onclick = async () => {
    const v = $('video');
    if (!stream || !v.videoWidth) return alert('Enable the camera in Live Navigation first.');
    const c = document.createElement('canvas');
    c.width = v.videoWidth; c.height = v.videoHeight;
    c.getContext('2d').drawImage(v, 0, 0);
    const blob = await new Promise(res => c.toBlob(res, 'image/jpeg', 0.9));
    if (!blob) return alert('Could not capture a camera frame.');
    await analyzeBlob(blob, 'snapshot.jpg');
  };
  $('speakSummaryBtn').onclick = () => {
    if (!lastSummary) return alert('Analyze an image first.');
    if (!scheduler.enqueue({ text: lastSummary, priority: 4 })) alert('Audio is muted.');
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
      tr.innerHTML = `<td>${esc(row.timestamp_s)}</td><td>${esc((row.top_objects || []).join(', ') || 'none')}</td><td>${esc(row.quality)}</td><td>${esc(row.paving_state)}</td>`;
      tb.appendChild(tr);
    }
  };

  // ---- speech recognition helper ----
  let activeRecognition = null;
  const localSpeechAvailable = document.body.dataset.localSpeech === '1';
  let preferLocalSpeech = false;

  function wavClip(samples, length) {
    const data = new DataView(new ArrayBuffer(44 + length * 2));
    for (const [offset, label] of [[0, 'RIFF'], [8, 'WAVEfmt '], [36, 'data']]) {
      for (let i = 0; i < label.length; i++) data.setUint8(offset + i, label.charCodeAt(i));
    }
    data.setUint32(4, 36 + length * 2, true);
    data.setUint32(16, 16, true);
    data.setUint16(20, 1, true);
    data.setUint16(22, 1, true);
    data.setUint32(24, 16000, true);
    data.setUint32(28, 32000, true);
    data.setUint16(32, 2, true);
    data.setUint16(34, 16, true);
    data.setUint32(40, length * 2, true);
    for (let i = 0; i < length; i++) {
      const sample = Math.max(-1, Math.min(1, samples[i]));
      data.setInt16(44 + i * 2, sample * (sample < 0 ? 32768 : 32767), true);
    }
    return new Blob([data], { type: 'audio/wav' });
  }

  async function listenLocally(status, onText) {
    let context, stream, worklet, timer;
    const controller = new AbortController();
    function release() {
      clearTimeout(timer);
      if (worklet) worklet.port.onmessage = null;
      if (stream) stream.getTracks().forEach(track => track.stop());
      if (context && context.state !== 'closed') context.close().catch(() => {});
    }
    const session = { status, recognizer: { abort() { controller.abort(); release(); } } };
    activeRecognition = session;
    status.textContent = 'Starting microphone. Allow access if prompted.';
    try {
      context = new AudioContext({ sampleRate: 16000 });
      await context.resume();
      const acquired = await navigator.mediaDevices.getUserMedia({ audio: true });
      stream = acquired;
      if (activeRecognition !== session) { release(); return; }
      await context.audioWorklet.addModule('/static/js/microphone_worklet.js');
      if (activeRecognition !== session) return;
      worklet = new AudioWorkletNode(context, 'microphone-capture');
      const silentOutput = context.createGain();
      silentOutput.gain.value = 0;
      context.createMediaStreamSource(stream).connect(worklet).connect(silentOutput).connect(context.destination);
      const samples = new Float32Array(64000);
      let length = 0;
      worklet.port.onmessage = ({ data }) => {
        const chunk = data.subarray(0, samples.length - length);
        samples.set(chunk, length);
        length += chunk.length;
      };
      status.textContent = 'Listening locally…';
      timer = setTimeout(async () => {
        release();
        status.textContent = 'Recognizing speech on this computer…';
        const r = await api('/api/assistant/transcribe-local', {
          method: 'POST', body: wavClip(samples, length), signal: controller.signal,
        });
        if (activeRecognition !== session) return;
        activeRecognition = null;
        status.textContent = r.ok ? 'Voice input received.' : r.data.error || 'Could not recognize speech.';
        if (r.ok) onText(r.data.text);
      }, 4000);
    } catch (error) {
      release();
      if (activeRecognition !== session) return;
      activeRecognition = null;
      status.textContent = error.name === 'NotAllowedError'
        ? 'Microphone access is blocked. Allow it for this site and try again.'
        : 'Local microphone capture failed. You can type a command instead.';
    }
  }

  function cancelListening() {
    if (!activeRecognition) return;
    const { recognizer, status } = activeRecognition;
    activeRecognition = null;
    status.textContent = 'Voice input cancelled.';
    recognizer.abort?.();
  }

  function listenOnce(status, onText) {
    if (activeRecognition) {
      cancelListening();
      return;
    }
    const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (localSpeechAvailable && (preferLocalSpeech || !SR)) {
      listenLocally(status, onText);
      return;
    }
    if (!SR) {
      status.textContent = 'Speech recognition is unavailable in this browser. Try Chrome or Edge, or type in Voice Assistant.';
      return;
    }
    const rec = new SR();
    activeRecognition = { recognizer: rec, status };
    status.textContent = 'Starting microphone. Allow access if prompted.';
    rec.lang = 'en-US';
    rec.interimResults = false;
    rec.maxAlternatives = 1;
    rec.onaudiostart = () => {
      if (activeRecognition?.recognizer === rec) status.textContent = 'Listening…';
    };
    rec.onresult = e => {
      if (activeRecognition?.recognizer !== rec) return;
      activeRecognition = null;
      const transcript = e.results[0][0].transcript;
      status.textContent = 'Voice input received.';
      onText(transcript);
    };
    rec.onerror = e => {
      if (activeRecognition?.recognizer !== rec) return;
      activeRecognition = null;
      if (localSpeechAvailable && (e.error === 'network' || e.error === 'service-not-allowed')) {
        preferLocalSpeech = true;
        status.textContent = 'Browser speech service unavailable. Press the microphone again to use local Windows recognition.';
        return;
      }
      const messages = {
        'not-allowed': 'Microphone access is blocked. Allow it for this site and try again.',
        'service-not-allowed': 'This browser is blocking its speech recognition service. You can type a command instead.',
        'audio-capture': 'The browser could not open the microphone. Check that it is connected and available.',
        'no-speech': 'No speech detected. Try again and speak after Listening appears.',
        network: 'The browser speech service could not connect. Try again or type a command.',
      };
      status.textContent = messages[e.error] || `Voice input error: ${e.error}`;
    };
    rec.onend = () => {
      if (activeRecognition?.recognizer !== rec) return;
      activeRecognition = null;
      status.textContent = 'No speech was recognized. Try again or type a command.';
    };
    try {
      rec.start();
    } catch (error) {
      activeRecognition = null;
      status.textContent = `Could not start voice input: ${error.message}`;
    }
  }

  // ---- multi-agent assistant ----
  function appendChat(role, content, agent) {
    const div = document.createElement('div');
    div.className = `chat-msg ${role}`;
    div.textContent = role === 'assistant' && agent ? `[${agent}] ${content}` : content;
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
    if (!r.ok) return appendChat('assistant', r.data.error || 'Error', 'router');
    appendChat('assistant', r.data.reply, r.data.agent);
    if (speakOut) scheduler.enqueue({ text: r.data.reply, priority: 4 });
    if (r.data.data && r.data.data.settings) applySettings(r.data.data.settings);
    if (r.data.data && r.data.data.action === 'load_route' && r.data.data.route) {
      $('route').value = JSON.stringify(r.data.data.route.steps, null, 2);
      $('routeInfo').textContent = `Loaded route to ${r.data.data.route.destination.label}`;
    }
    if (r.data.data && r.data.data.action === 'stop_navigation') {
      await stopInputs();
      routeRevision++;
      scheduler.resetRoute();
      $('status').textContent = 'Idle';
    }
  }

  $('chatSendBtn').onclick = () => {
    const txt = $('chatInput').value;
    $('chatInput').value = '';
    sendAssistantMessage(txt, true);
  };
  $('chatInput').onkeydown = e => { if (e.key === 'Enter') $('chatSendBtn').click(); };
  $('chatMicBtn').onclick = () => listenOnce($('chatMicStatus'), t => { $('chatInput').value = ''; sendAssistantMessage(t, true); });
  $('voiceCmdBtn').onclick = () => listenOnce($('navMicStatus'), t => sendAssistantMessage(t, true));
  document.querySelectorAll('.chip[data-prompt]').forEach(ch => {
    ch.onclick = () => sendAssistantMessage(ch.dataset.prompt, true);
  });

  // ---- family ----
  async function loadFamily() {
    const [linksRes, msgsRes] = await Promise.all([api('/api/family/links'), api('/api/family/messages')]);
    const box = $('familyLinks');
    const sel = $('msgRecipient');
    box.innerHTML = ''; sel.innerHTML = '';
    if (linksRes.ok) {
      if (!linksRes.data.links.length) {
        box.innerHTML = '<p class="muted">No linked accounts yet.</p>';
      }
      for (const l of linksRes.data.links) {
        const accepted = l.status === 'accepted';
        if (accepted) {
          const opt = document.createElement('option');
          opt.value = l.peer_id;
          opt.textContent = `${l.peer_username} (${l.relation})`;
          sel.appendChild(opt);
        }
        const loc = l.latest_location;
        const locHtml = loc
          ? `GPS: ${Number(loc.lat).toFixed(5)}, ${Number(loc.lng).toFixed(5)} ` +
            `<a class="badge info" target="_blank" rel="noopener" href="https://www.openstreetmap.org/?mlat=${loc.lat}&mlon=${loc.lng}#map=17/${loc.lat}/${loc.lng}">Map</a>`
          : 'No GPS shared yet';
        const div = document.createElement('div');
        div.className = 'kpi';
        div.style.marginBottom = '8px';
        const details = accepted ? `${locHtml} · Nav: ${l.navigation_status.active ? 'active' : 'idle'}`
          : l.incoming ? 'Incoming link request. Accept to share location and messages.' : 'Waiting for approval';
        div.innerHTML = `<strong>${esc(l.peer_username)}</strong> <span class="badge">${esc(l.relation)}</span> <span class="badge">${esc(l.peer_role)}</span>
          <div class="muted" style="margin-top:4px">${details}</div>`;
        if (l.incoming) {
          const accept = document.createElement('button');
          accept.type = 'button';
          accept.className = 'small';
          accept.textContent = 'Accept';
          accept.onclick = async () => {
            const r = await post(`/api/family/link/${l.peer_id}/accept`, {});
            if (!r.ok) return alert(r.data.error || 'Could not accept link request');
            loadFamily();
          };
          div.appendChild(accept);
        }
        const rm = document.createElement('button');
        rm.type = 'button';
        rm.className = 'secondary small';
        rm.textContent = accepted ? 'Unlink' : l.incoming ? 'Decline' : 'Cancel request';
        rm.style.marginTop = '6px';
        rm.onclick = async () => {
          const r = await del(`/api/family/link/${l.peer_id}`);
          if (!r.ok) return alert(r.data.error || 'Could not remove link');
          loadFamily();
        };
        div.appendChild(rm);
        box.appendChild(div);
      }
    }
    const ul = $('familyMessages');
    ul.innerHTML = '';
    if (msgsRes.ok) {
      for (const m of msgsRes.data.messages || []) {
        const li = document.createElement('li');
        li.className = 'p3';
        li.textContent = `${m.sender_username} → ${m.recipient_username}: ${m.text}`;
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
    const rec = $('msgRecipient').value;
    const txt = $('msgText').value.trim();
    if (!rec || !txt) return alert('Select a linked recipient and enter a message.');
    const r = await post('/api/family/message', { recipient_id: Number(rec), text: txt });
    if (!r.ok) return alert(r.data.error || 'Could not send message');
    $('msgText').value = '';
    loadFamily();
  };

  // ---- evaluation & safety testing ----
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
      const ret = stats.retention_vs_normal == null ? '-' : `${Math.round(stats.retention_vs_normal * 100)}%`;
      const retW = stats.retention_vs_normal == null ? 0 : Math.round(stats.retention_vs_normal * 100);
      const tr = document.createElement('tr');
      tr.innerHTML = `
        <td><strong>${esc(cond)}</strong></td>
        <td>${esc(stats.avg_detections)}</td>
        <td>${esc(stats.avg_confidence)}</td>
        <td>${esc(stats.avg_latency_ms)}</td>
        <td>${esc((stats.quality_statuses || []).join(', '))}</td>
        <td>${esc(ret)}<div class="bar"><span style="width:${retW}%"></span></div></td>`;
      tb.appendChild(tr);
    }
  }

  $('runEvalBtn').onclick = async () => {
    $('evalStatus').textContent = 'Running lighting-condition robustness benchmark…';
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
      `<div style="padding:6px 0;border-bottom:1px solid var(--line)">
        <strong>${esc(run.name)}</strong> · <span class="badge">${esc(run.detector)}</span> ·
        ${esc(run.metrics.overall.mean_latency_ms)} ms (${esc(run.metrics.overall.estimated_fps)} FPS) ·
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
    };
    for (const it of items) {
      const row = document.createElement('label');
      row.className = 'check-item';
      const cb = document.createElement('input');
      cb.type = 'checkbox';
      cb.checked = Boolean(saved[it.id]);
      cb.onchange = () => {
        saved[it.id] = cb.checked;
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
      ? `Trials: ${s.count} · Avg Clarity: ${s.avg_clarity}/5 · Avg Latency: ${s.avg_latency}/5 · Avg Safety: ${s.avg_safety}/5 · Total False Alerts: ${s.total_false_alerts}`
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
    if (!('speechSynthesis' in window)) return alert('Speech output is unavailable in this browser.');
    const queued = scheduler.enqueue({
      text: 'ARIADNE voice check. Person detected ahead, about two meters.',
      priority: 4,
      rate: Number($('setSpeed').value),
      volume: Number($('setVol').value),
    });
    if (!queued) alert('Audio is muted.');
  };
})();
