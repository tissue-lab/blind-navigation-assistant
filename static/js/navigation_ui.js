/* ARIADNE full web UI: Auth, Live Navigation + YOLO26 Overlay, Image/Video Analysis,
 * Multi-Agent Voice Assistant, Family Sharing, Evaluation & Safety Testing, and Settings. */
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

  // ---- state & speech ----
  let me = null;
  let rate = 1.0, volume = 1.0, audioAlerts = true;
  let lastSummary = '';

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
  };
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
    $('detectorBadge').textContent = `Detector: ${label}`;
    $('detectorBadge').className = 'badge ' + (d.has_yolo ? 'ok' : 'warn');
  }

  // ---- auth ----
  async function enterApp(userData) {
    me = userData;
    $('auth').hidden = true;
    $('workspace').hidden = false;
    $('headerActions').hidden = false;
    $('userBadge').textContent = `${me.username} (${me.role})`;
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

  // Auto-resume session if already logged in (avoids unnecessary 401 on fresh landing page)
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
    }, err => { $('routeInfo').textContent = 'Location error: ' + err.message; },
    { enableHighAccuracy: true, timeout: 15000 });
  }

  // ---- live camera: latest-frame processing, one request in flight ----
  let stream = null, seq = 0, camTimer = null, inFlight = false, delay = 350;

  async function startCamera() {
    if (stream) { stopCamera(); return; }
    stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: 'environment' } });
    const v = $('video');
    v.srcObject = stream;
    await v.play();
    $('cam').textContent = 'Disable camera';
    $('liveMetrics').textContent = 'Camera active';
    if (!pollTimer) pollTimer = setInterval(poll, 900);
    loop();
  }

  function stopCamera() {
    clearTimeout(camTimer); camTimer = null;
    if (stream) stream.getTracks().forEach(t => t.stop());
    stream = null;
    $('cam').textContent = 'Enable camera';
    $('liveMetrics').textContent = 'Camera off';
    $('liveOverlay').classList.add('hidden');
    $('video').classList.remove('hidden');
  }

  function loop() {
    camTimer = setTimeout(async () => {
      if (!stream) return;
      if (!inFlight) {
        inFlight = true;
        const v = $('video');
        if (v.videoWidth > 0 && v.videoHeight > 0) {
          const c = document.createElement('canvas');
          c.width = v.videoWidth; c.height = v.videoHeight;
          c.getContext('2d').drawImage(v, 0, 0);
          const captured = Date.now() / 1000;
          const blob = await new Promise(res => c.toBlob(res, 'image/jpeg', 0.72));
          const fd = new FormData();
          const wantObj = $('liveDetectToggle').checked;
          const wantAnn = wantObj && $('liveAnnotateToggle').checked;
          fd.append('frame', blob, 'f.jpg');
          fd.append('seq', ++seq);
          fd.append('width', c.width);
          fd.append('height', c.height);
          fd.append('captured_at', captured);
          fd.append('detect_objects', wantObj ? '1' : '0');
          fd.append('annotate', wantAnn ? '1' : '0');
          const t0 = performance.now();
          try {
            const resp = await fetch('/api/navigation/frame', { method: 'POST', body: fd, credentials: 'same-origin' });
            const j = await resp.json();
            const rtt = Math.round(performance.now() - t0);
            if (j.accepted) {
              const cnt = (j.detections || []).length;
              $('liveMetrics').textContent = `${j.detector || 'ok'} · ${j.latency_ms ?? rtt} ms · ${cnt} det`;
              if (j.quality) {
                $('liveQuality').textContent = j.quality.warning
                  ? `⚠ ${j.quality.warning}`
                  : `Quality: ${j.quality.status} (brightness ${j.quality.brightness}, sharpness ${j.quality.sharpness})`;
              }
              if (wantAnn && j.annotated_image) {
                $('liveOverlay').src = j.annotated_image;
                $('liveOverlay').classList.remove('hidden');
                $('video').classList.add('hidden');
              } else {
                $('liveOverlay').classList.add('hidden');
                $('video').classList.remove('hidden');
              }
            }
          } catch (e) {}
          delay = (performance.now() - t0) > 650 ? 650 : 350;
        }
        inFlight = false;
      }
      loop();
    }, delay);
  }

  $('find').onclick = findRoute;
  $('start').onclick = startNav;
  $('stop').onclick = () => stopNav(false);
  $('cam').onclick = () => startCamera().catch(e => alert('Camera: ' + e.message));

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
      tr.innerHTML = `<td>${esc(row.timestamp_s)}</td><td>${esc((row.top_objects || []).join(', ') || 'none')}</td><td>${esc(row.quality)}</td><td>${esc(row.paving_state)}</td>`;
      tb.appendChild(tr);
    }
  };

  // ---- speech recognition helper ----
  function listenOnce(onText) {
    const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SR) return alert('Speech recognition is not supported in this browser (try Chrome/Edge).');
    const rec = new SR();
    rec.lang = 'en-US';
    rec.interimResults = false;
    rec.maxAlternatives = 1;
    rec.onresult = e => {
      const transcript = e.results[0][0].transcript;
      onText(transcript);
    };
    rec.onerror = e => alert('Voice input error: ' + e.error);
    rec.start();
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
    if (r.data.data && r.data.data.action === 'stop_navigation') stopNav(false);
  }

  $('chatSendBtn').onclick = () => {
    const txt = $('chatInput').value;
    $('chatInput').value = '';
    sendAssistantMessage(txt, true);
  };
  $('chatInput').onkeydown = e => { if (e.key === 'Enter') $('chatSendBtn').click(); };
  $('chatMicBtn').onclick = () => listenOnce(t => { $('chatInput').value = t; sendAssistantMessage(t, true); });
  $('voiceCmdBtn').onclick = () => listenOnce(t => sendAssistantMessage(t, true));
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
        const opt = document.createElement('option');
        opt.value = l.peer_id;
        opt.textContent = `${l.peer_username} (${l.relation})`;
        sel.appendChild(opt);
        const loc = l.latest_location;
        const locHtml = loc
          ? `GPS: ${Number(loc.lat).toFixed(5)}, ${Number(loc.lng).toFixed(5)} ` +
            `<a class="badge info" target="_blank" rel="noopener" href="https://www.openstreetmap.org/?mlat=${loc.lat}&mlon=${loc.lng}#map=17/${loc.lat}/${loc.lng}">Map</a>`
          : 'No GPS shared yet';
        const div = document.createElement('div');
        div.className = 'kpi';
        div.style.marginBottom = '8px';
        div.innerHTML = `<strong>${esc(l.peer_username)}</strong> <span class="badge">${esc(l.relation)}</span> <span class="badge">${esc(l.peer_role)}</span>
          <div class="muted" style="margin-top:4px">${locHtml} · Nav: ${l.navigation_status.active ? 'active' : 'idle'}</div>`;
        const rm = document.createElement('button');
        rm.className = 'secondary small';
        rm.textContent = 'Unlink';
        rm.style.marginTop = '6px';
        rm.onclick = async () => { await del(`/api/family/link/${l.peer_id}`); loadFamily(); };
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

  $('saveSettingsBtn').onclick = async () => {
    const r = await put('/api/auth/settings', {
      preferred_name: $('setPreferredName').value.trim(),
      voice_speed: Number($('setSpeed').value),
      voice_volume: Number($('setVol').value),
      user_mode: $('setMode').value,
      conf_threshold: Number($('setConf').value),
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
