"""Analyse de chaque feu actif : contour et surface, vitesse d'approche, troncons exposes, fumee sur les ouvrages.
Aucune lecture reseau. Ordres de grandeur tires des images satellite : ils n'ont pas la precision d'un releve de terrain."""
import re, json, glob, math, datetime as dt
import shapely, shapely.affinity
from shapely.strtree import STRtree
from feux import texte, lire_t
from reseau import to_l93, to_wgs

FAMILLE = lambda src: src.split("_")[0]                 # VIIRS_SNPP, VIIRS_NOAA20... -> VIIRS
PRECISION_KM = {"VIIRS": 0.4, "MODIS": 1.0, "MTG": 1.5}
# --- contour et surface : verifies sur juillet 2026 (Saumos 37 800 ha pour 39 800 officiels, Biscarrosse 4 700 pour 3 600)
DEMI_PIXEL = {"VIIRS": 190, "MODIS": 500, "MTG": 1500}  # metres
FERMETURE = 800                                         # comble les trous de moins de 1,6 km entre deux pixels brules
GRILLE = 100                                            # positions memorisees a 100 m pres
# --- approche
PASSAGE_MIN = 150                                       # les satellites NASA passent groupes, deux fois par jour : images a moins de 2 h 30 = un seul passage
FENETRE_H = {"NASA": 15, "MTG": 6}                      # tendance : entre les deux derniers passages NASA, ou sur 6 h de Meteosat
# --- fumee
FUMEE_KM, FUMEE_MIN_KM, FUMEE_DENSE_KM = 15, 2, 2       # longueur : distance parcourue par le vent en 1 h, entre 2 et 15 km ; dense : 2 premiers km
FUMEE_ANGLE = 15                                        # demi-ouverture du panache (degres)
FUMEE_RECENT_H = 3                                      # foyers pris en compte : ceux des 3 h precedant la derniere image
VENT_CALME = 5                                          # km/h : au-dessous, pas de direction fiable
OUVRAGES_MAX = 12

points_l93 = lambda dets: [to_l93(d["lon"], d["lat"]) for d in dets]
anneau = lambda xy: [[round(la, 4), round(lo, 4)] for lo, la in (to_wgs(x, y) for x, y in xy)]

def polygones(g): return [p for p in getattr(g, "geoms", [g]) if p.geom_type == "Polygon" and not p.is_empty]
def contours(g, tol):
    """Polygone(s) Lambert 93 -> [[anneau exterieur, trou, ...], ...] en [lat, lon], comme l'attend Leaflet."""
    return [[anneau(r.coords) for r in (p.exterior, *p.interiors) if shapely.Polygon(r).area > 1e5 or r is p.exterior] for p in polygones(g.simplify(tol))]

def passages(obs, ecart_min):
    """Regroupe des (instant, valeur) en paquets d'une duree maximale ecart_min : [(dernier instant, valeurs)]."""
    out = []
    for t, v in sorted(obs, key=lambda o: o[0]):
        if out and (t - out[-1][0]).total_seconds() / 60 <= ecart_min: out[-1][1] = t; out[-1][2].append(v)
        else: out.append([t, t, [v]])
    return [(b, v) for _, b, v in out]

# ---------- contour et surface ----------
def surface(obs, memoire):
    """memoire = {"x_y": "premiere detection"} (cases de 100 m vues par VIIRS), completee ici : un feu de plus de 3 jours garde ainsi toute sa surface.
    Sans image VIIRS, le contour est montre mais aucune surface n'est annoncee : un pixel Meteosat couvre plusieurs centaines d'hectares."""
    for t, d in obs:
        if FAMILLE(d["src"]) != "VIIRS": continue
        x, y = to_l93(d["lon"], d["lat"]); c = f"{round(x / GRILLE)}_{round(y / GRILLE)}"
        memoire[c] = min(memoire.get(c, "9"), texte(t))
    if not memoire:
        fam = "MODIS" if any(FAMILLE(d["src"]) == "MODIS" for _, d in obs) else "MTG"
        g = shapely.multipoints(sorted(set(points_l93([d for _, d in obs if FAMILLE(d["src"]) == fam])))).buffer(DEMI_PIXEL[fam], quad_segs=4)
        return g, {"src": fam, "contour": contours(g, 50)}
    r, evol, zone = DEMI_PIXEL["VIIRS"], [], None
    for t, cases in passages([(lire_t(t), c) for c, t in memoire.items()], PASSAGE_MIN):
        neuf = shapely.multipoints([[int(v) * GRILLE for v in c.split("_")] for c in cases]).buffer(r + FERMETURE, quad_segs=3)
        zone = neuf if zone is None else zone.union(neuf); g = zone.buffer(-FERMETURE, quad_segs=3)
        evol.append([texte(t), round(g.area / 1e4)])
    return g, {"src": "VIIRS", "ha": evol[-1][1], "peu": len(memoire) <= 3, "vu": texte(max(t for t, d in obs if FAMILLE(d["src"]) == "VIIRS")) if any(FAMILLE(d["src"]) == "VIIRS" for _, d in obs) else evol[-1][0],
               "evol": evol[-40:], "contour": contours(g, 60)}

# ---------- vitesse d'approche ----------
def pente(pts):
    """Moindres carres : (km/h, variation en km sur la periode)."""
    h = [(t - pts[0][0]).total_seconds() / 3600 for t, _ in pts]; mh, md = sum(h) / len(h), sum(d for _, d in pts) / len(pts)
    p = sum((a - mh) * (d - md) for a, (_, d) in zip(h, pts)) / sum((a - mh) ** 2 for a in h); return p, p * h[-1]

def approche(obs, geom):
    """Distance feu-ouvrage a chaque passage de satellite, et tendance. On ne melange pas NASA et Meteosat : leurs positions n'ont pas la meme precision.
    Une variation plus petite que la precision du satellite n'est pas un mouvement : "stable"."""
    dist = shapely.distance(shapely.points(points_l93([d for _, d in obs])), geom) / 1000
    series = {"NASA": [], "MTG": []}
    for (t, d), km in zip(obs, dist): series["MTG" if d["src"] == "MTG" else "NASA"].append((t, (float(km), FAMILLE(d["src"]))))
    lignes, tend = [], []
    for fam, l in series.items():
        if fam == "MTG":                                    # une valeur par demi-heure (3 images)
            demi = {}
            for t, v in l: demi.setdefault(t.replace(minute=t.minute // 30 * 30), []).append(v)
            pas = sorted(demi.items())
        else: pas = passages(l, PASSAGE_MIN)
        if not pas: continue
        pts = [(t, min(v)[0]) for t, v in pas]; lignes += [[texte(t), round(d, 2), fam] for t, d in pts]
        rec = [(i, p) for i, p in enumerate(pts) if pts[-1][0] - p[0] <= dt.timedelta(hours=FENETRE_H[fam])]
        if len(rec) >= (4 if fam == "MTG" else 2):
            prec = max(PRECISION_KM[min(pas[i][1])[1]] for i, _ in rec); v, var = pente([p for _, p in rec])
            tend.append((pts[-1][0], fam, {"etat": "stable" if abs(var) < prec else "approche" if v < 0 else "eloigne", "v": round(abs(v), 2), "sur_h": round((rec[-1][1][0] - rec[0][1][0]).total_seconds() / 3600, 1), "fam": fam}))
    der = max(t for t, _ in obs); lignes.sort()
    tend.sort(key=lambda x: (x[0] >= der - dt.timedelta(hours=3), x[1] == "NASA", x[0]), reverse=True)      # le plus recent ; a 3 h pres, la NASA, plus precise
    return {"serie": lignes[-90:], **(tend[0][2] if tend else {"etat": None})}

# ---------- troncons exposes ----------
def charger_pylones(dossier="data/pylones"):
    """(index spatial, numeros) de tous les pylones connus ; environ un sur quatre porte un numero dans OpenStreetMap."""
    p = [q for f in glob.glob(f"{dossier}/*.json") for q in json.load(open(f, encoding="utf-8"))]
    if not p: return None
    x, y = to_l93([q[1] for q in p], [q[0] for q in p]); return STRtree(shapely.points(x, y)), [str(q[2] or "") for q in p]

def numeros(refs):
    """["45", "46", "47", "52"] -> "45 à 47, 52"."""
    refs = {r for r in refs if any(c.isdigit() for c in r)}                                       # un nom sans chiffre n'est pas un numero
    ent = sorted(int(r) for r in refs if r.isdigit()); autres = sorted((r for r in refs if not r.isdigit()), key=lambda r: ([int(x) for x in re.findall(r"\d+", r)], r))
    out, i = [], 0
    while i < len(ent):
        j = i
        while j + 1 < len(ent) and ent[j + 1] == ent[j] + 1: j += 1
        out.append(str(ent[i]) if i == j else f"{ent[i]} à {ent[j]}" if j > i + 1 else f"{ent[i]}, {ent[j]}"); i = j + 1
    out += autres; return ", ".join(out[:10]) + (f"… ({len(out) - 10} de plus)" if len(out) > 10 else "")

def troncons(zones, ouvrages, tree, pylones):
    """zones = {"obs": contour observe, "2": zone prevue a 2 h, "4": ..., "6": ...}. Longueur de ligne et pylones dans chaque zone (lignes aeriennes seulement)."""
    out = {}
    for cle, z in zones.items():
        par_nom = {}
        for i in tree.query(z, predicate="intersects"):
            g, n, kv = ouvrages[int(i)]
            if "LineString" in g.geom_type: par_nom.setdefault((n, kv), []).append(g)
        for (n, kv), gs in par_nom.items():
            part = shapely.union_all(gs).intersection(z)
            if part.length < 50: continue
            r = {"km": round(part.length / 1000, 1)}
            if pylones:
                idx = pylones[0].query(part, predicate="dwithin", distance=15)
                if len(idx) >= part.length / 1000: r["pyl"] = len(idx); r["num"] = numeros([pylones[1][int(k)] for k in idx])      # moins d'un pylone par km : ligne incomplete dans OpenStreetMap, on ne dit rien
            fus = shapely.line_merge(part) if part.geom_type == "MultiLineString" else part
            if cle != "obs": r["g"] = [anneau(l.simplify(30).coords) for l in getattr(fus, "geoms", [fus]) if l.geom_type == "LineString"]
            out.setdefault((n, kv), {"n": n, "kv": kv})[cle] = r
    ordre = lambda o: (2 if "obs" in o else min(int(k) for k in o if k in ("2", "4", "6")), -o["kv"])       # atteint d'ici 2 h d'abord, puis la plus haute tension
    return sorted(out.values(), key=ordre)[:OUVRAGES_MAX]

# ---------- fumee ----------
def panache(foyers, v, d, portee_km):
    """foyers = [(x, y, rayon en m)]. Cone sous le vent depuis chaque foyer, allonge de l'imprecision de sa position ; sans vent, un disque."""
    formes = []
    for x, y, r in foyers:
        rond = shapely.Point(x, y).buffer(r, quad_segs=3)
        if v < VENT_CALME: formes.append(shapely.Point(x, y).buffer(r + 1000, quad_segs=4)); continue
        L = portee_km * 1000 + r; cap = math.radians((d + 180) % 360); a = math.radians(FUMEE_ANGLE)
        arc = [(x + L * math.sin(cap + k * a / 3), y + L * math.cos(cap + k * a / 3)) for k in range(-3, 4)]
        formes.append(shapely.union_all([rond, shapely.MultiPoint(arc + [(x, y)])]).convex_hull)
    g = shapely.union_all(formes)
    return g if len(formes) == 1 else g.buffer(800, quad_segs=3).buffer(-800, quad_segs=3)      # contour lisse, sans dents entre foyers voisins

def fumee(feu, vent, ouvrages, tree):
    """Ouvrages sous le panache probable au moment du calcul. 1er niveau : "dense" (2 premiers km), ou la fumee chargee peut favoriser un amorcage."""
    v, d, _ = vent; lim = max(lire_t(p[2]) for p in feu["pts"]) - dt.timedelta(hours=FUMEE_RECENT_H)
    foy = [(*to_l93(p[1], p[0]), DEMI_PIXEL.get(FAMILLE(p[4]), 500)) for p in feu["pts"] if lire_t(p[2]) >= lim][:150]
    portee = min(FUMEE_KM, max(FUMEE_MIN_KM, v)); loin = panache(foy, v, d, portee); dense = panache(foy, v, d, min(FUMEE_DENSE_KM, portee))
    src, vus = shapely.multipoints([f[:2] for f in foy]), {}
    for i in tree.query(loin, predicate="intersects"):
        g, n, kv = ouvrages[int(i)]; o = {"n": n, "kv": kv, "d": round(g.distance(src) / 1000, 1), "dense": bool(g.intersects(dense))}
        a = vus.get((n, kv))
        if a: o["d"] = min(o["d"], a["d"]); o["dense"] = o["dense"] or a["dense"]
        vus[(n, kv)] = o
    tous = sorted(vus.values(), key=lambda o: (not o["dense"], -o["kv"], o["d"]))
    return {"v": round(v), "dir": round(d), "zone": contours(loin, 100), "dense": contours(dense, 60), "ouvrages": tous[:OUVRAGES_MAX], "total": len(tous)}

# ---------- ensemble ----------
def reprendre(ancienne, detail):
    """Memoire des surfaces de l'execution precedente, limitee aux feux encore suivis ; un feu qui en a rejoint un autre lui apporte la sienne."""
    m = {}
    for i, d in detail.items():
        m[i] = {}
        for k in (i, *d["absorbe"]):
            for c, t in (ancienne.get(k) or {}).items(): m[i][c] = min(m[i].get(c, "9"), t)
    return {i: c for i, c in m.items() if c}

def analyser(actifs, obs, prevu, ouvrages, tree, now, memoire, pylones=None):
    """actifs : feux de feux.construire ; obs = {id: [(instant, detection)]} ; prevu = {id: {"vent", "zones"}} rempli par forecast.prevoir.
    memoire = {id: {...}}, modifiee ici. Une erreur sur un feu n'empeche pas l'analyse des autres."""
    res = {}
    for f in actifs:
        r = res[f["id"]] = {}; o = obs[f["id"]]; zones = {}
        def essai(nom, fonction):
            try: return fonction()
            except Exception as e: print("Analyse", nom, f["id"], ": erreur", str(e)[:150])
        s = essai("surface", lambda: surface(o, memoire.setdefault(f["id"], {})))
        if s: r["surface"] = s[1]; zones = {"obs": s[0]} if s[1]["src"] == "VIIRS" else {}
        if tree is None: continue
        def suivre():
            cibles = f["ouvrages"][:3] + [x for x in f["ouvrages"][3:] if x["d"] == f["dist_km"]][:1]; out = []
            if not cibles: return out
            g = shapely.multipoints(points_l93([d for _, d in o])); vois = tree.query(g, predicate="dwithin", distance=1000 * max(c["d"] for c in cibles) + 500)
            for c in cibles:
                gs = [ouvrages[int(i)][0] for i in vois if (ouvrages[int(i)][1], ouvrages[int(i)][2]) == (c["n"], c["kv"])]
                if gs: out.append({"n": c["n"], "kv": c["kv"], **approche(o, shapely.union_all(gs))})
            for a in out[1:]: a["serie"] = []                       # la courbe ne concerne que l'ouvrage prioritaire
            return out
        r["approche"] = essai("approche", suivre) or []
        p = prevu.get(f["id"])
        if p:
            zones.update({str(h): z for h, z in p["zones"].items() if h in (2, 4, 6)})
            r["fumee"] = essai("fumee", lambda: fumee(f, p["vent"], ouvrages, tree))
        r["troncons"] = essai("troncons", lambda: troncons(zones, ouvrages, tree, pylones)) or [] if zones else []
    return {"maj": now.isoformat(), "feux": res}
