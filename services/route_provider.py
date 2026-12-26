"""Walking routes without API keys: Nominatim (geocoding) + OpenStreetMap foot routing (OSRM).

Both are free public services with usage policies (be gentle, send a User-Agent).
For production, self-host them or use Baidu/Google/Mapbox with a key.
"""
import json
import urllib.parse
import urllib.request
from typing import Callable, Dict, List, Optional, Tuple

USER_AGENT = "ARIADNE-blind-navigation/0.2 (student project)"
NOMINATIM = "https://nominatim.openstreetmap.org/search"
OSRM_FOOT = "https://routing.openstreetmap.de/routed-foot/route/v1/foot"
TIMEOUT_S = 10


class RouteError(Exception):
    pass


def _http_json(url: str) -> Dict:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception as e:  # network down, timeout, bad JSON ...
        raise RouteError(f"route service unreachable: {e}") from e


def geocode(query: str, near: Optional[Tuple[float, float]] = None,
            fetch: Callable[[str], Dict] = _http_json) -> Tuple[float, float, str]:
    params = {"q": query, "format": "jsonv2", "limit": 1}
    if near:
        lat, lng = near
        d = 0.3  # prefer results within ~30 km of the user
        params.update({"viewbox": f"{lng - d},{lat + d},{lng + d},{lat - d}", "bounded": 0})
    data = fetch(NOMINATIM + "?" + urllib.parse.urlencode(params))
    if not data:
        raise RouteError(f"could not find '{query}'")
    hit = data[0]
    return float(hit["lat"]), float(hit["lon"]), hit.get("display_name", query)


def _meters(m: float) -> str:
    m = int(round(m / 10.0) * 10) if m >= 20 else int(round(m))
    return f"{max(m, 1)} meters"


def _kind(maneuver: Dict) -> str:
    modifier = (maneuver.get("modifier") or "")
    typ = maneuver.get("type", "")
    if typ == "arrive":
        return "arrive"
    if "left" in modifier:
        return "left"
    if "right" in modifier:
        return "right"
    return "straight"


def _turn_phrase(maneuver: Dict, name: str) -> str:
    typ, mod = maneuver.get("type", ""), maneuver.get("modifier") or ""
    onto = f" onto {name}" if name else ""
    if typ == "depart":
        return f"Start walking{(' along ' + name) if name else ''}"
    if "left" in mod:
        return ("Turn slightly left" if "slight" in mod else "Turn left") + onto
    if "right" in mod:
        return ("Turn slightly right" if "slight" in mod else "Turn right") + onto
    if mod == "uturn":
        return "Make a U-turn" + onto
    return f"Continue straight{onto}"


def osrm_to_steps(route: Dict) -> List[Dict]:
    """Convert one OSRM route into NavigationManager steps.

    OSRM step i starts at its maneuver; the maneuver at the END of step i is the
    maneuver of step i+1. NavigationManager steps carry the kind of the maneuver at their end.
    """
    osrm_steps = [s for leg in route["legs"] for s in leg["steps"]]
    if len(osrm_steps) < 2:
        raise RouteError("route too short")
    pts = [(s["maneuver"]["location"][1], s["maneuver"]["location"][0]) for s in osrm_steps]  # lat,lng
    out: List[Dict] = []
    for i in range(len(osrm_steps) - 1):
        cur, nxt = osrm_steps[i], osrm_steps[i + 1]
        dist = cur.get("distance", 0.0)
        phrase = _turn_phrase(cur["maneuver"], cur.get("name", ""))
        out.append({
            "instruction": f"{phrase}, then walk {_meters(dist)}.",
            "kind": _kind(nxt["maneuver"]),
            "start": [pts[i][0], pts[i][1]],
            "end": [pts[i + 1][0], pts[i + 1][1]],
            "distance_m": round(dist, 1),
        })
    out[-1]["kind"] = "arrive"
    return out


def walking_route(origin: Tuple[float, float], dest: Tuple[float, float],
                  fetch: Callable[[str], Dict] = _http_json) -> Dict:
    coords = f"{origin[1]},{origin[0]};{dest[1]},{dest[0]}"
    url = f"{OSRM_FOOT}/{coords}?" + urllib.parse.urlencode(
        {"overview": "false", "steps": "true", "geometries": "geojson"})
    data = fetch(url)
    if data.get("code") != "Ok" or not data.get("routes"):
        raise RouteError("no walking route found")
    r = data["routes"][0]
    steps = osrm_to_steps(r)
    return {"steps": steps, "distance_m": round(r.get("distance", 0)),
            "duration_s": round(r.get("duration", 0))}
