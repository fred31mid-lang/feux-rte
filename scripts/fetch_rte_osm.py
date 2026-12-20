"""Recupere les lignes et postes haute tension (RTE) depuis OpenStreetMap (donnees d'OpenInfraMap)
pour les departements d'Occitanie, de Nouvelle-Aquitaine et le Cantal. Ecrit data/rte_lines.geojson
et data/rte_sites.geojson (a lancer rarement : le reseau change peu)."""
import json, re, time, requests

DEPTS = ["09","11","12","30","31","32","34","46","48","65","66","81","82",          # Occitanie
         "16","17","19","23","24","33","40","47","64","79","86","87",                # Nouvelle-Aquitaine
         "15"]                                                                       # Cantal
SERVEURS = ["https://overpass-api.de/api/interpreter", "https://overpass.private.coffee/api/interpreter"]
RTE = re.compile(r"\bRTE\b|r[ée]seau de transport d.?[ée]lectricit", re.I)
KV_MIN = 63

def requete(dep):
    return f"""[out:json][timeout:240];
area["boundary"="administrative"]["admin_level"="6"]["ref:INSEE"="{dep}"]->.a;
( way["power"="line"]["voltage"](area.a); way["power"="cable"]["voltage"](area.a); nwr["power"="substation"](area.a); );
out geom tags;"""

def telecharger(dep):
    for essai in range(3):
        for url in SERVEURS:
            try:
                r = requests.post(url, data={"data": requete(dep)}, timeout=300,
                                  headers={"User-Agent": "feux-rte-projet-perso"})
                if r.status_code == 200: return r.json().get("elements", [])
                print("  ", url.split("/")[2], "->", r.status_code)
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
    if t.get("power") == "cable" and t.get("location") == "overhead": return None   # cable aerien : traite comme ligne par ailleurs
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

if __name__ == "__main__":
    lignes, postes, cables, vus, echecs = [], [], [], set(), []
    for d in DEPTS:
        els = telecharger(d)
        if els is None: echecs.append(d); print(d, ": ECHEC"); continue
        n = 0
        for el in els:
            k = (el["type"], el["id"])
            if k in vus: continue
            vus.add(k); f = feature(el)
            if f: (lignes if f["properties"]["type"] == "line" else cables if f["properties"]["type"] == "cable" else postes).append(f); n += 1
        print(d, ":", len(els), "elements,", n, "gardes"); time.sleep(5)
    if echecs: print("Departements en echec (relancer) :", echecs)
    if lignes or postes or cables:
        for nom, liste in (("rte_lines", lignes), ("rte_sites", postes), ("rte_cables", cables)):
            json.dump({"type": "FeatureCollection", "features": liste}, open(f"data/{nom}.geojson", "w", encoding="utf-8"), separators=(",", ":"))
        print("TOTAL :", len(lignes), "lignes,", len(postes), "postes,", len(cables), "liaisons souterraines")
    else:
        print("Aucune donnee recuperee : fichiers existants conserves.")
