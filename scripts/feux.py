"""Transforme des detections satellite en FEUX : regroupement, suivi dans le temps, ouvrages menaces, priorite, historique.
Aucune lecture reseau ici : le meme code sert au robot, aux tests et au rejeu d'incendies passes."""
import math, datetime as dt
import shapely
from reseau import to_l93
import avions

UTC = dt.timezone.utc
PAS = 50                 # cellules de 1/50 de degre (~2,2 km nord-sud, ~1,6 km est-ouest)
ACTIF_H = 16             # un point reste "actif" 16 h apres sa derniere detection : 12 h entre deux passages NASA + 3 h de delai (meme valeur : AGE_MAX dans index.html)
CONFIRME_N, CONFIRME_MIN = 2, 10          # feu "persistant", donc avec alarme : au moins 2 images espacees de 10 min ou plus (Meteosat : une image toutes les 10 min)
HISTO_H = 72             # historique conserve : 3 jours
RUPTURE_H = 18           # sans detection pendant 18 h (les satellites NASA passent toutes les ~12 h), c'est un nouveau feu
PROCHE_KM = 5            # ouvrages listes pour chaque feu

instant = lambda d: dt.datetime.strptime(d["date"] + d["hhmm"], "%Y-%m-%d%H%M").replace(tzinfo=UTC)
texte = lambda t: t.strftime("%Y-%m-%d %H:%M")
lire_t = lambda s: dt.datetime.strptime(s, "%Y-%m-%d %H:%M").replace(tzinfo=UTC)
cellule = lambda la, lo: (round(la * PAS), round(lo * PAS))
km = lambda a, b: math.hypot((a[0] - b[0]) * 111.2, (a[1] - b[1]) * 111.2 * math.cos(math.radians((a[0] + b[0]) / 2)))

def hors_exclusions(dets, exclusions):
    """Retire les detections proches d'un site habituel (config/exclusions.json). Renvoie (detections, nombre retire)."""
    garde = [d for d in dets if not any(km((d["lat"], d["lon"]), (e["lat"], e["lon"])) <= e.get("rayon_km", 1.5) for e in exclusions)]
    return garde, len(dets) - len(garde)

def valider_exclusions(liste):
    """Ignore les lignes mal saisies au lieu d'arreter le robot, et plafonne le rayon : une exclusion trop large masquerait de vrais feux."""
    ok = []
    for e in liste if isinstance(liste, list) else []:
        try: ok.append({"nom": str(e.get("nom") or "Site exclu")[:80], "lat": float(e["lat"]), "lon": float(e["lon"]), "rayon_km": min(3.0, max(0.2, float(e.get("rayon_km", 1.5))))})
        except (KeyError, TypeError, ValueError, AttributeError): print("Exclusion ignoree (lat/lon invalides) :", str(e)[:100])
    return ok

def segments(dets, now):
    """Une cellule = une ou plusieurs periodes d'activite, separees par plus de RUPTURE_H sans detection."""
    par_cellule = {}
    for d in dets:
        t = instant(d)
        if now - dt.timedelta(hours=HISTO_H) <= t <= now + dt.timedelta(minutes=30): par_cellule.setdefault(cellule(d["lat"], d["lon"]), []).append((t, d))
    out = []
    for c, obs in par_cellule.items():
        obs.sort(key=lambda x: x[0]); cur = [obs[0]]
        for o in obs[1:]:
            if o[0] - cur[-1][0] > dt.timedelta(hours=RUPTURE_H): out.append((c, cur)); cur = []
            cur.append(o)
        out.append((c, cur))
    return out

def regrouper(segs):
    """Reunit les cellules voisines actives a moins de RUPTURE_H d'intervalle : un grand incendie = un seul feu."""
    pere = list(range(len(segs))); index = {}
    def racine(i):
        while pere[i] != i: pere[i] = pere[pere[i]]; i = pere[i]
        return i
    for i, (c, _) in enumerate(segs): index.setdefault(c, []).append(i)
    marge = dt.timedelta(hours=RUPTURE_H)
    for i, (c, a) in enumerate(segs):
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                for j in index.get((c[0] + dy, c[1] + dx), ()):
                    b = segs[j][1]
                    if j > i and (dy or dx) and a[0][0] - b[-1][0] <= marge and b[0][0] - a[-1][0] <= marge: pere[racine(j)] = racine(i)
    groupes = {}
    for i, s in enumerate(segs): groupes.setdefault(racine(i), []).append(s)
    return list(groupes.values())

def points_tension(kv):
    return 50 if kv >= 350 else 38 if kv >= 200 else 28 if kv >= 140 else 20 if kv >= 80 else 12

def priorite(kv, dist_km, confirm, frp, angle, vent):
    """Note sur 100, dominee par la tension : tension 50, distance 20, vent vers l'ouvrage 12, fiabilite 9, puissance 9."""
    n = points_tension(kv) + 20 * max(0, 1 - dist_km / PROCHE_KM) + (0, 5, 9)[confirm] + 9 * min(1, math.log10(1 + max(0, frp)) / 3)
    if angle is not None: n += 12 * max(0, math.cos(math.radians(angle))) * min(1, vent / 30)
    return round(n)

def ouvrages_proches(pts, ouvrages, tree, confirm, frp, vent):
    """Ouvrages a moins de PROCHE_KM des points donnes (lat, lon), du plus au moins prioritaire. S'il n'y en a aucun, le plus proche."""
    if tree is None or not pts: return []
    xy = [to_l93(lo, la) for la, lo in pts]; g = shapely.multipoints(xy)
    idx = tree.query(g, predicate="dwithin", distance=PROCHE_KM * 1000)
    if not len(idx): idx = tree.query_nearest(g, all_matches=False)
    vus = {}
    for i in idx:
        o, nom, kv = ouvrages[int(i)]; d = o.distance(g) / 1000
        if (nom, kv) in vus and vus[(nom, kv)]["d"] <= d: continue
        angle = None
        if vent and d > 0.05:
            a, b = shapely.get_coordinates(shapely.shortest_line(g, o))
            cap = math.degrees(math.atan2(b[0] - a[0], b[1] - a[1])) % 360
            angle = abs((cap - (vent["d"] + 180) + 180) % 360 - 180)
        elif vent: angle = 0
        vus[(nom, kv)] = {"n": nom, "kv": kv, "d": round(d, 2), "p": priorite(kv, d, confirm, frp, angle, vent["v"] if vent else 0)}
    return sorted(vus.values(), key=lambda o: (-o["p"], o["d"]))

def construire(dets, now, ouvrages, tree, precedents=(), vent_a=lambda la, lo: None, detail=None, passages_avions=()):
    """Renvoie (feux actifs, feux des 72 dernieres heures). precedents = liste "suivi" de l'execution d'avant, pour garder les memes identifiants.
    detail (facultatif) = dictionnaire a remplir : {id: {"obs": [(instant, detection)], "absorbe": [identifiants des feux reunis a celui-ci]}}.
    passages_avions = bombardiers d'eau vus a basse hauteur (avions.py) : ils confirment un feu isole."""
    actifs, histo, suivi, limite = [], [], [], now - dt.timedelta(hours=ACTIF_H)
    anciens = [(p, {tuple(c) for c in p["c"]}, lire_t(p["premiere"]), lire_t(p["der"])) for p in precedents]
    groupes = sorted(regrouper(segments(dets, now)), key=lambda g: min(s[1][0][0] for s in g))
    pris = set()
    for g in groupes:
        obs = [o for _, s in g for o in s]; cells = {c for c, _ in g}
        t0, t1 = min(o[0] for o in obs), max(o[0] for o in obs)
        # meme feu que lors d'une execution precedente ? (cellule commune et pas de longue interruption)
        cand = sorted((a for a in anciens if a[0]["id"] not in pris and a[1] & cells and t0 - a[3] <= dt.timedelta(hours=RUPTURE_H) and a[2] <= t1), key=lambda a: a[2])
        if cand: fid = cand[0][0]["id"]; t0 = min(t0, cand[0][2]); pris.update(a[0]["id"] for a in cand)
        else:
            c0 = min(g, key=lambda s: s[1][0][0])[0]; fid = f"{c0[0]}_{c0[1]}_{t0:%Y%m%dT%H%M}"
        if detail is not None: detail[fid] = {"obs": sorted(obs, key=lambda o: o[0]), "absorbe": [a[0]["id"] for a in cand[1:]]}
        passages = {(d["src"], t) for t, d in obs}; srcs = sorted({s for s, _ in passages})
        rec = {(s, t) for s, t in passages if t >= limite}
        duree = (max(t for _, t in passages) - min(t for _, t in passages)).total_seconds() / 60
        confirm = 2 if len(srcs) >= 2 else 1 if len(passages) >= CONFIRME_N and duree >= CONFIRME_MIN else 0
        avion = avions.pres_du_feu({(round(d["lat"], 2), round(d["lon"], 2)) for _, d in obs}, t0, passages_avions) if passages_avions and rec else None
        if avion and not confirm: confirm = 1
        frp = max(d["frp"] for _, d in obs)
        suivi.append({"id": fid, "c": sorted(cells), "premiere": texte(t0), "der": texte(t1)})
        tous = sorted({(round(d["lat"], 3), round(d["lon"], 3)) for _, d in obs})
        proches = ouvrages_proches(tous, ouvrages, tree, confirm, frp, None)
        pres = min(proches, key=lambda o: o["d"]) if proches else None
        centre = (sum(p[0] for p in tous) / len(tous), sum(p[1] for p in tous) / len(tous))
        histo.append({"id": fid, "lat": round(centre[0], 4), "lon": round(centre[1], 4), "utc": texte(t0), "der": texte(t1), "src": "+".join(srcs), "confirm": confirm,
                      "frp": frp, "nc": len(cells), "actif": bool(rec), "dist_km": pres["d"] if pres else None, "ouvrage": pres["n"] if pres else "", "kv": pres["kv"] if pres else 0})
        if not rec: continue
        pts = []                                                    # une position par cellule active : la plus recente
        for c, s in g:
            r = [o for o in s if o[0] >= limite]
            if r:
                t, d = r[-1]; pts.append([round(d["lat"], 5), round(d["lon"], 5), texte(t), round(max(o[1]["frp"] for o in r), 1), d["src"]])
        pts.sort(key=lambda p: p[2], reverse=True)
        pos = sorted({(round(d["lat"], 4), round(d["lon"], 4)) for t, d in obs if t >= limite})
        v = vent_a(pts[0][0], pts[0][1])
        o = ouvrages_proches(pos, ouvrages, tree, confirm, frp, v); pres = min(o, key=lambda x: x["d"]) if o else None
        ref = pts[0]
        if pres and len(pts) > 1:                                    # la flamme est posee au point le plus proche de l'ouvrage prioritaire
            cible = next(x for x in ouvrages_ref(o, ouvrages, tree, pos))
            ref = min(pts, key=lambda p: cible.distance(shapely.Point(to_l93(p[1], p[0]))))
        actifs.append({"id": fid, "lat": ref[0], "lon": ref[1], "utc": texte(t0), "der": texte(t1), "src": "+".join(srcs), "confirm": confirm, "n_obs": len(passages),
                       "span_min": round(duree), "frp": round(frp, 1), "conf": str(max(obs, key=lambda x: x[0])[1].get("conf", "")), "dist_km": pres["d"] if pres else None,
                       "ouvrage": pres["n"] if pres else "", "ouvrages": o[:8], "score": o[0]["p"] if o and o[0]["d"] <= PROCHE_KM else 0, "nc": len(cells), "pts": pts, "avion": avion,
                       "mtg": max((texte(t) for t, d in obs if d["src"] == "MTG" and t >= limite), default=None)})
    actifs.sort(key=lambda f: -f["score"]); histo.sort(key=lambda f: f["der"], reverse=True)
    return actifs, histo, suivi

def ouvrages_ref(liste, ouvrages, tree, pos):
    """Geometrie de l'ouvrage prioritaire (le troncon le plus proche portant ce nom)."""
    g = shapely.multipoints([to_l93(lo, la) for la, lo in pos]); cle = (liste[0]["n"], liste[0]["kv"])
    idx = tree.query(g, predicate="dwithin", distance=PROCHE_KM * 1000 + 1)
    if not len(idx): idx = tree.query_nearest(g, all_matches=False)
    yield min((ouvrages[int(i)][0] for i in idx if (ouvrages[int(i)][1], ouvrages[int(i)][2]) == cle), key=lambda x: x.distance(g))

def historique(dets, now):
    """Pour le curseur temporel : une ligne par cellule et par heure sur 3 jours, [lat, lon, heure depuis t0, FRP max]."""
    t0 = (now - dt.timedelta(hours=HISTO_H)).replace(minute=0, second=0, microsecond=0); cases = {}
    for d in dets:
        h = int((instant(d) - t0).total_seconds() // 3600)
        if 0 <= h <= HISTO_H: 
            e = cases.setdefault((cellule(d["lat"], d["lon"]), h), [0, 0, 0, 0]); e[0] += d["lat"]; e[1] += d["lon"]; e[2] += 1; e[3] = max(e[3], d["frp"])
    return {"t0": t0.isoformat(), "nh": HISTO_H + 1, "h": sorted(([round(e[0] / e[2], 4), round(e[1] / e[2], 4), h, round(e[3], 1)] for (_, h), e in cases.items()), key=lambda r: r[2])}
