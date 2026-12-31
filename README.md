# ARIADNE – Blind Navigation Assistant (Complete Prototype)

An AI-powered assistive walking-navigation system combining **YOLO26 object detection**, **position estimation (left / centre / right)**, **approximate monocular distance estimation**, **specialized surface-hazard detection (potholes, curbs, tactile paving)**, **priority-based speech synthesis**, **multi-agent voice assistant**, **OpenStreetMap route guidance**, **recorded-video analysis**, **family location sharing & messaging**, and **lighting/latency/usability evaluation**.

> **Safety Warning:** This is an academic prototype. Monocular distance estimates and classical fallback hazard cues are approximate. It has **not** been certified as a mobility device and must **not** replace a white cane, guide dog, or human assistance in real-world traffic.

## Quick Start (Windows)

### Option A: Full ARIADNE Web App (Flask — matches Review 2 Results UI)
```powershell
py -3.11 -m venv venv
.\venv\Scripts\activate
pip install -r requirements.txt
python app.py
```
Open **http://127.0.0.1:8123** (or double-click `run_windows.bat`).

### Option B: Streamlit Interface (matches PPT Abstract / Methodology)
```powershell
.\venv\Scripts\activate
streamlit run streamlit_app.py
```

## Architecture & Modules

| Area | Files |
|---|---|
| Flask entry & config | `app.py`, `config.example.py` |
| SQLite database layer | `models/database.py` (users, settings, family links/messages, location history, resets, assistant history, evaluation runs, usability feedback) |
| Accounts, settings & password reset | `routes/auth.py`, `services/mailer.py` |
| Live navigation & GPS state machine | `routes/guidance.py`, `services/navigation.py`, `services/route_provider.py`, `services/guidance_bus.py`, `services/location_store.py` |
| YOLO26 object detection & accuracy pipeline | `services/obstacle_detector.py` (per-class thresholds, NMS, temporal confirmation, lighting/blur/occlusion quality checks) |
| Position & monocular distance estimation | `services/distance_estimator.py` (left/centre/right thirds, pinhole height + ground-plane fallback, focal calibration) |
| Specialized hazard detection | `services/hazard_detector.py`, `services/color_detector.py`, `services/path_alignment.py` |
| Image annotation & recorded video processing | `services/image_annotator.py`, `services/video_processor.py`, `routes/vision.py` |
| Priority-based voice guidance | `services/voice_guidance.py`, `static/js/guidance.js` (`P0` safety → `P5` background, verbosity modes, cooldowns, escalation, mute/repeat) |
| Multi-agent assistant + speech recognition | `services/assistant.py`, `routes/assistant.py` (Router → Scene / Map / Settings / Family / Chat) |
| Family accounts, location sharing & P3 alerts | `routes/family.py` |
| Evaluation & safety/usability testing | `services/evaluator.py`, `routes/evaluation.py`, `scripts/evaluate.py`, `docs/SAFETY_AND_USABILITY_TESTING.md` |
| Custom YOLO26 fine-tuning pipeline | `training/data.yaml`, `training/prepare_dataset.py`, `training/train_yolo.py`, `training/README.md` |
| Accessible web UI | `templates/index.html`, `static/css/app.css`, `static/js/navigation_ui.js` |
| Companion Streamlit UI | `streamlit_app.py` |

## Custom Model Training (YOLO26)
See [`training/README.md`](training/README.md):
```powershell
python training/prepare_dataset.py --images raw_imgs --labels raw_labels --out training/dataset
python training/train_yolo.py --data training/data.yaml --model yolo26n.pt --epochs 60 --output yolo/best.pt
```
If `yolo/best.pt` exists, ARIADNE loads it automatically. If `yolo/hazards_best.pt` exists, it runs alongside pretrained `yolo26n.pt` and merges outputs with class-aware NMS.

## Evaluation & Tests
```powershell
# Python unit + HTTP integration tests
python -m unittest discover -s tests -t . -v

# Browser speech scheduler unit tests
node tests/test_guidance.js

# Lighting robustness & latency benchmark (optional: --images DIR --labels DIR)
python scripts/evaluate.py --out eval_report.json
```

### Browser tests

Install `playwright-core` and point `CHROME_PATH` to Chrome or Edge. The Flask test server uses a temporary database and a deterministic walking route. It also prepares a test image and video.

```powershell
$env:ARIADNE_TEST_DIR = Join-Path $env:TEMP 'ariadne-browser-tests'
npm install --prefix $env:ARIADNE_TEST_DIR playwright-core
python -m tests.browser_server
```

In a second PowerShell terminal from the project directory, run the Flask browser suite. Set `ARIADNE_TEST_URL` if you override the server's default port of 18123.

```powershell
$env:ARIADNE_TEST_DIR = Join-Path $env:TEMP 'ariadne-browser-tests'
$env:NODE_PATH = Join-Path $env:ARIADNE_TEST_DIR 'node_modules'
$env:CHROME_PATH = 'C:\Program Files\Google\Chrome\Application\chrome.exe'
node tests/browser_flows.cjs
```

For the companion UI, start `streamlit run streamlit_app.py --server.port 18501`, then run `node tests/streamlit_browser.cjs` with the same environment variables. The browser tests use synthetic camera input and check speech commands and output through test callbacks.

## Notes on Real-World Limits
- First run with `ultralytics` downloads `yolo26n.pt` (~5 MB). Without `ultralytics`/weights, the app runs honestly in classical fallback mode (yellow tactile paving + heuristic curb/pothole cues marked `est`/`heuristic`).
- Classical fallback detectors can be fooled by shadows, dark grates, or yellow objects; fine-tuning YOLO26 on a diverse labeled dataset is strongly recommended.
- Password reset sends SMTP email when `EMAIL_CONFIG` is set in `config.py`. Enable `ALLOW_DEV_RESET_PREVIEW = True` only when testing with disposable local accounts.
- New family links share location and enable messaging after the recipient opens Family and selects **Accept**.
- If the browser speech service fails on a local Windows installation, press the microphone button again and speak when **Listening locally** appears. This uses the installed English (US) Windows speech recognizer and keeps the short audio clip in memory.
- DeepSeek / OpenAI-compatible LLM replies in the ChatAgent are enabled when `DEEPSEEK_CONFIG["api_key"]` is set; otherwise all specialized agents and local chat responses run offline.
- Phones require HTTPS to expose GPS/camera APIs outside `localhost`.
