"""Tests rapides du suivi des feux (sans reseau). Usage : python tests/test_feux.py"""
import os, sys, json, datetime as dt
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import numpy as np
import shapely
from shapely.strtree import STRtree
import analyse, avions, feux, forecast, update
from reseau import to_l93

NOW = dt.datetime(2026, 7, 24, 12, 0, tzinfo=dt.timezone.utc)
forecast._VEG["data/vegetation.npz"] = None                      # vitesses non corrigees, sauf dans test_vegetation
def det(la, lo, h, src="MTG", frp=20.0):
    t = NOW - dt.timedelta(hours=h); return {"lat": la, "lon": lo, "date": f"{t:%Y-%m-%d}", "hhmm": f"{t:%H%M}", "src": src, "frp": frp, "conf": "90"}
def ligne(la, lo, dkm, nom, kv):                                # ligne nord-sud a dkm a l'est du point
    x, y = to_l93(lo, la); return (shapely.LineString([(x + dkm * 1000, y - 3000), (x + dkm * 1000, y + 3000)]), nom, kv)
OUV = [ligne(44.8, -1.0, 1, "L63", 63), ligne(44.8, -1.0, 3, "L400", 400), ligne(43.5, 1.0, 2, "L225", 225)]
TREE = STRtree([o[0] for o in OUV])
def run(dets, now=NOW, prec=(), **k): return feux.construire(dets, now, OUV, TREE, prec, **k)

def test_feu_long_reste_actif():
    a, h, _ = run([det(44.8, -1.0, i / 2) for i in range(60)])
    assert len(a) == 1 and a[0]["utc"] == "2026-07-23 06:30" and a[0]["der"] == "2026-07-24 12:00"
def test_grand_feu_regroupe_et_feux_eloignes_separes():
    a, _, _ = run([det(44.8, -1.0 - 0.02 * i, 1) for i in range(12)] + [det(43.5, 1.0, 1)])
    assert sorted(f["nc"] for f in a) == [1, 12]
def test_identifiant_stable():                                 # minuit, croissance, puis sortie des premieres detections de la fenetre de 72 h
    dets = [det(44.8, -1.0 - 0.02 * (i // 8), 96 - i) for i in range(97)]; ids, prec = set(), []
    for h in range(90, -1, -6):
        now = NOW - dt.timedelta(hours=h); a, _, prec = run([d for d in dets if feux.instant(d) <= now], now, prec); ids |= {f["id"] for f in a}
        assert len(a) == 1
    assert len(ids) == 1 and a[0]["utc"] == "2026-07-20 12:00", (ids, a[0]["utc"])
def test_fusion_garde_le_plus_ancien():
    d1 = [det(44.8, -1.0, 10)]; d2 = [det(44.8, -1.06, 8)]; now = NOW - dt.timedelta(hours=7)
    a, _, prec = run(d1 + d2, now); assert len(a) == 2
    b, _, _ = run(d1 + d2 + [det(44.8, -1.02, 1), det(44.8, -1.04, 1)], NOW, prec); assert len(b) == 1 and b[0]["id"] == min(a, key=lambda f: f["utc"])["id"]
def test_reprise_apres_longue_pause_est_un_nouveau_feu():
    a, h, prec = run([det(44.8, -1.0, 40)], NOW - dt.timedelta(hours=39)); b, h, _ = run([det(44.8, -1.0, 40), det(44.8, -1.0, 1)], NOW, prec)
    assert len(b) == 1 and len(h) == 2 and b[0]["id"] != a[0]["id"]
def test_passages_nasa_espaces_de_12_h():
    a, _, _ = run([det(44.8, -1.0, 13, "VIIRS_NOAA20"), det(44.8, -1.0, 1, "VIIRS_NOAA20")]); assert len(a) == 1 and a[0]["utc"] == "2026-07-23 23:00"
def test_priorite_haute_tension():
    a, _, _ = run([det(44.8, -1.0, 1)]); assert a[0]["ouvrage"] == "L63" and a[0]["ouvrages"][0]["n"] == "L400"
    assert feux.priorite(400, 4.9, 0, 0, None, 0) > feux.priorite(63, 4.9, 2, 1000, 0, 60)
def test_vent_vers_ouvrage():
    f = lambda d: run([det(44.8, -1.0, 1)], vent_a=lambda la, lo: {"v": 40, "d": d})[0][0]["score"]
    assert f(270) > f(90)                                          # vent d'ouest : pousse vers les lignes situees a l'est
def test_affichage_16_h():                                     # assez long pour couvrir l'intervalle entre deux passages NASA, delai compris
    assert len(run([det(44.8, -1.0, 15.5)])[0]) == 1 and run([det(44.8, -1.0, 16.5)])[0] == []
    page = open(os.path.join(os.path.dirname(__file__), "..", "index.html"), encoding="utf-8").read()
    assert f"AGE_MAX={feux.ACTIF_H}," in page, "ACTIF_H (scripts/feux.py) et AGE_MAX (index.html) doivent etre egaux"
def test_historique_72_h():
    h = feux.historique([det(44.8, -1.0, 71), det(44.8, -1.0, 75), det(44.8, -1.0, 0)], NOW); assert [r[2] for r in h["h"]] == [1, 72]
def test_exclusions():
    ex = feux.valider_exclusions([{"nom": "Usine", "lat": 44.8, "lon": -1.0, "rayon_km": 50}, {"lat": "x"}, 3])
    assert len(ex) == 1 and ex[0]["rayon_km"] == 3.0 and feux.hors_exclusions([det(44.8, -1.0, 1), det(44.9, -1.0, 1)], ex)[1] == 1
    assert feux.valider_exclusions({"a": 1}) == []
def test_danger():
    csv = "date;num_dep;niveau_j1;niveau_j2\n2026-07-22T16:50:00+02:00;33;3;4\n2026-07-23T16:50:00+02:00;33;2;1\n"
    d = update.lire_danger(csv, NOW); assert d["auj"] == {"33": 2} and d["demain"] == {"33": 1} and not update.lire_danger(csv, NOW + dt.timedelta(days=90))["saison"]
def test_grand_feu_menace_un_second_ouvrage():
    a, _, _ = run([det(44.8, -1.0, 1), det(44.8, -1.02, 1)]); loin = OUV + [ligne(44.8, -1.0, 12, "LOIN225", 225)]
    vent = lambda pts: [{"v": [50.0] * 7, "d": [270.0] * 7, "rh": [25.0] * 7} for _ in pts]
    p = forecast.prevoir(a, loin, STRtree([o[0] for o in loin]), fetch=vent, now=NOW)["alertes"][0]
    x = next(o for o in p["atteints"] if o["o"] == "LOIN225"); assert 2 <= x["h"] <= 6 and 11 < x["d0"] < 13 and p["atteints"][0]["h"] == 1
VENT = lambda pts: [{"v": [30.0] * 25, "d": [270.0] * 25, "rh": [40.0] * 25, "t": (NOW - dt.timedelta(hours=17)).strftime("%Y-%m-%dT%H:00")} for _ in pts]
def km2(dets, image=NOW, h="1"):                                # surface (km2) de la zone prevue a h heures, et heures de depart
    a, _, _ = run(dets); p = forecast.prevoir(a, OUV, TREE, fetch=VENT, now=NOW, image_mtg=image)["alertes"]
    return sum(shapely.Polygon([to_l93(*c) for c in x["cones"][h]]).area for x in p) / 1e6, p[0]["depart"]
def test_prevision_part_de_l_heure_de_l_image():
    neuf, _ = km2([det(44.8, -1.0, 0, "VIIRS_SNPP")]); vieux, d = km2([det(44.8, -1.0, 10, "VIIRS_SNPP")])
    assert vieux > 5 * neuf and d[0].startswith("2026-07-24T02:00")
def test_meteosat_recent_evite_de_prolonger_les_vieux_foyers():
    nasa = [det(44.8, -1.0 - 0.02 * i, 10, "VIIRS_SNPP") for i in range(6)]; mtg = [det(44.8, -1.0, i / 6) for i in range(60)]
    seul, _ = km2(nasa); mixte, d = km2(nasa + mtg); assert mixte < 0.4 * seul and d[0].startswith("2026-07-24T12:00")
def test_meteosat_muet_puis_en_panne():
    dets = [det(44.8, -1.0, 9 + i / 6) for i in range(6)]
    _, d = km2(dets); assert d[0].startswith("2026-07-24T09:00")                            # images recues mais feu plus vu : 3 h au plus
    _, d = km2(dets, None); assert d[0].startswith("2026-07-24T03:00")                      # Meteosat en panne : on repart de la derniere observation
def test_nasa_plus_recente_que_meteosat():
    _, d = km2([det(44.8, -1.0, 2), det(44.8, -1.0, 1, "VIIRS_SNPP")]); assert d == ["2026-07-24T11:00:00+00:00"] * 2
def test_precision_propre_a_chaque_satellite():
    v, _ = km2([det(44.8, -1.0, 0, "VIIRS_SNPP")]); m, _ = km2([det(44.8, -1.0, 0)]); assert m > 2 * v
def test_source_du_vent():
    class R:
        status_code = 200
        def raise_for_status(self): pass
        def json(self): return {"hourly": {k: [10.0] for k in ("wind_speed_10m", "wind_direction_10m", "wind_gusts_10m", "relative_humidity_2m")} | {"time": ["2026-07-24T12:00"]}}
    def get(panne):
        def g(url, **k):
            if panne and url.endswith("meteofrance"): raise OSError("panne")
            return R()
        return g
    vrai = forecast.requests.get
    try:
        for panne, attendu in ((False, "mf"), (True, "secours")):
            forecast.requests.get = get(panne); assert forecast.source_vent(forecast.fetch_vent([(44.8, -1.0)])) == attendu
    finally: forecast.requests.get = vrai
    assert forecast.source_vent([{"src": "mf"}, {"src": "secours"}]) == "secours" and forecast.source_vent([{}]) is None
def test_vent_refuse_puis_nouvel_essai():
    class R:
        def __init__(self, code): self.status_code, self.text = code, "limite"
        def raise_for_status(self): pass
        def json(self): return {"hourly": {k: [10.0] for k in ("wind_speed_10m", "wind_direction_10m", "wind_gusts_10m", "relative_humidity_2m")} | {"time": ["2026-07-24T12:00"]}}
    vrais, codes, pauses = (forecast.requests.get, forecast.time.sleep), [429, 429, 200], []
    try:
        forecast.time.sleep = pauses.append
        forecast.requests.get = lambda *a, **k: R(codes.pop(0)); assert forecast.fetch_vent([(44.8, -1.0)])[0]["src"] == "mf" and pauses == [5]
        forecast.requests.get = lambda *a, **k: R(429); assert forecast.fetch_vent([(44.8, -1.0)]) is None and pauses == [5, 5, 15]
    finally: forecast.requests.get, forecast.time.sleep = vrais
def test_vent_en_panne_reprend_le_dernier_releve():
    m, panne = {}, lambda pts: None; ici, loin = det(44.8, -1.0, 1, "VIIRS_SNPP"), det(45.4, -0.2, 1, "VIIRS_SNPP")
    def prev(dets, fetch, minutes=0):
        now = NOW + dt.timedelta(minutes=minutes); a, _, _ = run(dets, now); d = {}; return forecast.prevoir(a, OUV, TREE, fetch=fetch, now=now, memoire=m, detail=d), d
    p, _ = prev([ici], panne); assert p["ok"] is False and not p["alertes"], "aucun vent connu"
    p, _ = prev([ici], VENT); assert p["ok"] and p["alertes"] and "vent_maj" not in p and m["maj"] == NOW.isoformat()
    m.update(json.loads(json.dumps(m)))                                                     # comme apres enregistrement dans vent_feux.json
    for t in (5, 55): p, d = prev([ici], panne, t); assert p["ok"] and p["alertes"] and p["vent_maj"] == NOW.isoformat() and p["sans_vent"] == 0 and d, t
    p, _ = prev([ici], panne, 65); assert p["ok"] is False and not p["alertes"], "au-dela d'une heure, plus de prevision"
    p, _ = prev([ici], VENT, 70); assert "vent_maj" not in p and m["maj"] > NOW.isoformat(), "retour a la normale"
    f = [{**run([x])[0][0], "dist_km": 3} for x in (ici, loin)]; p = forecast.prevoir(f, OUV, TREE, fetch=panne, now=NOW + dt.timedelta(minutes=75), memoire=m); assert p["ok"] and p["sans_vent"] == 1
def test_vegetation():
    x, y = to_l93(-1.0, 44.8); o, n = int(x // 1000 * 1000) - 50000, int(y // 1000 * 1000) + 50000
    def avec(*p):
        parts = np.tile(np.array(p, np.uint8), (100, 100, 1)); a, _, _ = run([det(44.8, -1.0, 0, "VIIRS_SNPP")]); forecast._VEG["data/vegetation.npz"] = (parts, o, n, 1000)
        try: r = forecast.prevoir(a, OUV, TREE, fetch=VENT, now=NOW)["alertes"][0]
        finally: forecast._VEG["data/vegetation.npz"] = None
        return r["veg"], r["approche"][0]["r"], shapely.Polygon([to_l93(*c) for c in r["cones"]["6"]]).area
    inconnu, r0, a0 = avec(255, 255, 255, 255, 255); assert inconnu == {"c": 1.0, "t": None, "p": None}      # mer, etranger : pas de correction
    pins, r1, a1 = avec(0, 100, 0, 0, 0); assert pins == {"c": 1.35, "t": "pins et conifères", "p": 100} and abs(r1 / r0 - 1.35) < .02 and a1 > a0
    champs, r2, a2 = avec(100, 0, 0, 0, 0); assert champs["c"] == 0.7 and champs["t"] == "hors forêt" and a2 < a0      # jamais moins de 0,7
    assert avec(0, 0, 0, 100, 0)[0]["c"] == 1.0
def test_vent_qui_tourne():
    w = forecast.heures_vent({"v": [30.0] * 4, "d": [270.0, 270.0, 0.0, 0.0], "rh": [40.0] * 4, "t": "2026-07-24T08:00"}, NOW)
    b = forecast.avancer(None, 0, w, NOW - dt.timedelta(hours=4), NOW)[0].bounds; assert b[2] > 2000 and b[1] < -2000      # vers l'est puis vers le sud
def ana(dets, now=NOW, memoire=None, vent=VENT, pylones=None):
    m0, prec = memoire or ({}, ()); detail, prevu = {}, {}; a, _, suivi = run(dets, now, prec, detail=detail); forecast.prevoir(a, OUV, TREE, fetch=vent, now=now, detail=prevu)
    m = analyse.reprendre(m0, detail); r = analyse.analyser(a, {i: d["obs"] for i, d in detail.items()}, prevu, OUV, TREE, now, m, pylones); return r["feux"][a[0]["id"]], (m, suivi)
def test_approche_et_eloignement():                             # la ligne L400 est a 3 km a l'est : 0,0125 degre = 1 km
    pas = lambda s: [det(44.8, -1.03 + s * 0.0063 * i, 5 - i / 2) for i in range(11)]
    a = ana(pas(1))[0]["approche"][0]; assert a["n"] == "L400" and a["etat"] == "approche" and 0.7 < a["v"] < 1.2, a
    b = ana(pas(-1))[0]["approche"][0]; assert b["etat"] == "eloigne"
    c = ana([det(44.8, -1.0 + 0.004 * (i % 2), 5 - i / 2) for i in range(11)])[0]["approche"][0]; assert c["etat"] == "stable"      # 300 m d'ecart : moins que la precision
    d = ana([det(44.8, -1.0, 1, "VIIRS_SNPP")])[0]["approche"][0]; assert d["etat"] is None
def test_approche_nasa_sur_deux_passages():
    a = ana([det(44.8, -1.05, 12, "VIIRS_SNPP"), det(44.8, -1.0, 0.5, "VIIRS_NOAA20"), det(44.8, -1.001, 0, "VIIRS_NOAA21"), det(44.8, -1.025, 6, "VIIRS_SNPP")])[0]["approche"][0]
    assert a["etat"] == "approche" and a["fam"] == "NASA" and 0.2 < a["v"] < 0.5 and len(a["serie"]) == 3, a
def test_surface_conservee_au_dela_de_72_h():
    v = [det(44.8 + 0.004 * (i % 12), -1.0 + 0.012 * (i // 12), 80 - i / 2, "VIIRS_SNPP") for i in range(160)]; m, ha = None, []
    for h in (60, 30, 0):
        now = NOW - dt.timedelta(hours=h); r, m = ana([d for d in v if feux.instant(d) <= now], now, m); ha.append(r["surface"]["ha"])
    assert ha == sorted(ha) and ha[0] > 100 and len(next(iter(m[0].values()))) >= 155 and ana(v)[0]["surface"]["ha"] < ha[-1], ha
    assert ana([d for d in v if feux.instant(d) <= NOW], NOW, m)[0]["surface"]["ha"] == ha[-1], "le meme calcul repete ne doit pas faire grossir le feu"
def test_surface_absente_avec_meteosat_seul():
    s = ana([det(44.8, -1.0, i / 6) for i in range(30)])[0]["surface"]; assert s["src"] == "MTG" and "ha" not in s and s["contour"]
def test_fumee_sous_le_vent_seulement():
    n = lambda d, v=30.0, lon=-0.9975: [o["n"] for o in (ana([det(44.8, lon, 0, "VIIRS_SNPP")], vent=lambda pts: [{"v": [v] * 25, "d": [d] * 25, "rh": [40.0] * 25, "t": "2026-07-23T19:00"} for _ in pts])[0]["fumee"] or {"ouvrages": []})["ouvrages"]]
    assert n(270.0) == ["L63"], "L63 est a 0,8 km sous le vent ; L400, a 2,8 km, est trop loin"
    assert n(90.0) == [] and n(0.0) == [] and n(90.0, 2.0) == ["L63"]
    assert n(270.0, 60.0, -1.005) == [] and n(270.0, 2.0, -1.005) == [], "foyer a 1,4 km : pas de fumee, meme par vent fort"
def test_numeros_de_pylones():
    assert analyse.numeros(["47", "45", "46", "", "52", "12bis", "PARENTIS"]) == "45 à 47, 52, 12bis" and analyse.numeros([]) == "" and analyse.numeros(["3", "4"]) == "3, 4"
def test_troncon_expose():
    x, y = to_l93(-1.0, 44.8); p = (STRtree([shapely.Point(x + 1000, y + 100 * k) for k in range(-30, 31)]), [str(100 + k) for k in range(61)])
    t = next(t for t in ana([det(44.8, -1.0, 0, "VIIRS_SNPP")], pylones=p)[0]["troncons"] if t["n"] == "L63"); assert 0 < t["2"]["km"] <= t["6"]["km"] <= 6 and abs(t["2"]["pyl"] - 10 * t["2"]["km"]) <= 2, t
def test_confirmation():
    c = lambda dets: run(dets)[0][0]["confirm"]
    assert c([det(44.8, -1.0, 0)]) == 0, "une seule image : isole, sans alarme"
    assert c([det(44.8, -1.0, 1 / 6), det(44.8, -1.0, 0)]) == 1, "deux images Meteosat a 10 min : confirme"
    assert c([det(44.8, -1.0, 0), det(44.81, -1.0, 0)]) == 0, "deux pixels de la meme image ne confirment pas"
    assert c([det(44.8, -1.0, 0), det(44.8, -1.0, 0, "VIIRS_SNPP")]) == 2
def test_avion_confirme_un_feu_isole():
    vol = lambda **k: {"r": "F-ZBMJ", "t": "DH8D", "lat": 44.82, "lon": -1.0, "alt_baro": 800, "seen_pos": 5, **k}; sol = lambda pts: [20] * len(pts)
    bas = lambda *v: [x for x in avions.trier(list(v), NOW, sol) if x["bas"]]
    assert len(bas(vol())) == 1 and bas(vol(alt_baro=6000)) == [] and bas(vol(alt_baro="ground")) == [] and avions.trier([vol(r="LX-LGA"), vol(t="A320")], NOW, sol) == []
    assert bas(vol(lat=44.828, lon=-0.715)) == [], "au-dessus d'un aerodrome"
    assert len([x for x in avions.trier([vol(alt_baro=4500)], NOW, lambda p: [1200]) if x["bas"]]) == 1, "en montagne, c'est la hauteur au-dessus du sol qui compte"
    c = lambda p, d=[det(44.8, -1.0, 1, "VIIRS_SNPP")]: run(d, passages_avions=p)[0][0]
    p = bas(vol()); f = c(p); assert f["confirm"] == 1 and f["avion"]["r"] == "F-ZBMJ" and f["avion"]["d"] < 3
    assert c([])["confirm"] == 0 and c([{**p[0], "la": 44.9}])["confirm"] == 0 and c([{**p[0], "t": "2020-01-01 00:00"}])["confirm"] == 0
    assert c(p, [det(44.8, -1.0, 1, "VIIRS_SNPP"), det(44.8, -1.0, 0)])["confirm"] == 2, "un feu deja recoupe le reste"
def test_avions_en_panne():
    vrai = avions.requests.get; avions.requests.get = lambda *a, **k: (_ for _ in ()).throw(OSError("panne"))
    try: r = avions.relever({"passages": [{"t": (NOW - dt.timedelta(hours=1)).strftime("%Y-%m-%d %H:%M")}, {"t": "2020-01-01 00:00"}]}, NOW)
    finally: avions.requests.get = vrai
    assert r["ok"] is False and len(r["passages"]) == 1
def test_poste_sans_nom():
    import fetch_rte_osm as fr; from reseau import libelle, de
    carre = lambda x, y, d=.001: {"type": "Polygon", "coordinates": [[[x, y], [x + d, y], [x + d, y + d], [x, y + d], [x, y]]]}
    lig = lambda kv, *c: {"type": "Feature", "properties": {"tension_kv": kv}, "geometry": {"type": "LineString", "coordinates": c}}
    pos = lambda n, x, kv, i: {"type": "Feature", "properties": {"nom": n, "type": "substation", "tension_kv": kv, "osm": i}, "geometry": carre(x, 44.0)}
    P = [pos("(sans nom)", 1.0, 63.0, "a"), pos("Poste de X", 1.1, 63.0, "b"), pos("(sans nom)", 1.2, 90.0, "c")]
    L = [lig(63.0, [1.0005, 44.0005], [1.05, 44.0]), lig(225.0, [1.0005, 44.0], [1.1005, 44.0]), lig(400.0, [.9, 44.0005], [1.09, 44.0005])]      # la 400 kV passe au-dessus sans s'arreter
    appels = []; fr.completer_postes(P, L, {"c": "Le Fousseret"}, chercher=lambda la, lo: appels.append(1) or "Albi")
    assert [libelle(f["properties"]) for f in P] == ["Poste 225 kV (commune d'Albi)", "Poste de X", "Poste 90 kV (commune du Fousseret)"] and len(appels) == 1
    fr.completer_postes(P, L, {}, chercher=lambda la, lo: None); assert libelle(P[0]["properties"]) == "Poste 225 kV (sans nom)"
    assert [de(x) for x in ("Limoux", "Les Cabannes", "L'Isle-Jourdain", "Hagetmau", "Escource")] == ["de Limoux", "des Cabannes", "de L'Isle-Jourdain", "de Hagetmau", "d'Escource"]
def test_noms_des_liaisons():
    import noms; from reseau import libelle
    P = {"COLAYRAC", "PONT-DU-CASSE", "BREUIL (LE)", "MOLE (LA)", "ST-GIRONS"}
    assert noms.rediger({"LIAISON 63kV N0 1 COLAYRAC-PONT-DU-CASSE"}, P) == "Liaison 63 kV n° 1 Colayrac - Pont-du-Casse"
    assert noms.rediger({"LIAISON 225kV N0 1 BREUIL (LE)- MOLE (LA)", "LIAISON 225kV N0 2 BREUIL (LE)- MOLE (LA)"}, P, sur=False) == "Liaison 225 kV n° 1 ou 2 Le Breuil - La Mole"
    carre = lambda x, y=44.0, d=.001: {"type": "Polygon", "coordinates": [[[x, y], [x + d, y], [x + d, y + d], [x, y + d], [x, y]]]}
    pos = lambda n, x, i, c=None, y=44.0: {"properties": {"nom": n, "type": "substation", "osm": f"way/{i}"} | ({"commune": c} if c else {}), "geometry": carre(x, y)}
    lig = lambda i, *c, nom="(sans nom)", kv=63.0: {"properties": {"nom": nom, "type": "line", "tension_kv": kv, "osm": f"way/{i}"}, "geometry": {"type": "LineString", "coordinates": c}}
    A, B, C, D = [1.0005, 44.0005], [1.1005, 44.0005], [1.2005, 44.0005], [1.3005, 44.0005]
    postes = [pos("Poste électrique de Limoux", 1.0, 1), pos("(sans nom)", 1.1, 2, "Quillan"), pos("Poste électrique du Teich", 1.2, 3), pos("(sans nom)", 1.3, 4, "Foix")]
    codes = {"X1": "LIAISON 63kV N0 1 LIMOUX-QUILLAN", "X2": "LIAISON 225kV N0 1 LIMOUX-FOIX", "X3": "LIAISON 63kV N0 3 QUILLAN-FOIX-AILLEURS"}
    M = [1.05, 44.0005]; L = lambda: [lig(10, A, M), lig(11, M, B), lig(12, A, D, kv=225.0), lig(13, B, C), lig(14, A, B, nom="Ma ligne"), lig(15, [1.0002, 44.0002], [1.0008, 44.0008]), lig(16, B, D)]
    it = noms.itineraires([{"tags": {"ref:FR:RTE": "X2"}, "members": [{"type": "way", "ref": 12}]}], codes); l = L(); noms.nommer(l, postes, codes, ["LIMOUX", "QUILLAN", "FOIX"], it)
    assert [libelle(f["properties"]) for f in l] == ["Liaison 63 kV n° 1 Limoux - Quillan"] * 2 + ["Liaison 225 kV n° 1 Limoux - Foix", "Ligne 63 kV (entre Le Teich et Quillan)", "Ma ligne", "Ligne 63 kV (au poste de Limoux)", "Ligne 63 kV (entre Foix et Quillan)"], [libelle(f["properties"]) for f in l]
    anciens = {f["properties"]["osm"]: f["properties"]["nom_rte"] for f in l if "nom_rte" in f["properties"]}; l = L(); noms.nommer(l, postes, {}, [], {}, anciens)      # liste RTE en panne : noms conserves
    assert libelle(l[2]["properties"]) == "Liaison 225 kV n° 1 Limoux - Foix" and libelle(l[0]["properties"]) == "Liaison 63 kV n° 1 Limoux - Quillan"
def test_satellite_muet():
    class R:
        text = "data_id,min_date,max_date\nMODIS_NRT,2026-01-01,2026-07-24\nVIIRS_SNPP_NRT,2026-01-01,2026-07-10\nVIIRS_NOAA20_NRT,2026-01-01,2026-07-22\nVIIRS_SNPP_SP,2012-01-20,2026-04-01\n"
        def raise_for_status(self): pass
    vrai, appels, c = update.requests.get, [], {}; os.environ.setdefault("FIRMS_MAP_KEY", "x")
    try:
        update.requests.get = lambda *a, **k: appels.append(1) or R()
        assert update.muets(c, NOW) == {"VIIRS_SNPP": "2026-07-10"} and update.muets(c, NOW + dt.timedelta(minutes=30)) and len(appels) == 1, "une demande par heure au plus"
        update.requests.get = lambda *a, **k: (_ for _ in ()).throw(OSError("panne"))
        assert update.muets(c, NOW + dt.timedelta(hours=5)) == {"VIIRS_SNPP": "2026-07-10"} and update.muets({}, NOW) == {}
    finally: update.requests.get = vrai
def test_aucune_detection():
    assert run([])[:2] == ([], [])

if __name__ == "__main__":
    for n, f in list(globals().items()):
        if n.startswith("test_"): f(); print("ok", n)
