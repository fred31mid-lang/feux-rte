"""Zone surveillee et reseau RTE : lecture, version allegee pour la page, projections. Utilise par tous les autres scripts."""
import os, json, math
import shapely
from shapely.geometry import shape, box, mapping
from pyproj import Transformer

to_l93 = Transformer.from_crs(4326, 2154, always_xy=True).transform
to_wgs = Transformer.from_crs(2154, 4326, always_xy=True).transform

def km(a, b):
    """Distance en km entre deux points (lat, lon) proches."""
    return math.hypot((a[0] - b[0]) * 111.2, (a[1] - b[1]) * 111.2 * math.cos(math.radians((a[0] + b[0]) / 2)))

def projeter(fonction, geom):
    """Applique une projection a une geometrie (remplace shapely.ops.transform, annonce comme obsolete)."""
    return shapely.transform(geom, fonction, interleaved=False)

def lire_departements():
    """{code: nom} des departements surveilles. config/departements.json est le SEUL endroit ou ils sont choisis : tout le reste en decoule
    (zone, reseau RTE telecharge, demandes aux satellites, grille de vent, avions, page). Une liste illisible arrete le robot : mieux vaut une panne visible qu'une zone fausse."""
    d = json.load(open("config/departements.json", encoding="utf-8"))
    inconnus = [c for c in d if c not in CONTOURS]
    if not d or inconnus: raise SystemExit(f"config/departements.json : {'code(s) inconnu(s) ' + ', '.join(inconnus) if inconnus else 'liste vide'}")
    return d

def lire_zone():
    """Union des departements surveilles."""
    return shapely.union_all([CONTOURS[c] for c in DEPARTEMENTS])

CONTOURS = {f["properties"]["code"]: shape(f["geometry"]) for f in json.load(open("data/departements_france.geojson", encoding="utf-8"))["features"]}
DEPARTEMENTS = lire_departements()
_b = lire_zone().bounds
W, S, E, N = (round(v, 1) for v in (_b[0] - .2, _b[1] - .2, _b[2] + .2, _b[3] + .2))      # rectangle englobant, avec ~20 km de marge

def de(nom):
    """« de Limoux », « d'Albi », « du Fousseret », « des Cabannes »."""
    for art, court in (("Le ", "du "), ("Les ", "des ")):
        if nom.startswith(art): return court + nom[len(art):]
    return ("d'" if nom[0] in "AEIOUYHÀÂÉÈÊËÎÏÔÛŒ" and not nom.startswith("Ha") else "de ") + nom

def sans_nom(p):
    return p.get("nom") in (None, "", "(sans nom)")

def tension(p):
    """Tension d'un ouvrage. Poste sans nom : la plus elevee des lignes qui y aboutissent (voir fetch_rte_osm.completer_postes), a defaut la sienne."""
    kv = p.get("tension_lignes_kv") or p.get("tension_kv")
    return kv if isinstance(kv, (int, float)) else 0

def libelle(p):
    """Nom affiche d'un ouvrage ; a defaut de nom, son type, sa tension et, pour un poste, sa commune."""
    if not sans_nom(p): return str(p["nom"])
    if p.get("nom_rte"): return p["nom_rte"]                     # voir noms.py
    ou = f"commune {de(p['commune'])}" if p.get("commune") else p.get("lieux") or "sans nom"
    return {"substation": "Poste", "cable": "Liaison souterraine"}.get(p.get("type"), "Ligne") + (f" {tension(p):g} kV" if tension(p) else "") + f" ({ou})"

def charger(src, zone, dst=None):
    """Ouvrages de la zone : [(geometrie Lambert 93, nom, tension en kV)]. Si dst est donne, ecrit la version legere lue par la page."""
    if not os.path.exists(src):
        print("Fichier absent :", src); return []
    rect, zone_buf = box(W, S, E, N), zone.buffer(0.01)      # ~1 km de tolerance (contours simplifies)
    legers, ouvrages = [], []
    for f in json.load(open(src, encoding="utf-8"))["features"]:
        if not f or not f.get("geometry"): continue
        g = shape(f["geometry"])
        if g.is_empty or not g.intersects(rect) or not g.intersects(zone_buf): continue
        props = {k: v if isinstance(v, (int, float)) else str(v)[:160] for k, v in (f.get("properties") or {}).items() if v not in (None, "") and k != "dep"}
        props["nom"] = libelle(props)                # meme nom sur la carte et dans les alertes
        for k in ("nom_rte", "lieux"): props.pop(k, None)
        if dst:
            light = shapely.set_precision(g.simplify(0.0003), 0.0001)
            if light.is_empty: light = g             # ouvrage de quelques metres : l'arrondi le ferait disparaitre de la carte
            legers.append({"type": "Feature", "properties": props, "geometry": mapping(light)})
        ouvrages.append((projeter(to_l93, g), libelle(props), tension(props)))
    if dst: json.dump({"type": "FeatureCollection", "features": legers}, open(dst, "w"), separators=(",", ":"))
    print(src, ":", len(ouvrages), "objets dans la zone")
    return ouvrages

def ecrire_versions_legeres():
    """A lancer apres chaque mise a jour du reseau : rte_*.geojson -> rte_*_sw.json."""
    zone = lire_zone()
    for n in ("lines", "sites", "cables"): charger(f"data/rte_{n}.geojson", zone, f"data/rte_{n}_sw.json")

if __name__ == "__main__":
    ecrire_versions_legeres()
