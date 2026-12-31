"""Companion Streamlit interface for ARIADNE Blind Navigation Assistant.

Directly reuses the shared `services/` layer (no duplicated logic) so the project
supports both:
  - Flask web app (`python app.py` -> full live navigation, auth, family, assistant, video)
  - Streamlit interface (`streamlit run streamlit_app.py` -> matches the PPT Abstract/Methodology)
"""
import io
import json
import warnings

import streamlit as st
import streamlit.components.v1 as components
from PIL import Image, UnidentifiedImageError

from services.evaluator import evaluate_lighting_suite
from services.image_annotator import annotate_image
from services.obstacle_detector import ObstacleDetector
from services.path_alignment import PathGeometryEstimator
from services.voice_guidance import summarize_scene

st.set_page_config(page_title="ARIADNE – Blind Navigation (Streamlit)", page_icon="🧭", layout="wide")


@st.cache_resource
def load_detector() -> ObstacleDetector:
    return ObstacleDetector(
        object_weights="yolo26n.pt",
        hazard_weights="yolo/hazards_best.pt",
        tactile_weights="yolo/best.pt",
        allow_download=True,
    )


def speak_in_browser(text: str, rate: float = 1.0, volume: float = 1.0):
    payload = json.dumps(text)
    components.html(
        f"""<script>
        if ('speechSynthesis' in window) {{
          window.speechSynthesis.cancel();
          const u = new SpeechSynthesisUtterance({payload});
          u.rate = {rate:.2f};
          u.volume = {volume:.2f};
          window.speechSynthesis.speak(u);
        }}
        </script>""",
        height=0,
    )


def load_image(upload):
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(upload.getvalue())) as image:
                return image.convert("RGB")
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError, Image.DecompressionBombWarning):
        st.error("Could not open the image. Choose a valid image within the supported size.")
        return None


st.title("ARIADNE – Blind Navigation Assistant")
st.warning(
    "Academic prototype (BCS586). Monocular distances and heuristic hazard cues are approximate — "
    "do not rely on this app as your sole mobility aid in real-world traffic."
)

detector = load_detector()
st_info = detector.status()
with st.sidebar:
    st.header("Controls")
    st.caption(f"Object detector: `{st_info['object_detector']}`")
    st.caption(f"Hazard detector: `{st_info['hazard_detector']}`")
    conf = st.slider("Confidence threshold", 0.15, 0.85, 0.35, 0.05)
    mode = st.selectbox("Voice guidance mode", ["concise", "standard", "detailed"], index=1)
    rate = st.slider("Voice speed", 0.5, 2.0, 1.0, 0.05)
    volume = st.slider("Voice volume", 0.1, 1.0, 1.0, 0.05)
    use_heuristics = st.checkbox("Heuristic hazard cues (pothole/curb/paving)", value=True)
    only_nav = st.checkbox("Navigation-relevant classes only", value=False)
    auto_speak = st.checkbox("Auto-speak guidance summary", value=True)

tab_detect, tab_eval = st.tabs(["Object Detection & Voice Guidance", "Lighting & Latency Evaluation"])

with tab_detect:
    source = st.radio("Input source", ["Upload Image", "Camera Capture"], horizontal=True)
    uploaded = (
        st.file_uploader("Upload an indoor or outdoor image", type=["jpg", "jpeg", "png", "webp"])
        if source == "Upload Image"
        else st.camera_input("Capture an image")
    )

    img = load_image(uploaded) if uploaded is not None else None
    if img is not None:
        res = detector.detect_image(
            img,
            conf_threshold=conf,
            include_heuristics=use_heuristics,
            only_navigation_relevant=only_nav,
        )
        obs = PathGeometryEstimator().estimate(res["paving_boxes"], res["width"], res["height"], "st")
        summary = summarize_scene(
            res["detections"], alignment_obs=obs.to_dict(), quality=res["quality"], user_mode=mode
        )
        banner = f"{res['detector']} | {res['latency_ms']} ms | {len(res['detections'])} detected"
        annotated = annotate_image(img, res["detections"], quality=res["quality"], banner_text=banner)

        col1, col2 = st.columns([3, 2])
        with col1:
            st.image(annotated, caption="Annotated detection view (Left | Centre | Right)", use_container_width=True)
        with col2:
            st.subheader("Spoken Guidance")
            st.info(summary)
            if st.button("Speak Summary") or auto_speak:
                speak_in_browser(summary, rate=rate, volume=volume)
            if res["quality"]["warning"]:
                st.warning(res["quality"]["warning"])
            st.metric("Latency", f"{res['latency_ms']} ms")
            st.metric("Lighting / Quality", res["quality"]["status"])
            st.metric("Tactile Paving", obs.state if obs.valid else "none")

        if res["detections"]:
            st.subheader("Detected Objects & Hazards")
            st.dataframe(
                [
                    {
                        "Object": d["label"].replace("_", " "),
                        "Zone": d["zone"],
                        "Approx. Distance (m)": d["distance_m"],
                        "Proximity": d["proximity"],
                        "Confidence": d["conf"],
                        "Source": d["source"],
                    }
                    for d in res["detections"]
                ],
                use_container_width=True,
            )

with tab_eval:
    st.write("Test detection robustness across `normal`, `low_light`, `very_dark`, `bright_glare`, `motion_blur`, and `low_contrast`.")
    eval_file = st.file_uploader("Optional test image (leave blank for built-in synthetic sidewalk scene)", type=["jpg", "jpeg", "png"])
    report = None
    if st.button("Run Benchmark"):
        image = load_image(eval_file) if eval_file else None
        if not eval_file or image is not None:
            report = evaluate_lighting_suite(detector, images=[image] if image else None, conf_threshold=conf)
    if report is not None:
        c1, c2, c3 = st.columns(3)
        c1.metric("Mean Latency", f"{report['overall']['mean_latency_ms']} ms")
        c2.metric("P95 Latency", f"{report['overall']['p95_latency_ms']} ms")
        c3.metric("Estimated FPS", report["overall"]["estimated_fps"])
        rows = [
            {
                "Condition": k,
                "Avg Detections": v["avg_detections"],
                "Avg Confidence": v["avg_confidence"],
                "Latency (ms)": v["avg_latency_ms"],
                "Quality Status": ", ".join(v["quality_statuses"]),
                "Retention vs Normal": v["retention_vs_normal"],
            }
            for k, v in report["conditions"].items()
        ]
        st.dataframe(rows, use_container_width=True)
