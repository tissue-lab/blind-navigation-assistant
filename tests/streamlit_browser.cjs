// Use the same Chrome and media fixtures as browser_flows.cjs.
const assert = require('node:assert/strict');
const path = require('node:path');
const { chromium } = require('playwright-core');

async function run() {
  const browser = await chromium.launch({
    executablePath: process.env.CHROME_PATH,
    args: ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream'],
  });
  try {
    const context = await browser.newContext({ permissions: ['camera'] });
    await context.addInitScript(() => {
      speechSynthesis.speak = utterance => console.log(`STREAMLIT_SPEAK ${utterance.text}`);
      speechSynthesis.cancel = () => {};
    });
    const page = await context.newPage();
    page.setDefaultTimeout(15000);
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.goto(process.env.ARIADNE_STREAMLIT_URL || 'http://127.0.0.1:18501');
    const detection = page.getByRole('tabpanel', { name: 'Object Detection & Voice Guidance' });
    const evaluation = page.getByRole('tabpanel', { name: 'Lighting & Latency Evaluation' });
    const imagePath = path.join(process.env.ARIADNE_TEST_DIR, 'scene.png');
    const badFile = { name: 'bad.png', mimeType: 'image/png', buffer: Buffer.from('bad') };
    await page.getByText('Auto-speak guidance summary', { exact: true }).click();
    await detection.locator('input[type=file]').setInputFiles(badFile);
    await detection.getByText('Could not open the image.', { exact: false }).waitFor();
    await detection.locator('input[type=file]').setInputFiles(imagePath);
    const speakButton = detection.getByRole('button', { name: 'Speak Summary' });
    await speakButton.waitFor();
    await Promise.all([
      page.waitForEvent('console', { predicate: message => message.text().startsWith('STREAMLIT_SPEAK ') }),
      speakButton.click(),
    ]);

    await detection.getByText('Camera Capture', { exact: true }).click();
    const takePhoto = detection.getByRole('button', { name: 'Take Photo' });
    await page.waitForFunction(() => Array.from(document.querySelectorAll('video')).some(video => video.videoWidth > 0));
    await takePhoto.click();
    await speakButton.waitFor();
    await detection.getByRole('button', { name: 'Clear photo' }).click();
    await speakButton.waitFor({ state: 'hidden' });

    await page.getByRole('tab', { name: 'Lighting & Latency Evaluation' }).click();
    const runBenchmark = evaluation.getByRole('button', { name: 'Run Benchmark' });
    await runBenchmark.click();
    await evaluation.getByText('Estimated FPS', { exact: true }).waitFor();
    await evaluation.locator('input[type=file]').setInputFiles(badFile);
    await runBenchmark.click();
    await evaluation.getByText('Could not open the image.', { exact: false }).waitFor();
    await evaluation.locator('input[type=file]').setInputFiles(imagePath);
    await runBenchmark.click();
    await evaluation.getByText('P95 Latency', { exact: true }).first().waitFor();
    assert.deepEqual(errors, []);
    console.log('Streamlit browser controls passed.');
  } finally {
    await browser.close();
  }
}

run().catch(error => { console.error(error); process.exitCode = 1; });
