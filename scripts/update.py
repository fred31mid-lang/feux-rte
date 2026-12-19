"""Recupere les points chauds (NASA FIRMS + Meteosat), calcule la distance aux ouvrages RTE."""
import os, json, csv, io, datetime as dt
import requests
from shapely.geometry import shape, box, Point, mapping
from shapely.ops import transform
from shapely.strtree import STRtree
from pyproj import Transformer

W, S, E, N = -2.2, 42.3, 4.9, 47.2      # zone Occitanie + Nouvelle-Aquitaine (rectangle englobant)
SEUIL_KM = 5
SOURCES = ["VIIRS_SNPP_NRT", "VIIRS_NOAA20_NRT", "VIIRS_NOAA21_NRT", "MODIS_NRT"]
to_l93 = Transformer.from_crs(4326, 2154, always_xy=True).transform
zone = box(W, S, E, N)

_diag = []

def find_geo(v):
    """Cherche une geometrie GeoJSON dans une valeur (dict, Feature ou texte JSON)."""
    if isinstance(v, str) and v.strip().startswith("{"):
        try: v = json.loads(v)
        except Exception: return None
    if isinstance(v, dict):
        if v.get("type") == "Feature": return v.get("geometry")
        if "coordinates" in v and "type" in v: return v
        if isinstance(v.get("geometry"), dict): return v["geometry"]
    return None

def to_feature(r):
    """Convertit un enregistrement d'export ODRE (formats varies) en Feature GeoJSON."""
    if not isinstance(r, dict): return None
    if r.get("type") == "Feature": return r
    flat = dict(r)
    for k in ("fields", "record", "properties"):
        if isinstance(r.get(k), dict): flat.update(r[k])
    geo = None
    for k, v in flat.items():                       # d'abord les champs nommes geo_shape / geometry
        if "shape" in k.lower() or k.lower() == "geometry":
            geo = find_geo(v)
            if geo: break
    if not geo:                                     # sinon n'importe quel champ contenant une geometrie
        for v in flat.values():
            geo = find_geo(v)
            if geo: break
    if not geo:                                     # sinon un simple point lat/lon
        for k, v in flat.items():
            if "point" not in k.lower() and k.lower() not in ("geo", "coordonnees"): continue
            try:
                if isinstance(v, dict) and "lon" in v: geo = {"type": "Point", "coordinates": [v["lon"], v["lat"]]}
                elif isinstance(v, (list, tuple)) and len(v) == 2: geo = {"type": "Point", "coordinates": [v[1], v[0]]}
                elif isinstance(v, str) and "," in v:
                    la, lo = v.split(",")[:2]; geo = {"type": "Point", "coordinates": [float(lo), float(la)]}
            except Exception: geo = None
            if geo: break
    if not geo and not _diag:
        _diag.append(1)
        print("DIAGNOSTIC - champs du 1er enregistrement :", list(flat.keys())[:30])
    props = {k: v for k, v in flat.items() if k not in ("geo_shape", "geometry") and not isinstance(v, (dict, list))}
    return {"type": "Feature", "properties": props, "geometry": geo}

to_wgs = Transformer.from_crs(2154, 4326, always_xy=True).transform
import shapely

def load_rte(src, dst):
    """Lit le fichier RTE, garde la zone, ecrit une version legere (avec descriptions) pour le site."""
    if not os.path.exists(src):
        print("Fichier absent :", src); return []
    raw = json.load(open(src, encoding="utf-8"))
    feats = raw["features"] if isinstance(raw, dict) else [to_feature(r) for r in raw]
    print(src, ":", len(feats), "objets")
    keep, geoms, sans_geo = [], [], 0
    for f in feats:
        if not f or not f.get("geometry"):
            sans_geo += 1; continue
        g = shape(f["geometry"])
        if g.is_empty: continue
        if abs(g.bounds[0]) > 1000:            # coordonnees en Lambert 93 -> WGS84
            g = transform(to_wgs, g)
        if not g.intersects(zone): continue
        p = f.get("properties") or {}
        props = {}
        for k, v in p.items():
            if v in (None, "") or k in ("geo_point_2d", "geo_shape"): continue
            props[k] = v if isinstance(v, (int, float)) else str(v)[:80]
        name = props.get("nom") or props.get("nom_poste") or props.get("tension") or props.get("tension_kv") or ""
        light = shapely.set_precision(g.simplify(0.0003), 0.0001)
        keep.append({"type": "Feature", "properties": props, "geometry": mapping(light)})
        geoms.append((transform(to_l93, g), str(name)))
    json.dump({"type": "FeatureCollection", "features": keep}, open(dst, "w"), separators=(",", ":"))
    print(dst, ":", len(keep), "objets gardes dans la zone,", sans_geo, "sans geometrie")
    return geoms

ouvrages = load_rte("data/rte_lines.geojson", "data/rte_lines_sw.json") + \
           load_rte("data/rte_sites.geojson", "data/rte_sites_sw.json")
tree = STRtree([g for g, _ in ouvrages]) if ouvrages else None

def firms():
    key, out = os.environ["FIRMS_MAP_KEY"], []
    for s in SOURCES:
        url = f"https://firms.modaps.eosdis.nasa.gov/api/area/csv/{key}/{s}/{W},{S},{E},{N}/2"
        try:
            r = requests.get(url, timeout=60); r.raise_for_status()
        except Exception as e:
            print("FIRMS", s, "erreur", e); continue
        for row in csv.DictReader(io.StringIO(r.text)):
            try:
                c = row["confidence"].strip().lower()
                if c == "l" or (c.isdigit() and int(c) < 30): continue   # filtre faible confiance
                out.append({"lat": float(row["latitude"]), "lon": float(row["longitude"]),
                            "date": row["acq_date"], "hhmm": row["acq_time"].zfill(4),
                            "src": s.split("_NRT")[0], "frp": float(row.get("frp") or 0), "conf": c})
            except (KeyError, ValueError):
                continue
    return out

def meteosat():
    """MTG FRP-PIXEL (LSA SAF) : a completer une fois la methode d'acces confirmee. Doit renvoyer
    des dicts {lat, lon, date 'YYYY-MM-DD', hhmm 'HHMM', src 'MTG', frp, conf}."""
    return []

# regroupement : meme cellule (~2 km) et meme jour = un seul point chaud
cells = {}
for h in firms() + meteosat():
    k = (round(h["lat"] * 50), round(h["lon"] * 50), h["date"])
    c = cells.setdefault(k, {**h, "srcs": set()})
    c["srcs"].add(h["src"]); c["frp"] = max(c["frp"], h["frp"])
    if h["hhmm"] > c["hhmm"]: c["hhmm"] = h["hhmm"]

seen = json.load(open("data/seen.json"))
now = dt.datetime.now(dt.timezone.utc)
res = []
for k, h in cells.items():
    pid = f"{k[0]}_{k[1]}_{k[2]}"
    seen.setdefault(pid, now.isoformat())
    d, near = None, ""
    if tree:
        p = transform(to_l93, Point(h["lon"], h["lat"]))
        i = int(tree.nearest(p)); d = round(ouvrages[i][0].distance(p) / 1000, 2); near = ouvrages[i][1]
    res.append({"id": pid, "lat": h["lat"], "lon": h["lon"], "utc": f'{h["date"]} {h["hhmm"][:2]}:{h["hhmm"][2:]}',
                "src": "+".join(sorted(h["srcs"])), "frp": h["frp"], "conf": h["conf"],
                "dist_km": d, "ouvrage": near, "alerte": d is not None and d <= SEUIL_KM,
                "first_seen": seen[pid]})
cut = (now - dt.timedelta(days=3)).isoformat()
seen = {k: v for k, v in seen.items() if v > cut}
json.dump(seen, open("data/seen.json", "w"))
json.dump({"maj": now.isoformat(), "points": res}, open("data/hotspots.json", "w"), separators=(",", ":"))
print(len(res), "points chauds,", sum(r["alerte"] for r in res), "en alerte")
