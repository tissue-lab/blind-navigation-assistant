"""ARIADNE - Blind Navigation Assistant (Flask entry point)."""
import os

from flask import Flask, render_template

from models import database as db


def create_app(test_config=None) -> Flask:
    app = Flask(__name__)
    app.config.update(
        SECRET_KEY="dev-secret",
        DATABASE_PATH="blind_navigation.db",
        MODEL_WEIGHTS="yolo/best.pt",
        OBJECT_MODEL_WEIGHTS="yolo26n.pt",
        HAZARD_MODEL_WEIGHTS="yolo/hazards_best.pt",
        ALLOW_YOLO_DOWNLOAD=True,
        CONF_THRESHOLD=0.35,
        UPLOAD_FOLDER="uploads",
        MAX_CONTENT_LENGTH=64 * 1024 * 1024,  # 64 MB for recorded videos
        ALLOW_DEV_RESET_PREVIEW=True,
        DEEPSEEK_CONFIG={},
        EMAIL_CONFIG={},
    )
    try:
        import config  # user-provided, git-ignored
        app.config.update({k: getattr(config, k) for k in dir(config) if k.isupper()})
    except ImportError:
        pass
    if test_config:
        app.config.update(test_config)

    db.configure(app.config["DATABASE_PATH"])
    db.init_db()
    os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)
    os.makedirs("yolo", exist_ok=True)

    from routes import assistant, auth, evaluation, family, guidance, vision
    guidance.invalidate_settings()
    app.register_blueprint(auth.bp)
    app.register_blueprint(guidance.bp)
    app.register_blueprint(vision.bp)
    app.register_blueprint(assistant.bp)
    app.register_blueprint(family.bp)
    app.register_blueprint(evaluation.bp)

    @app.get("/")
    def index():
        return render_template("index.html")

    if not app.config.get("TESTING") and app.config.get("WARMUP_DETECTOR", True):
        import threading

        def _warmup():
            with app.app_context():
                try:
                    obs = guidance.get_observer()
                    if obs.obstacle_detector is not None:
                        obs.obstacle_detector.warmup(imgsz=416)
                except Exception:
                    pass

        threading.Thread(target=_warmup, daemon=True).start()

    return app


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8123))
    print(f"\n>>> Open http://127.0.0.1:{port} in your browser <<<\n")
    create_app().run(host="127.0.0.1", port=port, debug=False, threaded=True)
