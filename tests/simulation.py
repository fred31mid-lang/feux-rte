"""Test de fonctionnement : detections Meteosat SIMULEES + reseau RTE SIMULE + vent SIMULE (50 km/h d'ouest).
Fait tourner le vrai programme (scripts/update.py) dans un dossier temporaire et ecrit le resultat dans data_test/.
Usage (depuis la racine du depot) : python tests/simulation.py"""
import os, sys, json, gzip, shutil, tempfile, threading, functools, http.server, runpy, datetime as dt
from pyproj import Transformer

DEPOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
to_l93 = Transformer.from_crs(4326, 2154, always_xy=True).transform
to_wgs = Transformer.from_crs(2154, 4326, always_xy=True).transform
now = dt.datetime.now(dt.timezone.utc).replace(second=0, microsecond=0)
now -= dt.timedelta(minutes=now.minute % 10)

# (nom, colonne, ligne, type d'ouvrage, distance km hotspot->ouvrage, kV, minutes depuis 1re detection)
SCENARIOS = [
    ("O1", 0, 0, "ligne", 6.0, 225, 240), ("O2", 0, 1, "site", 4.0, 0, 120), ("O3", 0, 2, "ligne", 2.0, 400, 60),
    ("O4", 1, 0, "site", 0.5, 0, 20),    ("F1", 1, 1, "site", 9.0, 0, 30),  ("F2", 1, 2, "site", 7.5, 0, 40)]
GRAND_FEU = ("O3", 9)                    # ce scenario est un grand incendie : 9 foyers supplementaires vers l'ouest -> un seul feu attendu
BX, BY = to_l93(0.75, 43.30)             # coin sud-ouest de la zone de test (Haute-Garonne / Gers)
DX, DY = 45000, 28000                    # ecart entre scenarios (m) : assez grand pour qu'ils ne s'influencent pas

def pos(c, r): return BX + c * DX, BY + r * DY
def feat(nom, geo, kv=None, typ=None): return {"type": "Feature", "properties": {"nom": nom, "tension_kv": kv, "type": typ}, "geometry": geo}
def ll(x, y): lo, la = to_wgs(x, y); return [round(lo, 6), round(la, 6)]

def construire(w):
    lignes, sites, hot = [], [], []
    for nom, c, r, typ, d, kv, mn in SCENARIOS:
        x, y = pos(c, r); hot.append((nom, ll(x, y), mn))
        if typ == "ligne":
            lignes.append(feat(f"Ligne {kv} kV ({nom})", {"type": "LineString", "coordinates": [ll(x + d * 1000, y - 4000), ll(x + d * 1000, y + 4000)]}, kv, "line"))
        else:                                                  # poste : carre de 600 m dont le bord ouest est a d km
            x1, x2 = x + d * 1000, x + d * 1000 + 600
            sites.append(feat(f"Poste simule {nom}", {"type": "Polygon", "coordinates": [[ll(x1, y - 300), ll(x2, y - 300), ll(x2, y + 300), ll(x1, y + 300), ll(x1, y - 300)]]}, None, "substation"))
    fc = lambda l: {"type": "FeatureCollection", "features": l}
    os.makedirs("data/pylones")                                # un pylone tous les 400 m sur chaque ligne, numerotes a partir de 40
    axes = [(pos(c, r)[0] + d * 1000, pos(c, r)[1]) for _, c, r, typ, d, _, _ in SCENARIOS if typ == "ligne"]
    json.dump([[*reversed(ll(x, y - 4000 + 400 * k)), str(40 + k)] for x, y in axes for k in range(21)], open("data/pylones/0_0.json", "w"))
    json.dump(fc(lignes), open("data/rte_lines.geojson", "w")); json.dump(fc(sites), open("data/rte_sites.geojson", "w")); json.dump(fc([]), open("data/rte_cables.geojson", "w"))
    return hot

# scenarios egalement vus par un satellite NASA (recoupement) : O3 par VIIRS_SNPP, F1 par MODIS_NRT
VUS_NASA = {"O3": "VIIRS_SNPP_NRT", "F1": "MODIS_NRT"}

def csv_firms(source, hot):
    l = ["latitude,longitude,acq_date,acq_time,confidence,frp"]
    for nom, (lo, la), mn in hot:
        if VUS_NASA.get(nom) == source:
            t = now - dt.timedelta(minutes=mn)
            l.append(f"{la},{lo},{t:%Y-%m-%d},{t:%H%M},n,15.0")
    return "\n".join(l) + "\n"

def serveur_meteosat(hot, racine):
    """Faux serveur LSA SAF : un fichier CSV.gz toutes les 10 min pendant 4 h, au format du produit MTG FRP-PIXEL."""
    for k in range(0, 25):
        ts = now - dt.timedelta(minutes=10 * k)
        lignes = ["LATITUDE,LONGITUDE,FRP,FRP_UNCERTAINTY,CONFIDENCE"]
        for nom, (lo, la), mn in hot:
            if k * 10 <= mn:                                                                  # le feu est visible depuis sa 1re detection
                for i in range(1 + (GRAND_FEU[1] if nom == GRAND_FEU[0] else 0)): lignes.append(f"{la},{round(lo - 0.02 * i, 6)},{20 + len(nom)},3,0.9")
        if k == 0:
            lignes.append("43.84,4.36,25,3,0.9")         # Gard (departement exclu) : doit etre ignore
            lignes.append("43.60,1.10,25,3,0.1")         # faible confiance : doit etre ignore
        d = os.path.join(racine, "PRODUCTS/MTG/MTFRPPixel", ts.strftime("%Y/%m/%d")); os.makedirs(d, exist_ok=True)
        open(os.path.join(d, f"LSA-509_MTG_MTFRPPIXEL-ListProduct_MTG-FD_{ts:%Y%m%d%H%M}.csv.gz"), "wb").write(gzip.compress("\n".join(lignes).encode()))
        open(os.path.join(d, f"LSA-509_MTG_MTFRPPIXEL_MTG-FD_{ts:%Y%m%d%H%M}.nc"), "wb").write(b"x")
    class H(http.server.SimpleHTTPRequestHandler):
        def do_GET(self):
            p = self.path.split("/")
            if p[1] == "mdf":                                   # faux bulletin "Meteo des forets" publie hier
                hier = now - dt.timedelta(days=1); b = ("date,num_dep,niveau_j1,niveau_j2,nom_dep\n" + "".join(f"{hier:%Y-%m-%d}T16:50:00+02:00,{d},{1 + i % 4},2,x\n" for i, d in enumerate(["31", "32", "33", "40"]))).encode()
                self.send_response(200); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
            elif p[1] == "v2":                                  # faux adsb.lol : un Dash bas pres du feu isole O4, un avion de ligne a ignorer
                lo, la = next(c for n, c, _ in hot if n == "O4"); b = json.dumps({"ac": [{"hex": "3b7b3e", "r": "F-ZBMJ", "t": "DH8D", "flight": "MILAN77 ", "alt_baro": 1000, "lat": la + 0.01, "lon": lo, "track": 45, "seen_pos": 2},
                                 {"hex": "4d00f4", "r": "LX-LGA", "t": "DH8D", "alt_baro": 900, "lat": la, "lon": lo}]}).encode()
                self.send_response(200); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
            elif p[1] == "dispo":                               # dates des dernieres donnees de chaque satellite
                b = ("data_id,min_date,max_date\n" + "".join(f"{s}_NRT,2024-01-01,{now:%Y-%m-%d}\n" for s in ("MODIS", "VIIRS_SNPP", "VIIRS_NOAA20", "VIIRS_NOAA21"))).encode()
                self.send_response(200); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
            elif len(p) > 4 and p[1] == "firms":                  # faux serveur NASA FIRMS : /firms/<cle>/<source>/<bbox>/2
                b = csv_firms(p[3], hot).encode(); self.send_response(200); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
            else: super().do_GET()
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(H, directory=racine))
    srv.RequestHandlerClass.log_message = lambda *a: None
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv

def main():
    tmp = tempfile.mkdtemp(); os.chdir(tmp); os.makedirs("data")
    shutil.copy(f"{DEPOT}/data/departements_france.geojson", "data/"); shutil.copytree(f"{DEPOT}/config", "config")
    shutil.copytree(f"{DEPOT}/scripts", "scripts")
    hot = construire(None)
    srv = serveur_meteosat(hot, os.path.join(tmp, "lsa"))
    os.environ.update(FIRMS_MAP_KEY="simulation", LSA_USER="u", LSA_PASS="p",
                      LSA_BASE=f"http://127.0.0.1:{srv.server_address[1]}/PRODUCTS/MTG/MTFRPPixel/", FIRMS_BASE=f"http://127.0.0.1:{srv.server_address[1]}/firms", FIRMS_DISPO=f"http://127.0.0.1:{srv.server_address[1]}/dispo", MDF_BASE=f"http://127.0.0.1:{srv.server_address[1]}/mdf", ADSB_BASE=f"http://127.0.0.1:{srv.server_address[1]}", SORTIE="data")
    sys.path.insert(0, os.path.join(tmp, "scripts")); import forecast, avions
    avions.trier.__defaults__ = (lambda pts: [100] * len(pts),)      # relief simule
    orig = forecast.prevoir                                    # vent simule : 50 km/h, direction 270 (ouest), humidite 40 %
    forecast.prevoir = lambda *a, **k: orig(*a, fetch=lambda pts: [{"v": [50.0] * 7, "d": [270.0] * 7, "rh": [40.0] * 7} for _ in pts], **k)
    orig_g = forecast.grille_vent                              # champ de vent de DEMONSTRATION pour les fleches (vitesse 5 -> 90 km/h d'ouest en est)
    def vent_demo(pts, heures=13):
        import math
        t0 = now.strftime("%Y-%m-%dT%H:00"); out = []
        for la, lo in pts:
            v0 = 5 + (lo + 2) / 6 * 85; d0 = 200 + (la - 42) * 12
            fac = [1 + .3 * math.sin(i / 2.0) for i in range(heures)]
            out.append({"v": [min(95.0, v0 * f) for f in fac], "d": [(d0 + 6 * i) % 360 for i in range(heures)], "rh": [40.0] * heures,
                        "g": [min(130.0, v0 * f * 1.4) for f in fac], "t": t0})
        return out
    forecast.grille_vent = lambda zone, chemin: orig_g(zone, chemin, fetch=vent_demo)
    runpy.run_path("scripts/update.py", run_name="__main__")
    out = os.path.join(DEPOT, "data_test"); os.makedirs(out, exist_ok=True)
    __import__("reseau").ecrire_versions_legeres()
    for f in ("hotspots.json", "forecast.json", "analyse.json", "historique.json", "danger.json", "vent.json", "avions.json", "rte_lines_sw.json", "rte_sites_sw.json", "rte_cables_sw.json"): shutil.copy(f"data/{f}", out)
    verifier(json.load(open("data/hotspots.json")), json.load(open("data/forecast.json")), json.load(open("data/danger.json")), json.load(open("data/analyse.json"))["feux"])
    print("Resultats ecrits dans", out)

def verifier(hot, prev, danger, ana):
    """Le resultat de la simulation doit correspondre aux scenarios ; sinon le test automatique echoue."""
    pts = {p["ouvrages"][0]["n"][-3:].strip(" ()"): p for p in hot["points"]}
    assert all(hot["sources"].values()) and hot["muets"] == {}, (hot["sources"], hot["muets"])
    assert len(hot["points"]) == len(SCENARIOS), f"{len(SCENARIOS)} feux attendus, {len(hot['points'])} obtenus"
    for nom, _, _, _, d, kv, _ in SCENARIOS: assert abs(pts[nom]["dist_km"] - d) < 0.15, (nom, d, pts[nom]["dist_km"])
    assert pts["O3"]["nc"] >= 8 and pts["O3"]["confirm"] == 2 and hot["points"][0] is pts["O3"], "grand feu pres du 400 kV : un seul feu, en tete de liste"
    assert {a["id"] for a in prev["alertes"]} == {p["id"] for p in hot["points"]}
    assert next(a for a in prev["alertes"] if a["id"] == pts["F1"]["id"])["approche"][-1]["d"] == 0, "F1 (9 km sous le vent) doit etre atteint en 6 h"
    assert danger["saison"] and danger["auj"]["33"] == 3 and danger["demain"]["33"] == 2, danger
    o3 = ana[pts["O3"]["id"]]; assert set(ana) == {p["id"] for p in hot["points"]}
    assert o3["surface"]["src"] == "VIIRS" and o3["surface"]["ha"] < 20 and "ha" not in ana[pts["O1"]["id"]]["surface"], "pas de surface annoncee d'apres Meteosat seul"
    assert o3["fumee"] is None and o3["vent"]["v"] == 50, "a 2 km : pas de fumee signalee"
    f4 = ana[pts["O4"]["id"]]["fumee"]["ouvrages"]; assert [(o["n"], o["d"]) for o in f4] == [("Poste simule O4", 0.5)], f4
    t = o3["troncons"][0]; assert t["kv"] == 400 and 0 < t["2"]["km"] <= t["6"]["km"] <= 8 and t["6"]["pyl"] >= t["2"]["pyl"] > 0 and " à " in t["6"]["num"], t
    assert ana[pts["O1"]["id"]]["approche"][0]["etat"] == "stable" and o3["approche"][0]["etat"] is None, "4 h d'images : stable ; 1 h : trop tot pour conclure"
    print("Verifications : tout est conforme")

if __name__ == "__main__": main()
