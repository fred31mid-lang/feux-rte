"""Alertes previsionnelles : propagation SIMPLIFIEE (ellipse de vent) des points chauds vers les ouvrages RTE.
Modele indicatif : vent, humidite et type de vegetation dominant. Ni relief, ni sautes de feu, ni moyens de lutte."""
import math, json, os, time, datetime as dt, requests
import numpy as np
import shapely, shapely.affinity
from shapely.geometry import Point, Polygon
from shapely.ops import nearest_points
from reseau import to_l93, to_wgs, projeter, km

HORIZON_H = 6          # heures de prevision
DIST_MAX_KM = 25       # seuls les points a moins de 25 km d'un ouvrage sont evalues
ROS_K = 0.045          # vitesse de tete de feu (km/h) = ROS_K x vent a 10 m (km/h) x secheresse. Reglage de decembre 2026 : incendies de l'ete 2026 sauf Saumos (voir README)
ROS_MIN, ROS_MAX = 0.25, 5.0                                                         # km/h
PASSE_H = 17           # heures de vent passe demandees : la prevision part de l'heure de l'image (16 h au plus, voir feux.ACTIF_H)
MTG_SILENCE_H = 3
ANGLE = 15             # incertitude sur la direction du vent (degres)
INCERT_KM = {"VIIRS": 0.4, "MODIS": 1.0, "MTG": 1.5}   # incertitude de position du satellite

# vegetation : un seul coefficient de vitesse par feu, d'apres la moyenne des types sous le vent. Reglage et controles de decembre 2026 : voir README
VEG_TYPES = ("hors forêt", "pins et conifères", "feuillus", "landes ou garrigue", "coupes et jeunes plantations")      # ordre de vegetation.py
VEG_POIDS = (0.4, 1.4, 0.7, 1.0, 1.4)
VEG_MIN, VEG_MAX = 0.7, 1.35                         # ralentissement volontairement limite : peu de feux observes en terrain agricole

ATTENTES = (5, 15)     # secondes d'attente avant chaque nouvel essai quand le service meteo refuse ou ne repond pas
VENT_GARDE_MIN = 60    # service meteo injoignable : le dernier vent recu sert encore pendant 60 min
VENT_GARDE_KM = 15     # ... pour les feux situes a moins de 15 km d'un point deja connu

def _fill(lst, default):
    out, last = [], next((v for v in lst or [] if v is not None), default)       # trou au debut : premiere valeur connue
    for v in lst or []:
        last = last if v is None else v
        out.append(last)
    return out

def fetch_vent(points, heures=None, passe=0):
    """points : [(lat, lon)]. Renvoie [{'v':[km/h], 'd':[deg], 'rh':[%]}] ("t" = heure UTC de la premiere valeur) ou None. passe = heures ecoulees ajoutees au debut.
    "src" = "mf" (modeles Meteo-France) ou "secours" (service general d'Open-Meteo, autres modeles possibles, si le premier ne repond pas)."""
    out = []
    for i in range(0, len(points), 50):
        ch = points[i:i + 50]
        params = {"latitude": ",".join(f"{a:.4f}" for a, _ in ch), "longitude": ",".join(f"{b:.4f}" for _, b in ch),
                  "hourly": "wind_speed_10m,wind_direction_10m,wind_gusts_10m,relative_humidity_2m",
                  "wind_speed_unit": "kmh", "timezone": "UTC", "forecast_hours": heures or HORIZON_H + 1}
        if passe: params["past_hours"] = passe
        j = None
        for attente in (0, *ATTENTES):
            if attente: time.sleep(attente)
            for src, url in (("mf", "https://api.open-meteo.com/v1/meteofrance"), ("secours", "https://api.open-meteo.com/v1/forecast")):
                try:
                    r = requests.get(url, params=params, timeout=30)
                    if r.status_code == 429: raise RuntimeError("quota depasse : " + r.text[:150])
                    r.raise_for_status(); j = r.json(); j = j if isinstance(j, list) else [j]; break
                except Exception as e: print("Vent", url.rsplit("/", 1)[-1], "erreur :", str(e)[:190])
            if j is not None: break
        if j is None: return None
        for x in j:
            h = x["hourly"]
            out.append({"v": _fill(h["wind_speed_10m"], 10.0), "d": _fill(h["wind_direction_10m"], 270.0),
                        "rh": _fill(h["relative_humidity_2m"], 50.0), "g": _fill(h.get("wind_gusts_10m"), 0.0),
                        "t": (h.get("time") or [None])[0], "src": src})
    return out

def vent_ou_memoire(points, fetch, memoire, now):
    """Vent de chaque point : (liste, None), ou en cas de panne (dernier vent connu, son heure de releve) avec None pour les points trop eloignes.
    memoire = {"maj", "points"} (vent_feux.json), mise a jour ici. Au-dela de VENT_GARDE_MIN : (None, None)."""
    vents = fetch(points)
    if vents is not None and len(vents) == len(points):
        memoire.clear(); memoire.update({"maj": now.isoformat(), "points": [{"la": la, "lo": lo, "w": w} for (la, lo), w in zip(points, vents) if w.get("t")]}); return vents, None
    try: age = (now - dt.datetime.fromisoformat(memoire["maj"])).total_seconds() / 60; connus = memoire["points"]
    except (KeyError, TypeError, ValueError): return None, None
    if not 0 <= age <= VENT_GARDE_MIN: return None, None
    out = []
    for pt in points:
        c = min(connus, key=lambda c: km(pt, (c["la"], c["lo"])), default=None); out.append(c["w"] if c and km(pt, (c["la"], c["lo"])) <= VENT_GARDE_KM else None)
    if not any(out): return None, None
    print(f"Vent (previsions) : service indisponible, vent recu il y a {age:.0f} min reutilise pour", sum(w is not None for w in out), "feu(x) sur", len(out)); return out, memoire["maj"]

def source_vent(vents):
    """"secours" des qu'une partie des points en vient ; None si la source n'est pas connue (vent simule ou rejoue)."""
    s = {w.get("src") for w in vents}; return "secours" if "secours" in s else "mf" if s == {"mf"} else None

def _heure(s): return dt.datetime.strptime(s, "%Y-%m-%d %H:%M").replace(tzinfo=dt.timezone.utc) if s else None

def lb(v):                                   # rapport longueur/largeur (Alexander 1985, vent a mi-flamme ~40 % du vent 10 m)
    u = v * 0.621 * 0.4
    return min(6.0, max(1.0, 0.936 * math.exp(0.2566 * u) + 0.461 * math.exp(-0.1548 * u) - 0.397))

def seche(rh):
    return 1.4 if rh < 30 else 1.0 if rh < 50 else 0.6 if rh < 70 else 0.3

def ellipse(beta, head, L):
    """Zone atteinte depuis un foyer place a l'origine (0, 0)."""
    hb = (L + math.sqrt(L * L - 1)) / (L - math.sqrt(L * L - 1))
    back = head / hb; a = (head + back) / 2; b = a / L; c = (head - back) / 2
    be = math.radians(beta); s, co = math.sin(be), math.cos(be); pts = []
    for k in range(0, 360, 10):
        ph = math.radians(k); u = c + a * math.cos(ph); v = b * math.sin(ph)
        pts.append((u * s + v * co, u * co - v * s))
    return Polygon(pts)

def heures_vent(w, now):
    """Fonction instant -> (vent, direction, humidite) ; w["t"] est l'heure de la premiere valeur (a defaut : l'heure courante)."""
    t0 = dt.datetime.fromisoformat(w["t"]).replace(tzinfo=dt.timezone.utc) if w.get("t") else now.replace(minute=0, second=0, microsecond=0)
    def f(t):
        k = max(0, min(len(w["v"]) - 1, int((t - t0).total_seconds() // 3600))); return w["v"][k], w["d"][k], w["rh"][k]
    return f

_VEG = {}
def carte_vegetation(chemin="data/vegetation.npz"):
    """(parts, x du bord ouest, y du bord nord, pas) ou None si la carte n'existe pas : la vitesse n'est alors pas corrigee."""
    if chemin not in _VEG:
        try:
            with np.load(chemin) as z: _VEG[chemin] = (z["parts"], *(int(v) for v in z["origine"]), int(z["pas"]))
        except Exception as e:
            print("Vegetation : carte absente ou illisible, vitesses non corrigees", "" if not os.path.exists(chemin) else str(e)[:100]); _VEG[chemin] = None
    return _VEG[chemin]

def vegetation(lots, vent, now, carte):
    """(coefficient de vitesse, type dominant, sa part en %) : vegetation de la zone que le feu atteindrait en HORIZON_H heures sans correction, moyenne sur ses foyers.
    Carres inconnus (mer, etranger, hors carte) ignores ; (1, None, None) si tout est inconnu."""
    if carte is None: return 1.0, None, None
    parts, o, n, pas = carte; lus = []
    for (t, _), xs in lots.items():
        g, _ = avancer(None, 0, vent, t, now + dt.timedelta(hours=HORIZON_H)); x0, y0, x1, y1 = g.bounds
        gx, gy = np.meshgrid(np.linspace(x0, x1, 9), np.linspace(y0, y1, 9)); dans = shapely.contains_xy(g, gx, gy)
        for x, y in xs:
            i, j = ((n - y - gy[dans]) // pas).astype(int), ((gx[dans] + x - o) // pas).astype(int); ok = (i >= 0) & (j >= 0) & (i < parts.shape[0]) & (j < parts.shape[1])
            p = parts[i[ok], j[ok]]; p = p[p[:, 0] != 255]
            if len(p): lus.append(p.mean(0))
    if not lus: return 1.0, None, None
    m = np.mean(lus, 0); k = int(m.argmax()); return round(float(np.clip(m @ VEG_POIDS / m.sum(), VEG_MIN, VEG_MAX)), 2), VEG_TYPES[k], round(float(100 * m[k] / m.sum()))

def avancer(forme, longueur, vent, debut, fin, coef=1.0):
    """Agrandit la zone de debut a fin, heure par heure, en suivant le vent de chaque heure (il peut tourner)."""
    while debut < fin:
        suite = min(fin, debut.replace(minute=0, second=0, microsecond=0) + dt.timedelta(hours=1)); h = (suite - debut).total_seconds() / 3600
        v, d, rh = vent(debut); tete = vitesse(v, rh) * coef * h
        pas = shapely.union_all([ellipse((d + 180) % 360 + da, tete * 1000, lb(v)) for da in (-ANGLE, 0, ANGLE)]).convex_hull
        if forme is None: forme = pas
        else:                                                  # somme de Minkowski de deux formes convexes
            a, b = shapely.get_coordinates(forme)[:-1], shapely.get_coordinates(pas)[:-1]
            forme = shapely.multipoints((a[:, None, :] + b[None, :, :]).reshape(-1, 2)).convex_hull.simplify(20)
        longueur += tete; debut = suite
    return forme, longueur

def vitesse(v, rh): return min(ROS_MAX, max(ROS_MIN, ROS_K * v * seche(rh)))

def depart(foyer, vu_mtg, image_mtg):
    """Heure a partir de laquelle le feu progresse depuis ce foyer.
    - Feu vu par la NASA seule (un passage toutes les ~12 h) : l'heure de l'image, meme ancienne ; on ne sait rien de plus recent.
    - Feu que Meteosat suit (une image toutes les 10 min) : sa derniere observation situe le feu. Les foyers plus anciens qu'il ne voit plus
      ne sont donc pas prolonges avant cette heure-la, sinon la zone serait beaucoup trop grande.
    - Si Meteosat a cesse de voir ce feu alors que ses images arrivent toujours, il a faibli ou un nuage le cache : MTG_SILENCE_H heures au plus."""
    t = foyer
    if vu_mtg:
        t = max(t, vu_mtg)
        if image_mtg: t = max(t, image_mtg - dt.timedelta(hours=MTG_SILENCE_H))
    return t

APPROCHE_MAX_KM = 5    # on conserve, pour chaque heure, la distance prevue entre la zone d'atteinte et l'ouvrage le plus proche (jusqu'a 5 km)
FOYERS_MAX = 150       # grand incendie : nombre de foyers (cellules) pris en compte, les plus recents d'abord

def prevoir(feux, ouvrages, tree, fetch=None, now=None, image_mtg=None, detail=None, memoire=None):
    """Une prevision par feu : la zone d'atteinte part de TOUS ses foyers actifs, chacun depuis l'heure de son image (voir depart).
    image_mtg = heure de la derniere image Meteosat recue, None s'il est en panne.
    detail (facultatif) = dictionnaire a remplir pour analyse.py : {id: {"vent": (vitesse, direction, humidite) actuels, "zones": {heure: zone en Lambert 93}}}.
    memoire (facultatif) = dernier vent recu, voir vent_ou_memoire. "vent_maj" : heure du vent s'il a fallu reprendre un ancien releve ; "sans_vent" : feux restes sans prevision."""
    now = now or dt.datetime.now(dt.timezone.utc); fetch = fetch or (lambda p: fetch_vent(p, HORIZON_H + 2, PASSE_H))
    res = {"maj": now.isoformat(), "ok": True, "alertes": []}
    cand = [f for f in feux if f.get("dist_km") is not None and f["dist_km"] <= DIST_MAX_KM and f.get("pts")]
    if not cand or tree is None: return res
    vents, releve = vent_ou_memoire([(f["lat"], f["lon"]) for f in cand], fetch, {} if memoire is None else memoire, now)
    if vents is None: res["ok"] = False; return res
    if releve:
        res.update({"vent_maj": releve, "sans_vent": sum(w is None for w in vents)})
        cand, vents = map(list, zip(*((f, w) for f, w in zip(cand, vents) if w)))
    res["vent_src"] = source_vent(vents)
    if vents[0].get("t"):                                      # controle : le service meteo a-t-il bien renvoye les heures ecoulees ?
        recu = (now - dt.datetime.fromisoformat(vents[0]["t"]).replace(tzinfo=dt.timezone.utc)).total_seconds() / 3600
        print(f"Vent (previsions) : {recu:.0f} h ecoulees recues, {len(vents[0]['v'])} valeurs", "" if recu >= PASSE_H - 1 else "- INSUFFISANT, premiere valeur prolongee")
    for f, w in zip(cand, vents):
        vent, lots, vu = heures_vent(w, now), {}, _heure(f.get("mtg"))
        for p in f["pts"][:FOYERS_MAX]:                       # foyers groupes par heure de depart et precision du satellite
            src = p[4] if len(p) > 4 else f["src"].split("+")[0]
            lots.setdefault((min(now, depart(_heure(p[2]), vu, image_mtg)), INCERT_KM.get(src.split("_")[0], 1.0)), []).append(to_l93(p[1], p[0]))
        recs, cones, atteints, multi = [], {}, {}, shapely.multipoints([x for l in lots.values() for x in l])
        coef, veg, part = vegetation(lots, vent, now, carte_vegetation())
        formes = {k: avancer(None, 0, vent, k[0], now, coef) for k in lots}
        def zone():
            z = []
            for (_, u0), xs in lots.items():
                g, l = formes[(_, u0)]; marge = (u0 + 0.1 * l) * 1000
                base = Point(0, 0).buffer(marge) if g is None else g.buffer(marge, quad_segs=4).simplify(30)
                z += [shapely.affinity.translate(base, x, y) for x, y in xs]
            return shapely.union_all(z)
        if detail is not None: detail[f["id"]] = {"vent": vent(now), "zones": {}}
        zone0 = zone()                                         # zone que le feu a deja pu atteindre a l'heure du calcul
        for t in range(1, HORIZON_H + 1):
            formes = {k: avancer(*formes[k], vent, now + dt.timedelta(hours=t - 1), now + dt.timedelta(hours=t), coef) for k in lots}
            poly = zone()
            if detail is not None: detail[f["id"]]["zones"][t] = poly
            hv = [vent(now + dt.timedelta(hours=i)) for i in range(t)]
            sx, sy = (sum(v * g(math.radians(d + 180)) for v, d, _ in hv) for g in (math.sin, math.cos))
            info = {"vent": sum(x[0] for x in hv) / t, "depuis": (math.degrees(math.atan2(sx, sy)) + 180) % 360, "rh": sum(x[2] for x in hv) / t, "ros": coef * sum(vitesse(x[0], x[2]) for x in hv) / t}
            contour = max(poly.geoms, key=lambda g: g.area) if poly.geom_type == "MultiPolygon" else poly
            if poly.geom_type == "MultiPolygon" and contour.area < 0.8 * poly.area: contour = poly.convex_hull
            ring = projeter(to_wgs, contour.simplify(100)).exterior.coords
            cones[str(t)] = [[round(a, 4), round(b, 4)] for a, b in ring]
            rec = {"h": t, "d": None, "v": round(info["vent"]), "w": round(info["depuis"]), "r": round(info["ros"], 2), "hr": round(info["rh"])}
            idx = tree.query(poly, predicate="dwithin", distance=APPROCHE_MAX_KM * 1000)
            if len(idx):                                  # a distance comparable (meme kilometre), la plus haute tension d'abord
                dist, _, i = min((round(ouvrages[int(i)][0].distance(poly) / 1000, 2), -ouvrages[int(i)][2], int(i)) for i in idx)
                i = min((int(k) for k in idx if ouvrages[int(k)][0].distance(poly) / 1000 <= dist + 0.01), key=lambda k: -ouvrages[k][2])
                px, py = nearest_points(ouvrages[i][0], poly)[0].coords[0]; lo, la = to_wgs(px, py)
                for k in map(int, idx):                   # tous les ouvrages atteints, avec la 1re heure : un grand feu deja proche d'une ligne peut en menacer d'autres
                    cle = (ouvrages[k][1], ouvrages[k][2])
                    if (cle not in atteints or atteints[cle]["h"] == t) and ouvrages[k][0].intersects(poly):
                        d0 = round(ouvrages[k][0].distance(multi) / 1000, 2)
                        if cle in atteints and atteints[cle]["d0"] <= d0: continue
                        q = nearest_points(ouvrages[k][0], multi)[0]; qo, qa = to_wgs(q.x, q.y)
                        atteints[cle] = {"o": cle[0], "kv": cle[1], "h": t, "d0": d0, "c": [round(qa, 5), round(qo, 5)], "deja": bool(ouvrages[k][0].intersects(zone0))}
                rec.update({"d": dist, "o": ouvrages[i][1], "kv": ouvrages[i][2], "c": [round(la, 5), round(lo, 5)], "deja": bool(dist == 0 and ouvrages[i][0].intersects(zone0))})
            recs.append(rec)
        if any(r["d"] is not None for r in recs):
            res["alertes"].append({"id": f["id"], "lat": f["lat"], "lon": f["lon"], "src": f["src"], "utc": f["utc"], "approche": recs, "cones": cones, "veg": {"c": coef, "t": veg, "p": part},
                                   "depart": [min(k[0] for k in lots).isoformat(), max(k[0] for k in lots).isoformat()],
                                   "atteints": sorted(atteints.values(), key=lambda x: (x["h"], -x["kv"], x["d0"]))[:12]})
    return res


# ---------- champ de vent pour les fleches de la carte ----------
PAS_GRILLE = 0.25      # degres (~28 km nord-sud, ~20 km est-ouest)
NH_GRILLE = 13         # heures conservees : la page choisit elle-meme "actuel", "+3 h", "+6 h" selon l'heure qu'il est

def points_grille(zone, pas=PAS_GRILLE):
    """Points d'une grille reguliere situes dans la zone surveillee (+ petite marge)."""
    zb = zone.buffer(0.15); o, s, e, n = (round(v / pas) for v in zb.bounds)
    return [(round(j * pas, 2), round(i * pas, 2)) for i in range(o - 1, e + 2) for j in range(s - 1, n + 2) if zb.contains(Point(i * pas, j * pas))]

def grille_vent(zone, chemin="data/vent.json", fetch=fetch_vent, now=None, max_age_min=170):
    """Ecrit data/vent.json (13 heures de prevision). Redemande au plus toutes les ~3 h pour menager le service gratuit."""
    now = now or dt.datetime.now(dt.timezone.utc)
    try:
        ancien = json.load(open(chemin, encoding="utf-8"))
        age = (now - dt.datetime.fromisoformat(ancien["maj"])).total_seconds() / 60
        if age < max_age_min and ancien.get("nh") == NH_GRILLE and ancien.get("pas") == PAS_GRILLE:
            print(f"Vent (grille) : fichier recent ({age:.0f} min), pas de nouvelle requete"); return ancien
    except Exception: pass
    pts = points_grille(zone)
    vents = fetch(pts, NH_GRILLE)
    if not vents or len(vents) != len(pts):
        print("Vent (grille) : meteo indisponible, fichier precedent conserve"); return None
    out = {"maj": now.isoformat(), "t0": vents[0].get("t"), "pas": PAS_GRILLE, "nh": NH_GRILLE, "src": source_vent(vents), "points": []}
    for (la, lo), w in zip(pts, vents):
        g = w.get("g") or w["v"]
        out["points"].append({"lat": la, "lon": lo, "v": [round(x) for x in w["v"][:NH_GRILLE]],
                              "d": [round(x) for x in w["d"][:NH_GRILLE]], "g": [round(x) for x in g[:NH_GRILLE]]})
    json.dump(out, open(chemin, "w", encoding="utf-8"), separators=(",", ":"))
    print("Vent (grille) :", len(pts), "points,", NH_GRILLE, "heures, source :", out["src"]); return out
