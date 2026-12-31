// Run against a disposable Flask instance with a route fixture and development reset enabled.
// Set ARIADNE_TEST_DIR to a directory with scene.png and scene.mp4 fixtures.
const assert = require('node:assert/strict');
const path = require('node:path');
const { chromium } = require('playwright-core');

async function run() {
  const browser = await chromium.launch({
    executablePath: process.env.CHROME_PATH,
    args: ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream'],
  });
  try {
    const context = await browser.newContext({
      permissions: ['geolocation', 'camera'],
      geolocation: { latitude: 12.97, longitude: 77.59, accuracy: 5 },
    });
    const page = await context.newPage();
    page.setDefaultTimeout(12000);
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    page.on('dialog', dialog => dialog.accept());
    await page.addInitScript(() => {
      window.spoken = [];
      window.clickedButtons = new Set();
      document.addEventListener('click', event => {
        const button = event.target.closest('button');
        if (button) window.clickedButtons.add(button.id || button.dataset.prompt);
      });
      window.transcript = 'Where am I?';
      window.SpeechRecognition = class {
        start() {
          if (window.voiceError) this.onerror({ error: window.voiceError });
          else this.onresult({ results: [[{ transcript: window.transcript }]] });
        }
      };
      const locate = navigator.geolocation.getCurrentPosition.bind(navigator.geolocation);
      navigator.geolocation.getCurrentPosition = (success, failure, options) => {
        if (window.gpsError) failure({ code: window.gpsError });
        else locate(position => {
          if (window.gpsAccuracy) success({ coords: { accuracy: window.gpsAccuracy } });
          else success(position);
        }, failure, options);
      };
      const openMedia = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
      navigator.mediaDevices.getUserMedia = constraints => window.cameraError
        ? Promise.reject(new DOMException('Device test failure', window.cameraError)) : openMedia(constraints);
      speechSynthesis.speak = utterance => {
        window.spoken.push(utterance.text);
        setTimeout(() => utterance.onend?.(), 10);
      };
      speechSynthesis.cancel = () => {};
    });

    const base = process.env.ARIADNE_TEST_URL || 'http://127.0.0.1:18123';
    const api = context.request;
    const username = `walker_${Date.now()}`, peer = `family_${Date.now()}`;
    const password = 'browser-password';
    await api.post(`${base}/api/auth/register`, { data: { username: peer, password, role: 'family' } });
    const at = id => page.locator(`#${id}`);
    const click = id => at(id).click();
    const fill = (id, value) => at(id).fill(value);
    const tab = name => page.locator(`[data-tab=${name}]`).click();
    const waitText = (id, snippet) => page.waitForFunction(
      ([id, snippet]) => document.getElementById(id).textContent.includes(snippet), [id, snippet]);
    const waitSpeech = (index, snippet) => page.waitForFunction(
      ([index, snippet]) => window.spoken.slice(index).some(text => text.includes(snippet)), [index, snippet]);
    const speechCount = () => page.evaluate(() => window.spoken.length);
    const response = (url, action) => Promise.all([
      page.waitForResponse(res => new URL(res.url()).pathname === url), action(),
    ]).then(([res]) => res);
    const expectAlert = async (id, pattern) => {
      const [dialog] = await Promise.all([page.waitForEvent('dialog'), click(id)]);
      assert.match(dialog.message(), pattern);
    };

    await page.goto(base);
    await fill('username', username);
    await fill('password', password);
    assert.equal((await response('/api/auth/login', () => click('login'))).status(), 401);
    await click('register');
    await waitText('userBadge', username);
    await at('workspace').waitFor({ state: 'visible' });
    const navTab = page.locator('[data-tab=nav]');
    await navTab.focus();
    await navTab.press('End');
    await at('tab-settings').waitFor({ state: 'visible' });
    await page.locator('[data-tab=settings]').press('Home');
    await at('tab-nav').waitFor({ state: 'visible' });
    await click('muteBtn');
    await waitText('muteBtn', 'Muted');
    await click('muteBtn');
    await waitText('muteBtn', 'On');
    await click('contrastBtn');
    await page.locator('#contrastBtn[aria-pressed=true]').waitFor();

    await expectAlert('find', /destination/);
    await fill('dest', 'Library');
    await click('find');
    await waitText('routeInfo', 'Test Library');
    await page.evaluate(() => { window.gpsError = 2; });
    await click('start');
    await waitText('gpsStatus', 'could not determine');
    assert.equal((await (await api.get(`${base}/api/navigation/events`)).json()).status.active, false);
    await page.evaluate(() => { window.gpsError = null; window.gpsAccuracy = 75; });
    await click('start');
    await waitText('gpsStatus', 'too imprecise');
    assert.equal((await (await api.get(`${base}/api/navigation/events`)).json()).status.active, false);
    await page.evaluate(() => { window.gpsAccuracy = null; });
    await click('start');
    await waitText('status', 'Step 1/1');
    await waitSpeech(0, 'Navigation started');
    let before = await speechCount();
    await click('repeatBtn');
    await waitSpeech(before, 'Navigation started');
    await page.evaluate(() => { window.voiceError = 'no-speech'; });
    await click('voiceCmdBtn');
    await waitText('navMicStatus', 'No speech detected');
    await page.evaluate(() => { window.voiceError = null; });
    await click('voiceCmdBtn');
    await waitText('chatLog', 'Where am I?');
    await click('stop');
    await waitText('status', 'Idle');
    await page.evaluate(() => { window.cameraError = 'NotAllowedError'; });
    await click('cam');
    await waitText('cameraStatus', 'Camera access is blocked');
    await page.evaluate(() => { window.cameraError = null; });
    await click('cam');
    await waitText('cam', 'Disable camera');
    await waitText('liveMetrics', 'det');

    await tab('analyze');
    await expectAlert('analyzeImgBtn', /Choose an image/);
    await click('captureSnapBtn');
    await at('imgPreview').waitFor({ state: 'visible' });
    await tab('nav');
    await click('cam');
    await waitText('cam', 'Enable camera');
    await tab('analyze');
    await at('imgFile').setInputFiles({ name: 'bad.png', mimeType: 'image/png', buffer: Buffer.from('bad') });
    assert.equal((await response('/api/vision/analyze-image', () => click('analyzeImgBtn'))).status(), 400);
    await at('imgFile').setInputFiles(path.join(process.env.ARIADNE_TEST_DIR, 'scene.png'));
    assert.equal((await response('/api/vision/analyze-image', () => click('analyzeImgBtn'))).status(), 200);
    before = await speechCount();
    const summary = await at('imgSummaryText').textContent();
    await click('speakSummaryBtn');
    await waitSpeech(before, summary);
    await expectAlert('analyzeVidBtn', /Choose a video/);
    await at('vidFile').setInputFiles({ name: 'bad.mp4', mimeType: 'video/mp4', buffer: Buffer.from('bad') });
    await click('analyzeVidBtn');
    await waitText('vidStatus', 'Error:');
    await fill('vidStride', '2');
    await at('vidFile').setInputFiles(path.join(process.env.ARIADNE_TEST_DIR, 'scene.mp4'));
    await click('analyzeVidBtn');
    await waitText('vidStatus', 'Processed 10');
    assert.equal((await api.get(`${base}${await at('vidDownload').getAttribute('href')}`)).status(), 200);
    const [download] = await Promise.all([page.waitForEvent('download'), click('vidDownload')]);
    assert.match(download.suggestedFilename(), /^annotated_.*\.mp4$/);

    await response('/api/assistant/history', () => tab('assistant'));
    for (const chip of await page.locator('button[data-prompt]').all()) {
      assert.equal((await response('/api/assistant/chat', () => chip.click())).status(), 200);
    }
    await fill('chatInput', 'Hello');
    await click('chatSendBtn');
    await waitText('chatLog', 'Hello');
    await page.evaluate(() => { window.transcript = 'Next step'; });
    assert.equal((await response('/api/assistant/chat', () => click('chatMicBtn'))).status(), 200);

    await tab('family');
    await expectAlert('sendMsgBtn', /linked recipient/);
    await fill('linkUsername', peer);
    await click('linkBtn');
    await waitText('familyLinks', peer);
    await page.getByRole('button', { name: 'Cancel request' }).click();
    await waitText('familyLinks', 'No linked accounts');
    await fill('linkUsername', peer);
    await click('linkBtn');
    await waitText('familyLinks', 'Waiting for approval');
    const peerContext = await browser.newContext();
    const peerApi = peerContext.request;
    await peerApi.post(`${base}/api/auth/login`, { data: { username: peer, password } });
    assert.equal((await peerApi.get(`${base}${await at('vidDownload').getAttribute('href')}`)).status(), 404);
    const peerPage = await peerContext.newPage();
    await peerPage.goto(base);
    await peerPage.locator('[data-tab=family]').click();
    await peerPage.getByRole('button', { name: 'Decline' }).click();
    await peerPage.getByText('No linked accounts yet.').waitFor();
    await fill('linkUsername', peer);
    await click('linkBtn');
    await waitText('familyLinks', 'Waiting for approval');
    await peerPage.locator('#refreshFamilyBtn').click();
    await peerPage.getByRole('button', { name: 'Accept' }).click();
    await peerPage.getByRole('button', { name: 'Unlink' }).waitFor();
    await click('refreshFamilyBtn');
    await at('msgRecipient').locator('option').first().waitFor({ state: 'attached' });
    await fill('msgText', 'Testing family messages');
    await click('sendMsgBtn');
    await waitText('familyMessages', 'Testing family messages');
    before = await speechCount();
    const walker = await (await api.get(`${base}/api/auth/me`)).json();
    assert.equal((await peerApi.post(`${base}/api/family/message`, {
      data: { recipient_id: walker.id, text: 'Offline camera message' },
    })).status(), 201);
    await waitSpeech(before, 'Offline camera message');
    await tab('family');
    await page.getByRole('button', { name: 'Unlink' }).click();
    await waitText('familyLinks', 'No linked accounts');

    await tab('eval');
    await click('loadEvalHistoryBtn');
    await at('evalHistory').waitFor({ state: 'visible' });
    await click('runEvalBtn');
    await waitText('evalStatus', 'Benchmark complete');
    await waitText('evalHistory', 'Synthetic Sidewalk Benchmark');
    await at('checklistBox').locator('input').first().check();
    await waitText('checkProgress', '1 /');
    await expectAlert('fbSubmitBtn', /scenario is required/);
    await fill('fbScenario', 'Browser trial');
    assert.equal((await response('/api/eval/feedback', () => click('fbSubmitBtn'))).status(), 201);
    await waitText('fbSummary', 'Trials:');

    await tab('settings');
    await fill('setPreferredName', 'Browser test');
    await at('setMode').selectOption('concise');
    await click('saveSettingsBtn');
    await waitText('settingsMsg', 'Settings saved');
    before = await speechCount();
    await click('testVoiceBtn');
    await waitSpeech(before, 'voice check');

    await tab('nav');
    await click('start');
    await waitText('status', 'Step 1/1');
    await page.evaluate(() => { window.transcript = 'Stop'; });
    await click('voiceCmdBtn');
    await waitText('status', 'Idle');
    before = await speechCount();
    await click('start');
    await waitText('status', 'Step 1/1');
    await waitSpeech(before, 'Navigation started');
    await click('logoutBtn');
    await at('auth').waitFor({ state: 'visible' });
    await click('forgotToggle');
    await fill('forgotUser', username);
    await click('requestResetBtn');
    await waitText('resetMsg', 'Token ready');
    await fill('resetNewPassword', 'changed-password');
    await click('confirmResetBtn');
    await waitText('resetMsg', 'Password updated');
    await fill('password', 'changed-password');
    await click('login');
    await at('workspace').waitFor({ state: 'visible' });
    const events = await (await api.get(`${base}/api/navigation/events`)).json();
    assert.equal(events.status.active, false, 'sign-out should end the server route');
    assert.equal(await at('setPreferredName').inputValue(), 'Browser test');
    if (await page.locator('body').getAttribute('data-local-speech') === '1') {
      await page.evaluate(() => { window.voiceError = 'network'; });
      await click('voiceCmdBtn');
      await waitText('navMicStatus', 'use local Windows recognition');
      await page.route('**/api/assistant/transcribe-local', async route => {
        const request = route.request();
        const wav = request.postDataBuffer();
        assert.equal(request.headers()['content-type'], 'audio/wav');
        assert.equal(wav.toString('ascii', 0, 4), 'RIFF');
        assert.equal(wav.readUInt32LE(24), 16000);
        assert.ok(wav.length > 44);
        await route.fulfill({ json: { text: 'Next step' } });
      });
      await click('voiceCmdBtn');
      await waitText('navMicStatus', 'Voice input received');
    }
    const missed = await page.locator('button[id], button[data-prompt]').evaluateAll(buttons =>
      buttons.map(button => button.id || button.dataset.prompt).filter(id => !window.clickedButtons.has(id)));
    assert.deepEqual(missed, [], 'every static project button should be exercised');
    assert.deepEqual(errors, []);
    console.log(`Flask browser controls passed using ${process.env.CHROME_PATH || 'Chromium'}.`);
  } finally {
    await browser.close();
  }
}

run().catch(error => { console.error(error); process.exitCode = 1; });
