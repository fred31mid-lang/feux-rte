"""Recupere les points chauds (NASA FIRMS + Meteosat), calcule la distance aux ouvrages RTE."""
import os, json, csv, io, datetime as dt
import requests
from shapely.geometry import shape, box, Point, mapping
from shapely.ops import transform
from shapely.strtree import STRtree
from pyproj import Transformer

W, S, E, N = -2.2, 42.3, 4.9, 47.2      # zone Occitanie + Nouvelle-Aquitaine (rectangle englobant)
SEUIL_KM = 5
PUBLIER_MIN = 25                         # sans changement, on ne republie qu'au bout de ce delai (minutes) : limite la taille de l'historique Git
MTG_RETARD_MAX_MIN = 90                  # au-dela, Meteosat (un fichier toutes les 10 min) est signale en panne
SOURCES = ["VIIRS_SNPP_NRT", "VIIRS_NOAA20_NRT", "VIIRS_NOAA21_NRT", "MODIS_NRT"]
to_l93 = Transformer.from_crs(4326, 2154, always_xy=True).transform
zone = box(W, S, E, N)
from shapely.ops import unary_union
try:                                            # 20 departements traites (sans 16, 17, 30, 48, 79, 86)
    zone_poly = unary_union([shape(f["geometry"]) for f in json.load(open("data/zone_sw.geojson"))["features"]])
    zone_buf = zone_poly.buffer(0.01)           # ~1 km de tolerance (contours simplifies) ; aucun ouvrage hors des departements traites
except Exception as e:
    print("zone_sw.geojson absent ou illisible, pas de filtre par departement :", str(e)[:100]); zone_poly = zone_buf = None

to_wgs = Transformer.from_crs(2154, 4326, always_xy=True).transform
import shapely

def load_rte(src, dst):
    """Lit le fichier RTE, garde la zone, ecrit une version legere (avec descriptions) pour le site."""
    if not os.path.exists(src):
        print("Fichier absent :", src); return []
    raw = json.load(open(src, encoding="utf-8"))
    feats = raw["features"]
    print(src, ":", len(feats), "objets")
    keep, geoms, sans_geo = [], [], 0
    for f in feats:
        if not f or not f.get("geometry"):
            sans_geo += 1; continue
        g = shape(f["geometry"])
        if g.is_empty: continue
        if not g.intersects(zone): continue
        p = f.get("properties") or {}
        props = {}
        for k, v in p.items():
            if v in (None, "") or k == "dep": continue
            props[k] = v if isinstance(v, (int, float)) else str(v)[:80]
        name = props.get("nom") or props.get("tension_kv") or ""
        if zone_buf is None or g.intersects(zone_buf):
            light = shapely.set_precision(g.simplify(0.0003), 0.0001)
            if light.is_empty: light = g             # ouvrage de quelques metres : l'arrondi le ferait disparaitre de la carte
            keep.append({"type": "Feature", "properties": props, "geometry": mapping(light)})
            geoms.append((transform(to_l93, g), str(name)))
    json.dump({"type": "FeatureCollection", "features": keep}, open(dst, "w"), separators=(",", ":"))
    print(dst, ":", len(keep), "objets gardes dans la zone,", sans_geo, "sans geometrie")
    return geoms

ouvrages = load_rte("data/rte_lines.geojson", "data/rte_lines_sw.json") + \
           load_rte("data/rte_sites.geojson", "data/rte_sites_sw.json")
load_rte("data/rte_cables.geojson", "data/rte_cables_sw.json")   # liaisons souterraines : affichees, mais exclues des alarmes (resultat non utilise)
tree = STRtree([g for g, _ in ouvrages]) if ouvrages else None

SOURCES_OK = {}                                 # source -> True/False : la page signale les sources en panne (aucun message d'erreur publie : il contiendrait la cle)

def firms():
    """Detections NASA des 2 derniers jours. Si une source est en panne, on reprend ses dernieres detections connues
    (data/firms_cache.json, 48 h au plus) : les feux deja vus restent sur la carte. Renvoie (detections, cache a enregistrer)."""
    key, out = os.environ["FIRMS_MAP_KEY"], []
    try: cache = json.load(open("data/firms_cache.json", encoding="utf-8"))
    except Exception: cache = {}
    lim = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=48)).strftime("%Y-%m-%d%H%M")
    for s in SOURCES:
        url = f'{os.environ.get("FIRMS_BASE", "https://firms.modaps.eosdis.nasa.gov/api/area/csv")}/{key}/{s}/{W},{S},{E},{N}/2'
        try:
            r = requests.get(url, timeout=60); r.raise_for_status()
            if "latitude" not in r.text.split("\n", 1)[0]: raise RuntimeError("reponse inattendue (cle refusee ou service indisponible)")
            SOURCES_OK[s.split("_NRT")[0]] = True
        except Exception as e:
            SOURCES_OK[s.split("_NRT")[0]] = False
            print("FIRMS", s, "erreur", str(e).replace(key, "***"))
            cache[s] = [d for d in cache.get(s, []) if d["date"] + d["hhmm"] > lim]
            print("FIRMS", s, ":", len(cache[s]), "detections precedentes conservees")
            out += cache[s]; continue
        cache[s] = []
        for row in csv.DictReader(io.StringIO(r.text)):
            try:
                c = row["confidence"].strip().lower()
                if c == "l" or (c.isdigit() and int(c) < 30): continue   # filtre faible confiance
                cache[s].append({"lat": float(row["latitude"]), "lon": float(row["longitude"]),
                            "date": row["acq_date"], "hhmm": row["acq_time"].zfill(4),
                            "src": s.split("_NRT")[0], "frp": float(row.get("frp") or 0), "conf": c})
            except (KeyError, ValueError):
                continue
        out += cache[s]
    return out, cache

def meteosat():
    """Points chauds Meteosat MTG (LSA SAF, produit FRP-PIXEL) via le serveur HTTP LSA SAF.
    Identifiants : secrets LSA_USER / LSA_PASS. Memorise les fichiers deja lus dans data/mtg_cache.json."""
    import re, gzip
    from urllib.parse import urljoin
    SOURCES_OK["MTG"] = False                                  # passe a True seulement si tout s'est bien passe
    user, pwd = os.environ.get("LSA_USER"), os.environ.get("LSA_PASS")
    if not user or not pwd:
        print("MTG : LSA_USER / LSA_PASS absents, Meteosat ignore"); return [], None
    base = os.environ.get("LSA_BASE", "https://datalsasaf.lsasvcs.ipma.pt/PRODUCTS/MTG/MTFRPPixel/")
    cache_path = "data/mtg_cache.json"
    try: cache = json.load(open(cache_path))
    except Exception: cache = {"files": [], "dets": []}
    now = dt.datetime.now(dt.timezone.utc)
    ses = requests.Session(); ses.auth = (user, pwd)

    def ls(url):
        r = ses.get(url, timeout=60)
        if r.status_code in (401, 403): raise RuntimeError("identifiants LSA SAF refuses (HTTP %d)" % r.status_code)
        r.raise_for_status()
        out = []
        for h in re.findall(r'href="([^"?#]+)"', r.text):
            full = urljoin(url, h)
            if full.startswith(url) and full != url: out.append(full)
        return out

    def stamp(u):
        m = re.search(r"(20\d{10})", u.rsplit("/", 1)[-1])
        return dt.datetime.strptime(m.group(1), "%Y%m%d%H%M").replace(tzinfo=dt.timezone.utc) if m else None

    def find(url, depth=0):
        if depth > 6: return []
        ents = ls(url)
        dirs = sorted([e for e in ents if e.endswith("/")], reverse=True)
        files = [e for e in ents if not e.endswith("/")]
        csvs = [e for e in files if e.lower().endswith((".csv", ".csv.gz"))]
        if csvs: return csvs
        if not dirs: return files
        pref = [d for d in dirs if d.rstrip("/").rsplit("/", 1)[-1].upper() == "CSV"]
        if pref: return find(pref[0], depth + 1)
        out = []
        for d in dirs[:2]: out += find(d, depth + 1)      # le plus recent + le precedent (passage de minuit)
        return out

    def parse(text, ts):
        sep = ";" if text[:2000].count(";") > text[:2000].count(",") else ","
        rows = list(csv.DictReader(io.StringIO(text), delimiter=sep, skipinitialspace=True))
        if not rows: return []
        cols = {c.strip().lower(): c for c in rows[0]}
        pick = lambda *ks, bad=(): next((o for l, o in cols.items() if any(k in l for k in ks) and not any(b in l for b in bad)), None)
        clat, clon = pick("lat"), pick("lon")
        cfrp, cconf = pick("frp", bad=("unc", "err", "sigma", "std")), pick("conf")
        if not (clat and clon):
            print("MTG DIAGNOSTIC - colonnes du CSV :", list(cols)[:25]); raise RuntimeError("format de fichier MTG non reconnu")
        vals = []
        for r in rows:
            try: vals.append((float(r[clat]), float(r[clon]), float(r[cfrp]) if cfrp and r[cfrp] not in ("", None) else 0.0,
                              float(r[cconf]) if cconf and r[cconf] not in ("", None) else None))
            except (ValueError, KeyError): continue
        cs = [v[3] for v in vals if v[3] is not None]
        scale = 100 if cs and max(cs) <= 1 else 1                 # confiance 0-1 -> %
        seuil = 0 if (cs and max(cs) <= 5 and scale == 1) else 30  # echelle 1-5 : pas de filtre
        out = []
        for la, lo, frp, c in vals:
            if not (S <= la <= N and W <= lo <= E): continue
            if c is not None and c * scale < seuil: continue
            out.append({"lat": la, "lon": lo, "date": ts.strftime("%Y-%m-%d"), "hhmm": ts.strftime("%H%M"), "src": "MTG",
                        "frp": frp, "conf": "" if c is None else str(round(c * scale))})
        return out

    try:
        heures = 4 if cache["files"] else 6
        todo = []
        for u in find(base):
            ts = stamp(u)
            if ts and now - ts < dt.timedelta(hours=heures) and u.rsplit("/", 1)[-1] not in cache["files"]: todo.append((ts, u))
        todo = sorted(todo)[-60:]
        print("MTG :", len(todo), "nouveaux fichiers")
        for ts, u in todo:
            if not u.lower().endswith((".csv", ".csv.gz")):
                print("MTG : fichier ignore", u.rsplit("/", 1)[-1]); cache["files"].append(u.rsplit("/", 1)[-1]); continue
            try:
                r = ses.get(u, timeout=120); r.raise_for_status()
                txt = gzip.decompress(r.content).decode("utf-8", "replace") if u.lower().endswith(".gz") else r.text
                dets = parse(txt, ts)
            except Exception as e:                             # fichier non marque "lu" : il sera redemande a la prochaine execution
                print("MTG : echec", u.rsplit("/", 1)[-1], str(e)[:100]); continue
            for d in dets: cache["dets"].append({**d, "t": ts.isoformat()})
            cache["files"].append(u.rsplit("/", 1)[-1])
        dernier = max((t for t in map(stamp, cache["files"]) if t), default=None)
        SOURCES_OK["MTG"] = dernier is not None and now - dernier < dt.timedelta(minutes=MTG_RETARD_MAX_MIN)
        if not SOURCES_OK["MTG"]: print("MTG : aucun fichier recent, dernier =", dernier)
    except Exception as e:
        print("MTG erreur :", str(e)[:200])
    lim = (now - dt.timedelta(hours=48)).isoformat()
    cache["dets"] = [d for d in cache["dets"] if d["t"] > lim]
    cache["files"] = cache["files"][-3000:]
    print("MTG :", len(cache["dets"]), "detections sur 48 h")
    return [{k: v for k, v in d.items() if k != "t"} for d in cache["dets"]], cache

# regroupement : meme cellule (~2 km) et meme jour = un seul point chaud
cells = {}
dets_nasa, cache_nasa = firms()
dets_mtg, cache_mtg = meteosat()
for h in dets_nasa + dets_mtg:
    if zone_poly is not None and not zone_poly.contains(Point(h["lon"], h["lat"])): continue
    k = (round(h["lat"] * 50), round(h["lon"] * 50), h["date"])
    c = cells.setdefault(k, {**h, "srcs": set(), "obs": set()})
    c["srcs"].add(h["src"]); c["obs"].add((h["src"], h["hhmm"])); c["frp"] = max(c["frp"], h["frp"])
    if h["hhmm"] < c["hhmm"]: c["hhmm"] = h["hhmm"]     # heure de premiere detection
    c["der"] = max(c.get("der", ""), h["hhmm"])         # heure de derniere detection : c'est elle qui donne l'age du feu

def lendemain(k): return (k[0], k[1], (dt.date.fromisoformat(k[2]) + dt.timedelta(days=1)).isoformat())

def confirmation(k):
    """Recoupement : sources (satellites/capteurs) distinctes et nombre de passages dans la cellule et ses 8 voisines (meme jour, ~3 km).
    2 = recoupe (>= 2 sources differentes) ; 1 = persistant (>= 3 passages sur >= 30 min) ; 0 = detection isolee."""
    srcs, obs = set(), set()
    for di in (-1, 0, 1):
        for dj in (-1, 0, 1):
            n = cells.get((k[0] + di, k[1] + dj, k[2]))
            if n: srcs |= n["srcs"]; obs |= n["obs"]
    mins = sorted(int(t[:2]) * 60 + int(t[2:]) for _, t in obs)
    span = mins[-1] - mins[0] if mins else 0
    niveau = 2 if len(srcs) >= 2 else 1 if len(obs) >= 3 and span >= 30 else 0
    return sorted(srcs), len(obs), span, niveau

now = dt.datetime.now(dt.timezone.utc)
res = []
for k, h in cells.items():
    if lendemain(k) in cells: continue           # feu revu apres minuit (UTC) : seule la fiche du jour est gardee, pas de doublon
    pid = f"{k[0]}_{k[1]}_{k[2]}"
    d, near = None, ""
    if tree:
        p = transform(to_l93, Point(h["lon"], h["lat"]))
        i = int(tree.nearest(p)); d = round(ouvrages[i][0].distance(p) / 1000, 2); near = ouvrages[i][1]
    srcs, n_obs, span, niv = confirmation(k)
    res.append({"id": pid, "lat": h["lat"], "lon": h["lon"], "utc": f'{h["date"]} {h["hhmm"][:2]}:{h["hhmm"][2:]}', "der": f'{h["date"]} {h["der"][:2]}:{h["der"][2:]}',
                "src": "+".join(srcs), "confirm": niv, "n_obs": n_obs, "span_min": span, "frp": h["frp"], "conf": h["conf"],
                "dist_km": d, "ouvrage": near, "alerte": d is not None and d <= SEUIL_KM})
try:                                            # alertes previsionnelles (vent + propagation simplifiee)
    from forecast import prevoir
    prev = prevoir(res, ouvrages, tree, to_l93, to_wgs)
except Exception as e:
    print("Prevision : erreur", str(e)[:200]); prev = {"maj": now.isoformat(), "ok": False, "alertes": []}
print("Previsions :", len(prev["alertes"]), "alerte(s)", "" if prev.get("ok") else "(meteo indisponible)")
try:                                            # champ de vent (fleches de la carte), mis a jour toutes les 3 h environ
    if zone_poly is not None:
        from forecast import grille_vent
        grille_vent(zone_poly)
except Exception as e:
    print("Vent (grille) : erreur", str(e)[:200])
print("Sources :", SOURCES_OK)
hot = {"maj": now.isoformat(), "sources": SOURCES_OK, "points": res}

def lire(chemin):
    try: return json.load(open(chemin, encoding="utf-8"))
    except Exception: return {}

def rien_de_neuf():
    """Vrai si seule l'heure de mise a jour changerait et que la derniere publication est recente : on n'ecrit alors rien,
    donc le workflow n'enregistre rien. La page signale des donnees vieilles au-dela de 45 min : garder PUBLIER_MIN bien en dessous."""
    h0, f0 = lire("data/hotspots.json"), lire("data/forecast.json")
    try: age = (now - dt.datetime.fromisoformat(h0["maj"])).total_seconds() / 60
    except (KeyError, ValueError): return False
    return 0 <= age < PUBLIER_MIN and all(h0.get(k) == hot[k] for k in ("sources", "points")) and \
           all(f0.get(k) == prev.get(k) for k in ("ok", "alertes"))

if rien_de_neuf(): print("Rien de neuf depuis la derniere publication : fichiers inchanges")
else:
    json.dump(hot, open("data/hotspots.json", "w"), separators=(",", ":"))
    json.dump(prev, open("data/forecast.json", "w"), separators=(",", ":"))
    json.dump(cache_nasa, open("data/firms_cache.json", "w"), separators=(",", ":"))
    if cache_mtg is not None: json.dump(cache_mtg, open("data/mtg_cache.json", "w"), separators=(",", ":"))
print(len(res), "points chauds,", sum(r["alerte"] for r in res), "en alerte")
