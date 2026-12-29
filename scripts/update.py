"""Robot : recupere les detections (NASA FIRMS + Meteosat), les transforme en feux, calcule previsions, vent et danger meteo.
Lit le reseau RTE dans data/ (branche main) et ecrit ses resultats dans le dossier SORTIE (branche donnees)."""
import os, json, csv, io, gzip, datetime as dt
import requests
from shapely.geometry import Point
from shapely.strtree import STRtree
from reseau import W, S, E, N, lire_zone, charger
import feux, forecast, analyse, avions

SORTIE = os.environ.get("SORTIE", "data")
SEUIL_KM = 5
MUET_JOURS = 2                           # un satellite NASA sans aucune donnee dans le monde depuis plus de 2 jours est "muet", meme si le service repond
MTG_RETARD_MAX_MIN = 90                  # au-dela, Meteosat (un fichier toutes les 10 min) est signale en panne
JOURS = 4                                # jours NASA demandes (aujourd'hui compris) : couvre l'historique de 72 h
SOURCES = ["VIIRS_SNPP_NRT", "VIIRS_NOAA20_NRT", "VIIRS_NOAA21_NRT", "MODIS_NRT"]

def lire(nom, defaut=None):
    try: return json.load(open(f"{SORTIE}/{nom}", encoding="utf-8"))
    except Exception: return {} if defaut is None else defaut

def ecrire(nom, objet):
    json.dump(objet, open(f"{SORTIE}/{nom}", "w", encoding="utf-8"), separators=(",", ":"), ensure_ascii=False)

IMAGE_MTG = [None]                       # heure de la derniere image Meteosat recue (None = en panne)
SOURCES_OK = {}                                 # source -> True/False : la page signale les sources en panne (aucun message d'erreur publie : il contiendrait la cle)

def firms():
    """Detections NASA des derniers jours. Si une source est en panne, on reprend ses dernieres detections connues
    (firms_cache.json, 72 h au plus) : les feux deja vus restent sur la carte. Renvoie (detections, cache a enregistrer)."""
    key, out = os.environ["FIRMS_MAP_KEY"], []
    cache = lire("firms_cache.json")
    lim = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=feux.HISTO_H)).strftime("%Y-%m-%d%H%M")
    for s in SOURCES:
        url = f'{os.environ.get("FIRMS_BASE", "https://firms.modaps.eosdis.nasa.gov/api/area/csv")}/{key}/{s}/{W},{S},{E},{N}/{JOURS}'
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

def muets(cache, now):
    """Satellites NASA qui n'envoient plus rien : {source: date des dernieres donnees}. La NASA publie cette date pour le monde entier :
    l'absence de feu dans la region ne compte donc pas. Demande une fois par heure (reponse gardee dans firms_cache.json)."""
    d = cache.get("_dernieres") or {}
    if not d or not 0 <= (now - dt.datetime.fromisoformat(d["maj"])).total_seconds() < 3600:
        key = os.environ["FIRMS_MAP_KEY"]
        try:
            r = requests.get(f'{os.environ.get("FIRMS_DISPO", "https://firms.modaps.eosdis.nasa.gov/api/data_availability/csv")}/{key}/ALL', timeout=30); r.raise_for_status()
            dates = {l["data_id"].strip(): dt.date.fromisoformat(l["max_date"].strip()).isoformat() for l in csv.DictReader(io.StringIO(r.text))}
            if not any(s in dates for s in SOURCES): raise RuntimeError("reponse inattendue")
            d = {"maj": now.isoformat(), "dates": {s: dates[s] for s in SOURCES if s in dates}}
        except Exception as e: print("FIRMS dates disponibles : erreur", str(e).replace(key, "***")[:150])      # on garde les dates connues
    if d: cache["_dernieres"] = d
    lim = (now.date() - dt.timedelta(days=MUET_JOURS)).isoformat()
    return {s.split("_NRT")[0]: j for s, j in d.get("dates", {}).items() if j < lim}

def meteosat():
    """Points chauds Meteosat MTG (LSA SAF, produit FRP-PIXEL) via le serveur HTTP LSA SAF.
    Identifiants : secrets LSA_USER / LSA_PASS. Memorise les fichiers deja lus dans mtg_cache.json."""
    import re
    from urllib.parse import urljoin
    SOURCES_OK["MTG"] = False                                  # passe a True seulement si tout s'est bien passe
    user, pwd = os.environ.get("LSA_USER"), os.environ.get("LSA_PASS")
    if not user or not pwd:
        print("MTG : LSA_USER / LSA_PASS absents, Meteosat ignore"); return [], None
    base = os.environ.get("LSA_BASE", "https://datalsasaf.lsasvcs.ipma.pt/PRODUCTS/MTG/MTFRPPixel/")
    cache = lire("mtg_cache.json", {"files": [], "dets": []})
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
        IMAGE_MTG[0] = dernier if SOURCES_OK["MTG"] else None
        if not SOURCES_OK["MTG"]: print("MTG : aucun fichier recent, dernier =", dernier)
    except Exception as e:
        print("MTG erreur :", str(e)[:200])
    lim = (now - dt.timedelta(hours=feux.HISTO_H)).isoformat()
    cache["dets"] = [d for d in cache["dets"] if d["t"] > lim]
    cache["files"] = cache["files"][-3000:]
    print("MTG :", len(cache["dets"]), "detections sur 72 h")
    return [{k: v for k, v in d.items() if k != "t"} for d in cache["dets"]], cache

def danger(now):
    """Meteo des forets (Meteo-France, licence ouverte) : danger de feu de 1 a 4 par departement, pour aujourd'hui et demain.
    Le bulletin de 17 h donne J+1 et J+2. Publie de juin a septembre environ : le reste du temps, "saison" vaut False."""
    ancien = lire("danger.json")
    try:
        if (now - dt.datetime.fromisoformat(ancien["maj"])).total_seconds() < 3 * 3600: return ancien
    except (KeyError, ValueError): pass
    base = os.environ.get("MDF_BASE", "https://meteofrance.s3.sbg.io.cloud.ovh.net/data/BULLETIN/MDF")
    try:
        r = requests.get(f"{base}/mdf_{now.year}.csv.gz", timeout=60)
        if r.status_code in (403, 404): return {"maj": now.isoformat(), "saison": False}      # fichier de l'annee pas encore publie
        r.raise_for_status()
        return lire_danger(gzip.decompress(r.content).decode("utf-8", "replace") if r.content[:2] == b"\x1f\x8b" else r.text, now)
    except Exception as e:
        print("Meteo des forets : erreur", str(e)[:150]); return ancien or None

def lire_danger(texte, now):
    sep = ";" if texte[:500].count(";") > texte[:500].count(",") else ","
    jour, niveaux = now.date(), {}
    for l in csv.DictReader(io.StringIO(texte), delimiter=sep):
        try: d = dt.datetime.fromisoformat(l["date"].replace("Z", "+00:00")); n1, n2 = int(l["niveau_j1"]), int(l["niveau_j2"])
        except (KeyError, ValueError): continue
        for k, n in ((1, n1), (2, n2)):                                # le bulletin le plus recent l'emporte
            cible = d.date() + dt.timedelta(days=k); cle = (l["num_dep"].zfill(2), cible)
            if jour <= cible <= jour + dt.timedelta(days=1) and (cle not in niveaux or niveaux[cle][0] < d): niveaux[cle] = (d, n)
    res = {"maj": now.isoformat(), "saison": bool(niveaux), "jour": jour.isoformat(), "auj": {}, "demain": {}}
    for (dep, cible), (_, n) in niveaux.items(): res["auj" if cible == jour else "demain"][dep] = n
    return res

def vent_proche(vent, now):
    """Vent actuel au point de grille le plus proche (sert au score de priorite)."""
    try: k = max(0, min(vent["nh"] - 1, round((now - dt.datetime.fromisoformat(vent["t0"]).replace(tzinfo=dt.timezone.utc)).total_seconds() / 3600)))
    except (KeyError, TypeError, ValueError): return lambda la, lo: None
    def f(la, lo):
        p = min(vent["points"], key=lambda p: feux.km((la, lo), (p["lat"], p["lon"])), default=None)
        return {"v": p["v"][k], "d": p["d"][k]} if p and feux.km((la, lo), (p["lat"], p["lon"])) < 40 else None
    return f

def main():
    os.makedirs(SORTIE, exist_ok=True)
    zone = lire_zone()
    ouvrages = charger("data/rte_lines.geojson", zone) + charger("data/rte_sites.geojson", zone)      # liaisons souterraines : pas d'alarme
    tree = STRtree([o[0] for o in ouvrages]) if ouvrages else None
    dets_nasa, cache_nasa = firms()
    dets_mtg, cache_mtg = meteosat()
    dets = [d for d in dets_nasa + dets_mtg if zone.contains(Point(d["lon"], d["lat"]))]
    try: exclusions = feux.valider_exclusions(json.load(open("config/exclusions.json", encoding="utf-8")))
    except FileNotFoundError: exclusions = []
    except ValueError as e: print("config/exclusions.json illisible, aucune exclusion appliquee :", e); exclusions = []
    dets, retires = feux.hors_exclusions(dets, exclusions)
    now = dt.datetime.now(dt.timezone.utc)
    try: vent = forecast.grille_vent(zone, f"{SORTIE}/vent.json")
    except Exception as e: print("Vent (grille) : erreur", str(e)[:200]); vent = None
    ancien = lire("hotspots.json"); ciel = avions.relever(lire("avions.json"), now)
    detail, prevu = {}, {}
    actifs, histo, suivi = feux.construire(dets, now, ouvrages, tree, ancien.get("suivi", []), vent_proche(vent or lire("vent.json"), now), detail, ciel["passages"])
    vent_feux = lire("vent_feux.json")
    try: prev = forecast.prevoir(actifs, ouvrages, tree, image_mtg=IMAGE_MTG[0], detail=prevu, memoire=vent_feux)
    except Exception as e: print("Prevision : erreur", str(e)[:200]); prev = {"maj": now.isoformat(), "ok": False, "alertes": []}
    memoire = analyse.reprendre(lire("surfaces.json"), detail)
    try: ana = analyse.analyser(actifs, {i: d["obs"] for i, d in detail.items()}, prevu, ouvrages, tree, now, memoire, analyse.charger_pylones() if actifs else None)
    except Exception as e: print("Analyse : erreur", str(e)[:200]); ana = {"maj": now.isoformat(), "feux": {}}
    ecrire("analyse.json", ana); ecrire("surfaces.json", memoire)
    silence = muets(cache_nasa, now)
    ecrire("hotspots.json", {"maj": now.isoformat(), "sources": SOURCES_OK, "muets": silence, "exclusions": exclusions, "points": actifs, "suivi": suivi})
    ecrire("forecast.json", prev); ecrire("vent_feux.json", vent_feux); ecrire("avions.json", ciel)
    ecrire("historique.json", {"maj": now.isoformat(), "feux": histo, **feux.historique(dets, now)})
    d = danger(now)
    if d: ecrire("danger.json", d)
    ecrire("firms_cache.json", cache_nasa)
    if cache_mtg is not None: ecrire("mtg_cache.json", cache_mtg)
    print("Sources :", SOURCES_OK, "- muettes :", silence or "aucune")
    print("Previsions :", len(prev["alertes"]), "alerte(s)", "" if prev.get("ok") else "(meteo indisponible)")
    print(len(dets), "detections sur 72 h (", retires, "exclues ) ->", len(actifs), "feu(x) actif(s) dont", sum(a["dist_km"] is not None and a["dist_km"] <= SEUIL_KM for a in actifs), "en alerte,", len(histo), "dans l'historique")

if __name__ == "__main__":
    main()
