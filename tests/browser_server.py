"""Start the disposable Flask server and media fixtures used by browser_flows.cjs."""
import os
import tempfile
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np

from app import create_app
from services.evaluator import make_synthetic_scene


def main():
    fixture_dir = Path(os.environ["ARIADNE_TEST_DIR"])
    fixture_dir.mkdir(parents=True, exist_ok=True)
    image = make_synthetic_scene(320, 240)
    image.save(fixture_dir / "scene.png")
    writer = cv2.VideoWriter(str(fixture_dir / "scene.mp4"), cv2.VideoWriter_fourcc(*"mp4v"), 10, image.size)
    if not writer.isOpened():
        raise RuntimeError("Could not create MP4 test fixture")
    try:
        frame = cv2.cvtColor(np.asarray(image), cv2.COLOR_RGB2BGR)
        for _ in range(20):
            writer.write(frame)
    finally:
        writer.release()

    route = {
        "steps": [{"instruction": "Walk straight", "kind": "arrive", "start": [12.97, 77.59], "end": [12.98, 77.59]}],
        "distance_m": 1100,
        "duration_s": 800,
    }
    with tempfile.TemporaryDirectory() as tmp, \
            patch("services.route_provider.geocode", return_value=(12.98, 77.59, "Test Library")), \
            patch("services.route_provider.walking_route", return_value=route):
        app = create_app({
            "DATABASE_PATH": str(Path(tmp) / "browser.sqlite"),
            "UPLOAD_FOLDER": str(Path(tmp) / "uploads"),
            "ALLOW_YOLO_DOWNLOAD": False,
            "ALLOW_DEV_RESET_PREVIEW": True,
            "EMAIL_CONFIG": {},
            "DEEPSEEK_CONFIG": {},
            "WARMUP_DETECTOR": False,
        })
        app.run(port=int(os.environ.get("ARIADNE_TEST_PORT", 18123)), threaded=True)


if __name__ == "__main__":
    main()
