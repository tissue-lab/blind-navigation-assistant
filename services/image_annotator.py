"""Image annotation utilities (Pillow + optional OpenCV) for ARIADNE visualizations.

Draws:
- Left | Centre | Right vertical zone divider lines (yellow, matching the project prototype)
- Color-coded bounding boxes by proximity/urgency:
    * very_close / surface hazard -> red
    * near                        -> orange/amber
    * medium                      -> blue
    * far                         -> green
    * tactile_paving              -> yellow
- Crisp label pills: `person 0.94 | 1.8m | centre`
- Optional top status banner (detector backend, lighting status, latency)
"""
import io
from typing import Dict, List, Optional, Sequence, Tuple

from PIL import Image, ImageDraw, ImageFont

PROXIMITY_COLORS: Dict[str, Tuple[int, int, int]] = {
    "very_close": (239, 68, 68),   # red
    "near": (245, 158, 11),        # amber
    "medium": (59, 130, 246),      # blue
    "far": (34, 197, 94),          # green
    "unknown": (148, 163, 184),    # slate
}
PAVING_COLOR = (250, 204, 21)      # yellow
HAZARD_COLOR = (220, 38, 38)       # crimson
ZONE_LINE_COLOR = (250, 204, 21)   # yellow thirds guide


def _load_font(size: int = 14):
    for name in ("DejaVuSans-Bold.ttf", "arialbd.ttf", "arial.ttf", "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except Exception:
            continue
    return ImageFont.load_default()


def _box_color(det: Dict) -> Tuple[int, int, int]:
    if det.get("label") == "tactile_paving" or det.get("category") == "paving":
        return PAVING_COLOR
    if det.get("category") == "hazard" and det.get("proximity") in ("very_close", "near"):
        return HAZARD_COLOR
    return PROXIMITY_COLORS.get(det.get("proximity", "unknown"), (239, 68, 68))


def annotate_image(
    img: Image.Image,
    detections: Sequence[Dict],
    quality: Optional[Dict] = None,
    banner_text: Optional[str] = None,
    draw_zones: bool = True,
) -> Image.Image:
    """Return a copy of `img` with zone lines, bounding boxes, and label pills drawn."""
    canvas = img.convert("RGB").copy()
    w, h = canvas.size
    draw = ImageDraw.Draw(canvas, "RGBA")
    font = _load_font(max(12, min(20, int(w / 42))))
    small_font = _load_font(max(10, min(15, int(w / 54))))

    # Vertical left | centre | right zone dividers
    if draw_zones and w >= 60:
        x_left = int(round(w / 3.0))
        x_right = int(round(2.0 * w / 3.0))
        for x in (x_left, x_right):
            draw.line([(x, 0), (x, h)], fill=(*ZONE_LINE_COLOR, 175), width=2)
        zone_y = 28 if banner_text else 6
        for text, zx in (("LEFT", x_left // 2), ("CENTRE", w // 2), ("RIGHT", x_right + (w - x_right) // 2)):
            tb = draw.textbbox((0, 0), text, font=small_font)
            tw, th = tb[2] - tb[0], tb[3] - tb[1]
            draw.rectangle([zx - tw // 2 - 4, zone_y, zx + tw // 2 + 4, zone_y + th + 4], fill=(15, 17, 21, 150))
            draw.text((zx - tw // 2, zone_y + 2), text, fill=(250, 204, 21, 235), font=small_font)

    # Bounding boxes and labels
    for det in detections:
        bbox = det.get("bbox")
        if not bbox or len(bbox) < 4:
            continue
        x1, y1, x2, y2 = [float(v) for v in bbox[:4]]
        x1, y1 = max(0.0, min(w - 1.0, x1)), max(0.0, min(h - 1.0, y1))
        x2, y2 = max(x1 + 1.0, min(float(w), x2)), max(y1 + 1.0, min(float(h), y2))
        color = _box_color(det)

        line_w = 4 if det.get("proximity") == "very_close" else 3
        draw.rectangle([x1, y1, x2, y2], outline=(*color, 255), width=line_w)

        label = str(det.get("label", "object"))
        conf = det.get("conf")
        dist = det.get("distance_m")
        parts = [label]
        if conf is not None:
            parts.append(f"{float(conf):.2f}")
        if dist is not None:
            parts.append(f"~{float(dist):.1f}m")
        if det.get("source") == "heuristic":
            parts.append("est")
        text = " ".join(parts)

        tb = draw.textbbox((0, 0), text, font=font)
        tw, th = tb[2] - tb[0], tb[3] - tb[1]
        pill_y1 = max(0.0, y1 - th - 8)
        pill_y2 = pill_y1 + th + 8
        pill_x2 = min(float(w), x1 + tw + 10)
        draw.rectangle([x1, pill_y1, pill_x2, pill_y2], fill=(*color, 225))
        text_color = (15, 17, 21, 255) if color == PAVING_COLOR else (255, 255, 255, 255)
        draw.text((x1 + 5, pill_y1 + 3), text, fill=text_color, font=font)

    # Top status banner
    if banner_text or (quality and quality.get("status") not in (None, "good")):
        bits = []
        if banner_text:
            bits.append(banner_text)
        if quality and quality.get("warning"):
            bits.append(quality["warning"])
        line = " | ".join(bits)
        draw.rectangle([0, 0, w, 24], fill=(15, 17, 21, 200))
        draw.text((8, 4), line[:110], fill=(236, 239, 244, 255), font=small_font)

    return canvas


def annotate_image_bytes(
    image_bytes: bytes,
    detections: Sequence[Dict],
    quality: Optional[Dict] = None,
    banner_text: Optional[str] = None,
    fmt: str = "JPEG",
    jpeg_quality: int = 82,
    draw_zones: bool = True,
) -> bytes:
    """Decode `image_bytes`, annotate it, and re-encode as JPEG or PNG bytes."""
    img = Image.open(io.BytesIO(image_bytes))
    img.load()
    annotated = annotate_image(img, detections, quality=quality, banner_text=banner_text, draw_zones=draw_zones)
    buf = io.BytesIO()
    if fmt.upper() == "PNG":
        annotated.save(buf, format="PNG")
    else:
        annotated.save(buf, format="JPEG", quality=jpeg_quality)
    return buf.getvalue()
