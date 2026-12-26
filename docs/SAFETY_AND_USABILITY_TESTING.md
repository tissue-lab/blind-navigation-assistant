# Safety and Usability Testing Protocol (BCS586 Mini Project)

> **Important Safety Notice:** ARIADNE is an academic assistive-technology prototype. It has not been certified as a medical or mobility device and must **never** replace a white cane, guide dog, or human assistance in live traffic.

## 1. Test Matrix

| ID | Scenario | Lighting / Environment | Expected Behavior | Pass Criteria |
|---|---|---|---|---|
| T1 | Person standing directly ahead (~1.5 m) | Bright indoor | Detected in `centre`, red bbox, P0 safety warning | Alert spoken within 2 s; mentions `centre` / `ahead` |
| T2 | Chair on left, bag on right (~2.5 m) | Normal indoor | Categorized as `left` / `right`, amber bbox | Correct directional phrasing |
| T3 | Yellow tactile paving drift | Outdoor daylight | `alignment_correction` (P1) after 3 consistent frames | No false alert from 1 noisy frame; recovery prompt on return |
| T4 | Low-light corridor | Dim / dusk | Quality banner + spoken low-light caution | Warning emitted instead of silent degradation |
| T5 | Blocked / occluded lens | Lens covered | `occluded` quality status, P0 warning | User warned camera view is blocked |
| T6 | Stale / out-of-order camera frame | Delayed network | Frame rejected (`stale` / `out_of_order`) | Old guidance never overwrites current scene |
| T7 | Poor GPS fix (>50 m accuracy) | Indoor / urban canyon | Fix ignored, `gps_weak` announced once | Route step does not falsely jump |
| T8 | Priority interruption | Speech playing | P0 danger interrupts P4 assistant reply | Durable reply resumes after urgent alert |
| T9 | Voice commands & settings | Quiet room | `"Speak slower"`, `"What's ahead?"`, `"Where am I?"` | Setting persists in SQLite & speech updates live |
| T10 | Family sharing & messaging | Dual accounts | Linked family sees latest GPS & sends P3 alert | Message spoken on user device at P3 |

## 2. Usability Trial Rubric (1–5 Scale)
Log results directly inside the **Evaluation & Safety** tab in ARIADNE (persisted in SQLite `usability_feedback`):
- **Audio Clarity (1–5):** Ease of understanding object, direction, and approximate distance.
- **Responsiveness (1–5):** Perceived delay between obstacle appearance and spoken warning.
- **Perceived Safety (1–5):** Trustworthiness and absence of confusing/contradictory instructions.
- **False Alert Count:** Number of spurious/unnecessary spoken warnings during a 2-minute trial.

## 3. Running Automated Checks
```bash
python -m unittest discover -s tests -t . -v
node tests/test_guidance.js
python scripts/evaluate.py --out eval_report.json
```

## 4. Known Limitations
- Monocular distance estimation is **approximate** and sensitive to camera focal length, mounting height, tilt, and partial occlusion.
- Classical fallback detectors (`color_detector`, `hazard_detector`) only detect yellow tactile paving and high-contrast horizontal curb/dark pothole cues; shadows, dark grates, and yellow paint can cause false positives.
- Fine-tuning YOLO26 on a diverse labeled custom dataset (`training/train_yolo.py`) is required before field evaluation.
- Public OpenStreetMap walking routes do not guarantee sidewalk availability, curb cuts, traffic-signal state, or temporary closures.
