"""Rejoue un incendie passe avec le VRAI code du robot (regroupement, priorite, previsions), heure par heure.
Usage : python scripts/rejouer.py <nom>, a partir de rejeu/<nom>/detections.csv et vent.json. La page le montre avec ?rejeu=<nom>."""
import sys, os, csv, json, glob, datetime as dt
from shapely.geometry import Point, shape
from shapely.strtree import STRtree
import shapely
import feux, forecast, analyse
from reseau import lire_zone, charger, to_l93, projeter

DELAI_H = 3                     # delai de mise a disposition des donnees NASA (constate dans le projet : 2 h 15 a 3 h)
SEUILS = (5, 3, 1)

def vent_a_partir(series, now, heures):
    """Vent des heures a venir, au format de forecast.fetch_vent."""
    def f(points, n=None):
        out = []
        for la, lo in points:
            s = min(series, key=lambda s: feux.km((la, lo), (s["lat"], s["lon"])))
            k = int((now - dt.datetime.fromisoformat(s["t0"]).replace(tzinfo=feux.UTC)).total_seconds() // 3600)
            p = lambda c: [s[c][max(0, min(len(s[c]) - 1, k + i))] for i in range(heures)]
            out.append({"v": p("v"), "d": p("d"), "g": p("g"), "rh": p("rh"), "t": now.strftime("%Y-%m-%dT%H:00")})
        return out
    return f

def rejouer(nom, debut, fin, pas_h=1):
    base = f"rejeu/{nom}"; zone = lire_zone()
    ouv = charger("data/rte_lines.geojson", zone) + charger("data/rte_sites.geojson", zone); tree = STRtree([o[0] for o in ouv])
    dets = []
    for r in csv.DictReader(open(f"{base}/detections.csv", encoding="utf-8")):
        t = feux.lire_t(r["utc"]); la, lo = float(r["lat"]), float(r["lon"])
        if zone.contains(Point(lo, la)): dets.append({"lat": la, "lon": lo, "date": f"{t:%Y-%m-%d}", "hhmm": f"{t:%H%M}", "src": r["src"], "frp": float(r.get("frp") or 0), "conf": "n", "t": t})
    series = json.load(open(f"{base}/vent.json")); dng = json.load(open(f"{base}/danger.json"))
    for f in glob.glob(f"{base}/etape-*.json"): os.remove(f)
    pylones, memoire = analyse.charger_pylones(), {}
    etapes, suivi, bilan, now, n = [], [], {"alertes": {}, "previsions": [], "etapes": []}, debut, 0
    passages = sorted({d["t"] for d in dets})
    while now <= fin:
        vus = [d for d in dets if d["t"] + dt.timedelta(hours=DELAI_H) <= now]
        vent = vent_a_partir(series, now, 13)
        grille = {"maj": now.isoformat(), "t0": now.strftime("%Y-%m-%dT%H:00"), "pas": 0.25, "nh": 13,
                  "points": [{"lat": s["lat"], "lon": s["lon"], **{c: [round(x) for x in w[c]] for c in "vdg"}} for s, w in zip(series, vent([(s["lat"], s["lon"]) for s in series]))]}
        vent_ici = lambda la, lo: (lambda w: {"v": w["v"][0], "d": w["d"][0]})(vent([(la, lo)])[0])
        detail, prevu = {}, {}
        actifs, _, suivi = feux.construire(vus, now, ouv, tree, suivi, vent_ici, detail)
        prev = forecast.prevoir(actifs, ouv, tree, fetch=vent_a_partir(series, now - dt.timedelta(hours=forecast.PASSE_H), forecast.PASSE_H + 8), now=now, detail=prevu)
        memoire = analyse.reprendre(memoire, detail); ana = analyse.analyser(actifs, {i: d["obs"] for i, d in detail.items()}, prevu, ouv, tree, now, memoire, pylones)
        j, d1 = now.date(), now.date() + dt.timedelta(days=1)
        danger = {"saison": True, "auj": {k: v[j.isoformat()] for k, v in dng.items() if j.isoformat() in v}, "demain": {k: v[d1.isoformat()] for k, v in dng.items() if d1.isoformat() in v}}
        hot = {"maj": now.isoformat(), "sources": {}, "exclusions": [], "points": actifs}
        nouveaux = [p for p in passages if now - dt.timedelta(hours=pas_h) < p + dt.timedelta(hours=DELAI_H) <= now]
        f = f"etape-{n:03d}.json"; json.dump({"hotspots": hot, "forecast": prev, "analyse": ana, "vent": grille, "danger": danger}, open(f"{base}/{f}", "w"), separators=(",", ":"), ensure_ascii=False)
        etapes.append({"f": f, "note": "nouvelles images satellite" if nouveaux else ""}); n += 1
        evaluer(bilan, now, actifs, prev)
        now += dt.timedelta(hours=pas_h)
    controler(bilan, dets, ouv)
    json.dump(bilan, open(f"{base}/bilan.json", "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    return etapes, bilan

def evaluer(b, now, actifs, prev):
    t = feux.texte(now)
    b["etapes"].append({"utc": t, "feux": [{"id": f["id"], "foyers": f["nc"], "dist_km": f["dist_km"], "score": f["score"], "n_ouvrages": sum(o["d"] <= 5 for o in f["ouvrages"]), "tete": f["ouvrages"][0]["n"] if f["ouvrages"] else ""} for f in actifs]})
    for f in actifs:
        for o in f["ouvrages"]:
            for s in SEUILS:
                if o["d"] <= s: b["alertes"].setdefault(o["n"], {"kv": o["kv"]}).setdefault(f"obs_{s}km", t)
    for a in prev["alertes"]:
        for r in a["approche"]:
            if r["d"] is not None and r["d"] <= 5: b["alertes"].setdefault(r["o"], {"kv": r["kv"]}).setdefault("prevu_5km", f"{t} (+{r['h']} h)")
        for x in a["atteints"]: b["alertes"].setdefault(x["o"], {"kv": x["kv"]}).setdefault("prevu_atteint", f"{t} (+{x['h']} h)")
    b["previsions"].append((now, [a["cones"]["6"] for a in prev["alertes"]]))

def controler(b, dets, ouv):
    """A chaque passage de satellite : la derniere zone d'atteinte (6 h) annoncee AVANT le passage contenait-elle les nouveaux foyers ?"""
    b["controle_previsions"] = []; prevs = b.pop("previsions")
    for t in sorted({d["t"] for d in dets}):
        avant = [x for x in prevs if x[0] <= t]
        if not avant: continue
        connus = shapely.multipoints([to_l93(d["lon"], d["lat"]) for d in dets if d["t"] < t]).buffer(700)      # deja en feu lors des images precedentes
        neufs = [q for q in (Point(to_l93(d["lon"], d["lat"])) for d in dets if d["t"] == t) if not connus.contains(q)]
        zone = shapely.union_all([projeter(to_l93, shape({"type": "Polygon", "coordinates": [c]})) for c in avant[-1][1]])
        b["controle_previsions"].append({"passage_utc": feux.texte(t), "nouveaux_foyers": len(neufs), "dans_la_zone": sum(zone.contains(q) for q in neufs), "prevision_disponible": not zone.is_empty,
                                         "ecart_max_km": round(max((q.distance(zone) for q in neufs), default=0) / 1000, 1) if not zone.is_empty else None})
    b["premier_contact"] = {}                                  # premiere image montrant le feu a moins de 500 m de l'ouvrage
    for t in sorted({d["t"] for d in dets}):
        g = shapely.multipoints([to_l93(d["lon"], d["lat"]) for d in dets if d["t"] == t])
        for o, nom, kv in ouv:
            if nom not in b["premier_contact"] and nom in b["alertes"] and o.distance(g) <= 500: b["premier_contact"][nom] = feux.texte(t)

if __name__ == "__main__":
    nom = sys.argv[1]; u = feux.UTC
    e, b = rejouer(nom, dt.datetime(2026, 7, 22, 14, tzinfo=u), dt.datetime(2026, 7, 26, 18, tzinfo=u))
    json.dump({"titre": "incendies de Saumos (33) et Biscarrosse (40), juillet 2026", "vue": [44.72, -1.05, 10], "etapes": e,
               "limites": "Détections VIIRS/MODIS réelles (GWIS/EFFIS), reçues 3 h après chaque passage ; sans Météosat, qui aurait alerté plus tôt. Vent réel (réanalyse). Réseau RTE actuel."},
              open(f"rejeu/{nom}/index.json", "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    print(len(e), "etapes ;", len(b["alertes"]), "ouvrages concernes")
