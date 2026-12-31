"""Copy to config.py and edit. config.py is git-ignored."""

# Set a deployment-specific random key to retain sign-ins across server restarts.
# SECRET_KEY = "replace-with-a-random-secret"

# SQLite database path (zero-setup local storage)
DATABASE_PATH = "blind_navigation.db"

# YOLO weights configuration:
# - Primary pretrained object detector (YOLO26 nano downloads automatically on first run)
OBJECT_MODEL_WEIGHTS = "yolo26n.pt"
# - Optional custom-trained unified weights (takes priority over OBJECT_MODEL_WEIGHTS when present)
MODEL_WEIGHTS = "yolo/best.pt"
# - Optional dedicated specialized-hazard weights (potholes, curbs, tactile paving, stairs)
HAZARD_MODEL_WEIGHTS = "yolo/hazards_best.pt"
ALLOW_YOLO_DOWNLOAD = True

# Default detection confidence threshold
CONF_THRESHOLD = 0.35

# Enable only for disposable local accounts when testing the reset workflow.
ALLOW_DEV_RESET_PREVIEW = False

# --- Optional external APIs ---
# Any OpenAI-compatible chat completions endpoint (optional; local multi-agent router works offline)
DEEPSEEK_CONFIG = {"api_key": "", "base_url": "https://api.deepseek.com", "model": "deepseek-chat"}
EMAIL_CONFIG = {"smtp_server": "smtp.gmail.com", "smtp_port": 465, "sender": "", "password": ""}
