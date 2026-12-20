"""Alertes previsionnelles : propagation SIMPLIFIEE (ellipse de vent) des points chauds vers les ouvrages RTE.
Modele indicatif : vent + humidite seulement. Ni relief, ni vegetation, ni sautes de feu, ni moyens de lutte."""
import math, datetime as dt, requests
from shapely.geometry import Point, Polygon
from shapely.ops import unary_union, nearest_points, transform

HORIZON_H = 6          # heures de prevision
DIST_MAX_KM = 25       # seuls les points a moins de 25 km d'un ouvrage sont evalues
AGE_MAX_H = 9
ROS_K = 0.05           # vitesse de tete de feu (km/h) = ROS_K x vent a 10 m (km/h)   <-- a calibrer
ROS_MIN, ROS_MAX = 0.25, 5.0                                                         # km/h
ANGLE = 25             # incertitude sur la direction du vent (degres)
INCERT_KM = {"VIIRS": 0.4, "MODIS": 1.0, "MTG": 1.5}   # incertitude de position du satellite

def _fill(lst, default):
    out, last = [], default
    for v in lst or []:
        last = default if v is None and last is None else (last if v is None else v)
        out.append(last)
    return out

def fetch_vent(points):
    """points : [(lat, lon)]. Renvoie [{'v':[km/h], 'd':[deg], 'rh':[%]}] (heure courante + 6 h) ou None."""
    out = []
    for i in range(0, len(points), 50):
        ch = points[i:i + 50]
        params = {"latitude": ",".join(f"{a:.4f}" for a, _ in ch), "longitude": ",".join(f"{b:.4f}" for _, b in ch),
                  "hourly": "wind_speed_10m,wind_direction_10m,wind_gusts_10m,relative_humidity_2m",
                  "wind_speed_unit": "kmh", "timezone": "UTC", "forecast_hours": HORIZON_H + 1}
        j = None
        for url in ("https://api.open-meteo.com/v1/meteofrance", "https://api.open-meteo.com/v1/forecast"):
            try:
                r = requests.get(url, params=params, timeout=60); r.raise_for_status()
                j = r.json(); j = j if isinstance(j, list) else [j]; break
            except Exception as e:
                print("Vent", url.rsplit("/", 1)[-1], "erreur :", str(e)[:100])
        if j is None: return None
        for x in j:
            h = x["hourly"]
            out.append({"v": _fill(h["wind_speed_10m"], 10.0), "d": _fill(h["wind_direction_10m"], 270.0),
                        "rh": _fill(h["relative_humidity_2m"], 50.0)})
    return out

def lb(v):                                   # rapport longueur/largeur (Alexander 1985, vent a mi-flamme ~40 % du vent 10 m)
    u = v * 0.621 * 0.4
    return min(6.0, max(1.0, 0.936 * math.exp(0.2566 * u) + 0.461 * math.exp(-0.1548 * u) - 0.397))

def seche(rh):
    return 1.4 if rh < 30 else 1.0 if rh < 50 else 0.6 if rh < 70 else 0.3

def ellipse(x0, y0, beta, head, L):
    hb = (L + math.sqrt(L * L - 1)) / (L - math.sqrt(L * L - 1))
    back = head / hb; a = (head + back) / 2; b = a / L; c = (head - back) / 2
    be = math.radians(beta); s, co = math.sin(be), math.cos(be); pts = []
    for k in range(0, 360, 10):
        ph = math.radians(k); u = c + a * math.cos(ph); v = b * math.sin(ph)
        pts.append((x0 + u * s + v * co, y0 + u * co - v * s))
    return Polygon(pts)

def cone(x0, y0, w, t, u0):
    vs, ds, rhs = w["v"][:t], w["d"][:t], w["rh"][:t]
    vm = sum(vs) / t; rh = sum(rhs) / t
    sx = sum(s * math.sin(math.radians(a + 180)) for s, a in zip(vs, ds))
    sy = sum(s * math.cos(math.radians(a + 180)) for s, a in zip(vs, ds))
    beta = math.degrees(math.atan2(sx, sy)) % 360          # direction VERS laquelle le feu progresse
    ros = min(ROS_MAX, max(ROS_MIN, ROS_K * vm * seche(rh)))
    head = ros * t * 1000
    L = lb(vm)
    u = unary_union([ellipse(x0, y0, beta + da, head, L) for da in (-ANGLE, 0, ANGLE)])
    return u.buffer((u0 + 0.1 * head / 1000) * 1000), {"vent": vm, "depuis": (beta + 180) % 360, "ros": ros, "rh": rh}

def prevoir(points, ouvrages, tree, to_l93, to_wgs, fetch=fetch_vent, now=None):
    now = now or dt.datetime.now(dt.timezone.utc)
    res = {"maj": now.isoformat(), "ok": True, "horizon_h": HORIZON_H, "alertes": [],
           "modele": {"ros_k": ROS_K, "angle": ANGLE, "source_vent": "Open-Meteo (AROME Meteo-France)"}}
    cand = []
    for p in points:
        try: age = (now - dt.datetime.strptime(p["utc"], "%Y-%m-%d %H:%M").replace(tzinfo=dt.timezone.utc)).total_seconds() / 3600
        except Exception: continue
        if age <= AGE_MAX_H and p.get("dist_km") is not None and p["dist_km"] <= DIST_MAX_KM: cand.append(p)
    if not cand or tree is None: return res
    vents = fetch([(p["lat"], p["lon"]) for p in cand])
    if vents is None or len(vents) != len(cand): res["ok"] = False; return res
    for p, w in zip(cand, vents):
        x0, y0 = to_l93(p["lon"], p["lat"]); origin = Point(x0, y0)
        u0 = max(INCERT_KM.get(k, 1.0) for k in {s.split("_")[0] for s in p["src"].split("+")})
        eta, cible, cones = None, None, {}
        for t in range(1, HORIZON_H + 1):
            poly, info = cone(x0, y0, w, t, u0)
            ring = transform(to_wgs, poly.simplify(60)).exterior.coords
            cones[str(t)] = [[round(a, 4), round(b, 4)] for a, b in ring]
            if eta is None:
                idx = [int(i) for i in tree.query(poly) if ouvrages[int(i)][0].intersects(poly)]
                if idx:
                    i = min(idx, key=lambda k: ouvrages[k][0].distance(origin))
                    g = ouvrages[i][0]; px, py = nearest_points(g, origin)[0].coords[0]; lo, la = to_wgs(px, py)
                    eta, cible, nom, d, ie = t, [round(la, 5), round(lo, 5)], ouvrages[i][1], g.distance(origin) / 1000, info
        if eta:
            res["alertes"].append({"id": p["id"], "lat": p["lat"], "lon": p["lon"], "src": p["src"], "utc": p["utc"],
                "eta_h": eta, "niveau": "imminent" if eta <= 1 else "eleve" if eta <= 3 else "surveiller",
                "ouvrage": nom or "ouvrage RTE", "dist_km": round(d, 2), "cible": cible,
                "vent_kmh": round(ie["vent"]), "vent_depuis": round(ie["depuis"]), "ros_kmh": round(ie["ros"], 2),
                "hr": round(ie["rh"]), "cones": cones})
    res["alertes"].sort(key=lambda a: a["eta_h"])
    return res
