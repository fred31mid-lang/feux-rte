"""Tests rapides du suivi des feux (sans reseau). Usage : python tests/test_feux.py"""
import os, sys, datetime as dt
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import shapely
from shapely.strtree import STRtree
import feux, forecast, update
from reseau import to_l93

NOW = dt.datetime(2026, 7, 24, 12, 0, tzinfo=dt.timezone.utc)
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
def test_vent_qui_tourne():
    w = forecast.heures_vent({"v": [30.0] * 4, "d": [270.0, 270.0, 0.0, 0.0], "rh": [40.0] * 4, "t": "2026-07-24T08:00"}, NOW)
    b = forecast.avancer(None, 0, w, NOW - dt.timedelta(hours=4), NOW)[0].bounds; assert b[2] > 2000 and b[1] < -2000      # vers l'est puis vers le sud
def test_aucune_detection():
    assert run([])[:2] == ([], [])

if __name__ == "__main__":
    for n, f in list(globals().items()):
        if n.startswith("test_"): f(); print("ok", n)
