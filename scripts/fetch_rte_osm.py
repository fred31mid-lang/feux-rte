"""Recupere les lignes et postes haute tension (RTE) depuis OpenStreetMap (donnees d'OpenInfraMap)
pour les departements d'Occitanie, de Nouvelle-Aquitaine et le Cantal. Ecrit data/rte_lines.geojson
et data/rte_sites.geojson (a lancer rarement : le reseau change peu)."""
import json, os, re, math, shutil, time, requests

DEPTS = ["09","11","12","31","32","34","46","65","66","81","82",                  # Occitanie (sans 30 et 48)
         "19","23","24","33","40","47","64","87",                                   # Nouvelle-Aquitaine (sans 16, 17, 79, 86)
         "15"]                                                                       # Cantal
SERVEURS = ["https://overpass-api.de/api/interpreter", "https://overpass.private.coffee/api/interpreter"]
RTE = re.compile(r"\bRTE\b|r[ée]seau de transport d.?[ée]lectricit", re.I)
KV_MIN = 63

def requete(dep):
    return f"""[out:json][timeout:240];
area["boundary"="administrative"]["admin_level"="6"]["ref:INSEE"="{dep}"]->.a;
( way["power"="line"]["voltage"](area.a); way["power"="cable"]["voltage"](area.a); nwr["power"="substation"](area.a); );
out geom tags;"""

def requete_pylones(dep):
    """Pylones (power=tower) portes par les lignes RTE : operateur RTE, ou operateur absent et tension 63/90/150/225/400 kV."""
    return f"""[out:json][timeout:240];
area["boundary"="administrative"]["admin_level"="6"]["ref:INSEE"="{dep}"]->.a;
way["power"="line"]["operator"~"RTE|R.seau de transport"](area.a)->.x;
way["power"="line"][!"operator"]["voltage"~"(^|;)(63|90|150|225|400)000"](area.a)->.y;
(.x;.y;)->.l;
node(w.l)["power"="tower"];
out;"""

def telecharger(dep, req=None):
    for essai in range(3):
        for url in SERVEURS:
            try:
                r = requests.post(url, data={"data": (req or requete)(dep)}, timeout=300,
                                  headers={"User-Agent": "feux-rte-projet-perso"})
                if r.status_code == 200:
                    j = r.json(); els, rem = j.get("elements", []), j.get("remark", "")
                    if els and "error" not in rem.lower(): return els     # Overpass repond 200 meme en cas de delai depasse : liste vide ou tronquee + "remark"
                    print("  ", url.split("/")[2], "-> reponse vide ou incomplete", rem[:100])
                else: print("  ", url.split("/")[2], "->", r.status_code)
            except Exception as e:
                print("  ", url.split("/")[2], "erreur", str(e)[:80])
            time.sleep(10)
    return None

def kv_max(v):
    n = [int(x) for x in re.findall(r"\d+", (v or "").replace(".", "")) ]
    return max(n) / 1000 if n else 0

def garder(tags):
    """RTE explicite, ou operateur non renseigne mais tension >= 63 kV."""
    op = tags.get("operator", "")
    kv = kv_max(tags.get("voltage"))
    if op: return bool(RTE.search(op)) and kv >= (KV_MIN if tags.get("power") in ("line", "cable") else 0)
    return kv >= KV_MIN

def feature(el):
    t = el.get("tags", {})
    if t.get("power") == "cable" and t.get("location") == "overhead": t = {**t, "power": "line"}   # cable aerien : traite comme une ligne (alarmes comprises)
    if not garder(t): return None
    if el["type"] == "node": geo = {"type": "Point", "coordinates": [el["lon"], el["lat"]]}
    elif el["type"] == "way" and el.get("geometry"):
        pts = [[p["lon"], p["lat"]] for p in el["geometry"]]
        geo = {"type": "Polygon", "coordinates": [pts]} if len(pts) > 3 and pts[0] == pts[-1] and t.get("power") == "substation" \
              else {"type": "LineString", "coordinates": pts}
    elif el["type"] == "relation" and el.get("bounds"):
        b = el["bounds"]; geo = {"type": "Point", "coordinates": [(b["minlon"] + b["maxlon"]) / 2, (b["minlat"] + b["maxlat"]) / 2]}
    else: return None
    kv = kv_max(t.get("voltage"))
    props = {"nom": t.get("name") or t.get("ref") or "(sans nom)", "type": t.get("power"),
             "tension_kv": kv or None, "operateur": t.get("operator") or "non renseigne (deduit de la tension)",
             "circuits": t.get("circuits"), "ref": t.get("ref"),
             "note": "Liaison souterraine ou sous-marine : pas d'alarme point chaud" if t.get("power") == "cable" else None,
             "osm": f"https://www.openstreetmap.org/{el['type']}/{el['id']}"}
    return {"type": "Feature", "properties": {k: v for k, v in props.items() if v}, "geometry": geo}

STATUT = "data/rte_statut.json"
FICHIERS = {"line": "data/rte_lines.geojson", "site": "data/rte_sites.geojson", "cable": "data/rte_cables.geojson", "tower": "data/rte_pylones.geojson"}
DOSSIER_PYLONES, PAS_PYLONES = "data/pylones", 0.25      # un fichier par case de 0,25 degre : la page ne charge que ce qu'elle affiche
try:                                        # contours des departements : sert uniquement aux anciens fichiers sans etiquette "dep"
    from shapely.geometry import shape
    ZONES = {f["properties"]["code"]: shape(f["geometry"]) for f in json.load(open("data/zone_sw.geojson", encoding="utf-8"))["features"]}
except Exception:
    ZONES = {}

def categorie(f):
    t = f["properties"].get("type")
    return "line" if t == "line" else "cable" if t == "cable" else "site"

def feature_pylone(el):
    if el.get("type") != "node" or "lat" not in el: return None
    t = el.get("tags", {}); ref = str(t.get("ref") or t.get("name") or "").strip()
    return {"type": "Feature", "properties": {"ref": ref, "osm": f"n{el['id']}"}, "geometry": {"type": "Point", "coordinates": [round(el["lon"], 5), round(el["lat"], 5)]}}

def ecrire_pylones(features):
    """Decoupe les pylones en petits fichiers par case geographique : data/pylones/<ligne>_<colonne>.json = [[lat, lon, numero], ...]."""
    shutil.rmtree(DOSSIER_PYLONES, ignore_errors=True); os.makedirs(DOSSIER_PYLONES)
    cases = {}
    for f in features:
        lo, la = f["geometry"]["coordinates"]
        cases.setdefault((math.floor(la / PAS_PYLONES), math.floor(lo / PAS_PYLONES)), []).append([la, lo, f["properties"].get("ref", "")])
    for (iy, ix), liste in cases.items():
        json.dump(liste, open(f"{DOSSIER_PYLONES}/{iy}_{ix}.json", "w", encoding="utf-8"), separators=(",", ":"), ensure_ascii=False)
    return len(cases)

def anciennes_donnees(dep, cats=("line", "site", "cable")):
    """Objets du departement dans les fichiers precedemment enregistres : [(categorie, feature, {departements})]."""
    out = []
    for cat, chemin in FICHIERS.items():
        if cat not in cats: continue
        try: feats = json.load(open(chemin, encoding="utf-8"))["features"]
        except Exception: continue
        for f in feats:
            if not isinstance(f, dict) or not f.get("geometry"): continue
            etiq = (f.get("properties") or {}).get("dep")
            if etiq: ok, deps = dep in etiq.split(","), set(etiq.split(","))
            else:                                    # ancien fichier : on retrouve le departement par sa position
                try: ok = dep in ZONES and shape(f["geometry"]).intersects(ZONES[dep])
                except Exception: ok = False
                deps = {dep}
            if ok: out.append((cat, f, deps))
    return out

def main():
    base = {c: {} for c in FICHIERS}                     # categorie -> {cle: {"f", "deps", "frais"}}
    def ajouter(cat, f, deps, frais):
        cle = f["properties"].get("osm") or json.dumps(f["geometry"])[:300]
        e = base[cat].get(cle)
        if e is None: base[cat][cle] = {"f": f, "deps": set(deps), "frais": frais}
        else:
            e["deps"] |= set(deps)
            if frais and not e["frais"]: e["f"], e["frais"] = f, True      # une version recente remplace l'ancienne
    try: statut = json.load(open(STATUT, encoding="utf-8"))
    except Exception: statut = {}
    maintenant, echecs = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()), []
    for d in DEPTS:
        els = telecharger(d)
        if els is None:                                   # ECHEC : on reprend les donnees chargees precedemment
            anc = anciennes_donnees(d, ("line", "site", "cable"))
            for cat, f, deps in anc: ajouter(cat, f, deps, False)
            prec = statut.get(d, {}).get("maj")
            statut[d] = {"etat": "ancien" if anc else "absent", "maj": prec, "objets": len(anc)}
            echecs.append(d)
            print(d, ": ECHEC ->", len(anc), "objets de la derniere version reutilises (charges le", prec or "date inconnue", ")")
        else:
            n, vus = 0, set()
            for el in els:
                k = (el["type"], el["id"])
                if k in vus: continue
                vus.add(k); f = feature(el)
                if f: ajouter(categorie(f), f, {d}, True); n += 1
            statut[d] = {"etat": "ok", "maj": maintenant, "objets": n}
            print(d, ":", len(els), "elements,", n, "gardes"); time.sleep(5)
        elp = telecharger(d, requete_pylones)             # pylones : meme principe de repli sur les donnees precedentes
        if elp is None:
            anc = anciennes_donnees(d, ("tower",))
            for cat, f, deps in anc: ajouter(cat, f, deps, False)
            statut[d]["pylones"] = "ancien" if anc else "absent"
            print(d, ": pylones : ECHEC ->", len(anc), "pylones de la derniere version reutilises")
        else:
            n = 0
            for el in elp:
                f = feature_pylone(el)
                if f: ajouter("tower", f, {d}, True); n += 1
            statut[d]["pylones"] = n
            print(d, ": pylones :", n); time.sleep(5)
    if echecs: print("Departements en echec (donnees precedentes conservees) :", echecs)
    total = {c: [] for c in FICHIERS}
    for cat in FICHIERS:
        for e in base[cat].values():
            e["f"]["properties"]["dep"] = ",".join(sorted(e["deps"]))
            total[cat].append(e["f"])
    if any(total.values()):
        for cat, chemin in FICHIERS.items():
            if total[cat] or not os.path.exists(chemin):      # on n'ecrase jamais un fichier existant par une liste vide
                json.dump({"type": "FeatureCollection", "features": total[cat]}, open(chemin, "w", encoding="utf-8"), separators=(",", ":"))
        if total["tower"]: print("Pylones :", len(total["tower"]), "en", ecrire_pylones(total["tower"]), "fichiers")
        json.dump(statut, open(STATUT, "w", encoding="utf-8"), indent=1)
        from reseau import ecrire_versions_legeres
        ecrire_versions_legeres()                                 # versions allegees lues par la page
        print("TOTAL :", len(total["line"]), "lignes,", len(total["site"]), "postes,", len(total["cable"]), "liaisons souterraines,", len(total["tower"]), "pylones")
    else:
        print("Aucune donnee disponible : fichiers existants conserves.")

if __name__ == "__main__":
    main()
